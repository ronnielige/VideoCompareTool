# -*- coding: utf-8 -*-
"""验证全屏切换的窗口几何缩放动画 (连续位移, 到位后才切窗口状态)。"""
import os, sys, time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

import video_compare as vc
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QRect
from PySide6.QtCore import QPropertyAnimation

app = QApplication(sys.argv)
win = vc.CompareWindow()
win.show()
# offscreen 屏幕可能比默认窗口还小(800x800), 缩到屏幕一半确保放大动画可观测
_scr = win.screen().geometry() if win.screen() else win.geometry()
win.setGeometry(QRect(_scr.x() + 40, _scr.y() + 40,
                      max(320, _scr.width() // 2), max(240, _scr.height() // 2)))
for _ in range(5):
    app.processEvents()


def pump(ms):
    t0 = time.time()
    while time.time() - t0 < ms / 1000.0:
        app.processEvents()
        time.sleep(0.004)


def wait_transition():
    t0 = time.time()
    while time.time() - t0 < 3:
        app.processEvents()
        if not win._fs_transitioning:
            return True
        time.sleep(0.004)
    return False


# ---- 1. 初始: 普通窗口, 记录的几何为空 ----
normal_geo = QRect(win.geometry())
left_w0 = win.splitter.sizes()[0]
print("1. 初始几何:", normal_geo, "| 左栏宽:", left_w0)
assert not win._fs_mode and win._fs_normal_geo is None
assert left_w0 > 0, "初始左栏应可见"

# ---- 2. 进入全屏: 几何逐帧放大, 切状态在动画结束后 ----
win.toggle_fullscreen_mode()
assert win._fs_transitioning, "切换应立即进入转场状态"
assert win._fs_normal_geo is not None, "应记录进入前几何"
assert not win._fs_mode, "动画中不应提前切全屏状态"
pump(120)
mid_geo = win.geometry()
tb_h = win.tool_bar_widget.height()
sb_h = win.statusBar().height()
mid_lw = win.splitter.sizes()[0]
print("2. 动画中几何高度:", mid_geo.height(), "起始:", normal_geo.height(),
      "| 工具栏高度:", tb_h, "状态栏:", sb_h, "| 左栏宽:", mid_lw)
# 用高度判断(宽度可能被最小宽度约束卡住), 验证连续位移
assert mid_geo.height() > normal_geo.height(), "动画中窗口应变大(连续位移)"
assert 0 < tb_h < win._tb_normal_h, "工具栏应逐帧收缩(非瞬间消失)"
assert 0 < mid_lw < left_w0, "左栏宽度应逐帧收缩(非瞬间消失)"
assert wait_transition(), "进入转场未结束"
assert not win.tool_bar_widget.isVisible() and not win.statusBar().isVisible(), "进入全屏后控件应隐藏"
assert not win.left_panel.isVisible(), "进入全屏后左栏应隐藏"
assert win._fs_mode, "转场结束后应处于全屏"
assert win._fs_poll.isActive(), "全屏轮询应启动"
print("   进入全屏完成, 结束几何:", win.geometry())

# ---- 3. 退出全屏: 几何逐帧缩回普通尺寸 ----
win.toggle_fullscreen_mode()
assert win._fs_transitioning
pump(120)
mid_geo2 = win.geometry()
tb_h2 = win.tool_bar_widget.height()
mid_lw2 = win.splitter.sizes()[0]
print("3. 退出动画中几何高度:", mid_geo2.height(), "工具栏高度:", tb_h2, "| 左栏宽:", mid_lw2)
assert mid_geo2.height() < win.screen().geometry().height(), "退出动画中窗口应从整屏缩小"
assert 0 < tb_h2 < win._tb_normal_h, "工具栏应逐帧展开(非瞬间出现)"
assert 0 < mid_lw2 <= left_w0, "左栏宽度应逐帧展开(非瞬间出现)"
assert wait_transition(), "退出转场未结束"
assert not win._fs_mode and not win._fs_poll.isActive(), "退出后应非全屏且轮询停止"
assert win.tool_bar_widget.isVisible() and win.statusBar().isVisible(), "退出后控件应恢复"
assert win.left_panel.isVisible(), "退出后左栏应恢复可见"
assert abs(win.splitter.sizes()[0] - left_w0) <= 2, "退出后左栏宽度应恢复到原值"
print("   退出全屏完成, 结束几何:", win.geometry())

# ---- 4. 动画中重复触发被忽略(防抖) ----
win.toggle_fullscreen_mode()
pump(40)
win.toggle_fullscreen_mode()          # 转场中再点: 应被忽略
assert win._fs_pending == 'enter', "转场中的重复触发不应改变目标"
assert wait_transition()
assert win._fs_mode, "首次进入应生效"
print("4. 转场中重复点击防抖 OK, 最终 _fs_mode:", win._fs_mode)

# 复原
win.toggle_fullscreen_mode()
assert wait_transition()

# ---- 5. 进入前已手动收起左栏: 退出后应保持隐藏 ----
win.toggle_left_panel()                   # 手动收起(220ms)
t0 = time.time()
while time.time() - t0 < 2:
    app.processEvents()
    if win._left_anim.state() != QPropertyAnimation.Running:
        break
    time.sleep(0.004)
assert not win.left_panel.isVisible(), "手动收起后左栏应隐藏"
win.toggle_fullscreen_mode()
assert wait_transition()
win.toggle_fullscreen_mode()
assert wait_transition()
assert not win.left_panel.isVisible(), "进入前已隐藏的左栏, 退出后仍应保持隐藏"
print("5. 预先收起左栏的边界 OK")

print("ALL PASS")
