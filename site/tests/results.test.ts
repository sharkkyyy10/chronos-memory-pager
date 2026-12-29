import { readFileSync } from "node:fs";
import { expect, it } from "vitest";
import type { Mbb, Metrics } from "../src/data";
import { ABLATIONS, METHODS, rowsOf, saving, score, WORKLOADS, withBenchmark } from "../src/results";

const read = <T>(name: string) => JSON.parse(readFileSync(`public/data/${name}`, "utf8")) as T;
const metrics = read<Metrics>("metrics.json");
const mbb = read<Mbb>("mbb.json");

it("has a look for every method and rows for every choice", () => {
  const looks = { ...METHODS, ...ABLATIONS };
  expect(new Set(mbb.runs.map((r) => r.method))).toEqual(new Set(Object.keys(looks)));
  for (const method of Object.keys(looks)) {
    for (const workload of Object.keys(WORKLOADS)) expect(rowsOf(metrics, method, workload)).toHaveLength(5);
  }
  expect(withBenchmark(metrics, mbb)).toEqual(metrics);
});

it("resolves every number the page asks for", () => {
  const html = readFileSync("index.html", "utf8");
  const specs = [...html.matchAll(/data-score="([^"]+)"/g)].map((m) => m[1] as string);
  expect(specs.length).toBeGreaterThan(8);
  for (const spec of specs) expect(score(metrics, spec)).toMatch(/^\d/);
  expect(() => score(metrics, "ours 3 quality")).toThrow("no such score");
});

it("supports the claims made in the text", () => {
  const recall = (method: string, budget: number) =>
    rowsOf(metrics, method, "all").find((r) => r.budget === budget)?.quality ?? Number.NaN;
  expect(recall("ours", 128)).toBeGreaterThan(recall("baseline:always_retrieve", 128));
  for (const b of [256, 512, 1024, 2048])
    expect(recall("ours", b)).toBeLessThan(recall("baseline:always_retrieve", b));
  expect(Number(saving(metrics, 128))).toBeGreaterThan(1.5);
  expect(recall("ours", 512) - recall("ablation:no_sleep", 512)).toBeLessThan(0.02);
});
