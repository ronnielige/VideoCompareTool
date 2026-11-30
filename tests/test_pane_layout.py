# -*- coding: utf-8 -*-
"""分屏可见性回归: 勾选 N 个视频, 必须出现 N 个可见且已布局的分屏。

背景: v22.16 的缩进回归把 addWidget 掉到 for 循环外, 只有最后一个分屏
进了布局, 其余分屏不可见(纯黑无标题无提示), 表现为"多选只有最后一个视频
有画面"。此测试直接断言 isVisible() 与几何尺寸, 可捕获该类回归。
"""
import os
import sys
import tempfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import av
import numpy as np

import video_compare as vc
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QTimer


def mk_video(path, rgb, n=10, size=(320, 180)):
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


def make_win(vids, n_check):
    win = vc.CompareWindow()
    win._hw_mode = None
    win.resize(1000, 700)
    win.add_paths(vids)
    win._batch_loading = True
    for w in win.videos:
        w.checkbox.setChecked(False)
    for w in win.videos[:n_check]:
        w.checkbox.setChecked(True)
    win._batch_loading = False
    win.rebuild_panes()
    return win


def main():
    # 测试素材放系统临时目录: Windows 下解码器会持有文件句柄,
    # 放在项目目录里删不掉, 会把仓库越跑越脏
    tmpdir = tempfile.mkdtemp(prefix="vc_test_lay_")
    vids = []
    for i, c in enumerate([(200, 40, 40), (40, 200, 40), (40, 40, 200),
                           (200, 200, 40)]):
        p = os.path.join(tmpdir, "clip%d.mp4" % i)
        mk_video(p, c)
        vids.append(p)

    app = QApplication.instance() or QApplication(sys.argv)

    # 场景1: 勾选 2/3/4 个 -> 每个都必须是可见、已布局的分屏
    for n_check in (2, 3, 4):
        win = make_win(vids, n_check)
        win.show()
        app.processEvents()
        QTimer.singleShot(400, app.processEvents)
        app.processEvents()
        panes = win.panes
        assert len(panes) == n_check, \
            "勾选 %d 个应创建 %d 个分屏 (实际 %d)" % (n_check, n_check, len(panes))
        geos = set()
        for p in panes:
            g = p.geometry().getRect()
            assert p.isVisible(), \
                "分屏%d 勾选了却不可见 (geom=%s) —— addWidget 缩进回归!" % (p.idx, g)
            assert g[2] > 150 and g[3] > 100, \
                "分屏%d 尺寸异常 %s (未进入布局)" % (p.idx, g)
            geos.add((g[0], g[1]))
        assert len(geos) == n_check, \
            "分屏位置重叠: %s" % sorted(geos)
        print("勾选 %d 个: %d 个分屏全部可见且布局正确" % (n_check, n_check))
        win.close()
        win.deleteLater()

    # 场景2: 分割(AB)模式下分屏隐藏、合成视图可见 (修复不能破坏分割模式)
    win = make_win(vids, 2)
    win.show()
    app.processEvents()
    win._toggle_split_mode()
    app.processEvents()
    assert win._split_mode, "未能进入分割模式"
    assert all(not p.isVisible() for p in win.panes), "分割模式下分屏应隐藏"
    assert win._wipe_pane is not None and win._wipe_pane.isVisible(), \
        "分割模式下合成视图必须可见"
    print("分割模式: 分屏隐藏 + 合成视图可见 正常")

    import shutil
    shutil.rmtree(tmpdir, ignore_errors=True)
    print("全部通过")


if __name__ == "__main__":
    main()
