# -*- coding: utf-8 -*-
"""验证多分屏同步渲染(帧栅栏): seek 后所有分屏同一渲染点切换画面。"""
import os, sys, time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

import video_compare as vc
from PySide6.QtWidgets import QApplication

app = QApplication(sys.argv)
win = vc.CompareWindow()

VIDS = [
    r"\\172.17.20.5\ForAVT\lr\stream\sr_validations\1080-50fps-京剧-梁红玉_Hitpaw.mp4",
    r"\\172.17.20.5\ForAVT\lr\stream\sr_validations\1080-50fps-京剧-梁红玉_Topaz.mp4",
]
for v in VIDS:
    assert os.path.isfile(v), "缺少测试视频: " + v

win.add_paths(VIDS, rebuild=False)
win._batch_loading = True
for w in win.videos:
    w.checkbox.setChecked(True)
win._batch_loading = False
win.rebuild_panes()


def wait_barrier(timeout=10000):
    t0 = time.time()
    while time.time() - t0 < timeout / 1000.0:
        app.processEvents()
        if win._barrier_pending is None:
            return True
        time.sleep(0.01)
    return False


# ---- 1. 初始加载: 栅栏 flush 后两分屏都有帧 ----
assert wait_barrier(), "初始 seek 栅栏未完成"
pts0 = [p._disp[0] if p._disp else None for p in win.panes]
print("1. 初始帧 pts:", ["%.3f" % x if x is not None else None for x in pts0])
assert all(x is not None for x in pts0), "初始加载后有分屏无帧"

# ---- 2. 帧进 seek(2.0): 两分屏 display_at 成功时刻差应 < 5ms ----
times = []
orig_display_at = vc.VideoPane.display_at

def timed_display_at(self, t):
    r = orig_display_at(self, t)
    if r:
        times.append((self.idx, time.time()))
    return r

vc.VideoPane.display_at = timed_display_at
win.seek_all(2.0)
assert win._barrier_pending is not None, "seek 后栅栏未激活"
assert wait_barrier(), "seek(2.0) 栅栏未完成"
vc.VideoPane.display_at = orig_display_at
assert len(times) == 2, "应有 2 路同帧更新, 实际: %r" % (times,)
gap = (max(t for _, t in times) - min(t for _, t in times)) * 1000.0
print("2. seek(2.0) 两分屏切换时刻差: %.2f ms" % gap)
assert gap < 5.0, "分屏不同步: 时刻差 %.2f ms" % gap
pts2 = [p._disp[0] for p in win.panes]
print("   seek 后 pts:", ["%.3f" % x for x in pts2])
assert all(abs(x - 2.0) < 0.05 for x in pts2), "帧位置不对: %r" % pts2

# ---- 3. 连续帧进(模拟按住 -> 快速帧步进): 每次都同步 ----
ok = True
for i in range(3):
    times.clear()
    vc.VideoPane.display_at = timed_display_at
    win.step(+1)
    assert wait_barrier(), "step 栅栏未完成 (第 %d 次)" % i
    vc.VideoPane.display_at = orig_display_at
    if len(times) != 2:
        ok = False
        print("   step %d: 仅 %d 路更新" % (i, len(times)))
        break
    g = (max(t for _, t in times) - min(t for _, t in times)) * 1000.0
    print("   step %d -> t=%.3f, 时刻差 %.2f ms" % (i, win._clock_t, g))
    if g >= 5.0:
        ok = False
        break
assert ok, "连续帧进存在不同步"

# ---- 4. 分割对比模式(2 视频 wipe)同样同步 ----
win._split_mode = True
win.rebuild_panes()
assert win._wipe_pane is not None and len(win.panes) == 2
assert wait_barrier(), "wipe 模式初始栅栏未完成"
ptsW = [p._disp[0] if p._disp else None for p in win.panes]
print("4. 分割模式初始帧 pts:", ["%.3f" % x if x is not None else None for x in ptsW])
assert all(x is not None for x in ptsW), "分割模式有分屏无帧"
times.clear()
vc.VideoPane.display_at = timed_display_at
win.seek_all(1.5)
assert wait_barrier(), "wipe 模式 seek 栅栏未完成"
vc.VideoPane.display_at = orig_display_at
assert len(times) == 2, "wipe seek 应 2 路同帧更新"
gap = (max(t for _, t in times) - min(t for _, t in times)) * 1000.0
print("   wipe seek(1.5) 时刻差: %.2f ms" % gap)
assert gap < 5.0, "分割模式不同步: %.2f ms" % gap

win.close()
print("\nALL OK: 多分屏同帧同步渲染验证通过")
