import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { PlusIcon } from "lucide-react";
import { type FormEvent, useState } from "react";
import { api, type Token } from "@/api";
import { CapField } from "@/components/cap";
import { Segmented } from "@/components/choice";
import { Confirm } from "@/components/confirm";
import { Copy } from "@/components/copy";
import { ErrorText } from "@/components/error-text";
import { FieldLabel, Help } from "@/components/help";
import { Badge, Card, Field, Loading, Notice, PageHeader } from "@/components/layout-parts";
import { ProjectInput } from "@/components/request-fields";
import { type Column, SortableTable } from "@/components/sortable-table";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Switch } from "@/components/ui/switch";
import { dateTime, day, dayKey, decimal, euros, field, NONE, num, todayKey } from "@/format";
import { type T, useI18n } from "@/i18n";
import { usePhone } from "@/lib/phone";

// The MCP server answers on its own address: « scout » → « scout-mcp ». In development, next port.
function mcpAddress(): string {
  const { protocol, hostname, port } = window.location;
  if (port) return `${protocol}//${hostname}:${Number(port) + 1}/`;
  const [first, ...rest] = hostname.split(".");
  return `${protocol}//${[`${first}-mcp`, ...rest].join(".")}/`;
}

function Code({ title, text }: { title: string; text: string }) {
  return (
    <div className="flex min-w-0 flex-col gap-2">
      <div className="flex items-center justify-between gap-2">
        <h3 className="text-sm font-medium">{title}</h3>
        <Copy text={text} label={title} />
      </div>
      <pre className="overflow-x-auto rounded-md bg-muted p-3 text-[13px] leading-relaxed">
        {text}
      </pre>
    </div>
  );
}

function snippets(t: T, token: string) {
  const url = mcpAddress();
  return [
    { title: t("access.address"), text: url },
    {
      title: "Claude Code",
      text: `claude mcp add --transport http scout ${url} --header "Authorization: Bearer ${token}"`,
    },
    {
      title: t("access.json"),
      text: JSON.stringify(
        {
          mcpServers: {
            scout: { type: "http", url, headers: { Authorization: `Bearer ${token}` } },
          },
        },
        null,
        2,
      ),
    },
  ];
}

// old = null: a new one. `fresh`: what a renewal has just given.
function TokenDialog({
  old,
  fresh,
  onClose,
}: {
  old: Token | null;
  fresh?: string;
  onClose: () => void;
}) {
  const { t, lang } = useI18n();
  const qc = useQueryClient();
  const [name, setName] = useState(old?.name ?? "");
  const [access, setAccess] = useState<"read" | "write">(old?.access ?? "write");
  const [until, setUntil] = useState(old?.expires_at ? dayKey(old.expires_at) : "");
  const [forever, setForever] = useState(!old?.expires_at);
  const [cap, setCap] = useState(old?.month_cap_eur ? field(lang, old.month_cap_eur) : "5");
  const [noCap, setNoCap] = useState(old?.month_cap_eur == null);
  const [project, setProject] = useState(old?.project ?? "");
  const create = useMutation({
    mutationFn: () =>
      api<{ token?: string }>(old ? `/tokens/${old.id}` : "/tokens", {
        method: old ? "PUT" : "POST",
        body: {
          ...(old ? {} : { name }),
          access,
          expires_on: forever ? null : until,
          month_cap_eur: noCap ? null : decimal(cap),
          project,
        },
      }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["tokens"] });
      if (old) onClose();
    },
  });
  const token = fresh ?? create.data?.token;
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent
        closeLabel={t("common.close")}
        className="max-w-2xl"
        aria-describedby={undefined}
        // The token is shown once: a click beside must not lose it.
        onInteractOutside={(e) => token && e.preventDefault()}
      >
        <DialogHeader>
          <DialogTitle>
            {token
              ? t("access.created")
              : old
                ? t("access.editOf", { name: old.name })
                : t("access.new")}
          </DialogTitle>
        </DialogHeader>
        {token ? (
          <div className="flex min-w-0 flex-col gap-5">
            <Notice tone="warning">{t("access.once")}</Notice>
            <Code title={t("access.token")} text={token} />
            {snippets(t, token).map((s) => (
              <Code key={s.title} {...s} />
            ))}
            <div>
              <Button onClick={onClose}>{t("access.copied")}</Button>
            </div>
          </div>
        ) : (
          <form
            className="flex flex-col gap-5"
            onSubmit={(e: FormEvent) => {
              e.preventDefault();
              create.mutate();
            }}
          >
            {!old && (
              <Field
                label={<FieldLabel htmlFor="t-name" text={t("access.name")} />}
                help={t("access.name.help")}
              >
                <Input
                  id="t-name"
                  required
                  maxLength={60}
                  autoFocus
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                />
              </Field>
            )}
            <Segmented
              name="access"
              legend={t("access.rights")}
              value={access}
              onChange={setAccess}
              options={[
                { value: "write", label: t("access.write"), text: t("access.write.text") },
                { value: "read", label: t("access.read"), text: t("access.read.text") },
              ]}
            />
            <Field label={<FieldLabel htmlFor="t-until" text={t("access.until")} />}>
              <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
                <Input
                  id="t-until"
                  type="date"
                  className="w-44"
                  min={todayKey()}
                  required={!forever}
                  disabled={forever}
                  value={forever ? "" : until}
                  onChange={(e) => setUntil(e.target.value)}
                />
                <label className="flex items-center gap-2 text-sm pointer-coarse:min-h-11">
                  <Switch checked={forever} onCheckedChange={setForever} />
                  {t("access.forever")}
                </label>
              </div>
            </Field>
            <CapField
              id="t-cap"
              label={t("access.cap")}
              help={<Help title="access.cap" lines={["access.cap.help"]} />}
              unit="€"
              text={cap}
              onText={setCap}
              unlimited={noCap}
              onUnlimited={setNoCap}
            />
            <Field
              label={
                <FieldLabel
                  htmlFor="t-project"
                  text={t("access.project")}
                  help={<Help title="access.project" lines={["access.project.help"]} />}
                />
              }
            >
              <ProjectInput id="t-project" value={project} onChange={setProject} />
            </Field>
            <ErrorText error={create.error} />
            <div className="flex gap-2">
              <Button type="submit" disabled={create.isPending}>
                {t(old ? "common.save" : "access.create")}
              </Button>
              <Button type="button" variant="outline" onClick={onClose}>
                {t("common.cancel")}
              </Button>
            </div>
          </form>
        )}
      </DialogContent>
    </Dialog>
  );
}

