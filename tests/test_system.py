import asyncio
import time
from datetime import timedelta
from unittest.mock import Mock

import pytest
from starlette.testclient import TestClient

from gym.engine import Engine
from gym.security import Pairing, tls_files
from gym.storage import Store
from gym.upstream import BUPT, Expired, NotOpen, Problem, Rejected, flatten, now
from gym.web import create_app


def slot(ix=1, remaining=1):
    return dict(
        venue="1",
        name="健身房",
        key="1:" + str(ix),
        interval=str(ix),
        open=True,
        remaining=remaining,
        date=(now() + timedelta(days=ix)).date().isoformat(),
        time="18:00-19:00",
    )


class Fake:
    def __init__(self):
        self.rows = [slot(), slot(2)]
        self.existing = []
        self.writes = []
        self.reads = 0
        self.status = 1
        self.lost = False

    def slots(self, venue):
        self.reads += 1
        return [dict(s) for s in self.rows]

    def orders(self, page):
        return self.existing[:]

    def prepare(self, s):
        return s

    def captcha(self, prepared):
        return b"image"

    def submit(self, s, code):
        self.writes.append(s["key"])
        oid = str(len(self.existing) + 1)
        self.existing.append(
            dict(id=oid, name=s["name"], times=[s], state=self.status, label="已预约")
        )
        if self.lost:
            raise TimeoutError
        return oid, "https://byty.bupt.edu.cn/test"

    def detail(self, oid, qr=False):
        return self.existing[int(oid) - 1]


@pytest.fixture
def engine(tmp_path, monkeypatch):
    db = Store(tmp_path)
    e = Engine(db)
    e.api = Fake()
    e.ready = True
    e.ocr = object()
    e.venues = {"1": {"id": "1", "name": "健身房"}}
    monkeypatch.setattr("gym.engine.recognize", lambda *args: "abcd")
    yield e
    db.engine.dispose()


def run(coro):
    return asyncio.run(coro)


def task(e, mode="standby", keys=None):
    return run(e.create(mode, keys or ["1:1", "1:2"], "测试"))


def test_full_release_priority_once(engine):
    e = engine
    for s in e.api.rows:
        s["remaining"] = 0
    t = task(e, keys=["1:2", "1:1"])
    run(e.poll(t))
    assert not e.api.writes
    for s in e.api.rows:
        s["remaining"] = 1
    e.cache.clear()
    run(e.poll(t))
    run(e.poll(t))
    assert e.api.writes == ["1:2"] and t["state"] == "done"
    assert e.db.items("task")[t["id"]]["order"] == "1"


def template():
    return dict(
        slot(),
        vid="4",
        category="2",
        area="8",
        areaName="一号场",
        project="羽毛球",
        price="10",
        capacity=5,
    )


def test_advance_unpublished_to_open_after_restart(engine):
    e = engine
    sample = template()
    e.api.rows = [sample]
    date = slot(4)["date"]
    key = "1:plan:" + date + ":" + sample["key"]
    t = task(e, "advance", [key])
    run(e.poll(t))
    assert t["message"] == "等待场次发布" and "interval" not in t["picks"][0]
    assert not t["picks"][0]["price"]
    resumed = Engine(e.db)
    resumed.api, resumed.ready, resumed.venues, resumed.ocr = (
        e.api,
        True,
        e.venues,
        e.ocr,
    )
    t = resumed.tasks[t["id"]]
    real = dict(sample, key="1:live", date=date, interval="987", price="20", open=False)

    def cycle(rows):
        resumed.cache.clear()
        resumed.api.rows = rows
        run(resumed.poll(t))

    cycle([])
    cycle(
        [
            sample,
            dict(real, area="9", open=True),
            dict(real, key="1:other", time="18:00-19:30", open=True),
        ]
    )
    assert t["message"] == "等待场次发布"
    cycle([real])
    assert t["message"] == "等待开放预约"
    cycle([dict(real, open=True, remaining=0)])
    assert t["message"] == "已开放，等待空位" and not e.api.writes
    cycle([dict(real, open=True)])
    cycle([dict(real, open=True)])
    assert e.api.writes == ["1:live"] and t["state"] == "done"
    assert t["target"]["price"] == "20" and t["target"]["interval"] == "987"


