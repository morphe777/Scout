import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { PlusIcon } from "lucide-react";
import { type FormEvent, useState } from "react";
import { api, type ModelChoice, type Provider, type ProviderModel, type Settings } from "@/api";
import { CapField } from "@/components/cap";
import { Confirm } from "@/components/confirm";
import { ErrorText } from "@/components/error-text";
import { FieldLabel, Help } from "@/components/help";
import { Badge, Card, Empty, Field, Loading, Notice, PageHeader } from "@/components/layout-parts";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import { decimal, euros, field, num } from "@/format";
import { type Key, type Language, useI18n } from "@/i18n";
import { useInfo } from "./layout";

const NUMBER = "\\s*[0-9]+([.,][0-9]+)?\\s*";

function Saved({ on }: { on: boolean }) {
  const { t } = useI18n();
  return (
    <span aria-live="polite" className="text-sm text-muted-foreground">
      {on && t("common.saved")}
    </span>
  );
}

function useSave() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: Partial<Settings>) => api("/settings", { method: "PUT", body }),
    onSuccess: () => {
      for (const k of ["settings", "info", "dashboard"]) qc.invalidateQueries({ queryKey: [k] });
    },
  });
}

function CapsCard({ settings: s }: { settings: Settings }) {
  const { t, lang } = useI18n();
  const save = useSave();
  const [research, setResearch] = useState(field(lang, s.research_cap_eur ?? 1));
  const [noResearch, setNoResearch] = useState(s.research_cap_eur === null);
  const [month, setMonth] = useState(field(lang, s.month_cap_eur ?? 20));
  const [noMonth, setNoMonth] = useState(s.month_cap_eur === null);
  const [rate, setRate] = useState(field(lang, s.usd_eur));
  return (
    <Card title={t("admin.caps")} text={t("admin.caps.text")}>
      <form
        className="flex flex-col gap-5"
        onSubmit={(e) => {
          e.preventDefault();
          save.mutate({
            research_cap_eur: noResearch ? null : decimal(research),
            month_cap_eur: noMonth ? null : decimal(month),
            usd_eur: decimal(rate) ?? s.usd_eur,
          });
        }}
      >
        <div className="grid gap-5 sm:grid-cols-2">
          <CapField
            id="cap-research"
            label={t("admin.caps.research")}
            help={
              <Help
                title="admin.caps.research"
                lines={["admin.caps.research.help1", "admin.caps.research.help2"]}
                fallback="admin.caps.research.default"
              />
            }
            unit="€"
            text={research}
            onText={setResearch}
            unlimited={noResearch}
            onUnlimited={setNoResearch}
          />
          <CapField
            id="cap-month"
            label={t("admin.caps.month")}
            help={
              <Help
                title="admin.caps.month"
                lines={["admin.caps.month.help1", "admin.caps.month.help2"]}
                fallback="admin.caps.month.default"
              />
            }
            unit="€"
            text={month}
            onText={setMonth}
            unlimited={noMonth}
            onUnlimited={setNoMonth}
          />
          <Field
            label={
              <FieldLabel
                htmlFor="rate"
                text={t("admin.rate")}
                help={<Help title="admin.rate" lines={["admin.rate.help"]} />}
              />
            }
          >
            <div className="relative w-36">
              <Input
                id="rate"
                inputMode="decimal"
                required
                pattern={NUMBER}
                className="pr-8"
                value={rate}
                onChange={(e) => setRate(e.target.value)}
              />
              <span className="pointer-events-none absolute inset-y-0 right-3 flex items-center text-sm text-muted-foreground">
                €
              </span>
            </div>
          </Field>
        </div>
        <ErrorText error={save.error} />
        <div className="flex items-center gap-4">
          <Button type="submit" disabled={save.isPending}>
            {t("common.save")}
          </Button>
          <Saved on={save.isSuccess} />
        </div>
      </form>
    </Card>
  );
}

const PRESETS = [
  { name: "OpenRouter", base_url: "https://openrouter.ai/api/v1", free: false },
  { name: "Claude Bridge", base_url: "", free: true },
];

