import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ChevronDownIcon, ExternalLinkIcon } from "lucide-react";
import { type FormEvent, useState } from "react";
import { api, type Connector } from "@/api";
import { ErrorText } from "@/components/error-text";
import { FieldLabel, Help } from "@/components/help";
import { Badge, Field, Loading, Notice, PageHeader } from "@/components/layout-parts";
import { codeText } from "@/components/status";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Switch } from "@/components/ui/switch";
import { decimal, euros, field, num } from "@/format";
import { type Key, useI18n } from "@/i18n";
import { cn } from "@/lib/utils";

// Where to get a key.
const SITES: Record<string, string> = {
  searxng: "https://docs.searxng.org/",
  serper: "https://serper.dev/api-keys",
  perplexity: "https://www.perplexity.ai/settings/api",
  reddit: "https://www.reddit.com/prefs/apps",
  stackexchange: "https://stackapps.com/apps/oauth/register",
  github: "https://github.com/settings/personal-access-tokens",
  openalex: "https://openalex.org/settings/api",
  semanticscholar: "https://www.semanticscholar.org/product/api#api-key-form",
  browserless: "https://docs.browserless.io/",
};
const GROUPS = [
  { key: "web", ids: ["searxng", "serper", "perplexity", "wikipedia"] },
  { key: "community", ids: ["reddit", "hackernews", "stackexchange", "github", "appstore"] },
  { key: "papers", ids: ["openalex", "semanticscholar", "europepmc", "arxiv", "crossref"] },
  { key: "reading", ids: ["browserless", "wayback"] },
] as const;

const TONE = {
  to_set: "neutral",
  untested: "neutral",
  failing: "warning",
  ready: "success",
} as const;

