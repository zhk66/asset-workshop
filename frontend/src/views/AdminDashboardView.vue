<template>
  <div class="admin-page">
    <el-row :gutter="16" style="margin-bottom: 16px">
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

    <!-- 1. 团队成员、角色权限与小组变动调整（运营主管专属） -->
    <el-card shadow="never" style="margin-bottom: 16px">
      <template #header>
        <div class="card-header">
          <span>团队成员、角色权限与小组调配（严禁跨组派单，仅运营主管可调组）</span>
          <el-button type="primary" size="small" @click="createVisible = true">新增成员</el-button>
        </div>
      </template>

      <el-table :data="users" stripe size="small">
        <el-table-column prop="id" label="ID" width="65" />
        <el-table-column prop="username" label="用户名" width="130" />
        <el-table-column prop="display_name" label="姓名" width="140" />
        <el-table-column label="角色权限" width="175">
          <template #default="{ row }">
            <el-select v-model="row.role" size="small" @change="updateUserField(row, 'role')">
              <el-option label="运营主管 (admin)" value="admin" />
              <el-option label="投放运营 (operator)" value="operator" />
              <el-option label="剪辑师 (editor)" value="editor" />
            </el-select>
          </template>
        </el-table-column>
        <el-table-column label="所属小组（调组实时生效）" width="190">
          <template #default="{ row }">
            <el-select
              v-model="row.group_name"
              size="small"
              filterable
              allow-create
              default-first-option
              @change="updateUserField(row, 'group_name')"
            >
              <el-option label="运营主管" value="运营主管" />
              <el-option v-for="g in groupOptions" :key="g" :label="g" :value="g" />
            </el-select>
          </template>
        </el-table-column>
        <el-table-column label="AI日额度" width="125">
          <template #default="{ row }">
            <el-input-number
              v-model="row.ai_daily_quota_limit"
              :min="1"
              :max="500"
              size="small"
              controls-position="right"
              style="width: 100%"
              @change="updateUserField(row, 'ai_daily_quota_limit')"
            />
          </template>
        </el-table-column>
        <el-table-column label="启用状态" width="100">
          <template #default="{ row }">
            <el-switch v-model="row.is_active" @change="updateUserField(row, 'is_active')" />
          </template>
        </el-table-column>
      </el-table>
    </el-card>

    <!-- 2. 历史成品批量下载日志与主管批阅 -->
    <el-card shadow="never" style="margin-bottom: 16px">
      <template #header>
        <div class="card-header">
          <span>历史爆款 / 成品批量下载批阅与日志</span>
          <el-button size="small" @click="loadDownloadApprovals">刷新</el-button>
        </div>
      </template>
      <el-table :data="downloadApprovals" stripe size="small">
        <el-table-column prop="id" label="单号" width="70" />
        <el-table-column prop="requester_name" label="申请人" width="120" />
        <el-table-column label="申请素材数" width="100">
          <template #default="{ row }">{{ row.asset_count }} 条</template>
        </el-table-column>
        <el-table-column prop="reason" label="下载用途" min-width="200" />
        <el-table-column label="状态" width="100">
          <template #default="{ row }">
            <el-tag size="small" :type="row.status === 'approved' ? 'success' : row.status === 'rejected' ? 'danger' : 'warning'">
              {{ row.status === "approved" ? "已批阅" : row.status === "rejected" ? "已驳回" : "待批阅" }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="download_count" label="已下载次数" width="100" />
        <el-table-column label="操作" width="150">
          <template #default="{ row }">
            <template v-if="row.status === 'pending'">
              <el-button link type="success" size="small" @click="reviewDownload(row.id, true)">批准</el-button>
              <el-button link type="danger" size="small" @click="reviewDownload(row.id, false)">驳回</el-button>
            </template>
            <span v-else style="font-size: 12px; color: #94a3b8">{{ row.review_note || "已处理" }}</span>
          </template>
        </el-table-column>
      </el-table>
    </el-card>

    <!-- 3. 20 天历史废片 / 中间片段到期一键清理 -->
    <el-card shadow="never">
      <template #header>
        <div class="card-header">
          <span>
            20 天未跑量废片 / 中间片段清理提醒（到期 {{ staleInfo.stale_count }} 条，可释放 {{ staleInfo.reclaimable_mb }} MB）
          </span>
          <div style="display: flex; gap: 8px; align-items: center">
            <el-input-number v-model="cleanupDays" :min="0" :max="180" size="small" style="width: 110px" @change="loadStaleAssets" />
            <span style="font-size: 12px; color: #64748b">天</span>
            <el-button size="small" @click="loadStaleAssets">扫描</el-button>
            <el-button
              size="small"
              type="danger"
              :disabled="selectedStaleIds.length === 0"
              :loading="archiving"
              @click="runOneClickArchive"
            >
              一键清理归档（已选 {{ selectedStaleIds.length }} 条）
            </el-button>
          </div>
        </div>
      </template>
      <el-table :data="staleInfo.items" stripe size="small" @selection-change="onStaleSelect">
        <el-table-column type="selection" width="44" />
        <el-table-column prop="id" label="素材ID" width="80" />
        <el-table-column prop="title" label="名称" min-width="200" />
        <el-table-column prop="product_name" label="产品" width="120" />
        <el-table-column prop="asset_type" label="类型" width="110" />
        <el-table-column label="体积" width="90">
          <template #default="{ row }">{{ ((row.file_size_bytes || 0) / 1024 / 1024).toFixed(2) }} MB</template>
        </el-table-column>
        <el-table-column label="入库时间" width="170">
          <template #default="{ row }">{{ row.created_at?.slice(0, 19).replace("T", " ") }}</template>
        </el-table-column>
      </el-table>
    </el-card>

    <el-dialog v-model="createVisible" title="新增团队成员" width="440px">
      <el-form :model="newUser" label-width="80px">
        <el-form-item label="用户名"><el-input v-model="newUser.username" /></el-form-item>
        <el-form-item label="姓名"><el-input v-model="newUser.display_name" /></el-form-item>
        <el-form-item label="初始密码"><el-input v-model="newUser.password" type="password" show-password /></el-form-item>
        <el-form-item label="角色">
          <el-select v-model="newUser.role" style="width: 100%">
            <el-option label="运营主管" value="admin" />
            <el-option label="投放运营" value="operator" />
            <el-option label="剪辑师" value="editor" />
          </el-select>
        </el-form-item>
        <el-form-item label="所属小组">
          <el-select v-model="newUser.group_name" filterable allow-create style="width: 100%">
            <el-option v-for="g in groupOptions" :key="g" :label="g" :value="g" />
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
import { ElMessage, ElMessageBox } from "element-plus";
import { apiRequest } from "../api/client";
import type { UserInfo } from "../stores/auth";

const users = ref<UserInfo[]>([]);
const groupOptions = ref<string[]>(["运营一组", "运营二组", "运营三组"]);
const downloadApprovals = ref<any[]>([]);
const cleanupDays = ref(20);
const staleInfo = reactive<{ stale_count: number; reclaimable_mb: number; items: any[] }>({
  stale_count: 0,
  reclaimable_mb: 0,
  items: [],
});
const selectedStaleIds = ref<number[]>([]);
const archiving = ref(false);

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
  group_name: "运营一组",
});

