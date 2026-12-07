<template>
  <div>
    <el-tabs v-model="subTab" type="card">
      <!-- 1. 全剪辑共享产品空镜库（按产品独立存放、默认倒放 + 4层不镜像包装字安全去重） -->
      <el-tab-pane label="共享产品空镜库（按产品独立存放 · 默认倒放去重）" name="broll">
        <div class="toolbar">
          <div style="display: flex; gap: 8px; align-items: center; flex-wrap: wrap">
            <el-select v-model="filterBrollProd" clearable placeholder="按产品独立查看空镜" style="width: 190px" @change="loadBroll">
              <el-option v-for="p in brollProducts" :key="p" :label="`产品目录：${p}`" :value="p" />
            </el-select>
            <el-button @click="loadBroll">刷新</el-button>
          </div>
          <el-button type="primary" @click="brollDialog = true">+ 上传产品实拍空镜（剪辑共享）</el-button>
        </div>

        <el-table :data="brollItems" stripe size="small">
          <el-table-column prop="product_name" label="独立产品目录" width="130">
            <template #default="{ row }">
              <el-tag size="small" type="primary">{{ row.product_name }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column prop="title" label="空镜名称（产品-时间-剪辑名）" min-width="230" show-overflow-tooltip />
          <el-table-column prop="uploader_name" label="上传剪辑" width="95" />
          <el-table-column label="时长" width="75">
            <template #default="{ row }">{{ row.duration_sec ? `${row.duration_sec}s` : "-" }}</template>
          </el-table-column>
          <el-table-column label="倒放 / 防反字" width="155">
            <template #default="{ row }">
              <el-tag size="small" :type="row.default_reverse ? 'success' : 'info'">
                {{ row.default_reverse ? "默认倒放" : "正放" }}
              </el-tag>
              <el-tag size="small" :type="row.has_packaging_text ? 'warning' : 'info'" style="margin-left: 4px">
                {{ row.has_packaging_text ? "禁镜像防反字" : "可镜像" }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column prop="usage_count" label="已用次数" width="82" />
          <el-table-column label="操作" width="230">
            <template #default="{ row }">
              <el-button link type="primary" size="small" @click="openPreview(row.preview_url, `${row.title}（原片）`)">原片预览</el-button>
              <el-button
                link
                type="success"
                size="small"
                :loading="dedupLoadingId === row.id"
                @click="previewDedupReversed(row)"
              >
                试看倒放去重版
              </el-button>
              <el-button link type="danger" size="small" @click="removeBroll(row)">删</el-button>
            </template>
          </el-table-column>
        </el-table>
      </el-tab-pane>

      <!-- 2. 分类爆款 BGM 库（剪辑上传 + 按类型分类勾选） -->
      <el-tab-pane label="分类爆款 BGM 库（按类型分类勾选）" name="bgm">
        <div class="toolbar">
          <div style="display: flex; gap: 8px; align-items: center; flex-wrap: wrap">
            <el-select v-model="filterBgmCat" clearable placeholder="按 BGM 类型筛选" style="width: 180px" @change="loadBgms">
              <el-option v-for="c in bgmCategories" :key="c" :label="c" :value="c" />
            </el-select>
            <el-button @click="loadBgms">刷新</el-button>
          </div>
          <el-button type="primary" @click="bgmDialog = true">+ 上传常用爆款 BGM</el-button>
        </div>

        <el-table :data="bgmItems" stripe size="small">
          <el-table-column prop="category" label="BGM 类型分类" width="120">
            <template #default="{ row }">
              <el-tag size="small" type="warning">{{ row.category }}</el-tag>
            </template>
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

    <!-- 上传产品实拍空镜弹窗 -->
    <el-dialog v-model="brollDialog" title="上传共享产品空镜（自动以「产品名-时间-剪辑名」命名）" width="520px">
      <el-form :model="brollForm" label-width="110px" size="small">
        <el-form-item label="产品名(必填)" required>
          <el-input v-model="brollForm.product_name" placeholder="每个产品的空镜独立存放，如：冰冰瘦" />
        </el-form-item>
        <el-form-item label="实拍默认倒放">
          <el-switch v-model="brollForm.default_reverse" active-text="默认倒放（流畅切入产品）" />
        </el-form-item>
        <el-form-item label="含包装文字">
          <el-switch v-model="brollForm.has_packaging_text" active-text="含包装字（去重时禁止水平镜像防反字）" />
        </el-form-item>
        <el-form-item label="选择视频(可多选)" required>
          <input type="file" accept="video/*" multiple @change="onSelectBrollFiles" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="brollDialog = false">取消</el-button>
        <el-button type="primary" :loading="uploadingBroll" @click="submitBroll">上传至共享空镜库</el-button>
      </template>
    </el-dialog>

    <!-- 上传分类爆款 BGM 弹窗 -->
    <el-dialog v-model="bgmDialog" title="上传常用爆款 BGM 并归类" width="480px">
      <el-form :model="bgmForm" label-width="95px" size="small">
        <el-form-item label="BGM 名称" required>
          <el-input v-model="bgmForm.title" placeholder="如：节奏强鼓点-大促专用" />
        </el-form-item>
        <el-form-item label="BGM 类型分类" required>
          <el-select v-model="bgmForm.category" filterable allow-create default-first-option style="width: 100%">
            <el-option v-for="c in bgmCategories" :key="c" :label="c" :value="c" />
          </el-select>
        </el-form-item>
        <el-form-item label="选择音频" required>
          <input type="file" accept="audio/*" @change="onSelectBgmFile" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="bgmDialog = false">取消</el-button>
        <el-button type="primary" :loading="uploadingBgm" @click="submitBgm">上传并入分类库</el-button>
      </template>
    </el-dialog>

    <!-- 视频预览弹窗 -->
    <el-dialog v-model="previewDialog" :title="previewTitle" width="560px" @closed="previewUrl = ''">
      <video v-if="previewUrl" :src="previewUrl" controls style="width: 100%; max-height: 440px; background: #000" />
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { onMounted, reactive, ref } from "vue";
import { ElMessage } from "element-plus";
import { apiRequest } from "../api/client";

const subTab = ref("broll");

const brollProducts = ref<string[]>([]);
const brollItems = ref<any[]>([]);
const filterBrollProd = ref("");
const brollDialog = ref(false);
const uploadingBroll = ref(false);
const brollFiles = ref<File[]>([]);
const dedupLoadingId = ref<number | null>(null);
const brollForm = reactive({
  product_name: "",
  default_reverse: true,
  has_packaging_text: true,
});

const bgmCategories = ref<string[]>([]);
const bgmItems = ref<any[]>([]);
const filterBgmCat = ref("");
const bgmDialog = ref(false);
const uploadingBgm = ref(false);
const bgmFile = ref<File | null>(null);
const bgmForm = reactive({
  title: "",
  category: "节奏促销",
});

const previewDialog = ref(false);
const previewTitle = ref("预览");
const previewUrl = ref("");

async function loadBroll() {
  const q = filterBrollProd.value ? `?product_name=${encodeURIComponent(filterBrollProd.value)}` : "";
  const res = await apiRequest<{ products: string[]; items: any[] }>(`/studio/broll${q}`);
  if (!filterBrollProd.value) brollProducts.value = res.products;
  brollItems.value = res.items;
}

async function loadBgms() {
  const q = filterBgmCat.value ? `?category=${encodeURIComponent(filterBgmCat.value)}` : "";
  const res = await apiRequest<{ categories: string[]; items: any[] }>(`/studio/bgm-categories${q}`);
  bgmCategories.value = res.categories;
  bgmItems.value = res.items;
}

function onSelectBrollFiles(e: Event) {
  brollFiles.value = Array.from((e.target as HTMLInputElement).files || []);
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
          filename: f.name,
          content_type: f.type || "video/mp4",
        }),
      });
      const put = await fetch(up.upload_url, { method: "PUT", headers: { "Content-Type": f.type || "video/mp4" }, body: f });
      if (!put.ok) throw new Error("上传空镜失败");
      await apiRequest("/studio/broll", {
        method: "POST",
        body: JSON.stringify({
          product_name: brollForm.product_name.trim(),
          object_key: up.object_key,
          default_reverse: brollForm.default_reverse,
          has_packaging_text: brollForm.has_packaging_text,
        }),
      });
    }
    ElMessage.success(`已上传 ${brollFiles.value.length} 条共享空镜至【${brollForm.product_name}】目录`);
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
    ElMessage.error(err?.detail || "生成倒放去重预览失败");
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

