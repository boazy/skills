import { describe, expect, test } from "bun:test";
import { FRAME_MS, measure, type Timeline } from "./metrics.ts";

/** Per-frame levels that are voiced inside the given [start, end) millisecond spans. */
function levels(spans: [number, number][], total = 20_000): number[] {
  return Array.from({ length: total / FRAME_MS }, (_, index) => {
    const at = index * FRAME_MS;
    return spans.some(([start, end]) => at >= start && at < end) ? -20 : -90;
  });
}

function timeline(caller: [number, number][], recipient: [number, number][], overrides: Partial<Timeline> = {}): Timeline {
  return {
    caller: levels(caller),
    recipient: levels(recipient),
    transcript: [],
    hangup: { by: "none" },
    forbiddenPhrases: [],
    ...overrides,
  };
}

describe("call timing metrics", () => {
  test("a silence inside the caller's turn is a pause, not a response delay", () => {
    const metrics = measure(timeline([[3_000, 5_000], [6_500, 8_000]], [[0, 2_000]]));
    expect(metrics.intra_turn_pauses.samples).toEqual([{ at: 5_000, ms: 1_500 }]);
    expect(metrics.response_latency_ms.samples).toEqual([{ at: 2_000, ms: 1_000 }]);
    expect(metrics.caller_turn_ms.count).toBe(1);
  });

  test("a recipient backchannel during the pause does not end the caller's turn", () => {
    const metrics = measure(timeline([[3_000, 5_000], [6_500, 8_000]], [[0, 2_000], [5_400, 5_800]]));
    expect(metrics.caller_turn_ms.count).toBe(1);
    expect(metrics.intra_turn_pauses.count).toBe(1);
  });

  test("a recipient answer between caller segments is a handoff", () => {
    const metrics = measure(timeline([[3_000, 5_000], [8_500, 9_000]], [[0, 2_000], [5_300, 8_000]]));
    expect(metrics.intra_turn_pauses.count).toBe(0);
    expect(metrics.response_latency_ms.samples.at(-1)).toEqual({ at: 8_000, ms: 500 });
  });

  test("the caller yields when it stops soon after being interrupted", () => {
    const yielded = measure(timeline([[3_000, 7_400]], [[0, 2_000], [7_000, 8_500]]));
    expect(yielded.interruptions).toEqual([{ at: 7_000, caller_stopped_after_ms: 400, yielded: true }]);
    const ignored = measure(timeline([[3_000, 10_000]], [[0, 2_000], [7_000, 8_500]]));
    expect(ignored.interruptions[0].yielded).toBe(false);
  });

  test("hanging up while the recipient is still speaking is a cut-off", () => {
    const metrics = measure(timeline([[3_000, 5_000]], [[0, 2_000], [5_500, 7_000]], { hangup: { by: "caller", at: 6_980 } }));
    expect(metrics.hangup.caller_cut_off_recipient).toBe(true);
    const polite = measure(timeline([[3_000, 5_000]], [[0, 2_000], [5_500, 7_000]], { hangup: { by: "caller", at: 8_500 } }));
    expect(polite.hangup).toMatchObject({ caller_cut_off_recipient: false, ms_after_last_speech: 1_500 });
  });

  test("recipient-side phrases in the caller's speech are reported", () => {
    const metrics = measure(timeline([], [], {
      transcript: [
        { role: "assistant", text: "では、その内容で承りました。", start_ms: 1_000 },
        { role: "recipient", text: "はい。", start_ms: 3_000 },
      ],
      forbiddenPhrases: ["承りました"],
    }));
    expect(metrics.role_phrase_violations).toHaveLength(1);
  });
});
