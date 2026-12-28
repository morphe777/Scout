import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { ChevronLeftIcon, ChevronRightIcon } from "lucide-react";
import { useState } from "react";
import { api, type CallType, type ProfileRow, type Spending, type SpendingLine } from "@/api";
import { CapField } from "@/components/cap";
import { ErrorText } from "@/components/error-text";
import { Bar, Card, Loading, PageHeader } from "@/components/layout-parts";
import { SortableTable } from "@/components/sortable-table";
import { codeText } from "@/components/status";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { dayShort, decimal, dollars, euros, field, monthLong, num, todayKey } from "@/format";
import { type Key, useI18n } from "@/i18n";

function shift(month: string, by: number): string {
  const [y, m] = month.split("-").map(Number);
  return new Date(Date.UTC(y, m - 1 + by, 15)).toISOString().slice(0, 7);
}

function Days({ data }: { data: Spending }) {
  const { t, lang } = useI18n();
  const [y, m] = data.month.split("-").map(Number);
  const count = new Date(Date.UTC(y, m, 0)).getUTCDate();
  const by = new Map(data.days.map((d) => [d.day, d.eur]));
  const days = Array.from({ length: count }, (_, i) => {
    const day = `${data.month}-${String(i + 1).padStart(2, "0")}`;
    return { day, eur: by.get(day) ?? 0 };
  });
  const max = Math.max(...days.map((d) => d.eur), 0);
  const [over, setOver] = useState<string | null>(null);
  const shown = days.find((d) => d.day === over);
  if (max === 0) return <p className="text-sm text-muted-foreground">{t("spending.none")}</p>;
  return (
    <figure className="flex flex-col gap-2">
      <figcaption className="h-5 text-sm text-muted-foreground" aria-live="polite">
        {shown
          ? `${dayShort(lang, shown.day)} : ${euros(lang, shown.eur)}`
          : t("spending.perDay", { max: euros(lang, max) })}
      </figcaption>
      <ul
        className="flex h-36 items-end gap-[2px] border-b"
        aria-label={t("spending.days")}
        onPointerLeave={() => setOver(null)}
      >
        {days.map((d) => (
          <li
            key={d.day}
            className="flex h-full flex-1 items-end"
            onPointerEnter={() => setOver(d.day)}
          >
            <span className="sr-only">
              {dayShort(lang, d.day)} : {euros(lang, d.eur)}
            </span>
            <span
              aria-hidden="true"
              className={`w-full rounded-t-[3px] ${over === d.day ? "bg-foreground" : "bg-info"}`}
              style={{ height: d.eur ? `max(3px, ${(d.eur / max) * 100}%)` : 0 }}
            />
          </li>
        ))}
      </ul>
      <div className="flex justify-between text-xs text-muted-foreground" aria-hidden="true">
        <span>{dayShort(lang, days[0].day)}</span>
        <span>{dayShort(lang, days[count - 1].day)}</span>
      </div>
    </figure>
  );
}

function Lines({
  title,
  rows,
  timed = false,
  name,
}: {
  title: Key;
  rows: SpendingLine[];
  // With the average time of a call.
  timed?: boolean;
  name: (n: string) => string;
}) {
  const { t, lang } = useI18n();
  return (
    <Card title={t(title)}>
      <SortableTable
        rows={rows}
        rowKey={(r) => r.name}
        initial={{ key: "eur", dir: "desc" }}
        empty={t("spending.none")}
        columns={[
          {
            key: "name",
            label: t("spending.name"),
            className: "w-full break-words",
            value: (r) => name(r.name),
            render: (r) => name(r.name),
          },
          {
            key: "calls",
            label: t("path.calls"),
            align: "right",
            className: "max-sm:hidden",
            value: (r) => r.calls,
            render: (r) => num(lang, r.calls),
          },
          {
            key: "errors",
            label: t("spending.errors"),
            align: "right",
            className: "max-sm:hidden",
            value: (r) => r.errors,
            render: (r) => num(lang, r.errors),
          },
          {
            key: "tokens",
            label: t("path.tokens"),
            align: "right",
            className: "max-sm:hidden",
            value: (r) => r.tokens,
            render: (r) => num(lang, r.tokens),
          },
          ...(timed
            ? [
                {
                  key: "ms",
                  label: t("spending.time"),
                  align: "right" as const,
                  className: "whitespace-nowrap max-sm:hidden",
                  value: (r: SpendingLine) => r.avg_ms ?? 0,
                  render: (r: SpendingLine) => `${num(lang, (r.avg_ms ?? 0) / 1000, 1)} s`,
                },
              ]
            : []),
          {
            key: "eur",
            label: t("list.cost"),
            align: "right",
            className: "whitespace-nowrap",
            value: (r) => r.eur,
            render: (r) => euros(lang, r.eur),
          },
          {
            key: "usd",
            label: t("cost.dollars"),
            align: "right",
            className: "whitespace-nowrap max-sm:hidden",
            value: (r) => r.usd,
            render: (r) => dollars(lang, r.usd),
          },
        ]}
      />
    </Card>
  );
}

