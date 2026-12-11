import { defineStore } from 'pinia'
import { ref, reactive } from 'vue'

export type Venue = {
  id: string
  name: string
  kind: string
  location: string
  campus: string
  cover: string
  description?: string
  facilities?: string
  services?: string
}
export type Slot = {
  key: string
  vid: string
  category: string
  unpublished?: boolean
  name: string
  venue: string
  areaName: string
  area: string
  date: string
  time: string
  open: boolean
  remaining: number
  capacity: number
  price: string
  reason: string
}
export type Task = {
  id: string
  title: string
  mode: string
  picks: Slot[]
  state: string
  last: number
  start_at?: number
  message: string
  order?: string
  log: { at: number; msg: string }[]
}
export type Order = {
  id: string
  name: string
  state: number
  label: string
  price?: number
  pay?: string
  times: { date: string; time: string; areaName: string }[]
}
export type Notice = { id: string; msg: string; kind: string; at: number }
export const base = '/api/v1'
export function dateStr(d = new Date()) {
  return d.toLocaleDateString('sv-SE', { timeZone: 'Asia/Shanghai' })
}
export const stamp = (at: number) =>
  at
    ? new Date(at * 1000).toLocaleTimeString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false })
    : '尚未更新'
export const day = (date: string) =>
  date === dateStr()
    ? '今天'
    : date === dateStr(new Date(Date.now() + 86400000))
      ? '明天'
      : date.slice(5)
export const ended = (s: { date: string; time: string }) =>
  Date.parse(s.date + 'T' + s.time.split('-')[1].trim() + ':00+08:00') <= Date.now()
export const slotName = (s: Slot) =>
  s.areaName && s.areaName.trim() !== s.name.trim() ? s.name + ' · ' + s.areaName : s.name
export const available = (s: Slot) => s.open && s.remaining > 0 && !ended(s)
export const useGym = defineStore('gym', () => {
  const status = reactive({
    connected: false,
    local: false,
    account: '',
    message: '正在连接服务',
    ocr: false,
  })
  const venues = ref<Venue[]>([]),
    snapshots = reactive<Record<string, { at: number; rows: Slot[] }>>({})
  const errors = reactive<Record<string, string>>({})
  const tasks = ref<Task[]>([]),
    notes = ref<Notice[]>([]),
    orders = ref<Order[]>([])
  const settings = reactive({ interval: 60, desktop: true })
  const selected = ref<Slot[]>([]),
    locked = ref(false),
    online = ref(true),
    toast = ref(''),
    processing = ref(false)
  let timer: number, stream: EventSource | undefined
  function flash(message: string) {
    toast.value = message
    clearTimeout(timer)
    timer = window.setTimeout(() => (toast.value = ''), 4400)
  }
  async function api<T = any>(path: string, method = 'GET', data?: unknown): Promise<T> {
    const isFile = data instanceof FormData
    const res = await fetch(base + path, {
      method,
      headers: { 'X-Gym': '1', ...(!isFile && data ? { 'Content-Type': 'application/json' } : {}) },
      body: data === undefined ? undefined : isFile ? data : JSON.stringify(data),
    })
    if (res.status === 401) {
      locked.value = true
      stream?.close()
    }
    const doc = await res.json().catch(() => ({}))
    if (!res.ok) throw Error(doc.detail || '操作失败，请刷新页面')
    return doc
  }
  async function act(fn: () => Promise<void>) {
    if (processing.value) return
    processing.value = true
    try {
      await fn()
    } catch (err) {
      flash((err as Error).message)
    } finally {
      processing.value = false
    }
  }
  const pending = reactive(new Map<string, Promise<void>>())
  function slots(id: string, force = false) {
    if (pending.has(id)) return pending.get(id)!
    if (!force && !errors[id] && Date.now() / 1000 - snapshots[id]?.at < 3) {
      return Promise.resolve()
    }
    delete errors[id]
    const job = api('/venues/' + id + '/slots' + (force ? '?refresh=true' : ''))
      .then((d) => {
        snapshots[id] = d
        delete errors[id]
      })
      .catch((err) => {
        errors[id] = err.message
      })
      .finally(() => pending.delete(id))
    pending.set(id, job)
    return job
  }
  async function loadCatalog() {
    venues.value = status.connected ? await api<Venue[]>('/venues') : []
  }
  async function sync() {
    Object.assign(status, await api('/auth/status'))
    locked.value = false
    const results = await Promise.all([api('/tasks'), api('/notifications'), api('/settings')])
    tasks.value = results[0]
    notes.value = results[1]
    Object.assign(settings, results[2])
  }
  async function init() {
    try {
      await sync()
      stream?.close()
      const events = new EventSource(base + '/events')
      stream = events
      events.onerror = () => {
        online.value = false
        void api('/auth/status').catch(() => {})
      }
      events.onopen = () => (online.value = true)
      // Reconnection and task events must never fan out into venue queries.
      const syncCatalog = () => sync().then(loadCatalog).catch((err) => flash(err.message))
      events.addEventListener('sync', syncCatalog)
      events.addEventListener('auth', syncCatalog)
      events.addEventListener('task', async () => {
        tasks.value = await api('/tasks')
      })
      events.addEventListener('orders', () => window.dispatchEvent(new Event('orders-change')))
      events.addEventListener('settings', async () => Object.assign(settings, await api('/settings')))
      events.addEventListener('notice', (ev) => {
        const n: Notice = JSON.parse(ev.data)
        if (!notes.value.some((x) => x.id === n.id)) notes.value.unshift(n)
        flash(n.msg)
      })
    } catch (e) {
      if (!locked.value) flash((e as Error).message)
    }
  }
  return {
    status,
    venues,
    snapshots,
    errors,
    tasks,
    notes,
    orders,
    settings,
    selected,
    locked,
    online,
    toast,
    processing,
    pending,
    flash,
    api,
    act,
    slots,
    loadCatalog,
    sync,
    init,
  }
})
