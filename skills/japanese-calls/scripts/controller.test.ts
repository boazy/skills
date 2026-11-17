import { describe, expect, test } from "bun:test";
import { fileURLToPath } from "node:url";
import { SessionController, TIMING, classifyReply } from "./controller.ts";
import { objectField, parseBrief, type LiveEvent } from "./live.ts";

const fixture = await Bun.file(fileURLToPath(new URL("../assets/rehearsal-brief.json", import.meta.url))).json();
const liveBrief = (overrides: Record<string, unknown> = {}) =>
  parseBrief({ ...fixture, mode: "live", to_number: "+81312345678", ...overrides });

/** 100 ms of PCM16 audio, loud enough to count as speech or silent. */
function pcm(voiced: boolean): string {
  const samples = new Int16Array(1_600).map((_, index) => (voiced ? Math.round(8_000 * Math.sin(index / 5)) : 0));
  return Buffer.from(samples.buffer).toString("base64");
}

function harness(brief = liveBrief()) {
  let now = 0;
  const timers: { at: number; callback: () => void; cancelled: boolean }[] = [];
  const sent: LiveEvent[] = [];
  const ended: { reason: string; at: number }[] = [];
  const controller = new SessionController(brief, {
    send: (event) => sent.push(event),
    end: (reason) => ended.push({ reason, at: now }),
    log: () => {},
    transcript: () => {},
    setTimer: (milliseconds, callback) => {
      const timer = { at: now + milliseconds, callback, cancelled: false };
      timers.push(timer);
      return () => { timer.cancelled = true; };
    },
    now: () => now,
  });
  const advance = (milliseconds: number) => {
    const end = now + milliseconds;
    for (;;) {
      const due = timers.filter((timer) => !timer.cancelled && timer.at <= end).sort((a, b) => a.at - b.at)[0];
      if (!due) break;
      now = due.at;
      due.cancelled = true;
      due.callback();
    }
    now = end;
  };
  /** Feeds speech in 100 ms chunks, with the transcript at the end, as the sideband would. */
  const speak = (role: "recipient" | "assistant", text: string, milliseconds = 1_000) => {
    for (let elapsed = 0; elapsed < milliseconds; elapsed += 100) {
      controller.handle(role === "recipient"
        ? { type: "session.input_audio.append", audio: pcm(true) }
        : { type: "session.output_audio.delta", delta: pcm(true) });
      advance(100);
    }
    controller.handle({ type: role === "recipient" ? "session.input_transcript.delta" : "session.output_transcript.delta", delta: text });
  };
  const call = (name: string, args: Record<string, unknown>, callId = "call_1") => controller.handle({
    type: "response.event",
    event: { type: "response.output_item.done", item: { type: "function_call", call_id: callId, name, arguments: JSON.stringify(args) } },
  });
  const openings = () => sent.filter((event) => event.type === "session.commentary.append").map((event) => String(event.content));
  const outputs = () => sent
    .filter((event) => event.type === "response.item.create")
    .map((event) => JSON.parse(String(objectField(event.item)?.output)));
  const keys = () => sent.filter((event) => event.type === "transport.dtmf.send");
  /** Answers, greets, and lets the assistant open. */
  const converse = () => {
    controller.handle({ type: "transport.answered" });
    speak("recipient", "はい、練習喫茶でございます。");
    advance(TIMING.greetingSettle + TIMING.tick);
    speak("assistant", "お忙しいところ失礼いたします。予約をお願いできますか。", 3_000);
    speak("recipient", "はい、大丈夫ですよ。");
  };
  const activeTimers = () => timers.filter((timer) => !timer.cancelled).length;
  return { controller, sent, ended, advance, speak, call, openings, outputs, keys, converse, activeTimers, now: () => now };
}

