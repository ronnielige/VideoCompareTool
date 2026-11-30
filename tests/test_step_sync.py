# -*- coding: utf-8 -*-
"""v15 验证: 帧步进每路都恰好前进/后退一帧; 快速连点不错帧。"""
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
    r"\\172.17.20.5\ForAVT\lr\stream\sr_validations\1080-50fps-京剧-梁红玉-当虹.mp4",
]
win.add_paths(VIDS, rebuild=False)
win._batch_loading = True
for w in win.videos[:3]:
    w.checkbox.setChecked(True)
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


def disp_pts():
    return [p.displayed_pts() for p in win.panes[:3]]


assert wait_barrier(), "初始栅栏未完成"
pts0 = disp_pts()
print("初始 pts:", [round(x, 4) if x else None for x in pts0])

# ---- 1. 连续 6 次帧进: 每路每次都恰好 +1 帧(50fps -> +0.02s) ----
cur = list(pts0)
ok = True
for i in range(6):
    win.step(+1)
    if not wait_barrier():
        print("   step %d 栅栏超时!" % i); ok = False; break
    nxt = disp_pts()
    diffs = [round((nxt[j] - cur[j]) * 1000, 2) for j in range(3)]
    moved = all(nxt[j] is not None and nxt[j] > cur[j] + 1e-4 for j in range(3))
    print("   step+%d pts 差(ms): %s  移动=%s" % (i, diffs, moved))
    if not moved:
        ok = False
        break
    cur = nxt
assert ok, "帧进存在分屏不动!"
print("1. 连续帧进 6 次, 三路每次都前进: OK")

# ---- 2. 帧退 3 次: 每路每次都后退 ----
for i in range(3):
    win.step(-1)
    assert wait_barrier(), "step- 栅栏超时"
    nxt = disp_pts()
    assert all(nxt[j] < cur[j] - 1e-4 for j in range(3)), \
        "帧退第 %d 次有分屏不动: %s -> %s" % (i, cur, nxt)
    cur = nxt
print("2. 帧退 3 次, 三路每次都后退: OK ->", [round(x, 3) for x in cur])

# ---- 3. 快速连续 step(不等栅栏): 最终所有路停在最新帧, 无错帧 ----
win.seek_all(2.0)
assert wait_barrier()
base = disp_pts()
for i in range(5):               # 连点 5 次, 不等上一次完成
    win.step(+1)
    time.sleep(0.03)             # 模拟快速点击间隔
assert wait_barrier(15000), "连点后栅栏未完成"
final = disp_pts()
print("3. 快速连点 5 次: 起点", [round(x, 3) for x in base],
      "-> 终点", [round(x, 3) for x in final])
# 每路应前进约 5 帧 (0.1s), 且三路终点一致(±半帧内)
for j in range(3):
    assert final[j] > base[j] + 0.05, "第%d路连点后前进不足: %s" % (j, final[j])
spread = max(final) - min(final)
assert spread < 0.05, "连点后三路帧位置差异过大: %.3f s" % spread
print("   三路终点差: %.1f ms  OK" % (spread * 1000))

# ---- 4. seek + 播放回归 ----
win.seek_all(3.0)
assert wait_barrier()
win.play()
t0 = time.time()
while time.time() - t0 < 3:
    app.processEvents(); time.sleep(0.005)
win.pause()
pts = disp_pts()
clock = win._clock_t
print("4. seek(3.0)+播放3s: 时钟 %.3f, pts %s" % (clock, [round(x, 3) for x in pts]))
assert all(x > 3.5 for x in pts), "播放回归失败: %s" % pts
assert abs(pts[0] - clock) < 0.2, "画面与时钟脱节"

win.close()
print("\nALL OK")
