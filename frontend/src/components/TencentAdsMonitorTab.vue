<template>
  <div class="ads-monitor">
    <el-tabs v-model="subTab" type="card">
      <!-- 1. 实时拒审监控台 -->
      <el-tab-pane label="实时拒审监控（精简定位ID + 拒审原因 + 时间）" name="rejections">
        <div class="toolbar-row">
          <div class="filters">
            <el-input v-model="rejFilter.uid" placeholder="按 UID (账户ID) 定位" style="width: 170px" clearable @change="loadRejections" />
            <el-input v-model="rejFilter.dcid" placeholder="按 DCID / 组件ID 定位" style="width: 190px" clearable @change="loadRejections" />
            <el-input v-model="rejFilter.keyword" placeholder="搜索拒审原因" style="width: 180px" clearable @change="loadRejections" />
            <el-button type="primary" plain @click="loadRejections">刷新监控</el-button>
            <el-switch v-model="autoRefresh" active-text="30s 实时轮询" @change="toggleAutoRefresh" />
          </div>
          <div class="import-actions">
            <input ref="xlsxInput" type="file" accept=".xlsx" style="display: none" @change="onUploadRejectXlsx" />
            <el-button type="warning" :loading="importingXlsx" @click="xlsxInput?.click()">
              导入腾讯拒审 XLSX
            </el-button>
          </div>
        </div>

        <el-alert
          type="info"
          show-icon
          :closable="false"
          style="margin-bottom: 12px"
          title="API 实时推送与轮询双通道已就绪"
          description="Webhook 实时接收地址：POST /api/v1/ads/tencent/webhook（官方 sha1 验签）；内网定时轮询：POST /api/v1/ads/tencent/poll-now。已过滤掉服务商/行业/指纹等 11 列杂项，只保留精准定位 ID、拒审原因与时间。"
        />

        <el-row :gutter="16">
          <el-col :span="16">
            <el-table :data="rejections" size="small" stripe max-height="520">
              <el-table-column label="最后审核时间" width="155">
                <template #default="{ row }">{{ fmtTime(row.reviewed_at || row.report_date) }}</template>
              </el-table-column>
              <el-table-column label="UID (账户)" width="120">
                <template #default="{ row }">
                  <el-button link type="primary" size="small" @click="copyText(row.account_uid)">
                    {{ row.account_uid }}
                  </el-button>
                </template>
              </el-table-column>
              <el-table-column prop="account_name" label="客户名称" width="130" show-overflow-tooltip />
              <el-table-column label="DCID (创意ID)" width="135">
                <template #default="{ row }">
                  <el-button link type="success" size="small" @click="copyText(row.creative_id)">
                    {{ row.creative_id }}
                  </el-button>
                </template>
              </el-table-column>
              <el-table-column prop="ad_id" label="AID" width="130" show-overflow-tooltip />
              <el-table-column prop="component_id" label="组件ID" width="140" show-overflow-tooltip />
              <el-table-column prop="reject_reason" label="拒绝原因" min-width="220" show-overflow-tooltip />
              <el-table-column label="来源" width="85">
                <template #default="{ row }">
                  <el-tag size="small" :type="row.source === 'tencent_webhook' ? 'danger' : 'info'">
                    {{ row.source === "tencent_webhook" ? "实时推送" : "报表导入" }}
                  </el-tag>
                </template>
              </el-table-column>
            </el-table>
            <div class="pager-bar">
              <el-pagination
                v-model:current-page="rejPage"
                :page-size="30"
                :total="rejTotal"
                layout="total, prev, pager, next"
                @current-change="loadRejections"
              />
            </div>
          </el-col>

          <el-col :span="8">
            <el-card shadow="never">
              <template #header><span>Top 拒审点 &amp; 动态拒审概率</span></template>
              <div ref="rejectChartEl" style="width: 100%; height: 320px" />
              <el-table :data="topReasons" size="small" max-height="220" style="margin-top: 8px">
                <el-table-column prop="trigger_point" label="拒审点" show-overflow-tooltip />
                <el-table-column prop="count" label="次数" width="60" />
                <el-table-column label="占比" width="65">
                  <template #default="{ row }">{{ (row.probability * 100).toFixed(1) }}%</template>
                </el-table-column>
              </el-table>
            </el-card>
          </el-col>
        </el-row>
      </el-tab-pane>

      <!-- 2. 核心投放台账（消耗 / 转化 / ROI / 初次投放时间） -->
      <el-tab-pane label="核心消耗看板（消耗 / 转化 / ROI / 初次投放时间）" name="metrics">
        <div class="toolbar-row">
          <div class="filters">
            <el-input v-model="metFilter.keyword" placeholder="搜索组件名 / 创意ID / UID" style="width: 210px" clearable @change="loadMetrics" />
            <el-input-number v-model="metFilter.min_cost" :min="0" :step="100" size="small" placeholder="最低消耗" />
            <el-button type="primary" plain @click="loadMetrics">筛选</el-button>
          </div>
          <div class="import-actions">
            <input ref="csvInput" type="file" accept=".csv" style="display: none" @change="onUploadMetricsCsv" />
            <el-button type="primary" :loading="importingCsv" @click="csvInput?.click()">
              导入腾讯创意报表 CSV
            </el-button>
          </div>
        </div>

        <el-table :data="metrics" size="small" stripe>
          <el-table-column prop="component_name" label="创意组件名称" min-width="180" show-overflow-tooltip />
          <el-table-column prop="creative_id" label="创意ID" width="130" />
          <el-table-column prop="component_id" label="组件ID" width="145" />
          <el-table-column prop="first_launch_date" label="初次投放时间" width="115" />
          <el-table-column prop="account_count" label="投放账户数" width="95" />
          <el-table-column prop="total_cost" label="总消耗(元)" width="105" sortable />
          <el-table-column prop="total_conversions" label="总转化" width="80" />
          <el-table-column prop="roi" label="ROI" width="80" sortable />
          <el-table-column label="CTR / CVR" width="120">
            <template #default="{ row }">{{ row.avg_ctr }}% / {{ row.avg_cvr }}%</template>
          </el-table-column>
          <el-table-column label="趋势" width="90">
            <template #default="{ row }">
              <el-button link type="primary" size="small" @click="openTrend(row.creative_id)">消耗曲线</el-button>
            </template>
          </el-table-column>
        </el-table>
        <div class="pager-bar">
          <el-pagination
            v-model:current-page="metPage"
            :page-size="30"
            :total="metTotal"
            layout="total, prev, pager, next"
            @current-change="loadMetrics"
          />
        </div>
      </el-tab-pane>
    </el-tabs>

    <el-dialog v-model="trendDialog" :title="`单条创意消耗趋势 · ${trendCreativeId}`" width="640px">
      <div ref="trendChartEl" style="width: 100%; height: 320px" />
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { nextTick, onBeforeUnmount, onMounted, reactive, ref } from "vue";
import * as echarts from "echarts";
import { ElMessage } from "element-plus";
import { apiRequest } from "../api/client";

