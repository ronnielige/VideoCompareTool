# -*- coding: utf-8 -*-
"""验证: 全屏模式鼠标移到屏幕底部浮现控制条, 支持播放/暂停与 seek。"""
import os, sys, time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import video_compare as vc
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QPoint
from PySide6.QtGui import QCursor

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

def wait_fs_transition(timeout=3.0):
    """等待暗场转场(淡入->切状态->淡出)结束。"""
    t0 = time.time()
    while time.time() - t0 < timeout:
        app.processEvents()
        if not win._fs_transitioning:
            return True
        time.sleep(0.01)
    return False


# ---------- 1. 进入全屏, 悬浮条初始隐藏 ----------
win.toggle_fullscreen_mode()
assert wait_fs_transition(), "进入全屏转场未完成"
assert win._fs_mode
assert not win._fs_bar.isVisible(), "进入全屏时悬浮条应隐藏"
print("1. 进入全屏悬浮条隐藏 OK")

# ---------- 2. 鼠标移到屏幕底部 -> 浮现 ----------
# offscreen 无真实光标位置, 直接模拟: 把全局光标移到窗口底部中央
gp = win.mapToGlobal(QPoint(win.width() // 2, win.height() - 10))
QCursor.setPos(gp)
app.processEvents()
win._fs_poll_cursor()   # 轮询周期 120ms, 直接调用一次等价一次轮询
app.processEvents()
assert win._fs_bar.isVisible(), "鼠标移到底部应浮现控制条"
print("2. 鼠标底部浮现控制条 OK, 几何:", win._fs_bar.geometry())

# ---------- 3. 悬浮条 seek: 设值 + 触发 release 逻辑 ----------
win.slider_fs.blockSignals(True)
win.slider_fs.setValue(3000)     # 3.0s
win.slider_fs.blockSignals(False)
win._drag_slider = win.slider_fs
win._slider_dragging = True
win._on_slider_release()

def wait_seek(target, timeout=10.0):
    """轮询等 seek 完成并统一刷新(4K seek 要几百 ms)。"""
    t0 = time.time()
    while time.time() - t0 < timeout:
        app.processEvents()
        pts = win.panes[0].displayed_pts()
        if pts is not None and abs(pts - target) < 0.15:
            return pts
        time.sleep(0.02)
    return win.panes[0].displayed_pts()

pts = wait_seek(3.0)
print("3. 悬浮条 seek(3.0) 后 pts:", pts)
assert pts is not None and abs(pts - 3.0) < 0.15, "悬浮条 seek 未生效: %s" % pts

# ---------- 4. 悬浮条播放/暂停按钮 ----------
win.btn_play_fs.click()
app.processEvents()
assert win.playing and win.btn_play_fs.text() == '⏸', "应进入播放状态"
time.sleep(0.3)
for _ in range(10):
    app.processEvents(); time.sleep(0.02)
t_play = win._clock_t
win.btn_play_fs.click()
app.processEvents()
assert not win.playing and win.btn_play_fs.text() == '▶', "应暂停"
print("4. 悬浮条播放/暂停 OK (播放中 clock_t=%.2f)" % t_play)

# ---------- 5. 自动隐藏: 模拟鼠标移到画面中央, 计时器触发后隐藏 ----------
QCursor.setPos(win.mapToGlobal(QPoint(win.width() // 2, win.height() // 2)))
app.processEvents()
win._fs_bar_timer.stop()         # 直接触发 timeout 逻辑
win._fs_bar_timeout()
app.processEvents()
assert not win._fs_bar.isVisible(), "鼠标离开底部后应自动隐藏"
print("5. 自动隐藏 OK")

# ---------- 6. 鼠标停留底部不隐藏 (timeout 延后) ----------
gp = win.mapToGlobal(QPoint(win.width() // 2, win.height() - 10))
QCursor.setPos(gp)
win._fs_poll_cursor()
assert win._fs_bar.isVisible()
win._fs_bar_timeout()            # 鼠标仍在底部 -> 应重新计时而非隐藏
app.processEvents()
assert win._fs_bar.isVisible(), "鼠标仍在底部时不应隐藏"
print("6. 停留底部保持显示 OK")

# ---------- 7. 退出全屏清理 ----------
win.toggle_fullscreen_mode()
assert wait_fs_transition(), "退出全屏转场未完成"
assert not win._fs_mode and not win._fs_bar.isVisible()
assert not win._fs_poll.isActive()
print("7. 退出全屏清理 OK")

# ---------- 8. 主进度条功能不受影响 ----------
win.slider.blockSignals(True)
win.slider.setValue(2000)
win.slider.blockSignals(False)
win._drag_slider = win.slider
win._slider_dragging = True
win._on_slider_release()
pts = wait_seek(2.0)
print("8. 主进度条 seek(2.0) 后 pts:", pts)
assert pts is not None and abs(pts - 2.0) < 0.15, "主进度条 seek 未生效: %s" % pts

win.pause()
print("ALL PASS")
