import csv
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from xml.etree import ElementTree as ET
from zoneinfo import ZoneInfo

from .platforms import SourceError


def install(destination, shortcut, schedule):
    if not getattr(sys, "frozen", False):
        raise SourceError("请从 Windows 安装包运行安装命令。")
    source = Path(sys.executable).resolve().parent
    target = Path(destination or Path(os.environ["LOCALAPPDATA"]) / "Programs" / "Gaojian").resolve()
    if target != source:
        if target.is_relative_to(source) or source.is_relative_to(target):
            raise SourceError("请使用独立的安装目录。")
        shutil.copytree(source, target, dirs_exist_ok=True)
        restore = source.parent / "restore.cmd"
        if restore.is_file():
            shutil.copy2(restore, target / restore.name)
    executable = target / "Gaojian.exe"
    if shortcut:
        import win32com.client

        shell = win32com.client.Dispatch("WScript.Shell")
        menu = Path(shell.SpecialFolders("Programs"))
        link = shell.CreateShortcut(str(menu / "Gaojian Workbench.lnk"))
        link.TargetPath = str(executable)
        link.Arguments = "serve --open"
        link.WorkingDirectory = str(target)
        link.Save()
    if schedule:
        register(executable)
    print("已安装", executable)


def task_xml(executable, sid, moment=None):
    central = moment or datetime.now(ZoneInfo("Asia/Shanghai"))
    next_run = central.replace(hour=18, minute=0, second=0, microsecond=0)
    if next_run <= central:
        next_run += timedelta(days=1)
    task = ET.Element("Task", {"version": "1.2", "xmlns": "http://schemas.microsoft.com/windows/2004/02/mit/task"})

    def node(parent, name, text=None):
        child = ET.SubElement(parent, name)
        child.text = text
        return child

    trigger = node(node(task, "Triggers"), "CalendarTrigger")
    node(trigger, "StartBoundary", next_run.isoformat())
    node(trigger, "Enabled", "true")
    node(node(trigger, "ScheduleByDay"), "DaysInterval", "1")
    principal = node(node(task, "Principals"), "Principal")
    principal.set("id", "Owner")
    node(principal, "UserId", sid)
    node(principal, "LogonType", "InteractiveToken")
    node(principal, "RunLevel", "LeastPrivilege")
    settings = node(task, "Settings")
    for setting, value in {
        "MultipleInstancesPolicy": "IgnoreNew", "DisallowStartIfOnBatteries": "false",
        "StopIfGoingOnBatteries": "false", "StartWhenAvailable": "true", "ExecutionTimeLimit": "PT3H",
    }.items():
        node(settings, setting, value)
    actions = node(task, "Actions")
    actions.set("Context", "Owner")
    execute = node(actions, "Exec")
    node(execute, "Command", str(executable))
    node(execute, "Arguments", "scheduled")
    node(execute, "WorkingDirectory", str(executable.parent))
    return ET.tostring(task, encoding="utf-16", xml_declaration=True)


def register(executable, remove=False, preview=False):
    try:
        owner = subprocess.check_output(["whoami.exe", "/user", "/fo", "csv", "/nh"],
                                        creationflags=subprocess.CREATE_NO_WINDOW)
        sid = next(csv.reader(owner.decode("mbcs").strip().splitlines()))[1]
    except (subprocess.SubprocessError, StopIteration, IndexError) as error:
        raise SourceError("无法识别当前 Windows 用户。") from error
    name = "GaojianDailySync-" + sid
    if preview:
        print(task_xml(executable, sid).decode("utf-16"))
    elif remove:
        subprocess.run(["schtasks.exe", "/Delete", "/TN", name, "/F"],
                       creationflags=subprocess.CREATE_NO_WINDOW, capture_output=True)
    else:
        with tempfile.TemporaryDirectory() as parent:
            path = Path(parent) / "schedule.xml"
            path.write_bytes(task_xml(executable, sid))
            result = subprocess.run(["schtasks.exe", "/Create", "/XML", str(path), "/TN", name, "/F"],
                                    creationflags=subprocess.CREATE_NO_WINDOW, capture_output=True)
            if result.returncode:
                detail = result.stderr.decode("mbcs", errors="replace").strip()
                raise SourceError("无法创建每日同步任务。 " + detail)
            print("已注册每日同步任务。")
