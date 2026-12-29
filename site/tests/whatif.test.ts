import { readFileSync } from "node:fs";
import { expect, test } from "vitest";
import { changeOf, describeChange, type WhatIf } from "../src/whatif";

const data = JSON.parse(readFileSync("public/data/whatif.json", "utf8")) as WhatIf;

test("every page of the original is shared, left out or lost, and nothing else", () => {
  for (const scenario of data.scenarios) {
    const { lost, shared } = changeOf(data, scenario);
    expect(lost.length + shared + scenario.without.length).toBe(data.original.pages.length);
  }
});

test("lost and rewritten pages are derived ones", () => {
  const pages = new Map(data.pages.map((p) => [p.id, p]));
  for (const scenario of data.scenarios) {
    const { lost, rewritten } = changeOf(data, scenario);
    expect([...lost, ...rewritten].every((id) => (pages.get(id)?.sources.length ?? 0) > 0)).toBe(true);
  }
});

test("the sentence agrees with the counts", () => {
  const scenario = { ...data.scenarios[0], without: [1] } as WhatIf["scenarios"][0];
  expect(describeChange(scenario, { lost: [2], rewritten: [], shared: 5 })).toBe(
    "Left out: 1 memory. 1 derived page went with it, 0 were written again, and 5 pages are shared with the original.",
  );
});
