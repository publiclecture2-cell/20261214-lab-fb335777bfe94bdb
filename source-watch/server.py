"""Local newsroom and hourly source checks."""
import fcntl
import json
import logging
import secrets
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from urllib.parse import parse_qs, urlencode, urlsplit
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent / "news-watch"))
import article_editor
import article_worker
import card_admin
import card_news
import planning
import planning_view
import releases
import watch

DRAFTS = planning.DRAFTS
POST_TOKEN = secrets.token_urlsafe(24)
SEOUL = ZoneInfo("Asia/Seoul")
GROUPS = {
    "소셜·블로그": {
        "세스 고딘 블로그": watch.blog,
        "손흥민 인스타그램": watch.instagram,
        "미스터비스트 유튜브": watch.youtube,
        "X": watch.x_posts,
    },
    "보도자료·공시": releases.sources(watch.fetch),
}


def next_check(now):
    candidate = now.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
    if candidate.hour < 9:
        return candidate.replace(hour=9)
    if candidate.hour > 21:
        return (candidate + timedelta(days=1)).replace(hour=9)
    return candidate


def identity(url):
    parsed = urlsplit(url)
    path = parsed.path.rstrip("/")
    if parsed.hostname == "www.instagram.com" and path.startswith("/reel/"):
        path = "/p/" + path.removeprefix("/reel/")
    query = parse_qs(parsed.query)
    keys = ("newsId", "nttNo", "rcpNo", "v")
    return parsed.netloc, path, urlencode([(key, query[key][0]) for key in keys if key in query])


