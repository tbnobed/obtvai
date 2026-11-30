import { Switch, Route, Redirect, Router as WouterRouter, useLocation } from "wouter";
import { QueryClient, QueryClientProvider, QueryCache, MutationCache } from "@tanstack/react-query";
import { getGetCurrentUserQueryKey } from "@workspace/api-client-react";
import { Toaster } from "@/components/ui/toaster";
import { TooltipProvider } from "@/components/ui/tooltip";
import { Layout } from "@/components/layout";
import { ThemeProvider } from "@/components/theme-provider";
import { AuthProvider, useAuth, useIsAdmin } from "@/lib/auth";
import NotFound from "@/pages/not-found";

import Dashboard from "@/pages/dashboard";
import Library from "@/pages/library";
import Desk from "@/pages/desk";
import { DeskFavorites, DeskProjects, DeskCollections } from "@/pages/desk-lists";
import AssetDetail from "@/pages/asset-detail";
import Jobs from "@/pages/jobs";
import AIQA from "@/pages/ai-qa";
import People from "@/pages/people";
import PersonDetail from "@/pages/person-detail";
import Insights from "@/pages/insights";
import Projects from "@/pages/projects";
import ProjectDetail from "@/pages/project-detail";
import Campaigns from "@/pages/campaigns";
import { CAMPAIGNS_ENABLED } from "@/lib/features";
import CampaignDetail from "@/pages/campaign-detail";
// import Graphics from "@/pages/graphics"; // hidden (GPU contention)
import Ratings from "@/pages/ratings";
import Socials from "@/pages/socials";
import TrendsPage from "@/pages/trends";
import SearchPage from "@/pages/search";
import Login from "@/pages/login";
import UsersPage from "@/pages/users";
import AuditLogPage from "@/pages/audit-log";
import CuratorPage from "@/pages/curator";
import TrainingPage from "@/pages/training";
import AcceptInvitePage from "@/pages/accept-invite";
import ResetPasswordPage from "@/pages/reset-password";
import ForgotPasswordPage from "@/pages/forgot-password";
import PrivacyPage from "@/pages/privacy";
import AccountPage from "@/pages/account";
import SmsTermsPage from "@/pages/sms-terms";
import SettingsPage from "@/pages/settings";

// Public account pages render outside the auth gate, so they work signed-in or out.
const PUBLIC_ROUTES: Record<string, React.ComponentType> = {
  "/accept-invite": AcceptInvitePage,
  "/reset-password": ResetPasswordPage,
  "/forgot-password": ForgotPasswordPage,
  "/privacy": PrivacyPage,
  "/sms-terms": SmsTermsPage,
};

function is401(error: unknown): boolean {
  return (error as { status?: number })?.status === 401;
}

// Any 401 anywhere flips the app to the login screen by clearing the
// current-user cache entry (the auth gate below renders from it).
const queryClient = new QueryClient({
  queryCache: new QueryCache({
    onError: (error, query) => {
      if (is401(error) && query.queryKey[0] !== getGetCurrentUserQueryKey()[0]) {
        queryClient.setQueryData(getGetCurrentUserQueryKey(), null);
      }
    },
  }),
  mutationCache: new MutationCache({
    onError: (error) => {
      if (is401(error)) {
        queryClient.setQueryData(getGetCurrentUserQueryKey(), null);
      }
    },
  }),
});

function AdminRoute({ component: Component }: { component: React.ComponentType }) {
  const isAdmin = useIsAdmin();
  if (!isAdmin) return <Redirect to="/" />;
  return <Component />;
}

function Router() {
  return (
    <Layout>
      <Switch>
        <Route path="/" component={Dashboard} />
        <Route path="/campaigns">{CAMPAIGNS_ENABLED ? <Campaigns /> : <Redirect to="/" />}</Route>
        <Route path="/campaigns/:id">{CAMPAIGNS_ENABLED ? <CampaignDetail /> : <Redirect to="/" />}</Route>
        <Route path="/studio" component={Projects} />
        <Route path="/studio/:id" component={ProjectDetail} />
        {/* Old /projects URLs keep working */}
        <Route path="/projects/:id">{(p) => <Redirect to={`/studio/${p.id}`} />}</Route>
        <Route path="/projects"><Redirect to="/studio" /></Route>
        <Route path="/desk" component={Desk} />
        <Route path="/desk/favorites" component={DeskFavorites} />
        <Route path="/desk/projects" component={DeskProjects} />
        <Route path="/desk/collections" component={DeskCollections} />
        <Route path="/library" component={Library} />
        <Route path="/library/:id" component={AssetDetail} />
        <Route path="/people" component={People} />
        <Route path="/people/:id" component={PersonDetail} />
        {/* Graphics intentionally hidden (GPU contention) — see layout.tsx */}
        <Route path="/insights" component={Insights} />
        <Route path="/ratings" component={Ratings} />
        <Route path="/socials" component={Socials} />
        <Route path="/trends" component={TrendsPage} />
        <Route path="/jobs" component={Jobs} />
        <Route path="/account" component={AccountPage} />
        <Route path="/ai" component={AIQA} />
        <Route path="/search" component={SearchPage} />
        <Route path="/training"><AdminRoute component={TrainingPage} /></Route>
        <Route path="/curator">
          <AdminRoute component={CuratorPage} />
        </Route>
        <Route path="/users">
          <AdminRoute component={UsersPage} />
        </Route>
        <Route path="/audit">
          <AdminRoute component={AuditLogPage} />
        </Route>
        <Route path="/settings">
          <AdminRoute component={SettingsPage} />
        </Route>
        {/* Old workflow pages now live inside Projects */}
        <Route path="/clips"><Redirect to="/studio" /></Route>
        <Route path="/reels"><Redirect to="/studio" /></Route>
        <Route path="/stories" nest><Redirect to="/studio" /></Route>
        <Route path="/exports"><Redirect to="/studio" /></Route>
        <Route path="/script-match"><Redirect to="/studio" /></Route>
        <Route component={NotFound} />
      </Switch>
    </Layout>
  );
}

function AuthGate() {
  const { user, isLoading } = useAuth();
  const [location] = useLocation();
  const Public = PUBLIC_ROUTES[location.replace(/\/+$/, "")];
  if (Public) return <Public />;

  if (isLoading) {
    return (
      <div className="min-h-screen flex items-center justify-center bg-background">
        <div className="h-8 w-8 rounded-full border-2 border-primary border-t-transparent animate-spin" />
      </div>
    );
  }

  if (!user) return <Login />;

  return <Router />;
}

function App() {
  return (
    <ThemeProvider>
    <QueryClientProvider client={queryClient}>
      <TooltipProvider>
        <AuthProvider>
          <WouterRouter base={import.meta.env.BASE_URL.replace(/\/$/, "")}>
            <AuthGate />
          </WouterRouter>
        </AuthProvider>
        <Toaster />
      </TooltipProvider>
    </QueryClientProvider>
    </ThemeProvider>
  );
}

export default App;
