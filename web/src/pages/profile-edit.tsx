import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate, useParams, useSearch } from "@tanstack/react-router";
import { ArrowDownIcon, ArrowUpIcon, PlusIcon, Trash2Icon } from "lucide-react";
import { type FormEvent, useState } from "react";
import {
  api,
  type Connector,
  type FieldSpec,
  type FieldType,
  type Profile,
  type ProfileRow,
  type RecordSpec,
} from "@/api";
import { CapField } from "@/components/cap";
import { Chips } from "@/components/choice";
import { Confirm } from "@/components/confirm";
import { ErrorText } from "@/components/error-text";
import { FieldLabel, Help } from "@/components/help";
import { Card, Field, Loading, Notice, PageHeader } from "@/components/layout-parts";
import { TypeList, useProviders } from "@/components/models";
import { codeText } from "@/components/status";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";
import { decimal, domains, field as shown } from "@/format";
import { type Key, useI18n } from "@/i18n";

const TYPES: FieldType[] = ["text", "number", "price", "rating", "date", "quote"];
const EMPTY: Profile = {
  name: "",
  description: "",
  method: "",
  query_guide: "",
  trust_guide: "",
  report_guide: "",
  engines: ["searxng", "serper"],
  preferred_domains: [],
  excluded_domains: [],
  languages: ["fr", "en"],
  country: "fr",
  max_age_days: null,
  cache_days: null,
  lateral: false,
  look_first: false,
  citations: false,
  links: false,
  verify: true,
  iterations: 2,
  queries: 10,
  pages: 15,
  max_cost_eur: null,
  records: null,
  models: {},
};
// Rows are moved and deleted: each keeps its own identity on screen.
type Row = FieldSpec & { uid: number };
let uid = 0;
const withUid = (f: FieldSpec): Row => {
  uid += 1;
  return { ...f, uid };
};

function toKey(label: string, taken: string[]): string {
  const base =
    label
      .normalize("NFKD")
      .replace(/[\u0300-\u036f]/g, "")
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "_")
      .replace(/^[^a-z]+|_+$/g, "")
      .slice(0, 26) || "champ";
  let key = base;
  for (let i = 2; taken.includes(key); i++) key = `${base}_${i}`;
  return key;
}