const subTab = ref("rejections");
const autoRefresh = ref(false);
let pollTimer: number | null = null;

const xlsxInput = ref<HTMLInputElement | null>(null);
const csvInput = ref<HTMLInputElement | null>(null);
const importingXlsx = ref(false);
const importingCsv = ref(false);

const rejFilter = reactive({ uid: "", dcid: "", keyword: "" });
const rejPage = ref(1);
const rejTotal = ref(0);
const rejections = ref<any[]>([]);
const topReasons = ref<any[]>([]);
const rejectChartEl = ref<HTMLDivElement | null>(null);
let rejectChart: echarts.ECharts | null = null;

const metFilter = reactive({ keyword: "", min_cost: 0 });
const metPage = ref(1);
const metTotal = ref(0);
const metrics = ref<any[]>([]);

const trendDialog = ref(false);
const trendCreativeId = ref("");
const trendChartEl = ref<HTMLDivElement | null>(null);
let trendChart: echarts.ECharts | null = null;

function fmtTime(val: string | null) {
  if (!val) return "-";
  return val.replace("T", " ").slice(0, 19);
}

async function copyText(val: string) {
  try {
    await navigator.clipboard.writeText(val);
    ElMessage.success(`已复制 ID：${val}`);
  } catch {
    ElMessage.info(val);
  }
}

async function loadRejections() {
  const qs = new URLSearchParams({ page: String(rejPage.value), page_size: "30" });
  if (rejFilter.uid) qs.set("uid", rejFilter.uid);
  if (rejFilter.dcid) qs.set("dcid", rejFilter.dcid);
  if (rejFilter.keyword) qs.set("keyword", rejFilter.keyword);
  const res = await apiRequest<any>(`/ads/rejections?${qs.toString()}`);
  rejTotal.value = res.total;
  rejections.value = res.items;
  topReasons.value = res.top_reasons;
  await nextTick();
  renderRejectChart();
}

