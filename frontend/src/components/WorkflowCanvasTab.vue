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
                <div v-if="data.previewImages?.length" class="wf-kf-thumbs">
                  <a v-for="(u, i) in data.previewImages" :key="i" :href="u" target="_blank" rel="noopener">
                    <img :src="u" class="wf-kf-thumb" alt="首帧图" />
                  </a>
                </div>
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
            placeholder="选择参考爆款视频（悬停可预览）"
            size="small"
            style="width: 100%; margin-bottom: 8px"
            @change="onSelectRefAsset"
            @visible-change="onDropdownToggle"
          >
            <el-option
              v-for="a in assets"
              :key="a.id"
              :label="`#${a.id} [${a.product_name || '未标品'}] ${a.title}`"
              :value="a.id"
            >
              <div class="hover-opt-row" @mouseenter="onHoverAsset(a, $event)" @mouseleave="scheduleHidePreview">
                <span>#{{ a.id }} [{{ a.product_name || "未标品" }}] {{ a.title }}</span>
                <span class="hover-opt-dur">{{ a.duration_sec ? `${a.duration_sec}s` : "" }}</span>
              </div>
            </el-option>
          </el-select>

          <el-input
            v-model="form.product_name"
            size="small"
            placeholder="产品名称（强校验同产品一致）"
            style="margin-bottom: 8px"
          />

          <!-- 图5 需求：产品参考图不要 URL，改为可拖拽上传 / 点击本地上传的可视化窗口 -->
          <div
            class="prod-dropzone"
            :class="{ dragging: isDraggingImg, uploaded: !!form.product_image_url }"
            @dragover.prevent="isDraggingImg = true"
            @dragleave.prevent="isDraggingImg = false"
            @drop.prevent="onDropProductImage"
            @click="triggerProductFileInput"
          >
            <input
              ref="prodFileInputRef"
              type="file"
              accept="image/*"
              style="display: none"
              @change="onPickProductImage"
            />
            <div v-if="uploadingProdImg" class="dropzone-placeholder">正在上传产品参考图到 MinIO...</div>
            <div v-else-if="form.product_image_url" class="dropzone-preview">
              <img :src="form.product_image_url" class="dropzone-img" alt="产品参考图" />
              <div class="dropzone-preview-meta">
                <div class="dropzone-name">{{ uploadedProdFilename || "已上传产品参考图" }}</div>
                <div class="dropzone-hint">点击或拖入新图片可替换</div>
                <el-button size="small" type="danger" link @click.stop="clearProductImage">移除图片</el-button>
              </div>
            </div>
            <div v-else class="dropzone-placeholder">
              <div class="dropzone-icon">🖼</div>
              <div><strong>拖拽产品图到此处</strong>，或点击从本地上传</div>
              <div class="dropzone-hint">支持 PNG / JPG / WEBP（一拖三锚定脚本/首帧/成片一致性）</div>
            </div>
          </div>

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
            <div class="sec-label">混剪候选片段（可选 ≥3 个，悬停可预览）</div>
            <el-select
              v-model="stage2Form.candidate_asset_ids"
              multiple
              collapse-tags
              filterable
              size="small"
              placeholder="留空则按分镜生成任务占位"
              style="width: 100%"
              @visible-change="onDropdownToggle"
            >
              <el-option
                v-for="a in assets"
                :key="a.id"
                :label="`#${a.id} [${a.product_name || '未标品'}] ${a.title}`"
                :value="a.id"
              >
                <div class="hover-opt-row" @mouseenter="onHoverAsset(a, $event)" @mouseleave="scheduleHidePreview">
                  <span>#{{ a.id }} [{{ a.product_name || "未标品" }}] {{ a.title }}</span>
                  <span class="hover-opt-dur">{{ a.duration_sec ? `${a.duration_sec}s` : "" }}</span>
                </div>
              </el-option>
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
            <div class="kf-title">
              {{ kf.shot_title }}
              <span v-if="kf.image_model" style="font-weight: 400; color: #9ca3af; margin-left: 6px">({{ kf.image_model }})</span>
            </div>
            <a v-if="kf.image_url" :href="kf.image_url" target="_blank" rel="noopener">
              <img :src="kf.image_url" class="kf-panel-img" alt="生成首帧图" />
            </a>
            <div class="kf-text">{{ kf.keyframe_prompt }}</div>
          </div>
        </div>
      </div>
    </div>

    <!-- 图1 需求：下拉选素材时，鼠标悬停实时视频浮窗预览 -->
    <Teleport to="body">
      <div
        v-if="hoverPreview.visible && hoverPreview.asset"
        class="hover-preview-card"
        :style="{ top: `${hoverPreview.top}px`, left: `${hoverPreview.left}px` }"
        @mouseenter="cancelHidePreview"
        @mouseleave="scheduleHidePreview"
      >
        <div class="hover-preview-title">
          #{{ hoverPreview.asset.id }} · {{ hoverPreview.asset.title }}
        </div>
        <div class="hover-preview-meta">
          产品：{{ hoverPreview.asset.product_name || "未标品" }} · 时长：{{ hoverPreview.asset.duration_sec ?? "?" }}s
        </div>
        <video
          v-if="hoverPreview.url"
          :key="hoverPreview.url"
          :src="hoverPreview.url"
          autoplay
          muted
          loop
          playsinline
          controls
          class="hover-preview-video"
        />
        <div v-else class="hover-preview-loading">正在加载视频预览...</div>
      </div>
    </Teleport>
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
import { useAssetHoverPreview } from "../composables/useAssetHoverPreview";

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