function RecordsEditor({
  spec,
  rows,
  onSpec,
  onRows,
}: {
  spec: RecordSpec;
  rows: Row[];
  onSpec: (s: RecordSpec) => void;
  onRows: (r: Row[]) => void;
}) {
  const { t } = useI18n();
  const [doomed, setDoomed] = useState<Row | null>(null);
  const drop = (r: Row) => {
    onRows(rows.filter((x) => x.uid !== r.uid).filter((x) => !r.key || !x.sum_of.includes(r.key)));
    onSpec({
      ...spec,
      key_fields: spec.key_fields.filter((k) => k !== r.key),
      sort_by: spec.sort_by === r.key ? "" : spec.sort_by,
    });
  };
  const change = (i: number, c: Partial<Row>) =>
    onRows(rows.map((r, j) => (i === j ? { ...r, ...c } : r)));
  const move = (i: number, by: number) => {
    const next = [...rows];
    [next[i], next[i + by]] = [next[i + by], next[i]];
    onRows(next);
  };
  return (
    <div className="flex flex-col gap-5">
      <Confirm
        open={doomed !== null}
        title={t("records.removeTitle", { name: doomed?.label ?? "" })}
        text={t("records.removeText")}
        action={t("common.delete")}
        onClose={() => setDoomed(null)}
        onConfirm={() => {
          if (doomed) drop(doomed);
          setDoomed(null);
        }}
      />
      <Field label={<FieldLabel htmlFor="r-name" text={t("records.name")} />}>
        <Input
          id="r-name"
          required
          maxLength={80}
          value={spec.name}
          onChange={(e) => onSpec({ ...spec, name: e.target.value })}
        />
      </Field>
      <Field label={<FieldLabel htmlFor="r-instructions" text={t("records.instructions")} />}>
        <Textarea
          id="r-instructions"
          value={spec.instructions}
          onChange={(e) => onSpec({ ...spec, instructions: e.target.value })}
        />
      </Field>
      <fieldset className="flex flex-col gap-3">
        <legend className="mb-2 text-sm font-medium">{t("records.fields")}</legend>
        {rows.map((r, i) => (
          <div key={r.uid} className="flex flex-col gap-3 rounded-lg border p-3">
            <div className="grid gap-3 sm:grid-cols-[1fr_10rem]">
              <Input
                aria-label={t("records.field.label", { n: i + 1 })}
                placeholder={t("records.field.placeholder")}
                required
                maxLength={80}
                value={r.label}
                onChange={(e) => change(i, { label: e.target.value })}
              />
              <Select
                aria-label={t("records.field.type", { n: i + 1 })}
                value={r.type}
                disabled={r.sum_of.length > 0}
                onChange={(e) => change(i, { type: e.target.value as FieldType })}
              >
                {TYPES.map((x) => (
                  <option key={x} value={x}>
                    {t(`type.${x}`)}
                  </option>
                ))}
              </Select>
            </div>
            {r.sum_of.length > 0 ? (
              <p className="text-[13px] text-muted-foreground">
                {t("records.sum", {
                  fields: r.sum_of
                    .map((k) => rows.find((x) => x.key === k)?.label ?? k)
                    .join(" + "),
                })}
              </p>
            ) : (
              <Input
                aria-label={t("records.field.help", { n: i + 1 })}
                placeholder={t("records.field.helpPlaceholder")}
                value={r.help}
                onChange={(e) => change(i, { help: e.target.value })}
              />
            )}
            <div className="flex flex-wrap items-center gap-x-5 gap-y-2 text-sm">
              <label className="flex items-center gap-2 pointer-coarse:min-h-11">
                <Switch
                  checked={r.required}
                  disabled={r.sum_of.length > 0}
                  onCheckedChange={(v) => change(i, { required: v })}
                />
                {t("records.required")}
              </label>
              <label className="flex items-center gap-2 pointer-coarse:min-h-11">
                <Switch
                  checked={spec.key_fields.includes(r.key)}
                  onCheckedChange={(v) =>
                    onSpec({
                      ...spec,
                      key_fields: v
                        ? [...spec.key_fields, r.key]
                        : spec.key_fields.filter((k) => k !== r.key),
                    })
                  }
                />
                {t("records.key")}
              </label>
              <span className="ml-auto flex">
                <Button
                  type="button"
                  variant="ghost"
                  size="icon"
                  disabled={i === 0}
                  aria-label={t("records.up", { name: r.label })}
                  onClick={() => move(i, -1)}
                >
                  <ArrowUpIcon />
                </Button>
                <Button
                  type="button"
                  variant="ghost"
                  size="icon"
                  disabled={i === rows.length - 1}
                  aria-label={t("records.down", { name: r.label })}
                  onClick={() => move(i, 1)}
                >
                  <ArrowDownIcon />
                </Button>
                <Button
                  type="button"
                  variant="ghost"
                  size="icon"
                  disabled={rows.length === 1}
                  aria-label={t("records.remove", { name: r.label })}
                  onClick={() => setDoomed(r)}
                >
                  <Trash2Icon />
                </Button>
              </span>
            </div>
          </div>
        ))}
        <div>
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={rows.length >= 20}
            onClick={() =>
              onRows([
                ...rows,
                withUid({
                  key: "",
                  label: "",
                  type: "text",
                  help: "",
                  required: false,
                  sum_of: [],
                }),
              ])
            }
          >
            <PlusIcon /> {t("records.add")}
          </Button>
        </div>
      </fieldset>
      <div className="grid gap-5 sm:grid-cols-2">
        <Field label={<FieldLabel htmlFor="r-sort" text={t("records.sort")} />}>
          <Select
            id="r-sort"
            value={spec.sort_by}
            onChange={(e) => onSpec({ ...spec, sort_by: e.target.value })}
          >
            <option value="">{t("records.sort.none")}</option>
            {rows
              .filter((r) => r.key)
              .map((r) => (
                <option key={r.key} value={r.key}>
                  {r.label}
                </option>
              ))}
          </Select>
        </Field>
        <Field label={<FieldLabel htmlFor="r-dir" text={t("records.dir")} />}>
          <Select
            id="r-dir"
            value={spec.sort_dir}
            onChange={(e) => onSpec({ ...spec, sort_dir: e.target.value as "asc" | "desc" })}
          >
            <option value="asc">{t("records.asc")}</option>
            <option value="desc">{t("records.desc")}</option>
          </Select>
        </Field>
      </div>
      <label className="flex items-center gap-3 text-sm pointer-coarse:min-h-11">
        <Switch checked={spec.group} onCheckedChange={(v) => onSpec({ ...spec, group: v })} />
        {t("records.group")}
      </label>
    </div>
  );
}

