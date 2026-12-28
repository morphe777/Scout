import { QueryClient, QueryClientProvider, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  createRootRoute,
  createRoute,
  createRouter,
  Navigate,
  RouterProvider,
} from "@tanstack/react-router";
import { StrictMode, useEffect } from "react";
import { createRoot } from "react-dom/client";
import { ApiError, api, type Public, setUnauthorizedHandler } from "./api";
import { TooltipProvider } from "./components/ui/tooltip";
import { I18nProvider } from "./i18n";
import "./index.css";
import { AccessPage } from "./pages/access";
import { AdministrationPage } from "./pages/administration";
import { LoginPage, SetupPage } from "./pages/auth";
import { EnginesPage } from "./pages/engines";
import { HomePage } from "./pages/home";
import { Layout } from "./pages/layout";
import { ProfileEditPage, ProfileNewPage } from "./pages/profile-edit";
import { ProfilesPage } from "./pages/profiles";
import { ProjectPage } from "./pages/project";
import { ResearchPage } from "./pages/research";
import { ResearchesPage } from "./pages/researches";
import { SpendingPage } from "./pages/spending";
import { WatchesPage } from "./pages/watches";

const text = (v: unknown) => (typeof v === "string" && v ? v : undefined);
const root = createRootRoute({ component: Layout });

const home = createRoute({
  getParentRoute: () => root,
  path: "/",
  // A profile, a question or a research to start again may come in the address.
  validateSearch: (
    s: Record<string, unknown>,
  ): { profile?: string; from?: string; q?: string } => ({
    q: text(s.q),
    profile: text(s.profile),
    from: text(s.from),
  }),
  component: HomePage,
});
const researches = createRoute({
  getParentRoute: () => root,
  path: "/researches",
  // Filters live in the address: « back » finds them again.
  validateSearch: (
    s: Record<string, unknown>,
  ): { q?: string; status?: string; profile?: string; caller?: string; project?: string } => ({
    q: text(s.q),
    status: text(s.status),
    profile: text(s.profile),
    caller: text(s.caller),
    project: text(s.project),
  }),
  component: ResearchesPage,
});
const profileNew = createRoute({
  getParentRoute: () => root,
  path: "/profiles/new",
  validateSearch: (s: Record<string, unknown>): { from?: string } => ({ from: text(s.from) }),
  component: ProfileNewPage,
});
const research = createRoute({
  getParentRoute: () => root,
  path: "/researches/$researchId",
  component: ResearchPage,
});
const project = createRoute({
  getParentRoute: () => root,
  path: "/project",
  // A label may hold any character: in the parameters, not in the path.
  validateSearch: (s: Record<string, unknown>): { name: string } => ({
    name: String(s.name ?? ""),
  }),
  component: ProjectPage,
});
const profiles = createRoute({
  getParentRoute: () => root,
  path: "/profiles",
  component: ProfilesPage,
});
const profileEdit = createRoute({
  getParentRoute: () => root,
  path: "/profiles/$profileId",
  component: ProfileEditPage,
});
const engines = createRoute({
  getParentRoute: () => root,
  path: "/engines",
  component: EnginesPage,
});
const spending = createRoute({
  getParentRoute: () => root,
  path: "/spending",
  component: SpendingPage,
});
const watches = createRoute({
  getParentRoute: () => root,
  path: "/watches",
  component: WatchesPage,
});
const access = createRoute({ getParentRoute: () => root, path: "/access", component: AccessPage });
const administration = createRoute({
  getParentRoute: () => root,
  path: "/administration",
  component: AdministrationPage,
});
const router = createRouter({
  routeTree: root.addChildren([
    home,
    researches,
    research,
    project,
    watches,
    profiles,
    profileNew,
    profileEdit,
    engines,
    spending,
    access,
    administration,
  ]),
  defaultNotFoundComponent: () => <Navigate to="/" />,
  scrollRestoration: true,
});

declare module "@tanstack/react-router" {
  interface Register {
    router: typeof router;
  }
}

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      retry: (n, e) => !(e instanceof ApiError && e.status > 0 && e.status < 500) && n < 2,
      refetchOnWindowFocus: false,
    },
  },
});

function App() {
  const qc = useQueryClient();
  const pub = useQuery({ queryKey: ["public"], queryFn: () => api<Public>("/public") });
  useEffect(
    () => setUnauthorizedHandler(() => qc.invalidateQueries({ queryKey: ["public"] })),
    [qc],
  );
  useEffect(() => {
    if (pub.data) document.documentElement.lang = pub.data.language;
  }, [pub.data]);
  if (!pub.data) return null;
  const page = pub.data.setup_required ? (
    <SetupPage />
  ) : pub.data.authenticated ? (
    <RouterProvider router={router} />
  ) : (
    <LoginPage />
  );
  return (
    <I18nProvider lang={pub.data.language}>
      <TooltipProvider>{page}</TooltipProvider>
    </I18nProvider>
  );
}

const el = document.getElementById("root");
if (el)
  createRoot(el).render(
    <StrictMode>
      <QueryClientProvider client={queryClient}>
        <App />
      </QueryClientProvider>
    </StrictMode>,
  );
