# -*- coding: utf-8 -*-
"""验证: 悬浮分屏左上角视频名称上时, tooltip 显示绝对路径。"""
import os, sys, time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import video_compare as vc
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QPointF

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

t0 = time.time()
while time.time() - t0 < 15:
    app.processEvents()
    if win.panes[0]._disp is not None:
        break
    time.sleep(0.02)
assert win.panes[0]._disp is not None, "首帧未显示"

p = win.panes[0]

# ---------- 1. 悬浮标题文字区: tooltip = 绝对路径 ----------
p._hover_title_tooltip(QPointF(30, 12))     # 标题条内
tip1 = p.toolTip()
print("1. 标题区悬浮 tooltip:", repr(tip1[:60]), "...")
assert tip1 == VIDS[0], "标题区悬浮应显示绝对路径, 实际: %s" % tip1

# ---------- 2. 悬浮画面中央: tooltip 清空 ----------
p._hover_title_tooltip(QPointF(p.width() / 2, p.height() / 2))
print("2. 画面中央 tooltip:", repr(p.toolTip()))
assert p.toolTip() == "", "画面中央不应有 tooltip"

# ---------- 3. 悬浮超出标题文字宽度: tooltip 清空 ----------
p._hover_title_tooltip(QPointF(p.width() - 5, 60))   # 画面区偏上, 不在标题条
assert p.toolTip() == "", "标题条外不应有 tooltip"
print("3. 标题条外无 tooltip OK")

# ---------- 4. AB 对比模式: 左上 A / 右上 B 各自路径 ----------
win.pause()
win._split_mode = True
win.rebuild_panes()
wp = win._wipe_pane
assert wp is not None
# A 标题在左上
wp._hover_title_tooltip(QPointF(30, 12))
tip_a = wp.toolTip()
assert tip_a == VIDS[0], "A 标题悬浮应显示 A 路路径, 实际: %s" % tip_a
# B 标题在右上 (右上角要给单分屏步进按钮让位; 取 B 标题条中心, 避免窗口
# 较小时固定像素偏移落到 A 标题上)
_entries = {e[0]: e for e in wp._title_entries()}
_a_x1 = _entries[0][3] + _entries[0][4]
_b_x0, _b_x1 = _entries[1][3], _entries[1][3] + _entries[1][4]
assert _b_x0 >= _a_x1, "A/B 标题条重叠: A=[0,%d] B=[%d,%d]" % (_a_x1, _b_x0, _b_x1)
wp._hover_title_tooltip(QPointF((_b_x0 + _b_x1) / 2.0, 12))
tip_b = wp.toolTip()
assert tip_b == VIDS[1], "B 标题悬浮应显示 B 路路径, 实际: %s" % tip_b
# 中间画面区清空
wp._hover_title_tooltip(QPointF(wp.width() / 2, wp.height() / 2))
assert wp.toolTip() == "", "中间画面不应有 tooltip"
print("4. AB 模式 A/B 标题悬浮路径正确 OK")

print("ALL PASS")
