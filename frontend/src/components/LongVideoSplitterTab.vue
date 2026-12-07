<template>
  <div class="splitter-wrap">
    <!-- 顶部：选择长视频并按 15 秒切段 -->
    <el-card shadow="never" style="margin-bottom: 14px">
      <template #header>
        <div class="head-row">
          <div>
            <strong>长视频自动拆段 &amp; 画面/BGM 三轨自选混剪台</strong>
            <span class="sub-hint">把多片段混剪长视频默认按 15 秒切段，点击任一短片即可分离画面与音频/BGM，自由标 A–G 或预留再混剪</span>
          </div>
          <el-button size="small" @click="loadLongVideos">刷新素材列表</el-button>
        </div>
      </template>

      <el-row :gutter="12" align="middle">
        <el-col :span="10">
          <div class="field-label">选择源长视频（自动继承产品名与父子血缘）</div>
          <el-select
            v-model="selectedSourceId"
            filterable
            placeholder="选择已上传 / 下载的混剪长视频"
            style="width: 100%"
            @change="onSourceChange"
          >
            <el-option
              v-for="a in sourceVideos"
              :key="a.id"
              :label="`#${a.id} [${a.product_name || '未标品'}] ${a.title} (${a.duration_sec ?? '?'}s)`"
              :value="a.id"
            />
          </el-select>
        </el-col>
        <el-col :span="4">
          <div class="field-label">单段时长（秒）</div>
          <el-input-number v-model="splitForm.segment_sec" :min="5" :max="60" :step="1" style="width: 100%" />
        </el-col>
        <el-col :span="5">
          <div class="field-label">切段策略</div>
          <el-select v-model="splitForm.mode" style="width: 100%">
            <el-option label="按 15 秒等分切段（默认）" value="fixed" />
            <el-option label="镜头转场贴近 15 秒自动切" value="scene" />
          </el-select>
        </el-col>
        <el-col :span="5" style="padding-top: 20px">
          <el-button
            type="primary"
            style="width: 100%"
            :loading="splitting"
            :disabled="!selectedSourceId"
            @click="runAutoSplit"
          >
            {{ clips.length ? "重新按当前秒数拆段" : "一键自动拆成短片" }}
          </el-button>
        </el-col>
      </el-row>

      <el-progress
        v-if="splitting"
        :percentage="splitProgress"
        :indeterminate="true"
        :duration="2"
        status="warning"
        style="margin-top: 12px"
      >
        <span style="font-size: 12px; color: #b45309">正在用 FFmpeg 自动按 {{ splitForm.segment_sec }} 秒拆段并入库，请稍候...</span>
      </el-progress>
    </el-card>

    <!-- 中部：拆分后的短片卡片池（悬浮预览 + 点击分离画面/BGM + 标 A-G / 预留） -->
    <el-card shadow="never" style="margin-bottom: 14px">
      <template #header>
        <div class="head-row">
          <div>
            <strong>可拼接短片池（共 {{ clips.length }} 段）</strong>
            <el-tag v-if="selectedClipsOrdered.length" type="success" size="small" style="margin-left: 8px">
              已选入混剪：{{ selectedClipsOrdered.length }} 段（约 {{ totalSelectedSec.toFixed(1) }}s）
            </el-tag>
            <el-tag v-if="reservedCount > 0" type="warning" size="small" style="margin-left: 6px">
              预留保留：{{ reservedCount }} 段
            </el-tag>
          </div>
          <div style="display: flex; gap: 8px">
            <el-button size="small" @click="autoAssignAG" :disabled="!clips.length">前 7 段自动标 A–G</el-button>
            <el-button size="small" @click="clearSlots" :disabled="!clips.length">全部设为预留</el-button>
          </div>
        </div>
      </template>

      <el-empty v-if="!clips.length" description="请先在上方选择一条长视频并点击「一键自动拆成短片」（若该视频曾拆过，选完会自动带出）" />

      <div v-else class="clip-grid">
        <div
          v-for="clip in clips"
          :key="clip.id"
          class="clip-card"
          :class="{
            'is-selected': isActiveSlot(clipState[clip.id]?.slot),
            'is-reserved': clipState[clip.id]?.slot === 'reserve',
          }"
          @mouseenter="onClipHoverAsset(clip, $event)"
          @mouseleave="scheduleClipHide"
        >
          <div class="clip-top">
            <el-tag
              size="small"
              effect="dark"
              :type="isActiveSlot(clipState[clip.id]?.slot) ? 'primary' : clipState[clip.id]?.slot === 'reserve' ? 'warning' : 'info'"
            >
              {{ slotDisplay(clipState[clip.id]?.slot) }}
            </el-tag>
            <span class="clip-time">
              {{ clip.start_sec ?? 0 }}s–{{ clip.end_sec ?? clip.duration_sec }}s · {{ clip.duration_sec ?? "?" }}s
            </span>
          </div>

          <div class="clip-title" :title="clip.title">{{ clip.title }}</div>
          <div class="clip-meta">
            产品：{{ clip.product_name || "未标品" }} · #{{ clip.id }}
          </div>

          <div class="clip-controls">
            <el-select v-model="clipState[clip.id].slot" size="small" style="width: 105px">
              <el-option v-for="s in SLOT_OPTIONS" :key="s.value" :label="s.label" :value="s.value" />
            </el-select>
            <el-select v-model="clipState[clip.id].audio_mode" size="small" style="width: 105px">
              <el-option label="保留原声" value="keep" />
              <el-option label="仅用纯画面" value="mute" />
            </el-select>
          </div>

          <div class="clip-actions">
            <el-button size="small" type="primary" plain style="flex: 1" @click="openAvSeparator(clip)">
              点击分离画面 / BGM
            </el-button>
            <a v-if="clip.download_url" :href="clip.download_url" download class="dl-link">下载</a>
          </div>
        </div>
      </div>
    </el-card>

    <!-- 底部：A-G 组装混剪控制台 -->
    <el-card shadow="never">
      <template #header>
        <div class="head-row">
          <strong>混剪组装输出（仅拼 A–G 已选片段，预留片段留在池中待下次选用）</strong>
          <el-tag v-if="chosenBgm.object_key" type="success" size="small" closable @close="clearChosenBgm">
            已选分离 BGM：{{ chosenBgm.label }}
          </el-tag>
          <el-tag v-else type="info" size="small">未指定额外 BGM（可在上方点击短片分离并选取）</el-tag>
        </div>
      </template>

      <div v-if="selectedClipsOrdered.length" class="sequence-bar">
        <div v-for="(item, idx) in selectedClipsOrdered" :key="item.clip.id" class="seq-chip">
          <el-tag size="small" type="primary" effect="dark">{{ item.slot }}</el-tag>
          <span>短片#{{ item.clip.split_index || idx + 1 }} ({{ item.clip.duration_sec }}s)</span>
          <el-tag size="small" :type="item.audio_mode === 'mute' ? 'warning' : 'success'" effect="plain">
            {{ item.audio_mode === "mute" ? "纯画面" : "含原声" }}
          </el-tag>
        </div>
      </div>
      <div v-else class="empty-seq">当前未选入任何 A–G 片段，请在上方卡片中把要拼接的短片标记为 A–G。</div>

      <el-row :gutter="12" style="margin-top: 12px" align="bottom">
        <el-col :span="8">
          <div class="field-label">新混剪成片标题</div>
          <el-input v-model="composeForm.title" placeholder="例如：草本护膝贴-短片重组混剪版" />
        </el-col>
        <el-col :span="5">
          <div class="field-label">防查重滤镜</div>
          <el-select v-model="composeForm.color_filter" style="width: 100%">
            <el-option label="温和自然提亮 (warm_clean)" value="warm_clean" />
            <el-option label="冷调高清锐化 (cool_sharp)" value="cool_sharp" />
            <el-option label="高饱和广告风 (vivid_ad)" value="vivid_ad" />
            <el-option label="不加滤镜" value="none" />
          </el-select>
        </el-col>
        <el-col :span="5">
          <div class="field-label">BGM 音量 ({{ Math.round(composeForm.bgm_volume * 100) }}%)</div>
          <el-slider v-model="composeForm.bgm_volume" :min="0.05" :max="1" :step="0.05" />
        </el-col>
        <el-col :span="6">
          <el-button
            type="success"
            style="width: 100%"
            :loading="composing"
            :disabled="!selectedClipsOrdered.length"
            @click="submitCompose"
          >
            一键合成混剪成片 ({{ selectedClipsOrdered.length }}段 · {{ totalSelectedSec.toFixed(0) }}s)
          </el-button>
        </el-col>
      </el-row>

      <el-alert
        v-if="composedResult"
        type="success"
        :title="`混剪成片已生成入库：#${composedResult.id} ${composedResult.title}（${composedResult.duration_sec}s）`"
        show-icon
        :closable="false"
        style="margin-top: 12px"
      >
        <div style="display: flex; gap: 12px; align-items: center; margin-top: 6px">
          <el-button size="small" type="primary" @click="resultPreviewDialog = true">在线播放成片</el-button>
          <a :href="composedResult.download_url" download class="dl-link">直接本地下载 MP4</a>
        </div>
      </el-alert>
    </el-card>

    <!-- 点击短片弹出：画面与音频/BGM 分离选择器 -->
    <el-dialog
      v-model="avDialog"
      :title="activeClip ? `画面 / 音频 / BGM 分离器 · #${activeClip.id} ${activeClip.title}` : '画面 / BGM 分离器'"
      width="860px"
      @closed="activeAv = null; activeDemucs = null"
    >
      <div v-if="avLoading" style="padding: 24px 0">
        <el-progress :percentage="70" :indeterminate="true" :duration="2" />
        <p style="text-align: center; color: #64748b; font-size: 13px">正在分离纯画面与独立音轨...</p>
      </div>
      <div v-else-if="activeAv" class="av-grid">
        <!-- 左：纯画面无声视频 -->
        <div class="av-panel">
          <div class="av-panel-head">
            <strong>纯画面轨道（无声 MP4）</strong>
            <a :href="activeAv.video_download_url" download class="dl-link">下载纯画面</a>
          </div>
          <video :src="activeAv.video_url" controls muted style="width: 100%; max-height: 300px; background: #000; border-radius: 6px" />
          <div style="margin-top: 10px; display: flex; gap: 8px">
            <el-button
              size="small"
              type="warning"
              @click="activeClip && (clipState[activeClip.id].audio_mode = 'mute'); ElMessage.success('已设为【仅用纯画面】，混剪时自动静音原声')"
            >
              本段仅用纯画面（去原声）
            </el-button>
            <el-button
              size="small"
              @click="activeClip && (clipState[activeClip.id].audio_mode = 'keep'); ElMessage.success('已恢复【保留原声】')"
            >
              保留本段原声
            </el-button>
          </div>
        </div>

        <!-- 右：分离音轨 & 本机 GPU Demucs 人声/BGM 真分离 -->
        <div class="av-panel">
          <div class="av-panel-head">
            <strong>独立音轨 / BGM 选取</strong>
            <a v-if="activeAv.audio_download_url" :href="activeAv.audio_download_url" download class="dl-link">下载整段音频</a>
          </div>

          <div v-if="activeAv.has_audio && activeAv.audio_url" class="audio-block">
            <div class="audio-label">FFmpeg 秒级分离音频（整段音频）</div>
            <audio :src="activeAv.audio_url" controls style="width: 100%; height: 34px" />
            <div style="margin-top: 6px">
              <el-button
                size="small"
                type="success"
                plain
                @click="selectBgmForRemix(activeAv.audio_object_key, `短片#${activeClip?.split_index || activeClip?.id} 音频`)"
              >
                采用此音频作为混剪 BGM
              </el-button>
            </div>
          </div>
          <el-alert v-else type="info" title="该短片本身无音频轨" :closable="false" />

          <el-divider style="margin: 12px 0" />

          <div class="audio-label" style="display: flex; justify-content: space-between; align-items: center">
            <span><strong>本机 RTX 3060 免费深度分离（人声 / 纯 BGM）</strong></span>
            <el-button size="small" type="primary" :loading="demucsLoading" @click="runDemucsOnClip">
              Demucs 分离纯人声 + 纯 BGM
            </el-button>
          </div>

          <div v-if="activeDemucs" style="margin-top: 10px">
            <div class="audio-block" style="margin-bottom: 8px">
              <div class="audio-label">纯人声口播（{{ activeDemucs.provider }}）</div>
              <audio :src="activeDemucs.vocals_url" controls style="width: 100%; height: 32px" />
              <a :href="activeDemucs.vocals_download_url" download class="dl-link">下载纯人声 MP3</a>
            </div>
            <div class="audio-block">
              <div class="audio-label">纯 BGM 伴奏（已去口播人声）</div>
              <audio :src="activeDemucs.bgm_url" controls style="width: 100%; height: 32px" />
              <div style="margin-top: 6px; display: flex; gap: 10px; align-items: center">
                <el-button
                  size="small"
                  type="success"
                  @click="selectBgmForRemix(activeDemucs.bgm_object_key, `短片#${activeClip?.split_index || activeClip?.id} 纯BGM(Demucs)`)"
                >
                  设为本次混剪纯 BGM
                </el-button>
                <a :href="activeDemucs.bgm_download_url" download class="dl-link">下载纯 BGM</a>
              </div>
            </div>
          </div>
          <div v-else style="font-size: 12px; color: #64748b; margin-top: 6px">
            点击上方按钮可调用本机免费 GPU Demucs 把口播人声与背景音乐彻底拆成两条独立 MP3。
          </div>
        </div>
      </div>
    </el-dialog>

    <!-- 成片预览弹窗 -->
    <el-dialog v-model="resultPreviewDialog" title="新混剪成片预览" width="620px">
      <video
        v-if="composedResult?.preview_url"
        :src="composedResult.preview_url"
        controls
        style="width: 100%; max-height: 460px; background: #000"
      />
    </el-dialog>

    <!-- 悬浮视频预览浮窗 -->
    <Teleport to="body">
      <div
        v-if="clipHover.visible && clipHover.asset"
        class="hover-preview-card"
        :style="{ top: `${clipHover.top}px`, left: `${clipHover.left}px` }"
        @mouseenter="cancelClipHide"
        @mouseleave="scheduleClipHide"
      >
        <div class="hover-preview-title">{{ clipHover.asset.title }}</div>
        <video
          v-if="clipHover.url"
          :key="clipHover.url"
          :src="clipHover.url"
          autoplay
          muted
          loop
          playsinline
          controls
          class="hover-preview-video"
        />
        <div v-else class="hover-preview-loading">加载预览中...</div>
      </div>
    </Teleport>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from "vue";
