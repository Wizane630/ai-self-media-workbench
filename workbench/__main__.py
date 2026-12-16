import argparse
import msvcrt
import os
import sys
import time
import webbrowser
from contextlib import contextmanager
from pathlib import Path
from threading import Timer

from .db import Store, data_directory, now
from .platforms import SourceError


@contextmanager
def exclusive(store):
    with (store.home / "instance.lock").open("a+b") as stream:
        stream.seek(0)
        try:
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            raise SourceError("当前数据目录已有工作台实例。") from exc
        try:
            yield
        finally:
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(prog="gaojian")
    parser.add_argument("--data", type=Path)
    commands = parser.add_subparsers(dest="command")
    serve = commands.add_parser("serve")
    serve.add_argument("--port", type=int, default=8765)
    serve.add_argument("--open", action="store_true")
    serve.add_argument("--demo", action="store_true")
    commands.add_parser("scheduled")
    asr = commands.add_parser("asr")
    asr.add_argument("target")
    restoration = commands.add_parser("restore")
    restoration.add_argument("file", type=Path)
    setup = commands.add_parser("install")
    setup.add_argument("--destination", type=Path)
    setup.add_argument("--no-shortcut", action="store_true")
    setup.add_argument("--daily-sync", action="store_true")
    timing = commands.add_parser("schedule")
    timing.add_argument("--remove", action="store_true")
    timing.add_argument("--preview", action="store_true")
    keys = commands.add_parser("keys")
    keys.add_argument("private", type=Path)
    keys.add_argument("public", type=Path)
    issue = commands.add_parser("issue")
    issue.add_argument("private", type=Path)
    issue.add_argument("csv", type=Path)
    issue.add_argument("destination", type=Path)
    issue.add_argument("--days", type=int, default=365, choices=range(1, 3651), metavar="1–3650")
    issue.add_argument("--kind", choices=["personal", "institution"], default="institution")
    args = parser.parse_args()
    if args.command == "install":
        from .windows import install
        install(args.destination, not args.no_shortcut, args.daily_sync)
        return
    if args.command == "schedule":
        from .windows import register
        if not getattr(sys, "frozen", False):
            raise SourceError("请使用 Windows 安装包中的程序设置计划任务。")
        register(Path(sys.executable).resolve(), args.remove, args.preview)
        return
    if args.command in ("keys", "issue"):
        from .delivery import create_keys, issue_batch
        if args.command == "keys":
            create_keys(args.private, args.public)
        else:
            print("生成席位", issue_batch(args.private, args.csv, args.destination, args.days, args.kind))
        return
    command = args.command or "serve"
    home = args.data or data_directory()
    if getattr(args, "demo", False) and not args.data:
        home = home.with_name(home.name + "Demo")
    store = Store(home)
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))
    public = base / "issuer.pub"
    public_key = public.read_bytes() if public.is_file() else None
    if command == "asr":
        from .tasks import transcribe
        transcribe(store, args.target)
        return
    if command == "restore":
        from .delivery import restore
        with exclusive(store):
            restore(store, args.file)
        print("备份已恢复")
        return
    if command == "scheduled":
        from .delivery import license_status
        from .tasks import Worker, schedule
        try:
            with exclusive(store):
                if not license_status(store, public_key)["active"]:
                    return
                schedule(store)
                worker = Worker(store, public_key=public_key)
                while store.get("SELECT 1 FROM jobs WHERE status='queued'"):
                    if not worker.step():
                        time.sleep(2)
        except SourceError:
            return
        return
    import uvicorn
    from .app import make_app
    from .demo import seed

    port = getattr(args, "port", 8765)
    launch = getattr(args, "open", command == "serve" and args.command is None)
    with exclusive(store):
        if getattr(args, "demo", False):
            seed(store)
        if launch:
            timer = Timer(1.0, webbrowser.open, args=(f"http://127.0.0.1:{port}/",))
            timer.daemon = True
            timer.start()
        uvicorn.run(make_app(store, base / "dist", public_key=public_key), host="127.0.0.1", port=port, access_log=False)


if __name__ == "__main__":
    try:
        main()
    except (SourceError, OSError, ValueError) as error:
        print(str(error))
        sys.exit(1)
