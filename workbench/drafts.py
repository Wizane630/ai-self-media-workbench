from pathlib import Path
from uuid import uuid4

from .ai import as_text, ask, humanize_blocks, interview_topic, revise_blocks, similarity
from .db import decode, encode, now
from .platforms import SourceError


def documents(store, topic_id):
    topic = store.get("SELECT * FROM topics WHERE id=?", (topic_id,))
    if not topic:
        raise SourceError("选题不存在。")
    topic["chat"] = decode(topic.get("chat_json"), [])
    versions = store.all("SELECT * FROM versions WHERE topic_id=? ORDER BY id DESC", (topic_id,))
    for version in versions:
        for field in ("blocks", "references_json", "missing"):
            version[field] = decode(version[field], [])
        version["unknowns"] = decode(version.get("unknowns_json"), [])
        version["humanizer_note"] = version.get("humanizer_note") or ""
    options = store.all("SELECT * FROM suggestions WHERE topic_id=? ORDER BY id DESC", (topic_id,))
    source = store.get("SELECT * FROM works WHERE id=?", (topic["work_id"],)) if topic["work_id"] else None
    reference = ""
    source_caption = ""
    source_report = None
    if source:
        if source["kind"] == "video":
            reference = "\n".join(item["text"] for item in decode(source["transcript"], []))
            source_caption = (source["body"] or "")[:4000]
        else:
            reference = source["body"] or ""
        source_report = decode(source.get("report"))
        source = {
            "id": source["id"],
            "title": source["title"],
            "url": source["url"],
            "kind": source["kind"],
            "has_transcript": bool(reference),
            "has_media": bool(source.get("media") and (store.media / Path(source["media"]).name).is_file()),
        }
    score = similarity(versions[0]["blocks"], reference) if versions else {"value": None, "verdict": None, "level": "none", "matches": []}
    profile_ids = {row["id"] for row in store.all("SELECT id FROM entries WHERE kind='profile'")}
    used_profile = bool(versions and any(ref.get("entry_id") in profile_ids for ref in versions[0]["references_json"]))
    return {
        "topic": topic, "versions": versions, "suggestions": options,
        "source": source, "source_report": source_report, "source_caption": source_caption,
        "reference": reference[:40000], "similarity": score,
        "used_profile": used_profile, "edit_count": max(0, len(versions) - 1),
    }


def insert_version(conn, topic_id, base_id, blocks, references, missing, reason, humanizer_note="", unknowns=None):
    current = conn.execute("SELECT MAX(id) id FROM versions WHERE topic_id=?", (topic_id,)).fetchone()["id"]
    if current != base_id:
        raise SourceError("草稿已有更新，刷新后再修改。")
    return conn.execute(
        "INSERT INTO versions(topic_id,parent_id,blocks,references_json,missing,humanizer_note,unknowns_json,reason,created) VALUES(?,?,?,?,?,?,?,?,?)",
        (topic_id, current, encode(blocks), encode(references), encode(missing), humanizer_note or "", encode(unknowns or []), reason, now()),
    ).lastrowid


def blocks_from(value):
    if not isinstance(value, list) or not 1 <= len(value) <= 100:
        raise SourceError("请填写 1 至 100 个稿件段落。")
    result = []
    for item in value:
        text = as_text(item.get("text"), 20000) if isinstance(item, dict) else as_text(item, 20000)
        if text:
            ident = as_text(item.get("id"), 80) if isinstance(item, dict) else ""
            result.append({"id": ident or uuid4().hex[:12], "text": text})
    if not result or len({row["id"] for row in result}) != len(result):
        raise SourceError("稿件空白或段落 ID 重复。")
    return result


def _normalize_unknowns(raw_items):
    items = []
    for entry in (raw_items or [])[:20]:
        question = as_text(entry.get("question") if isinstance(entry, dict) else entry, 300)
        if question:
            items.append({"id": uuid4().hex[:8], "question": question, "answer": "", "entry_id": None})
    return items