import { ElMessage } from "element-plus";
import { apiRequest } from "../api/client";
import { useAssetHoverPreview } from "../composables/useAssetHoverPreview";

const SLOT_OPTIONS = [
  { label: "A 槽位", value: "A" },
  { label: "B 槽位", value: "B" },
  { label: "C 槽位", value: "C" },
  { label: "D 槽位", value: "D" },
  { label: "E 槽位", value: "E" },
  { label: "F 槽位", value: "F" },
  { label: "G 槽位", value: "G" },
  { label: "预留（暂不拼）", value: "reserve" },
  { label: "跳过", value: "skip" },
];
const ACTIVE_SLOTS = ["A", "B", "C", "D", "E", "F", "G"];

const sourceVideos = ref<any[]>([]);
const selectedSourceId = ref<number | null>(null);
const splitForm = reactive({
  segment_sec: 15,
  mode: "fixed" as "fixed" | "scene",
});
const splitting = ref(false);
const splitProgress = ref(40);
const clips = ref<any[]>([]);
const clipState = reactive<Record<number, { slot: string; audio_mode: "keep" | "mute" }>>({});

const chosenBgm = reactive<{ object_key: string | null; label: string }>({
  object_key: null,
  label: "",
});
const composeForm = reactive({
  title: "",
  color_filter: "warm_clean" as "none" | "warm_clean" | "cool_sharp" | "vivid_ad",
  bgm_volume: 0.25,
});
const composing = ref(false);
const composedResult = ref<any | null>(null);
const resultPreviewDialog = ref(false);

