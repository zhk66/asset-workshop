<template>
  <el-tabs v-model="activeTab" type="border-card">
    <el-tab-pane label="素材库 & 在线预览" name="assets">
      <div class="toolbar">
        <el-input v-model="keyword" placeholder="搜索素材标题" style="width: 240px" clearable @change="loadAssets" />
        <el-button type="primary" @click="uploadDialog = true">登记 / 上传素材</el-button>
      </div>

      <el-table :data="assets" stripe>
        <el-table-column prop="id" label="ID" width="65" />
        <el-table-column prop="title" label="素材标题" min-width="180" />
        <el-table-column prop="asset_type" label="类型" width="120" />
        <el-table-column prop="category" label="品类" width="90" />
        <el-table-column prop="slot_hint" label="槽位" width="70" />
        <el-table-column label="并发锁占用" width="110">
          <template #default="{ row }">
            <el-tag :type="row.active_claims >= row.max_concurrent_claims ? 'danger' : 'info'" size="small">
              {{ row.active_claims }} / {{ row.max_concurrent_claims }} 人
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="usage_count" label="使用次" width="75" />
        <el-table-column label="操作" width="380">
          <template #default="{ row }">
            <el-button link type="primary" @click="previewAsset(row.id)">预览</el-button>
            <el-button link type="warning" @click="runBreakdown(row)">AI拆解</el-button>
            <el-button link type="info" @click="openClipModal(row)">截片段</el-button>
            <el-button link type="primary" @click="openBgmExtractModal(row)">抽BGM</el-button>
            <el-button link type="success" @click="openTaskModal(row)">派单</el-button>
          </template>
        </el-table-column>
      </el-table>
    </el-tab-pane>

    <el-tab-pane label="爆款拆解 & 知识库" name="breakdown">
      <ViralBreakdownTab ref="breakdownRef" :focus-asset-id="focusAssetId" />
    </el-tab-pane>

    <el-tab-pane label="Prompt 脚本 & 违禁词风控台" name="scripts">
      <ScriptRiskStudioTab :frameworks="frameworks" />
    </el-tab-pane>

    <el-tab-pane label="并发批产 & 失败重跑台" name="batches">
      <BatchProductionTab />
    </el-tab-pane>

    <el-tab-pane label="A–G 八套参考框架" name="frameworks">
      <el-table :data="frameworks" stripe>
        <el-table-column prop="category" label="品类" width="100" />
        <el-table-column prop="name" label="框架名称" width="140" />
        <el-table-column label="01 / A" width="110"><template #default="{ row }">{{ row.slots_definition["01"] }}</template></el-table-column>
        <el-table-column label="02 / B" width="110"><template #default="{ row }">{{ row.slots_definition["02"] }}</template></el-table-column>
        <el-table-column label="03 / C" width="110"><template #default="{ row }">{{ row.slots_definition["03"] }}</template></el-table-column>
        <el-table-column label="04 / D" width="110"><template #default="{ row }">{{ row.slots_definition["04"] }}</template></el-table-column>
        <el-table-column label="05 / E" width="110"><template #default="{ row }">{{ row.slots_definition["05"] }}</template></el-table-column>
        <el-table-column label="06 / F" width="110"><template #default="{ row }">{{ row.slots_definition["06"] }}</template></el-table-column>
        <el-table-column label="07 / G" width="110"><template #default="{ row }">{{ row.slots_definition["07"] }}</template></el-table-column>
      </el-table>
    </el-tab-pane>

    <el-tab-pane label="腾讯广告实时拒审 & 消耗看板" name="ads">
      <TencentAdsMonitorTab />
    </el-tab-pane>
  </el-tabs>

  <!-- MP4 截取 15-30s 片段弹窗 -->
  <el-dialog v-model="clipDialog" title="FFmpeg 截取候选片段（建议 15s–30s）" width="440px">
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
      <el-button type="primary" :loading="mediaBusy" @click="submitClip">开始截取并入库</el-button>
    </template>
  </el-dialog>

  <!-- MP4 提取纯音频入 BGM 库弹窗 -->
  <el-dialog v-model="bgmDialog" title="从 MP4 提取纯音频入 BGM 库" width="440px">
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
      <el-form-item label="情绪风格"><el-input v-model="bgmForm.mood" placeholder="如：温和信任 / 紧凑抓人" /></el-form-item>
    </el-form>
    <template #footer>
      <el-button @click="bgmDialog = false">取消</el-button>
      <el-button type="primary" :loading="mediaBusy" @click="submitExtractBgm">提取并入库</el-button>
    </template>
  </el-dialog>

  <!-- 登记素材弹窗 -->
  <el-dialog v-model="uploadDialog" title="上传素材至 MinIO（直传不经过后端）" width="480px">
    <el-form :model="newAsset" label-width="95px">
      <el-form-item label="素材标题"><el-input v-model="newAsset.title" /></el-form-item>
      <el-form-item label="素材类型">
        <el-select v-model="newAsset.asset_type" style="width: 100%">
          <el-option label="外部爆款参考" value="external_viral" />
          <el-option label="混剪候选片段 (15-30s)" value="raw_clip" />
          <el-option label="数字人口播底板" value="avatar_base" />
          <el-option label="成片" value="finished" />
        </el-select>
      </el-form-item>
      <el-form-item label="品类"><el-input v-model="newAsset.category" placeholder="如：大健康 / 快消品" /></el-form-item>
      <el-form-item label="时长(秒)"><el-input-number v-model="newAsset.duration_sec" :min="5" :max="600" style="width: 100%" /></el-form-item>
      <el-form-item label="建议槽位">
        <el-select v-model="newAsset.slot_hint" clearable style="width: 100%">
          <el-option v-for="s in ['01','02','03','04','05','06','07']" :key="s" :label="`${s} 号位`" :value="s" />
        </el-select>
      </el-form-item>
      <el-form-item label="视频文件">
        <input type="file" accept="video/*" @change="onFileSelect" />
      </el-form-item>
    </el-form>
    <template #footer>
      <el-button @click="uploadDialog = false">取消</el-button>
      <el-button type="primary" :loading="uploading" @click="submitAsset">上传并入库</el-button>
    </template>
  </el-dialog>

  <!-- 派单弹窗 -->
  <el-dialog v-model="taskDialog" title="发布剪辑任务" width="460px">
    <el-form :model="newTask" label-width="90px">
      <el-form-item label="任务标题"><el-input v-model="newTask.title" /></el-form-item>
      <el-form-item label="派发模式">
        <el-radio-group v-model="newTask.task_mode">
          <el-radio value="open">开放任务池（剪辑抢单）</el-radio>
          <el-radio value="assigned">指派指定剪辑</el-radio>
        </el-radio-group>
      </el-form-item>
      <el-form-item v-if="newTask.task_mode === 'assigned'" label="指派给">
        <el-select v-model="newTask.assigned_to" style="width: 100%">
          <el-option v-for="e in editors" :key="e.id" :label="e.display_name" :value="e.id" />
        </el-select>
      </el-form-item>
      <el-form-item label="制作要求"><el-input v-model="newTask.description" type="textarea" rows="3" /></el-form-item>
    </el-form>
    <template #footer>
      <el-button @click="taskDialog = false">取消</el-button>
      <el-button type="primary" @click="submitTask">确认发布</el-button>
    </template>
  </el-dialog>

  <!-- 在线预览弹窗 -->
  <el-dialog v-model="previewDialog" title="素材在线流式预览（无需下载）" width="640px" @closed="previewUrl = ''">
    <video v-if="previewUrl" :src="previewUrl" controls style="width: 100%; max-height: 460px; background: #000" />
  </el-dialog>
