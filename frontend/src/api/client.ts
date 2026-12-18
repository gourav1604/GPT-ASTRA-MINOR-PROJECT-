export class ApiError extends Error {
  constructor(public status: number, public detail: string, public isOffline = false) {
    super(detail);
  }
}

// The server sets a same-origin, HttpOnly session cookie on sign-in. The browser
// sends it for the API, image streams and downloads without a token in URLs.
export async function apiResponse(path: string, options: RequestInit = {}): Promise<Response> {
  const headers = new Headers(options.headers);
  if (typeof options.body === "string" && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  let response: Response;
  try {
    response = await fetch(path, {
      cache: "no-store",
      ...options,
      headers,
      credentials: "same-origin",
    });
  } catch (error) {
    if (options.signal?.aborted) throw error;
    throw new ApiError(0, "Could not connect to the gate server. Check the connection and retry.", true);
  }
  if (!response.ok) {
    if (response.status === 401 && !path.startsWith("/api/auth/")) {
      window.dispatchEvent(new Event("astra:expired"));
    }
    const json = await response.json().catch(() => null);
    let message = `Request failed (${response.status}).`;
    if (typeof json?.detail === "string") {
      message = json.detail;
    } else if (Array.isArray(json?.detail)) {
      message = json.detail.map((issue: { loc?: string[]; msg?: string }) => {
        const field = issue.loc?.slice(1).join(" ").replace(/_/g, " ");
        return [field, issue.msg].filter(Boolean).join(" — ");
      }).join(" · ") || message;
    }
    throw new ApiError(response.status, message, response.status === 502 || response.status === 503);
  }
  return response;
}

export async function apiRequest<T>(path: string, options?: RequestInit): Promise<T> {
  const res = await apiResponse(path, options);
  if (res.status === 204) return undefined as T;
  return res.json();
}

export async function fetchAuthorizedFrameBlobUrl(path: string): Promise<string | null> {
  const response = await apiResponse(path);
  return URL.createObjectURL(await response.blob());
}

export async function downloadFile(path: string, fallback: string): Promise<void> {
  const response = await apiResponse(path);
  const disposition = response.headers.get("Content-Disposition") || "";
  const name = disposition.match(/filename="?([^";]+)"?/i)?.[1] || fallback;
  const link = document.createElement("a");
  link.download = name;
  link.href = URL.createObjectURL(await response.blob());
  document.body.appendChild(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}