function onSelectBgmFile(e: Event) {
  bgmFile.value = (e.target as HTMLInputElement).files?.[0] || null;
  if (bgmFile.value && !bgmForm.title) {
    bgmForm.title = bgmFile.value.name.replace(/\.[^/.]+$/, "");
  }
}

async function submitBgm() {
  if (!bgmForm.title.trim() || !bgmFile.value) {
    ElMessage.warning("请填写 BGM 名称并选择音频文件");
    return;
  }
  uploadingBgm.value = true;
  try {
    const f = bgmFile.value;
    const up = await apiRequest<any>("/studio/bgm/upload-url", {
      method: "POST",
      body: JSON.stringify({
        category: bgmForm.category,
        filename: f.name,
        content_type: f.type || "audio/mpeg",
      }),
    });
    const put = await fetch(up.upload_url, { method: "PUT", headers: { "Content-Type": f.type || "audio/mpeg" }, body: f });
    if (!put.ok) throw new Error("音频直传失败");
    await apiRequest("/studio/bgm", {
      method: "POST",
      body: JSON.stringify({
        title: bgmForm.title.trim(),
        category: bgmForm.category,
        object_key: up.object_key,
      }),
    });
    ElMessage.success(`已归类上传至【${bgmForm.category}】`);
    bgmDialog.value = false;
    bgmForm.title = "";
    bgmFile.value = null;
    await loadBgms();
  } catch (err: any) {
    ElMessage.error(err?.detail || err?.message || "上传失败");
  } finally {
    uploadingBgm.value = false;
  }
}

function openPreview(url: string, title: string) {
  previewUrl.value = url;
  previewTitle.value = title;
  previewDialog.value = true;
}

onMounted(async () => {
  await Promise.all([loadBroll(), loadBgms()]);
});
defineExpose({ reload: () => Promise.all([loadBroll(), loadBgms()]) });
</script>

<style scoped>
.dl-link {
  color: #2563eb;
  font-size: 12px;
  text-decoration: none;
}
</style>
