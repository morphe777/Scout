import { useQuery } from "@tanstack/react-query";
import { Link, useNavigate, useSearch } from "@tanstack/react-router";
import { SearchIcon } from "lucide-react";
import { useEffect, useState } from "react";
import { api, type ProfileRow, type Status, type Summary, type Token } from "@/api";
import { ErrorText } from "@/components/error-text";
import { Card, Loading, PageHeader } from "@/components/layout-parts";
import { type Column, SortableTable } from "@/components/sortable-table";
import { isActive, StatusBadge } from "@/components/status";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { dateTime, duration, euros } from "@/format";
import { useI18n } from "@/i18n";

const STATUSES: Status[] = [
  "queued",
  "running",
  "needs_input",
  "completed",
  "partial",
  "failed",
  "cancelled",
];
const STEP = 100;

export function ResearchesPage() {
  const { t, lang } = useI18n();
  const navigate = useNavigate();
  const search = useSearch({ from: "/researches" });
  const [q, setQ] = useState(search.q ?? "");
  const [limit, setLimit] = useState(STEP);
  const set = (change: Partial<typeof search>) =>
    navigate({ to: "/researches", search: { ...search, ...change }, replace: true });
  // The address follows the typing, after a short pause.
  // biome-ignore lint/correctness/useExhaustiveDependencies: only the typed text starts the pause
  useEffect(() => {
    if (q === (search.q ?? "")) return;
    const timer = setTimeout(() => set({ q: q || undefined }), 300);
    return () => clearTimeout(timer);
  }, [q]);
  const params = new URLSearchParams({ limit: String(limit) });
  for (const [k, v] of Object.entries(search)) if (v) params.set(k, v);
  const list = useQuery({
    queryKey: ["researches", params.toString()],
    queryFn: () => api<{ total: number; items: Summary[] }>(`/researches?${params}`),
    placeholderData: (previous) => previous,
    refetchInterval: (x) => (x.state.data?.items.some((r) => isActive(r.status)) ? 4000 : 30000),
  });
  const profiles = useQuery({
    queryKey: ["profiles"],
    queryFn: () => api<ProfileRow[]>("/profiles"),
  });
  const tokens = useQuery({ queryKey: ["tokens"], queryFn: () => api<Token[]>("/tokens") });
  const projects = useQuery({ queryKey: ["projects"], queryFn: () => api<string[]>("/projects") });
  const who = (r: Summary) => (r.caller === "admin" ? t("caller.admin") : r.caller);
  const columns: Column<Summary>[] = [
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
            {r.profile_name || t("new.profile.auto")}
            {r.project && (
              <>
                {" · "}
                <Link
                  to="/project"
                  search={{ name: r.project }}
                  className="focus-ring rounded-sm hover:underline"
                >
                  {r.project}
                </Link>
              </>
            )}
          </span>
        </>
      ),
    },
    {
      key: "status",
      label: t("list.status"),
      className: "max-sm:max-w-28",
      value: (r) => t(`status.${r.status}`),
      render: (r) => <StatusBadge status={r.status} />,
    },
    { key: "caller", label: t("list.caller"), className: "max-md:hidden", value: who, render: who },
    {
      key: "date",
      label: t("list.date"),
      className: "whitespace-nowrap max-sm:hidden",
      value: (r) => r.created_at,
      render: (r) => dateTime(lang, r.created_at),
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
  const data = list.data;
  return (
    <>
      <PageHeader
        title={t("nav.researches")}
        actions={
          <>
            {search.project && (
              <Button variant="outline" asChild>
                <Link to="/project" search={{ name: search.project }}>
                  {t("project.open")}
                </Link>
              </Button>
            )}
            <Button asChild>
              <Link to="/">{t("nav.new")}</Link>
            </Button>
          </>
        }
      />
      <Card>
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <div className="relative sm:col-span-2 lg:col-span-4">
            <SearchIcon
              className="absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground"
              aria-hidden="true"
            />
            <Input
              type="search"
              aria-label={t("list.search")}
              placeholder={t("list.search")}
              className="pl-9"
              value={q}
              onChange={(e) => setQ(e.target.value)}
            />
          </div>
          <Select
            aria-label={t("list.status")}
            value={search.status ?? ""}
            onChange={(e) => set({ status: e.target.value || undefined })}
          >
            <option value="">{t("list.allStatuses")}</option>
            {STATUSES.map((s) => (
              <option key={s} value={s}>
                {t(`status.${s}`)}
              </option>
            ))}
          </Select>
          <Select
            aria-label={t("new.profile")}
            value={search.profile ?? ""}
            onChange={(e) => set({ profile: e.target.value || undefined })}
          >
            <option value="">{t("list.allProfiles")}</option>
            {profiles.data?.map((p) => (
              <option key={p.id} value={p.id}>
                {p.profile.name}
              </option>
            ))}
          </Select>
          <Select
            aria-label={t("list.caller")}
            value={search.caller ?? ""}
            onChange={(e) => set({ caller: e.target.value || undefined })}
          >
            <option value="">{t("list.allCallers")}</option>
            <option value="admin">{t("caller.admin")}</option>
            {tokens.data?.map((x) => (
              <option key={x.id} value={x.name}>
                {x.name}
              </option>
            ))}
          </Select>
          <Select
            aria-label={t("new.project")}
            value={search.project ?? ""}
            onChange={(e) => set({ project: e.target.value || undefined })}
          >
            <option value="">{t("list.allProjects")}</option>
            {projects.data?.map((x) => (
              <option key={x} value={x}>
                {x}
              </option>
            ))}
          </Select>
        </div>
        <ErrorText error={list.error} />
        {data ? (
          <>
            <SortableTable
              rows={data.items}
              columns={columns}
              rowKey={(r) => r.id}
              initial={{ key: "date", dir: "desc" }}
              empty={t(params.size > 1 ? "list.none" : "home.empty")}
            />
            <div className="flex flex-wrap items-center gap-4 text-sm text-muted-foreground">
              <span>{t("list.count", { n: data.items.length, total: data.total })}</span>
              {data.total > data.items.length && (
                <Button variant="outline" size="sm" onClick={() => setLimit((l) => l + STEP)}>
                  {t("list.more")}
                </Button>
              )}
            </div>
          </>
        ) : (
          list.isPending && <Loading />
        )}
      </Card>
    </>
  );
}
