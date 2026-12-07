<template>
  <div>
    <el-alert
      type="primary"
      show-icon
      :closable="false"
      title="产线 B：数字人口播批产（单次勾选 1–5 个数字人 · 声音克隆去气口停顿 · 自动/手调穿插产品/痛点双空镜 · 一键 ZIP 打包下载）"
      description="支持「共用 1 份总文案 + 同音轨批量出不同画面」或「分别填多份独立文案」；超 80 秒（1分20秒）黄色强提醒但允许生成；穿插空镜自动隔离仅读公共产品空镜 + 本人私有痛点空镜。"
      style="margin-bottom: 14px"
    />

    <!-- 1. 数字人底板与克隆音色库（前期全员可上传共用） -->
    <el-card shadow="never" style="margin-bottom: 14px">
      <template #header>
        <div class="head-row">
          <strong>数字人底板形象（{{ avatarProfiles.length }} 个） &amp; 克隆音色样本（{{ voiceProfiles.length }} 个）</strong>
          <div style="display: flex; gap: 8px">
            <el-button size="small" type="primary" plain @click="openProfileUpload('avatar_video')">+ 上传数字人底板 MP4</el-button>
            <el-button size="small" type="success" plain @click="openProfileUpload('voice_sample')">+ 上传克隆音色样本</el-button>
            <el-button size="small" @click="loadInit">刷新</el-button>
          </div>
        </div>
      </template>

      <div v-if="avatarProfiles.length" class="avatar-grid">
        <div
          v-for="av in avatarProfiles"
          :key="av.id"
          class="avatar-card"
          :class="{ selected: form.avatar_profile_ids.includes(av.id) }"
          @click="toggleAvatar(av.id)"
        >
          <div class="head-row">
            <strong>{{ av.name }}</strong>
            <el-tag size="small" :type="form.avatar_profile_ids.includes(av.id) ? 'primary' : 'info'">
              {{ form.avatar_profile_ids.includes(av.id) ? "已勾选" : "点击选" }}
            </el-tag>
          </div>
          <div style="font-size: 12px; color: #64748b; margin: 4px 0">
            {{ av.gender || "通用" }} · {{ av.style_tag || "口播底板" }} · {{ av.duration_sec ? `${av.duration_sec}s` : "-" }}
          </div>
          <div style="display: flex; gap: 8px">
            <el-button link type="primary" size="small" @click.stop="previewUrl = av.preview_url; previewDialog = true">预览底板</el-button>
            <el-button link type="danger" size="small" @click.stop="deleteProfile(av.id)">删</el-button>
          </div>
        </div>
      </div>
      <el-empty v-else description="暂无数字人底板，请先点击右上角上传（所有剪辑共用）" :image-size="56" />
    </el-card>

    <!-- 2. 批量生成参数配置 -->
    <el-card shadow="never" style="margin-bottom: 14px">
      <template #header>
        <div class="head-row">
          <strong>批量口播队列配置（已选 {{ form.avatar_profile_ids.length }} / 5 个数字人）</strong>
          <el-tag v-if="estDuration > 80" type="warning" effect="dark" size="small">
            ⚠ 预估时长 {{ estDuration }}s 已超 80 秒（1分20秒），建议精简节奏（仍允许生成）
          </el-tag>
          <el-tag v-else type="success" size="small">预估口播时长：约 {{ estDuration }}s</el-tag>
        </div>
      </template>

      <el-form :model="form" label-width="115px" size="small">
        <el-row :gutter="12">
          <el-col :span="6">
            <el-form-item label="锁定派单运营" required>
              <el-select v-model="form.operator_id" placeholder="归入对应运营池" style="width: 100%" @change="loadOverlays">
                <el-option v-for="op in operators" :key="op.id" :label="op.display_name" :value="op.id" />
              </el-select>
            </el-form-item>
          </el-col>
          <el-col :span="6">
            <el-form-item label="所属产品名" required>
              <el-input v-model="form.product_name" placeholder="如：冰冰瘦" @change="loadOverlays" />
            </el-form-item>
          </el-col>
          <el-col :span="6">
            <el-form-item label="克隆音色样本">
              <el-select v-model="form.voice_profile_id" clearable placeholder="默认普通话口播音色" style="width: 100%">
                <el-option v-for="v in voiceProfiles" :key="v.id" :label="v.name" :value="v.id" />
              </el-select>
            </el-form-item>
          </el-col>
          <el-col :span="6">
            <el-form-item label="默认语速/气口">
              <div style="display: flex; align-items: center; gap: 8px">
                <el-input-number v-model="form.speech_rate" :min="0.8" :max="1.4" :step="0.04" style="width: 105px" />
                <el-checkbox v-model="form.trim_breath_pauses">去气口停顿</el-checkbox>
              </div>
            </el-form-item>
          </el-col>
        </el-row>

        <el-form-item label="文案输入模式">
          <el-radio-group v-model="form.text_mode">
            <el-radio-button value="shared">共用 1 份总文案（同音轨批量出不同画面）</el-radio-button>
            <el-radio-button value="per_avatar">分别填写 {{ form.avatar_profile_ids.length || 1 }} 份独立文案</el-radio-button>
          </el-radio-group>
        </el-form-item>

        <el-form-item v-if="form.text_mode === 'shared'" label="口播总文案" required>
          <el-input
            v-model="form.shared_script_text"
            type="textarea"
            :rows="4"
            placeholder="输入完整口播文案（一般控制在 1 分钟左右 / ≤ 80 秒），系统将自动去除气口间隔并匹配空镜"
          />
        </el-form-item>

        <template v-else>
          <el-form-item
            v-for="(aid, idx) in form.avatar_profile_ids"
            :key="aid"
            :label="`数字人#${idx + 1} 文案`"
            required
          >
            <el-input
              v-model="form.per_avatar_scripts[idx]"
              type="textarea"
              :rows="2"
              :placeholder="`为「${avatarNameById(aid)}」填写独立口播文案`"
            />
          </el-form-item>
        </template>

        <!-- 双空镜穿插模式（选项 A 自动按文案匹配产品/痛点空镜 + 选项 B 时间轴手调） -->
        <el-row :gutter="12">
          <el-col :span="10">
            <el-form-item label="双空镜穿插">
              <el-radio-group v-model="form.broll_mode">
                <el-radio-button value="auto">选项A：按文案自动穿插</el-radio-button>
                <el-radio-button value="manual">选项B：时间轴手动微调</el-radio-button>
                <el-radio-button value="none">不插空镜</el-radio-button>
              </el-radio-group>
            </el-form-item>
          </el-col>
          <el-col :span="7">
            <el-form-item label="每段空镜时长">
              <el-slider v-model="form.broll_clip_duration_sec" :min="3" :max="5" :step="0.5" :format-tooltip="(v: number) => `${v} 秒`" />
            </el-form-item>
          </el-col>
          <el-col :span="7">
            <el-button size="small" type="primary" plain :loading="previewingPlan" @click="previewBrollPlan">
              预览空镜穿插时间轴（可转手调）
            </el-button>
          </el-col>
        </el-row>

        <!-- 手动时间轴微调列表（选项 B） -->
        <div v-if="form.broll_mode === 'manual'" class="slot-box">
          <div class="head-row" style="margin-bottom: 6px">
            <span style="font-size: 12px; color: #334155">手动微调插入点（声音不断作画外音；产品用公共产品空镜、痛点用个人私有痛点空镜）</span>
            <el-button size="small" plain @click="addManualSlot">+ 添加插入点</el-button>
          </div>
          <div v-for="(s, idx) in form.manual_broll_slots" :key="idx" class="slot-row">
            <span>起点(s)</span>
            <el-input-number v-model="s.start_sec" :min="0" :max="180" :step="0.5" style="width: 95px" />
            <span>时长(3-5s)</span>
            <el-input-number v-model="s.duration_sec" :min="1" :max="5" :step="0.5" style="width: 90px" />
            <el-select v-model="s.broll_clip_id" placeholder="选择产品/痛点空镜" style="flex: 1">
              <el-option-group label="公共产品空镜库">
                <el-option v-for="b in availProductBrolls" :key="b.id" :label="`[产品] ${b.title}`" :value="b.id" />
              </el-option-group>
              <el-option-group label="我的私有痛点空镜库">
                <el-option v-for="b in availPainBrolls" :key="b.id" :label="`[痛点] ${b.title}`" :value="b.id" />
              </el-option-group>
            </el-select>
            <el-button link type="danger" @click="form.manual_broll_slots.splice(idx, 1)">删</el-button>
          </div>
        </div>

        <div v-else-if="plannedSlots.length" class="slot-box">
          <div style="font-size: 12px; color: #475569; margin-bottom: 4px">
            已按文案自动规划 {{ plannedSlots.length }} 处空镜穿插（点此<el-button link type="primary" size="small" @click="adoptPlanToManual">转为手动微调</el-button>）：
          </div>
          <el-tag v-for="(s, i) in plannedSlots" :key="i" size="small" :type="s.kind === 'product' ? 'primary' : 'warning'" style="margin: 2px 6px 2px 0">
            {{ s.start_sec }}s–{{ s.end_sec }}s [{{ s.kind === "product" ? "产品空镜" : "痛点空镜" }}] {{ s.title }}
          </el-tag>
        </div>

        <!-- 顶部大字报 & 前后分段 BGM -->
        <el-row :gutter="12" style="margin-top: 10px">
          <el-col :span="8">
            <el-form-item label="顶部大字报">
              <el-input v-model="bannerText.line1" placeholder="大字报主标题（留空则不加）" />
            </el-form-item>
          </el-col>
          <el-col :span="8">
            <el-form-item label="前半段 BGM">
              <el-select v-model="form.bgm_track_id" clearable filterable placeholder="可选前半段 BGM" style="width: 100%">
                <el-option v-for="b in bgmTracks" :key="b.id" :label="`[${b.category}] ${b.title}`" :value="b.id" />
              </el-select>
            </el-form-item>
          </el-col>
          <el-col :span="8">
            <el-form-item label="后半段换 BGM">
              <el-select v-model="form.bgm_second_half_track_id" clearable filterable placeholder="可选后半段强节奏 BGM" style="width: 100%">
                <el-option v-for="b in bgmTracks" :key="b.id" :label="`[${b.category}] ${b.title}`" :value="b.id" />
              </el-select>
            </el-form-item>
          </el-col>
        </el-row>

        <div style="display: flex; justify-content: flex-end; gap: 10px">
          <el-button
            type="success"
            :loading="generating"
            :disabled="!form.operator_id || !form.product_name.trim() || form.avatar_profile_ids.length === 0"
            @click="runBatchGenerate"
          >
            一键批量生成 {{ form.avatar_profile_ids.length }} 条 1080p 数字人口播
          </el-button>
        </div>
      </el-form>
    </el-card>

    <!-- 3. 批量产出结果 + 勾选一键 ZIP 打包下载 -->
    <el-card v-if="result" shadow="never">
      <template #header>
        <div class="head-row">
          <strong>批量产出结果（共 {{ result.generated_count }} 条 · 归入运营池：{{ result.operator_name }}）</strong>
          <el-button
            type="primary"
            size="small"
            :disabled="selectedOutputIds.length === 0"
            :loading="zipping"
            @click="downloadSelectedZip"
          >
            一键 ZIP 批量打包下载（已勾选 {{ selectedOutputIds.length }} 条）
          </el-button>
        </div>
      </template>

      <el-alert
        v-for="(w, wi) in result.warnings || []"
        :key="wi"
        type="warning"
        :title="w"
        show-icon
        :closable="false"
        style="margin-bottom: 8px"
      />

      <el-table :data="result.outputs" size="small" stripe @selection-change="onSelectOutputs">
        <el-table-column type="selection" width="44" />
        <el-table-column prop="avatar_name" label="数字人" width="120" />
        <el-table-column prop="filename" label="文件名" min-width="220" />
        <el-table-column label="时长 / 提醒" width="130">
          <template #default="{ row }">
            {{ row.duration_sec }}s
            <el-tag v-if="row.exceeds_80s_warning" size="small" type="warning" style="margin-left: 4px">超80s</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="穿插空镜数" width="95">
          <template #default="{ row }">{{ row.broll_slots?.length || 0 }} 段</template>
        </el-table-column>
        <el-table-column label="操作" width="240">
          <template #default="{ row }">
            <el-button link type="primary" size="small" @click="previewUrl = row.preview_url; previewDialog = true">播放</el-button>
            <a :href="row.download_url" download class="dl-link">下载成片</a>
            <a v-if="row.clean_pack_download_url" :href="row.clean_pack_download_url" download class="dl-link" style="color: #059669">
              剪映干净包
            </a>
          </template>
        </el-table-column>
      </el-table>
    </el-card>

    <!-- 上传数字人底板 / 克隆音色弹窗 -->
    <el-dialog v-model="profileDialog" :title="uploadKind === 'avatar_video' ? '上传数字人底板视频 (MP4)' : '上传克隆音色样本 (WAV/MP3)'" width="460px">
      <el-form :model="profileForm" label-width="90px" size="small">
        <el-form-item label="名称" required><el-input v-model="profileForm.name" placeholder="如：知性女主播-小雅" /></el-form-item>
        <el-form-item label="性别/风格">
          <div style="display: flex; gap: 8px">
            <el-input v-model="profileForm.gender" placeholder="女/男" style="width: 100px" />
            <el-input v-model="profileForm.style_tag" placeholder="亲和居家 / 专家科普" style="flex: 1" />
          </div>
        </el-form-item>
        <el-form-item label="选择文件" required>
          <input type="file" :accept="uploadKind === 'avatar_video' ? 'video/*' : 'audio/*'" @change="onSelectProfileFile" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="profileDialog = false">取消</el-button>
        <el-button type="primary" :loading="uploadingProfile" @click="submitProfile">上传入共用库</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="previewDialog" title="在线预览" width="580px" @closed="previewUrl = ''">
      <video v-if="previewUrl" :src="previewUrl" controls style="width: 100%; max-height: 460px; background: #000" />
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from "vue";
import { ElMessage } from "element-plus";
import { apiRequest } from "../api/client";