export function AccessPage() {
  const { t, lang } = useI18n();
  const qc = useQueryClient();
  const [edited, setEdited] = useState<Token | "new" | null>(null);
  const [renewed, setRenewed] = useState<Token | null>(null);
  const [doomed, setDoomed] = useState<Token | null>(null);
  const [old, setOld] = useState(false);
  const phone = usePhone();
  const tokens = useQuery({ queryKey: ["tokens"], queryFn: () => api<Token[]>("/tokens") });
  const revoke = useMutation({
    mutationFn: (id: number) => api(`/tokens/${id}`, { method: "DELETE" }),
    onSettled: () => qc.invalidateQueries({ queryKey: ["tokens"] }),
  });
  const renew = useMutation({
    mutationFn: (id: number) => api<{ token: string }>(`/tokens/${id}/renew`, { method: "POST" }),
    onSettled: () => qc.invalidateQueries({ queryKey: ["tokens"] }),
  });
  const state = (x: Token) =>
    x.revoked_at
      ? ("revoked" as const)
      : x.expires_at && new Date(x.expires_at) < new Date()
        ? ("expired" as const)
        : ("active" as const);
  const all = tokens.data ?? [];
  const rows = old ? all : all.filter((x) => state(x) !== "revoked");
  const actions = (x: Token) => (
    <span className="flex flex-wrap gap-2 sm:flex-nowrap sm:justify-end">
      {!x.revoked_at && (
        <Button
          variant="outline"
          size="sm"
          aria-label={t("access.editOf", { name: x.name })}
          onClick={() => setEdited(x)}
        >
          {t("common.edit")}
        </Button>
      )}
      <Button
        variant="outline"
        size="sm"
        aria-label={t("access.renewOf", { name: x.name })}
        onClick={() => setRenewed(x)}
      >
        {t("access.renew")}
      </Button>
      {!x.revoked_at && (
        <Button
          variant="outline"
          size="sm"
          aria-label={t("access.revokeOf", { name: x.name })}
          onClick={() => setDoomed(x)}
        >
          {t("access.revoke")}
        </Button>
      )}
    </span>
  );
  const spent = (x: Token) =>
    x.month_cap_eur == null
      ? euros(lang, x.month_eur)
      : `${euros(lang, x.month_eur)} / ${euros(lang, x.month_cap_eur)}`;
  const columns: Column<Token>[] = [
    {
      key: "name",
      label: t("access.name"),
      className: "w-full",
      value: (x) => x.name,
      render: (x) => (
        <>
          <span className="font-medium">{x.name}</span>
          <span className="block text-[13px] text-muted-foreground">
            …{x.hint}
            {x.project && ` · ${x.project}`}
          </span>
        </>
      ),
    },
    {
      key: "access",
      label: t("access.rights"),
      value: (x) => t(`access.${x.access}`),
      render: (x) => <span className="whitespace-nowrap">{t(`access.${x.access}`)}</span>,
    },
    {
      key: "state",
      label: t("list.status"),
      value: (x) => t(`access.state.${state(x)}`),
      render: (x) => (
        <>
          <Badge tone={state(x) === "active" ? "success" : "neutral"}>
            {t(`access.state.${state(x)}`)}
          </Badge>
          {x.expires_at && state(x) === "active" && (
            <span className="block text-[13px] whitespace-nowrap text-muted-foreground">
              {t("access.untilDay", { day: day(lang, x.expires_at) })}
            </span>
          )}
        </>
      ),
    },
    {
      key: "used",
      label: t("access.lastUsed"),
      className: "whitespace-nowrap max-md:hidden",
      value: (x) => x.last_used_at,
      render: (x) => (x.last_used_at ? dateTime(lang, x.last_used_at) : NONE),
    },
    {
      key: "count",
      label: t("nav.researches"),
      align: "right",
      className: "max-md:hidden",
      value: (x) => x.researches,
      render: (x) => num(lang, x.researches),
    },
    {
      key: "month",
      label: t("access.month"),
      align: "right",
      className: "whitespace-nowrap max-sm:hidden",
      value: (x) => x.month_eur,
      render: (x) => (
        <>
          {euros(lang, x.month_eur)}
          {x.month_cap_eur != null && (
            <span className="block text-[13px] text-muted-foreground">
              / {euros(lang, x.month_cap_eur)}
            </span>
          )}
        </>
      ),
    },
    {
      key: "actions",
      label: <span className="sr-only">{t("access.actions")}</span>,
      align: "right",
      render: actions,
    },
  ];
  return (
    <>
      <PageHeader
        title={t("nav.access")}
        text={t("access.text")}
        actions={
          <Button onClick={() => setEdited("new")}>
            <PlusIcon /> {t("access.new")}
          </Button>
        }
      />
      <Card title={t("access.tokens")}>
        <ErrorText error={tokens.error ?? revoke.error ?? renew.error} />
        {tokens.data ? (
          phone && rows.length > 0 ? (
            <ul className="flex flex-col gap-3">
              {rows.map((x) => (
                <li key={x.id} className="flex flex-col gap-3 rounded-lg border p-4 text-sm">
                  <div className="flex items-start justify-between gap-3">
                    <h3 className="min-w-0 font-medium break-words">{x.name}</h3>
                    <Badge tone={state(x) === "active" ? "success" : "neutral"}>
                      {t(`access.state.${state(x)}`)}
                    </Badge>
                  </div>
                  <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5 [&_dt]:text-muted-foreground">
                    <dt>{t("access.rights")}</dt>
                    <dd>{t(`access.${x.access}`)}</dd>
                    <dt>{t("access.month")}</dt>
                    <dd>{spent(x)}</dd>
                    <dt>{t("access.lastUsed")}</dt>
                    <dd>{x.last_used_at ? dateTime(lang, x.last_used_at) : NONE}</dd>
                    {x.expires_at && (
                      <>
                        <dt>{t("access.until")}</dt>
                        <dd>{day(lang, x.expires_at)}</dd>
                      </>
                    )}
                    {x.project && (
                      <>
                        <dt>{t("new.project")}</dt>
                        <dd>{x.project}</dd>
                      </>
                    )}
                  </dl>
                  {actions(x)}
                </li>
              ))}
            </ul>
          ) : (
            <SortableTable
              rows={rows}
              columns={columns}
              rowKey={(x) => x.id}
              empty={t("access.none")}
            />
          )
        ) : (
          tokens.isPending && <Loading />
        )}
        {all.some((x) => x.revoked_at) && (
          <label className="flex items-center gap-2 text-sm pointer-coarse:min-h-11">
            <Switch checked={old} onCheckedChange={setOld} />
            {t("access.showRevoked")}
          </label>
        )}
      </Card>
      <Card title={t("access.connect")} text={t("access.connect.text")}>
        {snippets(t, t("access.yourToken")).map((s) => (
          <Code key={s.title} {...s} />
        ))}
      </Card>
      {edited && (
        <TokenDialog old={edited === "new" ? null : edited} onClose={() => setEdited(null)} />
      )}
      {renew.data && <TokenDialog old={null} fresh={renew.data.token} onClose={renew.reset} />}
      <Confirm
        open={renewed !== null}
        title={t("access.renewTitle", { name: renewed?.name ?? "" })}
        text={t("access.renewText")}
        action={t("access.renew")}
        onClose={() => setRenewed(null)}
        onConfirm={() => {
          if (renewed) renew.mutate(renewed.id);
          setRenewed(null);
        }}
      />
      <Confirm
        open={doomed !== null}
        title={t("access.revokeTitle", { name: doomed?.name ?? "" })}
        text={t("access.revokeText")}
        action={t("access.revoke")}
        onClose={() => setDoomed(null)}
        onConfirm={() => {
          if (doomed) revoke.mutate(doomed.id);
          setDoomed(null);
        }}
      />
    </>
  );
}