def read_state(folder):
    try:
        return json.loads((folder / "state.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}


def read_new(folder):
    path = folder / "new-items.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def save(path, content):
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(content, encoding="utf-8")
    temp.replace(path)


def title(row):
    return row.get("title") or " ".join((row.get("text") or "").split())[:140] or "제목 확인 필요"


def record_results(folder, results, now):
    with (folder / "state.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            state = read_state(folder)
            sources = state.get("sources", {})
            notice = ""
        except (ValueError, AttributeError):
            sources = {}
            notice = "이전 기록을 읽지 못해 이번 목록부터 비교를 시작했습니다."

        items = read_new(folder)
        logged = {(item["source"], identity(item["url"])) for item in items}
        for group, name, result in results:
            old = sources.get(name, {})
            saved = old | {"group": group, "status": result["status"], "checked_at": result["checked_at"]}
            if result["status"] == "ready" and result["items"]:
                seen = {identity(url) for url in old.get("seen", [])}
                for row in result["items"]:
                    key = name, identity(row["url"])
                    if "seen" in old and key[1] not in seen and key not in logged:
                        items.append({
                            "group": group, "source": name, "title": title(row),
                            "published": row["published"], "url": row["url"],
                            "found_at": now.isoformat(),
                        })
                        logged.add(key)
                saved.update(
                    latest=result["items"],
                    seen=sorted(set(old.get("seen", [])) | {row["url"] for row in result["items"]}),
                    success_at=result["checked_at"],
                )
                saved.pop("error", None)
            elif result["status"] != "ready":
                saved["error"] = result["error"]
            sources[name] = saved

        # Replace complete snapshots so readers never see a partially written line.
        # Commit the log first so a retry after an interrupted state write can deduplicate.
        save(folder / "new-items.jsonl", "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in items))
        save(folder / "state.json", json.dumps({
            "checked_at": now.isoformat(), "notice": notice, "sources": sources,
        }, ensure_ascii=False, indent=2) + "\n")


def run_check():
    entries = [(group, name, source) for group, sources in GROUPS.items() for name, source in sources.items()]
    with ThreadPoolExecutor(max_workers=len(entries)) as pool:
        futures = [pool.submit(watch.check, name, source) for _, name, source in entries]
        results = [(group, name, future.result()) for (group, name, _), future in zip(entries, futures)]
    record_results(ROOT, results, datetime.now(SEOUL))
    logging.info("출처 확인 완료")


def schedule():
    from time import sleep

    due = next_check(datetime.now(SEOUL))
    while True:
        try:
            run_check()
        except Exception:
            logging.exception("취재 기록을 갱신하지 못했습니다.")
        now = datetime.now(SEOUL)
        if now >= due:
            due = next_check(now)
        while (remaining := (due - datetime.now(SEOUL)).total_seconds()) > 0:
            sleep(min(remaining, 60))


def when(value):
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        return parsed.date().isoformat()
    return parsed.astimezone(SEOUL).strftime("%Y-%m-%d %H:%M")


def entry(row):
    url = row["url"]
    label = escape(title(row))
    if urlsplit(url).scheme in ("http", "https"):
        label = f'<a href="{escape(url)}" target="_blank" rel="noopener noreferrer">{label}</a>'
    return f'<div class="entry">{label}<time>{when(row["published"])}</time></div>'


def draft_list():
    cards = []
    for path in sorted(DRAFTS.glob("*.json"), key=lambda item: item.stat().st_mtime, reverse=True):
        draft = json.loads(path.read_text(encoding="utf-8"))
        label = " · 연습용" if draft["practice"] else ""
        cards.append(f'<article><a href="/drafts/{path.stem}">{escape(draft["title"])}</a>'
                     f'<small>{escape(draft["publisher"])} · {escape(draft["date"])}{label}</small>'
                     f'{planning_view.action(path.stem, POST_TOKEN)}</article>')
    return "".join(cards) or "<p>저장된 초안이 없습니다.</p>"


def draft_page(path):
    draft = json.loads(path.read_text(encoding="utf-8"))
    article_worker.verify_url(draft["url"])
    headline = escape(draft["title"])
    paragraphs = "".join(f"<p>{escape(text)}</p>" for text in draft["paragraphs"])
    questions = "".join(f"<li>{escape(text)}</li>" for text in draft["questions"])
    label = " · 연습용" if draft["practice"] else ""
    return f"""<!doctype html>
<html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>{headline}</title><link rel="stylesheet" href="/style.css"></head>
<body><main class="draft"><a href="/#drafts">뉴스룸 기사 초안</a>
{article_editor.drawer("draft", path.stem, draft, POST_TOKEN)}
<h1>{headline}</h1><p>{escape(draft["publisher"])} · 공개일 {escape(draft["date"])}{label}</p>
{paragraphs}<p><a href="{escape(draft["url"])}" target="_blank" rel="noopener noreferrer">원문 보기</a></p>
<h2>추가 취재 질문</h2><ol>{questions}</ol></main></body></html>""".encode("utf-8")


def dashboard():
    state = read_state(ROOT)
    items = read_new(ROOT)
    groups = []
    for group, sources in GROUPS.items():
        rows = []
        for name in sources:
            result = state.get("sources", {}).get(name, {})
            status = result.get("status", "확인 중")
            label = "일론 머스크 X" if name == "X" else name
            status_class = "ready" if status == "ready" else "pending"
            detail = f'<p>{escape(result["error"])}</p>' if result.get("error") else ""
            if name == "손흥민 인스타그램" and status == "연결 필요":
                detail += (
                    '<div class="connection-help"><h4>인스타그램 확인 방법</h4>'
                    f'<ol><li><a href="{escape(watch.IG)}" target="_blank" rel="noopener noreferrer">'
                    '손흥민 인스타그램 열기</a>를 누르세요.</li>'
                    '<li>로그인 화면이 나오면 인스타그램에서 직접 로그인한 뒤 게시물을 확인하세요.</li></ol>'
                    '<p>브라우저 로그인은 뉴스룸 워커에 연결되지 않습니다. 워커는 로그인 없이 공개 목록을 '
                    '읽을 수 있게 되면 다음 정각 확인 때 다시 수집합니다. 그전에는 게시물 원문 링크나 '
                    '화면 캡처를 실습실 대화에 첨부해 취재할 수 있습니다.</p></div>'
                )
            latest = result.get("latest", [])
            recent = entry(latest[0]) if latest else ""
            history = ""
            if len(latest) > 1:
                history = f'<details><summary>최근 목록 {len(latest)}건</summary>{"".join(map(entry, latest[1:]))}</details>'
            rows.append(f'<article><header><h3>{label}</h3><span class="{status_class}">'
                        f'{escape("확인 완료" if status == "ready" else status)}</span></header>{detail}{recent}{history}</article>')
        group_id = "sources-social" if group == "소셜·블로그" else "sources-releases"
        groups.append(f'<details class="collapsible source-group" id="{group_id}">'
                      f'<summary><h2>{escape(group)}</h2></summary>'
                      f'<div class="sources">{"".join(rows)}</div></details>')
    recent_items = "".join(
        f'<article><small>{escape(row["source"])}</small>{entry(row)}</article>'
        for row in reversed(items[-30:])
    ) or '<p>기록된 새 글이 없습니다.</p>'
    checked = when(state["checked_at"]) if state.get("checked_at") else "첫 확인 중"
    notice = f'<p>{escape(state["notice"])}</p>' if state.get("notice") else ""
    plans, research = planning_view.lists()
    template = (ROOT / "index.html").read_text(encoding="utf-8")
    return template.format(
        groups="".join(groups), items=recent_items, count=len(items), checked=checked,
        next=when(next_check(datetime.now(SEOUL)).isoformat()), notice=notice, drafts=draft_list(), planning=plans, research=research,
    ).encode("utf-8")


class Newsroom(BaseHTTPRequestHandler):
    def do_POST(self):
        path = urlsplit(self.path).path
        if card_admin.serve(self, path):
            return
        if path == "/card-news/save":
            card_news.save(self, POST_TOKEN)
            return
        if path.startswith("/editor/"):
            self.save_article(path)
            return
        if not path.startswith("/planning/"):
            self.send_error(404)
            return
        length = int(self.headers.get("Content-Length", "0"))
        if not 0 < length < 1024:
            self.send_error(400)
            return
        form = parse_qs(self.rfile.read(length).decode("utf-8", errors="replace"))
        if not secrets.compare_digest(form.get("token", [""])[0].encode(), POST_TOKEN.encode()):
            self.send_error(403)
            return
        if not planning.enqueue(path.removeprefix("/planning/")):
            self.send_error(404)
            return
        self.send_response(303)
        self.send_header("Location", "/#drafts")
        self.end_headers()

    def save_article(self, path):
        kind, _, key = path.removeprefix("/editor/").partition("/")
        if kind not in ("draft", "planning") or not planning.valid_key(key):
            self.send_error(404)
            return
        file = DRAFTS / f"{key}.json" if kind == "draft" else planning.ARTICLES / key / "article.json"

        def reply(code, message=""):
            payload = message.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 1_000_000:
                raise ValueError("편집할 내용의 길이를 확인해 주세요.")
            form = parse_qs(self.rfile.read(length).decode("utf-8"), keep_blank_values=True)
            token = form.get("token", [""])[0]
            if not secrets.compare_digest(token.encode(), POST_TOKEN.encode()):
                reply(403, "편집 요청이 만료됐습니다. 기사 화면을 새로고침해 주세요.")
                return
            article_editor.apply(file, kind, form)
        except FileNotFoundError:
            reply(404, "저장할 기사를 찾지 못했습니다.")
        except ValueError as error:
            reply(400, str(error))
        except RuntimeError as error:
            reply(409, str(error))
        except OSError:
            logging.exception("기사 저장 실패")
            reply(500, "기사 파일을 저장하지 못했습니다.")
        else:
            reply(204)

    def do_PUT(self):
        if not card_admin.serve(self, urlsplit(self.path).path):
            self.send_error(404)

    def do_GET(self):
        path = urlsplit(self.path).path
        if card_admin.serve(self, path):
            return
        if path == "/":
            payload, kind = dashboard(), "text/html; charset=utf-8"
        elif path == "/card-news" or path.startswith("/card-news/"):
            response = card_news.get(path, POST_TOKEN)
            if response is None:
                self.send_error(404)
                return
            payload, kind = response
        elif path.startswith("/planning/"):
            key, _, asset = path.removeprefix("/planning/").partition("/")
            if not planning.valid_key(key):
                self.send_error(404)
                return
            folder = planning.ARTICLES / key
            article = planning.read(folder / "article.json")
            if not article:
                self.send_error(404)
                return
            if asset == "photo.jpg" and article.get("photo"):
                payload, kind = (folder / asset).read_bytes(), "image/jpeg"
            elif not asset:
                payload, kind = planning_view.article_page(key, article, POST_TOKEN), "text/html; charset=utf-8"
            else:
                self.send_error(404)
                return
        elif path.startswith("/drafts/"):
            key = path.removeprefix("/drafts/")
            if len(key) != 64 or any(char not in "0123456789abcdef" for char in key):
                self.send_error(404)
                return
            file = DRAFTS / f"{key}.json"
            if not file.is_file():
                self.send_error(404)
                return
            payload, kind = draft_page(file), "text/html; charset=utf-8"
        elif path == "/style.css":
            payload, kind = (ROOT / "style.css").read_bytes(), "text/css; charset=utf-8"
        elif path in ("/planning-form.js", "/article-editor.js"):
            payload, kind = (ROOT / path[1:]).read_bytes(), "text/javascript; charset=utf-8"
        elif path == "/new-items.jsonl":
            payload = (ROOT / "new-items.jsonl").read_bytes() if (ROOT / "new-items.jsonl").exists() else b""
            kind = "application/x-ndjson; charset=utf-8"
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(payload)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    with ThreadingHTTPServer(("0.0.0.0", 8080), Newsroom) as server:
        Thread(target=schedule, daemon=True).start()
        Thread(target=article_worker.monitor, args=(ROOT, DRAFTS, identity, save), daemon=True).start()
        Thread(target=planning.monitor, daemon=True).start()
        logging.info("뉴스룸 http://0.0.0.0:8080/")
        server.serve_forever()
