<template>
  <div>
    <el-card shadow="never" style="margin-bottom: 16px">
      <template #header>
        <div class="head-row">
          <span>并发批产与 A–G 真实 FFmpeg 混剪工作台</span>
          <el-tag type="info" size="small">默认时长硬约束：100s–180s（1分40秒～3分钟）</el-tag>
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
                <el-option label="自由乱序排列 + 多元素差异混剪（90s–180s）" value="permutation_diff_remix" />
                <el-option label="A–G 固定槽位 FFmpeg 混剪（100s–180s）" value="slot_remix" />
                <el-option label="同音轨多画面对口型并发" value="lipsync_multi_scene" />
              </el-select>
            </el-form-item>
          </el-col>
          <el-col :span="8">
            <el-form-item label="目标条数">
              <el-input-number v-model="batchForm.count" :min="1" :max="50" style="width: 100%" />
            </el-form-item>
          </el-col>
        </el-row>

        <!-- Phase 6A: 自由乱序排列（ABC/BAC/CBA/ABCD）+ 强制多元素差异变化 + 「完全不同」模式 -->
        <div v-if="batchForm.batch_type === 'permutation_diff_remix'" class="slot-box perm-box">
          <div class="slot-head">
            <span>
              <strong>自由排列 + 多元素差异混剪</strong>（A–G 候选片段在 90s–180s 内随机排列，严禁原片直接裸拼）
            </span>
            <div style="display: flex; gap: 10px; align-items: center; flex-wrap: wrap">
              <el-button
                size="small"
                :type="permForm.completely_different ? 'danger' : 'warning'"
                :plain="!permForm.completely_different"
                @click="permForm.completely_different = !permForm.completely_different"
              >
                {{ permForm.completely_different ? "已开启：完全不同（强换人物主体 + 全5维）" : "一键切换：完全不同（换人物主体）" }}
              </el-button>
              <el-switch v-model="permForm.enforce_same_product" active-text="同产品硬校验" />
              <el-switch v-model="permForm.enforce_duration_guard" active-text="90s–180s守卫" />
              <el-button size="small" type="primary" @click="runPermutationPlan">生成随机差异排列</el-button>
            </div>
          </div>

          <el-row :gutter="12" style="margin-bottom: 8px">
            <el-col :span="14">
              <div class="slot-label">选择候选片段池（自动按 A/B/C/D/E/F/G 编号，至少选 3 个同产品片段）</div>
              <el-select
                v-model="permForm.candidate_asset_ids"
                multiple
                filterable
                placeholder="选择 A–G 候选片段（例如 15s–30s 实拍片段）"
                style="width: 100%"
              >
                <el-option
                  v-for="a in clipAssets"
                  :key="a.id"
                  :label="`#${a.id} [${a.product_name || '未标品'}] ${a.title} (${a.duration_sec ?? '?'}s)`"
                  :value="a.id"
                />
              </el-select>
            </el-col>
            <el-col :span="5">
              <div class="slot-label">最少段数</div>
              <el-input-number v-model="permForm.min_segments" :min="3" :max="7" size="small" style="width: 100%" />
            </el-col>
            <el-col :span="5">
              <div class="slot-label">最多段数</div>
              <el-input-number v-model="permForm.max_segments" :min="3" :max="7" size="small" style="width: 100%" />
            </el-col>
          </el-row>

          <el-alert
            v-if="permPlan"
            :type="permPlan.ok ? 'success' : 'error'"
            :title="
              permPlan.ok
                ? `已生成 ${permPlan.generated_count} 条无重自由排列（模式：${permPlan.completely_different ? '完全不同 · 强换人物主体' : '多元素差异 · 动2–3项'}）`
                : '自由排列生成未通过'
            "
            show-icon
            :closable="false"
            style="margin-top: 8px"
          >
            <div v-for="(err, i) in permPlan.errors" :key="'pe' + i" style="font-size: 12px; color: #dc2626">• {{ err }}</div>
            <div v-for="(w, i) in permPlan.warnings" :key="'pw' + i" style="font-size: 12px">• {{ w }}</div>
          </el-alert>

          <div v-if="permPlan?.combinations?.length" class="perm-grid">
            <div v-for="c in permPlan.combinations" :key="c.variant_index" class="perm-card">
              <div class="perm-card-head">
                <strong>#{{ c.variant_index }} 顺序：{{ c.sequence_code }}</strong>
                <el-tag size="small" :type="c.completely_different ? 'danger' : 'warning'">
                  {{ c.total_duration_sec ? `${c.total_duration_sec}s` : `${c.segment_count}段` }} · {{ c.color_filter }}
                </el-tag>
              </div>
              <div class="perm-dims">
                <el-tag
                  v-for="d in c.changed_dimensions"
                  :key="d.key"
                  size="small"
                  :type="d.is_max_diff ? 'danger' : 'info'"
                  effect="plain"
                >
                  {{ d.label }}
                </el-tag>
              </div>
              <div class="perm-prompt-preview">{{ c.full_diff_prompt }}</div>
            </div>
          </div>
        </div>

        <!-- A-G 3~7 段自由配料区 -->
        <div v-if="batchForm.batch_type === 'slot_remix'" class="slot-box">
          <div class="slot-head">
            <span><strong>3–7 段自由配料池</strong>（可只配 3 段或 4 段，强制同产品一致、单条成片防重复）</span>
            <div style="display: flex; gap: 10px; align-items: center; flex-wrap: wrap">
              <span>汉明距离 ≥</span>
              <el-input-number v-model="batchForm.min_hamming" :min="1" :max="7" size="small" style="width: 90px" />
              <el-switch v-model="batchForm.enforce_same_product" active-text="同产品硬校验" />
              <el-switch v-model="batchForm.enforce_duration_guard" active-text="100s–180s守卫" />
              <el-button size="small" type="warning" plain @click="runPreflight">剪前预检</el-button>
            </div>
          </div>

          <el-row :gutter="10">
            <el-col v-for="slot in SLOTS" :key="slot" :span="6" style="margin-bottom: 8px">
              <div class="slot-label">{{ slot }} 号位候选片段</div>
              <el-select
                v-model="slotPools[slot]"
                multiple
                collapse-tags
                filterable
                placeholder="可选（至少配满3个位置）"
                style="width: 100%"
              >
                <el-option
                  v-for="a in clipAssets"
                  :key="a.id"
                  :label="`#${a.id} [${a.product_name || '未标品'}] ${a.title} (${a.duration_sec ?? '?'}s)`"
                  :value="a.id"
                />
              </el-select>
            </el-col>
          </el-row>

          <el-alert
            v-if="preflight"
            :type="preflight.ok ? 'success' : 'error'"
            :title="preflight.ok ? `剪前预检通过：已生成 ${preflight.generated_count} 组严格满足汉明距离 ≥ ${preflight.min_hamming_distance} 的无重组合` : '剪前预检未通过'"
            show-icon
            :closable="false"
            style="margin-top: 8px"
          >
            <div v-for="(err, i) in preflight.errors" :key="'e' + i" style="font-size: 12px; color: #dc2626">• {{ err }}</div>
            <div v-for="(w, i) in preflight.warnings" :key="'w' + i" style="font-size: 12px">• {{ w }}</div>
          </el-alert>
        </div>

        <el-row :gutter="16" style="margin-top: 10px">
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
            <el-form-item label="混入 BGM (可选)">
              <el-select v-model="batchForm.bgm_track_id" clearable placeholder="不混入 BGM" style="width: 100%">
                <el-option v-for="b in bgmTracks" :key="b.id" :label="`${b.title} (${b.video_type})`" :value="b.id" />
              </el-select>
            </el-form-item>
          </el-col>
          <el-col :span="8">
            <el-form-item label="改景/贴片备注">
              <el-input v-model="batchForm.background_prompt" placeholder="如：改明亮客厅背景 + 贴片" />
            </el-form-item>
          </el-col>
        </el-row>

        <div class="action-bar">
          <el-checkbox v-model="batchForm.simulate_one_failure">
            内测演练：模拟第 1 条渲染失败（便于验证失败列表与一键全部重跑）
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
              <el-button size="small" @click="loadAll">刷新</el-button>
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
            <el-table-column prop="id" label="子任务ID" width="80" />
            <el-table-column label="状态" width="90">
              <template #default="{ row }">
                <el-tag :type="row.status === 'succeeded' ? 'success' : 'danger'" size="small">{{ row.status }}</el-tag>
              </template>
            </el-table-column>
            <el-table-column prop="retry_count" label="重试" width="55" />
            <el-table-column prop="output_title" label="成片标题" min-width="150" show-overflow-tooltip />
            <el-table-column label="预览 / 下载" width="130">
              <template #default="{ row }">
                <el-button v-if="row.download_url" link type="primary" size="small" @click="openPreview(row.download_url)">预览</el-button>
                <a v-if="row.download_url" :href="row.download_url" target="_blank" rel="noopener" style="margin-left: 6px">下载</a>
                <span v-else>-</span>
              </template>
            </el-table-column>
          </el-table>
        </el-card>
        <el-empty v-else description="选择左侧批次查看任务明细、失败重跑与在线预览" />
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

    <el-dialog v-model="previewDialog" title="成片在线流式预览" width="640px" @closed="previewUrl = ''">
      <video v-if="previewUrl" :src="previewUrl" controls style="width: 100%; max-height: 460px; background: #000" />
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { onMounted, reactive, ref } from "vue";
import { ElMessage } from "element-plus";
import { apiRequest } from "../api/client";

