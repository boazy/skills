import { mkdir, writeFile } from "node:fs/promises";
import { join } from "node:path";
import { parseArgs } from "node:util";
import { SessionController, VOICE_THRESHOLD_DBFS, pcm16LevelDbfs } from "../scripts/controller.ts";
import {
  DEFAULT_VOICE, RECIPIENT_SIDE_PHRASES, liveSession, loadInstructions, objectField, parseBrief, stringField, voiceSetting,
  type Brief, type LiveEvent,
} from "../scripts/live.ts";
import { OPENAI_API, Recorder, authenticatedWebSocket, requireEnv, workDirectory } from "../scripts/runtime.ts";
import { judge, type Judgement } from "./judge.ts";
import { FRAME_MS, measure, type Metrics, type TimedText, type Timeline } from "./metrics.ts";
import {
  DEFAULT_RECIPIENT_LLM, DEFAULT_RECIPIENT_VOICE, createRecipientAgent, deleteRecipientAgent, signedUrl, synthesize,
  type RecipientAgentId, type RecipientScenario,
} from "./recipient.ts";

const usage = `Simulate a Japanese call without a telephone. GPT-Live runs the skill's
caller configuration and controller; an ElevenLabs agent plays the recipient.
Audio is bridged in real time at 16 kHz, so timing matches a call closely.

bun tools/harness.ts --scenario FILE --work DIR [--runs N] [--voice NAME]
    [--recipient-llm MODEL] [--no-judge]

Writes each run to DIR/run-N: recording.wav (left: caller, right: recipient),
transcript.txt, events.jsonl, metrics.json, and judge.json. With several runs,
DIR/summary.json compares them. Requires OPENAI_API_KEY and a logged-in
elevenlabs CLI. Every run is chargeable on both services.`;

const SAMPLE_RATE = 16_000;
const FRAME_BYTES = (SAMPLE_RATE / 1_000) * FRAME_MS * 2;
const SILENCE = new Uint8Array(FRAME_BYTES);
/** Caller silence that separates two caller turns for interruption scheduling. */
const TURN_GAP_MS = 1_000;
const CONNECT_TIMEOUT_MS = 20_000;
const FINALIZATION_MS = 10_000;

interface Interruption {
  /** Interrupt once the caller has spoken continuously for this long. */
  after_caller_speech_ms: number;
  text_ja: string;
  /** Caller turns to leave uninterrupted first; the default spares the opening. */
  skip_turns: number;
}

interface Scenario {
  title: string;
  brief: Brief;
  recipient: RecipientScenario;
  expectation: string;
  interruption?: Interruption;
}

function parseScenario(value: unknown): Scenario {
  const input = objectField(value);
  if (!input) throw new Error("The scenario must be a JSON object");
  const brief = parseBrief(input.brief, { simulated: true });
  if (brief.mode !== "live") throw new Error("Scenario briefs use live mode, without to_number");
  const recipient = objectField(input.recipient);
  if (typeof recipient?.greeting_ja !== "string" || !stringField(recipient.prompt)?.trim()) {
    throw new Error("recipient needs greeting_ja (may be empty) and prompt");
  }
  const expectation = stringField(input.expectation)?.trim();
  if (!expectation) throw new Error("expectation must describe the correct outcome");
  const interruption = objectField(input.interruption);
  return {
    title: brief.title,
    brief,
    recipient: {
      greeting_ja: recipient.greeting_ja,
      prompt: String(recipient.prompt),
      voice_id: stringField(recipient.voice_id),
    },
    expectation,
    interruption: interruption && {
      after_caller_speech_ms: Number(interruption.after_caller_speech_ms ?? 3_000),
      text_ja: stringField(interruption.text_ja) ?? "あ、すみません。",
      skip_turns: Number(interruption.skip_turns ?? 1),
    },
  };
}

