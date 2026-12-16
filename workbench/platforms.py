import json
import os
import random
import re
import shutil
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, suppress
from pathlib import Path
from urllib.parse import parse_qs, quote, urljoin, urlsplit

import httpx


DY = ("douyin.com", "iesdouyin.com")
RED = ("xiaohongshu.com", "xhslink.com")
CDN = (
    "douyinvod.com", "bytecdn.cn", "bytecdn.com", "ibytedtos.com", "byteimg.com",
    "snssdk.com", "xhscdn.com", "xhscdn.net", "xiaohongshu.com",
    "zjcdn.com", "douyinpic.com", "amemv.com", "ixigua.com", "toutiaovod.com",
    "bdstatic.com", "bytedance.com",
)
BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36 Edg/131.0.0.0"
)


class SourceError(Exception):
    def __init__(self, message, status="unavailable"):
        super().__init__(message)
        self.status = status


def host_matches(host, suffixes):
    return any(host == suffix or host.endswith("." + suffix) for suffix in suffixes)


def secure_url(url, domains):
    parts = urlsplit(url)
    return bool(parts.scheme == "https" and parts.hostname and not parts.username and
                not parts.password and parts.port in (None, 443) and host_matches(parts.hostname, domains))


def parse_link(text, account=None):
    match = re.search(r"https://[A-Za-z0-9._~:/?#\[\]@!$&'()*+,;=%-]+", text)
    if match is None:
        raise SourceError("请输入抖音或小红书的 HTTPS 链接。")
    url = match.group(0).rstrip(").,;!?")
    for platform, domains, author, work in (
        ("douyin", DY, r"/user/([\w-]+)", r"/(?:video|note)/([0-9]+)"),
        ("xiaohongshu", RED, r"/user/profile/([a-zA-Z0-9]+)", r"/(?:explore|discovery/item)/([a-zA-Z0-9]+)"),
    ):
        if secure_url(url, domains):
            parts = urlsplit(url)
            key = re.search(author if account else work, parts.path)
            if key:
                return platform, key.group(1), url
            if not account and platform == "douyin":
                query = parse_qs(parts.query)
                for param in ("modal_id", "aweme_id"):
                    candidate = (query.get(param) or [""])[0]
                    if re.fullmatch(r"[0-9]+", candidate):
                        return platform, candidate, f"https://www.douyin.com/video/{candidate}"
            if parts.hostname in ("v.douyin.com", "xhslink.com", "www.xhslink.com"):
                return platform, None, url
    raise SourceError("链接不属于支持的平台，或链接类型与当前操作不符。")


def resolve_short_link(url):
    parts = urlsplit(url)
    if parts.hostname not in ("v.douyin.com", "xhslink.com", "www.xhslink.com"):
        return url
    allowed = DY + RED
    current = url
    try:
        with httpx.Client(timeout=15, follow_redirects=False, headers={"User-Agent": BROWSER_UA}) as client:
            for _ in range(5):
                response = client.get(current)
                if response.status_code in (301, 302, 303, 307, 308):
                    next_url = urljoin(current, response.headers.get("location", ""))
                    if not secure_url(next_url, allowed):
                        break
                    current = next_url
                    continue
                break
    except httpx.HTTPError as exc:
        raise SourceError("短链接解析失败，请在浏览器打开后复制完整主页地址。") from exc
    return current


def first(obj, *keys):
    for key in keys:
        value = obj.get(key)
        if value is not None and value != "":
            return value
    return None


def count(value):
    if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 10**12:
        return value, False
    if isinstance(value, str):
        match = re.fullmatch(r"(\d+(?:\.\d+)?)\s*([万亿wWkK]?)\+?", value.replace(",", "").strip())
        if match:
            suffix = match[2].lower()
            number = float(match[1]) * {"万": 10000, "亿": 100000000, "w": 10000, "k": 1000, "": 1}[suffix]
            if number <= 10**12:
                return int(number), bool(suffix or value.endswith("+"))
    return None, False


def timestamp(value):
    parsed, _ = count(value)
    if isinstance(value, int) and value > 10**12:
        parsed = value // 1000
    if parsed and parsed > 10**10:
        parsed //= 1000
    return parsed if parsed and 946684800 < parsed <= time.time()+86400 else None


def duration_seconds(value):
    parsed, _ = count(value)
    if parsed is None or parsed <= 0:
        return None
    if parsed > 10000:
        parsed //= 1000
    return parsed if 0 < parsed < 86400 else None