const SLOTS = ["01", "02", "03", "04", "05", "06", "07"] as const;

const submitting = ref(false);
const retrying = ref(false);
const batches = ref<any[]>([]);
const detail = ref<any | null>(null);
const clipAssets = ref<any[]>([]);
const bgmTracks = ref<any[]>([]);
const preflight = ref<any | null>(null);
const permPlan = ref<any | null>(null);

const dlDialog = ref(false);
const manifest = ref<any | null>(null);
const previewDialog = ref(false);
const previewUrl = ref("");

const slotPools = reactive<Record<string, number[]>>({
  "01": [], "02": [], "03": [], "04": [], "05": [], "06": [], "07": [],
});

const permForm = reactive({
  candidate_asset_ids: [] as number[],
  min_segments: 3,
  max_segments: 5,
  enforce_same_product: true,
  enforce_duration_guard: true,
  completely_different: false,
});

const batchForm = reactive({
  name: "自由排列多元素差异混剪批次",
  batch_type: "permutation_diff_remix",
  count: 4,
  min_hamming: 3,
  enforce_same_product: true,
  enforce_duration_guard: true,
  color_filter: "warm_clean",
  bgm_track_id: null as number | null,
  background_prompt: "",
  simulate_one_failure: false,
});

async function loadAll() {
  const [bList, aRes, bgms] = await Promise.all([
    apiRequest<any[]>("/batches"),
    apiRequest<{ items: any[] }>("/assets?page_size=100"),
    apiRequest<any[]>("/bgm"),
  ]);
  batches.value = bList;
  clipAssets.value = aRes.items;
  bgmTracks.value = bgms;
  if (!detail.value && batches.value.length > 0) {
    await selectBatch(batches.value[0]);
  }
}

