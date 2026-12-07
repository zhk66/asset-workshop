<template>
  <div>
    <!-- Step 1: 上传/选爆款视频 + 截取 15s + 一键反推（替代 NovaTV） -->
    <el-card shadow="never" style="margin-bottom: 14px">
      <template #header>
        <div class="head-row">
          <strong>第 1 步：爆款视频截段反推提示词（替代 NovaTV · 自动锁定防穿帮/防走形 &amp; 全程不要字幕）</strong>
          <div style="display: flex; gap: 8px">
            <input ref="fileInputRef" type="file" accept="video/mp4,video/*" style="display: none" @change="quickUploadViral" />
            <el-button size="small" type="primary" plain :loading="uploading" @click="fileInputRef?.click()">
              上传新爆款视频
            </el-button>
            <el-button size="small" @click="loadBase">刷新列表</el-button>
          </div>
        </div>
      </template>

      <el-row :gutter="12" align="bottom">
        <el-col :span="9">
          <div class="field-label">选择爆款参考视频</div>
          <el-select v-model="revForm.source_asset_id" filterable placeholder="选择刚上传或库内爆款视频" style="width: 100%">
            <el-option
              v-for="a in viralAssets"
              :key="a.id"
              :label="`#${a.id} ${a.title} (${a.duration_sec ?? '?'}s)`"
              :value="a.id"
            />
          </el-select>
        </el-col>
        <el-col :span="3">
          <div class="field-label">起始秒</div>
          <el-input-number v-model="revForm.start_sec" :min="0" :step="1" style="width: 100%" />
        </el-col>
        <el-col :span="3">
          <div class="field-label">结束秒（默认15s）</div>
          <el-input-number v-model="revForm.end_sec" :min="1" :max="180" :step="1" style="width: 100%" />
        </el-col>
        <el-col :span="4">
          <div class="field-label">包装/单品统一称呼</div>
          <div style="display: flex; gap: 4px">
            <el-input v-model="revForm.packaging_noun" placeholder="药盒" />
            <el-input v-model="revForm.unit_noun" placeholder="胶囊" />
          </div>
        </el-col>
        <el-col :span="5">
          <el-button type="primary" style="width: 100%" :loading="reversing" :disabled="!revForm.source_asset_id" @click="runReverse">
            截段并一键反推提示词
          </el-button>
        </el-col>
      </el-row>

      <el-row :gutter="10" style="margin-top: 10px">
        <el-col :span="8">
          <div class="field-label">产品描述（必写要素）</div>
          <el-input v-model="revForm.product_desc" placeholder="如：长方盒外观、用法与核心卖点" />
        </el-col>
        <el-col :span="8">
          <div class="field-label">痛点设定（必写要素）</div>
          <el-input v-model="revForm.pain_point" placeholder="如：久坐腰酸/换季反复困扰" />
        </el-col>
        <el-col :span="8">
          <div class="field-label">环境设定（必写要素）</div>
          <el-input v-model="revForm.environment_setting" placeholder="如：明亮自然光居家客厅实景" />
        </el-col>
      </el-row>

      <el-row v-if="revResult" :gutter="14" style="margin-top: 14px">
        <el-col v-if="revResult.trimmed_preview_url" :span="7">
          <div class="field-label">已截取片段预览（{{ revResult.start_sec }}s–{{ revResult.end_sec }}s）</div>
          <video :src="revResult.trimmed_preview_url" controls style="width: 100%; max-height: 220px; background: #000; border-radius: 8px" />
        </el-col>
        <el-col :span="revResult.trimmed_preview_url ? 17 : 24">
          <div class="head-row" style="margin-bottom: 6px">
            <span class="field-label">反推原始提示词（可直接微调，引擎：{{ revResult.provider }}）</span>
            <el-button link type="primary" size="small" @click="copyText(basePrompt)">复制提示词</el-button>
          </div>
          <el-input v-model="basePrompt" type="textarea" :rows="7" />
        </el-col>
      </el-row>
    </el-card>

    <!-- Step 2: 选运营自己的私有产品库 -> 一键改词 + 批量差异化裂变 + 过公用禁忌库 -->
    <el-card shadow="never" style="margin-bottom: 14px">
      <template #header>
        <strong>第 2 步：按「我的私有产品库」一键改词 &amp; 差异化裂变（自动过公用去重合规禁忌库）</strong>
      </template>

      <el-row :gutter="12" align="bottom">
        <el-col :span="7">
          <div class="field-label">选择我的产品（仅本人可见）</div>
          <el-select v-model="adaptForm.product_id" filterable placeholder="请先在「我的产品库」添加产品" style="width: 100%">
            <el-option
              v-for="p in myProducts"
              :key="p.id"
              :label="`${p.name}（${p.primary_symptom || p.category}）`"
              :value="p.id"
            />
          </el-select>
        </el-col>
        <el-col :span="4">
          <div class="field-label">生成模式（先复刻再裂变）</div>
          <el-select v-model="adaptForm.mode" style="width: 100%">
            <el-option label="首次复刻（以原片为主）" value="faithful_first" />
            <el-option label="差异化裂变（自选改维度）" value="differentiated" />
          </el-select>
        </el-col>
        <el-col :span="3">
          <div class="field-label">数量</div>
          <el-input-number v-model="adaptForm.count" :min="1" :max="12" style="width: 100%" />
        </el-col>
        <el-col :span="7">
          <div class="field-label">运营自选改动维度（一般改文案）</div>
          <el-checkbox-group v-model="adaptForm.vary_dimensions" :disabled="adaptForm.mode === 'faithful_first'">
            <el-checkbox label="文案表达" value="文案表达" />
            <el-checkbox label="人物动作" value="人物动作" />
            <el-checkbox label="拍摄背景" value="拍摄背景" />
            <el-checkbox label="光线环境" value="光线环境" />
            <el-checkbox label="人物形象" value="人物形象" />
          </el-checkbox-group>
        </el-col>
        <el-col :span="4">
          <el-button
            type="success"
            style="width: 100%"
            :loading="adapting"
            :disabled="!basePrompt.trim() || !adaptForm.product_id"
            @click="runAdapt"
          >
            一键改词裂变
          </el-button>
        </el-col>
      </el-row>

      <div v-if="variants.length" class="variant-grid">
        <div v-for="v in variants" :key="v.index" class="variant-card">
          <div class="head-row" style="margin-bottom: 6px">
            <div>
              <strong>{{ v.title }}</strong>
              <el-tag size="small" type="primary" effect="plain" style="margin-left: 6px">{{ v.diff_tag }}</el-tag>
            </div>
            <div style="display: flex; gap: 6px">
              <el-button size="small" plain @click="copyText(v.prompt)">复制</el-button>
              <el-button size="small" type="warning" @click="openQuickDispatch(v)">一键生成分单派给剪辑</el-button>
            </div>
          </div>
          <div v-if="v.taboo_hits?.length" style="margin-bottom: 6px">
            <el-tag v-for="(h, hi) in v.taboo_hits" :key="hi" size="small" type="danger" style="margin-right: 4px">
              已拦截违禁词：{{ h.phrase }} → {{ h.replacement }}
            </el-tag>
          </div>
          <el-input v-model="v.prompt" type="textarea" :rows="5" />
        </div>
      </div>
    </el-card>

    <!-- 一键生成分单弹窗：自动回填 7 项，运营手补需求描述/备注/优先级 -->
    <el-dialog v-model="dispatchDialog" title="一键生成运营分单（7 项已自动带出，请补齐标红选填项）" width="660px">
      <el-form :model="dispatchForm" label-width="95px" size="small">
        <el-row :gutter="12">
          <el-col :span="12">
            <el-form-item label="项目(自动)"><el-input v-model="dispatchForm.project_name" /></el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="主打病症(自动)"><el-input v-model="dispatchForm.primary_symptom" /></el-form-item>
          </el-col>
        </el-row>
        <el-form-item label="视频链接(必填)" required>
          <el-input v-model="dispatchForm.video_link" placeholder="如：12-6 (1) 或 妙思/参考视频链接" />
        </el-form-item>
        <el-form-item label="指派给剪辑" required>
          <el-select v-model="dispatchForm.editor_ids" multiple filterable placeholder="可同时选 1–3 名剪辑" style="width: 100%">
            <el-option v-for="e in editors" :key="e.id" :label="`${e.display_name} (${e.username})`" :value="e.id" />
          </el-select>
        </el-form-item>
        <el-row :gutter="12">
          <el-col :span="12">
            <el-form-item label="需求描述(手补)" required>
              <el-select
                v-model="dispatchForm.demand_type"
                filterable
                allow-create
                default-first-option
                placeholder="选预设或输入自定义"
                style="width: 100%"
              >
                <el-option v-for="t in demandTypes" :key="t" :label="t" :value="t" />
              </el-select>
            </el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="优先级(手补)">
              <el-rate v-model="dispatchForm.priority_stars" />
            </el-form-item>
          </el-col>
        </el-row>
        <el-form-item label="需求备注(手补)">
          <el-input v-model="dispatchForm.remark" placeholder="选填，如：注意不要用老背景、开头用附件素材" />
        </el-form-item>
        <el-form-item label="脚本文案(自动)">
          <el-input v-model="dispatchForm.script_text" type="textarea" :rows="5" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dispatchDialog = false">取消</el-button>
        <el-button type="primary" :loading="dispatching" @click="submitQuickDispatch">确认派发至运营分单表</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { onMounted, reactive, ref } from "vue";