function Editor({ initial, row }: { initial: Profile; row?: ProfileRow }) {
  const { t, lang } = useI18n();
  const navigate = useNavigate();
  const qc = useQueryClient();
  const connectors = useQuery({
    queryKey: ["connectors"],
    queryFn: () => api<Connector[]>("/connectors"),
  });
  const providers = useProviders();
  const [p, setP] = useState(initial);
  const [spec, setSpec] = useState<RecordSpec | null>(initial.records);
  const [rows, setRows] = useState<Row[]>((initial.records?.fields ?? []).map(withUid));
  const [preferred, setPreferred] = useState(initial.preferred_domains.join("\n"));
  const [excluded, setExcluded] = useState(initial.excluded_domains.join("\n"));
  const [languages, setLanguages] = useState(initial.languages.join(", "));
  const [numbers, setNumbers] = useState({
    iterations: String(initial.iterations),
    queries: String(initial.queries),
    pages: String(initial.pages),
  });
  const [age, setAge] = useState(initial.max_age_days == null ? "365" : `${initial.max_age_days}`);
  const [anyAge, setAnyAge] = useState(initial.max_age_days == null);
  const [cap, setCap] = useState(
    initial.max_cost_eur == null ? "0.5" : shown(lang, initial.max_cost_eur),
  );
  const [noCap, setNoCap] = useState(initial.max_cost_eur == null);
  const [cache, setCache] = useState(initial.cache_days == null ? "7" : String(initial.cache_days));
  const [anyCache, setAnyCache] = useState(initial.cache_days == null);
  const [doomed, setDoomed] = useState(false);
  const set = (c: Partial<Profile>) => setP((old) => ({ ...old, ...c }));

  const done = () => {
    qc.invalidateQueries({ queryKey: ["profiles"] });
    navigate({ to: "/profiles" });
  };
  const save = useMutation({
    mutationFn: () => {
      const taken = rows.map((r) => r.key).filter(Boolean);
      const fields = rows.map(({ uid: _, ...f }) => {
        if (f.key) return f;
        const key = toKey(f.label, taken);
        taken.push(key);
        return { ...f, key };
      });
      const profile: Profile = {
        ...p,
        preferred_domains: domains(preferred),
        excluded_domains: domains(excluded),
        languages: domains(languages),
        iterations: Number(numbers.iterations),
        queries: Number(numbers.queries),
        pages: Number(numbers.pages),
        max_age_days: anyAge ? null : Math.round(decimal(age) ?? 0),
        cache_days: anyCache ? null : Math.round(decimal(cache) ?? 0),
        max_cost_eur: noCap ? null : decimal(cap),
        records: spec ? { ...spec, fields } : null,
      };
      return row
        ? api(`/profiles/${row.id}`, { method: "PUT", body: { enabled: row.enabled, profile } })
        : api("/profiles", { method: "POST", body: { profile } });
    },
    onSuccess: done,
  });
  const remove = useMutation({
    mutationFn: () => api(`/profiles/${row?.id}`, { method: "DELETE" }),
    onSuccess: done,
  });

  const area = (key: "description" | "method" | "query_guide" | "trust_guide" | "report_guide") => (
    <Field
      label={
        <FieldLabel
          htmlFor={key}
          text={t(`profile.${key}`)}
          help={<Help title={`profile.${key}`} lines={[`profile.${key}.help`]} />}
        />
      }
    >
      <Textarea
        id={key}
        required={key === "description" || key === "method"}
        maxLength={6000}
        value={p[key]}
        onChange={(e) => set({ [key]: e.target.value })}
      />
    </Field>
  );
  const count = (key: keyof typeof numbers, max: number) => (
    <Field
      label={
        <FieldLabel
          htmlFor={key}
          text={t(`profile.${key}`)}
          help={<Help title={`profile.${key}`} lines={[`profile.${key}.help` as Key]} />}
        />
      }
    >
      <Input
        id={key}
        type="number"
        min={1}
        max={max}
        required
        value={numbers[key]}
        onChange={(e) => setNumbers({ ...numbers, [key]: e.target.value })}
      />
    </Field>
  );

  return (
    <form
      className="flex flex-col gap-6"
      onSubmit={(e: FormEvent) => {
        e.preventDefault();
        save.mutate();
      }}
    >
      <Card title={t("profile.identity")}>
        <Field label={<FieldLabel htmlFor="name" text={t("profile.name")} />}>
          <Input
            id="name"
            required
            maxLength={80}
            value={p.name}
            onChange={(e) => set({ name: e.target.value })}
          />
        </Field>
        {area("description")}
      </Card>
      <Card title={t("profile.thinking")} text={t("profile.thinking.text")}>
        {area("method")}
        {area("query_guide")}
        {area("trust_guide")}
        {area("report_guide")}
      </Card>
      <Card title={t("profile.strategy")} text={t("profile.strategy.text")}>
        {(["look_first", "lateral", "links", "citations", "verify"] as const).map((key) => (
          <label key={key} className="flex items-start gap-3 text-sm pointer-coarse:min-h-11">
            <Switch checked={p[key]} onCheckedChange={(v) => set({ [key]: v })} />
            <span className="flex min-w-0 flex-col">
              <span className="font-medium">{t(`profile.${key}`)}</span>
              <span className="text-muted-foreground">{t(`profile.${key}.text`)}</span>
            </span>
          </label>
        ))}
      </Card>
      <Card title={t("profile.tools")}>
        <Chips
          legend={t("profile.engines")}
          values={p.engines}
          onChange={(engines) => set({ engines })}
          options={(connectors.data ?? []).flatMap((c) =>
            c.engines.map((e) => ({
              value: e,
              label: codeText(t, "engine", e),
              off: !c.ready,
              offLabel: t(c.enabled ? "engines.to_set" : "engines.off"),
            })),
          )}
        />
        {p.engines.length === 0 && <Notice tone="warning">{t("profile.engines.none")}</Notice>}
        <div className="grid gap-5 sm:grid-cols-2">
          <Field
            label={
              <FieldLabel
                htmlFor="preferred"
                text={t("profile.preferred")}
                help={<Help title="profile.preferred" lines={["profile.preferred.help"]} />}
              />
            }
          >
            <Textarea
              id="preferred"
              placeholder={"exemple.fr\nexample.com"}
              value={preferred}
              onChange={(e) => setPreferred(e.target.value)}
            />
          </Field>
          <Field
            label={
              <FieldLabel
                htmlFor="excluded"
                text={t("profile.excluded")}
                help={<Help title="profile.excluded" lines={["profile.excluded.help"]} />}
              />
            }
          >
            <Textarea
              id="excluded"
              value={excluded}
              onChange={(e) => setExcluded(e.target.value)}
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
              required
              pattern="\s*[a-zA-Z]{2}([\s,;]+[a-zA-Z]{2})*\s*"
              value={languages}
              onChange={(e) => setLanguages(e.target.value)}
            />
          </Field>
          <Field
            label={
              <FieldLabel
                htmlFor="country"
                text={t("profile.country")}
                help={<Help title="profile.country" lines={["profile.country.help"]} />}
              />
            }
          >
            <Input
              id="country"
              required
              pattern="[a-zA-Z]{2}"
              maxLength={2}
              value={p.country}
              onChange={(e) => set({ country: e.target.value.toLowerCase() })}
            />
          </Field>
        </div>
      </Card>
      <Card title={t("profile.volume")} text={t("profile.volume.text")}>
        <div className="grid grid-cols-1 gap-5 sm:grid-cols-3">
          {count("iterations", 6)}
          {count("queries", 40)}
          {count("pages", 100)}
        </div>
        <div className="grid gap-5 sm:grid-cols-2">
          <CapField
            id="age"
            label={t("profile.age")}
            help={<Help title="profile.age" lines={["profile.age.help"]} />}
            unit={t("common.days")}
            text={age}
            onText={setAge}
            unlimited={anyAge}
            onUnlimited={setAnyAge}
            offLabel={t("profile.age.any")}
          />
          <CapField
            id="cache"
            label={t("profile.cache")}
            help={
              <Help title="profile.cache" lines={["profile.cache.help1", "profile.cache.help2"]} />
            }
            unit={t("common.days")}
            text={cache}
            onText={setCache}
            unlimited={anyCache}
            onUnlimited={setAnyCache}
            offLabel={t("profile.cap.general.setting")}
          />
          <CapField
            id="cap"
            label={t("profile.cap")}
            help={<Help title="profile.cap" lines={["profile.cap.help"]} />}
            unit="€"
            text={cap}
            onText={setCap}
            unlimited={noCap}
            onUnlimited={setNoCap}
            offLabel={t("profile.cap.general")}
          />
        </div>
      </Card>
      <Card title={t("profile.models")} text={t("profile.models.text")}>
        <TypeList
          exception
          values={Object.fromEntries(
            Object.entries(p.models).map(([k, model]) => [k, { model, backup: null }]),
          )}
          providers={providers.data ?? []}
          onSave={async (type, { model }) => {
            const { [type]: _, ...others } = p.models;
            set({ models: model ? { ...others, [type]: model } : others });
          }}
        />
      </Card>
      <Card
        title={t("records.title")}
        text={t("records.text")}
        actions={
          <label className="flex items-center gap-2 text-sm pointer-coarse:min-h-11">
            <Switch
              checked={spec !== null}
              onCheckedChange={(v) => {
                if (!v) setSpec(null);
                else {
                  setSpec(
                    initial.records ?? {
                      name: "",
                      instructions: "",
                      fields: [],
                      key_fields: [],
                      sort_by: "",
                      sort_dir: "asc",
                      group: false,
                    },
                  );
                  if (!rows.length)
                    setRows([
                      withUid({
                        key: "",
                        label: "",
                        type: "text",
                        help: "",
                        required: true,
                        sum_of: [],
                      }),
                    ]);
                }
              }}
            />
            {t("records.on")}
          </label>
        }
      >
        {spec && <RecordsEditor spec={spec} rows={rows} onSpec={setSpec} onRows={setRows} />}
      </Card>
      <ErrorText error={save.error ?? remove.error} />
      <div className="sticky bottom-0 -mx-4 flex flex-wrap gap-2 border-t bg-background px-4 py-3 sm:mx-0 sm:px-0">
        <Button type="submit" disabled={save.isPending || p.engines.length === 0}>
          {t("common.save")}
        </Button>
        <Button variant="outline" asChild>
          <Link to="/profiles">{t("common.cancel")}</Link>
        </Button>
        {row && (!row.builtin || row.modified) && (
          <Button
            type="button"
            variant="ghost"
            className="ml-auto text-destructive"
            onClick={() => setDoomed(true)}
          >
            {t(row.builtin ? "profile.reset" : "common.delete")}
          </Button>
        )}
      </div>
      <Confirm
        open={doomed}
        title={t(row?.builtin ? "profile.resetTitle" : "profile.deleteTitle")}
        text={t(row?.builtin ? "profile.resetText" : "profile.deleteText")}
        action={t(row?.builtin ? "profile.reset" : "common.delete")}
        onClose={() => setDoomed(false)}
        onConfirm={() => {
          setDoomed(false);
          remove.mutate();
        }}
      />
    </form>
  );
}

