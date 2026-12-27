import { useMutation, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import {
  api,
  CALL_TYPES,
  type CallType,
  type ModelChoice,
  type Provider,
  type ProviderModel,
  type TypeModels,
} from "@/api";
import { ErrorText } from "@/components/error-text";
import { FieldLabel, Help } from "@/components/help";
import { Field } from "@/components/layout-parts";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import { decimal, euros, field, num } from "@/format";
import { useI18n } from "@/i18n";

export const NUMBER = "\\s*[0-9]+([.,][0-9]+)?\\s*";

// The model that serves a type without its own.
const BASE: Record<CallType, "fast" | "smart"> = {
  reflection: "smart",
  sorting: "fast",
  reading: "fast",
  writing: "smart",
  checking: "fast",
};

export function useProviders() {
  return useQuery({ queryKey: ["providers"], queryFn: () => api<Provider[]>("/providers") });
}

// A model being chosen: provider, name, prices, as typed on screen.
export function useModelDraft(
  choice: ModelChoice | null,
  providers: Provider[],
  onChange?: () => void,
) {
  const { lang } = useI18n();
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
    onChange?.();
    test.reset();
    // The price of another model must never stay: unknown = empty, to fill in.
    const found = models.data?.find((m) => m.id === id);
    setInput(field(lang, found?.input_usd ?? null));
    setOutput(field(lang, found?.output_usd ?? null));
  };
  const change = (id: string) => {
    setProvider(id);
    pick("");
  };
  return {
    ...{ providers, provider, change, model, pick, free, models, body, test },
    ...{ input, setInput, output, setOutput },
  };
}
export type ModelDraft = ReturnType<typeof useModelDraft>;