def write_version(store, topic_id, incoming):
    found = documents(store, topic_id)
    version = found["versions"][0] if found["versions"] else None
    action = incoming.get("action", "save")
    references = version["references_json"] if version else []
    missing = version["missing"] if version else []
    humanizer_note = version["humanizer_note"] if version else ""
    unknowns = version["unknowns"] if version else []
    if action == "restore":
        older = next((item for item in found["versions"] if item["id"] == incoming.get("restore_id")), None)
        if not older:
            raise SourceError("历史版本不存在。")
        blocks, references, missing = older["blocks"], older["references_json"], older["missing"]
        humanizer_note, unknowns = older["humanizer_note"], older["unknowns"]
        reason = "恢复历史版本"
    elif action == "undo":
        if len(found["versions"]) < 2:
            raise SourceError("当前没有可撤销的上一步版本。")
        older = found["versions"][1]
        blocks, references, missing = older["blocks"], older["references_json"], older["missing"]
        humanizer_note, unknowns = older["humanizer_note"], older["unknowns"]
        reason = "撤销上次修改"
    elif action == "humanize":
        if not version:
            raise SourceError("请先生成或保存草稿。")
        blocks, humanizer_note = humanize_blocks(store, version["blocks"])
        reason = "去 AI 味（Humanizer）"
    elif action == "revise":
        if not version:
            raise SourceError("请先生成或保存草稿。")
        instruction = as_text(incoming.get("request"), 4000)
        if not instruction:
            raise SourceError("请先填写修改意见。")
        blocks, note = revise_blocks(
            store, version["blocks"], instruction, found["topic"]["brief"],
            block_id=incoming.get("block_id") or None,
        )
        if incoming.get("auto_humanize") is True:
            blocks, h_note = humanize_blocks(store, blocks)
            humanizer_note = h_note
        else:
            humanizer_note = note
        reason = "按意见改稿：" + instruction[:30]
    elif action == "generate":
        topic = found["topic"]
        if not topic["brief"].strip():
            raise SourceError("请先保存创作意图或素材说明。")
        selected = {int(ident) for ident in incoming.get("entry_ids", [])}
        entries = [item for item in store.all("SELECT id,kind,title,content FROM entries") if item["id"] in selected]
        result = ask(
            store, "初稿",
            "按用户创作意图与先聊记录写可朗读中文口播稿。参考内容和参考拆解只作为结构灵感。"
            "按自然逻辑分成 3–6 个完整段落（不要一句话拆成一段）。"
            "不得捏造个人故事或数字，未知的个人经历细节请用【待补……】在正文中标记，并把向作者追问的具体问题列在 unknowns。"
            "missing 只列需要实拍的录屏、截图或画面素材。"
            "返回 {blocks:[字符串],missing:[字符串],unknowns:[{question:字符串}]}。",
            {
                "title": topic["title"], "brief": topic["brief"],
                "chat": topic["chat"][-12:],
                "source_report": found["source_report"],
                "reference": found["reference"], "entries": entries,
            },
        )
        blocks = blocks_from(result.get("blocks"))
        missing = [as_text(item) for item in (result.get("missing") or [])[:30] if as_text(item)]
        unknowns = _normalize_unknowns(result.get("unknowns"))
        humanizer_note = ""
        if incoming.get("auto_humanize") is True:
            blocks, humanizer_note = humanize_blocks(store, blocks)
        references = [{"entry_id": entry["id"], "title": entry["title"]} for entry in entries]
        if found["source"]:
            references.insert(0, {"work_id": found["source"]["id"], "title": found["source"]["title"]})
        reason = "生成初稿"
    else:
        blocks = blocks_from(incoming.get("blocks"))
        reason = "手动保存"
    with store.open() as conn:
        conn.execute("BEGIN IMMEDIATE")
        return insert_version(conn, topic_id, incoming.get("version_id"), blocks, references, missing, reason, humanizer_note, unknowns)


def chat_topic(store, topic_id, message=""):
    found = documents(store, topic_id)
    topic = found["topic"]
    history = list(topic["chat"])
    user_text = as_text(message, 4000)
    if user_text:
        history.append({"role": "user", "content": user_text, "created": now()})
    else:
        history.append({"role": "user", "content": "请先问我 2–3 个关键问题，帮我明确这期视频的切入角度和真实素材。", "created": now()})
    profile_entries = store.all("SELECT id,title,content FROM entries WHERE kind='profile' ORDER BY id DESC LIMIT 12")
    reply = interview_topic(store, topic, found["reference"], found["source_report"], profile_entries, history)
    history.append({
        "role": "assistant", "content": reply["reply"],
        "questions": reply["questions"], "suggested_brief": reply["suggested_brief"],
        "ready": reply["ready"], "created": now(),
    })
    store.write("UPDATE topics SET chat_json=? WHERE id=?", (encode(history), topic_id))
    return {"chat": history, "suggested_brief": reply["suggested_brief"], "ready": reply["ready"]}


