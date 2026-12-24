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
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

TMP = tempfile.mkdtemp(prefix="vc_step_title_")
QSettings.setDefaultFormat(QSettings.Format.IniFormat)
QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope,
                  os.path.join(TMP, "settings"))


def make_video(path, rgb, n=150, fps=25, size=(320, 180)):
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
    for kw in ["单分屏", "编码格式", "文件平均码率", "只让<b>该分屏</b>", "复位", "Home", "⇔ AB",
               "延续到播放阶段", "旋转箭头", "左右两半也各有一对步进按钮",
               "顺序取下一帧", "正在跳转"]:
        assert kw in vc._HELP_HTML, "帮助缺关键词: " + kw
    for banned in ["preBlur", "PRAP", "prap", "onnx", "模型"]:
        assert banned not in vc._HELP_HTML, "帮助不应出现: " + banned
    assert vc.APP_VERSION == "1.0.0.10", vc.APP_VERSION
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

    # ---- 10. 播放后暂停(各分屏有预解码缓存): 单屏步进只动被点分屏, 其余不跟着跳 ----
    pa, pb = win.panes
    win.play()
    t0 = time.time()
    while time.time() - t0 < 0.7:
        app.processEvents()
        time.sleep(0.01)
    win.pause()
    t0 = time.time()
    while time.time() - t0 < 0.25:
        app.processEvents()
        time.sleep(0.01)
    snap_pts = [p.displayed_pts() for p in win.panes]
    snap_frames = [len(p._frames) for p in win.panes]
    src_img = pa.grab().toImage()
    src_px = src_img.pixelColor(src_img.width() // 2, src_img.height() // 2).rgb()
    b0 = pb.displayed_pts()
    click(app, pb, QPointF(pb.step_btn_rect(+1).center()))
    assert wait_seek(app, win), "带缓存时单屏帧进超时"
    assert pump(app, lambda: pb.displayed_pts() != b0, 2), "分屏画面未前进"
    assert abs((pb.displayed_pts() - b0) - 1.0 / 25) < 1e-3, (b0, pb.displayed_pts())
    assert pa.displayed_pts() == snap_pts[0], \
        "另一分屏被带着跳帧: %s -> %s" % (snap_pts[0], pa.displayed_pts())
    assert len(pa._frames) == snap_frames[0], \
        "另一分屏缓存被消费: %d -> %d" % (snap_frames[0], len(pa._frames))
    now_img = pa.grab().toImage()
    assert now_img.pixelColor(now_img.width() // 2, now_img.height() // 2).rgb() == src_px, \
        "另一分屏画面内容发生了变化"
    print("10. 有预解码缓存时单屏步进仍只动被点分屏 OK")

    # ---- 11. 双击步进按钮 = 连续步进两帧, 不触发缩放/黑屏 ----
    win.vs.set_fit()
    app.processEvents()
    fit0, zoom0 = win.vs.fit, win.vs.zoom
    pa_pts0 = pa.displayed_pts()
    pb_pts0 = pb.displayed_pts()
    pos = QPointF(pb.step_btn_rect(+1).center())
    app.sendEvent(pb, QMouseEvent(QEvent.MouseButtonPress, pos, Qt.LeftButton,
                                  Qt.LeftButton, Qt.NoModifier))
    app.sendEvent(pb, QMouseEvent(QEvent.MouseButtonRelease, pos, Qt.LeftButton,
                                  Qt.NoButton, Qt.NoModifier))
    app.sendEvent(pb, QMouseEvent(QEvent.MouseButtonDblClick, pos, Qt.LeftButton,
                                  Qt.LeftButton, Qt.NoModifier))
    app.sendEvent(pb, QMouseEvent(QEvent.MouseButtonRelease, pos, Qt.LeftButton,
                                  Qt.NoButton, Qt.NoModifier))
    assert wait_seek(app, win, 6), "双击单屏帧进超时"
    assert pump(app, lambda: pb.displayed_pts() >= pb_pts0 + 2.0 / 25 - 1e-3, 3), \
        "双击未连续步进 2 帧: %s -> %s" % (pb_pts0, pb.displayed_pts())
    assert win.vs.fit == fit0 and win.vs.zoom == zoom0, \
        "双击步进按钮误触发了缩放: fit=%s zoom=%s" % (win.vs.fit, win.vs.zoom)
    assert pa.displayed_pts() == pa_pts0, "双击步进影响到了另一分屏"
    img = pb.grab().toImage()
    ss = 0
    nn = 0
    for yy in range(img.height() // 4, 3 * img.height() // 4, 12):
        for xx in range(img.width() // 4, 3 * img.width() // 4, 12):
            cc = img.pixelColor(xx, yy)
            ss += cc.red() + cc.green() + cc.blue()
            nn += 1
    assert ss / nn > 60, "双击步进按钮后画面变黑 (bright=%.1f)" % (ss / nn)
    # 画面空白处双击仍能正常切换 100% / 适配, 且锚点不会跑到画面外
    c = QPointF(pa.width() / 2, pa.height() / 2)
    app.sendEvent(pa, QMouseEvent(QEvent.MouseButtonDblClick, c, Qt.LeftButton,
                                  Qt.LeftButton, Qt.NoModifier))
    app.processEvents()
    assert win.vs.fit is False, "画面双击应切到 100%%"
    app.sendEvent(pa, QMouseEvent(QEvent.MouseButtonDblClick, c, Qt.LeftButton,
                                  Qt.LeftButton, Qt.NoModifier))
    app.processEvents()
    assert win.vs.fit is True, "再次双击应回到适配"
    print("11. 双击步进按钮连续步进 2 帧且不触发缩放/黑屏 OK")

    # ---- 12. 复位按钮(纯旋转箭头图标) / Home: 所有视频回到开头并暂停 ----
    assert win.btn_reset.text() == '', repr(win.btn_reset.text())
    assert not win.btn_reset.icon().isNull(), "复位按钮缺少旋转箭头图标"
    assert win.btn_reset.iconSize().width() >= 16
    assert win.btn_reset.maximumWidth() <= 40, win.btn_reset.maximumWidth()
    assert 'Home' in win.btn_reset.toolTip() and '复位' in win.btn_reset.toolTip()
    old_reset_key = win.btn_reset.icon().cacheKey()
    win.theme_ctl.toggle()
    assert win.btn_reset.icon().cacheKey() != old_reset_key, "主题切换后复位图标未刷新"
    win.theme_ctl.toggle()
    # 复位图标确实画出了箭头像素 (非空白图标)
    pm_r = win.btn_reset.icon().pixmap(20, 20).toImage()
    n_ink = 0
    for yy in range(pm_r.height()):
        for xx in range(pm_r.width()):
            if pm_r.pixelColor(xx, yy).alpha() > 80:
                n_ink += 1
    assert n_ink > 30, "复位图标像素过少 (n=%d)" % n_ink
    win.seek_all(1.2)
    assert wait_seek(app, win), "复位前 seek 超时"
    assert pump(app, lambda: all(p.displayed_pts() and p.displayed_pts() >= 1.0
                                 for p in win.panes), 3)
    win.play()
    win.btn_reset.click()
    assert wait_seek(app, win), "复位 seek 超时"
    assert not win.playing, "点击复位应暂停播放"
    assert win._clock_t == 0.0, win._clock_t
    assert pump(app, lambda: all(p.displayed_pts() is not None and p.displayed_pts() <= 0.05
                                 for p in win.panes), 3), \
        "复位后未全部回到开头: %s" % [p.displayed_pts() for p in win.panes]
    assert win.slider.value() == 0, win.slider.value()
    win.seek_all(1.0)
    assert wait_seek(app, win)
    assert pump(app, lambda: all(p.displayed_pts() and p.displayed_pts() >= 0.8
                                 for p in win.panes), 3)
    QTest.keyClick(win, Qt.Key_Home)
    assert wait_seek(app, win), "Home 复位超时"
    assert pump(app, lambda: all(p.displayed_pts() is not None and p.displayed_pts() <= 0.05
                                 for p in win.panes), 3), \
        "Home 未复位到开头: %s" % [p.displayed_pts() for p in win.panes]
    print("12. 复位按钮(纯旋转箭头图标) 与 Home 键复位到 00:00 并暂停 OK")

    # ---- 13. AB 对比按钮精简文案与宽度 ----
    assert win.btn_split.text() == '⇔ AB', win.btn_split.text()
    win.ensurePolished()
    win.btn_split.ensurePolished()
    w_split = win.btn_split.sizeHint().width()
    assert w_split <= 80, "AB 按钮仍然过宽: %d px" % w_split
    print("13. AB 按钮精简为「⇔ AB」, 建议宽度 %dpx OK" % w_split)

    # ---- 14. AB 分割模式: A / B 两半各有帧退/帧进按钮, 点击只步进对应一路 ----
    win.pause()
    win._split_mode = True
    win.rebuild_panes()
    assert pump(app, lambda: win._barrier_pending is None and win._wipe_pane is not None
                and all(p._disp is not None for p in win.panes), 15), "AB 模式加载超时"
    wp = win._wipe_pane
    pa, pb = win.panes
    win.seek_all(1.0)
    assert wait_seek(app, win), "AB 模式 seek 超时"
    assert pump(app, lambda: pa.displayed_pts() >= 0.95 and pb.displayed_pts() >= 0.95, 3)
    ra_prev, ra_next = wp.step_btn_rect(0, -1), wp.step_btn_rect(0, +1)
    rb_prev, rb_next = wp.step_btn_rect(1, -1), wp.step_btn_rect(1, +1)
    assert not ra_next.isEmpty() and not rb_next.isEmpty(), "AB 模式未显示单分屏步进按钮"
    assert ra_next.right() < wp.width() / 2, (ra_next, wp.width())
    assert rb_next.left() > wp.width() / 2, (rb_next, wp.width())
    assert wp._step_btn_hit(QPointF(rb_next.center())) == (1, 1)
    assert wp._step_btn_hit(QPointF(ra_prev.center())) == (0, -1)
    wp._hover_title_tooltip(QPointF(rb_next.center()))
    assert "前进" in wp.toolTip(), wp.toolTip()
    wp._hover_title_tooltip(QPointF(ra_prev.center()))
    assert "后退" in wp.toolTip(), wp.toolTip()
    # 按钮已绘制 (图标亮色像素)
    wimg = wp.grab().toImage()
    ink = 0
    for yy in range(rb_next.top(), rb_next.bottom() + 1):
        for xx in range(rb_next.left(), rb_next.right() + 1):
            cc = wimg.pixelColor(xx, yy)
            if cc.red() > 170 and cc.green() > 170 and cc.blue() > 170:
                ink += 1
    assert ink > 5, "AB 模式步进按钮图标未绘制 (ink=%d)" % ink
    pin = 1.0 / 25
    a0, b0 = pa.displayed_pts(), pb.displayed_pts()
    click(app, wp, QPointF(rb_next.center()))
    assert wait_seek(app, win), "AB 模式 B 侧帧进超时"
    assert pump(app, lambda: pb.displayed_pts() != b0, 2), "AB 模式 B 侧画面未前进"
    assert abs((pb.displayed_pts() - b0) - pin) < 1e-3, (b0, pb.displayed_pts())
    assert pa.displayed_pts() == a0, "AB 模式 B 侧步进影响到了 A 侧"
    b1 = pb.displayed_pts()
    click(app, wp, QPointF(ra_prev.center()))
    assert wait_seek(app, win), "AB 模式 A 侧帧退超时"
    assert pump(app, lambda: pa.displayed_pts() != a0, 2), "AB 模式 A 侧画面未后退"
    assert abs((a0 - pa.displayed_pts()) - pin) < 1e-3, (a0, pa.displayed_pts())
    assert pb.displayed_pts() == b1, "AB 模式 A 侧步进影响到了 B 侧"
    # 双击 B 侧帧进按钮: 连进 2 帧, 不触发缩放/黑屏
    wp.vs.set_fit()
    fit0, zoom0 = win.vs.fit, win.vs.zoom
    b2 = pb.displayed_pts()
    pos = QPointF(rb_next.center())
    app.sendEvent(wp, QMouseEvent(QEvent.MouseButtonPress, pos, Qt.LeftButton,
                                  Qt.LeftButton, Qt.NoModifier))
    app.sendEvent(wp, QMouseEvent(QEvent.MouseButtonRelease, pos, Qt.LeftButton,
                                  Qt.NoButton, Qt.NoModifier))
    app.sendEvent(wp, QMouseEvent(QEvent.MouseButtonDblClick, pos, Qt.LeftButton,
                                  Qt.LeftButton, Qt.NoModifier))
    app.sendEvent(wp, QMouseEvent(QEvent.MouseButtonRelease, pos, Qt.LeftButton,
                                  Qt.NoButton, Qt.NoModifier))
    assert wait_seek(app, win, 6), "AB 模式双击 B 帧进超时"
    assert pump(app, lambda: pb.displayed_pts() >= b2 + 2 * pin - 1e-3, 3), \
        "AB 模式双击未连进 2 帧: %s -> %s" % (b2, pb.displayed_pts())
    assert win.vs.fit == fit0 and win.vs.zoom == zoom0, "AB 双击步进按钮误触发缩放"
    # 播放中 AB 按钮隐藏
    win.play()
    app.processEvents()
    assert wp.step_btn_rect(0, +1).isEmpty() and wp.step_btn_rect(1, +1).isEmpty(), \
        "AB 模式播放中不应显示步进按钮"
    win.pause()
    app.processEvents()
    assert not wp.step_btn_rect(1, +1).isEmpty(), "AB 模式暂停后应恢复步进按钮"
    print("14. AB 分割模式 A/B 各自单分屏步进按钮 (点击/双击/悬停/显隐) OK")

    # ---- 15. 单分屏步进偏移延续到播放 / 进度条; 复位清除 ----
    win._split_mode = False
    win.rebuild_panes()
    assert pump(app, lambda: win._barrier_pending is None and win._wipe_pane is None
                and len(win.panes) == 2, 15), "退出 AB 模式超时"
    # 步骤 14 在 AB 里步进产生的偏移应保留(设计如此), 这里先复位清除再测播放延续
    assert win._off(pa) != 0.0 or win._off(pb) != 0.0, "退出 AB 后步进偏移丢失"
    win.btn_reset.click()
    assert wait_seek(app, win), "进入步骤 15 前复位超时"
    assert win._off(pa) == 0.0 and win._off(pb) == 0.0, "复位后偏移未清零"
    win.seek_all(1.0)
    assert wait_seek(app, win), "偏移测试 seek 超时"
    assert pump(app, lambda: pa.displayed_pts() >= 0.95 and pb.displayed_pts() >= 0.95, 3)
    b0 = pb.displayed_pts()
    click(app, pb, QPointF(pb.step_btn_rect(+1).center()))
    assert wait_seek(app, win), "偏移测试单屏帧进超时"
    assert pump(app, lambda: pb.displayed_pts() >= b0 + pin - 1e-3, 2)
    off_b = win._off(pb)
    assert abs(off_b - pin) < 1e-3, off_b
    assert win._off(pa) == 0.0
    assert abs(win._clock_t - 1.0) < 1e-6, "单分屏步进不应移动全局时钟: %s" % win._clock_t
    # 播放 0.8s: 两路同步推进, 但 B 始终保持约 1 帧偏移
    win.play()
    t0 = time.time()
    while time.time() - t0 < 0.8:
        app.processEvents()
        time.sleep(0.01)
    d_live = pb.displayed_pts() - pa.displayed_pts()
    assert 0.5 * pin < d_live < 1.6 * pin, \
        "播放中单分屏偏移丢失: A=%s B=%s diff=%.4f" % (
            pa.displayed_pts(), pb.displayed_pts(), d_live)
    win.pause()
    t0 = time.time()
    while time.time() - t0 < 0.25:
        app.processEvents()
        time.sleep(0.01)
    d_play = pb.displayed_pts() - pa.displayed_pts()
    assert 0.5 * pin < d_play < 1.6 * pin, \
        "暂停后偏移未延续: diff=%.4f" % d_play
    assert abs(win._off(pb) - off_b) < 1e-3
    # 拖动进度条后偏移仍保持
    win.seek_all(2.0)
    assert wait_seek(app, win), "偏移测试 seek 2.0 超时"
    assert pump(app, lambda: pa.displayed_pts() >= 1.95 and pb.displayed_pts() >= 2.03, 3)
    d_seek = pb.displayed_pts() - pa.displayed_pts()
    assert 0.5 * pin < d_seek < 1.6 * pin, "进度条跳转后偏移未保持: diff=%.4f" % d_seek
    # 复位: 清除偏移, 全部回到 00:00
    win.btn_reset.click()
    assert wait_seek(app, win), "复位清除偏移超时"
    assert win._off(pa) == 0.0 and win._off(pb) == 0.0, "复位后偏移未清零"
    assert pump(app, lambda: all(p.displayed_pts() is not None and p.displayed_pts() <= 0.05
                                 for p in win.panes), 3)
    print("15. 单分屏步进偏移延续到播放/进度条 (diff≈1帧), 复位清除 OK")

    # ---- 16. 反向: 单分屏后退偏移在播放中同样延续 ----
    win.seek_all(1.0)
    assert wait_seek(app, win)
    assert pump(app, lambda: pa.displayed_pts() >= 0.95 and pb.displayed_pts() >= 0.95, 3)
    a0 = pa.displayed_pts()
    click(app, pa, QPointF(pa.step_btn_rect(-1).center()))
    assert wait_seek(app, win), "单屏帧退超时"
    assert pump(app, lambda: pa.displayed_pts() <= a0 - pin + 1e-3, 2)
    off_a = win._off(pa)
    # 帧退目标为 base - 0.5/fps - 1e-6 (半帧回退必落在前一帧), 故偏移约 -0.5 帧
    # (配合 display_at 半帧容差, 显示帧恰好比另一路晚 1 帧); 不能再回到 0
    assert -pin - 1e-3 < off_a < -0.25 * pin, off_a
    win.play()
    t0 = time.time()
    while time.time() - t0 < 0.7:
        app.processEvents()
        time.sleep(0.01)
    d_live = pb.displayed_pts() - pa.displayed_pts()
    assert 0.5 * pin < d_live < 1.6 * pin, \
        "帧退偏移在播放中丢失: diff=%.4f" % d_live
    win.pause()
    app.processEvents()
    win.btn_reset.click()
    assert wait_seek(app, win)
    assert win._off(pa) == 0.0 and win._off(pb) == 0.0
    print("16. 单分屏帧退偏移同样延续到播放 OK")

    # ---- 17. 帧进免 seek 快进: 缓存命中同步切换, 缓存空时顺序解码, 不弹“正在跳转” ----
    win.btn_reset.click()
    assert wait_seek(app, win), "步骤17前复位超时"
    pa, pb = win.panes
    # 17a: 播放->暂停后缓存里已有后续帧: 点帧进应同步立刻换帧且不触发 seek/advance
    win.play()
    t0 = time.time()
    while time.time() - t0 < 0.7:
        app.processEvents()
        time.sleep(0.01)
    win.pause()
    t0 = time.time()
    while time.time() - t0 < 0.15:
        app.processEvents()
        time.sleep(0.005)
    b0 = pa.displayed_pts()
    pb0 = pb.displayed_pts()
    seek_calls, adv_calls = [], []
    orig_seek, orig_adv = pa.source.request_seek, pa.source.request_advance
    pa.source.request_seek = lambda t, gen=None: (
        seek_calls.append(t), orig_seek(t, gen))[1]
    pa.source.request_advance = lambda t, gen=None: (
        adv_calls.append(t), orig_adv(t, gen))[1]
    try:
        win.step(+1, pa)
        # 缓存命中路径: 无需等待事件循环, 当次调用内已换到下一帧
        assert pa.displayed_pts() is not None and abs(
            (pa.displayed_pts() - b0) - pin) < 1e-3, (
            "缓存命中帧进未立即切换: %s -> %s" % (b0, pa.displayed_pts()))
        assert pa.displayed_pts() != b0
        assert not seek_calls, "帧进不应触发 seek: %s" % seek_calls
        assert not adv_calls, "缓存命中时不应唤醒解码线程: %s" % adv_calls
        assert win._barrier_pending is None, "缓存命中帧进不应挂栅栏等待"
        assert not win._seek_tip_timer.isActive() and not win._seek_tip.isVisible(), \
            "帧进不应弹出/计划弹出“正在跳转”提示"
        assert pa.source._can_resume, "缓存命中帧进不应破坏续播解码现场"
        assert pb.displayed_pts() == pb0, "单屏帧进影响到了其他分屏"
        # 17b: 连续多步直到缓存耗尽 -> 由解码游标顺序 advance, 仍不 seek
        n_after = 0
        for _ in range(5):
            win.step(+1, pa)
            assert pump(app, lambda: win._barrier_pending is None, 2), "帧进超时"
            assert not win._seek_tip_timer.isActive(), "顺序解码帧进不应弹“正在跳转”"
            n_after += 1
        assert not seek_calls, "连续帧进触发了 seek: %s" % seek_calls
        assert adv_calls, "缓存耗尽后应通过 request_advance 顺序解码"
        assert abs((pa.displayed_pts() - b0) - (n_after + 1) * pin) < 1e-3, (
            "连续帧进总步数不对: %s -> %s (%d 步)" % (
                b0, pa.displayed_pts(), n_after + 1))
    finally:
        pa.source.request_seek = orig_seek
        pa.source.request_advance = orig_adv

    # 17c: 刚 seek 完(缓存只有目标帧, 无预读帧) 点帧进: 顺序解码游标补一帧, 不重新 seek
    win.seek_all(2.0)
    assert wait_seek(app, win), "seek(2.0) 超时"
    assert pump(app, lambda: pa.displayed_pts() is not None
                and pa.displayed_pts() >= 1.95, 3)
    b1 = pa.displayed_pts()
    seek_calls2, adv_calls2 = [], []
    orig_seek, orig_adv = pa.source.request_seek, pa.source.request_advance
    pa.source.request_seek = lambda t, gen=None: (
        seek_calls2.append(t), orig_seek(t, gen))[1]
    pa.source.request_advance = lambda t, gen=None: (
        adv_calls2.append(t), orig_adv(t, gen))[1]
    try:
        win.step(+1, pa)
        assert pump(app, lambda: win._barrier_pending is None
                    and pa.displayed_pts() is not None
                    and pa.displayed_pts() > b1 + 1e-4, 2), "seek 后帧进超时"
        assert abs((pa.displayed_pts() - b1) - pin) < 1e-3, (b1, pa.displayed_pts())
        assert not seek_calls2, "seek 后帧进不应重新 seek: %s" % seek_calls2
        assert adv_calls2, "seek 后帧进应走顺序 advance"
        assert not win._seek_tip_timer.isActive() and not win._seek_tip.isVisible(), \
            "seek 后帧进不应弹“正在跳转”"
    finally:
        pa.source.request_seek = orig_seek
        pa.source.request_advance = orig_adv
    print("17. 帧进免 seek 快进: 缓存同步命中 / 顺序解码补帧 / 不弹“正在跳转” OK")

    # ---- 18. 全屏悬浮控制条: 复位按钮 ----
    assert win.btn_reset_fs.parent() is win._fs_bar, "全屏复位按钮不在悬浮条内"
    assert win.btn_reset_fs.objectName() == 'btnResetFs'
    assert win.btn_reset_fs.text() == '', "全屏复位按钮应为纯图标"
    assert not win.btn_reset_fs.icon().isNull(), "全屏复位按钮缺少旋转箭头图标"
    assert win.btn_reset_fs.width() <= 40, win.btn_reset_fs.width()
    assert '复位' in win.btn_reset_fs.toolTip() and 'Home' in win.btn_reset_fs.toolTip()
    pm_fs = win.btn_reset_fs.icon().pixmap(20, 20).toImage()
    n_ink = 0
    for yy in range(pm_fs.height()):
        for xx in range(pm_fs.width()):
            if pm_fs.pixelColor(xx, yy).alpha() > 80:
                n_ink += 1
    assert n_ink > 20, "全屏复位图标像素过少: %d" % n_ink
    win._show_fs_bar()
    app.processEvents()
    assert win._fs_bar.isVisible() and win.btn_reset_fs.isVisible(), "全屏条复位按钮未显示"
    g = win.btn_reset_fs.geometry()
    assert g.left() >= 0 and g.right() <= win._fs_bar.width(), (g, win._fs_bar.width())
    assert g.height() >= 20, g
    # 先制造单分屏偏移 + 播放中, 点全屏条复位: 暂停 / 清偏移 / 全部回 00:00
    win.btn_reset.click()
    assert wait_seek(app, win), "步骤18前复位超时"
    win.seek_all(1.0)
    assert wait_seek(app, win)
    assert pump(app, lambda: pa.displayed_pts() >= 0.95 and pb.displayed_pts() >= 0.95, 3)
    click(app, pb, QPointF(pb.step_btn_rect(+1).center()))
    assert wait_seek(app, win), "全屏复位测试单屏帧进超时"
    assert win._off(pb) != 0.0, "未产生单屏偏移"
    win.play()
    app.processEvents()
    win.btn_reset_fs.click()
    assert wait_seek(app, win), "全屏条复位超时"
    assert not win.playing, "全屏条复位应暂停播放"
    assert win._clock_t == 0.0, win._clock_t
    assert win._off(pa) == 0.0 and win._off(pb) == 0.0, "全屏条复位未清除单屏偏移"
    assert win.slider.value() == 0 and win.slider_fs.value() == 0
    assert win.btn_play_fs.text() == '▶', win.btn_play_fs.text()
    assert pump(app, lambda: all(p.displayed_pts() is not None and p.displayed_pts() <= 0.05
                                 for p in win.panes), 3), \
        "全屏条复位后未回到开头: %s" % [p.displayed_pts() for p in win.panes]
    win._fs_bar.hide()
    app.processEvents()
    print("18. 全屏悬浮控制条复位按钮 (纯图标/显示/暂停+清偏移+回00:00) OK")

    # ---- 19. 按钮 tooltip 精简: 单行短提示, 打分提示不含模型名 ----
    tb_layout = win.tool_bar_widget.layout()
    tbtns = [tb_layout.itemAt(i).widget() for i in range(tb_layout.count())
             if isinstance(tb_layout.itemAt(i).widget(), vc.QPushButton)]
    assert tbtns, "工具栏无按钮"
    for b in tbtns:
        tip = b.toolTip()
        assert tip, "按钮缺少 tooltip: %r" % b.objectName()
        assert '\n' not in tip, "tooltip 仍为多行: %s %r" % (b.objectName(), tip)
        assert len(tip) <= 24, "tooltip 仍过长: %s (%d) %r" % (b.objectName(), len(tip), tip)
    assert win.btn_reset.toolTip() == '复位到开头并清除偏移 (Home)', win.btn_reset.toolTip()
    assert win.btn_split.toolTip() == 'AB 对比: 两路合为一屏分割对比', win.btn_split.toolTip()
    assert win.btn_fs.toolTip() == '全屏对比 (F / F11)', win.btn_fs.toolTip()
    assert win.btn_score.toolTip() == '主观打分: 仅暂停可用 (播放中禁用)', win.btn_score.toolTip()
    assert 'PRAP' not in win.btn_score.toolTip() and 'prap' not in win.btn_score.toolTip(), \
        "主观打分提示不应出现模型名: " + win.btn_score.toolTip()
    assert win.btn_hw.toolTip() == '解码设置: 软解 / 硬解', win.btn_hw.toolTip()
    assert win.b_help.toolTip() == '使用帮助 (F1)', win.b_help.toolTip()
    assert win.btn_about.toolTip() == '关于: 版本与联系方式', win.btn_about.toolTip()
    assert win.btn_reset_fs.toolTip() == '复位到开头并清除偏移 (Home)', win.btn_reset_fs.toolTip()
    assert len(win.btn_play_fs.toolTip()) <= 16 and len(win.slider_fs.toolTip()) <= 16
    # 分屏内单屏步进按钮提示也精简为短句
    pa._hover_title_tooltip(QPointF(pa.step_btn_rect(+1).center()))
    assert pa.toolTip() == '本屏前进一帧', pa.toolTip()
    pa._hover_title_tooltip(QPointF(pa.step_btn_rect(-1).center()))
    assert pa.toolTip() == '本屏后退一帧', pa.toolTip()
    pa._hover_title_tooltip(QPointF(pa.width() / 2, pa.height() / 2))
    print("19. 按钮 tooltip 精简为单行短提示, 打分提示去掉模型名 OK")

    # ---- 20. 帮助弹窗: 卡片式布局 + 目录导航 + 主题样式 ----
    captured = {}
    orig_exec = vc.QDialog.exec

    def fake_exec(self):
        captured['dlg'] = self
        self.show()
        app.processEvents()

    vc.QDialog.exec = fake_exec
    try:
        vc.show_help_dialog(win)
        app.processEvents()
        dlg = captured.get('dlg')
        assert dlg is not None and dlg.objectName() == 'helpDialog', "帮助弹窗未使用新样式"
        assert dlg.width() >= 760 and dlg.height() >= 560, dlg.size()
        ss = dlg.styleSheet()
        assert 'helpHeader' in ss and 'helpCard' in ss and 'helpNavBtn' in ss
        tb = dlg.findChild(vc.QTextBrowser, 'helpContent')
        assert tb is not None, "缺少帮助正文控件"
        plain = tb.toPlainText()
        for kw in ('功能说明', '主观打分', '快捷键', '帧进 / 帧退', 'F / F11',
                   'F11', '切换主观打分', '适配窗口 ↔ 100% 切换',
                   '关于', '版本', 'lirizkd@qq.com'):
            assert kw in plain, "帮助正文缺内容: " + kw
        for banned in ('preBlur', 'PRAP', 'prap', 'onnx', '模型'):
            assert banned not in plain, "帮助正文不应出现: " + banned
        assert vc.APP_VERSION in plain, "关于缺版本信息"
        navs = [b for b in dlg.findChildren(vc.QPushButton)
                if b.objectName() == 'helpNavBtn']
        assert [b.text() for b in navs] == ['功能说明', '主观打分', '快捷键', '关于'], navs
        assert navs[0].isChecked(), "默认应选中「功能说明」"
        sb = tb.verticalScrollBar()
        assert sb.maximum() > 0, "帮助正文不可滚动: %d" % sb.maximum()
        navs[1].click()
        app.processEvents()
        assert navs[1].isChecked() and not navs[0].isChecked()
        v_mid = sb.value()
        assert v_mid > 0, "点击「主观打分」未滚动正文"
        navs[2].click()
        app.processEvents()
        assert navs[2].isChecked() and sb.value() >= v_mid, "点击「快捷键」未滚动"
        navs[3].click()
        app.processEvents()
        assert navs[3].isChecked() and navs[3].text() == '关于'
        assert 'lirizkd@qq.com' in tb.toPlainText() and vc.APP_VERSION in tb.toPlainText()
        navs[0].click()
        app.processEvents()
        assert sb.value() == 0, "点击「功能说明」未回到顶部: %d" % sb.value()
        # 只保留标题栏上的系统关闭按钮, 弹窗内部不再有第二个 ✕
        assert not [b for b in dlg.findChildren(vc.QPushButton)
                    if b.objectName() == 'helpCloseX'], "帮助窗内仍有重复的 ✕ 关闭按钮"
        # 滚动联动: 正文滚动时左侧目录高亮跟随当前章节
        doc = tb.document()
        layout = doc.documentLayout()
        ys = []
        blk = doc.begin()
        while blk.isValid():
            if blk.text().startswith('▍'):
                ys.append(layout.blockBoundingRect(blk).top())
            blk = blk.next()
        assert len(ys) == 4, ys
        sb.setValue(sb.maximum())
        app.processEvents()
        assert navs[3].isChecked() and not navs[0].isChecked(), "滚到底部未联动高亮「关于」"
        sb.setValue(0)
        app.processEvents()
        assert navs[0].isChecked(), "滚回顶部未联动高亮「功能说明」"
        sb.setValue(int(ys[1]) + 6)
        app.processEvents()
        assert navs[1].isChecked(), "滚到「主观打分」未联动高亮, val=%d" % sb.value()
        sb.setValue(0)
        app.processEvents()
        close_btn = dlg.findChild(vc.QPushButton, 'helpCloseBtn')
        assert close_btn is not None and close_btn.text() == '关闭'
        close_btn.click()
        app.processEvents()
        assert not dlg.isVisible(), "关闭按钮未关闭帮助弹窗"
        # 主题切换后帮助 html/弹窗配色跟随变化
        tc = win.theme_ctl
        old_theme = tc.theme
        css_old = vc._help_style()
        tc.toggle()
        css_new = vc._help_style()
        try:
            assert css_new != css_old, "帮助正文配色未跟随主题变化"
            vc.show_help_dialog(win)
            dlg2 = captured.get('dlg')
            assert dlg2 is not None and dlg2 is not dlg
            assert dlg2.styleSheet() != ss, "帮助弹窗样式未跟随主题变化"
            dlg2.close()
            app.processEvents()
        finally:
            if tc.theme != old_theme:
                tc.toggle()
    finally:
        vc.QDialog.exec = orig_exec
    # 工具栏「关于」按钮直接打开帮助并定位到「关于」章节
    captured.clear()
    orig_exec = vc.QDialog.exec
    vc.QDialog.exec = fake_exec
    try:
        win.btn_about.click()
        app.processEvents()
        dlg3 = captured.get('dlg')
        assert dlg3 is not None and dlg3.objectName() == 'helpDialog'
        navs3 = [b for b in dlg3.findChildren(vc.QPushButton)
                 if b.objectName() == 'helpNavBtn']
        assert len(navs3) == 4 and navs3[3].isChecked(), [b.isChecked() for b in navs3]
        tb3 = dlg3.findChild(vc.QTextBrowser, 'helpContent')
        assert 'lirizkd@qq.com' in tb3.toPlainText()
        dlg3.close()
        app.processEvents()
    finally:
        vc.QDialog.exec = orig_exec
    print("20. 帮助弹窗改版 (标题栏/目录导航/滚动联动/单关闭按钮/卡片正文/关于/主题适配/关闭) OK")

    # ---- 21. 实时帧率: 每秒最多刷新一次 + 四舍五入整数 ----
    p_fps = win.panes[0]
    p_fps._fps_marks.clear()
    p_fps._fps_show_val = None
    p_fps._fps_show_t = 0.0
    now = time.monotonic()
    for i in range(26):
        p_fps._fps_marks.append(now - 1.0 + i / 25.0)
    v1 = p_fps.measured_fps()
    assert isinstance(v1, int) and v1 == 25, v1
    # 同一秒内样本变了也不刷新显示值 (不再每帧跳动闪烁)
    p_fps._fps_marks.clear()
    now = time.monotonic()
    for i in range(31):
        p_fps._fps_marks.append(now - 1.0 + i / 30.0)
    v2 = p_fps.measured_fps()
    assert v2 == v1, (v1, v2)
    # 到下一个 1s 刷新周期 -> 更新为新帧率(整数)
    p_fps._fps_show_t -= 1.01
    v3 = p_fps.measured_fps()
    assert isinstance(v3, int) and v3 == 30, v3
    # 非整数真实帧率四舍五入: 24.6 -> 25
    p_fps._fps_marks.clear()
    now = time.monotonic()
    for i in range(25):
        p_fps._fps_marks.append(now - 1.0 + i / 24.6)
    p_fps._fps_show_t -= 1.01
    v4 = p_fps.measured_fps()
    assert isinstance(v4, int) and v4 == 25, v4
    print("21. 实时帧率每秒刷新一次+四舍五入整数 (%d/%d/%d/%d) OK" % (v1, v2, v3, v4))

    # ---- 22. 快捷键: F/F11 切换全屏, 1 切换适配/100%, M 切换打分 ----
    win.activateWindow()
    win.raise_()
    win.setFocus()
    app.processEvents()
    assert not win.playing and not win._prap_on
    QTest.keyClick(win, Qt.Key_M)
    app.processEvents()
    assert win._prap_on and win.btn_score.isChecked(), "M 键未开启主观打分"
    QTest.keyClick(win, Qt.Key_M)
    app.processEvents()
    assert not win._prap_on and not win.btn_score.isChecked(), "M 键未关闭主观打分"

    assert win.vs.fit
    QTest.keyClick(win, Qt.Key_1)
    app.processEvents()
    assert not win.vs.fit and abs(win.vs.zoom - 1.0) < 1e-6, (win.vs.fit, win.vs.zoom)
    QTest.keyClick(win, Qt.Key_1)
    app.processEvents()
    assert win.vs.fit, "再按 1 应回到适配窗口"

    def wait_fs():
        t0 = time.time()
        while time.time() - t0 < 4:
            app.processEvents()
            if not win._fs_transitioning:
                return True
            time.sleep(0.005)
        return False

    QTest.keyClick(win, Qt.Key_F)
    app.processEvents()
    assert win._fs_transitioning or win._fs_mode, "按 F 未触发全屏切换"
    assert wait_fs() and win._fs_mode, "按 F 未进入全屏"
    QTest.keyClick(win, Qt.Key_F)
    app.processEvents()
    assert wait_fs() and not win._fs_mode, "再按 F 未退出全屏"
    QTest.keyClick(win, Qt.Key_F11)
    app.processEvents()
    assert wait_fs() and win._fs_mode, "按 F11 未进入全屏"
    QTest.keyClick(win, Qt.Key_Escape)
    app.processEvents()
    assert wait_fs() and not win._fs_mode, "Esc 未退出全屏"
    assert win.vs.fit
    print("22. 快捷键 (F/F11 全屏, 1 适配/100%, M 打分) OK")

    win.close()
    app.processEvents()
    print("\nALL PASS")


if __name__ == "__main__":
    try:
        main()
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
