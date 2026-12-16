import hashlib
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import wave
from contextlib import suppress
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

from .ai import endpoint, report_for
from .db import WORK_FIELDS, decode, encode, enqueue, now, row_dict, upsert_work
from .platforms import (
    DY, RED, SourceError, browser_context, download_work_media, find_edge,
    read_account, read_detail, secure_url, vendor_account,
)
from .secrets import get_secret


def binary(*args):
    return [sys.executable, *([] if getattr(sys, "frozen", False) else ["-m", "workbench"]), *map(str, args)]


def store_media(store, temporary, extension):
    with temporary.open("rb") as input_file:
        name = hashlib.file_digest(input_file, "sha256").hexdigest() + extension
    destination = store.media / name
    temporary.replace(destination)
    return name


def enqueue_work(conn, row, work_id, is_new, auto_media):
    if row["kind"] == "video" and is_new and auto_media and row.get("url"):
        enqueue(conn, "media", work_id)


def schedule(store):
    if store.setting("daily_sync", "1") != "1":
        return
    local = datetime.now(ZoneInfo("Asia/Shanghai"))
    selected = local.date() if local.hour >= 18 else local.date() - timedelta(days=1)
    day = selected.isoformat()
    with store.open() as conn:
        conn.execute("BEGIN IMMEDIATE")
        accounts = conn.execute("SELECT id,last_sync FROM accounts WHERE active=1 AND source!='demo'").fetchall()
        if not accounts or (local.hour < 18 and not any(row["last_sync"] for row in accounts)):
            return
        created = conn.execute("INSERT OR IGNORE INTO scheduled_runs VALUES (?,?)", (day, now())).rowcount
        if created:
            for account in accounts:
                enqueue(conn, "sync", account["id"])


def save_report(store, work_id):
    work = store.get(WORK_FIELDS + " WHERE w.id=?", (work_id,))
    if not work:
        raise SourceError("作品已移除。")
    segments = decode(work["transcript"], [])
    pictures = []
    if work["kind"] == "image":
        if store.setting("vision") == "1":
            pictures = decode(work["pictures"], [])[:8]
        segments = image_segments(work, len(pictures))
    report = report_for(store, work, segments, pictures)
    store.write("UPDATE works SET report=? WHERE id=?", (encode(report), work_id))
    return "拆解完成"


def image_segments(work, picture_count=0):
    paragraphs = [line.strip() for line in (work["body"] or "").splitlines() if line.strip()]
    segments = [{"id": str(index+1), "text": text} for index, text in enumerate(paragraphs)]
    segments.extend({"id": f"picture-{index}", "text": f"原笔记图片 {index}", "picture": index}
                    for index in range(1, picture_count+1))
    return segments


