"""BUPT H5 adapter. Session, signing and slot mappings adapted from Zhubaoheng/gym-book-skill."""

import hashlib
import html
import json
import re
import secrets
import time
from datetime import datetime
from urllib.parse import urlencode, urlsplit
from zoneinfo import ZoneInfo

import requests

TZ = ZoneInfo("Asia/Shanghai")
BASE = "https://byty.bupt.edu.cn/bdlp_h5_fitness_test"
VIEW = BASE + "/view/stadium/"
API = BASE + "/public/index.php/"
STATUS = {
    0: "待确认",
    1: "已预约",
    2: "已核销",
    3: "已取消",
    4: "未核销",
    5: "已拒绝",
    6: "待支付",
}


class Problem(Exception):
    pass


class Expired(Problem):
    pass


class Rejected(Problem):
    """An explicit rejection, distinct from a lost acknowledgement."""


class NotOpen(Rejected):
    """A published interval has not reached its release time yet."""


def sign(form, salt="rDJiNB9j7vD2"):
    text = "".join(k + str(form[k]) for k in sorted(form))
    return hashlib.md5((text + salt).encode()).hexdigest()


def text(value):
    return html.unescape(re.sub("<[^>]*>", " ", str(value or ""))).strip()[:2000]


def now():
    return datetime.now(TZ)


def slot_time(s, end=False):
    t = s["time"].split("-")[int(end)].strip()
    return datetime.strptime(s["date"] + " " + t, "%Y-%m-%d %H:%M").replace(tzinfo=TZ)


def flatten(venue, cfg, data):
    rows = []
    if "time_slot_list" in data:
        for period in data["time_slot_list"]:
            for item in period["slots"]:
                rows.append((period, item))
    elif "interval" in data:
        for day in data["interval"]:
            for group in day["list"]:
                for item in group:
                    rows.append((dict(item, week_name=day["week"]), item))
    else:
        raise Problem("场次数据结构发生变化")
    slots = []
    for period, item in rows:
        cap = int(item.get("max_count", item.get("max")))
        used = int(item["selected"])
        if min(cap, used) < 0:
            raise Problem("场次容量异常")
        legacy = "interval" in data and "time_slot_list" not in data
        active = (
            str(item["is_open"]) == "1" if legacy else item["status"] == "available"
        )
        can = str(data.get("is_can_choose", 1)) == "1"
        area = str(item.get("column_id", item.get("area_id", "")))
        if not area or not item.get("interval_id"):
            raise Problem("场次缺少区域或时段编号")
        s = dict(
            venue=venue["id"],
            name=venue["name"],
            project=cfg["project"],
            category=cfg["category"],
            vid=cfg["vid"],
            area=area,
            areaName=item.get("area_name") or venue["name"],
            interval=str(item["interval_id"]),
            date=period["date"],
            time=period.get("time_range") or item["interval_time"],
            week=str(period["week"]),
            weekName=period["week_name"],
            price=str(item["price"]) if item.get("price") is not None else "",
            capacity=cap,
            remaining=max(0, cap - used),
            selected=used,
        )
        s["key"] = ":".join(
            s[k] for k in ("venue", "vid", "category", "date", "interval", "area")
        )
        s["ended"] = slot_time(s, True) <= now()
        s["open"] = active and can and not s["ended"]
        s["reason"] = (
            text(data.get("is_can_choose_tips"))
            if not can
            else text(item.get("lock_reason"))
            if not active
            else ""
        )
        slots.append(s)
    return slots


def summary(item):
    state = int(item["audit_status"])
    times = []
    for d in item.get("details") or item.get("detail") or []:
        if isinstance(d, dict) and d.get("date") and d.get("interval_time"):
            times.append(
                dict(
                    date=d["date"],
                    time=d["interval_time"],
                    areaName=d.get("area_name", ""),
                )
            )
    return dict(
        id=str(item["order_id"]),
        name=item["stadium_name"],
        state=state,
        label=STATUS.get(state, "待核实"),
        times=times,
        price=item.get("price"),
    )


def load_ocr():
    import ddddocr

    return ddddocr.DdddOcr(show_ad=False)


