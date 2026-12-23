# -*- coding: utf-8 -*-
"""勾选变化时增量复用分屏回归: 勾选新增/取消勾选/排序不再重建已有解码源。

覆盖: 播放中勾第4路不打断前3路; 取消中间一路下标重排后画面继续;
暂停态增删只定位新路; 暂停->勾选新增->播放 原有分屏原地续播。
"""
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
    tmpdir = tempfile.mkdtemp(prefix="vc_reuse_")
    vids = []
    colors = [(200, 40, 40), (40, 200, 40), (40, 40, 200),
              (200, 200, 40), (200, 40, 200)]
    for i, c in enumerate(colors):
        p = os.path.join(tmpdir, "clip%d.mp4" % i)
        mk_video(p, c)
        vids.append(p)

    # 按解码源对象统计 _decode_at(seek) 调用次数
    dec_calls = {}
    orig_decode_at = vc.VideoSource._decode_at

    def counting_decode_at(self, ctn, st, tb, t):
        dec_calls[id(self)] = dec_calls.get(id(self), 0) + 1
        return orig_decode_at(self, ctn, st, tb, t)

    vc.VideoSource._decode_at = counting_decode_at
    resume_hits = []
    orig_resume = vc.VideoSource.request_resume

    def counting_resume(self, t):
        r = orig_resume(self, t)
        if r:
            resume_hits.append(id(self))
        return r

    vc.VideoSource.request_resume = counting_resume

    app = QApplication.instance() or QApplication(sys.argv)
    win = vc.CompareWindow()
    win._hw_mode = None
    win.resize(1200, 760)
    win.show()
    try:
        win.add_paths(vids, rebuild=False)
        win._batch_loading = True
        for w in win.videos:
            w.checkbox.setChecked(False)
        for w in win.videos[:3]:
            w.checkbox.setChecked(True)
        win._batch_loading = False
        win.rebuild_panes()
        assert pump(app, lambda: (len(win.panes) == 3
                                  and all(p._disp is not None for p in win.panes)
                                  and win._barrier_pending is None), 10), "初始 3 路加载失败"

        # ---- 1. 播放中勾选第 4 路: 前三路不暂停/不重建/不重新定位 ----
        win.seek_all(0.0)
        assert pump(app, lambda: win._barrier_pending is None, 5)
        win.play()
        assert pump(app, lambda: all((p.displayed_pts() or 0) > 0.25
                                     for p in win.panes), 5), "三路未开始播放"
        old3 = list(win.panes)
        old_srcs = [p.source for p in old3]
        old_pts = [p.displayed_pts() for p in old3]
        counts_before = {id(s): dec_calls.get(id(s), 0) for s in old_srcs}
        pause_calls = []
        orig_pause = win.pause

        def spy_pause():
            pause_calls.append(1)
            orig_pause()

        win.pause = spy_pause
        try:
            win.videos[3].checkbox.setChecked(True)   # 触发 on_video_checked -> rebuild_panes
        finally:
            win.pause = orig_pause
        assert pause_calls == [], "播放中勾选新视频不应调用 pause()"
        assert win.playing and win._tick.isActive(), "播放态被中断"
        assert len(win.panes) == 4, len(win.panes)
        assert win.panes[:3] == old3, "原有前三路分屏对象被重建"
        assert [p.source for p in win.panes[:3]] == old_srcs, "已有解码源被重建"
        assert win.panes[3] not in old3, "第 4 路应新建分屏"
        for s in old_srcs:
            assert dec_calls.get(id(s), 0) == counts_before[id(s)], \
                "原有解码源被重新定位(多出 _decode_at)"
            assert s.mode == "playing", s.mode
        # 第 4 路从当前时钟起播并出帧, 原有 3 路画面继续前进不回退
        assert pump(app, lambda: (all(p._disp is not None for p in win.panes)
                                  and win.panes[3].source.mode == "playing"), 5), \
            "新增第 4 路未起播"
        assert pump(app, lambda: all((p.displayed_pts() or 0) > old_pts[i] + 0.05
                                     for i, p in enumerate(win.panes[:3])), 3), \
            "原有三路画面未继续推进"
        new_pts = win.panes[3].displayed_pts() or -1
        assert new_pts >= old_pts[0], \
            "新增分屏应从当前时钟附近起播, 实际 pts=%.3f < 旧画面 %.3f" % (
                new_pts, old_pts[0])
        print("1. 播放中勾选第 4 路: 原有 3 路解码源对象不变/未 pause/未重新定位/画面续播, "
              "新路从当前时钟起播 OK")

        # ---- 2. 播放中取消中间一路: 下标重排, 其余复用并继续播 ----
        keep_ids = [id(win.panes[0]), id(win.panes[2]), id(win.panes[3])]
        keep_srcs = [win.panes[0].source, win.panes[2].source, win.panes[3].source]
        pts1 = [p.displayed_pts() for p in win.panes]
        counts_before = {id(s): dec_calls.get(id(s), 0) for s in keep_srcs}
        win.videos[1].checkbox.setChecked(False)      # 取消第 2 路
        assert len(win.panes) == 3, len(win.panes)
        assert [id(p) for p in win.panes] == keep_ids, "取消中间一路后其余分屏对象应复用且顺序正确"
        assert [p.source for p in win.panes] == keep_srcs
        for i, p in enumerate(win.panes):
            assert p.idx == i, "分屏下标未重排: pane.idx=%d 位置=%d" % (p.idx, i)
            assert p.source.idx == i, "解码源下标未重排: src.idx=%d 位置=%d" % (
                p.source.idx, i)
        exp_paths = [w.path for w in win.checked_widgets()]
        assert [p.meta["path"] for p in win.panes] == exp_paths, \
            "分屏/元数据错位: %r vs %r" % ([p.meta["path"] for p in win.panes], exp_paths)
        for s in keep_srcs:
            assert dec_calls.get(id(s), 0) == counts_before[id(s)], \
                "取消一路导致其余路重新定位"
        assert win.playing and win._tick.isActive()
        # 画面继续推进(且下标重排后帧信号仍路由到正确分屏)
        assert pump(app, lambda: all((p.displayed_pts() or 0) >
                                     [pts1[0], pts1[2], pts1[3]][i] + 0.05
                                     for i, p in enumerate(win.panes)), 3), \
            "取消一路后其余分屏画面未继续推进(帧信号路由异常?)"
        print("2. 播放中取消中间一路: 其余分屏与解码源复用/下标重排/画面继续推进 OK")

        # ---- 3. 暂停态勾选新增: 只定位新路, 原有暂停分屏不重载 ----
        win.pause()
        assert pump(app, lambda: all(p.source._parked for p in win.panes), 3)
        clock_p = win._clock_t
        assert pump(app, lambda: all(p.displayed_pts() is not None
                                     for p in win.panes), 2)
        paused_panes = list(win.panes)
        paused_srcs = [p.source for p in paused_panes]
        paused_disp = [(p.displayed_pts(), p._disp[1]) for p in paused_panes]
        counts_before = {id(s): dec_calls.get(id(s), 0) for s in paused_srcs}
        # 第 2 路(之前被取消的)重新勾上 = 暂停态新增
        win.videos[1].checkbox.setChecked(True)
        assert len(win.panes) == 4
        assert win.panes[0] == paused_panes[0] and win.panes[2] == paused_panes[1] \
            and win.panes[3] == paused_panes[2], "暂停态勾选新增应复用原有分屏"
        assert win.panes[1] not in paused_panes
        for s in paused_srcs:
            assert dec_calls.get(id(s), 0) == counts_before[id(s)], \
                "暂停态新增勾选导致原有分屏重新 seek"
        assert not win.playing, "暂停态勾选不应自动开始播放"
        assert pump(app, lambda: win._barrier_pending is None
                    and win.panes[1]._disp is not None, 5), "新增分屏未在暂停态定位出帧"
        newpts = win.panes[1].displayed_pts() or -1
        assert abs(newpts - clock_p) <= 0.1, \
            "新增分屏应定位到当前时钟 %.3f, 实际 %.3f" % (clock_p, newpts)
        for p, (dpts, darr) in zip(paused_panes, paused_disp):
            assert p.displayed_pts() == dpts and p._disp[1] is darr, \
                "原有暂停分屏画面被重置/重载"
        print("3. 暂停态勾选新增: 原有分屏不重新 seek/画面不变, 仅新增路定位到当前时钟 OK")

        # ---- 4. 暂停 -> (已勾选新增) -> 播放: 原有分屏原地续播, 不重新定位 ----
        # 此时 4 路中 3 路为暂停停车现场, 1 路为刚 seek 过的新路
        counts_before = {id(s): dec_calls.get(id(s), 0) for s in paused_srcs}
        resume_hits.clear()
        win.play()
        assert set(resume_hits) == {id(s) for s in paused_srcs}, \
            "原有暂停分屏应原地续播: %r" % (resume_hits,)
        for s in paused_srcs:
            assert dec_calls.get(id(s), 0) == counts_before[id(s)], \
                "原有暂停分屏续播时被重新定位"
        assert pump(app, lambda: all((p.displayed_pts() or 0) > clock_p + 0.03
                                     for p in win.panes), 5), "四路未同步推进"
        print("4. 暂停(含新增路)->播放: 原有分屏原地续播不走 seek, 四路一起推进 OK")

        # ---- 5. 排序复用: 调整勾选顺序时解码源不重建, 下标/画面跟随新顺序 ----
        win.pause()
        assert pump(app, lambda: all(p.source._parked for p in win.panes), 3)
        checked = list(win.panes)
        checked_srcs = [p.source for p in win.panes]
        vlist = win.videos
        # 把列表顺序反过来(仅反转勾选中的行)后重建
        old_order = list(vlist)
        checked_w = [w for w in old_order if w.checkbox.isChecked()]
        rest_w = [w for w in old_order if not w.checkbox.isChecked()]
        reordered = list(reversed(checked_w)) + rest_w
        win.videos[:] = reordered
        win.rebuild_panes()
        assert len(win.panes) == len(checked)
        assert [p.source for p in win.panes] == list(reversed(checked_srcs)), \
            "排序后应复用同一批解码源并按新顺序排列"
        assert [p.idx for p in win.panes] == list(range(len(win.panes)))
        assert [p.source.idx for p in win.panes] == list(range(len(win.panes)))
        exp_paths = [w.path for w in win.checked_widgets()]
        assert [p.meta["path"] for p in win.panes] == exp_paths
        print("5. 排序重建: 解码源复用不重建, 顺序/下标同步更新 OK")
    finally:
        vc.VideoSource._decode_at = orig_decode_at
        vc.VideoSource.request_resume = orig_resume
        win.close()
        win.deleteLater()
        import shutil
        shutil.rmtree(tmpdir, ignore_errors=True)

    print("ALL PASS")


if __name__ == "__main__":
    main()
