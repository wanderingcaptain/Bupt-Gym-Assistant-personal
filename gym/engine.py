import asyncio
import io
import re
import secrets
import time
from collections import deque
from datetime import date

from PIL import Image

from .capture import extract
from .storage import load_secret, protect, save_secret
from .upstream import BUPT, Expired, NotOpen, Problem, Rejected, now, slot_time


def label(s):
    return f"{s['name']} · {s['date'][5:]} {s['time']}"


def target_identity(s):
    """Interval IDs change by date. Match the entire requested court and time."""
    return tuple(
        s.get(k)
        for k in ("venue", "vid", "category", "area", "areaName", "date", "time")
    )


def resolve_pick(key, pool, mode):
    if key in pool:
        return dict(pool[key])
    parts = key.split(":", 3)
    if len(parts) != 4 or parts[1] != "plan" or mode not in ("advance", "alert"):
        raise Problem("时段已变化，请刷新后重新选择")
    sid, _, day, source = parts
    sample = pool.get(source)
    if not sample or sample["venue"] != sid:
        raise Problem("参考时段已更新，请重新选择")
    try:
        when = date.fromisoformat(day)
    except ValueError:
        raise Problem("预选日期不正确")
    if day != when.isoformat() or when < now().date():
        raise Problem("预选日期不正确")
    # Never use a different day's price, interval ID or availability as live data.
    pick = {
        k: sample[k]
        for k in (
            "venue",
            "name",
            "vid",
            "category",
            "project",
            "area",
            "areaName",
            "time",
        )
    }
    pick.update(
        key=key,
        date=day,
        open=False,
        unpublished=True,
        price="",
        remaining=0,
        capacity=0,
        reason="等待发布",
    )
    return pick


def recognize(ocr, raw):
    with Image.open(io.BytesIO(raw)) as image:
        gray = image.convert("L").point(lambda x: 255 if x > 140 else 0, "1")
        buf = io.BytesIO()
        gray.save(buf, format="PNG")
    for source in (buf.getvalue(), raw):
        result = ocr.classification(source).strip().lower()
        if re.fullmatch("[a-z0-9]{4}", result):
            return result
    return ""


