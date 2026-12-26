import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { PlusIcon } from "lucide-react";
import { api, type ProfileRow } from "@/api";
import { ErrorText } from "@/components/error-text";
import { Badge, Loading, PageHeader } from "@/components/layout-parts";
import { codeText } from "@/components/status";
import { Button } from "@/components/ui/button";
import { Switch } from "@/components/ui/switch";
import { num } from "@/format";
import { useI18n } from "@/i18n";
import { cn } from "@/lib/utils";

function ProfileCard({ p }: { p: ProfileRow }) {
  const { t, lang } = useI18n();
  const qc = useQueryClient();
  const toggle = useMutation({
    mutationFn: (enabled: boolean) =>
      api(`/profiles/${p.id}/enabled`, { method: "PUT", body: { enabled } }),
    onSettled: () => qc.invalidateQueries({ queryKey: ["profiles"] }),
  });
  const missing = p.profile.engines.length - p.ready_engines.length;
  return (
    <li className="flex flex-col gap-3 rounded-xl border bg-card p-4 shadow-xs sm:p-5">
      <div className="flex items-start justify-between gap-3">
        <h2 className="font-semibold">
          <Link
            to="/profiles/$profileId"
            params={{ profileId: p.id }}
            className="focus-ring rounded-sm hover:underline"
          >
            {p.profile.name}
          </Link>
        </h2>
        <Switch
          checked={p.enabled}
          disabled={toggle.isPending}
          onCheckedChange={(v) => toggle.mutate(v)}
          aria-label={t("profile.enable", { name: p.profile.name })}
        />
      </div>
      <p className={cn("text-sm text-muted-foreground", !p.enabled && "opacity-60")}>
        {p.profile.description}
      </p>
      <p className="text-[13px] text-muted-foreground">
        {p.ready_engines.map((e) => codeText(t, "engine", e)).join(", ") || t("profile.noEngine")}
        {missing > 0 && (
          <span className={cn(p.ready_engines.length === 0 && "text-warning")}>
            {" "}
            · {t("profile.missing", { n: missing })}
          </span>
        )}
      </p>
      <ErrorText error={toggle.error} />
      <div className="mt-auto flex flex-wrap items-center gap-2">
        <Button variant="outline" size="sm" asChild>
          <Link to="/profiles/$profileId" params={{ profileId: p.id }}>
            {t("profile.edit")}
          </Link>
        </Button>
        {p.enabled && (
          <Button variant="ghost" size="sm" asChild>
            <Link to="/" search={{ profile: p.id }}>
              {t("profile.use")}
            </Link>
          </Button>
        )}
        <span className="ml-auto flex items-center gap-2 text-[13px] text-muted-foreground">
          {p.modified && <Badge>{t("profile.modified")}</Badge>}
          {!p.builtin && <Badge tone="info">{t("profile.mine")}</Badge>}
          {t("profile.count", { n: num(lang, p.researches) })}
        </span>
      </div>
    </li>
  );
}

export function ProfilesPage() {
  const { t } = useI18n();
  const profiles = useQuery({
    queryKey: ["profiles"],
    queryFn: () => api<ProfileRow[]>("/profiles"),
  });
  return (
    <>
      <PageHeader
        title={t("nav.profiles")}
        text={t("profiles.text")}
        actions={
          <Button asChild>
            <Link to="/profiles/new">
              <PlusIcon /> {t("profiles.new")}
            </Link>
          </Button>
        }
      />
      <ErrorText error={profiles.error} />
      {profiles.data ? (
        <ul className="grid gap-4 md:grid-cols-2">
          {profiles.data.map((p) => (
            <ProfileCard key={p.id} p={p} />
          ))}
        </ul>
      ) : (
        profiles.isPending && <Loading />
      )}
    </>
  );
}