import { ElMessage } from "element-plus";
import { apiRequest } from "../api/client";

const emit = defineEmits<{ (e: "dispatched"): void }>();

const fileInputRef = ref<HTMLInputElement | null>(null);
const uploading = ref(false);
const reversing = ref(false);
const adapting = ref(false);
const dispatching = ref(false);

const viralAssets = ref<any[]>([]);
const myProducts = ref<any[]>([]);
const editors = ref<any[]>([]);
const demandTypes = ref<string[]>([]);

const revForm = reactive({
  source_asset_id: null as number | null,
  start_sec: 0,
  end_sec: 15,
  packaging_noun: "药盒",
  unit_noun: "胶囊",
  product_desc: "",
  pain_point: "",
  environment_setting: "",
});
const revResult = ref<any | null>(null);
const basePrompt = ref("");

const adaptForm = reactive({
  product_id: null as number | null,
  mode: "faithful_first" as "faithful_first" | "differentiated",
  count: 3,
  vary_dimensions: ["文案表达"],
});
const variants = ref<any[]>([]);

const dispatchDialog = ref(false);
const dispatchForm = reactive({
  product_id: null as number | null,
  project_name: "",
  video_link: "",
  demand_type: "AI待爆开头",
  primary_symptom: "",
  script_text: "",
  remark: "",
  priority_stars: 3,
  source_asset_id: null as number | null,
  image_keys: [] as string[],
  editor_ids: [] as number[],
});

