<script setup lang="ts">
import { ref, onMounted, reactive } from 'vue'
import { ShieldCheck, Smartphone, Bell, CloudUpload, RotateCw, Monitor, Check } from 'lucide-vue-next'
import { useGym, base } from './store'
const g = useGym()
const input = ref<HTMLInputElement>()
const form = reactive({ ...g.settings })
const devices = ref<{ name: string; id: string; at: number }[]>([])
const pairInfo = ref<{ expires: number; cert: string; url: string; fingerprint: string }>()
async function load() {
  if (g.status.local) devices.value = await g.api('/admin/devices')
}
onMounted(async () => {
  await g.sync()
  Object.assign(form, g.settings)
  await load()
})
function account(file?: File) {
  void g.act(async () => {
    const body = new FormData()
    if (file) body.set('file', file)
    await g.api(file ? '/auth/import' : '/auth/refresh', 'POST', file ? body : undefined)
    g.flash('账号验证成功')
    await g.sync()
    await g.loadCatalog()
  })
}
function importFile() {
  const file = input.value?.files?.[0]
  if (file && input.value) {
    input.value.value = ''
    account(file)
  }
}
function save() {
  void g.act(async () => {
    Object.assign(g.settings, await g.api('/settings', 'PUT', form))
    g.flash('设置已保存')
  })
}
function pair() {
  void g.act(async () => {
    pairInfo.value = await g.api('/admin/pair', 'POST')
    await load()
  })
}
function revoke(id: string) {
  void g.act(async () => {
    if (!confirm('确定撤销此设备的访问权限？')) return
    await g.api('/admin/devices/' + id, 'DELETE')
    await load()
  })
}
</script>
<template>
  <div class="titlebar">
    <div>
      <h1>系统设置</h1>
      <p>管理本机账号、后台服务与移动设备。</p>
    </div>
  </div>
  <div class="panels preferences">
    <section class="panel">
      <h3><ShieldCheck />账号与服务</h3>
      <p>{{ g.status.message }}　{{ g.status.account }}</p>
      <p>
        后台服务 {{ g.online ? '在线' : '连接中断' }} · 验证码{{
          g.status.ocr ? '识别已就绪' : '手动输入可用'
        }}
      </p>
      <template v-if="g.status.local">
        <input type="file" ref="input" hidden @change="importFile" />
        <div class="controls">
          <button class="primary" :disabled="g.processing" @click="input?.click()">
            <CloudUpload />导入抓包</button
          ><button class="outline" :disabled="g.processing" @click="account()">
            <RotateCw />重新验证
          </button>
        </div>
        <small>选择 mitmproxy 的 flows 文件。登录凭证由 Windows 当前用户加密保存在本机。</small>
      </template>
      <p v-else>如需更新账号，请在电脑端导入抓包。</p>
    </section>
    <section class="panel">
      <h3><Bell />监控与提醒</h3>
      <label class="row"
        >任务检查间隔（秒）<input
          class="input"
          type="number"
          min="10"
          max="3600"
          v-model.number="form.interval"
      /></label>
      <label class="switch">Windows 桌面通知<input type="checkbox" v-model="form.desktop" /><i /></label>
      <button class="primary" :disabled="g.processing" @click="save"><Check />保存设置</button>
    </section>
    <section class="panel full" v-if="g.status.local">
      <h3><Smartphone />手机配对</h3>
      <p>
        手机和电脑连接同一网络。在 iPhone 上首次使用时先安装并信任本机的 BUPT GYM 证书，再扫描配对码。
      </p>
      <div class="controls">
        <button class="primary" :disabled="g.processing" @click="pair">生成配对码</button
        ><button class="outline" @click="load">刷新设备</button>
      </div>
      <div v-if="pairInfo" class="pair">
        <div>
          <h3>1　安装本机证书</h3>
          <img
            class="qr"
            :src="base + '/admin/qr/cert?t=' + pairInfo.expires"
            alt="证书下载码"
          /><small>{{ pairInfo.cert }}</small>
          <p>
            在设置 → 通用 → VPN 与设备管理中查看证书。先核对下方 SHA-256 指纹，确认一致后安装，
            再到关于本机 → 证书信任设置中开启信任。
          </p>
          <code>{{ pairInfo.fingerprint }}</code>
        </div>
        <div>
          <h3>2　扫码连接</h3>
          <img
            class="qr"
            :src="base + '/admin/qr/device?t=' + pairInfo.expires"
            alt="手机配对码"
          /><small>{{ pairInfo.url }}</small>
          <p>使用手机相机扫码，在 Safari 确认配对。二维码五分钟内有效，仅限一次使用。</p>
        </div>
      </div>
      <div v-for="d in devices" :key="d.id" class="pickrow">
        <Smartphone />
        <div>
          {{ d.name }}<small>{{ new Date(d.at * 1000).toLocaleString('zh-CN') }}</small>
        </div>
        <button class="outline ml-auto" @click="revoke(d.id)">撤销授权</button>
      </div>
    </section>
  </div>
</template>