function Projects({ data, current }: { data: Spending; current: boolean }) {
  const { t, lang } = useI18n();
  const [edited, setEdited] = useState<string | null>(null);
  const spent = new Map(data.by_project.map((p) => [p.name, p]));
  const projects = useQuery({
    queryKey: ["projects"],
    queryFn: () => api<string[]>("/projects"),
  });
  // Nothing spent yet: shown too this month, to set a cap before the first research.
  const known = current ? [...Object.keys(data.project_caps), ...(projects.data ?? [])] : [];
  const names = [...new Set([...spent.keys(), ...known])];
  if (!names.some(Boolean)) return null;
  const rows = names.map((name) => ({
    name,
    eur: spent.get(name)?.eur ?? 0,
    // Nothing spent: 0. Spent before the dollars were kept: unknown.
    usd: spent.has(name) ? (spent.get(name)?.usd ?? null) : 0,
    cap: data.project_caps[name] ?? null,
  }));
  return (
    <Card title={t("spending.byProject")}>
      <SortableTable
        rows={rows}
        rowKey={(r) => r.name}
        initial={{ key: "eur", dir: "desc" }}
        empty={t("spending.none")}
        columns={[
          {
            key: "name",
            label: t("spending.name"),
            className: "w-full break-words",
            value: (r) => r.name || t("spending.noProject"),
            render: (r) =>
              r.name ? (
                <Link
                  to="/project"
                  search={{ name: r.name }}
                  className="focus-ring rounded-sm hover:underline"
                >
                  {r.name}
                </Link>
              ) : (
                t("spending.noProject")
              ),
          },
          {
            key: "eur",
            label: t("list.cost"),
            align: "right",
            className: "whitespace-nowrap",
            value: (r) => r.eur,
            render: (r) => euros(lang, r.eur),
          },
          {
            key: "usd",
            label: t("cost.dollars"),
            align: "right",
            className: "whitespace-nowrap max-sm:hidden",
            value: (r) => r.usd,
            render: (r) => dollars(lang, r.usd),
          },
          {
            key: "cap",
            label: t("spending.cap"),
            align: "right",
            className: "whitespace-nowrap",
            value: (r) => r.cap,
            render: (r) =>
              r.name && (
                <Button
                  variant="outline"
                  size="sm"
                  aria-label={t("spending.capOf", { name: r.name })}
                  onClick={() => setEdited(r.name)}
                >
                  {r.cap === null ? t("common.unlimited") : euros(lang, r.cap)}
                </Button>
              ),
          },
        ]}
      />
      {edited && (
        <ProjectCap
          name={edited}
          cap={data.project_caps[edited] ?? null}
          onClose={() => setEdited(null)}
        />
      )}
    </Card>
  );
}

