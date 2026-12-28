import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate, useParams } from "@tanstack/react-router";
import { ArrowDownIcon, ArrowUpIcon, DownloadIcon, ExternalLinkIcon } from "lucide-react";
import { type FormEvent, Fragment, useState } from "react";
import {
  api,
  type Check,
  type DataRow,
  type Detail,
  type FieldSpec,
  type RecordSpec,
  type Records,
  type Settings,
  type Source,
} from "@/api";
import { CapField } from "@/components/cap";
import { Confirm } from "@/components/confirm";
import { ErrorText } from "@/components/error-text";
import { FieldLabel } from "@/components/help";
import { Badge, Card, Empty, Field, Loading, Notice, PageHeader } from "@/components/layout-parts";
import { Cite, Report } from "@/components/markdown";
import { type Column, SortableTable, sortRows } from "@/components/sortable-table";
import { codeText, isActive, ProgressSteps, StatusBadge, warningText } from "@/components/status";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Select } from "@/components/ui/select";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Textarea } from "@/components/ui/textarea";
import {
  dateTime,
  decimal,
  dollars,
  duration,
  euros,
  field,
  hour,
  money,
  NONE,
  num,
} from "@/format";
import { useI18n } from "@/i18n";
import { usePhone } from "@/lib/phone";
import { cn } from "@/lib/utils";

function useRefresh(id: string) {
  const qc = useQueryClient();
  return () => {
    qc.invalidateQueries({ queryKey: ["research", id] });
    qc.invalidateQueries({ queryKey: ["info"] });
    qc.invalidateQueries({ queryKey: ["dashboard"] });
  };
}

function Actions({ r }: { r: Detail }) {
  const { t } = useI18n();
  const navigate = useNavigate();
  const qc = useQueryClient();
  const refresh = useRefresh(r.id);
  const [asked, setAsked] = useState<"cancel" | "delete" | "resume" | null>(null);
  const act = useMutation({
    // Without a cap in the request, the one of the research does not change.
    mutationFn: (what: "finish" | "cancel" | "resume") =>
      api(`/researches/${r.id}/${what}`, { method: "POST" }),
    onSuccess: refresh,
  });
  const remove = useMutation({
    mutationFn: () => api(`/researches/${r.id}`, { method: "DELETE" }),
    onSuccess: () => {
      qc.removeQueries({ queryKey: ["research", r.id] });
      qc.invalidateQueries({ queryKey: ["researches"] });
      navigate({ to: "/researches" });
    },
  });
  const active = isActive(r.status);
  const cap = [r.error, ...r.warnings.map((w) => w.code)].find((c) => c?.startsWith("budget_"));
  // The same words would find nothing again: better to change them first.
  const reword = r.error === "nothing_found";
  return (
    <div className="flex flex-col items-start gap-2">
      <div className="flex flex-wrap gap-2">
        {active && r.plan && (
          <Button variant="outline" disabled={act.isPending} onClick={() => act.mutate("finish")}>
            {t("research.finish")}
          </Button>
        )}
        {(active || r.status === "needs_input") && (
          <Button variant="outline" onClick={() => setAsked("cancel")}>
            {t("research.cancel")}
          </Button>
        )}
        {["failed", "cancelled", "partial"].includes(r.status) && (
          <Button
            variant={reword ? "outline" : "default"}
            disabled={act.isPending}
            onClick={() => (cap ? setAsked("resume") : act.mutate("resume"))}
          >
            {t("research.resume")}
          </Button>
        )}
        {!active && (
          <>
            <Button variant={reword ? "default" : "outline"} asChild>
              <Link to="/" search={{ from: r.id }}>
                {t("research.again")}
              </Link>
            </Button>
            <Button variant="outline" onClick={() => setAsked("delete")}>
              {t("common.delete")}
            </Button>
          </>
        )}
      </div>
      <ErrorText error={act.error ?? remove.error} />
      {asked === "resume" && cap && (
        <ResumeDialog r={r} cap={cap} onClose={() => setAsked(null)} onDone={refresh} />
      )}
      <Confirm
        open={asked === "delete" || asked === "cancel"}
        title={t(asked === "delete" ? "research.deleteTitle" : "research.cancelTitle")}
        text={t(asked === "delete" ? "research.deleteText" : "research.cancelText")}
        action={t(asked === "delete" ? "common.delete" : "research.cancel")}
        onClose={() => setAsked(null)}
        onConfirm={() => {
          if (asked === "delete") remove.mutate();
          else act.mutate("cancel");
          setAsked(null);
        }}
      />
    </div>
  );
}