const avDialog = ref(false);
const avLoading = ref(false);
const activeClip = ref<any | null>(null);
const activeAv = ref<any | null>(null);
const demucsLoading = ref(false);
const activeDemucs = ref<any | null>(null);

const {
  hover: clipHover,
  onHoverAsset: onClipHoverAsset,
  scheduleHide: scheduleClipHide,
  cancelHide: cancelClipHide,
} = useAssetHoverPreview("right");

function isActiveSlot(slot?: string): boolean {
  return !!slot && ACTIVE_SLOTS.includes(slot);
}

function slotDisplay(slot?: string): string {
  if (!slot || slot === "reserve") return "预留";
  if (slot === "skip") return "跳过";
  return `${slot} 槽位`;
}

function initClipStates(list: any[]) {
  for (const c of list) {
    if (!clipState[c.id]) {
      clipState[c.id] = {
        slot: ACTIVE_SLOTS.includes(c.default_slot) ? c.default_slot : "reserve",
        audio_mode: "keep",
      };
    }
  }
}

const selectedClipsOrdered = computed(() => {
  const arr = clips.value
    .map((clip) => ({
      clip,
      slot: clipState[clip.id]?.slot || "reserve",
      audio_mode: clipState[clip.id]?.audio_mode || "keep",
    }))
    .filter((x) => isActiveSlot(x.slot));
  arr.sort((a, b) => ACTIVE_SLOTS.indexOf(a.slot) - ACTIVE_SLOTS.indexOf(b.slot));
  return arr;
});

