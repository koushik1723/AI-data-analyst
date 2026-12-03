// Mirrors the FastAPI response models in backend/app/main.py.

export type ChartType = "bar" | "line" | "pie" | "kpi" | "table";

export interface ChartSpec {
  type: ChartType;
  x: string | null;
  y: string[];
  title: string;
  /** Plot only the rows where `column` equals `equals` (e.g. one breakdown of a mixed table). */
  filter?: { column: string; equals: string } | null;
}

export type Cell = string | number | boolean | null;

export interface ChatResult {
  request_id: string;
  thread_id: string;
  status: "ok" | "unanswerable" | "failed" | "blocked";
  answer: string;
  sql: string | null;
  columns: string[];
  rows: Cell[][];
  chart_spec: ChartSpec | null;
  attempts: number;
  warnings: string[];
}

/** One `step` SSE event: a pipeline node finished. */
export interface Step {
  node: string;
  label: string;
  attempt?: number;
  ok?: boolean;
  error?: string;
}

/** One question and everything shown under it. */
export interface Turn {
  id: string;
  question: string;
  steps: Step[];
  result?: ChatResult;
  error?: string;
  pending: boolean;
}
