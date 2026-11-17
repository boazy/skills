import { VOICE_THRESHOLD_DBFS, classifyReply } from "../scripts/controller.ts";

/** Duration of one level sample in the recorded timeline. */
export const FRAME_MS = 20;
/** Silences shorter than this belong to the same stretch of speech. */
const MERGE_GAP_MS = 300;
/** Voiced stretches shorter than this are clicks, not speech. */
const MIN_SEGMENT_MS = 100;
/** Recipient speech up to this length is a backchannel, not a turn. */
export const BACKCHANNEL_MAX_MS = 600;
/** A silence inside a caller turn at least this long is reported as a pause. */
export const PAUSE_REPORT_MS = 700;
/** The caller yielded if it stopped this soon after an interruption began. */
const YIELD_MS = 1_500;

export interface Segment {
  start: number;
  end: number;
}

/** Speech segments from per-frame RMS levels in dBFS. */
export function segments(levels: readonly number[]): Segment[] {
  const raw: Segment[] = [];
  levels.forEach((level, index) => {
    if (level <= VOICE_THRESHOLD_DBFS) return;
    const start = index * FRAME_MS;
    const last = raw.at(-1);
    if (last && start - last.end < MERGE_GAP_MS) last.end = start + FRAME_MS;
    else raw.push({ start, end: start + FRAME_MS });
  });
  return raw.filter((segment) => segment.end - segment.start >= MIN_SEGMENT_MS);
}

export interface TimedText {
  role: "recipient" | "assistant";
  text: string;
  /** Milliseconds on the GPT-Live session timeline. */
  start_ms: number;
}

export interface Timeline {
  caller: readonly number[];
  recipient: readonly number[];
  transcript: readonly TimedText[];
  hangup: { by: "caller" | "recipient" | "none"; at?: number; reason?: string };
  /** Recipient phrases the caller must not use, from the brief's caller_role. */
  forbiddenPhrases: readonly string[];
}

const overlaps = (segment: Segment, at: number) => segment.start <= at && at < segment.end;
const median = (values: number[]) => {
  if (!values.length) return null;
  const sorted = [...values].sort((a, b) => a - b);
  return sorted[Math.floor(sorted.length / 2)];
};

/** Groups the transcript into turns; recipient backchannels do not end a caller turn. */
export function assistantTurns(transcript: readonly TimedText[]): string[] {
  const turns: string[] = [];
  let current = "";
  let recipient = "";
  for (const entry of [...transcript].sort((a, b) => a.start_ms - b.start_ms)) {
    if (entry.role === "assistant") {
      if (recipient && classifyReply(recipient) === "substantive" && current) {
        turns.push(current);
        current = "";
      }
      recipient = "";
      current += entry.text;
    } else {
      recipient += entry.text;
    }
  }
  if (current) turns.push(current);
  return turns;
}

export function measure(timeline: Timeline) {
  const caller = segments(timeline.caller);
  const recipient = segments(timeline.recipient);
  const turns = recipient.filter((segment) => segment.end - segment.start > BACKCHANNEL_MAX_MS);

  const first = [...caller.map((s) => ({ who: "caller", ...s })), ...recipient.map((s) => ({ who: "recipient", ...s }))]
    .sort((a, b) => a.start - b.start)[0];
  const greeting = recipient.filter((segment) => caller[0] && segment.start < caller[0].start).at(-1);

  // Caller pauses: gaps between caller segments with no recipient turn starting inside.
  const pauses: { at: number; ms: number }[] = [];
  const callerTurns: Segment[] = [];
  caller.forEach((segment, index) => {
    const previous = caller[index - 1];
    const handoff = !previous || turns.some((turn) => turn.start >= previous.end - BACKCHANNEL_MAX_MS && turn.start < segment.start);
    if (handoff) callerTurns.push({ ...segment });
    else {
      callerTurns.at(-1)!.end = segment.end;
      const gap = segment.start - previous.end;
      if (gap >= PAUSE_REPORT_MS) pauses.push({ at: previous.end, ms: gap });
    }
  });

  // Response latency: recipient turn end to the caller's next speech.
  const latencies: { at: number; ms: number }[] = [];
  for (const turn of turns) {
    const next = caller.find((segment) => segment.start >= turn.start);
    const answered = next && !turns.some((other) => other.start > turn.start && other.start < next.start);
    if (answered && !caller.some((segment) => overlaps(segment, turn.start))) {
      latencies.push({ at: turn.end, ms: next.start - turn.end });
    }
  }

  // Caller started while a recipient turn was in progress.
  const talkOvers = caller.filter((segment) => turns.some((turn) => overlaps(turn, segment.start))).map((s) => s.start);

  // Interruptions: a recipient turn that starts while the caller is speaking.
  const interruptions = turns.flatMap((turn) => {
    const speaking = caller.find((segment) => overlaps(segment, turn.start));
    if (!speaking) return [];
    const stoppedAfter = speaking.end - turn.start;
    return [{ at: turn.start, caller_stopped_after_ms: stoppedAfter, yielded: stoppedAfter <= YIELD_MS }];
  });

  const lastSpeech = Math.max(caller.at(-1)?.end ?? 0, recipient.at(-1)?.end ?? 0);
  const recipientLast = recipient.at(-1);
  const hangupAt = timeline.hangup.at;

  const texts = assistantTurns(timeline.transcript);
  const questions = texts.map((text) => (text.match(/[かの][。？?]|[？?]/g) ?? []).length);
  const violations = timeline.forbiddenPhrases.flatMap((phrase) =>
    texts.filter((text) => text.includes(phrase)).map((text) => ({ phrase, turn: text })));

  const turnLengths = callerTurns.map((turn) => turn.end - turn.start);
  return {
    first_speaker: first?.who ?? "none",
    opening: caller[0]
      ? {
        caller_started_ms: caller[0].start,
        gap_after_greeting_ms: greeting ? caller[0].start - greeting.end : null,
        talked_over_greeting: greeting ? caller[0].start < greeting.end : false,
      }
      : null,
    response_latency_ms: { median: median(latencies.map((l) => l.ms)), max: Math.max(...latencies.map((l) => l.ms), 0), samples: latencies },
    caller_turn_ms: { median: median(turnLengths), max: Math.max(...turnLengths, 0), count: callerTurns.length },
    intra_turn_pauses: { count: pauses.length, max_ms: Math.max(...pauses.map((p) => p.ms), 0), samples: pauses },
    caller_talked_over_recipient_at_ms: talkOvers,
    interruptions,
    questions_per_turn: { max: Math.max(...questions, 0), turns_with_several: questions.filter((count) => count > 1).length },
    role_phrase_violations: violations,
    hangup: {
      ...timeline.hangup,
      ms_after_last_speech: hangupAt === undefined ? null : hangupAt - lastSpeech,
      caller_cut_off_recipient: timeline.hangup.by === "caller" && hangupAt !== undefined && !!recipientLast && hangupAt < recipientLast.end + FRAME_MS,
    },
  };
}

export type Metrics = ReturnType<typeof measure>;
