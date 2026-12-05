# -*- mode: python ; coding: utf-8 -*-
import os

local_app = os.environ.get("LOCALAPPDATA", os.path.expanduser("~"))
ico_file = os.path.join(local_app, "MusicManager", "ui_assets", "MusicManager.ico")
icon_arg = ico_file if os.path.exists(ico_file) else None

a = Analysis(
    ['music_manager.py'],
    pathex=[],
    binaries=[],
    datas=[],
    hiddenimports=[
        'mutagen.mp3', 'mutagen.flac', 'mutagen.mp4',
        'mutagen.ogg', 'mutagen.wave', 'mutagen.asf',
        'send2trash',
    ],
    hookspath=[],
    excludes=[
        'tkinter', 'unittest', 'pydoc_data', 'xmlrpc',
        'multiprocessing', 'concurrent', 'email',
        'PySide6.QtNetwork', 'PySide6.QtWebEngineCore', 'PySide6.QtWebEngineWidgets',
        'PySide6.Qt3DCore', 'PySide6.QtCharts', 'PySide6.QtQuick',
        'PySide6.QtPdf', 'PySide6.QtSql', 'PySide6.QtTest',
        'PySide6.QtDesigner', 'PySide6.QtHelp', 'PySide6.QtQml',
        'PySide6.QtSvg', 'PySide6.QtNetworkAuth', 'PySide6.QtOpenGL',
        'numpy', 'scipy', 'pandas', 'matplotlib', 'IPython',
    ],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name='MusicManager',
    console=False,
    icon=icon_arg,
    upx=False,
)

coll = COLLECT(
    exe, a.binaries, a.datas,
    strip=False, upx=False,
    name='MusicManager',
)