function renderRejectChart() {
  if (!rejectChartEl.value) return;
  if (!rejectChart) rejectChart = echarts.init(rejectChartEl.value);
  const top6 = topReasons.value.slice(0, 6).reverse();
  rejectChart.setOption({
    tooltip: { trigger: "axis" },
    grid: { top: 10, left: 10, right: 35, bottom: 20, containLabel: true },
    xAxis: { type: "value" },
    yAxis: {
      type: "category",
      data: top6.map((r) => (r.trigger_point.length > 12 ? r.trigger_point.slice(0, 12) + "…" : r.trigger_point)),
    },
    series: [{ type: "bar", data: top6.map((r) => r.count), itemStyle: { color: "#ef4444" } }],
  });
}

async function onUploadRejectXlsx(e: Event) {
  const file = (e.target as HTMLInputElement).files?.[0];
  if (!file) return;
  importingXlsx.value = true;
  try {
    const fd = new FormData();
    fd.append("file", file);
    const res = await apiRequest<any>("/ads/import-rejects", { method: "POST", body: fd });
    ElMessage.success(`导入成功：${res.inserted_records} 条拒审记录，已同步更新 ${res.updated_trigger_points} 个高频拒审点概率`);
    await loadRejections();
  } catch (err: any) {
    ElMessage.error(err?.detail || "导入失败");
  } finally {
    importingXlsx.value = false;
    if (xlsxInput.value) xlsxInput.value.value = "";
  }
}

async function loadMetrics() {
  const qs = new URLSearchParams({ page: String(metPage.value), page_size: "30" });
  if (metFilter.keyword) qs.set("keyword", metFilter.keyword);
  if (metFilter.min_cost > 0) qs.set("min_cost", String(metFilter.min_cost));
  const res = await apiRequest<any>(`/ads/metrics/summary?${qs.toString()}`);
  metTotal.value = res.total;
  metrics.value = res.items;
}

async function onUploadMetricsCsv(e: Event) {
  const file = (e.target as HTMLInputElement).files?.[0];
  if (!file) return;
  importingCsv.value = true;
  try {
    const fd = new FormData();
    fd.append("file", file);
    const res = await apiRequest<any>("/ads/import-metrics", { method: "POST", body: fd });
    ElMessage.success(`CSV 导入完成：入库 ${res.imported_rows} 条核心记录（跳过 ${res.skipped_rows} 条）`);
    await loadMetrics();
  } catch (err: any) {
    ElMessage.error(err?.detail || "CSV 导入失败");
  } finally {
    importingCsv.value = false;
    if (csvInput.value) csvInput.value.value = "";
  }
}

async function openTrend(creativeId: string) {
  trendCreativeId.value = creativeId;
  trendDialog.value = true;
  const rows = await apiRequest<any[]>(`/ads/metrics/trend?creative_id=${encodeURIComponent(creativeId)}`);
  await nextTick();
  if (!trendChartEl.value) return;
  if (!trendChart) trendChart = echarts.init(trendChartEl.value);
  trendChart.setOption({
    tooltip: { trigger: "axis" },
    legend: { data: ["消耗(元)", "ROI"] },
    xAxis: { type: "category", data: rows.map((r) => r.date) },
    yAxis: [{ type: "value", name: "消耗" }, { type: "value", name: "ROI" }],
    series: [
      { name: "消耗(元)", type: "bar", data: rows.map((r) => r.cost), itemStyle: { color: "#3b82f6" } },
      { name: "ROI", type: "line", yAxisIndex: 1, data: rows.map((r) => r.roi), itemStyle: { color: "#10b981" } },
    ],
  });
}

function toggleAutoRefresh(enabled: boolean) {
  if (pollTimer) {
    window.clearInterval(pollTimer);
    pollTimer = null;
  }
  if (enabled) {
    pollTimer = window.setInterval(loadRejections, 30000);
  }
}

onMounted(async () => {
  await Promise.all([loadRejections(), loadMetrics()]);
});

onBeforeUnmount(() => {
  if (pollTimer) window.clearInterval(pollTimer);
  rejectChart?.dispose();
  trendChart?.dispose();
});
</script>

<style scoped>
.toolbar-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 12px;
  gap: 10px;
  flex-wrap: wrap;
}
.filters {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.pager-bar {
  margin-top: 12px;
  display: flex;
  justify-content: flex-end;
}
</style>
