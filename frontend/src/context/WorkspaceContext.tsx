import { createContext, useContext, useEffect, useState, useCallback, type ReactNode } from "react";
import { apiRequest } from "../api/client";
import type { DataSource, Settings, Theme } from "../api/types";

interface Workspace {
  source: DataSource;
  setSource: (source: DataSource) => void;
  theme: Theme;
  setTheme: (theme: Theme) => void;
  settings: Settings | null;
  setSettings: (settings: Settings) => void;
  settingsError: string;
  reloadSettings: () => void;
}

const WorkspaceContext = createContext<Workspace | null>(null);

export function WorkspaceProvider({ children }: { children: ReactNode }) {
  const [source, changeSource] = useState<DataSource>(
    () => sessionStorage.getItem("astra-source") === "live" ? "live" : "demo"
  );
  const [theme, changeTheme] = useState<Theme>(() => {
    const stored = localStorage.getItem("astra-theme");
    return stored === "dark" || stored === "light" ? stored : "system";
  });
  const [settings, setSettings] = useState<Settings | null>(null);
  const [settingsError, setSettingsError] = useState("");

  const reloadSettings = useCallback(() => {
    setSettingsError("");
    apiRequest<Settings>("/api/settings").then(setSettings).catch((e) => setSettingsError(e.message));
  }, []);

  useEffect(reloadSettings, [reloadSettings]);

  const setSource = useCallback((next: DataSource) => {
    changeSource(next);
    sessionStorage.setItem("astra-source", next);
  }, []);

  function setTheme(next: Theme) {
    changeTheme(next);
    localStorage.setItem("astra-theme", next);
    document.documentElement.dataset.theme = next;
  }

  return (
    <WorkspaceContext.Provider value={{
      source, setSource, theme, setTheme, settings, setSettings, settingsError, reloadSettings,
    }}>
      {children}
    </WorkspaceContext.Provider>
  );
}

export function useWorkspace() {
  const value = useContext(WorkspaceContext);
  if (!value) throw new Error("WorkspaceProvider is missing");
  return value;
}
