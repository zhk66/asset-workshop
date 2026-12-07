<template>
  <div>
    <div class="toolbar">
      <div style="display: flex; gap: 8px; flex-wrap: wrap; align-items: center">
        <el-input v-model="filterProject" placeholder="筛选项目(产品名)" style="width: 165px" clearable @change="loadOrders" />
        <el-select v-model="filterDemandType" placeholder="筛选需求描述" clearable style="width: 155px" @change="loadOrders">
          <el-option v-for="t in demandTypes" :key="t" :label="t" :value="t" />
        </el-select>
        <el-select
          v-if="mode === 'editor'"
          v-model="filterOperator"
          placeholder="按派单运营分组筛选"
          clearable
          style="width: 170px"
        >
          <el-option v-for="op in distinctOperators" :key="op" :label="`运营：${op}`" :value="op" />
        </el-select>
        <el-radio-group v-if="mode === 'operator' && auth.role === 'operator'" v-model="scope" size="small" @change="loadOrders">
          <el-radio-button value="mine">我的分单表</el-radio-button>
          <el-radio-button value="all">团队全部</el-radio-button>
        </el-radio-group>
        <el-button @click="loadOrders">刷新</el-button>
      </div>
      <div v-if="mode === 'operator'">
        <el-button type="primary" @click="openCreate">+ 新增运营分单</el-button>
      </div>
    </div>

    <el-table :data="visibleOrders" stripe size="small" border>
      <el-table-column prop="demand_date" label="需求日期" width="98" />
      <el-table-column prop="project_name" label="项目" width="110" show-overflow-tooltip>
        <template #default="{ row }">
          <el-tag size="small" effect="plain">{{ row.project_name }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column label="视频链接" width="135" show-overflow-tooltip>
        <template #default="{ row }">
          <a
            v-if="row.video_link?.startsWith('http')"
            :href="row.video_link"
            target="_blank"
            rel="noopener"
            class="link-text"
          >
            {{ row.video_link }}
          </a>
          <span v-else class="link-code" @click="copyText(row.video_link)">{{ row.video_link }}</span>
        </template>
      </el-table-column>
      <el-table-column label="附件 / 图片" width="105">
        <template #default="{ row }">
          <div style="display: flex; gap: 4px; align-items: center; flex-wrap: wrap">
            <el-button v-if="row.video_attachment_url" link type="primary" size="small" @click="previewVideo(row.video_attachment_url)">
              视频
            </el-button>
            <el-image
              v-for="(u, i) in (row.image_urls || []).slice(0, 2)"
              :key="i"
              :src="u"
              :preview-src-list="row.image_urls"
              preview-teleported
              style="width: 28px; height: 28px; border-radius: 4px; border: 1px solid #e2e8f0"
              fit="cover"
            />
            <span v-if="!row.video_attachment_url && !(row.image_urls?.length)" style="color: #94a3b8">-</span>
          </div>
        </template>
      </el-table-column>
      <el-table-column prop="operator_name" label="运营" width="82" />
      <el-table-column label="需求描述" width="130">
        <template #default="{ row }">
          <span class="demand-pill" :style="demandBadgeStyle(row.demand_type)">{{ row.demand_type }}</span>
        </template>
      </el-table-column>
      <el-table-column label="主打病症" width="88">
        <template #default="{ row }">
          <el-tag v-if="row.primary_symptom" size="small" type="primary" effect="dark">{{ row.primary_symptom }}</el-tag>
          <span v-else>-</span>
        </template>
      </el-table-column>
      <el-table-column label="脚本文案" min-width="210">
        <template #default="{ row }">
          <div class="script-preview" @click="openScriptModal(row)">
            {{ row.script_text || "（点击查看/编辑）" }}
          </div>
        </template>
      </el-table-column>
      <el-table-column prop="remark" label="需求备注" width="120" show-overflow-tooltip />
      <el-table-column label="优先级" width="96">
        <template #default="{ row }">
          <span style="color: #d97706; letter-spacing: -1px">{{ "★".repeat(row.priority_stars || 3) }}</span>
        </template>
      </el-table-column>

      <!-- 动态多剪辑进度 & 验收 / 过审回填列（指派几个剪辑就显示几个独立状态） -->
      <el-table-column label="指派剪辑进度 · 验收 & 过审情况" min-width="310">
        <template #default="{ row }">
          <div class="assign-stack">
            <div
              v-for="a in displayAssignments(row)"
              :key="a.id"
              class="assign-row"
              :class="{ 'is-done': a.progress_status === 'completed' }"
            >
              <div class="assign-left">
                <strong class="ed-name">{{ a.editor_name }}</strong>
                <el-tag
                  size="small"
                  :type="a.progress_status === 'completed' ? 'success' : a.review_status === 'rework' ? 'danger' : 'info'"
                >
                  {{ a.progress_status === "completed" ? "已完成" : a.review_status === "rework" ? "需返工" : "待制作" }}
                </el-tag>
                <el-tag v-if="a.review_status === 'approved'" size="small" type="success" effect="plain">验收通过</el-tag>
                <el-tag v-if="a.audit_status" size="small" :type="auditTagType(a.audit_status)" effect="dark">
                  {{ auditLabel(a.audit_status) }}
                </el-tag>
                <span v-if="a.audit_reject_reason" class="reject-hint" :title="a.audit_reject_reason">
                  {{ a.audit_reject_reason }}
                </span>
              </div>

              <div class="assign-actions">
                <el-button v-if="a.output_preview_url" link type="primary" size="small" @click="previewVideo(a.output_preview_url)">
                  看片
                </el-button>
                <a v-if="a.output_download_url" :href="a.output_download_url" download class="link-text">下载</a>
                <el-button
                  v-if="mode === 'editor' && (a.editor_id === auth.user?.id || auth.role === 'admin')"
                  size="small"
                  type="success"
                  @click="openEditorSubmit(row, a)"
                >
                  {{ a.progress_status === "completed" ? "重交成片" : "提交成片" }}
                </el-button>
                <el-button
                  v-if="mode === 'operator'"
                  size="small"
                  type="warning"
                  plain
                  @click="openReviewModal(row, a)"
                >
                  验收/回填过审
                </el-button>
              </div>
            </div>
          </div>
        </template>
      </el-table-column>

      <el-table-column v-if="mode === 'operator'" label="管理" width="96" fixed="right">
        <template #default="{ row }">
          <el-button link type="primary" size="small" @click="openEdit(row)">改</el-button>
          <el-button link type="danger" size="small" @click="handleDelete(row)">删</el-button>
        </template>
      </el-table-column>
    </el-table>

    <!-- 新建 / 编辑运营分单弹窗 -->
    <el-dialog v-model="editDialog" :title="editingOrderId ? '修改运营分单' : '新增运营分单'" width="720px">
      <el-form :model="form" label-width="95px" size="small">
        <el-row :gutter="12">
          <el-col :span="12">
            <el-form-item label="我的产品(快填)">
              <el-select v-model="form.product_id" clearable filterable placeholder="选产品自动带出项目/病症/图" style="width: 100%" @change="onPickProduct">
                <el-option v-for="p in myProducts" :key="p.id" :label="p.name" :value="p.id" />
              </el-select>
            </el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="项目(产品名)" required>
              <el-input v-model="form.project_name" placeholder="如：冰冰瘦" />
            </el-form-item>
          </el-col>
        </el-row>

        <el-row :gutter="12">
          <el-col :span="12">
            <el-form-item label="视频链接(必填)" required>
              <el-input v-model="form.video_link" placeholder="如：12-6 (1) 或 参考视频链接" />
            </el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="需求日期">
              <el-date-picker v-model="form.demand_date" type="date" value-format="YYYY-MM-DD" style="width: 100%" />
            </el-form-item>
          </el-col>
        </el-row>

        <el-row :gutter="12">
          <el-col :span="12">
            <el-form-item label="需求描述" required>
              <el-select v-model="form.demand_type" filterable allow-create default-first-option style="width: 100%">
                <el-option v-for="t in demandTypes" :key="t" :label="t" :value="t" />
              </el-select>
            </el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="主打病症">
              <el-select v-model="form.primary_symptom" filterable allow-create clearable default-first-option style="width: 100%">
                <el-option v-for="s in symptomPresets" :key="s" :label="s" :value="s" />
              </el-select>
            </el-form-item>
          </el-col>
        </el-row>

        <el-row :gutter="12">
          <el-col :span="16">
            <el-form-item label="指派给剪辑" required>
              <el-select v-model="form.editor_ids" multiple filterable placeholder="选 1–3 名剪辑（表后自动生成对应进度列）" style="width: 100%">
                <el-option v-for="e in editors" :key="e.id" :label="`${e.display_name} (${e.username})`" :value="e.id" />
              </el-select>
            </el-form-item>
          </el-col>
          <el-col :span="8">
            <el-form-item label="优先级">
              <el-rate v-model="form.priority_stars" />
            </el-form-item>
          </el-col>
        </el-row>

        <el-form-item label="脚本文案">
          <el-input v-model="form.script_text" type="textarea" :rows="5" placeholder="粘贴口播文案或 AI 反推提示词" />
        </el-form-item>

        <el-form-item label="需求备注">
          <el-input v-model="form.remark" placeholder="选填，如：注意括号备注、开头用附件素材" />
        </el-form-item>

        <el-row :gutter="12">
          <el-col :span="12">
            <el-form-item label="图片(可多张)">
              <input type="file" accept="image/*" multiple @change="uploadOrderImages" />
              <div style="font-size: 12px; color: #64748b">已挂 {{ form.image_keys.length }} 张图片</div>
            </el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="视频附件(可选)">
              <input type="file" accept="video/*" @change="uploadOrderVideo" />
              <div style="font-size: 12px; color: #64748b">{{ form.video_attachment_key ? "已上传视频附件" : "未上传" }}</div>
            </el-form-item>
          </el-col>
        </el-row>
      </el-form>
      <template #footer>
        <el-button @click="editDialog = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="saveOrder">保存分单</el-button>
      </template>
    </el-dialog>

    <!-- 运营验收 & 回填过审情况弹窗 -->
    <el-dialog v-model="reviewDialog" title="运营验收 & 投流过审情况回填（拒审原因自动沉淀至公用禁忌库）" width="520px">
      <el-form :model="reviewForm" label-width="95px" size="small">
        <el-form-item label="成片验收">
          <el-radio-group v-model="reviewForm.review_status">
            <el-radio-button value="pending">待验收</el-radio-button>
            <el-radio-button value="approved">验收通过</el-radio-button>
            <el-radio-button value="rework">打回返工</el-radio-button>
          </el-radio-group>
        </el-form-item>
        <el-form-item label="验收/返工意见">
          <el-input v-model="reviewForm.review_note" placeholder="如：广审无误 / 开头节奏偏慢需改" />
        </el-form-item>
        <el-form-item label="投流过审情况">
          <el-select v-model="reviewForm.audit_status" clearable placeholder="投流后回填" style="width: 100%">
            <el-option label="全过 / 抽帧全过" value="all_passed" />
            <el-option label="撞过 50% 及以上" value="half_passed" />
            <el-option label="拒审未过" value="rejected" />
          </el-select>
        </el-form-item>
        <el-form-item label="拒审原因">
          <el-input
            v-model="reviewForm.audit_reject_reason"
            type="textarea"
            :rows="3"
            placeholder="多条用分号或换行分隔，如：绝对用语不能提；年份不能提；代谢不能提（提交后自动去重入公用禁忌库）"
          />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="reviewDialog = false">取消</el-button>
        <el-button type="primary" :loading="reviewing" @click="submitReview">保存验收与过审回填</el-button>
      </template>
    </el-dialog>

    <!-- 剪辑提交成片弹窗 -->
    <el-dialog v-model="submitDialog" title="提交成片给运营（自动规范命名并标为「已完成」）" width="480px">
      <el-form label-width="90px" size="small">
        <el-form-item label="选择已有成片">
          <el-select v-model="submitOutputAssetId" clearable filterable placeholder="选刚生成的成片或下方直接上传" style="width: 100%">
            <el-option v-for="a in myFinishedAssets" :key="a.id" :label="`#${a.id} ${a.title} (${a.duration_sec ?? '?'}s)`" :value="a.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="或直传 MP4">
          <input type="file" accept="video/*" @change="onSelectSubmitFile" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="submitDialog = false">取消</el-button>
        <el-button type="success" :loading="submittingOut" @click="confirmEditorSubmit">确认提交成片</el-button>
      </template>
    </el-dialog>

    <!-- 脚本文案全文查看弹窗 -->
    <el-dialog v-model="scriptDialog" title="完整脚本文案 / AI 提示词" width="640px">
      <pre class="script-full">{{ activeScriptText }}</pre>
      <template #footer>
        <el-button type="primary" @click="copyText(activeScriptText)">一键复制</el-button>
      </template>
    </el-dialog>

    <!-- 视频在线预览弹窗 -->
    <el-dialog v-model="videoDialog" title="视频在线预览" width="620px" @closed="videoUrl = ''">
      <video v-if="videoUrl" :src="videoUrl" controls style="width: 100%; max-height: 460px; background: #000" />
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { apiRequest } from "../api/client";
import { useAuthStore } from "../stores/auth";

const props = defineProps<{ mode: "operator" | "editor" }>();
const auth = useAuthStore();

const orders = ref<any[]>([]);
const myProducts = ref<any[]>([]);
const editors = ref<any[]>([]);
const myFinishedAssets = ref<any[]>([]);
const demandTypes = ref<string[]>([]);
const symptomPresets = ref<string[]>([]);

const scope = ref<"mine" | "all">("mine");
const filterProject = ref("");
const filterDemandType = ref("");
const filterOperator = ref("");

const editDialog = ref(false);
const editingOrderId = ref<number | null>(null);
const saving = ref(false);

const form = reactive({
  demand_date: new Date().toISOString().slice(0, 10),
  product_id: null as number | null,
  project_name: "",
  video_link: "",
  video_attachment_key: null as string | null,
  image_keys: [] as string[],
  demand_type: "按文案框架剪",
  primary_symptom: "",
  script_text: "",
  remark: "",
  priority_stars: 3,
  editor_ids: [] as number[],
});

const reviewDialog = ref(false);
const reviewing = ref(false);
const reviewTarget = reactive({ orderId: 0, assignmentId: 0 });
const reviewForm = reactive({
  review_status: "pending",
  review_note: "",
  audit_status: "",
  audit_reject_reason: "",
});

const submitDialog = ref(false);
const submittingOut = ref(false);
const submitTarget = reactive({ orderId: 0, assignmentId: 0, projectName: "" });
const submitOutputAssetId = ref<number | null>(null);
const submitFile = ref<File | null>(null);

const scriptDialog = ref(false);
const activeScriptText = ref("");
const videoDialog = ref(false);
const videoUrl = ref("");

const distinctOperators = computed(() => {
  return Array.from(new Set(orders.value.map((o) => o.operator_name).filter(Boolean)));
});

const visibleOrders = computed(() => {
  if (props.mode === "editor" && filterOperator.value) {
    return orders.value.filter((o) => o.operator_name === filterOperator.value);
  }
  return orders.value;
});

function displayAssignments(order: any): any[] {
  const list = order.assignments || [];
  if (props.mode === "editor" && auth.role === "editor") {
    return list.filter((a: any) => a.editor_id === auth.user?.id);
  }
  return list;
}

function demandBadgeStyle(t: string): Record<string, string> {
  const map: Record<string, [string, string]> = {
    模仿不复刻: ["#e0e7ff", "#3730a3"],
    创意开头: ["#ffedd5", "#9a3412"],
    "1:1复刻": ["#e0f2fe", "#075985"],
    纯文案开头: ["#fef9c3", "#854d0e"],
    按文案框架剪: ["#ccfbf1", "#115e59"],
    视频落地页: ["#2563eb", "#ffffff"],
    高风险: ["#854d0e", "#ffffff"],
    爆款裂变: ["#ef4444", "#ffffff"],
    参考形象克隆: ["#f3e8ff", "#6b21a8"],
    超级无敌高风险: ["#1f2937", "#ffffff"],
    震撼首发: ["#db2777", "#ffffff"],
    AI待爆开头: ["#65a30d", "#ffffff"],
    片段: ["#ffedd5", "#9a3412"],
  };
  const [bg, fg] = map[t] || ["#f1f5f9", "#334155"];
  return { backgroundColor: bg, color: fg };
}

function auditLabel(st: string): string {
  if (st === "all_passed") return "抽帧全过";
  if (st === "half_passed") return "撞过50%+";
  if (st === "rejected") return "拒审未过";
  return st;
}

function auditTagType(st: string): "success" | "warning" | "danger" | "info" {
  if (st === "all_passed") return "success";
  if (st === "half_passed") return "warning";
  if (st === "rejected") return "danger";
  return "info";
}

async function loadOrders() {
  const q = new URLSearchParams();
  if (props.mode === "operator") {
    q.set("scope", auth.role === "admin" ? "all" : scope.value);
  }
  if (filterProject.value.trim()) q.set("project_name", filterProject.value.trim());
  if (filterDemandType.value) q.set("demand_type", filterDemandType.value);
  orders.value = await apiRequest<any[]>(`/dispatches?${q.toString()}`);
}

async function loadMeta() {
  const presets = await apiRequest<{ demand_types: string[]; symptoms: string[] }>("/dispatches/presets");
  demandTypes.value = presets.demand_types || [];
  symptomPresets.value = presets.symptoms || [];
  if (props.mode === "operator") {
    const [pList, uList] = await Promise.all([
      apiRequest<any[]>("/products"),
      apiRequest<any[]>("/users"),
    ]);
    myProducts.value = pList || [];
    editors.value = (uList || []).filter((u) => u.role === "editor" && u.is_active);
  }
}

function onPickProduct(pid: number | null) {
  const p = myProducts.value.find((x) => x.id === pid);
  if (!p) return;
  form.project_name = p.name;
  form.primary_symptom = p.primary_symptom || "";
  if (!form.image_keys.length && p.reference_image_keys?.length) {
    form.image_keys = [...p.reference_image_keys];
  }
}

function openCreate(prefill?: { project_name?: string; video_link?: string; demand_type?: string; remark?: string }) {
  editingOrderId.value = null;
  form.demand_date = new Date().toISOString().slice(0, 10);
  form.product_id = null;
  form.project_name = prefill?.project_name || "";
  form.video_link = prefill?.video_link || "";
  form.video_attachment_key = null;
  form.image_keys = [];
  form.demand_type = prefill?.demand_type || "按文案框架剪";
  form.primary_symptom = "";
  form.script_text = "";
  form.remark = prefill?.remark || "";
  form.priority_stars = 3;
  form.editor_ids = [];
  editDialog.value = true;
}

function openEdit(row: any) {
  editingOrderId.value = row.id;
  form.demand_date = row.demand_date;
  form.product_id = row.product_id || null;
  form.project_name = row.project_name || "";
  form.video_link = row.video_link || "";
  form.video_attachment_key = row.video_attachment_key || null;
  form.image_keys = [...(row.image_keys || [])];
  form.demand_type = row.demand_type || "按文案框架剪";
  form.primary_symptom = row.primary_symptom || "";
  form.script_text = row.script_text || "";
  form.remark = row.remark || "";
  form.priority_stars = row.priority_stars || 3;
  form.editor_ids = (row.assignments || []).map((a: any) => a.editor_id);
  editDialog.value = true;
}

async function uploadOrderImages(e: Event) {
  const files = Array.from((e.target as HTMLInputElement).files || []);
  for (const f of files) {
    const up = await apiRequest<any>("/dispatches/upload-url", {
      method: "POST",
      body: JSON.stringify({ kind: "image", filename: f.name, content_type: f.type || "image/png" }),
    });
    await fetch(up.upload_url, { method: "PUT", headers: { "Content-Type": f.type || "image/png" }, body: f });
    form.image_keys.push(up.object_key);
  }
  if (files.length) ElMessage.success(`已上传 ${files.length} 张参考图`);
}

async function uploadOrderVideo(e: Event) {
  const f = (e.target as HTMLInputElement).files?.[0];
  if (!f) return;
  const up = await apiRequest<any>("/dispatches/upload-url", {
    method: "POST",
    body: JSON.stringify({ kind: "video_attachment", filename: f.name, content_type: f.type || "video/mp4" }),
  });
  await fetch(up.upload_url, { method: "PUT", headers: { "Content-Type": f.type || "video/mp4" }, body: f });
  form.video_attachment_key = up.object_key;
  ElMessage.success("已上传视频附件");
}

async function saveOrder() {
  if (!form.project_name.trim() || !form.video_link.trim() || !form.editor_ids.length) {
    ElMessage.warning("项目名、视频链接（必填）与至少 1 名指派剪辑不能为空");
    return;
  }
  saving.value = true;
  try {
    if (editingOrderId.value) {
      await apiRequest(`/dispatches/${editingOrderId.value}`, {
        method: "PATCH",
        body: JSON.stringify(form),
      });
      ElMessage.success("分单已更新");
    } else {
      await apiRequest("/dispatches", {
        method: "POST",
        body: JSON.stringify(form),
      });
      ElMessage.success("已发布至运营分单表");
    }
    editDialog.value = false;
    await loadOrders();
  } catch (err: any) {
    ElMessage.error(err?.detail || "保存失败");
  } finally {
    saving.value = false;
  }
}

async function handleDelete(row: any) {
  try {
    await ElMessageBox.confirm(`确认删除分单 #${row.id}（${row.project_name} · ${row.video_link}）？`, "删除确认", { type: "warning" });
    await apiRequest(`/dispatches/${row.id}`, { method: "DELETE" });
    ElMessage.success("分单已删除");
    await loadOrders();
  } catch {
    // cancelled
  }
}

function openReviewModal(order: any, assign: any) {
  reviewTarget.orderId = order.id;
  reviewTarget.assignmentId = assign.id;
  reviewForm.review_status = assign.review_status || "pending";
  reviewForm.review_note = assign.review_note || "";
  reviewForm.audit_status = assign.audit_status || "";
  reviewForm.audit_reject_reason = assign.audit_reject_reason || "";
  reviewDialog.value = true;
}

async function submitReview() {
  reviewing.value = true;
  try {
    const res = await apiRequest<any>(
      `/dispatches/${reviewTarget.orderId}/assignments/${reviewTarget.assignmentId}/review`,
      { method: "POST", body: JSON.stringify(reviewForm) }
    );
    const harvested = res.harvested_taboos?.length
      ? `，已自动去重沉淀 ${res.harvested_taboos.length} 条至公用禁忌库`
      : "";
    ElMessage.success(`验收与过审回填已保存${harvested}`);
    reviewDialog.value = false;
    await loadOrders();
  } catch (err: any) {
    ElMessage.error(err?.detail || "提交失败");
  } finally {
    reviewing.value = false;
  }
}

async function openEditorSubmit(order: any, assign: any) {
  submitTarget.orderId = order.id;
  submitTarget.assignmentId = assign.id;
  submitTarget.projectName = order.project_name;
  submitOutputAssetId.value = assign.output_asset_id || null;
  submitFile.value = null;
  const aRes = await apiRequest<{ items: any[] }>("/assets?page_size=60");
  myFinishedAssets.value = aRes.items || [];
  submitDialog.value = true;
}

function onSelectSubmitFile(e: Event) {
  submitFile.value = (e.target as HTMLInputElement).files?.[0] || null;
}

async function confirmEditorSubmit() {
  submittingOut.value = true;
  try {
    let assetId = submitOutputAssetId.value;
    if (submitFile.value) {
      const f = submitFile.value;
      const up = await apiRequest<any>("/assets/upload-url", {
        method: "POST",
        body: JSON.stringify({ filename: f.name, asset_type: "finished", content_type: f.type || "video/mp4" }),
      });
      await fetch(up.upload_url, { method: "PUT", headers: { "Content-Type": f.type || "video/mp4" }, body: f });
      const created = await apiRequest<any>("/assets", {
        method: "POST",
        body: JSON.stringify({
          title: f.name.replace(/\.[^/.]+$/, ""),
          asset_type: "finished",
          product_name: submitTarget.projectName,
          object_key: up.object_key,
          file_size_bytes: f.size,
        }),
      });
      assetId = created.id;
    }
    const res = await apiRequest<any>(
      `/dispatches/${submitTarget.orderId}/assignments/${submitTarget.assignmentId}/submit`,
      { method: "POST", body: JSON.stringify({ output_asset_id: assetId }) }
    );
    ElMessage.success(`已提交成片（自动命名：${res.output_filename}），进度已更新为「已完成」`);
    submitDialog.value = false;
    await loadOrders();
  } catch (err: any) {
    ElMessage.error(err?.detail || "提交失败");
  } finally {
    submittingOut.value = false;
  }
}

function openScriptModal(row: any) {
  activeScriptText.value = row.script_text || "";
  scriptDialog.value = true;
}

function previewVideo(url: string) {
  videoUrl.value = url;
  videoDialog.value = true;
}

function copyText(txt: string) {
  navigator.clipboard?.writeText(txt || "");
  ElMessage.success("已复制");
}

onMounted(async () => {
  await Promise.all([loadMeta(), loadOrders()]);
});

defineExpose({ reload: loadOrders, openCreate });
</script>

<style scoped>
.demand-pill {
  display: inline-block;
  padding: 2px 9px;
  border-radius: 999px;
  font-size: 11.5px;
  font-weight: 600;
  white-space: nowrap;
}
.script-preview {
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  cursor: pointer;
  color: #334155;
  line-height: 1.45;
}
.script-preview:hover {
  color: #2563eb;
}
.script-full {
  white-space: pre-wrap;
  background: #f8fafc;
  padding: 14px;
  border-radius: 8px;
  border: 1px solid #e2e8f0;
  max-height: 440px;
  overflow-y: auto;
  font-size: 13px;
  line-height: 1.65;
  margin: 0;
}
.link-text {
  color: #2563eb;
  font-size: 12px;
  text-decoration: none;
}
.link-text:hover {
  text-decoration: underline;
}
.link-code {
  color: #1d4ed8;
  cursor: pointer;
  font-weight: 500;
}
.assign-stack {
  display: flex;
  flex-direction: column;
  gap: 5px;
}
.assign-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  padding: 5px 8px;
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  border-radius: 6px;
}
.assign-row.is-done {
  background: #f0fdf4;
  border-color: #bbf7d0;
}
.assign-left {
  display: flex;
  align-items: center;
  gap: 5px;
  flex-wrap: wrap;
}
.ed-name {
  font-size: 12px;
  color: #0f172a;
}
.reject-hint {
  font-size: 11px;
  color: #dc2626;
  max-width: 120px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.assign-actions {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-shrink: 0;
}
</style>
