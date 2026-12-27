import { LoaderCircleIcon } from "lucide-react";
import type { Detail, Status, Warning } from "@/api";
import { type Key, type T, useI18n } from "@/i18n";
import { cn } from "@/lib/utils";
import { Badge, type Tone } from "./layout-parts";

const TONE: Record<Status, Tone> = {
  queued: "neutral",
  running: "info",
  needs_input: "warning",
  completed: "success",
  partial: "warning",
  failed: "danger",
  cancelled: "neutral",
};
export const isActive = (s: Status) => s === "queued" || s === "running";

export function StatusBadge({ status }: { status: Status }) {
  const { t } = useI18n();
  return (
    <Badge tone={TONE[status]}>
      {status === "running" && (
        <LoaderCircleIcon className="size-3.5 motion-safe:animate-spin" aria-hidden="true" />
      )}
      {t(`status.${status}`)}
    </Badge>
  );
}

const STAGES = ["plan", "search", "read", "gaps", "report"] as const;

// Where a research is, step by step, with the figures of the moment.
export function ProgressSteps({ r }: { r: Detail }) {
  const { t } = useI18n();
  const p = r.progress;
  const stage = r.stage === "select" ? "read" : r.stage === "verify" ? "report" : r.stage;
  const now = stage === "done" ? STAGES.length : STAGES.indexOf(stage as (typeof STAGES)[number]);
  return (
    <div className="flex flex-col gap-3">
      <ol className="grid grid-cols-5 gap-1.5">
        {STAGES.map((s, i) => (
          <li
            key={s}
            aria-current={i === now ? "step" : undefined}
            className="flex flex-col gap-1.5 text-xs"
          >
            <span
              className={cn(
                "h-1.5 rounded-full",
                i < now ? "bg-info" : i === now ? "bg-info motion-safe:animate-pulse" : "bg-muted",
              )}
            />
            <span className={i === now ? "font-medium" : "text-muted-foreground"}>
              {t(`stage.${s}`)}
            </span>
          </li>
        ))}
      </ol>
      <p className="text-sm text-muted-foreground" aria-live="polite">
        {r.stage === "plan" || r.stage === "verify"
          ? t(`progress.${r.stage}`)
          : [
              t("progress.pass", { n: Math.max(1, p.pass), total: p.passes }),
              t("progress.queries", { n: p.queries_done, total: p.queries }),
              t("progress.pages", { n: p.read, total: p.selected }),
              t("progress.used", { n: p.used }),
            ].join(" · ")}
      </p>
    </div>
  );
}

export function codeText(
  t: T,
  prefix: string,
  code: string,
  vars?: Record<string, string>,
): string {
  const key = `${prefix}.${code}` as Key;
  const text = t(key, vars);
  return text === key ? code : text;
}

export function warningText(t: T, w: Warning): string {
  const text = codeText(t, "warning", w.code, {
    engine: w.engine ? codeText(t, "engine", w.engine) : "",
    engines: (w.engines ?? []).map((e) => codeText(t, "engine", e)).join(", "),
    error: w.error ? codeText(t, "error", w.error) : "",
    type: w.type ? t(`type_of_call.${w.type}`) : "",
    model: w.model ?? "",
    backup: w.backup ?? "",
    count: String(w.count ?? ""),
    done: String(w.done ?? ""),
    failed: String(w.failed ?? ""),
    total: String(w.total ?? ""),
    iteration: String(w.iteration ?? ""),
  });
  return w.error ? text : text.replace(/\s*:\s*$/, "."); // older ones have no reason
}
