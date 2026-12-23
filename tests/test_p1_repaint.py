# -*- coding: utf-8 -*-
"""P1 性能优化回归: 按变化分屏重绘 + 准星局部刷新(overlay rect)。"""
import os
import sys
import tempfile
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import av
import numpy as np

import video_compare as vc
from PySide6.QtCore import QPoint, QPointF, QRect
from PySide6.QtGui import QPainter, QRegion
from PySide6.QtWidgets import QApplication


def mk_video(path, rgb, n=20, size=(320, 180)):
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


def wait_ready(app, win, timeout=10):
    t0 = time.time()
    while time.time() - t0 < timeout:
        app.processEvents()
        if (len(win.panes) == 2 and all(p._disp is not None for p in win.panes)
                and win._barrier_pending is None):
            return True
        time.sleep(0.02)
    return False


def img_diff(a, b, rect=None):
    """统计两张 QImage 在 rect 范围内的差异像素数(不传 rect 比较全图)。"""
    if rect is None:
        rect = QRect(0, 0, a.width(), a.height())
    n = 0
    for y in range(max(0, rect.top()), min(a.height(), rect.bottom() + 1)):
        for x in range(max(0, rect.left()), min(a.width(), rect.right() + 1)):
            c1, c2 = a.pixelColor(x, y), b.pixelColor(x, y)
            if (c1.red(), c1.green(), c1.blue()) != (c2.red(), c2.green(), c2.blue()):
                n += 1
    return n