const operators = ref<any[]>([]);
const avatarProfiles = ref<any[]>([]);
const voiceProfiles = ref<any[]>([]);
const bgmTracks = ref<any[]>([]);
const overlays = ref<any | null>(null);

const availProductBrolls = ref<any[]>([]);
const availPainBrolls = ref<any[]>([]);
const plannedSlots = ref<any[]>([]);

const form = reactive({
  operator_id: null as number | null,
  product_name: "",
  avatar_profile_ids: [] as number[],
  voice_profile_id: null as number | null,
  text_mode: "shared" as "shared" | "per_avatar",
  shared_script_text: "",
  per_avatar_scripts: [] as string[],
  speech_rate: 1.08,
  trim_breath_pauses: true,
  broll_mode: "auto" as "auto" | "manual" | "none",
  broll_clip_duration_sec: 4.0,
  manual_broll_slots: [] as { start_sec: number; duration_sec: number; broll_clip_id: number | null; kind: "product" | "pain" }[],
  bgm_track_id: null as number | null,
  bgm_second_half_track_id: null as number | null,
  bgm_switch_ratio: 0.5,
});

const bannerText = reactive({ badge: "正品保障", line1: "", line2: "拍一发三 厂家直发" });

const previewingPlan = ref(false);
const generating = ref(false);
const zipping = ref(false);
const result = ref<any | null>(null);
const selectedOutputIds = ref<number[]>([]);

