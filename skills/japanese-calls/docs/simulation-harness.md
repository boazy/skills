# Simulation harness

`tools/harness.ts` tests the caller's prompt and controller without a telephone
call. GPT-Live runs the same session configuration and `SessionController` as a
live call. An ElevenLabs agent plays the recipient. The harness bridges their
audio in real time, records both sides, and measures turn-taking.

Use it before changing `assets/caller-instructions.md`, the role guidance in
`scripts/live.ts`, or the timing in `scripts/controller.ts`. Then confirm a
promising change with one authorized live call. The harness does not test
Telnyx, codecs, caller ID, keypad tones, or carrier audio.

## How a run works

1. The harness creates a private ElevenLabs agent for the scenario. Its first
   message is the recipient's greeting, so the recipient speaks first, as on a
   Japanese phone. It deletes the agent when all runs finish.
2. It starts GPT-Live over its primary WebSocket with 16 kHz PCM audio, and an
   ElevenLabs conversation through a signed URL.
3. One clock forwards 20 ms frames in both directions. Audio arrives in bursts
   and is played out at real-time speed. The controller receives the recipient's
   audio, as it does from the sideband on a call, and runs the same greeting and
   hang-up logic.
4. The run ends when the controller hangs up, the recipient agent ends the call,
   or the brief's duration limit expires.

An optional scripted interruption plays a synthesized phrase to the caller when
it has been speaking for a set time. The harness also tells the recipient agent
what it said, so the conversation stays coherent.

## Prerequisites

- Bun.
- `OPENAI_API_KEY` for a project with GPT-Live access, supplied by a secret
  manager as for `call.ts`. The judge uses the same key.
- The `elevenlabs` CLI, logged in with `elevenlabs auth login`. No ElevenLabs
  API key is needed.
- ElevenLabs agent minutes. A run uses roughly 2–4 minutes; the Free plan's
  monthly allowance covers only a few runs.

## Run a scenario

Run from this skill's directory. `$WORK` must be a private directory outside the
repository:

```bash
op run --env-file="$HOME/.config/japanese-calls/calls.env" -- \
  bun tools/harness.ts --scenario tools/scenarios/restaurant-booking.json \
  --work "$WORK" --runs 3
```

| Option | Meaning |
|---|---|
| `--runs N` | Repeat the scenario 1–10 times against the same recipient agent. |
| `--voice NAME` | GPT-Live voice; defaults to the skill's call voice. |
| `--recipient-llm MODEL` | The recipient agent's model; defaults to `gemini-3.8-flash`. |
| `--no-judge` | Skip the transcript review. |

Conversations vary between runs. Compare at least three runs per prompt version
before drawing conclusions.

## Scenario files

Bundled scenarios in `tools/scenarios/` cover a customer booking, an
interruption, a provider calling its client, and a silent pickup by a senior
recipient. A scenario contains:

| Field | Contents |
|---|---|
| `brief` | A call brief in `live` mode **without** `to_number`. The harness rejects a destination. |
| `recipient.greeting_ja` | What the recipient says on answering. An empty string tests a silent pickup. |
| `recipient.prompt` | Who the recipient is, the facts they know, and how they behave, in English. The harness adds the general role-play rules and the hang-up rule derived from the brief. |
| `recipient.voice_id` | Optional ElevenLabs voice ID. |
| `interruption` | Optional. `text_ja`, `after_caller_speech_ms`, and `skip_turns` (default 1, which spares the opening). |
| `expectation` | The correct outcome, for the judge. |

## Results

Each run writes to `$WORK/run-N`:

| File | Contents |
|---|---|
| `recording.wav` | Stereo audio: caller on the left, recipient on the right. |
| `transcript.txt`, `transcript.jsonl` | GPT-Live's transcript of both sides. |
| `events.jsonl` | Controller decisions, the recipient agent's own text, and harness events. |
| `metrics.json` | Timing measurements, described below. |
| `judge.json` | A review of the caller's words. |
| `result.json` | Session ID, duration, hang-up, billed GPT-Live seconds, and `output_delivery_gaps`: times when GPT-Live's audio stream fell behind real time. |

`$WORK/summary.json` lists the main figures for every run.

Timing comes from the recorded audio levels, not from transcripts:

| Metric | Meaning |
|---|---|
| `first_speaker`, `opening.gap_after_greeting_ms` | Whether the recipient spoke first, and how long the caller waited after the greeting. A negative gap means the caller talked over it. |
| `response_latency_ms` | Silence between the end of a recipient turn and the caller's reply. |
| `intra_turn_pauses` | Silences of 0.7 s or more inside one caller turn. A recipient backchannel shorter than 0.6 s does not end the turn. Long pauses invite the recipient to reply too early. |
| `caller_turn_ms` | Length of caller turns, including pauses. |
| `caller_talked_over_recipient_at_ms` | Times when the caller started while the recipient was speaking. |
| `interruptions` | Recipient turns that began during caller speech, and whether the caller stopped within 1.5 s. |
| `questions_per_turn`, `role_phrase_violations` | Turns with several questions, and phrases from the recipient's side in the caller's speech, such as 「承りました」 from a customer. |
| `hangup` | Who hung up, how long after the last speech, and whether the caller cut off the recipient. |

The judge is a second model's opinion about the words, not ground truth. Read
the transcript and listen to `recording.wav` before changing a prompt because of
one score.

## Costs and cleanup

Each run bills GPT-Live per second, ElevenLabs agent minutes, and one judge
request. The harness deletes its recipient agent, which is tagged
`japanese-calls-harness`, after the last run. If a run is killed, delete leftover
agents:

```bash
elevenlabs agents list --format json \
  --query "agents[?contains(name, 'japanese-calls harness')].agent_id"
elevenlabs agents delete --agent-id AGENT_ID
```
