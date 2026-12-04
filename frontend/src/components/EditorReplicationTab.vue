<template>
  <div>
    <el-card shadow="never" style="margin-bottom: 14px">
      <template #header>
        <div class="head-row">
          <span>爆款视频复刻 · 批量多细粒度提示词工坊（自动读取去重合规红线）</span>
          <el-button size="small" type="warning" plain @click="openGuardrails">查看最新合规红线文件</el-button>
        </div>
      </template>

      <el-form :model="form" label-width="105px" size="small">
        <el-row :gutter="14">
          <el-col :span="8">
            <el-form-item label="参考爆款视频">
              <el-select v-model="form.asset_id" clearable filterable placeholder="选库内爆款或下方手填标题" style="width: 100%">
                <el-option v-for="a in assets" :key="a.id" :label="`#${a.id} ${a.title}`" :value="a.id" />
              </el-select>
            </el-form-item>
          </el-col>
          <el-col :span="8">
            <el-form-item label="目标产品名">
              <el-input v-model="form.product_name" placeholder="如：草本膝盖热敷贴" />
            </el-form-item>
          </el-col>
          <el-col :span="8">
            <el-form-item label="制作模式">
              <el-radio-group v-model="form.production_mode" @change="loadTemplates">
                <el-radio-button value="generate">AI 生成复刻</el-radio-button>
                <el-radio-button value="remix">混剪组合</el-radio-button>
              </el-radio-group>
            </el-form-item>
          </el-col>
        </el-row>

        <el-row :gutter="14">
          <el-col :span="10">
            <el-form-item label="专属提示词模板">
              <el-select v-model="form.template_code" style="width: 100%">
                <el-option v-for="t in templates" :key="t.code" :label="t.name" :value="t.code" />
              </el-select>
            </el-form-item>
          </el-col>
          <el-col :span="6">
            <el-form-item label="批量条数(1-20)">
              <el-input-number v-model="form.count" :min="1" :max="20" style="width: 100%" />
            </el-form-item>
          </el-col>
          <el-col :span="8">
            <el-form-item label="细粒度选择">
              <el-checkbox-group v-model="form.granularities">
                <el-checkbox value="coarse">粗粒度</el-checkbox>
                <el-checkbox value="medium">中粒度</el-checkbox>
                <el-checkbox value="fine">细粒度</el-checkbox>
              </el-checkbox-group>
            </el-form-item>
          </el-col>
        </el-row>

        <el-form-item label="补充复刻要求">
          <el-input v-model="form.extra_notes" placeholder="如：背景改明亮客厅、镜头突出产品质地、避免医疗夸大词" />
        </el-form-item>

        <div class="btn-bar">
          <el-button type="primary" :loading="loading" @click="generatePrompts">批量生成多细粒度提示词</el-button>
          <el-button type="success" plain :disabled="selectedCount === 0" @click="copySelected">
            一键复制已选提示词 ({{ selectedCount }})
          </el-button>
        </div>
      </el-form>
    </el-card>

    <el-card v-if="prompts.length" shadow="never">
      <template #header>
        <div class="head-row">
          <span>生成结果（共 {{ prompts.length }} 条 · 已自动注入 {{ appliedGuardrails }} 条去重合规红线，可自由勾选）</span>
        </div>
      </template>
      <div v-for="p in prompts" :key="p.id" class="prompt-item" :class="{ picked: p.selected }">
        <div class="prompt-head">
          <el-checkbox v-model="p.selected">
            <el-tag size="small" :type="p.granularity === 'fine' ? 'danger' : p.granularity === 'medium' ? 'primary' : 'info'">
              {{ p.granularity_label }}
            </el-tag>
            <strong style="margin-left: 6px">{{ p.scene_tag }}</strong>
          </el-checkbox>
          <el-button link type="primary" size="small" @click="copyOne(p.prompt_text)">复制单条</el-button>
        </div>
        <div class="prompt-body">{{ p.prompt_text }}</div>
      </div>
    </el-card>

    <el-dialog v-model="grDialog" title="生成视频必读 · 去重合规红线文件 (compliance_guardrails.md)" width="680px">
      <pre class="md-preview">{{ guardrailMd }}</pre>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from "vue";
import { ElMessage } from "element-plus";
import { apiRequest } from "../api/client";

const assets = ref<any[]>([]);
const templates = ref<any[]>([]);
const prompts = ref<any[]>([]);
const appliedGuardrails = ref(0);
const loading = ref(false);
const grDialog = ref(false);
const guardrailMd = ref("");

const form = reactive({
  asset_id: null as number | null,
  target_title: "爆款参考视频",
  product_name: "草本热敷贴",
  production_mode: "generate" as "generate" | "remix",
  template_code: "",
  count: 6,
  granularities: ["coarse", "medium", "fine"],
  extra_notes: "",
});

const selectedCount = computed(() => prompts.value.filter((p) => p.selected).length);

async function loadTemplates() {
  templates.value = await apiRequest<any[]>(`/prompts/templates?production_mode=${form.production_mode}`);
  if (templates.value.length) {
    form.template_code = templates.value[0].code;
  }
}

async function loadInit() {
  const [aRes] = await Promise.all([
    apiRequest<{ items: any[] }>("/assets?page_size=100"),
    loadTemplates(),
  ]);
  assets.value = aRes.items;
}

async function generatePrompts() {
  loading.value = true;
  try {
    const res = await apiRequest<any>("/prompts/batch-generate", {
      method: "POST",
      body: JSON.stringify(form),
    });
    prompts.value = res.prompts;
    appliedGuardrails.value = res.applied_guardrails_count;
    ElMessage.success(`已批量生成 ${res.prompts.length} 条不同细粒度提示词`);
  } catch (err: any) {
    ElMessage.error(err?.detail || "生成失败");
  } finally {
    loading.value = false;
  }
}

async function copyOne(text: string) {
  await navigator.clipboard.writeText(text);
  ElMessage.success("已复制该条提示词");
}

async function copySelected() {
  const text = prompts.value
    .filter((p) => p.selected)
    .map((p) => p.prompt_text)
    .join("\n\n");
  await navigator.clipboard.writeText(text);
  ElMessage.success(`已复制选中的 ${selectedCount.value} 条提示词`);
}

async function openGuardrails() {
  const res = await apiRequest<any>("/prompts/guardrails");
  guardrailMd.value = res.markdown;
  grDialog.value = true;
}

onMounted(loadInit);
</script>

<style scoped>
.head-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
}
.btn-bar {
  display: flex;
  gap: 10px;
}
.prompt-item {
  border: 1px solid #e5e7eb;
  border-radius: 8px;
  padding: 10px 12px;
  margin-bottom: 10px;
  background: #fafafa;
}
.prompt-item.picked {
  border-color: #3b82f6;
  background: #eff6ff;
}
.prompt-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 6px;
}
.prompt-body {
  font-size: 13px;
  line-height: 1.6;
  color: #1f2937;
}
.md-preview {
  white-space: pre-wrap;
  max-height: 460px;
  overflow-y: auto;
  font-size: 12px;
  background: #f8fafc;
  padding: 12px;
  border-radius: 6px;
}
</style>
