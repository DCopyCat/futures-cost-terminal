"""Validate the artifact users extract, rather than only the developer checkout."""
from __future__ import annotations

import ast
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import sys
import zipfile

import pytest

from build_release import MANIFEST_NAME, PACKAGE_ROOT, RELEASE_FILES, RUNTIME_MODULES, build_release


ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def release_source(tmp_path):
    """A source tree without Git; private local files are added deliberately."""
    project = tmp_path / "release-source"
    for name in RELEASE_FILES:
        target = project / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / name, target)
    return project


def test_complete_release_has_import_closure_and_excludes_local_data(release_source, tmp_path):
    private_files = (
        ".env", ".streamlit/secrets.toml", ".git/config", "private_notes.py",
        "data/company_overrides.csv", "data/exchange_overrides.csv",
        "data/company_margin_20261215.csv", "data/exchange_fee_reference.csv",
        "cn_equity_lake/private.duckdb", "reports/private.html", "logs/private.log",
        ".venv/Lib/site-packages/private.py", "__pycache__/private.pyc",
    )
    for name in private_files:
        target = release_source / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("PRIVATE_RELEASE_SENTINEL_DO_NOT_PUBLISH", encoding="utf-8")
    destination = build_release(release_source, tmp_path / "FCT_Full.zip")
    with zipfile.ZipFile(destination) as package:
        names = package.namelist()
        expected = {f"{PACKAGE_ROOT}/{name}" for name in RELEASE_FILES} | {f"{PACKAGE_ROOT}/{MANIFEST_NAME}"}
        assert set(names) == expected
        assert len(names) == len(set(names))
        for name in names:
            parts = PurePosixPath(name).parts
            assert parts[0] == "FCT" and parts[1] != "FCT"
            assert not PurePosixPath(name).is_absolute() and ".." not in parts and "\\" not in name
            assert b"PRIVATE_RELEASE_SENTINEL_DO_NOT_PUBLISH" not in package.read(name)
        assert not any(f"FCT/{name}" in names for name in private_files)
        manifest = json.loads(package.read(f"FCT/{MANIFEST_NAME}"))
        assert manifest["root"] == "FCT"
        assert set(manifest["files"]) == set(RELEASE_FILES)
        for name, details in manifest["files"].items():
            content = package.read(f"FCT/{name}")
            assert content == (release_source / name).read_bytes()
            assert details == {"size": len(content), "sha256": hashlib.sha256(content).hexdigest()}

        # This independent import scan catches a newly added local module that
        # a maintainer forgets to add to the explicit publishing allowlist.
        repository_modules = {path.stem for path in ROOT.glob("*.py")}
        for name in RUNTIME_MODULES:
            syntax = ast.parse(package.read(f"FCT/{name}").decode("utf-8-sig"))
            for node in ast.walk(syntax):
                imports = [alias.name for alias in node.names] if isinstance(node, ast.Import) else (
                    [node.module] if isinstance(node, ast.ImportFrom) and not node.level and node.module else []
                )
                for module in imports:
                    local = module.split(".")[0]
                    if local in repository_modules:
                        assert f"FCT/{local}.py" in names, f"{name} imports missing {local}.py"


def test_release_covers_launcher_requirements():
    from launcher import REQUIRED_PROJECT_FILES

    assert set(REQUIRED_PROJECT_FILES) <= set(RELEASE_FILES)
    assert "core.py" in REQUIRED_PROJECT_FILES
    assert "templates/company_overrides.example.csv" in RELEASE_FILES
    assert "templates/exchange_overrides.example.csv" in RELEASE_FILES


def test_missing_core_fails_before_creating_release(release_source, tmp_path):
    (release_source / "core.py").unlink()
    destination = tmp_path / "FCT_Incomplete.zip"
    with pytest.raises(FileNotFoundError, match=r"core\.py"):
        build_release(release_source, destination)
    assert not destination.exists()


def test_source_symlink_cannot_publish_a_private_file(release_source, tmp_path):
    private = tmp_path / "private.txt"
    private.write_text("private material", encoding="utf-8")
    (release_source / "core.py").unlink()
    try:
        (release_source / "core.py").symlink_to(private)
    except OSError:
        pytest.skip("This environment cannot create symlinks.")
    with pytest.raises(ValueError, match="symlinks"):
        build_release(release_source, tmp_path / "FCT_Private.zip")


def test_freshly_extracted_release_renders_the_real_app_in_isolation(release_source, tmp_path):
    package = build_release(release_source, tmp_path / "FCT_Full.zip")
    install = tmp_path / "全新解压 daily future"
    with zipfile.ZipFile(package) as archive:
        archive.extractall(install)
    installed = install / PACKAGE_ROOT
    # -I ignores cwd/PYTHONPATH and excludes the developer's user site. The only
    # app path added is the newly extracted release, in a brand-new interpreter.
    check = r'''
import json
from pathlib import Path
import sys

installed = Path(sys.argv[1]).resolve()
repository = Path(sys.argv[2]).resolve()
sys.path.insert(0, str(installed))
assert all(Path(entry).resolve() != repository for entry in sys.path if entry)
assert 'core' not in sys.modules
network_attempts = []
def offline_only(event, arguments):
    if event == 'socket.connect':
        # Windows may implement Python's internal socketpair over loopback.
        # Permit local IPC, while rejecting every external market-data request.
        address = arguments[1]
        if isinstance(address, tuple) and address[0] in ('127.0.0.1', '::1'):
            return
        network_attempts.append(event)
        raise AssertionError('Clean-install smoke must not access market-data services')
sys.addaudithook(offline_only)

from streamlit.testing.v1 import AppTest
app = AppTest.from_file(str(installed / 'app.py'), default_timeout=30).run()
assert not app.exception, [item.message for item in app.exception]
assert app.title[0].value == '先锋 · 一手成本'
assert app.dataframe and len(app.dataframe[0].value) > 0
app.text_input(key='quote_search').set_value('rb').run()
assert not app.exception, [item.message for item in app.exception]
assert app.text_input(key='cost_search').value == 'rb'
assert len(app.dataframe[0].value) > 0
assert all(str(value).upper().startswith('RB') for value in app.dataframe[0].value['合约'])
import core
assert Path(core.__file__).resolve() == installed / 'core.py', core.__file__
assert core.BASE == installed
assert not network_attempts
assert (installed / 'data/company_overrides.csv').read_bytes() == (installed / 'templates/company_overrides.example.csv').read_bytes()
assert (installed / 'data/exchange_overrides.csv').read_bytes() == (installed / 'templates/exchange_overrides.example.csv').read_bytes()
assert not (installed / 'cn_equity_lake').exists()
assert not list((installed / 'reports').glob('**/*'))
print(json.dumps({'result': 'PASS', 'core_loaded_from_archive': True, 'offline_homepage_rendered': True, 'network_attempts': len(network_attempts)}))
'''
    environment = dict(os.environ)
    environment.pop("PYTHONPATH", None)
    result = subprocess.run(
        [sys.executable, "-I", "-c", check, str(installed), str(ROOT)],
        cwd=installed,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
    )
    assert result.returncode == 0, result.stdout[-4000:] + "\n" + result.stderr[-8000:]
    evidence = json.loads(result.stdout.strip().splitlines()[-1])
    assert evidence == {"result": "PASS", "core_loaded_from_archive": True,
                        "offline_homepage_rendered": True, "network_attempts": 0}
