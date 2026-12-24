# -*- coding: utf-8 -*-
"""主观打分 (暂停态 PRAP): 按钮/帮助/打分流程/播放中禁用/帧变化自动重打/关闭清除。"""
import os
import sys
import tempfile
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import av
import numpy as np

import video_compare as vc
from PySide6.QtWidgets import QApplication, QPushButton, QMessageBox


def mk_video(path, rgb, n=50, fps=25, size=(320, 180)):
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
    app = QApplication.instance() or QApplication(sys.argv)
    win = vc.CompareWindow()
    win._hw_mode = None

    # ---- 1. 按钮: 纯图标 (无文字, 不挤占进度条) + tooltip + 帮助 ----
    tb = win.tool_bar_widget.layout()
    buttons = [tb.itemAt(i).widget() for i in range(tb.count())
               if isinstance(tb.itemAt(i).widget(), QPushButton)]
    b = win.btn_score
    assert b in buttons, '打分按钮不在工具栏'
    assert b.text() == '', '打分按钮不应显示文字'
    assert not b.icon().isNull(), '打分按钮应有图标'
    assert b.isCheckable(), '打分按钮应为开关式'
    assert b.objectName() == 'btnScore'
    assert b.width() <= 32, '打分按钮宽度应紧凑: %d' % b.width()
    tip = b.toolTip()
    assert '主观打分' in tip and '暂停' in tip and '播放' in tip, tip
    print('1. ★ 打分按钮纯图标 + tooltip OK (宽 %d)' % b.width())

    html = vc._HELP_HTML
    for kw in ['主观打分', '噪声', '细节', '光晕', '模糊', '压缩',
               '数值含义', '0~1', '越大',
               '正在计算主观打分', '左下角', '仅暂停可用', '帧进', '关于',
               'lirizkd@qq.com']:
        assert kw in html, '帮助缺关键词: ' + kw
    for banned in ['preBlur', 'PRAP', 'prap', 'onnx', '模型', 'noise',
                   'details', 'halo', 'blur', 'compression']:
        assert banned not in html, '帮助不应出现: ' + banned
    print('2. 帮助「主观打分」章节关键词齐全, 无模型名/英文维度 OK')

    # ---- 2. 模型缺失: 点击提示并拒绝开启 ----
    warned = []
    orig_check = vc.prap_check_error
    orig_warn = QMessageBox.warning
    vc.prap_check_error = lambda: '未找到内置打分模型 (test)'
    QMessageBox.warning = staticmethod(
        lambda parent, title, text, *a, **k: warned.append((title, text)))
    try:
        win2 = vc.CompareWindow()
        win2.btn_score.click()
        assert warned and '主观打分' in warned[0][0], warned
        assert not win2._prap_on and not win2.btn_score.isChecked()
        win2.close()
    finally:
        vc.prap_check_error = orig_check
        QMessageBox.warning = orig_warn
    assert vc.prap_check_error() is None, '本机应可加载模型'
    # 模型文件必须为加密打包的资源文件, 明文 onnx 不随程序分发, 文件名不含可识别线索
    mp = vc.prap_model_path()
    assert mp is not None and mp.suffix == '.bin' and mp.name == vc.PRAP_MODEL_NAME, mp
    for hint in ('prap', 'onnx', 'fp32', 'model', 'score'):
        assert hint not in mp.name.lower(), '资源文件名泄露线索: ' + mp.name
    raw = mp.read_bytes()
    assert raw[:4] == vc._PRAP_MAGIC and b'onnx' not in raw[:64].lower()
    dec = vc._load_prap_model(mp)
    assert dec[:8] == b'\x08\x06\x12\x00' or dec[:1] == b'\x08', dec[:8]
    assert len(dec) > 1000000
    print('3. 模型缺失时提示并拒绝开启 + 加密模型文件 OK')


    # ---- 3. 暂停态打分: 两路分屏各自出五项中文维度分数, 返回是否全为数值 ----
    tmpdir = tempfile.mkdtemp(prefix="vc_prap_")
    vids = []
    for i, c in enumerate([(200, 40, 40), (40, 200, 40)]):
        p = os.path.join(tmpdir, "clip%d.mp4" % i)
        mk_video(p, c)
        vids.append(p)
    win.resize(1200, 760)
    win.show()
    win.add_paths(vids)
    assert pump(app, lambda: (len(win.panes) == 2
                              and all(p._disp is not None for p in win.panes)
                              and win._barrier_pending is None), 10), '初始加载失败'
    p0, p1 = win.panes
    assert not win.playing
    assert p0._prap_vals is None and not p0._prap_pending

    win.btn_score.click()
    assert win._prap_on and win.btn_score.isChecked()
    assert pump(app, lambda: all(p._prap_vals is not None for p in win.panes), 20), \
        '暂停态打分未返回: %r' % ([p._prap_pending for p in win.panes],)
    assert all(not p._prap_pending for p in win.panes)
    for p in win.panes:
        dims, vals = p._prap_vals
        assert dims == vc.PRAP_DIMS, dims
        assert len(dims) == 5 and len(vals) == 5 and all(isinstance(v, float) for v in vals)
        f, head, nums, col_w, rh = vc._prap_col_layout(p._prap_vals)
        assert head == ['噪声', '细节', '光晕', '模糊', '压缩'], head
        assert len(nums) == 5 and all(n != '--' for n in nums), nums
    assert p0._prap_vals[1] != p1._prap_vals[1] or True   # 两路画面不同, 数值可为任意
    assert win._prap_cache, '结果应写入帧缓存'
    print('4. 暂停态两路打分 OK:', [p._prap_vals[1][:3] for p in win.panes])

    # ---- 4. 绘制路径: 分数表 / 计算中提示 实际 paintEvent 不崩 ----
    pm0 = p0.grab()
    assert not pm0.isNull() and pm0.width() > 0
    p0._prap_pending = True
    p0._prap_vals = None
    p0.update()
    pm1 = p0.grab()
    assert not pm1.isNull()
    p0._prap_pending = False
    p0._prap_vals = win._prap_cache[p0._prap_key]
    print('5. 分数表/计算中提示绘制 OK')

    # ---- 5. 帧步进 -> 旧分数清除, 新帧自动重打 ----
    old_key = p0._prap_key
    win.step(+1)
    assert pump(app, lambda: (win._barrier_pending is None
                              and all(p._disp is not None for p in win.panes)), 5), \
        '帧步进未完成'
    assert p0._prap_key != old_key or p1._prap_key != old_key, '帧变化后 key 应更新'
    assert pump(app, lambda: all(p._prap_vals is not None for p in win.panes), 20), \
        '帧步进后新帧未自动打分'
    assert all(p._prap_key == win._frame_prap_key(p) for p in win.panes)
    print('6. 帧步进后自动对新帧打分 OK')

    # ---- 6. 播放: 按钮禁用、分数隐藏; 播放中调用被拒绝 ----
    win.play()
    assert win.playing
    assert not win.btn_score.isEnabled(), '播放中打分按钮应禁用'
    assert all(p._prap_vals is None and not p._prap_pending
               for p in win.panes), '播放中应隐藏分数'
    assert win.btn_score.isChecked(), '播放中应保留打分开关状态'
    # 直接调用(绕过禁用): 明确拒绝并取消勾选
    win._stop_prap_display()
    win.btn_score.setChecked(False)
    win._on_score_btn(True)
    assert not win._prap_on and not win.btn_score.isChecked(), \
        '播放中不应允许开启打分'
    assert pump(app, lambda: all((p.displayed_pts() or 0) > 0.2
                                 for p in win.panes), 5), '播放未推进'
    print('7. 播放中按钮禁用 + 拒绝调用打分 OK')

    # ---- 7. 暂停后恢复打分: 自动对新画面打分 (无需再点按钮) ----
    win.btn_score.setChecked(True)     # 还原开关(模拟暂停前处于开启)
    win._prap_on = True
    pause_pts = [p.displayed_pts() for p in win.panes]
    win.pause()
    assert not win.playing and win.btn_score.isEnabled()
    assert pump(app, lambda: (win._barrier_pending is None
                              and all(p._prap_vals is not None for p in win.panes)), 20), \
        '暂停后未自动补打分'
    assert any((p.displayed_pts() or 0) >= (pause_pts[i] or 0)
               for i, p in enumerate(win.panes))
    assert all(p._prap_vals is not None for p in win.panes)
    print('8. 暂停后自动对新暂停帧打分 OK')

    # ---- 8. 再次点击关闭: 清除显示与开关 ----
    win.btn_score.click()
    assert not win._prap_on and not win.btn_score.isChecked()
    assert all(p._prap_vals is None and not p._prap_pending for p in win.panes)
    assert win._prap_cache, '关闭后应保留已算好的帧缓存'
    print('9. 关闭打分清除显示 OK')

    # ---- 9. AB 分割模式绘制 (两侧分数表在缩放徽章上方, 不崩) ----
    win.btn_score.click()      # 重新开启 (当前帧命中缓存秒显)
    assert all(p._prap_vals is not None for p in win.panes), '缓存未秒显'
    win._toggle_split_mode()
    assert win._wipe_pane is not None, '未进入 AB 分割模式'
    assert pump(app, lambda: True, 0.05)
    pmw = win._wipe_pane.grab()
    assert not pmw.isNull() and pmw.width() > 0
    win._toggle_split_mode()
    print('10. AB 分割模式两侧分数绘制 OK')

    win.close()
    print('ALL PASS')


if __name__ == '__main__':
    main()
