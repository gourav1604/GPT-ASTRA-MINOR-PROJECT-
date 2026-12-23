import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { Layout } from "./components/Layout";
import { LoadingState, OfflineState } from "./components/StateViews";
import { AuthProvider, useAuth } from "./context/AuthContext";
import { WorkspaceProvider } from "./context/WorkspaceContext";
import { CameraSetupPage } from "./pages/CameraSetupPage";
import { DashboardPage } from "./pages/DashboardPage";
import { EventLogPage } from "./pages/EventLogPage";
import { LiveMonitorPage } from "./pages/LiveMonitorPage";
import { LoginPage } from "./pages/LoginPage";
import { ReportsPage } from "./pages/ReportsPage";
import { SettingsPage } from "./pages/SettingsPage";

function AppRoutes() {
  const { user, loading, offline, refreshUser } = useAuth();

  if (loading) return <div className="center-screen"><LoadingState label="Opening guard room…" /></div>;
  if (offline && !user) return <div className="center-screen"><OfflineState onRetry={refreshUser} /></div>;
  if (!user) return <LoginPage />;

  return (
    <WorkspaceProvider>
      <Routes>
        <Route element={<Layout />}>
          <Route index element={<DashboardPage />} />
          <Route path="live" element={<LiveMonitorPage />} />
          <Route path="register" element={<EventLogPage />} />
          <Route path="reports" element={<ReportsPage />} />
          <Route path="settings" element={<SettingsPage />} />
          {user.role === "admin" && <Route path="camera" element={<CameraSetupPage />} />}
          <Route path="*" element={<Navigate to="/" replace />} />
        </Route>
      </Routes>
    </WorkspaceProvider>
  );
}

export function App() {
  return (
    <div id="gatescribe-guard-ui">
      <AuthProvider>
        <BrowserRouter>
          <AppRoutes />
        </BrowserRouter>
      </AuthProvider>
    </div>
  );
}

export default App;
