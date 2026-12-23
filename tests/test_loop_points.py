# -*- coding: utf-8 -*-
"""v22.17 验证: 进度条悬浮时间提示 + 入/出点循环播放。

交互设计(不加按钮):
- 鼠标悬浮进度条 -> 上方浮窗显示该位置时间点 + 右键操作提示
- 右键设入点 -> 再右键设出点(须在入点之后) -> 播放在两点间循环;
  已设满时再次右键 = 清除并重设入点
- 左键按住竖线拖动移动; 悬浮竖线顶部出现 ✕ 操作条, 点击删除单个/全部
"""
import os, sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

import video_compare as vc
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import Qt, QPointF, QEvent, QRect
from PySide6.QtGui import QMouseEvent, QPixmap

app = QApplication(sys.argv)


def x_for_sec(s, slider):
    """时刻 s -> 滑条横坐标 (groove 线性映射)。"""
    g = slider._groove_rect()
    return g.x() + (s / 60.0) * g.width()


def press(s, x, btn=Qt.LeftButton, y=18.0):
    ev = QMouseEvent(QEvent.MouseButtonPress, QPointF(x, y), QPointF(x, y),
                     btn, btn, Qt.NoModifier)
    s.mousePressEvent(ev)


def move(s, x, y=18.0):
    ev = QMouseEvent(QEvent.MouseMove, QPointF(x, y), QPointF(x, y),
                     Qt.NoButton, Qt.NoButton, Qt.NoModifier)
    s.mouseMoveEvent(ev)


def release(s, x, btn=Qt.LeftButton, y=18.0):
    ev = QMouseEvent(QEvent.MouseButtonRelease, QPointF(x, y), QPointF(x, y),
                     btn, Qt.NoButton, Qt.NoModifier)
    s.mouseReleaseEvent(ev)


# ---- 1. 悬浮提示: 时间点 + 右键提示 ----
win = vc.CompareWindow()
win.resize(1200, 800)
win.show()
app.processEvents()

s = vc.SeekSlider(Qt.Horizontal)
s.win = win
s.setRange(0, 60000)     # 60s
s.resize(600, 22)
s.show()
app.processEvents()

from PySide6.QtWidgets import QToolTip
mid_x = x_for_sec(30.0, s)
move(s, mid_x)
tip = QToolTip.text()
assert '00:30' in tip, '悬浮未显示时间点: %r' % tip
assert '右键: 设置入点' in tip, '未提示右键设入点: %r' % tip
print('1. 悬浮提示时间点 OK: %r' % tip.splitlines()[0])

# ---- 2. 右键循环设置: 入点 -> 出点 -> 清除重设 ----
win.slider.win = win
win.slider_fs.win = win
win.duration = 60.0
win.slider.setRange(0, 60000)
win.slider.setMinimumWidth(600)   # offscreen 下工具栏挤压到 15px, 给足宽度
app.processEvents()
assert win.slider.width() >= 400, 'slider 宽度不足: %d' % win.slider.width()

sl = win.slider
x_in = x_for_sec(5.0, sl)
press(sl, x_in, Qt.RightButton); release(sl, x_in, Qt.RightButton)
assert win._loop_in is not None and abs(win._loop_in - 5.0) < 0.2, win._loop_in
assert win._loop_out is None
assert abs(sl._marker_x('in') - x_for_sec(5.0, sl)) < 3, '标记位置映射偏差'

x_out = x_for_sec(12.0, sl)
press(sl, x_out, Qt.RightButton); release(sl, x_out, Qt.RightButton)
assert abs(win._loop_out - 12.0) < 0.2, win._loop_out
assert win._loop_active(), '循环未激活'

# 出点点在入点之前 -> 视为移动入点
x2 = x_for_sec(2.0, sl)
press(sl, x2, Qt.RightButton); release(sl, x2, Qt.RightButton)
assert abs(win._loop_in - 2.0) < 0.2 and win._loop_out is None, \
    '入点前的右键应移动入点: %s/%s' % (win._loop_in, win._loop_out)

# 再设出点, 第三次右键 -> 清除并重设入点
press(sl, x_out, Qt.RightButton); release(sl, x_out, Qt.RightButton)
press(sl, x_for_sec(8.0, sl), Qt.RightButton)
release(sl, x_for_sec(8.0, sl), Qt.RightButton)
assert abs(win._loop_in - 8.0) < 0.2 and win._loop_out is None
print('2. 右键设置循环 入->出->重设 OK')

# ---- 3. 拖动移动竖线 + 间隔钳制 ----
x_in8 = x_for_sec(8.0, sl)
press(sl, x_in8)                      # 左键命中入点竖线(下半段) -> 开始拖动
assert sl._mk_drag == 'in', '未进入标记拖动: %r' % sl._mk_drag
move(sl, x_for_sec(7.0, sl))
release(sl, x_for_sec(7.0, sl))
assert abs(win._loop_in - 7.0) < 0.2, win._loop_in

# 补设出点 (右键)
press(sl, x_for_sec(12.0, sl), Qt.RightButton)
release(sl, x_for_sec(12.0, sl), Qt.RightButton)
assert win._loop_active()