</template>

<script setup lang="ts">
import { onMounted, reactive, ref } from "vue";
import { ElMessage } from "element-plus";
import { apiRequest } from "../api/client";
import type { UserInfo } from "../stores/auth";
import ViralBreakdownTab from "../components/ViralBreakdownTab.vue";
import ScriptRiskStudioTab from "../components/ScriptRiskStudioTab.vue";
import BatchProductionTab from "../components/BatchProductionTab.vue";
import TencentAdsMonitorTab from "../components/TencentAdsMonitorTab.vue";

const activeTab = ref("assets");
const keyword = ref("");
const assets = ref<any[]>([]);
const frameworks = ref<any[]>([]);
const editors = ref<UserInfo[]>([]);
const focusAssetId = ref<number | null>(null);
const breakdownRef = ref<InstanceType<typeof ViralBreakdownTab> | null>(null);

const uploadDialog = ref(false);
const uploading = ref(false);
const selectedFile = ref<File | null>(null);
const newAsset = reactive({
  title: "",
  asset_type: "external_viral",
  category: "大健康",
  slot_hint: "01",
  duration_sec: 126,
});

const taskDialog = ref(false);
const newTask = reactive({
  title: "",
  asset_id: 0,
  task_mode: "open",
  assigned_to: null as number | null,
  description: "",
});

const previewDialog = ref(false);
const previewUrl = ref("");

