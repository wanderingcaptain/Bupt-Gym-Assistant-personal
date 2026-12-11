"""Regression tests with synthetic captures, sessions and orders. No network access."""

import asyncio
import gzip
from datetime import timedelta
from unittest.mock import Mock
from urllib.parse import urlencode

import pytest
from starlette.testclient import TestClient

from gym.capture import extract
from gym.engine import Engine
from gym.security import Pairing
from gym.storage import Store, load_secret
from gym.upstream import BUPT, now
from gym.web import create_app


def encode(value):
    if isinstance(value, bytes):
        data, tag = value, b","
    else:
        data = b"".join(encode(k) + encode(v) for k, v in value.items())
        tag = b"}"
    return str(len(data)).encode() + b":" + data + tag


def sample(host=b"byty.bupt.edu.cn", good=True):
    return encode(
        {
            b"request": {
                b"host": host,
                b"path": b"/public/index.php/index/Index/checkLogin",
                b"content": urlencode(
                    dict(
                        uid="demo",
                        token="example-test-token",
                        student_num="87654321",
                        card_id="0123",
                        school_id="01",
                        other="discard",
                    )
                ).encode(),
            },
            b"response": {
                b"content": gzip.compress(b'{"status":1}' if good else b'{"status":0}')
            },
        }
    )


def test_capture_import_and_local_credential_protection(tmp_path, monkeypatch):
    for bad in [sample(b"other.test"), sample(good=False), sample()[:-3]]:
        with pytest.raises(ValueError):
            extract(bad)
    db = Store(tmp_path)
    e = Engine(db)
    monkeypatch.setattr(BUPT, "login", lambda self: [dict(id="1", name="健身房")])
    with TestClient(
        create_app(e, Pairing(db, "127.0.0.1"), False),
        base_url="http://127.0.0.1:8432",
        client=("127.0.0.1", 1234),
    ) as pc:
        resp = pc.post(
            "/api/v1/auth/import",
            headers={"X-Gym": "1"},
            files={"file": ("flows", sample())},
        )
        assert resp.status_code == 200
        assert b"example-test-token" not in e.file.read_bytes()
        saved = load_secret(e.file)
        assert saved["token"] == "example-test-token" and "other" not in saved
        status = pc.get("/api/v1/auth/status")
        assert status.json()["account"] == "••••4321" and "token" not in status.text
        assert pc.get("/api/v1/venues").json()[0]["name"] == "健身房"
        assert (
            pc.post(
                "/api/v1/auth/import",
                headers={"X-Gym": "1"},
                files={"file": ("flows", sample(good=False))},
            ).status_code
            == 409
        )
        assert load_secret(e.file) == saved
    db.engine.dispose()


def test_fresh_order_status_with_cached_times():
    b = BUPT({})
    order = dict(
        order_id="123", order_num="mock", stadium_name="场馆", audit_status=1, detail=[]
    )
    s = dict(date="2026-12-31", interval_time="14:00-15:00")
    b.post = Mock(
        side_effect=[
            [order],
            dict(order, details=[s]),
            [order],
            [dict(order, audit_status=3)],
        ]
    )
    assert not b.orders()[0]["times"]
    b.detail("123")
    assert b.orders()[0]["times"][0]["date"] == s["date"]
    canceled = b.orders()[0]
    assert canceled["state"] == 3 and not canceled["times"]


def test_background_monitor_recovers_without_browser(tmp_path):
    db = Store(tmp_path)
    e = Engine(db)
    e.api = Mock()
    e.venues = {"1": dict(id="1", name="场馆")}
    e.ready = True
    e.api.slots.return_value = [
        dict(
            venue="1",
            name="场馆",
            date=(now() + timedelta(days=1)).date().isoformat(),
            time="14:00-15:00",
            key="1:1",
            open=True,
            remaining=1,
        )
    ]
    asyncio.run(e.create("alert", ["1:1"], "监控"))
    after = Engine(db, Mock())
    after.api = e.api
    after.venues = e.venues
    after.ready = True

    async def monitor():
        loop = asyncio.create_task(after.run())
        try:
            for _ in range(50):
                if after.notify.called:
                    break
                await asyncio.sleep(0.01)
            after.notify.assert_called_once()
            assert len(db.items("notice")) == 1
            e.api.submit.assert_not_called()
        finally:
            loop.cancel()
            await asyncio.gather(loop, return_exceptions=True)

    asyncio.run(monitor())
    db.engine.dispose()