# 拖出点越过入点 -> 被钳到 in+0.1
press(sl, x_for_sec(12.0, sl))
move(sl, x_for_sec(3.0, sl))          # 想拖到 3s < in(7s)
release(sl, x_for_sec(3.0, sl))
assert abs(win._loop_out - 7.1) < 0.15, '出点未钳制: %s' % win._loop_out

# 拖入点越过出点 -> 钳到 out-0.1
press(sl, x_for_sec(7.0, sl))
move(sl, x_for_sec(9.5, sl))
release(sl, x_for_sec(9.5, sl))
assert abs(win._loop_in - 7.0) < 0.15, '入点未钳制: %s' % win._loop_in
print('3. 竖线拖动移动 + 间隔钳制 OK (in=%.2f out=%.2f)' %
      (win._loop_in, win._loop_out))

# ---- 4. 悬浮竖线 ✕ 操作条: 单删 + 全删 ----
win._loop_marker_moved('out', 12.0)   # 拉开出点间距, 两条操作条不再重叠
move(sl, x_for_sec(7.0, sl))          # 悬浮入点竖线
assert sl._hover_marker == 'in'
chips = sl._chip_actions('in')
assert chips and any('入点' in c[0] for c in chips), chips
assert any(c[1] == 'all' for c in chips), '两点齐全时应有 ✕ 全部'
tip = QToolTip.text()
assert '左键按住拖动' not in tip and '点击顶部 ✕' in tip and '入点' in tip, tip
# 点击 ✕ 出点 (顶部 y<14 热区) -> 只删出点
move(sl, x_for_sec(12.0, sl), y=7)
chips = sl._chip_actions('out')
r_out = [r for label, act, r in chips if act == 'one'][0]
press(sl, r_out.center().x(), y=7)
assert win._loop_out is None and win._loop_in is not None, '应只删出点'
# 恢复出点, 点 ✕ 全部
press(sl, x_for_sec(12.0, sl), Qt.RightButton)
release(sl, x_for_sec(12.0, sl), Qt.RightButton)
assert win._loop_active()
move(sl, x_for_sec(12.0, sl), y=7)
chips = sl._chip_actions('out')
r_all = [r for label, act, r in chips if act == 'all'][0]
press(sl, r_all.center().x(), y=7)
assert win._loop_in is None and win._loop_out is None, '应全删'
print('4. ✕ 操作条单删/全删 OK')

# ---- 5. 循环播放: 越过出点回到入点 ----
win._loop_in, win._loop_out = 5.0, 10.0

class StubSource:
    mode = 'idle'
    def __init__(self): self.played = []
    def request_play(self, t): self.played.append(('play', t))
    def decoded_pts(self): return 10.5   # 已解码超前于时钟(贴近真实播放)

class StubPane:
    idx = 0
    _status = 'ready'
    _play_t0 = None
    def __init__(self):
        self.source = StubSource()
    def display_at(self, t): return False
    def needs_frame(self, t): return False

stub = StubPane()
win._active_panes = lambda: [(stub, {'fps': 25.0})]
win.duration = 60.0

# play 起点在区间外 -> 从入点开始
win.pause()
win._clock_t = 20.0
win.play()
assert abs(win._clock_t - 5.0) < 1e-6, 'play 未跳到入点: %s' % win._clock_t
assert stub.source.played and abs(stub.source.played[-1][1] - 5.0) < 1e-6
win.pause()

# _on_tick 越过出点 -> 时钟回入点 + 各路 request_play(入点) + 等首帧栅栏同步起步
win.pause()
win._clock_t = 9.995
win.playing = True
win._last_tick_ms = win._elapsed.elapsed() - 1000  # dt 钳到上限 0.1s
stub.source.played.clear()
win._on_tick()
assert abs(win._clock_t - 5.0) < 1e-6, win._clock_t
assert stub.source.played == [('play', 5.0)], \
    '回绕应让各路重新定位到入点: %r' % (stub.source.played,)
assert win._start_barrier == {0}, \
    '回绕应进入起步栅栏(等所有分屏首帧就绪): %r' % (win._start_barrier,)
assert win.playing, '回绕后应保持播放态'
win._finish_start_barrier()          # 所有分屏首帧就绪 -> 统一起步
assert win._start_barrier is None
win.pause()
print('5. 循环播放 OK: 越过出点(%0.2f) -> 回到入点(%.2f), 首帧就绪后统一起步' %
      (win._loop_out, win._clock_t))

# ---- 6. 绘制不崩溃 + 全屏条共享状态 ----
win._loop_in, win._loop_out = 5.0, 10.0
win.slider_fs.setRange(0, 60000)
win.slider_fs.resize(500, 22)
app.processEvents()
assert abs(win.slider_fs._marker_x('out') - x_for_sec(10.0, win.slider_fs)) < 3, \
    '全屏条标记位置未共享'
for w in (win.slider, win.slider_fs):
    pm = QPixmap(w.size())
    w.render(pm)
win._loop_delete(None)
assert not win._loop_active()
print('6. 标记绘制 + 全屏条共享状态 OK')
print('ALL OK')