async function loadAll() {
  const [h, u, gs] = await Promise.all([
    apiRequest<typeof health>("/health"),
    apiRequest<UserInfo[]>("/users"),
    apiRequest<string[]>("/users/groups"),
  ]);
  health.status = h.status;
  health.services = h.services;
  users.value = u;
  groupOptions.value = gs.length ? gs : ["运营一组", "运营二组", "运营三组"];
  await Promise.all([loadDownloadApprovals(), loadStaleAssets()]);
}

async function loadDownloadApprovals() {
  downloadApprovals.value = await apiRequest<any[]>("/governance/download-approvals");
}

async function loadStaleAssets() {
  const res = await apiRequest<any>(`/governance/cleanup/stale-assets?days=${cleanupDays.value}`);
  staleInfo.stale_count = res.stale_count || 0;
  staleInfo.reclaimable_mb = res.reclaimable_mb || 0;
  staleInfo.items = res.items || [];
}

async function updateUserField(row: UserInfo, field: "role" | "group_name" | "is_active" | "ai_daily_quota_limit") {
  try {
    await apiRequest(`/users/${row.id}`, {
      method: "PATCH",
      body: JSON.stringify({ [field]: (row as any)[field] }),
    });
    const labelMap: Record<string, string> = {
      group_name: "所属小组",
      role: "角色",
      is_active: "状态",
      ai_daily_quota_limit: "每日 AI 生成额度",
    };
    ElMessage.success(`已更新 ${row.display_name} 的${labelMap[field]}`);
  } catch (err: any) {
    ElMessage.error(err?.detail || "更新失败");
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

async function reviewDownload(reqId: number, approve: boolean) {
  try {
    await apiRequest(`/governance/download-approvals/${reqId}/review`, {
      method: "POST",
      body: JSON.stringify({ approve }),
    });
    ElMessage.success(approve ? "已批准批量下载" : "已驳回批量下载");
    await loadDownloadApprovals();
  } catch (err: any) {
    ElMessage.error(err?.detail || "审批失败");
  }
}

function onStaleSelect(rows: any[]) {
  selectedStaleIds.value = rows.map((r) => r.id);
}

async function runOneClickArchive() {
  try {
    await ElMessageBox.confirm(`确认清理归档已选的 ${selectedStaleIds.value.length} 条到期素材？`, "清理确认", {
      type: "warning",
    });
    archiving.value = true;
    const res = await apiRequest<any>("/governance/cleanup/archive", {
      method: "POST",
      body: JSON.stringify({ asset_ids: selectedStaleIds.value, purge_storage: false }),
    });
    ElMessage.success(`已归档 ${res.archived_count} 条到期素材（释放 ${res.reclaimed_mb} MB）`);
    selectedStaleIds.value = [];
    await loadStaleAssets();
  } catch {
    // cancelled
  } finally {
    archiving.value = false;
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
  gap: 10px;
  flex-wrap: wrap;
}
</style>
