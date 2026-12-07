<template>
  <el-container class="layout-shell">
    <el-aside width="248px" class="sidebar">
      <div class="brand">
        <div class="brand-left">
          <div class="brand-logo" aria-hidden="true">
            <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">
              <polygon points="5 3 19 12 5 21 5 3" />
            </svg>
          </div>
          <div class="brand-copy">
            <span class="brand-title">Asset Workshop</span>
            <span class="brand-sub">AI 素材智能工作台</span>
          </div>
        </div>
        <el-tag size="small" effect="dark" :type="roleTagType" class="role-badge">{{ roleLabel }}</el-tag>
      </div>

      <el-menu
        :default-active="activeMenuKey"
        background-color="transparent"
        text-color="#94a3b8"
        active-text-color="#ffffff"
        class="side-menu"
        @select="onMenuSelect"
      >
        <!-- 投放运营 & 运营主管工作台菜单（置顶腾讯广告实时看板，登录即看） -->
        <template v-if="auth.role === 'admin' || auth.role === 'operator'">
          <div class="menu-group-label">投放运营工作台</div>
          <el-menu-item
            v-for="item in operatorMenuItems"
            :key="item.index"
            :index="item.index"
          >
            <span class="nav-dot" aria-hidden="true" />
            <span class="nav-text">{{ item.label }}</span>
          </el-menu-item>
        </template>

        <!-- 运营主管专属系统权限 & 高级试验区 -->
        <template v-if="auth.role === 'admin'">
          <div class="menu-group-label">系统与权限（主管专属）</div>
          <el-menu-item index="/admin">
            <span class="nav-dot" aria-hidden="true" />
            <span class="nav-text">权限与系统总览</span>
          </el-menu-item>

          <div class="menu-group-label">高级试验区（仅超管可测）</div>
          <el-menu-item
            v-for="item in adminLabMenuItems"
            :key="item.index"
            :index="item.index"
          >
            <span class="nav-dot" aria-hidden="true" />
            <span class="nav-text">{{ item.label }}</span>
          </el-menu-item>
        </template>

        <!-- 剪辑工作台菜单 -->
        <template v-if="auth.role === 'editor' || auth.role === 'admin'">
          <div class="menu-group-label">剪辑制作工作台</div>
          <el-menu-item
            v-for="item in editorMenuItems"
            :key="item.index"
            :index="item.index"
          >
            <span class="nav-dot" aria-hidden="true" />
            <span class="nav-text">{{ item.label }}</span>
          </el-menu-item>
        </template>
      </el-menu>

      <div class="sidebar-footer">
        <span class="status-dot" />
        <span>本地联调 · MinIO &amp; Redis 在线</span>
      </div>
    </el-aside>

    <el-container class="content-shell">
      <el-header height="60px" class="topbar">
        <div class="topbar-left">
          <span class="section-pill">{{ currentSectionLabel }}</span>
          <h1 class="page-title">{{ currentTitle }}</h1>
        </div>
        <div class="user-area">
          <!-- 全员站内红点提醒 + 飞书双通道消息中心 -->
          <el-badge
            :value="unreadNotifCount"
            :hidden="unreadNotifCount === 0"
            type="danger"
          >
            <el-button size="small" type="primary" plain @click="openNotifDrawer">
              消息提醒
            </el-button>
          </el-badge>

          <!-- 运营主管专属：删除审批消息中心 -->
          <el-badge
            v-if="auth.role === 'admin'"
            :value="deleteRequests.length"
            :hidden="deleteRequests.length === 0"
            type="danger"
          >
            <el-button size="small" type="warning" plain @click="openApprovalDrawer">
              删除审批
            </el-button>
          </el-badge>

          <div class="user-chip">
            <div class="user-avatar">{{ userInitial }}</div>
            <div class="user-meta">
              <span class="user-name">{{ auth.user?.display_name || auth.user?.username }}</span>
              <el-tag v-if="auth.user?.group_name" size="small" effect="plain">{{ auth.user.group_name }}</el-tag>
            </div>
          </div>

          <el-button size="small" plain @click="handleLogout">退出登录</el-button>
        </div>
      </el-header>

      <el-main class="main-body">
        <div class="main-inner">
          <router-view />
        </div>
      </el-main>
    </el-container>

    <!-- 站内红点 + 飞书同步消息通知抽屉 -->
    <el-drawer v-model="notifDrawer" title="消息提醒中心（站内红点 + 飞书同步）" size="460px">
      <div class="drawer-top">
        <span style="font-size: 12px; color: #64748b">
          覆盖 5星特急单、交片待审、打回返工、广审 PNG 审核与批量下载批阅
        </span>
        <div style="display: flex; gap: 6px">
          <el-button size="small" @click="loadNotifications">刷新</el-button>
          <el-button size="small" type="primary" plain :disabled="unreadNotifCount === 0" @click="markAllRead">
            全部已读
          </el-button>
        </div>
      </div>
      <el-empty v-if="notifications.length === 0" description="暂无消息提醒" />
      <div v-else class="req-list">
        <div
          v-for="n in notifications"
          :key="n.id"
          class="req-card"
          :style="n.is_read ? 'background:#f8fafc;border-color:#e2e8f0;opacity:0.8' : ''"
        >
          <div class="req-head">
            <strong>{{ n.title }}</strong>
            <div style="display: flex; gap: 4px">
              <el-tag v-if="n.feishu_sent" size="small" type="success" effect="plain">飞书已推</el-tag>
              <el-tag size="small" :type="n.is_read ? 'info' : 'danger'">{{ n.is_read ? "已读" : "未读" }}</el-tag>
            </div>
          </div>
          <div class="req-reason">{{ n.content }}</div>
          <div class="req-actions" style="justify-content: space-between; align-items: center">
            <span style="font-size: 11px; color: #94a3b8">{{ n.created_at?.slice(0, 19).replace("T", " ") }}</span>
            <el-button v-if="!n.is_read" size="small" link type="primary" @click="markOneRead(n.id)">标为已读</el-button>
          </div>
        </div>
      </div>
    </el-drawer>

    <!-- 主管删除审批消息抽屉 -->
    <el-drawer v-model="approvalDrawer" title="素材删除审批消息（运营主管专属）" size="460px">
      <div class="drawer-top">
        <span style="font-size: 12px; color: #64748b">
          公司分级规则：运营与剪辑提交删除申请后由主管审批执行
        </span>
        <el-button size="small" @click="loadDeleteRequests">刷新</el-button>
      </div>
      <el-empty v-if="deleteRequests.length === 0" description="暂无待审批的删除请求" />
      <div v-else class="req-list">
        <div v-for="req in deleteRequests" :key="req.asset_id" class="req-card">
          <div class="req-head">
            <strong>#{{ req.asset_id }} {{ req.title }}</strong>
            <el-tag size="small" type="warning">{{ req.requester_role }} · {{ req.requester_name }}</el-tag>
          </div>
          <div class="req-meta">
            所属产品：{{ req.product_name || "未标品" }} · 类型：{{ req.asset_type }}
          </div>
          <div class="req-reason">申请原因：{{ req.reason }}</div>
          <div class="req-actions">
            <el-button size="small" type="danger" @click="handleApproval(req.asset_id, true)">同意删除</el-button>
            <el-button size="small" @click="handleApproval(req.asset_id, false)">驳回恢复</el-button>
          </div>
        </div>
      </div>
    </el-drawer>
  </el-container>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import { apiRequest } from "../api/client";