const mediaBusy = ref(false);
const clipDialog = ref(false);
const clipForm = reactive({ source_asset_id: 0, title: "", start_sec: 0, end_sec: 20, slot_hint: "01" });
const bgmDialog = ref(false);
const bgmForm = reactive({ source_asset_id: 0, title: "", video_type: "痛点养护", mood: "温和信任" });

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
    ElMessage.success(`截取成功（时长 ${res.duration_sec}s），已入库为候选片段`);
    clipDialog.value = false;
    await loadAssets();
  } catch (err: any) {
    ElMessage.error(err?.detail || "截取失败");
  } finally {
    mediaBusy.value = false;
  }
}

function openBgmExtractModal(asset: any) {
  bgmForm.source_asset_id = asset.id;
  bgmForm.title = `${asset.title}-提取BGM`;
  bgmDialog.value = true;
}

async function submitExtractBgm() {
  mediaBusy.value = true;
  try {
    const res = await apiRequest<any>("/media/extract-bgm", { method: "POST", body: JSON.stringify(bgmForm) });
    ElMessage.success(`音频提取成功（${res.duration_sec}s），已加入 BGM 库`);
    bgmDialog.value = false;
  } catch (err: any) {
    ElMessage.error(err?.detail || "提取失败");
  } finally {
    mediaBusy.value = false;
  }
}

function onFileSelect(e: Event) {
  const input = e.target as HTMLInputElement;
  selectedFile.value = input.files?.[0] || null;
  if (selectedFile.value && !newAsset.title) {
    newAsset.title = selectedFile.value.name.replace(/\.[^/.]+$/, "");
  }
}

async function loadAssets() {
  const q = keyword.value ? `?keyword=${encodeURIComponent(keyword.value)}` : "";
  const res = await apiRequest<{ items: any[] }>(`/assets${q}`);
  assets.value = res.items;
}

async function loadInit() {
  const [fw, u] = await Promise.all([
    apiRequest<any[]>("/frameworks"),
    apiRequest<UserInfo[]>("/users"),
  ]);
  frameworks.value = fw;
  editors.value = u.filter((item) => item.role === "editor");
  await loadAssets();
}

async function submitAsset() {
  if (!newAsset.title) {
    ElMessage.warning("请填写素材标题");
    return;
  }
  uploading.value = true;
  try {
    const filename = selectedFile.value?.name || `${newAsset.title}.mp4`;
    const presign = await apiRequest<{ object_key: string; upload_url: string }>("/assets/upload-url", {
      method: "POST",
      body: JSON.stringify({
        filename,
        asset_type: newAsset.asset_type,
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
        throw { detail: `视频直传存储失败 (HTTP ${putRes.status})` };
      }
    }
    await apiRequest("/assets", {
      method: "POST",
      body: JSON.stringify({
        ...newAsset,
        object_key: presign.object_key,
        file_size_bytes: selectedFile.value?.size || 0,
      }),
    });
    ElMessage.success("素材入库成功");
    uploadDialog.value = false;
    newAsset.title = "";
    selectedFile.value = null;
    await loadAssets();
  } catch (err: any) {
    ElMessage.error(err?.detail || "上传失败");
  } finally {
    uploading.value = false;
  }
}

async function previewAsset(assetId: number) {
  const res = await apiRequest<{ preview_url: string }>(`/assets/${assetId}/preview-url`);
  previewUrl.value = res.preview_url;
  previewDialog.value = true;
}

async function runBreakdown(asset: any) {
  try {
    const res = await apiRequest<any>(`/analyses/${asset.id}/run`, { method: "POST" });
    ElMessage.success(res.reused_from_cache ? "命中知识库缓存（0 算力复用）" : "爆款 7 段拆解完成并已入库");
    focusAssetId.value = asset.id;
    activeTab.value = "breakdown";
    await breakdownRef.value?.reload();
  } catch (err: any) {
    ElMessage.error(err?.detail || "拆解失败");
  }
}

function openTaskModal(asset: any) {
  newTask.asset_id = asset.id;
  newTask.title = `复刻制作 - ${asset.title}`;
  newTask.description = "";
  taskDialog.value = true;
}

async function submitTask() {
  try {
    await apiRequest("/tasks", {
      method: "POST",
      body: JSON.stringify(newTask),
    });
    ElMessage.success("任务已发布");
    taskDialog.value = false;
  } catch (err: any) {
    ElMessage.error(err?.detail || "发布失败");
  }
}

onMounted(loadInit);
</script>

<style scoped>
.toolbar {
  display: flex;
  justify-content: space-between;
  margin-bottom: 14px;
}
</style>
