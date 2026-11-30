# -*- coding: utf-8 -*-
"""v13 验证: 默认勾选前两个 / 工具栏精简 / 分割视图缩放徽章。"""
import os, sys, time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

import video_compare as vc
from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QImage, QPainter, QColor
from PySide6.QtCore import QSize

app = QApplication(sys.argv)
win = vc.CompareWindow()

VIDS = [
    r"\\172.17.20.5\ForAVT\lr\stream\sr_validations\1080-50fps-京剧-梁红玉_Hitpaw.mp4",
    r"\\172.17.20.5\ForAVT\lr\stream\sr_validations\1080-50fps-京剧-梁红玉_Topaz.mp4",
    r"\\172.17.20.5\ForAVT\lr\stream\sr_validations\1080-50fps-京剧-梁红玉-当虹.mp4",
]
for v in VIDS:
    assert os.path.isfile(v), "缺少测试视频: " + v

# ---- 1. 添加 3 个视频后默认勾选前两个 ----
win.add_paths(VIDS, rebuild=False)
win.rebuild_panes()
checked = [w.path_label.text() if hasattr(w, "path_label") else i
           for i, w in enumerate(win.videos) if w.checkbox.isChecked()]
print("1. 添加 3 个视频后勾选数:", len(checked))
assert len(checked) == 2, "应默认勾选前两个, 实际 %d" % len(checked)
assert win.videos[0].checkbox.isChecked() and win.videos[1].checkbox.isChecked()
assert not win.videos[2].checkbox.isChecked()


def wait_barrier(timeout=10000):
    t0 = time.time()
    while time.time() - t0 < timeout / 1000.0:
        app.processEvents()
        if win._barrier_pending is None:
            return True
        time.sleep(0.01)
    return False


assert wait_barrier(), "栅栏未完成"
print("   前 2 路初始帧 pts:", [round(p._disp[0], 3) for p in win.panes[:2]])

# ---- 2. 工具栏: 分割按钮文字 / 全屏按钮图标 / 无缩放 chip ----
print("2. btn_split 文字:", repr(win.btn_split.text()))
assert win.btn_split.text() == '⇔ AB 对比'
print("   btn_fs 文字:", repr(win.btn_fs.text()))
assert win.btn_fs.text() == '⛶'
assert not hasattr(win, "zoom_label"), "缩放 chip 未删除"
print("   zoom_label 已删除: OK")

# ---- 3. 分割模式: 进入 + 缩放徽章渲染 ----
win._split_mode = True
win.rebuild_panes()
assert win._wipe_pane is not None
assert wait_barrier(), "分割模式栅栏未完成"

wp = win._wipe_pane
pm = wp.grab()                     # grab 按 widget 真实尺寸出图, 无布局时序问题
img = pm.toImage()
img.save("_dbg_test_wipe.png")
WW, WH = img.width(), img.height()
print("3. wipe grab 尺寸: %dx%d" % (WW, WH))

# 左下 / 右下应出现缩放徽章的蓝色文字像素 (120,190,255)
def count_blue(region):
    x0, y0, x1, y1 = region
    n = 0
    for yy in range(max(0, y0), min(WH, y1)):
        for xx in range(max(0, x0), min(WW, x1)):
            c = img.pixelColor(xx, yy)
            if abs(c.red() - 120) < 60 and abs(c.green() - 190) < 60 and abs(c.blue() - 255) < 60:
                n += 1
    return n

bl = count_blue((0, WH - 26, 150, WH))            # 左下角区域
br = count_blue((WW - 150, WH - 26, WW, WH))      # 右下角区域
print("   分割视图徽章蓝色像素: 左下=%d 右下=%d" % (bl, br))
assert bl > 3 and br > 3, "分割视图缩放徽章未渲染 (左=%d 右=%d)" % (bl, br)

# ---- 4. 回到分屏模式回归 ----
win._split_mode = False
win.rebuild_panes()
assert wait_barrier(), "回归分屏栅栏未完成"
pts = [p._disp[0] if p._disp else None for p in win.panes[:2]]
assert all(x is not None for x in pts)
print("4. 分屏模式回归 OK, pts:", [round(x, 3) for x in pts])

win.close()
print("\nALL OK")