async function selectBatch(row: any | null) {
  if (!row) return;
  detail.value = await apiRequest<any>(`/batches/${row.id}`);
}

async function runPreflight() {
  try {
    preflight.value = await apiRequest<any>("/remix/preflight", {
      method: "POST",
      body: JSON.stringify({
        slot_pools: slotPools,
        requested_count: batchForm.count,
        min_hamming_distance: batchForm.min_hamming,
        enforce_duration_guard: batchForm.enforce_duration_guard,
        enforce_same_product: batchForm.enforce_same_product,
        min_active_slots: 3,
      }),
    });
  } catch (err: any) {
    ElMessage.error(err?.detail || "预检失败");
  }
}

async function runPermutationPlan() {
  if (permForm.candidate_asset_ids.length < 3) {
    ElMessage.warning("请至少选择 3 个同产品候选片段");
    return;
  }
  try {
    permPlan.value = await apiRequest<any>("/remix/permutation-plan", {
      method: "POST",
      body: JSON.stringify({
        candidate_asset_ids: permForm.candidate_asset_ids,
        requested_count: batchForm.count,
        min_segments: permForm.min_segments,
        max_segments: permForm.max_segments,
        min_total_duration_sec: 90,
        max_total_duration_sec: 180,
        enforce_duration_guard: permForm.enforce_duration_guard,
        enforce_same_product: permForm.enforce_same_product,
        completely_different: permForm.completely_different,
      }),
    });
  } catch (err: any) {
    ElMessage.error(err?.detail || "生成自由排列失败");
  }
}

