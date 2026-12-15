"""Build a complete, independently extractable FCT release using only stdlib.

Build from the release checkout, not from an operator's working data directory.
The explicit public-file allowlist excludes local overrides, credentials, data
lakes, caches and reports. Git is not required by this script or the resulting
application. Run: python build_release.py --output /path/to/FCT_Full.zip
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import tempfile
import zipfile


PACKAGE_ROOT = "FCT"
RUNTIME_MODULES = (
    "app.py", "core.py", "cne_provider.py", "cne_runner.py",
    "company_fee_view.py", "dce_import.py", "dce_provider.py", "demo_api.py",
    "exchange_fee_provider.py", "fee_pdf.py", "historical_margin.py",
    "launcher.py", "margin_display.py", "margin_reference.py",
    "parameter_import.py", "quote_engine.py", "quote_export.py", "so_listing.py",
)
DATA_FILES = (
    "data/contracts.csv",
    "data/company_fees.csv",
    "data/exchange_fee_seed_20261110.csv",
    "data/exchange_fee_seed_20261214.csv",
    "data/exchange_fee_seed_20261214.json",
    "data/historical_company_margin.csv",
    "data/historical_exchange_margin.csv",
    "data/history/company_fees_20261008.csv",
    "data/history/company_fees_20261102.csv",
)
TEMPLATE_FILES = (
    "templates/company_close_today_template.csv",
    "templates/company_margin_daily_template.csv",
    "templates/company_overrides.example.csv",
    "templates/dce_daily_template.csv",
    "templates/dce_margin_template.csv",
    "templates/exchange_margin_daily_template.csv",
    "templates/exchange_overrides.example.csv",
    "templates/演示主力合约_虚构.csv",
)
RELEASE_FILES = RUNTIME_MODULES + DATA_FILES + TEMPLATE_FILES + (
    "启动工作台.bat", "VERSION", "requirements.txt", "README.md", "CHANGELOG.md",
    "查看演示报告_非真实数据.html", "docs/GITHUB_WORKFLOW.md", "build_release.py",
)
MANIFEST_NAME = "PACKAGE_CONTENTS.json"


def release_contents(project: Path) -> dict[str, bytes]:
    """Read every required public file, or fail before creating an archive."""
    project = Path(project).resolve()
    missing = []
    contents = {}
    for name in RELEASE_FILES:
        relative = PurePosixPath(name)
        if relative.is_absolute() or ".." in relative.parts or "\\" in name:
            raise ValueError(f"Unsafe release path: {name}")
        source = project.joinpath(*relative.parts)
        # A symlink must not turn an allowlisted filename into a private file.
        if any(project.joinpath(*relative.parts[:depth]).is_symlink()
               for depth in range(1, len(relative.parts) + 1)):
            raise ValueError(f"Release files must not be symlinks: {name}")
        if not source.is_file() or source.stat().st_size == 0:
            missing.append(name)
            continue
        contents[name] = source.read_bytes()
    if missing:
        raise FileNotFoundError("Complete release is missing required files: " + ", ".join(missing))
    return contents


def build_release(project: Path, destination: Path) -> Path:
    """Write one FCT/ tree atomically; never produce an incomplete update ZIP."""
    project = Path(project).resolve()
    destination = Path(destination).resolve()
    if destination.suffix.lower() != ".zip":
        raise ValueError("The release destination must be a .zip file.")
    contents = release_contents(project)
    version = contents["VERSION"].decode("utf-8-sig").strip()
    if not re.fullmatch(r"\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?", version):
        raise ValueError("VERSION must contain a release version such as 0.7.3.")
    manifest = {
        "format": "fct-complete-release-v1",
        "version": version,
        "root": PACKAGE_ROOT,
        "files": {
            name: {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
            for name, data in contents.items()
        },
    }
    contents[MANIFEST_NAME] = (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=destination.parent, prefix=".fct-release-", suffix=".zip", delete=False) as output:
            temporary = Path(output.name)
        with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as package:
            for name, data in contents.items():
                # Stable metadata makes identical source releases reproducible.
                info = zipfile.ZipInfo(f"{PACKAGE_ROOT}/{name}", date_time=(1980, 1, 1, 0, 0, 0))
                info.create_system = 3
                info.external_attr = 0o100644 << 16
                info.compress_type = zipfile.ZIP_DEFLATED
                package.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
        with zipfile.ZipFile(temporary) as package:
            if package.testzip() is not None:
                raise ValueError("The generated release ZIP failed its integrity check.")
        os.replace(temporary, destination)
        return destination
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Build the complete FCT package (not an incremental update).")
    parser.add_argument("--source", type=Path, default=Path(__file__).resolve().parent)
    parser.add_argument("--output", type=Path)
    arguments = parser.parse_args(argv)
    try:
        source = arguments.source.resolve()
        version = (source / "VERSION").read_text(encoding="utf-8-sig").strip()
        output = arguments.output or source.parent / "deliverables" / f"Futures_Cost_Terminal_v{version}_Full.zip"
        result = build_release(source, output)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(str(result))
    print(f"Complete package: {len(RELEASE_FILES)} files plus manifest; extract and open {PACKAGE_ROOT}/启动工作台.bat")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
