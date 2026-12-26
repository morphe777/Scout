import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate, useSearch } from "@tanstack/react-router";
import { ArrowRightIcon, CheckIcon } from "lucide-react";
import { type FormEvent, useState } from "react";
import { api, type Dashboard, type Detail, type Summary, type Token } from "@/api";
import { ErrorText } from "@/components/error-text";
import { Bar, Card, Empty, Loading, Notice, PageHeader, Stat } from "@/components/layout-parts";
import {
  emptyRequest,
  filledRequest,
  RequestFields,
  type RequestForm,
  requestBody,
} from "@/components/request-fields";
import { codeText, ProgressSteps, StatusBadge } from "@/components/status";
import { Button } from "@/components/ui/button";
import { dateTime, euros, num } from "@/format";
import { useI18n } from "@/i18n";
import { cn } from "@/lib/utils";
import { useInfo } from "./layout";

function Checklist() {
  const { t } = useI18n();
  const info = useInfo();
  const tokens = useQuery({ queryKey: ["tokens"], queryFn: () => api<Token[]>("/tokens") });
  if (!info || !tokens.data) return null;
  const steps = [
    { done: info.models_ready, to: "/administration", key: "models" },
    { done: info.web_ready, to: "/engines", key: "engines" },
    { done: tokens.data.some((x) => !x.revoked_at), to: "/access", key: "token" },
  ] as const;
  if (steps.every((s) => s.done)) return null;
  return (
    <Card title={t("start.title")} text={t("start.text")}>
      <ol className="flex flex-col gap-1">
        {steps.map((s, i) => (
          <li key={s.key}>
            <Link
              to={s.to}
              className="focus-ring flex items-center gap-3 rounded-md px-2 py-2 hover:bg-accent"
            >
              <span
                className={cn(
                  "flex size-6 shrink-0 items-center justify-center rounded-full text-xs font-medium",
                  s.done ? "bg-success-soft text-success" : "bg-primary text-primary-foreground",
                )}
              >
                {s.done ? <CheckIcon className="size-3.5" aria-label={t("start.done")} /> : i + 1}
              </span>
              <span className="flex min-w-0 flex-col">
                <span className={cn("text-sm font-medium", s.done && "text-muted-foreground")}>
                  {t(`start.${s.key}`)}
                </span>
                <span className="text-[13px] text-muted-foreground">
                  {t(`start.${s.key}.text`)}
                </span>
              </span>
              <ArrowRightIcon className="ml-auto size-4 shrink-0 text-muted-foreground" />
            </Link>
          </li>
        ))}
      </ol>
    </Card>
  );
}

export function Active({ r }: { r: Detail }) {
  const { t, lang } = useI18n();
  return (
    <Link
      to="/researches/$researchId"
      params={{ researchId: r.id }}
      className="focus-ring flex flex-col gap-3 rounded-lg border p-4 hover:bg-accent/50"
    >
      <span className="flex flex-wrap items-center justify-between gap-2">
        <span className="min-w-0 font-medium break-words">{r.title}</span>
        <StatusBadge status={r.status} />
      </span>
      {r.status === "needs_input" ? (
        <span className="text-sm">{t("research.waiting")}</span>
      ) : (
        <ProgressSteps r={r} />
      )}
      <span className="text-[13px] text-muted-foreground">
        {r.profile_name || t("new.profile.auto")} ·{" "}
        {r.caller === "admin" ? t("caller.admin") : r.caller} · {euros(lang, r.cost_eur)}
      </span>
    </Link>
  );
}

export function RecentList({ items }: { items: Summary[] }) {
  const { t, lang } = useI18n();
  return (
    <ul className="-my-2 flex flex-col divide-y">
      {items.map((r) => (
        <li key={r.id}>
          <Link
            to="/researches/$researchId"
            params={{ researchId: r.id }}
            className="focus-ring flex flex-wrap items-center gap-x-4 gap-y-1 rounded-md py-3 hover:bg-accent/50 sm:-mx-2 sm:px-2"
          >
            <span className="min-w-0 flex-1 basis-64">
              <span className="block truncate text-sm font-medium">{r.title}</span>
              <span className="block truncate text-[13px] text-muted-foreground">
                {r.profile_name || t("new.profile.auto")} ·{" "}
                {r.caller === "admin" ? t("caller.admin") : r.caller} ·{" "}
                {dateTime(lang, r.created_at)} · {euros(lang, r.cost_eur)}
              </span>
            </span>
            <StatusBadge status={r.status} />
          </Link>
        </li>
      ))}
    </ul>
  );
}

