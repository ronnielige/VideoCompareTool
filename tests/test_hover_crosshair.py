# -*- coding: utf-8 -*-
"""v22.16 验证: 单击分屏不再帧步进 + 双击纯缩放切换 + 跨屏定位准星。

回归背景:
1. 单击分屏 左键=帧退/右键=帧进, 误触太多且双击缩放时夹带步进效果;
2. 参照图片对比工具, 鼠标所在分屏的内容点在其他分屏画橙色准星。
"""
import os, sys, time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

import video_compare as vc
from PySide6.QtCore import Qt, QPointF, QEvent
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication

app = QApplication(sys.argv)
win = vc.CompareWindow()
win.resize(1200, 800)
win.show()

VIDS = [
    r"\\172.17.20.5\ForAVT\lr\stream\sr_validations\1080-50fps-京剧-梁红玉_Hitpaw.mp4",
    r"\\172.17.20.5\ForAVT\lr\stream\sr_validations\1080-50fps-京剧-梁红玉_Topaz.mp4",
]
win.add_paths(VIDS, rebuild=False)
win.rebuild_panes()

t0 = time.time()
while time.time() - t0 < 15:
    app.processEvents(); time.sleep(0.02)
    if (len(win.panes) == 2 and all(p._disp is not None for p in win.panes)
            and win._barrier_pending is None):
        break
assert len(win.panes) == 2 and all(p._disp is not None for p in win.panes), \
    '分屏未加载出帧'
p0, p1 = win.panes

steps = []
win.step = lambda d: steps.append(d)


def click(pane, pos, button):
    app.sendEvent(pane, QMouseEvent(QEvent.MouseButtonPress, pos, button,
                                    button, Qt.NoModifier))
    app.sendEvent(pane, QMouseEvent(QEvent.MouseButtonRelease, pos, button,
                                    Qt.NoButton, Qt.NoModifier))


# ---- 1. 单击分屏: 不再帧步进 ----
click(p0, QPointF(200, 150), Qt.LeftButton)
click(p0, QPointF(200, 150), Qt.RightButton)
assert steps == [], '单击分屏仍在帧步进: %s' % steps
print('1. 单击分屏无动作 OK')

# ---- 2. 双击: 只切缩放, 不夹带步进 ----
fit0 = win.vs.fit
click(p0, QPointF(200, 150), Qt.LeftButton)
app.sendEvent(p0, QMouseEvent(QEvent.MouseButtonDblClick, QPointF(200, 150),
                              Qt.LeftButton, Qt.LeftButton, Qt.NoModifier))
app.sendEvent(p0, QMouseEvent(QEvent.MouseButtonRelease, QPointF(200, 150),
                              Qt.LeftButton, Qt.NoButton, Qt.NoModifier))
assert win.vs.fit != fit0, '双击未切换缩放模式 (%s -> %s)' % (fit0, win.vs.fit)
assert steps == [], '双击夹带帧步进: %s' % steps
print('2. 双击纯缩放切换 OK (fit %s -> %s)' % (fit0, win.vs.fit))

# ---- 3. 跨屏准星: 移动鼠标 -> 其他分屏有准星, 本屏没有 ----
app.sendEvent(p0, QMouseEvent(QEvent.MouseMove, QPointF(300, 120),
                              Qt.NoButton, Qt.NoButton, Qt.NoModifier))
app.processEvents()
assert p1._hover_ref is not None, 'p1 未收到准星位置'
assert p0._hover_ref is None, 'p0 不应给自己画准星'
# 参考坐标换算回 p1 的 widget 坐标, 与 p0 的 widget 坐标应对应同一内容点
ref = p1._hover_ref
pos_in_p1 = p1._ref_to_pos(ref)
pos_in_p0 = p0._ref_to_pos(ref)
print('   ref=%s, p0 坐标=%.1f/%.1f, p1 坐标=%.1f/%.1f' %
      (ref, pos_in_p0.x(), pos_in_p0.y(), pos1x := pos_in_p1.x(),
       pos_in_p1.y()))
# 内容点一致性: 两屏 widget 坐标分别反映同一虚拟坐标 (roundtrip 验证)
rt = p0._ref_to_pos(p0._pos_to_ref(QPointF(300, 120)))
assert abs(rt.x() - 300) < 0.5 and abs(rt.y() - 120) < 0.5, \
    'ref 往返换算偏差过大: %s' % rt
print('3. 跨屏准星广播 + 坐标往返一致 OK')

# ---- 4. 鼠标离开分屏 -> 清除所有准星 ----
app.sendEvent(p0, QEvent(QEvent.Leave))
app.processEvents()
assert p1._hover_ref is None, 'Leave 后 p1 准星未清除'
assert p0._hover_ref is None
print('4. 鼠标离开清除准星 OK')

# ---- 5. AB 对比模式: WipePane 也参与准星广播 ----
win._split_mode = True
win.rebuild_panes()
t0 = time.time()
while time.time() - t0 < 15:
    app.processEvents(); time.sleep(0.02)
    if win._wipe_pane is not None:
        break
assert win._wipe_pane is not None, '分割视图未创建'
wp = win._wipe_pane
app.sendEvent(wp, QMouseEvent(QEvent.MouseMove, QPointF(wp.width() / 2, 100),
                              Qt.NoButton, Qt.NoButton, Qt.NoModifier))
app.processEvents()
# 分割视图广播 -> 隐藏分屏收到 (隐藏不绘制, 但坐标机制一致)
assert p1._hover_ref is not None or win.panes[0]._hover_ref is not None, \
    'WipePane 广播未送达分屏'
# 反向: 分屏隐藏不收鼠标, 直接调 set_hover 验证 WipePane 绘制端
wp.set_hover(wp._pos_to_ref(QPointF(80, 80)))
assert wp._hover_ref is not None
print('5. AB 分割视图准星广播 OK')
print('ALL OK')