def save_unknowns(store, topic_id, answers):
    found = documents(store, topic_id)
    version = found["versions"][0] if found["versions"] else None
    if not version:
        raise SourceError("当前还没有可保存问答的草稿版本。")
    answer_map = {
        str(item.get("id")): as_text(item.get("answer"), 8000)
        for item in (answers or []) if isinstance(item, dict) and item.get("id")
    }
    unknowns = list(version["unknowns"])
    references = list(version["references_json"])
    known_ref_ids = {ref.get("entry_id") for ref in references if ref.get("entry_id")}
    saved_entries = []
    stamp = now()
    with store.open() as conn:
        conn.execute("BEGIN IMMEDIATE")
        for item in unknowns:
            text = answer_map.get(item["id"], item.get("answer", ""))
            item["answer"] = text
            if not text:
                continue
            eid = item.get("entry_id")
            if eid and conn.execute("SELECT id FROM entries WHERE id=?", (eid,)).fetchone():
                conn.execute("UPDATE entries SET content=?,updated=? WHERE id=?", (text, stamp, eid))
            else:
                eid = conn.execute(
                    "INSERT INTO entries(kind,title,content,work_id,segment_id,updated) VALUES('profile',?,?,?,NULL,?)",
                    (item["question"][:160], text, found["topic"]["work_id"], stamp),
                ).lastrowid
                item["entry_id"] = eid
            if eid not in known_ref_ids:
                references.append({"entry_id": eid, "title": item["question"][:160]})
                known_ref_ids.add(eid)
            saved_entries.append({"id": eid, "title": item["question"][:160], "content": text})
        conn.execute("UPDATE versions SET unknowns_json=?, references_json=? WHERE id=?",
                     (encode(unknowns), encode(references), version["id"]))
    return {"unknowns": unknowns, "saved_entries": saved_entries, "references": references}


def review(store, topic_id, incoming):
    found = documents(store, topic_id)
    version = found["versions"][0] if found["versions"] else None
    if not version or version["id"] != incoming.get("version_id"):
        raise SourceError("请先保存当前稿件。")
    target = incoming.get("block_id")
    visible = [row for row in version["blocks"] if not target or row["id"] == target]
    if not visible:
        raise SourceError("要修改的段落已变更。")
    result = ask(
        store, "审稿",
        "只修改 target_blocks 中的段落，保持事实和原意。优先短句、口语、具体动词。"
        "返回 {suggestions:[{block_id,replacement,note}]}，每段至多一条。",
        {"request": as_text(incoming.get("request")) or "调整成适合口播的表达",
         "target_blocks": visible, "context": version["blocks"]},
    )
    allowed = {row["id"] for row in visible}
    suggestions = {}
    for row in result.get("suggestions") or []:
        if isinstance(row, dict) and row.get("block_id") in allowed and as_text(row.get("replacement")):
            suggestions[row["block_id"]] = (as_text(row["replacement"], 20000), as_text(row.get("note")))
    if not suggestions:
        raise SourceError("模型没有返回可应用的段落建议。")
    with store.open() as conn:
        conn.execute("BEGIN IMMEDIATE")
        current = conn.execute("SELECT MAX(id) id FROM versions WHERE topic_id=?", (topic_id,)).fetchone()["id"]
        if current != version["id"]:
            raise SourceError("审稿期间草稿已变化，请重新审稿。")
        conn.executemany(
            "INSERT INTO suggestions(topic_id,version_id,block_id,replacement,note) VALUES(?,?,?,?,?)",
            [(topic_id, version["id"], ident, text, note) for ident, (text, note) in suggestions.items()],
        )


def resolve_suggestion(store, topic_id, suggestion_id, accept):
    with store.open() as conn:
        conn.execute("BEGIN IMMEDIATE")
        suggestion = conn.execute("SELECT * FROM suggestions WHERE id=? AND topic_id=?",
                                  (suggestion_id, topic_id)).fetchone()
        if not suggestion or suggestion["status"] != "pending":
            raise SourceError("建议已处理或不存在。")
        if accept:
            current = conn.execute("SELECT * FROM versions WHERE topic_id=? ORDER BY id DESC LIMIT 1", (topic_id,)).fetchone()
            original = conn.execute("SELECT blocks FROM versions WHERE id=?", (suggestion["version_id"],)).fetchone()
            before = next((item for item in decode(original["blocks"]) if item["id"] == suggestion["block_id"]), None)
            blocks = decode(current["blocks"])
            after = next((item for item in blocks if item["id"] == suggestion["block_id"]), None)
            if not after or before != after:
                raise SourceError("目标段落已有修改，请重新审稿。")
            after["text"] = suggestion["replacement"]
            insert_version(conn, topic_id, current["id"], blocks, decode(current["references_json"], []),
                           decode(current["missing"], []), "采纳修改建议",
                           current["humanizer_note"] or "", decode(current["unknowns_json"], []))
        conn.execute("UPDATE suggestions SET status=? WHERE id=?", ("accepted" if accept else "rejected", suggestion_id))