function useProfile(id: string | undefined) {
  return useQuery({
    queryKey: ["profiles", id],
    queryFn: () => api<ProfileRow>(`/profiles/${id}`),
    enabled: !!id,
    // The form keeps what is typed: always start from the saved state.
    gcTime: 0,
  });
}

export function ProfileEditPage() {
  const { t } = useI18n();
  const { profileId } = useParams({ from: "/profiles/$profileId" });
  const profile = useProfile(profileId);
  const row = profile.data;
  return (
    <>
      <PageHeader
        back="/profiles"
        title={row?.profile.name ?? t("nav.profiles")}
        text={
          row?.builtin ? t(row.modified ? "profile.isModified" : "profile.isBuiltin") : undefined
        }
        actions={
          row && (
            <Button variant="outline" asChild>
              <Link to="/profiles/new" search={{ from: row.id }}>
                {t("profile.copy")}
              </Link>
            </Button>
          )
        }
      />
      <ErrorText error={profile.error} />
      {row ? (
        <Editor key={row.id} initial={row.profile} row={row} />
      ) : (
        profile.isPending && <Loading />
      )}
    </>
  );
}

export function ProfileNewPage() {
  const { t } = useI18n();
  const { from } = useSearch({ from: "/profiles/new" });
  const source = useProfile(from);
  const base = source.data?.profile;
  return (
    <>
      <PageHeader back="/profiles" title={t("profiles.new")} text={t("profiles.new.text")} />
      <ErrorText error={source.error} />
      {from && !base ? (
        source.isPending && <Loading />
      ) : (
        <Editor
          initial={base ? { ...base, name: t("profile.copyOf", { name: base.name }) } : EMPTY}
        />
      )}
    </>
  );
}
