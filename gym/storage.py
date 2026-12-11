import json
import os
from pathlib import Path

import win32crypt
from sqlalchemy import Column, MetaData, String, Table, create_engine, select
from sqlalchemy.dialects.sqlite import insert

HOME = Path(os.getenv("LOCALAPPDATA", str(Path.home()))) / "BUPT-GYM"


def protect(raw):
    return win32crypt.CryptProtectData(raw, "BUPT GYM", None, None, None, 1)


def unprotect(raw):
    return win32crypt.CryptUnprotectData(raw, None, None, None, 1)[1]


def save_secret(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(protect(json.dumps(data).encode()))
    tmp.replace(path)


def load_secret(path):
    return json.loads(unprotect(path.read_bytes())) if path.is_file() else None


class Store:
    """One atomic JSON record per task, notification, order link or device."""

    def __init__(self, root=HOME):
        root.mkdir(exist_ok=True, parents=True)
        self.root = root
        self.engine = create_engine("sqlite:///" + str(root / "gym.sqlite3"))
        meta = MetaData()
        self.records = Table(
            "records",
            meta,
            Column("kind", String, primary_key=True),
            Column("key", String, primary_key=True),
            Column("value", String),
        )
        meta.create_all(self.engine)

    def put(self, kind, key, value):
        s = insert(self.records).values(
            kind=kind, key=key, value=json.dumps(value, ensure_ascii=False)
        )
        with self.engine.begin() as db:
            db.execute(
                s.on_conflict_do_update(
                    index_elements=["kind", "key"], set_={"value": s.excluded.value}
                )
            )

    def items(self, kind):
        with self.engine.connect() as db:
            return {
                row.key: json.loads(row.value)
                for row in db.execute(
                    select(self.records).where(self.records.c.kind == kind)
                )
            }

    def delete(self, kind, key):
        with self.engine.begin() as db:
            db.execute(self.records.delete().filter_by(kind=kind, key=key))
