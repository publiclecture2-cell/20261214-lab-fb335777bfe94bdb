"""Local admin preview using the same frontend as the Cloudflare Worker."""
import hmac
import json
import re
import sqlite3
import time
import uuid
from pathlib import Path
from urllib.parse import parse_qs

WORKSPACE = Path(__file__).resolve().parent.parent
ASSETS = WORKSPACE / "newsroom-public" / "admin-assets"
PRIVATE = WORKSPACE / ".card-admin-data"
PASSWORD = WORKSPACE / ".newsroom-admin-password"
FILES = re.compile(r"/admin/api/files/([a-f0-9-]{36})")


def reply(request, status, body=b"", kind="text/plain; charset=utf-8", **headers):
    if isinstance(body, str):
        body = body.encode()
    request.send_response(status)
    request.send_header("Content-Type", kind)
    request.send_header("Cache-Control", "no-store")
    request.send_header("X-Content-Type-Options", "nosniff")
    request.send_header("Content-Length", str(len(body)))
    for name, value in headers.items():
        request.send_header(name.replace("_", "-"), value)
    request.end_headers()
    request.wfile.write(body)


def asset(request, name):
    types = {".html":"text/html; charset=utf-8", ".js":"text/javascript; charset=utf-8",
             ".css":"text/css; charset=utf-8", ".json":"application/json", ".png":"image/png"}
    path = ASSETS / name
    if name in {"login.html", "editor.html", "editor.css", "editor.js", "seed.json"} or re.fullmatch(r"card-[1-4]\.png", name):
        reply(request, 200, path.read_bytes(), types[path.suffix])
    else:
        reply(request, 404)


def signature(expiry, password):
    return hmac.digest(("WRN session " + password).encode(), expiry.encode(), "sha256").hex()


def read_body(request, maximum):
    size = int(request.headers.get("Content-Length", "0"))
    if not 0 <= size <= maximum:
        raise ValueError("요청이 너무 큽니다.")
    return request.rfile.read(size)


def image_type(data):
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    raise ValueError("PNG, JPEG, WebP 이미지를 선택해 주세요.")


def serve(request, path):
    if path != "/admin" and not path.startswith(("/admin/", "/admin-assets/")):
        return False
    method = request.command
    password = PASSWORD.read_text(encoding="utf-8").strip()
    value = re.search(r"(?:^|;\s*)wrn_admin=([0-9]+)\.([0-9a-f]+)(?:;|$)", request.headers.get("Cookie", ""))
    allowed = bool(value and int(value[1]) > int(time.time()*1000) and
                   hmac.compare_digest(value[2], signature(value[1], password)))
    cookie = "; Path=/; HttpOnly; SameSite=Strict"

    try:
        if method != "GET" and request.headers.get("Sec-Fetch-Site") == "cross-site":
            reply(request, 403, "요청 출처가 맞지 않습니다.")
        elif path == "/admin/login" and method == "POST":
            data = parse_qs(read_body(request, 4096).decode())
            if not hmac.compare_digest(data.get("password", [""])[0].encode(), password.encode()):
                reply(request, 401, "비밀번호가 맞지 않습니다.")
            else:
                expiry = str(int((time.time() + 8*3600)*1000))
                reply(request, 303, Location="/admin", Set_Cookie=f"wrn_admin={expiry}.{signature(expiry, password)}"+cookie)
        elif path in ("/admin", "/admin/") and method == "GET":
            asset(request, "editor.html" if allowed else "login.html")
        elif path == "/admin-assets/editor.css" and method == "GET":
            asset(request, "editor.css")
        elif not allowed:
            reply(request, 401, "관리자 로그인이 필요합니다.")
        elif path.startswith("/admin-assets/") and method == "GET":
            asset(request, path.removeprefix("/admin-assets/"))
        elif path == "/admin/api/logout" and method == "POST":
            reply(request, 204, Set_Cookie="wrn_admin="+cookie+"; Max-Age=0")
        elif path == "/admin/api/deck" and method in ("GET", "PUT"):
            PRIVATE.mkdir(mode=0o700, exist_ok=True)
            with sqlite3.connect(PRIVATE / "cards.sqlite") as db:
                db.execute("CREATE TABLE IF NOT EXISTS deck (id INTEGER PRIMARY KEY, revision TEXT, content TEXT)")
                if method == "PUT":
                    db.execute("BEGIN IMMEDIATE")
                row = db.execute("SELECT revision, content FROM deck WHERE id=1").fetchone()
                revision = row[0] if row else None
                if method == "GET":
                    result = dict(revision=revision, deck=json.loads(row[1]) if row else None)
                else:
                    data = json.loads(read_body(request, 1_000_000))
                    deck = data["deck"]
                    if len(deck["cards"]) != 4 or any(not isinstance(card["layers"], list) or len(card["layers"]) > 20 for card in deck["cards"]):
                        raise ValueError("카드 데이터를 확인해 주세요.")
                    if data["revision"] != revision:
                        reply(request,409,"저장본이 바뀌었습니다. 다시 불러와 주세요.")
                        return True
                    revision = str(uuid.uuid4())
                    db.execute("INSERT OR REPLACE INTO deck VALUES (1, ?, ?)", (revision, json.dumps(deck, ensure_ascii=False)))
                    db.commit()
                    result = dict(revision=revision)
            reply(request, 200, json.dumps(result, ensure_ascii=False), "application/json")
        elif path == "/admin/api/files" and method == "POST":
            data = read_body(request, 10_000_000)
            image_type(data)
            PRIVATE.mkdir(mode=0o700, exist_ok=True)
            identifier = str(uuid.uuid4())
            (PRIVATE / identifier).write_bytes(data)
            reply(request, 200, json.dumps({"url":"/admin/api/files/"+identifier}), "application/json")
        elif method == "GET" and (match := FILES.fullmatch(path)):
            file = PRIVATE / match[1]
            if not file.is_file():
                reply(request, 404)
            else:
                data = file.read_bytes()
                reply(request, 200, data, image_type(data))
        else:
            reply(request, 404)
    except (ValueError, KeyError, TypeError):
        reply(request, 400, "입력한 카드나 이미지 파일을 확인해 주세요.")
    return True