function ConnectorRow({ c }: { c: Connector }) {
  const { t, lang } = useI18n();
  const qc = useQueryClient();
  const [open, setOpen] = useState(false);
  const [values, setValues] = useState<Record<string, string>>(
    Object.fromEntries(c.options.filter((o) => !o.secret).map((o) => [o.key, o.value])),
  );
  const [cost, setCost] = useState(field(lang, c.cost_usd));
  const paid = c.cost_usd > 0 || ["serper", "perplexity"].includes(c.id);
  const refresh = () => {
    for (const k of ["connectors", "profiles", "info"]) qc.invalidateQueries({ queryKey: [k] });
  };
  const save = useMutation({
    mutationFn: (enabled: boolean) =>
      api(`/connectors/${c.id}`, {
        method: "PUT",
        body: {
          enabled,
          // An untouched key is not sent: the saved one is kept.
          config: Object.fromEntries(c.options.map((o) => [o.key, values[o.key] ?? null])),
          cost_usd: decimal(cost) ?? 0,
        },
      }),
    onSuccess: () => {
      setValues((v) =>
        Object.fromEntries(
          Object.entries(v).filter(([k]) => !c.options.find((o) => o.key === k)?.secret),
        ),
      );
      test.reset();
      refresh();
    },
  });
  const test = useMutation({
    mutationFn: () => api<{ results: number }>(`/connectors/${c.id}/test`, { method: "POST" }),
    onSettled: refresh,
  });
  return (
    <li className="flex flex-col gap-4 py-4 first:pt-0 last:pb-0">
      <div className="flex items-center gap-4">
        <div className="flex min-w-0 flex-1 flex-col gap-0.5">
          <span className="flex flex-wrap items-center gap-2">
            <span className="font-medium">{c.name}</span>
            {c.state !== "off" && (
              <Badge tone={TONE[c.state]}>
                <span className="inline-block first-letter:uppercase">
                  {t(`engines.${c.state}`)}
                </span>
              </Badge>
            )}
          </span>
          <span className="text-sm text-muted-foreground">{t(`connector.${c.id}` as Key)}</span>
          {c.month_calls > 0 && (
            <span className="text-[13px] text-muted-foreground">
              {t("engines.month", { n: num(lang, c.month_calls), cost: euros(lang, c.month_eur) })}
              {c.month_errors > 0 && ` · ${t("engines.errors", { n: num(lang, c.month_errors) })}`}
            </span>
          )}
          {c.last_error && c.ready && (
            <span className="text-[13px] text-warning">
              {t("engines.lastError", {
                error: codeText(t, "error", c.last_error),
              })}
            </span>
          )}
        </div>
        <Button
          variant="outline"
          size="sm"
          aria-expanded={open}
          onClick={() => setOpen((o) => !o)}
          aria-label={t("engines.settingsOf", { name: c.name })}
        >
          <span className="max-sm:hidden">{t("engines.settings")}</span>
          <ChevronDownIcon className={cn("transition-transform", open && "rotate-180")} />
        </Button>
        <Switch
          checked={c.enabled}
          disabled={save.isPending}
          aria-label={t("engines.enable", { name: c.name })}
          onCheckedChange={(v) => save.mutate(v)}
        />
      </div>
      {!open && <ErrorText error={save.error} />}
      {open && (
        <form
          className="flex flex-col gap-4 rounded-lg border bg-background p-4"
          onSubmit={(e: FormEvent) => {
            e.preventDefault();
            save.mutate(true);
          }}
        >
          {c.options.map((o) => (
            <Field
              key={o.key}
              label={
                <FieldLabel
                  htmlFor={`${c.id}-${o.key}`}
                  text={`${t(`option.${o.key}` as Key)}${o.required ? "" : ` (${t("common.optional")})`}`}
                />
              }
              help={
                o.key === "engines" || (o.key === "site" && c.id === "stackexchange")
                  ? t(`option.${o.key}.help` as Key)
                  : undefined
              }
            >
              <Input
                id={`${c.id}-${o.key}`}
                type={o.secret ? "password" : o.key === "url" ? "url" : "text"}
                autoComplete="off"
                required={o.required && !o.set}
                placeholder={o.secret && o.set ? t("common.keySaved") : ""}
                value={values[o.key] ?? ""}
                onChange={(e) => setValues({ ...values, [o.key]: e.target.value })}
              />
            </Field>
          ))}
          {paid && (
            <Field
              className="max-w-48"
              label={
                <FieldLabel
                  htmlFor={`${c.id}-cost`}
                  text={t("engines.cost")}
                  help={<Help title="engines.cost" lines={["engines.cost.help"]} />}
                />
              }
            >
              <Input
                id={`${c.id}-cost`}
                inputMode="decimal"
                required
                pattern="\s*[0-9]+([.,][0-9]+)?\s*"
                value={cost}
                onChange={(e) => setCost(e.target.value)}
              />
            </Field>
          )}
          {SITES[c.id] && (
            <a
              href={SITES[c.id]}
              target="_blank"
              rel="noreferrer noopener"
              className="link inline-flex items-center gap-1 self-start text-sm pointer-coarse:min-h-11"
            >
              {t(c.id === "searxng" || c.id === "browserless" ? "engines.doc" : "engines.getKey")}
              <ExternalLinkIcon className="size-3.5" aria-hidden="true" />
            </a>
          )}
          <ErrorText error={save.error ?? test.error} />
          <div className="flex flex-wrap items-center gap-2">
            {(c.options.length > 0 || paid) && (
              <Button type="submit" disabled={save.isPending}>
                {t("common.save")}
              </Button>
            )}
            <Button
              type="button"
              variant="outline"
              disabled={!c.ready || test.isPending}
              onClick={() => test.mutate()}
            >
              {t(test.isPending ? "engines.testing" : "engines.test")}
            </Button>
            <span aria-live="polite" className="text-sm">
              {test.data
                ? t("engines.testOk", { n: test.data.results })
                : save.isSuccess && t("common.saved")}
            </span>
          </div>
        </form>
      )}
    </li>
  );
}

export function EnginesPage() {
  const { t } = useI18n();
  const connectors = useQuery({
    queryKey: ["connectors"],
    queryFn: () => api<Connector[]>("/connectors"),
  });
  const by = new Map(connectors.data?.map((c) => [c.id, c]));
  const web = connectors.data?.some(
    (c) => c.ready && ["searxng", "serper", "perplexity"].includes(c.id),
  );
  return (
    <>
      <PageHeader title={t("nav.engines")} text={t("engines.text")} />
      <ErrorText error={connectors.error} />
      {connectors.data ? (
        <>
          {!web && <Notice tone="warning">{t("engines.noWeb")}</Notice>}
          {GROUPS.map((g) => (
            <section key={g.key} className="flex flex-col gap-3">
              <h2 className="text-base font-semibold">{t(`engines.${g.key}`)}</h2>
              <ul className="flex flex-col divide-y rounded-xl border bg-card p-4 shadow-xs sm:p-5">
                {g.ids.map((id) => {
                  const c = by.get(id);
                  return c && <ConnectorRow key={id} c={c} />;
                })}
              </ul>
            </section>
          ))}
        </>
      ) : (
        connectors.isPending && <Loading />
      )}
    </>
  );
}