describe("opening", () => {
  test("the assistant waits until the recipient's greeting has finished", () => {
    const { controller, speak, advance, openings } = harness();
    controller.handle({ type: "transport.answered" });
    speak("recipient", "お電話ありがとうございます。", 1_500);
    advance(300);
    speak("recipient", "練習喫茶でございます。", 1_200);
    expect(openings()).toEqual([]);
    advance(TIMING.greetingSettle + TIMING.tick);
    expect(openings()).toHaveLength(1);
    expect(openings()[0]).toContain("finished their greeting");
  });

  test("a silent pickup gets もしもし only after the fallback delay", () => {
    const { controller, advance, openings } = harness();
    controller.handle({ type: "transport.answered" });
    advance(TIMING.greetingFallback - TIMING.tick);
    expect(openings()).toEqual([]);
    advance(2 * TIMING.tick);
    expect(openings()[0]).toContain("もしもし");
  });

  test("a replayed answer event does not repeat the opening", () => {
    const { controller, advance, openings } = harness();
    controller.handle({ type: "transport.answered", event_id: "e1" });
    controller.handle({ type: "transport.answered", event_id: "e1" });
    advance(TIMING.greetingFallback * 2);
    expect(openings()).toHaveLength(1);
  });

  test("a voicemail greeting ends the call before the assistant opens", () => {
    const { controller, speak, ended, openings } = harness();
    controller.handle({ type: "transport.answered" });
    speak("recipient", "ただいま、電話に出ることが");
    expect(ended).toEqual([]);
    speak("recipient", "できません。");
    expect(ended.map((end) => end.reason)).toEqual(["voicemail_detected"]);
    expect(openings()).toEqual([]);
  });
});

