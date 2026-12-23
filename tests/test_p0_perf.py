# -*- coding: utf-8 -*-
"""P0 性能优化回归: 32 位 BGRA 帧输出 + 多路自适应解码线程数。"""
import os
import sys
import tempfile
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import av
import numpy as np

import video_compare as vc
from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QColor


def mk_video(path, rgb, n=8, size=(320, 180)):
    ctn = av.open(path, "w")
    st = ctn.add_stream("h264", rate=25)
    st.width, st.height = size
    st.pix_fmt = "yuv420p"
    img = np.zeros((size[1], size[0], 3), np.uint8)
    img[:, :] = rgb
    fr = av.VideoFrame.from_ndarray(img, format="rgb24")
    for _ in range(n):
        for pk in st.encode(fr):
            ctn.mux(pk)
    for pk in st.encode():
        ctn.mux(pk)
    ctn.close()


def main():
    cpu = os.cpu_count() or 8
    # 1. 自适应线程数: 单路上限 8, 多路按核数均摊, 总线程不超过核数
    one = vc.decode_threads_for_panes(1)
    assert one == min(8, cpu), one
    for n in range(1, 10):
        t = vc.decode_threads_for_panes(n)
        assert t >= 1, (n, t)
        if n <= cpu:
            assert t * n <= cpu, "分屏 %d 时总线程 %d 超过核数 %d" % (n, t * n, cpu)
    t9 = vc.decode_threads_for_panes(9)
    if cpu >= 20:
        assert t9 == 2, t9
    print("1. 自适应线程: 1路=%d, 9路=%d (CPU=%d) OK" % (one, t9, cpu))

    # 2. 帧格式: 视频解码输出 BGRA 4 通道 + ensure_pixmap 像素/缓存正确
    tmpdir = tempfile.mkdtemp(prefix="vc_test_p0_")
    vids = []
    for i, c in enumerate([(200, 40, 40), (40, 200, 40), (40, 40, 200)]):
        p = os.path.join(tmpdir, "clip%d.mp4" % i)
        mk_video(p, c)
        vids.append(p)

    app = QApplication.instance() or QApplication(sys.argv)
    win = vc.CompareWindow()
    win._hw_mode = None
    win.resize(1200, 760)
    win.add_paths(vids, rebuild=False)   # 不自建默认两路, 一次性按 3 路新建
    win._batch_loading = True
    for w in win.videos:
        w.checkbox.setChecked(False)
    for w in win.videos[:3]:
        w.checkbox.setChecked(True)
    win._batch_loading = False
    win.rebuild_panes()
    try:
        t0 = time.time()
        while time.time() - t0 < 10:
            app.processEvents()
            if all(p._disp is not None for p in win.panes):
                break
            time.sleep(0.02)
        assert all(p._disp is not None for p in win.panes), "三路首帧未全部显示"
        exp_t = vc.decode_threads_for_panes(3)
        for p in win.panes:
            pts, arr = p._disp
            assert arr.ndim == 3 and arr.shape[2] == 4, \
                "帧应为 BGRA 4 通道, 实际 %s" % (arr.shape,)
            assert arr.shape[:2] == (180, 320), arr.shape
            assert p.source._threads == exp_t, \
                "每路解码线程 %s 应为 %s" % (p.source._threads, exp_t)
    finally:
        win.close()
        win.deleteLater()

    # 3. 人工 BGRA 帧 -> QPixmap 像素颜色不串道 (B=10,G=20,R=30)
    arr = np.zeros((8, 8, 4), np.uint8)
    arr[:, :, 0] = 10
    arr[:, :, 1] = 20
    arr[:, :, 2] = 30
    arr[:, :, 3] = 255
    pane = vc.VideoPane(0, vc.ViewState(), lambda d: None)
    pane._disp = (0.0, arr)
    pm = pane.ensure_pixmap()
    assert pm.width() == 8 and pm.height() == 8
    c = pm.toImage().pixelColor(0, 0)
    assert (c.red(), c.green(), c.blue()) == (30, 20, 10), \
        "BGRA->RGB32 通道错位: %s" % ((c.red(), c.green(), c.blue()),)
    assert pane.ensure_pixmap() is pm, "同 pts 应复用缓存 QPixmap"
    pane.deleteLater()
    print("2. 帧格式 BGRA 4 通道 + 像素通道正确 + QPixmap 缓存 OK")

    import shutil
    shutil.rmtree(tmpdir, ignore_errors=True)
    print("ALL PASS")


if __name__ == "__main__":
    main()
