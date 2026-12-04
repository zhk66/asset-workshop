<template>
  <div>
    <el-alert
      title="剪辑专属工作台（权限已与运营投放/拒审数据完全隔离）"
      type="success"
      description="并发幂等锁保护已开启：同一源素材最多允许 2 名剪辑同时领取制作，系统自动拦截第 3 次重复制作。"
      show-icon
      :closable="false"
      style="margin-bottom: 16px"
    />

    <el-tabs v-model="tab" type="border-card" @tab-change="loadTasks">
      <el-tab-pane label="开放任务大厅（抢单）" name="open_pool">
        <el-table :data="tasks" stripe>
          <el-table-column prop="id" label="任务ID" width="80" />
          <el-table-column prop="title" label="任务标题" min-width="200" />
          <el-table-column prop="asset_title" label="关联源素材" min-width="180" />
          <el-table-column label="并发锁占用" width="130">
            <template #default="{ row }">
              <el-tag :type="row.active_asset_claims >= row.max_asset_claims ? 'danger' : 'success'">
                {{ row.active_asset_claims }} / {{ row.max_asset_claims }} 人
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column label="操作" width="200">
            <template #default="{ row }">
              <el-button link type="primary" @click="previewAsset(row.asset_id)">在线预览</el-button>
              <el-button
                size="small"
                type="primary"
                :disabled="row.active_asset_claims >= row.max_asset_claims"
                @click="claimTask(row.id)"
              >
                抢单领取
              </el-button>
            </template>
          </el-table-column>
        </el-table>
      </el-tab-pane>

      <el-tab-pane label="我的任务" name="mine">
        <el-table :data="tasks" stripe>
          <el-table-column prop="id" label="任务ID" width="80" />
          <el-table-column prop="title" label="任务标题" min-width="200" />
          <el-table-column prop="asset_title" label="关联源素材" min-width="180" />
          <el-table-column prop="status" label="状态" width="110" />
          <el-table-column label="操作" width="260">
            <template #default="{ row }">
              <el-button link type="primary" @click="previewAsset(row.asset_id)">在线预览</el-button>
              <el-button v-if="row.status === 'open'" size="small" type="primary" @click="claimTask(row.id)">
                确认接单
              </el-button>
              <el-button v-if="row.status === 'in_progress'" size="small" type="success" @click="releaseTask(row.id, true)">
                提交完成
              </el-button>
              <el-button v-if="row.status === 'in_progress'" size="small" type="warning" @click="releaseTask(row.id, false)">
                释放名额
              </el-button>
            </template>
          </el-table-column>
        </el-table>
      </el-tab-pane>
    </el-tabs>

    <el-dialog v-model="previewDialog" title="源素材在线预览（无需下载）" width="640px" @closed="previewUrl = ''">
      <video v-if="previewUrl" :src="previewUrl" controls style="width: 100%; max-height: 460px; background: #000" />
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { onMounted, ref } from "vue";
import { ElMessage } from "element-plus";
import { apiRequest } from "../api/client";

const tab = ref("open_pool");
const tasks = ref<any[]>([]);
const previewDialog = ref(false);
const previewUrl = ref("");

async function loadTasks() {
  tasks.value = await apiRequest<any[]>(`/tasks?scope=${tab.value}`);
}

async function claimTask(taskId: number) {
  try {
    await apiRequest(`/tasks/${taskId}/claim`, { method: "POST" });
    ElMessage.success("领单成功，已占用并发锁名额");
    await loadTasks();
  } catch (err: any) {
    ElMessage.error(err?.detail || "领单失败");
  }
}

async function releaseTask(taskId: number, complete: boolean) {
  try {
    await apiRequest(`/tasks/${taskId}/release?complete=${complete}`, { method: "POST" });
    ElMessage.success(complete ? "任务已提交完成" : "已释放制作名额");
    await loadTasks();
  } catch (err: any) {
    ElMessage.error(err?.detail || "操作失败");
  }
}

async function previewAsset(assetId: number) {
  const res = await apiRequest<{ preview_url: string }>(`/assets/${assetId}/preview-url`);
  previewUrl.value = res.preview_url;
  previewDialog.value = true;
}

onMounted(loadTasks);
</script>
