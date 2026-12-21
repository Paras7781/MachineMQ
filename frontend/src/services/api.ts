const API_ORIGIN = (import.meta.env.VITE_API_BASE_URL || "").replace(/\/$/, "");
const API_BASE = `${API_ORIGIN}/api/v1`;
const WS_ACCESS_KEY = "machinaiq_ws_access";

export function getWorkspaceAccessToken(): string {
  try {
    return window.sessionStorage.getItem(WS_ACCESS_KEY) || "";
  } catch {
    return "";
  }
}

export function setWorkspaceAccessToken(token: string): void {
  try {
    if (token) window.sessionStorage.setItem(WS_ACCESS_KEY, token);
    else window.sessionStorage.removeItem(WS_ACCESS_KEY);
  } catch {
    // ignore storage errors
  }
}

export interface BlockedLicenseInfo {
  detail: string;
  access_state: "EXPIRED" | "SUSPENDED";
  license_type?: string;
  company_name?: string;
  company_code?: string;
  expires_at?: string | null;
  suspension_reason?: string | null;
  retention_days?: number;
  owner_contact?: string;
}

export class ApiError extends Error {
  status: number;
  data?: any;
  constructor(message: string, status: number, data?: any) {
    super(message);
    this.status = status;
    this.data = data;
  }
}

export async function apiFetch<T>(path: string, options: RequestInit = {}): Promise<T> {
  const headers = new Headers(options.headers || {});
  if (!(options.body instanceof FormData) && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }

  const res = await fetch(`${API_BASE}${path}`, {
    ...options,
    cache: options.cache ?? "no-store",
    headers,
    credentials: "include",
  });

  if (!res.ok) {
    let msg = `Request failed (${res.status})`;
    let data: any = null;
    try {
      data = await res.json();
      if (data?.detail && typeof data.detail === "object") {
        msg = data.detail.detail || msg;
        data = data.detail;
      } else if (typeof data?.detail === "string") {
        msg = data.detail;
      } else if (Array.isArray(data?.detail)) {
        msg = data.detail.map((d: any) => d.msg).join("; ");
      }
    } catch {
      // ignore json parse error
    }
    const isAuthEndpoint = path === "/auth/login" || path === "/auth/me";
    if (res.status === 401 && !isAuthEndpoint) {
      window.dispatchEvent(new CustomEvent("machinaiq:auth-required"));
    }
    if (
      res.status === 403 &&
      !isAuthEndpoint &&
      (data?.access_state === "EXPIRED" || data?.access_state === "SUSPENDED")
    ) {
      window.dispatchEvent(new CustomEvent("machinaiq:license-blocked", { detail: data }));
    }
    throw new ApiError(msg, res.status, data);
  }

  if (res.status === 204) return undefined as T;
  return res.json() as Promise<T>;
}

export async function apiDownload(path: string, filename: string): Promise<void> {
  const res = await fetch(`${API_BASE}${path}`, {
    cache: "no-store",
    credentials: "include",
  });
  if (!res.ok) {
    if (res.status === 401) {
      window.dispatchEvent(new CustomEvent("machinaiq:auth-required"));
    }
    if (res.status === 403) {
      try {
        const d = await res.json();
        const payload = d?.detail && typeof d.detail === "object" ? d.detail : d;
        if (payload?.access_state === "EXPIRED" || payload?.access_state === "SUSPENDED") {
          window.dispatchEvent(new CustomEvent("machinaiq:license-blocked", { detail: payload }));
        }
      } catch {
        // ignore
      }
    }
    throw new ApiError(`Download failed (${res.status})`, res.status);
  }
  const blob = await res.blob();
  const url = window.URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  window.URL.revokeObjectURL(url);
}
