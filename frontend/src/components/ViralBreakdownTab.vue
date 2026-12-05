<template>
  <div class="breakdown-wrap">
    <!-- 顶部一体化切换：拆解分镜与并发混剪无缝衔接，无需反复切页面刷新 -->
    <div class="workspace-switch-bar">
      <el-radio-group v-model="subPanel" size="default" @change="onSubPanelChange">
        <el-radio-button value="breakdown">① 爆款拆解 &amp; 分镜音画分离</el-radio-button>
        <el-radio-button value="remix">② 同产品并发批产 &amp; 自由排列混剪</el-radio-button>
      </el-radio-group>
      <el-button
        v-if="subPanel === 'breakdown' && current?.product_name"
        type="warning"
        plain
        size="small"
        @click="jumpToRemixForCurrentProduct"
      >
        直接混剪【{{ current.product_name }}】同品片段 →
      </el-button>
    </div>

    <!-- 子面板 2：内嵌同产品自由排列并发混剪台（自动实时刷新，无需手动刷新网页） -->
    <div v-if="subPanel === 'remix'">
      <BatchProductionTab ref="batchTabRef" :preset-product="current?.product_name || null" />
    </div>

    <!-- 子面板 1：爆款拆解 & 分镜纯画面/BGM分离 -->
    <div v-else>
      <div class="top-bar">
        <div class="left-tools">
          <el-input v-model="keyword" placeholder="搜索爆款标题/口播词" style="width: 240px" clearable @change="loadList" />
          <el-button @click="loadList">刷新知识库</el-button>
        </div>
        <el-tag v-if="current" type="success" effect="plain">
          {{ current.reused_from_cache ? "已解析入库 · 0 Token 复用" : "本次新解析已入库" }} · 模型: {{ current.provider_model }}
        </el-tag>
      </div>

    <el-row :gutter="16">
      <!-- 左侧：知识库列表 + 视频播放器 -->
      <el-col :span="9">
        <el-card shadow="never" style="margin-bottom: 14px">
          <template #header><span>爆款参考视频（点击右侧分镜可直跳时间码）</span></template>
          <div v-if="videoUrl" class="player-box">
            <video ref="videoRef" :src="videoUrl" controls style="width: 100%; max-height: 300px; background: #000" />
          </div>
          <el-empty v-else description="从下方选择或去素材库点击“一键拆解”" :image-size="60" />

          <el-table
            :data="analyses"
            size="small"
            highlight-current-row
            style="margin-top: 12px"
            max-height="220"
            @current-change="selectAnalysis"
          >
            <el-table-column prop="asset_title" label="爆款素材" min-width="140" show-overflow-tooltip />
            <el-table-column prop="hook_type" label="钩子" width="90" />
            <el-table-column prop="category" label="品类" width="75" />
          </el-table>
        </el-card>
      </el-col>

      <!-- 右侧：高光时序分段卡片 + 策略/执行要点 + ECharts 曲线 -->
      <el-col :span="15">
        <el-card v-if="current" shadow="never">
          <template #header>
            <div class="card-head">
              <span>{{ viewMode === "otc12" ? "OTC 12 工位语义拆片（Gemma4 规范）" : "高光时序拆解" }} · {{ current.asset_title }}</span>
              <div style="display: flex; gap: 8px; align-items: center">
                <el-radio-group v-model="viewMode" size="small" @change="onViewModeChange">
                  <el-radio-button value="segments7">7段高光曲线</el-radio-button>
                  <el-radio-button value="otc12">OTC 12工位语义</el-radio-button>
                </el-radio-group>
                <el-button v-if="viewMode === 'segments7'" size="small" type="primary" plain @click="rerun(current.asset_id)">
                  重新解析
                </el-button>
                <el-button v-else size="small" type="warning" plain :loading="otcLoading" @click="runOtc12(current.asset_id, true)">
                  重新语义拆片
                </el-button>
              </div>
            </div>
          </template>

          <!-- AI 拆解进度条（解决点击后静默等待观感差问题） -->
          <div v-if="aiProgress.active" class="ai-progress-box">
            <div class="ai-progress-label">
              <span>{{ aiProgress.label }}</span>
              <span>{{ aiProgress.percent }}%</span>
            </div>
            <el-progress :percentage="aiProgress.percent" :stroke-width="10" striped striped-flow />
          </div>

          <!-- View 1: Existing 7-Segment Highlight Curve -->
          <div v-if="viewMode === 'segments7'">
            <div class="seg-strip">
              <div
                v-for="(seg, idx) in current.segments"
                :key="seg.slot"
                class="seg-card"
                :class="{ active: activeSegIdx === idx }"
                @click="pickSegment(idx)"
              >
                <div class="seg-slot">分镜 {{ idx + 1 }} ({{ seg.slot }})</div>
                <div class="seg-label">{{ seg.label }}</div>
                <div class="seg-time">{{ seg.time_range }}</div>
              </div>
            </div>

            <div v-if="activeSeg" class="seg-detail">
              <div class="seg-detail-head">
                <strong>{{ activeSeg.title }}</strong>
                <span class="time-badge">{{ activeSeg.time_range }}</span>
              </div>
              <p><el-tag size="small" effect="plain">策略拆解</el-tag> {{ activeSeg.strategy }}</p>
              <p><el-tag size="small" type="success" effect="plain">执行要点</el-tag> {{ activeSeg.execution_tips }}</p>
              <p><el-tag size="small" type="warning" effect="plain">画面建议</el-tag> {{ activeSeg.visuals }}</p>
            </div>

            <!-- 图4 需求：点击分镜后自动拆成「左边：已分开的分镜视频」+「右边：独立分离的 BGM 预览」 -->
            <el-row :gutter="14" class="split-preview-row">
              <el-col :span="12">
                <div class="split-panel">
                  <div class="split-panel-head">
                    <strong>已经分开的分镜视频（纯画面 · 槽位 {{ activeSeg?.slot }}）</strong>
                    <div style="display: flex; gap: 8px; align-items: center">
                      <a
                        v-if="segSplit?.video_download_url"
                        :href="segSplit.video_download_url"
                        download
                        class="split-dl-btn"
                      >
                        本地下载
                      </a>
                      <el-button
                        v-if="segSplit?.video_url"
                        size="small"
                        type="primary"
                        :loading="savingSplitClip"
                        @click="saveSplitClipToAssets"
                      >
                        {{ savedClipId ? `已入库 #${savedClipId}` : "存入素材库" }}
                      </el-button>
                    </div>
                  </div>
                  <div v-if="segSplitLoading" class="split-loading">
                    <el-progress :percentage="70" :indeterminate="true" :stroke-width="6" />
                    <span>FFmpeg 正在物理拆分该分镜纯画面与音轨...</span>
                  </div>
                  <div v-else-if="segSplit?.video_url">
                    <video :src="segSplit.video_url" controls style="width: 100%; max-height: 220px; background: #000; border-radius: 6px" />
                    <div class="split-meta">
                      区间：{{ segSplit.start_sec }}s – {{ segSplit.end_sec }}s（{{ segSplit.duration_sec }}s）· 纯静音画面轨 · 产品：{{ current.product_name || segSplit.product_name || "未标品" }}
                    </div>
                  </div>
                  <div v-else class="split-empty">{{ segSplitError || "点击上方任意分镜卡片，自动拆出独立分镜视频" }}</div>
                </div>
              </el-col>
              <el-col :span="12">
                <div class="split-panel">
                  <div class="split-panel-head">
                    <strong>BGM / 分离音频（可独立试听）</strong>
                    <div style="display: flex; gap: 8px; align-items: center">
                      <a
                        v-if="segSplit?.audio_download_url"
                        :href="segSplit.audio_download_url"
                        download
                        class="split-dl-btn"
                      >
                        本地下载
                      </a>
                      <el-button
                        v-if="segSplit?.audio_url"
                        size="small"
                        type="success"
                        :loading="savingSplitBgm"
                        @click="saveSplitBgmToLib"
                      >
                        {{ savedBgmId ? `已入库 #${savedBgmId}` : "存进 BGM 库" }}
                      </el-button>
                    </div>
                  </div>
                  <div v-if="segSplitLoading" class="split-loading">
                    <el-progress :percentage="70" :indeterminate="true" :stroke-width="6" status="success" />
                    <span>正在独立提取该分镜音频/BGM...</span>
                  </div>
                  <div v-else-if="segSplit?.audio_url" class="bgm-preview-body">
                    <div class="stem-label">分镜原音轨（含口播 + BGM）</div>
                    <audio :src="segSplit.audio_url" controls style="width: 100%" />

                    <div style="margin-top: 6px; display: flex; align-items: center; justify-content: space-between">
                      <el-button
                        size="small"
                        type="warning"
                        plain
                        :loading="stemSeparating"
                        @click="runDemucsStemSplit"
                      >
                        {{ segSplit.has_separated_stems ? "重新 GPU 分离纯人声 / 纯 BGM" : "本机 GPU 免费分离：纯人声 + 纯 BGM" }}
                      </el-button>
                      <span v-if="segSplit.separation_provider" style="font-size: 11px; color: #16a34a">
                        {{ segSplit.separation_provider }}
                      </span>
                    </div>

                    <div v-if="segSplit.has_separated_stems" class="stems-box">
                      <div class="stem-row">
                        <div class="stem-head">
                          <span class="stem-label">🎤 纯人声口播（已去除 BGM）</span>
                          <a v-if="segSplit.vocals_download_url" :href="segSplit.vocals_download_url" download class="split-dl-btn">
                            下载纯人声
                          </a>
                        </div>
                        <audio :src="segSplit.vocals_url" controls style="width: 100%; height: 32px" />
                      </div>
                      <div class="stem-row">
                        <div class="stem-head">
                          <span class="stem-label">🎵 纯 BGM 伴奏（已去除人声）</span>
                          <div style="display: flex; gap: 6px; align-items: center">
                            <a v-if="segSplit.bgm_only_download_url" :href="segSplit.bgm_only_download_url" download class="split-dl-btn">
                              下载纯 BGM
                            </a>
                            <el-button size="small" type="success" link :loading="savingSplitBgm" @click="savePureBgmToLib">
                              存纯 BGM
                            </el-button>
                          </div>
                        </div>
                        <audio :src="segSplit.bgm_only_url" controls style="width: 100%; height: 32px" />
                      </div>
                    </div>

                    <div class="split-meta">
                      已与左侧画面物理分离（MP3）· 存库后自动挂在素材库该视频的展开三角下，随时试听下载
                    </div>
                  </div>
                  <div v-else class="split-empty">{{ segSplitError || "该分镜无音频轨或尚未拆分" }}</div>
                </div>
              </el-col>
            </el-row>

            <div ref="chartEl" class="chart-box" />

            <div class="asr-box">
              <div class="asr-title">提取口播全文（可一键导入脚本生成台）</div>
              <div class="asr-text">{{ current.asr_text }}</div>
            </div>
          </div>

          <!-- View 2: Phase 6B Strict OTC 12-Station Semantic Breakdown (Isolated from Remix Slots!) -->
          <div v-else>
            <el-alert
              type="warning"
              :title="otcData?.usage_boundary || '仅用于原片语义理解（保留原片真实顺序与原始 ASR 时间戳），严禁混入生产混剪编排'"
              show-icon
              :closable="false"
              style="margin-bottom: 12px"
            />
            <div v-if="otcData" class="otc-toolbar">
              <div style="font-size: 12px; color: #475569">
                识别工位：<strong>{{ otcData.detected_stations_count }}</strong> 段 · 原子切片：{{ otcData.atomic_slices_count }} 条 · 互斥规则：{{ otcData.exclusion_rules_count }} 条 · 模型：{{ otcData.provider_model }}
              </div>
              <div style="display: flex; gap: 6px">
                <el-button size="small" type="primary" plain @click="copyOtcJson">复制严格 5 字段 JSON</el-button>
              </div>
            </div>

            <div v-if="otcData?.stations?.length" class="otc-list">
              <div v-for="(st, idx) in otcData.stations" :key="idx" class="otc-card">
                <div class="otc-card-head">
                  <el-tag size="small" type="primary" effect="dark">{{ st["工位标签"] }}</el-tag>
                  <span class="otc-time">{{ st["起始时间"] }} — {{ st["结束时间"] }}</span>
                  <span class="otc-slices">切片: {{ (st["包含原子切片ID"] || []).join(", ") }}</span>
                </div>
                <div class="otc-text">{{ st["工位原文"] }}</div>
              </div>
            </div>
            <el-empty v-else description="点击右上角重新语义拆片即可生成 OTC 12 工位 5 字段 JSON" :image-size="60" />
          </div>
        </el-card>
        <el-empty v-else description="暂无已拆解爆款，请先在素材库中对任意视频点击“AI 拆解”" />
      </el-col>
    </el-row>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from "vue";
