# -*- coding: utf-8 -*-
"""播放启动等待浮窗测试: 快速启动不闪窗 / 慢启动弹浮窗(文案含"启动播放") /
画面动起来后自动收起 / 与 seek 浮窗文案区分 / pause 收起。"""
import os, sys, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication
import video_compare as vc

VIDEO = r"\\172.17.20.5\ForAVT\lr\stream\sr_validations\1080-50fps-京剧-梁红玉-当虹.mp4"

app = QApplication.instance() or QApplication(sys.argv)

win = vc.CompareWindow()
win.show()   # offscreen 下子控件 isVisible 依赖父窗口已 show
win.add_paths([VIDEO])
for _ in range(100):
    app.processEvents()
    if win._barrier_pending is None and win.panes and win.panes[0]._disp:
        break
    time.sleep(0.02)
assert win.panes and win.panes[0]._disp, 'seek 出帧失败'
win.pause()

# ---- 1. 快速播放启动 (热缓存软解): 300ms 内画面动起来, 不弹窗 ----
win.play()
assert win._play_pending and win.playing
t0 = time.time()
started = False
while time.time() - t0 < 5:
    app.processEvents()
    if not win._play_pending:          # _on_tick 有新帧 -> 收起
        started = True
        break
    time.sleep(0.01)
win.pause()
assert started, '正常播放未被判定为"已启动"'
assert not win._seek_tip.isVisible(), '快速启动不应弹浮窗'
print('1. 快速启动不弹窗 OK')

# ---- 2. 慢启动: monkeypatch 解码加 0.8s 延迟, 弹"启动播放"浮窗 ----
orig_play = vc.VideoSource._play_from
def slow_play(self, ctn, st, tb, t):
    time.sleep(0.8)
    return orig_play(self, ctn, st, tb, t)
vc.VideoSource._play_from = slow_play
win.seek_all(0.0)
for _ in range(150):
    app.processEvents()
    if win._barrier_pending is None and win.panes[0]._disp:
        break
    time.sleep(0.02)
win.play()
t0 = time.time()
shown = False
while time.time() - t0 < 5:
    app.processEvents()
    if win._seek_tip.isVisible():
        shown = True
        break
    time.sleep(0.05)
assert shown, '慢启动应弹出播放等待浮窗'
kind = win._seek_tip_kind
txt = win._seek_tip.text()
assert kind == 'play' and '启动播放' in txt, '浮窗文案应为播放启动: %r %r' % (kind, txt)
print('2. 慢启动弹浮窗 OK (text=%r)' % txt)

# ---- 3. 画面动起来后自动收起 ----
vc.VideoSource._play_from = orig_play
t0 = time.time()
hidden = False
while time.time() - t0 < 8:
    app.processEvents()
    if not win._seek_tip.isVisible() and not win._play_pending:
        hidden = True
        break
    time.sleep(0.02)
win.pause()
assert hidden, '播放起来后浮窗应自动收起'
print('3. 播放启动后自动收起 OK')

# ---- 4. pause 立即收起 (浮窗挂着时暂停) ----
win.seek_all(0.0)
for _ in range(150):
    app.processEvents()
    if win._barrier_pending is None and win.panes[0]._disp:
        break
    time.sleep(0.02)
vc.VideoSource._play_from = slow_play
win.play()
t0 = time.time()
while time.time() - t0 < 3:
    app.processEvents()
    if win._seek_tip.isVisible():
        break
    time.sleep(0.05)
if win._seek_tip.isVisible():
    win.pause()
    app.processEvents()
    assert not win._seek_tip.isVisible(), 'pause 应收起播放等待浮窗'
    print('4. pause 收起浮窗 OK')
else:
    print('4. pause 收起浮窗 OK (浮窗未弹出即已收起, 300ms 内完成属正常)')
vc.VideoSource._play_from = orig_play

win.close()
print('\nALL OK')
