export interface ApiError {
  status: number;
  detail: string;
}

const API_BASE = "/api/v1";

export async function apiRequest<T>(
  path: string,
  options: RequestInit = {}
): Promise<T> {
  const token = localStorage.getItem("aw_token");
  const headers = new Headers(options.headers || {});
  if (!headers.has("Content-Type") && options.body && !(options.body instanceof FormData)) {
    headers.set("Content-Type", "application/json");
  }
  if (token) {
    headers.set("Authorization", `Bearer ${token}`);
  }

  const res = await fetch(`${API_BASE}${path}`, {
    ...options,
    headers,
  });

  if (!res.ok) {
    let detail = `请求失败 (${res.status})`;
    try {
      const data = await res.json();
      if (data?.detail) detail = typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail);
    } catch {
      // ignore json parse error
    }
    if (res.status === 401 && !path.startsWith("/auth/login")) {
      localStorage.removeItem("aw_token");
      localStorage.removeItem("aw_user");
      window.location.href = "/login";
    }
    throw { status: res.status, detail } as ApiError;
  }

  return (await res.json()) as T;
}