async function loadBase() {
  const [aRes, pList, uList, presets] = await Promise.all([
    apiRequest<{ items: any[] }>("/assets?page_size=100"),
    apiRequest<any[]>("/products"),
    apiRequest<any[]>("/users"),
    apiRequest<{ demand_types: string[] }>("/dispatches/presets"),
  ]);
  viralAssets.value = aRes.items || [];
  myProducts.value = pList || [];
  editors.value = (uList || []).filter((u) => u.role === "editor" && u.is_active);
  demandTypes.value = presets.demand_types || [];
  if (!adaptForm.product_id && myProducts.value.length) {
    adaptForm.product_id = myProducts.value[0].id;
  }
}

async function quickUploadViral(e: Event) {
  const file = (e.target as HTMLInputElement).files?.[0];
  if (!file) return;
  uploading.value = true;
  try {
    const up = await apiRequest<any>("/assets/upload-url", {
      method: "POST",
      body: JSON.stringify({
        filename: file.name,
        asset_type: "external_viral",
        content_type: file.type || "video/mp4",
      }),
    });
    const put = await fetch(up.upload_url, {
      method: "PUT",
      headers: { "Content-Type": file.type || "video/mp4" },
      body: file,
    });
    if (!put.ok) throw new Error("直传视频失败");
    const created = await apiRequest<any>("/assets", {
      method: "POST",
      body: JSON.stringify({
        title: file.name.replace(/\.[^/.]+$/, ""),
        asset_type: "external_viral",
        object_key: up.object_key,
        file_size_bytes: file.size,
      }),
    });
    ElMessage.success(`已上传爆款视频 #${created.id}`);
    await loadBase();
    revForm.source_asset_id = created.id;
  } catch (err: any) {
    ElMessage.error(err?.detail || err?.message || "上传失败");
  } finally {
    uploading.value = false;
  }
}

