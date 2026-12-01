# -*- coding: utf-8 -*-
"""验证左侧视频列表显隐的 220ms 缓动动画。"""
import os, sys, time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

import video_compare as vc
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QPropertyAnimation

app = QApplication(sys.argv)
win = vc.CompareWindow()
win.show()
app.processEvents()


def pump(ms):
    t0 = time.time()
    while time.time() - t0 < ms / 1000.0:
        app.processEvents()
        time.sleep(0.005)


def wait_anim_done():
    t0 = time.time()
    while time.time() - t0 < 2:
        app.processEvents()
        if win._left_anim.state() != QPropertyAnimation.Running:
            return True
        time.sleep(0.005)
    return False


# ---- 1. 初始状态 ----
initial = win.splitter.sizes()[0]
print("1. 初始左栏宽度:", initial, "可见:", win.left_panel.isVisible())
assert initial > 0 and win.left_panel.isVisible()

# ---- 2. 隐藏: 动画进行中宽度应逐步变化, 结束后真正隐藏 ----
win.btn_toggle_left.click()
pump(80)
mid = win.splitter.sizes()[0]
print("2. 动画中宽度:", mid, "状态:", win._left_anim.state())
assert 0 < mid < initial, "动画中间宽度应介于 0 与初始宽度之间"
assert win.left_panel.isVisible(), "动画期间不应立即 hide"
assert wait_anim_done(), "收起动画未结束"
assert not win.left_panel.isVisible(), "收起结束后应隐藏"
assert win.splitter.sizes()[0] == 0, "收起后 sizes[0] 应为 0"
assert win.btn_toggle_left.text() == '⟩'
print("   收起完成, 记住宽度:", win._left_width_saved)

# ---- 3. 显示: 恢复到上次宽度 ----
win.btn_toggle_left.click()
assert win.left_panel.isVisible(), "展开动画开始时就应可见"
assert wait_anim_done(), "展开动画未结束"
restored = win.splitter.sizes()[0]
print("3. 展开恢复宽度:", restored)
assert restored == initial, "应恢复到上次展开宽度"
assert win.btn_toggle_left.text() == '⟨'

# ---- 4. 快速连点打断 ----
win.btn_toggle_left.click()
pump(60)
win.btn_toggle_left.click()
assert wait_anim_done(), "打断后动画未结束"
print("4. 快速连点后 可见:", win.left_panel.isVisible(),
      "宽度:", win.splitter.sizes()[0])
assert win.left_panel.isVisible() and win.splitter.sizes()[0] > 0

print("ALL PASS")