def test_advance_scheduled_api(engine, monkeypatch):
    e = engine
    e.api.rows = [dict(template(), open=False)]
    start = int(time.time()) + 3600
    headers = {"X-Gym": "1"}
    body = dict(keys=["1:1"], mode="advance", start_at=start)
    with TestClient(
        create_app(e, Pairing(e.db, "127.0.0.1"), False),
        base_url="http://127.0.0.1:8432",
        client=("127.0.0.1", 1111),
    ) as pc:
        assert (
            pc.post("/api/v1/bookings", json=body, headers=headers).status_code == 409
        )
        assert (
            pc.post(
                "/api/v1/tasks",
                json=dict(body, start_at=start + 86400 * 3),
                headers=headers,
            ).status_code
            == 409
        )
        res = pc.post("/api/v1/tasks", json=body, headers=headers)
        assert res.status_code == 200
        t = e.tasks[res.json()["id"]]
        for action in ("pause", "resume"):
            assert (
                pc.patch(
                    "/api/v1/tasks/" + t["id"], json={"action": action}, headers=headers
                ).status_code
                == 200
            )
        pc.put(
            "/api/v1/settings", json=dict(interval=30, desktop=False), headers=headers
        ).raise_for_status()
    assert t["due"] == start
    e.api.rows[0].update(open=True, key="1:new")
    reads = e.api.reads
    run(e.poll(t))
    assert e.api.reads == reads and not e.api.writes
    monkeypatch.setattr("gym.engine.time.time", lambda: start + 1)
    run(e.poll(t))
    assert e.api.writes == ["1:new"]


def test_advance_multiple_candidates_and_rejection(engine):
    e = engine
    e.api.rows = [dict(slot(), open=False), dict(slot(2), open=False)]
    t = task(e, "advance", ["1:2", "1:1"])
    run(e.poll(t))
    assert not e.api.writes
    for s in e.api.rows:
        s["open"] = True
    e.cache.clear()
    prepare = e.api.prepare
    e.api.prepare = Mock(side_effect=NotOpen("尚未开放预约"))
    with pytest.raises(Rejected) as err:
        run(e.poll(t))
    run(e.problem(t, err.value))
    assert t["state"] == "watching" and not e.api.writes
    e.api.prepare = prepare
    run(e.poll(t))
    run(e.poll(t))
    assert e.api.writes == ["1:2"]


def test_release_time_in_server_error():
    b = BUPT({})
    b.session.post = Mock()
    b.session.post.return_value.json.return_value = {
        "status": 0,
        "info": "尚未开放，请在 08:00 后预约",
    }
    with pytest.raises(NotOpen):
        b.post("index/stadium/chooseVerify", {})


def test_advance_never_substitutes_or_books_expired_slots(engine):
    e = engine
    e.api.rows = [template()]
    for key in ["1:plan:2026-02-30:1:1", "1:plan:2099-01-01:1:missing"]:
        with pytest.raises(Problem):
            task(e, "advance", [key])
    key = "1:plan:" + slot(3)["date"] + ":1:1"
    with pytest.raises(Problem):
        task(e, "book", [key])
    t = task(e, "advance", [key])
    t["picks"][0]["date"] = (now() - timedelta(days=1)).date().isoformat()
    run(e.poll(t))
    assert t["state"] == "expired" and not e.api.writes


def test_independent_tasks_on_different_dates(engine):
    e = engine
    a = task(e, keys=["1:1"])
    b = task(e, keys=["1:2"])
    run(e.poll(a))
    run(e.poll(b))
    assert e.api.writes == ["1:1", "1:2"]


@pytest.mark.parametrize(
    "mode,manual", [("book", False), ("standby", False), ("standby", True)]
)
@pytest.mark.parametrize("venue", ["鸿雁健身房", "健身房"])
def test_time_overlap_is_decided_by_school(engine, mode, manual, venue):
    e = engine
    e.api.rows[0]["time"] = "19:00-20:00"
    other = dict(slot(), name=venue, time="18:00-19:30")
    e.api.existing.append(
        dict(id="1", name=venue, times=[other], state=1, label="已预约")
    )
    e.api.orders = Mock(side_effect=AssertionError("no preflight order scan"))
    e.tasks["another"] = dict(
        state="payment", target=other, mode="standby", picks=[dict(other, key="2:3")]
    )
    if manual:
        e.ocr = None
    t = task(e, mode, ["1:1"] if mode == "book" else None)
    run(e.poll(t))
    if manual:
        assert t["state"] == "captcha"
        run(e.answer(t["id"], "abcd"))
    assert t["state"] == "done" and t["order"] == "2"
    assert e.api.writes == ["1:1"]
    e.api.orders.assert_not_called()


