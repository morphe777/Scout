import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useSearch } from "@tanstack/react-router";
import { ExternalLinkIcon } from "lucide-react";
import { useState } from "react";
import { api, type Project, type ProjectQuestion, type ProjectResearch } from "@/api";
import { ErrorText } from "@/components/error-text";
import { Badge, Card, Loading, Notice, PageHeader } from "@/components/layout-parts";
import { Report } from "@/components/markdown";
import { type Column, SortableTable } from "@/components/sortable-table";
import { codeText, isActive, StatusBadge, warningText } from "@/components/status";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { dateTime, dollars, duration, euros, num } from "@/format";
import { useI18n } from "@/i18n";

function Totals({ p }: { p: Project }) {
  const { t, lang } = useI18n();
  const x = p.totals;
  const cap = p.month_cap_eur;
  const rows: [string, string, string?][] = [
    [
      t("project.cost"),
      euros(lang, x.cost_eur),
      x.cost_usd == null ? t("cost.noDollars") : dollars(lang, x.cost_usd),
    ],
    [t("project.other"), euros(lang, x.other_cost_eur), t("project.other.text")],
    [
      t("project.month"),
      euros(lang, p.month_spent_eur),
      cap == null ? t("home.noCap") : t("home.cap", { cap: euros(lang, cap) }),
    ],
    [
      t("project.sources"),
      num(lang, x.distinct_sources),
      t("project.sources.text", { sites: x.distinct_sites, used: x.sources_used }),
    ],
    [t("project.pages"), num(lang, x.pages_opened), t("project.pages.text", { n: x.pages_failed })],
    [t("project.time"), duration(x.active_s)],
  ];
  return (
    <Card title={t("project.totals")}>
      <dl className="grid gap-x-6 gap-y-4 sm:grid-cols-2 lg:grid-cols-3">
        {rows.map(([label, value, more]) => (
          <div key={label} className="flex flex-col gap-0.5">
            <dt className="text-sm text-muted-foreground">{label}</dt>
            <dd className="text-lg font-semibold tabular-nums">{value}</dd>
            {more && <dd className="text-[13px] text-muted-foreground">{more}</dd>}
          </div>
        ))}
      </dl>
    </Card>
  );
}

function Researches({ rows }: { rows: ProjectResearch[] }) {
  const { t, lang } = useI18n();
  const columns: Column<ProjectResearch>[] = [
    {
      key: "title",
      label: t("list.title"),
      className: "w-full min-w-48",
      value: (r) => r.title,
      render: (r) => (
        <>
          <Link
            to="/researches/$researchId"
            params={{ researchId: r.id }}
            className="focus-ring rounded-sm font-medium hover:underline"
          >
            {r.title}
          </Link>
          <span className="block text-[13px] text-muted-foreground">
            {r.profile_name || t("new.profile.auto")} · {t(`depth.${r.depth}`)}
            {r.stop_reason && ` · ${codeText(t, "stop", r.stop_reason)}`}
          </span>
          {r.warnings.length > 0 && (
            <details className="text-[13px] text-warning">
              <summary className="focus-ring rounded-sm">
                {t("project.warnings", { n: r.warnings.length })}
              </summary>
              <ul className="flex list-disc flex-col gap-1 py-1 pl-5">
                {r.warnings.map((w) => (
                  <li key={JSON.stringify(w)}>{warningText(t, w)}</li>
                ))}
              </ul>
            </details>
          )}
        </>
      ),
    },
    {
      key: "status",
      label: t("list.status"),
      value: (r) => t(`status.${r.status}`),
      render: (r) => <StatusBadge status={r.status} />,
    },
    {
      key: "date",
      label: t("list.date"),
      className: "whitespace-nowrap max-md:hidden",
      value: (r) => r.created_at,
      render: (r) => dateTime(lang, r.created_at),
    },
    {
      key: "sources",
      label: t("project.used"),
      align: "right",
      className: "max-sm:hidden",
      value: (r) => r.sources_used,
      render: (r) => `${num(lang, r.sources_used)} / ${num(lang, r.pages_opened)}`,
    },
    {
      key: "duration",
      label: t("list.duration"),
      align: "right",
      className: "whitespace-nowrap max-lg:hidden",
      value: (r) => r.active_s,
      render: (r) => duration(r.active_s),
    },
    {
      key: "cost",
      label: t("list.cost"),
      align: "right",
      className: "whitespace-nowrap max-sm:hidden",
      value: (r) => r.cost_eur,
      render: (r) => euros(lang, r.cost_eur),
    },
  ];
  return (
    <Card title={t("project.researches", { n: rows.length })}>
      <SortableTable
        rows={rows}
        columns={columns}
        rowKey={(r) => r.id}
        initial={{ key: "date", dir: "desc" }}
        empty={t("home.empty")}
      />
    </Card>
  );
}

