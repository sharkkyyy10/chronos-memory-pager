import { type Frame, type PageState, stateOf, type Trace, type TracePage } from "./replay";
import { el } from "./svg";

const W = 900;
const LEFT = 88;
const RIGHT = 12;
const TOP = 22;
const ROW = 29;
const SIGNAL = 72;

export interface Timeline {
  draw(frame: Frame, frames: Frame[], agent: string): void;
}

/** Memory over time: one row per person, one mark per page, one band per epoch. */
export function timeline(host: HTMLElement, trace: Trace): Timeline {
  const people = [...new Set(trace.pages.map((p) => p.about).filter(Boolean))].sort();
  const rows = ["", ...people];
  const total = trace.agents.main?.length ?? 1;
  const x = (t: number) => LEFT + (t / total) * (W - LEFT - RIGHT);
  const y = (about: string) => TOP + ROW * (rows.indexOf(about) + 0.5);
  const forkY = TOP + ROW * rows.length + 22;
  const base = forkY + 30 + SIGNAL;
  const H = base + 34;
  const svg = el("svg", {
    viewBox: `0 0 ${W} ${H}`,
    role: "img",
    "aria-label":
      "Memory pages over time, one row per person. The text above says what happens at this step.",
  });
  const label = (text: string, at: number) => {
    el("text", { x: LEFT - 8, y: at + 4, "text-anchor": "end" }, svg).textContent = text;
  };

  const bands = Array.from({ length: Math.ceil(total / trace.epoch_steps) }, (_, e) => {
    const from = x(e * trace.epoch_steps);
    const width = x(Math.min(total, (e + 1) * trace.epoch_steps)) - from - 2;
    el("text", { x: from + 2, y: 14 }, svg).textContent = `epoch ${e}`;
    return el("rect", { x: from, y: TOP, width, height: ROW * rows.length, class: "band" }, svg);
  });
  for (const name of rows) {
    el("line", { x1: LEFT, x2: W - RIGHT, y1: y(name), y2: y(name), class: "row" }, svg);
    label(name || "overview", y(name));
  }

  const start = x(trace.fork_at);
  const end = x(trace.fork_at + (trace.agents.scout?.length ?? 0));
  const branch = el("path", { d: `M${start} ${TOP}V${forkY - 10}q0 10 10 10H${end}`, class: "branch" }, svg);
  label("fork", forkY);

  const span = trace.epoch_steps;
  const marks = trace.pages.map((page) => {
    const mine = page.by === "main" ? "" : " scout";
    const at = page.by === "main" ? y(page.about) : forkY;
    const shape =
      page.kind === "summary"
        ? { x: x(page.epoch * span) + 3, width: x(span) - x(0) - 8, height: 6, y: at + (mine ? 9 : 7) }
        : { x: x(page.t) - 2, width: 4, height: 14, y: at - 9 };
    const node = el("rect", { ...shape, rx: 1, class: `pg ${page.kind}${mine}` }, svg);
    return { page, node, state: "" as PageState | "" };
  });

  const level = (u: number) => base - u * SIGNAL;
  label("unsure", level(1) + 4);
  label("sure", level(0) - 4);
  const faults = el("path", { class: "fault" }, svg);
  const limit = el("polyline", { class: "limit" }, svg);
  const signal = el("polyline", { class: "signal" }, svg);
  for (let t = 0; t <= total; t += span) {
    el("text", { x: x(t), y: base + 16, "text-anchor": t === total ? "end" : "middle" }, svg).textContent =
      String(t);
  }
  el("text", { x: (LEFT + W) / 2, y: H - 3, "text-anchor": "middle" }, svg).textContent = "step";
  const halos = el("g", {}, svg);
  const now = el("line", { y1: TOP, y2: base, class: "now" }, svg);
  host.replaceChildren(svg);

  const visible = (page: TracePage, agent: string) =>
    page.by === "main" ? agent === "main" || page.born < trace.fork_at : true;

  return {
    draw(frame, frames, agent) {
      const { t } = frame.step;
      const fresh = new Set(frame.step.fault ? frame.step.in : []);
      halos.replaceChildren();
      for (const mark of marks) {
        const state = visible(mark.page, agent) ? stateOf(mark.page, frame) : "unborn";
        if (state !== mark.state) {
          mark.node.dataset.state = state;
          mark.state = state;
        }
        if (fresh.has(mark.page.id)) {
          const box = mark.node;
          const cx = Number(box.getAttribute("x")) + Number(box.getAttribute("width")) / 2;
          const cy = Number(box.getAttribute("y")) + Number(box.getAttribute("height")) / 2;
          el("circle", { cx, cy, r: 11, class: "halo" }, halos);
        }
      }
      bands.forEach((band, e) => {
        band.classList.toggle("slept", frame.slept.has(e));
      });
      branch.setAttribute("visibility", t >= trace.fork_at ? "visible" : "hidden");
      const past = frames.filter((f) => f.step.t <= t).map((f) => f.step);
      signal.setAttribute("points", past.map((s) => `${x(s.t)},${level(s.u)}`).join(" "));
      limit.setAttribute("points", past.map((s) => `${x(s.t)},${level(s.limit)}`).join(" "));
      const hits = past.filter((s) => s.fault);
      faults.setAttribute("d", hits.map((s) => `M${x(s.t)} ${base}v-10`).join(""));
      now.setAttribute("x1", String(x(t)));
      now.setAttribute("x2", String(x(t)));
    },
  };
}
