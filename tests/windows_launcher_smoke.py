"""Exercise the real Windows launcher from a deeply nested GitHub ZIP path.

This is a Windows CI smoke test, not a pytest unit test. It installs the small
UI test dependencies, starts the actual batch launcher twice, and checks its
HTTP health endpoint. It then verifies the real application from a fresh full
archive. It never changes Windows settings or terminates unrelated apps.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request


REPOSITORY = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPOSITORY))
from build_release import RELEASE_FILES

HEALTH_URL = "http://127.0.0.1:8501/_stcore/health"
LXML_RESOURCE = Path(
    "Lib/site-packages/lxml/isoschematron/resources/xsl/"
    "iso-schematron-xslt1/iso_schematron_skeleton_for_xslt1.xsl"
)


def port_in_use() -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as connection:
        connection.settimeout(0.5)
        return connection.connect_ex(("127.0.0.1", 8501)) == 0


def log_text(log: Path) -> str:
    return log.read_text(encoding="utf-8", errors="replace") if log.exists() else ""


def wait_for_health(process: subprocess.Popen, log: Path, timeout: int) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise AssertionError(
                f"Launcher exited before becoming healthy: {process.returncode}\n"
                + log_text(log)[-16000:]
            )
        try:
            with urllib.request.urlopen(HEALTH_URL, timeout=1) as response:
                if response.status == 200 and response.read().strip() == b"ok":
                    assert "[3/3] Starting workbench:" in log_text(log)
                    return
        except (urllib.error.URLError, TimeoutError, OSError):
            pass
        time.sleep(0.25)
    raise AssertionError(f"No healthy server within {timeout}s\n" + log_text(log)[-16000:])


def stop_own_process_tree(process: subprocess.Popen) -> None:
    # The launcher blocks on Python, which blocks on Streamlit. Kill only the
    # process tree we created, never all python.exe processes or a port owner.
    if process.poll() is None:
        killed = subprocess.run(
            ["taskkill.exe", "/PID", str(process.pid), "/T", "/F"],
            capture_output=True,
            text=True,
            timeout=15,
        )
        if killed.returncode and process.poll() is None:
            raise RuntimeError(f"Could not stop own launcher process: {killed.stdout}")
        process.wait(timeout=15)
    deadline = time.monotonic() + 10
    while port_in_use() and time.monotonic() < deadline:
        time.sleep(0.25)
    assert not port_in_use(), "Own Streamlit process did not release port 8501"


def launch_once(project: Path, env: dict[str, str], log: Path, timeout: int) -> str:
    assert not port_in_use(), "Port 8501 is already in use; refusing to disturb its owner"
    with log.open("wb") as output:
        process = subprocess.Popen(
            [os.environ.get("COMSPEC", "cmd.exe"), "/d", "/c", str(project / "启动工作台.bat")],
            cwd=project,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=output,
            stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,
        )
        try:
            wait_for_health(process, log, timeout)
        finally:
            stop_own_process_tree(process)
    text = log_text(log)
    print(f"\n--- {log.name} ---\n{text[-16000:]}", flush=True)
    return text


def run_smoke(work: Path) -> None:
    archive = "futures-cost-terminal-" + "f0e35774cc2d2185cf7b44da71acb553d7850430"
    project = work / "OneDrive 桌面" / archive / archive
    project.mkdir(parents=True)
    for name in RELEASE_FILES:
        target = project / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPOSITORY / name, target)
    (project / "requirements.txt").write_text(
        "lxml\nstreamlit>=1.68,<2\ntomlkit>=0.13,<1\npytest\n", encoding="utf-8"
    )
    (project / "app.py").write_text(
        'import streamlit as st\nfrom lxml import etree\n'
        'st.title("Windows launcher smoke")\n'
        'st.write(etree.fromstring(b"<ok/>").tag)\n',
        encoding="utf-8",
    )
    sentinel = project / ".venv" / "keep-user-environment.txt"
    sentinel.parent.mkdir()
    sentinel.write_text("Existing project environment must be preserved.\n", encoding="utf-8")

    # All project files remain ordinary Windows paths. The old install location
    # would exceed MAX_PATH specifically at the resource from the user's error.
    assert len(str(project / "requirements.txt")) < 248
    assert len(str(project / ".venv" / LXML_RESOURCE)) > 260
    local_appdata = work / "local"
    local_appdata.mkdir()
    env = dict(os.environ)
    env.update({
        "LOCALAPPDATA": str(local_appdata),
        "PYTHONIOENCODING": "utf-8",
        "PYTHONUNBUFFERED": "1",
        # The real .bat uses py -3 when present. Pin its selection to the same
        # interpreter installed by setup-python, rather than another runner Python.
        "PY_PYTHON": "3.13",
        "PY_PYTHON3": "3.13",
        "PIP_DISABLE_PIP_VERSION_CHECK": "1",
    })

    first_log = launch_once(project, env, work / "first-launch.log", timeout=360)
    match = re.search(r"^Python environment: (.+)$", first_log, re.MULTILINE)
    assert match, "Launcher did not report its environment directory"
    environment = Path(match.group(1).strip())
    assert environment.is_relative_to(local_appdata / "FCT" / "v")
    assert not environment.is_relative_to(project)
    assert len(str(environment)) <= 100
    resource = environment / LXML_RESOURCE
    assert resource.is_file(), f"Missing actual lxml resource: {resource}"
    assert len(str(resource)) < 260, f"Installed lxml resource still exceeds MAX_PATH: {resource}"
    python = environment / "Scripts" / "python.exe"
    info = json.loads(subprocess.check_output(
        [str(python), "-c", (
            "import json,sys,lxml.etree,streamlit;"
            "print(json.dumps({'python':list(sys.version_info[:2]),"
            "'lxml':lxml.etree.LXML_VERSION,'streamlit':streamlit.__version__}))"
        )],
        text=True,
        encoding="utf-8",
        timeout=30,
    ))
    assert info["python"] == [3, 13], info
    marker = environment / ".requirements.sha256"
    assert marker.read_text(encoding="ascii").strip() == hashlib.sha256(
        (project / "requirements.txt").read_bytes()
    ).hexdigest()
    marker_mtime = marker.stat().st_mtime_ns

    second_log = launch_once(project, env, work / "second-launch.log", timeout=45)
    assert "Dependencies unchanged; skipping installation." in second_log
    assert "Installing dependencies" not in second_log
    assert marker.stat().st_mtime_ns == marker_mtime
    assert sentinel.read_text(encoding="utf-8") == "Existing project environment must be preserved.\n"
    assert list(sentinel.parent.iterdir()) == [sentinel]
    package_check = subprocess.run(
        [str(python), "-m", "pytest", "-q", str(REPOSITORY / "tests/test_release_v073.py")],
        cwd=REPOSITORY,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
    )
    print(package_check.stdout, flush=True)
    if package_check.returncode:
        raise AssertionError("Full package verification failed\n" + package_check.stderr)
    print(json.dumps({
        "result": "PASS",
        "python": info["python"],
        "streamlit": info["streamlit"],
        "lxml": info["lxml"],
        "old_resource_path_length": len(str(project / ".venv" / LXML_RESOURCE)),
        "new_resource_path_length": len(str(resource)),
        "first_start_healthy": True,
        "second_start_healthy_without_install": True,
        "old_environment_preserved": True,
        "full_package_app_verified": True,
    }, ensure_ascii=True), flush=True)


def main() -> int:
    if os.name != "nt":
        raise SystemExit("This smoke test requires Windows and Python 3.13.")
    # GitHub's PowerShell captures stdout using the runner's legacy code page.
    # Print the actual Chinese project path without failing the test reporter.
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    assert sys.version_info[:2] == (3, 13), sys.version
    with tempfile.TemporaryDirectory(prefix="fct-smoke-") as directory:
        run_smoke(Path(directory))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
