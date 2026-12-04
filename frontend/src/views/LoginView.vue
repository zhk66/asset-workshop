<template>
  <div class="login-page">
    <el-card class="login-card" shadow="hover">
      <template #header>
        <div class="header-box">
          <h2>Asset Workshop</h2>
          <p>AI 广告素材拆解、混剪与三角色协同工作台</p>
        </div>
      </template>

      <el-form :model="form" label-position="top" @submit.prevent="onSubmit">
        <el-form-item label="用户名">
          <el-input v-model="form.username" placeholder="请输入用户名" />
        </el-form-item>
        <el-form-item label="密码">
          <el-input v-model="form.password" type="password" show-password placeholder="请输入密码" />
        </el-form-item>
        <el-button type="primary" native-type="submit" :loading="loading" style="width: 100%">
          登录工作台
        </el-button>
      </el-form>

      <div class="demo-box">
        <div class="demo-title">内测快速切换账号：</div>
        <div class="demo-btns">
          <el-button size="small" @click="fill('admin', 'admin123')">运营主管</el-button>
          <el-button size="small" @click="fill('operator', 'operator123')">投放运营</el-button>
          <el-button size="small" @click="fill('editor1', 'editor123')">剪辑1</el-button>
          <el-button size="small" @click="fill('editor2', 'editor123')">剪辑2</el-button>
          <el-button size="small" @click="fill('editor3', 'editor123')">剪辑3</el-button>
        </div>
      </div>
    </el-card>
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
  background: linear-gradient(135deg, #0f172a 0%, #1e293b 100%);
}
.login-card {
  width: 420px;
}
.header-box h2 {
  margin: 0 0 6px;
}
.header-box p {
  margin: 0;
  color: #6b7280;
  font-size: 13px;
}
.demo-box {
  margin-top: 18px;
  padding-top: 12px;
  border-top: 1px dashed #e5e7eb;
}
.demo-title {
  font-size: 12px;
  color: #6b7280;
  margin-bottom: 8px;
}
.demo-btns {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
</style>
