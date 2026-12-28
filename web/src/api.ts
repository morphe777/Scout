// Client of the API (same origin). Every change carries the app header (CSRF).

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    public info = "",
    public retryAfter?: number,
  ) {
    super(code);
  }
}

let onUnauthorized: () => void = () => {};
export function setUnauthorizedHandler(fn: () => void) {
  onUnauthorized = fn;
}

export async function api<T>(
  path: string,
  init: { method?: string; body?: unknown } = {},
): Promise<T> {
  const method = init.method ?? "GET";
  const headers: Record<string, string> = { Accept: "application/json" };
  if (method !== "GET") headers["X-Scout"] = "1";
  if (init.body !== undefined) headers["Content-Type"] = "application/json";
  let res: Response;
  try {
    res = await fetch(`/api${path}`, {
      method,
      headers,
      credentials: "same-origin",
      body: init.body === undefined ? undefined : JSON.stringify(init.body),
    });
  } catch {
    throw new ApiError(0, "offline");
  }
  if (!res.ok) {
    let code = String(res.status);
    let info = "";
    try {
      const data = await res.json();
      if (typeof data.detail === "string") code = data.detail;
      if (typeof data.info === "string") info = data.info;
    } catch {
      // body is not JSON: keep the status as the code
    }
    if (res.status === 401 && code === "not_authenticated") onUnauthorized();
    const retry = Number(res.headers.get("Retry-After") ?? "") || undefined;
    throw new ApiError(res.status, code, info, retry);
  }
  return (await res.json()) as T;
}

export type Public = {
  app: string;
  setup_required: boolean;
  authenticated: boolean;
  language: "fr" | "en";
};
export type Info = {
  version: string;
  commit: string;
  running: number;
  queued: number;
  models_ready: boolean;
  engines_ready: number;
  web_ready: boolean;
  keys_encrypted: boolean;
};

export type Status =
  "queued" | "running" | "needs_input" | "completed" | "partial" | "failed" | "cancelled";
export type Stage = "plan" | "search" | "select" | "read" | "gaps" | "report" | "verify" | "done";
export type Depth = "quick" | "standard" | "deep";

