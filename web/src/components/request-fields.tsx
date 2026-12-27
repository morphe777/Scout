import { useQuery } from "@tanstack/react-query";
import { ChevronDownIcon } from "lucide-react";
import { useState } from "react";
import { api, type Depth, type ProfileRow, type RequestParams, type Settings } from "@/api";
import { CapField } from "@/components/cap";
import { Segmented } from "@/components/choice";
import { FieldLabel, Help } from "@/components/help";
import { Field } from "@/components/layout-parts";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";
import { decimal, domains, euros, field } from "@/format";
import { type Language, useI18n } from "@/i18n";
import { cn } from "@/lib/utils";

// What is asked, as typed on screen: the same form for a research and for a watch.
export type RequestForm = {
  query: string;
  context: string;
  profile: string;
  depth: Depth;
  language: string;
  cap: string;
  noCap: boolean;
  canAsk: boolean;
  project: string;
  period: string;
  country: string;
  languages: string;
  sites: string;
  urls: string;
  confidential: boolean;
};

export const emptyRequest = (lang: Language): RequestForm => ({
  query: "",
  context: "",
  profile: "",
  depth: "standard",
  language: lang,
  cap: "",
  noCap: true,
  canAsk: true,
  project: "",
  period: "",
  country: "",
  languages: "",
  sites: "",
  urls: "",
  confidential: false,
});

export const filledRequest = (
  lang: Language,
  r: { query: string; context?: string; profile: string; project?: string },
  p: RequestParams,
): RequestForm => ({
  query: r.query,
  context: r.context ?? "",
  profile: r.profile,
  depth: p.depth,
  language: p.language ?? lang,
  cap: field(lang, p.asked_cap_eur ?? null),
  noCap: p.asked_cap_eur == null,
  canAsk: p.can_ask,
  project: r.project ?? "",
  period: p.max_age_days ? String(p.max_age_days) : "",
  country: p.country ?? "",
  languages: (p.languages ?? []).join(", "),
  sites: (p.sites ?? []).join("\n"),
  urls: (p.urls ?? []).join("\n"),
  confidential: p.confidential ?? false,
});

const lines = (text: string) =>
  text
    .split(/[\s,;]+/)
    .map((x) => x.trim())
    .filter(Boolean);

export const requestBody = (f: RequestForm) => ({
  query: f.query,
  context: f.context,
  profile: f.profile || null,
  depth: f.depth,
  language: f.language,
  max_cost_eur: f.noCap ? null : decimal(f.cap),
  can_ask: f.canAsk,
  project: f.project.trim(),
  max_age_days: f.period ? Number(f.period) : null,
  country: f.country.trim().toLowerCase() || null,
  languages: lines(f.languages.toLowerCase()),
  sites: domains(f.sites),
  urls: lines(f.urls),
  confidential: f.confidential,
});

const PERIODS = ["7", "30", "180", "365", "1095"];

export function ProjectInput({
  id,
  value,
  onChange,
}: {
  id: string;
  value: string;
  onChange: (v: string) => void;
}) {
  const projects = useQuery({
    queryKey: ["projects"],
    queryFn: () => api<string[]>("/projects"),
  });
  return (
    <>
      <Input
        id={id}
        list={`${id}-list`}
        maxLength={60}
        autoComplete="off"
        value={value}
        onChange={(e) => onChange(e.target.value)}
      />
      <datalist id={`${id}-list`}>
        {projects.data?.map((p) => (
          <option key={p} value={p} />
        ))}
      </datalist>
    </>
  );
}

