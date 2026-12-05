<template>
  <div>
    <el-alert
      title="剪辑专属工作台（支持领单/抢单 + 自主上传整理与自主混剪制作）"
      type="success"
      description="并发幂等锁保护已开启（同一源素材最多 2 人同时制作）；同时可直接自主整理片段、提取 BGM 或发起自己的 A–G 混剪批次。运营投放/拒审数据已严格隔离。"
      show-icon
      :closable="false"
      style="margin-bottom: 16px"
    />

    <el-tabs v-model="tab" type="border-card" @tab-change="onTabChange">
      <el-tab-pane label="开放任务大厅（抢单 · 星级高置顶）" name="open_pool">
        <el-table :data="tasks" stripe>
          <el-table-column label="紧急度" width="115">
            <template #default="{ row }">
              <el-tag :type="row.priority_stars >= 5 ? 'danger' : row.priority_stars >= 4 ? 'warning' : 'info'" size="small">
                {{ "★".repeat(row.priority_stars || 3) }} ({{ row.priority_stars || 3 }}星)
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column label="模式" width="85">
            <template #default="{ row }">
              <el-tag size="small" :type="row.production_mode === 'generate' ? 'primary' : 'success'">
                {{ row.production_mode === "generate" ? "AI生成" : "混剪" }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column prop="title" label="任务标题" min-width="180" />
          <el-table-column prop="asset_title" label="复刻目标视频" min-width="160" />
          <el-table-column label="并发锁占用" width="115">
            <template #default="{ row }">
              <el-tag :type="row.active_asset_claims >= row.max_asset_claims ? 'danger' : 'success'" size="small">
                {{ row.active_asset_claims }} / {{ row.max_asset_claims }} 人
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column label="操作" width="250">
            <template #default="{ row }">
              <el-button link type="primary" @click="previewAsset(row.asset_id)">看目标片</el-button>
              <el-button v-if="row.generated_prompts?.length" link type="warning" @click="openTaskPrompts(row)">
                提示词({{ row.generated_prompts.length }})
              </el-button>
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
          <el-table-column label="紧急度" width="110">
            <template #default="{ row }">
              <el-tag :type="row.priority_stars >= 5 ? 'danger' : row.priority_stars >= 4 ? 'warning' : 'info'" size="small">
                {{ "★".repeat(row.priority_stars || 3) }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column prop="title" label="任务标题" min-width="170" />
          <el-table-column prop="asset_title" label="复刻目标视频" min-width="150" />
          <el-table-column prop="output_asset_title" label="已交成片" min-width="140" show-overflow-tooltip />
          <el-table-column prop="status" label="状态" width="95" />
          <el-table-column label="操作" width="370">
            <template #default="{ row }">
              <el-button link type="primary" @click="previewAsset(row.asset_id)">看目标片</el-button>
              <el-button v-if="row.generated_prompts?.length" link type="warning" @click="openTaskPrompts(row)">
                提示词({{ row.generated_prompts.length }})
              </el-button>
              <el-button v-if="row.output_asset_id" link type="success" @click="previewAsset(row.output_asset_id)">看成片</el-button>
              <el-button v-if="row.status === 'open'" size="small" type="primary" @click="claimTask(row.id)">
                确认接单
              </el-button>
              <el-button v-if="row.status === 'in_progress'" size="small" type="success" @click="openSubmitOutput(row)">
                上传成片提交
              </el-button>
              <el-button v-if="row.status === 'in_progress'" size="small" type="warning" @click="releaseTask(row.id, false)">
                释放名额
              </el-button>
            </template>
          </el-table-column>
        </el-table>
      </el-tab-pane>

      <el-tab-pane label="爆款复刻 & 提示词批量生成" name="replicate">
        <EditorReplicationTab />
      </el-tab-pane>

      <el-tab-pane label="素材整理 & 自主上传/截片段" name="my_assets">
        <div class="toolbar">
          <el-input v-model="assetKeyword" placeholder="搜索素材标题" style="width: 240px" clearable @change="loadAssets" />
          <el-button type="primary" @click="uploadDialog = true">自主上传片段 / 成片</el-button>
        </div>

        <el-table :data="assets" stripe>
          <el-table-column prop="id" label="ID" width="65" />
          <el-table-column prop="title" label="素材标题" min-width="190" />
          <el-table-column prop="asset_type" label="类型" width="120" />
          <el-table-column prop="slot_hint" label="槽位" width="75" />
          <el-table-column prop="duration_sec" label="时长(s)" width="85" />
          <el-table-column label="操作" width="240">
            <template #default="{ row }">
              <el-button link type="primary" @click="previewAsset(row.id)">预览</el-button>
              <el-button link type="info" @click="openClipModal(row)">截片段</el-button>
              <el-button link type="success" @click="openBgmModal(row)">抽BGM</el-button>
            </template>
          </el-table-column>
        </el-table>
      </el-tab-pane>

      <el-tab-pane label="自主混剪制作台（无需抢单）" name="self_produce">
        <BatchProductionTab />
      </el-tab-pane>

      <el-tab-pane label="Agent 工作流画布" name="workflow_canvas">
        <WorkflowCanvasTab />
      </el-tab-pane>
    </el-tabs>

    <!-- 剪辑自主上传素材/成片弹窗 -->
    <el-dialog v-model="uploadDialog" title="自主上传素材或成片（直传 MinIO）" width="460px">
      <el-form :model="newAsset" label-width="90px">
        <el-form-item label="标题"><el-input v-model="newAsset.title" /></el-form-item>
        <el-form-item label="所属产品"><el-input v-model="newAsset.product_name" placeholder="同产品混剪校验必填，如：草本热敷贴" /></el-form-item>
        <el-form-item label="素材类型">
          <el-select v-model="newAsset.asset_type" style="width: 100%">
            <el-option label="自主制作成片" value="finished" />
            <el-option label="混剪候选片段 (15-30s)" value="raw_clip" />
            <el-option label="数字人口播底板" value="avatar_base" />
          </el-select>
        </el-form-item>
        <el-form-item label="建议槽位">
          <el-select v-model="newAsset.slot_hint" clearable style="width: 100%">
            <el-option v-for="s in ['01','02','03','04','05','06','07']" :key="s" :label="`${s} 号位`" :value="s" />
          </el-select>
        </el-form-item>
        <el-form-item label="视频文件">
          <input type="file" accept="video/*" @change="onAssetFileSelect" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="uploadDialog = false">取消</el-button>
        <el-button type="primary" :loading="uploading" @click="submitSelfAsset">上传入库</el-button>
      </template>
    </el-dialog>

    <!-- MP4 截片段弹窗 -->
    <el-dialog v-model="clipDialog" title="FFmpeg 截取候选片段（建议 15s–30s）" width="430px">
      <el-form :model="clipForm" label-width="85px">
        <el-form-item label="片段标题"><el-input v-model="clipForm.title" /></el-form-item>
        <el-form-item label="起始秒"><el-input-number v-model="clipForm.start_sec" :min="0" :step="1" /></el-form-item>
        <el-form-item label="结束秒"><el-input-number v-model="clipForm.end_sec" :min="1" :step="1" /></el-form-item>
        <el-form-item label="建议槽位">
          <el-select v-model="clipForm.slot_hint" style="width: 100%">
            <el-option v-for="s in ['01','02','03','04','05','06','07']" :key="s" :label="`${s} 号位`" :value="s" />
          </el-select>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="clipDialog = false">取消</el-button>
        <el-button type="primary" :loading="mediaBusy" @click="submitClip">截取入库</el-button>
      </template>
    </el-dialog>

    <!-- MP4 抽 BGM 弹窗 -->
    <el-dialog v-model="bgmDialog" title="从 MP4 提取纯音频入 BGM 库" width="430px">
      <el-form :model="bgmForm" label-width="85px">
        <el-form-item label="BGM 名称"><el-input v-model="bgmForm.title" /></el-form-item>
        <el-form-item label="适用类型">
          <el-select v-model="bgmForm.video_type" style="width: 100%">
            <el-option label="痛点养护" value="痛点养护" />
            <el-option label="效果反差" value="效果反差" />
            <el-option label="避坑科普" value="避坑科普" />
            <el-option label="场景代入" value="场景代入" />
            <el-option label="福利驱动" value="福利驱动" />
          </el-select>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="bgmDialog = false">取消</el-button>
        <el-button type="primary" :loading="mediaBusy" @click="submitExtractBgm">提取入库</el-button>
      </template>
    </el-dialog>

    <!-- 剪辑上传成片并提交任务弹窗 -->
    <el-dialog v-model="submitDialog" title="上传剪辑成片并提交任务（直传 MinIO）" width="460px">
      <el-form :model="submitForm" label-width="85px">
        <el-form-item label="成片标题"><el-input v-model="submitForm.title" /></el-form-item>
        <el-form-item label="成片视频">
          <input type="file" accept="video/*" @change="onFileSelect" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="submitDialog = false">取消</el-button>
        <el-button type="primary" :loading="uploading" @click="doSubmitOutput">上传并提交完成</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="previewDialog" title="视频在线流式预览（无需下载）" width="640px" @closed="previewUrl = ''">
      <video v-if="previewUrl" :src="previewUrl" controls style="width: 100%; max-height: 460px; background: #000" />
    </el-dialog>

    <!-- 查看任务自动生成的提示词 -->
    <el-dialog v-model="promptsDialog" :title="`复刻任务提示词 · ${promptTaskTitle}`" width="680px">
      <div v-for="p in taskPrompts" :key="p.id" style="border: 1px solid #e5e7eb; border-radius: 6px; padding: 10px; margin-bottom: 10px">
        <div style="display: flex; justify-content: space-between; margin-bottom: 6px">
          <div>
            <el-tag size="small">{{ p.granularity_label }}</el-tag>
            <strong style="margin-left: 6px">{{ p.scene_tag }}</strong>
          </div>
          <el-button link type="primary" size="small" @click="copyPromptText(p.prompt_text)">复制</el-button>
        </div>
        <div style="font-size: 13px; line-height: 1.6">{{ p.prompt_text }}</div>
      </div>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { onMounted, reactive, ref } from "vue";
import { ElMessage } from "element-plus";
import { apiRequest } from "../api/client";
import BatchProductionTab from "../components/BatchProductionTab.vue";
import EditorReplicationTab from "../components/EditorReplicationTab.vue";
import WorkflowCanvasTab from "../components/WorkflowCanvasTab.vue";

const tab = ref("open_pool");
const tasks = ref<any[]>([]);
const assets = ref<any[]>([]);
const assetKeyword = ref("");
const previewDialog = ref(false);
const previewUrl = ref("");

const promptsDialog = ref(false);
const promptTaskTitle = ref("");
const taskPrompts = ref<any[]>([]);

const submitDialog = ref(false);
const uploading = ref(false);
const selectedFile = ref<File | null>(null);
const submitForm = reactive({ task_id: 0, title: "" });

const uploadDialog = ref(false);
const assetFile = ref<File | null>(null);
const newAsset = reactive({ title: "", product_name: "", asset_type: "finished", slot_hint: "01" });

function openTaskPrompts(row: any) {
  promptTaskTitle.value = row.title;
  taskPrompts.value = row.generated_prompts || [];
  promptsDialog.value = true;
}

async function copyPromptText(text: string) {
  await navigator.clipboard.writeText(text);
  ElMessage.success("已复制提示词");
}

const mediaBusy = ref(false);
const clipDialog = ref(false);
const clipForm = reactive({ source_asset_id: 0, title: "", start_sec: 0, end_sec: 20, slot_hint: "01" });
const bgmDialog = ref(false);
const bgmForm = reactive({ source_asset_id: 0, title: "", video_type: "痛点养护" });

async function loadTasks() {
  if (tab.value !== "open_pool" && tab.value !== "mine") return;
  tasks.value = await apiRequest<any[]>(`/tasks?scope=${tab.value}`);
}

async function loadAssets() {
  const q = assetKeyword.value ? `?keyword=${encodeURIComponent(assetKeyword.value)}` : "";
  const res = await apiRequest<{ items: any[] }>(`/assets${q}`);
  assets.value = res.items;
}

async function onTabChange() {
  if (tab.value === "open_pool" || tab.value === "mine") {
    await loadTasks();
  } else if (tab.value === "my_assets") {
    await loadAssets();
  }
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

function openSubmitOutput(row: any) {
  submitForm.task_id = row.id;
  submitForm.title = `${row.title}-成片`;
  selectedFile.value = null;
  submitDialog.value = true;
}

function onFileSelect(e: Event) {
  const input = e.target as HTMLInputElement;
  selectedFile.value = input.files?.[0] || null;
}

function onAssetFileSelect(e: Event) {
  const input = e.target as HTMLInputElement;
  assetFile.value = input.files?.[0] || null;
  if (assetFile.value && !newAsset.title) {
    newAsset.title = assetFile.value.name.replace(/\.[^/.]+$/, "");
  }
}

async function submitSelfAsset() {
  if (!newAsset.title) {
    ElMessage.warning("请填写标题");
    return;
  }
  uploading.value = true;
  try {
    const filename = assetFile.value?.name || `${newAsset.title}.mp4`;
    const presign = await apiRequest<{ object_key: string; upload_url: string }>("/assets/upload-url", {
      method: "POST",
      body: JSON.stringify({
        filename,
        asset_type: newAsset.asset_type,
        content_type: assetFile.value?.type || "video/mp4",
      }),
    });
    if (assetFile.value) {
      const putRes = await fetch(presign.upload_url, {
        method: "PUT",
        headers: { "Content-Type": assetFile.value.type || "video/mp4" },
        body: assetFile.value,
      });
      if (!putRes.ok) throw { detail: `直传存储失败 (HTTP ${putRes.status})` };
    }
    await apiRequest("/assets", {
      method: "POST",
      body: JSON.stringify({
        ...newAsset,
        object_key: presign.object_key,
        file_size_bytes: assetFile.value?.size || 0,
      }),
    });
    ElMessage.success("自主上传入库成功");
    uploadDialog.value = false;
    newAsset.title = "";
    assetFile.value = null;
    await loadAssets();
  } catch (err: any) {
    ElMessage.error(err?.detail || "上传失败");
  } finally {
    uploading.value = false;
  }
}

function openClipModal(asset: any) {
  clipForm.source_asset_id = asset.id;
  clipForm.title = `${asset.title}-片段(0-20s)`;
  clipForm.start_sec = 0;
  clipForm.end_sec = 20;
  clipDialog.value = true;
}

async function submitClip() {
  mediaBusy.value = true;
  try {
    const res = await apiRequest<any>("/media/clip-segment", { method: "POST", body: JSON.stringify(clipForm) });
    ElMessage.success(`截取成功（${res.duration_sec}s）`);
    clipDialog.value = false;
    await loadAssets();
  } catch (err: any) {
    ElMessage.error(err?.detail || "截取失败");
  } finally {
    mediaBusy.value = false;
  }
}

function openBgmModal(asset: any) {
  bgmForm.source_asset_id = asset.id;
  bgmForm.title = `${asset.title}-提取BGM`;
  bgmDialog.value = true;
}

async function submitExtractBgm() {
  mediaBusy.value = true;
  try {
    const res = await apiRequest<any>("/media/extract-bgm", { method: "POST", body: JSON.stringify(bgmForm) });
    ElMessage.success(`提取成功（${res.duration_sec}s），已入库 BGM`);
    bgmDialog.value = false;
  } catch (err: any) {
    ElMessage.error(err?.detail || "提取失败");
  } finally {
    mediaBusy.value = false;
  }
}

async function doSubmitOutput() {
  if (!submitForm.title) {
    ElMessage.warning("请填写成片标题");
    return;
  }
  uploading.value = true;
  try {
    const filename = selectedFile.value?.name || `${submitForm.title}.mp4`;
    const presign = await apiRequest<{ object_key: string; upload_url: string }>("/assets/upload-url", {
      method: "POST",
      body: JSON.stringify({
        filename,
        asset_type: "finished",
        content_type: selectedFile.value?.type || "video/mp4",
      }),
    });
    if (selectedFile.value) {
      const putRes = await fetch(presign.upload_url, {
        method: "PUT",
        headers: { "Content-Type": selectedFile.value.type || "video/mp4" },
        body: selectedFile.value,
      });
      if (!putRes.ok) {
        throw { detail: `成片直传 MinIO 失败 (HTTP ${putRes.status})` };
      }
    }
    const createdAsset = await apiRequest<{ id: number }>("/assets", {
      method: "POST",
      body: JSON.stringify({
        title: submitForm.title,
        asset_type: "finished",
        object_key: presign.object_key,
        file_size_bytes: selectedFile.value?.size || 0,
      }),
    });
    await apiRequest(`/tasks/${submitForm.task_id}/submit-output`, {
      method: "POST",
      body: JSON.stringify({ output_asset_id: createdAsset.id }),
    });
    ElMessage.success("成片已上传绑定并提交任务，并发锁已自动释放");
    submitDialog.value = false;
    await loadTasks();
  } catch (err: any) {
    ElMessage.error(err?.detail || "提交失败");
  } finally {
    uploading.value = false;
  }
}

async function previewAsset(assetId: number) {
  const res = await apiRequest<{ preview_url: string }>(`/assets/${assetId}/preview-url`);
  previewUrl.value = res.preview_url;
  previewDialog.value = true;
}

onMounted(loadTasks);
</script>

<style scoped>
.toolbar {
  display: flex;
  justify-content: space-between;
  margin-bottom: 14px;
}
</style>
