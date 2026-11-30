# -*- coding: utf-8 -*-
"""seek 等待浮窗测试: 短 seek 不弹窗, 慢 seek (>300ms) 弹出提示, 完成后收起。"""
import os, sys, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import video_compare as vc
from PySide6.QtWidgets import QApplication

app = QApplication.instance() or QApplication(sys.argv)

VIDS = [
    r"\\172.17.20.5\ForAVT\lr\stream\sr_validations\1080-50fps-京剧-梁红玉_Hitpaw.mp4",
    r"\\172.17.20.5\ForAVT\lr\stream\sr_validations\1080-50fps-京剧-梁红玉_Topaz.mp4",
]
for v in VIDS:
    assert os.path.isfile(v), "缺少测试视频: " + v

win = vc.CompareWindow()
win.show()
win.add_paths(VIDS, rebuild=False)
for w in win.videos:
    w.checkbox.setChecked(True)
win.rebuild_panes()
assert len(win.panes) == 2

# ---- 1. 正常(快) seek: 300ms 内完成, 不弹窗 ----
t0 = time.time()
while time.time() - t0 < 15:
    app.processEvents()
    if win._barrier_pending is None and all(p._disp for p in win.panes):
        break
    time.sleep(0.01)
win.seek_all(1.0)
t0 = time.time()
while time.time() - t0 < 15:
    app.processEvents()
    if win._barrier_pending is None:
        break
    time.sleep(0.01)
app.processEvents()
assert not win._seek_tip.isVisible(), '快速 seek 不应弹出等待浮窗'
print('1. 快速 seek 不弹窗 OK')

# ---- 2. 慢 seek (monkeypatch _decode_at 延迟 0.8s): 弹窗提示已等待 ----
orig = vc.VideoSource._decode_at
def slow_decode_at(self, ctn, st, tb, t):
    time.sleep(0.8)
    return orig(self, ctn, st, tb, t)
vc.VideoSource._decode_at = slow_decode_at
try:
    win.seek_all(2.0)
    time.sleep(0.6)                     # 越过 300ms 弹出阈值
    for _ in range(10):
        app.processEvents(); time.sleep(0.05)
    assert win._seek_tip.isVisible(), '慢 seek 应弹出等待浮窗'
    assert '正在跳转' in win._seek_tip.text(), '应提示正在跳转: %r' % win._seek_tip.text()
    assert '已等待' in win._seek_tip.text()
    # 浮窗位置: 不与进度条重叠 (主窗口进度条贴顶 → 浮窗在其下方)
    tip_y = win._seek_tip.mapTo(win, win._seek_tip.rect().topLeft()).y()
    sld_y = win.slider.mapTo(win, win.slider.rect().topLeft()).y()
    assert tip_y > sld_y, '主窗口进度条贴顶, 浮窗应在其下方: tip=%d slider=%d' % (tip_y, sld_y)
    print('2. 慢 seek 弹出浮窗 OK (text=%r, 浮窗 y=%d 在进度条 y=%d 下方)' %
          (win._seek_tip.text(), tip_y, sld_y))

    # ---- 3. 栅栏完成: 浮窗收起 ----
    t0 = time.time()
    while time.time() - t0 < 15:
        app.processEvents()
        if win._barrier_pending is None:
            break
        time.sleep(0.02)
    app.processEvents()
    assert not win._seek_tip.isVisible(), 'seek 完成后浮窗应收起'
    assert not win._seek_tip_anim.isActive()
    print('3. seek 完成后浮窗收起 OK')
finally:
    vc.VideoSource._decode_at = orig

win.close()
print('\nALL OK')
