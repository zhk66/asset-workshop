<template>
  <div class="wf-shell">
    <!-- Left: Dark Infinite Interactive Workflow Canvas (#0F0F0F) -->
    <div class="wf-canvas-pane">
      <div class="wf-canvas-topbar">
        <div class="wf-title-group">
          <span class="wf-dot" />
          <span class="wf-title">Agent 工作流画布 · 两段式确认闭环</span>
          <el-tag v-if="stage === 'awaiting_stage1_confirm'" size="small" type="warning" effect="dark">
            第 1 阶段 · 待人工核对文本（0 算力）
          </el-tag>
          <el-tag v-else-if="stage === 'stage2_completed'" size="small" type="success" effect="dark">
            第 2 阶段已完成
          </el-tag>
          <el-tag v-else size="small" type="info" effect="dark">就绪 · 请在右侧选择参考视频启动</el-tag>
        </div>
        <div class="wf-toolbar-btns">
          <el-button size="small" class="dark-btn" @click="doFitView">居中适配</el-button>
          <el-button size="small" class="dark-btn" @click="doZoomIn">放大</el-button>
          <el-button size="small" class="dark-btn" @click="doZoomOut">缩小</el-button>
        </div>
      </div>

      <div class="wf-flow-host">
        <VueFlow
          v-model:nodes="flowNodes"
          v-model:edges="flowEdges"
          :default-viewport="{ zoom: 0.72, x: 20, y: 30 }"
          :min-zoom="0.35"
          :max-zoom="1.5"
          class="dark-vue-flow"
        >
          <template #node-workflowCard="{ id, data }">
            <div class="wf-node-card" :class="[`status-${data.status || 'pending'}`, `kind-${data.nodeKind || 'main'}`]">
              <Handle type="target" :position="Position.Left" class="wf-handle" />
              <div class="wf-node-head">
                <span class="wf-node-title">{{ data.title }}</span>
                <span class="wf-node-badge" :class="`badge-${data.status || 'pending'}`">{{ data.badge }}</span>
              </div>

              <!-- Input Video Node -->
              <div v-if="data.nodeKind === 'input_video'" class="wf-node-body">
                <div class="wf-meta-line">素材 #{{ data.asset_id }} · {{ data.asset_title }}</div>
                <div class="wf-meta-sub">时长：{{ data.duration_sec ?? "?" }}s</div>
              </div>

              <!-- Product Image Fan-Out Anchor Node -->
              <div v-else-if="data.nodeKind === 'input_product'" class="wf-node-body">
                <div class="wf-meta-line">锚定产品：{{ data.product_name }}</div>
                <img v-if="data.image_url" :src="data.image_url" class="wf-prod-thumb" alt="产品参考图" />
                <div class="wf-fanout-pill">一拖三扇出 → 脚本改写 / 首帧图 / 成片渲染</div>
              </div>

              <!-- Stage 1 Inline Editable Text Node -->
              <div v-else-if="data.editable" class="wf-node-body">
                <textarea
                  v-model="editableTexts[id]"
                  class="wf-textarea nodrag nowheel"
                  rows="7"
                  placeholder="可直接在此编辑提示词或脚本..."
                />
                <div class="wf-meta-sub">支持画布内直接修改 · 确认后送入第 2 阶段</div>
              </div>

              <!-- Stage 2 Media / Render Node -->
              <div v-else class="wf-node-body">
                <div class="wf-meta-line">{{ data.summary }}</div>
                <div v-if="data.extraLines?.length" class="wf-extra-list">
                  <div v-for="(line, i) in data.extraLines" :key="i" class="wf-extra-item">• {{ line }}</div>
                </div>
              </div>
              <Handle type="source" :position="Position.Right" class="wf-handle" />
            </div>
          </template>
        </VueFlow>
      </div>
    </div>

    <!-- Right: Agent Panel & Two-Stage Confirmation Card (#202020) -->
    <div class="wf-agent-pane">
      <div class="agent-head">
        <div class="agent-title">创作 Agent 控制台</div>
        <div class="agent-sub">参考蝉妈妈两段式画布：先 0 算力定脚本，再放行媒体出片</div>
      </div>

      <div class="agent-scroll">
        <div class="panel-section">
          <div class="sec-label">1. 参考爆款视频 & 产品锚点</div>
          <el-select
            v-model="form.reference_asset_id"
            filterable
            placeholder="选择参考爆款视频"
            size="small"
            style="width: 100%; margin-bottom: 8px"
            @change="onSelectRefAsset"
          >
            <el-option
              v-for="a in assets"
              :key="a.id"
              :label="`#${a.id} [${a.product_name || '未标品'}] ${a.title}`"
              :value="a.id"
            />
          </el-select>

          <el-input
            v-model="form.product_name"
            size="small"
            placeholder="产品名称（强校验同产品一致）"
            style="margin-bottom: 8px"
          />
          <el-input
            v-model="form.product_image_url"
            size="small"
            placeholder="产品参考图 URL（可选，用于一拖三视觉锚定）"
            style="margin-bottom: 8px"
          />

          <div class="row-2">
            <el-select v-model="form.production_mode" size="small" style="flex: 1">
              <el-option label="混剪差异模式" value="remix" />
              <el-option label="AI 复刻生成模式" value="generate" />
            </el-select>
            <el-input-number v-model="form.variant_count" :min="1" :max="12" size="small" style="width: 96px" />
          </div>

          <div class="diff-toggle-box" :class="{ active: form.completely_different }">
            <div>
              <div class="diff-toggle-title">完全不同模式（换人物主体）</div>
              <div class="diff-toggle-desc">剧情相似，强制更换主体 + 背景/动作/衣服/年龄全5维</div>
            </div>
            <el-switch v-model="form.completely_different" active-color="#f59e0b" />
          </div>

          <el-input
            v-model="form.user_instruction"
            type="textarea"
            :rows="2"
            size="small"
            placeholder="给 Agent 的补充指令（如：偏中老年温和口吻、突出便携体验）"
            style="margin-top: 8px"
          />

          <el-button
            type="primary"
            size="small"
            :loading="loadingStage1"
            style="width: 100%; margin-top: 10px"
            @click="runStage1"
          >
            第 1 阶段：拆解反推 & 生成画布方案（0 算力）
          </el-button>
        </div>

        <!-- Stage 1 Human Confirmation Card -->
        <div v-if="stage1Result" class="confirm-card">
          <div class="confirm-head">
            <span>{{ stage1Result.confirmation_card.title }}</span>
          </div>
          <p class="confirm-desc">{{ stage1Result.confirmation_card.description }}</p>
          <div class="confirm-cost">{{ stage1Result.estimated_stage1_cost }}</div>

          <div class="sec-label" style="margin-top: 10px">第 2 阶段执行方式</div>
          <el-radio-group v-model="stage2Form.output_action" size="small" class="action-radios">
            <el-radio value="preview_plan">仅生成首帧与分镜方案</el-radio>
            <el-radio value="create_batch">直接发起差异化批产批次</el-radio>
            <el-radio v-if="canDispatchTask" value="create_task">一键发布为复刻任务</el-radio>
          </el-radio-group>

          <div v-if="stage2Form.output_action === 'create_batch'" style="margin-top: 8px">
            <div class="sec-label">混剪候选片段（可选 ≥3 个，将自动乱序排列）</div>
            <el-select
              v-model="stage2Form.candidate_asset_ids"
              multiple
              collapse-tags
              filterable
              size="small"
              placeholder="留空则按分镜生成任务占位"
              style="width: 100%"
            >
              <el-option
                v-for="a in assets"
                :key="a.id"
                :label="`#${a.id} [${a.product_name || '未标品'}] ${a.title}`"
                :value="a.id"
              />
            </el-select>
          </div>

          <el-button
            type="success"
            size="small"
            :loading="loadingStage2"
            style="width: 100%; margin-top: 10px"
            @click="runStage2"
          >
            {{ stage1Result.confirmation_card.confirm_button_text }}
          </el-button>
        </div>

        <!-- Stage 2 Result Output -->
        <div v-if="stage2Result" class="result-card">
          <div class="confirm-head" style="color: #34d399">第 2 阶段执行完成</div>
          <div class="risk-line">
            合规复检：
            <el-tag :type="stage2Result.risk_scan.passed ? 'success' : 'warning'" size="small" effect="dark">
              {{ stage2Result.risk_scan.passed ? "0 命中 · 合规通过" : `命中 ${stage2Result.risk_scan.hit_count} 处违禁词（已给安全版）` }}
            </el-tag>
          </div>
          <div v-if="stage2Result.created_batch_id" class="link-line">
            已创建并发批产批次：<strong>#{{ stage2Result.created_batch_id }}</strong>（可前往「批产工作台」查看与预览）
          </div>
          <div v-if="stage2Result.created_task_id" class="link-line">
            已发布复刻任务：<strong>#{{ stage2Result.created_task_id }}</strong>（剪辑大厅已可见）
          </div>
          <div v-for="kf in stage2Result.keyframes" :key="kf.variant_index" class="kf-item">
            <div class="kf-title">{{ kf.shot_title }}</div>
            <div class="kf-text">{{ kf.keyframe_prompt }}</div>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from "vue";
import { VueFlow, Handle, Position, useVueFlow } from "@vue-flow/core";
import "@vue-flow/core/dist/style.css";
import "@vue-flow/core/dist/theme-default.css";
import { ElMessage } from "element-plus";
import { apiRequest } from "../api/client";
import { useAuthStore } from "../stores/auth";

const auth = useAuthStore();
const canDispatchTask = computed(() => auth.user?.role === "admin" || auth.user?.role === "operator");

const { fitView, zoomIn, zoomOut } = useVueFlow();

const assets = ref<any[]>([]);
const stage = ref<"idle" | "awaiting_stage1_confirm" | "stage2_completed">("idle");
const loadingStage1 = ref(false);
const loadingStage2 = ref(false);
const stage1Result = ref<any | null>(null);
const stage2Result = ref<any | null>(null);

const flowNodes = ref<any[]>([]);
const flowEdges = ref<any[]>([]);
const editableTexts = reactive<Record<string, string>>({});

const form = reactive({
  reference_asset_id: null as number | null,
  product_name: "",
  product_image_url: "",
  production_mode: "remix" as "remix" | "generate",
  completely_different: false,
  variant_count: 3,
  user_instruction: "",
});

const stage2Form = reactive({
  output_action: "preview_plan" as "preview_plan" | "create_batch" | "create_task",
  candidate_asset_ids: [] as number[],
  priority_stars: 4,
});

function doFitView() {
  fitView({ padding: 0.16, duration: 260 });
}
function doZoomIn() {
  zoomIn({ duration: 150 });
}
function doZoomOut() {
  zoomOut({ duration: 150 });
}

function onSelectRefAsset(aid: number) {
  const found = assets.value.find((a) => a.id === aid);
  if (found?.product_name && !form.product_name) {
    form.product_name = found.product_name;
  }
}

function applyGraphFromStage1(res: any) {
  flowNodes.value = (res.nodes || []).map((n: any) => {
    if (n.data?.editable) {
      editableTexts[n.id] = n.data.content || "";
    }
    return {
      id: n.id,
      type: "workflowCard",
      position: n.position,
      data: {
        ...n.data,
        nodeKind: n.type,
        status: n.status,
      },
    };
  });

  flowEdges.value = (res.edges || []).map((e: any) => ({
    id: e.id,
    source: e.source,
    target: e.target,
    label: e.label,
    animated: e.kind === "fanout",
    style:
      e.kind === "fanout"
        ? { stroke: "#f59e0b", strokeWidth: 2, strokeDasharray: "6 4" }
        : { stroke: "#60a5fa", strokeWidth: 2 },
    labelStyle: { fill: "#d1d5db", fontSize: 11 },
    labelBgStyle: { fill: "#18181b", fillOpacity: 0.85 },
  }));

  setTimeout(() => doFitView(), 80);
}

async function runStage1() {
  if (!form.reference_asset_id) {
    ElMessage.warning("请先选择一个参考爆款视频");
    return;
  }
  loadingStage1.value = true;
  stage2Result.value = null;
  try {
    const res = await apiRequest<any>("/workflows/stage1-plan", {
      method: "POST",
      body: JSON.stringify(form),
    });
    stage1Result.value = res;
    stage.value = "awaiting_stage1_confirm";
    applyGraphFromStage1(res);
    ElMessage.success("第 1 阶段完成：可在画布内编辑节点文案，确认后再执行第 2 阶段");
  } catch (err: any) {
    ElMessage.error(err?.detail || "第 1 阶段生成失败");
  } finally {
    loadingStage1.value = false;
  }
}

async function runStage2() {
  if (!form.reference_asset_id || !stage1Result.value) return;
  loadingStage2.value = true;
  try {
    const res = await apiRequest<any>("/workflows/stage2-execute", {
      method: "POST",
      body: JSON.stringify({
        reference_asset_id: form.reference_asset_id,
        reverse_prompt: editableTexts.prompt_reverse || "",
        rewritten_script: editableTexts.script_rewrite || "",
        product_name: form.product_name || stage1Result.value.product_name,
        production_mode: form.production_mode,
        completely_different: form.completely_different,
        variant_count: form.variant_count,
        output_action: stage2Form.output_action,
        candidate_asset_ids: stage2Form.candidate_asset_ids,
        priority_stars: stage2Form.priority_stars,
      }),
    });
    stage2Result.value = res;
    stage.value = "stage2_completed";

    // Update Stage 2 node cards visually on the canvas
    flowNodes.value = flowNodes.value.map((node) => {
      const nextStatus = res.node_statuses?.[node.id] || node.data.status;
      const extra: Record<string, any> = {};
      if (node.id === "keyframe_prompt") {
        extra.badge = `已生成 ${res.keyframes.length} 组首帧`;
        extra.summary = res.completely_different
          ? "已生成「完全不同」换主体 + 5 维差异首帧提示词"
          : "已生成多维差异化首帧分镜提示词";
        extra.extraLines = res.keyframes.slice(0, 3).map((k: any) => `${k.shot_title}：${k.background}`);
      } else if (node.id === "final_video") {
        extra.badge = "第 2 阶段已完成";
        extra.summary = res.created_batch_id
          ? `已发起并发批产批次 #${res.created_batch_id}`
          : res.created_task_id
            ? `已派发复刻任务 #${res.created_task_id}`
            : `已就绪 ${res.keyframes.length} 条成片生成规范`;
      }
      return {
        ...node,
        data: {
          ...node.data,
          ...extra,
          status: nextStatus,
        },
      };
    });
    ElMessage.success("第 2 阶段执行完成！");
  } catch (err: any) {
    ElMessage.error(err?.detail || "第 2 阶段执行失败");
  } finally {
    loadingStage2.value = false;
  }
}

async function loadAssets() {
  const res = await apiRequest<{ items: any[] }>("/assets?page_size=100");
  assets.value = res.items;
  if (!form.reference_asset_id && assets.value.length > 0) {
    form.reference_asset_id = assets.value[0].id;
    form.product_name = assets.value[0].product_name || "";
  }
}

onMounted(loadAssets);
</script>

<style scoped>
.wf-shell {
  display: flex;
  height: 700px;
  background: #0f0f0f;
  border-radius: 10px;
  overflow: hidden;
  border: 1px solid #262626;
  color: #e5e7eb;
}
.wf-canvas-pane {
  flex: 1;
  display: flex;
  flex-direction: column;
  min-width: 0;
  background-color: #0f0f0f;
  background-image: radial-gradient(#262626 1px, transparent 1px);
  background-size: 20px 20px;
}
.wf-canvas-topbar {
  height: 46px;
  padding: 0 14px;
  background: #171717;
  border-bottom: 1px solid #262626;
  display: flex;
  align-items: center;
  justify-content: space-between;
}
.wf-title-group {
  display: flex;
  align-items: center;
  gap: 8px;
}
.wf-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: #22c55e;
}
.wf-title {
  font-size: 13px;
  font-weight: 600;
  color: #f3f4f6;
}
.wf-toolbar-btns {
  display: flex;
  gap: 6px;
}
.dark-btn {
  background: #262626;
  border-color: #3f3f46;
  color: #e5e7eb;
}
.wf-flow-host {
  flex: 1;
  width: 100%;
  height: 100%;
}
.wf-node-card {
  width: 280px;
  background: #1c1c1e;
  border: 1px solid #333338;
  border-radius: 10px;
  padding: 10px 12px;
  color: #f3f4f6;
  box-shadow: 0 8px 20px rgba(0, 0, 0, 0.45);
}
.wf-node-card.status-completed {
  border-color: #22c55e;
}
.wf-node-card.status-awaiting_confirm {
  border-color: #f59e0b;
}
.wf-node-card.kind-input_product {
  border-color: #f59e0b;
  background: #241f16;
}
.wf-node-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 6px;
  margin-bottom: 8px;
}
.wf-node-title {
  font-size: 12px;
  font-weight: 600;
}
.wf-node-badge {
  font-size: 10px;
  padding: 2px 6px;
  border-radius: 999px;
  background: #2e2e34;
  color: #d1d5db;
  white-space: nowrap;
}
.badge-completed {
  background: #14532d;
  color: #86efac;
}
.badge-awaiting_confirm {
  background: #78350f;
  color: #fde68a;
}
.wf-node-body {
  font-size: 12px;
  color: #d1d5db;
}
.wf-meta-line {
  line-height: 1.5;
  color: #e5e7eb;
}
.wf-meta-sub {
  margin-top: 4px;
  font-size: 11px;
  color: #9ca3af;
}
.wf-prod-thumb {
  width: 100%;
  max-height: 74px;
  object-fit: cover;
  border-radius: 6px;
  margin-top: 6px;
}
.wf-fanout-pill {
  margin-top: 8px;
  font-size: 11px;
  color: #fbbf24;
  background: rgba(245, 158, 11, 0.12);
  border: 1px dashed rgba(245, 158, 11, 0.5);
  border-radius: 6px;
  padding: 4px 6px;
}
.wf-textarea {
  width: 100%;
  box-sizing: border-box;
  background: #111113;
  color: #f3f4f6;
  border: 1px solid #3f3f46;
  border-radius: 6px;
  padding: 6px 8px;
  font-size: 11px;
  line-height: 1.5;
  resize: vertical;
  font-family: inherit;
}
.wf-extra-list {
  margin-top: 6px;
  font-size: 11px;
  color: #93c5fd;
}
.wf-extra-item {
  margin-top: 3px;
}
.wf-handle {
  width: 9px;
  height: 9px;
  background: #60a5fa;
  border: 2px solid #0f0f0f;
}

/* Right Agent Panel (#202020) */
.wf-agent-pane {
  width: 370px;
  background: #202020;
  border-left: 1px solid #2e2e2e;
  display: flex;
  flex-direction: column;
}
.agent-head {
  padding: 12px 14px;
  border-bottom: 1px solid #2e2e2e;
}
.agent-title {
  font-size: 14px;
  font-weight: 600;
  color: #f9fafb;
}
.agent-sub {
  font-size: 11px;
  color: #9ca3af;
  margin-top: 3px;
}
.agent-scroll {
  flex: 1;
  overflow-y: auto;
  padding: 12px 14px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.panel-section {
  background: #18181b;
  border: 1px solid #2e2e34;
  border-radius: 8px;
  padding: 10px;
}
.sec-label {
  font-size: 12px;
  font-weight: 600;
  color: #d1d5db;
  margin-bottom: 6px;
}
.row-2 {
  display: flex;
  gap: 8px;
  align-items: center;
}
.diff-toggle-box {
  margin-top: 8px;
  padding: 8px 10px;
  border-radius: 8px;
  background: #26262a;
  border: 1px solid #3f3f46;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.diff-toggle-box.active {
  background: rgba(245, 158, 11, 0.14);
  border-color: #f59e0b;
}
.diff-toggle-title {
  font-size: 12px;
  font-weight: 600;
  color: #fde68a;
}
.diff-toggle-desc {
  font-size: 11px;
  color: #9ca3af;
}
.confirm-card {
  background: #231f16;
  border: 1px solid #b45309;
  border-radius: 8px;
  padding: 10px;
}
.confirm-head {
  font-size: 13px;
  font-weight: 600;
  color: #fbbf24;
  margin-bottom: 4px;
}
.confirm-desc {
  font-size: 12px;
  color: #e5e7eb;
  line-height: 1.5;
  margin: 4px 0;
}
.confirm-cost {
  font-size: 11px;
  color: #86efac;
}
.action-radios {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 4px;
}
.action-radios :deep(.el-radio__label) {
  color: #e5e7eb;
  font-size: 12px;
}
.result-card {
  background: #14221a;
  border: 1px solid #15803d;
  border-radius: 8px;
  padding: 10px;
}
.risk-line,
.link-line {
  font-size: 12px;
  color: #e5e7eb;
  margin-top: 6px;
}
.kf-item {
  margin-top: 8px;
  padding: 7px 8px;
  background: #18181b;
  border-radius: 6px;
  border: 1px solid #2e2e34;
}
.kf-title {
  font-size: 11px;
  font-weight: 600;
  color: #93c5fd;
  margin-bottom: 3px;
}
.kf-text {
  font-size: 11px;
  color: #d1d5db;
  line-height: 1.5;
}
</style>