/** Byte FIFO of PCM16 audio, read in whole frames. */
class PcmQueue {
  #chunks: Uint8Array[] = [];
  #offset = 0;
  #bytes = 0;

  get bytes(): number {
    return this.#bytes;
  }

  push(chunk: Uint8Array): void {
    if (!chunk.length) return;
    this.#chunks.push(chunk);
    this.#bytes += chunk.length;
  }

  clear(): void {
    this.#chunks = [];
    this.#offset = 0;
    this.#bytes = 0;
  }

  /** The next frame, padded with silence at the end of the audio, or undefined when empty. */
  take(): Uint8Array | undefined {
    if (!this.#bytes) return undefined;
    const frame = new Uint8Array(FRAME_BYTES);
    let filled = 0;
    while (filled < FRAME_BYTES && this.#chunks.length) {
      const chunk = this.#chunks[0];
      const count = Math.min(FRAME_BYTES - filled, chunk.length - this.#offset);
      frame.set(chunk.subarray(this.#offset, this.#offset + count), filled);
      filled += count;
      this.#offset += count;
      this.#bytes -= count;
      if (this.#offset === chunk.length) {
        this.#chunks.shift();
        this.#offset = 0;
      }
    }
    return frame;
  }
}

const base64 = (bytes: Uint8Array) => Buffer.from(bytes).toString("base64");
const decode = (text: unknown) => (typeof text === "string" ? new Uint8Array(Buffer.from(text, "base64")) : new Uint8Array());

/** A stereo 16 kHz PCM16 WAV file from two mono frame lists of equal length. */
function stereoWav(left: Uint8Array[], right: Uint8Array[]): Uint8Array {
  const samples = left.length * (FRAME_BYTES / 2);
  const out = Buffer.alloc(44 + samples * 4);
  out.write("RIFF", 0);
  out.writeUInt32LE(36 + samples * 4, 4);
  out.write("WAVEfmt ", 8);
  out.writeUInt32LE(16, 16);
  out.writeUInt16LE(1, 20);
  out.writeUInt16LE(2, 22);
  out.writeUInt32LE(SAMPLE_RATE, 24);
  out.writeUInt32LE(SAMPLE_RATE * 4, 28);
  out.writeUInt16LE(4, 32);
  out.writeUInt16LE(16, 34);
  out.write("data", 36);
  out.writeUInt32LE(samples * 4, 40);
  let position = 44;
  left.forEach((frame, index) => {
    const l = Buffer.from(frame.buffer, frame.byteOffset, frame.byteLength);
    const r = Buffer.from(right[index].buffer, right[index].byteOffset, right[index].byteLength);
    for (let offset = 0; offset < FRAME_BYTES; offset += 2) {
      out.writeInt16LE(l.readInt16LE(offset), position);
      out.writeInt16LE(r.readInt16LE(offset), position + 2);
      position += 4;
    }
  });
  return out;
}

function waitFor<T>(label: string, register: (resolve: (value: T) => void, reject: (error: Error) => void) => void): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    const timeout = setTimeout(() => reject(new Error(`Timed out waiting for ${label}`)), CONNECT_TIMEOUT_MS);
    register((value) => { clearTimeout(timeout); resolve(value); }, (error) => { clearTimeout(timeout); reject(error); });
  });
}

interface RunOptions {
  apiKey: string;
  voice: string;
  instructions: Awaited<ReturnType<typeof loadInstructions>>;
  interruptionAudio?: Uint8Array;
  judge: boolean;
}

interface RunResult {
  metrics: Metrics;
  judgement?: Judgement;
  usage_seconds?: unknown;
}

async function runOnce(scenario: Scenario, agent: RecipientAgentId, work: string, options: RunOptions): Promise<RunResult> {
  const { brief } = scenario;
  const recorder = new Recorder(work, [options.apiKey]);
  const transcript: TimedText[] = [];
  const base = liveSession(brief, { voice: options.voice, ...options.instructions });
  const session = { ...base, audio: { format: { type: "audio/pcm", rate: SAMPLE_RATE }, output: { voice: voiceSetting(options.voice) } } };

  // GPT-Live over its primary WebSocket, with the same session configuration as a call.
  const gpt = authenticatedWebSocket(`${OPENAI_API.replace("https", "wss")}/live/sessions`, options.apiKey);
  const callerQueue = new PcmQueue();
  const recipientQueue = new PcmQueue();
  const injection = new PcmQueue();
  let closedEvent: LiveEvent | undefined;
  let outputStarted = false;
  let deliveryGapStart: number | undefined;
  const deliveryGaps: { at: number; ms: number }[] = [];
  let sessionClosed: (() => void) | undefined;
  const closedPromise = new Promise<void>((resolve) => { sessionClosed = resolve; });
  let controller: SessionController | undefined;
  let eleven: WebSocket | undefined;
  let limit: ReturnType<typeof setTimeout> | undefined;
  let startedResolve: ((id: string) => void) | undefined;
  let startedReject: ((error: Error) => void) | undefined;
  let metadataResolve: (() => void) | undefined;
  let metadataReject: ((error: Error) => void) | undefined;
  const sendGpt = (event: Record<string, unknown>) => {
    if (gpt.readyState === WebSocket.OPEN) gpt.send(JSON.stringify(event));
  };

  gpt.addEventListener("open", () => sendGpt({ type: "session.start", event_id: "start", session }));
  gpt.addEventListener("message", (message) => {
    let event: LiveEvent;
    try {
      event = objectField(JSON.parse(String(message.data))) ?? {};
    } catch {
      return;
    }
    if (event.type === "session.started") startedResolve?.(String(objectField(event.session)?.id ?? ""));
    else if (event.type === "session.output_audio.delta") {
      outputStarted = true;
      callerQueue.push(decode(event.delta));
    } else if (event.type === "session.closed") {
      closedEvent = event;
      sessionClosed?.();
    } else if (event.type === "error") {
      recorder.log({ type: "gpt.error", error: event.error });
      startedReject?.(new Error(`GPT-Live error: ${JSON.stringify(event.error)}`));
    }
    controller?.handle(event);
  });
  gpt.addEventListener("close", () => {
    startedReject?.(new Error("GPT-Live closed the connection before the session started"));
    sessionClosed?.();
  });

  let sessionId = "";
  let gptStartedAt = 0;
  let t0 = 0;
  let frame = 0;
  let hangup: Timeline["hangup"] = { by: "none" };
  let injectedAt: number | undefined;
  const callerFrames: Uint8Array[] = [];
  const recipientFrames: Uint8Array[] = [];
  const callerLevels: number[] = [];
  const recipientLevels: number[] = [];

  try {
    sessionId = await waitFor<string>("session.started", (resolve, reject) => { startedResolve = resolve; startedReject = reject; });
    gptStartedAt = performance.now();
    recorder.log({ type: "harness.gpt_started", session_id: sessionId });

    // The simulated recipient over an authenticated ElevenLabs conversation.
    const recipient = new WebSocket(await signedUrl(agent));
    eleven = recipient;
    let recipientClosed = false;
    recipient.addEventListener("message", (message) => {
      let event: LiveEvent;
      try {
        event = objectField(JSON.parse(String(message.data))) ?? {};
      } catch {
        return;
      }
      switch (event.type) {
        case "conversation_initiation_metadata": {
          const metadata = objectField(event.conversation_initiation_metadata_event);
          recorder.log({ type: "recipient.started", conversation_id: metadata?.conversation_id });
          if (metadata?.agent_output_audio_format !== "pcm_16000" || metadata?.user_input_audio_format !== "pcm_16000") {
            recorder.log({ type: "harness.error", error: "ElevenLabs audio formats are not pcm_16000", metadata });
          }
          metadataResolve?.();
          return;
        }
        case "audio":
          recipientQueue.push(decode(objectField(event.audio_event)?.audio_base_64));
          return;
        case "interruption":
          recipientQueue.clear();
          recorder.log({ type: "recipient.interrupted_by_caller" });
          return;
        case "ping":
          recipient.send(JSON.stringify({ type: "pong", event_id: objectField(event.ping_event)?.event_id }));
          return;
        case "agent_response":
          recorder.log({ type: "recipient.said", text: objectField(event.agent_response_event)?.agent_response });
          return;
        case "user_transcript":
          recorder.log({ type: "recipient.heard", text: objectField(event.user_transcription_event)?.user_transcript });
          return;
        case "agent_tool_response":
          recorder.log({ type: "recipient.tool", tool: objectField(event.agent_tool_response)?.tool_name });
          return;
      }
    });
    recipient.addEventListener("close", (event) => {
      recipientClosed = true;
      recorder.log({ type: "recipient.closed", code: event.code });
      metadataReject?.(new Error(`ElevenLabs closed the conversation before it started (${event.code})`));
    });
    await waitFor<void>("the ElevenLabs conversation", (resolve, reject) => { metadataResolve = resolve; metadataReject = reject; });

    // One shared clock forwards 20 ms frames in both directions, as a phone line would.
    t0 = performance.now();
    const elapsed = () => performance.now() - t0;
    let callerHangup: Timeline["hangup"] | undefined;
    const active = new SessionController(brief, {
      send: sendGpt,
      end: (reason) => { callerHangup ??= { by: "caller", at: elapsed(), reason }; },
      log: (entry) => recorder.log({ ms: Math.round(elapsed()), ...entry }),
      transcript: (entry) => {
        recorder.transcript(entry);
        if (entry.start_ms !== undefined) transcript.push({ role: entry.role, text: entry.text, start_ms: entry.start_ms });
      },
      setTimer: (milliseconds, callback) => {
        const handle = setTimeout(callback, milliseconds);
        return () => clearTimeout(handle);
      },
      now: elapsed,
    });
    controller = active;
    // Answering the phone: the controller now waits for the recipient's greeting.
    active.answered = true;
    active.connected();
    limit = setTimeout(() => active.end("duration_limit"), brief.max_duration_seconds * 1_000);

    let callerRunStart: number | undefined;
    let callerLastVoice = -Infinity;
    let callerTurns = 0;
    while (!callerHangup && !closedEvent && gpt.readyState === WebSocket.OPEN) {
      const now = frame * FRAME_MS;
      const toCaller = injection.take() ?? recipientQueue.take() ?? SILENCE;
      const fromCaller = callerQueue.take();
      const toRecipient = fromCaller ?? SILENCE;
      // GPT-Live streams audio, including silence, at about real time with no lead. An empty
      // queue after output has started means delivery fell behind; record how long.
      if (fromCaller && deliveryGapStart !== undefined) {
        if (now - deliveryGapStart >= 100) deliveryGaps.push({ at: deliveryGapStart, ms: now - deliveryGapStart });
        deliveryGapStart = undefined;
      } else if (!fromCaller && outputStarted && deliveryGapStart === undefined) {
        deliveryGapStart = now;
      }
      const audio = base64(toCaller);
      sendGpt({ type: "session.input_audio.append", audio });
      // The SIP sideband reflects input audio to the controller; do the same here.
      active.handle({ type: "session.input_audio.append", audio });
      if (recipient.readyState === WebSocket.OPEN) recipient.send(JSON.stringify({ user_audio_chunk: base64(toRecipient) }));
      callerFrames.push(toRecipient);
      recipientFrames.push(toCaller);
      const callerLevel = pcm16LevelDbfs(base64(toRecipient));
      callerLevels.push(callerLevel);
      recipientLevels.push(pcm16LevelDbfs(audio));

      // Optional scripted interruption of a long caller turn.
      if (callerLevel > VOICE_THRESHOLD_DBFS) {
        if (now - callerLastVoice >= TURN_GAP_MS) {
          callerTurns += 1;
          callerRunStart = now;
        }
        callerLastVoice = now;
        const plan = scenario.interruption;
        if (plan && options.interruptionAudio && injectedAt === undefined && callerTurns > plan.skip_turns
          && callerRunStart !== undefined && now - callerRunStart >= plan.after_caller_speech_ms) {
          injectedAt = now;
          injection.push(options.interruptionAudio);
          if (recipient.readyState === WebSocket.OPEN) {
            recipient.send(JSON.stringify({
              type: "contextual_update",
              text: `You just interrupted the caller by saying 「${plan.text_ja}」. Let them respond, then continue the conversation naturally.`,
            }));
          }
          recorder.log({ type: "harness.interrupted_caller", ms: now, text: plan.text_ja });
        }
      }

      if (recipientClosed && recipientQueue.bytes === 0 && injection.bytes === 0) {
        hangup = { by: "recipient", at: now };
        break;
      }
      frame += 1;
      const wait = t0 + frame * FRAME_MS - performance.now();
      if (wait > 0) await Bun.sleep(wait);
    }
    if (callerHangup) hangup = callerHangup;
    recorder.log({ type: "harness.hangup", ...hangup });
    active.end(hangup.by === "recipient" ? "recipient_hung_up" : "session_closed");
  } finally {
    // Runs on every exit, including failures before the conversation starts, so that
    // no billed session, socket, or timer outlives the run.
    clearTimeout(limit);
    controller?.end("harness_shutdown");
    if (eleven && eleven.readyState <= WebSocket.OPEN) eleven.close(1000, "harness finished");
    if (gpt.readyState === WebSocket.OPEN && !closedEvent) {
      sendGpt({ type: "session.close", event_id: "harness_close" });
      await Promise.race([closedPromise, Bun.sleep(FINALIZATION_MS)]);
    }
    if (gpt.readyState <= WebSocket.OPEN) gpt.close();
    recorder.log({ type: "harness.cleanup", session_id: sessionId || null, session_closed_confirmed: !!closedEvent });
  }

  const metrics = measure({
    caller: callerLevels,
    recipient: recipientLevels,
    transcript,
    hangup,
    forbiddenPhrases: RECIPIENT_SIDE_PHRASES[brief.caller_role],
  });
  const result: RunResult = { metrics, usage_seconds: objectField(closedEvent?.usage)?.seconds };
  if (injectedAt !== undefined) {
    const measured = metrics.interruptions.find((item) => Math.abs(item.at - injectedAt!) <= 200);
    recorder.log({ type: "harness.interruption_result", ms: injectedAt, measured: measured ?? null });
  }
  await writeFile(join(work, "recording.wav"), stereoWav(callerFrames, recipientFrames), { mode: 0o600 });
  await writeFile(join(work, "metrics.json"), `${JSON.stringify(metrics, null, 2)}\n`, { mode: 0o600 });
  await recorder.finish({
    scenario: scenario.title, session_id: sessionId, gpt_timeline_offset_ms: Math.round(t0 - gptStartedAt),
    duration_ms: frame * FRAME_MS, usage_seconds: result.usage_seconds, hangup,
    output_delivery_gaps: deliveryGaps,
    tool_actions: controller?.toolActions ?? [], interruption_at_ms: injectedAt ?? null,
  });
  if (options.judge) {
    try {
      result.judgement = await judge(options.apiKey, brief, scenario.expectation, recorder.readableTranscript());
      await writeFile(join(work, "judge.json"), `${JSON.stringify(result.judgement, null, 2)}\n`, { mode: 0o600 });
    } catch (error) {
      recorder.log({ type: "harness.judge_error", error: error instanceof Error ? error.message : String(error) });
    }
  }
  return result;
}

/** The figures to compare between prompt versions, one row per run. */
function summaryRow(result: RunResult) {
  const { metrics, judgement } = result;
  const score = (name: string) => objectField(objectField(judgement)?.[name])?.score ?? null;
  return {
    first_speaker: metrics.first_speaker,
    gap_after_greeting_ms: metrics.opening?.gap_after_greeting_ms ?? null,
    median_response_ms: metrics.response_latency_ms.median,
    max_turn_ms: metrics.caller_turn_ms.max,
    pauses_over_700ms: metrics.intra_turn_pauses.count,
    max_pause_ms: metrics.intra_turn_pauses.max_ms,
    caller_talk_overs: metrics.caller_talked_over_recipient_at_ms.length,
    interruptions_yielded: metrics.interruptions.filter((item) => item.yielded).length,
    interruptions: metrics.interruptions.length,
    turns_with_several_questions: metrics.questions_per_turn.turns_with_several,
    role_phrase_violations: metrics.role_phrase_violations.length,
    hangup_by: metrics.hangup.by,
    hangup_ms_after_speech: metrics.hangup.ms_after_last_speech,
    cut_off_recipient: metrics.hangup.caller_cut_off_recipient,
    outcome_ok: objectField(objectField(judgement)?.outcome)?.matches_expectation ?? null,
    caller_side: score("caller_side"),
    turn_discipline: score("turn_discipline"),
    naturalness: score("naturalness"),
    closing: score("closing"),
    usage_seconds: result.usage_seconds ?? null,
  };
}

async function main() {
  const { values } = parseArgs({
    options: {
      scenario: { type: "string" },
      work: { type: "string" },
      runs: { type: "string" },
      voice: { type: "string" },
      "recipient-llm": { type: "string" },
      "no-judge": { type: "boolean" },
      help: { type: "boolean", short: "h" },
    },
    strict: true,
  });
  if (values.help) { console.log(usage); return; }
  if (!values.scenario) throw new Error(usage);
  const scenario = parseScenario(JSON.parse(await Bun.file(values.scenario).text()));
  const work = await workDirectory(values.work);
  const runs = Number(values.runs ?? 1);
  if (!Number.isSafeInteger(runs) || runs < 1 || runs > 10) throw new Error("--runs must be from 1 to 10");
  const apiKey = requireEnv("OPENAI_API_KEY");
  const voice = values.voice ?? DEFAULT_VOICE;
  voiceSetting(voice);
  const options: RunOptions = { apiKey, voice, instructions: await loadInstructions(), judge: !values["no-judge"] };
  if (scenario.interruption) {
    options.interruptionAudio = await synthesize(
      scenario.interruption.text_ja, scenario.recipient.voice_id ?? DEFAULT_RECIPIENT_VOICE, join(work, "interruption.pcm"),
    );
  }

  const agent = await createRecipientAgent(scenario.brief, scenario.recipient, values["recipient-llm"] ?? DEFAULT_RECIPIENT_LLM);
  const rows: Record<string, unknown>[] = [];
  try {
    for (let run = 1; run <= runs; run++) {
      const directory = join(work, `run-${run}`);
      await mkdir(directory, { recursive: true, mode: 0o700 });
      const result = await runOnce(scenario, agent, directory, options);
      const row = { run, ...summaryRow(result) };
      rows.push(row);
      console.log(JSON.stringify({ type: "harness.run", ...row }));
    }
  } finally {
    await deleteRecipientAgent(agent).catch((error) => console.error(`Could not delete recipient agent ${agent}: ${error}`));
  }
  await writeFile(join(work, "summary.json"), `${JSON.stringify({ scenario: scenario.title, runs: rows }, null, 2)}\n`, { mode: 0o600 });
}

if (import.meta.main) {
  main().catch((error) => {
    console.error(error instanceof Error ? error.message : String(error));
    process.exitCode = 1;
  });
}
