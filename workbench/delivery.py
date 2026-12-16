import base64
import csv
import hashlib
import json
import re
import shutil
import sqlite3
import tempfile
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from .db import encode, migrate, now
from .platforms import SourceError
from .secrets import protect


MEDIA_NAME = re.compile(r"[a-f0-9]{64}\.(mp4|m4a|mp3|mov|mkv|wav|webm|flac|aac)")


def verify_key(public_key, payload, install_id):
    try:
        fields = payload["license"]
        sign = base64.b64decode(payload["signature"], validate=True)
        key = Ed25519PublicKey.from_public_bytes(public_key)
        key.verify(sign, encode(fields).encode("utf-8"))
        if (fields["installation"] != install_id or fields["kind"] not in ("personal", "institution")
                or not isinstance(fields["expires"], int) or fields["expires"] <= now()):
            raise ValueError("terms")
    except (InvalidSignature, KeyError, TypeError, ValueError) as exc:
        raise SourceError("许可证签名无效、已过期或不属于当前安装。") from exc
    return fields


def license_status(store, public_key):
    if not public_key:
        return {"active": True, "kind": "development", "expires": None}
    path = store.home / "seat.json"
    if path.is_file():
        try:
            fields = verify_key(public_key, json.loads(path.read_bytes()), store.setting("install_id"))
            return {"active": True, "kind": fields["kind"], "expires": fields["expires"]}
        except (SourceError, ValueError):
            return {"active": False, "kind": "invalid", "expires": None}
    with store.open() as conn:
        conn.execute("INSERT OR IGNORE INTO settings VALUES ('trial_started',?)", (str(now()),))
        started = int(conn.execute("SELECT value FROM settings WHERE key='trial_started'").fetchone()[0])
    expires = started + 14*86400
    return {"active": expires > now(), "kind": "trial", "expires": expires}


def install_license(store, public_key, payload):
    if not public_key:
        raise SourceError("当前构建没有配置颁发方公钥。")
    verify_key(public_key, payload, store.setting("install_id"))
    temporary = store.home / "seat.tmp"
    temporary.write_text(encode(payload), encoding="utf-8")
    temporary.replace(store.home / "seat.json")
    return license_status(store, public_key)


def create_keys(private_path, public_path):
    if private_path.exists() or public_path.exists():
        raise SourceError("签发密钥已存在。请沿用现有密钥。")
    key = Ed25519PrivateKey.generate()
    with private_path.open("xb") as output:
        output.write(protect(key.private_bytes_raw()))
    with public_path.open("xb") as output:
        output.write(key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw))


def issue_batch(private_path, csv_path, destination, days, kind):
    key = Ed25519PrivateKey.from_private_bytes(protect(private_path.read_bytes(), unprotect=True))
    with csv_path.open(encoding="utf-8-sig", newline="") as stream:
        installations = list(csv.DictReader(stream))
    ids = [row.get("installation", "").strip().lower() for row in installations]
    if not ids or any(not re.fullmatch(r"[a-f0-9]{32}", ident) for ident in ids) or len(set(ids)) != len(ids):
        raise SourceError("CSV 的 installation 列须包含唯一的 32 位安装标识。")
    destination.mkdir(parents=True, exist_ok=True)
    if any((destination / (ident + ".json")).exists() for ident in ids):
        raise SourceError("输出目录已有匹配的许可证，请另选目录。")
    for ident in ids:
        payload = {"installation": ident, "kind": kind, "expires": now()+days*86400}
        token = {"license": payload, "signature": base64.b64encode(key.sign(encode(payload).encode())).decode()}
        with (destination / (ident + ".json")).open("x", encoding="utf-8") as stream:
            stream.write(encode(token))
    return len(ids)


def backup(store, filename, with_media):
    with tempfile.TemporaryDirectory() as temporary:
        snapshot = Path(temporary) / "workbench.sqlite"
        conn = sqlite3.connect(snapshot)
        try:
            with store.open() as source:
                source.backup(conn)
            with conn:
                conn.execute("DELETE FROM settings WHERE key IN ('install_id','trial_started','model_url','model')")
                conn.execute("DELETE FROM jobs WHERE status IN ('queued','running')")
            names = [row[0] for row in conn.execute("SELECT DISTINCT media FROM works WHERE media IS NOT NULL")]
        finally:
            conn.close()
        with ZipFile(filename, "w", compression=ZIP_DEFLATED) as archive:
            archive.writestr("manifest.json", encode({"version": 1, "media": bool(with_media)}))
            archive.write(snapshot, "workbench.sqlite")
            if with_media:
                for name in names:
                    item = store.media / name
                    if MEDIA_NAME.fullmatch(name) and item.is_file():
                        archive.write(item, "media/" + name)


def restore(store, filename):
    with tempfile.TemporaryDirectory(dir=store.home) as temporary:
        staging = Path(temporary)
        with ZipFile(filename) as archive:
            entries = archive.infolist()
            if len(entries) > 5000 or sum(info.file_size for info in entries) > 16 * 1024**3:
                raise SourceError("备份超过可恢复的文件数量或大小。")
            if json.loads(archive.read("manifest.json")).get("version") != 1:
                raise SourceError("这个备份版本不受支持。")
            for info in entries:
                name = info.filename
                if name == "workbench.sqlite" or (name.startswith("media/") and MEDIA_NAME.fullmatch(name[6:])):
                    with archive.open(info) as incoming, (staging / Path(name).name).open("wb") as output:
                        shutil.copyfileobj(incoming, output)
        candidate = staging / "workbench.sqlite"
        if not candidate.exists():
            raise SourceError("备份缺少数据库。")
        source = sqlite3.connect(candidate)
        try:
            if (source.execute("PRAGMA integrity_check").fetchone()[0] != "ok"
                    or source.execute("PRAGMA user_version").fetchone()[0] not in (1, 2, 3)):
                raise SourceError("数据库损坏或版本不兼容。")
            with source:
                migrate(source)
            settings = store.all("SELECT * FROM settings WHERE key IN ('install_id','trial_started','model_url','model')")
            with source:
                source.executemany("INSERT OR REPLACE INTO settings VALUES (?,?)",
                                   [(row["key"], row["value"]) for row in settings])
            for item in staging.iterdir():
                if MEDIA_NAME.fullmatch(item.name):
                    with item.open("rb") as stream:
                        if hashlib.file_digest(stream, "sha256").hexdigest() != item.stem:
                            raise SourceError("备份媒体校验失败。")
            for item in staging.iterdir():
                if MEDIA_NAME.fullmatch(item.name):
                    item.replace(store.media / item.name)
            with store.open() as conn:
                source.backup(conn)
        finally:
            source.close()