export function ModelInputs({ name, draft: d }: { name: string; draft: ModelDraft }) {
  const { t, lang } = useI18n();
  const id = (x: string) => `${name}-${x}`;
  return (
    <div className="grid gap-4 sm:grid-cols-2">
      <Field label={<FieldLabel htmlFor={id("provider")} text={t("model.provider")} />}>
        <Select
          id={id("provider")}
          value={d.provider}
          onChange={(e) => {
            d.change(e.target.value);
          }}
        >
          {d.providers.map((p) => (
            <option key={p.id} value={p.id}>
              {p.name}
            </option>
          ))}
        </Select>
      </Field>
      <Field
        label={<FieldLabel htmlFor={id("model")} text={t("model.model")} />}
        help={
          d.models.error
            ? t("model.noList")
            : d.models.data
              ? t("model.count", { n: num(lang, d.models.data.length) })
              : undefined
        }
      >
        <Input
          id={id("model")}
          list={id("list")}
          required
          autoComplete="off"
          value={d.model}
          onChange={(e) => d.pick(e.target.value)}
        />
        <datalist id={id("list")}>
          {d.models.data?.map((m) => (
            <option key={m.id} value={m.id} />
          ))}
        </datalist>
      </Field>
      {!d.free &&
        (
          [
            ["input", d.input, d.setInput],
            ["output", d.output, d.setOutput],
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
  );
}

export function ModelTest({ draft: d }: { draft: ModelDraft }) {
  const { t, lang } = useI18n();
  return (
    <>
      <Button
        type="button"
        variant="outline"
        disabled={!d.body.model || !d.provider || d.test.isPending}
        onClick={() => d.test.mutate()}
      >
        {t(d.test.isPending ? "engines.testing" : "engines.test")}
      </Button>
      {d.test.data && (
        <span aria-live="polite" className="text-sm text-muted-foreground">
          {t("model.testOk", {
            s: num(lang, d.test.data.ms / 1000, 1),
            cost: euros(lang, d.test.data.cost_eur),
          })}
        </span>
      )}
    </>
  );
}

// One of the two parts of the window: off, or a model.
function Part({
  name,
  on,
  onToggle,
  label,
  text,
  draft,
}: {
  name: string;
  on: boolean;
  onToggle: (v: boolean) => void;
  label: string;
  text: string;
  draft: ModelDraft;
}) {
  return (
    <div className="flex flex-col gap-4">
      <label className="flex items-start gap-3 text-sm pointer-coarse:min-h-11">
        <Switch checked={on} onCheckedChange={onToggle} />
        <span className="flex min-w-0 flex-col">
          <span className="font-medium">{label}</span>
          <span className="text-muted-foreground">{text}</span>
        </span>
      </label>
      {on && (
        <>
          <ModelInputs name={name} draft={draft} />
          <ErrorText error={draft.test.error} />
          <div className="flex flex-wrap items-center gap-2">
            <ModelTest draft={draft} />
          </div>
        </>
      )}
    </div>
  );
}

function TypeDialog({
  type,
  value,
  providers,
  exception,
  onSave,
  onClose,
}: {
  type: CallType;
  value: TypeModels;
  providers: Provider[];
  exception: boolean;
  onSave: (v: TypeModels) => Promise<unknown>;
  onClose: () => void;
}) {
  const { t } = useI18n();
  const [own, setOwn] = useState(value.model !== null);
  const [spare, setSpare] = useState(value.backup !== null);
  const model = useModelDraft(value.model, providers);
  const backup = useModelDraft(value.backup, providers);
  const save = useMutation({
    mutationFn: () =>
      onSave({ model: own ? model.body : null, backup: spare ? backup.body : null }),
    onSuccess: onClose,
  });
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent closeLabel={t("common.close")} aria-describedby={undefined}>
        <DialogHeader>
          <DialogTitle>{t(`type_of_call.${type}`)}</DialogTitle>
        </DialogHeader>
        <form
          className="flex flex-col gap-6"
          onSubmit={(e) => {
            e.preventDefault();
            // Inside the form of a profile, which must not be saved with it.
            e.stopPropagation();
            save.mutate();
          }}
        >
          <p className="text-sm text-muted-foreground">{t(`type_of_call.${type}.text`)}</p>
          <Part
            name="own"
            on={own}
            onToggle={setOwn}
            label={t(exception ? "types.exception" : "types.own")}
            text={t(exception ? "types.exception.text" : `types.own.${BASE[type]}`)}
            draft={model}
          />
          {!exception && (
            <Part
              name="backup"
              on={spare}
              onToggle={setSpare}
              label={t("types.backup")}
              text={t("types.backup.text")}
              draft={backup}
            />
          )}
          <ErrorText error={save.error} />
          <div className="flex gap-2">
            <Button type="submit" disabled={save.isPending}>
              {t(exception ? "common.apply" : "common.save")}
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

// The five types of call, what serves each one, and the way to change it.
export function TypeList({
  values,
  providers,
  exception = false,
  onSave,
}: {
  values: Partial<Record<CallType, TypeModels>>;
  providers: Provider[];
  // For one profile: only what differs from the general setting.
  exception?: boolean;
  onSave: (type: CallType, v: TypeModels) => Promise<unknown>;
}) {
  const { t } = useI18n();
  const [edited, setEdited] = useState<CallType | null>(null);
  const of = (type: CallType) => values[type] ?? { model: null, backup: null };
  const shown = (c: ModelChoice) =>
    `${c.model} (${providers.find((p) => p.id === c.provider_id)?.name ?? "?"})`;
  return (
    <>
      <ul className="flex flex-col divide-y">
        {CALL_TYPES.map((type) => {
          const { model, backup } = of(type);
          return (
            <li key={type} className="flex flex-wrap items-center gap-x-4 gap-y-2 py-3 first:pt-0">
              <span className="flex min-w-0 flex-1 basis-56 flex-col">
                <span className="font-medium">{t(`type_of_call.${type}`)}</span>
                <span className="text-[13px] text-muted-foreground">
                  {t(`type_of_call.${type}.text`)}
                </span>
              </span>
              <span className="flex min-w-0 flex-1 basis-56 flex-col text-sm break-words">
                <span className={model ? "" : "text-muted-foreground"}>
                  {model ? shown(model) : t(exception ? "types.general" : `model.${BASE[type]}`)}
                </span>
                {!exception && (
                  <span className="text-[13px] text-muted-foreground">
                    {backup ? t("types.backup.is", { model: shown(backup) }) : t("types.noBackup")}
                  </span>
                )}
              </span>
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={providers.length === 0}
                aria-label={t("types.edit", { type: t(`type_of_call.${type}`) })}
                onClick={() => setEdited(type)}
              >
                {t("common.edit")}
              </Button>
            </li>
          );
        })}
      </ul>
      {edited && (
        <TypeDialog
          type={edited}
          value={of(edited)}
          providers={providers}
          exception={exception}
          onSave={(v) => onSave(edited, v)}
          onClose={() => setEdited(null)}
        />
      )}
    </>
  );
}
