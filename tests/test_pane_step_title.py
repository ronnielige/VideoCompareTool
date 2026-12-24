# -*- coding: utf-8 -*-
"""单分屏帧进/帧退按钮 + 标题编码/码率 验证 (纯合成视频, 不依赖网络)。"""
import os
import shutil
import sys
import tempfile
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import av
import numpy as np

import video_compare as vc
from PySide6.QtCore import QEvent, QPointF, QSettings, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication

TMP = tempfile.mkdtemp(prefix="vc_step_title_")
QSettings.setDefaultFormat(QSettings.Format.IniFormat)
QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope,
                  os.path.join(TMP, "settings"))


def make_video(path, rgb, n=50, fps=25, size=(320, 180)):
    ctn = av.open(path, "w")
    st = ctn.add_stream("h264", rate=fps)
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


def pump(app, cond, timeout):
    t0 = time.time()
    while time.time() - t0 < timeout:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.005)
    return False


def click(app, widget, pos, button=Qt.LeftButton):
    app.sendEvent(widget, QMouseEvent(QEvent.MouseButtonPress, pos, button,
                                      button, Qt.NoModifier))
    app.sendEvent(widget, QMouseEvent(QEvent.MouseButtonRelease, pos, button,
                                      Qt.NoButton, Qt.NoModifier))


def wait_seek(app, win, timeout=5.0):
    return pump(app, lambda: win._barrier_pending is None, timeout)


