import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, Outlet, useRouterState } from "@tanstack/react-router";
import {
  BellRingIcon,
  CoinsIcon,
  HistoryIcon,
  KeyRoundIcon,
  LayersIcon,
  LogOutIcon,
  MenuIcon,
  PlugIcon,
  SearchIcon,
  SettingsIcon,
} from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { api, type Info } from "@/api";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { useI18n } from "@/i18n";
import { cn } from "@/lib/utils";

// Extract of the changelog: the section of this version, or everything.
function changelogPart(text: string, version: string, all: boolean): string {
  const body = text.slice(Math.max(0, text.indexOf("## [")));
  if (all) return body;
  const start = body.indexOf(`## [${version}]`);
  if (start < 0) return body;
  const end = body.indexOf("\n## [", start + 4);
  return body.slice(start, end < 0 ? undefined : end);
}

function News({ open, onClose }: { open: boolean; onClose: () => void }) {
  const { t } = useI18n();
  const [all, setAll] = useState(false);
  const log = useQuery({
    queryKey: ["changelog"],
    queryFn: () => api<{ text: string }>("/changelog"),
    enabled: open,
  });
  const text = useMemo(
    () => changelogPart(log.data?.text ?? "", __APP_VERSION__, all),
    [log.data, all],
  );
  return (
    <Dialog open={open} onOpenChange={(o) => !o && onClose()}>
      <DialogContent closeLabel={t("common.close")} className="max-w-2xl">
        <DialogHeader>
          <DialogTitle>{t("news.title")}</DialogTitle>
        </DialogHeader>
        <pre className="max-h-[60vh] overflow-y-auto whitespace-pre-wrap font-sans text-sm">
          {text}
        </pre>
        <div>
          <Button variant="outline" size="sm" onClick={() => setAll((a) => !a)}>
            {all ? t("news.current") : t("news.all")}
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}

const POLL_MS = 5 * 60_000;

export function useInfo() {
  return useQuery({
    queryKey: ["info"],
    queryFn: () => api<Info>("/info"),
    refetchInterval: (q) => {
      const d = q.state.data;
      return d && d.running + d.queued > 0 ? 5000 : POLL_MS;
    },
  }).data;
}

function Footer({ info }: { info: Info | undefined }) {
  const { t } = useI18n();
  const [news, setNews] = useState(false);
  const newer = info && (info.version !== __APP_VERSION__ || info.commit !== __APP_COMMIT__);
  return (
    <footer className="mt-auto flex flex-wrap items-center gap-x-2 gap-y-1 pt-6 text-[13px] text-muted-foreground">
      <button
        type="button"
        className="focus-ring rounded-sm hover:text-foreground hover:underline pointer-coarse:min-h-11"
        onClick={() => setNews(true)}
      >
        Scout {__APP_VERSION__} · {__APP_COMMIT__}
      </button>
      {info && (
        <span>
          ·{" "}
          {info.running + info.queued === 0
            ? t("footer.idle")
            : t("footer.busy", { running: info.running, queued: info.queued })}
        </span>
      )}
      {newer && (
        <button
          type="button"
          onClick={() => window.location.reload()}
          className="focus-ring rounded-full bg-primary px-3 py-1 text-primary-foreground pointer-coarse:min-h-11"
        >
          {t("footer.newVersion")}
        </button>
      )}
      <News open={news} onClose={() => setNews(false)} />
    </footer>
  );
}

const NAV = [
  { to: "/", key: "nav.new", icon: SearchIcon },
  { to: "/researches", key: "nav.researches", icon: HistoryIcon },
  { to: "/watches", key: "nav.watches", icon: BellRingIcon },
  { to: "/profiles", key: "nav.profiles", icon: LayersIcon },
  { to: "/engines", key: "nav.engines", icon: PlugIcon },
  { to: "/spending", key: "nav.spending", icon: CoinsIcon },
  { to: "/access", key: "nav.access", icon: KeyRoundIcon },
  { to: "/administration", key: "nav.admin", icon: SettingsIcon },
] as const;

function Nav({ onGo }: { onGo?: () => void }) {
  const { t } = useI18n();
  const qc = useQueryClient();
  const path = useRouterState({ select: (s) => s.location.pathname });
  const logout = useMutation({
    mutationFn: () => api("/logout", { method: "POST" }),
    onSettled: () => {
      qc.removeQueries({ predicate: (q) => q.queryKey[0] !== "public" });
      qc.invalidateQueries({ queryKey: ["public"] });
    },
  });
  const item =
    "focus-ring flex h-9 items-center gap-3 rounded-md px-3 text-sm pointer-coarse:h-11 pointer-coarse:text-base [&_svg]:size-4";
  return (
    <nav aria-label={t("nav.label")} className="flex flex-1 flex-col gap-1">
      {NAV.map(({ to, key, icon: Icon }) => {
        const active =
          to === "/"
            ? path === "/"
            : path.startsWith(to) || (to === "/researches" && path === "/project");
        return (
          <Link
            key={to}
            to={to}
            onClick={onGo}
            aria-current={active ? "page" : undefined}
            className={cn(
              item,
              active
                ? "bg-accent font-medium text-foreground"
                : "text-muted-foreground hover:bg-accent hover:text-foreground",
            )}
          >
            <Icon aria-hidden="true" />
            {t(key)}
          </Link>
        );
      })}
      <button
        type="button"
        onClick={() => logout.mutate()}
        className={cn(item, "mt-auto text-muted-foreground hover:bg-accent hover:text-foreground")}
      >
        <LogOutIcon aria-hidden="true" />
        {t("nav.logout")}
      </button>
    </nav>
  );
}

function Brand() {
  return (
    <Link to="/" className="focus-ring flex items-center gap-2.5 rounded-md font-semibold">
      <img src="/icon.svg" alt="" className="size-7" />
      Scout
    </Link>
  );
}

export function Layout() {
  const { t } = useI18n();
  const qc = useQueryClient();
  const info = useInfo();
  const [menu, setMenu] = useState(false);
  useEffect(() => {
    // Look again when the tab comes back (local only, no external call).
    const onVisible = () =>
      document.visibilityState === "visible" && qc.invalidateQueries({ queryKey: ["info"] });
    document.addEventListener("visibilitychange", onVisible);
    return () => document.removeEventListener("visibilitychange", onVisible);
  }, [qc]);
  return (
    <div className="flex min-h-screen flex-col lg:flex-row">
      <aside className="sticky top-0 hidden h-screen w-60 shrink-0 flex-col gap-6 border-r bg-sidebar p-4 lg:flex">
        <div className="px-2 pt-1">
          <Brand />
        </div>
        <Nav />
      </aside>
      <div className="sticky top-0 z-40 flex items-center justify-between border-b bg-background px-4 py-2 lg:hidden">
        <Brand />
        <Button
          variant="ghost"
          size="icon"
          aria-label={t("nav.menu")}
          onClick={() => setMenu(true)}
        >
          <MenuIcon />
        </Button>
        <Dialog open={menu} onOpenChange={setMenu}>
          <DialogContent closeLabel={t("common.close")} aria-describedby={undefined}>
            <DialogHeader>
              <DialogTitle>Scout</DialogTitle>
            </DialogHeader>
            <Nav onGo={() => setMenu(false)} />
          </DialogContent>
        </Dialog>
      </div>
      <div className="flex min-w-0 flex-1 flex-col px-4 py-6 sm:px-8 sm:py-8">
        <div className="mx-auto flex w-full max-w-5xl flex-1 flex-col gap-6">
          <main className="flex min-w-0 flex-col gap-6">
            <Outlet />
          </main>
          <Footer info={info} />
        </div>
      </div>
    </div>
  );
}
