<template>
  <div>
    <el-card shadow="never" style="margin-bottom: 16px">
      <template #header>
        <div class="head-row">
          <span>并发批产任务发起（同音轨多画面对口型 / 参考改背景滤镜 / A–G 100s–180s 混剪）</span>
          <el-tag type="info" size="small">硬约束：成片总长 100s–180s（1分40秒～3分钟）</el-tag>
        </div>
      </template>

      <el-form :model="batchForm" label-width="115px" size="small">
        <el-row :gutter="16">
          <el-col :span="8">
            <el-form-item label="批次名称"><el-input v-model="batchForm.name" /></el-form-item>
          </el-col>
          <el-col :span="8">
            <el-form-item label="批产模式">
              <el-select v-model="batchForm.batch_type" style="width: 100%">
                <el-option label="同音轨多画面对口型并发" value="lipsync_multi_scene" />
                <el-option label="A–G 七槽位汉明混剪" value="slot_remix" />
              </el-select>
            </el-form-item>
          </el-col>
          <el-col :span="8">
            <el-form-item label="并发产出条数">
              <el-input-number v-model="batchForm.count" :min="1" :max="20" style="width: 100%" />
            </el-form-item>
          </el-col>
        </el-row>

        <el-row :gutter="16">
          <el-col :span="8">
            <el-form-item label="防查重滤镜">
              <el-select v-model="batchForm.color_filter" style="width: 100%">
                <el-option label="温和自然提亮 (warm_clean)" value="warm_clean" />
                <el-option label="冷调高清锐化 (cool_sharp)" value="cool_sharp" />
                <el-option label="高饱和广告风 (vivid_ad)" value="vivid_ad" />
                <el-option label="不加滤镜" value="none" />
              </el-select>
            </el-form-item>
          </el-col>
          <el-col :span="8">
            <el-form-item label="改背景指令">
              <el-input v-model="batchForm.background_prompt" placeholder="如：将背景改为明亮家居客厅/阳台" />
            </el-form-item>
          </el-col>
          <el-col :span="8">
            <el-form-item label="产品替换/贴片">
              <el-input v-model="batchForm.product_replace_prompt" placeholder="如：替换为新款蓝盒包装 + 右上角贴片" />
            </el-form-item>
          </el-col>
        </el-row>

        <div class="action-bar">
          <el-checkbox v-model="batchForm.simulate_one_failure">
            内测演练：模拟第 1 条渲染失败（便于体验失败列表与一键全部重跑）
          </el-checkbox>
          <el-button type="primary" :loading="submitting" @click="submitBatch">一键发起批量并发生产</el-button>
        </div>
      </el-form>
    </el-card>

    <el-row :gutter="16">
      <el-col :span="10">
        <el-card shadow="never">
          <template #header>
            <div class="head-row">
              <span>生产批次列表</span>
              <el-button size="small" @click="loadBatches">刷新</el-button>
            </div>
          </template>
          <el-table :data="batches" size="small" highlight-current-row @current-change="selectBatch">
            <el-table-column prop="id" label="ID" width="55" />
            <el-table-column prop="name" label="批次名" min-width="130" show-overflow-tooltip />
            <el-table-column label="成功/失败" width="90">
              <template #default="{ row }">
                <span style="color: #16a34a">{{ row.succeeded_jobs }}</span> /
                <span :style="{ color: row.failed_jobs > 0 ? '#dc2626' : '#6b7280' }">{{ row.failed_jobs }}</span>
              </template>
            </el-table-column>
            <el-table-column prop="status" label="状态" width="105" />
          </el-table>
        </el-card>
      </el-col>

      <el-col :span="14">
        <el-card v-if="detail" shadow="never">
          <template #header>
            <div class="head-row">
              <span>批次详情 #{{ detail.id }} · {{ detail.name }}</span>
              <div style="display: flex; gap: 8px">
                <el-button
                  v-if="detail.failed_jobs > 0"
                  size="small"
                  type="danger"
                  :loading="retrying"
                  @click="retryFailed"
                >
                  一键全部重跑失败项 ({{ detail.failed_jobs }})
                </el-button>
                <el-button size="small" type="success" :disabled="detail.succeeded_jobs === 0" @click="openDownloadManifest">
                  批量下载 ({{ detail.succeeded_jobs }})
                </el-button>
              </div>
            </div>
          </template>

          <el-alert
            v-if="detail.failed_list?.length"
            type="error"
            :title="`批量失败列表（共 ${detail.failed_list.length} 条失败）`"
            show-icon
            :closable="false"
            style="margin-bottom: 12px"
          >
            <div v-for="f in detail.failed_list" :key="f.id" style="font-size: 12px">
              • 任务 #{{ f.id }}：{{ f.error_message }}（已重试 {{ f.retry_count }} 次）
            </div>
          </el-alert>

          <el-table :data="detail.jobs" size="small" stripe>
            <el-table-column prop="id" label="子任务ID" width="85" />
            <el-table-column label="状态" width="95">
              <template #default="{ row }">
                <el-tag :type="row.status === 'succeeded' ? 'success' : 'danger'" size="small">{{ row.status }}</el-tag>
              </template>
            </el-table-column>
            <el-table-column prop="retry_count" label="重试" width="60" />
            <el-table-column prop="output_title" label="成片标题" min-width="160" show-overflow-tooltip />
            <el-table-column label="下载" width="80">
              <template #default="{ row }">
                <a v-if="row.download_url" :href="row.download_url" target="_blank" rel="noopener">下载</a>
                <span v-else>-</span>
              </template>
            </el-table-column>
          </el-table>
        </el-card>
        <el-empty v-else description="选择左侧批次查看任务明细、失败重跑与批量下载" />
      </el-col>
    </el-row>

    <el-dialog v-model="dlDialog" title="批量下载清单（MinIO 直链）" width="560px">
      <div v-if="manifest">
        <p style="margin-top: 0; font-size: 13px; color: #4b5563">共 {{ manifest.count }} 条已完成成片：</p>
        <el-table :data="manifest.files" size="small">
          <el-table-column prop="filename" label="文件名" min-width="220" />
          <el-table-column prop="duration_sec" label="时长(s)" width="80" />
          <el-table-column label="直链" width="80">
            <template #default="{ row }">
              <a :href="row.download_url" target="_blank" rel="noopener">下载</a>
            </template>
          </el-table-column>
        </el-table>
      </div>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { onMounted, reactive, ref } from "vue";
