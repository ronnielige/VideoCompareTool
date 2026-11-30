# -*- coding: utf-8 -*-
"""硬解 (hwaccel) 功能测试: 勾选框存在/默认关 (GPU 解码引擎单引擎排队,
多路默认不用硬解), 勾选后 VideoSource hw=True 真实解码出帧并正常播放推进,
取消勾选回退软解。"""
import os, sys, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication
import video_compare as vc

VIDEO = r"\\172.17.20.5\ForAVT\lr\stream\sr_validations\1080-50fps-京剧-梁红玉-当虹.mp4"

app = QApplication.instance() or QApplication(sys.argv)

# ---- 1. 工具栏存在硬解勾选框且默认关闭 (GPU 单解码引擎, 多路排队) ----
win = vc.CompareWindow()
assert hasattr(win, 'chk_hw'), '缺少硬解勾选框'
assert not win.chk_hw.isChecked(), '硬解应默认关闭'
assert win.chk_hw.text() == '硬解'
print('1. 硬解勾选框存在且默认关闭 OK')

# ---- 2. 后端探测: 本机应找到可用后端并缓存 ----
be = vc._pick_hw_backend()
assert vc._pick_hw_backend() is be, '探测结果应缓存'
print('2. 硬解后端探测 OK (backend=%s)' % be)

# ---- 3. 硬解播放: 勾选硬解, 走 UI 时钟 (win.play), 验证单路硬解推进 ----
win.chk_hw.setChecked(True)
win.add_paths([VIDEO], rebuild=False)
win.videos[0].checkbox.setChecked(True)
win.rebuild_panes()
assert len(win.panes) == 1
t0 = time.time()
while time.time() - t0 < 15:
    app.processEvents()
    if win._barrier_pending is None and win.panes[0]._disp:
        break
    time.sleep(0.01)
assert win.panes[0]._disp and abs(win.panes[0]._disp[0]) <= 0.1, '硬解 seek(0) 未出帧'
win.play()
t0 = time.time()
while time.time() - t0 < 10:
    app.processEvents(); time.sleep(0.02)
    if win._clock_t >= 3.0:
        break
win.pause()
pt = win.panes[0].displayed_pts()
assert win._clock_t >= 3.0 and pt is not None and pt > 2.0, \
    '硬解播放 3s 未推进 (clock=%.2f disp=%s)' % (win._clock_t, pt)
print('3. 硬解 seek+播放 OK (时钟推进到 %.2fs, 显示 pts=%.2fs)' % (win._clock_t, pt))

# ---- 4. 软解模式 (取消勾选触发 rebuild) 同样出帧 ----
win.chk_hw.setChecked(False)          # toggled -> rebuild_panes
t0 = time.time()
while time.time() - t0 < 15:
    app.processEvents()
    if win._barrier_pending is None and win.panes[0]._disp:
        break
    time.sleep(0.01)
assert win.panes[0]._disp, '关闭硬解(软解) rebuild 后未出帧'
print('4. 软解回退链路 OK (取消勾选后软解出帧 pts=%.3fs)' % win.panes[0]._disp[0])

win.close()
print('\nALL OK')
