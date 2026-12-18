import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";
import { ApiError, apiRequest, apiResponse } from "../api/client";
import type { TokenResponse, User } from "../api/types";

interface AuthContextValue {
  user: User | null;
  loading: boolean;
  offline: boolean;
  login: (username: string, password: string) => Promise<void>;
  logout: () => Promise<void>;
  refreshUser: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | undefined>(undefined);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [loading, setLoading] = useState(true);
  const [offline, setOffline] = useState(false);

  const refreshUser = useCallback(async () => {
    try {
      setUser(await apiRequest<User>("/api/auth/me"));
      setOffline(false);
    } catch (err) {
      setUser(null);
      setOffline(!(err instanceof ApiError) || (err.status !== 401 && err.status !== 403));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    // Discard credentials left by older versions.
    localStorage.removeItem("bus_logger_jwt_token");
    void refreshUser();
    const expire = () => setUser(null);
    window.addEventListener("astra:expired", expire);
    return () => window.removeEventListener("astra:expired", expire);
  }, [refreshUser]);

  const login = async (username: string, password: string) => {
    const response = await apiRequest<TokenResponse>("/api/auth/login", {
      method: "POST",
      body: JSON.stringify({ username, password }),
    });
    setUser(response.user);
    setOffline(false);
  };

  const logout = async () => {
    await apiResponse("/api/auth/logout", { method: "POST" });
    setUser(null);
  };

  return (
    <AuthContext.Provider value={{ user, loading, offline, login, logout, refreshUser }}>
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside AuthProvider");
  return ctx;
}