class Worker:
    def __init__(self, store, public_key=None):
        self.store = store
        self.public_key = public_key
        self.owner = uuid.uuid4().hex
        self.stopped = threading.Event()
        self.lock = threading.Lock()
        self.active_job_id = None
        self.active_proc = None
        self.cancel_event = threading.Event()
        self.thread = threading.Thread(target=self.run, daemon=True)

    def _terminate_proc(self, proc):
        if proc is None or proc.poll() is not None:
            return
        with suppress(OSError):
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()

    def cancel(self, job_id):
        job = self.store.get("SELECT * FROM jobs WHERE id=?", (job_id,))
        if not job or job["status"] not in ("queued", "running"):
            raise SourceError("当前任务不在排队或运行中。")
        stamp = now()
        if job["status"] == "queued":
            self.store.write(
                "UPDATE jobs SET status='failed', message='已手动取消。', updated=?, owner=NULL, lease=NULL WHERE id=? AND status='queued'",
                (stamp, job_id),
            )
            return
        with self.lock:
            if self.active_job_id == job_id:
                self.cancel_event.set()
                self._terminate_proc(self.active_proc)
                return
        self.store.write(
            "UPDATE jobs SET status='failed', message='已手动终止。', updated=?, owner=NULL, lease=NULL WHERE id=? AND status='running'",
            (stamp, job_id),
        )

    def claim(self):
        with self.store.open() as conn:
            conn.execute("BEGIN IMMEDIATE")
            stamp = now()
            conn.execute(
                "UPDATE jobs SET status='queued',available=?,owner=NULL WHERE status='running' AND lease<?",
                (stamp, stamp),
            )
            if conn.execute("SELECT 1 FROM jobs WHERE status='running' LIMIT 1").fetchone():
                return None
            row = conn.execute(
                "SELECT * FROM jobs WHERE status='queued' AND available<=? ORDER BY id LIMIT 1", (stamp,)
            ).fetchone()
            if not row:
                return None
            conn.execute("UPDATE jobs SET status='running', owner=?,lease=?,updated=?,attempts=attempts+1 WHERE id=?",
                         (self.owner, stamp+30, stamp, row["id"]))
            return row_dict(row)

    def heartbeat(self, job_id, stop):
        while not stop.wait(8):
            self.store.write("UPDATE jobs SET lease=? WHERE id=? AND owner=?", (now()+30, job_id, self.owner))

    def finish(self, job, status, message="", delay=0):
        stamp = now()
        self.store.write("UPDATE jobs SET status=?,message=?,updated=?,available=?,owner=NULL,lease=NULL WHERE id=? AND owner=?",
                         (status, message, stamp, stamp+delay, job["id"], self.owner))

    def step(self):
        job = self.claim()
        if job is None:
            return False
        with self.lock:
            self.cancel_event.clear()
            self.active_job_id = job["id"]
            self.active_proc = None
        stop = threading.Event()
        heartbeat = threading.Thread(target=self.heartbeat, args=(job["id"], stop), daemon=True)
        heartbeat.start()
        try:
            message = self.perform(job)
        except SourceError as exc:
            if self.cancel_event.is_set() or exc.status == "cancelled":
                self.finish(job, "failed", "已手动终止。")
            elif exc.status == "retry" and job["attempts"] < 2:
                self.finish(job, "queued", str(exc), delay=3 * (2 ** job["attempts"]))
            else:
                status = exc.status if exc.status in ("login", "unavailable") else "failed"
                self.finish(job, status, str(exc))
        except Exception as exc:
            if self.cancel_event.is_set():
                self.finish(job, "failed", "已手动终止。")
            else:
                self.finish(job, "failed", "处理失败，错误类型为 " + type(exc).__name__ + "。")
        else:
            if self.cancel_event.is_set():
                self.finish(job, "failed", "已手动终止。")
            else:
                self.finish(job, "done", message)
        finally:
            stop.set()
            heartbeat.join()
            with self.lock:
                self.active_job_id = None
                self.active_proc = None
        return True

    def run(self):
        last = 0
        while not self.stopped.is_set():
            if self.public_key:
                from .delivery import license_status
                if not license_status(self.store, self.public_key)["active"]:
                    self.stopped.wait(8)
                    continue
            if now()-last > 30:
                schedule(self.store)
                last = now()
            if not self.step():
                self.stopped.wait(1.1)

    def perform(self, job):
        store = self.store
        target = job["target"]
        payload = decode(job["payload"], {})
        kind = job["kind"]
        if kind == "sync":
            return self.sync_account(target)
        if kind == "link":
            work = read_detail(store.home, target)
            with store.open() as conn:
                ident, _ = upsert_work(conn, work, None)
                if payload.get("fetch_media") and work["kind"] == "video":
                    enqueue(conn, "media", ident)
            return "已导入作品"
        if kind == "report":
            return save_report(store, target)
        if kind == "login-window":
            default_url = "https://www.douyin.com/" if target == "douyin" else "https://www.xiaohongshu.com/"
            custom = payload.get("url")
            url = custom if isinstance(custom, str) and secure_url(custom, DY + RED) else default_url
            profile_dir = store.home / "browser"
            profile_dir.mkdir(parents=True, exist_ok=True)
            edge = find_edge()
            if edge:
                si = subprocess.STARTUPINFO()
                si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                si.wShowWindow = 1
                proc = subprocess.Popen(
                    [edge, f"--user-data-dir={profile_dir}", "--new-window", "--no-first-run", "--no-default-browser-check", url],
                    startupinfo=si,
                    creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
                )
                with self.lock:
                    self.active_proc = proc
                deadline = time.monotonic() + 180
                while time.monotonic() < deadline:
                    if self.cancel_event.is_set():
                        self._terminate_proc(proc)
                        raise SourceError("已手动关闭登录窗口。", "cancelled")
                    if proc.poll() is not None:
                        return "登录窗口已关闭。可以重新同步。"
                    self.cancel_event.wait(0.4)
                self._terminate_proc(proc)
                return "登录窗口已超时自动关闭（3 分钟）。如已完成登录可直接同步。"

            with browser_context(store.home, visible=True) as context:
                from playwright.sync_api import Error

                page = context.pages[0] if context.pages else context.new_page()
                try:
                    page.goto(url, wait_until="domcontentloaded", timeout=20000)
                    page.bring_to_front()
                    deadline = time.monotonic() + 180
                    while time.monotonic() < deadline and not page.is_closed():
                        if self.cancel_event.is_set():
                            raise SourceError("已手动关闭登录窗口。", "cancelled")
                        page.wait_for_timeout(400)
                except Error:
                    pass
            return "登录窗口已关闭。可以重新同步。"
        if kind == "media":
            work = store.get("SELECT * FROM works WHERE id=?", (target,))
            if not work or not work["url"]:
                raise SourceError("缺少来源链接。")
            temporary = store.media / f"download-{job['id']}.tmp"
            try:
                info = download_work_media(store.home, work["url"], temporary)
                name = store_media(store, temporary, ".mp4")
            finally:
                temporary.unlink(missing_ok=True)
            with store.open() as conn:
                conn.execute("UPDATE works SET media=?, duration=COALESCE(?, duration) WHERE id=?",
                             (name, info.get("duration"), target))
                enqueue(conn, "asr", target)
            return "媒体已下载"
        if kind in ("asr", "model"):
            proc = subprocess.Popen(
                binary("--data", store.home, "asr", target if kind == "asr" else "prepare"),
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            with self.lock:
                self.active_proc = proc
            deadline = time.monotonic() + 3600
            while proc.poll() is None:
                if self.cancel_event.is_set() or self.stopped.is_set():
                    self._terminate_proc(proc)
                    raise SourceError("已手动终止转写任务。", "cancelled")
                if time.monotonic() >= deadline:
                    self._terminate_proc(proc)
                    raise SourceError("转写任务超时。")
                self.cancel_event.wait(0.4)
            output = proc.stdout.read() if proc.stdout else ""
            if proc.returncode:
                raise SourceError(output.strip()[-300:] or "转写进程失败。")
            return output.strip()[-180:]
        raise SourceError("不支持的任务。")

    def sync_account(self, target):
        store = self.store
        account = store.get("SELECT * FROM accounts WHERE id=?", (target,))
        if not account or not account["active"]:
            return "账号未启用"
        if account["source"] == "demo":
            return "演示数据"
        if account["source"] == "browser":
            name, followers, works = read_account(store.home, account)
        else:
            name, followers, works = vendor_account(account, get_secret(store.home, "vendor_key"))
        stamp = now()
        new_count = 0
        auto_media = store.setting("auto_media") == "1"
        with store.open() as conn:
            conn.execute("UPDATE accounts SET name=?,followers=?,last_sync=? WHERE id=?",
                         (name or account["name"], followers, stamp, target))
            for row in works:
                published = row.get("published")
                recent = bool(account["last_sync"] and (published is None or published >= account["last_sync"] - 86400))
                ident, is_new = upsert_work(conn, row, target, recent, stamp)
                if recent and is_new:
                    new_count += 1
                    enqueue_work(conn, row, ident, is_new, auto_media)
        return f"读取 {len(works)} 条作品，{new_count} 条加入收件箱。"


def extract_audio_for_cloud(source_path, destination_wav):
    import av

    total_samples = 0
    with av.open(str(source_path)) as container:
        audio_streams = [s for s in container.streams if s.type == "audio"]
        if not audio_streams:
            raise SourceError("媒体文件中没有检测到音轨。")
        resampler = av.AudioResampler(format="s16", layout="mono", rate=16000)
        with wave.open(str(destination_wav), "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(16000)
            for frame in container.decode(audio_streams[0]):
                for resampled in resampler.resample(frame):
                    pcm = resampled.to_ndarray().tobytes()
                    total_samples += len(pcm) // 2
                    wav.writeframes(pcm)
            for resampled in resampler.resample(None):
                pcm = resampled.to_ndarray().tobytes()
                total_samples += len(pcm) // 2
                wav.writeframes(pcm)
    return round(total_samples / 16000, 3)


def _split_plain_transcript(text, total_duration, model_name):
    sentences = [s.strip() for s in re.split(r"(?<=[。！？!?])\s*|\n+", text or "") if s.strip()]
    if not sentences:
        return []
    chunks = []
    buf = ""
    for sentence in sentences:
        if buf and len(buf) + len(sentence) > 55:
            chunks.append(buf)
            buf = sentence
        else:
            buf = (buf + " " + sentence).strip() if buf else sentence
    if buf:
        chunks.append(buf)
    total_chars = max(1, sum(len(c) for c in chunks))
    duration = max(float(total_duration or 0), len(chunks) * 2.0)
    cursor = 0.0
    fragments = []
    for index, chunk in enumerate(chunks, 1):
        span = duration * (len(chunk) / total_chars)
        end = round(min(duration, cursor + span), 3)
        fragments.append({
            "id": str(index), "start": round(cursor, 3), "end": end,
            "text": chunk, "original": chunk, "model": model_name, "source": "云端转写",
        })
        cursor = end
    return fragments


def cloud_transcribe(store, audio_path, duration=None):
    base = store.setting("asr_url", "https://api.siliconflow.cn/v1")
    model_name = store.setting("asr_cloud_model", "FunAudioLLM/SenseVoiceSmall") or "FunAudioLLM/SenseVoiceSmall"
    key = get_secret(store.home, "asr_key")
    if not base or (not key and "127.0.0.1" not in base and "localhost" not in base):
        raise SourceError("请先在设置中配置云端转写地址和 API Key。", "login")
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    target_url = endpoint(base) + "/audio/transcriptions"
    payload = None
    for fmt in ("verbose_json", "json"):
        try:
            with Path(audio_path).open("rb") as stream:
                files = {"file": (Path(audio_path).name, stream, "audio/wav")}
                data = {"model": model_name, "language": "zh", "response_format": fmt}
                response = httpx.post(target_url, headers=headers, files=files, data=data, timeout=300)
            if response.status_code == 200:
                payload = response.json()
                break
            if response.status_code in (400, 422) and fmt == "verbose_json":
                continue
            raise SourceError(f"云端转写服务返回 HTTP {response.status_code}。")
        except (httpx.HTTPError, ValueError) as exc:
            raise SourceError("云端转写请求失败或响应不可解析。") from exc
    if not isinstance(payload, dict):
        raise SourceError("云端转写没有返回有效结果。")
    raw_segments = payload.get("segments")
    if isinstance(raw_segments, list) and raw_segments:
        fragments = [
            {
                "id": str(i),
                "start": round(float(seg.get("start", 0)), 3),
                "end": round(float(seg.get("end", 0)), 3),
                "text": str(seg.get("text", "")).strip(),
                "original": str(seg.get("text", "")).strip(),
                "model": model_name,
                "source": "云端转写",
            }
            for i, seg in enumerate(raw_segments, 1)
            if str(seg.get("text", "")).strip()
        ]
        if fragments:
            return fragments, payload.get("duration") or duration
    return _split_plain_transcript(payload.get("text", ""), payload.get("duration") or duration, model_name), payload.get("duration") or duration


def _load_whisper(store):
    import ctranslate2
    from faster_whisper import WhisperModel

    model_name = store.setting("asr_model", "base")
    pref = store.setting("asr_device", "auto")
    use_cuda = pref in ("auto", "cuda") and ctranslate2.get_cuda_device_count() > 0
    if use_cuda:
        try:
            return model_name, WhisperModel(model_name, device="cuda", compute_type="float16", download_root=str(store.home / "models"))
        except Exception:
            if pref == "cuda":
                raise SourceError("CUDA 加速初始化失败，请切换为自动或 CPU 模式。")
    return model_name, WhisperModel(model_name, device="cpu", compute_type="int8", download_root=str(store.home / "models"))


def transcribe(store, target):
    provider = store.setting("asr_provider", "local")
    if provider == "cloud":
        if target == "prepare":
            base = store.setting("asr_url", "https://api.siliconflow.cn/v1")
            key = get_secret(store.home, "asr_key")
            if not base or (not key and "127.0.0.1" not in base and "localhost" not in base):
                raise SourceError("请先配置云端转写 API Key。")
            print("云端转写配置已就绪")
            return
        work = store.get("SELECT * FROM works WHERE id=?", (target,))
        file = store.media / Path(work.get("media") or "absent").name if work else store.media / "absent"
        if not file.is_file():
            raise SourceError("请先导入音视频文件。")
        cloud_model = store.setting("asr_cloud_model", "FunAudioLLM/SenseVoiceSmall") or "FunAudioLLM/SenseVoiceSmall"
        existing = store.get("SELECT transcript FROM works WHERE media=? AND id!=? AND transcript IS NOT NULL", (file.name, target))
        previous = decode(existing["transcript"], []) if existing else []
        if previous and previous[0].get("model") == cloud_model:
            fragments = previous
            audio_duration = work.get("duration")
        else:
            with tempfile.NamedTemporaryFile(dir=store.media, suffix=".wav", delete=False) as tmp:
                wav_path = Path(tmp.name)
            try:
                extracted_dur = extract_audio_for_cloud(file, wav_path)
                fragments, reported_dur = cloud_transcribe(store, wav_path, duration=work.get("duration") or extracted_dur)
                audio_duration = int(round(float(reported_dur or extracted_dur or 0))) or None
            finally:
                wav_path.unlink(missing_ok=True)
        if not fragments:
            raise SourceError("没有识别到口播。可检查原音频或手动录入。")
        store.write("UPDATE works SET transcript=?,report=NULL,duration=COALESCE(duration,?) WHERE id=? AND media=?",
                    (encode(fragments), audio_duration, target, file.name))
        print(f"已生成 {len(fragments)} 段逐字稿")
        return

    model_name, model = _load_whisper(store)
    if target == "prepare":
        print("转写模型已就绪")
        return
    work = store.get("SELECT * FROM works WHERE id=?", (target,))
    file = store.media / Path(work.get("media") or "absent").name if work else store.media / "absent"
    if not file.is_file():
        raise SourceError("请先导入音视频文件。")
    existing = store.get("SELECT transcript FROM works WHERE media=? AND id!=? AND transcript IS NOT NULL", (file.name, target))
    previous = decode(existing["transcript"], []) if existing else []
    if previous and previous[0].get("model") == model_name:
        fragments = previous
        audio_duration = work.get("duration")
    else:
        segments, info = model.transcribe(
            str(file), language="zh", vad_filter=True,
            initial_prompt="以下是简体中文短视频口播内容，请使用规范简体中文并准确添加标点符号。",
        )
        fragments = [{"id": str(index), "start": round(s.start, 3), "end": round(s.end, 3),
                      "text": s.text.strip(), "original": s.text.strip(), "model": model_name, "source": "本地转写"}
                     for index, s in enumerate(segments, 1) if s.text.strip()]
        audio_duration = int(round(getattr(info, "duration", 0) or 0)) or None
    if not fragments:
        raise SourceError("没有识别到口播。可检查原音频或手动录入。")
    store.write("UPDATE works SET transcript=?,report=NULL,duration=COALESCE(duration,?) WHERE id=? AND media=?",
                (encode(fragments), audio_duration, target, file.name))
    print(f"已生成 {len(fragments)} 段逐字稿")
