<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import {
  Dumbbell,
  LayoutGrid,
  Radio,
  CalendarClock,
  TicketCheck,
  Bell,
  Settings,
  PanelLeft,
  ChevronRight,
  Smartphone,
  CircleHelp,
  ArrowRight,
  Check,
  Activity,
  UserRound,
  X,
} from 'lucide-vue-next'
import { useGym, dateStr } from './store'
import Venues from './Venues.vue'
import Manage from './Manage.vue'
import Preferences from './Preferences.vue'
const g = useGym()
const nav = [
  { id: 'home', name: '场馆首页', icon: LayoutGrid },
  { id: 'alert', name: '余量监控', icon: Radio },
  { id: 'standby', name: '候补任务', icon: CalendarClock },
  { id: 'orders', name: '我的预约', icon: TicketCheck },
  { id: 'messages', name: '消息中心', icon: Bell },
  { id: 'settings', name: '系统设置', icon: Settings },
]
const initial = location.hash.slice(1)
const page = ref(nav.find((n) => n.id === initial)?.id || 'home')
const current = computed(() => nav.find((n) => n.id === page.value)!)
const seen = ref(Number(localStorage.getItem('last-read')) || 0)
const unread = computed(() => g.notes.filter((n) => n.at > seen.value).length)
const date = new Date().toLocaleDateString('zh-CN', {
  year: 'numeric',
  month: 'long',
  day: 'numeric',
  weekday: 'long',
  timeZone: 'Asia/Shanghai',
})
const side = ref(false),
  name = ref(/iphone/i.test(navigator.userAgent) ? '我的 iPhone' : '我的设备')
const pairing = ref(new URLSearchParams(location.hash.slice(1)).get('pair') || '')
if (pairing.value) {
  history.replaceState(null, '', location.pathname)
  g.locked = true
}
const count = (id: string) =>
  g.tasks.filter(
    (t) =>
      (t.mode === 'alert' ? 'alert' : 'standby') === id &&
      ['watching', 'checking', 'sending', 'captcha'].includes(t.state),
  ).length
function go(to: string) {
  page.value = to
  side.value = false
  history.replaceState(null, '', '#' + to)
  window.scrollTo(0, 0)
  if (to === 'messages') {
    seen.value = Date.now() / 1000
    localStorage.setItem('last-read', String(seen.value))
  }
}
const pair = () =>
  g.act(async () => {
    await g.api('/pair', 'POST', { token: pairing.value, name: name.value })
    pairing.value = ''
    await g.init()
  })
onMounted(() => {
  if (!pairing.value) void g.init()
})
watch(
  () => g.locked,
  (locked) => {
    if (locked) {
      g.venues = []
      g.orders = []
      g.tasks = []
      g.notes = []
      g.selected = []
    }
  },
)
</script>
<template>
  <div v-if="g.locked" class="lockpage">
    <div class="sheet box">
      <div class="brand">
        <b><Dumbbell /></b>BUPT GYM
      </div>
      <h2>连接到电脑</h2>
      <p v-if="!pairing">打开电脑端「系统设置」，用手机扫描配对二维码。</p>
      <template v-else
        ><p>确认连接到自己的北邮体育客户端后，为这台设备命名。</p>
        <input v-model="name" maxlength="32" /><button class="primary" @click="pair">
          确认配对 <ArrowRight /></button
      ></template>
    </div>
  </div>
  <template v-else>
    <div v-if="side" class="shade mobile" @click="side = false"></div>
    <aside :class="{ show: side }">
      <button class="brand" @click="go('home')">
        <b><Dumbbell :size="25" :stroke-width="2.4" /></b>BUPT<span>GYM</span>
      </button>
      <nav>
        <button v-for="n in nav" :key="n.id" :class="{ active: page === n.id }" @click="go(n.id)">
          <component :is="n.icon" />{{ n.name }}<em v-if="count(n.id)">{{ count(n.id) }}</em
          ><i v-if="n.id === 'messages' && unread"></i>
        </button>
      </nav>
      <div class="sidebottom">
        <button v-if="g.status.local" class="device" @click="go('settings')">
          <Smartphone />手机配对 <ChevronRight class="ml-auto" />
        </button>
        <button class="identity" @click="go('settings')">
          <div class="avatar"><UserRound /></div>
          <div>
            <strong>{{ g.status.account ? '北邮用户' : '账号设置' }}</strong
            ><small>{{ g.status.account || '导入登录信息' }}</small>
          </div>
          <ChevronRight class="ml-auto" />
        </button>
      </div>
    </aside>
    <main>
      <header>
        <button class="mobile icon" @click="side = true"><PanelLeft /></button>
        <button class="mobile word" @click="go('home')">BUPT <span>GYM</span></button>
        <span class="desktop headname">北邮体育</span><ChevronRight class="desktop" :size="15" /><span
          class="desktop"
          >{{ current.name }}</span
        >
        <div class="push"></div>
        <span class="date desktop">{{ date }}</span>
        <span class="online" :class="{ offline: !g.status.connected || !g.online }"
          ><i />{{ !g.online ? '重连中' : g.status.connected ? '已连接' : '未连接' }}</span
        >
        <button class="icon bell" aria-label="消息中心" @click="go('messages')">
          <Bell /><i v-if="unread" />
        </button>
      </header>
      <div class="content">
        <div v-if="!g.status.connected && page !== 'settings'" class="warning">
          {{ g.status.message }}<button @click="go('settings')">账号设置 <ArrowRight /></button>
        </div>
        <Venues v-if="page === 'home'" @go="go" />
        <Preferences v-else-if="page === 'settings'" />
        <Manage v-else :key="page" :page="page" :title="current.name" @go="go" />
      </div>
    </main>
    <div class="bottom mobile">
      <button
        v-for="n in nav.filter((x) => x.id !== 'messages')"
        :key="n.id"
        :class="{ active: n.id === page }"
        @click="go(n.id)"
      >
        <component :is="n.icon" />{{
          n.name.slice(0, 2) === '我的'
            ? '预约'
            : n.name.slice(0, 2) === '系统'
              ? '设置'
              : n.name.slice(0, 2)
        }}
      </button>
    </div>
  </template>
  <Transition
    ><div v-if="g.toast" class="toast" role="status" @click="g.toast = ''">
      <Activity />{{ g.toast }}<X /></div
  ></Transition>
</template>
