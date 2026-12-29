import { readFileSync } from "node:fs";
import { expect, describe as group, it } from "vitest";
import { narrate, nextIndex, replay, stateOf, type Trace } from "../src/replay";

const trace = JSON.parse(readFileSync("public/data/trace-demo.json", "utf8")) as Trace;
const main = replay(trace, "main");
const scout = replay(trace, "scout");

group("replay", () => {
  it("ends every step with as many pages as were recorded", () => {
    for (const frame of [...main, ...scout]) {
      expect(frame.resident.size).toBe(frame.step.count);
      for (const id of frame.resident) expect(frame.texts.has(id)).toBe(true);
    }
  });

  it("starts the child where the parent forked", () => {
    expect(scout[0]?.step.t).toBe(trace.fork_at);
    const before = main[trace.fork_at - 1];
    const shared = [...(scout[0]?.resident ?? [])].filter((id) => before?.resident.has(id));
    expect(shared.length).toBeGreaterThan(10);
  });

  it("gives every page one state", () => {
    const last = main.at(-1);
    if (!last) throw new Error("empty trace");
    const states = new Set(trace.pages.filter((p) => p.by === "main").map((p) => stateOf(p, last)));
    expect(states).toEqual(new Set(["hot", "cold", "resident"]));
    const first = main[0];
    if (!first) throw new Error("empty trace");
    expect(stateOf(trace.pages.at(-1) as Trace["pages"][number], first)).toBe("unborn");
  });

  it("finds and describes faults and sleep", () => {
    const fault = nextIndex(main, 0, (s) => s.fault === "uncertainty");
    expect(narrate(main[fault] as (typeof main)[number], trace.budget)).toMatch(
      /fault.*uncertainty 0\.\d\d/i,
    );
    const sleep = nextIndex(main, main.length - 1, (s) => s.slept !== undefined);
    expect(narrate(main[sleep] as (typeof main)[number], trace.budget)).toContain("epoch 0 was compacted");
    expect(nextIndex(main, 5, () => false)).toBe(5);
  });
});
