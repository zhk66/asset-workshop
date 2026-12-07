import { defineStore } from "pinia";
import { ref, computed } from "vue";
import { apiRequest } from "../api/client";

export type RoleType = "admin" | "operator" | "editor";

export interface UserInfo {
  id: number;
  team_id: number;
  username: string;
  display_name: string;
  role: RoleType;
  group_name?: string;
  ai_daily_quota_limit?: number;
  is_active: boolean;
}

export const useAuthStore = defineStore("auth", () => {
  const token = ref<string>(localStorage.getItem("aw_token") || "");
  const user = ref<UserInfo | null>(
    (() => {
      try {
        const raw = localStorage.getItem("aw_user");
        return raw ? (JSON.parse(raw) as UserInfo) : null;
      } catch {
        return null;
      }
    })()
  );

  const isAuthenticated = computed(() => Boolean(token.value && user.value));
  const role = computed<RoleType | null>(() => user.value?.role ?? null);

  function homePathForRole(r?: RoleType | null): string {
    if (r === "admin" || r === "operator") return "/operator?tab=ads";
    return "/editor?tab=my_dispatches";
  }

  async function login(username: string, password: string): Promise<UserInfo> {
    const res = await apiRequest<{ access_token: string; user: UserInfo }>("/auth/login", {
      method: "POST",
      body: JSON.stringify({ username, password }),
    });
    token.value = res.access_token;
    user.value = res.user;
    localStorage.setItem("aw_token", res.access_token);
    localStorage.setItem("aw_user", JSON.stringify(res.user));
    return res.user;
  }

  function logout() {
    token.value = "";
    user.value = null;
    localStorage.removeItem("aw_token");
    localStorage.removeItem("aw_user");
  }

  return { token, user, isAuthenticated, role, homePathForRole, login, logout };
});
