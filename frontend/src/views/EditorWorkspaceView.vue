<template>
  <div>
    <el-alert
      title="剪辑专属工作台（按派单运营独立分池 · 严禁跨运营混用）"
      type="success"
      description="请在「我的派单列表」按派单运营查看指派任务并交片，提交成片后将自动按规范命名并把运营分单表进度置为「已完成」。"
      show-icon
      :closable="false"
      style="margin-bottom: 14px"
    />

    <el-tabs v-model="tab" class="sidebar-driven-tabs" @tab-change="onTabChange">
      <el-tab-pane label="我的派单列表（按运营分组）" name="my_dispatches">
        <DispatchOrderTableTab mode="editor" />
      </el-tab-pane>

      <el-tab-pane label="产线A：单剪 / 480p 短片池" name="clip_pool">
        <EditorClipPoolTab />
      </el-tab-pane>

      <el-tab-pane label="产线B：数字人口播批产" name="digital_human">
        <EditorDigitalHumanTab />
      </el-tab-pane>

      <el-tab-pane label="产线C：同运营 ABC 混剪台" name="abc_remix">
        <EditorAbcRemixTab />
      </el-tab-pane>

      <el-tab-pane label="双空镜库 & 分段 BGM 库" name="shared_lib">
        <EditorSharedLibraryTab />
      </el-tab-pane>

      <el-tab-pane label="我的成片消耗与 ROI" name="my_roi">
        <el-card shadow="never">
          <template #header>
            <div style="display: flex; justify-content: space-between; align-items: center">
              <strong>我的成片消耗与 ROI（仅展示本人名下成片投放表现）</strong>
              <el-button size="small" @click="loadMyRoi">刷新数据</el-button>
            </div>
          </template>
          <el-row :gutter="14" style="margin-bottom: 14px">
            <el-col :span="6"><el-statistic title="已投放成片数" :value="myRoiData.my_summary?.asset_count || 0" /></el-col>
            <el-col :span="6"><el-statistic title="累计消耗 (元)" :value="myRoiData.my_summary?.total_cost || 0" :precision="2" /></el-col>
            <el-col :span="6"><el-statistic title="累计转化" :value="myRoiData.my_summary?.conversions || 0" /></el-col>
            <el-col :span="6"><el-statistic title="综合 ROI" :value="myRoiData.my_summary?.roi || 0" :precision="2" /></el-col>
          </el-row>
          <el-table :data="myRoiData.my_assets || []" stripe size="small">
            <el-table-column prop="asset_id" label="素材ID" width="80" />
            <el-table-column prop="title" label="成片名称" min-width="200" show-overflow-tooltip />
            <el-table-column prop="product_name" label="产品" width="120" />
            <el-table-column prop="operator_name" label="对接运营" width="100" />
            <el-table-column prop="cost" label="消耗(元)" width="105" />
            <el-table-column prop="conversions" label="转化" width="80" />
            <el-table-column prop="roi" label="ROI" width="85" />
            <el-table-column prop="latest_date" label="最近数据日" width="110" />
          </el-table>
        </el-card>
      </el-tab-pane>
      <el-tab-pane label="开放任务大厅（抢单 · 星级高置顶）" name="open_pool">
        <el-table :data="tasks" stripe>
          <el-table-column label="紧急度" width="115">
            <template #default="{ row }">
              <el-tag :type="row.priority_stars >= 5 ? 'danger' : row.priority_stars >= 4 ? 'warning' : 'info'" size="small">
                {{ "★".repeat(row.priority_stars || 3) }} ({{ row.priority_stars || 3 }}星)
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column label="模式" width="85">
            <template #default="{ row }">
              <el-tag size="small" :type="row.production_mode === 'generate' ? 'primary' : 'success'">
                {{ row.production_mode === "generate" ? "AI生成" : "混剪" }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column prop="title" label="任务标题" min-width="180" />
          <el-table-column prop="asset_title" label="复刻目标视频" min-width="160" />
          <el-table-column label="并发锁占用" width="115">
            <template #default="{ row }">
              <el-tag :type="row.active_asset_claims >= row.max_asset_claims ? 'danger' : 'success'" size="small">
                {{ row.active_asset_claims }} / {{ row.max_asset_claims }} 人
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column label="操作" width="350">
            <template #default="{ row }">
              <el-button link type="primary" @click="previewAsset(row.asset_id)">看目标片</el-button>
              <el-button v-if="row.generated_prompts?.length" link type="warning" @click="openTaskPrompts(row)">
                提示词({{ row.generated_prompts.length }})
              </el-button>
              <el-button link type="info" @click="openEditTask(row)">修改</el-button>
              <el-button link type="danger" @click="handleDeleteTask(row)">删除</el-button>
              <el-button
                size="small"
                type="primary"
                :disabled="row.active_asset_claims >= row.max_asset_claims"
                @click="claimTask(row.id)"
              >
                抢单领取
              </el-button>
            </template>
          </el-table-column>
        </el-table>
      </el-tab-pane>

      <el-tab-pane label="我的任务" name="mine">
        <el-table :data="tasks" stripe>
          <el-table-column label="紧急度" width="110">
            <template #default="{ row }">
              <el-tag :type="row.priority_stars >= 5 ? 'danger' : row.priority_stars >= 4 ? 'warning' : 'info'" size="small">
                {{ "★".repeat(row.priority_stars || 3) }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column prop="title" label="任务标题" min-width="170" />
          <el-table-column prop="asset_title" label="复刻目标视频" min-width="150" />
          <el-table-column prop="output_asset_title" label="已交成片" min-width="140" show-overflow-tooltip />
          <el-table-column prop="status" label="状态" width="95" />
          <el-table-column label="操作" width="370">
            <template #default="{ row }">
              <el-button link type="primary" @click="previewAsset(row.asset_id)">看目标片</el-button>
              <el-button v-if="row.generated_prompts?.length" link type="warning" @click="openTaskPrompts(row)">
                提示词({{ row.generated_prompts.length }})
              </el-button>
              <el-button v-if="row.output_asset_id" link type="success" @click="previewAsset(row.output_asset_id)">看成片</el-button>
              <el-button v-if="row.status === 'open'" size="small" type="primary" @click="claimTask(row.id)">
                确认接单
              </el-button>
              <el-button v-if="row.status === 'in_progress'" size="small" type="success" @click="openSubmitOutput(row)">
                上传成片提交
              </el-button>
              <el-button v-if="row.status === 'in_progress'" size="small" type="warning" @click="releaseTask(row.id, false)">
                释放名额
              </el-button>
            </template>
          </el-table-column>
        </el-table>
      </el-tab-pane>

      <el-tab-pane label="长片 15s 拆段 & 三轨混剪" name="long_split">
        <LongVideoSplitterTab />
      </el-tab-pane>

      <el-tab-pane label="爆款拆解 & 自主混剪台" name="breakdown">
        <ViralBreakdownTab
          ref="editorBreakdownRef"
          :focus-asset-id="focusAssetId"
          @asset-saved="loadAssets"
        />
      </el-tab-pane>

      <el-tab-pane label="爆款复刻 & 提示词批量生成" name="replicate">
        <EditorReplicationTab />
      </el-tab-pane>

      <el-tab-pane label="素材整理 & 伴随 BGM" name="my_assets">
        <div class="toolbar">
          <el-input v-model="assetKeyword" placeholder="搜索素材标题" style="width: 240px" clearable @change="loadAssets" />
          <el-button type="primary" @click="uploadDialog = true">自主上传片段 / 成片</el-button>
        </div>

        <el-table :data="assets" stripe row-key="id" @expand-change="onEditorAssetExpand">
          <el-table-column type="expand" width="44">
            <template #default="{ row }">
              <div class="bgm-expand-box">
                <div class="bgm-expand-head">
                  <span><strong>关联 BGM / 分离音频</strong></span>
                  <el-button size="small" type="primary" plain @click="openBgmModal(row)">从本视频提取 BGM</el-button>
                </div>
                <div v-if="editorBgmLoading[row.id]" class="bgm-expand-empty">正在加载对应 BGM...</div>
                <div v-else-if="editorBgmsMap[row.id]?.length" class="bgm-expand-list">
                  <div v-for="b in editorBgmsMap[row.id]" :key="b.id" class="bgm-expand-item">
                    <div>
                      <strong>{{ b.title }}</strong>
                      <el-tag size="small" effect="plain" style="margin-left: 6px">{{ b.video_type }}</el-tag>
                    </div>
                    <div class="bgm-item-actions">
                      <audio v-if="b.preview_url" :src="b.preview_url" controls style="height: 30px; width: 240px" />
                      <a v-if="b.download_url" :href="b.download_url" download class="dl-link">本地下载</a>
                    </div>
                  </div>
                </div>
                <div v-else class="bgm-expand-empty">暂无伴随 BGM，点击右上角即可提取或从拆解分镜保存</div>
              </div>
            </template>
          </el-table-column>
          <el-table-column prop="id" label="ID" width="60" />
          <el-table-column label="素材标题" min-width="180">
            <template #default="{ row }">
              <span>{{ row.title }}</span>
              <el-tag v-if="row.status === 'pending_delete'" size="small" type="warning" style="margin-left: 6px">
                待主管审批删除
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column prop="product_name" label="所属产品" width="115" show-overflow-tooltip />
          <el-table-column prop="asset_type" label="类型" width="105" />
          <el-table-column prop="slot_hint" label="槽位" width="65" />
          <el-table-column label="时长" width="70">
            <template #default="{ row }">{{ row.duration_sec ? `${row.duration_sec}s` : "-" }}</template>
          </el-table-column>
          <el-table-column label="操作" width="320">
            <template #default="{ row }">
              <el-button link type="primary" @click="previewAsset(row.id)">预览</el-button>
              <el-button link type="warning" @click="runEditorBreakdown(row)">AI拆解</el-button>
              <el-button link type="info" @click="openClipModal(row)">截片段</el-button>
              <el-button link type="success" @click="openBgmModal(row)">抽BGM</el-button>
              <el-button
                link
                type="danger"
                :disabled="row.status === 'pending_delete' && auth.role !== 'admin'"
                @click="handleEditorDeleteAsset(row)"
              >
                {{ auth.role === "admin" ? "删除" : row.status === "pending_delete" ? "审批中" : "删除" }}
              </el-button>
            </template>
          </el-table-column>
        </el-table>
      </el-tab-pane>

      <el-tab-pane label="Agent 工作流画布" name="workflow_canvas">
        <WorkflowCanvasTab />
      </el-tab-pane>
    </el-tabs>

    <!-- 任务修改弹窗（任务大厅直接修改标题/星级/模式/要求） -->
    <el-dialog v-model="editTaskDialog" title="修改任务信息" width="480px">
      <el-form :model="editTaskForm" label-width="90px" size="small">
        <el-form-item label="任务标题"><el-input v-model="editTaskForm.title" /></el-form-item>
        <el-form-item label="紧急星级">
          <el-rate v-model="editTaskForm.priority_stars" show-text :texts="['1星', '2星', '3星', '4星', '5星特急']" />
        </el-form-item>
        <el-form-item label="制作模式">
          <el-radio-group v-model="editTaskForm.production_mode">
            <el-radio-button value="remix">混剪</el-radio-button>
            <el-radio-button value="generate">AI 生成</el-radio-button>
          </el-radio-group>
        </el-form-item>
        <el-form-item label="制作要求"><el-input v-model="editTaskForm.description" type="textarea" :rows="3" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="editTaskDialog = false">取消</el-button>
        <el-button type="primary" :loading="savingTaskEdit" @click="submitEditTask">保存修改</el-button>
      </template>
    </el-dialog>

    <!-- 剪辑自主上传素材/成片弹窗 -->
    <el-dialog v-model="uploadDialog" title="自主上传素材或成片（直传 MinIO）" width="460px">
      <el-form :model="newAsset" label-width="90px">
        <el-form-item label="标题"><el-input v-model="newAsset.title" /></el-form-item>
        <el-form-item label="所属产品"><el-input v-model="newAsset.product_name" placeholder="同产品混剪校验必填，如：草本热敷贴" /></el-form-item>
        <el-form-item label="素材类型">
          <el-select v-model="newAsset.asset_type" style="width: 100%">
            <el-option label="自主制作成片" value="finished" />
            <el-option label="混剪候选片段 (15-30s)" value="raw_clip" />
            <el-option label="数字人口播底板" value="avatar_base" />
          </el-select>
        </el-form-item>
        <el-form-item label="建议槽位">
          <el-select v-model="newAsset.slot_hint" clearable style="width: 100%">
            <el-option v-for="s in ['01','02','03','04','05','06','07']" :key="s" :label="`${s} 号位`" :value="s" />
          </el-select>
        </el-form-item>
        <el-form-item label="视频文件">
          <input type="file" accept="video/*" @change="onAssetFileSelect" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="uploadDialog = false">取消</el-button>
        <el-button type="primary" :loading="uploading" @click="submitSelfAsset">上传入库</el-button>
      </template>
    </el-dialog>

    <!-- MP4 截片段弹窗 -->
    <el-dialog v-model="clipDialog" title="FFmpeg 截取候选片段（建议 15s–30s）" width="430px">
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
        <el-button type="primary" :loading="mediaBusy" @click="submitClip">截取入库</el-button>
      </template>
    </el-dialog>

    <!-- MP4 抽 BGM 弹窗 -->
    <el-dialog v-model="bgmDialog" title="从 MP4 提取纯音频入 BGM 库" width="430px">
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
      </el-form>
      <template #footer>
        <el-button @click="bgmDialog = false">取消</el-button>
        <el-button type="primary" :loading="mediaBusy" @click="submitExtractBgm">提取入库</el-button>
      </template>
    </el-dialog>

    <!-- 剪辑上传成片并提交任务弹窗 -->
    <el-dialog v-model="submitDialog" title="上传剪辑成片并提交任务（直传 MinIO）" width="460px">
      <el-form :model="submitForm" label-width="85px">
        <el-form-item label="成片标题"><el-input v-model="submitForm.title" /></el-form-item>
        <el-form-item label="成片视频">
          <input type="file" accept="video/*" @change="onFileSelect" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="submitDialog = false">取消</el-button>
        <el-button type="primary" :loading="uploading" @click="doSubmitOutput">上传并提交完成</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="previewDialog" title="视频在线流式预览（无需下载）" width="640px" @closed="previewUrl = ''">
      <video v-if="previewUrl" :src="previewUrl" controls style="width: 100%; max-height: 460px; background: #000" />
    </el-dialog>

    <!-- 查看任务自动生成的提示词 -->
    <el-dialog v-model="promptsDialog" :title="`复刻任务提示词 · ${promptTaskTitle}`" width="680px">
      <div v-for="p in taskPrompts" :key="p.id" style="border: 1px solid #e5e7eb; border-radius: 6px; padding: 10px; margin-bottom: 10px">
        <div style="display: flex; justify-content: space-between; margin-bottom: 6px">
          <div>
            <el-tag size="small">{{ p.granularity_label }}</el-tag>
            <strong style="margin-left: 6px">{{ p.scene_tag }}</strong>
          </div>
          <el-button link type="primary" size="small" @click="copyPromptText(p.prompt_text)">复制</el-button>
        </div>
        <div style="font-size: 13px; line-height: 1.6">{{ p.prompt_text }}</div>
      </div>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage, ElMessageBox } from "element-plus";
import { apiRequest } from "../api/client";
import { useAuthStore } from "../stores/auth";
import DispatchOrderTableTab from "../components/DispatchOrderTableTab.vue";
import EditorAbcRemixTab from "../components/EditorAbcRemixTab.vue";
import EditorClipPoolTab from "../components/EditorClipPoolTab.vue";
import EditorDigitalHumanTab from "../components/EditorDigitalHumanTab.vue";
import EditorReplicationTab from "../components/EditorReplicationTab.vue";
import EditorSharedLibraryTab from "../components/EditorSharedLibraryTab.vue";
import LongVideoSplitterTab from "../components/LongVideoSplitterTab.vue";
import ViralBreakdownTab from "../components/ViralBreakdownTab.vue";
import WorkflowCanvasTab from "../components/WorkflowCanvasTab.vue";

const route = useRoute();
const router = useRouter();
const auth = useAuthStore();
const canManageTasks = computed(() => auth.role === "admin" || auth.role === "operator");

const tab = ref(String(route.query.tab || "my_dispatches"));
const focusAssetId = ref<number | null>(null);
const editorBreakdownRef = ref<InstanceType<typeof ViralBreakdownTab> | null>(null);
const editorBgmsMap = reactive<Record<number, any[]>>({});
const editorBgmLoading = reactive<Record<number, boolean>>({});
const tasks = ref<any[]>([]);

async function onEditorAssetExpand(row: any, expandedRows: any[]) {
  if (!expandedRows.some((r) => r.id === row.id)) return;
  editorBgmLoading[row.id] = true;
  try {
    editorBgmsMap[row.id] = await apiRequest<any[]>(`/assets/${row.id}/bgms`);
  } finally {
    editorBgmLoading[row.id] = false;
  }
}

async function handleEditorDeleteAsset(row: any) {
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
        `删除素材「${row.title}」需向运营主管发送审批消息，请填写删除原因：`,
        "向运营主管申请删除",
        {
          confirmButtonText: "发送申请",
          cancelButtonText: "取消",
          inputPlaceholder: "如：片段重复 / 质量不达标",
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
const editTaskDialog = ref(false);
const savingTaskEdit = ref(false);
const editTaskForm = reactive({
  id: 0,
  title: "",
  priority_stars: 3,
  production_mode: "remix" as "remix" | "generate",
  description: "",
});

watch(
  () => route.query.tab,
  async (val) => {
    const next = String(val || "open_pool");
    if (next !== tab.value) {
      tab.value = next;
      await onTabChange();
    }
  }
);

function openEditTask(row: any) {
  if (!canManageTasks.value) {
    ElMessage.warning("权限不足：仅运营主管和投放运营可修改任务");
    return;
  }
  editTaskForm.id = row.id;
  editTaskForm.title = row.title || "";
  editTaskForm.priority_stars = row.priority_stars || 3;
  editTaskForm.production_mode = row.production_mode === "generate" ? "generate" : "remix";
  editTaskForm.description = row.description || "";
  editTaskDialog.value = true;
}

async function handleDeleteTask(row: any) {
  if (!canManageTasks.value) {
    ElMessage.warning("权限不足：仅运营主管和投放运营可删除任务");
    return;
  }
  try {
    await ElMessageBox.confirm(`确定删除任务「${row.title}」？删除后不可恢复。`, "删除任务", {
      type: "warning",
      confirmButtonText: "确认删除",
      cancelButtonText: "取消",
    });
    await apiRequest(`/tasks/${row.id}`, { method: "DELETE" });
    ElMessage.success("任务已删除");
    await loadTasks();
  } catch (err: any) {
    if (err !== "cancel") {
      ElMessage.error(err?.detail || "删除任务失败");
    }
  }
}

async function runEditorBreakdown(asset: any) {
  try {
    const res = await apiRequest<any>(`/analyses/${asset.id}/run`, { method: "POST" });
    ElMessage.success(res.reused_from_cache ? "命中知识库缓存（0 算力复用）" : "爆款拆解完成并已入库");
    focusAssetId.value = asset.id;
    router.push("/editor?tab=breakdown");
    tab.value = "breakdown";
    await editorBreakdownRef.value?.reload();
  } catch (err: any) {
    ElMessage.error(err?.detail || "拆解失败");
  }
}

async function submitEditTask() {
  if (!editTaskForm.title.trim()) {
    ElMessage.warning("请填写任务标题");
    return;
  }
  savingTaskEdit.value = true;
  try {
    await apiRequest(`/tasks/${editTaskForm.id}`, {
      method: "PATCH",
      body: JSON.stringify({
        title: editTaskForm.title,
        priority_stars: editTaskForm.priority_stars,
        production_mode: editTaskForm.production_mode,
        description: editTaskForm.description,
      }),
    });
    ElMessage.success("任务修改已保存");
    editTaskDialog.value = false;
    await loadTasks();
  } catch (err: any) {
    ElMessage.error(err?.detail || "修改任务失败");
  } finally {
    savingTaskEdit.value = false;
  }
}
const assets = ref<any[]>([]);
const myRoiData = ref<any>({ my_summary: {}, my_assets: [] });

async function loadMyRoi() {
  try {
    myRoiData.value = await apiRequest<any>("/ads/leaderboards");
  } catch {
    // ignore
  }
}
const assetKeyword = ref("");
const previewDialog = ref(false);
const previewUrl = ref("");

const promptsDialog = ref(false);
const promptTaskTitle = ref("");
const taskPrompts = ref<any[]>([]);

const submitDialog = ref(false);
const uploading = ref(false);
const selectedFile = ref<File | null>(null);
const submitForm = reactive({ task_id: 0, title: "" });

const uploadDialog = ref(false);
const assetFile = ref<File | null>(null);
const newAsset = reactive({ title: "", product_name: "", asset_type: "finished", slot_hint: "01" });

function openTaskPrompts(row: any) {
  promptTaskTitle.value = row.title;
  taskPrompts.value = row.generated_prompts || [];
  promptsDialog.value = true;
}

async function copyPromptText(text: string) {
  await navigator.clipboard.writeText(text);
  ElMessage.success("已复制提示词");
}

const mediaBusy = ref(false);
const clipDialog = ref(false);
const clipForm = reactive({ source_asset_id: 0, title: "", start_sec: 0, end_sec: 20, slot_hint: "01" });
const bgmDialog = ref(false);
const bgmForm = reactive({ source_asset_id: 0, title: "", video_type: "痛点养护" });

async function loadTasks() {
  if (tab.value !== "open_pool" && tab.value !== "mine") return;
  tasks.value = await apiRequest<any[]>(`/tasks?scope=${tab.value}`);
}

async function loadAssets() {
  const q = assetKeyword.value ? `?keyword=${encodeURIComponent(assetKeyword.value)}` : "";
  const res = await apiRequest<{ items: any[] }>(`/assets${q}`);
  assets.value = res.items;
}

async function onTabChange() {
  if (tab.value === "open_pool" || tab.value === "mine") {
    await loadTasks();
  } else if (tab.value === "my_assets") {
    await loadAssets();
  } else if (tab.value === "my_roi") {
    await loadMyRoi();
  } else if (tab.value === "breakdown") {
    await editorBreakdownRef.value?.reload();
  }
}

async function claimTask(taskId: number) {
  try {
    await apiRequest(`/tasks/${taskId}/claim`, { method: "POST" });
    ElMessage.success("领单成功，已占用并发锁名额");
    await loadTasks();
  } catch (err: any) {
    ElMessage.error(err?.detail || "领单失败");
  }
}

async function releaseTask(taskId: number, complete: boolean) {
  try {
    await apiRequest(`/tasks/${taskId}/release?complete=${complete}`, { method: "POST" });
    ElMessage.success(complete ? "任务已提交完成" : "已释放制作名额");
    await loadTasks();
  } catch (err: any) {
    ElMessage.error(err?.detail || "操作失败");
  }
}

function openSubmitOutput(row: any) {
  submitForm.task_id = row.id;
  submitForm.title = `${row.title}-成片`;
  selectedFile.value = null;
  submitDialog.value = true;
}

function onFileSelect(e: Event) {
  const input = e.target as HTMLInputElement;
  selectedFile.value = input.files?.[0] || null;
}

function onAssetFileSelect(e: Event) {
  const input = e.target as HTMLInputElement;
  assetFile.value = input.files?.[0] || null;
  if (assetFile.value && !newAsset.title) {
    newAsset.title = assetFile.value.name.replace(/\.[^/.]+$/, "");
  }
}

async function submitSelfAsset() {
  if (!newAsset.title) {
    ElMessage.warning("请填写标题");
    return;
  }
  uploading.value = true;
  try {
    const filename = assetFile.value?.name || `${newAsset.title}.mp4`;
    const presign = await apiRequest<{ object_key: string; upload_url: string }>("/assets/upload-url", {
      method: "POST",
      body: JSON.stringify({
        filename,
        asset_type: newAsset.asset_type,
        content_type: assetFile.value?.type || "video/mp4",
      }),
    });
    if (assetFile.value) {
      const putRes = await fetch(presign.upload_url, {
        method: "PUT",
        headers: { "Content-Type": assetFile.value.type || "video/mp4" },
        body: assetFile.value,
      });
      if (!putRes.ok) throw { detail: `直传存储失败 (HTTP ${putRes.status})` };
    }
    await apiRequest("/assets", {
      method: "POST",
      body: JSON.stringify({
        ...newAsset,
        object_key: presign.object_key,
        file_size_bytes: assetFile.value?.size || 0,
      }),
    });
    ElMessage.success("自主上传入库成功");
    uploadDialog.value = false;
    newAsset.title = "";
    assetFile.value = null;
    await loadAssets();
  } catch (err: any) {
    ElMessage.error(err?.detail || "上传失败");
  } finally {
    uploading.value = false;
  }
}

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
    ElMessage.success(`截取成功（${res.duration_sec}s）`);
    clipDialog.value = false;
    await loadAssets();
  } catch (err: any) {
    ElMessage.error(err?.detail || "截取失败");
  } finally {
    mediaBusy.value = false;
  }
}

function openBgmModal(asset: any) {
  bgmForm.source_asset_id = asset.id;
  bgmForm.title = `${asset.title}-提取BGM`;
  bgmDialog.value = true;
}

async function submitExtractBgm() {
  mediaBusy.value = true;
  try {
    const res = await apiRequest<any>("/media/extract-bgm", { method: "POST", body: JSON.stringify(bgmForm) });
    ElMessage.success(`提取成功（${res.duration_sec}s），已入库 BGM`);
    bgmDialog.value = false;
  } catch (err: any) {
    ElMessage.error(err?.detail || "提取失败");
  } finally {
    mediaBusy.value = false;
  }
}

async function doSubmitOutput() {
  if (!submitForm.title) {
    ElMessage.warning("请填写成片标题");
    return;
  }
  uploading.value = true;
  try {
    const filename = selectedFile.value?.name || `${submitForm.title}.mp4`;
    const presign = await apiRequest<{ object_key: string; upload_url: string }>("/assets/upload-url", {
      method: "POST",
      body: JSON.stringify({
        filename,
        asset_type: "finished",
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
        throw { detail: `成片直传 MinIO 失败 (HTTP ${putRes.status})` };
      }
    }
    const createdAsset = await apiRequest<{ id: number }>("/assets", {
      method: "POST",
      body: JSON.stringify({
        title: submitForm.title,
        asset_type: "finished",
        object_key: presign.object_key,
        file_size_bytes: selectedFile.value?.size || 0,
      }),
    });
    await apiRequest(`/tasks/${submitForm.task_id}/submit-output`, {
      method: "POST",
      body: JSON.stringify({ output_asset_id: createdAsset.id }),
    });
    ElMessage.success("成片已上传绑定并提交任务，并发锁已自动释放");
    submitDialog.value = false;
    await loadTasks();
  } catch (err: any) {
    ElMessage.error(err?.detail || "提交失败");
  } finally {
    uploading.value = false;
  }
}

async function previewAsset(assetId: number) {
  const res = await apiRequest<{ preview_url: string }>(`/assets/${assetId}/preview-url`);
  previewUrl.value = res.preview_url;
  previewDialog.value = true;
}

onMounted(async () => {
  await onTabChange();
});
</script>

<style scoped>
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
</style>
