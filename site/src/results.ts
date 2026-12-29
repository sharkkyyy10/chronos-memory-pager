import { lineChart, table } from "./chart";
import type { Mbb, Metrics, Row } from "./data";

export interface Look {
  name: string;
  color: string;
}

/** A colour belongs to a method, wherever it appears. */
export const METHODS: Record<string, Look> = {
  ours: { name: "ours", color: "#b7642b" },
  "baseline:always_retrieve": { name: "fetch at every step", color: "#2a78d6" },
  "baseline:no_consolidation": { name: "ours, nothing retired or compacted", color: "#1a8f6a" },
  "baseline:paging_lru": { name: "fault on unknown names only, LRU", color: "#7a4fd0" },
  "baseline:recency_only": { name: "newest memories only", color: "#d1a012" },
};
export const ABLATIONS: Record<string, Look> = {
  "ablation:no_sleep": { name: "ours, without sleep", color: "#1a8f6a" },
  "ablation:always_retrieve_ours": { name: "ours, but fetching at every step", color: "#2a78d6" },
};
export const WORKLOADS: Record<string, string> = {
  all: "All three histories",
  assistant: "Personal assistant",
  tracker: "Project tracker",
  research: "Research log",
};
export const AXES: Record<string, string> = {
  budget: "Context budget",
  loaded: "Tokens loaded per step",
};

const percent = (v: number) => `${(100 * v).toFixed(1)}%`;

export function rowsOf(metrics: Metrics, method: string, workload: string): Row[] {
  return metrics.rows
    .filter((r) => r.method === method && r.workload === workload)
    .sort((a, b) => a.budget - b.budget);
}

/** The benchmark document is the source for the totals; `metrics.json` adds the split by history. */
export function withBenchmark(metrics: Metrics, mbb: Mbb): Metrics {
  const points = new Map(
    mbb.runs.flatMap((r) => r.points.map((p) => [`${r.method} ${p.budget}`, p] as const)),
  );
  const rows = metrics.rows.map((r) =>
    r.workload === "all" ? { ...r, ...points.get(`${r.method} ${r.budget}`) } : r,
  );
  return { ...metrics, rows };
}

export function recallChart(host: HTMLElement, metrics: Metrics, workload: string, axis: string): void {
  const byLoad = axis === "loaded";
  lineChart(host, {
    title: `${WORKLOADS[workload]}: recall of the current value against ${(AXES[axis] ?? "").toLowerCase()}`,
    xLabel: byLoad ? "Tokens loaded per step (log scale)" : "Context budget (tokens, log scale)",
    yLabel: "Recall of the current value",
    xTicks: byLoad ? [8, 32, 128, 512, 2048] : [128, 256, 512, 1024, 2048],
    xFormat: String,
    log: true,
    series: Object.entries(METHODS)
      .map(([method, look]) => ({
        ...look,
        points: rowsOf(metrics, method, workload)
          .map((r) => ({
            x: byLoad ? r.loaded_tokens_per_step : r.budget,
            y: r.quality,
            lo: r.ci_low,
            hi: r.ci_high,
            what: `budget ${r.budget} tokens, ${r.loaded_tokens_per_step.toFixed(0)} loaded per step`,
          }))
          .filter((p) => p.x >= 8 || !byLoad),
      }))
      .filter((s) => s.points.length > 0),
    note: `Source: results/mbb.json and metrics.json (${metrics.generated_by}). Bands are bootstrap 95% intervals.${
      byLoad ? " Runs that load fewer than 8 tokens per step are not on this axis; the table has them." : ""
    }`,
  });
}

export function recallTable(host: HTMLElement, metrics: Metrics, workload: string): void {
  const all = { ...METHODS, ...ABLATIONS };
  table(
    host,
    `${WORKLOADS[workload]}: every measured point`,
    ["Method", "Budget", "Recall", "Outdated answers", "Loaded per step", "In context", "Steps with a fault"],
    Object.entries(all).flatMap(([method, look]) =>
      rowsOf(metrics, method, workload).map((r) => [
        look.name,
        String(r.budget),
        percent(r.quality),
        percent(r.stale_rate),
        r.loaded_tokens_per_step.toFixed(1),
        r.context_tokens_per_step.toFixed(0),
        percent(r.fault_rate),
      ]),
    ),
  );
}

const ERASERS: Record<string, string> = {
  ours: "ours: destroy the key",
  "baseline:raw_delete_only": "delete the memory only",
  "baseline:cascade_delete": "delete it and everything derived",
};

export function erasureTable(host: HTMLElement, metrics: Metrics): void {
  const { rows } = metrics.erasure;
  const sizes = [...new Set(rows.map((r) => r.budget))];
  table(
    host,
    "Erased sentences that can still be read, by the largest size of a summary",
    ["Method", "In a backup", ...sizes.map((s) => `${s} tokens`)],
    Object.entries(ERASERS).map(([method, name]) => {
      const mine = rows.filter((r) => r.method === method);
      const worst = Math.max(...mine.map((r) => r.backup_residue));
      return [name, percent(worst), ...mine.map((r) => percent(r.quality))];
    }),
  );
}

export function knobTable(host: HTMLElement, metrics: Metrics, knob: string, caption: string): void {
  table(
    host,
    caption,
    [knob === "fault_k" ? "Standard deviations" : "Gaps it does not notice", "Recall", "Loaded per step"],
    metrics.knobs
      .filter((r) => r.knob === knob)
      .map((r) => [
        knob === "fault_k" ? r.value.toFixed(1) : `${Math.round(100 * r.value)}%`,
        percent(r.quality),
        r.loaded_tokens_per_step.toFixed(1),
      ]),
  );
}

type Field =
  | "quality"
  | "stale_rate"
  | "loaded_tokens_per_step"
  | "hot_share"
  | "fact_recall"
  | "event_recall";

/** Text for `data-score="method budget field"`, so that prose never holds a number of its own. */
export function score(metrics: Metrics, spec: string): string {
  const [method = "", budget = "", field = ""] = spec.split(" ");
  const row = rowsOf(metrics, method, "all").find((r) => r.budget === Number(budget));
  const value = row?.[field as Field];
  if (value === undefined) throw new Error(`no such score: ${spec}`);
  return field === "loaded_tokens_per_step" ? value.toFixed(0) : percent(value);
}

/** How many times fewer tokens ours loads than fetching at every step, at one budget. */
export function saving(metrics: Metrics, budget: number): string {
  const load = (method: string) =>
    rowsOf(metrics, method, "all").find((r) => r.budget === budget)?.loaded_tokens_per_step ?? Number.NaN;
  const times = load("baseline:always_retrieve") / load("ours");
  return times < 10 ? times.toFixed(1) : times.toFixed(0);
}

export function fillNumbers(root: ParentNode, metrics: Metrics): void {
  for (const node of root.querySelectorAll<HTMLElement>("[data-score]")) {
    node.textContent = score(metrics, node.dataset.score ?? "");
  }
  for (const node of root.querySelectorAll<HTMLElement>("[data-saving]")) {
    node.textContent = saving(metrics, Number(node.dataset.saving));
  }
}