class Engine:
    def __init__(self, db, notify=None):
        self.db = db
        self.notify = notify
        self.file = db.root / "account.dpapi"
        self.api = None
        self.message = "请在电脑端导入登录抓包"
        self.venues = {}
        self.cache = {}
        self.slot_locks = {}
        self.settings = {
            "interval": 60,
            "desktop": True,
            **db.items("settings").get("app", {}),
        }
        self.tasks = db.items("task")
        self.orders = db.items("link")
        self.lock = asyncio.Lock()
        self.network = asyncio.Lock()
        self.challenge = {}
        self.bus = deque(maxlen=300)
        self.seq = 0
        self.ocr = None
        self.wake = asyncio.Event()
        self.ready = False

    def event(self, kind, payload=None):
        self.seq += 1
        self.bus.append((self.seq, kind, payload))

    def note(self, msg, kind="info"):
        n = dict(id=secrets.token_hex(8), msg=msg, kind=kind, at=time.time())
        self.db.put("notice", n["id"], n)
        self.event("notice", n)
        if self.settings["desktop"] and self.notify:
            try:
                self.notify(msg)
            except Exception:
                pass

    def save(self, t, msg=None, state=None):
        if state:
            t["state"] = state
        if msg and msg != t.get("message"):
            t["message"] = msg
            t["log"] = (t.get("log", []) + [dict(at=time.time(), msg=msg)])[-30:]
        self.db.put("task", t["id"], t)
        self.event("task", t["id"])

    async def connect(self, raw=None):
        async with self.lock:
            async with self.network:
                old = load_secret(self.file)
                try:
                    c = await asyncio.to_thread(extract, raw) if raw else old
                except Exception:
                    raise Problem(
                        "无法读取抓包，请导入含有效 checkLogin 的 mitmproxy 文件"
                    )
                if not c:
                    return
                if old and old["uid"] != c["uid"]:
                    raise Problem("账号与本机现有任务不一致，请使用原账号")
                api = BUPT(c)
                venues = await asyncio.to_thread(api.login)
                if raw:
                    save_secret(self.file, c)
                self.api = api
                self.venues = {v["id"]: v for v in venues}
                self.cache.clear()
                self.challenge.clear()
                self.ready = True
                self.message = "已连接"
                for t in self.tasks.values():
                    if t["state"] == "captcha":
                        self.save(t, "会话已更新，请继续候补", "paused")
                    if t["state"] == "auth":
                        self.save(t, "登录已恢复，请手动继续", "paused")
                self.event("auth")
                self.wake.set()

    def login_expired(self, message):
        self.ready = False
        self.challenge.clear()
        self.message = message
        for t in self.tasks.values():
            if t["state"] in ("watching", "captcha", "checking"):
                self.save(t, self.message, "auth")
        self.note(self.message, "error")
        self.event("auth")

    async def call(self, method, *args):
        async with self.network:
            if not self.ready:
                raise Expired(self.message)
            try:
                return await asyncio.to_thread(getattr(self.api, method), *args)
            except Expired as e:
                self.login_expired(str(e))
                raise

    def venue(self, sid):
        if sid not in self.venues:
            raise Problem("未找到场馆，请重新加载")
        return self.venues[sid]

    async def slots(self, sid, age=30, allow_empty=False):
        venue = self.venue(sid)
        async with self.slot_lock(sid):
            cached = self.cache.get(sid)
            if cached and time.time() - cached["at"] < age:
                return cached
            rows = await self.call("slots", venue)
            if not rows and allow_empty:
                return dict(at=time.time(), rows=[])
            if not rows:
                raise Problem("场馆暂未发布时段")
            result = dict(at=time.time(), rows=rows)
            self.cache[sid] = result
            self.event("slots", sid)
            return result

    def slot_lock(self, sid):
        return self.slot_locks.setdefault(sid, asyncio.Lock())

    async def create(self, mode, keys, title, start_at=0):
        if not self.ready:
            raise Problem(self.message)
        keys = list(dict.fromkeys(keys))
        if not keys or (mode == "book" and len(keys) != 1):
            raise Problem("请选择正确数量的时段")
        pool = {}
        for sid in dict.fromkeys(k.split(":")[0] for k in keys):
            pool.update({s["key"]: s for s in (await self.slots(sid))["rows"]})
        picks = [resolve_pick(k, pool, mode) for k in keys]
        if any(slot_time(s, True) <= now() for s in picks):
            raise Problem("场次已结束，请重新选择")
        if start_at and (
            mode != "advance"
            or any(start_at >= slot_time(s, True).timestamp() for s in picks)
        ):
            raise Problem("开始监控时间应早于所有所选场次的结束时间")
        if mode == "advance" and len(set(map(target_identity, picks))) != len(picks):
            raise Problem("请移除重复选择的预订场次")
        if mode == "book" and not (picks[0]["open"] and picks[0]["remaining"]):
            raise Problem("该时段当前不可预约")
        if any(
            t["mode"] == mode
            and (
                [x["key"] for x in t["picks"]] == keys
                or (
                    mode == "advance"
                    and list(map(target_identity, t["picks"]))
                    == list(map(target_identity, picks))
                )
            )
            and t["state"]
            in ("watching", "checking", "sending", "captcha", "uncertain")
            for t in self.tasks.values()
        ):
            raise Problem("相同任务已存在")
        t = dict(
            id=secrets.token_hex(8),
            mode=mode,
            title=title.strip() or picks[0]["name"],
            created=time.time(),
            picks=picks,
            state="watching",
            seen={},
            start_at=start_at,
            due=start_at,
            last=None,
            log=[],
        )
        self.tasks[t["id"]] = t
        self.save(t, "等待开始监控" if start_at > time.time() else "等待查询")
        self.wake.set()
        return t

    def control(self, tid, action):
        t = self.tasks.get(tid)
        if not t:
            raise Problem("任务不存在")
        if t["state"] in ("sending", "checking", "reconcile"):
            raise Problem("正在核对或提交订单，请稍后再试")
        if action == "delete" and t["state"] == "payment":
            raise Problem("请先核实付款结果")
        if action == "delete":
            if t["state"] == "uncertain":
                raise Problem("请先核实订单后停止任务")
            self.db.delete("task", tid)
            self.tasks.pop(tid)
            self.event("task", tid)
        elif action == "stop" and t["state"] not in ("done", "payment"):
            self.save(t, "已停止", "stopped")
        elif action == "pause" and t["state"] in ("watching", "captcha"):
            self.save(t, "已暂停", "paused")
        elif action == "resume" and t["state"] in ("paused", "auth") and self.ready:
            t.update(due=t.get("start_at", 0))
            self.save(
                t, "等待开始监控" if t["due"] > time.time() else "继续监控", "watching"
            )
        elif action == "verify" and t["state"] == "uncertain" and self.ready:
            t.update(due=0)
            self.save(t, "重新核对订单", "reconcile")
        else:
            raise Problem("当前状态不支持该操作")
        self.challenge.pop(tid, None)
        self.wake.set()

    async def recovery_orders(self, venue_name):
        """Look for a missing acknowledgement only after submission."""
        result = []
        known = set()
        for page in range(1, 51):
            rows = await self.call("orders", page)
            if not rows or all(o["id"] in known for o in rows):
                break
            for o in rows:
                if o["id"] in known:
                    continue
                known.add(o["id"])
                if o["name"] == venue_name and o["state"] in (0, 1, 6):
                    if not o["times"]:
                        o = await self.call("detail", o["id"])
                    if o["state"] not in (0, 1, 6):
                        continue
                    if not o["times"]:
                        raise Problem("已有订单时间无法核实，请检查预约列表")
                    result.append(o)
            if len(rows) < 10:
                break
        else:
            raise Problem("订单过多，无法核实提交结果")
        return result

    def finish(self, t, order):
        if order["state"] == 6:
            state, msg = "payment", "待付款，请手动完成支付"
        elif order["state"] == 1:
            state, msg = "done", "预约成功"
        else:
            state, msg = "done", "订单状态 · " + order["label"]
        t.update(order=order["id"], due=time.time() + 30)
        self.save(t, msg, state)
        self.note(label(t["target"]) + " · " + msg, state)
        self.event("orders")

    async def reconcile(self, t):
        try:
            if t.get("order"):
                order = await self.call("detail", t["order"])
            else:
                s = t["target"]
                candidates = [
                    o
                    for o in await self.recovery_orders(s["name"])
                    if any(
                        x["date"] == s["date"]
                        and x["time"] == s["time"]
                        and (
                            not s.get("areaName") or x.get("areaName") == s["areaName"]
                        )
                        for x in o["times"]
                    )
                ]
                if len(candidates) != 1:
                    raise Problem("无法确认")
                order = candidates[0]
            self.finish(t, order)
        except Exception:
            self.save(t, "提交结果待核实，已暂停，请检查我的预约", "uncertain")
            self.note(label(t["target"]) + " · 请核对订单", "error")

    async def manual(self, t, prepared, raw):
        self.challenge[t["id"]] = (prepared, raw, time.time())
        self.save(t, "请手动输入验证码", "captcha")
        self.note(label(t["target"]) + " · 需要输入验证码", "captcha")

    async def send(self, t, prepared, code):
        if slot_time(t["target"], True) <= now():
            self.save(t, "目标时段已过", "watching")
            return
        self.save(t, "提交中", "sending")
        try:
            oid, url = await self.call("submit", prepared, code)
        except (Rejected, Expired) as e:
            # Only an explicit rejection can make another attempt eligible.
            self.save(t, str(e), "checking")
            raise
        except Exception:
            await self.reconcile(t)
            return
        t["order"] = oid
        self.save(t, "订单已创建，核实状态", "reconcile")
        if url:
            self.orders[oid] = protect(url.encode()).hex()
            self.db.put("link", oid, self.orders[oid])
        self.cache.pop(t["target"]["venue"], None)
        await self.reconcile(t)

    async def attempt(self, t, s):
        t["target"] = s
        self.save(t, "正在验证场次", "checking")
        prepared = await self.call("prepare", s)
        for attempt in range(2 if self.ocr else 0):
            raw = await self.call("captcha", prepared)
            try:
                code = (
                    await asyncio.to_thread(recognize, self.ocr, raw)
                    if self.ocr
                    else ""
                )
            except Exception:
                code = ""
            if not code:
                continue
            try:
                await self.send(t, prepared, code)
                return
            except Rejected as e:
                if "验证码" not in str(e):
                    raise
        await self.manual(t, prepared, await self.call("captcha", prepared))

    async def answer(self, tid, answer):
        async with self.lock:
            if tid not in self.challenge or self.tasks[tid]["state"] != "captcha":
                raise Problem("验证码已失效")
            t = self.tasks[tid]
            prepared, raw, at = self.challenge.pop(tid)
            self.save(t, "正在验证场次", "checking")
            try:
                if time.time() - at > 120 or not answer:
                    await self.manual(t, prepared, await self.call("captcha", prepared))
                    return
                await self.send(t, prepared, answer)
            except Exception as e:
                await self.problem(t, e)

    async def poll(self, t):
        if t["state"] not in ("reconcile", "payment", "watching"):
            return
        if t["state"] == "watching" and time.time() < t.get("start_at", 0):
            return
        if t["state"] == "reconcile":
            await self.reconcile(t)
            return
        if t["state"] == "payment":
            order = await self.call("detail", t["order"])
            if order["state"] != 6:
                self.finish(t, order)
            else:
                t["due"] = time.time() + 30
                self.save(t)
            return
        picks = [s for s in t["picks"] if slot_time(s, True) > now()]
        if not picks:
            self.save(t, "所有时段已结束", "expired")
            return
        current = {}
        interval = self.settings["interval"]
        advance = t["mode"] == "advance" or any(s.get("unpublished") for s in picks)
        for sid in dict.fromkeys(s["venue"] for s in picks):
            age = min(10, interval - 1)
            if t.get("start_at") and not t["last"]:
                age = min(age, time.time() - t["start_at"])
            try:
                snap = await self.slots(sid, age, allow_empty=advance)
            except NotOpen:
                if not advance:
                    raise
                continue
            current.update({s["key"]: s for s in snap["rows"]})
        if t["state"] != "watching":
            return
        available = []
        matches = {}
        if advance:
            for row in current.values():
                matches.setdefault(target_identity(row), []).append(row)
        for s in picks:
            if advance:
                candidates = matches.get(target_identity(s), [])
                if len(candidates) > 1:
                    raise Problem("同一场地有多个匹配时段，请重新核对")
                fresh = candidates[0] if candidates else None
            else:
                fresh = current.get(s["key"])
            if not fresh:
                s.update(
                    open=False,
                    reason="等待发布" if advance else "未找到该时段",
                    remaining=0,
                    unpublished=advance,
                )
                continue
            s.update(fresh)
            s["unpublished"] = False
            free = s["open"] and s["remaining"] > 0 and slot_time(s, True) > now()
            if free:
                available.append(s)
                if not t["seen"].get(s["key"]) and t["mode"] == "alert":
                    self.note(label(s) + f" · 有 {s['remaining']} 个空位", "free")
            t["seen"][s["key"]] = free
        t.update(last=time.time(), due=time.time() + interval, failures=0)
        if not available or t["mode"] == "alert":
            if t["mode"] == "book":
                self.save(t, "暂时无余量", "stopped")
            elif advance and not available:
                if all(s.get("unpublished") for s in picks):
                    self.save(t, "等待场次发布")
                elif not any(s["open"] for s in picks):
                    self.save(t, "等待开放预约")
                else:
                    self.save(t, "已开放，等待空位")
            else:
                self.save(t, "有可约场次" if available else "等待空位")
            return
        # School validation alone determines whether overlapping bookings are allowed.
        if advance:
            self.save(t, "已开放且有空位，准备预约")
        await self.attempt(t, available[0])

    async def problem(self, t, e):
        if t["state"] in ("sending", "reconcile"):
            await self.reconcile(t)
            return
        if isinstance(e, Expired) or not self.ready:
            if t["state"] != "payment":
                self.save(t, self.message, "auth")
            return
        msg = str(e) if isinstance(e, Problem) else "网络或数据异常"
        if t["state"] == "payment":
            t["due"] = time.time() + 60
            self.save(t, "付款状态暂时无法刷新")
            return
        if t["mode"] == "advance" and isinstance(e, NotOpen):
            if t.get("target"):
                t["target"]["open"] = False
                self.cache.pop(t["target"]["venue"], None)
            t["due"] = time.time() + self.settings["interval"]
            self.save(t, "等待开放预约", "watching")
            return
        if (
            t.get("target")
            and isinstance(e, Rejected)
            and any(
                x in msg
                for x in ("已满", "余量不足", "名额不足", "已被预约", "剩余不足")
            )
        ):
            self.cache.pop(t["target"]["venue"], None)
            t["due"] = time.time() + self.settings["interval"]
            self.save(t, msg, "stopped" if t["mode"] == "book" else "watching")
        elif isinstance(e, Problem) or t["mode"] == "book":
            if isinstance(e, Rejected):
                msg = "场馆系统返回：" + msg
            self.save(t, msg, "paused")
            self.note(t["title"] + " · " + msg, "error")
        else:
            t["failures"] = min(6, t.get("failures", 0) + 1)
            wait = min(900, self.settings["interval"] * 2 ** t["failures"])
            t["due"] = time.time() + wait
            self.save(t, f"{msg}，{wait} 秒后重试", "watching")

    async def run(self):
        for t in self.tasks.values():
            if t["state"] in ("sending", "reconcile"):
                self.save(t, "恢复中，核实上次订单", "reconcile")
            elif t["state"] in ("checking", "captcha"):
                self.save(t, "上次验证已中断，请继续", "paused")
        while True:
            self.wake.clear()
            for tid, t in list(self.tasks.items()):
                if not self.ready:
                    break
                if (
                    t["state"] == "captcha"
                    and tid in self.challenge
                    and time.time() - self.challenge[tid][2] > 180
                ):
                    self.control(tid, "pause")
                    self.note(t["title"] + " · 验证码已过期，请继续任务")
                if (
                    t["state"] not in ("watching", "reconcile", "payment")
                    or t["due"] > time.time()
                ):
                    continue
                async with self.lock:
                    if tid not in self.tasks or t["state"] not in (
                        "watching",
                        "reconcile",
                        "payment",
                    ):
                        continue
                    try:
                        await self.poll(t)
                    except Exception as exc:
                        if tid in self.tasks and t["state"] not in (
                            "paused",
                            "stopped",
                        ):
                            await self.problem(t, exc)
            try:
                await asyncio.wait_for(self.wake.wait(), 1)
            except asyncio.TimeoutError:
                pass
