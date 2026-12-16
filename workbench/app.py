import secrets
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path
from time import time

from fastapi import FastAPI, File, Form, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .ai import account_stats, as_text, ask, brainstorm_topics, endpoint, review_account_with_ai
from .db import WORK_FIELDS, decode, encode, enqueue, measure, now, upsert_work
from .demo import seed
from .drafts import chat_topic, documents, resolve_suggestion, review, save_unknowns, write_version
from .platforms import SourceError, fetch_hot_trends, parse_link, resolve_short_link
from .secrets import save_secret
from .tasks import Worker, image_segments, store_media


def required(value, label, limit=200):
    value = as_text(value, limit)
    if not value:
        raise SourceError("请填写" + label + "。")
    return value


def response_job(store, kind, target, payload=None):
    with store.open() as conn:
        return {"job": enqueue(conn, kind, target, payload)}


def timestamp_srt(seconds):
    ms = round(seconds*1000)
    return f"{ms//3600000:02}:{ms//60000%60:02}:{ms//1000%60:02},{ms%1000:03}"


def make_app(store, assets, start_worker=True, public_key=None):
    worker = Worker(store, public_key=public_key)
    session = secrets.token_urlsafe(32)

    @asynccontextmanager
    async def lifespan(app):
        if start_worker:
            worker.thread.start()
        yield
        worker.stopped.set()

    app = FastAPI(title="稿间", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"])
    index = assets / "index.html"
    if (assets / "assets").exists():
        app.mount("/assets", StaticFiles(directory=assets / "assets"), name="assets")

    @app.middleware("http")
    async def guard(request, call_next):
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            origin = request.headers.get("origin")
            same_origin = not origin or origin == str(request.base_url).rstrip("/")
            if not same_origin or request.headers.get("x-workbench-session") != session:
                return JSONResponse({"detail": "本地会话已过期，请刷新页面。"}, status_code=403)
            if public_key and not request.url.path.startswith(("/api/license", "/api/settings")):
                from .delivery import license_status
                if not license_status(store, public_key)["active"]:
                    return JSONResponse({"detail": "试用或许可证已过期。请在设置导入新许可。"}, status_code=403)
        response = await call_next(request)
        if request.url.path.startswith("/api"):
            response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    @app.exception_handler(SourceError)
    async def source_error(_: Request, error: SourceError):
        return JSONResponse({"detail": str(error)}, status_code=422)

    @app.get("/")
    def home():
        return FileResponse(index) if index.is_file() else PlainTextResponse("请先执行 npm run build。", 503)

    @app.get("/api/state")
    def state(days: int = Query(7, ge=0, le=30), platform: str = "all", category: str = "all",
              order: str = "score", account: int = 0):
        stamp = now()
        threshold = float(store.setting("threshold", "2"))
        all_works = measure(store.all(WORK_FIELDS + " ORDER BY w.published DESC,w.id DESC"), stamp, threshold)
        selected = [row for row in all_works if (platform == "all" or row["platform"] == platform)
                    and (category == "all" or row["category"] == category)
                    and (not account or row["account_id"] == account)]
        if days:
            selected = [row for row in selected if row["published"] and row["published"] >= stamp-days*86400]
        if order == "likes":
            selected.sort(key=lambda row: (row["likes"] if row["likes"] is not None else -1), reverse=True)
        elif order == "score":
            selected.sort(key=lambda row: (row["multiplier"] if row["multiplier"] is not None else -1), reverse=True)
        summary = lambda row: {key: row[key] for key in (
            "id", "platform", "external_id", "account_id", "title", "url", "kind", "published", "duration",
            "updated", "inbox", "seen", "author", "category", "source", "likes", "baseline",
            "baseline_size", "approximate", "multiplier", "breakout"
        )} | {"transcribed": bool(row["transcript"]), "analyzed": bool(row["report"]),
             "has_media": bool(row["media"] and (store.media / Path(row["media"]).name).is_file())}
        accounts = store.all("SELECT * FROM accounts ORDER BY active DESC, CASE WHEN category='self' THEN 0 ELSE 1 END, id")
        jobs_list = store.all("SELECT id,kind,target,status,message,updated FROM jobs ORDER BY id DESC LIMIT 60")
        open_jobs = [job for job in jobs_list if job["status"] in ("queued", "running")]
        work_by_id = {str(row["id"]): row for row in all_works}
        for profile in accounts:
            rows = [row for row in all_works if row["account_id"] == profile["id"]]
            counts = [row["likes"] for row in reversed(rows[:16]) if row["likes"] is not None]
            acct_jobs = []
            for job in open_jobs:
                if job["kind"] == "sync" and job["target"] == str(profile["id"]):
                    acct_jobs.append({"kind": job["kind"], "status": job["status"], "title": ""})
                elif job["kind"] in ("media", "asr", "report"):
                    matched = work_by_id.get(job["target"])
                    if matched and matched["account_id"] == profile["id"]:
                        acct_jobs.append({"kind": job["kind"], "status": job["status"], "title": matched["title"]})
            active_job = None
            if acct_jobs:
                running_job = next((j for j in acct_jobs if j["status"] == "running"), acct_jobs[0])
                active_job = {"kind": running_job["kind"], "status": running_job["status"],
                              "title": running_job["title"], "count": len(acct_jobs)}
            profile.update(total=len(rows), breakouts=sum(row["breakout"] for row in rows), trend=counts,
                           baseline=next((row["baseline"] for row in rows if row["baseline"] is not None), None),
                           active_job=active_job)
        inbox = sorted((row for row in all_works if row["inbox"]), key=lambda row: (row["published"] or row["updated"]), reverse=True)
        return {"session": session, "threshold": threshold, "works": [summary(row) for row in selected[:300]],
                "inbox": [summary(row) for row in inbox[:300]], "accounts": accounts,
                "topics": store.all("SELECT * FROM topics ORDER BY id DESC"),
                "entries": store.all("SELECT * FROM entries ORDER BY id DESC"),
                "jobs": jobs_list[:40],
                "stats": {"new": sum(not row["seen"] for row in inbox), "breakouts": sum(row["breakout"] for row in selected),
                          "active": sum(row["active"] for row in accounts),
                          "reports": sum(bool(row["report"]) for row in all_works)},
                "last_sync": max((row["last_sync"] or 0 for row in accounts if row["source"] != "demo"), default=0),
                "demo": any(item["source"] == "demo" for item in accounts)}

    @app.post("/api/demo")
    def load_demo():
        seed(store)
        return {"ok": True}


    @app.post("/api/accounts")
    def add_account(body: dict):
        platform, ident, url = parse_link(required(body.get("url"), "账号链接", 2500), True)
        if not ident:
            resolved = resolve_short_link(url)
            platform, ident, url = parse_link(resolved, True)
        if not ident:
            raise SourceError("请在浏览器打开短链接后，复制完整的作者主页地址。")
        raw_cat = body.get("category")
        category = raw_cat if raw_cat in ("benchmark", "teacher", "self") else "benchmark"
        source = "justone" if body.get("source") == "justone" else "browser"
        name = as_text(body.get("name"), 100) or "待同步账号"
        with store.open() as conn:
            account = conn.execute(
                """INSERT INTO accounts(platform,external_id,url,name,category,source) VALUES(?,?,?,?,?,?)
                   ON CONFLICT(platform,external_id) DO UPDATE SET
                   url=excluded.url,category=excluded.category,source=excluded.source,active=1
                   RETURNING id""", (platform, ident, url, name, category, source),
            ).fetchone()["id"]
            job = enqueue(conn, "sync", account)
        return {"id": account, "job": job}

    @app.patch("/api/accounts/{ident}")
    def update_account(ident: int, body: dict):
        changes = {}
        if "active" in body:
            changes["active"] = int(body["active"] is True)
        if body.get("source") in ("browser", "justone"):
            changes["source"] = body["source"]
        if body.get("category") in ("teacher", "benchmark", "self"):
            changes["category"] = body["category"]
        if body.get("name"):
            changes["name"] = required(body["name"], "账号名", 100)
        if changes:
            with store.open() as conn:
                for key, value in changes.items():
                    conn.execute(f"UPDATE accounts SET {key}=? WHERE id=? AND source!='demo'", (value, ident))
        return {"ok": True}

    @app.delete("/api/accounts/{ident}")
    def delete_account(ident: int):
        with store.open() as conn:
            conn.execute("UPDATE works SET account_id=NULL WHERE account_id=?", (ident,))
            conn.execute("DELETE FROM jobs WHERE kind='sync' AND target=?", (str(ident),))
            conn.execute("DELETE FROM account_reviews WHERE account_id=?", (ident,))
            conn.execute("DELETE FROM accounts WHERE id=?", (ident,))
        return {"ok": True}

    @app.get("/api/accounts/{ident}/review")
    def get_account_review(ident: int):
        account, stats, _ = account_stats(store, ident)
        rows = store.all("SELECT * FROM account_reviews WHERE account_id=? ORDER BY id DESC LIMIT 10", (ident,))
        history = [
            {
                "id": row["id"],
                "account_id": row["account_id"],
                "work_count": row["work_count"],
                "created": row["created"],
                "stats": decode(row["stats_json"], {}),
                "report": decode(row["report_json"], {}),
            }
            for row in rows
        ]
        return {
            "account": account,
            "stats": stats,
            "latest": history[0] if history else None,
            "history": history,
        }

    @app.post("/api/accounts/{ident}/review")
    def run_account_review(ident: int):
        return review_account_with_ai(store, ident)

    @app.get("/api/accounts/{ident}/review.md")
    def export_account_review(ident: int):
        data = get_account_review(ident)
        account = data["account"]
        latest = data["latest"]
        if not latest:
            raise SourceError("该账号还没有生成 AI 整体复盘报告。")
        stats = latest.get("stats") or data["stats"]
        rep = latest.get("report") or {}
        lines = [
            f"# {account['name']} · 账号整体复盘报告",
            "",
            f"- 样本数：{stats.get('total', 0)} 条 · 爆款：{stats.get('breakouts', 0)} 条（爆款率 {stats.get('breakout_rate', 0)}%）",
            f"- 中位点赞：{stats.get('median_likes') if stats.get('median_likes') is not None else '—'}",
            "",
            "## 核心诊断",
            rep.get("headline") or "",
        ]
        if rep.get("positioning"):
            lines.extend(["", "### 定位与人设", rep["positioning"]])
        if rep.get("pillars"):
            lines.extend(["", "## 话题支柱爆款矩阵"])
            for p in rep["pillars"]:
                med = p["median_likes"] if p.get("median_likes") is not None else "—"
                lines.append(f"- **[{p['verdict']}] {p['topic']}**：{p['count']} 条作品 · 中位赞 {med} · 爆款率 {p.get('breakout_rate', 0)}% — {p.get('reason', '')}")
        vf = rep.get("viral_formula") or {}
        if vf.get("formula") or vf.get("patterns"):
            lines.extend(["", "## 专属爆款公式"])
            if vf.get("formula"):
                lines.append(f"> {vf['formula']}")
            lines.extend(f"- {item}" for item in (vf.get("patterns") or []))
        if rep.get("pitfalls"):
            lines.extend(["", "## 哑火避坑清单", *(f"- {item}" for item in rep["pitfalls"])])
        if rep.get("action_plan"):
            lines.extend(["", "## 下阶段执行清单", *(f"- [ ] {item}" for item in rep["action_plan"])])
        if rep.get("next_topics"):
            lines.extend(["", "## 下期选题建议"])
            for t in rep["next_topics"]:
                lines.append(f"### {t['title']}")
                if t.get("angle"):
                    lines.append(f"- 切入角度：{t['angle']}")
                if t.get("basis"):
                    lines.append(f"- 复盘依据：{t['basis']}")
                lines.append("")
        return PlainTextResponse("\n".join(lines), headers={"Content-Disposition": f'attachment; filename="account-review-{ident}.md"'})

    @app.post("/api/sync")
    def sync(body: dict):
        ident = body.get("id")
        with store.open() as conn:
            accounts = conn.execute(
                "SELECT id FROM accounts WHERE active=1 AND source!='demo'" + (" AND id=?" if ident else ""),
                (ident,) if ident else (),
            ).fetchall()
            jobs = [enqueue(conn, "sync", item["id"]) for item in accounts]
        return {"jobs": jobs, "message": "已加入同步队列。" if jobs else "请先添加或启用真实账号。"}

    @app.post("/api/jobs/{ident}/retry")
    def retry(ident: int):
        job = store.get("SELECT * FROM jobs WHERE id=?", (ident,))
        if not job or job["status"] not in ("failed", "login", "unavailable"):
            raise SourceError("当前任务无法重试。")
        return response_job(store, job["kind"], job["target"], decode(job["payload"], {}))

    @app.post("/api/jobs/{ident}/cancel")
    def cancel_job(ident: int):
        worker.cancel(ident)
        return {"ok": True, "message": "已终止任务。"}

    @app.post("/api/login/{platform}")
    def login(platform: str, body: dict | None = None):
        if platform not in ("douyin", "xiaohongshu"):
            raise SourceError("平台不受支持。")
        payload = {"url": body["url"]} if isinstance(body, dict) and body.get("url") else None
        return response_job(store, "login-window", platform, payload)

    @app.post("/api/works/link")
    def add_link(body: dict):
        _, _, url = parse_link(required(body.get("url"), "作品链接", 2500))
        return response_job(store, "link", url, {"fetch_media": body.get("fetch_media") is True})

    @app.post("/api/works/upload")
    def upload(file: UploadFile = File(), title: str = Form(""), work_id: int = Form(0)):
        extension = Path(file.filename or "").suffix.lower()
        if extension not in (".mp4", ".m4a", ".mov", ".wav", ".mp3", ".mkv", ".webm", ".aac", ".flac"):
            raise SourceError("请选择常用格式的音频或视频文件。")
        if work_id and not store.get("SELECT id FROM works WHERE id=?", (work_id,)):
            raise SourceError("作品不存在。")
        path = None
        try:
            with tempfile.NamedTemporaryFile(dir=store.media, suffix=".tmp", delete=False) as output:
                path = Path(output.name)
                size = 0
                for chunk in iter(lambda: file.file.read(1024*1024), b""):
                    size += len(chunk)
                    if size > 300 * 1024 * 1024:
                        raise SourceError("文件超过 300 MB。")
                    output.write(chunk)
            if not size:
                raise SourceError("文件没有内容。")
            name = store_media(store, path, extension)
        finally:
            if path is not None:
                path.unlink(missing_ok=True)
        with store.open() as conn:
            if not work_id:
                row = {"platform": "local", "source": "local", "external_id": name,
                       "title": as_text(title, 180) or Path(file.filename).stem[:180],
                       "kind": "video", "published": now()}
                work_id, _ = upsert_work(conn, row, None, inbox=True)
            conn.execute("""UPDATE works SET transcript=CASE WHEN media=? THEN transcript END,
                            report=CASE WHEN media=? THEN report END,media=? WHERE id=?""",
                         (name, name, name, work_id))
            job = enqueue(conn, "asr", work_id)
        return {"work_id": work_id, "job": job}

    @app.get("/api/works/{ident}")
    def work(ident: int):
        row = store.get(WORK_FIELDS + " WHERE w.id=?", (ident,))
        if not row:
            raise SourceError("作品不存在。")
        row["pictures"] = decode(row["pictures"], [])
        row["report"] = decode(row["report"])
        with_pictures = store.setting("vision") == "1" or (row["report"] or {}).get("analysis_mode") == "图文与图片"
        picture_count = min(len(row["pictures"]), 8) if with_pictures else 0
        row["transcript"] = image_segments(row, picture_count) if row["kind"] == "image" else decode(row["transcript"], [])
        row["media"] = bool(row["media"] and (store.media / Path(row["media"]).name).is_file())
        return row

    @app.patch("/api/works/{ident}")
    def edit_work(ident: int, body: dict):
        row = work(ident)
        if body.get("seen") is not None:
            store.write("UPDATE works SET seen=? WHERE id=?", (int(body["seen"] is True), ident))
        if body.get("transcript") and row["kind"] == "video":
            corrected = {entry["id"]: entry.get("text") for entry in body["transcript"] if isinstance(entry, dict)}
            for segment in row["transcript"]:
                if segment["id"] in corrected:
                    segment["text"] = required(corrected[segment["id"]], "逐字稿文本", 8000)
            store.write("UPDATE works SET transcript=?, report=NULL WHERE id=?", (encode(row["transcript"]), ident))
        if "body" in body and row["kind"] == "image":
            store.write("UPDATE works SET body=?, report=NULL WHERE id=?", (as_text(body["body"], 50000), ident))
        return {"ok": True}


    @app.post("/api/works/{ident}/process")
    def process(ident: int, body: dict):
        row = work(ident)
        action = body.get("action")
        if action == "transcribe" and row["media"]:
            return response_job(store, "asr", ident)
        if action == "download" and row["url"]:
            return response_job(store, "media", ident)
        if action == "report" and (row["body"] if row["kind"] == "image" and store.setting("vision") != "1"
                                    else row["transcript"]):
            return response_job(store, "report", ident)
        raise SourceError("当前素材缺少可处理的媒体、逐字稿或正文。")

    @app.get("/api/works/{ident}/report.md")
    def export_report(ident: int):
        row = work(ident)
        report = row.get("report")
        if not report:
            raise SourceError("当前作品还没有生成结构拆解。")
        lines = [f"# {row['title']}", ""]
        if row.get("author"):
            lines.append(f"- 作者：{row['author']}")
        if report.get("summary"):
            lines.extend(["", "## 一句话总结", report["summary"]])
        ratios = report.get("ratios") or {}
        if ratios:
            ratio_parts = [f"{'藏赞比' if k == 'saves' else '转赞比'} {v}%" for k, v in ratios.items()]
            lines.append("- 互动转化：" + " · ".join(ratio_parts))
        lines.extend(["", "## 结构时间线"])
        seg_map = {seg["id"]: seg for seg in row["transcript"]}
        for group in report.get("segments") or []:
            first_seg = seg_map.get(group["ids"][0], {})
            ts = f" ({timestamp_srt(first_seg['start'])[:5]})" if first_seg.get("start") is not None else ""
            lines.append(f"### [{group['label']}]{ts} {group.get('summary') or ''}".strip())
            if group.get("comment"):
                lines.append(f"> 编导意图：{group['comment']}")
            for sid in group["ids"]:
                seg = seg_map.get(sid)
                if seg:
                    lines.append(f"- {seg['text']}")
            lines.append("")
        if report.get("strengths"):
            lines.extend(["## 为什么爆", *(f"- {line}" for line in report["strengths"]), ""])
        if report.get("dropoff"):
            lines.extend(["## 为什么吓散", *(f"- {line}" for line in report["dropoff"]), ""])
        return PlainTextResponse("\n".join(lines), headers={"Content-Disposition": f'attachment; filename="report-{ident}.md"'})

    @app.get("/api/works/{ident}/media")
    def media(ident: int):
        row = store.get("SELECT media FROM works WHERE id=?", (ident,))
        if row and row["media"]:
            path = store.media / Path(row["media"]).name
            if path.is_file():
                return FileResponse(path)
        raise SourceError("本机没有对应媒体。")

    @app.get("/api/works/{ident}/srt")
    def srt(ident: int):
        row = work(ident)
        if row["kind"] != "video" or not row["transcript"]:
            raise SourceError("当前作品无可导出的字幕。")
        lines = [f"{i}\n{timestamp_srt(seg['start'])} --> {timestamp_srt(seg['end'])}\n{seg['text']}\n"
                 for i, seg in enumerate(row["transcript"], 1)]
        return PlainTextResponse("\n".join(lines), headers={"Content-Disposition": f'attachment; filename="work-{ident}.srt"'})

    @app.post("/api/recommend")
    def recommend(body: dict):
        items = [item for item in body.get("ids", [])[:80] if isinstance(item, int)]
        if not items:
            raise SourceError("当前筛选没有可推荐的作品。")
        candidates = state(days=0)["works"]
        eligible = {row["id"]: row for row in candidates if row["id"] in items}
        if not eligible:
            raise SourceError("候选作品已变更。")
        result = ask(store, "选题推荐",
                     "从候选中挑 3–5 条（不足三条则按已有数量），返回 {items:[{id,reason,angle}]}。"
                     "只使用候选 ID。说明可讲的切入点，不编造数据。",
                     [{"id": row["id"], "title": row["title"], "likes": row["likes"], "multiplier": row["multiplier"]}
                      for row in eligible.values()])
        choices = {}
        for row in result.get("items") or []:
            if isinstance(row, dict) and row.get("id") in eligible:
                ident = row["id"]
                choices[ident] = {"work": eligible[ident], "reason": as_text(row.get("reason")),
                                  "angle": as_text(row.get("angle"))}
        if len(choices) < min(3, len(eligible)):
            raise SourceError("返回的有效推荐不足，请重试。")
        return list(choices.values())[:5]

    @app.get("/api/trends")
    def hot_trends(refresh: bool = False):
        return fetch_hot_trends(force=refresh)

    @app.post("/api/brainstorm")
    def brainstorm(body: dict):
        selected_ids = {item for item in (body.get("ids") or [])[:120] if isinstance(item, int)}
        focus = as_text(body.get("focus"), 200)
        use_trends = body.get("use_trends", True) is not False
        threshold = float(store.setting("threshold", "2"))
        all_works = measure(store.all(WORK_FIELDS + " ORDER BY w.published DESC,w.id DESC"), now(), threshold)
        if selected_ids:
            prioritized = [row for row in all_works if row["id"] in selected_ids]
            others = [row for row in all_works if row["id"] not in selected_ids]
            works = prioritized + others
        else:
            works = all_works
        trends_data = fetch_hot_trends(force=bool(body.get("refresh_trends"))) if use_trends else {"items": [], "sources": [], "fetched_at": now()}
        if not works and not trends_data["items"] and not focus:
            raise SourceError("当前没有爆款样本或实时热点，请先同步账号或输入选题方向。")
        result = brainstorm_topics(store, works, trends=trends_data["items"], focus=focus)
        return {
            **result,
            "trends": trends_data["items"][:36],
            "trend_sources": trends_data["sources"],
        }

    @app.post("/api/entries")
    def add_entry(body: dict):
        kind = body.get("kind")
        if kind not in ("idea", "knowledge", "profile"):
            raise SourceError("素材类型不受支持。")
        work_id = body.get("work_id")
        segment_id = as_text(body.get("segment_id"), 40) or None
        if work_id and segment_id:
            if not any(seg["id"] == segment_id for seg in work(work_id)["transcript"]):
                raise SourceError("引用片段不存在。")
        title = required(body.get("title"), "标题", 160)
        content = required(body.get("content"), "内容", 24000)
        return {"id": store.write("INSERT INTO entries(kind,title,content,work_id,segment_id,updated) VALUES(?,?,?,?,?,?)",
                                   (kind, title, content, work_id, segment_id, now()))}

    @app.patch("/api/entries/{ident}")
    def edit_entry(ident: int, body: dict):
        store.write("UPDATE entries SET title=?,content=?,updated=? WHERE id=?",
                    (required(body.get("title"), "标题", 160), required(body.get("content"), "内容", 24000), now(), ident))
        return {"ok": True}


    @app.delete("/api/entries/{ident}")
    def delete_entry(ident: int):
        store.write("DELETE FROM entries WHERE id=?", (ident,))
        return {"ok": True}


    @app.post("/api/topics")
    def new_topic(body: dict):
        work_id = body.get("work_id")
        idea_id = body.get("idea_id")
        item = work(work_id) if work_id else None
        if idea_id:
            item = store.get("SELECT * FROM entries WHERE id=? AND kind='idea'", (idea_id,))
            if not item:
                raise SourceError("灵感不存在。")
        title = required(body.get("title") or (item["title"] if item else None), "选题标题", 180)
        brief = as_text(body.get("brief") or (item.get("content") if item else None), 24000)
        with store.open() as conn:
            conn.execute("BEGIN IMMEDIATE")
            cur = conn.execute("INSERT OR IGNORE INTO topics(title,brief,work_id,idea_id,created) VALUES(?,?,?,?,?)",
                               (title, brief, work_id, idea_id, now()))
            if cur.rowcount:
                return {"id": cur.lastrowid}
            match = conn.execute("SELECT id FROM topics WHERE work_id=? OR idea_id=?", (work_id, idea_id)).fetchone()
            return {"id": match["id"]}

    @app.get("/api/topics/{ident}")
    def topic(ident: int):
        return documents(store, ident)

    @app.patch("/api/topics/{ident}")
    def change_topic(ident: int, body: dict):
        store.write("UPDATE topics SET title=?,brief=? WHERE id=?",
                    (required(body.get("title"), "选题标题", 180), as_text(body.get("brief"), 24000), ident))
        return {"ok": True}

    @app.delete("/api/topics/{ident}")
    def delete_topic(ident: int):
        with store.open() as conn:
            conn.execute("DELETE FROM suggestions WHERE topic_id=?", (ident,))
            conn.execute("DELETE FROM versions WHERE topic_id=?", (ident,))
            conn.execute("DELETE FROM topics WHERE id=?", (ident,))
        return {"ok": True}

    @app.post("/api/topics/{ident}/versions")
    def version(ident: int, body: dict):
        return {"id": write_version(store, ident, body)}

    @app.post("/api/topics/{ident}/chat")
    def topic_chat(ident: int, body: dict):
        return chat_topic(store, ident, body.get("message", ""))

    @app.post("/api/topics/{ident}/unknowns")
    def topic_unknowns(ident: int, body: dict):
        return save_unknowns(store, ident, body.get("answers", []))

    @app.post("/api/topics/{ident}/review")
    def draft_review(ident: int, body: dict):
        review(store, ident, body)
        return {"ok": True}


    @app.post("/api/topics/{ident}/suggestions/{suggestion_id}")
    def decide(ident: int, suggestion_id: int, body: dict):
        resolve_suggestion(store, ident, suggestion_id, body.get("accept") is True)
        return {"ok": True}


    @app.get("/api/topics/{ident}/export")
    def export(ident: int, format: str = "md"):
        found = documents(store, ident)
        if not found["versions"]:
            raise SourceError("请先保存草稿。")
        version = found["versions"][0]
        title = found["topic"]["title"]
        prefix = "# " if format == "md" else ""
        text = prefix + title + "\n\n" + "\n\n".join(row["text"] for row in version["blocks"])
        extension = "md" if format == "md" else "txt"
        return PlainTextResponse(text, headers={"Content-Disposition": f'attachment; filename="draft-{ident}.{extension}"'})

    @app.get("/api/settings")
    def settings():
        from .delivery import license_status
        return {
            "threshold": float(store.setting("threshold", "2")),
            "daily_sync": store.setting("daily_sync", "1") == "1",
            "auto_media": store.setting("auto_media") == "1",
            "auto_humanize": store.setting("auto_humanize", "1") == "1",
            "vision": store.setting("vision") == "1",
            "model_url": store.setting("model_url", "https://api.deepseek.com"),
            "model": store.setting("model"),
            "model_key": (store.home / "model_key.dpapi").exists(),
            "vendor_key": (store.home / "vendor_key.dpapi").exists(),
            "asr_provider": store.setting("asr_provider", "local"),
            "asr_device": store.setting("asr_device", "auto"),
            "asr_model": store.setting("asr_model", "base"),
            "asr_url": store.setting("asr_url", "https://api.siliconflow.cn/v1"),
            "asr_cloud_model": store.setting("asr_cloud_model", "FunAudioLLM/SenseVoiceSmall"),
            "asr_key": (store.home / "asr_key.dpapi").exists(),
            "media_size": sum(item.stat().st_size for item in store.media.glob("*") if item.is_file()),
            "usage": store.all("SELECT task,model,input_tokens,output_tokens,created FROM usage ORDER BY id DESC LIMIT 20"),
            "install_id": store.setting("install_id"), "license": license_status(store, public_key),
        }

    @app.patch("/api/settings")
    def change_settings(body: dict):
        changes = {}
        for key in ("daily_sync", "auto_media", "vision", "auto_humanize"):
            if key in body:
                changes[key] = "1" if body[key] is True else "0"
        if "threshold" in body:
            limit = float(body["threshold"])
            if not 1 <= limit <= 100:
                raise SourceError("门槛须在 1 至 100 倍之间。")
            changes["threshold"] = str(limit)
        if "asr_provider" in body:
            provider = body["asr_provider"]
            if provider not in ("local", "cloud"):
                raise SourceError("转写引擎只支持 local 或 cloud。")
            changes["asr_provider"] = provider
        if "asr_device" in body:
            device = body["asr_device"]
            if device not in ("auto", "cpu", "cuda"):
                raise SourceError("转写设备只支持 auto、cpu 或 cuda。")
            changes["asr_device"] = device
        if "asr_model" in body:
            name = body["asr_model"]
            if name not in ("tiny", "base", "small", "medium", "large-v3-turbo"):
                raise SourceError("当前支持 tiny、base、small、medium 和 large-v3-turbo 转写模型。")
            changes["asr_model"] = name
        if "asr_url" in body:
            asr_base = endpoint(body["asr_url"])
            if asr_base != settings()["asr_url"] and "asr_key" not in body:
                save_secret(store.home, "asr_key", "")
            changes["asr_url"] = asr_base
        if "asr_cloud_model" in body:
            changes["asr_cloud_model"] = as_text(body["asr_cloud_model"], 160)
        if "model_url" in body:
            base = endpoint(body["model_url"])
            if base != settings()["model_url"] and "model_key" not in body:
                save_secret(store.home, "model_key", "")
            changes["model_url"] = base
        if "model" in body:
            model_val = as_text(body["model"], 120)
            if model_val.lower().startswith("sk-") and len(model_val) >= 20:
                raise SourceError("你好像把 API Key 填到「模型名」里了。模型名应填模型 ID（如 deepseek-chat、gpt-4o），密钥请填在「模型 API Key」栏。")
            changes["model"] = model_val
        for key in ("model_key", "vendor_key", "asr_key"):
            if key in body:
                save_secret(store.home, key, as_text(body[key], 1000))
        store.configure(changes)
        return {"ok": True}


    @app.post("/api/settings/test-model")
    def test_model():
        started = time()
        ask(store, "连接测试", "返回 {ok:true}。", {"probe": "model connection"})
        return {"ok": True, "latency_ms": round((time() - started) * 1000), "model": store.setting("model")}

    @app.post("/api/settings/prepare")
    def prepare():
        return response_job(store, "model", store.setting("asr_model", "base"))

    @app.post("/api/license")
    def apply_license(body: dict):
        from .delivery import install_license
        return install_license(store, public_key, body)

    @app.get("/api/backup")
    def download_backup(with_media: bool = False):
        from starlette.background import BackgroundTask
        from .delivery import backup

        with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as output:
            path = Path(output.name)
        try:
            backup(store, path, with_media)
        except BaseException:
            path.unlink(missing_ok=True)
            raise
        return FileResponse(path, filename="gaojian-backup.zip", background=BackgroundTask(path.unlink, missing_ok=True))

    return app
