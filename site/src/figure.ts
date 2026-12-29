import { type Frame, narrate, nextIndex, replay, type Trace } from "./replay";
import { timeline } from "./timeline";

type Need = <T extends Element>(selector: string) => T;

/** The interactive memory timeline with its controls and the panel of what is in context. */
export function memoryFigure(trace: Trace, need: Need, mayAnimate: () => boolean): void {
  const agents: Record<string, Frame[]> = {};
  for (const name of Object.keys(trace.agents)) agents[name] = replay(trace, name);
  const chart = timeline(need("#timeline"), trace);
  const slider = need<HTMLInputElement>("#step");
  const picker = need<HTMLSelectElement>("#agent");
  const play = need<HTMLButtonElement>("#play");
  const status = need<HTMLElement>("#step-status");
  const list = need<HTMLElement>("#context-list");
  let timer: number | undefined;

  const frames = () => agents[picker.value] ?? [];
  const draw = () => {
    const frame = frames()[Number(slider.value)];
    if (!frame) return;
    const { step } = frame;
    chart.draw(frame, frames(), picker.value);
    status.textContent = narrate(frame, trace.budget);
    slider.setAttribute("aria-valuetext", `step ${step.t}`);
    need("#context-size").textContent =
      `${frame.resident.size} pages, ${step.tokens} of ${trace.budget} tokens`;
    need<HTMLElement>("#context-meter").style.width = `${(100 * step.tokens) / trace.budget}%`;
    const fresh = new Set(step.in);
    const order = [...frame.resident].sort((a, b) => Number(fresh.has(b)) - Number(fresh.has(a)) || b - a);
    list.replaceChildren(
      ...order.map((id) => {
        const li = document.createElement("li");
        li.textContent = frame.texts.get(id) ?? "";
        if (fresh.has(id)) li.className = "new";
        return li;
      }),
    );
    need<HTMLElement>("#timeline").dataset.step = String(step.t);
  };
  const go = (index: number) => {
    slider.value = String(index);
    draw();
  };
  const stop = () => {
    window.clearInterval(timer);
    timer = undefined;
    play.textContent = "Play";
  };
  const reset = (index: number) => {
    slider.max = String(frames().length - 1);
    go(index);
  };

  play.addEventListener("click", () => {
    if (timer !== undefined) return stop();
    if (Number(slider.value) >= Number(slider.max)) go(0);
    play.textContent = "Pause";
    // Without animation, "play" still walks through the run, in larger and slower steps.
    const [pace, stride] = mayAnimate() ? [90, 1] : [1000, 10];
    timer = window.setInterval(() => {
      if (Number(slider.value) >= Number(slider.max)) return stop();
      go(Number(slider.value) + stride);
    }, pace);
  });
  slider.addEventListener("input", () => {
    stop();
    draw();
  });
  picker.addEventListener("change", () => {
    stop();
    reset(picker.value === "main" ? trace.fork_at : 0);
  });
  need("#next-fault").addEventListener("click", () => {
    stop();
    go(nextIndex(frames(), Number(slider.value), (s) => s.fault !== undefined && (s.in?.length ?? 0) > 2));
  });
  need("#next-sleep").addEventListener("click", () => {
    stop();
    go(nextIndex(frames(), Number(slider.value), (s) => s.slept !== undefined));
  });
  reset(nextIndex(frames(), 450, (s) => s.fault === "uncertainty" && (s.in?.length ?? 0) > 4));
}
