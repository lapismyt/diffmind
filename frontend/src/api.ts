const API_BASE = import.meta.env.VITE_API_BASE || "/api/v1";

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

let accessToken: string | null = null;
let refreshPromise: Promise<string | null> | null = null;

function browserTimezone(): string | null {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || null;
  } catch {
    return null;
  }
}

export function getToken(): string | null {
  return accessToken;
}

export function setToken(token: string | null): void {
  accessToken = token;
}

async function refreshAccessToken(): Promise<string | null> {
  if (refreshPromise) {
    return refreshPromise;
  }
  refreshPromise = (async () => {
    try {
      const headers = new Headers({ Accept: "application/json" });
      const timezone = browserTimezone();
      if (timezone) {
        headers.set("X-Timezone", timezone);
      }
      const response = await fetch(`${API_BASE}/auth/refresh`, {
        method: "POST",
        credentials: "include",
        headers,
      });
      if (!response.ok) {
        setToken(null);
        return null;
      }
      const data = (await response.json()) as { access_token: string };
      setToken(data.access_token);
      return data.access_token;
    } catch {
      setToken(null);
      return null;
    } finally {
      refreshPromise = null;
    }
  })();
  return refreshPromise;
}

export { refreshAccessToken };

const NO_REFRESH_PATHS = [
  "/auth/login",
  "/auth/register",
  "/auth/refresh",
  "/auth/logout",
  "/auth/passkeys/login",
  "/auth/verify-email",
  "/auth/password/forgot",
  "/auth/password/reset",
];

function extractDetail(detail: unknown): string | null {
  if (typeof detail === "string" && detail.trim()) {
    return detail;
  }
  if (Array.isArray(detail)) {
    const messages = detail
      .map((item) => {
        if (typeof item === "string") {
          return item;
        }
        if (item && typeof item === "object") {
          const entry = item as { msg?: unknown; loc?: unknown };
          const msg = typeof entry.msg === "string" ? entry.msg : "";
          if (!msg) {
            return "";
          }
          if (msg.includes("valid email address")) {
            return "Enter a valid email address";
          }
          const loc = Array.isArray(entry.loc) ? entry.loc : [];
          const field = loc.length ? String(loc[loc.length - 1]) : "";
          return field ? `${field}: ${msg}` : msg;
        }
        return "";
      })
      .filter(Boolean);
    return messages.length ? messages.join("; ") : null;
  }
  return null;
}

async function request<T>(path: string, options: RequestInit): Promise<Response> {
  const headers = new Headers(options.headers);
  if (options.body !== undefined && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  headers.set("Accept", "application/json");
  const timezone = browserTimezone();
  if (timezone) {
    headers.set("X-Timezone", timezone);
  }
  if (accessToken) {
    headers.set("Authorization", `Bearer ${accessToken}`);
  }
  return fetch(`${API_BASE}${path}`, {
    ...options,
    headers,
    credentials: "include",
  });
}

export async function api<T>(path: string, options: RequestInit = {}): Promise<T> {
  let response = await request<T>(path, options);
  if (
    response.status === 401 &&
    !NO_REFRESH_PATHS.some((prefix) => path.startsWith(prefix))
  ) {
    const newToken = await refreshAccessToken();
    if (newToken) {
      response = await request<T>(path, options);
    }
    if (response.status === 401) {
      setToken(null);
      window.dispatchEvent(new Event("diffmind:unauthorized"));
    }
  }
  if (!response.ok) {
    let detail = `Request failed with status ${response.status}`;
    try {
      const data = await response.json();
      detail = extractDetail(data.detail) ?? detail;
    } catch {
      // ignore non-JSON error bodies
    }
    throw new ApiError(response.status, detail);
  }
  if (response.status === 204) {
    return undefined as T;
  }
  return (await response.json()) as T;
}

export function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : "Something went wrong";
}
