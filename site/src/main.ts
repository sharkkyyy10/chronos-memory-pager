import "@fontsource/newsreader/400.css";
import "@fontsource/newsreader/600.css";
import "@fontsource/ibm-plex-mono/400.css";
import "@fontsource/ibm-plex-mono/500.css";
import "./style.css";
import { lineChart, table } from "./chart";
import { getJson, type Mbb } from "./data";
import { watchMotion } from "./motion";

const COLOURS = ["#b7642b", "#2f6f8f", "#6b7280", "#4d7c3a", "#8b5aa8", "#c79a2b", "#0f766e"];

function need<T extends Element>(selector: string): T {
  const node = document.querySelector<T>(selector);
  if (!node) throw new Error(`missing element ${selector}`);
  return node;
}

watchMotion();
const mbb = await getJson<Mbb>("/data/mbb.json");
const name = (method: string) => method.replace("baseline:", "").replaceAll("_", " ");
lineChart(need("#pareto"), {
  title: "Recall of the current value against context budget",
  xLabel: "Context budget (tokens)",
  yLabel: "Recall of the current value",
  xTicks: [128, 256, 512, 1024, 2048],
  xFormat: String,
  log: true,
  series: mbb.runs.map((run, i) => ({
    name: name(run.method),
    color: COLOURS[i % COLOURS.length] as string,
    points: run.points.map((p) => ({
      x: p.budget,
      y: p.quality,
      lo: p.ci_low,
      hi: p.ci_high,
      what: `${p.budget} tokens`,
    })),
  })),
  note: `Source: results/mbb.json (${mbb.generated_by}). Bands are bootstrap 95% intervals.`,
});
table(
  need("#numbers"),
  "Every point of the chart",
  ["Method", ...(mbb.runs[0]?.points.map((p) => String(p.budget)) ?? [])],
  mbb.runs.map((run) => [name(run.method), ...run.points.map((p) => p.quality.toFixed(3))]),
);
