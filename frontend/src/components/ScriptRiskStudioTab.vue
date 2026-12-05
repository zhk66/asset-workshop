<template>
  <el-row :gutter="16">
    <!-- 左列：脚本生成 + 风控改写 + 音轨/SRT + BGM 推荐 -->
    <el-col :span="15">
      <el-card shadow="never" style="margin-bottom: 14px">
        <template #header><span>脚本生成台（强制控制 1分40秒～3分钟 · 约 400–720 字）</span></template>
        <el-form :model="form" label-width="95px" size="small">
          <el-row :gutter="12">
            <el-col :span="12">
              <el-form-item label="脚本标题"><el-input v-model="form.title" placeholder="如：膝盖贴-痛点养护版" /></el-form-item>
            </el-col>
            <el-col :span="12">
              <el-form-item label="产品名称"><el-input v-model="form.product_name" placeholder="如：草本热敷贴" /></el-form-item>
            </el-col>
          </el-row>
          <el-row :gutter="12">
            <el-col :span="12">
              <el-form-item label="A–G 参考框架">
                <el-select v-model="form.framework_id" clearable style="width: 100%">
                  <el-option v-for="fw in frameworks" :key="fw.id" :label="`${fw.category} · ${fw.name}`" :value="fw.id" />
                </el-select>
              </el-form-item>
            </el-col>
            <el-col :span="12">
              <el-form-item label="目标时长(秒)">
                <el-slider v-model="form.target_duration_sec" :min="100" :max="180" show-input />
              </el-form-item>
            </el-col>
          </el-row>
          <el-form-item label="目标人群"><el-input v-model="form.target_audience" placeholder="如：中老年膝盖怕凉/久站人群" /></el-form-item>
          <el-form-item label="核心卖点"><el-input v-model="form.selling_points" type="textarea" rows="2" placeholder="输入核心卖点（可故意填“根治”“绝对有效”测试双层风控拦截）" /></el-form-item>
          <el-button type="primary" :loading="generating" @click="generateScript">生成脚本并自动风控改写</el-button>
        </el-form>
      </el-card>

      <el-card v-if="currentScript" shadow="never" style="margin-bottom: 14px">
        <template #header>
          <div class="head-row">
            <span>风控改写结果 · {{ currentScript.title }}（预计 {{ currentScript.estimated_duration_sec }}s）</span>
            <div>
              <el-button size="small" @click="recheckRisk">重跑风控</el-button>
              <el-button size="small" type="success" :loading="synthLoading" @click="synthesizeAudio">
                生成母音轨 + SRT 字幕切段
              </el-button>
            </div>
          </div>
        </template>

        <el-alert
          v-if="currentScript.risk_hits?.length"
          :title="`双层风控命中 ${currentScript.risk_hits.length} 处高风险违禁词，已自动合规改写`"
          type="warning"
          show-icon
          :closable="false"
          style="margin-bottom: 10px"
        >
          <div v-for="h in currentScript.risk_hits" :key="h.term" style="font-size: 12px">
            • <strong>{{ h.term }}</strong>（{{ h.category }}，历史拒审概率 {{ (h.reject_probability * 100).toFixed(1) }}%）→ {{ h.suggestion }}
          </div>
        </el-alert>

        <el-row :gutter="12">
          <el-col :span="12">
            <div class="sub-label">原稿（可手动编辑后再重跑风控）</div>
            <el-input v-model="currentScript.raw_text" type="textarea" :rows="8" />
          </el-col>
          <el-col :span="12">
            <div class="sub-label">合规改写稿（用于生成母音轨）</div>
            <el-input v-model="currentScript.rewritten_text" type="textarea" :rows="8" />
          </el-col>
        </el-row>

        <div v-if="audioResult" class="audio-result">
          <el-divider content-position="left">
            母音轨 &amp; SRT 字幕切段就绪（总长 {{ audioResult.total_duration_sec }}s · {{ audioResult.tts_provider_used || "TTS" }} · {{ audioResult.duration_within_guard ? "符合 100s–180s 规范" : "时长越界警告" }}）
          </el-divider>
          <div v-if="currentScript.tts_audio_url" class="audio-player-bar">
            <audio :src="currentScript.tts_audio_url" controls style="flex: 1; height: 36px" />
            <a v-if="currentScript.subtitle_srt_url" :href="currentScript.subtitle_srt_url" target="_blank" rel="noopener">
              下载 SRT 字幕
            </a>
          </div>
          <el-table :data="audioResult.audio_segments" size="small">
            <el-table-column prop="slot" label="槽位" width="70" />
            <el-table-column label="时间区间" width="130">
              <template #default="{ row }">{{ row.start_sec }}s - {{ row.end_sec }}s</template>
            </el-table-column>
            <el-table-column prop="duration_sec" label="时长(s)" width="80" />
            <el-table-column label="建议轨道" width="130">
              <template #default="{ row }">
                <el-tag size="small" :type="row.track_type === 'lipsync' ? 'primary' : 'info'">
                  {{ row.track_type === "lipsync" ? "数字人对口型" : "演示/B-roll" }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column prop="text" label="对应字幕段" show-overflow-tooltip />
          </el-table>
        </div>
      </el-card>
    </el-col>

    <!-- 右列：BGM 智能推荐自选 + 违禁词库管理 -->
    <el-col :span="9">
      <el-card shadow="never" style="margin-bottom: 14px">
        <template #header>
          <div class="head-row">
            <span>BGM 库按类型推荐（人选勾选）</span>
            <el-select v-model="bgmVideoType" size="small" style="width: 120px" @change="loadRecommendedBgm">
              <el-option label="痛点养护" value="痛点养护" />
              <el-option label="效果反差" value="效果反差" />
              <el-option label="避坑科普" value="避坑科普" />
              <el-option label="场景代入" value="场景代入" />
              <el-option label="福利驱动" value="福利驱动" />
            </el-select>
          </div>
        </template>
        <el-checkbox-group v-model="selectedBgmIds">
          <div v-for="b in bgmList" :key="b.id" class="bgm-row">
            <el-checkbox :value="b.id">
              <strong>{{ b.title }}</strong>
              <span class="bgm-meta">（{{ b.video_type }} · {{ b.mood }} · 匹配 {{ b.match_score }}%）</span>
            </el-checkbox>
          </div>
        </el-checkbox-group>
      </el-card>

      <el-card shadow="never">
        <template #header>
          <div class="head-row">
            <span>违禁词 / 拒审词库</span>
            <el-button size="small" type="primary" @click="wordDialog = true">新增词条</el-button>
          </div>
        </template>
        <el-table :data="bannedWords" size="small" max-height="320">
          <el-table-column prop="term" label="违禁词" width="95" />
          <el-table-column prop="category" label="分类" width="90" />
          <el-table-column label="拒审率" width="75">
            <template #default="{ row }">{{ (row.reject_probability * 100).toFixed(0) }}%</template>
          </el-table-column>
          <el-table-column label="操作" width="60">
            <template #default="{ row }">
              <el-button link type="danger" size="small" @click="removeWord(row.id)">删</el-button>
            </template>
          </el-table-column>
        </el-table>
      </el-card>
    </el-col>
  </el-row>

  <el-dialog v-model="wordDialog" title="新增违禁词 / 合规替换规则" width="420px">
    <el-form :model="newWord" label-width="85px">
      <el-form-item label="违禁词"><el-input v-model="newWord.term" /></el-form-item>
      <el-form-item label="风险分类"><el-input v-model="newWord.category" placeholder="如：医疗夸大 / 极限词" /></el-form-item>
      <el-form-item label="严重度">
        <el-select v-model="newWord.severity" style="width: 100%">
          <el-option label="高危" value="high" />
          <el-option label="中危" value="medium" />
          <el-option label="低危" value="low" />
        </el-select>
      </el-form-item>
      <el-form-item label="合规替换建议"><el-input v-model="newWord.suggestion" /></el-form-item>
    </el-form>
    <template #footer>
      <el-button @click="wordDialog = false">取消</el-button>
      <el-button type="primary" @click="addWord">保存</el-button>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
import { onMounted, reactive, ref } from "vue";
import { ElMessage } from "element-plus";
import { apiRequest } from "../api/client";

defineProps<{ frameworks: any[] }>();

const generating = ref(false);
const synthLoading = ref(false);
const currentScript = ref<any | null>(null);
const audioResult = ref<any | null>(null);

const form = reactive({
  title: "草本热敷贴-痛点养护脚本",
  product_name: "草本热敷贴",
  framework_id: null as number | null,
  target_duration_sec: 135,
  target_audience: "中老年膝盖怕凉/久站人群",
  selling_points: "温和草本自发热、贴合关节不脱落（测试含违禁词：根治、绝对有效）",
});

const bgmVideoType = ref("痛点养护");
const bgmList = ref<any[]>([]);
const selectedBgmIds = ref<number[]>([]);

const bannedWords = ref<any[]>([]);
const wordDialog = ref(false);
const newWord = reactive({ term: "", category: "医疗夸大", severity: "high", suggestion: "" });

async function loadRecommendedBgm() {
  bgmList.value = await apiRequest<any[]>(`/bgm/recommend?video_type=${encodeURIComponent(bgmVideoType.value)}`);
  if (selectedBgmIds.value.length === 0 && bgmList.value.length > 0) {
    selectedBgmIds.value = [bgmList.value[0].id];
  }
}

async function loadBannedWords() {
  bannedWords.value = await apiRequest<any[]>("/banned-words");
}

async function generateScript() {
  generating.value = true;
  audioResult.value = null;
  try {
    currentScript.value = await apiRequest<any>("/scripts/generate", {
      method: "POST",
      body: JSON.stringify(form),
    });
    ElMessage.success("脚本生成与双层风控改写完成");
  } catch (err: any) {
    ElMessage.error(err?.detail || "生成失败");
  } finally {
    generating.value = false;
  }
}

async function recheckRisk() {
  if (!currentScript.value) return;
  await apiRequest(`/scripts/${currentScript.value.id}`, {
    method: "PATCH",
    body: JSON.stringify({ raw_text: currentScript.value.raw_text }),
  });
  currentScript.value = await apiRequest<any>(`/scripts/${currentScript.value.id}/risk-check`, {
    method: "POST",
  });
  ElMessage.success("风控复检完成");
}

async function synthesizeAudio() {
  if (!currentScript.value) return;
  synthLoading.value = true;
  try {
    await apiRequest(`/scripts/${currentScript.value.id}`, {
      method: "PATCH",
      body: JSON.stringify({ rewritten_text: currentScript.value.rewritten_text }),
    });
    audioResult.value = await apiRequest<any>(`/scripts/${currentScript.value.id}/synthesize-audio`, {
      method: "POST",
    });
    currentScript.value = audioResult.value.script;
    ElMessage.success("母音轨与 SRT 字幕切段已生成");
  } catch (err: any) {
    ElMessage.error(err?.detail || "合成失败");
  } finally {
    synthLoading.value = false;
  }
}

async function addWord() {
  try {
    await apiRequest("/banned-words", { method: "POST", body: JSON.stringify(newWord) });
    ElMessage.success("已添加违禁词");
    wordDialog.value = false;
    newWord.term = "";
    newWord.suggestion = "";
    await loadBannedWords();
  } catch (err: any) {
    ElMessage.error(err?.detail || "添加失败");
  }
}

async function removeWord(id: number) {
  await apiRequest(`/banned-words/${id}`, { method: "DELETE" });
  ElMessage.success("已删除");
  await loadBannedWords();
}

onMounted(async () => {
  await Promise.all([loadRecommendedBgm(), loadBannedWords()]);
});
</script>

<style scoped>
.head-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
}
.sub-label {
  font-size: 12px;
  color: #6b7280;
  margin-bottom: 6px;
}
.bgm-row {
  padding: 6px 0;
  border-bottom: 1px dashed #f1f5f9;
}
.bgm-meta {
  font-size: 12px;
  color: #6b7280;
}
.audio-result {
  margin-top: 14px;
}
.audio-player-bar {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-bottom: 10px;
  padding: 8px 10px;
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  font-size: 12px;
}
</style>