function NewResearch() {
  const { lang } = useI18n();
  const search = useSearch({ from: "/" });
  const again = useQuery({
    queryKey: ["research", search.from],
    queryFn: () => api<Detail>(`/researches/${search.from}`),
    enabled: !!search.from,
  });
  if (search.from && again.isPending) return <Loading />;
  const source = again.data;
  const start = source
    ? filledRequest(lang, { ...source, profile: source.profile_id }, source.params)
    : { ...emptyRequest(lang), profile: search.profile ?? "", query: search.q ?? "" };
  // Another starting point is another form.
  return (
    <NewForm key={`${search.from}-${search.profile}-${search.q}`} start={start} open={!!source} />
  );
}

function NewForm({ start, open }: { start: RequestForm; open: boolean }) {
  const { t } = useI18n();
  const navigate = useNavigate();
  const qc = useQueryClient();
  const [form, setForm] = useState(start);
  const launch = useMutation({
    mutationFn: () => api<Summary>("/researches", { method: "POST", body: requestBody(form) }),
    onSuccess: (r) => {
      qc.invalidateQueries({ queryKey: ["info"] });
      qc.invalidateQueries({ queryKey: ["projects"] });
      navigate({ to: "/researches/$researchId", params: { researchId: r.id } });
    },
  });
  return (
    <Card>
      <form
        className="flex flex-col gap-5"
        onSubmit={(e: FormEvent) => {
          e.preventDefault();
          launch.mutate();
        }}
      >
        <RequestFields
          value={form}
          onChange={(c) => setForm((f) => ({ ...f, ...c }))}
          open={open}
        />
        <ErrorText error={launch.error} />
        <div>
          <Button type="submit" disabled={launch.isPending}>
            {t(launch.isPending ? "new.launching" : "new.launch")}
          </Button>
        </div>
      </form>
    </Card>
  );
}

export function HomePage() {
  const { t, lang } = useI18n();
  const d = useQuery({
    queryKey: ["dashboard"],
    queryFn: () => api<Dashboard>("/dashboard"),
    refetchInterval: (q) => (q.state.data?.active.length ? 2500 : 15000),
  });
  const data = d.data;
  return (
    <>
      <PageHeader title={t("home.title")} text={t("home.text")} />
      <Checklist />
      <NewResearch />
      <ErrorText error={d.error} />
      {!data ? (
        d.isPending && <Loading />
      ) : (
        <>
          {data.watches_failed.length > 0 && (
            <Notice tone="danger" role="alert">
              <ul className="flex flex-col gap-1">
                {data.watches_failed.map((w) => (
                  <li key={w.id}>
                    {t(w.retried ? "home.watchRetried" : "home.watchFailed", { name: w.name })}{" "}
                    {codeText(t, "error", w.error)}
                  </li>
                ))}
              </ul>
              <Link to="/watches" className="link">
                {t("home.watchSee")}
              </Link>
            </Notice>
          )}
          {data.active.length > 0 && (
            <Card title={t("home.active")}>
              {data.active.map((r) => (
                <Active key={r.id} r={r} />
              ))}
            </Card>
          )}
          <Card title={t("home.month")}>
            <dl className="grid grid-cols-2 gap-6 sm:grid-cols-3">
              <div className="flex flex-col gap-2 max-sm:col-span-2">
                <Stat
                  label={t("home.spent")}
                  value={euros(lang, data.month_eur)}
                  sub={
                    data.month_cap_eur == null
                      ? t("home.noCap")
                      : t("home.cap", { cap: euros(lang, data.month_cap_eur) })
                  }
                />
                {data.month_cap_eur != null && (
                  <Bar value={data.month_eur} max={data.month_cap_eur} label={t("home.spent")} />
                )}
              </div>
              <Stat
                label={t("home.researches")}
                value={num(lang, data.month_researches)}
                sub={data.month_failed > 0 ? t("home.failed", { n: data.month_failed }) : undefined}
              />
              <Stat label={t("home.pages")} value={num(lang, data.month_pages)} />
            </dl>
          </Card>
          <Card
            title={t("home.recent")}
            actions={
              data.recent.length > 0 && (
                <Link to="/researches" className="link text-sm">
                  {t("home.all")}
                </Link>
              )
            }
          >
            {data.recent.length ? (
              <RecentList items={data.recent} />
            ) : (
              <Empty>{t("home.empty")}</Empty>
            )}
          </Card>
        </>
      )}
    </>
  );
}
