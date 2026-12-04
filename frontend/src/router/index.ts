import { createRouter, createWebHistory } from "vue-router";
import { useAuthStore, type RoleType } from "../stores/auth";
import WorkspaceLayout from "../layouts/WorkspaceLayout.vue";
import LoginView from "../views/LoginView.vue";
import AdminDashboardView from "../views/AdminDashboardView.vue";
import OperatorWorkspaceView from "../views/OperatorWorkspaceView.vue";
import EditorWorkspaceView from "../views/EditorWorkspaceView.vue";

const router = createRouter({
  history: createWebHistory(),
  routes: [
    {
      path: "/login",
      name: "login",
      component: LoginView,
      meta: { public: true },
    },
    {
      path: "/",
      component: WorkspaceLayout,
      children: [
        {
          path: "admin",
          name: "admin",
          component: AdminDashboardView,
          meta: { roles: ["admin"] as RoleType[], title: "运营主管控制台" },
        },
        {
          path: "operator",
          name: "operator",
          component: OperatorWorkspaceView,
          meta: { roles: ["admin", "operator"] as RoleType[], title: "运营工作台" },
        },
        {
          path: "editor",
          name: "editor",
          component: EditorWorkspaceView,
          meta: { roles: ["admin", "editor"] as RoleType[], title: "剪辑工作台" },
        },
      ],
    },
    {
      path: "/:pathMatch(.*)*",
      redirect: "/",
    },
  ],
});

router.beforeEach((to) => {
  const auth = useAuthStore();
  if (to.meta.public) {
    if (auth.isAuthenticated) {
      return auth.homePathForRole(auth.role);
    }
    return true;
  }
  if (!auth.isAuthenticated) {
    return "/login";
  }
  if (to.path === "/") {
    return auth.homePathForRole(auth.role);
  }
  const allowed = to.meta.roles as RoleType[] | undefined;
  if (allowed && auth.role && !allowed.includes(auth.role)) {
    return auth.homePathForRole(auth.role);
  }
  return true;
});

export default router;