def main():
    app = QApplication.instance() or QApplication(sys.argv)
    p0_path = os.path.join(TMP, "a.mp4")
    p1_path = os.path.join(TMP, "b.mp4")
    make_video(p0_path, (200, 30, 30))
    make_video(p1_path, (30, 30, 200))

    # ---- 1. 元数据: 编码格式 + 文件码率 + 标题文案 ----
    m0 = vc.open_video_meta(p0_path)
    assert m0["codec"] == "H264", m0.get("codec")
    assert m0["bitrate"] and m0["bitrate"] > 0, m0.get("bitrate")
    title = vc.meta_title_info(m0)
    assert "320x180" in title and "H264" in title, title
    assert ("kbps" in title or "Mbps" in title), title
    assert vc.fmt_bitrate(1500) == "1.5 Mbps"
    assert vc.fmt_bitrate(1000) == "1 Mbps"
    assert vc.fmt_bitrate(800) == "800 kbps"
    assert vc.fmt_bitrate(None) == ""
    print("1. 元数据编码/码率与标题文案 OK:", title)

    # ---- 2. 帮助与 README 说明 ----
    for kw in ["单分屏", "编码格式", "文件平均码率", "只让<b>该分屏</b>"]:
        assert kw in vc._HELP_HTML, "帮助缺关键词: " + kw
    assert vc.APP_VERSION == "1.0.0.4", vc.APP_VERSION
    print("2. 帮助说明与版本 OK")

    win = vc.CompareWindow()
    win._hw_mode = None
    win.resize(1100, 680)
    win.add_paths([p0_path, p1_path], rebuild=False)
    win._batch_loading = True
    for w in win.videos:
        w.checkbox.setChecked(True)
    win._batch_loading = False
    win.rebuild_panes()
    win.show()
    assert pump(app, lambda: win._barrier_pending is None
                and len(win.panes) == 2
                and all(p._disp is not None for p in win.panes), 15), "初始加载超时"
    pa, pb = win.panes
    assert pa.meta["codec"] == "H264" and pa.meta["bitrate"]

    # ---- 3. 分屏内按钮: 位置/命中/悬停提示/绘制 ----
    r_prev = pa.step_btn_rect(-1)
    r_next = pa.step_btn_rect(+1)
    assert not r_prev.isEmpty() and not r_next.isEmpty()
    assert r_prev.right() < pa.width() and r_next.right() < pa.width() - 4
    assert pa._step_btn_hit(QPointF(r_prev.center())) == -1
    assert pa._step_btn_hit(QPointF(r_next.center())) == 1
    assert pa._step_btn_hit(QPointF(20, 60)) is None
    pa._hover_title_tooltip(QPointF(r_prev.center()))
    assert "后退" in pa.toolTip(), pa.toolTip()
    pa._hover_title_tooltip(QPointF(r_next.center()))
    assert "前进" in pa.toolTip(), pa.toolTip()
    pa._hover_title_tooltip(QPointF(pa.width() / 2, pa.height() / 2))
    assert pa.toolTip() == "", pa.toolTip()

    # 鼠标移到帧进按钮 -> 高亮状态, 离开恢复
    app.sendEvent(pa, QMouseEvent(QEvent.MouseMove, QPointF(r_next.center()),
                                  Qt.NoButton, Qt.NoButton, Qt.NoModifier))
    app.processEvents()
    assert pa._step_hover == 1, pa._step_hover
    app.sendEvent(pa, QMouseEvent(QEvent.MouseMove, QPointF(20, 60),
                                  Qt.NoButton, Qt.NoButton, Qt.NoModifier))
    app.processEvents()
    assert pa._step_hover == 0, pa._step_hover

    img = pa.grab().toImage()
    bright = 0
    for yy in range(r_next.top(), r_next.bottom() + 1):
        for xx in range(r_next.left(), r_next.right() + 1):
            c = img.pixelColor(xx, yy)
            if c.red() > 170 and c.green() > 170 and c.blue() > 170:
                bright += 1
    assert bright > 5, "帧进按钮图标未绘制 (bright=%d)" % bright
    print("3. 分屏内按钮位置/命中/悬停提示/绘制 OK")

    # ---- 4. 点击分屏帧进按钮: 只该分屏前进一帧, 其余分屏不动 ----
    a0, b1 = pa.displayed_pts(), pb.displayed_pts()
    fit_before = win.vs.fit
    click(app, pa, QPointF(r_next.center()))
    assert wait_seek(app, win), "单分屏帧进超时"
    assert pump(app, lambda: pa.displayed_pts() != a0, 2), "分屏画面未前进"
    a1 = pa.displayed_pts()
    assert abs((a1 - a0) - 1.0 / 25) < 1e-3, (a0, a1)
    assert pb.displayed_pts() == b1, (b1, pb.displayed_pts())
    assert win.vs.fit == fit_before, "点击按钮不应改变缩放/平移"
    print("4. 点击帧进仅本屏 +1 帧 (%.3f -> %.3f), 另一屏保持 %.3f OK" % (a0, a1, b1))

    # ---- 5. 点击帧退: 只该分屏后退一帧 ----
    click(app, pa, QPointF(r_prev.center()))
    assert wait_seek(app, win), "单分屏帧退超时"
    assert pump(app, lambda: pa.displayed_pts() != a1, 2), "分屏画面未后退"
    a2 = pa.displayed_pts()
    assert a2 < a1 and abs((a1 - a2) - 1.0 / 25) < 1e-3, (a1, a2)
    assert pb.displayed_pts() == b1, "帧退影响到另一分屏: %s -> %s" % (b1, pb.displayed_pts())
    print("5. 点击帧退仅本屏 -1 帧 OK")

    # ---- 6. 连续快速点击帧进 3 次: 不丢步, 另一屏不动 ----
    rb = pb.step_btn_rect(+1)
    b_start = pb.displayed_pts()
    for _ in range(3):
        click(app, pb, QPointF(rb.center()))
        time.sleep(0.02)
    assert wait_seek(app, win, 6), "连点单屏帧进超时"
    assert pump(app, lambda: pb.displayed_pts() >= b_start + 3.0 / 25 - 1e-3, 2), \
        "连点 3 次未前进 3 帧: %s -> %s" % (b_start, pb.displayed_pts())
    assert pa.displayed_pts() == a2, "连点影响另一分屏"
    print("6. 单屏连续 3 次帧进不丢步 (%s -> %s), 另一屏不动 OK"
          % (round(b_start, 3), round(pb.displayed_pts(), 3)))

    # ---- 7. 播放中按钮隐藏, 暂停后恢复显示 ----
    win.play()
    app.processEvents()
    assert pa._step_btn_rects() is None, "播放中不应显示单屏步进按钮"
    assert pb._step_btn_rects() is None
    win.pause()
    app.processEvents()
    assert pa._step_btn_rects() is not None, "暂停后应显示单屏步进按钮"
    print("7. 播放中单屏按钮隐藏 / 暂停后显示 OK")

    # ---- 8. 全局步进仍对全部分屏生效 ----
    g0 = pa.displayed_pts()
    g1 = pb.displayed_pts()
    win.step(+1)
    assert wait_seek(app, win), "全局帧进超时"
    assert pump(app, lambda: pa.displayed_pts() > g0 and pb.displayed_pts() > g1, 2), \
        "全局帧进未同时推进: %s->%s, %s->%s" % (
            g0, pa.displayed_pts(), g1, pb.displayed_pts())
    print("8. 全局帧进仍同时推进所有分屏 OK")

    # ---- 9. AB 分割模式标题绘制 (含编码/码率) 不报错 ----
    win._split_mode = True
    win.rebuild_panes()
    assert pump(app, lambda: win._barrier_pending is None
                and win._wipe_pane is not None, 15), "AB 模式加载超时"
    pm = win._wipe_pane.grab()
    assert not pm.isNull() and pm.width() > 0
    win._split_mode = False
    win.rebuild_panes()
    assert pump(app, lambda: win._barrier_pending is None, 15)
    print("9. AB 分割模式标题(编码/码率)绘制 OK")

    win.close()
    app.processEvents()
    print("\nALL PASS")


if __name__ == "__main__":
    try:
        main()
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