def collect_urls(candidates, domains):
    seen, result = set(), []
    for url in candidates:
        if isinstance(url, str) and url not in seen and secure_url(url, domains):
            seen.add(url)
            result.append(url)
    return result


def normalize_douyin(row, source):
    stats = row.get("statistics") or {}
    likes, approximate = count(stats.get("digg_count"))
    video = row.get("video") or {}
    raw_urls = list((video.get("play_addr") or {}).get("url_list") or [])
    for bitrate in video.get("bit_rate") or []:
        if isinstance(bitrate, dict):
            raw_urls.extend((bitrate.get("play_addr") or {}).get("url_list") or [])
    raw_urls.extend((video.get("download_addr") or {}).get("url_list") or [])
    media_urls = collect_urls(raw_urls, CDN)
    ident = str(row["aweme_id"])
    kind = "image" if row.get("images") or row.get("image_post_info") else "video"
    body = first(row, "desc", "caption")
    result = {
        "platform": "douyin", "external_id": ident, "source": source,
        "url": f"https://www.douyin.com/{'note' if kind == 'image' else 'video'}/{ident}",
        "title": (body or "未命名作品").splitlines()[0][:180], "body": body, "kind": kind,
        "published": timestamp(row.get("create_time")),
        "duration": duration_seconds(first(video, "duration") or row.get("duration")),
        "media_url": media_urls[0] if media_urls else None, "media_urls": media_urls,
        "likes": likes, "approximate": approximate, "saves": count(stats.get("collect_count"))[0],
        "shares": count(first(stats, "share_count", "forward_count"))[0],
        "comments": count(stats.get("comment_count"))[0],
    }
    plays = count(stats.get("play_count"))[0]
    if plays is not None:
        result["plays"] = plays
    return result


def normalize_red(row, source, page_url=None):
    card = row.get("note_card") or row.get("noteCard") or row
    counts = card.get("interact_info") or card.get("interactInfo") or card
    ident = first(card, "note_id", "noteId", "id") or row.get("id")
    if not isinstance(ident, str) or not re.fullmatch(r"[a-zA-Z0-9]+", ident):
        return None
    xsec_token = first(row, "xsec_token", "xsecToken") or first(card, "xsec_token", "xsecToken")
    default_url = f"https://www.xiaohongshu.com/explore/{ident}"
    if isinstance(xsec_token, str) and xsec_token:
        default_url += f"?xsec_token={xsec_token}&xsec_source=pc_user"
    likes, approximate = count(first(counts, "liked_count", "likedCount", "likes"))
    labels = card.get("image_list") or card.get("imageList") or []
    pictures = []
    for item in labels[:20]:
        link = first(item, "url_default", "urlDefault", "url", "urlPre")
        if isinstance(link, str) and secure_url(link, CDN):
            pictures.append(link)
    video = card.get("video") or {}
    raw_urls = []
    streams = ((video.get("media") or {}).get("stream") or {}) if isinstance(video, dict) else {}
    for stream in streams.values():
        if isinstance(stream, list):
            for entry in stream:
                if isinstance(entry, dict):
                    master = first(entry, "master_url", "masterUrl")
                    if master:
                        raw_urls.append(master)
                    raw_urls.extend(entry.get("backup_urls") or entry.get("backupUrls") or [])
    media_urls = collect_urls(raw_urls, CDN)
    raw_dur = (
        first(video.get("capa") or {}, "duration")
        or first((video.get("media") or {}).get("video") or {}, "duration")
        or first(card, "duration")
    ) if isinstance(video, dict) else first(card, "duration")
    return {
        "platform": "xiaohongshu", "external_id": ident, "source": source,
        "url": page_url or default_url,
        "title": str(first(card, "display_title", "displayTitle", "title", "desc") or "未命名作品")[:180],
        "body": card.get("desc"), "kind": "video" if card.get("type") == "video" else "image",
        "published": timestamp(first(card, "time", "create_time", "publish_time", "publishTime")),
        "duration": duration_seconds(raw_dur),
        "likes": likes, "approximate": approximate,
        "comments": count(first(counts, "comment_count", "commentCount", "comments_count"))[0],
        "saves": count(first(counts, "collected_count", "collectedCount"))[0],
        "shares": count(first(counts, "share_count", "shared_count", "sharedCount"))[0],
        "pictures": pictures, "media_url": media_urls[0] if media_urls else None, "media_urls": media_urls,
    }