def main():
    tmpdir = tempfile.mkdtemp(prefix="vc_p1_")
    vids = []
    for i, c in enumerate([(200, 40, 40), (40, 200, 40)]):
        p = os.path.join(tmpdir, "clip%d.mp4" % i)
        mk_video(p, c)
        vids.append(p)

    app = QApplication.instance() or QApplication(sys.argv)
    win = vc.CompareWindow()
    win._hw_mode = None
    win.resize(1200, 760)
    win.show()
    win.add_paths(vids)
    win._batch_loading = True
    for w in win.videos:
        w.checkbox.setChecked(False)
    for w in win.videos:
        w.checkbox.setChecked(True)
    win._batch_loading = False
    win.rebuild_panes()
    assert wait_ready(app, win), "分屏未加载出帧"
    p0, p1 = win.panes

    # ---- 1. 按变化分屏重绘: 只 update 有变化的分屏 ----
    # 记录 update 调用: 临时替换实例方法, 结束后删掉实例属性恢复类方法
    rec = []
    p0.update = lambda *a: rec.append(("p0", a))
    p1.update = lambda *a: rec.append(("p1", a))
    try:
        win._repaint_changed([])
        assert rec == [], "空变化列表不应重绘: %r" % (rec,)
        win._repaint_changed([p0])
        assert rec == [("p0", ())], "只应重绘 p0: %r" % (rec,)
        rec.clear()
        win._repaint_changed([p0, p1])
        assert [x[0] for x in rec] == ["p0", "p1"], "两路都变应都重绘: %r" % (rec,)

        # 模拟 tick: 只有 p0 画面变化, p1 不应被 update
        rec.clear()
        f0, f1 = p0.display_at, p1.display_at
        p0.display_at = lambda t: True
        p1.display_at = lambda t: False
        win.playing = True
        win.duration = 10.0
        win._clock_t = 0.0
        win._last_tick_ms = None
        win._tick.stop()
        win._elapsed.restart()
        win._on_tick()
        win.playing = False
        p0.display_at, p1.display_at = f0, f1
        assert [x[0] for x in rec] == ["p0"], \
            "tick 只应有变化的分屏被重绘, 实际: %r" % (rec,)

        # AB 分割模式: 任一解码分屏变化 -> 刷新合成视图一次, 不逐个刷隐藏分屏
        class _WipeStub:
            n = 0

            def update(self):
                self.n += 1

        stub = _WipeStub()
        win._wipe_pane = stub
        rec.clear()
        win._repaint_changed([p0])
        assert stub.n == 1 and rec == [], \
            "分割模式应只刷新 WipePane: wipe=%d panes=%r" % (stub.n, rec)
        win._wipe_pane = None
    finally:
        p0.__dict__.pop("update", None)
        p1.__dict__.pop("update", None)
    print("1. 按变化分屏重绘(普通/分割/空变化) OK")

    # ---- 2. 准星局部刷新: update 只传小矩形, 且覆盖旧+新位置 ----
    p1.update = lambda *a: rec.append(("p1", a))
    rec.clear()
    ref1 = p0._pos_to_ref(QPointF(100, 80))
    pos1 = p1._ref_to_pos(ref1)
    p1.set_hover(ref1)
    assert len(rec) == 1 and rec[0][0] == "p1", rec
    args = rec[0][1]
    assert len(args) == 1 and isinstance(args[0], QRect), \
        "set_hover 应只传局部 QRect: %r" % (args,)
    r1 = args[0]
    full = p1.rect()
    assert r1.width() <= 40 and r1.height() <= 40, "准星刷新区域过大: %s" % (r1,)
    assert r1.contains(int(pos1.x()), int(pos1.y())), \
        "刷新矩形未覆盖准星位置: rect=%s pos=(%.1f,%.1f)" % (r1, pos1.x(), pos1.y())
    assert r1.width() * r1.height() * 20 < full.width() * full.height(), \
        "准星局部刷新面积应远小于整屏"
    # 同一位置重复广播: 不重复更新
    rec.clear()
    p1.set_hover(ref1)
    assert rec == [], "同一位置重复广播不应触发重绘"
    # 移动准星: 更新矩形应同时覆盖旧、新位置
    rec.clear()
    ref2 = p0._pos_to_ref(QPointF(260, 160))
    pos2 = p1._ref_to_pos(ref2)
    p1.set_hover(ref2)
    assert len(rec) == 1 and len(rec[0][1]) == 1
    r2 = rec[0][1][0]
    assert r2.contains(int(pos1.x()), int(pos1.y())) and \
        r2.contains(int(pos2.x()), int(pos2.y())), \
        "移动时刷新矩形应覆盖旧+新位置: %s old=%s new=%s" % (r2, pos1, pos2)
    assert r2.width() <= 210 and r2.height() <= 160, "移动刷新区域过大: %s" % (r2,)
    # 清除准星: 只刷新旧位置; 再次清除不触发更新
    rec.clear()
    p1.set_hover(None)
    r3 = rec[0][1][0]
    assert r3.contains(int(pos2.x()), int(pos2.y())), "清除时未覆盖旧准星位置: %s" % (r3,)
    rec.clear()
    p1.set_hover(None)
    assert rec == [], "已无准星时再清除不应重绘"

    # 实际画面验证: 准星出现/清除后, 局部重绘结果与整屏渲染一致
    img_clean = p1.grab().toImage()
    rec.clear()
    p1.set_hover(ref1)
    r_mark = rec[0][1][0]
    img_mark = p1.grab().toImage()
    x0, y0 = int(pos1.x()), int(pos1.y())
    found = False
    for yy in range(max(0, y0 - 12), min(img_mark.height(), y0 + 13)):
        for xx in range(max(0, x0 - 12), min(img_mark.width(), x0 + 13)):
            c = img_mark.pixelColor(xx, yy)
            if c.red() > 170 and 50 < c.green() < 190 and c.blue() < 110:
                found = True
                break
        if found:
            break
    assert found, "准星未绘制到画面上 (pos=%s)" % ((x0, y0),)
    assert img_diff(img_clean, img_mark) > 0, "准星绘制后画面无变化"
    assert img_diff(img_clean, img_mark, r_mark) == img_diff(img_clean, img_mark), \
        "准星变化像素超出局部刷新矩形范围: %s" % (r_mark,)
    # 清除: 全部变化像素都在清除刷新矩形内 -> 局部重绘即可完全还原
    rec.clear()
    p1.set_hover(None)
    r_clear = rec[0][1][0]
    assert img_diff(img_clean, img_mark, r_clear) == img_diff(img_clean, img_mark), \
        "清除准星的刷新矩形未覆盖全部变化像素: %s" % (r_clear,)
    print("2. 准星局部刷新(变化像素全在刷新矩形内) OK")
    p1.__dict__.pop("update", None)

    # ---- 3. 播放冒烟: 两路画面推进, 实测帧率正常 ----
    win.seek_all(0.0)
    win.play()
    t0 = time.time()
    pushed = False
    fps = [None, None]
    while time.time() - t0 < 2.0:
        app.processEvents()
        time.sleep(0.01)
        if win.playing and all((p.displayed_pts() or 0.0) > 0.0 for p in win.panes):
            pushed = True
            if all(p.measured_fps() for p in win.panes):
                break
    fps = [p.measured_fps() for p in win.panes]
    win.pause()
    assert pushed, "播放中画面未推进"
    assert all(f and f > 5 for f in fps), "播放实测帧率异常: %r" % (fps,)
    print("3. 播放冒烟 OK (实测帧率 %.1f / %.1f)" % (fps[0], fps[1]))

    win.close()
    win.deleteLater()
    import shutil
    shutil.rmtree(tmpdir, ignore_errors=True)
    print("ALL PASS")


if __name__ == "__main__":
    main()
