"""Offline failure/retry tests; real Windows installation has a separate CI job."""
import hashlib
import ntpath
from pathlib import Path
import subprocess
from types import SimpleNamespace

import pytest

import launcher


def test_long_project_path_stays_out_of_windows_environment_path(tmp_path, monkeypatch):
    project = tmp_path / "中文桌面 ! & 空格" / ("futures-cost-terminal-" + "f" * 40)
    project /= "futures-cost-terminal-" + "f" * 40
    monkeypatch.setattr(launcher, "os", SimpleNamespace(
        name="nt", environ={"LOCALAPPDATA": str(tmp_path / "short")}, path=ntpath,
    ))
    directory = launcher.environment_dir(project)
    assert directory.parent == tmp_path / "short" / "FCT" / "v"
    assert len(directory.name) == 12
    assert not directory.is_relative_to(project)
    assert launcher.environment_dir(project) == directory
    assert launcher.environment_dir(project / "another-copy") != directory
    assert launcher.environment_python(directory) == directory / "Scripts" / "python.exe"


@pytest.fixture
def setup_project(tmp_path, monkeypatch):
    project = tmp_path / "项目 空格 ! &"
    project.mkdir()
    source = Path(__file__).resolve().parents[1]
    for relative in launcher.REQUIRED_PROJECT_FILES:
        target = project / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((source / relative).read_bytes())
    requirements = project / "requirements.txt"
    requirements.write_text("streamlit>=1.68,<2\nlxml\n", encoding="utf-8")
    old_environment = project / ".venv"
    old_environment.mkdir()
    sentinel = old_environment / "user-file.txt"
    sentinel.write_text("keep me", encoding="utf-8")
    directory = tmp_path / "short-cache"
    python = launcher.environment_python(directory)
    monkeypatch.setattr(launcher, "environment_dir", lambda _: directory)
    creations = []

    def create(_builder, destination):
        creations.append(destination)
        python.parent.mkdir(parents=True, exist_ok=True)
        python.touch()

    monkeypatch.setattr(launcher.venv.EnvBuilder, "create", create)
    return SimpleNamespace(
        project=project, requirements=requirements, directory=directory,
        python=python, marker=directory / ".requirements.sha256",
        sentinel=sentinel, creations=creations,
    )


def test_success_cache_and_changed_requirements(setup_project, monkeypatch):
    state = setup_project
    installs = []

    def run(command, **kwargs):
        assert command[:4] == [str(state.python), "-m", "pip", "install"]
        assert command[-1] == str(state.requirements)
        assert kwargs == {"cwd": state.project, "check": True}
        installs.append(command)
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(launcher.subprocess, "run", run)
    assert launcher.prepare_environment(state.project) == state.python
    assert state.marker.read_text().strip() == hashlib.sha256(state.requirements.read_bytes()).hexdigest()
    launcher.prepare_environment(state.project)
    assert len(installs) == 1
    state.requirements.write_text("streamlit>=1.68,<2\nlxml>=5\n", encoding="utf-8")
    launcher.prepare_environment(state.project)
    assert len(installs) == 2
    assert state.sentinel.read_text() == "keep me"


def test_failed_install_never_starts_server_and_can_retry(setup_project, monkeypatch, capsys):
    state = setup_project
    calls = []
    fail = True

    def run(command, **kwargs):
        calls.append(command)
        if command[2] == "pip" and fail:
            raise subprocess.CalledProcessError(1, command)
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(launcher.subprocess, "run", run)
    assert launcher.main(state.project) == 1
    assert not state.marker.exists()
    assert len(calls) == 1 and calls[0][2] == "pip"
    assert "网页尚未启动" in capsys.readouterr().out
    fail = False
    assert launcher.main(state.project) == 0
    assert state.marker.exists()
    assert [command[2] for command in calls] == ["pip", "pip", "streamlit"]
    assert state.sentinel.read_text() == "keep me"


def test_broken_environment_is_rebuilt_despite_old_success_marker(setup_project, monkeypatch):
    state = setup_project
    state.directory.mkdir()
    state.marker.write_text(hashlib.sha256(state.requirements.read_bytes()).hexdigest())
    monkeypatch.setattr(launcher.subprocess, "run", lambda command, **kwargs: subprocess.CompletedProcess(command, 0))
    launcher.prepare_environment(state.project)
    assert state.creations == [state.directory]
    assert state.python.is_file()


def test_failed_changed_install_clears_success_marker(setup_project, monkeypatch):
    state = setup_project
    state.directory.mkdir()
    state.marker.write_text("previous requirements")

    def run(command, **kwargs):
        raise subprocess.CalledProcessError(1, command)

    monkeypatch.setattr(launcher.subprocess, "run", run)
    assert launcher.main(state.project) == 1
    assert not state.marker.exists()


def test_server_failure_returns_nonzero_without_second_launch(setup_project, monkeypatch, capsys):
    state = setup_project
    launches = []
    monkeypatch.setattr(launcher, "prepare_environment", lambda _: state.python)

    def run(command, **kwargs):
        launches.append(command)
        return subprocess.CompletedProcess(command, 1)

    monkeypatch.setattr(launcher.subprocess, "run", run)
    assert launcher.main(state.project) == 1
    assert len(launches) == 1
    assert "8501" in capsys.readouterr().out
