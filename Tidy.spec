# -*- mode: python ; coding: utf-8 -*-
# Tidy —— 打包配置
import os

# sherpa-onnx 的原生 DLL 与扩展模块不在包根目录，需显式带上
_sherpa_lib = []
_sherpa_hidden = []
try:
    import sherpa_onnx
    _d = os.path.join(os.path.dirname(sherpa_onnx.__file__), 'lib')
    _sherpa_lib = [(os.path.join(_d, f), 'sherpa_onnx/lib')
                   for f in os.listdir(_d)
                   if f.endswith(('.dll', '.pyd'))]
    _sherpa_hidden = ['sherpa_onnx', 'sherpa_onnx.lib',
                      'sherpa_onnx.lib._sherpa_onnx']
except Exception:
    pass


a = Analysis(
    ['main.py'],
    pathex=[],
    binaries=_sherpa_lib,
    datas=[('assets/fonts', 'assets/fonts'),
           ('assets/ui', 'assets/ui'),
           ('assets/Tidy.ico', 'assets/Tidy.ico'),
           ('收纳软件图标.ico', '.')],
    hiddenimports=['vosk', 'speech_recognition', 'pyaudio'] + _sherpa_hidden,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='Tidy',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['assets/Tidy.ico'],
)
