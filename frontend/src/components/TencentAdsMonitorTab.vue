<template>
  <div class="ads-monitor">
    <!-- Data-Dense Dashboard KPI Summary Strip (7 Transition Alerts) -->
    <div class="kpi-strip">
      <div class="kpi-card kpi-danger">
        <div class="kpi-label">① P0 主体拒审红灯（&gt; 30%）</div>
        <div class="kpi-value">{{ alertsSummary?.p0_subject_count ?? 0 }} 个主体</div>
        <div class="kpi-sub">总拒审 {{ rejTotal }} 条 · Top: {{ topReasonLabel }}</div>
      </div>
      <div class="kpi-card kpi-warning">
        <div class="kpi-label">② ROI 低于保本线预警</div>
        <div class="kpi-value">{{ alertsSummary?.roi_below_count ?? 0 }} 条创意</div>
        <div class="kpi-sub">默认保本线 {{ alertsSummary?.default_break_even_roi ?? 1.5 }}</div>
      </div>
      <div class="kpi-card kpi-success">
        <div class="kpi-label">③ 起量爆款（日耗 ≥ ¥3000）</div>
        <div class="kpi-value">{{ alertsSummary?.hot_over_3000_count ?? 0 }} 条</div>
        <div class="kpi-sub">均 ROI {{ avgMetricsRoi.toFixed(2) }} · 一键裂变</div>
      </div>
      <div class="kpi-card kpi-danger">
        <div class="kpi-label">⑤ 账户余额 &lt; 2 日均耗</div>
        <div class="kpi-value">{{ alertsSummary?.low_balance_count ?? 0 }} 个账户</div>
        <div class="kpi-sub">防止欠费停投（点上方录入余额）</div>
      </div>
      <div class="kpi-card kpi-warning">
        <div class="kpi-label">⑥ 今日限单上限核对</div>
        <div class="kpi-value">{{ alertsSummary?.daily_cap_count ?? 0 }} 个预警</div>
        <div class="kpi-sub">单日转化 ≥ 85% 限单即亮黄</div>
      </div>
      <div class="kpi-card kpi-danger">
        <div class="kpi-label">⑦ 日消耗环比 ±50% P0</div>
        <div class="kpi-value">{{ alertsSummary?.spend_fluctuation_count ?? 0 }} 个波动</div>
        <div class="kpi-sub">监控 {{ metTotal }} 条 · 累计 ¥{{ totalMetricsCost.toLocaleString("zh-CN", { maximumFractionDigits: 0 }) }}</div>
      </div>
    </div>

    <!-- 起量爆款一键发起裂变分单条（单素材日耗 >= 3000 自动高亮） -->
    <div v-if="alertsSummary?.hot_creatives_over_3000?.length" class="hot-fission-bar">
      <div class="hot-head">
        <el-tag type="success" effect="dark" size="small">起量爆款 · 日耗 ≥ ¥3000</el-tag>
        <span style="font-size: 12px; color: #166534">建议立即发起裂变迭代分单</span>
      </div>
      <div class="hot-chips">
        <div v-for="h in alertsSummary.hot_creatives_over_3000.slice(0, 5)" :key="h.creative_id" class="hot-chip">
          <span>
            <strong>{{ h.component_name }}</strong>
            （日耗 ¥{{ h.max_daily_cost }} / ROI {{ h.roi }}）
          </span>
          <el-button size="small" type="success" @click="emit('fission-dispatch', h)">一键发起裂变分单</el-button>
        </div>
      </div>
    </div>

    <div class="top-export-bar">
      <div style="display: flex; align-items: center; gap: 8px; flex-wrap: wrap">
        <el-date-picker
          v-model="exportDate"
          type="date"
          value-format="YYYY-MM-DD"
          placeholder="选择归档/导出日期（默认昨天）"
          size="small"
          style="width: 190px"
        />
        <el-button type="success" size="small" :loading="exporting" @click="exportDailyReport">
          一键导出昨日结构化表格 + 优化建议（同步归档 NAS）
        </el-button>
        <el-button type="warning" size="small" plain @click="openGuardrails">
          查看生成必读合规红线文件（自动去重）
        </el-button>
        <el-button type="primary" size="small" plain @click="acctDialog = true">
          维护账户余额与限单上限（驱动预警⑤⑥）
        </el-button>
      </div>
    </div>

    <el-tabs v-model="subTab" type="card">
      <!-- 1. 实时拒审监控台（含违规秒数 & 违规口播，零截图存储成本） -->
      <el-tab-pane label="实时拒审监控（精准定位ID + 违规秒数 + 拒审原因）" name="rejections">
        <div class="toolbar-row">
          <div class="filters">
            <el-input v-model="rejFilter.uid" placeholder="按 UID (账户ID) 定位" style="width: 165px" clearable @change="loadRejections" />
            <el-input v-model="rejFilter.dcid" placeholder="按 DCID / 组件ID 定位" style="width: 185px" clearable @change="loadRejections" />
            <el-input v-model="rejFilter.keyword" placeholder="搜索拒审原因" style="width: 170px" clearable @change="loadRejections" />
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

        <el-row :gutter="16">
          <el-col :span="16">
            <el-table :data="rejections" size="small" stripe max-height="520">
              <el-table-column label="最后审核时间" width="150">
                <template #default="{ row }">{{ fmtTime(row.reviewed_at || row.report_date) }}</template>
              </el-table-column>
              <el-table-column label="UID (账户)" width="115">
                <template #default="{ row }">
                  <el-button link type="primary" size="small" @click="copyText(row.account_uid)">
                    {{ row.account_uid }}
                  </el-button>
                </template>
              </el-table-column>
              <el-table-column label="DCID (创意ID)" width="130">
                <template #default="{ row }">
                  <el-button link type="success" size="small" @click="copyText(row.creative_id)">
                    {{ row.creative_id }}
                  </el-button>
                </template>
              </el-table-column>
              <el-table-column prop="violation_time_ranges" label="违规秒数" width="115">
                <template #default="{ row }">
                  <el-tag v-if="row.violation_time_ranges" type="danger" size="small">{{ row.violation_time_ranges }}</el-tag>
                  <span v-else>-</span>
                </template>
              </el-table-column>
              <el-table-column prop="violation_speech" label="违规口播" width="150" show-overflow-tooltip />
              <el-table-column prop="reject_reason" label="拒绝原因" min-width="200" show-overflow-tooltip />
              <el-table-column label="修复" width="75">
                <template #default="{ row }">
                  <el-button link type="danger" size="small" @click="jumpToRepair(row)">去修复</el-button>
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
              <div ref="rejectChartEl" style="width: 100%; height: 300px" />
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

      <!-- 2. 核心投放台账 -->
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

      <!-- 3. 拒审视频一键修复并正常上传 -->
      <el-tab-pane label="拒审视频一键修复上传（FFmpeg 体检合格再入库）" name="repair">
        <el-card shadow="never">
          <template #header><span>一键修复拒审视频（规范重编码 H.264/AAC + 裁除违规秒数 + 音画同步 + 响度标准 + 重写 MD5）</span></template>
          <el-form :model="repairForm" label-width="135px" size="small">
            <el-form-item label="选择拒审 MP4">
              <input type="file" accept="video/*" @change="onRepairFileSelect" />
            </el-form-item>
            <el-row :gutter="14">
              <el-col :span="12">
                <el-form-item label="修复后标题"><el-input v-model="repairForm.title" placeholder="自动命名或手动填写" /></el-form-item>
              </el-col>
              <el-col :span="12">
                <el-form-item label="所属产品"><el-input v-model="repairForm.product_name" placeholder="如：草本热敷贴" /></el-form-item>
              </el-col>
            </el-row>
            <el-form-item label="裁除违规秒数(可选)">
              <el-input v-model="repairForm.violation_ranges" placeholder="如：00:00-00:03; 00:30-00:32（留空则保留全片仅做规范修复与去重）" />
            </el-form-item>
            <el-row :gutter="14">
              <el-col :span="8">
                <el-form-item label="轻度去重滤镜">
                  <el-select v-model="repairForm.color_filter" style="width: 100%">
                    <el-option label="自然提亮 (warm_clean)" value="warm_clean" />
                    <el-option label="高清锐化 (cool_sharp)" value="cool_sharp" />
                    <el-option label="高饱和广告风 (vivid_ad)" value="vivid_ad" />
                    <el-option label="不加滤镜" value="none" />
                  </el-select>
                </el-form-item>
              </el-col>
              <el-col :span="8">
                <el-form-item label="去重微裁 + 剥元数据">
                  <el-switch v-model="repairForm.subtle_dedup_crop" active-text="开启" />
                </el-form-item>
              </el-col>
              <el-col :span="8">
                <el-form-item label="音频响度标准化">
                  <el-switch v-model="repairForm.normalize_audio" active-text="防无声/爆音" />
                </el-form-item>
              </el-col>
            </el-row>
            <el-button type="danger" :loading="repairing" @click="submitRepair">
              一键修复并通过体检上传入库
            </el-button>
          </el-form>

          <div v-if="repairResult" class="repair-report">
            <el-alert
              type="success"
              :title="`修复成功并通过正常视频强制体检！新 MD5：${repairResult.repair_report.after_md5}`"
              show-icon
              :closable="false"
              style="margin-bottom: 12px"
            >
              <div style="font-size: 12px">
                修复前：{{ repairResult.repair_report.before_meta.duration_sec }}s ({{ repairResult.repair_report.before_meta.video_codec }})
                → 修复后：{{ repairResult.repair_report.after_meta.duration_sec }}s ({{ repairResult.repair_report.after_meta.video_codec }} / {{ repairResult.repair_report.after_meta.pix_fmt }} / {{ repairResult.repair_report.after_meta.audio_codec }})
                · MD5 已重置：{{ repairResult.repair_report.md5_changed ? "是" : "否" }}
              </div>
            </el-alert>
            <video :src="repairResult.asset.preview_url" controls style="width: 100%; max-height: 360px; background: #000" />
          </div>
        </el-card>
      </el-tab-pane>

      <!-- 4. 运营 & 剪辑消耗与 ROI 双榜单（点人下钻明细） -->
      <el-tab-pane label="消耗与 ROI 双榜单（运营榜 / 剪辑榜点人下钻）" name="leaderboards">
        <div class="toolbar-row">
          <div class="filters">
            <el-radio-group v-model="boardRole" size="small">
              <el-radio-button value="operator">运营消耗与 ROI 榜</el-radio-button>
              <el-radio-button value="editor">剪辑消耗与 ROI 榜</el-radio-button>
            </el-radio-group>
            <el-tag size="small" type="info">当前数据范围：{{ leaderboards.group_scope || "全公司" }}</el-tag>
            <el-button size="small" @click="loadLeaderboards">刷新榜单</el-button>
          </div>
        </div>
        <el-table :data="activeLeaderboardRows" size="small" stripe>
          <el-table-column type="index" label="排名" width="60" />
          <el-table-column prop="group_name" label="所属小组" width="110" />
          <el-table-column prop="display_name" :label="boardRole === 'operator' ? '运营姓名' : '剪辑姓名'" width="130" />
          <el-table-column prop="asset_count" label="关联投放素材数" width="125" />
          <el-table-column prop="total_cost" label="累计消耗(元)" width="125" sortable />
          <el-table-column prop="total_revenue" label="累计流水(元)" width="125" />
          <el-table-column prop="conversions" label="累计转化" width="95" />
          <el-table-column label="综合 ROI" width="100" sortable prop="roi">
            <template #default="{ row }">
              <el-tag size="small" :type="row.roi >= 1.5 ? 'success' : 'warning'">{{ row.roi }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column label="明细下钻" width="120">
            <template #default="{ row }">
              <el-button link type="primary" size="small" @click="openPersonDetail(boardRole, row.user_id)">
                查看消耗/ROI明细
              </el-button>
            </template>
          </el-table-column>
        </el-table>
      </el-tab-pane>

      <!-- 5. 剪辑产能与质量绩效统计（按小组/个人日周月导出） -->
      <el-tab-pane label="剪辑绩效统计与导出（单剪≥30/天 · 1=10混拼 · 返工/过审率）" name="editor_perf">
        <div class="toolbar-row">
          <div class="filters">
            <el-radio-group v-model="perfPeriod" size="small" @change="loadEditorPerf">
              <el-radio-button value="day">今日</el-radio-button>
              <el-radio-button value="week">近 7 天（周）</el-radio-button>
              <el-radio-button value="month">近 30 天（月）</el-radio-button>
            </el-radio-group>
            <el-button size="small" @click="loadEditorPerf">刷新</el-button>
            <el-button size="small" type="success" @click="exportEditorPerfCsv">导出 CSV / Excel</el-button>
          </div>
        </div>
        <el-table :data="editorPerfItems" size="small" stripe>
          <el-table-column prop="group_name" label="小组" width="100" />
          <el-table-column prop="editor_name" label="剪辑姓名" width="110" />
          <el-table-column label="单剪短片数 (日均≥30)" width="165">
            <template #default="{ row }">
              {{ row.single_clips_count }} 条
              <el-tag size="small" :type="row.meets_daily_30_target ? 'success' : 'warning'" style="margin-left: 4px">
                日均 {{ row.daily_avg_clips }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column label="交付数 / 折算混拼(1=10)" width="170">
            <template #default="{ row }">
              {{ row.delivered_outputs_count }} 个（= <strong>{{ row.remix_equivalent_count }}</strong> 条混拼）
            </template>
          </el-table-column>
          <el-table-column label="返工次数 / 返工率" width="145">
            <template #default="{ row }">
              {{ row.rework_count }} 次（{{ (row.rework_rate * 100).toFixed(1) }}%）
            </template>
          </el-table-column>
          <el-table-column label="过审率 (过审/总量)" width="150">
            <template #default="{ row }">
              {{ row.audit_passed_count }}/{{ row.audit_total }}（{{ (row.pass_rate * 100).toFixed(1) }}%）
            </template>
          </el-table-column>
          <el-table-column label="近期返工原因" min-width="200" show-overflow-tooltip>
            <template #default="{ row }">{{ (row.rework_reasons || []).join("；") || "-" }}</template>
          </el-table-column>
        </el-table>
      </el-tab-pane>
    </el-tabs>

    <!-- 榜单点人下钻明细弹窗 -->
    <el-dialog v-model="personDetailDialog" :title="`${personDetail?.display_name || ''}（${personDetail?.group_name || ''}）消耗与 ROI 明细`" width="740px">
      <div v-if="personDetail" style="margin-bottom: 10px; font-size: 13px">
        累计消耗 <strong>¥{{ personDetail.total_cost }}</strong> · 累计流水 <strong>¥{{ personDetail.total_revenue }}</strong> · 综合 ROI <strong>{{ personDetail.roi }}</strong>
      </div>
      <el-table :data="personDetail?.items || []" size="small" stripe>
        <el-table-column prop="asset_id" label="素材ID" width="75" />
        <el-table-column prop="title" label="成片名称" min-width="190" show-overflow-tooltip />
        <el-table-column prop="product_name" label="产品" width="110" />
        <el-table-column prop="cost" label="消耗(元)" width="95" />
        <el-table-column prop="conversions" label="转化" width="75" />
        <el-table-column prop="roi" label="ROI" width="80" />
        <el-table-column prop="latest_date" label="最近数据日" width="105" />
      </el-table>
    </el-dialog>

    <!-- 维护账户余额与限单上限弹窗 -->
    <el-dialog v-model="acctDialog" title="维护投放账户余额与今日限单上限（驱动预警 ⑤⑥）" width="460px">
      <el-form :model="acctForm" label-width="115px" size="small">
        <el-form-item label="账户 UID" required><el-input v-model="acctForm.external_account_id" placeholder="如：40118822" /></el-form-item>
        <el-form-item label="账户名称" required><el-input v-model="acctForm.account_name" placeholder="如：大健康主户01" /></el-form-item>
        <el-form-item label="当前余额(元)"><el-input-number v-model="acctForm.balance_yuan" :min="0" :step="500" style="width: 100%" /></el-form-item>
        <el-form-item label="今日限单上限"><el-input-number v-model="acctForm.daily_order_cap" :min="0" :step="10" style="width: 100%" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="acctDialog = false">取消</el-button>
        <el-button type="primary" :loading="savingAcct" @click="saveAccountHealth">保存并刷新 7 大预警</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="trendDialog" :title="`单条创意消耗趋势 · ${trendCreativeId}`" width="640px">
      <div ref="trendChartEl" style="width: 100%; height: 320px" />
    </el-dialog>

    <el-dialog v-model="exportDialog" :title="`每日归档与优化建议 (${exportSummary?.date || ''})`" width="680px">
      <div v-if="exportSummary">
        <p style="margin-top: 0; font-size: 13px">
          已归档至 NAS/MinIO 目录：<code>{{ exportSummary.archive_prefix }}</code> ·
          消耗 <strong>¥{{ exportSummary.summary.total_cost }}</strong> ·
          转化 <strong>{{ exportSummary.summary.total_conversions }}</strong> ·
          ROI <strong>{{ exportSummary.summary.overall_roi }}</strong> ·
          拒审 <strong>{{ exportSummary.summary.total_rejects }}</strong> 次
        </p>
        <div style="margin-bottom: 12px">
          <a :href="exportSummary.download_url" target="_blank" rel="noopener">
            <el-button type="primary" size="small">下载结构化复盘表格 (CSV/Excel)</el-button>
          </a>
        </div>
        <el-table :data="exportSummary.top_advice" size="small" stripe>
          <el-table-column prop="rule" label="高发拒审规则" min-width="180" show-overflow-tooltip />
          <el-table-column prop="count" label="次数" width="65" />
          <el-table-column prop="violation_seconds" label="违规秒数" width="100" />
          <el-table-column prop="advice" label="可执行修改建议" min-width="200" />
        </el-table>
      </div>
    </el-dialog>

    <el-dialog v-model="grDialog" title="生成视频必读 · 去重合规红线文件 (compliance_guardrails.md)" width="680px">
      <pre style="white-space: pre-wrap; max-height: 460px; overflow-y: auto; font-size: 12px; background: #f8fafc; padding: 12px">{{ guardrailMd }}</pre>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref } from "vue";
import * as echarts from "echarts";
import { ElMessage } from "element-plus";
import { apiRequest } from "../api/client";

const emit = defineEmits<{ (e: "fission-dispatch", item: any): void }>();

const subTab = ref("rejections");
const alertsSummary = ref<any | null>(null);
const autoRefresh = ref(false);
let pollTimer: number | null = null;

const exportDate = ref("");
const exporting = ref(false);
const exportDialog = ref(false);
const exportSummary = ref<any | null>(null);
const grDialog = ref(false);
const guardrailMd = ref("");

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

const topReasonLabel = computed(() => topReasons.value[0]?.trigger_point || "暂无拒审数据");
const topReasonShare = computed(() => {
  const first = topReasons.value[0];
  if (!first) return "导入 XLSX 或接入 Webhook 后自动聚合";
  return `累计 ${first.count} 次 · 占比 ${(Number(first.probability || 0) * 100).toFixed(1)}%`;
});
const totalMetricsCost = computed(() =>
  metrics.value.reduce((sum, r) => sum + Number(r.cost || 0), 0)
);
const avgMetricsRoi = computed(() => {
  if (!metrics.value.length) return 0;
  const sum = metrics.value.reduce((acc, r) => acc + Number(r.roi || 0), 0);
  return sum / metrics.value.length;
});

const trendDialog = ref(false);
const trendCreativeId = ref("");
const trendChartEl = ref<HTMLDivElement | null>(null);
let trendChart: echarts.ECharts | null = null;

const repairFile = ref<File | null>(null);
const repairing = ref(false);
const repairResult = ref<any | null>(null);
const repairForm = reactive({
  title: "",
  product_name: "草本热敷贴",
  violation_ranges: "",
  color_filter: "warm_clean",
  subtle_dedup_crop: true,
  normalize_audio: true,
});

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

function jumpToRepair(row: any) {
  repairForm.violation_ranges = row.violation_time_ranges || "";
  repairForm.title = `修复版-${row.creative_id}`;
  subTab.value = "repair";
}

function onRepairFileSelect(e: Event) {
  const f = (e.target as HTMLInputElement).files?.[0] || null;
  repairFile.value = f;
  if (f && !repairForm.title) {
    repairForm.title = `${f.name.replace(/\.[^/.]+$/, "")}-已修复正常版`;
  }
}

async function submitRepair() {
  if (!repairFile.value) {
    ElMessage.warning("请先选择要修复的拒审 MP4 视频");
    return;
  }
  repairing.value = true;
  repairResult.value = null;
  try {
    const fd = new FormData();
    fd.append("file", repairFile.value);
    fd.append("title", repairForm.title);
    fd.append("product_name", repairForm.product_name);
    fd.append("violation_ranges", repairForm.violation_ranges);
    fd.append("color_filter", repairForm.color_filter);
    fd.append("subtle_dedup_crop", String(repairForm.subtle_dedup_crop));
    fd.append("normalize_audio", String(repairForm.normalize_audio));
    repairResult.value = await apiRequest<any>("/media/repair-rejected-video", { method: "POST", body: fd });
    ElMessage.success("拒审视频一键修复完成并已通过体检入库");
  } catch (err: any) {
    ElMessage.error(err?.detail || "修复失败");
  } finally {
    repairing.value = false;
  }
}

async function exportDailyReport() {
  exporting.value = true;
  try {
    const q = exportDate.value ? `?target_date=${encodeURIComponent(exportDate.value)}` : "";
    exportSummary.value = await apiRequest<any>(`/ads/daily-export${q}`);
    exportDialog.value = true;
    ElMessage.success(`已归档 ${exportSummary.value.date} 数据至 NAS/MinIO 并生成复盘表`);
  } catch (err: any) {
    ElMessage.error(err?.detail || "导出失败");
  } finally {
    exporting.value = false;
  }
}

async function openGuardrails() {
  const res = await apiRequest<any>("/prompts/guardrails");
  guardrailMd.value = res.markdown;
  grDialog.value = true;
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
    ElMessage.success(`导入成功：${res.inserted_records} 条拒审记录，已去重同步至合规红线文件（共 ${res.guardrail_unique_rules} 条）`);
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

const boardRole = ref<"operator" | "editor">("operator");
const leaderboards = ref<any>({ operator_leaderboard: [], editor_leaderboard: [], group_scope: "" });
const activeLeaderboardRows = computed(() =>
  boardRole.value === "operator" ? leaderboards.value.operator_leaderboard || [] : leaderboards.value.editor_leaderboard || []
);
const personDetailDialog = ref(false);
const personDetail = ref<any | null>(null);

const perfPeriod = ref<"day" | "week" | "month">("week");
const editorPerfItems = ref<any[]>([]);

const acctDialog = ref(false);
const savingAcct = ref(false);
const acctForm = reactive({
  external_account_id: "",
  account_name: "",
  balance_yuan: 5000,
  daily_order_cap: 100,
});

async function loadLeaderboards() {
  try {
    leaderboards.value = await apiRequest<any>("/ads/leaderboards");
  } catch {
    // ignore
  }
}

async function openPersonDetail(role: "operator" | "editor", userId: number) {
  try {
    personDetail.value = await apiRequest<any>(`/ads/leaderboards/detail?person_role=${role}&user_id=${userId}`);
    personDetailDialog.value = true;
  } catch (err: any) {
    ElMessage.error(err?.detail || "加载明细失败");
  }
}

async function loadEditorPerf() {
  try {
    const res = await apiRequest<any>(`/ads/editor-performance?period=${perfPeriod.value}`);
    editorPerfItems.value = res.items || [];
  } catch {
    // ignore
  }
}

async function exportEditorPerfCsv() {
  try {
    const token = localStorage.getItem("aw_token") || "";
    const resp = await fetch(`/api/v1/ads/editor-performance?period=${perfPeriod.value}&download=true`, {
      headers: { Authorization: `Bearer ${token}` },
    });
    if (!resp.ok) throw new Error("导出失败");
    const blob = await resp.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `editor_performance_${perfPeriod.value}.csv`;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(url);
  } catch (err: any) {
    ElMessage.error(err?.message || "导出 CSV 失败");
  }
}

async function saveAccountHealth() {
  if (!acctForm.external_account_id.trim() || !acctForm.account_name.trim()) {
    ElMessage.warning("请填写账户 UID 和账户名称");
    return;
  }
  savingAcct.value = true;
  try {
    await apiRequest("/ads/accounts/upsert", { method: "POST", body: JSON.stringify(acctForm) });
    ElMessage.success("账户余额与限单上限已更新");
    acctDialog.value = false;
    await loadAlertsSummary();
  } catch (err: any) {
    ElMessage.error(err?.detail || "保存失败");
  } finally {
    savingAcct.value = false;
  }
}

async function loadAlertsSummary() {
  try {
    alertsSummary.value = await apiRequest<any>("/ads/alerts-summary");
  } catch {
    alertsSummary.value = null;
  }
}

onMounted(async () => {
  await Promise.all([loadRejections(), loadMetrics(), loadAlertsSummary(), loadLeaderboards(), loadEditorPerf()]);
});

onBeforeUnmount(() => {
  if (pollTimer) window.clearInterval(pollTimer);
  rejectChart?.dispose();
  trendChart?.dispose();
});
</script>

<style scoped>
.kpi-strip {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
  margin-bottom: 14px;
}
.kpi-card {
  background: #ffffff;
  border: 1px solid #e2e8f0;
  border-left: 4px solid #2563eb;
  border-radius: 10px;
  padding: 14px 16px;
  box-shadow: 0 1px 2px rgba(15, 23, 42, 0.04);
  transition: transform 150ms ease, box-shadow 150ms ease;
}
.kpi-card:hover {
  box-shadow: 0 6px 16px rgba(15, 23, 42, 0.06);
}
.kpi-danger { border-left-color: #dc2626; }
.kpi-warning { border-left-color: #d97706; }
.kpi-primary { border-left-color: #2563eb; }
.kpi-success { border-left-color: #16a34a; }
.kpi-label {
  font-size: 12px;
  font-weight: 600;
  color: #64748b;
  margin-bottom: 6px;
}
.kpi-value {
  font-size: 24px;
  font-weight: 700;
  color: #0f172a;
  font-variant-numeric: tabular-nums;
  line-height: 1.2;
}
.kpi-value-text {
  font-size: 16px;
  line-height: 29px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.kpi-sub {
  font-size: 11.5px;
  color: #64748b;
  margin-top: 6px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
@media (max-width: 1100px) {
  .kpi-strip {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
.top-export-bar {
  margin-bottom: 14px;
  padding: 11px 16px;
  background: #ffffff;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  box-shadow: 0 1px 2px rgba(15, 23, 42, 0.03);
}
.hot-fission-bar {
  margin-bottom: 14px;
  padding: 10px 14px;
  background: #f0fdf4;
  border: 1px solid #86efac;
  border-radius: 10px;
}
.hot-head {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 8px;
}
.hot-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.hot-chip {
  display: flex;
  align-items: center;
  gap: 10px;
  background: #ffffff;
  border: 1px solid #bbf7d0;
  border-radius: 8px;
  padding: 6px 10px;
  font-size: 12px;
}
.toolbar-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 12px;
  padding: 11px 14px;
  background: #ffffff;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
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
.repair-report {
  margin-top: 16px;
}
</style>
