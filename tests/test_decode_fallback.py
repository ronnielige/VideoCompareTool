# -*- coding: utf-8 -*-
"""解码线程异常兜底 + 播放命令重启 回归验证。

场景1: 硬解开成功但解码抛异常(如后端不支持该编码) -> 应自动回退软解重开,
       分屏正常显示画面 (修复前: 线程死亡, 分屏永久黑屏无提示)。
场景2: 软解也持续失败 -> 分屏显示"解码失败"错误提示, 栅栏不卡死
       (修复前: 永久黑屏 + barrier 卡住)。
场景3: 播放中收到新 play 命令(入/出点循环回绕竞态) -> 解码线程必须重新
       定位到新起点 (修复前: 命令被 continue 吞掉, 从旧位置继续解码)。
"""
import os, sys, time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

import atexit
import shutil
import tempfile

import numpy as np
import av
import video_compare as vc
from PySide6.QtWidgets import QApplication

# 测试素材放系统临时目录: Windows 下解码器会持有文件句柄,
# 放在项目目录里删不掉, 会把仓库越跑越脏
MEDIA = tempfile.mkdtemp(prefix="vc_test_decode_")
atexit.register(shutil.rmtree, MEDIA, True)


def mk_video(name, color, n=120, fps=30):
    path = os.path.join(MEDIA, name)
    if os.path.exists(path):
        return path
    ctn = av.open(path, "w")
    st = ctn.add_stream("libx264", rate=fps)
    st.width, st.height = 320, 240
    st.pix_fmt = "yuv420p"
    for i in range(n):
        arr = np.full((240, 320, 3), color, dtype=np.uint8)
        fr = st.encode(av.VideoFrame.from_ndarray(arr, format="rgb24"))
        for pkt in fr:
            ctn.mux(pkt)
    for pkt in st.encode(None):
        ctn.mux(pkt)
    ctn.close()
    return path


VIDS = [mk_video("v%d.mp4" % i, (c, 60, 180)) for i, c in enumerate((20, 90))]
app = QApplication.instance() or QApplication(sys.argv)

orig_decode_at = vc.VideoSource._decode_at
calls = {}

print("== 场景1: 硬解解码失败 -> 自动回退软解 ==")
win = vc.CompareWindow()
win._hw_mode = "cuda"      # 让解码线程先走硬解, hw_used 非 None


def raise_once_decode_at(self, ctn, st, tb, t):
    calls[self.idx] = calls.get(self.idx, 0) + 1
    if self.idx == 1 and calls[self.idx] == 1:
        raise RuntimeError("Hardware does not support this codec")
    return orig_decode_at(self, ctn, st, tb, t)


vc.VideoSource._decode_at = raise_once_decode_at
win.add_paths(VIDS, rebuild=False)
win._batch_loading = True
for w in win.videos:
    w.checkbox.setChecked(True)
win._batch_loading = False
win.rebuild_panes()

t0 = time.time()
while time.time() - t0 < 10:
    app.processEvents()
    if win._barrier_pending is None:
        break
    time.sleep(0.01)
for i, p in enumerate(win.panes):
    print("  pane%d: status=%r disp=%s" % (i, p._status, p._disp[0] if p._disp else None))
assert win._barrier_pending is None, "栅栏未完成"
assert win.panes[0]._disp is not None and win.panes[1]._disp is not None, \
    "硬解失败回退软解后 pane1 应显示画面"
assert calls.get(1, 0) >= 2, "应至少重试一次 (首次抛错 + 软解重试)"
print("  PASS: 解码失败自动回退软解, 分屏正常显示\n")

print("== 场景2: 软解也持续失败 -> 显示错误提示 ==")


def always_raise_decode_at(self, ctn, st, tb, t):
    raise RuntimeError("disk corrupted")


vc.VideoSource._decode_at = always_raise_decode_at
win2 = vc.CompareWindow()
win2.add_paths(VIDS, rebuild=False)
win2._batch_loading = True
for w in win2.videos:
    w.checkbox.setChecked(True)
win2._batch_loading = False
win2.rebuild_panes()
t0 = time.time()
while time.time() - t0 < 10:
    app.processEvents()
    if win2._barrier_pending is None:
        break
    time.sleep(0.01)
errs = [i for i, p in enumerate(win2.panes) if p._status == "error"]
print("  barrier:", win2._barrier_pending, "error 分屏:", errs)
assert win2._barrier_pending is None, "栅栏应完成(错误路也要解除阻塞)"
assert len(errs) == 2, "持续失败的两路应显示错误提示而非静默黑屏"
for i in errs:
    assert "解码失败" in win2.panes[i]._err, "错误文案应包含解码失败: %r" % win2.panes[i]._err
print("  PASS: 持续失败显示错误提示, 栅栏正常完成\n")

vc.VideoSource._decode_at = orig_decode_at

print("== 场景3: 播放中收到新 play 命令 -> 重新定位新起点 ==")
win3 = vc.CompareWindow()
win3.add_paths(VIDS[:1], rebuild=True)
t0 = time.time()
while time.time() - t0 < 10:
    app.processEvents()
    if win3._barrier_pending is None:
        break
    time.sleep(0.01)
assert win3.panes[0]._disp is not None, "初始帧未显示"
win3.play()
t0 = time.time()
while time.time() - t0 < 5:
    app.processEvents()
    time.sleep(0.01)
    dp = win3.panes[0].source.decoded_pts()
    if dp is not None and dp > 1.2:
        break
dp_before = win3.panes[0].source.decoded_pts()
assert dp_before is not None and dp_before > 1.0, \
    "前置条件失败: 解码应已推进到 1.2s 之后 (当前 %s)" % dp_before

# 模拟循环回绕竞态: UI 在同一事件轮次 pause->play, 但线程仍在旧 _play_from
# 内 (mode 一直是 playing, 新 play 命令由运行中的 _play_from 处理)
win3.pause()
win3._clock_t = 0.0
win3.play()
t0 = time.time()
ok = False
while time.time() - t0 < 5:
    app.processEvents()
    time.sleep(0.01)
    dp = win3.panes[0].source.decoded_pts()
    if dp is not None and dp < 0.5:
        ok = True
        break
dp_after = win3.panes[0].source.decoded_pts()
print("  回绕前 decoded=%.3f, 回绕后 decoded=%s" % (dp_before, dp_after))
assert ok, "回绕后解码必须回到新起点(入点)附近, 而不是从旧位置继续 (%s)" % dp_after
disp = None
t0 = time.time()
while time.time() - t0 < 3:
    app.processEvents()
    time.sleep(0.01)
    disp = win3.panes[0].displayed_pts()
    if disp is not None and disp < 1.0:
        break
assert disp is not None and disp < 1.0, "回绕后显示帧应回到入点附近 (当前 %s)" % disp
win3.pause()
print("  PASS: 新 play 命令触发重新定位, 解码回到入点\n")

print("ALL PASS")
