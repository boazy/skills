import { readFile } from "node:fs/promises";
import { parseArgs } from "node:util";
import { SessionController } from "./controller.ts";
import {
  DEFAULT_VOICE, liveSession, liveSessionId, loadInstructions, objectField, readBrief, stringField,
  type LiveSessionId,
} from "./live.ts";
import { OPENAI_API, Recorder, attachSideband, requireEnv, timer, workDirectory, type Sideband } from "./runtime.ts";

const usage = `Rehearse a fictional call in a local browser voice session. No telephone call.

bun scripts/rehearse.ts --brief FILE --work DIR [--port 3000] [--voice NAME]

Open the printed http://127.0.0.1 address, select Start, and play the recipient.
The server allows one chargeable GPT-Live session, then exits. Requires
OPENAI_API_KEY in the environment.`;

const FINALIZATION_MS = 15_000;

async function main() {
  const { values } = parseArgs({
    args: process.argv.slice(2), strict: true,
    options: {
      help: { type: "boolean" }, brief: { type: "string" }, work: { type: "string" },
      port: { type: "string" }, voice: { type: "string" },
    },
  });
  if (values.help) { console.log(usage); return; }
  if (!values.brief) throw new Error(usage);
  const brief = await readBrief(values.brief);
  if (brief.mode !== "rehearsal") throw new Error("rehearse.ts accepts only rehearsal briefs");
  const work = await workDirectory(values.work);
  const apiKey = requireEnv("OPENAI_API_KEY");
  const port = Number(values.port ?? 3000);
  if (!Number.isSafeInteger(port) || port < 1024 || port > 65535) throw new Error("--port must be from 1024 to 65535");
  const origins = new Set([`http://127.0.0.1:${port}`, `http://localhost:${port}`]);
  const page = await readFile(new URL("../assets/rehearsal.html", import.meta.url), "utf8");
  const session = {
    ...liveSession(brief, { voice: values.voice ?? DEFAULT_VOICE, ...await loadInstructions() }),
    // The page may only end the session; instructions and tools stay server-controlled.
    client: { data_channel: { allowed_client_events: ["session.close"] } },
  };
  const recorder = new Recorder(work, [apiKey]);
  const result: Record<string, unknown> = { mode: "rehearsal", title: brief.title, work, voice: values.voice ?? DEFAULT_VOICE };
  const { promise: done, resolve: finished } = Promise.withResolvers<boolean>();
  let sessionId: LiveSessionId | undefined;
  let controller: SessionController | undefined;
  let sideband: Sideband | undefined;
  let closed = false;
  let closing = false;
  let cancelLimit = () => {};
  let cancelFinalization = () => {};

  const server = Bun.serve({
    hostname: "127.0.0.1",
    port,
    async fetch(request) {
      const url = new URL(request.url);
      if (request.method === "GET" && url.pathname === "/") {
        return new Response(page, { headers: { "Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store" } });
      }
      if (request.method !== "POST" || !origins.has(request.headers.get("Origin") ?? "")) {
        return new Response("Not found", { status: 404 });
      }
      if (url.pathname === "/api/started") {
        controller?.connected();
        return new Response(null, { status: 204 });
      }
      if (url.pathname !== "/api/session") return new Response("Not found", { status: 404 });
      if (sessionId) return Response.json({ error: "This rehearsal server has already started its session" }, { status: 409 });
      const sdp = stringField(objectField(await request.json().catch(() => undefined))?.sdp);
      if (!sdp?.trim() || sdp.length > 65_536) {
        return Response.json({ error: "An SDP offer is required" }, { status: 400 });
      }
      const response = await fetch(`${OPENAI_API}/live/sessions`, {
        method: "POST",
        headers: { Authorization: `Bearer ${apiKey}`, "Content-Type": "application/json" },
        body: JSON.stringify({ session, transport: { type: "webrtc", sdp } }),
        signal: AbortSignal.timeout(30_000),
      });
      const body = objectField(await response.json().catch(() => undefined)) ?? {};
      if (!response.ok) {
        recorder.log({ type: "controller.create_rejected", status: response.status, error: body.error ?? body });
        return Response.json({ error: "GPT-Live session creation failed" }, { status: 502 });
      }
      sessionId = liveSessionId(objectField(body.session)?.id);
      result.session_id = sessionId;
      result.started_at = new Date().toISOString();
      recorder.log({ type: "controller.session_created", session_id: sessionId });
      const close = (reason: string) => {
        if (closing || closed) return;
        closing = true;
        result.end_reason = reason;
        sideband?.send({ type: "session.close", event_id: "close_rehearsal" });
        cancelFinalization = timer(FINALIZATION_MS, () => finished(false));
      };
      controller = new SessionController(brief, {
        send: (event) => { sideband?.send(event); },
        end: close,
        log: (entry) => recorder.log(entry),
        transcript: (entry) => recorder.transcript(entry),
        setTimer: timer,
        now: () => performance.now(),
      });
      const activeController = controller;
      cancelLimit = timer(brief.max_duration_seconds * 1_000, () => activeController.end("duration_limit"));
      sideband = attachSideband(apiKey, sessionId, {
        onEvent(event) {
          activeController.handle(event);
          if (event.type === "session.closed") {
            closed = true;
            result.close_reason = event.reason;
            result.usage = event.usage;
            finished(true);
          }
        },
        onClosed(code) {
          if (closed) return;
          recorder.log({ type: "controller.sideband_closed", code });
          cancelFinalization();
          cancelFinalization = timer(5_000, () => finished(false));
        },
      });
      const answer = stringField(objectField(body.transport)?.sdp);
      return Response.json({ session: { id: sessionId }, transport: { type: "webrtc", sdp: answer } }, { status: 201 });
    },
  });
  console.log(`Open http://127.0.0.1:${server.port} and select Start when ready. Press Ctrl-C to quit before starting.`);
  const interrupt = () => (controller ? controller.end("operator_interrupt") : finished(false));
  process.on("SIGINT", interrupt);
  process.on("SIGTERM", interrupt);

  const confirmed = await done;
  cancelLimit();
  cancelFinalization();
  sideband?.close();
  server.stop(true);
  result.ended_at = new Date().toISOString();
  result.tool_actions = controller?.toolActions ?? [];
  result.finalization_confirmed = confirmed;
  result.outcome = sessionId ? (confirmed ? "closed" : "unconfirmed") : "not_started";
  await recorder.finish(result);
  console.log(JSON.stringify({ type: "controller.result", ...result }));
  process.exit(sessionId && !confirmed ? 1 : 0);
}

if (import.meta.main) {
  main().catch((error) => {
    console.error(error instanceof Error ? error.message : String(error));
    process.exit(1);
  });
}