class BUPT:
    def __init__(self, creds):
        self.creds = creds
        self.session = requests.Session()
        self.session.headers.update(
            {
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/132.0.0.0 Safari/537.36 MicroMessenger/7.0.20",
                "Origin": "https://byty.bupt.edu.cn",
                "X-Requested-With": "XMLHttpRequest",
            }
        )
        self.numbers = {}
        self.order_times = {}
        self.details_cache = {}

    def post(self, path, form, ref="home.html"):
        response = self.session.post(
            API + path,
            data=form,
            headers={"Referer": VIEW + ref},
            timeout=(5, 12),
            allow_redirects=False,
        )
        if response.status_code in (401, 403):
            raise Expired("登录失效或访问受限，请重新验证")
        response.raise_for_status()
        doc = response.json()
        if not isinstance(doc, dict) or "status" not in doc:
            raise Problem("服务器响应异常")
        if doc["status"] != 1:
            info = str(doc.get("info", ""))
            if "登录" in info or "token" in info.lower() or "登陆" in info:
                raise Expired("登录已失效，请在电脑上重新导入")
            if path.endswith(
                ("/getInterval", "/chooseVerify", "/addOrder", "/getVenueConfig")
            ) and any(
                phrase in info
                for phrase in (
                    "未到预约时间",
                    "未到开放时间",
                    "尚未开放",
                    "暂未开放",
                    "未开始预约",
                    "预约尚未开始",
                    "还未开放预约",
                    "预约时间未到",
                )
            ):
                raise NotOpen("场次暂未开放预约")
            if not re.fullmatch(r"[\u4e00-\u9fff，。！、：；（）! ]{1,80}", info):
                if "冲突" in info and path.endswith(("/chooseVerify", "/addOrder")):
                    raise Rejected("预约冲突，请在小程序核对场次")
                if path.endswith("/addOrder"):
                    raise Problem("预约返回异常，需核实订单")
                info = "场馆系统拒绝请求，请在小程序核对"
            raise Rejected(info)
        return doc.get("data")

    def identity(self):
        form = dict(
            self.creds, timestamp=str(int(time.time())), nonce=secrets.token_hex(3)
        )
        form["sign"] = sign(form)
        return form

    def login(self):
        form = dict(self.identity(), term_id="", id="")
        self.post("index/Index/checkLogin", form, "bjyd.html?" + urlencode(form))
        return self.catalog()

    def catalog(self):
        d = self.post("index/Stadium/getStadiumList", self.identity())
        venues = []
        for i in d["stadium"]:
            name = i["name"]
            kind = next(
                (
                    k
                    for k in ["健身", "羽毛球", "游泳", "台球", "网球", "乒乓球"]
                    if k in name
                ),
                "其他",
            )
            if "羽毛" in name:
                kind = "羽毛球"
            url = i.get("cover", "")
            venues.append(
                dict(
                    id=str(i["id"]),
                    name=name,
                    location=i.get("location", ""),
                    kind=kind,
                    campus="沙河"
                    if "沙河" in name + i.get("location", "")
                    else "西土城",
                    cover=url
                    if urlsplit(url).hostname == "data-ps798.lptiyu.com"
                    and url.startswith("https://")
                    else "",
                )
            )
        if not venues:
            raise Problem("未获取到场馆")
        return venues

    def details(self, venue):
        sid = venue["id"]
        cached = self.details_cache.get(sid)
        if cached and time.time() - cached[0] < 600:
            return cached[1]
        d = self.post(
            "index/Stadium/getStadiumDetails", {"id": sid}, "detail.html?id=" + sid
        )
        configs = []
        for ent in d["venue"]:
            for vid in dict.fromkeys(
                str(e["venue_id"]) for e in ent.get("list", []) if e.get("venue_id")
            ):
                configs.append(
                    dict(
                        vid=vid,
                        category=str(ent["category_id"]),
                        project=ent["name"],
                        areas=d["user_range"],
                    )
                )
        result = dict(
            configs=configs,
            description=text(d.get("details")),
            facilities=text(d.get("facilities")),
            services=text(d.get("services")),
        )
        self.details_cache[sid] = (time.time(), result)
        return result

    def slots(self, venue):
        # getStadiumDetails also switches the active venue in the H5 session.
        # Keep that request adjacent to getInterval even with a warm metadata cache.
        self.details_cache.pop(venue["id"], None)
        result = []
        for cfg in self.details(venue)["configs"]:
            params = dict(
                venue_id=cfg["vid"],
                stadium_id=venue["id"],
                user_range=cfg["areas"],
                category_id=cfg["category"],
            )
            d = self.post(
                "stadium/interval/getInterval",
                params,
                "choose.html?" + urlencode(params),
            )
            result.extend(flatten(venue, cfg, d))
        return list({s["key"]: s for s in result}.values())

    def orders(self, page=1):
        data = self.post("index/stadium/mySubscribe", {"p": page}, "mine.html")
        if not isinstance(data, list):
            raise Problem("无法核对订单列表")
        result = []
        for r in data:
            row = summary(r)
            self.numbers[row["id"]] = r.get("order_num") or ""
            # The list omits times. Reuse only the immutable order lines, never
            # the status or a QR code, and only for the same order number.
            if row["state"] in (0, 1, 6) and not row["times"]:
                row["times"] = self.order_times.get(
                    (row["id"], self.numbers[row["id"]]), []
                )
            result.append(row)
        return result

    def detail(self, oid, include_code=False):
        number = self.numbers.get(oid, "")
        q = {"order_id": "" if number else oid, "order_num": number}
        d = self.post(
            "index/stadium/orderDetails",
            q,
            "order.html?" + urlencode({"orderNum": number} if number else {"id": oid}),
        )
        order = summary(d)
        if order["id"] != oid:
            raise Problem("订单校验失败")
        self.numbers[oid] = d.get("order_num") or number
        if order["times"] and self.numbers[oid]:
            self.order_times[(oid, self.numbers[oid])] = order["times"]
        if include_code:
            return (
                d.get("qrcode")
                if order["state"] == 1
                and any(slot_time(t, True) > now() for t in order["times"])
                else None
            )
        return order

    def cancel(self, oid):
        order = self.detail(oid)
        if order["state"] not in (1, 6):
            raise Problem("此订单当前不能取消")
        number = self.numbers[oid]
        self.post(
            "index/stadium/cancelOrder",
            dict(
                order_num=number,
                order_id="" if number else oid,
                school_id=self.creds["school_id"],
            ),
            "order.html",
        )
        return self.detail(oid)

    def prepare(self, s):
        # A different venue query must never replace this captcha's session.
        booking = BUPT(self.creds)
        booking.login()
        booking.post("index/Stadium/checkBlack", {})
        rows = booking.slots({"id": s["venue"], "name": s["name"]})
        fresh = next(
            (r for r in rows if r["key"] == s["key"] and r["time"] == s["time"]), None
        )
        if not fresh or not fresh["open"] or not fresh["remaining"]:
            raise Rejected("余量不足")
        return booking, booking.prepare_verified(fresh)

    def prepare_verified(self, s):
        if not s["price"]:
            raise Problem("场次价格未知，请手动核实")
        details = dict(
            date=s["date"],
            week=s["week"],
            week_msg=s["weekName"],
            area_name=s["areaName"],
            interval_time=s["time"],
            interval_id=s["interval"],
            area_id=s["area"],
            price=s["price"],
        )
        common = dict(stadium_id=s["venue"], venue_id=s["vid"])
        selected = json.dumps([details], ensure_ascii=False, separators=(",", ":"))
        self.post(
            "index/stadium/chooseVerify",
            dict(common, selected=selected, is_academy="1", ids=""),
            "choose.html",
        )
        cfg = dict(common, category_id=s["category"])
        ref = "confirm.html?" + urlencode(
            dict(
                cfg,
                project_name=s["project"],
                list=selected,
                name=s["name"],
                is_academy=1,
                academy_name="",
                mark="",
                price=s["price"],
                p_count=0,
                ids="",
            )
        )
        info = self.post("index/Stadium/getVenueConfig", cfg, ref)["info"]
        if info.get("isCanAppoint") not in (True, 1, "1") or info.get("needRemark") in (
            1,
            "1",
        ):
            raise Problem("该场次需要在小程序核实预约资格或补充信息")
        vip = self.post(
            "index/Stadium/vipInfo",
            dict(venue_id=s["vid"], student_num=self.creds["student_num"]),
            ref,
        )
        form = dict(
            cfg,
            stadium_name=s["name"],
            project_name=s["project"],
            is_academy="1",
            academy_name="",
            mark="",
            uids="",
            is_vip="1" if str(vip.get("vip_status")) == "2" else "0",
        )
        if form["is_vip"] == "0":
            form["pay_type"] = "1"
        form.update({f"details[0][{k}]": v for k, v in details.items()})
        return form, ref

    def captcha(self, prepared):
        booking, (_, ref) = prepared
        import random

        form = dict(r=str(random.random()), t=str(int(time.time())))
        form["sign"] = sign(dict(form, uid=self.creds["uid"]), "Lptiyu_123!%$")
        r = booking.session.get(
            API + "index/index/captcha",
            params=form,
            headers={"Referer": VIEW + ref},
            timeout=10,
            allow_redirects=False,
        )
        r.raise_for_status()
        if not r.headers.get("Content-Type", "").startswith("image/"):
            raise Problem("验证码暂不可用")
        return r.content

    def submit(self, prepared, code):
        booking, (form, ref) = prepared
        data = booking.post("index/Stadium/addOrder", dict(form, captcha=code), ref)
        oid = str(data.get("order_id") or "")
        if not oid:
            raise Problem("订单待核对")
        url = data.get("pay_url") or ""
        u = urlsplit(url)
        if u.scheme != "https" or u.netloc != "byty.bupt.edu.cn":
            url = ""
        return oid, url