import { useAuthStore } from "../stores/auth";

const route = useRoute();
const router = useRouter();
const auth = useAuthStore();

const approvalDrawer = ref(false);
const deleteRequests = ref<any[]>([]);
const notifDrawer = ref(false);
const notifications = ref<any[]>([]);
const unreadNotifCount = ref(0);
let pollTimer: ReturnType<typeof setInterval> | null = null;

const operatorMenuItems = [
  { index: "/operator?tab=ads", label: "腾讯广告实时看板" },
  { index: "/operator?tab=products", label: "两层产品档案 & 大字报库" },
  { index: "/operator?tab=reverse_prompt", label: "爆款反推 & 裂变派单" },
  { index: "/operator?tab=dispatches", label: "运营分单表（按小组隔离）" },
  { index: "/operator?tab=taboos", label: "公用合规禁忌库" },
];

const editorMenuItems = [
  { index: "/editor?tab=my_dispatches", label: "我的派单列表（按运营分组）" },
  { index: "/editor?tab=clip_pool", label: "产线A：单剪 / 480p 短片池" },
  { index: "/editor?tab=digital_human", label: "产线B：数字人口播批产(≤5)" },
  { index: "/editor?tab=abc_remix", label: "产线C：同运营 ABC 混剪台" },
  { index: "/editor?tab=shared_lib", label: "双空镜库 & 分段 BGM 库" },
  { index: "/editor?tab=my_roi", label: "我的成片消耗与 ROI" },
];