const profileDialog = ref(false);
const uploadKind = ref<"avatar_video" | "voice_sample">("avatar_video");
const uploadingProfile = ref(false);
const profileFile = ref<File | null>(null);
const profileForm = reactive({ name: "", gender: "女", style_tag: "" });

const previewDialog = ref(false);
const previewUrl = ref("");

const estDuration = computed(() => {
  const txt =
    form.text_mode === "shared"
      ? form.shared_script_text
      : form.per_avatar_scripts.reduce((a, b) => (a.length >= (b || "").length ? a : b || ""), "");
  const chars = (txt || "").replace(/\s+/g, "").length;
  if (!chars) return 0;
  return Math.round((chars / (4.3 * form.speech_rate)) * 10) / 10;
});

function avatarNameById(id: number): string {
  return avatarProfiles.value.find((a) => a.id === id)?.name || `#${id}`;
}

function toggleAvatar(id: number) {
  const idx = form.avatar_profile_ids.indexOf(id);
  if (idx >= 0) {
    form.avatar_profile_ids.splice(idx, 1);
  } else {
    if (form.avatar_profile_ids.length >= 5) {
      ElMessage.warning("单次提交数字人上限为 5 条，请取消其他后再勾选");
      return;
    }
    form.avatar_profile_ids.push(id);
  }
}

