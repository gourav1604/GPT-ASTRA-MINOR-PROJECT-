import React from "react";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { Layout } from "./components/Layout";
import { LoadingState, OfflineState } from "./components/StateViews";
import { AuthProvider, useAuth } from "./context/AuthContext";
import { CameraSetupPage } from "./pages/CameraSetupPage";
import { EventLogPage } from "./pages/EventLogPage";
import { LiveMonitorPage } from "./pages/LiveMonitorPage";
import { LoginPage } from "./pages/LoginPage";

const AppRoutes: React.FC = () => {
  const { user, loading, offline, refreshUser } = useAuth();

  if (loading) {
    return (
      <div className="min-h-screen flex items-center justify-center p-6 bg-slate-50">
        <div className="max-w-md w-full">
          <LoadingState label="Loading Bus Entry/Exit Time Logger..." />
        </div>
      </div>
    );
  }

  if (offline && !user) {
    return (
      <div className="min-h-screen flex items-center justify-center p-6 bg-slate-50">
        <div className="max-w-md w-full">
          <OfflineState onRetry={() => void refreshUser()} />
        </div>
      </div>
    );
  }

  if (!user) {
    return <LoginPage />;
  }

  return (
    <Routes>
      <Route element={<Layout />}>
        <Route index element={<EventLogPage />} />
        <Route path="live" element={<LiveMonitorPage />} />
        <Route path="camera" element={<CameraSetupPage />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Route>
    </Routes>
  );
};

export function App() {
  return (
    <AuthProvider>
      <BrowserRouter>
        <AppRoutes />
      </BrowserRouter>
    </AuthProvider>
  );
}

export default App;
