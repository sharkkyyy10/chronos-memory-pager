import "@fontsource/newsreader/400.css";
import "@fontsource/newsreader/600.css";
import "@fontsource/ibm-plex-mono/400.css";
import "@fontsource/ibm-plex-mono/500.css";
import "./style.css";
import { getJson, type Mbb, type Metrics } from "./data";
import { erasureDemo } from "./erasure";
import { memoryFigure } from "./figure";
import { watchMotion } from "./motion";
import type { Trace } from "./replay";
import {
  AXES,
  erasureTable,
  fillNumbers,
  knobTable,
  recallChart,
  recallTable,
  WORKLOADS,
  withBenchmark,
} from "./results";
import { type WhatIf, whatIfFigure } from "./whatif";

function need<T extends Element>(selector: string): T {
  const node = document.querySelector<T>(selector);
  if (!node) throw new Error(`missing element ${selector}`);
  return node;
}

function choices(select: HTMLSelectElement, options: Record<string, string>): void {
  for (const [value, text] of Object.entries(options)) select.add(new Option(text, value));
}

const mayAnimate = watchMotion();

async function figure(): Promise<void> {
  memoryFigure(await getJson<Trace>("/data/trace-demo.json"), need, mayAnimate);
}

async function results(): Promise<void> {
  const [mbb, details] = await Promise.all([
    getJson<Mbb>("/data/mbb.json"),
    getJson<Metrics>("/data/metrics.json"),
  ]);
  const metrics = withBenchmark(details, mbb);
  const workload = need<HTMLSelectElement>("#workload");
  const axis = need<HTMLSelectElement>("#axis");
  choices(workload, WORKLOADS);
  choices(axis, AXES);
  const draw = () => {
    recallChart(need("#pareto"), metrics, workload.value, axis.value);
    recallTable(need("#numbers"), metrics, workload.value);
  };
  workload.addEventListener("change", draw);
  axis.addEventListener("change", draw);
  draw();
  fillNumbers(document, metrics);
  erasureTable(need("#residue"), metrics);
  knobTable(need("#knob-k"), metrics, "fault_k", "Where the line for a spike is drawn (512 tokens)");
  knobTable(need("#knob-sure"), metrics, "overconfident", "How often the agent is wrongly sure (512 tokens)");
}

async function counterfactual(): Promise<void> {
  if (!__MOONSHOT__) return need("#whatif").remove();
  whatIfFigure(await getJson<WhatIf>("/data/whatif.json"), need);
}

await Promise.all([figure(), results(), erasureDemo(need), counterfactual()]);
