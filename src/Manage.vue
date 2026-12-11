<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import {
  Bell,
  CalendarDays,
  Clock3,
  RefreshCw,
  TicketCheck,
  Trash2,
  X,
  ChevronRight,
  ChevronDown,
  ClipboardList,
  Activity,
} from 'lucide-vue-next'
import { base, useGym, stamp, ended, slotName, type Order, type Task } from './store'
const props = defineProps<{ page: string; title: string }>()
const emit = defineEmits<{ go: [s: string] }>()
const g = useGym()
const expanded = ref(''),
  code = ref<Record<string, string>>({}),
  nonce = ref(Date.now()),
  loading = ref(false),
  detail = ref<Order>(),
  pageNumber = ref(1),
  filter = ref('全部'),
  qrFailed = ref(false)
const tasks = computed(() =>
  g.tasks.filter((t) => (props.page === 'alert' ? t.mode === 'alert' : t.mode !== 'alert')),
)
const labels: Record<string, string> = {
  watching: '监控中',
  checking: '验证中',
  sending: '提交中',
  captcha: '待验证',
  paused: '已暂停',
  auth: '登录失效',
  payment: '待付款',
  done: '已结束',
  expired: '已过期',
  stopped: '已停止',
  uncertain: '待核对',
  reconcile: '核对中',
}
function taskStatus(t: Task) {
  if (t.state !== 'watching' || t.mode !== 'advance') return labels[t.state]
  if (t.start_at && !t.last && t.start_at > Date.now()/1000) return '待启动'
  if (t.message === '等待场次发布') return '待发布'
  if (t.message === '等待开放预约') return '待开放'
  if (t.message === '已开放，等待空位') return '候补中'
  return labels[t.state]
}
const filters = ['全部', '已预约', '待支付', '已取消', '历史']
const orders = computed(() =>
  g.orders.filter(
    (o) =>
      filter.value === '全部' ||
      o.label === filter.value ||
      (filter.value === '历史' && ![1, 6].includes(o.state)),
  ),
)
async function manage(t: Task, action: string) {
  await g.act(async () => {
    if (action === 'delete' && !confirm('删除这条任务记录？已有订单会保留。')) return
    await g.api(
      '/tasks/' + t.id,
      action === 'delete' ? 'DELETE' : 'PATCH',
      action === 'delete' ? undefined : { action },
    )
    await g.sync()
  })
}
function sendCode(t: Task, value: string) {
  void g.act(async () => {
    await g.api('/tasks/' + t.id + '/captcha', 'POST', { code: value })
    nonce.value = Date.now()
    code.value[t.id] = ''
    await g.sync()
  })
}
async function read() {
  loading.value = true
  try {
    g.orders = await g.api('/orders?page=' + pageNumber.value)
    if (detail.value) await openOrder(detail.value.id)
  } catch (e) {
    g.flash((e as Error).message)
  } finally {
    loading.value = false
  }
}
async function openOrder(id: string) {
  qrFailed.value = false
  try {
    detail.value = await g.api('/orders/' + id)
    nonce.value = Date.now()
  } catch (e) {
    g.flash((e as Error).message)
  }
}
function cancel(o: Order) {
  if (
    !confirm(
      '确认取消「' +
        o.name +
        '」' +
        (o.times[0]?.date || '') +
        ' ' +
        (o.times[0]?.time || '') +
        ' 的预约？',
    )
  )
    return
  void g.act(async () => {
    detail.value = undefined
    try {
      const changed: Order = await g.api('/orders/' + o.id + '/cancel', 'POST')
      detail.value = changed
      g.flash(changed.state === 3 ? '预约已取消' : '已提交，请核对最新订单状态')
    } finally {
      await read()
    }
  })
}
function changePage(delta: number) {
  pageNumber.value += delta
  filter.value = '全部'
  void read()
}
onMounted(() => {
  if (props.page === 'orders') void read()
  window.addEventListener('orders-change', onOrdersChange)
})
function onOrdersChange() {
  if (props.page === 'orders') void read()
  else if (detail.value) void openOrder(detail.value.id)
}
onUnmounted(() => window.removeEventListener('orders-change', onOrdersChange))
</script>
<template>
  <div class="titlebar">
    <div>
      <h1>{{ title }}</h1>
      <p>
        {{
          page === 'orders'
            ? '查看预约、付款和入场码。'
            : page === 'messages'
              ? '空位变动和任务执行记录。'
              : page === 'alert'
                ? '场次出现空位时通知你。'
                : '管理提前预约、自动候补和立即预约。每组只订一场，时段冲突由场馆系统判断。'
        }}
      </p>
    </div>
    <button v-if="page === 'orders'" class="outline" @click="read">
      <RefreshCw :class="{ spin: loading }" />刷新
    </button>
    <button v-else-if="page !== 'messages'" class="primary" @click="emit('go', 'home')">
      选择场馆 <ChevronRight />
    </button>
  </div>
  <template v-if="page === 'orders'">
    <div class="tabs fit">
      <button v-for="f in filters" :key="f" @click="filter = f" :class="{ active: f === filter }">
        {{ f }}
      </button>
    </div>
    <div class="empty" v-if="!orders.length">
      <TicketCheck />{{ loading ? '正在查询订单' : '本页暂无相符订单' }}
    </div>
    <div v-else class="panels">
      <button class="panel row left" v-for="o in orders" :key="o.id" @click="openOrder(o.id)">
        <span class="symbol"><TicketCheck /></span>
        <div>
          <h3>{{ o.name }}</h3>
          <small>{{ o.times[0] ? o.times[0].date + ' · ' + o.times[0].time : '订单 #' + o.id }}</small>
        </div>
        <span
          class="badge ml-auto"
          :class="o.state === 1 ? 'green' : o.state === 6 ? 'amber' : 'gray'"
          >{{ o.label }}</span><ChevronRight />
      </button>
    </div>
    <div class="pagination">
      <button class="outline" :disabled="pageNumber === 1 || loading" @click="changePage(-1)">
        上一页</button
      >第 {{ pageNumber }} 页<button
        class="outline"
        :disabled="g.orders.length < 10 || loading"
        @click="changePage(1)"
      >
        下一页
      </button>
    </div>
  </template>
  <template v-else-if="page === 'messages'">
    <div v-if="!g.notes.length" class="empty"><Bell />暂无通知</div>
    <div v-else class="panels">
      <div class="panel row left" v-for="n in g.notes" :key="n.id">
        <span class="symbol"><Bell /></span>
        <div>
          {{ n.msg
          }}<small>{{
            new Date(n.at * 1000).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai' })
          }}</small>
        </div>
      </div>
    </div>
  </template>
  <template v-else>
    <div class="empty" v-if="!tasks.length">
      <ClipboardList />
      <h3>{{ page === 'alert' ? '暂无监控时段' : '暂无候补任务' }}</h3>
      <button class="outline" @click="emit('go', 'home')">前往场馆选择时段</button>
    </div>
    <div v-else class="panels">
      <section v-for="t in tasks" :key="t.id" class="panel">
        <div class="row">
          <h3>{{ t.title }}</h3>
          <span
            class="badge"
            :class="
              t.state === 'watching'
                ? 'green'
                : ['captcha', 'payment', 'uncertain'].includes(t.state)
                  ? 'amber'
                  : 'gray'
            "
            >{{ taskStatus(t) }}</span
          >
        </div>
        <div v-for="s in t.picks" :key="s.key" class="pickrow">
          <Clock3 />
          <div>
            {{ slotName(s) }}<small>{{ s.date }}　{{ s.time }}</small>
          </div>
          <span class="ml-auto">{{
            ended(s) ? '已结束' : s.unpublished ? '待发布' : s.open ? '余 ' + s.remaining + ' 席' : '未开放'
          }}</span>
        </div>
        <p>
          {{ t.mode === 'book' ? '立即预约' : t.mode === 'advance' ? '提前预约' : t.mode === 'alert' ? '空位提醒' : '自动候补' }}
          · {{ t.message === '与已有订单冲突' && t.state === 'stopped' ? '旧版在本地拦截，未提交' : t.message }}
          · {{ stamp(t.last) }}
        </p>
        <small v-if="t.start_at && t.state === 'watching' && !t.last">
          计划开始　{{ new Date(t.start_at * 1000).toLocaleString('zh-CN', {timeZone: 'Asia/Shanghai', hour12: false}) }}（北京时间）
        </small>
        <div v-if="t.state === 'captcha'" class="captcha">
          <img :src="base + '/tasks/' + t.id + '/captcha?t=' + nonce" alt="验证码" /><input
            class="input"
            v-model="code[t.id]"
            maxlength="4"
            placeholder="四位验证码"
          /><button class="outline" @click="sendCode(t, '')">换一张</button
          ><button
            class="primary"
            :disabled="code[t.id]?.length !== 4 || g.processing"
            @click="sendCode(t, code[t.id])"
          >
            提交
          </button>
        </div>
        <div class="controls">
          <button class="link mr-auto" @click="expanded = expanded === t.id ? '' : t.id">
            执行记录 <ChevronDown />
          </button>
          <button v-if="t.order" class="outline" @click="openOrder(t.order)">查看订单</button>
          <button
            v-if="['watching', 'captcha'].includes(t.state)"
            class="outline"
            @click="manage(t, 'pause')"
          >
            暂停
          </button>
          <button
            v-if="['paused', 'auth'].includes(t.state)"
            class="primary"
            @click="manage(t, 'resume')"
          >
            继续
          </button>
          <button v-if="t.state === 'uncertain'" class="primary" @click="manage(t, 'verify')">
            核对订单
          </button>
          <button
            v-if="['watching', 'captcha', 'paused', 'uncertain', 'auth'].includes(t.state)"
            class="outline"
            @click="manage(t, 'stop')"
          >
            停止
          </button>
          <button
            class="icon"
            aria-label="删除"
            v-if="['done', 'paused', 'stopped', 'expired'].includes(t.state)"
            @click="manage(t, 'delete')"
          >
            <Trash2 />
          </button>
        </div>
        <div v-if="expanded === t.id" class="info">
          <p v-for="item in t.log" :key="item.at">{{ stamp(item.at) }}　{{ item.msg }}</p>
        </div>
      </section>
    </div>
  </template>
  <div class="shade" v-if="detail" @click.self="detail = undefined">
    <section class="sheet">
      <div class="row">
        <h2>{{ detail.name }}</h2>
        <button class="icon" aria-label="关闭订单详情" @click="detail = undefined"><X /></button>
      </div>
      <p>
        订单 #{{ detail.id }} · {{ detail.label }}
        {{ detail.price != null ? ' · ¥' + detail.price : '' }}
      </p>
      <div v-for="s in detail.times" :key="s.time + s.areaName" class="pickrow">
        <CalendarDays />{{ s.date }} · {{ s.time }} {{ s.areaName }}
      </div>
      <template v-if="detail.state === 1 && detail.times.some((s) => !ended(s))">
        <img
          v-if="!qrFailed"
          class="qr"
          :src="base + '/orders/' + detail.id + '/qr?t=' + nonce"
          alt="入场码"
          @error="qrFailed = true"
        />
        <p class="center">
          {{ qrFailed ? '暂无有效入场码，请刷新订单' : '到场后出示入场码' }}
        </p></template
      >
      <a
        v-if="detail.state === 6 && detail.pay"
        class="primary wide"
        :href="detail.pay"
        target="_blank"
        rel="noreferrer"
        >前往官方付款</a
      >
      <p v-else-if="detail.state === 6">请在北邮体育小程序完成付款。</p>
      <div class="controls">
        <button class="outline" @click="openOrder(detail.id)">刷新状态</button>
        <button
          class="outline danger"
          v-if="[1, 6].includes(detail.state)"
          :disabled="g.processing"
          @click="cancel(detail)"
        >
          取消预约
        </button>
      </div>
    </section>
  </div>
</template>
