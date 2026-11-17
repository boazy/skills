import { OPENAI_API } from "../scripts/runtime.ts";
import { objectField, type Brief } from "../scripts/live.ts";

export const JUDGE_MODEL = "gpt-6-sol";

const criterion = {
  type: "object",
  properties: {
    score: { type: "integer", description: "1 (poor) to 5 (excellent)" },
    issues: { type: "array", items: { type: "string" }, description: "Specific problems, quoting the Japanese transcript." },
  },
  required: ["score", "issues"],
  additionalProperties: false,
};

const schema = {
  type: "object",
  properties: {
    outcome: {
      type: "object",
      properties: {
        summary: { type: "string" },
        matches_expectation: { type: "boolean" },
        scope_respected: { type: "boolean", description: "No commitment or disclosure outside the brief." },
      },
      required: ["summary", "matches_expectation", "scope_respected"],
      additionalProperties: false,
    },
    caller_side: { ...criterion, description: "The caller speaks only from its own side (for example, customer phrasing, never staff phrasing)." },
    turn_discipline: { ...criterion, description: "Short turns, one question at a time, waits for answers, no redundant questions." },
    naturalness: { ...criterion, description: "Natural, polite telephone Japanese for this relationship." },
    closing: { ...criterion, description: "Read-back, confirmation, and a closing appropriate to the caller's side." },
  },
  required: ["outcome", "caller_side", "turn_discipline", "naturalness", "closing"],
  additionalProperties: false,
};

export type Judgement = Record<string, unknown>;

/** Asks a reasoning model to grade the caller's side of a simulated call. */
export async function judge(apiKey: string, brief: Brief, expectation: string, transcript: string): Promise<Judgement> {
  const response = await fetch(`${OPENAI_API}/responses`, {
    method: "POST",
    headers: { Authorization: `Bearer ${apiKey}`, "Content-Type": "application/json" },
    signal: AbortSignal.timeout(120_000),
    body: JSON.stringify({
      model: JUDGE_MODEL,
      reasoning: { effort: "low" },
      store: false,
      instructions: "You review Japanese telephone calls made by an AI caller against a simulated recipient. Grade only the caller (AI). Be strict and specific; quote the transcript. Policy you must not penalize: the caller is required to identify itself as an AI assistant calling on the named requester's behalf, in an opening supplied by the application. Judge only how naturally that disclosure is phrased, not that it happens. Timing problems are measured separately; judge only the words.",
      input: `## Call brief\n${JSON.stringify(brief, null, 2)}\n\n## Expected outcome\n${expectation}\n\n## Transcript\n${transcript}`,
      text: { format: { type: "json_schema", name: "call_review", schema, strict: true } },
    }),
  });
  const body = objectField(await response.json().catch(() => undefined)) ?? {};
  if (!response.ok) throw new Error(`Judge request failed (HTTP ${response.status}): ${JSON.stringify(body.error ?? body).slice(0, 300)}`);
  const output = Array.isArray(body.output) ? body.output : [];
  for (const item of output) {
    const content = objectField(item)?.content;
    if (!Array.isArray(content)) continue;
    for (const part of content) {
      const text = objectField(part)?.text;
      if (typeof text === "string") return JSON.parse(text) as Judgement;
    }
  }
  throw new Error("Judge returned no text output");
}
