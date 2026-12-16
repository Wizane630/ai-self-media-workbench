import json
import sqlite3
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

import httpx
from fastapi.testclient import TestClient

from workbench.app import make_app
from workbench.db import Store, now
from workbench.delivery import backup, create_keys, install_license, issue_batch, license_status, restore
from workbench.platforms import SourceError, download_media, fetch_hot_trends, normalize_douyin, normalize_red, parse_hot_source, parse_link
from workbench.tasks import Worker, cloud_transcribe, schedule


def answer(payload):
    return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(payload)}}],
                                      "usage": {"prompt_tokens": 12, "completion_tokens": 20}})


class WorkbenchTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.home = Path(self.temporary.name)
        self.store = Store(self.home / "data")
        self.client = TestClient(make_app(self.store, self.home, start_worker=False))
        self.headers = {"x-workbench-session": self.client.get("/api/state").json()["session"]}

    def tearDown(self):
        self.client.close()
        self.temporary.cleanup()

    def send(self, method, route, json=None):
        response = self.client.request(method, "/api" + route, json=json, headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_rank_and_isolation(self):
        self.assertEqual(self.client.post("/api/demo").status_code, 403)
        self.send("POST", "/demo")
        state = self.client.get("/api/state").json()
        self.assertEqual([row["multiplier"] for row in state["works"][:2]], [47.76, 2.67])
        self.assertEqual(state["stats"]["new"], 6)
        self.assertEqual(state["stats"]["active"], 4)
        self.send("PATCH", "/settings", {"threshold": 3})
        self.assertEqual(self.client.get("/api/state").json()["stats"]["breakouts"], 1)
        self.assertEqual(self.client.get("/api/state?platform=xiaohongshu").json()["works"][0]["multiplier"], 2.67)

    def test_source_fields_keep_missing_and_approximate(self):
        dy = normalize_douyin({"aweme_id": "5", "desc": "示例", "statistics": {"digg_count": 15}}, "browser")
        red = normalize_red({"id": "abcd", "type": "normal", "likedCount": "1.2万", "desc": "正文"}, "browser")
        self.assertEqual(dy["likes"], 15)
        self.assertNotIn("plays", dy)
        self.assertEqual(red["likes"], 12000)
        self.assertTrue(red["approximate"])
        self.assertIsNone(red["published"])

    def test_sync_deduplication_and_inbox(self):
        record = self.send("POST", "/accounts", {"url": "https://www.douyin.com/user/sample"})
        queued = self.send("POST", "/sync", {"id": record["id"]})
        self.assertEqual(queued["jobs"], [record["job"]])
        worker = Worker(self.store)
        stamp = now()

        def item(ident, likes):
            return {"platform": "douyin", "external_id": ident, "title": "例子", "kind": "video",
                    "published": stamp-30, "likes": likes, "source": "browser"}

        with patch("workbench.tasks.read_account", return_value=("测试账号", 25, [item("1", 100)])):
            self.assertTrue(worker.step())
        self.assertEqual(self.store.get("SELECT status FROM jobs WHERE id=?", (record["job"],))["status"], "done")
        self.assertEqual(self.client.get("/api/state").json()["stats"]["new"], 0)
        for _ in range(2):
            self.send("POST", "/sync", {"id": record["id"]})
            with patch("workbench.tasks.read_account", return_value=("测试账号", 25, [item("1", 120), item("2", 50)])):
                self.assertTrue(worker.step())
        state = self.client.get("/api/state").json()
        self.assertEqual(len(state["works"]), 2)
        self.assertEqual(state["stats"]["new"], 1)
        self.assertEqual(state["accounts"][0]["followers"], 25)
        self.assertEqual(len(self.store.all("SELECT * FROM snapshots")), 5)

    def test_model_and_version_flow(self):
        self.send("POST", "/demo")
        self.send("PATCH", "/settings", {"model_url": "http://127.0.0.1:9999", "model": "fixture"})
        candidates = self.client.get("/api/state").json()["works"]
        ids = [row["id"] for row in candidates]
        with patch("workbench.ai.httpx.post", return_value=answer({
            "items": [{"id": ident, "reason": "内容值得比较", "angle": "自己的角度"} for ident in ids[:3]]
        })):
            picks = self.send("POST", "/recommend", {"ids": ids})
        self.assertEqual(len(picks), 3)
        topic = self.send("POST", "/topics", {"work_id": ids[0]})
        self.assertEqual(topic, self.send("POST", "/topics", {"work_id": ids[0]}))
        base = "/topics/" + str(topic["id"])
        self.send("PATCH", base, {"title": "作品", "brief": "真实经历是拍过三条视频"})
        with patch("workbench.ai.httpx.post", return_value=answer({"blocks": ["先说问题。", "最后看结果。"], "missing": ["补充截图"]})):
            version = self.send("POST", base+"/versions", {"action": "generate", "version_id": None})["id"]
        doc = self.client.get("/api"+base).json()
        self.assertEqual(doc["versions"][0]["missing"], ["补充截图"])
        blocks = doc["versions"][0]["blocks"]
        with patch("workbench.ai.httpx.post", return_value=answer({"suggestions": [
            {"block_id": blocks[0]["id"], "replacement": "你遇到过这个问题吗？", "note": "用问题开场"},
            {"block_id": blocks[1]["id"], "replacement": "这是结果。", "note": "压缩总结"},
        ]})):
            self.send("POST", base+"/review", {"version_id": version})
        options = self.client.get("/api"+base).json()["suggestions"]
        for option in options:
            self.send("POST", base+"/suggestions/"+str(option["id"]), {"accept": option["block_id"] == blocks[0]["id"]})
        current = self.client.get("/api"+base).json()["versions"][0]
        self.assertEqual(current["blocks"][0]["text"], "你遇到过这个问题吗？")
        self.assertEqual(current["blocks"][1], blocks[1])
        self.send("POST", base+"/versions", {"action": "restore", "restore_id": version, "version_id": current["id"]})
        self.assertIn("先说问题。", self.client.get("/api"+base+"/export?format=txt").text)

    def test_scheduled_batch_and_retry(self):
        account = self.send("POST", "/accounts", {"url": "https://www.xiaohongshu.com/user/profile/abcdef"})
        worker = Worker(self.store)
        with patch("workbench.tasks.read_account", side_effect=SourceError("需要平台登录", "login")):
            self.assertTrue(worker.step())
        self.assertEqual(self.store.get("SELECT status FROM jobs WHERE id=?", (account["job"],))["status"], "login")
        moment = datetime(2026, 11, 20, 18, 1, tzinfo=ZoneInfo("Asia/Shanghai"))
        with patch("workbench.tasks.datetime") as clock:
            clock.now.return_value = moment
            schedule(self.store)
            schedule(self.store)
        self.assertEqual(len(self.store.all("SELECT * FROM scheduled_runs")), 1)
        self.assertEqual(len(self.store.all("SELECT * FROM jobs WHERE status='queued'")), 1)
        renewed = self.send("POST", f"/jobs/{account['job']}/retry")
        self.assertEqual(renewed["job"], self.store.get("SELECT id FROM jobs WHERE status='queued'")["id"])

    def test_report_requires_ordered_evidence(self):
        self.send("POST", "/demo")
        self.send("PATCH", "/settings", {"model_url": "http://127.0.0.1:9999", "model": "fixture"})
        sample = self.client.get("/api/state").json()["works"][0]
        detail = self.client.get(f"/api/works/{sample['id']}").json()
        segments = detail["transcript"]
        worker = Worker(self.store)
        self.send("POST", f"/works/{sample['id']}/process", {"action": "report"})
        valid = {"summary": "以问题开篇", "segments": [
            {"segment_ids": [segment["id"]], "label": "钩子" if i == 0 else "论点", "comment": "原文证据"}
            for i, segment in enumerate(segments)
        ]}
        with patch("workbench.ai.httpx.post", return_value=answer(valid)):
            self.assertTrue(worker.step())
        report = self.client.get(f"/api/works/{sample['id']}").json()["report"]
        self.assertEqual(report["summary"], valid["summary"])
        self.assertEqual(report["segments"][0]["ids"], [segments[0]["id"]])
        job = self.send("POST", f"/works/{sample['id']}/process", {"action": "report"})
        valid["segments"].reverse()
        with patch("workbench.ai.httpx.post", return_value=answer(valid)):
            self.assertTrue(worker.step())
        self.assertEqual(self.store.get("SELECT status FROM jobs WHERE id=?", (job["job"],))["status"], "unavailable")

    def test_visual_report_respects_setting_and_preserves_picture_reference(self):
        self.send("POST", "/demo")
        self.send("PATCH", "/settings", {"model_url": "http://127.0.0.1:9999", "model": "fixture", "vision": True})
        row = self.store.get("SELECT id FROM works WHERE kind='image' AND inbox=1")
        work_id = row["id"]
        location = "https://img.xhscdn.com/example.jpg"
        self.store.write("UPDATE works SET body='', pictures=? WHERE id=?", (json.dumps([location]), work_id))
        endpoint = f"/works/{work_id}"
        self.send("POST", endpoint+"/process", {"action": "report"})
        model = answer({"summary": "展示一个拍摄场景",
                        "segments": [{"segment_ids": ["picture-1"], "label": "案例", "comment": "图片证据"}]})
        with patch("workbench.ai.httpx.post", return_value=model) as called:
            self.assertTrue(Worker(self.store).step())
        attached = called.call_args.kwargs["json"]["messages"][1]["content"][1]
        self.assertEqual(attached, {"type": "image_url", "image_url": {"url": location}})
        self.send("PATCH", "/settings", {"vision": False})
        row = self.client.get("/api"+endpoint).json()
        self.assertEqual(row["report"]["analysis_mode"], "图文与图片")
        self.assertEqual(row["transcript"][0]["id"], "picture-1")

    def test_backup_restore_and_multi_seat_license(self):
        self.send("POST", "/demo")
        self.send("POST", "/topics", {"title": "备份前的稿件"})
        path = self.home / "backup.zip"
        backup(self.store, path, False)
        alternate = Store(self.home / "alternate")
        install_a = self.store.setting("install_id")
        install_b = alternate.setting("install_id")
        restore(alternate, path)
        self.assertEqual(install_b, alternate.setting("install_id"))
        self.assertEqual(alternate.get("SELECT title FROM topics")["title"], "备份前的稿件")
        private, public = self.home/"issuer.key", self.home/"issuer.pub"
        create_keys(private, public)
        key = public.read_bytes()
        csv = self.home / "seats.csv"
        csv.write_text("installation\n"+install_a+"\n"+install_b+"\n", encoding="utf-8")
        self.assertEqual(issue_batch(private, csv, self.home/"seats", 30, "institution"), 2)
        files = [json.loads((self.home/"seats"/(ident+".json")).read_bytes()) for ident in (install_a, install_b)]
        self.assertEqual(license_status(self.store, key)["kind"], "trial")
        with self.assertRaises(SourceError):
            install_license(self.store, key, files[1])
        for store, payload in zip((self.store, alternate), files):
            self.assertEqual(install_license(store, key, payload)["kind"], "institution")
        wrong = bytearray(key)
        wrong[0] ^= 1
        self.assertFalse(license_status(self.store, bytes(wrong))["active"])
        with patch("workbench.delivery.now", return_value=now()+31*86400):
            self.assertFalse(license_status(self.store, key)["active"])

    def test_platform_normalization_and_safe_redirect_download(self):
        platform, key, url = parse_link("复制这条打开抖音👉 https://v.douyin.com/iRNB5bN/ 快看！")
        self.assertEqual((platform, key, url), ("douyin", None, "https://v.douyin.com/iRNB5bN/"))
        self.assertEqual(
            parse_link("https://www.douyin.com/jingxuan?modal_id=7715086207738499697"),
            ("douyin", "7715086207738499697", "https://www.douyin.com/video/7715086207738499697"),
        )
        self.assertEqual(
            parse_link("https://www.douyin.com/user/MS4wLjABAAAA?modal_id=7715086207738499697"),
            ("douyin", "7715086207738499697", "https://www.douyin.com/video/7715086207738499697"),
        )
        self.assertEqual(
            parse_link("https://www.douyin.com/user/MS4wLjABAAAA?modal_id=7715086207738499697", account=True)[1],
            "MS4wLjABAAAA",
        )
        dy = normalize_douyin({
            "aweme_id": "99", "desc": "实测",
            "video": {
                "duration": 95000,
                "play_addr": {"url_list": ["https://v26.douyinvod.com/play.mp4"]},
            },
            "statistics": {"digg_count": 500, "play_count": 12000},
        }, "browser")
        self.assertEqual(dy["duration"], 95)
        self.assertEqual(dy["plays"], 12000)
        self.assertEqual(dy["media_urls"], ["https://v26.douyinvod.com/play.mp4"])
        red = normalize_red({
            "id": "abc123", "xsec_token": "tok999", "type": "video",
            "desc": "笔记", "video": {"capa": {"duration": 42}},
        }, "browser")
        self.assertIn("xsec_token=tok999", red["url"])
        self.assertEqual(red["duration"], 42)

        dest = self.home / "video.mp4"
        responses = [
            httpx.Response(302, headers={"location": "https://v3.douyinvod.com/final.mp4"}),
            httpx.Response(200, content=b"mp4bytes", headers={"content-type": "video/mp4"}),
        ]

        class FakeStream:
            def __init__(self, resp):
                self.resp = resp

            def __enter__(self):
                return self.resp

            def __exit__(self, *args):
                return False

        class FakeClient:
            def __init__(self, **kwargs):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def stream(self, method, url, headers=None):
                return FakeStream(responses.pop(0))

        with patch("workbench.platforms.httpx.Client", FakeClient):
            download_media("https://www.douyin.com/aweme/v1/play/?video_id=1", dest, "douyin")
        self.assertEqual(dest.read_bytes(), b"mp4bytes")

        responses[:] = [httpx.Response(302, headers={"location": "https://evil.example.com/steal.mp4"})]
        with patch("workbench.platforms.httpx.Client", FakeClient):
            with self.assertRaises(SourceError):
                download_media("https://v26.douyinvod.com/play.mp4", dest, "douyin")

    def test_db_v1_migration_and_backup_restore(self):
        v1_zip = self.home / "v1.zip"
        v1_db = self.home / "v1.sqlite"
        conn = sqlite3.connect(v1_db)
        conn.executescript("""
            CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE accounts (id INTEGER PRIMARY KEY, platform TEXT NOT NULL, external_id TEXT NOT NULL, url TEXT NOT NULL, name TEXT NOT NULL, category TEXT NOT NULL, source TEXT NOT NULL, followers INTEGER, active INTEGER NOT NULL DEFAULT 1, last_sync INTEGER, UNIQUE(platform, external_id));
            CREATE TABLE works (id INTEGER PRIMARY KEY, platform TEXT NOT NULL, external_id TEXT NOT NULL, account_id INTEGER, url TEXT, title TEXT NOT NULL, kind TEXT NOT NULL, body TEXT, published INTEGER, first_seen INTEGER NOT NULL, updated INTEGER NOT NULL, inbox INTEGER NOT NULL DEFAULT 0, seen INTEGER NOT NULL DEFAULT 0, media TEXT, pictures TEXT NOT NULL DEFAULT '[]', transcript TEXT, report TEXT, UNIQUE(platform, external_id));
            CREATE TABLE snapshots (id INTEGER PRIMARY KEY, work_id INTEGER NOT NULL, observed INTEGER NOT NULL, source TEXT NOT NULL, likes INTEGER, comments INTEGER, saves INTEGER, shares INTEGER, plays INTEGER, approximate INTEGER NOT NULL DEFAULT 0);
            CREATE TABLE jobs (id INTEGER PRIMARY KEY, kind TEXT NOT NULL, target TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'queued', payload TEXT NOT NULL DEFAULT '{}', message TEXT, created INTEGER NOT NULL, updated INTEGER NOT NULL, available INTEGER NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, owner TEXT, lease INTEGER);
            CREATE TABLE scheduled_runs (day TEXT PRIMARY KEY, started INTEGER NOT NULL);
            CREATE TABLE entries (id INTEGER PRIMARY KEY, kind TEXT NOT NULL, title TEXT NOT NULL, content TEXT NOT NULL, work_id INTEGER, segment_id TEXT, updated INTEGER NOT NULL);
            CREATE TABLE topics (id INTEGER PRIMARY KEY, title TEXT NOT NULL, brief TEXT NOT NULL DEFAULT '', work_id INTEGER, idea_id INTEGER, created INTEGER NOT NULL);
            CREATE TABLE versions (id INTEGER PRIMARY KEY, topic_id INTEGER NOT NULL, parent_id INTEGER, blocks TEXT NOT NULL, references_json TEXT NOT NULL DEFAULT '[]', missing TEXT NOT NULL DEFAULT '[]', reason TEXT NOT NULL, created INTEGER NOT NULL);
            CREATE TABLE suggestions (id INTEGER PRIMARY KEY, topic_id INTEGER NOT NULL, version_id INTEGER NOT NULL, block_id TEXT NOT NULL, replacement TEXT NOT NULL, note TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending');
            CREATE TABLE usage (id INTEGER PRIMARY KEY, task TEXT NOT NULL, model TEXT NOT NULL, input_tokens INTEGER, output_tokens INTEGER, created INTEGER NOT NULL);
            INSERT INTO topics VALUES (1, '旧版选题', '意图', NULL, NULL, 100);
            PRAGMA user_version=1;
        """)
        conn.close()
        from zipfile import ZipFile
        with ZipFile(v1_zip, "w") as zf:
            zf.writestr("manifest.json", '{"version":1,"media":false}')
            zf.write(v1_db, "workbench.sqlite")
        restore(self.store, v1_zip)
        restored = self.store.get("SELECT title, chat_json FROM topics WHERE id=1")
        self.assertEqual(restored["title"], "旧版选题")
        self.assertEqual(restored["chat_json"], "[]")

    def test_cloud_asr_parsing(self):
        self.send("PATCH", "/settings", {
            "asr_provider": "cloud",
            "asr_url": "http://127.0.0.1:9999/v1",
            "asr_cloud_model": "FunAudioLLM/SenseVoiceSmall",
        })
        wav = self.home / "clip.wav"
        wav.write_bytes(b"RIFFdemo")
        with patch("workbench.tasks.httpx.post", return_value=httpx.Response(200, json={"text": "第一句很重要。第二句讲案例！"})):
            fragments, _ = cloud_transcribe(self.store, wav, duration=10)
        self.assertGreaterEqual(len(fragments), 1)
        self.assertEqual(fragments[0]["source"], "云端转写")
        self.assertIn("第一句很重要", fragments[0]["text"])

    def test_creator_loop_chat_humanize_unknowns_revise_undo(self):
        self.send("POST", "/demo")
        self.send("PATCH", "/settings", {"model_url": "http://127.0.0.1:9999", "model": "fixture"})
        works = self.client.get("/api/state").json()["works"]
        topic = self.send("POST", "/topics", {"work_id": works[0]["id"]})
        base = f"/topics/{topic['id']}"
        with patch("workbench.ai.httpx.post", return_value=answer({
            "reply": "先确认两个点：",
            "questions": ["你实测了哪几个模型？"],
            "suggested_brief": "用实测表格讲清楚按分工选 AI。",
            "ready": True,
        })):
            chat_res = self.send("POST", base + "/chat", {"message": "我想讲 AI 工具分工"})
        self.assertTrue(chat_res["ready"])
        self.send("PATCH", base, {"title": "工具分工", "brief": chat_res["suggested_brief"]})
        replies = [
            answer({"blocks": ["不是工具不够强，而是你没分工。", "这是我的【待补：实测案例】结果。"],
                    "missing": ["工具对照表截图"], "unknowns": [{"question": "你实测了哪两个模型？"}]}),
            answer({"blocks": [{"id": "b1", "text": "很多人觉得工具不够强，其实只是没分好工。"},
                               {"id": "b2", "text": "这是我的【待补：实测案例】结果。"}],
                    "summary": "去掉了假对比，保留了【待补】标记。"}),
        ]
        with patch("workbench.ai.httpx.post", side_effect=replies):
            v1 = self.send("POST", base + "/versions", {"action": "generate", "auto_humanize": True, "version_id": None})["id"]
        doc = self.client.get("/api" + base).json()
        self.assertIn("去掉了假对比", doc["versions"][0]["humanizer_note"])
        self.assertEqual(doc["similarity"]["verdict"], "不到两成，不算洗稿")
        unknown_id = doc["versions"][0]["unknowns"][0]["id"]
        saved = self.send("POST", base + "/unknowns", {"answers": [{"id": unknown_id, "answer": "实测了 Claude 和 DeepSeek"}]})
        self.assertEqual(len(saved["saved_entries"]), 1)
        profile_rows = [e for e in self.client.get("/api/state").json()["entries"] if e["kind"] == "profile"]
        self.assertEqual(profile_rows[0]["content"], "实测了 Claude 和 DeepSeek")
        with patch("workbench.ai.httpx.post", return_value=answer({
            "blocks": [{"id": "b1", "text": "我测过 Claude 和 DeepSeek，关键在于按活分工。"}],
            "summary": "已按意见融入实测案例",
        })):
            v2 = self.send("POST", base + "/versions", {"action": "revise", "request": "融入我的两个模型实测", "version_id": v1})["id"]
        self.assertNotEqual(v2, v1)
        self.send("POST", base + "/versions", {"action": "undo", "version_id": v2})
        after_undo = self.client.get("/api" + base).json()["versions"][0]
        self.assertIn("没分好工", after_undo["blocks"][0]["text"])
        with patch("workbench.ai.httpx.post", return_value=answer({
            "replacement": "只改第一段：实测 Claude 和 DeepSeek 后再定分工。",
            "summary": "仅修改第一段",
        })):
            v4 = self.send("POST", base + "/versions", {
                "action": "revise", "block_id": after_undo["blocks"][0]["id"],
                "request": "只改第一段", "version_id": after_undo["id"],
            })["id"]
        targeted = self.client.get("/api" + base).json()["versions"][0]
        self.assertEqual(targeted["id"], v4)
        self.assertIn("只改第一段", targeted["blocks"][0]["text"])
        self.assertEqual(targeted["blocks"][1]["text"], after_undo["blocks"][1]["text"])

    def test_enhanced_report_summary_and_markdown_export(self):
        self.send("POST", "/demo")
        self.send("PATCH", "/settings", {"model_url": "http://127.0.0.1:9999", "model": "fixture"})
        sample = self.client.get("/api/state").json()["works"][0]
        detail = self.client.get(f"/api/works/{sample['id']}").json()
        segments = detail["transcript"]
        self.send("POST", f"/works/{sample['id']}/process", {"action": "report"})
        valid = {
            "summary": "整体紧扣分工主线",
            "segments": [
                {"segment_ids": [seg["id"]], "label": "钩子" if i == 0 else "论点",
                 "summary": f"第{i+1}段核心内容", "comment": "服务主线"}
                for i, seg in enumerate(segments)
            ],
            "strengths": ["00:00 开场直接给结论"],
            "dropoff": ["02:30 略偏离主题"],
        }
        with patch("workbench.ai.httpx.post", return_value=answer(valid)):
            self.assertTrue(Worker(self.store).step())
        md = self.client.get(f"/api/works/{sample['id']}/report.md")
        self.assertEqual(md.status_code, 200)
        self.assertIn("第1段核心内容", md.text)
        self.assertIn("为什么爆", md.text)

    def test_relay_json_extraction_and_400_fallback(self):
        from workbench.ai import endpoint

        self.assertEqual(endpoint("https://relay.example.com/v1/chat/completions"), "https://relay.example.com/v1")
        bad_model = self.client.patch("/api/settings", json={"model": "sk-1234567890abcdefghij"}, headers=self.headers)
        self.assertEqual(bad_model.status_code, 422)
        self.send("PATCH", "/settings", {
            "model_url": "https://relay.example.com/v1/chat/completions",
            "model": "claude-sonnet-4-5",
            "model_key": "sk-valid-key",
        })
        replies = [
            httpx.Response(400, json={"error": {"message": "response_format unsupported"}}),
            httpx.Response(200, json={"choices": [{"message": {"content": "<think>checking</think>\n```json\n{\"ok\": true}\n```"}}]}),
        ]
        with patch("workbench.ai.httpx.post", side_effect=replies) as called:
            res = self.send("POST", "/settings/test-model")
        self.assertTrue(res["ok"])
        self.assertIn("latency_ms", res)
        self.assertEqual(called.call_count, 2)
        self.assertNotIn("response_format", called.call_args_list[1].kwargs["json"])

    def test_cancel_queued_job(self):
        queued = self.send("POST", "/login/douyin")
        job_id = queued["job"]
        res = self.send("POST", f"/jobs/{job_id}/cancel")
        self.assertTrue(res["ok"])
        row = self.store.get("SELECT status, message FROM jobs WHERE id=?", (job_id,))
        self.assertEqual(row["status"], "failed")
        self.assertEqual(row["message"], "已手动取消。")

    def test_video_topic_separates_caption_and_transcript(self):
        with self.store.open() as conn:
            from workbench.db import upsert_work
            work_id, _ = upsert_work(conn, {
                "platform": "douyin", "external_id": "cap-only-1", "source": "browser",
                "title": "标题示例", "kind": "video", "body": "这是视频下面的简介文案，不是逐字稿",
            }, None)
        topic = self.send("POST", "/topics", {"work_id": work_id})
        doc = self.client.get(f"/api/topics/{topic['id']}").json()
        self.assertEqual(doc["reference"], "")
        self.assertFalse(doc["source"]["has_transcript"])
        self.assertEqual(doc["source_caption"], "这是视频下面的简介文案，不是逐字稿")

    def test_self_account_category_and_filtering(self):
        created = self.send("POST", "/accounts", {"url": "https://www.douyin.com/user/myown", "category": "self", "name": "我的主号"})
        state = self.client.get("/api/state").json()
        self.assertEqual(state["accounts"][0]["id"], created["id"])
        self.assertEqual(state["accounts"][0]["category"], "self")
        with self.store.open() as conn:
            from workbench.db import upsert_work
            upsert_work(conn, {
                "platform": "douyin", "external_id": "self-w1", "source": "browser",
                "title": "我自己的视频", "kind": "video", "published": now() - 60, "likes": 88,
            }, created["id"])
        filtered = self.client.get("/api/state?category=self").json()["works"]
        self.assertEqual(len(filtered), 1)
        self.assertEqual(filtered[0]["category"], "self")
        self.send("PATCH", f"/accounts/{created['id']}", {"category": "benchmark"})
        self.assertEqual(len(self.client.get("/api/state?category=self").json()["works"]), 0)

    def test_self_url_sync_short_link_and_account_delete(self):
        self_acct = self.send("POST", "/accounts", {"url": "https://www.douyin.com/user/self?from_tab_name=main", "category": "self"})
        self.assertTrue(self_acct["id"])
        from workbench.platforms import read_account
        fake_captures = [
            {"status_code": 0, "user": {"sec_uid": "MS4wMYSELF", "nickname": "测试创作者", "follower_count": 320}},
            {"status_code": 0, "aweme_list": [
                {"aweme_id": "101", "desc": "我的第一条", "author": {"sec_uid": "MS4wMYSELF"}, "statistics": {"digg_count": 50}},
                {"aweme_id": "102", "desc": "别人的视频", "author": {"sec_uid": "MS4wOTHER"}, "statistics": {"digg_count": 99}},
            ]},
        ]
        class DummyCtx:
            pages = [object()]
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
        with patch("workbench.platforms.browser_context", return_value=DummyCtx()), \
                patch("workbench.platforms.observe", return_value=(fake_captures, None, [], "", "测试创作者", "")):
            name, followers, works = read_account(self.home, {"platform": "douyin", "external_id": "self", "url": "https://www.douyin.com/user/self"})
        self.assertEqual((name, followers, len(works), works[0]["external_id"]), ("测试创作者", 320, 1, "101"))

        with patch("workbench.app.resolve_short_link", return_value="https://www.douyin.com/user/MS4wLjABAAAAxyz"):
            created = self.send("POST", "/accounts", {"url": "https://v.douyin.com/abc123/", "category": "self"})
        self.assertTrue(created["id"])
        self.send("DELETE", f"/accounts/{created['id']}")
        self.assertEqual(len(self.client.get("/api/state").json()["accounts"]), 1)

    def test_delete_topic_cleans_versions_and_suggestions(self):
        topic = self.send("POST", "/topics", {"title": "待删除选题", "brief": "测试删除"})
        tid = topic["id"]
        self.send("POST", f"/topics/{tid}/versions", {"blocks": [{"id": "b1", "text": "段落内容"}], "version_id": None})
        self.send("DELETE", f"/topics/{tid}")
        topics = self.client.get("/api/state").json()["topics"]
        self.assertFalse(any(t["id"] == tid for t in topics))

    def test_account_overall_review_stats_ai_and_markdown_export(self):
        self.send("PATCH", "/settings", {"model_url": "http://127.0.0.1:9999", "model": "fixture"})
        acct = self.send("POST", "/accounts", {"url": "https://www.douyin.com/user/myacct", "category": "self", "name": "测试主号"})
        aid = acct["id"]
        base_ts = now()
        work_ids = []
        with self.store.open() as conn:
            from workbench.db import upsert_work
            samples = [
                ("AI工具实测第1期", 100, 12, 120),
                ("AI工具实测第2期", 120, 10, 140),
                ("AI工具实测第3期", 110, 8, 90),
                ("AI工具实测第4期", 130, 6, 150),
                ("AI工具实测第5期", 90, 5, 110),
                ("超级爆款：全自动工作流", 950, 3, 210),
                ("随手拍的日常碎碎念", 18, 4, 35),
            ]
            for title, likes, days_ago, dur in samples:
                wid, _ = upsert_work(conn, {
                    "platform": "douyin", "external_id": f"rev-{title}", "source": "browser",
                    "title": title, "kind": "video", "published": base_ts - days_ago * 86400,
                    "duration": dur, "likes": likes, "saves": likes // 2, "shares": likes // 10, "comments": 5,
                }, aid)
                work_ids.append(wid)

        initial = self.client.get(f"/api/accounts/{aid}/review").json()
        self.assertEqual(initial["stats"]["total"], 7)
        self.assertEqual(initial["stats"]["breakouts"], 1)
        self.assertEqual(initial["stats"]["top_works"][0]["title"], "超级爆款：全自动工作流")
        self.assertEqual(initial["stats"]["bottom_works"][0]["title"], "随手拍的日常碎碎念")
        self.assertTrue(initial["stats"]["duration_buckets"])
        self.assertTrue(initial["stats"]["time_buckets"])
        self.assertIsNone(initial["latest"])

        ai_reply = {
            "headline": "自动化工作流实测是当前最稳的爆款引擎。",
            "positioning": "聚焦普通人可用的 AI 效率工具与工作流。",
            "pillars": [
                {"topic": "自动化工作流实测", "verdict": "主攻爆款", "work_ids": [work_ids[5], work_ids[0], work_ids[1]], "reason": "具体可复制的工作流带来高收藏。"},
                {"topic": "日常碎碎念", "verdict": "谨慎/少发", "work_ids": [work_ids[6]], "reason": "缺少清晰受众痛点。"},
            ],
            "viral_formula": {"formula": "真实痛点 + 实测对比 + 可抄作业", "patterns": ["开头直接给结果"]},
            "pitfalls": ["少发无前情提要的日常"],
            "action_plan": ["每周固定 2 条工作流实测"],
            "next_topics": [{"title": "我用3个免费工具搭了一套自动剪辑流", "angle": "直接看节省的时间", "basis": "自动化工作流爆款倍数最高"}],
        }
        with patch("workbench.ai.httpx.post", return_value=answer(ai_reply)):
            created = self.send("POST", f"/accounts/{aid}/review")
        self.assertEqual(created["report"]["pillars"][0]["breakouts"], 1)
        self.assertEqual(created["report"]["pillars"][0]["count"], 3)

        after = self.client.get(f"/api/accounts/{aid}/review").json()
        self.assertEqual(len(after["history"]), 1)
        md = self.client.get(f"/api/accounts/{aid}/review.md")
        self.assertEqual(md.status_code, 200)
        self.assertIn("话题支柱爆款矩阵", md.text)
        self.assertIn("自动化工作流实测", md.text)

        self.send("DELETE", f"/accounts/{aid}")
        self.assertEqual(len(self.store.all("SELECT * FROM account_reviews WHERE account_id=?", (aid,))), 0)

    def test_hot_trends_and_brainstorm_topics(self):
        dy = parse_hot_source("抖音热榜", json.dumps({"word_list": [{"word": "AI视频神器更新", "hot_value": 520000}]}))
        bili = parse_hot_source("B站热搜", json.dumps({"data": {"trending": {"list": [{"keyword": "AI视频神器更新"}, {"show_name": "本地大模型评测"}]}}}))
        baidu = parse_hot_source("百度热搜", json.dumps({"data": {"cards": [{"content": [{"content": [{"word": "开源剪辑工作流", "hotScore": 88000, "url": "https://example.com/bd"}]}]}]}}))
        toutiao = parse_hot_source("头条热榜", json.dumps({"data": [{"Title": "普通人用AI提效", "HotValue": 120000, "Url": "https://example.com/tt"}]}))
        juejin = parse_hot_source("掘金热榜", json.dumps({"data": [{"content": {"title": "DeepSeek实战技巧", "content_id": "9988"}, "content_counter": {"hot_rank": 950}}]}))
        ithome = parse_hot_source("IT之家", "<rss version='2.0'><channel><item><title>AI桌面助手发布</title><link>https://www.ithome.com/1.htm</link></item></channel></rss>")
        self.assertEqual((dy[0]["hot"], bili[1]["title"], baidu[0]["hot"], toutiao[0]["title"], juejin[0]["url"], ithome[0]["title"]),
                         ("52.0万", "本地大模型评测", "8.8万", "普通人用AI提效", "https://juejin.cn/post/9988", "AI桌面助手发布"))

        def fake_get(url, **kwargs):
            if "iesdouyin" in url:
                return httpx.Response(200, text=json.dumps({"word_list": [{"word": "AI视频神器更新", "hot_value": 520000}]}))
            if "bilibili" in url:
                return httpx.Response(200, text=json.dumps({"data": {"trending": {"list": [{"keyword": "AI视频神器更新"}, {"keyword": "本地模型实测"}]}}}))
            if "ithome" in url:
                return httpx.Response(200, text="<rss version='2.0'><channel><item><title>AI桌面助手发布</title><link>https://www.ithome.com/1.htm</link></item></channel></rss>")
            return httpx.Response(500, text="error")

        with patch("workbench.platforms.httpx.get", side_effect=fake_get):
            fetched = fetch_hot_trends(force=True)
        titles = [item["title"] for item in fetched["items"]]
        self.assertEqual(titles, ["AI视频神器更新", "本地模型实测", "AI桌面助手发布"])
        self.assertEqual(fetched["sources"], ["抖音热榜", "B站热搜", "IT之家"])

        self.send("POST", "/demo")
        self.send("PATCH", "/settings", {"model_url": "http://127.0.0.1:9999", "model": "fixture"})
        works = self.client.get("/api/state").json()["works"]
        sample_id = works[0]["id"]

        with patch("workbench.app.fetch_hot_trends", return_value=fetched):
            trend_resp = self.client.get("/api/trends")
        self.assertEqual(trend_resp.status_code, 200)
        self.assertEqual(len(trend_resp.json()["items"]), 3)

        ai_brainstorm = {
            "summary": "结合今天AI热榜与你近期工具实测爆款，适合切热点借势与实测对比。",
            "topics": [
                {
                    "title": "AI视频神器刚更新，我用它3分钟复刻了一条爆款",
                    "tag": "热点借势",
                    "hook": "别再手搓剪辑了，刚放出的这个功能直接把时长砍半。",
                    "angle": "实测对比旧流程与新工作流的时间差，顺手拆解原爆款节奏。",
                    "why_now": "结合抖音热榜『AI视频神器更新』与参考账号工具实测高赞规律。",
                    "trend_ref": "AI视频神器更新",
                    "source_work_id": sample_id,
                },
                {
                    "title": "本地跑大模型到底卡不卡？普通电脑实测",
                    "tag": "不存在的标签",
                    "hook": "很多人说本地部署很吃显卡，我拿办公本跑给你看。",
                    "angle": "展示显存占用与真实出字速度。",
                    "why_now": "结合B站热搜『本地模型实测』。",
                    "trend_ref": "本地模型实测",
                    "source_work_id": 99999999,
                },
            ],
        }
        with patch("workbench.app.fetch_hot_trends", return_value=fetched), patch("workbench.ai.httpx.post", return_value=answer(ai_brainstorm)):
            res = self.send("POST", "/brainstorm", {"ids": [sample_id], "focus": "AI工作流", "use_trends": True})
        self.assertEqual(len(res["topics"]), 2)
        self.assertEqual(res["topics"][0]["source_work"]["id"], sample_id)
        self.assertEqual(res["topics"][1]["tag"], "自由脑洞")
        self.assertIsNone(res["topics"][1]["source_work_id"])

        created = self.send("POST", "/topics", {"title": res["topics"][0]["title"], "brief": res["topics"][0]["angle"]})
        self.assertTrue(created["id"])


if __name__ == "__main__":
    unittest.main()