@contextmanager
def browser_context(home, visible=False):
    from playwright.sync_api import Error, sync_playwright

    with sync_playwright() as engine:
        try:
            context = engine.chromium.launch_persistent_context(
                str(home / "browser"), channel="msedge", headless=not visible, locale="zh-CN",
                args=["--disable-background-networking", "--disable-blink-features=AutomationControlled"],
            )
            context.add_init_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined});")
        except Error as error:
            raise SourceError("无法打开工作台的 Edge 配置。请确认 Edge 已安装，并关闭正在使用的工作台登录窗口。") from error
        try:
            yield context
        finally:
            with suppress(Error):
                context.close()


def observe(page, url, platform, is_account, page_limit=4):
    from playwright.sync_api import Error, TimeoutError

    captured = []
    paths = ("aweme/post", "profile/other", "profile/self") if is_account else ("aweme/detail",)
    if platform == "xiaohongshu":
        paths = ("user_posted", "user/otherinfo") if is_account else ("/feed",)
    domains = DY if platform == "douyin" else RED

    def on_response(response):
        if (response.status != 200 or not secure_url(response.url, domains)
                or not any(path in urlsplit(response.url).path for path in paths)):
            return
        with suppress(Error, ValueError):
            result = response.json()
            if isinstance(result, dict):
                captured.append(result)

    page.on("response", on_response)
    try:
        navigation = page.goto(url, wait_until="domcontentloaded", timeout=22000)
        if navigation is not None and navigation.status in (401, 403, 429):
            raise SourceError(f"平台页面返回 {navigation.status}。请检查登录状态或稍后重试。", "login")
        page.wait_for_timeout(random.randint(2100, 3100))
        if is_account:
            for _ in range(page_limit):
                page.evaluate("window.scrollBy({top: Math.max(700, window.innerHeight * 1.4), behavior: 'smooth'})")
                page.wait_for_timeout(random.randint(750, 1550))
                page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                page.wait_for_timeout(random.randint(450, 900))
        state = None
        if platform == "xiaohongshu":
            state = page.evaluate("""() => {
              const s = window.__INITIAL_STATE__;
              if (!s) return null;
              if (s.note?.noteDetailMap) return Object.values(s.note.noteDetailMap).map(x=>x.note);
              if (!s.user) return null;
              return {pageNotes:s.user.notes, profile:s.user.userPageData};
            }""")
        links = page.eval_on_selector_all("a[href]", "(links) => links.map(a => a.href)")
        try:
            body = page.locator("body").inner_text(timeout=2500)
        except TimeoutError:
            body = ""
        return captured, state, links, page.url, page.title(), body
    except TimeoutError as error:
        raise SourceError("平台页面加载超时。", "retry") from error
    except Error as error:
        raise SourceError("打开平台页面失败。", "retry") from error
    finally:
        page.remove_listener("response", on_response)


def source_unavailable(body):
    if any(word in body for word in ("验证码", "安全验证", "访问频繁", "登录后查看", "请登录", "扫码登录")):
        raise SourceError("页面需要通过平台正常登录或验证。请在设置中打开工作台登录窗口。", "login")
    raise SourceError("此页面没有提供可读取的数据。可以检查平台登录或更换数据来源。")


