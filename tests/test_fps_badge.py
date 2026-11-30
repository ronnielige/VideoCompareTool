# -*- coding: utf-8 -*-
"""v19: 播放中分屏右上角实时帧率徽章测试。"""
import os, sys, time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

import video_compare as vc
from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QImage

VIDS = [
    r"\\172.17.20.5\ForAVT\lr\stream\sr_validations\1080-50fps-京剧-梁红玉_Hitpaw.mp4",
    r"\\172.17.20.5\ForAVT\lr\stream\sr_validations\1080-50fps-京剧-梁红玉_Topaz.mp4",
]

app = QApplication(sys.argv)
win = vc.CompareWindow()
win.add_paths(VIDS, rebuild=False)
win._batch_loading = True
for w in win.videos[:2]:
    w.checkbox.setChecked(True)
win._batch_loading = False
win.rebuild_panes()

# 等 seek 栅栏完成(首帧显示)
t0 = time.time()
while time.time() - t0 < 15:
    app.processEvents()
    if win.panes[0]._disp is not None and win.panes[1]._disp is not None:
        break
    time.sleep(0.02)
assert win.panes[0]._disp is not None, "首帧未显示"

def green_pixels(img, W, H, y0=0, y1=26):
    """统计右上角区域绿色 fps 文字像素数。"""
    n = 0
    for yy in range(y0, y1):
        for xx in range(max(0, W - 160), W):
            c = img.pixelColor(xx, yy)
            if c.green() > 180 and c.red() < 190 and c.blue() < 190 and c.green() - c.red() > 30:
                n += 1
    return n

def green_region(img, x0, x1, y0, y1):
    n = 0
    for yy in range(y0, y1):
        for xx in range(x0, x1):
            c = img.pixelColor(xx, yy)
            if c.green() > 180 and c.red() < 190 and c.blue() < 190 and c.green() - c.red() > 30:
                n += 1
    return n

# ---------- 1. 暂停时无帧率徽章 ----------
for pn in win.panes[:2]:
    pn.repaint()
    img = pn.grab().toImage()
    n0 = green_pixels(img, img.width(), img.height())
    assert n0 == 0, "暂停时不应显示帧率徽章 (%d)" % n0
print("1. 暂停时右上角无徽章 OK")

# ---------- 2. 播放 3s 后出现徽章且数值接近视频帧率 ----------
win.play()
deadline = time.time() + 3.0
while time.time() < deadline:
    app.processEvents()
    time.sleep(0.01)
for pn in win.panes[:2]:
    pn.repaint()
n1 = 0
for pn in win.panes[:2]:
    img = pn.grab().toImage()
    n1 += green_pixels(img, img.width(), img.height())
print("2. 播放中右上角绿色像素:", n1)
assert n1 > 5, "播放中应显示帧率徽章"

fps_vals = [p.measured_fps() for p in win.panes]
print("   实测帧率:", [None if v is None else round(v, 1) for v in fps_vals])
for v in fps_vals:
    assert v is not None and 20 <= v <= 60, "实测帧率异常: %s" % v

# ---------- 3. 暂停后徽章消失 ----------
win.pause()
for pn in win.panes[:2]:
    pn.repaint()
    img = pn.grab().toImage()
    n2 = green_pixels(img, img.width(), img.height())
    assert n2 == 0, "暂停后帧率徽章应消失 (%d)" % n2
print("3. 暂停后徽章消失 OK")

# ---------- 4. AB 对比模式: 播放中两路各有徽章 ----------
win._split_mode = True
win.rebuild_panes()
win.play()
deadline = time.time() + 3.0
while time.time() < deadline:
    app.processEvents()
    time.sleep(0.01)
wp = win._wipe_pane
assert wp is not None
win.repaint(); wp.repaint()
img = wp.grab().toImage()
W, H = img.width(), img.height()
# A 路: 分割线左侧上方(y 24~46); B 路: 右上角(y 24~46)
dx = int(wp._divider_x())
na = green_region(img, 0, dx, 24, 48)
nb = green_region(img, max(0, W - 160), W, 24, 48)
print("4. AB 模式徽章像素: A=%d B=%d" % (na, nb))
assert na > 5 and nb > 5, "AB 模式两路都应显示帧率徽章"
fps_a, fps_b = wp.pa.measured_fps(), wp.pb.measured_fps()
print("   A 实测: %s, B 实测: %s" % (
    None if fps_a is None else round(fps_a, 1),
    None if fps_b is None else round(fps_b, 1)))

win.pause()
print("ALL PASS")
