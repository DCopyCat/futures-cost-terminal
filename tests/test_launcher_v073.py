"""An incomplete update must stop before pip or the browser ever starts."""
from pathlib import Path
import shutil

import pytest

import launcher


@pytest.fixture
def complete_project(tmp_path):
    project = tmp_path / "Daily Future 中文"
    source = Path(__file__).resolve().parents[1]
    for relative in launcher.REQUIRED_PROJECT_FILES:
        target = project / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source / relative, target)
    return project


@pytest.mark.parametrize("relative", ["core.py", "quote_export.py", "templates/company_overrides.example.csv"])
def test_missing_runtime_file_stops_before_install_or_server(complete_project, monkeypatch, capsys, relative):
    (complete_project / relative).unlink()

    def must_not_install(*args, **kwargs):
        pytest.fail("An incomplete project must not prepare dependencies or start a server.")

    monkeypatch.setattr(launcher, "prepare_environment", must_not_install)
    monkeypatch.setattr(launcher.subprocess, "run", must_not_install)
    assert launcher.main(complete_project) == 1
    output = capsys.readouterr().out
    assert relative in output and "Full" in output
    assert "程序目录不完整" in output and "网页尚未启动" in output
    assert "http://127.0.0.1:8501" not in output
    assert not (complete_project / ".venv").exists()


def test_empty_core_file_is_not_a_valid_installation(complete_project):
    (complete_project / "core.py").write_text("")
    with pytest.raises(FileNotFoundError, match="core.py"):
        launcher.validate_project(complete_project)


def test_fresh_complete_project_does_not_require_user_data(complete_project):
    assert not (complete_project / "data/company_overrides.csv").exists()
    assert not (complete_project / "data/exchange_overrides.csv").exists()
    launcher.validate_project(complete_project)