describe("hang-up protocol", () => {
  test("a customer hangs up shortly after the recipient's closing words, not during them", () => {
    const { converse, speak, call, advance, ended, now } = harness();
    converse();
    speak("assistant", "では、よろしくお願いいたします。失礼いたします。", 2_000);
    call("end_call", { reason: "completed" });
    advance(400);
    speak("recipient", "はい、お待ちしております。失礼いたします。", 2_000);
    expect(ended).toEqual([]);
    // The last 100 ms chunk of speech arrived 100 ms before speak() returned.
    const recipientDone = now() - 100;
    advance(TIMING.hangupAfterClosing + 2 * TIMING.tick);
    expect(ended.map((end) => end.reason)).toEqual(["end_call:completed"]);
    expect(ended[0].at - recipientDone).toBeGreaterThanOrEqual(TIMING.hangupAfterClosing);
  });

  test("a customer waits for a reply to the goodbye before hanging up on silence", () => {
    const { converse, speak, call, advance, ended } = harness();
    converse();
    speak("assistant", "ありがとうございました。失礼いたします。", 2_000);
    call("end_call", { reason: "completed" });
    advance(TIMING.hangupWithoutReply - 2 * TIMING.tick);
    expect(ended).toEqual([]);
    advance(3 * TIMING.tick);
    expect(ended).toHaveLength(1);
  });

  test("a customer hangs up promptly after replying to the recipient's goodbye", () => {
    const { converse, speak, advance, ended, now } = harness();
    converse();
    speak("assistant", "はい、間違いありません。", 1_500);
    speak("recipient", "それでは当日お待ちしております。失礼いたします。", 2_000);
    speak("assistant", "よろしくお願いいたします。失礼いたします。", 2_000);
    const assistantDone = now() - 100;
    advance(TIMING.assistantQuiet + TIMING.hangupAfterClosing + 2 * TIMING.tick);
    expect(ended).toHaveLength(1);
    expect(ended[0].at - assistantDone).toBeLessThan(TIMING.hangupWithoutReply);
  });

  test("an acknowledgement before the goodbye still waits for the recipient's goodbye", () => {
    const { converse, speak, call, advance, ended } = harness();
    converse();
    speak("assistant", "8時に6名でお願いします。", 1_500);
    speak("recipient", "はい。", 500);
    speak("assistant", "では、よろしくお願いいたします。失礼いたします。", 2_000);
    call("end_call", { reason: "completed" });
    advance(TIMING.hangupAfterClosing + TIMING.assistantQuiet + TIMING.tick);
    expect(ended).toEqual([]);
  });

  test("a question spoken over the farewell keeps the call open", () => {
    const { converse, controller, speak, call, advance, ended } = harness();
    converse();
    speak("assistant", "では、よろしくお願いいたします。", 1_500);
    call("end_call", { reason: "completed" });
    // The recipient's question is transcribed while the assistant is still saying goodbye.
    for (let elapsed = 0; elapsed < 1_500; elapsed += 100) {
      controller.handle({ type: "session.output_audio.delta", delta: pcm(true) });
      controller.handle({ type: "session.input_audio.append", audio: pcm(true) });
      if (elapsed === 700) controller.handle({ type: "session.input_transcript.delta", delta: "あ、お電話番号を伺えますか。" });
      advance(100);
    }
    controller.handle({ type: "session.output_transcript.delta", delta: "失礼いたします。" });
    advance(TIMING.hangupWithoutReply * 2);
    expect(ended).toEqual([]);
    speak("assistant", "はい、050の1234の1234です。", 2_000);
    advance(TIMING.assistantQuiet + 2 * TIMING.tick);
    expect(controller.phase).toBe("conversation");
  });

  test("leave-taking after misrecognized speech still lets a customer hang up first", () => {
    const { converse, speak, advance, ended, now } = harness();
    converse();
    speak("assistant", "では、よろしくお願いいたします。失礼いたします。", 2_000);
    // From the November 10 call: a garbled fragment arrived before the recipient's goodbye.
    speak("recipient", "何々、いち、あるそば", 800);
    advance(TIMING.recipientQuiet + 2 * TIMING.tick);
    speak("recipient", "はい、失礼いたします。", 1_200);
    const recipientDone = now() - 100;
    advance(TIMING.hangupAfterClosing + 2 * TIMING.tick);
    expect(ended.map((end) => end.reason)).toEqual(["farewell_detected"]);
    expect(ended[0].at - recipientDone).toBeLessThan(TIMING.hangupWithoutReply);
  });

  test("a recipient hang-up stops every controller timer so the process can exit", () => {
    const { converse, controller, activeTimers, ended } = harness();
    converse();
    controller.handle({ type: "session.closed", reason: "remote_hangup" });
    expect(activeTimers()).toBe(0);
    expect(ended).toEqual([]);
  });

  test("calling a client leaves the hang-up to the recipient", () => {
    const { converse, speak, call, advance, ended } = harness(liveBrief({ caller_role: "service_provider" }));
    converse();
    speak("assistant", "お時間いただきありがとうございました。失礼いたします。", 2_000);
    call("end_call", { reason: "completed" });
    speak("recipient", "はい、失礼します。");
    advance(TIMING.recipientFirstWait - 2 * TIMING.tick);
    expect(ended).toEqual([]);
    advance(3 * TIMING.tick);
    expect(ended).toHaveLength(1);
  });

  test("a senior recipient in a personal call also hangs up first", () => {
    const { controller } = harness(liveBrief({ caller_role: "personal", recipient_senior: true }));
    expect(controller.hangupOrder).toBe("recipient_first");
  });

  test("a new question after the goodbye keeps the call open until the assistant answers", () => {
    const { converse, speak, call, advance, ended, controller } = harness();
    converse();
    speak("assistant", "では、よろしくお願いいたします。失礼いたします。", 2_000);
    call("end_call", { reason: "completed" });
    speak("recipient", "あ、すみません、お電話番号を伺ってもよろしいですか。", 2_500);
    advance(TIMING.hangupWithoutReply * 2);
    expect(ended).toEqual([]);
    speak("assistant", "はい、050の1234の1234です。", 2_000);
    advance(TIMING.assistantQuiet + 2 * TIMING.tick);
    expect(controller.phase).toBe("conversation");
  });

  test("repeating the goodbye does not count as answering the recipient's question", () => {
    const { converse, speak, call, advance, ended, controller } = harness();
    converse();
    speak("assistant", "では、よろしくお願いいたします。失礼いたします。", 2_000);
    call("end_call", { reason: "completed" });
    speak("recipient", "あ、すみません、お電話番号を伺ってもよろしいですか。", 2_500);
    advance(800);
    speak("assistant", "失礼いたします。", 1_200);
    advance(TIMING.hangupWithoutReply * 3);
    expect(ended).toEqual([]);
    expect(controller.phase).toBe("closing");
  });

  test("a recipient who takes leave after an unanswered question still ends the call", () => {
    const { converse, speak, call, advance, ended } = harness();
    converse();
    speak("assistant", "では、よろしくお願いいたします。失礼いたします。", 2_000);
    call("end_call", { reason: "completed" });
    speak("recipient", "あ、すみません、お電話番号を伺ってもよろしいですか。", 2_500);
    advance(800);
    speak("assistant", "失礼いたします。", 1_200);
    advance(1_000);
    speak("recipient", "あ、はい、失礼いたします。", 1_200);
    advance(TIMING.recipientQuiet + TIMING.hangupAfterClosing + 2 * TIMING.tick);
    expect(ended.map((end) => end.reason)).toEqual(["end_call:completed"]);
  });

  test("a spoken goodbye without end_call still ends a customer's call", () => {
    const { converse, speak, advance, ended } = harness();
    converse();
    speak("assistant", "承知しました。では失礼いたします。", 2_000);
    speak("recipient", "失礼いたします。");
    advance(TIMING.hangupAfterClosing + TIMING.recipientQuiet + 2 * TIMING.tick);
    expect(ended.map((end) => end.reason)).toEqual(["farewell_detected"]);
  });

  test("an apology is not mistaken for a goodbye", () => {
    const { converse, speak, advance, ended } = harness();
    converse();
    speak("assistant", "大変失礼いたしました。", 1_500);
    advance(TIMING.hangupWithoutReply * 2);
    expect(ended).toEqual([]);
  });

  test("voicemail ends immediately without waiting for a goodbye", () => {
    const { converse, call, ended } = harness();
    converse();
    call("end_call", { reason: "voicemail" });
    expect(ended.map((end) => end.reason)).toEqual(["end_call:voicemail"]);
  });

  test("end_call before the opening ends the call without a closing exchange", () => {
    const { controller, call, ended } = harness();
    controller.handle({ type: "transport.answered" });
    call("end_call", { reason: "wrong_party" });
    expect(ended.map((end) => end.reason)).toEqual(["end_call:wrong_party"]);
  });
});

