<template>
  <el-tabs v-model="activeTab" class="sidebar-driven-tabs">
    <el-tab-pane label="素材库 & 在线预览" name="assets">
      <div class="toolbar">
        <el-input v-model="keyword" placeholder="搜索素材标题" style="width: 240px" clearable @change="loadAssets" />
        <div style="display: flex; gap: 8px">
          <el-button type="warning" @click="openDirectTaskModal">发布复刻任务 (上传目标视频)</el-button>
          <el-button type="primary" @click="uploadDialog = true">登记 / 上传素材</el-button>
        </div>
      </div>

      <!-- AI 拆解实时进度条 -->
      <div v-if="aiProgress.active" class="ai-progress-banner">
        <div class="ai-progress-top">
          <span>{{ aiProgress.label }}</span>
          <span>{{ aiProgress.percent }}%</span>
        </div>
        <el-progress :percentage="aiProgress.percent" :stroke-width="10" striped striped-flow />
      </div>

      <el-table :data="assets" stripe row-key="id" @expand-change="onAssetExpand">
        <!-- 折叠三角：展开显示该素材对应的伴随 BGM（试听 + 本地下载） -->
        <el-table-column type="expand" width="44">
          <template #default="{ row }">
            <div class="bgm-expand-box">
              <div class="bgm-expand-head">
                <span><strong>关联 BGM / 分离音频</strong>（来自本视频提取或分镜拆离）</span>
                <el-button size="small" type="primary" plain @click="openBgmExtractModal(row)">
                  从本视频提取新 BGM
                </el-button>
              </div>
              <div v-if="assetBgmLoading[row.id]" class="bgm-expand-empty">正在加载对应 BGM...</div>
              <div v-else-if="assetBgmsMap[row.id]?.length" class="bgm-expand-list">
                <div v-for="b in assetBgmsMap[row.id]" :key="b.id" class="bgm-expand-item">
                  <div class="bgm-item-info">
                    <strong>{{ b.title }}</strong>
                    <el-tag size="small" effect="plain" style="margin-left: 6px">{{ b.video_type }}</el-tag>
                    <span v-if="b.duration_sec" style="font-size: 12px; color: #64748b; margin-left: 6px">{{ b.duration_sec }}s</span>
                  </div>
                  <div class="bgm-item-actions">
                    <audio v-if="b.preview_url" :src="b.preview_url" controls style="height: 30px; width: 240px" />
                    <a v-if="b.download_url" :href="b.download_url" download class="dl-link">本地下载</a>
                  </div>
                </div>
              </div>
              <div v-else class="bgm-expand-empty">
                该素材暂未提取伴随 BGM，点击右上角「从本视频提取新 BGM」或在爆款拆解分镜中保存即可关联显示
              </div>
            </div>
          </template>
        </el-table-column>
        <el-table-column prop="id" label="ID" width="60" />
        <el-table-column label="素材标题" min-width="175">
          <template #default="{ row }">
            <span>{{ row.title }}</span>
            <el-tag v-if="row.status === 'pending_delete'" size="small" type="warning" style="margin-left: 6px">
              待主管审批删除
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="product_name" label="所属产品" width="120" show-overflow-tooltip />
        <el-table-column prop="asset_type" label="类型" width="105" />
        <el-table-column label="时长" width="68">
          <template #default="{ row }">{{ row.duration_sec ? `${row.duration_sec}s` : "-" }}</template>
        </el-table-column>
        <el-table-column prop="slot_hint" label="槽位" width="60" />
        <el-table-column label="并发锁占用" width="95">
          <template #default="{ row }">
            <el-tag :type="row.active_claims >= row.max_concurrent_claims ? 'danger' : 'info'" size="small">
              {{ row.active_claims }} / {{ row.max_concurrent_claims }} 人
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="380">
          <template #default="{ row }">
            <el-button link type="primary" @click="previewAsset(row.id)">预览</el-button>
            <el-button link type="warning" @click="runBreakdown(row)">AI拆解</el-button>
            <el-button link type="info" @click="openClipModal(row)">截片段</el-button>
            <el-button link type="primary" @click="openBgmExtractModal(row)">抽BGM</el-button>
            <el-button link type="success" @click="openTaskModal(row)">派单</el-button>
            <el-button
              link
              type="danger"
              :disabled="row.status === 'pending_delete' && auth.role !== 'admin'"
              @click="handleDeleteAsset(row)"
            >
              {{ auth.role === "admin" ? "删除" : row.status === "pending_delete" ? "审批中" : "删除" }}
            </el-button>
          </template>
        </el-table-column>
      </el-table>
    </el-tab-pane>

    <el-tab-pane label="爆款拆解 & 并发混剪台" name="breakdown">
      <ViralBreakdownTab
        ref="breakdownRef"
        :focus-asset-id="focusAssetId"
        @asset-saved="loadAssets"
      />
    </el-tab-pane>

    <el-tab-pane label="任务大厅（查看 / 修改派单）" name="tasks_manage">
      <div class="toolbar">
        <span style="font-size: 13px; color: #475569">按星级置顶展示团队全部任务，可随时修改标题、星级与制作模式</span>
        <div style="display: flex; gap: 8px">
          <el-button @click="loadAllTasks">刷新任务列表</el-button>
          <el-button type="warning" @click="openDirectTaskModal">发布复刻任务</el-button>
        </div>
      </div>
      <el-table :data="allTasks" stripe>
        <el-table-column label="紧急度" width="115">
          <template #default="{ row }">
            <el-tag :type="row.priority_stars >= 5 ? 'danger' : row.priority_stars >= 4 ? 'warning' : 'info'" size="small">
              {{ "★".repeat(row.priority_stars || 3) }} ({{ row.priority_stars || 3 }}星)
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="模式" width="80">
          <template #default="{ row }">
            <el-tag size="small" :type="row.production_mode === 'generate' ? 'primary' : 'success'">
              {{ row.production_mode === "generate" ? "AI生成" : "混剪" }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="title" label="任务标题" min-width="190" />
        <el-table-column prop="asset_title" label="复刻目标视频" min-width="150" show-overflow-tooltip />
        <el-table-column label="并发锁占用" width="105">
          <template #default="{ row }">{{ row.active_asset_claims }} / {{ row.max_asset_claims }} 人</template>
        </el-table-column>
        <el-table-column prop="status" label="状态" width="95" />
        <el-table-column label="操作" width="210">
          <template #default="{ row }">
            <el-button link type="primary" @click="previewAsset(row.asset_id)">看目标片</el-button>
            <el-button link type="warning" @click="openOpEditTask(row)">修改</el-button>
            <el-button link type="danger" @click="handleOpDeleteTask(row)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
    </el-tab-pane>

    <el-tab-pane label="Prompt 脚本 & 违禁词风控台" name="scripts">
      <ScriptRiskStudioTab :frameworks="frameworks" />
    </el-tab-pane>

    <el-tab-pane label="长片 15s 拆段 & 三轨混剪" name="long_split">
      <LongVideoSplitterTab />
    </el-tab-pane>

    <el-tab-pane label="Agent 工作流画布" name="workflow_canvas">
      <WorkflowCanvasTab />
    </el-tab-pane>

    <el-tab-pane label="我的产品库" name="products">
      <OperatorProductLibraryTab />
    </el-tab-pane>

    <el-tab-pane label="爆款反推 & 裂变派单" name="reverse_prompt">
      <OperatorReversePromptTab @dispatched="onQuickDispatched" />
    </el-tab-pane>

    <el-tab-pane label="运营分单表" name="dispatches">
      <DispatchOrderTableTab ref="dispatchTableRef" mode="operator" />
    </el-tab-pane>

    <el-tab-pane label="公用合规禁忌库" name="taboos">
      <SharedTabooLibraryTab />
    </el-tab-pane>

    <el-tab-pane label="腾讯广告实时拒审 & 消耗看板" name="ads">
      <TencentAdsMonitorTab @fission-dispatch="onFissionFromHotCreative" />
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
      <el-form-item label="所属产品"><el-input v-model="newAsset.product_name" placeholder="同产品混剪校验必填，如：草本热敷贴" /></el-form-item>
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

  <!-- 派单弹窗（支持运营 & 主管，1-5★星级 + 上传目标视频 + 混剪/生成模板自动出词） -->
  <el-dialog v-model="taskDialog" title="发布复刻任务（系统按模板自动出提示词）" width="540px">
    <el-form :model="newTask" label-width="105px" size="small">
      <el-form-item label="任务标题"><el-input v-model="newTask.title" /></el-form-item>
      <el-form-item label="紧急星级(1-5★)">
        <el-rate v-model="newTask.priority_stars" show-text :texts="['1星 普通', '2星 常规', '3星 优先', '4星 紧急', '5星 特急置顶']" />
      </el-form-item>
      <el-form-item label="所属产品"><el-input v-model="newTask.product_name" placeholder="如：草本膝盖热敷贴" /></el-form-item>
      <el-form-item v-if="newTask.asset_id === 0" label="上传目标视频">
        <input type="file" accept="video/*" @change="onTaskVideoSelect" />
        <div style="font-size: 12px; color: #6b7280">或从下方选择已有素材：</div>
        <el-select v-model="newTask.asset_id" filterable style="width: 100%; margin-top: 4px" placeholder="选择已有目标视频">
          <el-option v-for="a in assets" :key="a.id" :label="`#${a.id} ${a.title}`" :value="a.id" />
        </el-select>
      </el-form-item>
      <el-form-item label="制作模式">
        <el-radio-group v-model="newTask.production_mode" @change="loadTaskTemplates">
          <el-radio-button value="remix">混剪模板</el-radio-button>
          <el-radio-button value="generate">AI 生成模板</el-radio-button>
        </el-radio-group>
      </el-form-item>
      <el-form-item label="提示词模板">
        <el-select v-model="newTask.prompt_template_code" style="width: 100%">
          <el-option v-for="t in taskTemplates" :key="t.code" :label="t.name" :value="t.code" />
        </el-select>
      </el-form-item>
      <el-form-item label="自动出词数量">
        <el-input-number v-model="newTask.prompt_count" :min="1" :max="20" />
      </el-form-item>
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
      <el-form-item label="制作要求"><el-input v-model="newTask.description" type="textarea" rows="2" /></el-form-item>
    </el-form>
    <template #footer>
      <el-button @click="taskDialog = false">取消</el-button>
      <el-button type="primary" :loading="uploading" @click="submitTask">确认发布并自动生成提示词</el-button>
    </template>
  </el-dialog>

  <!-- 在线预览弹窗 -->
  <el-dialog v-model="previewDialog" title="素材在线流式预览（无需下载）" width="640px" @closed="previewUrl = ''">
    <video v-if="previewUrl" :src="previewUrl" controls style="width: 100%; max-height: 460px; background: #000" />
  </el-dialog>

  <!-- 运营修改任务弹窗 -->
  <el-dialog v-model="opEditTaskDialog" title="修改任务信息" width="480px">
    <el-form :model="opEditTaskForm" label-width="90px" size="small">
      <el-form-item label="任务标题"><el-input v-model="opEditTaskForm.title" /></el-form-item>
      <el-form-item label="紧急星级">
        <el-rate v-model="opEditTaskForm.priority_stars" show-text :texts="['1星', '2星', '3星', '4星', '5星特急']" />
      </el-form-item>
      <el-form-item label="制作模式">
        <el-radio-group v-model="opEditTaskForm.production_mode">
          <el-radio-button value="remix">混剪</el-radio-button>
          <el-radio-button value="generate">AI 生成</el-radio-button>
        </el-radio-group>
      </el-form-item>
      <el-form-item label="派发方式">
        <el-radio-group v-model="opEditTaskForm.task_mode">
          <el-radio value="open">开放任务大厅</el-radio>
          <el-radio value="assigned">指派指定剪辑</el-radio>
        </el-radio-group>
      </el-form-item>
      <el-form-item v-if="opEditTaskForm.task_mode === 'assigned'" label="指派给">
        <el-select v-model="opEditTaskForm.assigned_to" style="width: 100%">
          <el-option v-for="e in editors" :key="e.id" :label="e.display_name" :value="e.id" />
        </el-select>
      </el-form-item>
      <el-form-item label="制作要求"><el-input v-model="opEditTaskForm.description" type="textarea" :rows="3" /></el-form-item>
    </el-form>
    <template #footer>
      <el-button @click="opEditTaskDialog = false">取消</el-button>
      <el-button type="primary" :loading="savingOpTask" @click="submitOpEditTask">保存修改</el-button>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
import { onMounted, reactive, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage, ElMessageBox } from "element-plus";
import { apiRequest } from "../api/client";
import { useAuthStore, type UserInfo } from "../stores/auth";
import LongVideoSplitterTab from "../components/LongVideoSplitterTab.vue";
import DispatchOrderTableTab from "../components/DispatchOrderTableTab.vue";
import OperatorProductLibraryTab from "../components/OperatorProductLibraryTab.vue";
import OperatorReversePromptTab from "../components/OperatorReversePromptTab.vue";
import SharedTabooLibraryTab from "../components/SharedTabooLibraryTab.vue";
import ViralBreakdownTab from "../components/ViralBreakdownTab.vue";
import ScriptRiskStudioTab from "../components/ScriptRiskStudioTab.vue";
import TencentAdsMonitorTab from "../components/TencentAdsMonitorTab.vue";
import WorkflowCanvasTab from "../components/WorkflowCanvasTab.vue";

const route = useRoute();
const router = useRouter();
const auth = useAuthStore();
const dispatchTableRef = ref<InstanceType<typeof DispatchOrderTableTab> | null>(null);

function onQuickDispatched() {
  router.push("/operator?tab=dispatches");
  dispatchTableRef.value?.reload();
}

function onFissionFromHotCreative(hot: { creative_id: string; component_name: string; product_name?: string; max_daily_cost?: number }) {
  router.push("/operator?tab=dispatches");
  setTimeout(() => {
    dispatchTableRef.value?.openCreate({
      project_name: hot.product_name || "",
      video_link: `${hot.component_name} (DCID:${hot.creative_id})`,
      demand_type: "爆款裂变",
      remark: `日耗 ¥${hot.max_daily_cost || 3000}+ 起量爆款，优先裂变迭代`,
    });
  }, 150);
}
const activeTab = ref(String(route.query.tab || "ads"));
const keyword = ref("");
const assetBgmsMap = reactive<Record<number, any[]>>({});
const assetBgmLoading = reactive<Record<number, boolean>>({});

watch(
  () => route.query.tab,
  (val) => {
    activeTab.value = String(val || "ads");
    if (activeTab.value === "tasks_manage") {
      loadAllTasks();
    } else if (activeTab.value === "assets") {
      loadAssets();
    } else if (activeTab.value === "breakdown") {
      breakdownRef.value?.reload();
    }
  }
);

async function onAssetExpand(row: any, expandedRows: any[]) {
  if (!expandedRows.some((r) => r.id === row.id)) return;
  assetBgmLoading[row.id] = true;
  try {
    assetBgmsMap[row.id] = await apiRequest<any[]>(`/assets/${row.id}/bgms`);
  } finally {
    assetBgmLoading[row.id] = false;
  }
}

async function handleDeleteAsset(row: any) {
  try {
    if (auth.role === "admin") {
      await ElMessageBox.confirm(`确认永久删除素材「${row.title}」？`, "运营主管直接删除", {
        type: "warning",
        confirmButtonText: "确认删除",
        cancelButtonText: "取消",
      });
      const res = await apiRequest<{ message: string }>(`/assets/${row.id}`, { method: "DELETE" });
      ElMessage.success(res.message);
      await loadAssets();
    } else {
      const { value } = await ElMessageBox.prompt(
        `删除素材「${row.title}」需发送消息请示运营主管审批，请填写简短原因：`,
        "向运营主管申请删除",
        {
          confirmButtonText: "发送删除申请",
          cancelButtonText: "取消",
          inputPlaceholder: "如：素材重复 / 分镜无用",
        }
      );
      const q = value ? `?reason=${encodeURIComponent(value)}` : "";
      const res = await apiRequest<{ message: string }>(`/assets/${row.id}${q}`, { method: "DELETE" });
      ElMessage.success(res.message);
      await loadAssets();
    }
  } catch (err: any) {
    if (err !== "cancel" && err !== "close") {
      ElMessage.error(err?.detail || "操作失败");
    }
  }
}

const assets = ref<any[]>([]);
const allTasks = ref<any[]>([]);
const frameworks = ref<any[]>([]);
const editors = ref<UserInfo[]>([]);
const focusAssetId = ref<number | null>(null);
const breakdownRef = ref<InstanceType<typeof ViralBreakdownTab> | null>(null);

const opEditTaskDialog = ref(false);
const savingOpTask = ref(false);
const opEditTaskForm = reactive({
  id: 0,
  title: "",
  priority_stars: 3,
  production_mode: "remix" as "remix" | "generate",
  task_mode: "open" as "open" | "assigned",
  assigned_to: null as number | null,
  description: "",
});

async function loadAllTasks() {
  allTasks.value = await apiRequest<any[]>("/tasks?scope=all");
}

function openOpEditTask(row: any) {
  opEditTaskForm.id = row.id;
  opEditTaskForm.title = row.title || "";
  opEditTaskForm.priority_stars = row.priority_stars || 3;
  opEditTaskForm.production_mode = row.production_mode === "generate" ? "generate" : "remix";
  opEditTaskForm.task_mode = row.task_mode === "assigned" ? "assigned" : "open";
  opEditTaskForm.assigned_to = row.assigned_to || null;
  opEditTaskForm.description = row.description || "";
  opEditTaskDialog.value = true;
}

async function submitOpEditTask() {
  if (!opEditTaskForm.title.trim()) {
    ElMessage.warning("请填写任务标题");
    return;
  }
  savingOpTask.value = true;
  try {
    await apiRequest(`/tasks/${opEditTaskForm.id}`, {
      method: "PATCH",
      body: JSON.stringify({
        title: opEditTaskForm.title,
        priority_stars: opEditTaskForm.priority_stars,
        production_mode: opEditTaskForm.production_mode,
        task_mode: opEditTaskForm.task_mode,
        assigned_to: opEditTaskForm.assigned_to,
        description: opEditTaskForm.description,
      }),
    });
    ElMessage.success("任务修改已保存");
    opEditTaskDialog.value = false;
    await loadAllTasks();
  } catch (err: any) {
    ElMessage.error(err?.detail || "修改任务失败");
  } finally {
    savingOpTask.value = false;
  }
}

async function handleOpDeleteTask(row: any) {
  try {
    await ElMessageBox.confirm(`确定删除任务「${row.title}」？删除后不可恢复。`, "删除任务", {
      type: "warning",
      confirmButtonText: "确认删除",
      cancelButtonText: "取消",
    });
    await apiRequest(`/tasks/${row.id}`, { method: "DELETE" });
    ElMessage.success("任务已删除");
    await loadAllTasks();
  } catch (err: any) {
    if (err !== "cancel") {
      ElMessage.error(err?.detail || "删除任务失败");
    }
  }
}
const aiProgress = reactive({ active: false, percent: 0, label: "" });
let aiProgressTimer: ReturnType<typeof setInterval> | null = null;

function startAiProgress(title: string) {
  if (aiProgressTimer) clearInterval(aiProgressTimer);
  aiProgress.active = true;
  aiProgress.percent = 12;
  aiProgress.label = `正在 AI 拆解《${title}》：拉取视频 → FFmpeg 抽关键帧 → Qwen3-VL-Plus 多模态分析...`;
  aiProgressTimer = setInterval(() => {
    if (aiProgress.percent < 90) {
      aiProgress.percent = Math.min(90, aiProgress.percent + Math.floor(Math.random() * 8 + 4));
    }
  }, 450);
}

function stopAiProgress(done: boolean) {
  if (aiProgressTimer) {
    clearInterval(aiProgressTimer);
    aiProgressTimer = null;
  }
  if (done) {
    aiProgress.percent = 100;
    aiProgress.label = "AI 拆解完成，正在跳转爆款拆解台...";
    setTimeout(() => {
      aiProgress.active = false;
      aiProgress.percent = 0;
    }, 500);
  } else {
    aiProgress.active = false;
    aiProgress.percent = 0;
  }
}

const uploadDialog = ref(false);
const uploading = ref(false);
const selectedFile = ref<File | null>(null);
const newAsset = reactive({
  title: "",
  product_name: "草本热敷贴",
  asset_type: "external_viral",
  category: "大健康",
  slot_hint: "01",
  duration_sec: 126,
});

const taskDialog = ref(false);
const taskVideoFile = ref<File | null>(null);
const taskTemplates = ref<any[]>([]);
const newTask = reactive({
  title: "",
  asset_id: 0,
  product_name: "草本热敷贴",
  priority_stars: 4,
  production_mode: "remix" as "remix" | "generate",
  prompt_template_code: "",
  prompt_count: 6,
  task_mode: "open",
  assigned_to: null as number | null,
  description: "",
});

async function loadTaskTemplates() {
  taskTemplates.value = await apiRequest<any[]>(`/prompts/templates?production_mode=${newTask.production_mode}`);
  if (taskTemplates.value.length) {
    newTask.prompt_template_code = taskTemplates.value[0].code;
  }
}

function onTaskVideoSelect(e: Event) {
  const f = (e.target as HTMLInputElement).files?.[0] || null;
  taskVideoFile.value = f;
  if (f && !newTask.title) {
    newTask.title = `复刻任务 - ${f.name.replace(/\.[^/.]+$/, "")}`;
  }
}

async function openDirectTaskModal() {
  newTask.asset_id = 0;
  newTask.title = "";
  newTask.description = "";
  taskVideoFile.value = null;
  await loadTaskTemplates();
  taskDialog.value = true;
}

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
    ElMessage.success(`音频提取成功（${res.duration_sec}s），展开该视频即可试听和下载`);
    bgmDialog.value = false;
    if (bgmForm.source_asset_id) {
      assetBgmsMap[bgmForm.source_asset_id] = await apiRequest<any[]>(`/assets/${bgmForm.source_asset_id}/bgms`);
    }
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
  await Promise.all([loadAssets(), loadAllTasks()]);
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
  startAiProgress(asset.title);
  try {
    const res = await apiRequest<any>(`/analyses/${asset.id}/run`, { method: "POST" });
    stopAiProgress(true);
    ElMessage.success(res.reused_from_cache ? "命中知识库缓存（0 算力复用）" : "爆款 7 段拆解完成并已入库");
    focusAssetId.value = asset.id;
    router.push("/operator?tab=breakdown");
    activeTab.value = "breakdown";
    await breakdownRef.value?.reload();
  } catch (err: any) {
    stopAiProgress(false);
    ElMessage.error(err?.detail || "拆解失败");
  }
}