const reservedCount = computed(() => {
  return clips.value.filter((c) => (clipState[c.id]?.slot || "reserve") === "reserve").length;
});

const totalSelectedSec = computed(() => {
  return selectedClipsOrdered.value.reduce((acc, it) => acc + Number(it.clip.duration_sec || 0), 0);
});

async function loadLongVideos() {
  const res = await apiRequest<{ items: any[] }>("/assets?page_size=100");
  // Show uploaded/external/finished videos first (exclude already-split short children)
  sourceVideos.value = (res.items || []).filter((a) => !a.tags?.split_index);
}

async function onSourceChange() {
  if (!selectedSourceId.value) return;
  const src = sourceVideos.value.find((x) => x.id === selectedSourceId.value);
  if (src) {
    composeForm.title = `${src.product_name ? `[${src.product_name}] ` : ""}${src.title.slice(0, 24)}-重组混剪`;
  }
  const existing = await apiRequest<any[]>(`/media/split-clips/${selectedSourceId.value}`);
  clips.value = existing;
  initClipStates(existing);
}

async function runAutoSplit() {
  if (!selectedSourceId.value) return;
  splitting.value = true;
  try {
    const res = await apiRequest<any>("/media/auto-split-long-video", {
      method: "POST",
      body: JSON.stringify({
        source_asset_id: selectedSourceId.value,
        segment_sec: splitForm.segment_sec,
        mode: splitForm.mode,
      }),
    });
    clips.value = res.clips || [];
    initClipStates(clips.value);
    ElMessage.success(`已自动拆出 ${res.clip_count} 个短片（按 ${res.segment_sec}s/段）`);
  } catch (err: any) {
    ElMessage.error(err?.detail || "长视频拆段失败");
  } finally {
    splitting.value = false;
  }
}

