import { spawn } from "node:child_process";
import { hangupOrder, type Brief } from "../scripts/live.ts";

/** A Japanese ElevenLabs voice that differs from the GPT-Live caller voices. */
export const DEFAULT_RECIPIENT_VOICE = "8EkOjt4xTPGMclNlh1pk";
export const DEFAULT_RECIPIENT_LLM = "gemini-3.8-flash";

export interface RecipientScenario {
  /** What the recipient says on answering; empty for a silent pickup. */
  greeting_ja: string;
  /** Who the recipient is and how they behave, in English. */
  prompt: string;
  voice_id?: string;
}

declare const agentIdBrand: unique symbol;
export type RecipientAgentId = string & { readonly [agentIdBrand]: true };

function agentId(value: unknown): RecipientAgentId {
  if (typeof value !== "string" || !/^agent_[A-Za-z0-9]+$/.test(value)) throw new Error("ElevenLabs returned no agent ID");
  return value as RecipientAgentId;
}

/** Runs the logged-in ElevenLabs CLI and parses its JSON output. */
export async function elevenlabs(args: string[], input?: unknown): Promise<Record<string, unknown>> {
  const child = spawn("elevenlabs", [...args, "--format", "json", "--no-retry"], { stdio: ["pipe", "pipe", "pipe"] });
  const stdout: Buffer[] = [];
  const stderr: Buffer[] = [];
  child.stdout.on("data", (chunk: Buffer) => stdout.push(chunk));
  child.stderr.on("data", (chunk: Buffer) => stderr.push(chunk));
  child.stdin.end(input === undefined ? "" : JSON.stringify(input));
  const code = await new Promise<number | null>((resolve, reject) => {
    child.on("error", reject);
    child.on("close", resolve);
  });
  const text = Buffer.concat(stdout).toString("utf8").trim();
  if (code !== 0) {
    throw new Error(`elevenlabs ${args.slice(0, 2).join(" ")} failed (${code}): ${(text || Buffer.concat(stderr).toString("utf8")).slice(0, 500)}`);
  }
  return text ? JSON.parse(text) : {};
}

/** Instructions for the simulated person who answers the call. */
export function recipientPrompt(brief: Brief, scenario: RecipientScenario): string {
  const hangup = hangupOrder(brief) === "recipient_first"
    ? "You end calls: once you and the caller have said closing words (for example 「失礼いたします」), say yours and use end_call."
    : "The caller ends this call, not you. After you and the caller have said closing words, stay silent and wait for the caller to hang up. Use end_call only if nobody has spoken for 15 seconds.";
  return `You are role-playing the person who answers a telephone call in Japan, to test an AI caller. Stay in character; never mention that this is a test or a simulation.

Speak only Japanese, like a real person on the phone: short, natural turns with ordinary spoken phrasing and occasional aizuchi. Do not read out lists or long explanations unless the caller asks. React to what the caller actually says; if something is unclear, ask about it.

The caller is an AI assistant calling on someone's behalf. ${hangup}

## Your role and situation

${scenario.prompt.trim()}
`;
}

export async function createRecipientAgent(brief: Brief, scenario: RecipientScenario, llm: string): Promise<RecipientAgentId> {
  const created = await elevenlabs(["agents", "create", "--json", "-"], {
    name: `japanese-calls harness recipient: ${brief.title}`.slice(0, 100),
    tags: ["japanese-calls-harness"],
    conversation_config: {
      agent: {
        language: "ja",
        first_message: scenario.greeting_ja,
        prompt: {
          prompt: recipientPrompt(brief, scenario),
          llm,
          reasoning_effort: "low",
          built_in_tools: {
            end_call: {
              type: "system",
              name: "end_call",
              description: "Hang up the phone, following the hang-up rule in your instructions.",
              params: { system_tool_type: "end_call" },
            },
          },
        },
      },
      asr: { user_input_audio_format: "pcm_16000" },
      tts: { model_id: "eleven_v4_turbo", voice_id: scenario.voice_id ?? DEFAULT_RECIPIENT_VOICE, agent_output_audio_format: "pcm_16000" },
      conversation: { max_duration_seconds: brief.max_duration_seconds + 60 },
    },
    platform_settings: {
      auth: { enable_auth: true },
      privacy: { record_voice: false, retention_days: 1, delete_audio: true },
    },
  });
  return agentId(created.agent_id);
}

export async function deleteRecipientAgent(id: RecipientAgentId): Promise<void> {
  await elevenlabs(["agents", "delete", "--agent-id", id]);
}

/** A short-lived URL for one authenticated conversation with the agent. */
export async function signedUrl(id: RecipientAgentId): Promise<string> {
  const response = await elevenlabs(["agents", "conversations", "get_signed_url", "--agent-id", id]);
  const url = typeof response.signed_url === "string" ? new URL(response.signed_url) : undefined;
  if (url?.protocol !== "wss:" || !url.hostname.endsWith("elevenlabs.io")) throw new Error("ElevenLabs returned no signed WebSocket URL");
  return url.href;
}

/** Synthesizes Japanese speech as raw 16 kHz mono PCM16. */
export async function synthesize(text: string, voiceId: string, path: string): Promise<Uint8Array> {
  await elevenlabs([
    "text-to-speech", "convert", "--voice-id", voiceId, "--model-id", "eleven_v4_turbo", "--language-code", "ja",
    "--output-format", "pcm_16000", "--output", path, "--text", text,
  ]);
  return new Uint8Array(await Bun.file(path).arrayBuffer());
}