async function openTaskModal(asset: any) {
  newTask.asset_id = asset.id;
  newTask.title = `复刻制作 - ${asset.title}`;
  newTask.product_name = asset.product_name || "草本热敷贴";
  newTask.description = "";
  taskVideoFile.value = null;
  await loadTaskTemplates();
  taskDialog.value = true;
}

async function submitTask() {
  if (!newTask.title.trim()) {
    ElMessage.warning("请填写任务标题");
    return;
  }
  uploading.value = true;
  try {
    let targetAssetId = newTask.asset_id;
    if (!targetAssetId && taskVideoFile.value) {
      const f = taskVideoFile.value;
      const presign = await apiRequest<{ object_key: string; upload_url: string }>("/assets/upload-url", {
        method: "POST",
        body: JSON.stringify({
          filename: f.name,
          asset_type: "external_viral",
          content_type: f.type || "video/mp4",
        }),
      });
      const putRes = await fetch(presign.upload_url, {
        method: "PUT",
        headers: { "Content-Type": f.type || "video/mp4" },
        body: f,
      });
      if (!putRes.ok) throw { detail: `目标视频上传失败 (HTTP ${putRes.status})` };
      const created = await apiRequest<{ id: number }>("/assets", {
        method: "POST",
        body: JSON.stringify({
          title: f.name.replace(/\.[^/.]+$/, ""),
          asset_type: "external_viral",
          product_name: newTask.product_name,
          object_key: presign.object_key,
          file_size_bytes: f.size,
        }),
      });
      targetAssetId = created.id;
      await loadAssets();
    }
    if (!targetAssetId) {
      ElMessage.warning("请先上传或选择一个复刻目标视频");
      return;
    }
    const res = await apiRequest<any>("/tasks", {
      method: "POST",
      body: JSON.stringify({ ...newTask, asset_id: targetAssetId }),
    });
    ElMessage.success(`已发布 ${res.priority_stars}★ 复刻任务，系统自动生成 ${res.generated_prompts?.length || 0} 条提示词`);
    taskDialog.value = false;
    await loadAllTasks();
  } catch (err: any) {
    ElMessage.error(err?.detail || "发布失败");
  } finally {
    uploading.value = false;
  }
}

