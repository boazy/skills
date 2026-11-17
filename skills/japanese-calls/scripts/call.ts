import { createHash } from "node:crypto";
import { readFile, writeFile } from "node:fs/promises";
import { join } from "node:path";
import { parseArgs } from "node:util";
import { SessionController } from "./controller.ts";
import {
  BACKEND_MODEL, createRequest, liveSessionId, loadInstructions, objectField, parseRequest, readBrief, stringField,
  type CallRequest, type LiveSessionId,
} from "./live.ts";
import {
  OPENAI_API, Recorder, attachSideband, authenticatedWebSocket, hangup, requireEnv, startHangupGuard,
  terminationConfirmed, timer, workDirectory, type Sideband,
} from "./runtime.ts";

const usage = `Place one approved Japanese call with GPT-Live through a SIP trunk.

bun scripts/call.ts prepare --brief FILE --from-number E164 --out FILE
    [--voice NAME] [--ring-seconds N] [--provider-url sips:HOST[:PORT]]
bun scripts/call.ts check --request FILE
bun scripts/call.ts place --request FILE --work DIR

prepare  Validate a live brief and write the call request. No network requests.
check    Start and close a silent GPT-Live session with the request's
         configuration. Verifies credentials and session settings; places no call.
place    Dial the request's destination. Chargeable. Each request file can be
         placed only once; there is no automatic retry.

Environment for check and place: OPENAI_API_KEY, TELNYX_SIP_USERNAME,
TELNYX_SIP_PASSWORD. Supply them from a secret manager, never as arguments.
A prepared request is NOT authorization to call.`;

/** Margin after the ringing and connected limits before the detached guard hangs up. */
const GUARD_MARGIN_SECONDS = 30;
/** Time to wait for session.closed after asking GPT-Live to end the session. */
const FINALIZATION_MS = 15_000;

function sha256(bytes: string | Uint8Array): string {
  return createHash("sha256").update(bytes).digest("hex");
}

async function readRequest(path: string | undefined): Promise<{ request: CallRequest; bytes: string }> {
  if (!path) throw new Error("--request is required");
  const bytes = await readFile(path, "utf8");
  return { request: parseRequest(JSON.parse(bytes)), bytes };
}

function receipt(request: CallRequest, extra: Record<string, unknown>) {
  const voice = request.session.audio.output.voice;
  return {
    ...extra,
    title: request.brief.title,
    recipient: request.brief.recipient,
    from_number: request.transport.trunk.caller_number,
    to_number: request.transport.destination,
    ring_seconds: request.limits.ring_seconds,
    connected_seconds: request.limits.connected_seconds,
    voice: typeof voice === "string" ? voice : voice.id,
    model: request.session.model,
    backend_model: BACKEND_MODEL,
    provider_url: request.transport.trunk.provider_url,
  };
}

async function prepare(values: Record<string, string | undefined>) {
  if (!values.brief || !values.out) throw new Error("prepare requires --brief and --out");
  const request = createRequest(await readBrief(values.brief), await loadInstructions(), {
    from: values["from-number"],
    providerUrl: values["provider-url"],
    ringSeconds: values["ring-seconds"],
    voice: values.voice,
  });
  const bytes = `${JSON.stringify(request, null, 2)}\n`;
  await writeFile(values.out, bytes, { flag: "wx", mode: 0o600 });
  console.log(JSON.stringify(receipt(request, { written: values.out, sha256: sha256(bytes), network_requests: 0 }), null, 2));
}

