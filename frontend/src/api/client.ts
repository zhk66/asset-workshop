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
      if (typeof data?.detail === "string") {
        detail = data.detail;
      } else if (Array.isArray(data?.detail) && data.detail.length > 0) {
        const first = data.detail[0];
        const field = Array.isArray(first?.loc) ? first.loc[first.loc.length - 1] : "";
        const fieldMap: Record<string, string> = {
          title: "标题",
          product_name: "所属产品",
          asset_id: "关联视频",
          candidate_asset_ids: "候选片段",
        };
        const label = fieldMap[String(field)] || String(field);
        detail = label ? `请检查「${label}」：${first?.msg || "填写不规范"}` : (first?.msg || detail);
      } else if (data?.detail) {
        detail = JSON.stringify(data.detail);
      }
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

  if (res.status === 204 || res.status === 205) {
    return undefined as T;
  }
  const text = await res.text();
  if (!text) {
    return undefined as T;
  }
  return JSON.parse(text) as T;
}
