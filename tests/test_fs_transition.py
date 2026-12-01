# -*- coding: utf-8 -*-
"""验证全屏切换的暗场淡入淡出转场 (F11/按钮 -> 淡入 -> 切状态 -> 淡出)。"""
import os, sys, time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

import video_compare as vc
from PySide6.QtWidgets import QApplication

app = QApplication(sys.argv)
win = vc.CompareWindow()
win.show()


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


# ---- 1. 初始: 遮罩隐藏, alpha=0 ----
print("1. 初始 遮罩可见:", win._fs_overlay.isVisible(), "alpha:", win._fs_overlay.getAlpha())
assert not win._fs_overlay.isVisible()
assert win._fs_overlay.getAlpha() == 0.0

# ---- 2. 进入全屏: 淡入 -> 峰值切状态 -> 淡出; 全程顺滑 ----
win.toggle_fullscreen_mode()
assert win._fs_transitioning, "切换应立即进入转场状态"
pump(60)
mid_alpha = win._fs_overlay.getAlpha()
print("2. 淡入中 alpha:", round(mid_alpha, 3), "遮罩可见:", win._fs_overlay.isVisible())
assert win._fs_overlay.isVisible() and 0 < mid_alpha < 1, "淡入中 alpha 应在 0~1 之间"
assert not win._fs_mode, "切状态前 _fs_mode 仍为 False"
assert wait_transition(), "进入转场未结束"
assert win._fs_mode and not win._fs_overlay.isVisible(), "转场结束后应全屏且遮罩隐藏"
assert win._fs_overlay.getAlpha() == 0.0, "淡出后 alpha 应为 0"
assert win._fs_poll.isActive(), "全屏轮询应启动"
print("   进入全屏完成, 遮罩已隐藏")

# ---- 3. 退出全屏: 同样暗场转场 ----
win.toggle_fullscreen_mode()
assert win._fs_transitioning
pump(60)
print("3. 退出淡入中 alpha:", round(win._fs_overlay.getAlpha(), 3))
assert wait_transition(), "退出转场未结束"
assert not win._fs_mode and not win._fs_overlay.isVisible(), "退出后应非全屏且遮罩隐藏"
assert not win._fs_poll.isActive(), "退出后轮询应停止"
print("   退出全屏完成")

# ---- 4. 动画中重复触发被忽略(防抖) ----
win.toggle_fullscreen_mode()          # 开始进入
pump(40)
win.toggle_fullscreen_mode()          # 转场中再点: 应被忽略
assert win._fs_pending == 'enter', "转场中的重复触发不应改变目标"
assert wait_transition()
assert win._fs_mode, "首次进入应生效, 重复点击不影响"
print("4. 转场中重复点击防抖 OK, 最终 _fs_mode:", win._fs_mode)

# 复原
win.toggle_fullscreen_mode()
assert wait_transition()
print("ALL PASS")
