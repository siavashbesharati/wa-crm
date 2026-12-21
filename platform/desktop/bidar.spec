# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for the Windows desktop build. Run it through build.ps1, not directly.

onedir rather than onefile: onefile unpacks to %TEMP% on every launch (slow start, and a
routine trigger for antivirus false positives on an unsigned build), while an onedir folder or
Inno Setup installer has no such step.

`SPECPATH` is injected by PyInstaller and points at this file's directory.
"""

from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

HERE = Path(SPECPATH)
API_DIR = HERE.parent / "api"
WEB_OUT = HERE.parent / "web" / "out"

if not WEB_OUT.is_dir():
    raise SystemExit(
        f"missing static export at {WEB_OUT}; run `npm run build:desktop` in platform/web first"
    )

hiddenimports = []
hiddenimports += collect_submodules("uvicorn")  # .auto names are resolved at runtime
hiddenimports += collect_submodules("passlib.handlers")
hiddenimports += collect_submodules("jose.backends")
hiddenimports += collect_submodules("app")  # routers and services are imported by string in places
hiddenimports += [
    "sqlalchemy.dialects.sqlite",
    "sqlalchemy.sql.default_comparator",
    "greenlet",
    "multipart",
    "pydantic_settings",
    "anyio._backends._asyncio",
]

datas = [
    (str(WEB_OUT), "web"),  # app/services/static_web.py looks for sys._MEIPASS/web
]
datas += collect_data_files("certifi")

a = Analysis(
    [str(HERE / "bidar_desktop.py")],
    pathex=[str(API_DIR)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    # Nothing from requirements.txt is excluded: psycopg and pgvector are reached through
    # lazy imports inside try/except, and a missing module there is a silent feature loss
    # rather than a saving worth chasing. Only GUI/test packages that are never imported go.
    excludes=["tkinter", "matplotlib"],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="bidar",
    debug=False,
    strip=False,
    upx=False,
    console=True,  # v1 keeps a console so a failed start is readable instead of silent
    icon=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="bidar",
)