def test_server_can_reject_overlap(engine):
    e = engine
    t = task(e, "book", ["1:1"])
    e.api.submit = Mock(side_effect=Rejected("预约时段冲突"))
    with pytest.raises(Rejected) as rejected:
        run(e.poll(t))
    run(e.problem(t, rejected.value))
    assert t["state"] == "paused" and "场馆系统返回" in t["message"]
    run(e.poll(t))
    assert e.api.submit.call_count == 1
    assert not t.get("order")


def test_alert_transition_sharing_and_restart(engine):
    e = engine
    t = task(e, "alert", ["1:1"])
    u = task(e, "alert", ["1:2"])
    run(e.poll(t))
    run(e.poll(u))
    run(e.poll(t))
    assert e.api.reads == 1 and len(e.db.items("notice")) == 2
    for n in [0, 1, 1]:
        e.api.rows[0]["remaining"] = n
        e.cache.clear()
        run(e.poll(t))
    assert len(e.db.items("notice")) == 3 and not e.api.writes
    saved = Engine(e.db)
    assert saved.tasks[t["id"]]["seen"] == {"1:1": True}


def test_paid_flag_uses_audit_not_url(engine):
    e = engine
    t = task(e)
    run(e.poll(t))
    assert e.orders and t["state"] == "done"
    e.api.status = 6
    u = task(e, keys=["1:2"])
    run(e.poll(u))
    assert u["state"] == "payment"
    e.api.existing[1]["state"] = 1
    run(e.poll(u))
    assert u["state"] == "done" and len(e.api.writes) == 2


def test_unknown_acknowledgement(engine):
    e = engine
    e.api.lost = True
    t = task(e)
    run(e.poll(t))
    assert t["state"] == "done" and len(e.api.writes) == 1
    e.api.submit = Mock(side_effect=TimeoutError)
    b = task(e, keys=["1:2"])
    run(e.poll(b))
    assert b["state"] == "uncertain"
    run(e.poll(b))
    assert e.api.submit.call_count == 1
    with pytest.raises(Problem):
        e.control(b["id"], "resume")


def test_restart_sending_never_retries(engine):
    e = engine
    t = task(e)
    t["target"] = slot()
    e.save(t, "sending", "sending")
    new = Engine(e.db)
    new.api = e.api
    new.ready = True

    async def start():
        job = asyncio.create_task(new.run())
        for _ in range(30):
            if new.tasks[t["id"]]["state"] == "uncertain":
                break
            await asyncio.sleep(0.02)
        job.cancel()
        await asyncio.gather(job, return_exceptions=True)

    run(start())
    assert new.tasks[t["id"]]["state"] == "uncertain" and not e.api.writes


def test_manual_fallback(engine):
    e = engine
    e.ocr = None
    t = task(e)
    run(e.poll(t))
    assert t["state"] == "captcha" and not e.api.writes
    run(e.answer(t["id"], "abcd"))
    assert t["state"] == "done" and e.api.writes == ["1:1"]


def test_expiry_retry_pause(engine):
    e = engine
    t = task(e)
    run(e.problem(t, TimeoutError()))
    assert t["due"] > time.time() + 60
    e.control(t["id"], "pause")
    run(e.poll(t))
    assert not e.api.writes
    e.control(t["id"], "resume")
    e.api.slots = Mock(side_effect=Expired("登录失效"))
    e.cache.clear()
    with pytest.raises(Expired):
        run(e.poll(t))
    assert not e.ready and t["state"] == "auth"


def test_lost_seat(engine):
    e = engine
    t = task(e)
    e.api.submit = Mock(side_effect=Rejected("名额不足"))
    with pytest.raises(Rejected) as err:
        run(e.poll(t))
    run(e.problem(t, err.value))
    assert t["state"] == "watching" and e.api.submit.call_count == 1


