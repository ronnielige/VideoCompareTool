# -*- coding: utf-8 -*-
"""v22.12 验证: 帧步进(左右键点击分屏)后进度条滑块同步移动。

回归背景: _seek_to 只更新时钟与时间标签, 不动进度条; 滑块仅在播放中
由 _on_tick 刷新, 导致暂停态帧步进时滑块卡死不动。
"""
import os, sys, time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

import video_compare as vc
from PySide6.QtWidgets import QApplication

app = QApplication(sys.argv)
win = vc.CompareWindow()

VID = r"\\172.17.20.5\ForAVT\lr\stream\sr_validations\1080-50fps-京剧-梁红玉_Hitpaw.mp4"
win.add_paths([VID], rebuild=False)
win._batch_loading = True
win.videos[0].checkbox.setChecked(True)
win._batch_loading = False
win.rebuild_panes()


def wait_barrier(timeout=10000):
    t0 = time.time()
    while time.time() - t0 < timeout / 1000.0:
        app.processEvents()
        if win._barrier_pending is None:
            return True
        time.sleep(0.005)
    return False


assert wait_barrier(), "初始栅栏未完成"
assert not win.playing, "应为暂停态"

# ---- 1. 帧进: 滑块前进 ----
v0 = win.slider.value()
win.step(+1)
assert wait_barrier(), "step+ 栅栏超时"
v1 = win.slider.value()
assert v1 > v0, "帧进后滑块不动: %d -> %d" % (v0, v1)
print("1. 帧进滑块移动: %d -> %d OK" % (v0, v1))

# ---- 2. 帧退: 滑块退回 ----
win.step(-1)
assert wait_barrier(), "step- 栅栏超时"
v2 = win.slider.value()
assert v2 < v1, "帧退后滑块不动: %d -> %d" % (v1, v2)
print("2. 帧退滑块退回: %d -> %d OK" % (v1, v2))

# ---- 3. 全屏进度条同步 ----
assert win.slider_fs.value() == win.slider.value(), \
    "全屏条与主条不一致: %d vs %d" % (win.slider_fs.value(), win.slider.value())
print("3. 全屏进度条同步 OK")

# ---- 4. 时间标签与滑块一致 ----
assert abs(win._clock_t - win.slider.value() / 1000.0) < 0.002
print("4. 时间标签/时钟一致 OK")

print("ALL OK")