import * as echarts from "echarts";
import { ElMessage } from "element-plus";
import { apiRequest } from "../api/client";
import BatchProductionTab from "./BatchProductionTab.vue";

const props = defineProps<{ focusAssetId?: number | null }>();
const emit = defineEmits<{
  (e: "asset-saved"): void;
  (e: "bgm-saved"): void;
}>();

const subPanel = ref<"breakdown" | "remix">("breakdown");
const batchTabRef = ref<InstanceType<typeof BatchProductionTab> | null>(null);

async function onSubPanelChange() {
  if (subPanel.value === "remix") {
    await nextTick();
    await batchTabRef.value?.reload(current.value?.product_name || null);
  } else {
    await nextTick();
    renderChart();
  }
}

async function jumpToRemixForCurrentProduct() {
  subPanel.value = "remix";
  await nextTick();
  await batchTabRef.value?.reload(current.value?.product_name || null);
}

const keyword = ref("");
const analyses = ref<any[]>([]);
const current = ref<any | null>(null);
const activeSegIdx = ref(0);
const viewMode = ref<"segments7" | "otc12">("segments7");
const otcData = ref<any | null>(null);
const otcLoading = ref(false);
const videoUrl = ref("");
const videoRef = ref<HTMLVideoElement | null>(null);
const chartEl = ref<HTMLDivElement | null>(null);
let chartInstance: echarts.ECharts | null = null;
let chartResizeObserver: ResizeObserver | null = null;

