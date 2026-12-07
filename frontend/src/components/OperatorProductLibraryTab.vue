<template>
  <div>
    <el-alert
      type="info"
      show-icon
      :closable="false"
      title="运营独立产品库（各运营私有维护、互不共享）"
      description="在这里录入产品外观、用法用量（一天几次/干什么的）、底部固定产品广审 PNG 与顶部大字报预设；爆款反推后可一键按此处描述改词并锁定产品不走形。"
      style="margin-bottom: 14px"
    />

    <div class="toolbar">
      <div style="display: flex; align-items: center; gap: 10px">
        <el-input v-model="keyword" placeholder="搜索我的产品名 / 病症" style="width: 240px" clearable />
        <el-checkbox v-if="auth.role === 'admin'" v-model="includeAll" @change="loadProducts">
          主管视图：查看全部运营产品
        </el-checkbox>
      </div>
      <el-button type="primary" @click="openCreate">新建私有产品</el-button>
    </div>

    <el-table :data="filteredProducts" stripe>
      <el-table-column prop="name" label="产品名称" min-width="150" />
      <el-table-column prop="primary_symptom" label="主打病症" width="110">
        <template #default="{ row }">
          <el-tag v-if="row.primary_symptom" size="small" type="primary">{{ row.primary_symptom }}</el-tag>
          <span v-else>-</span>
        </template>
      </el-table-column>
      <el-table-column prop="usage_desc" label="用法用量（一天几次等）" min-width="170" show-overflow-tooltip />
      <el-table-column prop="efficacy_desc" label="产品作用说明" min-width="170" show-overflow-tooltip />
      <el-table-column label="保本 ROI" width="90">
        <template #default="{ row }">
          <el-tag size="small" type="warning">{{ row.break_even_roi }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column label="广审底图 / 顶部大字报" width="165">
        <template #default="{ row }">
          <el-tag size="small" :type="row.bottom_compliance_png_key ? 'success' : 'info'">
            {{ row.bottom_compliance_png_key ? "已配广审底图" : "未配底图" }}
          </el-tag>
          <el-tag size="small" type="warning" style="margin-left: 4px">
            大字报 {{ (row.top_banner_png_keys?.length || 0) + (row.top_banner_text_presets?.length || 0) }}
          </el-tag>
        </template>
      </el-table-column>
      <el-table-column label="参考图" width="80">
        <template #default="{ row }">{{ row.reference_image_keys?.length || 0 }} 张</template>
      </el-table-column>
      <el-table-column label="操作" width="140" fixed="right">
        <template #default="{ row }">
          <el-button link type="primary" @click="openEdit(row)">编辑</el-button>
          <el-button link type="danger" @click="handleDelete(row)">删除</el-button>
        </template>
      </el-table-column>
    </el-table>

    <el-dialog v-model="dialogOpen" :title="editingId ? '编辑私有产品档案' : '新建私有产品档案'" width="760px">
      <el-form :model="form" label-width="115px" size="small">
        <el-row :gutter="12">
          <el-col :span="12">
            <el-form-item label="产品名" required>
              <el-input v-model="form.name" placeholder="如：冰冰瘦医用穴位磁疗贴" />
            </el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="主打病症">
              <el-input v-model="form.primary_symptom" placeholder="如：肥胖 / 腰椎 / 胃部" />
            </el-form-item>
          </el-col>
        </el-row>

        <el-row :gutter="12">
          <el-col :span="8">
            <el-form-item label="品类">
              <el-input v-model="form.category" placeholder="大健康 / 器械 / OTC" />
            </el-form-item>
          </el-col>
          <el-col :span="8">
            <el-form-item label="反推包装称呼">
              <el-input v-model="form.packaging_noun" placeholder="药盒 / 贴盒" />
            </el-form-item>
          </el-col>
          <el-col :span="8">
            <el-form-item label="反推单品称呼">
              <el-input v-model="form.unit_noun" placeholder="胶囊 / 磁疗贴" />
            </el-form-item>
          </el-col>
        </el-row>

        <el-row :gutter="12">
          <el-col :span="12">
            <el-form-item label="保本 ROI 红线">
              <el-input-number v-model="form.break_even_roi" :min="0.1" :max="20" :step="0.1" style="width: 100%" />
            </el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="用法用量">
              <el-input v-model="form.usage_desc" placeholder="如：每天1贴，睡前贴于神阙穴，持续6-8小时" />
            </el-form-item>
          </el-col>
        </el-row>

        <el-form-item label="外观描述（防走形）">
          <el-input
            v-model="form.appearance_desc"
            type="textarea"
            :rows="2"
            placeholder="精确描述包装盒配色、形状与正面版式，用于 AI 提示词强锁定，防止画面穿帮或变形"
          />
        </el-form-item>

        <el-form-item label="产品作用说明">
          <el-input
            v-model="form.efficacy_desc"
            type="textarea"
            :rows="2"
            placeholder="干什么的、合规卖点与适用人群（避免绝对化违禁词）"
          />
        </el-form-item>

        <!-- 底部固定产品广审 PNG -->
        <el-form-item label="底部广审 PNG">
          <div class="media-row">
            <input type="file" accept="image/png,image/webp,image/jpeg" @change="(e) => uploadSingle(e, 'bottom_compliance')" />
            <img v-if="previewUrls.bottom" :src="previewUrls.bottom" class="thumb-tall" alt="广审底图预览" />
            <span v-else class="hint-text">上传公司提供的 9:16 透明底产品广审图，出片自动叠加防漏审</span>
          </div>
        </el-form-item>

        <!-- 顶部大字报 PNG（模式1：现成图上传） -->
        <el-form-item label="顶部大字报图">
          <div class="media-col">
            <input type="file" accept="image/png,image/webp,image/jpeg" multiple @change="(e) => uploadMulti(e, 'top_banner')" />
            <div v-if="previewUrls.topBanners.length" class="thumb-strip">
              <div v-for="(u, idx) in previewUrls.topBanners" :key="idx" class="thumb-item">
                <img :src="u" class="thumb-banner" alt="顶部大字报" />
                <el-button link type="danger" size="small" @click="removeTopBanner(idx)">移除</el-button>
              </div>
            </div>
          </div>
        </el-form-item>

        <!-- 顶部大字报文字模板（模式2：两行文字自动渲染） -->
        <el-form-item label="大字报文字预设">
          <div class="media-col" style="width: 100%">
            <div v-for="(tp, idx) in form.top_banner_text_presets" :key="idx" class="preset-row">
              <el-input v-model="tp.badge" placeholder="左侧红标(如:正品保障)" style="width: 130px" />
              <el-input v-model="tp.line1" placeholder="第一行大字(如:冰冰瘦福利活动大促)" style="flex: 1" />
              <el-input v-model="tp.line2" placeholder="第二行副标(如:拍一发三)" style="flex: 1" />
              <el-button link type="danger" @click="form.top_banner_text_presets.splice(idx, 1)">删</el-button>
            </div>
            <el-button size="small" plain @click="addTextPreset">+ 添加文字版大字报预设</el-button>
          </div>
        </el-form-item>

        <!-- 产品参考图（可多张） -->
        <el-form-item label="产品参考图(多张)">
          <div class="media-col">
            <input type="file" accept="image/*" multiple @change="(e) => uploadMulti(e, 'reference_image')" />
            <div v-if="previewUrls.refs.length" class="thumb-strip">
              <div v-for="(u, idx) in previewUrls.refs" :key="idx" class="thumb-item">
                <img :src="u" class="thumb-sq" alt="产品参考图" />
                <el-button link type="danger" size="small" @click="removeRef(idx)">移除</el-button>
              </div>
            </div>
          </div>
        </el-form-item>
      </el-form>

      <template #footer>
        <el-button @click="dialogOpen = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="saveProduct">保存产品档案</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { apiRequest } from "../api/client";
import { useAuthStore } from "../stores/auth";

const auth = useAuthStore();
const products = ref<any[]>([]);
const keyword = ref("");
const includeAll = ref(false);
const dialogOpen = ref(false);
const editingId = ref<number | null>(null);
const saving = ref(false);

const form = reactive({
  name: "",
  primary_symptom: "",
  category: "大健康",
  appearance_desc: "",
  usage_desc: "",
  efficacy_desc: "",
  packaging_noun: "药盒",
  unit_noun: "胶囊",
  break_even_roi: 1.5,
  bottom_compliance_png_key: "" as string | null,
  top_banner_png_keys: [] as string[],
  top_banner_text_presets: [] as { badge: string; line1: string; line2: string }[],
  reference_image_keys: [] as string[],
});

const previewUrls = reactive({
  bottom: "",
  topBanners: [] as string[],
  refs: [] as string[],
});

const filteredProducts = computed(() => {
  const kw = keyword.value.trim().toLowerCase();
  if (!kw) return products.value;
  return products.value.filter(
    (p) =>
      (p.name || "").toLowerCase().includes(kw) ||
      (p.primary_symptom || "").toLowerCase().includes(kw)
  );
});

async function loadProducts() {
  const q = auth.role === "admin" && includeAll.value ? "?include_all=true" : "";
  products.value = await apiRequest<any[]>(`/products${q}`);
}

function resetForm() {
  editingId.value = null;
  form.name = "";
  form.primary_symptom = "";
  form.category = "大健康";
  form.appearance_desc = "";
  form.usage_desc = "";
  form.efficacy_desc = "";
  form.packaging_noun = "药盒";
  form.unit_noun = "胶囊";
  form.break_even_roi = 1.5;
  form.bottom_compliance_png_key = null;
  form.top_banner_png_keys = [];
  form.top_banner_text_presets = [];
  form.reference_image_keys = [];
  previewUrls.bottom = "";
  previewUrls.topBanners = [];
  previewUrls.refs = [];
}

function openCreate() {
  resetForm();
  dialogOpen.value = true;
}

function openEdit(row: any) {
  resetForm();
  editingId.value = row.id;
  form.name = row.name || "";
  form.primary_symptom = row.primary_symptom || "";
  form.category = row.category || "大健康";
  form.appearance_desc = row.appearance_desc || "";
  form.usage_desc = row.usage_desc || "";
  form.efficacy_desc = row.efficacy_desc || "";
  form.packaging_noun = row.packaging_noun || "药盒";
  form.unit_noun = row.unit_noun || "胶囊";
  form.break_even_roi = Number(row.break_even_roi || 1.5);
  form.bottom_compliance_png_key = row.bottom_compliance_png_key || null;
  form.top_banner_png_keys = [...(row.top_banner_png_keys || [])];
  form.top_banner_text_presets = (row.top_banner_text_presets || []).map((x: any) => ({ ...x }));
  form.reference_image_keys = [...(row.reference_image_keys || [])];
  previewUrls.bottom = row.bottom_compliance_png_url || "";
  previewUrls.topBanners = [...(row.top_banner_png_urls || [])];
  previewUrls.refs = [...(row.reference_image_urls || [])];
  dialogOpen.value = true;
}

function addTextPreset() {
  form.top_banner_text_presets.push({
    badge: "正品保障",
    line1: `${form.name || "本品"}福利活动大促`,
    line2: "拍一发三 厂家直发",
  });
}

async function uploadToMinio(file: File, kind: "bottom_compliance" | "top_banner" | "reference_image") {
  const res = await apiRequest<any>("/products/upload-media-url", {
    method: "POST",
    body: JSON.stringify({
      kind,
      filename: file.name,
      content_type: file.type || "image/png",
    }),
  });
  const put = await fetch(res.upload_url, {
    method: "PUT",
    headers: { "Content-Type": file.type || "image/png" },
    body: file,
  });
  if (!put.ok) throw new Error("直传图片失败");
  return res;
}

async function uploadSingle(e: Event, kind: "bottom_compliance") {
  const f = (e.target as HTMLInputElement).files?.[0];
  if (!f) return;
  try {
    const res = await uploadToMinio(f, kind);
    form.bottom_compliance_png_key = res.object_key;
    previewUrls.bottom = res.preview_url;
    ElMessage.success("底部固定产品广审 PNG 已上传");
  } catch (err: any) {
    ElMessage.error(err?.message || "上传失败");
  }
}

async function uploadMulti(e: Event, kind: "top_banner" | "reference_image") {
  const files = Array.from((e.target as HTMLInputElement).files || []);
  if (!files.length) return;
  try {
    for (const f of files) {
      const res = await uploadToMinio(f, kind);
      if (kind === "top_banner") {
        form.top_banner_png_keys.push(res.object_key);
        previewUrls.topBanners.push(res.preview_url);
      } else {
        form.reference_image_keys.push(res.object_key);
        previewUrls.refs.push(res.preview_url);
      }
    }
    ElMessage.success(`已上传 ${files.length} 张图片`);
  } catch (err: any) {
    ElMessage.error(err?.message || "上传失败");
  }
}

function removeTopBanner(idx: number) {
  form.top_banner_png_keys.splice(idx, 1);
  previewUrls.topBanners.splice(idx, 1);
}

function removeRef(idx: number) {
  form.reference_image_keys.splice(idx, 1);
  previewUrls.refs.splice(idx, 1);
}

async function saveProduct() {
  if (!form.name.trim()) {
    ElMessage.warning("请填写产品名称");
    return;
  }
  saving.value = true;
  try {
    const payload = {
      ...form,
      bottom_compliance_png_key: form.bottom_compliance_png_key || null,
    };
    if (editingId.value) {
      await apiRequest(`/products/${editingId.value}`, {
        method: "PATCH",
        body: JSON.stringify(payload),
      });
      ElMessage.success("产品档案已更新");
    } else {
      await apiRequest("/products", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      ElMessage.success("已新建私有产品档案");
    }
    dialogOpen.value = false;
    await loadProducts();
  } catch (err: any) {
    ElMessage.error(err?.detail || "保存失败");
  } finally {
    saving.value = false;
  }
}

async function handleDelete(row: any) {
  try {
    await ElMessageBox.confirm(`确认删除产品档案「${row.name}」吗？`, "删除确认", { type: "warning" });
    await apiRequest(`/products/${row.id}`, { method: "DELETE" });
    ElMessage.success("已删除");
    await loadProducts();
  } catch {
    // cancelled
  }
}

onMounted(() => loadProducts());
defineExpose({ reload: loadProducts });
</script>

<style scoped>
.media-row {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}
.media-col {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.hint-text {
  font-size: 12px;
  color: #64748b;
}
.thumb-tall {
  height: 76px;
  border: 1px solid #e2e8f0;
  border-radius: 6px;
  background: #f8fafc;
}
.thumb-strip {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
}
.thumb-item {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 2px;
}
.thumb-banner {
  height: 44px;
  max-width: 180px;
  object-fit: contain;
  border: 1px solid #e2e8f0;
  border-radius: 6px;
}
.thumb-sq {
  width: 64px;
  height: 64px;
  object-fit: cover;
  border: 1px solid #e2e8f0;
  border-radius: 6px;
}
.preset-row {
  display: flex;
  gap: 6px;
  align-items: center;
}
</style>