async function loadInit() {
  const [ops, avs, vs, bgmRes] = await Promise.all([
    apiRequest<any[]>("/studio/operators"),
    apiRequest<any[]>("/studio/digital-human/profiles?profile_type=avatar_video"),
    apiRequest<any[]>("/studio/digital-human/profiles?profile_type=voice_sample"),
    apiRequest<{ items: any[] }>("/studio/bgm-categories"),
  ]);
  operators.value = ops || [];
  avatarProfiles.value = avs || [];
  voiceProfiles.value = vs || [];
  bgmTracks.value = bgmRes.items || [];
  if (!form.operator_id && ops.length) form.operator_id = ops[0].id;
}

async function loadOverlays() {
  if (!form.operator_id || !form.product_name.trim()) return;
  overlays.value = await apiRequest<any>(
    `/studio/product-overlays?operator_id=${form.operator_id}&product_name=${encodeURIComponent(form.product_name.trim())}`
  );
  if (!bannerText.line1 && overlays.value?.top_banner_text_presets?.[0]?.line1) {
    bannerText.line1 = overlays.value.top_banner_text_presets[0].line1;
  }
}

function openProfileUpload(kind: "avatar_video" | "voice_sample") {
  uploadKind.value = kind;
  profileForm.name = "";
  profileForm.style_tag = "";
  profileFile.value = null;
  profileDialog.value = true;
}

