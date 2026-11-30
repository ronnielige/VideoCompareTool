# -*- coding: utf-8 -*-
"""看门狗回归: 解码线程静默死亡时分屏不再永久黑屏。

场景1: pane0 的首个解码线程启动后立即死亡(不发 error/帧) ——
       看门狗 2s 内发现, 自动重建解码源, 分屏最终显示画面。
场景2: 分屏 ready 无帧时 paintEvent 必须画"正在解码"提示(不留纯黑)。
"""
import os
import sys
import tempfile
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import video_compare as vc
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QTimer


def mk_video(path, rgb, n=30, size=(64, 48)):
    import av
    import numpy as np
    ctn = av.open(path, "w")
    st = ctn.add_stream("h264", rate=25)
    st.width, st.height = size
    st.pix_fmt = "yuv420p"
    img = np.zeros((size[1], size[0], 3), np.uint8)
    img[:, :] = rgb
    frame = av.VideoFrame.from_ndarray(img, format="rgb24")
    for _ in range(n):
        for pk in st.encode(frame):
            ctn.mux(pk)
    for pk in st.encode():
        ctn.mux(pk)
    ctn.close()


def main():
    # 测试素材放系统临时目录: Windows 下解码器会持有文件句柄,
    # 放在项目目录里删不掉, 会把仓库越跑越脏
    tmpdir = tempfile.mkdtemp(prefix="vc_test_wd_")
    vids = []
    for i, c in enumerate([(200, 40, 40), (40, 200, 40), (40, 40, 200)]):
        p = os.path.join(tmpdir, "clip%d.mp4" % i)
        mk_video(p, c)
        vids.append(p)

    app = QApplication.instance() or QApplication(sys.argv)
    win = vc.CompareWindow()
    win._hw_mode = None   # 软解
    win.add_paths(vids)
    win._batch_loading = True
    for w in win.videos:
        w.checkbox.setChecked(True)
    win._batch_loading = False
    win.rebuild_panes()

    # 场景1: 只让"第一轮"的 pane0 解码线程静默死亡; 看门狗重建后恢复正常
    orig_run = vc.VideoSource._run
    state = {"first": True}

    def dying_run(self):
        if state["first"] and self.idx == 0:
            state["first"] = False
            return   # 线程立即退出, 不发 error 也不发帧
        return orig_run(self)

    vc.VideoSource._run = dying_run
    win.rebuild_panes()   # 重新加载: pane0 拿到"会死"的线程
    vc.VideoSource._run = orig_run   # 看门狗重建出的源用正常 _run

    def check():
        try:
            p0 = win.panes[0]
            assert p0._disp is not None, "看门狗自愈后 pane0 必须显示画面"
            assert p0._load_retries >= 1, \
                "pane0 应记录过自动重试 (实际 %s)" % p0._load_retries
            print("场景1 通过: pane0 自愈显示画面, retries=%d" % p0._load_retries)
        finally:
            app.quit()

    QTimer.singleShot(9000, check)
    win.show()
    app.exec()

    # 场景2: ready 无帧的 pane 渲染必须包含文字提示而非纯黑
    win2 = vc.CompareWindow()
    win2._hw_mode = None
    win2.add_paths(vids)
    win2._batch_loading = True
    for w in win2.videos:
        w.checkbox.setChecked(True)
    win2._batch_loading = False
    win2.rebuild_panes()
    # 强行清空 pane1 的帧: 模拟"一直没解出第一帧"
    p1 = win2.panes[1]
    with p1._frames_lock:
        del p1._frames[:]
    p1._disp = None
    pm = p1.grab()
    img = pm.toImage()
    w_, h_ = img.width(), img.height()
    bright = sum(1 for yy in range(0, h_, 4) for xx in range(0, w_, 4)
                 if img.pixelColor(xx, yy).red() > 80)
    assert bright > 10, "ready 无帧的分屏必须显示'正在解码'文字 (纯黑像素过多)"
    print("场景2 通过: 无帧分屏显示文字提示 (亮像素=%d)" % bright)

    import shutil
    shutil.rmtree(tmpdir, ignore_errors=True)
    print("全部通过")


if __name__ == "__main__":
    main()
