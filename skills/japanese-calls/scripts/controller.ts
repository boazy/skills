import {
  END_REASONS, KEYPAD_PATTERN, hangupOrder, isVoicemailGreeting, objectField, openingCue, stringField,
  type Brief, type EndReason, type HangupOrder, type LiveEvent,
} from "./live.ts";

export interface TranscriptEntry {
  role: "recipient" | "assistant";
  text: string;
  start_ms?: number;
  end_ms?: number;
}

function transcriptEntry(role: TranscriptEntry["role"], event: LiveEvent): TranscriptEntry {
  const time = (value: unknown) => (typeof value === "number" ? value : undefined);
  return { role, text: stringField(event.delta) ?? "", start_ms: time(event.start_ms), end_ms: time(event.end_ms) };
}

export interface ToolAction {
  name: string;
  status: "ending" | "sent" | "rejected" | "failed";
  detail?: string;
}

export interface ControllerActions {
  /** Sends a client event on the sideband connection. */
  send(event: Record<string, unknown>): void;
  /** Hangs up a SIP call or closes a rehearsal session. Must be idempotent. */
  end(reason: string): void;
  log(entry: Record<string, unknown>): void;
  transcript(entry: TranscriptEntry): void;
  /** Schedules a callback and returns a function that cancels it. */
  setTimer(milliseconds: number, callback: () => void): () => void;
  /** Monotonic milliseconds. */
  now(): number;
}

interface PendingKeys {
  callId: string;
  keys: string;
  outstanding: Set<string>;
  cancelTimer: () => void;
}

/** Turn-taking and hang-up timing, in milliseconds. */
export const TIMING = {
  /** Interval at which the controller re-evaluates silence. */
  tick: 100,
  /** Recipient silence that ends their greeting. */
  greetingSettle: 700,
  /** Silence after the call connects before the assistant says もしもし. */
  greetingFallback: 4_000,
  /** Opens even if the recipient never pauses, for example on a noisy line. */
  greetingLimit: 10_000,
  /** Assistant silence that ends its turn. */
  assistantQuiet: 600,
  /** Recipient silence that ends their utterance. */
  recipientQuiet: 600,
  /** Time allowed for detected speech to be transcribed before it is classified. */
  transcriptGrace: 1_500,
  /** Caller-first: pause after both sides' closing words before hanging up. */
  hangupAfterClosing: 1_000,
  /** Caller-first: silence after the assistant's goodbye with no reply from the recipient. */
  hangupWithoutReply: 5_000,
  /** Recipient-first: time to wait for the recipient to hang up after the last words. */
  recipientFirstWait: 8_000,
  /** Keypad confirmation allowance per key before reporting failure to the model. */
  dtmfConfirmation: 5_000,
} as const;

/** RMS level above which a PCM16 chunk counts as speech. */
export const VOICE_THRESHOLD_DBFS = -45;

/** RMS level of base64-encoded little-endian PCM16 audio, in dBFS. */
export function pcm16LevelDbfs(base64: string): number {
  const bytes = Buffer.from(base64, "base64");
  const samples = Math.floor(bytes.length / 2);
  if (samples === 0) return -Infinity;
  let sum = 0;
  for (let index = 0; index < samples; index++) {
    const sample = bytes.readInt16LE(index * 2) / 32_768;
    sum += sample * sample;
  }
  return 10 * Math.log10(sum / samples);
}

/** Acknowledgements and leave-taking phrases that do not continue the conversation. */
const CLOSING_PHRASES = [
  "どうもありがとうございました", "どうもありがとうございます", "お電話ありがとうございました", "ご連絡ありがとうございました",
  "ありがとうございました", "ありがとうございます", "よろしくお願いいたします", "よろしくお願い致します",
  "宜しくお願いいたします", "宜しくお願い致します", "よろしくお願いします", "宜しくお願いします",
  "お願いいたします", "お願い致します", "お願いします", "お待ちしております", "お待ちしています",
  "かしこまりました", "承知いたしました", "承知致しました", "承知しました", "承りました",
  "失礼いたします", "失礼致します", "失礼します", "失礼いたしました", "失礼致しました", "失礼しました",
  "さようなら", "こちらこそ", "それでは", "いえいえ", "はいはい", "はーい", "じゃあ", "どうも",
  "またね", "では", "はい", "ええ", "うん",
].sort((a, b) => b.length - a.length);

export type ReplyKind = "none" | "closing" | "substantive";