const adminLabMenuItems = [
  { index: "/operator?tab=workflow_canvas", label: "Agent 工作流画布（试验）" },
  { index: "/operator?tab=breakdown", label: "OTC 12 工位 & 旧版混剪（试验）" },
  { index: "/operator?tab=long_split", label: "长片 15s 拆段（试验）" },
  { index: "/operator?tab=scripts", label: "脚本风控台（试验）" },
  { index: "/operator?tab=assets", label: "全团队原始素材库（管理）" },
];

const activeMenuKey = computed(() => {
  if (route.path === "/admin") return "/admin";
  if (route.path === "/operator") {
    const t = String(route.query.tab || "ads");
    return `/operator?tab=${t}`;
  }
  if (route.path === "/editor") {
    const t = String(route.query.tab || "my_dispatches");
    return `/editor?tab=${t}`;
  }
  return route.path;
});

const currentSectionLabel = computed(() => {
  if (route.path === "/admin") return "系统管理";
  if (adminLabMenuItems.some((i) => i.index === activeMenuKey.value)) return "超管试验区";
  if (route.path === "/operator") return "投放运营";
  if (route.path === "/editor") return "剪辑制作";
  return "工作台";
});

const currentTitle = computed(() => {
  if (route.path === "/admin") return "权限与系统总览";
  const all = [...operatorMenuItems, ...editorMenuItems, ...adminLabMenuItems];
  const matched = all.find((i) => i.index === activeMenuKey.value);
  return matched ? matched.label : String(route.meta.title || "工作台");
});

const userInitial = computed(() => {
  const name = auth.user?.display_name || auth.user?.username || "U";
  return name.slice(0, 1).toUpperCase();
});

const roleLabel = computed(() => {
  if (auth.role === "admin") return "运营主管";
  if (auth.role === "operator") return "投放运营";
  return "剪辑";
});

const roleTagType = computed(() => {
  if (auth.role === "admin") return "danger";
  if (auth.role === "operator") return "primary";
  return "success";
});

async function loadNotifications() {
  try {
    const res = await apiRequest<{ unread_count: number; items: any[] }>("/governance/notifications?limit=40");
    unreadNotifCount.value = res.unread_count || 0;
    notifications.value = res.items || [];
  } catch {
    // ignore polling error
  }
}

async function openNotifDrawer() {
  notifDrawer.value = true;
  await loadNotifications();
}

async function markOneRead(id: number) {
  await apiRequest(`/governance/notifications/${id}/read`, { method: "POST" });
  await loadNotifications();
}

async function markAllRead() {
  await apiRequest("/governance/notifications/read-all", { method: "POST" });
  await loadNotifications();
}

async function loadDeleteRequests() {
  if (auth.role !== "admin") return;
  try {
    deleteRequests.value = await apiRequest<any[]>("/assets/delete-requests");
  } catch {
    // ignore background polling error
  }
}

async function openApprovalDrawer() {
  approvalDrawer.value = true;
  await loadDeleteRequests();
}

async function handleApproval(assetId: number, approve: boolean) {
  try {
    const res = await apiRequest<{ message: string }>(
      `/assets/${assetId}/approve-delete?approve=${approve}`,
      { method: "POST" }
    );
    ElMessage.success(res.message);
    await loadDeleteRequests();
  } catch (err: any) {
    ElMessage.error(err?.detail || "审批操作失败");
  }
}

function onMenuSelect(index: string) {
  router.push(index);
}

function handleLogout() {
  auth.logout();
  router.push("/login");
}

onMounted(() => {
  loadNotifications();
  if (auth.role === "admin") {
    loadDeleteRequests();
  }
  pollTimer = setInterval(() => {
    loadNotifications();
    if (auth.role === "admin") loadDeleteRequests();
  }, 25000);
});

onBeforeUnmount(() => {
  if (pollTimer) {
    clearInterval(pollTimer);
    pollTimer = null;
  }
});
</script>

<style scoped>
.layout-shell {
  height: 100vh;
  background: var(--aw-bg);
}