function onSelectProfileFile(e: Event) {
  profileFile.value = (e.target as HTMLInputElement).files?.[0] || null;
  if (profileFile.value && !profileForm.name) {
    profileForm.name = profileFile.value.name.replace(/\.[^/.]+$/, "");
  }
}

async function submitProfile() {
  if (!profileForm.name.trim() || !profileFile.value) {
    ElMessage.warning("请填写名称并选择文件");
    return;
  }
  uploadingProfile.value = true;
  try {
    const f = profileFile.value;
    const up = await apiRequest<any>("/studio/digital-human/profiles/upload-url", {
      method: "POST",
      body: JSON.stringify({
        profile_type: uploadKind.value,
        filename: f.name,
        content_type: f.type || (uploadKind.value === "avatar_video" ? "video/mp4" : "audio/wav"),
      }),
    });
    const put = await fetch(up.upload_url, { method: "PUT", headers: { "Content-Type": f.type || "application/octet-stream" }, body: f });
    if (!put.ok) throw new Error("上传文件失败");
    await apiRequest("/studio/digital-human/profiles", {
      method: "POST",
      body: JSON.stringify({
        name: profileForm.name.trim(),
        profile_type: uploadKind.value,
        object_key: up.object_key,
        gender: profileForm.gender,
        style_tag: profileForm.style_tag,
      }),
    });
    ElMessage.success("已上传至数字人/音色共用库");
    profileDialog.value = false;
    await loadInit();
  } catch (err: any) {
    ElMessage.error(err?.detail || err?.message || "上传失败");
  } finally {
    uploadingProfile.value = false;
  }
}

async function deleteProfile(id: number) {
  try {
    await apiRequest(`/studio/digital-human/profiles/${id}`, { method: "DELETE" });
    form.avatar_profile_ids = form.avatar_profile_ids.filter((x) => x !== id);
    ElMessage.success("已删除");
    await loadInit();
  } catch (err: any) {
    ElMessage.error(err?.detail || "删除失败");
  }
}

async function previewBrollPlan() {
  const txt = form.text_mode === "shared" ? form.shared_script_text : form.per_avatar_scripts[0] || "";
  if (!form.product_name.trim() || !txt.trim()) {
    ElMessage.warning("请先填写产品名和口播文案");
    return;
  }
  previewingPlan.value = true;
  try {
    const res = await apiRequest<any>("/studio/digital-human/preview-broll-plan", {
      method: "POST",
      body: JSON.stringify({
        product_name: form.product_name.trim(),
        script_text: txt,
        speech_rate: form.speech_rate,
        clip_duration_sec: form.broll_clip_duration_sec,
      }),
    });
    availProductBrolls.value = res.available_product_brolls || [];
    availPainBrolls.value = res.available_pain_brolls || [];
    plannedSlots.value = res.planned_slots || [];
    if (res.duration_warning) ElMessage.warning(res.duration_warning);
    else ElMessage.success(`已自动规划 ${plannedSlots.value.length} 处空镜插入点`);
  } catch (err: any) {
    ElMessage.error(err?.detail || "规划失败");
  } finally {
    previewingPlan.value = false;
  }
}