// Split segment video + BGM preview state (图4)
const segSplit = ref<any | null>(null);
const segSplitLoading = ref(false);
const stemSeparating = ref(false);
const segSplitError = ref("");
const savingSplitClip = ref(false);
const savingSplitBgm = ref(false);
const savedClipId = ref<number | null>(null);
const savedBgmId = ref<number | null>(null);
const splitCache = new Map<string, any>();

// AI analysis progress bar state
const aiProgress = reactive({ active: false, percent: 0, label: "" });
let progressTimer: ReturnType<typeof setInterval> | null = null;

function startProgress(label: string) {
  stopProgress();
  aiProgress.active = true;
  aiProgress.percent = 12;
  aiProgress.label = label;
  progressTimer = setInterval(() => {
    if (aiProgress.percent < 88) {
      aiProgress.percent = Math.min(88, aiProgress.percent + Math.floor(Math.random() * 9 + 4));
    }
  }, 450);
}

function stopProgress(done = false) {
  if (progressTimer) {
    clearInterval(progressTimer);
    progressTimer = null;
  }
  if (done) {
    aiProgress.percent = 100;
    setTimeout(() => {
      aiProgress.active = false;
      aiProgress.percent = 0;
    }, 500);
  } else {
    aiProgress.active = false;
    aiProgress.percent = 0;
  }
}

