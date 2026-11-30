# -*- coding: utf-8 -*-
"""v22.14 验证: 进度条单击 groove 直接跳转到对应位置。

回归背景: 默认 QSlider 点击滑轨只会翻页步进, 且不触发 pressed/released
信号链, 单击无法跳转; 只有拖拽滑块才能 seek。SeekSlider 拦截 groove
单击 -> 置值 + emit sliderPressed/sliderReleased, 复用拖拽 seek 链。
"""
import os, sys, time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

import video_compare as vc
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import Qt, QPointF, QEvent
from PySide6.QtGui import QMouseEvent

app = QApplication(sys.argv)

# ---- 1. 纯控件级: 单击 groove 位置 -> 值跟随, pressed/released 发出 ----
s = vc.SeekSlider(Qt.Horizontal)
s.setRange(0, 10000)
s.resize(400, 22)
s.show()
app.processEvents()
groove_x_mid = 200   # 控件中部

events = []
s.sliderPressed.connect(lambda: events.append('pressed'))
s.valueChanged.connect(lambda v: events.append(('value', v)))
s.sliderReleased.connect(lambda: events.append('released'))

def click(x):
    ev = QMouseEvent(QEvent.MouseButtonPress, QPointF(x, 10),
                     QPointF(x, 10), Qt.LeftButton, Qt.LeftButton,
                     Qt.NoModifier)
    s.mousePressEvent(ev)
    rel = QMouseEvent(QEvent.MouseButtonRelease, QPointF(x, 10),
                      QPointF(x, 10), Qt.LeftButton, Qt.NoButton,
                      Qt.NoModifier)
    s.mouseReleaseEvent(rel)
    app.processEvents()

click(groove_x_mid)
vals = [e[1] for e in events if isinstance(e, tuple)]
assert vals, '单击 groove 未触发 valueChanged: %s' % events
assert abs(vals[-1] - 5000) < 300, '跳转位置偏差过大: %s' % vals[-1]
assert 'pressed' in events and 'released' in events, events
print('1. 单击 groove 跳转 OK: value=%d (期望~5000), 信号=%s' %
      (vals[-1], [e if isinstance(e, str) else e[0] for e in events]))

# ---- 2. 点击滑块手柄上: 保持原生拖拽 (不走 click-jump 分支) ----
from PySide6.QtWidgets import QStyle, QStyleOptionSlider
opt = QStyleOptionSlider()
s.initStyleOption(opt)
hr = s.style().subControlRect(QStyle.CC_Slider, opt, QStyle.SC_SliderHandle, s)
hcx = hr.center().x()
s.setValue(5000)
app.processEvents()
press = QMouseEvent(QEvent.MouseButtonPress, QPointF(hcx, 10),
                    QPointF(hcx, 10), Qt.LeftButton, Qt.LeftButton,
                    Qt.NoModifier)
s.mousePressEvent(press)
assert s._click_jump is False, '点击手柄误入 click-jump 分支'
rel = QMouseEvent(QEvent.MouseButtonRelease, QPointF(hcx, 10),
                  QPointF(hcx, 10), Qt.LeftButton, Qt.NoButton,
                  Qt.NoModifier)
s.mouseReleaseEvent(rel)
print('2. 点击滑块手柄保持原生行为 OK (手柄中心 x=%d)' % hcx)

# ---- 3. 集成: CompareWindow 主条单击 -> seek_all 被调用 ----
win = vc.CompareWindow()
win.resize(1200, 800)
win.show()
app.processEvents()
seeks = []
win.seek_all = lambda t: seeks.append(t)
win.slider.setRange(0, 60000)   # 60s
win.slider.setValue(0)
win.slider.setMinimumWidth(600)   # offscreen 下布局挤压, 手动给足宽度
app.processEvents()
assert win.slider.width() >= 400, 'slider 宽度不足: %d' % win.slider.width()
sx = int(win.slider.width() * 0.5)
ev = QMouseEvent(QEvent.MouseButtonPress, QPointF(sx, 10), QPointF(sx, 10),
                 Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
win.slider.mousePressEvent(ev)
ev2 = QMouseEvent(QEvent.MouseButtonRelease, QPointF(sx, 10),
                  QPointF(sx, 10), Qt.LeftButton, Qt.NoButton, Qt.NoModifier)
win.slider.mouseReleaseEvent(ev2)
app.processEvents()
assert seeks, '主条单击未触发 seek_all'
assert abs(seeks[-1] - 30.0) < 0.5, '集成跳转位置偏差: %s' % seeks[-1]
print('3. 主条单击 -> seek_all(%.2fs) OK' % seeks[-1])
print('ALL OK')