function ProviderDialog({
  provider,
  open,
  onClose,
}: {
  provider: Provider | null;
  open: boolean;
  onClose: () => void;
}) {
  const { t } = useI18n();
  const qc = useQueryClient();
  const [name, setName] = useState(provider?.name ?? "");
  const [url, setUrl] = useState(provider?.base_url ?? "");
  const [key, setKey] = useState("");
  const [free, setFree] = useState(provider?.free ?? false);
  const [parallel, setParallel] = useState(String(provider?.max_parallel ?? 4));
  const [timeout, setTimeout_] = useState(String(provider?.timeout_s ?? 600));
  const save = useMutation({
    mutationFn: () =>
      api(provider ? `/providers/${provider.id}` : "/providers", {
        method: provider ? "PUT" : "POST",
        body: {
          name,
          base_url: url.trim().replace(/\/+$/, ""),
          api_key: key || null,
          free,
          max_parallel: Number(parallel),
          timeout_s: Number(timeout),
        },
      }),
    onSuccess: () => {
      for (const k of ["providers", "models", "settings"]) qc.invalidateQueries({ queryKey: [k] });
      onClose();
    },
  });
  return (
    <Dialog open={open} onOpenChange={(o) => !o && onClose()}>
      <DialogContent closeLabel={t("common.close")} aria-describedby={undefined}>
        <DialogHeader>
          <DialogTitle>{t(provider ? "provider.edit" : "provider.add")}</DialogTitle>
        </DialogHeader>
        <form
          className="flex flex-col gap-5"
          onSubmit={(e) => {
            e.preventDefault();
            save.mutate();
          }}
        >
          {!provider && (
            <div className="flex flex-wrap items-center gap-2 text-sm">
              {t("provider.preset")}
              {PRESETS.map((p) => (
                <Button
                  key={p.name}
                  type="button"
                  variant="outline"
                  size="sm"
                  onClick={() => {
                    setName(p.name);
                    setUrl(p.base_url);
                    setFree(p.free);
                    setParallel(p.free ? "2" : "4");
                  }}
                >
                  {p.name}
                </Button>
              ))}
            </div>
          )}
          <Field label={<FieldLabel htmlFor="p-name" text={t("provider.name")} />}>
            <Input
              id="p-name"
              required
              maxLength={60}
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
          </Field>
          <Field
            label={<FieldLabel htmlFor="p-url" text={t("provider.url")} />}
            help={t("provider.url.help")}
          >
            <Input
              id="p-url"
              type="url"
              required
              placeholder="https://llm.example.com/v1"
              value={url}
              onChange={(e) => setUrl(e.target.value)}
            />
          </Field>
          <Field label={<FieldLabel htmlFor="p-key" text={t("provider.key")} />}>
            <Input
              id="p-key"
              type="password"
              autoComplete="off"
              placeholder={provider?.has_key ? t("common.keySaved") : ""}
              value={key}
              onChange={(e) => setKey(e.target.value)}
            />
          </Field>
          <label className="flex items-center gap-3 text-sm pointer-coarse:min-h-11">
            <Switch checked={free} onCheckedChange={setFree} />
            {t("provider.free")}
          </label>
          <div className="grid gap-5 sm:grid-cols-2">
            <Field
              label={
                <FieldLabel
                  htmlFor="p-parallel"
                  text={t("provider.parallel")}
                  help={
                    <Help
                      title="provider.parallel"
                      lines={["provider.parallel.help"]}
                      fallback="provider.parallel.default"
                    />
                  }
                />
              }
            >
              <Input
                id="p-parallel"
                type="number"
                min={1}
                max={32}
                required
                value={parallel}
                onChange={(e) => setParallel(e.target.value)}
              />
            </Field>
            <Field
              label={
                <FieldLabel
                  htmlFor="p-timeout"
                  text={t("provider.timeout")}
                  help={
                    <Help
                      title="provider.timeout"
                      lines={["provider.timeout.help"]}
                      fallback="provider.timeout.default"
                    />
                  }
                />
              }
            >
              <Input
                id="p-timeout"
                type="number"
                min={10}
                max={1800}
                required
                value={timeout}
                onChange={(e) => setTimeout_(e.target.value)}
              />
            </Field>
          </div>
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

function ModelForm({
  kind,
  choice,
  providers,
}: {
  kind: "fast" | "smart";
  choice: ModelChoice | null;
  providers: Provider[];
}) {
  const { t, lang } = useI18n();
  const save = useSave();
  const [provider, setProvider] = useState(String(choice?.provider_id ?? providers[0]?.id ?? ""));
  const [model, setModel] = useState(choice?.model ?? "");
  const [input, setInput] = useState(field(lang, choice?.input_usd ?? null));
  const [output, setOutput] = useState(field(lang, choice?.output_usd ?? null));
  const free = providers.find((p) => String(p.id) === provider)?.free ?? false;
  const models = useQuery({
    queryKey: ["models", provider],
    queryFn: () => api<ProviderModel[]>(`/providers/${provider}/models`),
    enabled: provider !== "",
    staleTime: 10 * 60_000,
    retry: false,
  });
  const body: ModelChoice = {
    provider_id: Number(provider),
    model: model.trim(),
    input_usd: free ? null : decimal(input),
    output_usd: free ? null : decimal(output),
  };
  const test = useMutation({
    mutationFn: () =>
      api<{ ms: number; cost_eur: number }>("/models/test", { method: "POST", body }),
  });
  const pick = (id: string) => {
    setModel(id);
    save.reset();
    test.reset();
    // The price of another model must never stay: unknown = empty, to fill in.
    const found = models.data?.find((m) => m.id === id);
    setInput(field(lang, found?.input_usd ?? null));
    setOutput(field(lang, found?.output_usd ?? null));
  };
  const id = (x: string) => `${kind}-${x}`;
  return (
    <form
      className="flex flex-col gap-4 rounded-lg border p-4"
      onSubmit={(e: FormEvent) => {
        e.preventDefault();
        save.mutate({ [`${kind}_model`]: body });
      }}
    >
      <div className="flex flex-col gap-1">
        <h3 className="flex flex-wrap items-center gap-2 font-medium">
          {t(`model.${kind}`)}
          {!choice && <Badge tone="warning">{t("model.toChoose")}</Badge>}
        </h3>
        <p className="text-sm text-muted-foreground">{t(`model.${kind}.text`)}</p>
      </div>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label={<FieldLabel htmlFor={id("provider")} text={t("model.provider")} />}>
          <Select
            id={id("provider")}
            value={provider}
            onChange={(e) => {
              setProvider(e.target.value);
              pick("");
            }}
          >
            {providers.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name}
              </option>
            ))}
          </Select>
        </Field>
        <Field
          label={<FieldLabel htmlFor={id("model")} text={t("model.model")} />}
          help={
            models.error
              ? t("model.noList")
              : models.data
                ? t("model.count", { n: num(lang, models.data.length) })
                : undefined
          }
        >
          <Input
            id={id("model")}
            list={id("list")}
            required
            autoComplete="off"
            value={model}
            onChange={(e) => pick(e.target.value)}
          />
          <datalist id={id("list")}>
            {models.data?.map((m) => (
              <option key={m.id} value={m.id} />
            ))}
          </datalist>
        </Field>
        {!free &&
          (
            [
              ["input", input, setInput],
              ["output", output, setOutput],
            ] as const
          ).map(([k, value, set]) => (
            <Field
              key={k}
              label={
                <FieldLabel
                  htmlFor={id(k)}
                  text={t(`model.${k}`)}
                  help={<Help title={`model.${k}`} lines={["model.price.help"]} />}
                />
              }
            >
              <div className="relative">
                <Input
                  id={id(k)}
                  inputMode="decimal"
                  required
                  pattern={NUMBER}
                  className="pr-8"
                  value={value}
                  onChange={(e) => set(e.target.value)}
                />
                <span className="pointer-events-none absolute inset-y-0 right-3 flex items-center text-sm text-muted-foreground">
                  $
                </span>
              </div>
            </Field>
          ))}
      </div>
      <ErrorText error={save.error ?? test.error} />
      <div className="flex flex-wrap items-center gap-2">
        <Button type="submit" disabled={save.isPending}>
          {t("common.save")}
        </Button>
        <Button
          type="button"
          variant="outline"
          disabled={!body.model || !provider || test.isPending}
          onClick={() => test.mutate()}
        >
          {t(test.isPending ? "engines.testing" : "engines.test")}
        </Button>
        {test.data ? (
          <span aria-live="polite" className="text-sm text-muted-foreground">
            {t("model.testOk", {
              s: num(lang, test.data.ms / 1000, 1),
              cost: euros(lang, test.data.cost_eur),
            })}
          </span>
        ) : (
          <Saved on={save.isSuccess} />
        )}
      </div>
    </form>
  );
}