const activeSeg = computed(() => current.value?.segments?.[activeSegIdx.value] ?? null);

async function loadSegmentSplit(assetId: number, slot: string) {
  savedClipId.value = null;
  savedBgmId.value = null;
  const key = `${assetId}:${slot}`;
  if (splitCache.has(key)) {
    segSplit.value = splitCache.get(key);
    segSplitError.value = "";
    return;
  }
  segSplitLoading.value = true;
  segSplitError.value = "";
  segSplit.value = null;
  try {
    const res = await apiRequest<any>(`/analyses/${assetId}/segments/${slot}/split-preview`, {
      method: "POST",
    });
    splitCache.set(key, res);
    segSplit.value = res;
  } catch (err: any) {
    segSplitError.value = err?.detail || "该素材暂无可拆分的真实视频文件";
  } finally {
    segSplitLoading.value = false;
  }
}

async function saveSplitClipToAssets() {
  if (!current.value || !segSplit.value) return;
  savingSplitClip.value = true;
  try {
    const prod = current.value.product_name || segSplit.value.product_name || "";
    const created = await apiRequest<{ id: number }>("/assets", {
      method: "POST",
      body: JSON.stringify({
        title: `${current.value.asset_title}-分镜${segSplit.value.slot}(纯画面)`,
        asset_type: "raw_clip",
        category: current.value.category || "大健康",
        product_name: prod || null,
        slot_hint: segSplit.value.slot,
        object_key: segSplit.value.video_object_key,
        duration_sec: segSplit.value.duration_sec,
        tags: {
          source: "breakdown_split",
          parent_asset_id: current.value.asset_id,
          slot: segSplit.value.slot,
        },
      }),
    });
    savedClipId.value = created.id;
    emit("asset-saved");
    ElMessage.success(
      `已存入素材库 #${created.id}（产品：${prod || "未标品"}，已进入「拆解知识库分镜」混剪池）`
    );
  } catch (err: any) {
    ElMessage.error(err?.detail || "入库失败");
  } finally {
    savingSplitClip.value = false;
  }
}