def read_account(home, account):
    platform, ident, url = account["platform"], account["external_id"], account["url"]
    with browser_context(home) as context:
        page = context.pages[0] if context.pages else context.new_page()
        captures, state, links, landing, title, body = observe(page, url, platform, True)
        profile = {}
        rows = []
        readable = False
        if platform == "douyin":
            valid_items = [item for item in captures if item.get("status_code") in (None, 0)]
            for item in valid_items:
                profile.update(item.get("user") or {})
            expected_uid = profile.get("sec_uid") if ident.lower() == "self" else ident
            for item in valid_items:
                if isinstance(item.get("aweme_list"), list):
                    readable = True
                    for row in item["aweme_list"]:
                        if not row.get("aweme_id"):
                            continue
                        author = row.get("author") or {}
                        if not expected_uid or author.get("sec_uid") == expected_uid:
                            if not profile and author:
                                profile.update(author)
                            rows.append(normalize_douyin(row, "browser"))
        else:
            embeds = {urlsplit(link).path.rstrip("/").split("/")[-1]: link for link in links
                      if secure_url(link, RED) and "/explore/" in urlsplit(link).path}
            data_list = [item.get("data") or {} for item in captures if item.get("success") is not False]
            if isinstance(state, dict):
                profile = state.get("profile") or {}
                for tab in state.get("pageNotes") or []:
                    if isinstance(tab, list):
                        data_list.append({"notes": tab})
            for data in data_list:
                if isinstance(data.get("notes"), list):
                    readable = True
                    for item in data["notes"]:
                        row = normalize_red(item, "browser")
                        if row:
                            row["url"] = embeds.get(row["external_id"], row["url"])
                            rows.append(row)
            for row in list({item["external_id"]: item for item in rows}.values())[:35]:
                if not row["published"] and row["external_id"] in embeds:
                    with suppress(SourceError):
                        detail = read_detail_from_page(page, row["url"])
                        row.update({key: value for key, value in detail.items() if value is not None and value != []})
        if not readable:
            source_unavailable(body)
        if not rows and any(word in body for word in ("登录后查看", "扫码登录", "安全验证")):
            source_unavailable(body)
        details = profile.get("basicInfo") or profile
        name = first(details, "nickname", "nickName") or title.split(" - ")[0]
        followers, approximate = count(first(profile, "follower_count", "fans"))
        if followers is None:
            for stat in profile.get("interactions") or []:
                if stat.get("type") == "fans":
                    followers, approximate = count(stat.get("count"))
        return name[:100], followers if not approximate else None, list({row["external_id"]: row for row in rows}.values())


def read_detail_from_page(page, url):
    platform, ident, _ = parse_link(url)
    captures, state, _, landing, _, body = observe(page, url, platform, False)
    try:
        _, resolved, _ = parse_link(landing)
    except SourceError:
        source_unavailable(body)
    ident = ident or resolved
    if platform == "douyin":
        for item in captures:
            row = item.get("aweme_detail") or {}
            if str(row.get("aweme_id")) == ident:
                return normalize_douyin(row, "browser")
    else:
        notes = list(state) if isinstance(state, list) else []
        for item in captures:
            notes.extend((item.get("data") or {}).get("items") or [])
        for note in notes:
            row = normalize_red(note or {}, "browser", landing)
            if row and row["external_id"] == ident:
                return row
    source_unavailable(body)


def read_detail(home, url):
    with browser_context(home) as context:
        page = context.pages[0] if context.pages else context.new_page()
        return read_detail_from_page(page, url)


def vendor_account(account, token, page_limit=4):
    if not token:
        raise SourceError("请先在设置中保存 JustOneAPI 令牌。", "login")
    dy = account["platform"] == "douyin"
    path = "/api/douyin/get-user-video-list/v3" if dy else "/api/xiaohongshu/get-user-note-list/v4"
    query = {"token": token, "secUid" if dy else "userId": account["external_id"]}
    if dy:
        query["maxCursor"] = 0
    results = []
    profile = {}
    with httpx.Client(timeout=75) as client:
        for _ in range(page_limit):
            try:
                response = client.get("https://api.justoneapi.com" + path, params=query)
                payload = response.json()
            except (httpx.HTTPError, ValueError) as error:
                raise SourceError("数据服务暂时无法访问。", "retry") from error
            code = payload.get("code")
            if code != 0:
                status = "retry" if code in (301, 500) else "login" if code == 100 else "unavailable"
                raise SourceError(f"数据服务返回状态码 {code}。", status)
            data = payload.get("data") or {}
            items = data.get("aweme_list" if dy else "notes")
            if not isinstance(items, list):
                raise SourceError("数据服务没有返回预期的作品列表。")
            if items and dy:
                profile = items[0].get("author") or {}
            if items and not dy:
                profile = items[0].get("user") or {}
            results.extend(
                work for item in items
                if (work := normalize_douyin(item, "justone") if dy and item.get("aweme_id")
                    else normalize_red(item, "justone") if not dy else None)
            )
            if not data.get("has_more") or not items:
                break
            key = "maxCursor" if dy else "lastCursor"
            cursor = data.get("max_cursor") if dy else items[-1].get("cursor")
            if cursor is None or cursor == query.get(key):
                raise SourceError("数据服务分页游标丢失，已停止本次读取。")
            query[key] = cursor
    return first(profile, "nickname", "nick_name") or account["name"], count(profile.get("follower_count"))[0], results


