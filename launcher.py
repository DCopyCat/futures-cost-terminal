"""Start the workbench without installing packages under a long ZIP path.

This bootstrap uses only the Python standard library. Streamlit owns browser
opening; a failed environment setup never reaches the server command.
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import struct
import subprocess
import sys
import venv


REQUIRED_PROJECT_FILES = (
    "app.py", "core.py", "cne_provider.py", "cne_runner.py",
    "company_fee_view.py", "dce_import.py", "dce_provider.py", "demo_api.py",
    "exchange_fee_provider.py", "fee_pdf.py", "historical_margin.py",
    "launcher.py", "margin_display.py", "margin_reference.py",
    "parameter_import.py", "quote_engine.py", "quote_export.py", "so_listing.py",
    "requirements.txt", "VERSION", "data/contracts.csv", "data/company_fees.csv",
    "templates/company_overrides.example.csv", "templates/exchange_overrides.example.csv",
)


def validate_project(project: Path) -> None:
    """Reject partial updates before installing dependencies or starting a server."""
    missing = [name for name in REQUIRED_PROJECT_FILES
               if not (project / name).is_file() or (project / name).stat().st_size == 0]
    if missing:
        raise FileNotFoundError(
            "程序文件缺失或为空：\n  " + "\n  ".join(missing)
            + "\n请下载名称带 Full 的完整包，完整解压后进入 FCT 文件夹，"
              "再双击 启动工作台.bat。旧版 Update 增量包不能独立运行。"
        )


def environment_dir(project: Path) -> Path:
    """Keep dependencies in a short, private per-project/interpreter cache."""
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    else:
        base = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    identity = "|".join((
        os.path.normcase(str(project.resolve())),
        os.path.normcase(str(Path(sys.executable).resolve())),
        f"{sys.version_info.major}.{sys.version_info.minor}",
        str(struct.calcsize("P") * 8),
    ))
    key = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:12]
    return base / "FCT" / "v" / key


def environment_python(directory: Path) -> Path:
    return directory / ("Scripts" if os.name == "nt" else "bin") / (
        "python.exe" if os.name == "nt" else "python"
    )


def prepare_environment(project: Path) -> Path:
    requirements = project / "requirements.txt"
    signature = hashlib.sha256(requirements.read_bytes()).hexdigest()
    directory = environment_dir(project)
    python = environment_python(directory)
    marker = directory / ".requirements.sha256"
    print(f"Python environment: {directory}", flush=True)

    # Leave room for deeply nested wheel resources even when long paths are off.
    if os.name == "nt" and len(str(directory)) > 100:
        raise RuntimeError(
            "Windows 用户本地目录也过长。请将 LOCALAPPDATA 指向可写的短目录后重试。"
        )
    if python.is_file() and marker.is_file() and marker.read_text().strip() == signature:
        print("[1/3] Environment ready.", flush=True)
        print("[2/3] Dependencies unchanged; skipping installation.", flush=True)
        return python

    # Re-running EnvBuilder repairs an interrupted environment creation. It
    # reuses installed packages and does not clear this or any old project venv.
    marker.unlink(missing_ok=True)
    print("[1/3] Preparing Python environment ...", flush=True)
    venv.EnvBuilder(with_pip=True).create(directory)
    print("[2/3] Installing dependencies; internet required ...", flush=True)
    subprocess.run(
        [str(python), "-m", "pip", "install", "-r", str(requirements)],
        cwd=project,
        check=True,
    )
    marker.write_text(signature + "\n", encoding="ascii")
    return python


def streamlit_command(python: Path) -> list[str]:
    # Only Streamlit opens a browser; do not add a second browser launcher.
    return [
        str(python), "-m", "streamlit", "run", "app.py",
        "--server.address", "127.0.0.1",
        "--server.port", "8501",
        "--server.headless", "false",
        "--server.showEmailPrompt", "false",
        "--browser.gatherUsageStats", "false",
    ]


def main(project: Path | None = None) -> int:
    project = (project or Path(__file__).resolve().parent).resolve()
    if sys.version_info < (3, 11):
        print("[ERROR] 需要 Python 3.11 或更新版本。", flush=True)
        return 1
    try:
        validate_project(project)
    except OSError as exc:
        print(f"[ERROR] 程序目录不完整，网页尚未启动。\n{exc}", flush=True)
        return 1
    try:
        python = prepare_environment(project)
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"[ERROR] 依赖准备失败，网页尚未启动。\n{exc}", flush=True)
        print("请保留上方报错；修复后双击启动器即可重试。", flush=True)
        return 1

    print("[3/3] Starting workbench: http://127.0.0.1:8501", flush=True)
    print("请保持此窗口开启；关闭窗口会停止工作台。", flush=True)
    try:
        result = subprocess.run(streamlit_command(python), cwd=project)
    except KeyboardInterrupt:
        return 0
    except OSError as exc:
        print(f"[ERROR] 无法启动工作台：{exc}", flush=True)
        return 1
    if result.returncode:
        print("[ERROR] 工作台启动失败；请查看上方错误，检查旧窗口是否占用 8501 端口。", flush=True)
    return result.returncode


if __name__ == "__main__":
    raise SystemExit(main())
