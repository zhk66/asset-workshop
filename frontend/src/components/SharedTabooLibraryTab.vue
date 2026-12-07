<template>
  <div>
    <el-alert
      type="warning"
      show-icon
      :closable="false"
      title="公用产品合规禁忌词库（运营/主管均可维护 · 全公司通用 / 单产品专属 · 手动标撞审词）"
      description="分单表回填拒审原因自动拆词去重写入此处；运营可按「全公司通用红线词」与「单产品专属词」分类维护，并手动勾选标记「撞审词」标签。"
      style="margin-bottom: 14px"
    />

    <div class="toolbar">
      <div style="display: flex; gap: 8px; flex-wrap: wrap; align-items: center">
        <el-select v-model="filterScope" placeholder="按层级筛选" clearable style="width: 140px" @change="loadTaboos">
          <el-option label="全公司通用红线" value="company" />
          <el-option label="单产品专属禁忌" value="product" />
        </el-select>
        <el-input v-model="filterProduct" placeholder="按产品名筛选" style="width: 150px" clearable @change="loadTaboos" />
        <el-checkbox v-model="collisionOnly" @change="loadTaboos">仅看撞审词</el-checkbox>
        <el-button @click="loadTaboos">刷新</el-button>
      </div>
      <div style="display: flex; gap: 8px; flex-wrap: wrap; align-items: center">
        <el-select v-model="addForm.scope" style="width: 120px">
          <el-option label="全公司通用" value="company" />
          <el-option label="单产品专属" value="product" />
        </el-select>
        <el-input
          v-if="addForm.scope === 'product'"
          v-model="addForm.product_name"
          placeholder="产品名"
          style="width: 120px"
        />
        <el-input v-model="addForm.taboo_phrase" placeholder="新增禁忌词/拒审雷点" style="width: 210px" />
        <el-input v-model="addForm.safe_replacement" placeholder="安全替词(可选)" style="width: 140px" />
        <el-checkbox v-model="addForm.is_collision_word">撞审词</el-checkbox>
        <el-button type="primary" :loading="adding" @click="addTaboo">入库（自动去重）</el-button>
      </div>
    </div>

    <el-table :data="taboos" stripe size="small">
      <el-table-column label="层级与适用产品" width="180">
        <template #default="{ row }">
          <el-tag size="small" :type="row.scope === 'company' ? 'danger' : 'primary'" effect="dark">
            {{ row.scope === "company" ? "全公司通用" : row.product_name }}
          </el-tag>
        </template>
      </el-table-column>
      <el-table-column prop="taboo_phrase" label="禁忌词 / 拒审雷点" min-width="220" />
      <el-table-column prop="safe_replacement" label="合规替词" min-width="150">
        <template #default="{ row }">{{ row.safe_replacement || "（直接删除/规避）" }}</template>
      </el-table-column>
      <el-table-column label="撞审词标签（运营手动决定）" width="175">
        <template #default="{ row }">
          <el-switch
            v-model="row.is_collision_word"
            active-text="撞审词"
            inactive-text="常规"
            size="small"
            @change="toggleCollision(row)"
          />
        </template>
      </el-table-column>
      <el-table-column label="来源" width="110">
        <template #default="{ row }">
          <el-tag size="small" :type="row.source_type === 'audit_feedback' ? 'danger' : 'warning'" effect="plain">
            {{ row.source_type === "audit_feedback" ? "拒审自动沉淀" : "手动录入" }}
          </el-tag>
        </template>
      </el-table-column>
      <el-table-column prop="hit_count" label="累计命中" width="85" />
      <el-table-column label="操作" width="80">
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
const filterScope = ref("");
const filterProduct = ref("");
const collisionOnly = ref(false);
const adding = ref(false);

const addForm = reactive({
  scope: "company",
  product_name: "通用",
  taboo_phrase: "",
  safe_replacement: "",
  is_collision_word: false,
});

async function loadTaboos() {
  const q = new URLSearchParams();
  if (filterScope.value) q.set("scope", filterScope.value);
  if (filterProduct.value.trim()) q.set("product_name", filterProduct.value.trim());
  if (collisionOnly.value) q.set("collision_only", "true");
  const qs = q.toString() ? `?${q.toString()}` : "";
  taboos.value = await apiRequest<any[]>(`/taboos${qs}`);
}

async function addTaboo() {
  if (!addForm.taboo_phrase.trim()) {
    ElMessage.warning("请输入禁忌词或拒审点");
    return;
  }
  adding.value = true;
  try {
    const payload = {
      scope: addForm.scope,
      product_name: addForm.scope === "company" ? "通用" : (addForm.product_name.trim() || "通用"),
      taboo_phrase: addForm.taboo_phrase.trim(),
      safe_replacement: addForm.safe_replacement.trim() || null,
      is_collision_word: addForm.is_collision_word,
    };
    const res = await apiRequest<any>("/taboos", {
      method: "POST",
      body: JSON.stringify(payload),
    });
    ElMessage.success(res.deduplicated ? `已自动去重（累计命中 ${res.hit_count} 次）` : "已加入公用合规禁忌库");
    addForm.taboo_phrase = "";
    addForm.safe_replacement = "";
    addForm.is_collision_word = false;
    await loadTaboos();
  } catch (err: any) {
    ElMessage.error(err?.detail || "添加失败");
  } finally {
    adding.value = false;
  }
}

async function toggleCollision(row: any) {
  try {
    await apiRequest(`/taboos/${row.id}`, {
      method: "PATCH",
      body: JSON.stringify({ is_collision_word: row.is_collision_word }),
    });
    ElMessage.success(row.is_collision_word ? "已标记为撞审词" : "已取消撞审词标签");
  } catch (err: any) {
    ElMessage.error(err?.detail || "更新失败");
    await loadTaboos();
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