function ModelsCard({ settings }: { settings: Settings }) {
  const { t } = useI18n();
  const qc = useQueryClient();
  const providers = useQuery({
    queryKey: ["providers"],
    queryFn: () => api<Provider[]>("/providers"),
  });
  const [edited, setEdited] = useState<Provider | "new" | null>(null);
  const [doomed, setDoomed] = useState<Provider | null>(null);
  const remove = useMutation({
    mutationFn: (id: number) => api(`/providers/${id}`, { method: "DELETE" }),
    onSettled: () => qc.invalidateQueries({ queryKey: ["providers"] }),
  });
  const rows = providers.data ?? [];
  return (
    <Card
      title={t("admin.models")}
      text={t("admin.models.text")}
      actions={
        <Button variant="outline" onClick={() => setEdited("new")}>
          <PlusIcon /> {t("provider.add")}
        </Button>
      }
    >
      <ErrorText error={providers.error ?? remove.error} />
      {providers.data && rows.length === 0 && <Empty>{t("provider.none")}</Empty>}
      {rows.length > 0 && (
        <>
          <ul className="flex flex-col divide-y">
            {rows.map((p) => (
              <li
                key={p.id}
                className="flex flex-wrap items-center gap-x-4 gap-y-2 py-3 first:pt-0"
              >
                <span className="flex min-w-0 flex-1 basis-56 flex-col">
                  <span className="flex flex-wrap items-center gap-2 font-medium">
                    {p.name}
                    {p.free && <Badge>{t("provider.subscription")}</Badge>}
                    {!p.has_key && <Badge tone="warning">{t("provider.noKey")}</Badge>}
                  </span>
                  <span className="truncate text-[13px] text-muted-foreground">{p.base_url}</span>
                </span>
                <span className="flex gap-2">
                  <Button variant="outline" size="sm" onClick={() => setEdited(p)}>
                    {t("common.edit")}
                  </Button>
                  <Button variant="outline" size="sm" onClick={() => setDoomed(p)}>
                    {t("common.delete")}
                  </Button>
                </span>
              </li>
            ))}
          </ul>
          <div className="grid gap-4 lg:grid-cols-2">
            <ModelForm kind="fast" choice={settings.fast_model} providers={rows} />
            <ModelForm kind="smart" choice={settings.smart_model} providers={rows} />
          </div>
        </>
      )}
      {edited && (
        <ProviderDialog
          open
          provider={edited === "new" ? null : edited}
          onClose={() => setEdited(null)}
        />
      )}
      <Confirm
        open={doomed !== null}
        title={t("provider.deleteTitle", { name: doomed?.name ?? "" })}
        text={t("provider.deleteText")}
        action={t("common.delete")}
        onClose={() => setDoomed(null)}
        onConfirm={() => {
          if (doomed) remove.mutate(doomed.id);
          setDoomed(null);
        }}
      />
    </Card>
  );
}

