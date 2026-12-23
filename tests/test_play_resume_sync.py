# -*- coding: utf-8 -*-
"""播放体验回归: 暂停续播不 seek(秒起播) + 入/出点回绕/起播首帧栅栏同步启动。"""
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


def mk_video(path, rgb, n=60, fps=25, size=(320, 180)):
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


def main():
    tmpdir = tempfile.mkdtemp(prefix="vc_resume_")
    vids = []
    for i, c in enumerate([(200, 40, 40), (40, 200, 40)]):
        p = os.path.join(tmpdir, "clip%d.mp4" % i)
        mk_video(p, c)
        vids.append(p)

    # 统计 _decode_at(seek 定位)调用次数: 续播路径不应新增任何一次
    decode_calls = {}
    orig_decode_at = vc.VideoSource._decode_at

    def counting_decode_at(self, ctn, st, tb, t):
        decode_calls[self.idx] = decode_calls.get(self.idx, 0) + 1
        return orig_decode_at(self, ctn, st, tb, t)

    vc.VideoSource._decode_at = counting_decode_at
    # 统计 request_resume 成功次数
    resume_ok = []
    orig_resume = vc.VideoSource.request_resume

    def counting_resume(self, t):
        r = orig_resume(self, t)
        if r:
            resume_ok.append(self.idx)
        return r

    vc.VideoSource.request_resume = counting_resume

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
    assert pump(app, lambda: (len(win.panes) == 2
                              and all(p._disp is not None for p in win.panes)
                              and win._barrier_pending is None), 10), "初始加载失败"
    p0, p1 = win.panes

    # ---- 1. 播放 -> 暂停(解码线程停车) -> 播放: 原地续播, 不 seek 不清缓存 ----
    win.seek_all(0.0)
    assert pump(app, lambda: win._barrier_pending is None, 5)
    win.play()
    assert pump(app, lambda: all((p.displayed_pts() or 0) > 0.35 for p in win.panes)
                and all(p.source.mode == "playing" for p in win.panes), 5), \
        "首次播放未推进"
    win.pause()
    assert pump(app, lambda: all(p.source._parked for p in win.panes), 3), \
        "暂停后解码线程未停车保留现场"
    assert all(not p.source._can_resume or p.source.mode == "idle" for p in win.panes)
    pause_pts = [p.displayed_pts() for p in win.panes]
    win._cancel_start_barrier()
    calls_before = dict(decode_calls)
    resume_ok.clear()

    win.play()
    assert win._start_barrier is None, "暂停续播不应进入起步栅栏"
    assert set(resume_ok) == {0, 1}, "续播应走 request_resume: %r" % (resume_ok,)
    assert dict(decode_calls) == calls_before, \
        "续播不应触发任何 seek(_decode_at): before=%r after=%r" % (
            calls_before, decode_calls)
    t_resume = time.time()
    assert pump(app, lambda: all((p.displayed_pts() or 0) > pause_pts[i]
                                 for i, p in enumerate(win.panes)), 1.0), \
        "续播后画面未继续推进"
    dt_resume = time.time() - t_resume
    assert dt_resume < 0.5, "续播起步过慢: %.2fs" % dt_resume
    assert dict(decode_calls) == calls_before, \
        "续播窗口内触发了 seek(不应重新定位): %r" % (decode_calls,)
    assert pump(app, lambda: not win._play_pending, 0.5), \
        "续播仍停留在启动等待状态"
    assert not (win._seek_tip.isVisible() and win._seek_tip_kind == 'play'), \
        "续播不应弹'正在启动播放'提示"
    # 续播帧连续(缓存续接, 无跳帧黑洞): 下一帧间隔应接近帧间隔而非重新爬行
    assert pump(app, lambda: all((p.displayed_pts() or 0) > pause_pts[i] + 0.08
                                 for i, p in enumerate(win.panes)), 1.5), \
        "续播后帧未持续前进"
    print("1. 暂停续播: 不 seek / 不弹等待浮窗 / %.0fms 内画面继续推进 OK"
          % (dt_resume * 1000))

    # ---- 2. 暂停 -> seek(跳转) -> 播放: 必须重新定位, 不能原地续播旧位置 ----
    win.pause()
    assert pump(app, lambda: all(p.source._parked for p in win.panes), 3)
    calls_before = dict(decode_calls)
    win.seek_all(0.3)
    assert win._resume_ok is False, "seek 后应清除续播许可"
    assert pump(app, lambda: win._barrier_pending is None, 5)
    resume_ok.clear()
    win.play()
    assert set(decode_calls) != set(calls_before) or \
        any(decode_calls.get(i, 0) > calls_before.get(i, 0) for i in (0, 1)), \
        "seek 后播放必须重新定位"
    win.pause()
    print("2. 暂停->seek->播放: 重新定位(不走旧续播) OK")

    # ---- 3. 入/出点回绕: 等所有分屏首帧就绪, 统一渲染入点帧后同步起播 ----
    win._loop_in, win._loop_out = 0.4, 0.8
    win.seek_all(0.5)
    assert pump(app, lambda: win._barrier_pending is None, 5)
    win.play()
    # 等起步栅栏完成(seek 后起播等首帧)
    assert pump(app, lambda: win._start_barrier is None and win.playing, 3), \
        "seek 后起播栅栏未完成"
    assert pump(app, lambda: all((p.displayed_pts() or 0) > 0.52 for p in win.panes), 3)
    # 让解码超前于出点, 保证时钟推进不被慢路解码上限钳住
    assert pump(app, lambda: all((p.source.decoded_pts() or 0) > 0.84
                                 for p in win.panes), 3), "解码未推进到出点之后"

    snaps = []
    orig_finish = win._finish_start_barrier

    def capture_finish():
        orig_finish()
        if win._start_barrier is None and win.playing:
            snaps.append(([p.displayed_pts() for p in win.panes], win._clock_t))

    win._finish_start_barrier = capture_finish
    try:
        # 手动把时钟推到出点外, 触发 _on_tick 的回绕分支
        win._clock_t = win._loop_out - 0.002
        win._last_tick_ms = win._elapsed.elapsed() - 500
        win._on_tick()
        assert abs(win._clock_t - 0.4) < 1e-6, \
            "回绕后时钟应回到入点: %s" % win._clock_t
        assert win._start_barrier == {0, 1}, \
            "回绕应进入起步栅栏等两路首帧: %r" % (win._start_barrier,)
        assert win.playing, "回绕不应停止播放态"
        assert pump(app, lambda: win._start_barrier is None and bool(snaps), 3), \
            "回绕起步栅栏未在超时前完成"
    finally:
        win._finish_start_barrier = orig_finish

    pts_at_start, clock_at_start = snaps[0]
    half = 0.5 / 25.0
    for i, pt in enumerate(pts_at_start):
        assert pt is not None and 0.4 - half - 0.02 <= pt <= 0.4 + 1.0 / 25 + 0.02, \
            "回绕统一起步时 pane%d 显示时间 %.3f 不在入点 0.4 附近" % (i, pt)
    assert abs(pts_at_start[0] - pts_at_start[1]) <= 1.0 / 25 + 1e-6, \
        "回绕起步两路不同步: %r" % (pts_at_start,)
    assert abs(clock_at_start - 0.4) < 0.06, \
        "栅栏完成瞬间时钟不应已走远: %.3f" % clock_at_start
    # 起步后两路同步前进
    assert pump(app, lambda: all((p.displayed_pts() or 0) > 0.45 for p in win.panes), 2), \
        "回绕起播后画面未前进"
    print("3. 入/出点回绕: 等两路首帧就绪统一起步 (pts=%s, clock=%.3f) OK"
          % (["%.3f" % x for x in pts_at_start], clock_at_start))
    win.pause()

    # ---- 4. 起步栅栏超时兜底: 个别分屏无首帧时也能放行时钟(不永久卡住) ----
    win._begin_start_barrier([0, 1])
    win.playing = True
    win._start_barrier_timer.setInterval(30)
    win._start_barrier_timer.start()
    clock_before = win._clock_t
    assert pump(app, lambda: win._start_barrier is None, 1), "起步栅栏超时未兜底"
    assert win._start_barrier_timer.isActive() is False
    win.playing = False
    print("4. 起步栅栏超时兜底 OK")

    vc.VideoSource._decode_at = orig_decode_at
    vc.VideoSource.request_resume = orig_resume
    win.close()
    win.deleteLater()
    import shutil
    shutil.rmtree(tmpdir, ignore_errors=True)
    print("ALL PASS")


if __name__ == "__main__":
    main()
