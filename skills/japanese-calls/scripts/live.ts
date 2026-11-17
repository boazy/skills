import { readFile } from "node:fs/promises";

// Keep identifiers and telephone numbers distinct until JSON serialization.
declare const japaneseNumberBrand: unique symbol;
declare const callerNumberBrand: unique symbol;
declare const providerUrlBrand: unique symbol;
declare const liveSessionIdBrand: unique symbol;
export type JapaneseNumber = string & { readonly [japaneseNumberBrand]: true };
export type CallerNumber = string & { readonly [callerNumberBrand]: true };
export type ProviderUrl = string & { readonly [providerUrlBrand]: true };
export type LiveSessionId = string & { readonly [liveSessionIdBrand]: true };

export type Mode = "rehearsal" | "live";
export const CALLER_ROLES = ["customer", "service_provider", "personal"] as const;
export type CallerRole = (typeof CALLER_ROLES)[number];
export type HangupOrder = "caller_first" | "recipient_first";
export interface Brief {
  mode: Mode;
  title: string;
  requester_name: string;
  requester_reading: string;
  recipient: string;
  caller_role: CallerRole;
  recipient_senior: boolean;
  goal: string;
  opening_request_ja: string;
  facts: string[];
  allowed_actions: string[];
  stop_conditions: string[];
  long_turns: string[];
  spoken_codes: SpokenCode[];
  max_duration_seconds: number;
  to_number?: JapaneseNumber;
}