const RUN = [
  { key: "parallel_researches", min: 1, max: 10 },
  { key: "parallel_pages", min: 1, max: 16 },
  { key: "page_chars", min: 4000, max: 200000 },
  { key: "cache_days", min: 0, max: 365 },
] as const;

function RunCard({ settings: s }: { settings: Settings }) {
  const { t } = useI18n();
  const save = useSave();
  const [values, setValues] = useState(
    Object.fromEntries(RUN.map((r) => [r.key, String(s[r.key])])) as Record<
      (typeof RUN)[number]["key"],
      string
    >,
  );
  const [days, setDays] = useState(String(s.retention_days ?? 365));
  const [forever, setForever] = useState(s.retention_days === null);
  return (
    <Card title={t("admin.run")}>
      <form
        className="flex flex-col gap-5"
        onSubmit={(e) => {
          e.preventDefault();
          save.mutate({
            ...Object.fromEntries(RUN.map((r) => [r.key, Number(values[r.key])])),
            retention_days: forever ? null : Math.round(decimal(days) ?? 0),
          });
        }}
      >
        <div className="grid gap-5 sm:grid-cols-2">
          {RUN.map((r) => (
            <Field
              key={r.key}
              label={
                <FieldLabel
                  htmlFor={r.key}
                  text={t(`run.${r.key}`)}
                  help={
                    <Help
                      title={`run.${r.key}`}
                      lines={[`run.${r.key}.help`]}
                      fallback={`run.${r.key}.default` as Key}
                    />
                  }
                />
              }
            >
              <Input
                id={r.key}
                type="number"
                className="w-36"
                min={r.min}
                max={r.max}
                required
                value={values[r.key]}
                onChange={(e) => setValues({ ...values, [r.key]: e.target.value })}
              />
            </Field>
          ))}
          <CapField
            id="retention"
            label={t("run.retention")}
            help={
              <Help
                title="run.retention"
                lines={["run.retention.help"]}
                fallback="run.retention.default"
              />
            }
            unit={t("common.days")}
            text={days}
            onText={setDays}
            unlimited={forever}
            onUnlimited={setForever}
            offLabel={t("run.retention.forever")}
          />
        </div>
        <ErrorText error={save.error} />
        <div className="flex items-center gap-4">
          <Button type="submit" disabled={save.isPending}>
            {t("common.save")}
          </Button>
          <Saved on={save.isSuccess} />
        </div>
      </form>
    </Card>
  );
}

