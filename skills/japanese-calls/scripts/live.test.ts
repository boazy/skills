import { describe, expect, test } from "bun:test";
import { fileURLToPath } from "node:url";
import { codeGroups, createRequest, hangupOrder, isVoicemailGreeting, liveSession, parseBrief, parseRequest, spokenReading } from "./live.ts";

const fixturePath = fileURLToPath(new URL("../assets/rehearsal-brief.json", import.meta.url));
const example = await Bun.file(fixturePath).json();
const instructions = { callerInstructions: "caller policy", backendInstructions: "backend policy" };
const liveBrief = () => parseBrief({ ...example, mode: "live", to_number: "+81312345678" });
const request = (options: Record<string, unknown> = {}) =>
  createRequest(liveBrief(), instructions, { from: "+815012345678", ...options });

describe("approved call boundaries", () => {
  test("a rehearsal cannot carry a real telephone destination", () => {
    expect(() => parseBrief({ ...example, to_number: "+81312345678" }))
      .toThrow("Rehearsal briefs must not contain a telephone destination");
  });

  test("live mode cannot infer an omitted destination", () => {
    expect(() => parseBrief({ ...example, mode: "live" })).toThrow("to_number");
  });

  test("a national-format number must be deliberately converted before dialing", () => {
    expect(() => parseBrief({ ...example, mode: "live", to_number: "0312345678" })).toThrow("Japanese E.164");
  });

  test("an empty action scope is not permission to improvise", () => {
    expect(() => parseBrief({ ...example, allowed_actions: [] })).toThrow("allowed_actions");
  });

  test("misspelled constraints cannot be silently ignored", () => {
    expect(() => parseBrief({ ...example, maximum_duration_seconds: 30 }))
      .toThrow("Unknown brief field: maximum_duration_seconds");
  });

  test("an opening too long for one spoken cue is rejected", () => {
    expect(() => parseBrief({ ...example, opening_request_ja: "あ".repeat(301) })).toThrow("at most 300");
  });

  test("a rehearsal brief cannot produce a call request", () => {
    expect(() => createRequest(parseBrief(example), instructions, { from: "+815012345678" }))
      .toThrow("rehearsal cannot dial");
  });

  test("a simulated live brief cannot carry a real destination", () => {
    expect(() => parseBrief({ ...example, mode: "live", to_number: "+81312345678" }, { simulated: true }))
      .toThrow("Simulated briefs must not contain a telephone destination");
  });

  test("the caller's side of the call must be decided explicitly", () => {
    const { caller_role: _role, ...withoutRole } = example;
    expect(() => parseBrief(withoutRole)).toThrow("caller_role");
  });
});

describe("hang-up order", () => {
  test("a customer hangs up first even when the recipient is senior", () => {
    expect(hangupOrder({ caller_role: "customer", recipient_senior: true })).toBe("caller_first");
  });

  test("a provider calling its client waits for the client to hang up", () => {
    expect(hangupOrder({ caller_role: "service_provider", recipient_senior: false })).toBe("recipient_first");
  });

  test("a personal call defers to a senior recipient only", () => {
    expect(hangupOrder({ caller_role: "personal", recipient_senior: true })).toBe("recipient_first");
    expect(hangupOrder({ caller_role: "personal", recipient_senior: false })).toBe("caller_first");
  });
});

describe("spoken codes", () => {
  test("a number's own dashes decide its groups", () => {
    expect(spokenReading("050-1234-1234")).toBe("ゼロゴーゼロ、イチニーサンヨン、イチニーサンヨン");
  });

  test("an ungrouped number is split into groups of three or four, longer groups last", () => {
    expect(codeGroups("0312345678")).toEqual(["031", "234", "5678"]);
    expect(codeGroups("12345678901")).toEqual(["123", "4567", "8901"]);
    expect(codeGroups("4821")).toEqual(["4821"]);
  });

  test("digits use unambiguous telephone readings", () => {
    expect(spokenReading("4790")).toBe("ヨンナナキュウゼロ");
  });

  test("letters are spelled separately and announced so they are not heard as digits", () => {
    expect(spokenReading("AB12 7781")).toBe("アルファベットのエー・ビー・数字のイチ・ニー、ナナ・ナナ・ハチ・イチ");
  });

  test("Q and 9, which sound alike, are distinguished by their cues", () => {
    expect(spokenReading("Q9Q")).toBe("アルファベットのキュー・数字のキュウ・アルファベットのキュー");
  });

  test("a code whose case matters cannot be read aloud reliably", () => {
    expect(() => codeGroups("ab12")).toThrow("letter case");
  });

  test("an invalid code is rejected when the brief is parsed, not during the call", () => {
    expect(() => parseBrief({ ...example, spoken_codes: [{ label: "Code", value: "12_34" }] })).toThrow("Spoken code");
  });

  test("the brief must say explicitly that there are no codes", () => {
    const { spoken_codes: _codes, ...withoutCodes } = example;
    expect(() => parseBrief(withoutCodes)).toThrow("spoken_codes");
  });
});

describe("call request", () => {
  test("trunk credentials cannot be embedded in the provider URL", () => {
    expect(() => request({ providerUrl: "sips:user:secret@sip.telnyx.com:5061" })).toThrow("provider-url");
  });

  test("unencrypted SIP signaling is rejected", () => {
    expect(() => request({ providerUrl: "sip:sip.telnyx.com:5060" })).toThrow("provider-url");
  });

  test("ringing cannot exceed GPT-Live's three-minute limit", () => {
    expect(() => request({ ringSeconds: "200" })).toThrow("ring-seconds");
  });

  test("an edited destination no longer matches the approved brief", () => {
    const edited = structuredClone(request());
    edited.transport.destination = "+81398765432" as typeof edited.transport.destination;
    expect(() => parseRequest(edited)).toThrow("destination differs");
  });

  test("a request from the previous format is rejected", () => {
    expect(() => parseRequest({ ...request(), version: 1 })).toThrow("version 2");
  });

  test("an added backend tool invalidates the request", () => {
    const edited = structuredClone(request());
    // Simulates a hand-edited file; the extra tool intentionally does not match the typed contract.
    (edited.session.delegation.responses.tools as unknown[]).push({ type: "function", name: "transfer_call" });
    expect(() => parseRequest(edited)).toThrow("only end_call and press_keypad");
  });

  test("a rehearsal session cannot send keypad tones", () => {
    const session = liveSession(parseBrief(example), { voice: "shida", ...instructions });
    expect(session.delegation.responses.tools.map((tool) => tool.name)).toEqual(["end_call"]);
  });
});

describe("voicemail detection", () => {
  test("recognizes a Japanese voicemail greeting observed in testing", () => {
    expect(isVoicemailGreeting("ただいま、電話に出ることができません。ピーッという発信音の後に、お名前とご用件をお話ください")).toBe(true);
  });

  test("does not treat an ordinary answer as voicemail", () => {
    expect(isVoicemailGreeting("はい、練習喫茶でございます。ご予約ですね。")).toBe(false);
  });
});
