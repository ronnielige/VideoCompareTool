# -*- coding: utf-8 -*-
"""v22.3 验证: TS/MP4 混合容器起始时间戳归一化 (src.ts start=2.4s + 两个 MP4)。

主时钟按归一化时间(原始 PTS - start_time)驱动:
1. 三路 meta 的 start_time 正确 (ts=2.4, mp4=0)
2. seek(0) 后三路都立即出画, 归一化 pts ≈ 0 (半帧容差)
3. seek(3.0)+播放 3s 后三路显示 pts 基本一致 (<100ms)
"""
import os, sys, time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

import video_compare as vc
from PySide6.QtWidgets import QApplication

app = QApplication(sys.argv)

BASE = r"\\172.17.20.5\ForAVT\lr\stream\sr_validations"
VIDS = [
    BASE + r"\V1-0115_A038C0018_231010_KM63-src.ts",
    BASE + r"\V1-0115_A038C0018_231010_KM63_Topaz_rhea.mp4",
    BASE + r"\V1-0115_A038C0018_231010_KM63_round3_sr_v2.mp4",
]
for v in VIDS:
    assert os.path.isfile(v), "缺少测试视频: " + v

# ---- 1. start_time 探测 ----
metas = [vc.open_video_meta(v) for v in VIDS]
sts = [m["start_time"] for m in metas]
print("1. start_time:", [round(s, 3) for s in sts])
assert abs(sts[0] - 2.4) < 0.05, "TS 起始时间应为 2.4s: %s" % sts[0]
assert sts[1] == 0.0 and sts[2] == 0.0, "MP4 起始时间应为 0: %s" % sts

# ---- 2. 三分屏 seek(0) 全部立即出画 ----
win = vc.CompareWindow()
win.add_paths(VIDS, rebuild=False)
for w in win.videos:
    w.checkbox.setChecked(True)
win.rebuild_panes()
assert len(win.panes) == 3

t0 = time.time()
while time.time() - t0 < 20:
    app.processEvents()
    if win._barrier_pending is None and all(p._disp for p in win.panes):
        break
    time.sleep(0.01)
pts0 = [p._disp[0] for p in win.panes]
print("2. seek(0) 后 pts:", [round(x, 3) for x in pts0])
half = 1 / 50.0 * 0.5
for x in pts0:
    assert abs(x) <= half + 1e-3, "归一化后首帧 pts 应≈0: %s" % x

# ---- 3. seek(3.0) + 播放 3s: 三路同步 ----
win.seek_all(3.0)
t0 = time.time()
while time.time() - t0 < 20:
    app.processEvents()
    if win._barrier_pending is None:
        break
    time.sleep(0.01)
win.play()
deadline = time.time() + 15
while time.time() < deadline:
    app.processEvents()
    if win._clock_t >= 5.5:
        break
    time.sleep(0.02)
win.pause()
app.processEvents()
disp = [p.displayed_pts() for p in win.panes]
print("3. 播放到 %.2fs 后各路 pts: %s" % (win._clock_t, [round(x, 3) for x in disp]))
assert all(x is not None for x in disp), "有分屏没有画面"
spread = max(disp) - min(disp)
print("   三路 pts 极差: %.1f ms" % (spread * 1000))
assert spread < 0.1, "三路不同步: 极差 %.1f ms" % (spread * 1000)

win.close()
print("\nALL OK")
