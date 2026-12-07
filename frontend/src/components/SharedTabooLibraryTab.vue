<template>
  <div>
    <el-alert
      type="warning"
      show-icon
      :closable="false"
      title="公用产品合规禁忌词库（全员共享 · 自动去重）"
      description="运营在分单表回填拒审原因时会自动拆词去重写入此处；反推改词裂变时系统会自动对照本库高亮并替换违禁表达。"
      style="margin-bottom: 14px"
    />

    <div class="toolbar">
      <div style="display: flex; gap: 8px; flex-wrap: wrap; align-items: center">
        <el-input v-model="filterProduct" placeholder="按产品名筛选" style="width: 180px" clearable @change="loadTaboos" />
        <el-button @click="loadTaboos">刷新</el-button>
      </div>
      <div style="display: flex; gap: 8px; flex-wrap: wrap; align-items: center">
        <el-input v-model="addForm.product_name" placeholder="产品名(默认通用)" style="width: 140px" />
        <el-input v-model="addForm.taboo_phrase" placeholder="新增禁忌词/拒审雷点（如：代谢不能提）" style="width: 240px" />
        <el-input v-model="addForm.safe_replacement" placeholder="安全替词(可选)" style="width: 160px" />
        <el-button type="primary" :loading="adding" @click="addTaboo">入库（自动去重）</el-button>
      </div>
    </div>

    <el-table :data="taboos" stripe>
      <el-table-column prop="product_name" label="适用产品" width="140">
        <template #default="{ row }">
          <el-tag size="small" :type="row.product_name === '通用' ? 'info' : 'primary'">{{ row.product_name }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column prop="taboo_phrase" label="禁忌词 / 拒审雷点" min-width="240" />
      <el-table-column prop="safe_replacement" label="合规替词" min-width="160">
        <template #default="{ row }">{{ row.safe_replacement || "（直接删除/规避）" }}</template>
      </el-table-column>
      <el-table-column label="来源" width="110">
        <template #default="{ row }">
          <el-tag size="small" :type="row.source_type === 'audit_feedback' ? 'danger' : 'warning'" effect="plain">
            {{ row.source_type === "audit_feedback" ? "拒审自动沉淀" : "手动录入" }}
          </el-tag>
        </template>
      </el-table-column>
      <el-table-column prop="hit_count" label="累计命中/去重次数" width="140" />
      <el-table-column label="操作" width="90">
        <template #default="{ row }">
          <el-button link type="danger" @click="removeTaboo(row)">删除</el-button>
        </template>
      </el-table-column>
    </el-table>
  </div>
</template>

<script setup lang="ts">
import { onMounted, reactive, ref } from "vue";
import { ElMessage } from "element-plus";
import { apiRequest } from "../api/client";

const taboos = ref<any[]>([]);
const filterProduct = ref("");
const adding = ref(false);

const addForm = reactive({
  product_name: "通用",
  taboo_phrase: "",
  safe_replacement: "",
});

async function loadTaboos() {
  const q = filterProduct.value.trim() ? `?product_name=${encodeURIComponent(filterProduct.value.trim())}` : "";
  taboos.value = await apiRequest<any[]>(`/taboos${q}`);
}

async function addTaboo() {
  if (!addForm.taboo_phrase.trim()) {
    ElMessage.warning("请输入禁忌词或拒审点");
    return;
  }
  adding.value = true;
  try {
    const res = await apiRequest<any>("/taboos", {
      method: "POST",
      body: JSON.stringify(addForm),
    });
    ElMessage.success(res.deduplicated ? `已自动去重（累计命中 ${res.hit_count} 次）` : "已加入公用合规禁忌库");
    addForm.taboo_phrase = "";
    addForm.safe_replacement = "";
    await loadTaboos();
  } catch (err: any) {
    ElMessage.error(err?.detail || "添加失败");
  } finally {
    adding.value = false;
  }
}

async function removeTaboo(row: any) {
  await apiRequest(`/taboos/${row.id}`, { method: "DELETE" });
  ElMessage.success("已删除");
  await loadTaboos();
}

onMounted(() => loadTaboos());
defineExpose({ reload: loadTaboos });
</script>
