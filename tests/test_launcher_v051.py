"""The Windows wrapper keeps one browser owner and shows the actual version."""
from pathlib import Path

from launcher import streamlit_command


def test_windows_launcher_opens_one_browser_tab():
    wrapper = (Path(__file__).resolve().parents[1] / "启动工作台.bat").read_text(encoding="utf-8")
    assert "DisableDelayedExpansion" in wrapper
    assert "FCT_VERSION=<VERSION" in wrapper
    assert "v0.5.1" not in wrapper
    assert "start-process" not in wrapper.lower()
    assert "webbrowser" not in wrapper.lower()
    assert ".venv" not in wrapper
    assert 'pushd "%~dp0"' in wrapper
    command = streamlit_command(Path("local-cache") / "python.exe")
    assert command[1:5] == ["-m", "streamlit", "run", "app.py"]
    assert command[command.index("--server.headless") + 1] == "false"
    assert command[command.index("--server.showEmailPrompt") + 1] == "false"
    assert command[command.index("--server.address") + 1] == "127.0.0.1"
    assert command[command.index("--server.port") + 1] == "8501"