import { ElMessage } from "element-plus";
import { apiRequest } from "../api/client";

const submitting = ref(false);
const retrying = ref(false);
const batches = ref<any[]>([]);
const detail = ref<any | null>(null);
const dlDialog = ref(false);
const manifest = ref<any | null>(null);

const batchForm = reactive({
  name: "膝盖贴-同音轨多画面并发批次",
  batch_type: "lipsync_multi_scene",
  count: 4,
  color_filter: "warm_clean",
  background_prompt: "明亮家居客厅背景，柔和自然光",
  product_replace_prompt: "替换为新版蓝盒包装 + 右上角限时贴片",
  simulate_one_failure: true,
});

async function loadBatches() {
  batches.value = await apiRequest<any[]>("/batches");
  if (!detail.value && batches.value.length > 0) {
    await selectBatch(batches.value[0]);
  }
}

async function selectBatch(row: any | null) {
  if (!row) return;
  detail.value = await apiRequest<any>(`/batches/${row.id}`);
}

async function submitBatch() {
  submitting.value = true;
  try {
    const specs = Array.from({ length: batchForm.count }, (_, idx) => ({
      variant_index: idx + 1,
      avatar_scene: `底板场景-${idx + 1}`,
      duration_sec: 120 + idx * 8,
      simulate_fail_once: batchForm.simulate_one_failure && idx === 0,
    }));
    const created = await apiRequest<any>("/batches", {
      method: "POST",
      body: JSON.stringify({
        name: batchForm.name,
        batch_type: batchForm.batch_type,
        job_specs: specs,
        postprocess: {
          transcode_h264_9_16: true,
          color_filter: batchForm.color_filter,
          background_prompt: batchForm.background_prompt,
          product_replace_prompt: batchForm.product_replace_prompt,
        },
      }),
    });
    ElMessage.success("批次已执行完成");
    detail.value = created;
    await loadBatches();
  } catch (err: any) {
    ElMessage.error(err?.detail || "发起批次失败");
  } finally {
    submitting.value = false;
  }
}

async function retryFailed() {
  if (!detail.value) return;
  retrying.value = true;
  try {
    detail.value = await apiRequest<any>(`/batches/${detail.value.id}/retry-failed`, { method: "POST" });
    ElMessage.success(`已一键重跑 ${detail.value.retried_count} 条失败任务`);
    await loadBatches();
  } catch (err: any) {
    ElMessage.error(err?.detail || "重跑失败");
  } finally {
    retrying.value = false;
  }
}

async function openDownloadManifest() {
  if (!detail.value) return;
  manifest.value = await apiRequest<any>(`/batches/${detail.value.id}/download-manifest`);
  dlDialog.value = true;
}

onMounted(loadBatches);
</script>

<style scoped>
.head-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
}
.action-bar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-top: 6px;
}
</style>
