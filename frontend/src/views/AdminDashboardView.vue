<template>
  <div class="admin-page">
    <el-row :gutter="16" style="margin-bottom: 20px">
      <el-col :span="8">
        <el-card shadow="never">
          <div class="metric-label">PostgreSQL 16 + pgvector</div>
          <el-tag :type="health.services.postgres ? 'success' : 'danger'">
            {{ health.services.postgres ? "在线" : "异常" }}
          </el-tag>
        </el-card>
      </el-col>
      <el-col :span="8">
        <el-card shadow="never">
          <div class="metric-label">Redis 7 (队列与并发锁)</div>
          <el-tag :type="health.services.redis ? 'success' : 'danger'">
            {{ health.services.redis ? "在线" : "异常" }}
          </el-tag>
        </el-card>
      </el-col>
      <el-col :span="8">
        <el-card shadow="never">
          <div class="metric-label">MinIO 对象存储 (预签名直链)</div>
          <el-tag :type="health.services.minio ? 'success' : 'danger'">
            {{ health.services.minio ? "在线" : "异常" }}
          </el-tag>
        </el-card>
      </el-col>
    </el-row>

    <el-card shadow="never">
      <template #header>
        <div class="card-header">
          <span>团队成员与角色权限分配（主管专属）</span>
          <el-button type="primary" size="small" @click="createVisible = true">新增成员</el-button>
        </div>
      </template>

      <el-table :data="users" stripe>
        <el-table-column prop="id" label="ID" width="70" />
        <el-table-column prop="username" label="用户名" width="140" />
        <el-table-column prop="display_name" label="姓名" width="160" />
        <el-table-column label="角色权限" width="180">
          <template #default="{ row }">
            <el-select v-model="row.role" size="small" @change="updateRole(row)">
              <el-option label="运营主管 (admin)" value="admin" />
              <el-option label="投放运营 (operator)" value="operator" />
              <el-option label="剪辑师 (editor)" value="editor" />
            </el-select>
          </template>
        </el-table-column>
        <el-table-column label="启用状态" width="120">
          <template #default="{ row }">
            <el-switch v-model="row.is_active" @change="updateStatus(row)" />
          </template>
        </el-table-column>
      </el-table>
    </el-card>

    <el-dialog v-model="createVisible" title="新增团队成员" width="420px">
      <el-form :model="newUser" label-width="80px">
        <el-form-item label="用户名">
          <el-input v-model="newUser.username" />
        </el-form-item>
        <el-form-item label="姓名">
          <el-input v-model="newUser.display_name" />
        </el-form-item>
        <el-form-item label="初始密码">
          <el-input v-model="newUser.password" type="password" show-password />
        </el-form-item>
        <el-form-item label="角色">
          <el-select v-model="newUser.role" style="width: 100%">
            <el-option label="运营主管" value="admin" />
            <el-option label="投放运营" value="operator" />
            <el-option label="剪辑师" value="editor" />
          </el-select>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="createVisible = false">取消</el-button>
        <el-button type="primary" @click="submitCreate">确定创建</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { onMounted, reactive, ref } from "vue";
import { ElMessage } from "element-plus";
import { apiRequest } from "../api/client";
import type { UserInfo } from "../stores/auth";

const users = ref<UserInfo[]>([]);
const health = reactive({
  status: "checking",
  services: { postgres: false, redis: false, minio: false },
});

const createVisible = ref(false);
const newUser = reactive({
  username: "",
  display_name: "",
  password: "",
  role: "editor",
});

async function loadAll() {
  const [h, u] = await Promise.all([
    apiRequest<typeof health>("/health"),
    apiRequest<UserInfo[]>("/users"),
  ]);
  health.status = h.status;
  health.services = h.services;
  users.value = u;
}

async function updateRole(row: UserInfo) {
  try {
    await apiRequest(`/users/${row.id}`, {
      method: "PATCH",
      body: JSON.stringify({ role: row.role }),
    });
    ElMessage.success(`已更新 ${row.display_name} 的角色`);
  } catch (err: any) {
    ElMessage.error(err?.detail || "更新角色失败");
    await loadAll();
  }
}

async function updateStatus(row: UserInfo) {
  try {
    await apiRequest(`/users/${row.id}`, {
      method: "PATCH",
      body: JSON.stringify({ is_active: row.is_active }),
    });
    ElMessage.success(`已更新 ${row.display_name} 状态`);
  } catch (err: any) {
    ElMessage.error(err?.detail || "更新状态失败");
    await loadAll();
  }
}

async function submitCreate() {
  try {
    await apiRequest("/users", {
      method: "POST",
      body: JSON.stringify(newUser),
    });
    ElMessage.success("创建成功");
    createVisible.value = false;
    newUser.username = "";
    newUser.display_name = "";
    newUser.password = "";
    await loadAll();
  } catch (err: any) {
    ElMessage.error(err?.detail || "创建失败");
  }
}

onMounted(loadAll);
</script>

<style scoped>
.metric-label {
  font-size: 13px;
  color: #6b7280;
  margin-bottom: 8px;
}
.card-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
}
</style>
