export interface MbbPoint {
  budget: number;
  quality: number;
  ci_low: number;
  ci_high: number;
  n: number;
}

export interface Mbb {
  runs: { method: string; points: MbbPoint[] }[];
  generated_by: string;
}

/** One method on one workload at one budget, from `metrics.json`. */
export interface Row extends MbbPoint {
  method: string;
  workload: string;
  fact_recall: number;
  event_recall: number;
  stale_rate: number;
  loaded_tokens_per_step: number;
  context_tokens_per_step: number;
  fault_rate: number;
  hot_share: number;
}

export interface KnobRow extends Row {
  knob: "fault_k" | "overconfident";
  value: number;
}

export interface ErasureRow extends MbbPoint {
  method: string;
  backup_residue: number;
  verified?: number;
}

export interface Metrics {
  generated_by: string;
  steps_per_run: number;
  runs_per_workload: number;
  rows: Row[];
  knobs: KnobRow[];
  erasure: { steps: number; erasures_per_run: number; rows: ErasureRow[] };
}

export async function getJson<T>(path: string): Promise<T> {
  const res = await fetch(path);
  if (!res.ok) throw new Error(`${path}: HTTP ${res.status}`);
  return (await res.json()) as T;
}
