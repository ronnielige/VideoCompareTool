# -*- coding: utf-8 -*-
"""解码方式下拉列表测试: 软解默认 / 后端探测置灰 / 指定后端硬解播放推进 / 切回软解。"""
import os, sys, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QComboBox
import video_compare as vc

VIDEO = r"\\172.17.20.5\ForAVT\lr\stream\sr_validations\1080-50fps-京剧-梁红玉-当虹.mp4"

app = QApplication.instance() or QApplication(sys.argv)

# ---- 1. 下拉列表存在, 默认软解, 含厂商选项 ----
win = vc.CompareWindow()
assert isinstance(win.cmb_hw, QComboBox), '解码方式应为下拉列表'
assert win.cmb_hw.currentData() is None, '默认应为软解'
items = {win.cmb_hw.itemData(i): win.cmb_hw.itemText(i)
         for i in range(win.cmb_hw.count())}
assert None in items and 'auto' in items and 'cuda' in items \
       and 'qsv' in items and 'amf' in items, '应含 软解/自动/NVIDIA/Intel/AMD: %r' % items
print('1. 解码下拉列表存在且默认软解 OK (%d 项)' % win.cmb_hw.count())

# ---- 2. 本机不可用后端置灰 ----
probes = vc._probe_all_backends()
disabled = []
for i in range(win.cmb_hw.count()):
    v = win.cmb_hw.itemData(i)
    if isinstance(v, str) and v != 'auto':
        enabled = win.cmb_hw.model().item(i).isEnabled()
        assert enabled == probes.get(v, False), \
            '后端 %s 置灰状态应与探测一致: enabled=%s probe=%s' % (v, enabled, probes.get(v))
        if not enabled:
            disabled.append(v)
print('2. 后端探测与置灰一致 OK (可用: %s, 置灰: %s)' %
      ([k for k, v in probes.items() if v], disabled))

# ---- 3. 选 NVIDIA (cuda) 后 rebuild 硬解播放推进 ----
win.add_paths([VIDEO], rebuild=False)
win.videos[0].checkbox.setChecked(True)
idx_cuda = list(win.cmb_hw.itemData(i) for i in range(win.cmb_hw.count())).index('cuda')
win.cmb_hw.setCurrentIndex(idx_cuda)     # toggled -> rebuild_panes (硬解)
assert win.panes and len(win.panes) == 1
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
print('3. 指定 NVIDIA 后端硬解播放 OK (时钟 %.2fs, pts=%.2fs)' % (win._clock_t, pt))

# ---- 4. 切回软解 rebuild 后正常出帧 ----
win.cmb_hw.setCurrentIndex(0)
t0 = time.time()
while time.time() - t0 < 15:
    app.processEvents()
    if win._barrier_pending is None and win.panes[0]._disp:
        break
    time.sleep(0.01)
assert win.panes[0]._disp, '切回软解后未出帧'
assert win._hw_setting() is None
print('4. 切回软解 OK (出帧 pts=%.3fs)' % win.panes[0]._disp[0])

win.close()
print('\nALL OK')