/** Starts the request's session over WebSocket without audio, then closes it. */
async function check(values: Record<string, string | undefined>) {
  const { request } = await readRequest(values.request);
  const apiKey = requireEnv("OPENAI_API_KEY");
  requireEnv("TELNYX_SIP_USERNAME");
  requireEnv("TELNYX_SIP_PASSWORD");
  const errors: unknown[] = [];
  const { promise, resolve } = Promise.withResolvers<{ started: boolean; closed: boolean; reason?: string }>();
  let started = false;
  const socket = authenticatedWebSocket(`${OPENAI_API.replace("https", "wss")}/live/sessions`, apiKey);
  const giveUp = setTimeout(() => { socket.close(); resolve({ started, closed: false }); }, 20_000);
  socket.addEventListener("open", () => {
    socket.send(JSON.stringify({ type: "session.start", event_id: "check_start", session: request.session }));
  });
  socket.addEventListener("message", (message) => {
    const event = objectField(JSON.parse(String(message.data))) ?? {};
    if (event.type === "session.started") {
      started = true;
      // Responses settings are validated asynchronously after startup.
      setTimeout(() => socket.send(JSON.stringify({ type: "session.close", event_id: "check_close" })), 3_000);
    } else if (event.type === "error") {
      errors.push(event.error);
      if (!started) socket.close();
    } else if (event.type === "session.closed") {
      clearTimeout(giveUp);
      socket.close();
      resolve({ started, closed: true, reason: stringField(event.reason) });
    }
  });
  socket.addEventListener("close", () => {
    clearTimeout(giveUp);
    resolve({ started, closed: false });
  });
  const outcome = await promise;
  const ok = outcome.started && outcome.closed && errors.length === 0;
  console.log(JSON.stringify(receipt(request, { check: ok ? "passed" : "failed", ...outcome, errors, phone_calls: 0 }), null, 2));
  if (!ok) process.exitCode = 1;
}

