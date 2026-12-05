<template>
  <el-container class="layout-shell">
    <el-aside width="236px" class="sidebar">
      <div class="brand">
        <span class="brand-title">Asset Workshop</span>
        <el-tag size="small" effect="dark" :type="roleTagType">{{ roleLabel }}</el-tag>
      </div>

      <el-menu
        :default-active="activeMenuKey"
        background-color="#111827"
        text-color="#d1d5db"
        active-text-color="#60a5fa"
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
            <span>{{ item.label }}</span>
          </el-menu-item>
        </template>

        <!-- 运营主管专属系统权限 -->
        <template v-if="auth.role === 'admin'">
          <div class="menu-group-label">系统与权限（主管专属）</div>
          <el-menu-item index="/admin">
            <span>权限与系统总览</span>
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
            <span>{{ item.label }}</span>
          </el-menu-item>
        </template>
      </el-menu>
    </el-aside>

    <el-container>
      <el-header class="topbar">
        <div class="page-title">{{ currentTitle }}</div>
        <div class="user-area">
          <!-- 运营主管专属：删除审批消息中心 -->
          <el-badge
            v-if="auth.role === 'admin'"
            :value="deleteRequests.length"
            :hidden="deleteRequests.length === 0"
            type="danger"
          >
            <el-button size="small" type="warning" plain @click="openApprovalDrawer">
              审批消息
            </el-button>
          </el-badge>
          <span class="user-name">{{ auth.user?.display_name }} ({{ auth.user?.username }})</span>
          <el-button size="small" @click="handleLogout">退出登录</el-button>
        </div>
      </el-header>
      <el-main class="main-body">
        <router-view />
      </el-main>
    </el-container>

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
let pollTimer: ReturnType<typeof setInterval> | null = null;

const operatorMenuItems = [
  { index: "/operator?tab=ads", label: "腾讯广告实时拒审 & 消耗看板" },
  { index: "/operator?tab=assets", label: "素材库 & 伴随 BGM" },
  { index: "/operator?tab=breakdown", label: "爆款拆解 & 并发混剪台" },
  { index: "/operator?tab=workflow_canvas", label: "Agent 工作流画布" },
  { index: "/operator?tab=tasks_manage", label: "任务大厅（派单 / 改 / 删）" },
  { index: "/operator?tab=scripts", label: "Prompt 脚本 & 违禁词风控" },
];

const editorMenuItems = [
  { index: "/editor?tab=open_pool", label: "开放任务大厅（抢单）" },
  { index: "/editor?tab=mine", label: "我的任务" },
  { index: "/editor?tab=breakdown", label: "爆款拆解 & 自主混剪台" },
  { index: "/editor?tab=replicate", label: "爆款复刻 & 提示词生成" },
  { index: "/editor?tab=my_assets", label: "素材整理 & 伴随 BGM" },
  { index: "/editor?tab=workflow_canvas", label: "Agent 工作流画布" },
];

const activeMenuKey = computed(() => {
  if (route.path === "/admin") return "/admin";
  if (route.path === "/operator") {
    const t = String(route.query.tab || "ads");
    return `/operator?tab=${t}`;
  }
  if (route.path === "/editor") {
    const t = String(route.query.tab || "open_pool");
    return `/editor?tab=${t}`;
  }
  return route.path;
});

const currentTitle = computed(() => {
  if (route.path === "/admin") return "权限与系统总览";
  const all = [...operatorMenuItems, ...editorMenuItems];
  const matched = all.find((i) => i.index === activeMenuKey.value);
  return matched ? matched.label : String(route.meta.title || "工作台");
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
  if (auth.role === "admin") {
    loadDeleteRequests();
    pollTimer = setInterval(loadDeleteRequests, 25000);
  }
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
}
.sidebar {
  background: #111827;
  color: #fff;
  display: flex;
  flex-direction: column;
  overflow-y: auto;
}
.brand {
  padding: 18px 16px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  border-bottom: 1px solid #1f2937;
}
.brand-title {
  font-weight: 700;
  font-size: 16px;
}
.side-menu {
  border-right: none;
  padding-bottom: 20px;
}
.menu-group-label {
  padding: 14px 18px 6px;
  font-size: 11px;
  font-weight: 600;
  color: #6b7280;
  letter-spacing: 0.04em;
}
.topbar {
  background: #fff;
  border-bottom: 1px solid #e5e7eb;
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0 24px;
}
.page-title {
  font-size: 16px;
  font-weight: 600;
}
.user-area {
  display: flex;
  align-items: center;
  gap: 12px;
}
.user-name {
  font-size: 14px;
  color: #4b5563;
}
.main-body {
  padding: 20px;
  overflow-y: auto;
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
  border-radius: 8px;
  padding: 12px;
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