onMounted(loadInit);
</script>

<style scoped>
.ai-progress-banner {
  margin-bottom: 14px;
  padding: 10px 14px;
  background: #eff6ff;
  border: 1px solid #bfdbfe;
  border-radius: 8px;
}
.ai-progress-top {
  display: flex;
  justify-content: space-between;
  font-size: 12px;
  font-weight: 600;
  color: #1d4ed8;
  margin-bottom: 6px;
}
.sidebar-driven-tabs :deep(> .el-tabs__header) {
  display: none;
}
.bgm-expand-box {
  padding: 10px 18px;
  background: #f8fafc;
  border-radius: 6px;
}
.bgm-expand-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 8px;
  font-size: 12px;
  color: #334155;
}
.bgm-expand-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.bgm-expand-item {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 6px 10px;
  background: #fff;
  border: 1px solid #e2e8f0;
  border-radius: 6px;
  font-size: 12px;
}
.bgm-item-actions {
  display: flex;
  align-items: center;
  gap: 10px;
}
.bgm-expand-empty {
  font-size: 12px;
  color: #94a3b8;
  padding: 6px 0;
}
.dl-link {
  color: #2563eb;
  text-decoration: none;
  font-size: 12px;
}
.dl-link:hover {
  text-decoration: underline;
}
</style>