function autoAssignAG() {
  clips.value.forEach((c, idx) => {
    clipState[c.id].slot = idx < 7 ? ACTIVE_SLOTS[idx] : "reserve";
  });
}

function clearSlots() {
  clips.value.forEach((c) => {
    clipState[c.id].slot = "reserve";
  });
}

async function openAvSeparator(clip: any) {
  activeClip.value = clip;
  activeAv.value = null;
  activeDemucs.value = null;
  avDialog.value = true;
  avLoading.value = true;
  try {
    activeAv.value = await apiRequest<any>("/media/quick-separate-av", {
      method: "POST",
      body: JSON.stringify({ asset_id: clip.id }),
    });
  } catch (err: any) {
    ElMessage.error(err?.detail || "画面/音频分离失败");
  } finally {
    avLoading.value = false;
  }
}

async function runDemucsOnClip() {
  if (!activeClip.value) return;
  demucsLoading.value = true;
  try {
    activeDemucs.value = await apiRequest<any>("/media/separate-tracks", {
      method: "POST",
      body: JSON.stringify({ asset_id: activeClip.value.id }),
    });
    ElMessage.success(`已完成纯人声 + 纯 BGM 分离（${activeDemucs.value.elapsed_sec}s）`);
  } catch (err: any) {
    ElMessage.error(err?.detail || "Demucs 分离失败（请确认已执行 RTX 3060 权重安装脚本）");
  } finally {
    demucsLoading.value = false;
  }
}