function ProjectCap({
  name,
  cap,
  onClose,
}: {
  name: string;
  cap: number | null;
  onClose: () => void;
}) {
  const { t, lang } = useI18n();
  const qc = useQueryClient();
  const [text, setText] = useState(field(lang, cap ?? 5));
  const [none, setNone] = useState(cap === null);
  const save = useMutation({
    mutationFn: () =>
      api("/projects", {
        method: "PUT",
        body: { name, month_cap_eur: none ? null : decimal(text) },
      }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["spending"] });
      onClose();
    },
  });
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent closeLabel={t("common.close")} aria-describedby={undefined}>
        <DialogHeader>
          <DialogTitle>{t("spending.capOf", { name })}</DialogTitle>
        </DialogHeader>
        <form
          className="flex flex-col gap-5"
          onSubmit={(e) => {
            e.preventDefault();
            save.mutate();
          }}
        >
          <CapField
            id="project-cap"
            label={t("admin.caps.month")}
            unit="€"
            text={text}
            onText={setText}
            unlimited={none}
            onUnlimited={setNone}
          />
          <ErrorText error={save.error} />
          <div className="flex gap-2">
            <Button type="submit" disabled={save.isPending}>
              {t("common.save")}
            </Button>
            <Button type="button" variant="outline" onClick={onClose}>
              {t("common.cancel")}
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}

export function SpendingPage() {
  const { t, lang } = useI18n();
  const now = todayKey().slice(0, 7);
  const [month, setMonth] = useState(now);
  const spending = useQuery({
    queryKey: ["spending", month],
    queryFn: () => api<Spending>(`/spending?month=${month}`),
    placeholderData: (previous) => previous,
  });
  const profiles = useQuery({
    queryKey: ["profiles"],
    queryFn: () => api<ProfileRow[]>("/profiles"),
  });
  const profileName = (id: string) =>
    id === ""
      ? t("spending.outside")
      : (profiles.data?.find((p) => p.id === id)?.profile.name ?? id);
  const d = spending.data;
  return (
    <>
      <PageHeader
        title={t("nav.spending")}
        text={t("spending.text")}
        actions={
          <div className="flex items-center gap-1">
            <Button
              variant="outline"
              size="icon"
              aria-label={t("spending.before")}
              onClick={() => setMonth((x) => shift(x, -1))}
            >
              <ChevronLeftIcon />
            </Button>
            <span className="min-w-36 text-center text-sm font-medium" aria-live="polite">
              {monthLong(lang, month)}
            </span>
            <Button
              variant="outline"
              size="icon"
              disabled={month >= now}
              aria-label={t("spending.after")}
              onClick={() => setMonth((x) => shift(x, 1))}
            >
              <ChevronRightIcon />
            </Button>
          </div>
        }
      />
      <ErrorText error={spending.error} />
      {d ? (
        <>
          <Card>
            <div className="flex flex-col gap-2">
              <p className="text-3xl font-semibold tabular-nums">{euros(lang, d.total_eur)}</p>
              <p className="text-sm text-muted-foreground tabular-nums">
                {d.total_usd == null ? t("cost.noDollars") : dollars(lang, d.total_usd)}
              </p>
              {d.estimated_eur > 0 && (
                <p className="text-sm text-muted-foreground">
                  {t("spending.estimated", { cost: euros(lang, d.estimated_eur) })}
                </p>
              )}
              {month === now && (
                <>
                  <p className="text-sm text-muted-foreground">
                    {d.month_cap_eur == null
                      ? t("home.noCap")
                      : t("home.cap", { cap: euros(lang, d.month_cap_eur) })}
                  </p>
                  {d.month_cap_eur != null && (
                    <Bar value={d.total_eur} max={d.month_cap_eur} label={t("home.spent")} />
                  )}
                </>
              )}
            </div>
            <Days data={d} />
          </Card>
          <Projects data={d} current={month === now} />
          <Lines
            title="spending.byType"
            rows={d.by_type}
            timed
            name={(n) => t(`type_of_call.${n as CallType}`)}
          />
          <Lines title="spending.byProfile" rows={d.by_profile} name={profileName} />
          <Lines
            title="spending.byCaller"
            rows={d.by_caller}
            name={(n) => (n === "admin" ? t("caller.admin") : n)}
          />
          <Lines
            title="spending.byService"
            rows={d.by_service}
            name={(n) => codeText(t, "engine", n)}
          />
        </>
      ) : (
        spending.isPending && <Loading />
      )}
    </>
  );
}
