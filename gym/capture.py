"""Read only the form of successful BUPT login flows (typed netstrings)."""

import gzip
import json
from urllib.parse import parse_qsl

LIMIT = 48 * 1024 * 1024


def flows(raw):
    if not 0 < len(raw) <= LIMIT:
        raise ValueError("请选择 48 MB 内的抓包文件")

    def read(pos, end, depth):
        if depth > 30:
            raise ValueError
        mark = raw.index(b":", pos, min(end, pos + 12))
        prefix = raw[pos:mark]
        if not prefix.isdigit():
            raise ValueError
        begin = mark + 1
        stop = begin + int(prefix)
        if stop >= end:
            raise ValueError
        tag = raw[stop : stop + 1]
        if tag not in (b"}", b"]"):
            return raw[begin:stop], stop + 1
        values = {} if tag == b"}" else []
        while begin < stop:
            item, begin = read(begin, stop, depth + 1)
            if tag == b"}":
                values[item], begin = read(begin, stop, depth + 1)
            else:
                values.append(item)
        return values, stop + 1

    cursor = 0
    while cursor < len(raw):
        flow, cursor = read(cursor, len(raw), 0)
        if not isinstance(flow, dict):
            raise ValueError
        request = flow.get(b"request")
        response = flow.get(b"response")
        if not isinstance(request, dict) or not isinstance(response, dict):
            continue
        if request.get(b"host") != b"byty.bupt.edu.cn":
            continue
        path = request[b"path"].split(b"?")[0].decode("utf8", errors="ignore")
        yield path, request, response


def extract(raw):
    creds = None
    for path, req, res in flows(raw):
        if not path.endswith(("/Index/checkLogin", "/Stadium/getStadiumList")):
            continue
        payload = res.get(b"content", b"")
        if payload.startswith(b"\x1f\x8b"):
            import io

            with gzip.GzipFile(fileobj=io.BytesIO(payload)) as stream:
                payload = stream.read(2_000_000)
        try:
            if json.loads(payload).get("status") != 1:
                continue
        except (ValueError, AttributeError):
            continue
        form = dict(parse_qsl(req[b"content"].decode(), max_num_fields=64))
        keys = (
            "uid",
            "token",
            "student_num",
            "card_id",
            "school_id",
            "course_id",
            "login_type",
            "type",
            "user_type",
        )
        if all(form.get(k) for k in keys[:5]):
            creds = {k: form.get(k, "0") for k in keys}
    if not creds:
        raise ValueError("没有找到成功的北邮体育登录请求")
    return creds