def _stream_to_file(response, destination):
    media_type = response.headers.get("content-type", "")
    if media_type and not media_type.startswith(("video/", "audio/", "application/octet-stream")):
        raise SourceError("平台返回的不是音视频文件。")
    written = 0
    with destination.open("wb") as output:
        for chunk in response.iter_bytes():
            written += len(chunk)
            if written > 300 * 1024 * 1024:
                raise SourceError("单个媒体文件超过 300 MB。")
            output.write(chunk)
    if not written:
        raise SourceError("平台返回的媒体为空。")


def find_edge():
    located = shutil.which("msedge") or shutil.which("msedge.exe")
    if located:
        return located
    candidates = [
        Path(os.environ.get("PROGRAMFILES(X86)", "")) / "Microsoft/Edge/Application/msedge.exe",
        Path(os.environ.get("PROGRAMFILES", "")) / "Microsoft/Edge/Application/msedge.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft/Edge/Application/msedge.exe",
    ]
    for path in candidates:
        if path.is_file():
            return str(path)
    return None


def download_media(url_or_urls, destination, platform="douyin", browser_request=None):
    raw_list = [url_or_urls] if isinstance(url_or_urls, str) else list(url_or_urls or [])
    allowed_domains = CDN + DY + RED
    urls = collect_urls(raw_list, allowed_domains)[:6]
    if not urls:
        raise SourceError("平台没有返回可获取的视频地址。可导入已获授权的媒体文件。")
    headers = {
        "User-Agent": BROWSER_UA,
        "Referer": "https://www.xiaohongshu.com/" if platform == "xiaohongshu" else "https://www.douyin.com/",
        "Accept": "*/*",
    }
    last_error = None
    timeout = httpx.Timeout(connect=10.0, read=30.0, write=15.0, pool=10.0)
    with httpx.Client(timeout=timeout, follow_redirects=False) as client:
        for candidate in urls:
            current = candidate
            for _ in range(5):
                try:
                    with client.stream("GET", current, headers=headers) as response:
                        if response.status_code in (301, 302, 303, 307, 308):
                            location = response.headers.get("location", "")
                            next_url = urljoin(current, location)
                            if not secure_url(next_url, allowed_domains):
                                raise SourceError("重定向到不受信任的来源。")
                            current = next_url
                            continue
                        if response.status_code != 200:
                            last_error = SourceError("视频地址已失效或来源限制读取。")
                            break
                        _stream_to_file(response, destination)
                        return
                except httpx.HTTPError as exc:
                    last_error = SourceError("视频地址下载连接失败。")
                    break
    if browser_request is not None:
        for candidate in urls:
            try:
                reply = browser_request.get(candidate, headers=headers, timeout=45000)
                if reply.status == 200:
                    data = reply.body()
                    if len(data) > 300 * 1024 * 1024:
                        raise SourceError("单个媒体文件超过 300 MB。")
                    if data:
                        destination.write_bytes(data)
                        return
            except SourceError:
                raise
            except Exception:
                continue
    raise last_error or SourceError("视频地址已失效或来源限制读取。")


def download_work_media(home, url, destination):
    with browser_context(home) as context:
        page = context.pages[0] if context.pages else context.new_page()
        info = read_detail_from_page(page, url)
        candidates = info.get("media_urls") or info.get("media_url")
        download_media(candidates, destination, info["platform"], browser_request=context.request)
        return info


_TRENDS_CACHE = {"ts": 0.0, "data": None}
_TRENDS_TTL = 900

HOT_SOURCES = (
    ("抖音热榜", "social", "https://www.iesdouyin.com/web/api/v2/hotsearch/billboard/word/", {"Referer": "https://www.douyin.com/"}),
    ("B站热搜", "social", "https://api.bilibili.com/x/web-interface/wbi/search/square?limit=15", {"Referer": "https://www.bilibili.com/"}),
    ("百度热搜", "social", "https://top.baidu.com/api/board?platform=wise&tab=realtime", {}),
    ("头条热榜", "social", "https://www.toutiao.com/hot-event/hot-board/?origin=toutiao_pc", {}),
    ("掘金热榜", "tech", "https://api.juejin.cn/content_api/v1/content/article_rank?category_id=6809637773935378440&type=hot", {}),
    ("IT之家", "tech", "https://www.ithome.com/rss/", {}),
)


def _format_hot(value):
    if value is None or isinstance(value, bool):
        return ""
    if isinstance(value, (int, float)):
        num = float(value)
    else:
        raw = str(value).strip()
        if not raw:
            return ""
        try:
            num = float(raw)
        except ValueError:
            return raw[:24]
    if num >= 10000:
        return f"{num / 10000:.1f}万"
    return str(int(num)) if num > 0 else ""