async function submitBatch() {
  submitting.value = true;
  try {
    let specs: any[] = [];
    if (batchForm.batch_type === "permutation_diff_remix") {
      if (!permPlan.value) {
        await runPermutationPlan();
      }
      if (!permPlan.value?.ok || !permPlan.value.combinations?.length) {
        ElMessage.warning("请先选择候选片段并生成有效的自由差异排列方案");
        return;
      }
      specs = permPlan.value.combinations.map((combo: any, idx: number) => ({
        ...combo,
        bgm_track_id: batchForm.bgm_track_id,
        simulate_fail_once: batchForm.simulate_one_failure && idx === 0,
      }));
    } else if (batchForm.batch_type === "slot_remix") {
      if (!preflight.value) {
        await runPreflight();
      }
      if (!preflight.value?.ok || !preflight.value.combinations?.length) {
        ElMessage.warning("请先在 A–G 槽位配齐候选片段并通过剪前预检");
        return;
      }
      specs = preflight.value.combinations.map((combo: any, idx: number) => ({
        ...combo,
        bgm_track_id: batchForm.bgm_track_id,
        simulate_fail_once: batchForm.simulate_one_failure && idx === 0,
      }));
    } else {
      specs = Array.from({ length: batchForm.count }, (_, idx) => ({
        variant_index: idx + 1,
        avatar_scene: `底板场景-${idx + 1}`,
        duration_sec: 120 + idx * 8,
        bgm_track_id: batchForm.bgm_track_id,
        simulate_fail_once: batchForm.simulate_one_failure && idx === 0,
      }));
    }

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
        },
      }),
    });
    ElMessage.success(`批次执行结束：成功 ${created.succeeded_jobs} / 失败 ${created.failed_jobs}`);
    detail.value = created;
    await loadAll();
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
    await loadAll();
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

function openPreview(url: string) {
  previewUrl.value = url;
  previewDialog.value = true;
}

onMounted(loadAll);
</script>

<style scoped>
.head-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
}
.slot-box {
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  padding: 12px;
  margin-bottom: 10px;
}
.slot-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 10px;
  font-size: 13px;
}
.slot-label {
  font-size: 12px;
  color: #475569;
  margin-bottom: 4px;
}
.action-bar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-top: 6px;
}
.perm-box {
  background: #fffbeb;
  border-color: #fde68a;
}
.perm-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
  margin-top: 10px;
}
.perm-card {
  background: #ffffff;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  padding: 10px;
}
.perm-card-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  font-size: 12px;
  margin-bottom: 6px;
}
.perm-dims {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  margin-bottom: 6px;
}
.perm-prompt-preview {
  font-size: 11px;
  color: #475569;
  white-space: pre-wrap;
  line-height: 1.5;
  max-height: 92px;
  overflow-y: auto;
  background: #f8fafc;
  padding: 6px;
  border-radius: 4px;
}
</style>
