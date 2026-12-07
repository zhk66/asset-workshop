<template>
  <div class="login-page">
    <div class="login-shell">
      <!-- 左侧品牌视觉展示区 -->
      <section class="brand-panel">
        <div class="brand-top">
          <div class="logo-mark" aria-hidden="true">
            <svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">
              <polygon points="5 3 19 12 5 21 5 3" />
            </svg>
          </div>
          <span class="logo-text">Asset Workshop</span>
        </div>

        <div class="hero-copy">
          <h1>AI 广告素材拆解、混剪与三角色协同工作台</h1>
          <p>
            面向投放运营、运营主管与剪辑团队的一体化素材中枢：从爆款拉片、合规脚本改写、多片段三轨混剪到腾讯广告实时拒审闭环，全程高效协同。
          </p>
        </div>

        <div class="feature-list">
          <div class="feature-item">
            <span class="feature-dot" />
            <div>
              <strong>爆款拉片 &amp; 长片 15s 自动拆段</strong>
              <span>一键分镜拆解、画面/人声/BGM 三轨分离与同产品差异化混剪</span>
            </div>
          </div>
          <div class="feature-item">
            <span class="feature-dot" />
            <div>
              <strong>腾讯广告实时拒审监控 &amp; 消耗看板</strong>
              <span>精准定位违规秒数与口播、一键 FFmpeg 修复过审并归档复盘</span>
            </div>
          </div>
          <div class="feature-item">
            <span class="feature-dot" />
            <div>
              <strong>Redis 异步批产队列 &amp; 三级权限管控</strong>
              <span>多剪辑并发抢单防撞单、运营主管审批流与 MinIO 高速流式预览</span>
            </div>
          </div>
        </div>
      </section>

      <!-- 右侧登录表单区 -->
      <section class="form-panel">
        <div class="form-head">
          <h2>欢迎登录</h2>
          <p>输入账号进入对应角色工作台</p>
        </div>

        <el-form :model="form" label-position="top" size="large" @submit.prevent="onSubmit">
          <el-form-item label="用户名">
            <el-input v-model="form.username" placeholder="请输入用户名" autocomplete="username" />
          </el-form-item>
          <el-form-item label="密码">
            <el-input
              v-model="form.password"
              type="password"
              show-password
              placeholder="请输入密码"
              autocomplete="current-password"
            />
          </el-form-item>
          <el-button type="primary" native-type="submit" :loading="loading" class="submit-btn">
            登录工作台
          </el-button>
        </el-form>

        <div class="demo-box">
          <div class="demo-title">内测账号快速填入</div>
          <div class="demo-btns">
            <button type="button" class="role-pill" @click="fill('admin', 'admin123')">运营主管</button>
            <button type="button" class="role-pill" @click="fill('operator', 'operator123')">投放运营</button>
            <button type="button" class="role-pill" @click="fill('editor1', 'editor123')">剪辑 1</button>
            <button type="button" class="role-pill" @click="fill('editor2', 'editor123')">剪辑 2</button>
            <button type="button" class="role-pill" @click="fill('editor3', 'editor123')">剪辑 3</button>
          </div>
        </div>
      </section>
    </div>
  </div>
</template>

