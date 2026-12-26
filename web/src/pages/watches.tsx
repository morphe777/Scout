import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate } from "@tanstack/react-router";
import { PlayIcon, PlusIcon } from "lucide-react";
import { type FormEvent, useState } from "react";
import { api, type ProfileRow, type Watch } from "@/api";
import { Segmented } from "@/components/choice";
import { Confirm } from "@/components/confirm";
import { ErrorText } from "@/components/error-text";
import { FieldLabel } from "@/components/help";
import { Card, Empty, Field, Loading, Notice, PageHeader } from "@/components/layout-parts";
import {
  emptyRequest,
  filledRequest,
  RequestFields,
  type RequestForm,
  requestBody,
} from "@/components/request-fields";
import { codeText, isActive, StatusBadge } from "@/components/status";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import { dateTime, euros, hour as hourOf } from "@/format";
import { type Language, type T, useI18n } from "@/i18n";
import { cn } from "@/lib/utils";

// Day 0 = Monday (5 January 2026 is one).
const weekday = (lang: Language, day: number) =>
  new Intl.DateTimeFormat(lang, { weekday: "long", timeZone: "UTC" }).format(
    new Date(Date.UTC(2026, 0, 5 + day)),
  );
const dayOfMonth = (t: T, day: number) =>
  day === 31 ? t("watch.day.last") : t("watch.day.nth", { n: day });
