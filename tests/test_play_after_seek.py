# -*- coding: utf-8 -*-
"""复现/验证: seek 或帧进后按空格播放, 画面应能正常前进。"""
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
win.add_paths(VIDS, rebuild=False)
win._batch_loading = True
for w in win.videos[:2]:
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


def spin(sec):
    t0 = time.time()
    while time.time() - t0 < sec:
        app.processEvents()
        time.sleep(0.005)


assert wait_barrier(), "初始栅栏未完成"

# ---- 场景 1: seek 后播放 ----
win.seek_all(2.0)
assert wait_barrier(), "seek 栅栏未完成"
pts_seek = [p._disp[0] for p in win.panes[:2]]
print("seek 后 pts:", [round(x, 3) for x in pts_seek])

win.play()
spin(3.0)                       # 播放 3 秒
win.pause()
pts_after = [p._disp[0] for p in win.panes[:2]]
print("播放 3s 后 pts:", [round(x, 3) if x else None for x in pts_after])
clock = win._clock_t
print("时钟:", round(clock, 3))
for i, x in enumerate(pts_after):
    assert x is not None and x > pts_seek[i] + 0.5, \
        "场景1(seek后播放)第%d路播不动: pts %.3f -> %s" % (i, pts_seek[i], x)
print("场景 1 OK: seek 后播放正常前进")

# ---- 场景 2: 帧进后播放 ----
win.seek_all(5.0)
assert wait_barrier()
win.step(+1)
assert wait_barrier()
pts_step = [p._disp[0] for p in win.panes[:2]]
print("帧进后 pts:", [round(x, 3) for x in pts_step])

win.play()
spin(3.0)
win.pause()
pts_after2 = [p._disp[0] for p in win.panes[:2]]
print("播放 3s 后 pts:", [round(x, 3) if x else None for x in pts_after2])
for i, x in enumerate(pts_after2):
    assert x is not None and x > pts_step[i] + 0.5, \
        "场景2(帧进后播放)第%d路播不动: pts %.3f -> %s" % (i, pts_step[i], x)
print("场景 2 OK: 帧进后播放正常前进")

# ---- 场景 3: seek 立即播放(不等栅栏 flush, 竞态) ----
win.pause()
win.seek_all(8.0)
time.sleep(0.02)                # seek 刚发出, 线程还在解码
win.play()
spin(4.0)
win.pause()
pts_after3 = [p._disp[0] for p in win.panes[:2]]
print("seek+立即播放 4s 后 pts:", [round(x, 3) if x else None for x in pts_after3])
for i, x in enumerate(pts_after3):
    assert x is not None and x > 8.0 + 0.5, \
        "场景3(竞态)第%d路播不动: %s" % (i, x)
print("场景 3 OK: seek 后立即播放正常")

win.close()
print("\nALL OK")