function selectBgmForRemix(objKey: string | null, label: string) {
  if (!objKey) return;
  chosenBgm.object_key = objKey;
  chosenBgm.label = label;
  ElMessage.success(`已选用「${label}」作为本次混剪 BGM`);
}

function clearChosenBgm() {
  chosenBgm.object_key = null;
  chosenBgm.label = "";
}

async function submitCompose() {
  if (!selectedClipsOrdered.value.length) return;
  composing.value = true;
  try {
    composedResult.value = await apiRequest<any>("/media/clip-remix-compose", {
      method: "POST",
      body: JSON.stringify({
        title: composeForm.title.trim() || "长片拆解重组混剪",
        items: selectedClipsOrdered.value.map((x) => ({
          asset_id: x.clip.id,
          slot: x.slot,
          audio_mode: x.audio_mode,
        })),
        bgm_object_key: chosenBgm.object_key,
        bgm_volume: composeForm.bgm_volume,
        color_filter: composeForm.color_filter,
      }),
    });
    ElMessage.success(`混剪成片已合成入库：#${composedResult.value.id}`);
  } catch (err: any) {
    ElMessage.error(err?.detail || "混剪合成失败");
  } finally {
    composing.value = false;
  }
}

onMounted(() => loadLongVideos());
defineExpose({ reload: loadLongVideos });
</script>

<style scoped>
.head-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}
.sub-hint {
  margin-left: 10px;
  font-size: 12px;
  color: #64748b;
  font-weight: 400;
}
.field-label {
  font-size: 12px;
  color: #475569;
  margin-bottom: 4px;
}
.clip-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(250px, 1fr));
  gap: 12px;
}
.clip-card {
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  padding: 12px;
  background: #ffffff;
  transition: border-color 0.2s, box-shadow 0.2s;
}
.clip-card:hover {
  border-color: #60a5fa;
  box-shadow: 0 4px 12px rgba(37, 99, 235, 0.08);
}
.clip-card.is-selected {
  border-color: #2563eb;
  background: #f8fbff;
}
.clip-card.is-reserved {
  border-style: dashed;
  border-color: #f59e0b;
  background: #fffdf7;
}
.clip-top {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 6px;
}
.clip-time {
  font-size: 12px;
  color: #64748b;
}
.clip-title {
  font-size: 13px;
  font-weight: 600;
  color: #1e293b;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.clip-meta {
  font-size: 12px;
  color: #64748b;
  margin: 4px 0 8px;
}
.clip-controls {
  display: flex;
  gap: 6px;
  margin-bottom: 8px;
}
.clip-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}
.dl-link {
  font-size: 12px;
  color: #2563eb;
  text-decoration: none;
}
.dl-link:hover {
  text-decoration: underline;
}
.sequence-bar {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  padding: 10px;
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
}
.seq-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  background: #fff;
  border: 1px solid #cbd5e1;
  border-radius: 6px;
  padding: 4px 8px;
  font-size: 12px;
}
.empty-seq {
  font-size: 13px;
  color: #94a3b8;
  padding: 10px;
  background: #f8fafc;
  border-radius: 6px;
}
.av-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 16px;
}
.av-panel {
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  padding: 12px;
  background: #f8fafc;
}
.av-panel-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 8px;
  font-size: 13px;
}
.audio-block {
  background: #fff;
  border: 1px solid #e2e8f0;
  border-radius: 6px;
  padding: 8px 10px;
}
.audio-label {
  font-size: 12px;
  color: #475569;
  margin-bottom: 6px;
}
.hover-preview-card {
  position: fixed;
  z-index: 9999;
  width: 280px;
  background: #0f172a;
  color: #f8fafc;
  border-radius: 10px;
  padding: 10px;
  box-shadow: 0 12px 32px rgba(15, 23, 42, 0.35);
}
.hover-preview-title {
  font-size: 12px;
  font-weight: 600;
  margin-bottom: 6px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.hover-preview-video {
  width: 100%;
  max-height: 220px;
  border-radius: 6px;
  background: #000;
}
.hover-preview-loading {
  height: 120px;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 12px;
  color: #94a3b8;
}
</style>
