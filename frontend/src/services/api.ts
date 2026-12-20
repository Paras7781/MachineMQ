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

export class ApiError extends Error {
  status: number;
  constructor(message: string, status: number) {
    super(message);
    this.status = status;
  }
}

export async function apiFetch<T>(path: string, options: RequestInit = {}): Promise<T> {
  const headers = new Headers(options.headers || {});
  if (!(options.body instanceof FormData) && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  const wsToken = getWorkspaceAccessToken();
  if (wsToken && !headers.has("X-Workspace-Access")) {
    headers.set("X-Workspace-Access", wsToken);
  }

  const res = await fetch(`${API_BASE}${path}`, {
    ...options,
    cache: options.cache ?? "no-store",
    headers,
    credentials: "same-origin",
  });

  if (!res.ok) {
    let msg = `Request failed (${res.status})`;
    let workspaceLocked = false;
    try {
      const data = await res.json();
      if (data?.workspace_locked) workspaceLocked = true;
      if (typeof data.detail === "string") msg = data.detail;
      else if (Array.isArray(data.detail)) msg = data.detail.map((d: any) => d.msg).join("; ");
    } catch {
      // ignore json parse error
    }
    if (res.status === 401 && workspaceLocked) {
      window.dispatchEvent(new CustomEvent("machinaiq:workspace-locked"));
    }
    throw new ApiError(msg, res.status);
  }

  if (res.status === 204) return undefined as T;
  return res.json() as Promise<T>;
}

export async function apiDownload(path: string, filename: string): Promise<void> {
  const headers = new Headers();
  const wsToken = getWorkspaceAccessToken();
  if (wsToken) headers.set("X-Workspace-Access", wsToken);
  const res = await fetch(`${API_BASE}${path}`, {
    cache: "no-store",
    headers,
    credentials: "same-origin",
  });
  if (!res.ok) {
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
