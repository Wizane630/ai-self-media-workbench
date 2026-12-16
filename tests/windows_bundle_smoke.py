import os
import shutil
import socket
import subprocess
import tempfile
import time
from pathlib import Path
from zipfile import ZipFile

import httpx


def run(command):
    result = subprocess.run(command, capture_output=True, encoding="utf-8", errors="replace",
                            timeout=60, creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode:
        raise RuntimeError(result.stdout + result.stderr)
    return result.stdout


def test_bundle(archive_path, sample, model_cache):
    with tempfile.TemporaryDirectory(prefix="gaojian-smoke-") as folder:
        root = Path(folder)
        extracted = root / "source"
        installed = root / "installed"
        with ZipFile(archive_path) as archive:
            assert archive.testzip() is None
            assert "Gaojian/_internal/issuer.pub" in archive.namelist()
            archive.extractall(extracted)
        run([extracted / "Gaojian" / "Gaojian.exe", "install", "--destination", installed, "--no-shortcut"])
        executable = installed / "Gaojian.exe"
        schedule_xml = run([executable, "schedule", "--preview"])
        assert "18:00:00+08:00" in schedule_xml and "<StartWhenAvailable>true" in schedule_xml
        data = root / "data"
        data.mkdir()
        shutil.copytree(model_cache, data / "models")
        with socket.socket() as tcp:
            tcp.bind(("127.0.0.1", 0))
            port = tcp.getsockname()[1]
        url = f"http://127.0.0.1:{port}"
        log_path = root / "server.log"
        with log_path.open("w", encoding="utf-8") as logs:
            process = subprocess.Popen([executable, "--data", data, "serve", "--port", str(port)],
                                       stdout=logs, stderr=logs, creationflags=subprocess.CREATE_NO_WINDOW)
            try:
                with httpx.Client(timeout=12) as client:
                    for _ in range(60):
                        if process.poll() is not None:
                            raise RuntimeError(log_path.read_text(encoding="utf-8", errors="replace"))
                        try:
                            response = client.get(url + "/api/state")
                            if response.is_success:
                                break
                        except httpx.TransportError:
                            pass
                        time.sleep(.5)
                    else:
                        raise TimeoutError("Bundle server did not start.")
                    assert client.get(url).is_success
                    license_state = client.get(url + "/api/settings").json()["license"]
                    assert license_state["active"] and license_state["kind"] == "trial"
                    headers = {"X-Workbench-Session": response.json()["session"]}
                    with sample.open("rb") as input_file:
                        posted = client.post(url + "/api/works/upload", files={"file": (sample.name, input_file, "video/mp4")},
                                             headers=headers)
                    posted.raise_for_status()
                    work = posted.json()
                    for _ in range(60):
                        job = next(item for item in client.get(url + "/api/state").json()["jobs"] if item["id"] == work["job"])
                        if job["status"] not in ("queued", "running"):
                            break
                        time.sleep(.5)
                    assert job["status"] == "done", job
                    detail = client.get(url + "/api/works/" + str(work["work_id"])).json()
                    assert len(detail["transcript"]) == 3, detail["transcript"]
                    copy = client.get(url + "/api/backup?with_media=true")
                    copy.raise_for_status()
                    backup = root / "backup.zip"
                    backup.write_bytes(copy.content)
            finally:
                process.terminate()
                process.wait(timeout=10)
        run([executable, "--data", root / "restored", "restore", backup])
        assert (root / "restored" / "workbench.sqlite").is_file()
        assert len(list((root / "restored" / "media").glob("*.mp4"))) == 1
        print("Windows ZIP, install, launch, scheduler XML, trial, local ASR and backup restore passed.")


if __name__ == "__main__":
    probe = Path(os.environ["TEMP"]) / "gaojian-asr"
    test_bundle(Path("release/Gaojian-Windows-x64.zip"), probe / "sample.mp4", probe / "models")
