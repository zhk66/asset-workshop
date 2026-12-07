<template>
  <div>
    <el-alert
      type="info"
      show-icon
      :closable="false"
      title="产线 A：单剪 / 480p 短片池（按「派单运营」物理强隔离 · 口型同步普通话 · 每日 30 条 AI 额度熔断）"
      description="先选定派单运营，再通过「通道 1：系统内 480p 一键生成（5/10/15/20/25s，≤1.5元/15s）」或「通道 2：外部上传」归入该运营专属池。"
      style="margin-bottom: 14px"
    />

    <div class="toolbar">
      <div style="display: flex; gap: 10px; align-items: center; flex-wrap: wrap">
        <span class="lbl">锁定派单运营：</span>
        <el-select v-model="selectedOperatorId" placeholder="必选：选对应派单运营" style="width: 190px" @change="loadPool">
          <el-option v-for="op in operators" :key="op.id" :label="`${op.display_name} (${op.username})`" :value="op.id" />
        </el-select>
        <el-input v-model="productName" placeholder="产品名（如：冰冰瘦）" style="width: 180px" clearable @change="loadPool" />
        <el-button @click="loadPool">刷新池内素材</el-button>
      </div>
      <div style="display: flex; gap: 8px; align-items: center">
        <el-tag :type="quota.remaining <= 3 ? 'danger' : 'warning'" size="small">
          今日 AI 额度：已用 {{ quota.used_today }} / {{ quota.daily_limit }} 条
        </el-tag>
        <el-tag type="primary" size="small">当前运营池素材：{{ poolClips.length }} 条</el-tag>
      </div>
    </div>

    <el-row :gutter="14" style="margin-bottom: 14px">
      <!-- 通道 1：系统内 480p 一键生成 -->
      <el-col :span="12">
        <el-card shadow="never">
          <template #header>
            <div class="head-row">
              <strong>通道 1：系统内按提示词一键生成 480p 短片（口型同步 · 普通话）</strong>
              <el-tag size="small" type="success">预估成本 ≤ ¥{{ ((genForm.duration_bucket / 15) * 1.5).toFixed(1) }}</el-tag>
            </div>
          </template>
          <el-form :model="genForm" label-width="86px" size="small">
            <el-row :gutter="10">
              <el-col :span="14">
                <el-form-item label="时长档位">
                  <el-radio-group v-model="genForm.duration_bucket">
                    <el-radio-button :value="5">5s</el-radio-button>
                    <el-radio-button :value="10">10s</el-radio-button>
                    <el-radio-button :value="15">15s内</el-radio-button>
                    <el-radio-button :value="20">20s</el-radio-button>
                    <el-radio-button :value="25">25s</el-radio-button>
                  </el-radio-group>
                </el-form-item>
              </el-col>
              <el-col :span="10">
                <el-form-item label="所属产品" required>
                  <el-input v-model="genForm.product_name" placeholder="与分单项目一致" />
                </el-form-item>
              </el-col>
            </el-row>
            <el-form-item label="分单提示词" required>
              <el-input
                v-model="genForm.prompt"
                type="textarea"
                :rows="3"
                placeholder="粘贴运营分单表里的反推提示词（自动按 480p 9:16 口型同步/普通话/防走形规范生成入池）"
              />
            </el-form-item>
            <el-button type="primary" :loading="generating" :disabled="!selectedOperatorId" @click="runGenerate420p">
              一键生成 480p 入该运营池
            </el-button>
          </el-form>
        </el-card>
      </el-col>

      <!-- 通道 2：外部生成的 15s-30s 短片 / 数字人口播上传入池 -->
      <el-col :span="12">
        <el-card shadow="never">
          <template #header>
            <strong>通道 2：外部制作短片 / 数字人口播批量上传入池</strong>
          </template>
          <el-form :model="upForm" label-width="86px" size="small">
            <el-row :gutter="10">
              <el-col :span="12">
                <el-form-item label="素材类型">
                  <el-radio-group v-model="upForm.clip_kind">
                    <el-radio-button value="short_clip">15s–30s短片</el-radio-button>
                    <el-radio-button value="digital_human">数字人口播</el-radio-button>
                  </el-radio-group>
                </el-form-item>
              </el-col>
              <el-col :span="12">
                <el-form-item label="所属产品" required>
                  <el-input v-model="upForm.product_name" placeholder="如：冰冰瘦" />
                </el-form-item>
              </el-col>
            </el-row>
            <el-form-item label="时长档位">
              <el-select v-model="upForm.duration_bucket" style="width: 100%">
                <el-option :value="15" label="15 秒档" />
                <el-option :value="20" label="20 秒档" />
                <el-option :value="25" label="25 秒档" />
                <el-option :value="30" label="30 秒档" />
                <el-option :value="60" label="约 60 秒（数字人口播）" />
                <el-option :value="80" label="约 80 秒（最长数字人口播）" />
              </el-select>
            </el-form-item>
            <el-form-item label="选择视频">
              <input type="file" accept="video/*" multiple @change="onSelectUploadFiles" />
              <span style="font-size: 12px; color: #64748b; margin-left: 8px">支持一次多选批量上传</span>
            </el-form-item>
            <el-button type="success" :loading="uploading" :disabled="!selectedOperatorId || !uploadFiles.length" @click="runUploadToPool">
              上传 {{ uploadFiles.length || "" }} 条至该运营专属池
            </el-button>
          </el-form>
        </el-card>
      </el-col>
    </el-row>

    <el-table :data="poolClips" stripe size="small">
      <el-table-column prop="id" label="ID" width="60" />
      <el-table-column prop="title" label="短片标题" min-width="200" show-overflow-tooltip />
      <el-table-column prop="product_name" label="产品" width="120" />
      <el-table-column label="类型" width="105">
        <template #default="{ row }">
          <el-tag size="small" :type="row.clip_kind === 'digital_human' ? 'warning' : 'primary'">
            {{ row.clip_kind === "digital_human" ? "数字人口播" : "15-30s短片" }}
          </el-tag>
        </template>
      </el-table-column>
      <el-table-column label="实测时长" width="85">
        <template #default="{ row }">{{ row.duration_sec ? `${row.duration_sec}s` : "-" }}</template>
      </el-table-column>
      <el-table-column prop="pool_operator_name" label="归属派单运营" width="110" />
      <el-table-column label="操作" width="130">
        <template #default="{ row }">
          <el-button link type="primary" size="small" @click="previewUrl = row.preview_url; previewDialog = true">预览</el-button>
          <a :href="row.download_url" download class="dl-link">下载</a>
        </template>
      </el-table-column>
    </el-table>

    <el-dialog v-model="previewDialog" title="短片在线预览" width="560px" @closed="previewUrl = ''">
      <video v-if="previewUrl" :src="previewUrl" controls style="width: 100%; max-height: 440px; background: #000" />
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { onMounted, reactive, ref } from "vue";
import { ElMessage } from "element-plus";
import { apiRequest } from "../api/client";