async function runDemucsStemSplit() {
  if (!current.value || !activeSeg.value) return;
  stemSeparating.value = true;
  try {
    const slot = activeSeg.value.slot;
    const res = await apiRequest<any>(
      `/analyses/${current.value.asset_id}/segments/${slot}/split-preview?separate_vocals_bgm=true`,
      { method: "POST" }
    );
    splitCache.set(`${current.value.asset_id}:${slot}`, res);
    segSplit.value = res;
    ElMessage.success("本机 GPU Demucs 三轨分离完成：已生成纯人声 + 纯 BGM 伴奏！");
  } catch (err: any) {
    ElMessage.error(err?.detail || "GPU 人声/BGM 分离失败");
  } finally {
    stemSeparating.value = false;
  }
}

async function savePureBgmToLib() {
  if (!current.value || !segSplit.value || !segSplit.value.bgm_only_object_key) return;
  savingSplitBgm.value = true;
  try {
    const created = await apiRequest<{ id: number }>("/bgm", {
      method: "POST",
      body: JSON.stringify({
        title: `${current.value.asset_title}-分镜${segSplit.value.slot}纯BGM`,
        object_key: segSplit.value.bgm_only_object_key,
        video_type: "痛点养护",
        mood: `GPU去人声纯BGM 分镜${segSplit.value.slot} [asset:${current.value.asset_id}]`,
        duration_sec: segSplit.value.duration_sec,
      }),
    });
    savedBgmId.value = created.id;
    emit("bgm-saved");
    ElMessage.success(`已保存纯 BGM 伴奏 #${created.id}（在素材库展开该视频即可试听下载）`);
  } catch (err: any) {
    ElMessage.error(err?.detail || "保存纯 BGM 失败");
  } finally {
    savingSplitBgm.value = false;
  }
}

async function saveSplitBgmToLib() {
  if (!current.value || !segSplit.value || !segSplit.value.audio_object_key) return;
  savingSplitBgm.value = true;
  try {
    const created = await apiRequest<{ id: number }>("/bgm", {
      method: "POST",
      body: JSON.stringify({
        title: `${current.value.asset_title}-分镜${segSplit.value.slot}音频`,
        object_key: segSplit.value.audio_object_key,
        video_type: "痛点养护",
        mood: `源自拆解分镜 ${segSplit.value.slot} [asset:${current.value.asset_id}]`,
        duration_sec: segSplit.value.duration_sec,
      }),
    });
    savedBgmId.value = created.id;
    emit("bgm-saved");
    ElMessage.success(`已关联保存 BGM #${created.id}（在素材库展开该视频即可试听下载）`);
  } catch (err: any) {
    ElMessage.error(err?.detail || "保存 BGM 失败");
  } finally {
    savingSplitBgm.value = false;
  }
}

async function runOtc12(assetId: number, force = false) {
  otcLoading.value = true;
  startProgress("正在调用 Qwen-Plus 执行 OTC 12 工位语义拆片（11 条互斥规则）...");
  try {
    otcData.value = await apiRequest<any>(`/analyses/${assetId}/otc12-semantic`, {
      method: "POST",
      body: JSON.stringify({ force }),
    });
    stopProgress(true);
  } catch (err: any) {
    stopProgress(false);
    ElMessage.error(err?.detail || "OTC 12工位语义拆片失败");
  } finally {
    otcLoading.value = false;
  }
}

async function onViewModeChange() {
  if (viewMode.value === "otc12" && current.value) {
    await runOtc12(current.value.asset_id, false);
  } else if (viewMode.value === "segments7") {
    await nextTick();
    renderChart();
  }
}