// Markdown as one line of text.
const plain = (text: string) =>
  text
    .replace(/\s*\[\d+\]/g, "")
    .replace(/[*_#`>]/g, "")
    .trim();

function WatchDialog({ watch, onClose }: { watch: Watch | null; onClose: () => void }) {
  const { t, lang } = useI18n();
  const qc = useQueryClient();
  const [name, setName] = useState(watch?.name ?? "");
  const [every, setEvery] = useState<Watch["every"]>(watch?.every ?? "week");
  const [day, setDay] = useState(String(watch?.day ?? 0));
  const [hour, setHour] = useState(String(watch?.hour ?? 7));
  const [form, setForm] = useState<RequestForm>(() =>
    watch
      ? filledRequest(
          lang,
          { ...watch.request, profile: watch.request.profile ?? "" },
          { ...watch.request, asked_cap_eur: watch.request.max_cost_eur },
        )
      : { ...emptyRequest(lang), canAsk: false },
  );
  const save = useMutation({
    mutationFn: () =>
      api(watch ? `/watches/${watch.id}` : "/watches", {
        method: watch ? "PUT" : "POST",
        body: {
          name,
          every,
          hour: Number(hour),
          day: Number(day),
          enabled: watch?.enabled ?? true,
          request: requestBody(form),
        },
      }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["watches"] });
      onClose();
    },
  });
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent
        closeLabel={t("common.close")}
        className="max-w-3xl"
        aria-describedby={undefined}
        // A long form: a click beside must not lose it.
        onInteractOutside={(e) => e.preventDefault()}
      >
        <DialogHeader>
          <DialogTitle>{t(watch ? "watch.edit" : "watch.new")}</DialogTitle>
        </DialogHeader>
        <form
          className="flex min-w-0 flex-col gap-5"
          onSubmit={(e: FormEvent) => {
            e.preventDefault();
            save.mutate();
          }}
        >
          <Field label={<FieldLabel htmlFor="w-name" text={t("watch.name")} />}>
            <Input
              id="w-name"
              required
              maxLength={80}
              autoFocus
              placeholder={t("watch.name.placeholder")}
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
          </Field>
          <div className="grid gap-5 sm:grid-cols-2">
            <Segmented
              name="every"
              legend={t("watch.every")}
              value={every}
              onChange={(v) => {
                setEvery(v);
                setDay(v === "month" ? "1" : "0");
              }}
              options={(["day", "week", "month"] as const).map((v) => ({
                value: v,
                label: t(`watch.unit.${v}`),
              }))}
            />
            <div className={cn("grid gap-5", every !== "day" && "grid-cols-2")}>
              {every !== "day" && (
                <Field label={<FieldLabel htmlFor="w-day" text={t("watch.day")} />}>
                  <Select id="w-day" value={day} onChange={(e) => setDay(e.target.value)}>
                    {Array.from({ length: every === "week" ? 7 : 31 }, (_, i) =>
                      every === "week" ? i : i + 1,
                    ).map((d) => (
                      <option key={d} value={d}>
                        {every === "week" ? weekday(lang, d) : dayOfMonth(t, d)}
                      </option>
                    ))}
                  </Select>
                </Field>
              )}
              <Field label={<FieldLabel htmlFor="w-hour" text={t("watch.hour")} />}>
                <Select id="w-hour" value={hour} onChange={(e) => setHour(e.target.value)}>
                  {Array.from({ length: 24 }, (_, h) => String(h)).map((h) => (
                    <option key={h} value={h}>
                      {h.padStart(2, "0")}:00
                    </option>
                  ))}
                </Select>
              </Field>
            </div>
          </div>
          <RequestFields
            value={form}
            onChange={(c) => setForm((f) => ({ ...f, ...c }))}
            person={false}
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

function WatchCard({
  w,
  profile,
  onEdit,
  onDelete,
}: {
  w: Watch;
  profile: string;
  onEdit: () => void;
  onDelete: () => void;
}) {
  const { t, lang } = useI18n();
  const qc = useQueryClient();
  const navigate = useNavigate();
  const refresh = () => qc.invalidateQueries({ queryKey: ["watches"] });
  const pause = useMutation({
    mutationFn: (enabled: boolean) =>
      api(`/watches/${w.id}`, {
        method: "PUT",
        body: {
          name: w.name,
          every: w.every,
          hour: w.hour,
          day: w.day,
          request: w.request,
          enabled,
        },
      }),
    onSettled: refresh,
  });
  const run = useMutation({
    mutationFn: () => api<{ id: string }>(`/watches/${w.id}/run`, { method: "POST" }),
    onSuccess: (r) => navigate({ to: "/researches/$researchId", params: { researchId: r.id } }),
    onSettled: refresh,
  });
  const at = `${String(w.hour).padStart(2, "0")}:00`;
  const when = w.every === "week" ? weekday(lang, w.day) : dayOfMonth(t, w.day);
  const last = w.runs.find((r) => r.answer);
  return (
    <Card
      title={w.name}
      text={
        <>
          {t(`watch.every.${w.every}`)}
          {w.every !== "day" && `, ${when}`}, {at} · {profile}
          {w.request.project && ` · ${w.request.project}`}
        </>
      }
      actions={
        <label className="flex items-center gap-2 text-sm pointer-coarse:min-h-11">
          <Switch
            checked={w.enabled}
            disabled={pause.isPending}
            onCheckedChange={(v) => pause.mutate(v)}
            aria-label={t("watch.enable", { name: w.name })}
          />
          {w.next_at ? t("watch.next", { date: dateTime(lang, w.next_at) }) : t("watch.paused")}
        </label>
      }
    >
      <p className="line-clamp-2 text-sm break-words text-muted-foreground">{w.request.query}</p>
      {last && (
        <Link
          to="/researches/$researchId"
          params={{ researchId: last.id }}
          className="focus-ring rounded-lg bg-muted p-4 hover:bg-accent"
        >
          <span className="mb-1 block text-[13px] text-muted-foreground">
            {t("watch.last", { date: dateTime(lang, last.created_at) })}
          </span>
          <span className="line-clamp-4 text-[15px] break-words">{plain(last.answer ?? "")}</span>
        </Link>
      )}
      {w.error && (
        <Notice tone="danger">
          {t("watch.refused")} {codeText(t, "error", w.error)}
          {w.retry_at && ` ${t("watch.retry", { hour: hourOf(lang, w.retry_at) })}`}
        </Notice>
      )}
      {w.runs.length > 0 && (
        <ul className="flex flex-col divide-y border-y" aria-label={t("watch.runs")}>
          {w.runs.map((r) => (
            <li key={r.id}>
              <Link
                to="/researches/$researchId"
                params={{ researchId: r.id }}
                className="focus-ring flex min-h-11 flex-wrap items-center justify-between gap-x-4 gap-y-1 rounded-md py-2 text-sm hover:underline"
              >
                <span>
                  {dateTime(lang, r.created_at)}
                  <span className="text-muted-foreground"> · {euros(lang, r.cost_eur)}</span>
                </span>
                <StatusBadge status={r.status} />
              </Link>
            </li>
          ))}
        </ul>
      )}
      <ErrorText error={pause.error ?? run.error} />
      <div className="flex flex-wrap gap-2">
        <Button
          variant="outline"
          size="sm"
          disabled={run.isPending || w.runs.some((r) => isActive(r.status))}
          onClick={() => run.mutate()}
        >
          <PlayIcon /> {t("watch.run")}
        </Button>
        <Button variant="outline" size="sm" onClick={onEdit}>
          {t("common.edit")}
        </Button>
        <Button variant="outline" size="sm" onClick={onDelete}>
          {t("common.delete")}
        </Button>
      </div>
    </Card>
  );
}

export function WatchesPage() {
  const { t } = useI18n();
  const qc = useQueryClient();
  const [edited, setEdited] = useState<Watch | "new" | null>(null);
  const [doomed, setDoomed] = useState<Watch | null>(null);
  const watches = useQuery({
    queryKey: ["watches"],
    queryFn: () => api<Watch[]>("/watches"),
    refetchInterval: (q) =>
      q.state.data?.some((w) => w.runs.some((r) => isActive(r.status))) ? 4000 : 60_000,
  });
  const profiles = useQuery({
    queryKey: ["profiles"],
    queryFn: () => api<ProfileRow[]>("/profiles"),
  });
  const remove = useMutation({
    mutationFn: (id: number) => api(`/watches/${id}`, { method: "DELETE" }),
    onSettled: () => qc.invalidateQueries({ queryKey: ["watches"] }),
  });
  return (
    <>
      <PageHeader
        title={t("nav.watches")}
        text={t("watch.text")}
        actions={
          <Button onClick={() => setEdited("new")}>
            <PlusIcon /> {t("watch.new")}
          </Button>
        }
      />
      <ErrorText error={watches.error ?? remove.error} />
      {watches.data
        ? watches.data.map((w) => (
            <WatchCard
              key={w.id}
              w={w}
              profile={
                w.request.profile
                  ? (profiles.data?.find((p) => p.id === w.request.profile)?.profile.name ??
                    w.request.profile)
                  : t("new.profile.auto")
              }
              onEdit={() => setEdited(w)}
              onDelete={() => setDoomed(w)}
            />
          ))
        : watches.isPending && <Loading />}
      {watches.data?.length === 0 && <Empty>{t("watch.none")}</Empty>}
      {edited && (
        <WatchDialog watch={edited === "new" ? null : edited} onClose={() => setEdited(null)} />
      )}
      <Confirm
        open={doomed !== null}
        title={t("watch.deleteTitle", { name: doomed?.name ?? "" })}
        text={t("watch.deleteText")}
        action={t("common.delete")}
        onClose={() => setDoomed(null)}
        onConfirm={() => {
          if (doomed) remove.mutate(doomed.id);
          setDoomed(null);
        }}
      />
    </>
  );
}
