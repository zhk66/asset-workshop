<template>
  <el-container class="layout-shell">
    <el-aside width="220px" class="sidebar">
      <div class="brand">
        <span class="brand-title">Asset Workshop</span>
        <el-tag size="small" effect="dark" :type="roleTagType">{{ roleLabel }}</el-tag>
      </div>
      <el-menu
        :default-active="route.path"
        router
        background-color="#111827"
        text-color="#d1d5db"
        active-text-color="#60a5fa"
      >
        <el-menu-item v-if="auth.role === 'admin'" index="/admin">
          <span>权限与系统总览</span>
        </el-menu-item>
        <el-menu-item v-if="auth.role === 'admin' || auth.role === 'operator'" index="/operator">
          <span>运营素材与框架台</span>
        </el-menu-item>
        <el-menu-item v-if="auth.role === 'admin' || auth.role === 'editor'" index="/editor">
          <span>剪辑任务与预览台</span>
        </el-menu-item>
      </el-menu>
    </el-aside>

    <el-container>
      <el-header class="topbar">
        <div class="page-title">{{ route.meta.title || "工作台" }}</div>
        <div class="user-area">
          <span class="user-name">{{ auth.user?.display_name }} ({{ auth.user?.username }})</span>
          <el-button size="small" @click="handleLogout">退出登录</el-button>
        </div>
      </el-header>
      <el-main class="main-body">
        <router-view />
      </el-main>
    </el-container>
  </el-container>
</template>

<script setup lang="ts">
import { computed } from "vue";
import { useRoute, useRouter } from "vue-router";
import { useAuthStore } from "../stores/auth";

const route = useRoute();
const router = useRouter();
const auth = useAuthStore();

const roleLabel = computed(() => {
  if (auth.role === "admin") return "运营主管";
  if (auth.role === "operator") return "运营";
  return "剪辑";
});

const roleTagType = computed(() => {
  if (auth.role === "admin") return "danger";
  if (auth.role === "operator") return "primary";
  return "success";
});

function handleLogout() {
  auth.logout();
  router.push("/login");
}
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
}
.brand {
  padding: 20px 16px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  border-bottom: 1px solid #1f2937;
}
.brand-title {
  font-weight: 700;
  font-size: 16px;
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
</style>