function LanguageCard() {
  const { t, lang } = useI18n();
  const qc = useQueryClient();
  const language = useMutation({
    mutationFn: (l: Language) =>
      api("/settings/language", { method: "PUT", body: { language: l } }),
    // The built-in profiles follow the language too.
    onSuccess: () => qc.invalidateQueries(),
  });
  return (
    <Card title={t("admin.language")}>
      <Select
        aria-label={t("admin.language")}
        className="max-w-48"
        value={lang}
        onChange={(e) => language.mutate(e.target.value as Language)}
      >
        <option value="fr">{t("language.fr")}</option>
        <option value="en">{t("language.en")}</option>
      </Select>
      <ErrorText error={language.error} />
    </Card>
  );
}

function PasswordCard() {
  const { t } = useI18n();
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [confirm, setConfirm] = useState("");
  const [mismatch, setMismatch] = useState(false);
  const password = useMutation({
    mutationFn: () => api("/password", { method: "POST", body: { current, new: next } }),
    onSuccess: () => {
      setCurrent("");
      setNext("");
      setConfirm("");
    },
  });
  const input = (
    id: string,
    label: Key,
    value: string,
    set: (v: string) => void,
    isNew: boolean,
    help = false,
  ) => (
    <Field
      label={
        <FieldLabel
          htmlFor={id}
          text={t(label)}
          help={
            help && (
              <Help
                title="password.rules.title"
                lines={["password.rules.length", "password.rules.phrase"]}
              />
            )
          }
        />
      }
    >
      <Input
        id={id}
        type="password"
        required
        autoComplete={isNew ? "new-password" : "current-password"}
        minLength={isNew ? 12 : undefined}
        maxLength={128}
        value={value}
        onChange={(e) => set(e.target.value)}
      />
    </Field>
  );
  return (
    <Card title={t("admin.password")}>
      <form
        className="flex flex-col gap-5"
        onSubmit={(e) => {
          e.preventDefault();
          setMismatch(next !== confirm);
          if (next === confirm) password.mutate();
        }}
      >
        <div className="grid gap-5 sm:grid-cols-3">
          {input("current", "admin.password.current", current, setCurrent, false)}
          {input("new", "admin.password.new", next, setNext, true, true)}
          {input("confirm", "admin.password.confirm", confirm, setConfirm, true)}
        </div>
        {mismatch && (
          <p role="alert" className="text-sm text-destructive">
            {t("password.mismatch")}
          </p>
        )}
        <ErrorText error={password.error} />
        <div className="flex items-center gap-4">
          <Button type="submit" disabled={password.isPending}>
            {t("common.save")}
          </Button>
          {password.isSuccess && <span className="text-sm">{t("admin.password.done")}</span>}
        </div>
      </form>
    </Card>
  );
}

