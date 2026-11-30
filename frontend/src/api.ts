const BASE_URL = import.meta.env.VITE_API_URL ?? "http://localhost:8000";

export class ApiError extends Error {
  status: number;

  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

const TOKEN_KEY = "career_radar_token";

export function getToken(): string | null {
  return localStorage.getItem(TOKEN_KEY);
}

export function setToken(token: string | null): void {
  if (token) {
    localStorage.setItem(TOKEN_KEY, token);
  } else {
    localStorage.removeItem(TOKEN_KEY);
  }
}

interface ApiOptions {
  method?: string;
  body?: unknown;
}

function isFormData(body: unknown): body is FormData {
  return typeof FormData !== "undefined" && body instanceof FormData;
}

async function request<T>(
  path: string,
  options: ApiOptions & { responseType?: "json" | "blob" } = {},
): Promise<T> {
  const headers: Record<string, string> = {};
  const body = options.body;
  if (body !== undefined && !isFormData(body)) {
    headers["Content-Type"] = "application/json";
  }
  const token = getToken();
  if (token) {
    headers.Authorization = `Bearer ${token}`;
  }
  const response = await fetch(`${BASE_URL}${path}`, {
    method: options.method ?? "GET",
    headers,
    body:
      body === undefined
        ? undefined
        : isFormData(body)
          ? body
          : JSON.stringify(body),
  });
  if (!response.ok) {
    let detail = response.statusText;
    try {
      const payload = await response.json();
      if (typeof payload.detail === "string") {
        detail = payload.detail;
      }
    } catch {
      // keep statusText fallback
    }
    if (response.status === 401) {
      setToken(null);
    }
    throw new ApiError(response.status, detail);
  }
  if (response.status === 204) {
    return undefined as T;
  }
  if (options.responseType === "blob") {
    return (await response.blob()) as T;
  }
  return (await response.json()) as T;
}

export function api<T>(path: string, options: ApiOptions = {}): Promise<T> {
  return request<T>(path, options);
}

export function apiBlob(path: string, options: ApiOptions = {}): Promise<Blob> {
  return request<Blob>(path, { ...options, responseType: "blob" });
}
