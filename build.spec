# -*- mode: python ; coding: utf-8 -*-
# build.spec — MusicManager 打包配置（适配 PySide6-Essentials）
a = Analysis(
    ['music_manager.py'],
    pathex=[],
    binaries=[],
    datas=[],
    hiddenimports=[
        'mutagen.mp3', 'mutagen.flac', 'mutagen.mp4',
        'mutagen.ogg', 'mutagen.wav', 'mutagen.asf',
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
    console=False,          # GUI 程序不弹黑窗；调试闪退时临时改为 True
    icon=None,              # 有 icon.ico 就改成 'icon.ico'
    upx=False,              # UPX 对 PySide6 兼容性差，保持关闭
)

coll = COLLECT(
    exe, a.binaries, a.datas,
    strip=False, upx=False,
    name='MusicManager',
)