def test_schema_mapping_and_session_refresh():
    v = dict(id="1", name="健身房")
    cfg = dict(vid="2", category="8", project="健身房", areas="[1]")
    item = dict(
        column_id="1",
        area_name="健身房",
        interval_id="123",
        max_count=60,
        selected=59,
        price=16,
        status="available",
        is_lock=1,
    )
    period = dict(
        date=slot()["date"],
        time_range="18:00-19:00",
        week="6",
        week_name="周六",
        slots=[item],
    )
    data = dict(is_can_choose=1, time_slot_list=[period])
    b = BUPT({})
    b.post = Mock(
        side_effect=lambda path, *args: (
            dict(
                venue=[dict(list=[dict(venue_id="2")], category_id=8, name="健身房")],
                user_range="[1]",
            )
            if path.endswith("getStadiumDetails")
            else data
        )
    )
    s = b.slots(v)[0]
    assert s["remaining"] == 1 and s["open"] and s["area"] == "1"
    b.slots(dict(id="4", name="其他"))
    b.slots(v)
    assert [c.args[0].split("/")[-1] for c in b.post.call_args_list] == [
        "getStadiumDetails",
        "getInterval",
    ] * 3
    item.update(selected=60)
    assert flatten(v, cfg, data)[0]["remaining"] == 0
    item.update(status="unavailable", selected=0)
    assert not flatten(v, cfg, data)[0]["open"]
    with pytest.raises(Problem):
        flatten(v, cfg, {})
    legacy = dict(
        interval=[
            dict(
                week="周六",
                list=[
                    [
                        dict(
                            item,
                            area_id="1",
                            date=period["date"],
                            week=6,
                            is_open=1,
                            max=60,
                            interval_time=period["time_range"],
                        )
                    ]
                ],
            )
        ]
    )
    assert flatten(v, cfg, legacy)[0]["open"]


def test_order_fields_and_cancellation():
    b = BUPT(dict(student_num="test", school_id="test"))
    s = dict(
        slot(),
        vid="3",
        category="8",
        project="健身房",
        area="1",
        areaName="健身房",
        week="6",
        weekName="周六",
        price="16",
    )
    b.post = Mock(
        side_effect=[
            [],
            {"info": {"isCanAppoint": True, "needRemark": 0}},
            {"vip_status": 2},
            {"order_id": "1", "pay_url": "https://byty.bupt.edu.cn/p"},
        ]
    )
    prepared = b.prepare_verified(s)
    assert b.submit((b, prepared), "abcd")[0] == "1"
    payload = b.post.call_args.args[1]
    assert (
        payload["details[0][price]"] == "16"
        and payload["is_vip"] == "1"
        and "pay_type" not in payload
    )
    d = dict(
        order_id="1",
        order_num="test",
        stadium_name="健身房",
        audit_status=1,
        details=[dict(date=s["date"], interval_time=s["time"])],
        qrcode="sample",
    )
    cancelled = dict(d, audit_status=3)
    b.post = Mock(side_effect=[d, d, [], cancelled, cancelled])
    assert b.detail("1", True) == "sample"
    assert b.cancel("1")["state"] == 3
    assert b.post.call_args_list[2].args[1]["order_num"] == "test"
    assert b.detail("1", True) is None


def test_pair_security_and_revocation(engine):
    ip = "192.168.0.2"
    tls_files(engine.db.root, ip)
    p = Pairing(engine.db, ip)
    app = create_app(engine, p, False)
    headers = {"X-Gym": "1"}
    with TestClient(
        app, base_url="https://" + ip + ":8433", client=("192.168.0.3", 2222)
    ) as phone:
        assert phone.get("/api/v1/tasks").status_code == 401
        assert phone.post("/api/v1/auth/import", headers=headers).status_code == 403
        p.issue()
        data = {"token": p.token, "name": "test"}
        assert phone.post("/api/v1/pair", json=data, headers=headers).status_code == 200
        assert phone.post("/api/v1/pair", json=data, headers=headers).status_code == 409
        assert phone.get("/api/v1/tasks").status_code == 200
        assert phone.get("/api/v1/admin/devices").status_code == 403
        p.revoke(next(iter(p.devices)))
        assert phone.get("/api/v1/tasks").status_code == 401
    with TestClient(
        app, base_url="http://127.0.0.1:8432", client=("127.0.0.1", 1234)
    ) as pc:
        assert (
            pc.get(
                "/api/v1/tasks", headers={"Origin": "https://example.net"}
            ).status_code
            == 403
        )
        assert (
            pc.post(
                "/api/v1/tasks",
                headers=headers,
                json={"keys": ["1:1"], "mode": "alert"},
            ).status_code
            == 200
        )
        assert len(pc.get("/api/v1/tasks").json()) == 1
