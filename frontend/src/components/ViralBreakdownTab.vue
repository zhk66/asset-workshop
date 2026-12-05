<template>
  <div class="breakdown-wrap">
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
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import * as echarts from "echarts";
import { ElMessage } from "element-plus";
import { apiRequest } from "../api/client";

const props = defineProps<{ focusAssetId?: number | null }>();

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

const activeSeg = computed(() => current.value?.segments?.[activeSegIdx.value] ?? null);

async function runOtc12(assetId: number, force = false) {
  otcLoading.value = true;
  try {
    otcData.value = await apiRequest<any>(`/analyses/${assetId}/otc12-semantic`, {
      method: "POST",
      body: JSON.stringify({ force }),
    });
  } catch (err: any) {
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
}

async function rerun(assetId: number) {
  try {
    const updated = await apiRequest<any>(`/analyses/${assetId}/run?force=true`, { method: "POST" });
    ElMessage.success("重新解析完成并已更新知识库");
    await loadList();
    await selectAnalysis(updated);
  } catch (err: any) {
    ElMessage.error(err?.detail || "解析失败");
  }
}

function renderChart() {
  if (!chartEl.value || !current.value?.highlights?.timeline) return;
  if (!chartInstance) {
    chartInstance = echarts.init(chartEl.value);
  }
  const tl = current.value.highlights.timeline as any[];
  chartInstance.setOption({
    tooltip: { trigger: "axis" },
    legend: { data: ["点击指数", "点赞指数"], bottom: 0 },
    grid: { top: 20, left: 40, right: 20, bottom: 32 },
    xAxis: { type: "category", data: tl.map((p) => `${p.sec}s`) },
    yAxis: { type: "value", min: 0, max: 100 },
    series: [
      { name: "点击指数", type: "line", smooth: true, data: tl.map((p) => p.click_index), itemStyle: { color: "#ec4899" } },
      { name: "点赞指数", type: "line", smooth: true, data: tl.map((p) => p.like_index), itemStyle: { color: "#f59e0b" } },
    ],
  });
}

watch(
  () => props.focusAssetId,
  () => {
    if (props.focusAssetId) loadList();
  }
);

onMounted(loadList);
onBeforeUnmount(() => {
  chartInstance?.dispose();
  chartInstance = null;
});

defineExpose({ reload: loadList });
</script>

<style scoped>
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
</style>