const operators = ref<any[]>([]);
const selectedOperatorId = ref<number | null>(null);
const productName = ref("");
const poolClips = ref<any[]>([]);
const quota = reactive({ used_today: 0, daily_limit: 30, remaining: 30 });

const generating = ref(false);
const genForm = reactive({
  product_name: "",
  duration_bucket: 15 as 5 | 10 | 15 | 20 | 25,
  prompt: "",
});

const uploading = ref(false);
const uploadFiles = ref<File[]>([]);
const upForm = reactive({
  product_name: "",
  clip_kind: "short_clip" as "short_clip" | "digital_human",
  duration_bucket: 15 as 5 | 10 | 15 | 20 | 25 | 30 | 60 | 80,
});

const previewDialog = ref(false);
const previewUrl = ref("");

async function loadQuota() {
  try {
    const q = await apiRequest<any>("/studio/quota");
    quota.used_today = q.used_today || 0;
    quota.daily_limit = q.daily_limit || 30;
    quota.remaining = q.remaining ?? 30;
  } catch {
    // ignore
  }
}

async function loadOperators() {
  operators.value = await apiRequest<any[]>("/studio/operators");
  await loadQuota();
  if (!selectedOperatorId.value && operators.value.length) {
    selectedOperatorId.value = operators.value[0].id;
    await loadPool();
  }
}

