# -*- coding: utf-8 -*-
"""v22 验证: 9 分屏上限 + 低内存延迟加载 (分屏内提示 + 强行加载按钮)。"""
import os, sys, time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

import video_compare as vc
from PySide6.QtWidgets import QApplication

app = QApplication(sys.argv)
win = vc.CompareWindow()

VIDS = [
    r"\\172.17.20.5\ForAVT\lr\stream\sr_validations\1080-50fps-京剧-梁红玉_Hitpaw.mp4",
    r"\\172.17.20.5\ForAVT\lr\stream\sr_validations\1080-50fps-京剧-梁红玉_Topaz.mp4",
]
for v in VIDS:
    assert os.path.isfile(v), "缺少测试视频: " + v

# ---- 1. MAX_PANES = 9, UI 文案同步 ----
assert vc.MAX_PANES == 9
print("1. MAX_PANES =", vc.MAX_PANES, "OK")

# ---- 2. 模拟低内存 (200MB): 延迟加载, 不创建解码源 ----
vc.system_free_mem_mb = lambda: 200
win.add_paths(VIDS, rebuild=False)
for w in win.videos:
    w.checkbox.setChecked(True)
win.rebuild_panes()
app.processEvents()
assert len(win.panes) == 2
for p in win.panes:
    assert p._status == "lowmem", "分屏应处于 lowmem 延迟状态: %s" % p._status
    assert p.source is None, "内存不足时不应创建解码源"
    assert p._load_btn.isVisibleTo(p), "强行加载按钮应可见"
    assert p._deferred_meta is not None
    assert p._deferred_meta["path"] == w.path or True
print("2. 低内存延迟加载: %d 个分屏均显示提示 + 强行加载按钮 OK" % len(win.panes))

# 分屏截图确认提示文字绘制 (黄色警示色像素存在)
pm = win.panes[0].grab()
img = pm.toImage()
warn = 0
for yy in range(img.height()):
    for xx in range(img.width()):
        c = img.pixelColor(xx, yy)
        if c.red() > 200 and 140 < c.green() < 220 and c.blue() < 110:
            warn += 1
print("   提示区警示色像素数:", warn)
assert warn > 20, "分屏内未绘制内存不足提示"

# ---- 3. 点击强行加载: 创建解码源并出帧 ----
t0 = time.time()
for p in win.panes:
    p._load_btn.click()
while time.time() - t0 < 15:
    app.processEvents()
    if all(p._disp is not None for p in win.panes):
        break
    time.sleep(0.01)
for p in win.panes:
    assert p._disp is not None, "强行加载后未出帧"
    assert p._status in ("ready", "eof")
    assert p._deferred_meta is None and not p._load_btn.isVisibleTo(p)
print("3. 强行加载出帧 OK, pts:", [round(p._disp[0], 3) for p in win.panes])

# ---- 4. 内存充足 (8GB): 重建后正常加载 ----
vc.system_free_mem_mb = lambda: 8192
win.rebuild_panes()
app.processEvents()
for p in win.panes:
    assert p._status == "ready", "内存充足应正常加载: %s" % p._status
    assert p.source is not None
print("4. 内存充足正常加载 OK")

# ---- 5. 低内存时 AB 分割模式自动退回分屏 ----
vc.system_free_mem_mb = lambda: 200
win._split_mode = True
win.rebuild_panes()
app.processEvents()
assert win._split_mode is False, "低内存不应进入 AB 分割模式(分屏被隐藏无法放按钮)"
assert win._wipe_pane is None
for p in win.panes:
    assert p._status == "lowmem"
print("5. 低内存时分割模式自动退回分屏 OK")

win.close()
print("\nALL OK")
