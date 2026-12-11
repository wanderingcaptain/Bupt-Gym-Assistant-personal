<script setup lang="ts">
import { computed, ref } from 'vue'
import {
  Search,
  RefreshCw,
  MapPin,
  ArrowUpRight,
  Check,
  ChevronDown,
  X,
  SlidersHorizontal,
  Plus,
  Dumbbell,
  CalendarDays,
} from 'lucide-vue-next'
import { useGym, available, ended, stamp, day, dateStr, slotName, type Slot, type Venue } from './store'
const emit = defineEmits<{ go: [to: string] }>()
const g = useGym()
const campus = ref('全部场馆'),
  kind = ref('全部类型'),
  query = ref(''),
  only = ref(false)
const chosen = ref<Venue>(),
  date = ref(''),
  details = ref(false),
  review = ref(''),
  title = ref(''),
  area = ref('')
const calendar = ref(false)
const startAt = ref('')
const autoMode = computed(() =>
  g.selected.some(s => s.unpublished || !s.open) ? 'advance' : 'standby',
)
const campuses = ['全部场馆', '西土城', '沙河']
const categories = computed(() => ['全部类型', ...new Set(g.venues.map((v) => v.kind))])
const list = computed(() =>
  g.venues.filter(
    (v) =>
      (campus.value === '全部场馆' || v.campus === campus.value) &&
      (kind.value === '全部类型' || v.kind === kind.value) &&
      (v.name + v.location + v.campus).includes(query.value.trim()),
  ),
)
const rows = computed(() => (chosen.value ? g.snapshots[chosen.value.id]?.rows || [] : []))
const loading = computed(() => !!chosen.value && g.pending.has(chosen.value.id))
const dates = computed(() => [...new Set(rows.value.map((s) => s.date))].sort())
const areas = computed(() => Array.from(new Map(rows.value.map((s) => [s.area, s.areaName])).entries()))
const preview = computed(() => calendar.value && !!date.value && !dates.value.includes(date.value))
const visible = computed(() => {
  const source = rows.value.filter(s => !area.value || s.area === area.value)
  if (!preview.value) return source.filter(s => s.date === date.value && (!only.value || available(s)))
  if (date.value < dateStr()) return []
  const templates = new Map<string, Slot>()
  for (const s of source) {
    const id = JSON.stringify([s.vid, s.category, s.area, s.areaName, s.time])
    if (!templates.has(id)) templates.set(id, s)
  }
  return [...templates.values()].map(s => ({
    ...s, key: s.venue + ':plan:' + date.value + ':' + s.key,
    date: date.value, open: false, remaining: 0, capacity: 0, price: '', unpublished: true,
  })).sort((a,b) => a.time.localeCompare(b.time))
})
function advanceCalendar() {
  if (calendar.value) return
  only.value = false
  const lastDate = dates.value[dates.value.length - 1] || dateStr()
  date.value = dateStr(new Date(Date.parse(lastDate + 'T12:00:00+08:00') + 86400000))
  calendar.value = true
}
function selectPublished(d: string) {
  calendar.value = false
  date.value = d
}
const selected = (s: Slot) => g.selected.some((x) => x.key === s.key)
function resetFilters() {
  campus.value = campuses[0]
  kind.value = '全部类型'
  query.value = ''
}
function removePick(s: Slot) {
  toggle(s)
  if (!g.selected.length) review.value = ''
}
function toggle(s: Slot) {
  if (selected(s)) g.selected = g.selected.filter((x) => x.key !== s.key)
  else if (g.selected.length < 60) g.selected.push(s)
  else g.flash('一个任务最多选择 60 个时段')
}
const modeName = (mode: string) =>
  mode === 'alert' ? '空位提醒' : mode === 'book' ? '立即预约' : mode === 'advance' ? '提前预约' : '自动候补'