// Cut by a cap: which one, what it is worth, and what to do.
function ResumeDialog({
  r,
  cap,
  onClose,
  onDone,
}: {
  r: Detail;
  cap: string;
  onClose: () => void;
  onDone: () => void;
}) {
  const { t, lang } = useI18n();
  const settings = useQuery({ queryKey: ["settings"], queryFn: () => api<Settings>("/settings") });
  // Twice the cap that stopped it: the one of the research, or the general one.
  const general = settings.data?.research_cap_eur ?? null;
  const own = r.params.max_cost_eur ?? null;
  const known = [own, r.params.cap_by_person ? null : general].filter((x) => x !== null);
  const [typed, setText] = useState<string | null>(null);
  const text = typed ?? field(lang, (known.length ? Math.min(...known) : r.cost_eur) * 2);
  const [none, setNone] = useState(false);
  const go = useMutation({
    mutationFn: () =>
      api(`/researches/${r.id}/resume`, {
        method: "POST",
        body: { max_cost_eur: none ? null : decimal(text) },
      }),
    onSuccess: () => {
      onDone();
      onClose();
    },
  });
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent closeLabel={t("common.close")} aria-describedby={undefined}>
        <DialogHeader>
          <DialogTitle>{t("resume.title")}</DialogTitle>
        </DialogHeader>
        <form
          className="flex flex-col gap-5"
          onSubmit={(e: FormEvent) => {
            e.preventDefault();
            go.mutate();
          }}
        >
          <p className="text-sm text-muted-foreground">
            {t("resume.spent", { cost: euros(lang, r.cost_eur) })}{" "}
            {t(`resume.${cap}` as "resume.budget_research")}
          </p>
          <CapField
            id="resume-cap"
            label={t("new.cap")}
            unit="€"
            text={text}
            onText={setText}
            unlimited={none}
            onUnlimited={setNone}
          />
          <ErrorText error={go.error} />
          <div className="flex gap-2">
            <Button type="submit" disabled={go.isPending}>
              {t("research.resume")}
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

function Questions({ r }: { r: Detail }) {
  const { t } = useI18n();
  const refresh = useRefresh(r.id);
  const [text, setText] = useState("");
  const send = useMutation({
    mutationFn: () => api(`/researches/${r.id}/answer`, { method: "POST", body: { answer: text } }),
    onSuccess: refresh,
  });
  return (
    <Card title={t("research.questions")} text={t("research.questions.text")}>
      <ul className="flex list-disc flex-col gap-1 pl-5 text-[15px]">
        {r.questions.map((q) => (
          <li key={q}>{q}</li>
        ))}
      </ul>
      <form
        className="flex flex-col gap-4"
        onSubmit={(e: FormEvent) => {
          e.preventDefault();
          send.mutate();
        }}
      >
        <Field label={<FieldLabel htmlFor="answer" text={t("research.answer")} />}>
          <Textarea
            id="answer"
            required
            autoFocus
            value={text}
            onChange={(e) => setText(e.target.value)}
          />
        </Field>
        <ErrorText error={send.error} />
        <div>
          <Button type="submit" disabled={send.isPending}>
            {t("research.answer.send")}
          </Button>
        </div>
      </form>
    </Card>
  );
}

const CONFIDENCE = { high: "success", medium: "neutral", low: "warning" } as const;

function List({
  title,
  items,
  onSource,
}: {
  title: string;
  items: string[];
  onSource?: (n: number) => void;
}) {
  if (!items.length) return null;
  return (
    <div className="flex flex-col gap-2">
      <h3 className="text-base font-semibold">{title}</h3>
      {onSource ? (
        <Report text={items.map((x) => `- ${x}`).join("\n")} onSource={onSource} />
      ) : (
        <ul className="flex list-disc flex-col gap-1 pl-5 text-[15px]">
          {items.map((x) => (
            <li key={x}>{x}</li>
          ))}
        </ul>
      )}
    </div>
  );
}

function FollowUp({ r, onSource }: { r: Detail; onSource: (n: number) => void }) {
  const { t, lang } = useI18n();
  const refresh = useRefresh(r.id);
  const [question, setQuestion] = useState("");
  const pending = r.follow_ups.some((f) => f.status === "pending");
  const ask = useMutation({
    // The answer comes with the research, read again until it is there.
    mutationFn: (text: string) =>
      api(`/researches/${r.id}/questions`, { method: "POST", body: { question: text, wait: 0 } }),
    onSuccess: () => {
      setQuestion("");
      refresh();
    },
  });
  return (
    <Card title={t("follow.title")} text={t("follow.text")}>
      {r.follow_ups.map((f) => (
        <article key={f.id} className="flex flex-col gap-2 border-l-2 pl-4">
          <h3 className="font-medium">{f.question}</h3>
          {f.status === "pending" && (
            <p className="text-sm text-muted-foreground" role="status">
              {t("follow.pending")}
            </p>
          )}
          {f.status === "failed" && (
            <Notice tone="danger">
              <p>{codeText(t, "error", f.error ?? "internal")}</p>
              <Button
                variant="outline"
                size="sm"
                className="mt-2 text-foreground"
                disabled={ask.isPending || pending}
                onClick={() => ask.mutate(f.question)}
              >
                {t("follow.retry")}
              </Button>
            </Notice>
          )}
          {f.status === "done" && <Report text={f.answer ?? ""} onSource={onSource} />}
          <p className="text-[13px] text-muted-foreground">
            {dateTime(lang, f.at)}
            {f.status === "done" && !f.enough && ` · ${t("follow.notEnough")}`}
          </p>
        </article>
      ))}
      <form
        className="flex flex-col gap-3"
        onSubmit={(e) => {
          e.preventDefault();
          ask.mutate(question);
        }}
      >
        <Textarea
          aria-label={t("follow.question")}
          placeholder={t("follow.placeholder")}
          required
          minLength={3}
          maxLength={2000}
          className="min-h-16"
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
        />
        <ErrorText error={ask.error} />
        <div>
          <Button type="submit" variant="outline" disabled={ask.isPending || pending}>
            {t("follow.ask")}
          </Button>
        </div>
      </form>
    </Card>
  );
}

// What the comparison with the sources found to say. Nothing when all is well.
function Checked({
  check,
  reason,
  vendors,
}: {
  check?: Check | null;
  reason?: string;
  vendors?: boolean;
}) {
  const { t } = useI18n();
  const doubt = check === "partly" || check === "unsupported";
  if (!doubt && !vendors) return null;
  return (
    <div className="flex w-full flex-col gap-1 text-[13px] text-warning">
      {doubt && (
        <p>
          {t(`check.${check}`)}
          {reason && ` : ${reason}`}
        </p>
      )}
      {vendors && <p>{t("check.vendors")}</p>}
    </div>
  );
}

// Each lead is a whole question: one click makes it the next research.
function NextSteps({ r, items }: { r: Detail; items: string[] }) {
  const { t } = useI18n();
  if (!items.length) return null;
  return (
    <div className="flex flex-col gap-2">
      <h3 className="text-base font-semibold">{t("report.next")}</h3>
      <ul className="-my-2 flex flex-col divide-y">
        {items.map((x) => (
          <li key={x} className="flex flex-wrap items-center gap-x-4 gap-y-2 py-2">
            <span className="min-w-0 flex-1 basis-72 text-[15px]">{x}</span>
            <Button variant="outline" size="sm" asChild>
              <Link
                to="/"
                search={{ q: x.replace(/\s*\[\d+\]/g, ""), profile: r.profile_id ?? undefined }}
                aria-label={t("report.launch.label", { question: x })}
              >
                {t("report.launch")}
              </Link>
            </Button>
          </li>
        ))}
      </ul>
    </div>
  );
}

function MethodCard({ r }: { r: Detail }) {
  const { t } = useI18n();
  const m = r.method;
  const text = Object.fromEntries(
    Object.entries(m).filter(([, v]) => typeof v === "number"),
  ) as Record<string, number>;
  const kinds = Object.entries(m.kinds).map(([k, n]) => `${codeText(t, "kind", k)} (${n})`);
  return (
    <Card title={t("method.title")} text={t("method.text")}>
      <ul className="flex list-disc flex-col gap-1 pl-5 text-[15px]">
        <li>{t("method.queries", text)}</li>
        {m.widened > 0 && <li>{t("method.widened", text)}</li>}
        <li>{t("method.pages", text)}</li>
        {m.copies > 0 && <li>{t("method.copies", text)}</li>}
        {m.excerpts > 0 && <li>{t("method.excerpts", text)}</li>}
        {kinds.length > 0 && <li>{t("method.kinds", { kinds: kinds.join(", ") })}</li>}
      </ul>
      {m.coverage.length > 0 && (
        <div className="flex flex-col gap-2">
          <h3 className="text-base font-semibold">{t("method.coverage")}</h3>
          <ul className="-my-2 flex flex-col divide-y">
            {m.coverage.map((c) => (
              <li key={c.question} className="flex items-start justify-between gap-4 py-2">
                <span className="min-w-0 text-[15px]">{c.question}</span>
                <Badge tone={c.sources > 1 ? "neutral" : "warning"}>
                  {t("method.sources", { n: c.sources })}
                </Badge>
              </li>
            ))}
          </ul>
        </div>
      )}
    </Card>
  );
}

function ReportTab({ r, onSource }: { r: Detail; onSource: (n: number) => void }) {
  const { t } = useI18n();
  const report = r.report;
  if (!report) return <Empty>{t(isActive(r.status) ? "report.soon" : "report.none")}</Empty>;
  return (
    <div className="flex flex-col gap-6">
      <Card title={t("report.answer")}>
        <Report text={report.answer} onSource={onSource} />
        <Checked check={report.answer_check} reason={report.answer_reason} />
      </Card>
      <Card title={t("report.findings")}>
        <ul className="-my-3 flex flex-col divide-y">
          {report.findings.map((f) => (
            <li key={f.text} className="flex flex-wrap items-start gap-x-4 gap-y-2 py-3">
              <p className="min-w-0 flex-1 basis-72 text-[15px]">
                {f.text}{" "}
                {f.sources.map((n) => (
                  <Cite key={n} n={n} onSource={onSource} label={t("source.see", { n })} />
                ))}
              </p>
              <Badge tone={CONFIDENCE[f.confidence]}>{t(`confidence.${f.confidence}`)}</Badge>
              <Checked check={f.check} reason={f.check_reason} vendors={f.only_vendors} />
            </li>
          ))}
        </ul>
      </Card>
      <Card>
        <Report text={report.body} onSource={onSource} />
        <List
          title={t("report.contradictions")}
          items={report.contradictions}
          onSource={onSource}
        />
        <List title={t("report.gaps")} items={report.gaps} onSource={onSource} />
        <NextSteps r={r} items={report.next_steps} />
      </Card>
      <FollowUp r={r} onSource={onSource} />
    </div>
  );
}

function Value({ row, f }: { row: DataRow; f: FieldSpec }) {
  const { t, lang } = useI18n();
  const v = row.data[f.key];
  if (v == null || v === "") return <span className="text-muted-foreground">{NONE}</span>;
  let text = typeof v === "number" ? num(lang, v, 2) : v;
  if (typeof v === "number" && f.type === "price")
    text = money(lang, v, String(row.data.currency ?? ""));
  // A year is not an amount: no thousands separator.
  if (typeof v === "number" && f.key === "year") text = String(v);
  if (f.type === "quote") text = `« ${text} »`;
  if (/^https?:\/\//.test(String(v)))
    return (
      <a href={String(v)} target="_blank" rel="noreferrer noopener" className="link break-all">
        {String(v).replace(/^https?:\/\/(www\.)?/, "")}
      </a>
    );
  return (
    <>
      <span className={cn(f.type === "quote" && "italic")}>{text}</span>
      {(row.missing[f.key] ?? []).length > 0 && (
        <span className="block text-xs text-warning">
          {t("data.without", { names: row.missing[f.key].join(", ") })}
        </span>
      )}
      {row.unverified.includes(f.key) && (
        <span className="block text-xs text-warning">{t("data.unverified")}</span>
      )}
    </>
  );
}

function Cites({ row, onSource }: { row: DataRow; onSource: (n: number) => void }) {
  const { t } = useI18n();
  return (
    <span className="inline-flex flex-wrap justify-end gap-1">
      {[row.number, ...row.also].slice(0, 5).map((n) => (
        <Cite key={n} n={n} onSource={onSource} label={t("source.see", { n })} />
      ))}
    </span>
  );
}

// On a phone, one card per line: what it is, what it costs, and the way there.
function Cards({
  rows,
  fields,
  spec,
  onSource,
}: {
  rows: DataRow[];
  fields: FieldSpec[];
  spec: RecordSpec;
  onSource: (n: number) => void;
}) {
  const { t } = useI18n();
  const [by, setBy] = useState("");
  const [dir, setDir] = useState<"asc" | "desc">("asc");
  // Without a choice, the order of the server, which is the one of the profile.
  const sorted = by
    ? sortRows(
        rows,
        (r) => r.data[by] ?? null,
        dir,
        (r) =>
          fields.find((f) => f.key === by)?.type === "price" ? String(r.data.currency ?? "") : "",
      )
    : rows;
  const main = fields.find((f) => f.type === "text") ?? fields[0];
  const figure =
    fields.find((f) => f.key === spec.sort_by && f !== main && f.type !== "text") ??
    fields.find((f) => f.type === "price" || f.type === "rating");
  const rest = fields.filter((f) => f !== main && f !== figure);
  return (
    <div className="flex flex-col gap-4">
      <div className="flex gap-2">
        <Select aria-label={t("data.sortBy")} value={by} onChange={(e) => setBy(e.target.value)}>
          <option value="">{t("data.sortBy.default")}</option>
          {fields.map((f) => (
            <option key={f.key} value={f.key}>
              {f.label}
            </option>
          ))}
        </Select>
        <Button
          type="button"
          variant="outline"
          size="icon"
          disabled={!by}
          aria-label={t(dir === "asc" ? "common.sortAsc" : "common.sortDesc")}
          onClick={() => setDir((d) => (d === "asc" ? "desc" : "asc"))}
        >
          {dir === "asc" ? <ArrowUpIcon /> : <ArrowDownIcon />}
        </Button>
      </div>
      <ul className="flex flex-col gap-3">
        {sorted.map((r) => (
          <li key={r.id} className="flex flex-col gap-3 rounded-lg border p-4 text-sm">
            <div className="flex items-start justify-between gap-3">
              <h3 className="min-w-0 font-medium break-words">
                <Value row={r} f={main} />
              </h3>
              {figure && (
                <div className="shrink-0 text-right text-lg leading-6 font-semibold tabular-nums">
                  <Value row={r} f={figure} />
                </div>
              )}
            </div>
            <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5 [&_dt]:text-muted-foreground">
              {rest
                .filter((f) => r.data[f.key] != null && r.data[f.key] !== "")
                .map((f) => (
                  <Fragment key={f.key}>
                    <dt>{f.label}</dt>
                    <dd className="min-w-0 break-words">
                      <Value row={r} f={f} />
                    </dd>
                  </Fragment>
                ))}
            </dl>
            <div className="flex items-center justify-between gap-3">
              <Button variant="outline" asChild>
                <a href={r.url} target="_blank" rel="noreferrer noopener">
                  <ExternalLinkIcon /> {t("data.open")}
                </a>
              </Button>
              <Cites row={r} onSource={onSource} />
            </div>
          </li>
        ))}
      </ul>
    </div>
  );
}

function DataTab({
  data,
  id,
  onSource,
}: {
  data: Records;
  id: string;
  onSource: (n: number) => void;
}) {
  const { t } = useI18n();
  const phone = usePhone();
  const [group, setGroup] = useState<number | null>(null);
  const spec = data.spec;
  if (!spec || !data.rows.length) return <Empty>{t("data.none")}</Empty>;
  const fields = spec.fields.filter(
    (f) => data.rows.some((r) => r.data[f.key] != null) || f.required,
  );
  const rows = group === null ? data.rows : data.rows.filter((r) => r.group_id === group);
  // Said once with each amount: a column with a single currency tells nothing.
  const currencies = new Set(data.rows.map((r) => r.data.currency ?? ""));
  const shown = fields.filter((f) => f.key !== "currency" || currencies.size > 1);
  const wide = (f: FieldSpec) => f.type === "text" || f.type === "quote";
  const columns: Column<DataRow>[] = [
    ...shown.map(
      (f): Column<DataRow> => ({
        key: f.key,
        label: f.label,
        align: wide(f) || f.type === "date" ? "left" : "right",
        className: cn("align-top", wide(f) ? "min-w-36 max-w-80" : "whitespace-nowrap"),
        value: (r) => r.data[f.key] ?? null,
        group: f.type === "price" ? (r) => String(r.data.currency ?? "") : undefined,
        render: (r) => <Value row={r} f={f} />,
      }),
    ),
    {
      key: "source",
      label: t("data.source"),
      align: "right",
      className: "align-top",
      value: (r) => r.number,
      render: (r) => <Cites row={r} onSource={onSource} />,
    },
  ];
  return (
    <div className="flex flex-col gap-6">
      {data.groups.length > 0 && (
        <Card title={t("data.groups")} text={t("data.groups.text")}>
          <ul className="flex flex-col gap-2">
            {data.groups.map((g) => (
              <li key={g.id}>
                <button
                  type="button"
                  aria-pressed={group === g.id}
                  onClick={() => setGroup(group === g.id ? null : g.id)}
                  className={cn(
                    "focus-ring flex w-full flex-col gap-1 rounded-lg border p-3 text-left hover:bg-accent/50",
                    group === g.id && "border-foreground bg-accent",
                  )}
                >
                  <span className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-medium">{g.title}</span>
                    <Badge>{t("data.groupSize", { sources: g.sources, items: g.items })}</Badge>
                  </span>
                  <span className="text-sm text-muted-foreground">{g.summary}</span>
                </button>
              </li>
            ))}
          </ul>
        </Card>
      )}
      <Card
        title={spec.name}
        actions={
          <>
            {group !== null && (
              <Button variant="outline" size="sm" onClick={() => setGroup(null)}>
                {t("data.all")}
              </Button>
            )}
            <Button variant="outline" size="sm" asChild>
              <a href={`/api/researches/${id}/records?format=csv`} download>
                <DownloadIcon /> CSV
              </a>
            </Button>
          </>
        }
      >
        {phone ? (
          <Cards key={group} rows={rows} fields={shown} spec={spec} onSource={onSource} />
        ) : (
          <SortableTable
            key={group}
            rows={rows}
            columns={columns}
            rowKey={(r) => r.id}
            initial={
              spec.sort_by
                ? { key: spec.sort_by, dir: spec.sort_dir }
                : { key: "source", dir: "asc" }
            }
            empty={t("data.none")}
          />
        )}
      </Card>
    </div>
  );
}

function SourcesTab({ sources, onSource }: { sources: Source[]; onSource: (n: number) => void }) {
  const { t, lang } = useI18n();
  const used = sources.filter((s) => s.status === "used");
  const other = sources.filter((s) => s.status !== "used");
  const site = (s: Source) => (
    <a
      href={s.url}
      target="_blank"
      rel="noreferrer noopener"
      className="focus-ring inline-flex items-center gap-1 rounded-sm text-[13px] pointer-coarse:min-h-11 text-muted-foreground hover:text-foreground hover:underline"
    >
      {s.domain}
      <ExternalLinkIcon className="size-3" aria-label={t("source.open")} />
      {[
        s.partial && codeText(t, "partial", s.partial),
        ...s.flags.map((f) => codeText(t, "flag", f)),
        s.copy_of && t("source.copy", { n: s.copy_of }),
      ]
        .filter(Boolean)
        .map((x) => (
          <span key={x as string}>· {x}</span>
        ))}
    </a>
  );
  return (
    <div className="flex flex-col gap-6">
      <Card title={t("sources.used", { n: used.length })}>
        <SortableTable
          rows={used}
          rowKey={(s) => s.id}
          initial={{ key: "n", dir: "asc" }}
          empty={t("sources.none")}
          columns={[
            {
              key: "n",
              label: t("source.n"),
              value: (s) => s.number,
              render: (s) => (
                <Cite
                  n={s.number ?? 0}
                  onSource={onSource}
                  label={t("source.see", { n: s.number ?? 0 })}
                />
              ),
            },
            {
              key: "title",
              label: t("source.title"),
              className: "w-full min-w-48",
              value: (s) => s.title,
              render: (s) => (
                <>
                  <button
                    type="button"
                    onClick={() => onSource(s.number ?? 0)}
                    className="focus-ring rounded-sm text-left font-medium hover:underline pointer-coarse:min-h-11"
                  >
                    {s.title || s.url}
                  </button>
                  <span className="block">{site(s)}</span>
                </>
              ),
            },
            {
              key: "date",
              label: t("source.date"),
              className: "whitespace-nowrap max-sm:hidden",
              value: (s) => s.published,
              render: (s) => s.published ?? NONE,
            },
            {
              key: "relevance",
              label: t("source.relevance"),
              align: "right",
              className: "max-sm:hidden",
              value: (s) => s.relevance,
              render: (s) => num(lang, s.relevance),
            },
            {
              key: "trust",
              label: t("source.trust"),
              align: "right",
              value: (s) => s.trust,
              render: (s) => num(lang, s.trust),
            },
          ]}
        />
      </Card>
      {other.length > 0 && (
        <Card title={t("sources.other", { n: other.length })} text={t("sources.other.text")}>
          <SortableTable
            rows={other}
            rowKey={(s) => s.id}
            initial={{ key: "reason", dir: "asc" }}
            empty=""
            limit={200}
            columns={[
              {
                key: "title",
                label: t("source.title"),
                className: "w-full min-w-48",
                value: (s) => s.title || s.url,
                render: (s) => (
                  <>
                    <span>{s.title || s.url}</span>
                    <span className="block">{site(s)}</span>
                  </>
                ),
              },
              {
                key: "reason",
                label: t("source.reason"),
                className: "whitespace-nowrap",
                value: (s) => codeText(t, "reason", s.reason ?? s.status),
                render: (s) => codeText(t, "reason", s.reason ?? s.status),
              },
            ]}
          />
        </Card>
      )}
    </div>
  );
}

function PathTab({ r }: { r: Detail }) {
  const { t, lang } = useI18n();
  return (
    <div className="flex flex-col gap-6">
      {r.method.queries > 0 && <MethodCard r={r} />}
      {r.plan && (
        <Card title={t("path.plan")} text={r.plan.understanding}>
          <List title={t("path.questions")} items={r.plan.sub_questions} />
          <List title={t("path.assumptions")} items={r.plan.assumptions} />
        </Card>
      )}
      {r.syntheses.map((s) => (
        <Card key={s.iteration} title={t("path.after", { n: s.iteration })}>
          <p className="text-[15px]">{s.known}</p>
          <List title={t("path.gaps")} items={s.gaps} />
        </Card>
      ))}
      <Card title={t("path.queries")}>
        <SortableTable
          rows={r.queries}
          rowKey={(q) => q.id}
          initial={{ key: "pass", dir: "asc" }}
          empty={t("path.noQuery")}
          columns={[
            {
              key: "pass",
              label: t("path.pass"),
              value: (q) => q.iteration,
              render: (q) => q.iteration,
            },
            {
              key: "engine",
              label: t("path.engine"),
              className: "whitespace-nowrap max-sm:hidden",
              value: (q) => codeText(t, "engine", q.engine),
              render: (q) => codeText(t, "engine", q.engine),
            },
            {
              key: "text",
              label: t("path.query"),
              className: "w-full break-words",
              value: (q) => q.text,
              render: (q) => (
                <>
                  {q.engine === "citations" ? t("path.citations") : q.text}
                  {q.undated === 1 && (
                    <span className="block text-[13px] text-muted-foreground">
                      {t("path.undated")}
                    </span>
                  )}
                  {q.widened !== null && (
                    <span className="block text-[13px] text-muted-foreground">
                      {t("path.widened", { text: q.widened })}
                    </span>
                  )}
                  <span className="block text-[13px] text-muted-foreground">
                    <span className="sm:hidden">{codeText(t, "engine", q.engine)} · </span>
                    {q.angle}
                  </span>
                </>
              ),
            },
            {
              key: "results",
              label: t("path.results"),
              align: "right",
              value: (q) => q.results,
              render: (q) =>
                q.status === "failed" ? (
                  <span className="text-destructive">
                    {codeText(t, "error", (q.error ?? "").split(":")[0])}
                  </span>
                ) : (
                  num(lang, q.results)
                ),
            },
          ]}
        />
      </Card>
      <Card title={t("path.costs")}>
        <SortableTable
          rows={r.costs}
          rowKey={(c) => `${c.service}-${c.model}-${c.step}`}
          initial={{ key: "eur", dir: "desc" }}
          empty={t("path.noCost")}
          columns={[
            {
              key: "step",
              label: t("path.step"),
              value: (c) =>
                c.kind === "llm" ? t(`step.${c.step}` as "step.plan") : t("step.search"),
              render: (c) =>
                c.kind === "llm" ? t(`step.${c.step}` as "step.plan") : t("step.search"),
            },
            {
              key: "model",
              label: t("path.service"),
              className: "w-full break-all max-sm:hidden",
              value: (c) => c.model || codeText(t, "engine", c.service),
              render: (c) => c.model || codeText(t, "engine", c.service),
            },
            {
              key: "calls",
              label: t("path.calls"),
              align: "right",
              value: (c) => c.calls,
              render: (c) => num(lang, c.calls),
            },
            {
              key: "tokens",
              label: t("path.tokens"),
              align: "right",
              value: (c) => c.input_tokens + c.output_tokens,
              render: (c) => num(lang, c.input_tokens + c.output_tokens),
            },
            {
              key: "eur",
              label: t("list.cost"),
              align: "right",
              className: "whitespace-nowrap",
              value: (c) => c.eur,
              render: (c) => euros(lang, c.eur),
            },
            {
              key: "usd",
              label: t("cost.dollars"),
              align: "right",
              className: "whitespace-nowrap max-sm:hidden",
              value: (c) => c.usd,
              render: (c) => dollars(lang, c.usd),
            },
          ]}
        />
      </Card>
      <Card title={t("path.journal")}>
        <ol className="flex flex-col gap-1.5 text-sm">
          {r.events.map((e) => (
            <li key={e.id} className="flex gap-3">
              <time className="shrink-0 tabular-nums text-muted-foreground" dateTime={e.at}>
                {hour(lang, e.at)}
              </time>
              <span
                className={cn(
                  e.level === "warning" && "text-warning",
                  e.level === "error" && "text-destructive",
                )}
              >
                {e.level === "info"
                  ? codeText(
                      t,
                      "event",
                      e.code,
                      Object.fromEntries(Object.entries(e.data).map(([k, v]) => [k, String(v)])),
                    )
                  : e.level === "warning"
                    ? warningText(t, { code: e.code, ...e.data })
                    : codeText(t, "error", e.code)}
              </span>
            </li>
          ))}
        </ol>
      </Card>
    </div>
  );
}

function SourceDialog({ source, onClose }: { source: Source | undefined; onClose: () => void }) {
  const { t, lang } = useI18n();
  return (
    <Dialog open={!!source} onOpenChange={(o) => !o && onClose()}>
      <DialogContent
        closeLabel={t("common.close")}
        className="max-w-2xl"
        aria-describedby={undefined}
      >
        {source && (
          <>
            <DialogHeader>
              <DialogTitle className="pr-6 leading-snug">
                [{source.number}] {source.title}
              </DialogTitle>
            </DialogHeader>
            <a
              href={source.url}
              target="_blank"
              rel="noreferrer noopener"
              className="link text-sm break-all"
            >
              {source.url}
            </a>
            <p className="text-[15px] leading-relaxed whitespace-pre-wrap">{source.extract}</p>
            {source.facts.length > 0 && (
              <div className="flex flex-col gap-2">
                <h3 className="text-sm font-semibold">{t("source.facts")}</h3>
                <ul className="flex flex-col gap-3 text-sm">
                  {source.facts.map((f) => (
                    <li key={f.quote} className="border-l-2 pl-3">
                      {f.text}
                      <q className="block text-muted-foreground italic">{f.quote}</q>
                    </li>
                  ))}
                </ul>
              </div>
            )}
            <dl className="grid grid-cols-[auto_1fr] gap-x-6 gap-y-2 text-sm [&_dt]:text-muted-foreground">
              <dt>{t("source.date")}</dt>
              <dd>{source.published ?? NONE}</dd>
              <dt>{t("source.relevance")}</dt>
              <dd>{num(lang, source.relevance)} / 100</dd>
              <dt>{t("source.trust")}</dt>
              <dd>
                {num(lang, source.trust)} / 100
                {source.trust_reason && ` · ${source.trust_reason}`}
              </dd>
              <dt>{t("source.kind")}</dt>
              <dd>
                {source.kind ? codeText(t, "kind", source.kind) : NONE}
                {source.flags.map((f) => ` · ${codeText(t, "flag", f)}`)}
                {source.copy_of && ` · ${t("source.copy", { n: source.copy_of })}`}
              </dd>
              {source.bias.length > 0 && (
                <>
                  <dt>{t("source.bias")}</dt>
                  <dd>{source.bias.join(", ")}</dd>
                </>
              )}
              <dt>{t("source.foundBy")}</dt>
              <dd>{source.engines.map((e) => codeText(t, "engine", e)).join(", ")}</dd>
              <dt>{t("source.via")}</dt>
              <dd>
                {codeText(t, "via", source.via ?? "")}
                {source.partial && ` · ${codeText(t, "partial", source.partial)}`}
              </dd>
            </dl>
          </>
        )}
      </DialogContent>
    </Dialog>
  );
}

export function ResearchPage() {
  const { t, lang } = useI18n();
  const { researchId: id } = useParams({ from: "/researches/$researchId" });
  const [shown, setShown] = useState<number | null>(null);
  const research = useQuery({
    queryKey: ["research", id],
    queryFn: () => api<Detail>(`/researches/${id}`),
    refetchInterval: (q) =>
      q.state.data &&
      (isActive(q.state.data.status) || q.state.data.follow_ups.some((f) => f.status === "pending"))
        ? 2000
        : false,
  });
  const r = research.data;
  // Read again when a pass ends or when the state changes.
  const version = `${r?.status}-${r?.progress.read}`;
  const sources = useQuery({
    queryKey: ["research", id, "sources", version],
    queryFn: () => api<Source[]>(`/researches/${id}/sources`),
    enabled: !!r,
    placeholderData: (previous) => previous,
  });
  const records = useQuery({
    queryKey: ["research", id, "records", version],
    queryFn: () => api<Records>(`/researches/${id}/records`),
    enabled: !!r,
    placeholderData: (previous) => previous,
  });
  if (!r)
    return research.error ? (
      <>
        <PageHeader back="/researches" title={t("research.unknown")} />
        <ErrorText error={research.error} />
      </>
    ) : (
      <Loading />
    );
  const count = records.data?.rows.length ?? 0;
  return (
    <>
      <PageHeader
        back="/researches"
        title={r.title}
        text={
          <span className="flex flex-wrap items-center gap-x-3 gap-y-2">
            <StatusBadge status={r.status} />
            {r.confidential && <Badge>{t("research.confidential")}</Badge>}
            <span>
              {r.profile_name || t("new.profile.auto")} · {t(`depth.${r.depth}`)} ·{" "}
              {dateTime(lang, r.created_at)}
              {r.active_s > 0 && !isActive(r.status) && ` · ${duration(r.active_s)}`} ·{" "}
              {euros(lang, r.cost_eur)} ·{" "}
              {r.cost_usd == null ? t("cost.noDollars") : dollars(lang, r.cost_usd)} ·{" "}
              {r.caller === "admin" ? t("caller.admin") : t("caller.by", { name: r.caller })}
              {r.project && (
                <>
                  {" · "}
                  <Link
                    to="/project"
                    search={{ name: r.project }}
                    className="focus-ring rounded-sm underline underline-offset-2"
                  >
                    {r.project}
                  </Link>
                </>
              )}
            </span>
          </span>
        }
        actions={
          r.report && (
            <Button variant="outline" asChild>
              <a href={`/api/researches/${id}/report`} download>
                <DownloadIcon /> {t("research.download")}
              </a>
            </Button>
          )
        }
      />
      <details className="group rounded-lg border bg-card px-4 py-3 text-sm">
        <summary className="focus-ring rounded-sm font-medium">{t("research.request")}</summary>
        <p className="mt-2 whitespace-pre-wrap">{r.query}</p>
        {r.context && <p className="mt-2 whitespace-pre-wrap text-muted-foreground">{r.context}</p>}
      </details>
      {r.stop_reason && (
        <p className="text-sm text-muted-foreground">
          {t("stop.line", { pass: r.method.passes, passes: r.method.planned })}{" "}
          {codeText(t, "stop", r.stop_reason)}.
        </p>
      )}
      <Actions r={r} />
      {isActive(r.status) && (
        <Card>
          <ProgressSteps r={r} />
        </Card>
      )}
      {r.status === "needs_input" && <Questions r={r} />}
      {r.error && (
        <Notice tone="danger" role="alert">
          <p className="font-medium">{codeText(t, "error", r.error)}</p>
          {r.error_detail && (
            <details className="mt-1">
              <summary className="focus-ring rounded-sm">{t("research.detail")}</summary>
              <p className="mt-1 font-mono text-[13px] break-words">{r.error_detail}</p>
            </details>
          )}
        </Notice>
      )}
      {r.warnings.length > 0 && (
        <Notice tone="warning">
          <ul className="flex flex-col gap-1">
            {r.warnings.map((w) => (
              <li key={JSON.stringify(w)}>{warningText(t, w)}</li>
            ))}
          </ul>
        </Notice>
      )}
      <Tabs defaultValue="report" className="flex flex-col gap-6">
        <TabsList aria-label={t("research.tabs")}>
          <TabsTrigger value="report">{t("tab.report")}</TabsTrigger>
          {records.data?.spec && (
            <TabsTrigger value="data">
              {records.data.spec.name} ({count})
            </TabsTrigger>
          )}
          <TabsTrigger value="sources">
            {t("tab.sources")} ({r.progress.used})
          </TabsTrigger>
          <TabsTrigger value="path">{t("tab.path")}</TabsTrigger>
        </TabsList>
        <TabsContent value="report">
          <ReportTab r={r} onSource={setShown} />
        </TabsContent>
        {records.data && (
          <TabsContent value="data">
            <DataTab data={records.data} id={id} onSource={setShown} />
          </TabsContent>
        )}
        <TabsContent value="sources">
          <SourcesTab sources={sources.data ?? []} onSource={setShown} />
        </TabsContent>
        <TabsContent value="path">
          <PathTab r={r} />
        </TabsContent>
      </Tabs>
      <SourceDialog
        source={sources.data?.find((s) => s.number !== null && s.number === shown)}
        onClose={() => setShown(null)}
      />
    </>
  );
}