export function RequestFields({
  value: f,
  onChange,
  person = true,
  open = false,
}: {
  value: RequestForm;
  onChange: (change: Partial<RequestForm>) => void;
  // Somebody is there to answer the questions of Scout.
  person?: boolean;
  open?: boolean;
}) {
  const { t, lang } = useI18n();
  const [more, setMore] = useState(open);
  const profiles = useQuery({
    queryKey: ["profiles"],
    queryFn: () => api<ProfileRow[]>("/profiles"),
  });
  const settings = useQuery({ queryKey: ["settings"], queryFn: () => api<Settings>("/settings") });
  const rows = (profiles.data ?? []).filter((p) => p.enabled || p.id === f.profile);
  const chosen = rows.find((p) => p.id === f.profile);
  const general = settings.data?.research_cap_eur;
  return (
    <>
      <Field label={<FieldLabel htmlFor="query" text={t("new.query")} />}>
        <Textarea
          id="query"
          required
          minLength={3}
          maxLength={4000}
          autoFocus={person}
          placeholder={t("new.query.placeholder")}
          value={f.query}
          onChange={(e) => onChange({ query: e.target.value })}
          onKeyDown={(e) => {
            if (e.key === "Enter" && (e.ctrlKey || e.metaKey))
              e.currentTarget.form?.requestSubmit();
          }}
        />
      </Field>
      <div className="grid gap-5 sm:grid-cols-2">
        <Field
          label={
            <FieldLabel
              htmlFor="profile"
              text={t("new.profile")}
              help={
                <Help
                  title="new.profile"
                  lines={["new.profile.help1", "new.profile.help2"]}
                  fallback="new.profile.default"
                />
              }
            />
          }
          help={chosen?.profile.description ?? t("new.profile.auto.text")}
        >
          <Select
            id="profile"
            value={f.profile}
            onChange={(e) => onChange({ profile: e.target.value })}
          >
            <option value="">{t("new.profile.auto")}</option>
            {rows.map((p) => (
              <option key={p.id} value={p.id}>
                {p.profile.name}
              </option>
            ))}
          </Select>
        </Field>
        <Segmented
          name="depth"
          legend={t("new.depth")}
          value={f.depth}
          onChange={(depth) => onChange({ depth })}
          options={(["quick", "standard", "deep"] as const).map((d) => ({
            value: d,
            label: t(`depth.${d}`),
            text: t(`depth.${d}.text`),
          }))}
        />
      </div>
      <button
        type="button"
        aria-expanded={more}
        onClick={() => setMore((m) => !m)}
        className="focus-ring inline-flex items-center gap-1.5 self-start rounded-sm text-sm font-medium pointer-coarse:min-h-11"
      >
        <ChevronDownIcon
          className={cn("size-4 transition-transform", more && "rotate-180")}
          aria-hidden="true"
        />
        {t("new.more")}
      </button>
      {more && (
        <div className="flex flex-col gap-5">
          <Field label={<FieldLabel htmlFor="context" text={t("new.context")} />}>
            <Textarea
              id="context"
              maxLength={20000}
              placeholder={t("new.context.placeholder")}
              value={f.context}
              onChange={(e) => onChange({ context: e.target.value })}
            />
          </Field>
          <div className="grid gap-5 sm:grid-cols-2">
            <Field
              label={
                <FieldLabel
                  htmlFor="project"
                  text={t("new.project")}
                  help={<Help title="new.project" lines={["new.project.help"]} />}
                />
              }
            >
              <ProjectInput
                id="project"
                value={f.project}
                onChange={(project) => onChange({ project })}
              />
            </Field>
            <CapField
              id="cap"
              label={t("new.cap")}
              help={<Help title="new.cap" lines={["new.cap.help1", "new.cap.help2"]} />}
              unit="€"
              text={f.cap}
              onText={(cap) => onChange({ cap })}
              unlimited={f.noCap}
              onUnlimited={(noCap) => onChange({ noCap })}
              offLabel={
                general == null
                  ? t("common.unlimited")
                  : t("new.cap.general", { cap: euros(lang, general) })
              }
            />
            <Field label={<FieldLabel htmlFor="period" text={t("new.period")} />}>
              <Select
                id="period"
                value={f.period}
                onChange={(e) => onChange({ period: e.target.value })}
              >
                <option value="">{t("new.asProfile")}</option>
                {[...new Set([...PERIODS, ...(f.period ? [f.period] : [])])].map((d) => (
                  <option key={d} value={d}>
                    {t("new.period.days", { n: d })}
                  </option>
                ))}
              </Select>
            </Field>
            <Field
              label={
                <FieldLabel
                  htmlFor="country"
                  text={t("profile.country")}
                  help={
                    <Help
                      title="profile.country"
                      lines={["profile.country.help", "new.country.help"]}
                    />
                  }
                />
              }
            >
              <Input
                id="country"
                maxLength={2}
                pattern="[A-Za-z]{2}"
                autoComplete="off"
                placeholder={t("new.asProfile")}
                value={f.country}
                onChange={(e) => onChange({ country: e.target.value })}
              />
            </Field>
            <Field
              label={
                <FieldLabel
                  htmlFor="sites"
                  text={t("new.sites")}
                  help={<Help title="new.sites" lines={["new.sites.help"]} />}
                />
              }
            >
              <Textarea
                id="sites"
                className="min-h-20"
                placeholder="example.com"
                value={f.sites}
                onChange={(e) => onChange({ sites: e.target.value })}
              />
            </Field>
            <Field
              label={
                <FieldLabel
                  htmlFor="urls"
                  text={t("new.urls")}
                  help={<Help title="new.urls" lines={["new.urls.help"]} />}
                />
              }
            >
              <Textarea
                id="urls"
                className="min-h-20"
                placeholder="https://example.com/page"
                value={f.urls}
                onChange={(e) => onChange({ urls: e.target.value })}
              />
            </Field>
            <Field
              label={
                <FieldLabel
                  htmlFor="languages"
                  text={t("profile.languages")}
                  help={<Help title="profile.languages" lines={["profile.languages.help"]} />}
                />
              }
            >
              <Input
                id="languages"
                autoComplete="off"
                pattern="\s*[A-Za-z]{2}([\s,;]+[A-Za-z]{2}){0,4}[\s,;]*"
                placeholder={t("new.asProfile")}
                value={f.languages}
                onChange={(e) => onChange({ languages: e.target.value })}
              />
            </Field>
            <Field label={<FieldLabel htmlFor="language" text={t("new.language")} />}>
              <Select
                id="language"
                value={f.language}
                onChange={(e) => onChange({ language: e.target.value })}
              >
                {["fr", "en", "de", "es", "it"].map((l) => (
                  <option key={l} value={l}>
                    {t(`language.${l}` as "language.fr")}
                  </option>
                ))}
              </Select>
            </Field>
          </div>
          <label className="flex items-start gap-3 text-sm pointer-coarse:min-h-11">
            <Switch
              checked={f.confidential}
              onCheckedChange={(confidential) => onChange({ confidential })}
            />
            <span className="flex min-w-0 flex-col">
              <span>{t("new.confidential")}</span>
              <span className="text-[13px] text-muted-foreground">
                {t("new.confidential.text")}
              </span>
            </span>
          </label>
          {person && (
            <label className="flex items-center gap-3 text-sm pointer-coarse:min-h-11">
              <Switch checked={f.canAsk} onCheckedChange={(canAsk) => onChange({ canAsk })} />
              {t("new.canAsk")}
            </label>
          )}
        </div>
      )}
    </>
  );
}