/** Leave-taking at the end of an utterance, for example 「それでは当日お待ちしております。失礼いたします。」 */
const LEAVE_TAKING_END = /(失礼(いた|致)?しま(す|した)|さようなら|ありがとうございました|お待ちして(お|い)ります)$/;
const QUESTION = /[?？]|か[。．]/;
const strip = (text: string) => text.replace(/[\s、。，．,.!！?？…・「」]/g, "");

/** Whether the words end with leave-taking, such as 「失礼いたします」, without asking anything. */
export function takesLeave(text: string): boolean {
  return !QUESTION.test(text) && LEAVE_TAKING_END.test(strip(text));
}

/**
 * Classifies recipient words: nothing, closing words, or something new that
 * needs an answer. Closing words are acknowledgements and leave-taking only, or
 * any utterance without a question that ends in leave-taking.
 */
export function classifyReply(text: string): ReplyKind {
  let rest = strip(text);
  if (!rest) return "none";
  if (takesLeave(text)) return "closing";
  while (rest) {
    const phrase = CLOSING_PHRASES.find((candidate) => rest.startsWith(candidate));
    if (!phrase) return "substantive";
    rest = rest.slice(phrase.length);
  }
  return "closing";
}

/** The assistant's turn ended with leave-taking words; past-tense 失礼しました is an apology. */
const FAREWELL_PATTERN = /失礼(いた|致)?します[。．!！\s]*$/;

type Phase = "waiting" | "greeting" | "conversation" | "closing" | "ended";

const CLOSING_NOTE = "The application hangs up according to the hang-up order. Stay silent. If the recipient raises something new, answer it and request end_call again when finished.";

/**
 * Applies the application's policy to GPT-Live sideband events. The model can
 * only request telephone actions through delegated function calls, so every
 * action is validated here before it reaches the carrier. Turn-taking at the
 * start and end of the call is deterministic: the recipient speaks first, and
 * the controller decides when to hang up from the brief's hang-up order.
 */