async function copyOtcJson() {
  if (!otcData.value?.stations) return;
  await navigator.clipboard.writeText(JSON.stringify(otcData.value.stations, null, 2));
  ElMessage.success("已复制 OTC 12 工位严格 5 字段 JSON");
}

async function loadList() {
  const q = keyword.value ? `?keyword=${encodeURIComponent(keyword.value)}` : "";
  analyses.value = await apiRequest<any[]>(`/analyses${q}`);
  if (props.focusAssetId) {
    const found = analyses.value.find((a) => a.asset_id === props.focusAssetId);
    if (found) {
      await selectAnalysis(found);
      return;
    }
  }
  if (!current.value && analyses.value.length > 0) {
    await selectAnalysis(analyses.value[0]);
  }
}

async function selectAnalysis(item: any | null) {
  if (!item) return;
  current.value = item;
  activeSegIdx.value = 0;
  otcData.value = item.highlights?.otc12_semantic || null;
  try {
    const pv = await apiRequest<{ preview_url: string }>(`/assets/${item.asset_id}/preview-url`);
    videoUrl.value = pv.preview_url;
  } catch {
    videoUrl.value = "";
  }
  if (viewMode.value === "otc12" && !otcData.value) {
    await runOtc12(item.asset_id, false);
  } else if (viewMode.value === "segments7") {
    await nextTick();
    renderChart();
    const firstSlot = item.segments?.[0]?.slot;
    if (firstSlot) {
      loadSegmentSplit(item.asset_id, firstSlot);
    }
  }
}

function pickSegment(idx: number) {
  activeSegIdx.value = idx;
  const seg = current.value?.segments?.[idx];
  if (seg && videoRef.value && Number.isFinite(seg.start_sec)) {
    try {
      videoRef.value.currentTime = seg.start_sec;
    } catch {
      // ignore if placeholder video not loaded
    }
  }
  if (seg && current.value) {
    loadSegmentSplit(current.value.asset_id, seg.slot);
  }
}

async function rerun(assetId: number) {
  startProgress("正在 FFmpeg 抽关键帧 + 调用 Qwen3-VL-Plus 多模态拆解 7 段结构...");
  try {
    const updated = await apiRequest<any>(`/analyses/${assetId}/run?force=true`, { method: "POST" });
    stopProgress(true);
    ElMessage.success("重新解析完成并已更新知识库");
    splitCache.clear();
    await loadList();
    await selectAnalysis(updated);
  } catch (err: any) {
    stopProgress(false);
    ElMessage.error(err?.detail || "解析失败");
  }
}

function renderChart() {
  if (!chartEl.value || !current.value?.highlights?.timeline) return;
  // Guard against hidden tab width=0 causing squished ECharts (图3 bug fix!)
  if (chartEl.value.clientWidth < 120) {
    setupChartObserver();
    return;
  }
  if (chartInstance && chartInstance.getDom() !== chartEl.value) {
    chartInstance.dispose();
    chartInstance = null;
  }
  if (!chartInstance) {
    chartInstance = echarts.init(chartEl.value);
  }
  const tl = current.value.highlights.timeline as any[];
  chartInstance.setOption({
    tooltip: { trigger: "axis" },
    legend: { data: ["点击指数", "点赞指数"], bottom: 0 },
    grid: { top: 20, left: 44, right: 24, bottom: 34 },
    xAxis: { type: "category", data: tl.map((p) => `${p.sec}s`) },
    yAxis: { type: "value", min: 0, max: 100 },
    series: [
      { name: "点击指数", type: "line", smooth: true, data: tl.map((p) => p.click_index), itemStyle: { color: "#ec4899" } },
      { name: "点赞指数", type: "line", smooth: true, data: tl.map((p) => p.like_index), itemStyle: { color: "#f59e0b" } },
    ],
  });
  chartInstance.resize();
  setupChartObserver();
}

function setupChartObserver() {
  if (!chartEl.value || chartResizeObserver) return;
  chartResizeObserver = new ResizeObserver((entries) => {
    const w = entries[0]?.contentRect?.width || 0;
    if (w >= 120) {
      if (!chartInstance && current.value?.highlights?.timeline) {
        renderChart();
      } else {
        chartInstance?.resize();
      }
    }
  });
  chartResizeObserver.observe(chartEl.value);
}

watch(
  () => props.focusAssetId,
  () => {
    if (props.focusAssetId) loadList();
  }
);