async function runReverse() {
  if (!revForm.source_asset_id) return;
  reversing.value = true;
  try {
    revResult.value = await apiRequest<any>("/dispatches/reverse-prompt", {
      method: "POST",
      body: JSON.stringify(revForm),
    });
    basePrompt.value = revResult.value.prompt || "";
    ElMessage.success("反推完成（已自动锁定全程不要字幕与防穿帮规范）");
  } catch (err: any) {
    ElMessage.error(err?.detail || "反推失败");
  } finally {
    reversing.value = false;
  }
}

async function runAdapt() {
  if (!basePrompt.value.trim() || !adaptForm.product_id) return;
  adapting.value = true;
  try {
    const res = await apiRequest<any>("/dispatches/adapt-prompts", {
      method: "POST",
      body: JSON.stringify({
        base_prompt: basePrompt.value,
        product_id: adaptForm.product_id,
        mode: adaptForm.mode,
        count: adaptForm.count,
        vary_dimensions: adaptForm.vary_dimensions,
      }),
    });
    variants.value = res.variants || [];
    ElMessage.success(`已按【${res.product_name}】生成 ${variants.value.length} 条差异化合规提示词`);
  } catch (err: any) {
    ElMessage.error(err?.detail || "改词裂变失败");
  } finally {
    adapting.value = false;
  }
}

function openQuickDispatch(variant: any) {
  const prod = myProducts.value.find((p) => p.id === adaptForm.product_id);
  const todayTag = new Date().toISOString().slice(5, 10);
  dispatchForm.product_id = prod?.id || null;
  dispatchForm.project_name = prod?.name || "";
  dispatchForm.primary_symptom = prod?.primary_symptom || "";
  dispatchForm.video_link = revResult.value?.trimmed_preview_url
    ? `${todayTag}-反推#${revResult.value.source_asset_id}-${variant.index}`
    : `${todayTag}-(${variant.index})`;
  dispatchForm.script_text = variant.prompt;
  dispatchForm.source_asset_id = revResult.value?.source_asset_id || null;
  dispatchForm.image_keys = [...(prod?.reference_image_keys || [])];
  dispatchForm.demand_type = "AI待爆开头";
  dispatchForm.remark = "";
  dispatchForm.priority_stars = 3;
  dispatchDialog.value = true;
}

async function submitQuickDispatch() {
  const linkOptional = ["AI待爆开头", "纯文案开头"].includes(dispatchForm.demand_type);
  if ((!linkOptional && !dispatchForm.video_link.trim()) || !dispatchForm.editor_ids.length) {
    ElMessage.warning("请至少指派 1 名本组剪辑（非 AI/纯文案开头需填视频链接）");
    return;
  }
  dispatching.value = true;
  try {
    await apiRequest("/dispatches", {
      method: "POST",
      body: JSON.stringify(dispatchForm),
    });
    ElMessage.success("已一键派发至运营分单表！");
    dispatchDialog.value = false;
    emit("dispatched");
  } catch (err: any) {
    ElMessage.error(err?.detail || "派单失败");
  } finally {
    dispatching.value = false;
  }
}

function copyText(txt: string) {
  navigator.clipboard?.writeText(txt || "");
  ElMessage.success("已复制到剪贴板");
}

onMounted(() => loadBase());
defineExpose({ reload: loadBase });
</script>

<style scoped>
.head-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}
.field-label {
  font-size: 12px;
  color: #475569;
  margin-bottom: 4px;
  font-weight: 500;
}
.variant-grid {
  display: flex;
  flex-direction: column;
  gap: 12px;
  margin-top: 14px;
}
.variant-card {
  border: 1px solid #dbeafe;
  background: #f8fbff;
  border-radius: 10px;
  padding: 12px 14px;
}
</style>