// 图5：产品参考图拖拽 / 点击本地上传状态
const prodFileInputRef = ref<HTMLInputElement | null>(null);
const isDraggingImg = ref(false);
const uploadingProdImg = ref(false);
const uploadedProdFilename = ref("");

// 图1：下拉选素材悬停视频预览（复用公共 composable）
const {
  hover: hoverPreview,
  cancelHide: cancelHidePreview,
  scheduleHide: scheduleHidePreview,
  onDropdownToggle,
  onHoverAsset,
} = useAssetHoverPreview("left");

function triggerProductFileInput() {
  prodFileInputRef.value?.click();
}

function clearProductImage() {
  form.product_image_url = "";
  uploadedProdFilename.value = "";
}

async function uploadProductImageFile(file: File) {
  if (!file.type.startsWith("image/")) {
    ElMessage.warning("请上传 PNG / JPG / WEBP 格式的产品图片");
    return;
  }
  uploadingProdImg.value = true;
  try {
    const presign = await apiRequest<{ object_key: string; upload_url: string; preview_url: string }>(
      "/assets/upload-url",
      {
        method: "POST",
        body: JSON.stringify({
          filename: file.name,
          asset_type: "product_image",
          content_type: file.type || "image/png",
        }),
      }
    );
    const putRes = await fetch(presign.upload_url, {
      method: "PUT",
      headers: { "Content-Type": file.type || "image/png" },
      body: file,
    });
    if (!putRes.ok) {
      throw { detail: `图片上传存储失败 (HTTP ${putRes.status})` };
    }
    form.product_image_url = presign.preview_url;
    uploadedProdFilename.value = file.name;
    // Sync into live canvas node immediately if Stage 1 already exists
    flowNodes.value = flowNodes.value.map((n) =>
      n.id === "product_image" ? { ...n, data: { ...n.data, image_url: presign.preview_url } } : n
    );
    ElMessage.success("产品参考图已上传，将一拖三锚定脚本/首帧/成片");
  } catch (err: any) {
    ElMessage.error(err?.detail || "上传产品参考图失败");
  } finally {
    uploadingProdImg.value = false;
  }
}

function onPickProductImage(e: Event) {
  const input = e.target as HTMLInputElement;
  const file = input.files?.[0];
  if (file) uploadProductImageFile(file);
  input.value = "";
}

function onDropProductImage(e: DragEvent) {
  isDraggingImg.value = false;
  const file = e.dataTransfer?.files?.[0];
  if (file) uploadProductImageFile(file);
}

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
          ? "已生成「完全不同」换主体 + 5 维差异首帧图"
          : "已生成多维差异化首帧分镜图";
        extra.previewImages = res.keyframes.map((k: any) => k.image_url).filter(Boolean);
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
.wf-kf-thumbs {
  display: flex;
  gap: 6px;
  margin-top: 8px;
}
.wf-kf-thumb {
  width: 72px;
  height: 112px;
  object-fit: cover;
  border-radius: 6px;
  border: 1px solid #3f3f46;
}
.kf-panel-img {
  width: 100%;
  max-height: 220px;
  object-fit: contain;
  background: #0f0f0f;
  border-radius: 6px;
  margin: 6px 0;
  border: 1px solid #3f3f46;
}
.prod-dropzone {
  margin-bottom: 8px;
  border: 1px dashed #52525b;
  border-radius: 8px;
  background: #141416;
  padding: 10px;
  cursor: pointer;
  transition: all 0.15s;
}
.prod-dropzone:hover,
.prod-dropzone.dragging {
  border-color: #f59e0b;
  background: rgba(245, 158, 11, 0.08);
}
.dropzone-placeholder {
  text-align: center;
  font-size: 12px;
  color: #d4d4d8;
  line-height: 1.5;
}
.dropzone-icon {
  font-size: 20px;
  margin-bottom: 2px;
}
.dropzone-hint {
  font-size: 11px;
  color: #9ca3af;
  margin-top: 2px;
}
.dropzone-preview {
  display: flex;
  align-items: center;
  gap: 10px;
}
.dropzone-img {
  width: 64px;
  height: 64px;
  object-fit: cover;
  border-radius: 6px;
  border: 1px solid #3f3f46;
}
.dropzone-preview-meta {
  flex: 1;
  min-width: 0;
}
.dropzone-name {
  font-size: 12px;
  color: #f3f4f6;
  font-weight: 600;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.hover-opt-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  width: 100%;
}
.hover-opt-dur {
  font-size: 11px;
  color: #94a3b8;
}
</style>

<style>
.hover-preview-card {
  position: fixed;
  width: 260px;
  background: #18181b;
  border: 1px solid #3f3f46;
  border-radius: 10px;
  padding: 10px;
  box-shadow: 0 12px 32px rgba(0, 0, 0, 0.55);
  z-index: 9999;
  color: #f3f4f6;
}
.hover-preview-title {
  font-size: 12px;
  font-weight: 600;
  margin-bottom: 4px;
  word-break: break-all;
}
.hover-preview-meta {
  font-size: 11px;
  color: #a1a1aa;
  margin-bottom: 6px;
}
.hover-preview-video {
  width: 100%;
  max-height: 210px;
  background: #000;
  border-radius: 6px;
}
.hover-preview-loading {
  height: 120px;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 12px;
  color: #9ca3af;
  background: #09090b;
  border-radius: 6px;
}
</style>
