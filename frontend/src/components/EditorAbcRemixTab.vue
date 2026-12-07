<template>
  <div>
    <el-alert
      type="warning"
      show-icon
      :closable="false"
      title="产线 C：同运营池 ABC 随机均分混剪台（余数先 A 后 B · 允许打乱顺序 · 超 3 分钟自动丢弃重抽 · 1080p 防走形导出）"
      description="仅调用当前剪辑为所选运营制作的素材（含 15–30s 短片与数字人口播），严禁跨运营混用；目标生成条数必须手动填写，不填不混拼。"
      style="margin-bottom: 14px"
    />

    <!-- 第 1 步：锁定派单运营与产品 + 手填条数 + 预览 ABC 分桶 -->
    <el-card shadow="never" style="margin-bottom: 14px">
      <template #header>
        <div class="head-row">
          <strong>第 1 步：锁定派单运营与混剪目标条数</strong>
          <el-tag type="primary" size="small">当前池内可用素材：{{ poolClips.length }} 条</el-tag>
        </div>
      </template>

      <el-row :gutter="10" align="bottom">
        <el-col :span="5">
          <div class="field-label">锁定派单运营（严禁混用）</div>
          <el-select v-model="form.operator_id" placeholder="必选派单运营" style="width: 100%" @change="onContextChange">
            <el-option v-for="op in operators" :key="op.id" :label="`${op.display_name} (${op.username})`" :value="op.id" />
          </el-select>
        </el-col>
        <el-col :span="4">
          <div class="field-label">所属产品名</div>
          <el-input v-model="form.product_name" placeholder="如：冰冰瘦" @change="onContextChange" />
        </el-col>
        <el-col :span="4">
          <div class="field-label">目标条数（必填）</div>
          <el-input-number v-model="form.target_count" :min="1" :max="20" placeholder="手填" style="width: 100%" />
        </el-col>
        <el-col :span="4">
          <div class="field-label">重复度上限阈值</div>
          <el-select v-model="form.max_overlap_ratio" style="width: 100%">
            <el-option :value="0.34" label="严控 ≤ 33%（最多1段同）" />
            <el-option :value="0.67" label="常规 ≤ 67%（最多2段同）" />
            <el-option :value="1.0" label="不限重复度（仅顺序不同）" />
          </el-select>
        </el-col>
        <el-col :span="3">
          <div class="field-label">组顺序</div>
          <el-switch v-model="form.allow_shuffle_order" active-text="打乱" inactive-text="固定" />
        </el-col>
        <el-col :span="4">
          <el-button type="primary" plain style="width: 100%" :disabled="!canPreview" :loading="previewing" @click="runPreview">
            预览 ABC 均分方案
          </el-button>
        </el-col>
      </el-row>

      <el-alert
        v-if="plan?.overlap_warning"
        type="warning"
        :title="plan.overlap_warning"
        show-icon
        :closable="false"
        style="margin-top: 10px"
      />

      <!-- ABC 三组可视化结果 -->
      <div v-if="plan" style="margin-top: 14px">
        <div class="plan-banner">
          <span>
            ABC 均分结果：<strong>A 组 {{ plan.bucket_counts.A }} 条</strong> /
            <strong>B 组 {{ plan.bucket_counts.B }} 条</strong> /
            <strong>C 组 {{ plan.bucket_counts.C }} 条</strong>
          </span>
          <el-tag type="success" size="small">
            已生成 {{ plan.generated_count }} / {{ plan.requested_count }} 组（≤ 180s）
          </el-tag>
          <el-tag v-if="plan.discarded_over_3min > 0" type="danger" size="small">
            已自动丢弃超 3 分钟组合并重抽：{{ plan.discarded_over_3min }} 次
          </el-tag>
        </div>

        <el-row :gutter="10" style="margin-top: 10px">
          <el-col v-for="g in (['A', 'B', 'C'] as const)" :key="g" :span="8">
            <div class="bucket-box">
              <div class="bucket-head">{{ g }} 组（{{ plan.buckets[g].length }} 条）</div>
              <div v-for="c in plan.buckets[g]" :key="c.id" class="bucket-item">
                <span>#{{ c.id }} {{ c.title }}</span>
                <span class="dur-tag">{{ c.duration_sec }}s</span>
              </div>
            </div>
          </el-col>
        </el-row>
      </div>
    </el-card>

    <!-- 第 2 步：1080p 四层防走形自动合成配置（底部广审 + 口播大字报 + 分类 BGM） -->
    <el-card shadow="never" style="margin-bottom: 14px">
      <template #header>
        <strong>第 2 步：1080p 自动合成配置（等比裁切防走形 · 口播加顶部大字报 / 剧情不加 · 必加底部广审图）</strong>
      </template>

      <el-form :model="form" label-width="115px" size="small">
        <el-row :gutter="14">
          <el-col :span="8">
            <el-form-item label="成片类型">
              <el-radio-group v-model="form.video_style">
                <el-radio-button value="oral">口播（加顶部大字报）</el-radio-button>
                <el-radio-button value="drama">剧情（不加顶部大字报）</el-radio-button>
              </el-radio-group>
            </el-form-item>
          </el-col>
          <el-col :span="8">
            <el-form-item label="BGM 类型筛选">
              <el-select v-model="bgmCategory" clearable placeholder="全部爆款 BGM 分类" style="width: 100%" @change="loadBgms">
                <el-option v-for="c in bgmCategories" :key="c" :label="c" :value="c" />
              </el-select>
            </el-form-item>
          </el-col>
          <el-col :span="8">
            <el-form-item label="前半段 BGM">
              <el-select v-model="form.bgm_track_id" clearable filterable placeholder="选前半段(平缓/悬疑)或整片BGM" style="width: 100%">
                <el-option v-for="b in bgmTracks" :key="b.id" :label="`[${b.category}] ${b.title}`" :value="b.id" />
              </el-select>
            </el-form-item>
          </el-col>
        </el-row>

        <el-row :gutter="14">
          <el-col :span="8">
            <el-form-item label="后半段换 BGM">
              <el-select v-model="form.bgm_second_half_track_id" clearable filterable placeholder="可选：后半段切强节奏促销BGM" style="width: 100%">
                <el-option v-for="b in bgmTracks" :key="b.id" :label="`[${b.category}] ${b.title}`" :value="b.id" />
              </el-select>
            </el-form-item>
          </el-col>
          <el-col :span="8">
            <el-form-item label="BGM 切换位置">
              <el-slider v-model="form.bgm_switch_ratio" :min="0.2" :max="0.8" :step="0.05" :format-tooltip="(v: number) => `${Math.round(v*100)}%处切换`" />
            </el-form-item>
          </el-col>
          <el-col :span="8">
            <el-form-item label="自动体检/干净包">
              <el-checkbox v-model="form.enable_health_gate">体检拦截黑屏/静音</el-checkbox>
              <el-checkbox v-model="form.include_clean_pack">同步出剪映干净包</el-checkbox>
            </el-form-item>
          </el-col>
        </el-row>

        <!-- 底部固定产品广审 PNG（自动带出该产品配置） -->
        <el-form-item label="底部固定广审图">
          <div style="display: flex; align-items: center; gap: 12px">
            <el-tag :type="overlays?.bottom_compliance_png_key ? 'success' : 'warning'" size="small">
              {{ overlays?.bottom_compliance_png_key ? "已自动挂载运营产品库广审底图 PNG" : "该产品暂未上传底部广审 PNG（运营在产品库上传后自动带出）" }}
            </el-tag>
            <img
              v-if="overlays?.bottom_compliance_png_url"
              :src="overlays.bottom_compliance_png_url"
              style="height: 54px; border: 1px solid #e2e8f0; border-radius: 4px"
              alt="底部广审图"
            />
          </div>
        </el-form-item>

        <!-- 顶部大字报（仅口播类型显示；双模式对比试跑） -->
        <template v-if="form.video_style === 'oral'">
          <el-form-item label="顶部大字报模式">
            <el-radio-group v-model="form.top_banner_mode">
              <el-radio-button value="text">两行文字自动渲染（黄底红字）</el-radio-button>
              <el-radio-button value="png">选现成大字报 PNG 图</el-radio-button>
              <el-radio-button value="none">暂不加</el-radio-button>
            </el-radio-group>
          </el-form-item>

          <el-row v-if="form.top_banner_mode === 'text'" :gutter="10" style="margin-bottom: 10px">
            <el-col :span="6">
              <el-form-item label="左侧红标"><el-input v-model="bannerText.badge" placeholder="正品保障" /></el-form-item>
            </el-col>
            <el-col :span="9">
              <el-form-item label="主标题"><el-input v-model="bannerText.line1" placeholder="冰冰瘦福利活动大促" /></el-form-item>
            </el-col>
            <el-col :span="9">
              <el-form-item label="副标题"><el-input v-model="bannerText.line2" placeholder="拍一发三 厂家直发" /></el-form-item>
            </el-col>
          </el-row>

          <el-form-item v-if="form.top_banner_mode === 'png'" label="选择现成大字报">
            <el-select v-model="form.top_banner_png_key" clearable placeholder="选运营产品库已上传的顶部大字报" style="width: 340px">
              <el-option v-for="(k, idx) in overlays?.top_banner_png_keys || []" :key="k" :label="`大字报图 #${idx + 1}`" :value="k" />
            </el-select>
          </el-form-item>

          <el-form-item label="黄字黑边字幕">
            <el-input
              v-model="subtitleRaw"
              type="textarea"
              :rows="2"
              placeholder="选填，每行一句自动烧录到安全区（位于底部产品广审图上方，绝不遮挡产品盒）"
            />
          </el-form-item>
        </template>

        <div style="display: flex; justify-content: flex-end; gap: 10px; margin-top: 8px">
          <el-button
            type="success"
            size="default"
            :loading="running"
            :disabled="!canPreview || !form.product_name.trim()"
            @click="runAbcRemix"
          >
            一键生成 {{ form.target_count || 0 }} 条 1080p 混剪成片（自动规范命名）
          </el-button>
        </div>
      </el-form>
    </el-card>

    <!-- 产出结果列表 -->
    <el-card v-if="result" shadow="never">
      <template #header>
        <div class="head-row">
          <strong>已生成 1080p 混剪成片（共 {{ result.generated_count }} 条 · 归属运营：{{ result.operator_name }}）</strong>
          <el-tag type="success" size="small">1080×1920 防走形 · 已自动规范命名</el-tag>
        </div>
      </template>
      <el-table :data="result.outputs" size="small" stripe>
        <el-table-column prop="filename" label="自动规范文件名" min-width="240" />
        <el-table-column prop="group_order" label="抽组顺序" width="90" />
        <el-table-column label="分辨率" width="105">
          <template #default="{ row }">{{ row.width }}×{{ row.height }}</template>
        </el-table-column>
        <el-table-column label="时长" width="80">
          <template #default="{ row }">{{ row.duration_sec }}s</template>
        </el-table-column>
        <el-table-column label="自动体检" width="110">
          <template #default="{ row }">
            <el-tag size="small" :type="row.health_check?.passed !== false ? 'success' : 'warning'">
              {{ row.health_check?.passed !== false ? "体检通过" : "已重拼警告" }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="250">
          <template #default="{ row }">
            <el-button link type="primary" size="small" @click="previewUrl = row.preview_url; previewDialog = true">在线播放</el-button>
            <a :href="row.download_url" download class="dl-link">下载成片</a>
            <a
              v-if="row.clean_pack_download_url"
              :href="row.clean_pack_download_url"
              download
              class="dl-link"
              style="color: #059669"
            >
              干净素材包(剪映精修)
            </a>
          </template>
        </el-table-column>
      </el-table>
    </el-card>

    <el-dialog v-model="previewDialog" title="1080p 成片在线播放" width="600px" @closed="previewUrl = ''">
      <video v-if="previewUrl" :src="previewUrl" controls style="width: 100%; max-height: 460px; background: #000" />
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from "vue";
import { ElMessage } from "element-plus";
import { apiRequest } from "../api/client";

const operators = ref<any[]>([]);
const poolClips = ref<any[]>([]);
const overlays = ref<any | null>(null);
const bgmCategories = ref<string[]>([]);
const bgmCategory = ref("");
const bgmTracks = ref<any[]>([]);

const form = reactive({
  operator_id: null as number | null,
  product_name: "",
  target_count: undefined as number | undefined,
  allow_shuffle_order: true,
  max_overlap_ratio: 0.67,
  video_style: "oral" as "oral" | "drama",
  top_banner_mode: "text" as "none" | "png" | "text",
  top_banner_png_key: "" as string | null,
  bgm_track_id: null as number | null,
  bgm_second_half_track_id: null as number | null,
  bgm_switch_ratio: 0.5,
  enable_health_gate: true,
  include_clean_pack: true,
});

const bannerText = reactive({
  badge: "正品保障",
  line1: "",
  line2: "拍一发三 厂家直发",
});
const subtitleRaw = ref("");

const previewing = ref(false);
const running = ref(false);
const plan = ref<any | null>(null);
const result = ref<any | null>(null);
const previewDialog = ref(false);
const previewUrl = ref("");

const canPreview = computed(() => Boolean(form.operator_id && form.target_count && form.target_count >= 1));

async function loadInit() {
  const [ops, bgmRes] = await Promise.all([
    apiRequest<any[]>("/studio/operators"),
    apiRequest<{ categories: string[]; items: any[] }>("/studio/bgm-categories"),
  ]);
  operators.value = ops;
  bgmCategories.value = bgmRes.categories;
  bgmTracks.value = bgmRes.items;
  if (!form.operator_id && ops.length) {
    form.operator_id = ops[0].id;
    await onContextChange();
  }
}

async function loadBgms() {
  const q = bgmCategory.value ? `?category=${encodeURIComponent(bgmCategory.value)}` : "";
  const res = await apiRequest<{ categories: string[]; items: any[] }>(`/studio/bgm-categories${q}`);
  bgmTracks.value = res.items;
}

async function onContextChange() {
  plan.value = null;
  if (!form.operator_id) return;
  const q = new URLSearchParams({ operator_id: String(form.operator_id) });
  if (form.product_name.trim()) q.set("product_name", form.product_name.trim());
  poolClips.value = await apiRequest<any[]>(`/studio/pool?${q.toString()}`);

  if (form.product_name.trim()) {
    overlays.value = await apiRequest<any>(
      `/studio/product-overlays?operator_id=${form.operator_id}&product_name=${encodeURIComponent(form.product_name.trim())}`
    );
    const firstPreset = overlays.value?.top_banner_text_presets?.[0];
    if (firstPreset) {
      bannerText.badge = firstPreset.badge || "正品保障";
      bannerText.line1 = firstPreset.line1 || `${form.product_name}福利大促`;
      bannerText.line2 = firstPreset.line2 || "";
    } else if (!bannerText.line1) {
      bannerText.line1 = `${form.product_name}福利活动大促`;
    }
  } else {
    overlays.value = null;
  }
}

async function runPreview() {
  if (!canPreview.value) {
    ElMessage.warning("请先选择派单运营并手动填写目标混剪条数（不填不混拼）");
    return;
  }
  previewing.value = true;
  try {
    plan.value = await apiRequest<any>("/studio/abc-remix/preview", {
      method: "POST",
      body: JSON.stringify({
        operator_id: form.operator_id,
        product_name: form.product_name.trim() || null,
        target_count: form.target_count,
        allow_shuffle_order: form.allow_shuffle_order,
        max_total_duration_sec: 180,
        max_overlap_ratio: form.max_overlap_ratio,
      }),
    });
  } catch (err: any) {
    ElMessage.error(err?.detail || "预览失败");
  } finally {
    previewing.value = false;
  }
}

async function runAbcRemix() {
  if (!canPreview.value || !form.product_name.trim()) {
    ElMessage.warning("请选定派单运营、填写产品名与目标混剪条数");
    return;
  }
  running.value = true;
  try {
    const subLines = subtitleRaw.value
      .split("\n")
      .map((s) => s.trim())
      .filter(Boolean);
    result.value = await apiRequest<any>("/studio/abc-remix/run", {
      method: "POST",
      body: JSON.stringify({
        operator_id: form.operator_id,
        product_name: form.product_name.trim(),
        target_count: form.target_count,
        allow_shuffle_order: form.allow_shuffle_order,
        max_total_duration_sec: 180,
        max_overlap_ratio: form.max_overlap_ratio,
        video_style: form.video_style,
        bottom_compliance_png_key: overlays.value?.bottom_compliance_png_key || null,
        top_banner_mode: form.video_style === "oral" ? form.top_banner_mode : "none",
        top_banner_png_key: form.top_banner_mode === "png" ? form.top_banner_png_key : null,
        top_banner_text: form.video_style === "oral" && form.top_banner_mode === "text" && bannerText.line1.trim() ? bannerText : null,
        subtitle_lines: subLines,
        bgm_track_id: form.bgm_track_id,
        bgm_second_half_track_id: form.bgm_second_half_track_id,
        bgm_switch_ratio: form.bgm_switch_ratio,
        enable_health_gate: form.enable_health_gate,
        include_clean_pack: form.include_clean_pack,
      }),
    });
    ElMessage.success(`已成功合成 ${result.value.generated_count} 条 1080p 混剪成片！`);
  } catch (err: any) {
    ElMessage.error(err?.detail || "混剪合成失败");
  } finally {
    running.value = false;
  }
}

onMounted(() => loadInit());
defineExpose({ reload: onContextChange });
</script>

<style scoped>
.head-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
}
.field-label {
  font-size: 12px;
  color: #475569;
  margin-bottom: 4px;
  font-weight: 500;
}
.plan-banner {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  padding: 9px 12px;
  background: #eff6ff;
  border: 1px solid #bfdbfe;
  border-radius: 8px;
  font-size: 13px;
}
.bucket-box {
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #f8fafc;
  padding: 10px;
  min-height: 90px;
}
.bucket-head {
  font-size: 12px;
  font-weight: 700;
  color: #1e40af;
  margin-bottom: 6px;
}
.bucket-item {
  display: flex;
  justify-content: space-between;
  font-size: 12px;
  padding: 3px 0;
  border-bottom: 1px dashed #e2e8f0;
  color: #334155;
}
.dur-tag {
  color: #64748b;
  font-variant-numeric: tabular-nums;
}
.dl-link {
  margin-left: 8px;
  color: #2563eb;
  font-size: 12px;
  text-decoration: none;
}
</style>