def parse_hot_source(name, raw_text, payload=None):
    """Parse normalized hot-trend rows from a verified source response."""
    items = []
    if name == "IT之家":
        if not raw_text:
            return items
        root = ET.fromstring(raw_text)
        for node in root.findall("./channel/item"):
            title = (node.findtext("title") or "").strip()
            link = (node.findtext("link") or "").strip()
            if title:
                items.append({"platform": name, "group": "tech", "title": title, "hot": "", "url": link})
        return items

    data = payload if payload is not None else json.loads(raw_text or "{}")
    if not isinstance(data, dict):
        return items

    if name == "抖音热榜":
        for row in data.get("word_list") or []:
            title = str(row.get("word") or "").strip()
            if title:
                items.append({
                    "platform": name, "group": "social", "title": title,
                    "hot": _format_hot(row.get("hot_value")),
                    "url": f"https://www.douyin.com/search/{quote(title)}",
                })
    elif name == "B站热搜":
        rows = (((data.get("data") or {}).get("trending") or {}).get("list")) or []
        for row in rows:
            title = str(row.get("show_name") or row.get("keyword") or "").strip()
            if title:
                items.append({
                    "platform": name, "group": "social", "title": title,
                    "hot": _format_hot(row.get("heat_score")),
                    "url": f"https://search.bilibili.com/all?keyword={quote(title)}",
                })
    elif name == "百度热搜":
        cards = (data.get("data") or {}).get("cards") or []
        content = cards[0].get("content") if cards else []
        rows = content[0].get("content") if content and isinstance(content[0], dict) else (content or [])
        for row in rows or []:
            if not isinstance(row, dict):
                continue
            title = str(row.get("word") or row.get("query") or "").strip()
            if title:
                items.append({
                    "platform": name, "group": "social", "title": title,
                    "hot": _format_hot(row.get("hotScore")),
                    "url": str(row.get("url") or f"https://www.baidu.com/s?wd={quote(title)}").strip(),
                })
    elif name == "头条热榜":
        for row in data.get("data") or []:
            title = str(row.get("Title") or "").strip()
            if title:
                items.append({
                    "platform": name, "group": "social", "title": title,
                    "hot": _format_hot(row.get("HotValue")),
                    "url": str(row.get("Url") or "").strip(),
                })
    elif name == "掘金热榜":
        for row in data.get("data") or []:
            info = row.get("content") or {}
            title = str(info.get("title") or "").strip()
            cid = str(info.get("content_id") or "").strip()
            hot = (row.get("content_counter") or {}).get("hot_rank")
            if title:
                items.append({
                    "platform": name, "group": "tech", "title": title,
                    "hot": _format_hot(hot),
                    "url": f"https://juejin.cn/post/{cid}" if cid else "",
                })
    return items


def _fetch_one_hot_source(spec, limit):
    name, _, url, extra_headers = spec
    headers = {"User-Agent": BROWSER_UA, **extra_headers}
    try:
        response = httpx.get(url, headers=headers, timeout=5.0, follow_redirects=True)
        if response.status_code != 200:
            return name, []
        parsed = parse_hot_source(name, response.text)
        return name, parsed[:limit]
    except Exception:
        return name, []


def fetch_hot_trends(force=False, limit_per_source=8):
    """Fetch and deduplicate live zero-key hot trends with a 15-minute in-memory TTL cache."""
    now_ts = time.time()
    cached = _TRENDS_CACHE.get("data")
    if not force and cached and now_ts - _TRENDS_CACHE.get("ts", 0.0) < _TRENDS_TTL:
        return cached

    with ThreadPoolExecutor(max_workers=len(HOT_SOURCES)) as pool:
        results = list(pool.map(lambda spec: _fetch_one_hot_source(spec, limit_per_source), HOT_SOURCES))

    items = []
    sources = []
    seen = set()
    for name, rows in results:
        if rows:
            sources.append(name)
        for row in rows:
            key = re.sub(r"[\W_]+", "", row["title"].lower())
            if not key or key in seen:
                continue
            seen.add(key)
            items.append(row)

    result = {"items": items, "sources": sources, "fetched_at": int(now_ts)}
    if items:
        _TRENDS_CACHE["ts"] = now_ts
        _TRENDS_CACHE["data"] = result
    return result