async function place(values: Record<string, string | undefined>) {
  const { request, bytes } = await readRequest(values.request);
  const work = await workDirectory(values.work);
  const apiKey = requireEnv("OPENAI_API_KEY");
  const username = requireEnv("TELNYX_SIP_USERNAME");
  const password = requireEnv("TELNYX_SIP_PASSWORD");
  // A request is single-use: a lost response must be reconciled, not redialed.
  await writeFile(`${values.request}.placed`, `${new Date().toISOString()}\n`, { flag: "wx", mode: 0o600 }).catch(() => {
    throw new Error("This request was already used to place a call. Reconcile that call before preparing a new, separately approved request.");
  });
  const recorder = new Recorder(work, [apiKey, username, password]);
  const result: Record<string, unknown> = receipt(request, { request_sha256: sha256(bytes), work, placed: true });
  const createdAt = Date.now();
  result.started_at = new Date(createdAt).toISOString();
  recorder.log({ type: "controller.create_request", to: request.transport.destination, from: request.transport.trunk.caller_number });

  let response: Response;
  try {
    response = await fetch(`${OPENAI_API}/live/sessions`, {
      method: "POST",
      headers: { Authorization: `Bearer ${apiKey}`, "Content-Type": "application/json" },
      body: JSON.stringify({
        session: request.session,
        transport: { ...request.transport, trunk: { ...request.transport.trunk, auth: { type: "digest", username, password } } },
      }),
      signal: AbortSignal.timeout(60_000),
    });
  } catch (error) {
    result.outcome = "uncertain";
    const message = `Session creation did not return (${error instanceof Error ? error.name : "unknown"}). A call may exist; check OpenAI usage and Telnyx call records. Do not retry.`;
    result.error = message;
    await recorder.finish(result);
    throw new Error(message);
  }
  const body = objectField(await response.json().catch(() => undefined)) ?? {};
  if (!response.ok) {
    result.outcome = "rejected";
    result.status = response.status;
    result.error = body.error ?? body;
    recorder.log({ type: "controller.create_rejected", status: response.status, error: result.error });
    await recorder.finish(result);
    throw new Error(`GPT-Live rejected the call (HTTP ${response.status}); no automatic retry`);
  }
  const sessionId: LiveSessionId = liveSessionId(objectField(body.session)?.id);
  result.session_id = sessionId;
  recorder.log({ type: "controller.session_created", session_id: sessionId });

  const absoluteDeadline = createdAt + (request.limits.ring_seconds + request.limits.connected_seconds + GUARD_MARGIN_SECONDS) * 1_000;
  const guard = startHangupGuard(apiKey, sessionId, absoluteDeadline, join(work, "events.jsonl"));
  const { promise: done, resolve: finished } = Promise.withResolvers<boolean>();
  let closed = false;
  let hungUp = false;
  let hangupStatus: number | undefined;
  let hangupAttempt: Promise<void> = Promise.resolve();
  let cancelConnected = () => {};
  let cancelFinalization = () => {};
  let sideband: Sideband | undefined;

  const controller = new SessionController(request.brief, {
    send: (event) => { sideband?.send(event); },
    end(reason) {
      if (hungUp || closed) return;
      hungUp = true;
      result.end_reason = reason;
      hangupAttempt = hangup(apiKey, sessionId)
        .then((status) => { hangupStatus = status; recorder.log({ type: "controller.hangup", status }); })
        .catch((error) => recorder.log({ type: "controller.hangup_error", error: error instanceof Error ? error.name : "unknown" }));
      cancelFinalization = timer(FINALIZATION_MS, () => {
        sideband?.send({ type: "session.close", event_id: "close_after_hangup" });
        cancelFinalization = timer(FINALIZATION_MS, () => finished(false));
      });
    },
    log: (entry) => recorder.log(entry),
    transcript: (entry) => recorder.transcript(entry),
    setTimer: timer,
    now: () => performance.now(),
  });
  const cancelRinging = timer(request.limits.ring_seconds * 1_000, () => {
    if (!controller.answered) controller.end("ring_timeout");
  });

  sideband = attachSideband(apiKey, sessionId, {
    onEvent(event) {
      controller.handle(event);
      if (event.type === "transport.answered" && !result.answered_at) {
        cancelRinging();
        result.answered_at = new Date().toISOString();
        cancelConnected = timer(request.limits.connected_seconds * 1_000, () => controller.end("duration_limit"));
      } else if (event.type === "session.closed") {
        closed = true;
        result.close_reason = event.reason;
        result.usage = event.usage;
        finished(true);
      }
    },
    onClosed(code) {
      if (closed) return;
      recorder.log({ type: "controller.sideband_closed", code });
      // Without the control channel, the call must not continue unsupervised.
      controller.end("sideband_closed");
      cancelFinalization();
      cancelFinalization = timer(5_000, () => finished(false));
    },
  });
  const interrupt = () => controller.end("operator_interrupt");
  process.on("SIGINT", interrupt);
  process.on("SIGTERM", interrupt);

  const confirmed = await done;
  cancelRinging();
  cancelConnected();
  cancelFinalization();
  await hangupAttempt;
  if (terminationConfirmed(closed, hangupStatus)) {
    guard.cancel();
  } else {
    // The call may still be connected; only the detached guard can end it now.
    guard.release();
    result.guard = `armed until ${new Date(absoluteDeadline).toISOString()}`;
    recorder.log({ type: "controller.guard_left_armed", deadline: new Date(absoluteDeadline).toISOString() });
  }
  sideband.close();
  process.off("SIGINT", interrupt);
  process.off("SIGTERM", interrupt);
  result.ended_at = new Date().toISOString();
  result.answered = controller.answered;
  result.voicemail_detected = controller.voicemailDetected;
  result.tool_actions = controller.toolActions;
  result.finalization_confirmed = confirmed;
  result.outcome = confirmed ? "closed" : "unconfirmed";
  await recorder.finish(result);
  console.log(JSON.stringify({ type: "controller.result", ...result }));
  if (!confirmed) process.exitCode = 1;
}

async function main() {
  const { values, positionals } = parseArgs({
    args: process.argv.slice(2), allowPositionals: true, strict: true,
    options: {
      help: { type: "boolean" }, brief: { type: "string" }, out: { type: "string" },
      "from-number": { type: "string" }, voice: { type: "string" }, "ring-seconds": { type: "string" },
      "provider-url": { type: "string" }, request: { type: "string" }, work: { type: "string" },
    },
  });
  if (values.help) { console.log(usage); return; }
  const [command] = positionals;
  if (positionals.length !== 1) throw new Error(usage);
  if (command === "prepare") return prepare(values as Record<string, string | undefined>);
  if (command === "check") return check(values as Record<string, string | undefined>);
  if (command === "place") return place(values as Record<string, string | undefined>);
  throw new Error(usage);
}

if (import.meta.main) {
  main().catch((error) => {
    console.error(error instanceof Error ? error.message : String(error));
    process.exitCode = 1;
  });
}
