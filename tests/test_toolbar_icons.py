# -*- coding: utf-8 -*-
"""工具栏改造回归: 播放/帧步进纯图标, 适配/100% 按钮移除但快捷键保留。"""
import os
import sys
import inspect

os.environ['QT_QPA_PLATFORM'] = 'offscreen'
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import video_compare as vc
from PySide6.QtWidgets import QApplication, QPushButton
from PySide6.QtGui import QShortcut

app = QApplication.instance() or QApplication([])
win = vc.CompareWindow()
tb = win.tool_bar_widget.layout()
buttons = [tb.itemAt(i).widget() for i in range(tb.count())
           if isinstance(tb.itemAt(i).widget(), QPushButton)]

# ---- 1. 播放 / 前后帧: 无文字, 有图标 ----
for name, tip_kw in (('btnPlay', '播放'), ('btnPrevFrame', '后退'),
                     ('btnNextFrame', '前进')):
    found = [b for b in buttons if b.objectName() == name]
    assert len(found) == 1, '缺少按钮 ' + name
    b = found[0]
    assert b.text() == '', name + ' 不应有文字'
    assert not b.icon().isNull(), name + ' 应有图标'
    assert tip_kw in b.toolTip(), name + ' 应保留快捷键提示'
    assert not b.icon().isNull() and b.iconSize().width() >= 16
print('1. 播放/帧步进按钮: 纯图标 + tooltip 快捷键 OK')

# ---- 2. 适配(F) / 100%(1) 按钮已移除 ----
for b in buttons:
    assert '适配' not in (b.text() + b.toolTip()), '适配按钮仍存在'
    assert '100%' not in (b.text() + b.toolTip()), '100% 按钮仍存在'
print('2. 适配/100% 按钮已移除 OK')

# ---- 3. F / 1 快捷键仍在 ----
seqs = [s.key().toString() for s in win.findChildren(QShortcut)]
for key in ('F', '1', 'Space', 'Left', 'Right'):
    assert key in seqs, '快捷键丢失: ' + key
print('3. F / 1 等快捷键保留 OK')

# ---- 4. 主题切换后帧步进图标重画 ----
old = win._btn_prev.icon().cacheKey()
win.theme_ctl.toggle()
assert win._btn_prev.icon().cacheKey() != old, '主题切换后帧图标未刷新'
assert not win._btn_prev.icon().isNull()
win.theme_ctl.toggle()   # 恢复原主题
print('4. 帧步进图标跟随主题 OK')

# ---- 5. 播放/暂停切图标而非切文字 ----
for method in (vc.CompareWindow.play, vc.CompareWindow.pause):
    src = inspect.getsource(method)
    assert 'self.btn_play.setIcon' in src, method.__name__ + ' 应切图标'
    assert 'self.btn_play.setText' not in src, method.__name__ + ' 不应再切文字'
assert win.btn_play.text() == ''
print('5. 播放/暂停切换图标 OK')

print('ALL PASS')