.sidebar {
  background: linear-gradient(180deg, #0b1120 0%, #0f172a 100%);
  color: #f8fafc;
  display: flex;
  flex-direction: column;
  border-right: 1px solid #1e293b;
  overflow: hidden;
}

.brand {
  padding: 16px 14px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  border-bottom: 1px solid #1e293b;
  flex-shrink: 0;
}

.brand-left {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
}

.brand-logo {
  width: 34px;
  height: 34px;
  border-radius: 9px;
  background: linear-gradient(135deg, #2563eb 0%, #3b82f6 100%);
  color: #ffffff;
  display: flex;
  align-items: center;
  justify-content: center;
  box-shadow: 0 4px 12px rgba(37, 99, 235, 0.35);
  flex-shrink: 0;
}

.brand-copy {
  display: flex;
  flex-direction: column;
  min-width: 0;
}

.brand-title {
  font-weight: 700;
  font-size: 14px;
  color: #f8fafc;
  letter-spacing: -0.01em;
  line-height: 1.2;
}

.brand-sub {
  font-size: 11px;
  color: #64748b;
  margin-top: 2px;
}

.role-badge {
  flex-shrink: 0;
}

.side-menu {
  border-right: none;
  flex: 1;
  overflow-y: auto;
  padding: 6px 10px 18px;
}

.menu-group-label {
  padding: 14px 10px 6px;
  font-size: 11px;
  font-weight: 600;
  color: #64748b;
  letter-spacing: 0.05em;
  text-transform: uppercase;
}

:deep(.el-menu-item) {
  height: 38px;
  line-height: 38px;
  border-radius: 8px;
  margin-bottom: 3px;
  padding: 0 12px !important;
  font-size: 13px;
  font-weight: 500;
  transition: background-color 150ms ease, color 150ms ease;
}

:deep(.el-menu-item:hover) {
  background-color: rgba(148, 163, 184, 0.12) !important;
  color: #f1f5f9 !important;
}

:deep(.el-menu-item.is-active) {
  background: linear-gradient(90deg, rgba(37, 99, 235, 0.28) 0%, rgba(59, 130, 246, 0.14) 100%) !important;
  color: #ffffff !important;
  font-weight: 600;
  box-shadow: inset 3px 0 0 #3b82f6;
}

.nav-dot {
  width: 6px;
  height: 6px;
  border-radius: 999px;
  background: #475569;
  margin-right: 10px;
  flex-shrink: 0;
  transition: background-color 150ms ease, transform 150ms ease;
}

:deep(.el-menu-item.is-active) .nav-dot {
  background: #60a5fa;
  transform: scale(1.2);
}

.nav-text {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.sidebar-footer {
  padding: 12px 16px;
  border-top: 1px solid #1e293b;
  font-size: 11px;
  color: #64748b;
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
}

.status-dot {
  width: 7px;
  height: 7px;
  border-radius: 999px;
  background: #22c55e;
  box-shadow: 0 0 0 3px rgba(34, 197, 94, 0.18);
}

.content-shell {
  min-width: 0;
  background: var(--aw-bg);
}

.topbar {
  background: rgba(255, 255, 255, 0.92);
  backdrop-filter: blur(8px);
  border-bottom: 1px solid var(--aw-border);
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0 24px;
  box-shadow: 0 1px 2px rgba(15, 23, 42, 0.03);
  z-index: 10;
}

.topbar-left {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
}

.section-pill {
  font-size: 11px;
  font-weight: 600;
  color: #1e40af;
  background: #eff6ff;
  border: 1px solid #dbeafe;
  padding: 3px 9px;
  border-radius: 999px;
  flex-shrink: 0;
}

.page-title {
  margin: 0;
  font-size: 16px;
  font-weight: 650;
  color: #0f172a;
  letter-spacing: -0.01em;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.user-area {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-shrink: 0;
}

.user-chip {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 4px 10px 4px 5px;
  border-radius: 999px;
  background: #f8fafc;
  border: 1px solid #e2e8f0;
}

.user-avatar {
  width: 26px;
  height: 26px;
  border-radius: 999px;
  background: #1e40af;
  color: #ffffff;
  font-size: 12px;
  font-weight: 700;
  display: flex;
  align-items: center;
  justify-content: center;
}

.user-meta {
  display: flex;
  align-items: baseline;
  gap: 6px;
}

.user-name {
  font-size: 13px;
  font-weight: 600;
  color: #1e293b;
}

.user-handle {
  font-size: 11px;
  color: #64748b;
}

.main-body {
  padding: 18px 22px 28px;
  overflow-y: auto;
}

.main-inner {
  max-width: 1680px;
  margin: 0 auto;
}

.drawer-top {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 12px;
}

.req-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.req-card {
  border: 1px solid #fed7aa;
  background: #fffbeb;
  border-radius: 10px;
  padding: 12px 14px;
}

.req-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  margin-bottom: 6px;
}

.req-meta {
  font-size: 12px;
  color: #64748b;
  margin-bottom: 4px;
}

.req-reason {
  font-size: 13px;
  color: #1e293b;
  margin-bottom: 10px;
}

.req-actions {
  display: flex;
  gap: 8px;
}
</style>
