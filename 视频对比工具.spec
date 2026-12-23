# -*- mode: python ; coding: utf-8 -*-

# 主观打分 (PRAP 模型): onnxruntime 主包 (内置 hook 会带上 capi DLL) + 打分模型。
# 注意: 不能用 collect_all('onnxruntime') — 会连带拖入 torch/scipy/pandas 等重依赖。
a = Analysis(
    ['video_compare.py'],
    pathex=['..'],   # 共享主题模块 ui_theme.py 位于上级目录
    binaries=[],
    datas=[('icon.png', '.'), ('icon.ico', '.'),
           ('prap-v3-fp32.onnx', '.')],
    hiddenimports=['onnxruntime', 'onnxruntime.capi.onnxruntime_pybind11_state'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['torch', 'torchvision', 'scipy', 'pandas', 'matplotlib',
              'sympy', 'networkx', 'fsspec', 'onnx', 'sklearn', 'skimage'],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='视频对比工具',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['icon.ico'],
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='视频对比工具',
)