function adoptPlanToManual() {
  form.manual_broll_slots = plannedSlots.value.map((s) => ({
    start_sec: s.start_sec,
    duration_sec: s.duration_sec,
    broll_clip_id: s.broll_clip_id,
    kind: s.kind,
  }));
  form.broll_mode = "manual";
}

function addManualSlot() {
  const firstId = availProductBrolls.value[0]?.id || availPainBrolls.value[0]?.id || null;
  form.manual_broll_slots.push({ start_sec: 4, duration_sec: 4, broll_clip_id: firstId, kind: "product" });
}

async function runBatchGenerate() {
  generating.value = true;
  try {
    const payload = {
      operator_id: form.operator_id,
      product_name: form.product_name.trim(),
      avatar_profile_ids: form.avatar_profile_ids,
      voice_profile_id: form.voice_profile_id,
      text_mode: form.text_mode,
      shared_script_text: form.shared_script_text,
      per_avatar_scripts: form.per_avatar_scripts,
      speech_rate: form.speech_rate,
      trim_breath_pauses: form.trim_breath_pauses,
      broll_mode: form.broll_mode,
      broll_clip_duration_sec: form.broll_clip_duration_sec,
      manual_broll_slots: form.manual_broll_slots.filter((s) => s.broll_clip_id),
      bottom_compliance_png_key: overlays.value?.bottom_compliance_png_key || null,
      top_banner_mode: bannerText.line1.trim() ? "text" : "none",
      top_banner_text: bannerText.line1.trim() ? bannerText : null,
      bgm_track_id: form.bgm_track_id,
      bgm_second_half_track_id: form.bgm_second_half_track_id,
      bgm_switch_ratio: form.bgm_switch_ratio,
    };
    result.value = await apiRequest<any>("/studio/digital-human/batch-generate", {
      method: "POST",
      body: JSON.stringify(payload),
    });
    selectedOutputIds.value = (result.value.outputs || []).map((o: any) => o.id);
    ElMessage.success(`批量生成完成，共 ${result.value.generated_count} 条 1080p 数字人口播！`);
  } catch (err: any) {
    ElMessage.error(err?.detail || "批量生成失败");
  } finally {
    generating.value = false;
  }
}

function onSelectOutputs(rows: any[]) {
  selectedOutputIds.value = rows.map((r) => r.id);
}

async function downloadSelectedZip() {
  if (!selectedOutputIds.value.length) return;
  zipping.value = true;
  try {
    const res = await apiRequest<any>("/studio/digital-human/batch-download-zip", {
      method: "POST",
      body: JSON.stringify({
        asset_ids: selectedOutputIds.value,
        zip_name: `${form.product_name || "数字人"}_批量成片_${selectedOutputIds.value.length}条.zip`,
      }),
    });
    const a = document.createElement("a");
    a.href = res.zip_download_url;
    a.download = res.zip_filename;
    a.target = "_blank";
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    ElMessage.success(`已打包 ${res.file_count} 条成片，开始下载 ZIP`);
  } catch (err: any) {
    ElMessage.error(err?.detail || "打包下载失败");
  } finally {
    zipping.value = false;
  }
}

onMounted(() => loadInit());
defineExpose({ reload: loadInit });
</script>

<style scoped>
.head-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.avatar-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(210px, 1fr));
  gap: 10px;
}
.avatar-card {
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  padding: 10px 12px;
  cursor: pointer;
  background: #f8fafc;
  transition: border-color 150ms ease, background-color 150ms ease;
}
.avatar-card.selected {
  border-color: #2563eb;
  background: #eff6ff;
}
.slot-box {
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  padding: 10px 12px;
  margin-bottom: 10px;
}
.slot-row {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 6px;
}
.dl-link {
  color: #2563eb;
  font-size: 12px;
  text-decoration: none;
  margin-left: 8px;
}
.dl-link:hover {
  text-decoration: underline;
}
</style>