export type Summary = {
  id: string;
  title: string;
  query: string;
  profile_id: string;
  // Empty until Scout has chosen.
  profile_name: string;
  project: string;
  watch_id: number | null;
  caller: string;
  status: Status;
  stage: Stage;
  // Why no other pass was made. Null: not over, or not known.
  stop_reason: string | null;
  depth: Depth;
  // Only the trusted AI providers were used.
  confidential: boolean;
  created_at: string;
  finished_at: string | null;
  active_s: number;
  cost_eur: number;
  // Null: made before the dollars were kept.
  cost_usd: number | null;
  error: string | null;
  error_detail: string;
  answer: string | null;
};
export type Warning = {
  code: string;
  engine?: string;
  engines?: string[];
  error?: string;
  // A backup that took over.
  type?: CallType;
  model?: string;
  backup?: string;
  count?: number;
  done?: number;
  failed?: number;
  total?: number;
  iteration?: number;
};
export type Check = "supported" | "partly" | "unsupported";
// The reports of version 0.1 were not compared with their sources: no check.
export type Finding = {
  text: string;
  confidence: "high" | "medium" | "low";
  sources: number[];
  check?: Check | null;
  check_reason?: string;
  only_vendors?: boolean;
};
export type Report = {
  answer: string;
  findings: Finding[];
  body: string;
  contradictions: string[];
  gaps: string[];
  next_steps: string[];
  answer_check?: Check | null;
  answer_reason?: string;
};
// How the research was led, counted by the program.
export type Method = {
  queries: number;
  widened: number;
  passes: number;
  planned: number;
  found: number;
  read: number;
  used: number;
  copies: number;
  excerpts: number;
  discarded: number;
  failed: number;
  kinds: Record<string, number>;
  coverage: { question: string; sources: number }[];
};
export type Progress = {
  passes: number;
  pass: number;
  found: number;
  selected: number;
  read: number;
  used: number;
  failed: number;
  queries: number;
  queries_done: number;
};
export type ResearchQuery = {
  id: number;
  iteration: number;
  engine: string;
  text: string;
  angle: string;
  status: "pending" | "done" | "failed";
  results: number | null;
  error: string | null;
  // The shorter query made when this one found nothing.
  widened: string | null;
  // Made again without the period, on the same site.
  undated: number;
};
export type RequestParams = {
  depth: Depth;
  language: string | null;
  // The cap in force, and the one that was asked.
  max_cost_eur?: number | null;
  cap_by_person?: boolean;
  asked_cap_eur?: number | null;
  can_ask: boolean;
  max_age_days?: number | null;
  country?: string | null;
  languages?: string[];
  sites?: string[];
  urls?: string[];
  confidential?: boolean;
};
export type Watch = {
  id: number;
  name: string;
  every: "day" | "week" | "month";
  hour: number;
  // Weekday (0 = Monday) or day of the month.
  day: number;
  enabled: boolean;
  next_at: string | null;
  retry_at: string | null;
  error: string | null;
  request: RequestParams & {
    query: string;
    context: string;
    profile: string | null;
    project: string;
  };
  runs: Summary[];
};
export type FollowUp = {
  id: number;
  at: string;
  question: string;
  status: "pending" | "done" | "failed";
  answer: string | null;
  enough: boolean;
  error: string | null;
};
export type Detail = Summary & {
  context: string;
  params: RequestParams;
  progress: Progress;
  method: Method;
  questions: string[];
  plan: {
    title: string;
    understanding: string;
    assumptions: string[];
    sub_questions: string[];
  } | null;
  report: Report | null;
  warnings: Warning[];
  queries: ResearchQuery[];
  syntheses: { iteration: number; known: string; gaps: string[]; enough: boolean }[];
  events: {
    id: number;
    at: string;
    level: "info" | "warning" | "error";
    code: string;
    data: Record<string, unknown>;
  }[];
  follow_ups: FollowUp[];
  costs: {
    kind: "llm" | "search";
    service: string;
    model: string;
    step: string;
    type: CallType | null;
    ms: number;
    calls: number;
    input_tokens: number;
    output_tokens: number;
    eur: number;
    usd: number | null;
    errors: number;
  }[];
};
export type Source = {
  id: number;
  number: number | null;
  url: string;
  domain: string;
  title: string;
  status: "selected" | "used" | "discarded" | "failed";
  reason: string | null;
  via: string | null;
  // Not read whole: abstract, excerpts, archived, snippet.
  partial: string | null;
  engines: string[];
  published: string | null;
  relevance: number | null;
  trust: number | null;
  trust_reason: string | null;
  kind: string | null;
  bias: string[];
  flags: ("old" | "retracted" | "unreadable" | "hidden")[];
  facts: { text: string; quote: string }[];
  answers: number[];
  copy_of: number | null;
  extract: string | null;
};
export type ProjectResearch = Pick<
  Summary,
  | "id"
  | "title"
  | "profile_id"
  | "profile_name"
  | "depth"
  | "status"
  | "error"
  | "stop_reason"
  | "confidential"
  | "created_at"
  | "finished_at"
  | "active_s"
  | "cost_eur"
  | "cost_usd"
> & { pages_opened: number; pages_failed: number; sources_used: number; warnings: Warning[] };
export type ProjectQuestion = {
  id: number;
  at: string;
  question: string;
  status: "pending" | "done" | "failed";
  answer: string;
  contradictions: string[];
  enough: boolean;
  // One number for a page, and every research that read it.
  sources: {
    n: number;
    url: string;
    title: string;
    in: { research_id: string; research_title: string; source: number }[];
  }[];
  researches: string[];
  researches_left_out: number;
  error: string | null;
};
export type Project = {
  project: string;
  totals: {
    researches: number;
    active_s: number;
    cost_eur: number;
    cost_usd: number | null;
    pages_opened: number;
    pages_failed: number;
    sources_used: number;
    distinct_sources: number;
    distinct_sites: number;
    other_cost_eur: number;
    other_cost_usd: number | null;
  };
  month_spent_eur: number;
  month_cap_eur: number | null;
  researches: ProjectResearch[];
  questions: ProjectQuestion[];
};
export type FieldType = "text" | "number" | "price" | "rating" | "date" | "quote";
export type FieldSpec = {
  key: string;
  label: string;
  type: FieldType;
  help: string;
  required: boolean;
  sum_of: string[];
};
export type RecordSpec = {
  name: string;
  instructions: string;
  fields: FieldSpec[];
  key_fields: string[];
  sort_by: string;
  sort_dir: "asc" | "desc";
  group: boolean;
};
export type DataRow = {
  id: number;
  data: Record<string, string | number | null>;
  unverified: string[];
  // Parts of a total that the page does not give.
  missing: Record<string, string[]>;
  group_id: number | null;
  number: number;
  // Other sources that hold the same item.
  also: number[];
  url: string;
  title: string;
  trust: number;
};
export type Records = {
  spec: RecordSpec | null;
  rows: DataRow[];
  groups: { id: number; title: string; summary: string; items: number; sources: number }[];
};
export type Dashboard = {
  month_eur: number;
  month_cap_eur: number | null;
  month_researches: number;
  month_failed: number;
  month_pages: number;
  watches_failed: { id: number; name: string; error: string; retried: number }[];
  active: Detail[];
  recent: Summary[];
};