function Answer({ q }: { q: ProjectQuestion }) {
  const { t } = useI18n();
  const place = (n: number) => `answer-${q.id}-${n}`;
  const see = (n: number) => {
    const line = document.getElementById(place(n));
    line?.scrollIntoView({ block: "center" });
    line?.querySelector("a")?.focus({ preventScroll: true });
  };
  return (
    <>
      <Report text={q.answer} onSource={see} />
      {q.contradictions.length > 0 && (
        <div className="flex flex-col gap-2">
          <h4 className="text-sm font-semibold">{t("report.contradictions")}</h4>
          <Report text={q.contradictions.map((x) => `- ${x}`).join("\n")} onSource={see} />
        </div>
      )}
      {(!q.enough || q.researches_left_out > 0) && (
        <Notice tone="warning">
          {!q.enough && <p>{t("project.notEnough")}</p>}
          {q.researches_left_out > 0 && (
            <p>{t("project.leftOut", { n: q.researches_left_out, read: q.researches.length })}</p>
          )}
        </Notice>
      )}
      <ul className="flex flex-col gap-2 text-sm">
        {q.sources.map((s) => (
          <li key={s.n} id={place(s.n)} className="grid grid-cols-[auto_1fr] items-start gap-x-2">
            <Badge>{s.n}</Badge>
            <div className="min-w-0">
              <a
                href={s.url}
                target="_blank"
                rel="noreferrer noopener"
                className="focus-ring rounded-sm font-medium break-words hover:underline"
              >
                {s.title || s.url}{" "}
                <ExternalLinkIcon className="inline size-3" aria-label={t("source.open")} />
              </a>
              <span className="block text-[13px] text-muted-foreground">
                {s.in.map((x, i) => (
                  <span key={`${x.research_id}-${x.source}`}>
                    {i > 0 && " · "}
                    <Link
                      to="/researches/$researchId"
                      params={{ researchId: x.research_id }}
                      className="focus-ring rounded-sm hover:underline"
                    >
                      {x.research_title}
                    </Link>{" "}
                    {t("project.sourceOf", { n: x.source })}
                  </span>
                ))}
              </span>
            </div>
          </li>
        ))}
      </ul>
    </>
  );
}

function Questions({ p, onDone }: { p: Project; onDone: () => void }) {
  const { t, lang } = useI18n();
  const [question, setQuestion] = useState("");
  const pending = p.questions.some((q) => q.status === "pending");
  const ask = useMutation({
    // The answer comes with the project, read again until it is there.
    mutationFn: (text: string) =>
      api("/projects/questions", {
        method: "POST",
        body: { project: p.project, question: text, wait: 0 },
      }),
    onSuccess: () => {
      setQuestion("");
      onDone();
    },
  });
  return (
    <Card title={t("project.ask")} text={t("project.ask.text")}>
      <form
        className="flex flex-col gap-3"
        onSubmit={(e) => {
          e.preventDefault();
          ask.mutate(question);
        }}
      >
        <Textarea
          aria-label={t("follow.question")}
          placeholder={t("project.ask.placeholder")}
          required
          minLength={3}
          maxLength={2000}
          className="min-h-16"
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
        />
        <ErrorText error={ask.error} />
        <div>
          <Button type="submit" disabled={ask.isPending || pending}>
            {t("follow.ask")}
          </Button>
        </div>
      </form>
      {p.questions.map((q) => (
        <article key={q.id} className="flex flex-col gap-3 border-l-2 pl-4">
          <div>
            <h3 className="font-medium break-words">{q.question}</h3>
            <p className="text-[13px] text-muted-foreground">{dateTime(lang, q.at)}</p>
          </div>
          {q.status === "pending" && (
            <p className="text-sm text-muted-foreground" role="status">
              {t("follow.pending")}
            </p>
          )}
          {q.status === "failed" && (
            <Notice tone="danger">
              <p>{codeText(t, "error", q.error ?? "internal")}</p>
              <Button
                variant="outline"
                size="sm"
                className="mt-2 text-foreground"
                disabled={ask.isPending || pending}
                onClick={() => ask.mutate(q.question)}
              >
                {t("follow.retry")}
              </Button>
            </Notice>
          )}
          {q.status === "done" && <Answer q={q} />}
        </article>
      ))}
    </Card>
  );
}

export function ProjectPage() {
  const { t } = useI18n();
  const { name } = useSearch({ from: "/project" });
  const qc = useQueryClient();
  const key = ["project", name];
  const project = useQuery({
    queryKey: key,
    queryFn: () => api<Project>(`/projects/detail?${new URLSearchParams({ name })}`),
    refetchInterval: (x) =>
      x.state.data?.questions.some((q) => q.status === "pending")
        ? 2000
        : x.state.data?.researches.some((r) => isActive(r.status))
          ? 5000
          : false,
  });
  const p = project.data;
  if (!p)
    return project.error ? (
      <>
        <PageHeader back="/researches" title={name} />
        <ErrorText error={project.error} />
      </>
    ) : (
      <Loading />
    );
  return (
    <>
      <PageHeader back="/researches" title={p.project} text={t("project.text")} />
      <Totals p={p} />
      <Questions p={p} onDone={() => qc.invalidateQueries({ queryKey: key })} />
      <Researches rows={p.researches} />
    </>
  );
}
