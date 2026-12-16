from .db import encode, now, upsert_work


ACCOUNTS = [
    ("douyin", "周刊编辑室", "benchmark", 4367, [1080, 1580, 2200, 2525, 3200, 5100]),
    ("xiaohongshu", "林序的创作笔记", "benchmark", 12842, [185, 290, 437, 437, 480, 820]),
    ("douyin", "岛上工作室", "teacher", 28600, [380, 660, 800, 800, 980, 1350]),
    ("xiaohongshu", "小满编辑部", "benchmark", 7950, [120, 190, 260, 340, 410, 770]),
]

RECENT = [
    (0, "我用一周实测了六个 AI 工具，最后只留下这三个", 112834, 2, "video", 527),
    (1, "一个人写稿时，我会问自己的五个问题", 1165, 3, "image", None),
    (2, "别急着做内容，先把你的素材库搭起来", 1564, 5, "video", 161),
    (0, "从第一份参考到成稿，我的选题笔记长什么样", 3298, 44, "video", 614),
    (3, "一个普通周末的拍摄清单，附我的收音设置", 563, 70, "image", None),
    (1, "写到一半卡住了，我是这样找回主线的", 285, 84, "image", None),
]

TEXTS = [
    "最近大家都在问，到底哪个 AI 工具值得买？我把六个工具放进同一条工作流里跑了一周，直接给结论：没有全能王，只能按分工组合。",
    "写之前，我会花五分钟做一张最小的评估表，最后把「什么活找谁」直接贴出来给你看，照着抄就行。",
    "第一个要看的是你平时到底在做什么。比如我每周会查资料、写口播和改图，三个任务对模型的要求各不一样。",
    "试到第四天时，我顺便还折腾了半天话机机器人和半价会员活动，结果卡在扫码上浪费了两小时。",
    "回到正题，最稳的用法是用同一组真实素材测完三个工具，把最顺手的那一套固定成你的日常工作流。",
    "把经常做的工作列出来，每项选一个工具跑同样的素材。找到自己最容易重复使用的组合就够了。",
    "你的任务清单上最耗时间的是哪一项？可以把它写下来，今晚先测这一项，觉得有用记得收藏。",
]


def seed(store):
    stamp = now()
    with store.open() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if conn.execute("SELECT 1 FROM accounts WHERE source='demo' LIMIT 1").fetchone():
            return
        ids = []
        for index, (platform, name, category, followers, baseline) in enumerate(ACCOUNTS):
            ident = conn.execute(
                "INSERT INTO accounts(platform,external_id,url,name,category,source,followers,last_sync) VALUES(?,?,?,?,?,?,?,?)",
                (platform, f"demo-{index}", "", name, category, "demo", followers, stamp),
            ).lastrowid
            ids.append(ident)
            for offset, likes in enumerate(baseline, 1):
                upsert_work(conn, {
                    "platform": platform, "external_id": f"demo-{index}-{offset}", "source": "demo",
                    "title": f"{name}的第 {offset} 期创作记录",
                    "kind": "video" if platform == "douyin" else "image",
                    "published": stamp-(6+offset)*86400, "likes": likes,
                    "duration": 240 if platform == "douyin" else None,
                }, ident, stamp=stamp)
        for index, (author, title, likes, hours, kind, dur) in enumerate(RECENT):
            ident, _ = upsert_work(conn, {
                "platform": ACCOUNTS[author][0], "external_id": f"demo-new-{index}", "source": "demo",
                "title": title, "kind": kind, "published": stamp-hours*3600, "duration": dur,
                "likes": likes, "comments": max(12, likes//35), "saves": likes//2, "shares": likes//7,
                "body": "\n".join(TEXTS) if kind == "image" else None,
            }, ids[author], inbox=True, stamp=stamp)
            if index == 0:
                spans = [(0, 14), (14, 34), (34, 150), (150, 225), (225, 380), (380, 480), (480, 527)]
                segments = [{"id": str(i+1), "start": spans[i][0], "end": spans[i][1], "text": line,
                             "original": line, "model": "demo", "source": "演示逐字稿"} for i, line in enumerate(TEXTS)]
                specs = [
                    ("钩子", "直接抛出结论：没有全能工具，按任务分工给标签。", "开头先立结论和主线，后面全围绕它展开。"),
                    ("承诺", "预告实测六个工具，最后给出一张可照抄的评估表。", "交代了评测依据和观众能带走的清单。"),
                    ("论点", "拆解查资料、写口播、改图三类任务对模型的不同要求。", "把泛泛对比落地到具体高频创作场景。"),
                    ("跑题", "插了一段话机机器人和半价活动的个人折腾经历。", "与「按任务选工具」主线无关，容易拉低中段留存。"),
                    ("案例", "用同一组真实素材横向对比出各工具的强弱差距。", "给出可核对的实测体感，增强说服力。"),
                    ("收束", "总结出最小可重复的工作流组合原则。", "把信息收敛回观众今晚就能上手的方法。"),
                    ("引导", "让观众留言最耗时的环节并顺带提醒收藏。", "用具体行动问题和清单复用价值拉动评论与收藏。"),
                ]
                report = {
                    "summary": "用同一组真实创作任务评测六个 AI 工具，把复杂参数对比压成一张可直接照抄的分工表。",
                    "segments": [
                        {"ids": [str(i+1)], "label": label, "summary": summary, "comment": comment,
                         "start": spans[i][0], "end": spans[i][1]}
                        for i, (label, summary, comment) in enumerate(specs)
                    ],
                    "analysis_mode": "音轨逐字稿",
                    "strengths": [
                        "00:00 开场 14 秒直接给出反常识结论并预告结尾分工表，收藏动机明确（藏赞比 50%）。",
                        "03:45 用同一组真实素材跑完工作流的实测案例，比空讲参数更有代入感。",
                    ],
                    "dropoff": [
                        "02:30 段落插入半价活动与机器人折腾细节（约 75 秒），脱离「工具分工」主线，观众容易走神。",
                    ],
                    "ratios": {"saves": 50.0, "shares": 14.3},
                }
                conn.execute("UPDATE works SET transcript=?,report=? WHERE id=?", (encode(segments), encode(report), ident))
