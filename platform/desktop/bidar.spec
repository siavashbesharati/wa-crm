# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for the Windows desktop build. Run it through build.ps1, not directly.

onefile: the deliverable is one clickable `bidar-app.vN.exe`, not a folder and not a zip. Cost of that choice, stated so nobody rediscovers it: the exe unpacks itself to a
temp folder on every launch (a few seconds on a slow disk) and unsigned single-file PyInstaller
bodies trip SmartScreen and antivirus more often than an installed folder does. Code signing is
what fixes that, not the layout — see server-brain architecture/desktop-distribution.md §11/§13.

`SPECPATH` is injected by PyInstaller and points at this file's directory.
"""

from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

HERE = Path(SPECPATH)
API_DIR = HERE.parent / "api"
WEB_OUT = HERE.parent / "web" / "out"
ICON = HERE / "bidar.ico"

if not WEB_OUT.is_dir():
    raise SystemExit(
        f"missing static export at {WEB_OUT}; run `npm run build:desktop` in platform/web first"
    )
if not ICON.is_file():
    raise SystemExit(f"missing desktop icon at {ICON}")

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

# a.binaries and a.datas go INTO the exe here — that is what onefile means, so there is no COLLECT
# and no _internal folder. static_web.py reads them back out of sys._MEIPASS at run time.
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="bidar-app",
    debug=False,
    strip=False,
    upx=False,
    runtime_tmpdir=None,
    console=False,  # windowed: the session log file is the only output, never a black console
    icon=str(ICON),
)
