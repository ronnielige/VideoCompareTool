# -*- coding: utf-8 -*-
"""验证: 两个工具的帮助按钮 + F1 打开帮助对话框, 内容含功能项与快捷键。"""
import os
import sys

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PARENT = os.path.dirname(BASE)
sys.path.insert(0, BASE)
sys.path.insert(0, PARENT)
sys.path.insert(0, os.path.join(PARENT, 'image_compare'))

from PySide6.QtWidgets import QApplication, QDialog
from PySide6.QtCore import Qt

app = QApplication(sys.argv)

# 打桩: QDialog.exec 不阻塞, 记录调用的窗口标题
exec_calls = []


def fake_exec(self):
    exec_calls.append(self.windowTitle())
    self.accept()


QDialog.exec = fake_exec

# ---------------- 视频对比工具 ----------------
import video_compare as vc

win = vc.CompareWindow()
# 工具栏里的帮助按钮 (文字「？」, 点击弹帮助)
btns = [b for b in win.findChildren(type(win).__mro__[0].__bases__[0]) ]
from PySide6.QtWidgets import QPushButton
help_btns = [b for b in win.findChildren(QPushButton) if b.toolTip() and '使用帮助' in b.toolTip()]
assert len(help_btns) == 1, f'视频工具帮助按钮数量: {len(help_btns)}'
help_btns[0].click()
assert len(exec_calls) == 1 and '视频对比工具' in exec_calls[0], exec_calls
print('1. 视频工具「？」按钮 -> 帮助弹窗 OK:', exec_calls[0])

html = vc._HELP_HTML
for kw in ['快捷键', '空格', 'F11', 'AB 对比', '帧进', '缩放徽章', 'F1']:
    assert kw in html, f'视频帮助缺关键词: {kw}'
print('2. 视频帮助内容关键词齐全 OK')

# ---------------- 图片对比工具 ----------------
import image_compare as ic

win2 = ic.ImageCompareWindow() if hasattr(ic, 'ImageCompareWindow') else None
if win2 is None:
    # 找主窗口类
    cls = [c for c in vars(ic).values()
           if isinstance(c, type) and issubclass(c, __import__('PySide6.QtWidgets', fromlist=['QMainWindow']).QMainWindow)
           and c.__module__ == 'image_compare']
    win2 = cls[0]()
help_btns2 = [b for b in win2.findChildren(QPushButton) if b.toolTip() and '使用帮助' in b.toolTip()]
assert len(help_btns2) == 1, f'图片工具帮助按钮数量: {len(help_btns2)}'
help_btns2[0].click()
assert len(exec_calls) == 2 and '图片对比工具' in exec_calls[1], exec_calls
print('3. 图片工具「？」按钮 -> 帮助弹窗 OK:', exec_calls[1])

html2 = ic._HELP_HTML
for kw in ['快捷键', '空格', 'F11', '左右单屏', 'LR 自动对齐', 'Ctrl+B', '频域', 'F5']:
    assert kw in html2, f'图片帮助缺关键词: {kw}'
print('4. 图片帮助内容关键词齐全 OK')

print('ALL PASS')