function AlertsCard({ settings: s }: { settings: Settings }) {
  const { t } = useI18n();
  const qc = useQueryClient();
  const save = useSave();
  const [url, setUrl] = useState(s.webhook_url);
  const test = useMutation({
    mutationFn: () => api("/settings/webhook/test", { method: "POST" }),
    onSettled: () => qc.invalidateQueries({ queryKey: ["settings"] }),
  });
  return (
    <Card title={t("alerts.title")} text={t("alerts.text")}>
      <form
        className="flex flex-col gap-5"
        onSubmit={(e) => {
          e.preventDefault();
          test.reset();
          // The alerts link to the app: its address is the one used now.
          save.mutate({ webhook_url: url.trim(), public_url: window.location.origin });
        }}
      >
        <Field
          label={
            <FieldLabel
              htmlFor="webhook"
              text={t("alerts.url")}
              help={<Help title="alerts.url" lines={["alerts.url.help1", "alerts.url.help2"]} />}
            />
          }
        >
          <Input
            id="webhook"
            type="url"
            maxLength={1000}
            autoComplete="off"
            value={url}
            onChange={(e) => {
              setUrl(e.target.value);
              save.reset();
              test.reset();
            }}
          />
        </Field>
        {s.webhook_error && !test.error && (
          <Notice tone="warning">{t("alerts.failed", { error: s.webhook_error })}</Notice>
        )}
        <ErrorText error={save.error ?? test.error} />
        <div className="flex flex-wrap items-center gap-2">
          <Button type="submit" disabled={save.isPending}>
            {t("common.save")}
          </Button>
          <Button
            type="button"
            variant="outline"
            disabled={!s.webhook_url || url !== s.webhook_url || test.isPending}
            onClick={() => test.mutate()}
          >
            {t("engines.test")}
          </Button>
          {save.isSuccess && !test.isSuccess && (
            <span className="text-sm">{t("common.saved")}</span>
          )}
          {test.isSuccess && <span className="text-sm">{t("alerts.sent")}</span>}
        </div>
      </form>
    </Card>
  );
}

export function AdministrationPage() {
  const { t } = useI18n();
  const info = useInfo();
  const settings = useQuery({ queryKey: ["settings"], queryFn: () => api<Settings>("/settings") });
  return (
    <>
      <PageHeader title={t("nav.admin")} />
      <ErrorText error={settings.error} />
      {info && !info.keys_encrypted && <Notice tone="warning">{t("admin.clearKeys")}</Notice>}
      {settings.data ? (
        <>
          <ModelsCard settings={settings.data} />
          <CapsCard settings={settings.data} />
          <RunCard settings={settings.data} />
          <AlertsCard settings={settings.data} />
        </>
      ) : (
        settings.isPending && <Loading />
      )}
      <LanguageCard />
      <PasswordCard />
    </>
  );
}