function prepare(mode: string) {
  if (!g.selected.length) {
    g.flash('请先选择时段')
    return
  }
  review.value = mode
  startAt.value = ''
  title.value =
    g.selected[0].name +
    (g.selected.length > 1 ? ' 等 ' + g.selected.length + ' 个时段' : ' · ' + g.selected[0].time)
}
function open(v: Venue) {
  chosen.value = v
  calendar.value = false
  only.value = false
  area.value = ''
  details.value = false
  const initial = g.snapshots[v.id]?.rows || []
  date.value = initial.find((s) => !ended(s))?.date || initial[0]?.date || ''
  void loadSlots(v.id)
}
async function loadSlots(id: string, force = false) {
  await g.slots(id, force)
  if (chosen.value?.id === id && !calendar.value && !dates.value.includes(date.value)) {
    date.value = rows.value.find(s => !ended(s))?.date || dates.value[0] || ''
  }
}
async function toggleDetails(v: Venue) {
  details.value = !details.value
  if (!details.value || v.description !== undefined) return
  try {
    // The slot request also primes the server's venue metadata cache.
    await g.pending.get(v.id)
    if (chosen.value?.id !== v.id || !details.value) return
    const info = await g.api<Venue>('/venues/' + v.id)
    if (chosen.value?.id === v.id) chosen.value = info
  } catch (err) {
    if (chosen.value?.id === v.id) {
      details.value = false
      g.flash((err as Error).message)
    }
  }
}
function move(index: number) {
  const [s] = g.selected.splice(index, 1)
  g.selected.splice(index - 1, 0, s)
}
function submit() {
  void g.act(async () => {
    const name = review.value
    const start = name === 'advance' && startAt.value ? Date.parse(startAt.value + '+08:00') / 1000 : 0
    if (!Number.isFinite(start) || (start && start <= Date.now()/1000)) {
      throw Error('请选择未来的开始时间，或留空立即监控')
    }
    const payload = {
      title: title.value,
      keys: g.selected.map((s) => s.key),
      mode: name === 'book' ? 'standby' : name,
      start_at: start,
    }
    await g.api(name === 'book' ? '/bookings' : '/tasks', 'POST', payload)
    g.selected = []
    chosen.value = undefined
    review.value = ''
    g.flash(name === 'alert' ? '已开始监控' : name === 'advance' ? '提前预约已创建，请在候补任务中查看' : '任务已提交，请查看执行状态')
    await g.sync()
    emit('go', name === 'alert' ? 'alert' : 'standby')
  })
}
</script>
<template>
  <div class="titlebar">
    <div>
      <h1>场馆预约</h1>
      <p>选择场馆查看余位，预约时段或设置提醒。</p>
    </div>
  </div>
  <div class="toolbar">
    <div class="tabs">
      <button v-for="c in campuses" :key="c" @click="campus = c" :class="{ active: campus === c }">
        {{ c === '全部场馆' ? c : c + '校区' }}
      </button>
    </div>
    <div class="tools">
      <label class="search"
        ><Search /><input aria-label="搜索场馆" v-model="query" placeholder="搜索场馆"
      /></label>
      <label class="select"
        ><SlidersHorizontal /><select aria-label="场馆类型" v-model="kind">
          <option v-for="c in categories" :key="c">{{ c }}</option></select
        ><ChevronDown
      /></label>
    </div>
  </div>
  <div class="gridcards">
    <article v-for="v in list" :key="v.id" class="card">
      <button class="cover" @click="open(v)" :aria-label="'查看' + v.name + '的预约时段'">
        <Dumbbell class="placeholder" /><img
          v-if="v.cover"
          :src="v.cover"
          alt=""
          loading="lazy"
          @error="($event.target as HTMLImageElement).hidden = true"
        />
        <span class="campus"><MapPin />{{ v.campus }}校区</span
        ><span class="corner"><ArrowUpRight /></span>
      </button>
      <div class="cardinner">
        <div class="row">
          <button class="vname" @click="open(v)">{{ v.name }}</button>
          <span class="badge gray">{{ v.kind }}</span>
        </div>
        <div class="location">
          <MapPin />{{ v.location || v.campus + '校区' }}
        </div>
      </div>
    </article>
  </div>
  <div v-if="!list.length" class="empty">
    <Search />
    <h3>{{ g.status.connected ? '没有符合条件的场馆' : '等待账号连接' }}</h3>
    <button
      v-if="g.status.connected"
      class="outline"
      @click="resetFilters"
    >
      清除筛选
    </button>
    <button v-else class="primary" @click="emit('go', 'settings')">账号设置</button>
  </div>
  <div v-if="g.selected.length && !chosen && !review" class="selection">
    <span>已选 {{ g.selected.length }} 个时段</span><button @click="g.selected = []">清空</button
    ><button class="primary" @click="prepare(autoMode)">{{ modeName(autoMode) }}</button
    ><button class="outline" @click="prepare('alert')">提醒</button>
  </div>
  <div v-if="chosen && !review" class="shade" @click.self="chosen = undefined">
    <div class="drawer" role="dialog" aria-modal="true" :aria-label="chosen.name">
      <div class="row">
        <h2>{{ chosen.name }}</h2>
        <button class="icon" aria-label="关闭" @click="chosen = undefined"><X /></button>
      </div>
      <div class="location">
        <MapPin />{{ chosen.campus }}校区 · {{ chosen.location
        }}<button class="link ml-auto" @click="toggleDetails(chosen)">场馆介绍 <ChevronDown /></button>
      </div>
      <div v-if="details" class="info">
        <p
          v-for="x in [chosen.description, chosen.facilities, chosen.services].filter(Boolean)"
          :key="x"
        >
          {{ x }}
        </p>
        <span v-if="chosen.description === undefined">正在加载介绍…</span>
        <span v-else-if="!chosen.description && !chosen.facilities && !chosen.services">暂无补充说明</span>
      </div>
      <div class="datebar">
        <button
          v-for="d in dates"
          :key="d"
          class="outline"
          :class="{ picked: d === date && !calendar }"
          @click="selectPublished(d)"
        >
          {{ day(d) }} · {{ d.slice(5) }}
        </button>
        <button class="outline advance-button" :class="{ picked: calendar }" @click="advanceCalendar">
          <CalendarDays />提前预约
        </button>
      </div>
      <div class="row slot-tools">
        <label class="switch" v-if="!preview"><input type="checkbox" v-model="only" /><i />仅看有位</label>
        <small class="ml-auto" aria-live="polite">
          <template v-if="loading">查询中…</template>
          <template v-else-if="g.snapshots[chosen.id]">{{ stamp(g.snapshots[chosen.id].at) }} 更新</template>
        </small>
        <button class="link" aria-label="刷新时段" :disabled="loading" @click="loadSlots(chosen.id, true)">
          <RefreshCw :class="{ spin: loading }" />刷新
        </button>
      </div>
      <div v-if="calendar" class="advance-box">
        <label>预约日期<input v-model="date" type="date" class="input" :min="dateStr()" /></label>
        <p v-if="!date || date < dateStr()">请选择今天或以后的日期。</p>
        <p v-else-if="preview">当天排期尚未发布。下方为参考时段，发布后只预约相同时间和场地。</p>
        <p v-else>当天排期已发布，可直接选择时段。确认时可指定开始监控的时间。</p>
      </div>
      <select v-if="areas.length > 1" v-model="area" class="input">
        <option value="">全部场地</option>
        <option v-for="[id, n] in areas" :key="id" :value="id">{{ n }} · {{ id }}</option>
      </select>
      <div class="slotlist">
        <div v-if="g.errors[chosen.id] || !visible.length" class="empty">
          {{ g.errors[chosen.id] || (loading ? '正在查询时段…' : only ? '当前选择暂无空位' : '当前日期和场地没有场次') }}
        </div>
        <button
          v-for="s in visible"
          :key="s.key"
          class="slot"
          :disabled="ended(s) || !!g.errors[chosen.id]"
          :class="{ picked: selected(s) }"
          @click="toggle(s)"
        >
          <span class="check"><Check v-if="selected(s)" /></span>
          <div>
            <strong>{{ s.time }}</strong
            ><small
              >{{ areas.length > 1 ? s.areaName + ' · ' : ''
              }}{{ s.unpublished ? '价格待发布' : s.price ? '¥' + s.price : '价格待定' }}</small
            >
          </div>
          <span class="push"></span
          ><span v-if="available(s)" class="count">{{ s.remaining }} / {{ s.capacity }} 席</span>
          <span class="badge" :class="available(s) ? 'green' : !s.open && !ended(s) ? 'amber' : 'gray'">{{
            ended(s) ? '已结束' : s.unpublished ? '待发布' : !s.open ? '未开放' : s.remaining ? '可约' : '已满'
          }}</span>
        </button>
      </div>
      <div class="drawerfoot">
        <div class="row">
          <strong>已选 {{ g.selected.length }} 个时段</strong
          ><button class="link" @click="chosen = undefined">继续选择其他场馆 <Plus /></button>
        </div>
        <div class="actions">
          <button
            class="outline"
            :disabled="g.selected.length !== 1 || !available(g.selected[0])"
            @click="prepare('book')"
          >
            立即预约</button
          ><button class="outline" @click="prepare('alert')">
            空位提醒</button
          ><button class="primary" @click="prepare(calendar ? 'advance' : autoMode)">
            {{ modeName(calendar ? 'advance' : autoMode) }}
          </button>
        </div>
      </div>
    </div>
  </div>
  <div class="shade" v-if="review" @click.self="review = ''">
    <section class="sheet">
      <div class="row">
        <h2>{{ modeName(review) }}</h2>
        <button class="icon" aria-label="返回选择时段" @click="review = ''"><X /></button>
      </div>
      <input class="input" v-model="title" maxlength="60" placeholder="任务名称" />
      <div class="pickrow" v-for="(s, i) in g.selected" :key="s.key">
        <span>{{ i + 1 }}</span>
        <div>
          <strong>{{ slotName(s) }}</strong
          ><small>{{ s.date }}　{{ s.time }}　<span class="whitespace-nowrap">{{ s.price ? '¥' + s.price : '价格待定' }}</span></small>
        </div>
        <div class="push"></div>
        <button v-if="i" class="link" @click="move(i)">上移</button
        ><button class="icon" aria-label="移除时段" @click="removePick(s)">
          <X />
        </button>
      </div>
      <p v-if="review === 'alert'">有空位时发送通知，满员后再次放位会重新提醒。</p>
      <template v-else-if="review === 'advance'">
        <div class="advance-box">
          <label>开始监控（北京时间，可选）
            <input type="datetime-local" class="input" v-model="startAt" />
          </label>
          <p>留空立即监控。每 {{ g.settings.interval }} 秒检查一次，发现开放且有空位时按所选顺序预约一场。</p>
        </div>
        <p>开放时已满会继续候补。已开放且有空位的选项可能立即下单。按学校实际价格预约，需付款时请手动支付。</p>
      </template>
      <p v-else>
        {{
          review === 'standby' ? '按上述顺序候补，首个场次下单后停止本组。' : ''
        }}系统将自动识别验证码，按场馆实际价格提交一笔订单。需要付款时请手动支付。
      </p>
      <button class="primary wide" :disabled="g.processing" @click="submit">
        确认{{ modeName(review) }}
      </button>
    </section>
  </div>
</template>
