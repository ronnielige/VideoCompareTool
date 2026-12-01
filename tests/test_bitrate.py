# -*- coding: utf-8 -*-
"""实时码率回归: demux 取 packet.size, 按 PTS 窗口算 kbps。"""
import os
import sys
import time
import tempfile
import threading

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import av
import numpy as np

import video_compare as vc
from PySide6.QtWidgets import QApplication

app = QApplication.instance() or QApplication([])
TMP = tempfile.mkdtemp(prefix="vc_test_bitrate_")


def mk_video(path, n=75, size=(320, 180), rate=25):
    ctn = av.open(path, "w")
    st = ctn.add_stream("h264", rate=rate)
    st.width, st.height = size
    st.pix_fmt = "yuv420p"
    rng = np.random.default_rng(42)
    for _ in range(n):
        img = rng.integers(0, 255, (size[1], size[0], 3), dtype=np.uint8)
        for pk in st.encode(av.VideoFrame.from_ndarray(img, format="rgb24")):
            ctn.mux(pk)
    for pk in st.encode():
        ctn.mux(pk)
    ctn.close()


VID = os.path.join(TMP, "v.mp4")
mk_video(VID)
file_kbps = os.path.getsize(VID) * 8 / 3.0 / 1000.0

# ---- 1. measured_bitrate: 按 PTS 窗口统计, 与文件平均码率接近 ----
meta = vc.open_video_meta(VID)
frames, lock = [], threading.Lock()
src = vc.VideoSource(0, meta, frames, lock)
src.request_play(0.0)
displayed = None
t0 = time.time()
while time.time() - t0 < 12:
    with lock:
        if frames:
            displayed = frames.pop(0)[0]   # 模拟 UI 消费帧
    if displayed is not None:
        br = src.measured_bitrate(displayed)
        if br is not None:
            break
    time.sleep(0.02)
assert br is not None, "未统计到码率"
assert br > 0, "码率应为正数"
# 随机噪声视频近似 CBR, 实测应落在文件平均码率的 ±40% 内
assert abs(br - file_kbps) / file_kbps < 0.4, \
    "码率 %.0f 偏离文件平均 %.0f 过多" % (br, file_kbps)
print("1. 码率统计 OK: %d kbps (文件平均 %.0f kbps)" % (br, file_kbps))

# ---- 2. 样本不足/无播放头时返回 None ----
assert src.measured_bitrate(None) is None, "无播放头应返回 None"
empty = vc.VideoSource(1, meta, [], threading.Lock())
assert empty.measured_bitrate(1.0) is None, "无样本应返回 None"
print("2. 样本不足返回 None OK")

# ---- 3. seek 清空窗口, 避免残留旧数据混入新位置统计 ----
with src._bitrate_lock:
    assert len(src._bitrate_log) > 0
src.request_seek(1.5)
with src._bitrate_lock:
    assert len(src._bitrate_log) == 0, "seek 应清空码率窗口"
print("3. seek 清空窗口 OK")
src.stop()

# ---- 4. 窗口只统计播放头之前 1 秒, 不含超前预解码帧 ----
src2 = vc.VideoSource(2, meta, [], threading.Lock())
src2._note_packets([(0.0, 1000), (0.5, 2000), (0.9, 3000), (1.1, 9000)], 1.1)
b = src2.measured_bitrate(1.0)   # 窗口 [0, 1.0], 不含 1.1 的 9000
assert b is not None and b < 9000 * 8 / 1000, \
    "超前帧不应计入窗口, 得到 %s" % b
# 精确值: (1000+2000+3000)*8 / 0.9 / 1000 = 53
assert b == 53, "窗口算法应给出 53 kbps, 实际 %s" % b
print("4. 1s PTS 窗口正确 (超前帧不计入) OK")
src2.stop()

# ---- 5. B 帧 PTS 乱序入队也能正确过滤 ----
src3 = vc.VideoSource(3, meta, [], threading.Lock())
src3._note_packets([(1.0, 1000), (0.8, 1000), (1.2, 1000), (0.6, 1000)], 1.2)
b3 = src3.measured_bitrate(1.0)  # 窗口 [0, 1.0]: 0.6/0.8/1.0 三条
assert b3 is not None and b3 == int(3000 * 8 / 0.4 / 1000 + 0.5), \
    "乱序 PTS 过滤错误: %s" % b3
print("5. B 帧乱序 PTS 过滤 OK")

# ---- 6. VideoPane.measured_bitrate 无源安全返回 None ----
pane = vc.VideoPane(0, vc.ViewState(), lambda d: None, None)
assert pane.measured_bitrate() is None
print("6. 无源分屏安全 OK")

# ---- 7. 码率按视频时间整秒缓存: 同秒返回缓存, 跨秒重算, seek 清空 ----
src4 = vc.VideoSource(4, {'duration': 10.0, 'start_time': 0.0}, [], threading.Lock())
pk = []
for sec in range(4):
    for k in range(10):
        pk.append((sec + k * 0.1, 1000 * (2 ** sec)))
src4._note_packets(pk, 3.9)
b1 = src4.measured_bitrate(2.0)
assert b1 is not None
src4._note_packets([(2.5, 500000)], 2.5)   # 若真重算, 结果必变
b2 = src4.measured_bitrate(2.5)
assert b2 == b1, "同一秒内应返回缓存值, 不重复计算"
b3 = src4.measured_bitrate(3.0)
assert b3 is not None and b3 != b1, "跨秒应重新统计"
assert src4.measured_bitrate(3.5) == b3, "跨秒后同秒内仍走缓存"
src4.request_seek(1.0)
assert src4._br_bucket == -1 and src4._br_cache is None, "seek 应清空缓存"
src4.stop()
print("7. 每秒节流缓存 OK (同秒缓存/跨秒重算/seek 清空)")

print("ALL PASS")
