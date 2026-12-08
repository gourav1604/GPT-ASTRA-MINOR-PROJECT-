export class ApiError extends Error {
  status: number;
  detail: string;
  isOffline: boolean;

  constructor(status: number, detail: string, isOffline = false) {
    super(detail);
    this.status = status;
    this.detail = detail;
    this.isOffline = isOffline;
  }
}

const TOKEN_KEY = "bus_logger_jwt_token";

export function getStoredToken(): string | null {
  return localStorage.getItem(TOKEN_KEY);
}

export function setStoredToken(token: string | null): void {
  if (token) {
    localStorage.setItem(TOKEN_KEY, token);
  } else {
    localStorage.removeItem(TOKEN_KEY);
  }
}

export async function apiRequest<T>(path: string, options: RequestInit = {}): Promise<T> {
  const token = getStoredToken();
  const headers = new Headers(options.headers || {});
  if (!(options.body instanceof FormData) && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  if (token && !headers.has("Authorization")) {
    headers.set("Authorization", `Bearer ${token}`);
  }

  let res: Response;
  try {
    res = await fetch(path, { ...options, cache: options.cache ?? "no-store", headers });
  } catch {
    throw new ApiError(
      0,
      "Unable to reach the backend server. Start FastAPI on port 8000 and retry.",
      true
    );
  }

  if (!res.ok) {
    let detail = `Request failed (${res.status})`;
    try {
      const errBody = await res.json();
      if (typeof errBody?.detail === "string") {
        detail = errBody.detail;
      } else if (Array.isArray(errBody?.detail)) {
        detail = errBody.detail.map((e: { msg?: string }) => e.msg || "").join("; ");
      }
    } catch {
      // ignore non-json error body
    }
    throw new ApiError(res.status, detail, false);
  }

  if (res.status === 204) {
    return undefined as T;
  }
  return (await res.json()) as T;
}

export async function fetchAuthorizedFrameBlobUrl(path: string): Promise<string | null> {
  const token = getStoredToken();
  const headers = new Headers();
  if (token) {
    headers.set("Authorization", `Bearer ${token}`);
  }
  const res = await fetch(path, { headers, cache: "no-store" });
  if (!res.ok) {
    return null;
  }
  const blob = await res.blob();
  return URL.createObjectURL(blob);
}