export type Profile = {
  name: string;
  description: string;
  method: string;
  query_guide: string;
  trust_guide: string;
  report_guide: string;
  engines: string[];
  preferred_domains: string[];
  excluded_domains: string[];
  languages: string[];
  country: string;
  max_age_days: number | null;
  cache_days: number | null;
  lateral: boolean;
  look_first: boolean;
  citations: boolean;
  links: boolean;
  verify: boolean;
  iterations: number;
  queries: number;
  pages: number;
  max_cost_eur: number | null;
  records: RecordSpec | null;
  // Exceptions to the general models.
  models: Partial<Record<CallType, ModelChoice>>;
};
export type ProfileRow = {
  id: string;
  builtin: boolean;
  modified: boolean;
  enabled: boolean;
  profile: Profile;
  ready_engines: string[];
  researches: number;
};

export type Connector = {
  id: string;
  name: string;
  enabled: boolean;
  ready: boolean;
  cost_usd: number;
  engines: string[];
  options: { key: string; secret: boolean; required: boolean; set: boolean; value: string }[];
  month_calls: number;
  month_errors: number;
  month_eur: number;
  // ready: its last call or test went well. untested: nothing known with these settings.
  state: "off" | "to_set" | "untested" | "failing" | "ready";
  last_error: string | null;
};
export type Provider = {
  id: number;
  name: string;
  base_url: string;
  has_key: boolean;
  free: boolean;
  // May serve the confidential researches.
  trusted: boolean;
  max_parallel: number;
  timeout_s: number;
};
export type ModelChoice = {
  provider_id: number;
  model: string;
  input_usd: number | null;
  output_usd: number | null;
};
export const CALL_TYPES = ["reflection", "sorting", "reading", "writing", "checking"] as const;
export type CallType = (typeof CALL_TYPES)[number];
// null: the fast or the strong model; no backup.
export type TypeModels = { model: ModelChoice | null; backup: ModelChoice | null };
export type ProviderModel = {
  id: string;
  input_usd: number | null;
  output_usd: number | null;
  context: number | null;
};
export type Settings = {
  language: "fr" | "en";
  research_cap_eur: number | null;
  month_cap_eur: number | null;
  usd_eur: number;
  rate_auto: boolean;
  // Day of the bank's rate, null when it was typed.
  rate_day: string | null;
  rate_error: string | null;
  parallel_researches: number;
  parallel_pages: number;
  page_chars: number;
  cache_days: number;
  retention_days: number | null;
  fast_model: ModelChoice | null;
  smart_model: ModelChoice | null;
  call_models: Partial<Record<CallType, TypeModels>>;
  // The report would be checked by the model that wrote it.
  same_checker: boolean;
  webhook_url: string;
  public_url: string;
  webhook_error: string | null;
};
export type Token = {
  id: number;
  name: string;
  hint: string;
  access: "read" | "write";
  month_cap_eur: number | null;
  project: string;
  created_at: string;
  expires_at: string | null;
  revoked_at: string | null;
  last_used_at: string | null;
  researches: number;
  month_eur: number;
};
export type SpendingLine = {
  name: string;
  eur: number;
  usd: number | null;
  calls: number;
  tokens: number;
  errors: number;
  researches: number;
  // By type of call only.
  avg_ms?: number;
};
export type Spending = {
  month: string;
  total_eur: number;
  total_usd: number | null;
  estimated_eur: number;
  month_cap_eur: number | null;
  days: { day: string; eur: number }[];
  by_type: SpendingLine[];
  by_service: SpendingLine[];
  by_profile: SpendingLine[];
  by_caller: SpendingLine[];
  by_project: SpendingLine[];
  project_caps: Record<string, number | null>;
};
