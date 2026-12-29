import { table } from "./chart";
import { el } from "./svg";

export interface WhatIfPage {
  id: number;
  kind: "fact" | "event" | "summary";
  epoch: number;
  t: number;
  about: string;
  text: string;
  sources: number[];
}

export interface Held {
  pages: number[];
  /** Outdated or compacted. */
  cold: number[];
}

export interface Scenario extends Held {
  name: string;
  title: string;
  without: number[];
  beliefs: { about: [string, string]; before: string | null; after: string | null }[];
}

export interface WhatIf {
  steps: number;
  epoch_steps: number;
  pages: WhatIfPage[];
  original: Held;
  scenarios: Scenario[];
}

export interface Change {
  /** Pages derived from what was left out. */
  lost: number[];
  /** Pages derived again from the rest. */
  rewritten: number[];
  shared: number;
}

export function changeOf(data: WhatIf, scenario: Scenario): Change {
  const before = new Set(data.original.pages);
  const after = new Set(scenario.pages);
  const left = new Set(scenario.without);
  return {
    lost: data.original.pages.filter((p) => !after.has(p) && !left.has(p)),
    rewritten: scenario.pages.filter((p) => !before.has(p)),
    shared: scenario.pages.filter((p) => before.has(p)).length,
  };
}

const W = 500;
const LEFT = 78;
const TOP = 20;
const ROW = 24;

function memory(data: WhatIf, held: Held, look: (id: number) => string, title: string): HTMLElement {
  const rows = ["", ...[...new Set(data.pages.map((p) => p.about).filter(Boolean))].sort()];
  const x = (t: number) => LEFT + (t / data.steps) * (W - LEFT - 6);
  const bottom = TOP + ROW * rows.length;
  const svg = el("svg", { viewBox: `0 0 ${W} ${bottom + 38}`, role: "img", "aria-label": title });
  for (let t = 0; t < data.steps; t += data.epoch_steps) {
    const width = x(t + data.epoch_steps) - x(t) - 2;
    el("rect", { x: x(t), y: TOP, width, height: bottom - TOP, class: "band" }, svg);
    el("text", { x: x(t), y: bottom + 16, "text-anchor": "middle" }, svg).textContent = String(t);
  }
  el("text", { x: (LEFT + W) / 2, y: bottom + 33, "text-anchor": "middle" }, svg).textContent = "step";
  rows.forEach((name, i) => {
    const y = TOP + ROW * (i + 0.5);
    el("line", { x1: LEFT, x2: W - 6, y1: y, y2: y, class: "row" }, svg);
    el("text", { x: LEFT - 8, y: y + 4, "text-anchor": "end" }, svg).textContent = name || "overview";
  });
  const cold = new Set(held.cold);
  const span = data.epoch_steps;
  for (const page of data.pages) {
    const mark = look(page.id);
    if (!mark) continue;
    const y = TOP + ROW * (rows.indexOf(page.about) + 0.5);
    const shape =
      page.kind === "summary"
        ? { x: x(page.epoch * span) + 3, y: y + 5, width: x(span) - x(0) - 8, height: 5 }
        : { x: x(page.t) - 1.5, y: y - 9, width: 3, height: 12 };
    const faded = cold.has(page.id) && mark === "same" ? " faded" : "";
    const node = el("rect", { ...shape, rx: 1, class: `wi ${mark}${faded}`, "data-look": mark }, svg);
    el("title", {}, node).textContent = page.text;
  }
  const figure = document.createElement("figure");
  const caption = document.createElement("figcaption");
  caption.textContent = title;
  figure.append(caption, svg);
  return figure;
}

/** One summary before and after, with the lines that only one of them has. */
function summaryPair(data: WhatIf, change: Change): HTMLElement[] {
  const pages = new Map(data.pages.map((p) => [p.id, p]));
  const summaries = (ids: number[]) =>
    ids.flatMap((id) => pages.get(id) ?? []).filter((p) => p.kind === "summary");
  const after = summaries(change.rewritten)[0];
  const before = summaries(change.lost).find((p) => p.epoch === after?.epoch && p.about === after.about);
  if (!before || !after) return [];
  const card = (title: string, page: WhatIfPage, other: WhatIfPage) => {
    const box = document.createElement("div");
    const head = document.createElement("h4");
    head.textContent = title;
    const list = document.createElement("ul");
    list.className = "context";
    const others = new Set(other.text.split("\n"));
    for (const line of page.text.split("\n")) {
      const li = document.createElement("li");
      li.textContent = line;
      if (!others.has(line)) li.className = "new";
      list.append(li);
    }
    box.append(head, list);
    return box;
  };
  return [card("A summary, as it is", before, after), card("The same summary, written again", after, before)];
}

export function describeChange(scenario: Scenario, change: Change): string {
  const s = (n: number, one: string) => `${n} ${one}${n === 1 ? "" : "s"}`;
  return (
    `Left out: ${s(scenario.without.length, "memory").replace("memorys", "memories")}. ` +
    `${s(change.lost.length, "derived page")} went with it, ${change.rewritten.length} ` +
    `${change.rewritten.length === 1 ? "was" : "were"} written again, and ${s(change.shared, "page")} ` +
    "are shared with the original."
  );
}

type Need = <T extends Element>(selector: string) => T;

export function whatIfFigure(data: WhatIf, need: Need): void {
  const picker = need<HTMLSelectElement>("#whatif-choice");
  for (const s of data.scenarios) picker.add(new Option(s.title, s.name));
  const draw = () => {
    const scenario = data.scenarios.find((s) => s.name === picker.value);
    if (!scenario) return;
    const change = changeOf(data, scenario);
    const [left, lost, rewritten] = [scenario.without, change.lost, change.rewritten].map((x) => new Set(x));
    const [before, after] = [new Set(data.original.pages), new Set(scenario.pages)];
    const original = (id: number) =>
      !before.has(id) ? "" : left?.has(id) ? "left" : lost?.has(id) ? "lost" : "same";
    const fork = (id: number) => {
      if (rewritten?.has(id)) return "rewritten";
      return after.has(id) ? "same" : left?.has(id) ? "hole" : "";
    };
    need("#whatif-status").textContent = describeChange(scenario, change);
    need("#whatif-memories").replaceChildren(
      memory(data, data.original, original, "The memory as it is"),
      memory(data, scenario, fork, "The memory that never heard it"),
    );
    need("#whatif-summary").replaceChildren(...summaryPair(data, change));
    const host = need<HTMLElement>("#whatif-beliefs");
    if (scenario.beliefs.length === 0) {
      host.textContent = "No current fact changes; only the summaries do.";
    } else {
      table(
        host,
        "What it believes now",
        ["About", "As it is", "Never heard it"],
        scenario.beliefs.map((b) => [b.about.join(", "), b.before ?? "nothing", b.after ?? "nothing"]),
      );
    }
    need<HTMLElement>("#whatif").dataset.scenario = scenario.name;
  };
  picker.addEventListener("change", draw);
  draw();
}