export class SessionController {
  answered = false;
  voicemailDetected = false;
  readonly toolActions: ToolAction[] = [];
  readonly hangupOrder: HangupOrder;
  #phase: Phase = "waiting";
  #connectedAt = 0;
  #recipientVoiceAt: number | undefined;
  #assistantVoiceAt: number | undefined;
  #recipientText = "";
  /** Recipient transcript joined into utterances; `end` is the arrival of the latest fragment. */
  #utterances: { end: number; text: string }[] = [];
  #assistantTurnText = "";
  /** When the assistant's current turn began; the closing reply is judged from here. */
  #assistantTurnStartedAt: number | undefined;
  #closing: {
    endReason: string; startedAt: number; since: number; recipientTookLeave: boolean; held: boolean;
    /** What the assistant said during closing, to tell an answer from a repeated goodbye. */
    assistantText: { at: number; text: string }[];
  } | undefined;
  #cancelTick = () => {};
  readonly #handledCalls = new Set<string>();
  readonly #pendingKeys = new Map<string, PendingKeys>();
  readonly #seenEvents = new Set<string>();

  constructor(
    private readonly brief: Brief,
    private readonly actions: ControllerActions,
  ) {
    this.hangupOrder = hangupOrder(brief);
  }

  get phase(): Phase {
    return this.#phase;
  }

  /** The recipient can hear the assistant; wait for their greeting before opening. */
  connected(): void {
    if (this.#phase !== "waiting") return;
    this.#phase = "greeting";
    this.#connectedAt = this.actions.now();
    this.actions.log({ type: "controller.awaiting_greeting" });
    this.#scheduleTick();
  }

  end(reason: string): void {
    if (this.#phase === "ended") return;
    this.#stop(reason);
    this.actions.end(reason);
  }

  /** Stops every timer; the caller decides whether the line still needs hanging up. */
  #stop(reason: string): void {
    this.#phase = "ended";
    this.#cancelTick();
    for (const pending of this.#pendingKeys.values()) pending.cancelTimer();
    this.#pendingKeys.clear();
    this.actions.log({ type: "controller.end", reason });
  }

  handle(event: LiveEvent): void {
    // The sideband can replay recent events after attachment.
    const eventId = stringField(event.event_id);
    if (eventId) {
      if (this.#seenEvents.has(eventId)) return;
      this.#seenEvents.add(eventId);
    }
    const error = objectField(event.error);
    switch (event.type) {
      case "transport.ringing":
        this.actions.log({ type: event.type });
        return;
      case "transport.answered":
        this.answered = true;
        this.actions.log({ type: event.type });
        this.connected();
        return;
      case "session.closed":
        // The line is already down, for example because the recipient hung up.
        if (this.#phase !== "ended") this.#stop("session_closed");
        return;
      case "transport.failed":
        this.actions.log({ type: event.type, error: event.error });
        this.end("transport_failed");
        return;
      case "transport.dtmf.received":
        this.actions.log({ type: event.type, key: event.event });
        return;
      case "transport.dtmf.sent":
        this.#confirmKey(event.client_event_id);
        return;
      case "session.input_audio.append":
        if (pcm16LevelDbfs(stringField(event.audio) ?? "") > VOICE_THRESHOLD_DBFS) this.#recipientVoiced();
        return;
      case "session.output_audio.delta":
        if (pcm16LevelDbfs(stringField(event.delta) ?? "") > VOICE_THRESHOLD_DBFS) this.#assistantVoiced();
        return;
      case "session.input_transcript.delta":
        this.#recipientSpeech(event);
        return;
      case "session.output_transcript.delta": {
        const entry = transcriptEntry("assistant", event);
        this.actions.transcript(entry);
        this.#assistantVoiced();
        this.#assistantTurnText += entry.text;
        this.#closing?.assistantText.push({ at: this.actions.now(), text: entry.text });
        return;
      }
      case "session.delegation.created":
        this.actions.log({ type: event.type, target: event.target, delegation_id: event.delegation_id });
        return;
      case "response.event":
        this.#responseEvent(objectField(event.event));
        return;
      case "error":
        this.actions.log({ type: event.type, error: event.error });
        this.#failKeys(error?.client_event_id, error?.message);
        return;
    }
  }

  #scheduleTick(): void {
    this.#cancelTick = this.actions.setTimer(TIMING.tick, () => this.#tick());
  }

  #tick(): void {
    const phase = this.#phase;
    if (phase === "ended") return;
    const now = this.actions.now();
    if (phase === "greeting") this.#greetingTick(now);
    else if (phase === "conversation") this.#conversationTick(now);
    else if (phase === "closing") this.#closingTick(now);
    // The phase handlers may have ended the call.
    if ((this.#phase as Phase) !== "ended") this.#scheduleTick();
  }

  #open(greeted: boolean): void {
    this.#phase = "conversation";
    this.actions.send({
      type: "session.commentary.append", event_id: "opening", delegation_id: null, content: openingCue(this.brief, greeted),
    });
    this.actions.log({ type: "controller.opening_requested", greeted });
  }

  #greetingTick(now: number): void {
    const heard = this.#recipientVoiceAt !== undefined && this.#recipientVoiceAt >= this.#connectedAt;
    if (heard && now - this.#recipientVoiceAt! >= TIMING.greetingSettle) this.#open(true);
    else if (!heard && now - this.#connectedAt >= TIMING.greetingFallback) this.#open(false);
    else if (now - this.#connectedAt >= TIMING.greetingLimit) this.#open(true);
  }

  #conversationTick(now: number): void {
    if (this.#assistantQuiet(now) && FAREWELL_PATTERN.test(this.#assistantTurnText)) {
      // The model said goodbye without requesting end_call.
      this.#beginClosing("farewell_detected");
    }
  }

  #assistantQuiet(now: number): boolean {
    return this.#assistantVoiceAt !== undefined && now - this.#assistantVoiceAt >= TIMING.assistantQuiet;
  }

  /** Recipient words in utterances still arriving after the given time. */
  #recipientTextAfter(time: number): string {
    return this.#utterances.filter((utterance) => utterance.end > time).map((utterance) => utterance.text).join("");
  }

  #beginClosing(endReason: string): void {
    if (this.#phase === "closing" || this.#phase === "ended") return;
    if (this.#phase !== "conversation") {
      // Nothing has been said to the recipient yet; there is no goodbye to wait for.
      this.end(endReason);
      return;
    }
    this.#phase = "closing";
    const since = this.#assistantTurnStartedAt ?? this.actions.now();
    // Leave-taking just before the farewell turn counts as the recipient's closing words.
    const before = this.#utterances.filter((utterance) => utterance.end <= since).at(-1);
    this.#closing = {
      endReason, startedAt: this.actions.now(), since, recipientTookLeave: !!before && takesLeave(before.text), held: false,
      assistantText: [],
    };
    this.actions.log({ type: "controller.closing", reason: endReason, hangup_order: this.hangupOrder });
  }

  #closingTick(now: number): void {
    const closing = this.#closing!;
    if (this.#assistantVoiceAt !== undefined && now - this.#assistantVoiceAt < TIMING.assistantQuiet) return;
    if (this.#recipientVoiceAt !== undefined && now - this.#recipientVoiceAt < TIMING.recipientQuiet) return;
    // Everything the recipient said since the farewell turn began, including speech that
    // overlapped the farewell, decides whether the call is really ending. The recipient's
    // latest words decide: a question followed by their goodbye still ends the call.
    const replies = this.#utterances.filter((utterance) => utterance.end > closing.since);
    const latest = replies.at(-1);
    const reply = classifyReply(replies.map((utterance) => utterance.text).join(""));
    if (reply === "substantive" && !(latest && takesLeave(latest.text))) {
      const answer = closing.assistantText.filter((entry) => entry.at > latest!.end);
      if (classifyReply(answer.map((entry) => entry.text).join("")) === "substantive") {
        // The assistant answered the new topic, so the conversation continues from that answer.
        this.#phase = "conversation";
        this.#closing = undefined;
        this.#assistantTurnText = answer.map((entry) => entry.text).join("");
        this.#assistantTurnStartedAt = answer[0].at;
        this.actions.log({ type: "controller.closing_cancelled" });
        return;
      }
      // Unanswered, or the assistant only repeated its goodbye: never hang up on it.
      if (!closing.held) this.actions.log({ type: "controller.closing_held" });
      closing.held = true;
      return;
    }
    const recipientSpokeLast = this.#recipientVoiceAt !== undefined && this.#recipientVoiceAt > (this.#assistantVoiceAt ?? -Infinity);
    if (reply === "none" && recipientSpokeLast && now - this.#recipientVoiceAt! < TIMING.transcriptGrace) return;
    // Leave-taking counts whether the recipient said it after the goodbye or just before it.
    // A bare acknowledgement such as はい is not a goodbye, so the caller keeps waiting.
    const closed = closing.recipientTookLeave || (!!latest && takesLeave(latest.text));
    const lastSound = Math.max(this.#assistantVoiceAt ?? -Infinity, this.#recipientVoiceAt ?? -Infinity, closing.startedAt);
    const wait = this.hangupOrder === "recipient_first"
      ? TIMING.recipientFirstWait
      : closed ? TIMING.hangupAfterClosing : TIMING.hangupWithoutReply;
    if (now - lastSound >= wait) this.end(closing.endReason);
  }

  #assistantVoiced(): void {
    const now = this.actions.now();
    const previous = this.#assistantVoiceAt ?? -Infinity;
    // The assistant resuming after the recipient spoke starts a new turn. Recipient speech
    // that overlaps the assistant does not. During closing the farewell turn stays fixed;
    // the closing tick decides from the assistant's words whether it answered something new.
    if (this.#phase !== "closing" && now - previous >= TIMING.assistantQuiet && this.#recipientTextAfter(previous)) {
      this.#assistantTurnText = "";
      this.#assistantTurnStartedAt = undefined;
    }
    this.#assistantTurnStartedAt ??= now;
    this.#assistantVoiceAt = now;
  }

  #recipientVoiced(): void {
    this.#recipientVoiceAt = this.actions.now();
  }

  #recipientSpeech(event: LiveEvent): void {
    const entry = transcriptEntry("recipient", event);
    this.actions.transcript(entry);
    this.#recipientVoiced();
    const now = this.actions.now();
    const last = this.#utterances.at(-1);
    if (last && now - last.end < TIMING.recipientQuiet) {
      last.text += entry.text;
      last.end = now;
    } else {
      this.#utterances.push({ end: now, text: entry.text });
      if (this.#utterances.length > 50) this.#utterances.shift();
    }
    this.#recipientText += entry.text;
    if (this.brief.mode === "live" && !this.voicemailDetected && isVoicemailGreeting(this.#recipientText)) {
      // Never leave a message, even if the model has not recognized the greeting yet.
      this.voicemailDetected = true;
      this.actions.log({ type: "controller.voicemail_detected" });
      this.end("voicemail_detected");
    }
  }

  #responseEvent(inner: LiveEvent | undefined): void {
    if (!inner) return;
    const item = objectField(inner.item);
    const response = objectField(inner.response);
    if (inner.type === "response.output_item.done" && item?.type === "function_call") {
      this.#functionCall(item);
    } else if (inner.type === "response.failed" || inner.type === "response.incomplete") {
      this.actions.log({ type: `backend.${inner.type}`, error: response?.error ?? response?.incomplete_details });
    }
  }

  #toolResult(callId: string, output: Record<string, unknown>, continueResponse: boolean): void {
    this.actions.send({
      type: "response.item.create",
      event_id: `result_${callId}`,
      item: { type: "function_call_output", call_id: callId, output: JSON.stringify(output) },
    });
    if (continueResponse) this.actions.send({ type: "response.create", event_id: `continue_${callId}` });
  }

  #reject(callId: string, name: string, detail: string): void {
    this.toolActions.push({ name, status: "rejected", detail });
    this.actions.log({ type: "controller.tool_rejected", name, detail });
    this.#toolResult(callId, { status: "rejected", error: detail }, true);
  }

  #functionCall(item: LiveEvent): void {
    const callId = stringField(item.call_id);
    if (!callId || this.#handledCalls.has(callId) || this.#phase === "ended") return;
    this.#handledCalls.add(callId);
    const name = stringField(item.name) ?? "";
    let args: Record<string, unknown>;
    try {
      const parsed: unknown = JSON.parse(stringField(item.arguments) ?? "{}");
      args = objectField(parsed) ?? {};
    } catch {
      this.#reject(callId, name, "arguments are not valid JSON");
      return;
    }
    if (name === "end_call") {
      const reason: EndReason = (END_REASONS as readonly unknown[]).includes(args.reason) ? args.reason as EndReason : "other";
      this.toolActions.push({ name, status: "ending", detail: reason });
      if (reason === "voicemail") {
        this.#toolResult(callId, { status: "ending" }, false);
        this.end("end_call:voicemail");
      } else {
        this.#toolResult(callId, { status: "closing", note: CLOSING_NOTE }, false);
        this.#beginClosing(`end_call:${reason}`);
      }
    } else if (name === "press_keypad") {
      this.#pressKeys(callId, args);
    } else {
      this.#reject(callId, name, "unknown tool");
    }
  }

  #pressKeys(callId: string, args: Record<string, unknown>): void {
    if (this.brief.mode !== "live") return this.#reject(callId, "press_keypad", "keypad tones are unavailable in rehearsal");
    if (!this.answered) return this.#reject(callId, "press_keypad", "the call has not been answered");
    const keys = typeof args.keys === "string" ? args.keys : "";
    if (!KEYPAD_PATTERN.test(keys)) return this.#reject(callId, "press_keypad", "keys must be 1-8 characters from 0-9, * and #");
    const outstanding = new Set<string>();
    [...keys].forEach((key, index) => {
      const eventId = `dtmf_${callId}_${index}`;
      outstanding.add(eventId);
      this.actions.send({ type: "transport.dtmf.send", event_id: eventId, event: key });
    });
    const cancelTimer = this.actions.setTimer(TIMING.dtmfConfirmation * keys.length, () => {
      this.#settleKeys(callId, "failed", "the carrier did not confirm every key");
    });
    this.#pendingKeys.set(callId, { callId, keys, outstanding, cancelTimer });
    this.actions.log({ type: "controller.keypad_sent", keys, reason: args.reason });
  }

  #pendingFor(eventId: unknown): PendingKeys | undefined {
    if (typeof eventId !== "string") return undefined;
    for (const pending of this.#pendingKeys.values()) {
      if (pending.outstanding.has(eventId)) return pending;
    }
    return undefined;
  }

  #confirmKey(eventId: unknown): void {
    const pending = this.#pendingFor(eventId);
    if (!pending) return;
    pending.outstanding.delete(eventId as string);
    if (pending.outstanding.size === 0) this.#settleKeys(pending.callId, "sent");
  }

  #failKeys(eventId: unknown, message: unknown): void {
    const pending = this.#pendingFor(eventId);
    if (pending) this.#settleKeys(pending.callId, "failed", String(message ?? "keypad tone rejected"));
  }

  #settleKeys(callId: string, status: "sent" | "failed", detail?: string): void {
    const pending = this.#pendingKeys.get(callId);
    if (!pending) return;
    this.#pendingKeys.delete(callId);
    pending.cancelTimer();
    this.toolActions.push({ name: "press_keypad", status, detail: detail ?? pending.keys });
    this.actions.log({ type: "controller.keypad_result", status, keys: pending.keys, detail });
    this.#toolResult(callId, status === "sent" ? { status, keys: pending.keys } : { status, error: detail }, true);
  }
}
