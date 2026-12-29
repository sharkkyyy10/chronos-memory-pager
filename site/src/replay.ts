export interface TracePage {
  id: number;
  by: string;
  kind: "fact" | "event" | "summary";
  epoch: number;
  t: number;
  born: number;
  tokens: number;
  text: string;
  about: string;
  sources: number[];
}

/** One step of one agent. Lists are left out when nothing changed. */
export interface TraceStep {
  t: number;
  query: string;
  u: number;
  limit: number;
  tokens: number;
  count: number;
  fault?: "uncertainty" | "entity";
  deep?: boolean;
  in?: number[];
  out?: number[];
  cold?: number[];
  warm?: number[];
  text?: Record<string, string>;
  slept?: number[];
  probe?: { gold: string; answer: string | null };
}

export interface Trace {
  budget: number;
  epoch_steps: number;
  fork_at: number;
  workload: string;
  pages: TracePage[];
  agents: Record<string, TraceStep[]>;
}

export interface Frame {
  step: TraceStep;
  resident: ReadonlySet<number>;
  cold: ReadonlySet<number>;
  /** Pages as shown in context, by id. */
  texts: ReadonlyMap<number, string>;
  /** Epochs consolidated so far. */
  slept: ReadonlySet<number>;
}

/** Everything one agent went through. A child starts from the parent's state at the fork. */
export function replay(trace: Trace, agent: string): Frame[] {
  const parent = agent === "main" ? undefined : replay(trace, "main")[trace.fork_at - 1];
  const cold = new Set(parent?.cold);
  const resident = new Set<number>();
  const texts = new Map<number, string>();
  const slept = new Set(parent?.slept);
  return (trace.agents[agent] ?? []).map((step) => {
    for (const id of step.in ?? []) resident.add(id);
    for (const id of step.out ?? []) resident.delete(id);
    for (const id of step.cold ?? []) cold.add(id);
    for (const id of step.warm ?? []) cold.delete(id);
    for (const [id, text] of Object.entries(step.text ?? {})) texts.set(Number(id), text);
    for (const epoch of step.slept ?? []) slept.add(epoch);
    return {
      step,
      resident: new Set(resident),
      cold: new Set(cold),
      texts: new Map(texts),
      slept: new Set(slept),
    };
  });
}

export type PageState = "unborn" | "hot" | "cold" | "resident";

export function stateOf(page: TracePage, frame: Frame): PageState {
  if (page.born > frame.step.t) return "unborn";
  if (frame.resident.has(page.id)) return "resident";
  return frame.cold.has(page.id) ? "cold" : "hot";
}

/** One sentence about what happened at a step. */
export function narrate(frame: Frame, budget: number): string {
  const { step } = frame;
  const parts = [`Step ${step.t}: “${step.query}”`];
  if (step.fault) {
    const why =
      step.fault === "entity"
        ? "a name that nothing in context mentions"
        : `uncertainty ${step.u.toFixed(2)} is above ${step.limit.toFixed(2)}`;
    parts.push(`${step.deep ? "Two page faults" : "Page fault"}: ${why}.`);
  } else {
    parts.push(`No fault, uncertainty ${step.u.toFixed(2)}.`);
  }
  if (step.slept) parts.push(`Asleep: epoch ${step.slept.join(", ")} was compacted.`);
  if (step.probe) {
    const { gold, answer } = step.probe;
    parts.push(
      answer === gold ? `Answer: ${gold}, correct.` : `Answer: ${answer ?? "none"}; right is ${gold}.`,
    );
  }
  parts.push(`${step.tokens} of ${budget} tokens in use.`);
  return parts.join(" ");
}

/** The next step after `from` for which `test` holds, starting over at the end. */
export function nextIndex(frames: Frame[], from: number, test: (step: TraceStep) => boolean): number {
  for (let i = 1; i <= frames.length; i++) {
    const at = (from + i) % frames.length;
    const frame = frames[at];
    if (frame && test(frame.step)) return at;
  }
  return from;
}