onMounted(loadList);
onBeforeUnmount(() => {
  stopProgress(false);
  chartResizeObserver?.disconnect();
  chartResizeObserver = null;
  chartInstance?.dispose();
  chartInstance = null;
});

defineExpose({ reload: loadList });
</script>

<style scoped>
.workspace-switch-bar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 14px;
  padding-bottom: 10px;
  border-bottom: 1px solid #e5e7eb;
}
.top-bar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 14px;
}
.left-tools {
  display: flex;
  gap: 8px;
}
.card-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
}
.seg-strip {
  display: grid;
  grid-template-columns: repeat(7, minmax(0, 1fr));
  gap: 8px;
  margin-bottom: 14px;
}
.seg-card {
  border: 1px solid #e5e7eb;
  border-radius: 8px;
  padding: 8px;
  cursor: pointer;
  background: #f9fafb;
  transition: all 0.15s;
}
.seg-card.active {
  background: #111827;
  color: #fff;
  border-color: #111827;
}
.seg-slot {
  font-size: 11px;
  opacity: 0.75;
}
.seg-label {
  font-size: 13px;
  font-weight: 600;
  margin: 4px 0;
}
.seg-time {
  font-size: 11px;
  opacity: 0.7;
}
.seg-detail {
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  padding: 12px 14px;
  margin-bottom: 14px;
}
.seg-detail-head {
  display: flex;
  justify-content: space-between;
  margin-bottom: 8px;
}
.seg-detail p {
  margin: 6px 0;
  font-size: 13px;
  line-height: 1.6;
}
.time-badge {
  font-size: 12px;
  color: #64748b;
}
.chart-box {
  width: 100%;
  height: 190px;
}
.asr-box {
  margin-top: 12px;
  padding: 10px 12px;
  background: #fffbeb;
  border-radius: 6px;
}
.asr-title {
  font-size: 12px;
  font-weight: 600;
  color: #92400e;
  margin-bottom: 4px;
}
.asr-text {
  font-size: 13px;
  color: #374151;
  line-height: 1.6;
}
.otc-toolbar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 10px;
}
.otc-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
  max-height: 430px;
  overflow-y: auto;
}
.otc-card {
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  padding: 10px 12px;
}
.otc-card-head {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 6px;
}
.otc-time {
  font-size: 12px;
  font-weight: 600;
  color: #0f172a;
}
.otc-slices {
  font-size: 11px;
  color: #64748b;
}
.otc-text {
  font-size: 13px;
  color: #1e293b;
  line-height: 1.6;
}
.ai-progress-box {
  margin-bottom: 12px;
  padding: 10px 12px;
  background: #eff6ff;
  border: 1px solid #bfdbfe;
  border-radius: 8px;
}
.ai-progress-label {
  display: flex;
  justify-content: space-between;
  font-size: 12px;
  color: #1d4ed8;
  font-weight: 600;
  margin-bottom: 6px;
}
.split-preview-row {
  margin-bottom: 14px;
}
.split-panel {
  border: 1px solid #e2e8f0;
  background: #f8fafc;
  border-radius: 8px;
  padding: 10px 12px;
  min-height: 150px;
}
.split-panel-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  font-size: 12px;
  color: #0f172a;
  margin-bottom: 8px;
}
.split-loading {
  display: flex;
  flex-direction: column;
  gap: 8px;
  font-size: 12px;
  color: #475569;
  padding: 20px 8px;
}
.bgm-preview-body {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding-top: 8px;
}
.split-meta {
  font-size: 11px;
  color: #64748b;
  margin-top: 4px;
}
.split-empty {
  font-size: 12px;
  color: #94a3b8;
  padding: 28px 8px;
  text-align: center;
}
.split-dl-btn {
  font-size: 12px;
  color: #2563eb;
  text-decoration: none;
  padding: 2px 8px;
  border: 1px solid #bfdbfe;
  border-radius: 4px;
  background: #eff6ff;
}
.split-dl-btn:hover {
  background: #dbeafe;
}
.stem-label {
  font-size: 12px;
  font-weight: 600;
  color: #334155;
}
.stems-box {
  margin-top: 8px;
  padding: 8px;
  background: #ffffff;
  border: 1px solid #e2e8f0;
  border-radius: 6px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.stem-row {
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.stem-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
}
</style>
