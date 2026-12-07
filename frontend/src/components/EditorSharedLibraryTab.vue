<template>
  <div>
    <el-tabs v-model="subTab" type="card" @tab-change="onSubTabChange">
      <!-- 1. 公共产品空镜库（全组共用 · 仅主管可删） -->
      <el-tab-pane label="公共产品空镜库（全组共用 · 仅主管可删）" name="public_broll">
        <div class="toolbar">
          <div style="display: flex; gap: 8px; align-items: center; flex-wrap: wrap">
            <el-select v-model="filterBrollProd" clearable placeholder="按产品独立查看空镜" style="width: 190px" @change="loadBroll">
              <el-option v-for="p in brollProducts" :key="p" :label="`产品目录：${p}`" :value="p" />
            </el-select>
            <el-button @click="loadBroll">刷新</el-button>
          </div>
          <el-button type="primary" @click="openBrollUpload('product_public')">+ 上传公共产品空镜（支持单传/整文件夹导入）</el-button>
        </div>

        <el-table :data="brollItems" stripe size="small">
          <el-table-column prop="product_name" label="产品目录" width="125">
            <template #default="{ row }"><el-tag size="small" type="primary">{{ row.product_name }}</el-tag></template>
          </el-table-column>
          <el-table-column prop="title" label="空镜名称（产品名+产品空镜）" min-width="230" show-overflow-tooltip />
          <el-table-column prop="uploader_name" label="上传剪辑" width="95" />
          <el-table-column label="时长" width="70">
            <template #default="{ row }">{{ row.duration_sec ? `${row.duration_sec}s` : "-" }}</template>
          </el-table-column>
          <el-table-column label="倒放(可选) / 防反字" width="160">
            <template #default="{ row }">
              <el-tag size="small" :type="row.default_reverse ? 'success' : 'info'">
                {{ row.default_reverse ? "开启倒放" : "正放" }}
              </el-tag>
              <el-tag size="small" :type="row.has_packaging_text ? 'warning' : 'info'" style="margin-left: 4px">
                {{ row.has_packaging_text ? "禁镜像防反字" : "可镜像" }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column prop="usage_count" label="已用次数" width="80" />
          <el-table-column label="操作" width="230">
            <template #default="{ row }">
              <el-button link type="primary" size="small" @click="openPreview(row.preview_url, `${row.title}（原片）`)">原片</el-button>
              <el-button link type="success" size="small" :loading="dedupLoadingId === row.id" @click="previewDedupReversed(row)">
                试看去重版
              </el-button>
              <el-button v-if="auth.role === 'admin'" link type="danger" size="small" @click="removeBroll(row)">删</el-button>
            </template>
          </el-table-column>
        </el-table>
      </el-tab-pane>

      <!-- 2. 剪辑个人私有空镜库（严格按剪辑账号独立隔离 · 痛点/自备空镜保原创） -->
      <el-tab-pane label="我的私有空镜库（个人独立隔离 · 痛点/原创空镜）" name="private_broll">
        <el-alert
          type="success"
          show-icon
          :closable="false"
          title="个人私有空镜库（严格按剪辑账号相互隔离，其他剪辑完全不可见、不可混用，充分保证原创性）"
          style="margin-bottom: 12px"
        />
        <div class="toolbar">
          <div style="display: flex; gap: 8px; align-items: center; flex-wrap: wrap">
            <el-select v-model="filterBrollProd" clearable placeholder="按产品筛选私有空镜" style="width: 190px" @change="loadBroll">
              <el-option v-for="p in brollProducts" :key="p" :label="`产品：${p}`" :value="p" />
            </el-select>
            <el-button @click="loadBroll">刷新</el-button>
          </div>
          <el-button type="success" @click="openBrollUpload('pain_private')">+ 上传我的私有痛点/自备空镜（支持文件夹批量）</el-button>
        </div>

        <el-table :data="brollItems" stripe size="small">
          <el-table-column label="私有分类" width="110">
            <template #default="{ row }">
              <el-tag size="small" type="warning">{{ row.library_type === "pain_private" ? "痛点空镜" : "私有空镜" }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column prop="product_name" label="产品" width="120" />
          <el-table-column prop="title" label="名称（产品名+痛点空镜）" min-width="230" show-overflow-tooltip />
          <el-table-column label="时长" width="70">
            <template #default="{ row }">{{ row.duration_sec ? `${row.duration_sec}s` : "-" }}</template>
          </el-table-column>
          <el-table-column label="倒放" width="80">
            <template #default="{ row }">{{ row.default_reverse ? "倒放" : "正放" }}</template>
          </el-table-column>
          <el-table-column label="操作" width="220">
            <template #default="{ row }">
              <el-button link type="primary" size="small" @click="openPreview(row.preview_url, `${row.title}（原片）`)">原片</el-button>
              <el-button link type="success" size="small" :loading="dedupLoadingId === row.id" @click="previewDedupReversed(row)">
                试看去重版
              </el-button>
              <el-button link type="danger" size="small" @click="removeBroll(row)">删</el-button>
            </template>
          </el-table-column>
        </el-table>
      </el-tab-pane>

      <!-- 3. 分类爆款 BGM 库（支持前后分段混音） -->
      <el-tab-pane label="分类爆款 BGM 库（支持前后分段换 BGM）" name="bgm">
        <div class="toolbar">
          <div style="display: flex; gap: 8px; align-items: center; flex-wrap: wrap">
            <el-select v-model="filterBgmCat" clearable placeholder="按 BGM 类型筛选" style="width: 180px" @change="loadBgms">
              <el-option v-for="c in bgmCategories" :key="c" :label="c" :value="c" />
            </el-select>
            <el-button @click="loadBgms">刷新</el-button>
          </div>
          <el-button type="primary" @click="bgmDialog = true">+ 上传常用爆款 BGM（支持批量）</el-button>
        </div>

        <el-table :data="bgmItems" stripe size="small">
          <el-table-column prop="category" label="BGM 类型分类" width="120">
            <template #default="{ row }"><el-tag size="small" type="warning">{{ row.category }}</el-tag></template>
          </el-table-column>
          <el-table-column prop="title" label="BGM 名称" min-width="200" />
          <el-table-column label="时长" width="80">
            <template #default="{ row }">{{ row.duration_sec ? `${row.duration_sec}s` : "-" }}</template>
          </el-table-column>
          <el-table-column label="在线试听" width="280">
            <template #default="{ row }">
              <audio v-if="row.preview_url" :src="row.preview_url" controls style="height: 30px; width: 255px" />
            </template>
          </el-table-column>
          <el-table-column label="下载" width="90">
            <template #default="{ row }">
              <a v-if="row.download_url" :href="row.download_url" download class="dl-link">本地下载</a>
            </template>
          </el-table-column>
        </el-table>
      </el-tab-pane>
    </el-tabs>

    <!-- 上传空镜弹窗（支持单/多选文件 + 按文件夹一键批量导入） -->
    <el-dialog v-model="brollDialog" title="上传空镜素材（支持多选或按文件夹一键批量导入）" width="560px">
      <el-form :model="brollForm" label-width="115px" size="small">
        <el-form-item label="入库归属">
          <el-radio-group v-model="brollForm.library_type">
            <el-radio-button value="product_public">公共产品空镜库(共用)</el-radio-button>
            <el-radio-button value="pain_private">个人痛点空镜(私有)</el-radio-button>
            <el-radio-button value="editor_private">个人自备空镜(私有)</el-radio-button>
          </el-radio-group>
        </el-form-item>
        <el-form-item label="产品名(必填)" required>
          <el-input v-model="brollForm.product_name" placeholder="按产品名归档，如：冰冰瘦" />
        </el-form-item>
        <el-form-item label="是否开启倒放">
          <el-switch v-model="brollForm.default_reverse" active-text="开启倒放（可选）" inactive-text="保持正放" />
        </el-form-item>
        <el-form-item label="含包装文字">
          <el-switch v-model="brollForm.has_packaging_text" active-text="含包装字（严禁水平镜像防反字）" />
        </el-form-item>
        <el-form-item label="单/多选视频">
          <input type="file" accept="video/*" multiple @change="onSelectBrollFiles" />
        </el-form-item>
        <el-form-item label="或按文件夹导入">
          <input type="file" accept="video/*" webkitdirectory directory multiple @change="onSelectBrollFiles" />
          <div style="font-size: 12px; color: #64748b">
            已选中 {{ brollFiles.length }} 个视频文件（冷启动 NAS 现成素材可直接选文件夹一键批量导入）
          </div>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="brollDialog = false">取消</el-button>
        <el-button type="primary" :loading="uploadingBroll" @click="submitBroll">开始批量上传入库</el-button>
      </template>
    </el-dialog>

    <!-- 上传分类爆款 BGM 弹窗 -->
    <el-dialog v-model="bgmDialog" title="上传常用爆款 BGM 并归类（支持多选批量）" width="500px">
      <el-form :model="bgmForm" label-width="95px" size="small">
        <el-form-item label="BGM 名称">
          <el-input v-model="bgmForm.title" placeholder="单传可填名称，多选自动用文件名" />
        </el-form-item>
        <el-form-item label="BGM 类型分类" required>
          <el-select v-model="bgmForm.category" filterable allow-create default-first-option style="width: 100%">
            <el-option v-for="c in bgmCategories" :key="c" :label="c" :value="c" />
          </el-select>
        </el-form-item>
        <el-form-item label="选择音频" required>
          <input type="file" accept="audio/*" multiple @change="onSelectBgmFiles" />
          <div style="font-size: 12px; color: #64748b">已选 {{ bgmFiles.length }} 个音频</div>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="bgmDialog = false">取消</el-button>
        <el-button type="primary" :loading="uploadingBgm" @click="submitBgm">上传并入分类库</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="previewDialog" :title="previewTitle" width="560px" @closed="previewUrl = ''">
      <video v-if="previewUrl" :src="previewUrl" controls style="width: 100%; max-height: 440px; background: #000" />
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { onMounted, reactive, ref } from "vue";
import { ElMessage } from "element-plus";
import { apiRequest } from "../api/client";
import { useAuthStore } from "../stores/auth";

const auth = useAuthStore();
const subTab = ref("public_broll");

const brollProducts = ref<string[]>([]);
const brollItems = ref<any[]>([]);
const filterBrollProd = ref("");
const brollDialog = ref(false);
const uploadingBroll = ref(false);
const brollFiles = ref<File[]>([]);
const dedupLoadingId = ref<number | null>(null);
const brollForm = reactive({
  library_type: "product_public" as "product_public" | "pain_private" | "editor_private",
  product_name: "",
  default_reverse: false,
  has_packaging_text: true,
});

const bgmCategories = ref<string[]>([]);
const bgmItems = ref<any[]>([]);
const filterBgmCat = ref("");
const bgmDialog = ref(false);
const uploadingBgm = ref(false);
const bgmFiles = ref<File[]>([]);
const bgmForm = reactive({
  title: "",
  category: "节奏促销",
});

const previewDialog = ref(false);
const previewTitle = ref("预览");
const previewUrl = ref("");

async function onSubTabChange() {
  filterBrollProd.value = "";
  if (subTab.value === "bgm") {
    await loadBgms();
  } else {
    await loadBroll();
  }
}

async function loadBroll() {
  const libType = subTab.value === "private_broll" ? "private" : "product_public";
  const q = new URLSearchParams({ library_type: libType });
  if (filterBrollProd.value) q.set("product_name", filterBrollProd.value);
  const res = await apiRequest<{ products: string[]; items: any[] }>(`/studio/broll?${q.toString()}`);
  if (!filterBrollProd.value) brollProducts.value = res.products;
  brollItems.value = res.items;
}

async function loadBgms() {
  const q = filterBgmCat.value ? `?category=${encodeURIComponent(filterBgmCat.value)}` : "";
  const res = await apiRequest<{ categories: string[]; items: any[] }>(`/studio/bgm-categories${q}`);
  bgmCategories.value = res.categories;
  bgmItems.value = res.items;
}

function openBrollUpload(libType: "product_public" | "pain_private" | "editor_private") {
  brollForm.library_type = libType;
  brollForm.default_reverse = false;
  brollFiles.value = [];
  brollDialog.value = true;
}

function onSelectBrollFiles(e: Event) {
  const files = Array.from((e.target as HTMLInputElement).files || []).filter(
    (f) => f.type.startsWith("video/") || /\.(mp4|mov|mkv|avi|webm)$/i.test(f.name)
  );
  brollFiles.value = files;
}

async function submitBroll() {
  if (!brollForm.product_name.trim() || !brollFiles.value.length) {
    ElMessage.warning("请填写产品名并选择空镜视频");
    return;
  }
  uploadingBroll.value = true;
  try {
    for (const f of brollFiles.value) {
      const up = await apiRequest<any>("/studio/broll/upload-url", {
        method: "POST",
        body: JSON.stringify({
          product_name: brollForm.product_name.trim(),
          library_type: brollForm.library_type,
          filename: f.name,
          content_type: f.type || "video/mp4",
        }),
      });
      const put = await fetch(up.upload_url, { method: "PUT", headers: { "Content-Type": f.type || "video/mp4" }, body: f });
      if (!put.ok) throw new Error(`上传 ${f.name} 失败`);
      await apiRequest("/studio/broll", {
        method: "POST",
        body: JSON.stringify({
          product_name: brollForm.product_name.trim(),
          library_type: brollForm.library_type,
          object_key: up.object_key,
          default_reverse: brollForm.default_reverse,
          has_packaging_text: brollForm.has_packaging_text,
        }),
      });
    }
    ElMessage.success(`已上传 ${brollFiles.value.length} 条空镜入库`);
    brollDialog.value = false;
    brollFiles.value = [];
    await loadBroll();
  } catch (err: any) {
    ElMessage.error(err?.detail || err?.message || "上传失败");
  } finally {
    uploadingBroll.value = false;
  }
}

async function previewDedupReversed(row: any) {
  dedupLoadingId.value = row.id;
  try {
    const res = await apiRequest<any>(`/studio/broll/${row.id}/preview-dedup?reverse=${row.default_reverse}`, {
      method: "POST",
    });
    openPreview(
      res.preview_url,
      `${row.title}（${res.reversed ? "已倒放" : "正放"} · 4层安全去重 · 变速${res.speed}x · 禁镜像）`
    );
  } catch (err: any) {
    ElMessage.error(err?.detail || "生成去重预览失败");
  } finally {
    dedupLoadingId.value = null;
  }
}

async function removeBroll(row: any) {
  try {
    await apiRequest(`/studio/broll/${row.id}`, { method: "DELETE" });
    ElMessage.success("已删除空镜");
    await loadBroll();
  } catch (err: any) {
    ElMessage.error(err?.detail || "删除失败");
  }
}

function onSelectBgmFiles(e: Event) {
  bgmFiles.value = Array.from((e.target as HTMLInputElement).files || []);
}

async function submitBgm() {
  if (!bgmFiles.value.length) {
    ElMessage.warning("请选择 BGM 音频文件");
    return;
  }
  uploadingBgm.value = true;
  try {
    for (const f of bgmFiles.value) {
      const up = await apiRequest<any>("/studio/bgm/upload-url", {
        method: "POST",
        body: JSON.stringify({
          category: bgmForm.category,
          filename: f.name,
          content_type: f.type || "audio/mpeg",
        }),
      });
      const put = await fetch(up.upload_url, { method: "PUT", headers: { "Content-Type": f.type || "audio/mpeg" }, body: f });
      if (!put.ok) throw new Error(`上传 ${f.name} 失败`);
      const tName = bgmFiles.value.length === 1 && bgmForm.title.trim() ? bgmForm.title.trim() : f.name.replace(/\.[^/.]+$/, "");
      await apiRequest("/studio/bgm", {
        method: "POST",
        body: JSON.stringify({
          title: tName,
          category: bgmForm.category,
          object_key: up.object_key,
        }),
      });
    }
    ElMessage.success(`已上传 ${bgmFiles.value.length} 首 BGM 至「${bgmForm.category}」分类库`);
    bgmDialog.value = false;
    bgmForm.title = "";
    bgmFiles.value = [];
    await loadBgms();
  } catch (err: any) {
    ElMessage.error(err?.detail || err?.message || "上传失败");
  } finally {
    uploadingBgm.value = false;
  }
}

function openPreview(url: string, title: string) {
  previewTitle.value = title;
  previewUrl.value = url;
  previewDialog.value = true;
}

onMounted(async () => {
  await Promise.all([loadBroll(), loadBgms()]);
});

defineExpose({ reload: async () => Promise.all([loadBroll(), loadBgms()]) });
</script>

<style scoped>
.dl-link {
  color: #2563eb;
  font-size: 12px;
  text-decoration: none;
}
.dl-link:hover {
  text-decoration: underline;
}
</style>
