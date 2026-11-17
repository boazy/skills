import { spawn } from "node:child_process";
import { appendFile, mkdir, realpath, writeFile } from "node:fs/promises";
import { dirname, join, relative, resolve, sep } from "node:path";
import { fileURLToPath } from "node:url";
import type { TranscriptEntry } from "./controller.ts";
import { objectField, type LiveEvent, type LiveSessionId } from "./live.ts";

export const OPENAI_API = "https://api.openai.com/v1";
const skillDirectory = resolve(dirname(fileURLToPath(import.meta.url)), "..");

export function requireEnv(name: string): string {
  const value = process.env[name];
  if (!value) throw new Error(`${name} must be set in the environment (use a secret manager; never pass it as an argument)`);
  return value;
}

function insideSkill(skill: string, path: string): boolean {
  const fromSkill = relative(skill, path);
  return fromSkill === "" || !(fromSkill === ".." || fromSkill.startsWith(`..${sep}`));
}

/** Creates a private work directory outside this skill's source tree. */
export async function workDirectory(path: string | undefined): Promise<string> {
  if (!path) throw new Error("--work is required");
  const skill = await realpath(skillDirectory);
  const refuse = () => new Error("--work must be a private directory outside the skill's source tree");
  if (insideSkill(skill, resolve(path)) || insideSkill(skillDirectory, resolve(path))) throw refuse();
  await mkdir(path, { recursive: true, mode: 0o700 });
  // Re-check after resolving symbolic links.
  const directory = await realpath(path);
  if (insideSkill(skill, directory)) throw refuse();
  return directory;
}

/** Writes call evidence without leaking credentials into files. */
export class Recorder {
  readonly #secrets: string[];
  readonly #entries: TranscriptEntry[] = [];

  constructor(readonly directory: string, secrets: string[]) {
    this.#secrets = secrets.filter((secret) => secret.length >= 4);
  }

  #safe(value: unknown): string {
    let text = JSON.stringify(value);
    for (const secret of this.#secrets) text = text.split(secret).join("[redacted]");
    return text;
  }

  log(entry: Record<string, unknown>): void {
    const line = this.#safe({ at: new Date().toISOString(), ...entry });
    console.log(line);
    void appendFile(join(this.directory, "events.jsonl"), `${line}\n`, { mode: 0o600 });
  }

  transcript(entry: TranscriptEntry): void {
    this.#entries.push(entry);
    void appendFile(join(this.directory, "transcript.jsonl"), `${this.#safe({ at: new Date().toISOString(), ...entry })}\n`, { mode: 0o600 });
  }

  /** Joins streamed fragments into readable turns, labelled by speaker. */
  readableTranscript(): string {
    const lines: string[] = [];
    let role: TranscriptEntry["role"] | undefined;
    let current = "";
    for (const entry of this.#entries) {
      if (entry.role !== role && current) {
        lines.push(`${role === "assistant" ? "AI" : "相手"}: ${current}`);
        current = "";
      }
      role = entry.role;
      current += entry.text;
    }
    if (current) lines.push(`${role === "assistant" ? "AI" : "相手"}: ${current}`);
    return lines.join("\n");
  }

  async finish(result: Record<string, unknown>): Promise<void> {
    await writeFile(join(this.directory, "transcript.txt"), `${this.readableTranscript()}\n`, { mode: 0o600 });
    await writeFile(join(this.directory, "result.json"), `${JSON.stringify(JSON.parse(this.#safe(result)), null, 2)}\n`, { mode: 0o600 });
  }
}

export interface Sideband {
  send(event: Record<string, unknown>): boolean;
  close(): void;
}

/** Opens a WebSocket that authenticates with an OpenAI API key header. */
export function authenticatedWebSocket(url: string, apiKey: string): WebSocket {
  // Bun accepts a headers option that the DOM WebSocket type does not describe.
  const options = { headers: { Authorization: `Bearer ${apiKey}` } } as unknown as string[];
  return new WebSocket(url, options);
}

export function attachSideband(
  apiKey: string,
  sessionId: LiveSessionId,
  handlers: { onEvent(event: LiveEvent): void; onClosed(code: number): void; onOpen?(): void },
): Sideband {
  const socket = authenticatedWebSocket(`wss://api.openai.com/v1/live/sessions/${encodeURIComponent(sessionId)}/attach`, apiKey);
  socket.addEventListener("open", () => handlers.onOpen?.());
  socket.addEventListener("message", (message) => {
    let event: LiveEvent | undefined;
    try {
      event = objectField(JSON.parse(String(message.data)));
    } catch {
      return;
    }
    if (!event) return;
    handlers.onEvent(event);
  });
  socket.addEventListener("close", (event) => handlers.onClosed(event.code));
  return {
    send(event) {
      if (socket.readyState !== WebSocket.OPEN) return false;
      socket.send(JSON.stringify(event));
      return true;
    },
    close() {
      socket.close();
    },
  };
}

export async function hangup(apiKey: string, sessionId: LiveSessionId): Promise<number> {
  const response = await fetch(`${OPENAI_API}/live/sessions/${encodeURIComponent(sessionId)}/hangup`, {
    method: "POST",
    headers: { Authorization: `Bearer ${apiKey}` },
    signal: AbortSignal.timeout(8_000),
  });
  return response.status;
}

/**
 * A call is known to be over only when GPT-Live reported `session.closed` or
 * accepted a hangup request. Anything else, such as a lost sideband with a
 * failed hangup, leaves the call possibly connected.
 */
export function terminationConfirmed(sessionClosed: boolean, hangupStatus: number | undefined): boolean {
  return sessionClosed || (hangupStatus !== undefined && hangupStatus >= 200 && hangupStatus < 300);
}

export interface HangupGuard {
  /** Disarms the guard. Use only after terminationConfirmed() is true. */
  cancel(): void;
  /** Lets this process exit while the guard stays armed until its deadline. */
  release(): void;
}

/** Starts a detached process that hangs up at an absolute deadline, even if this process is killed. */
export function startHangupGuard(apiKey: string, sessionId: LiveSessionId, deadlineMs: number, logPath: string): HangupGuard {
  const guard = spawn(process.execPath, [fileURLToPath(new URL("hangup-guard.ts", import.meta.url))], {
    detached: true,
    stdio: ["pipe", "ignore", "ignore"],
    env: { PATH: process.env.PATH ?? "", HOME: process.env.HOME ?? "" },
  });
  guard.unref();
  guard.stdin?.write(`${JSON.stringify({ apiKey, sessionId, deadlineMs, logPath })}\n`);
  let settled = false;
  return {
    cancel() {
      if (settled) return;
      settled = true;
      guard.stdin?.end("cancel\n");
    },
    release() {
      if (settled) return;
      settled = true;
      // Closing stdin without "cancel" keeps the deadline armed.
      guard.stdin?.end();
    },
  };
}

export function timer(milliseconds: number, callback: () => void): () => void {
  const handle = setTimeout(callback, milliseconds);
  return () => clearTimeout(handle);
}
