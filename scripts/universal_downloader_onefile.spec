# -*- mode: python ; coding: utf-8 -*-
"""Single-file PyInstaller specification for distributing a standalone Windows EXE."""

from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

project_root = Path(SPECPATH).resolve().parent
src_dir = project_root / "src"

hiddenimports = (
    collect_submodules("yt_dlp")
    + collect_submodules("gallery_dl")
    + [
        "pydantic",
        "pydantic_core",
        "httpx",
        "httpcore",
        "PIL",
    ]
)

datas = (
    collect_data_files("yt_dlp")
    + collect_data_files("gallery_dl")
    + [(str(project_root / "resources" / "icons"), "resources/icons")]
)

a = Analysis(
    [str(src_dir / "universal_downloader" / "__main__.py")],
    pathex=[str(src_dir)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtWebEngineQuick"],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="UniDown-Windows-x64",
    icon=str(project_root / "resources" / "icons" / "app_icon.ico"),
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
)