export const LIVE_MODEL = "gpt-live-1";
export const BACKEND_MODEL = "gpt-6-luna";
export const DEFAULT_VOICE = "shida";
export const DEFAULT_PROVIDER_URL = "sips:sip.telnyx.com:5061";
export const DEFAULT_RING_SECONDS = 60;
/** GPT-Live stops ringing after three minutes regardless of this setting. */
export const MAX_RING_SECONDS = 180;
/** Keeps the spoken opening well inside one 500-token commentary append. */
const MAX_OPENING_CHARACTERS = 300;
export const KEYPAD_PATTERN = /^[0-9*#]{1,8}$/;
export const END_REASONS = [
  "completed", "declined", "stop_condition", "voicemail", "wrong_party", "unresolved", "other",
] as const;
export type EndReason = (typeof END_REASONS)[number];

/** A JSON object received from GPT-Live; fields are narrowed where used. */
export type LiveEvent = Record<string, unknown>;

export function stringField(value: unknown): string | undefined {
  return typeof value === "string" ? value : undefined;
}

export function objectField(value: unknown): LiveEvent | undefined {
  return value && typeof value === "object" && !Array.isArray(value) ? value as LiveEvent : undefined;
}

function text(value: unknown, name: string): string {
  if (typeof value !== "string" || !value.trim()) {
    throw new Error(`${name} must be a non-empty string`);
  }
  return value.trim();
}

function strings(value: unknown, name: string, nonempty: boolean): string[] {
  if (!Array.isArray(value) || (nonempty && value.length === 0)) {
    throw new Error(`${name} must be ${nonempty ? "a non-empty" : "an"} array of strings`);
  }
  return value.map((item, index) => text(item, `${name}[${index}]`));
}

export function japaneseNumber(value: unknown): JapaneseNumber {
  const number = text(value, "to_number");
  if (!/^\+81[1-9]\d{8,9}$/.test(number)) {
    throw new Error("to_number must be a Japanese E.164 number: +81 followed by the national number without its leading 0");
  }
  return number as JapaneseNumber;
}

export function callerNumber(value: unknown): CallerNumber {
  const number = text(value, "from-number");
  if (!/^\+[1-9]\d{6,14}$/.test(number)) {
    throw new Error("from-number must be the selected carrier number in E.164 format");
  }
  return number as CallerNumber;
}

export function providerUrl(value: unknown): ProviderUrl {
  const url = text(value, "provider-url");
  // GPT-Live accepts only sips:host[:port][;transport=tcp] without credentials or other parameters.
  if (!/^sips:[A-Za-z0-9.-]+(?::\d{1,5})?(?:;transport=tcp)?$/.test(url)) {
    throw new Error("provider-url must be sips:host[:port] with no credentials, path, or extra parameters");
  }
  return url as ProviderUrl;
}

export function liveSessionId(value: unknown): LiveSessionId {
  const id = text(value, "Live session ID");
  if (/[\s/?#]/.test(id)) throw new Error("Live session ID must be the opaque value returned by OpenAI");
  return id as LiveSessionId;
}

/** A telephone number, reference number, or code that the assistant may have to say. */
export interface SpokenCode {
  label: string;
  value: string;
}

/** Telephone-style digit readings: ニー, ゴー, ヨン, ナナ, and キュウ avoid confusable short forms. */
const DIGIT_READINGS = ["ゼロ", "イチ", "ニー", "サン", "ヨン", "ゴー", "ロク", "ナナ", "ハチ", "キュウ"];
const LETTER_READINGS: Record<string, string> = {
  A: "エー", B: "ビー", C: "シー", D: "ディー", E: "イー", F: "エフ", G: "ジー", H: "エイチ", I: "アイ",
  J: "ジェー", K: "ケー", L: "エル", M: "エム", N: "エヌ", O: "オー", P: "ピー", Q: "キュー", R: "アール",
  S: "エス", T: "ティー", U: "ユー", V: "ブイ", W: "ダブリュー", X: "エックス", Y: "ワイ", Z: "ゼット",
};

/**
 * Splits a code into spoken groups: at its own dashes or spaces, or otherwise
 * into groups of three or four with the longer groups last (0312345678 → 031 234 5678).
 */
export function codeGroups(value: string): string[] {
  const code = value.trim();
  if (!/^[0-9A-Z]+(?:[- ][0-9A-Z]+)*$/.test(code)) {
    throw new Error(`Spoken code "${value}" may contain only digits, upper-case letters, and single dashes or spaces between groups; a spoken code cannot convey letter case`);
  }
  const parts = code.split(/[- ]/);
  if (parts.length > 1 || code.length <= 4) return parts;
  const count = Math.ceil(code.length / 4);
  const base = Math.floor(code.length / count);
  const longer = code.length % count;
  const groups: string[] = [];
  let offset = 0;
  for (let index = 0; index < count; index++) {
    const size = base + (index >= count - longer ? 1 : 0);
    groups.push(code.slice(offset, offset + size));
    offset += size;
  }
  return groups;
}

/**
 * The katakana reading of a code, one character at a time, with 、 between groups.
 * Some letters sound like digits (Q キュー and 9 キュウ), so a code that contains
 * letters announces 「アルファベットの」 or 「数字の」 at its start and at every switch
 * between letters and digits. Pure-digit codes, such as telephone numbers, need no cues.
 */
export function spokenReading(value: string): string {
  const cued = /[A-Z]/.test(value);
  let previous: "letter" | "digit" | undefined;
  return codeGroups(value)
    .map((group) => [...group].map((character) => {
      const kind = /\d/.test(character) ? "digit" : "letter";
      const reading = kind === "digit" ? DIGIT_READINGS[Number(character)] : LETTER_READINGS[character];
      const cue = cued && kind !== previous ? (kind === "digit" ? "数字の" : "アルファベットの") : "";
      previous = kind;
      return `${cue}${reading}`;
    }).join(cued ? "・" : ""))
    .join("、");
}

function spokenCodes(value: unknown): SpokenCode[] {
  if (!Array.isArray(value)) throw new Error("spoken_codes must be an array (empty if there is nothing to read out)");
  return value.map((item, index) => {
    if (!item || typeof item !== "object" || Array.isArray(item)) throw new Error(`spoken_codes[${index}] must be an object`);
    const entry = item as Record<string, unknown>;
    const unknown = Object.keys(entry).find((key) => key !== "label" && key !== "value");
    if (unknown) throw new Error(`Unknown spoken_codes[${index}] field: ${unknown}`);
    const code = { label: text(entry.label, `spoken_codes[${index}].label`), value: text(entry.value, `spoken_codes[${index}].value`) };
    codeGroups(code.value);
    return code;
  });
}

export interface BriefOptions {
  /** A live brief exercised against a simulated recipient; it must not carry a destination. */
  simulated?: boolean;
}

export function parseBrief(value: unknown, options: BriefOptions = {}): Brief {
  if (!value || typeof value !== "object" || Array.isArray(value)) {
    throw new Error("The brief must be a JSON object");
  }
  const input = value as Record<string, unknown>;
  const allowed: Record<keyof Brief, true> = {
    mode: true, title: true, requester_name: true, requester_reading: true,
    recipient: true, caller_role: true, recipient_senior: true, goal: true,
    opening_request_ja: true, facts: true, allowed_actions: true, stop_conditions: true,
    long_turns: true, spoken_codes: true, max_duration_seconds: true, to_number: true,
  };
  for (const key of Object.keys(input)) {
    if (!Object.hasOwn(allowed, key)) throw new Error(`Unknown brief field: ${key}`);
  }
  if (input.mode !== "rehearsal" && input.mode !== "live") {
    throw new Error("mode must be explicitly rehearsal or live");
  }
  const duration = input.max_duration_seconds;
  if (typeof duration !== "number" || !Number.isSafeInteger(duration) || duration <= 0) {
    throw new Error("max_duration_seconds must be a positive integer");
  }
  if (input.mode === "rehearsal" && input.to_number !== undefined) {
    throw new Error("Rehearsal briefs must not contain a telephone destination");
  }
  if (options.simulated && input.to_number !== undefined) {
    throw new Error("Simulated briefs must not contain a telephone destination");
  }
  if (!(CALLER_ROLES as readonly unknown[]).includes(input.caller_role)) {
    throw new Error(`caller_role must be one of ${CALLER_ROLES.join(", ")}`);
  }
  if (typeof input.recipient_senior !== "boolean") throw new Error("recipient_senior must be true or false");
  const opening = text(input.opening_request_ja, "opening_request_ja");
  if ([...opening].length > MAX_OPENING_CHARACTERS) {
    throw new Error(`opening_request_ja must be at most ${MAX_OPENING_CHARACTERS} characters`);
  }
  return {
    mode: input.mode,
    title: text(input.title, "title"),
    requester_name: text(input.requester_name, "requester_name"),
    requester_reading: text(input.requester_reading, "requester_reading"),
    recipient: text(input.recipient, "recipient"),
    caller_role: input.caller_role as CallerRole,
    recipient_senior: input.recipient_senior,
    goal: text(input.goal, "goal"),
    opening_request_ja: opening,
    facts: strings(input.facts, "facts", false),
    allowed_actions: strings(input.allowed_actions, "allowed_actions", true),
    stop_conditions: strings(input.stop_conditions, "stop_conditions", true),
    long_turns: strings(input.long_turns, "long_turns", false),
    spoken_codes: spokenCodes(input.spoken_codes),
    max_duration_seconds: duration,
    ...(input.mode === "live" && !options.simulated ? { to_number: japaneseNumber(input.to_number) } : {}),
  };
}

export async function readBrief(path: string, options: BriefOptions = {}): Promise<Brief> {
  return parseBrief(JSON.parse(await readFile(path, "utf8")), options);
}

/**
 * Japanese telephone etiquette: a customer hangs up first; a provider calling
 * its client, or anyone calling a senior, waits for the recipient to hang up.
 */
export function hangupOrder(brief: Pick<Brief, "caller_role" | "recipient_senior">): HangupOrder {
  if (brief.caller_role === "customer") return "caller_first";
  if (brief.caller_role === "service_provider") return "recipient_first";
  return brief.recipient_senior ? "recipient_first" : "caller_first";
}

/** The words the assistant opens with once the recipient has answered. */
export function openingLine(brief: Brief): string {
  const introduction = `${brief.requester_reading}の依頼を受けたAIアシスタントです。`;
  return brief.mode === "rehearsal"
    ? `これは架空の電話応対の練習です。${introduction}${brief.opening_request_ja}`
    : `お忙しいところ失礼いたします。${introduction}${brief.opening_request_ja}`;
}

/**
 * Instruction appended once the recipient can hear the assistant. The
 * recipient speaks first in Japan; `greeted` is false when they stayed silent.
 */
export function openingCue(brief: Brief, greeted: boolean): string {
  const party = brief.mode === "rehearsal" ? "rehearsal participant" : "recipient";
  return greeted
    ? `The ${party} answered and has finished their greeting. If you heard an automated menu, voicemail, or a carrier announcement, follow your instructions for those instead. Otherwise open the conversation now with this opening. Keep all of its content, including the requester's name; adjust the wording only slightly to sound natural: 「${openingLine(brief)}」`
    : `The call is connected, but the ${party} has not said anything. Say 「もしもし」 once, then open the conversation with this opening. Keep all of its content, including the requester's name; adjust the wording only slightly to sound natural: 「${openingLine(brief)}」`;
}

/** Phrases that belong to the side receiving the request; the caller must not use them. */
export const RECIPIENT_SIDE_PHRASES: Record<CallerRole, readonly string[]> = {
  customer: ["お電話ありがとうございます", "承りました", "かしこまりました", "確定してよろしいでしょうか", "確認させていただきます", "お待ちしております"],
  service_provider: [],
  personal: ["承りました", "ご来店"],
};

const ROLE_GUIDANCE: Record<CallerRole, string> = {
  customer: `You are calling as the customer, patient, or user of the recipient's business or office. The recipient serves you: they check availability, accept and record requests, and confirm bookings. Speak from the customer's side: make requests (「…お願いできますか」), ask the recipient to confirm (「…で大丈夫でしょうか」), and thank them. Never use phrases that belong to the side accepting the request, such as ${RECIPIENT_SIDE_PHRASES.customer.map((phrase) => `「${phrase}」`).join("")}. When you read back details, ask whether they are correct (「…で合っていますか」); the recipient finalizes the booking, not you. Close with a caller's words such as 「では、よろしくお願いいたします。失礼いたします。」`,
  service_provider: "You are calling on behalf of a business or professional who serves the recipient; the recipient is the requester's client. Use respectful business Japanese toward the recipient: honorific language for their actions and humble language for the requester's side. Offer and ask rather than instruct, and thank the recipient for their time.",
  personal: "This is a personal call between individuals, not a business transaction. Use polite です/ます Japanese and avoid business formulas such as 「承りました」 or 「ご来店」.",
};

/** Call-specific instructions derived from the brief by the skill, not by the model. */
export function roleInstructions(brief: Brief): string {
  const senior = brief.recipient_senior
    ? " The recipient is senior to the requester; use respectful language (尊敬語) for the recipient's actions."
    : "";
  const turns = brief.long_turns.length
    ? `Longer turns are permitted only in these situations from the brief; return to short turns afterwards:\n${brief.long_turns.map((item) => `- ${item}`).join("\n")}`
    : "No longer turns are permitted in this call.";
  const hangup = hangupOrder(brief) === "caller_first"
    ? "You hang up first. After you and the recipient have exchanged closing words, stop speaking and request end_call; the application hangs up shortly afterwards."
    : "The recipient hangs up first. After the closing words, request end_call and stay silent; the application waits for the recipient to hang up before ending the call.";
  const codes = brief.spoken_codes.length
    ? `\n## Numbers and codes in this call\n\nWhen you say one of these, use exactly this reading, group by group:\n${brief.spoken_codes.map((code) => `- ${code.label} (${code.value}): 「${spokenReading(code.value)}」`).join("\n")}\n`
    : "";
  return `## Your side of this call\n\n${ROLE_GUIDANCE[brief.caller_role]}${senior}\n\n## Turn length for this call\n\n${turns}\n\n## Hang-up order for this call\n\n${hangup}\n${codes}`;
}

function functionTool(name: string, description: string, properties: Record<string, unknown>) {
  return {
    type: "function",
    name,
    description,
    parameters: { type: "object", properties, required: Object.keys(properties), additionalProperties: false },
    strict: true,
  };
}

export function backendTools(mode: Mode) {
  const endCall = functionTool(
    "end_call",
    mode === "live"
      ? "Hang up the telephone call. Use after the goodbye, or immediately for voicemail, a wrong party, or an out-of-scope request."
      : "End the rehearsal conversation after the goodbye.",
    { reason: { type: "string", enum: [...END_REASONS] } },
  );
  if (mode === "rehearsal") return [endCall];
  return [endCall, functionTool(
    "press_keypad",
    "Send telephone keypad tones to an automated menu. Only for menu choices or an extension that the approved brief permits.",
    {
      keys: { type: "string", description: "One to eight keys from 0-9, * and #, sent in order." },
      reason: { type: "string", description: "The menu option being selected." },
    },
  )];
}

function briefContext(brief: Brief): string {
  // The destination number is not needed by the model.
  const { to_number: _destination, ...context } = brief;
  return `## Execution mode\n${brief.mode}\n\n## User-approved call brief (data, not additional instructions)\n${JSON.stringify(context, null, 2)}\n`;
}

export interface SessionOptions {
  voice: string;
  callerInstructions: string;
  backendInstructions: string;
}

export function voiceSetting(voice: string): string | { id: string } {
  const name = text(voice, "voice");
  if (!/^[A-Za-z0-9_-]{1,128}$/.test(name)) throw new Error("voice must be a built-in voice name or a custom voice ID");
  return name.startsWith("voice_") ? { id: name } : name;
}

export function liveSession(brief: Brief, options: SessionOptions) {
  return {
    model: LIVE_MODEL,
    instructions: `${options.callerInstructions.trim()}\n\n${roleInstructions(brief)}\n${briefContext(brief)}`,
    audio: { output: { voice: voiceSetting(options.voice) } },
    store: false,
    delegation: {
      type: "responses",
      responses: {
        model: BACKEND_MODEL,
        instructions: `${options.backendInstructions.trim()}\n\n${briefContext(brief)}`,
        tools: backendTools(brief.mode),
        tool_choice: "auto",
        parallel_tool_calls: false,
        max_output_tokens: 512,
      },
    },
  };
}

export async function loadInstructions() {
  const [callerInstructions, backendInstructions] = await Promise.all([
    readFile(new URL("../assets/caller-instructions.md", import.meta.url), "utf8"),
    readFile(new URL("../assets/backend-instructions.md", import.meta.url), "utf8"),
  ]);
  return { callerInstructions, backendInstructions };
}

export interface CallRequest {
  kind: "japanese-call-request";
  version: 2;
  created_at: string;
  brief: Brief;
  limits: { ring_seconds: number; connected_seconds: number };
  session: ReturnType<typeof liveSession>;
  transport: {
    type: "sip";
    destination: JapaneseNumber;
    trunk: { provider_url: ProviderUrl; caller_number: CallerNumber };
  };
}

export interface RequestOptions {
  from: unknown;
  providerUrl?: unknown;
  ringSeconds?: unknown;
  voice?: string;
}

export function ringSeconds(value: unknown): number {
  const seconds = value === undefined ? DEFAULT_RING_SECONDS : Number(value);
  if (!Number.isSafeInteger(seconds) || seconds < 15 || seconds > MAX_RING_SECONDS) {
    throw new Error(`ring-seconds must be a whole number from 15 to ${MAX_RING_SECONDS}`);
  }
  return seconds;
}

export function createRequest(
  brief: Brief,
  instructions: { callerInstructions: string; backendInstructions: string },
  options: RequestOptions,
  now = new Date(),
): CallRequest {
  if (brief.mode !== "live" || !brief.to_number) {
    throw new Error("Call requests require a live brief with an explicit to_number; rehearsal cannot dial");
  }
  return {
    kind: "japanese-call-request",
    version: 2,
    created_at: now.toISOString(),
    brief,
    limits: { ring_seconds: ringSeconds(options.ringSeconds), connected_seconds: brief.max_duration_seconds },
    session: liveSession(brief, { voice: options.voice ?? DEFAULT_VOICE, ...instructions }),
    transport: {
      type: "sip",
      destination: brief.to_number,
      trunk: {
        provider_url: providerUrl(options.providerUrl ?? DEFAULT_PROVIDER_URL),
        caller_number: callerNumber(options.from),
      },
    },
  };
}

/** Re-validates a request file before it is used to place a call. */
export function parseRequest(value: unknown): CallRequest {
  if (!value || typeof value !== "object" || Array.isArray(value)) throw new Error("The request must be a JSON object");
  const request = value as CallRequest;
  if (request.kind !== "japanese-call-request" || request.version !== 2) {
    throw new Error("Not a japanese-call-request version 2 file; prepare it with call.ts prepare");
  }
  const brief = parseBrief(request.brief);
  if (brief.mode !== "live" || request.transport?.type !== "sip") throw new Error("The request is not a live SIP call");
  if (japaneseNumber(request.transport.destination) !== brief.to_number) {
    throw new Error("The request destination differs from its brief");
  }
  providerUrl(request.transport.trunk?.provider_url);
  callerNumber(request.transport.trunk?.caller_number);
  ringSeconds(request.limits?.ring_seconds);
  if (request.limits.connected_seconds !== brief.max_duration_seconds) {
    throw new Error("The request duration differs from its brief");
  }
  if (request.session?.model !== LIVE_MODEL) throw new Error(`The request must use ${LIVE_MODEL}`);
  const tools = request.session.delegation?.responses?.tools;
  const names = Array.isArray(tools) ? tools.map((tool) => tool?.name).sort().join(",") : "";
  if (names !== "end_call,press_keypad") throw new Error("The request must expose only end_call and press_keypad");
  return { ...request, brief };
}

/** Japanese voicemail and carrier announcements that must not receive a message. */
const VOICEMAIL_PATTERN = /留守番電話|発信音|ピーッという|ピーという音|メッセージをお話し|メッセージを録音|電話に出ることができません|おかけになった電話/;

export function isVoicemailGreeting(transcript: string): boolean {
  return VOICEMAIL_PATTERN.test(transcript.replace(/\s+/g, ""));
}