<script setup lang="ts">
import { reactive, ref } from "vue";
import { useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import { useAuthStore } from "../stores/auth";

const router = useRouter();
const auth = useAuthStore();
const loading = ref(false);

const form = reactive({
  username: "admin",
  password: "",
});

function fill(u: string, p: string) {
  form.username = u;
  form.password = p;
}

async function onSubmit() {
  loading.value = true;
  try {
    const user = await auth.login(form.username, form.password);
    ElMessage.success(`欢迎回来，${user.display_name}`);
    router.push(auth.homePathForRole(user.role));
  } catch (err: any) {
    ElMessage.error(err?.detail || "登录失败");
  } finally {
    loading.value = false;
  }
}
</script>

<style scoped>
.login-page {
  min-height: 100vh;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 24px;
  background: radial-gradient(circle at 18% 18%, #1e3a8a 0%, #0b1120 55%, #020617 100%);
}

.login-shell {
  width: 960px;
  max-width: 100%;
  display: grid;
  grid-template-columns: 1.15fr 0.85fr;
  background: #ffffff;
  border-radius: 18px;
  overflow: hidden;
  box-shadow: 0 28px 64px rgba(2, 6, 23, 0.55);
  border: 1px solid rgba(148, 163, 184, 0.18);
}

.brand-panel {
  background:
    linear-gradient(rgba(148, 163, 184, 0.06) 1px, transparent 1px),
    linear-gradient(90deg, rgba(148, 163, 184, 0.06) 1px, transparent 1px),
    linear-gradient(155deg, #0f172a 0%, #1e293b 100%);
  background-size: 28px 28px, 28px 28px, 100% 100%;
  color: #f8fafc;
  padding: 40px 38px;
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  gap: 28px;
}

.brand-top {
  display: flex;
  align-items: center;
  gap: 12px;
}

.logo-mark {
  width: 40px;
  height: 40px;
  border-radius: 11px;
  background: linear-gradient(135deg, #2563eb 0%, #3b82f6 100%);
  display: flex;
  align-items: center;
  justify-content: center;
  box-shadow: 0 8px 20px rgba(37, 99, 235, 0.42);
}

.logo-text {
  font-size: 18px;
  font-weight: 700;
  letter-spacing: -0.02em;
}

.hero-copy h1 {
  margin: 0 0 12px;
  font-size: 25px;
  line-height: 1.32;
  font-weight: 700;
  color: #ffffff;
}

.hero-copy p {
  margin: 0;
  font-size: 13.5px;
  line-height: 1.65;
  color: #94a3b8;
}

.feature-list {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.feature-item {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  background: rgba(15, 23, 42, 0.55);
  border: 1px solid rgba(148, 163, 184, 0.16);
  border-radius: 10px;
  padding: 11px 13px;
}

.feature-dot {
  width: 8px;
  height: 8px;
  margin-top: 5px;
  border-radius: 999px;
  background: #60a5fa;
  flex-shrink: 0;
}

.feature-item strong {
  display: block;
  font-size: 13px;
  color: #f1f5f9;
  margin-bottom: 2px;
}

.feature-item span {
  display: block;
  font-size: 12px;
  color: #94a3b8;
  line-height: 1.45;
}

.form-panel {
  padding: 42px 36px;
  display: flex;
  flex-direction: column;
  justify-content: center;
  background: #ffffff;
}

.form-head {
  margin-bottom: 24px;
}

.form-head h2 {
  margin: 0 0 6px;
  font-size: 22px;
  font-weight: 700;
  color: #0f172a;
}

.form-head p {
  margin: 0;
  font-size: 13px;
  color: #64748b;
}

.submit-btn {
  width: 100%;
  height: 42px;
  margin-top: 4px;
  font-size: 14px;
}

.demo-box {
  margin-top: 24px;
  padding-top: 16px;
  border-top: 1px dashed #e2e8f0;
}

.demo-title {
  font-size: 12px;
  color: #64748b;
  margin-bottom: 10px;
}

.demo-btns {
  display: flex;
  flex-wrap: wrap;
  gap: 7px;
}

.role-pill {
  border: 1px solid #cbd5e1;
  background: #f8fafc;
  color: #334155;
  border-radius: 999px;
  padding: 5px 12px;
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
  transition: all 150ms ease;
}

.role-pill:hover {
  border-color: #2563eb;
  color: #1d4ed8;
  background: #eff6ff;
}

@media (max-width: 820px) {
  .login-shell {
    grid-template-columns: 1fr;
  }
  .brand-panel {
    padding: 28px 24px;
  }
  .form-panel {
    padding: 28px 24px;
  }
}
</style>