async function loadPool() {
  if (!selectedOperatorId.value) return;
  const q = new URLSearchParams({ operator_id: String(selectedOperatorId.value) });
  if (productName.value.trim()) q.set("product_name", productName.value.trim());
  poolClips.value = await apiRequest<any[]>(`/studio/pool?${q.toString()}`);
}

async function runGenerate420p() {
  const prod = genForm.product_name.trim() || productName.value.trim();
  if (!selectedOperatorId.value || !prod || !genForm.prompt.trim()) {
    ElMessage.warning("请选运营、填产品名与分单提示词");
    return;
  }
  generating.value = true;
  try {
    const created = await apiRequest<any>("/studio/pool/generate-480p", {
      method: "POST",
      body: JSON.stringify({
        operator_id: selectedOperatorId.value,
        product_name: prod,
        duration_bucket: genForm.duration_bucket,
        prompt: genForm.prompt,
      }),
    });
    ElMessage.success(`已生成 480p 短片 #${created.id}（${created.duration_sec}s）归入该运营池`);
    genForm.prompt = "";
    await Promise.all([loadPool(), loadQuota()]);
  } catch (err: any) {
    ElMessage.error(err?.detail || "生成失败");
  } finally {
    generating.value = false;
  }
}

function onSelectUploadFiles(e: Event) {
  uploadFiles.value = Array.from((e.target as HTMLInputElement).files || []);
}

async function runUploadToPool() {
  const prod = upForm.product_name.trim() || productName.value.trim();
  if (!selectedOperatorId.value || !prod || !uploadFiles.value.length) {
    ElMessage.warning("请选派单运营、填产品名并选择视频文件");
    return;
  }
  uploading.value = true;
  try {
    for (const f of uploadFiles.value) {
      const up = await apiRequest<any>("/assets/upload-url", {
        method: "POST",
        body: JSON.stringify({ filename: f.name, asset_type: "raw_clip", content_type: f.type || "video/mp4" }),
      });
      const put = await fetch(up.upload_url, { method: "PUT", headers: { "Content-Type": f.type || "video/mp4" }, body: f });
      if (!put.ok) throw new Error(`上传 ${f.name} 失败`);
      await apiRequest("/studio/pool/upload-register", {
        method: "POST",
        body: JSON.stringify({
          operator_id: selectedOperatorId.value,
          product_name: prod,
          title: f.name.replace(/\.[^/.]+$/, ""),
          object_key: up.object_key,
          clip_kind: upForm.clip_kind,
          duration_bucket: upForm.duration_bucket,
          file_size_bytes: f.size,
        }),
      });
    }
    ElMessage.success(`已批量上传 ${uploadFiles.value.length} 条至该运营专属池`);
    uploadFiles.value = [];
    await loadPool();
  } catch (err: any) {
    ElMessage.error(err?.detail || err?.message || "上传失败");
  } finally {
    uploading.value = false;
  }
}

onMounted(() => loadOperators());
defineExpose({ reload: loadPool });
</script>

<style scoped>
.lbl {
  font-size: 13px;
  font-weight: 600;
  color: #334155;
}
.head-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
}
.dl-link {
  margin-left: 8px;
  color: #2563eb;
  font-size: 12px;
  text-decoration: none;
}
</style>
