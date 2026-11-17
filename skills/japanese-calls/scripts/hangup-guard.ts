import { appendFile } from "node:fs/promises";
import { createInterface } from "node:readline";

// Runs in its own process group so that a killed controller cannot leave a
// telephone call connected past its absolute deadline. Configuration arrives on
// stdin so the API key never appears in process arguments or files.
interface GuardConfig { apiKey: string; sessionId: string; deadlineMs: number; logPath: string }

let config: GuardConfig | undefined;
let timer: ReturnType<typeof setTimeout> | undefined;
let firing = false;

async function record(entry: Record<string, unknown>) {
  if (!config) return;
  await appendFile(config.logPath, `${JSON.stringify({ at: new Date().toISOString(), source: "hangup-guard", ...entry })}\n`, { mode: 0o600 });
}

async function fire() {
  if (!config) return;
  firing = true;
  try {
    const response = await fetch(`https://api.openai.com/v1/live/sessions/${encodeURIComponent(config.sessionId)}/hangup`, {
      method: "POST",
      headers: { Authorization: `Bearer ${config.apiKey}` },
      signal: AbortSignal.timeout(8_000),
    });
    await record({ type: "guard.deadline_hangup", status: response.status });
  } catch (error) {
    await record({ type: "guard.deadline_hangup", error: error instanceof Error ? error.name : "unknown" });
  }
  process.exit(0);
}

createInterface({ input: process.stdin }).on("line", (line) => {
  if (!config) {
    const parsed = JSON.parse(line) as GuardConfig;
    if (!parsed.apiKey || !parsed.sessionId || !Number.isFinite(parsed.deadlineMs) || !parsed.logPath) process.exit(2);
    config = parsed;
    timer = setTimeout(fire, Math.max(0, config.deadlineMs - Date.now()));
    void record({ type: "guard.armed", deadline: new Date(config.deadlineMs).toISOString() });
  } else if (line === "cancel" && !firing) {
    clearTimeout(timer);
    void record({ type: "guard.canceled" }).finally(() => process.exit(0));
  }
});
// Closing stdin (for example, because the controller died) does not disarm the deadline.