describe("closing words", () => {
  test("acknowledgements and leave-taking are closing words", () => {
    expect(classifyReply("はい、ありがとうございました。失礼いたします。")).toBe("closing");
  });

  test("a closing phrase followed by a question is something new", () => {
    expect(classifyReply("はい、それと駐車場はありますか")).toBe("substantive");
  });

  test("leave-taking after a remark about the booking is still a closing", () => {
    expect(classifyReply("かしこまりました。それでは当日お待ちしております。失礼いたします")).toBe("closing");
  });

  test("a question before leave-taking needs an answer", () => {
    expect(classifyReply("お名前をもう一度伺ってもよろしいですか。失礼いたします")).toBe("substantive");
  });
});

describe("telephone actions", () => {
  test("keypad tones are refused in rehearsal", () => {
    const { controller, call, keys, outputs } = harness(parseBrief(fixture));
    controller.connected();
    call("press_keypad", { keys: "1", reason: "menu" });
    expect(keys()).toEqual([]);
    expect(outputs()[0].status).toBe("rejected");
  });

  test("keypad tones are refused before the call is answered", () => {
    const { call, keys, outputs } = harness();
    call("press_keypad", { keys: "1", reason: "menu" });
    expect(keys()).toEqual([]);
    expect(outputs()[0].error).toContain("not been answered");
  });

  test("characters outside the keypad are never sent", () => {
    const { controller, call, keys, outputs } = harness();
    controller.handle({ type: "transport.answered" });
    call("press_keypad", { keys: "1A", reason: "menu" });
    expect(keys()).toEqual([]);
    expect(outputs()[0].status).toBe("rejected");
  });

  test("a keypad result is reported only after every key is confirmed", () => {
    const { controller, call, keys, outputs, sent } = harness();
    controller.handle({ type: "transport.answered" });
    call("press_keypad", { keys: "12", reason: "extension" });
    expect(keys().map((event) => event.event)).toEqual(["1", "2"]);
    controller.handle({ type: "transport.dtmf.sent", client_event_id: keys()[0].event_id });
    expect(outputs()).toEqual([]);
    controller.handle({ type: "transport.dtmf.sent", client_event_id: keys()[1].event_id });
    expect(outputs()).toEqual([{ status: "sent", keys: "12" }]);
    expect(sent.at(-1)?.type).toBe("response.create");
  });

  test("a rejected keypad tone is reported as a failure", () => {
    const { controller, call, keys, outputs } = harness();
    controller.handle({ type: "transport.answered" });
    call("press_keypad", { keys: "9", reason: "menu" });
    controller.handle({ type: "error", error: { client_event_id: keys()[0].event_id, message: "rejected" } });
    expect(outputs()).toEqual([{ status: "failed", error: "rejected" }]);
  });

  test("an unconfirmed keypad tone times out as a failure", () => {
    const { controller, call, advance, outputs } = harness();
    controller.handle({ type: "transport.answered" });
    call("press_keypad", { keys: "3", reason: "menu" });
    advance(TIMING.dtmfConfirmation + TIMING.tick);
    expect(outputs()[0].status).toBe("failed");
  });
});
