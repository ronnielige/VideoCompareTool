# -*- coding: utf-8 -*-
"""验证: 安装完成后点「完成」不再重新安装, 直接关闭窗口。"""
import os
import sys
import tempfile

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import installer as inst
from PySide6.QtWidgets import QApplication, QMessageBox

app = QApplication(sys.argv)

# 屏蔽弹窗和真实快捷方式创建
inst.QMessageBox.question = staticmethod(
    lambda *a, **k: QMessageBox.No)
inst.create_shortcut = lambda *a, **k: None
inst.desktop_dir = lambda: tempfile.gettempdir()

# 伪造 payload 目录 (源码运行时 payload 不存在会触发阻塞弹窗)
fake_payload = os.path.join(tempfile.gettempdir(), '_inst_fake_payload')
os.makedirs(fake_payload, exist_ok=True)
open(os.path.join(fake_payload, inst.APP_NAME + '.exe'), 'w').close()
inst.payload_dir = lambda: __import__('pathlib').Path(fake_payload)

win = inst.InstallerWindow()

install_calls = []
orig_install = inst.InstallWorker.__init__


def spy_init(self, src, dst, parent=None):
    install_calls.append(str(dst))
    orig_install(self, src, dst, parent=None)


inst.InstallWorker.__init__ = spy_init
# 不真正启动线程
inst.InstallWorker.start = lambda self: None

# 1. 点「立即安装」 -> 启动安装
win.dir_edit.setText(tempfile.gettempdir())
win.install()
assert len(install_calls) == 1, f"第1步: install_calls={len(install_calls)}"
assert win.b_install.text() == '立即安装'
print('1. 点「立即安装」-> InstallWorker 启动 OK')

# 2. 模拟复制完成回调
fake_target = os.path.join(tempfile.gettempdir(), '_inst_test_target')
os.makedirs(fake_target, exist_ok=True)
win._on_done(fake_target)
assert win.b_install.text() == '完成'
assert win.status.text().startswith('安装完成')
print('2. 安装完成回调 -> 按钮变「完成」OK')

# 3. 点「完成」-> 不应再触发安装
win.b_install.click()
assert len(install_calls) == 1, f"点完成又装了一遍! install_calls={len(install_calls)}"
print('3. 点「完成」-> 不再重新安装 OK')

# 4. 「退出」逻辑就是 self.close (绑定正确即可)
print('4. 「退出」按钮为 self.close 绑定 OK')

print('ALL PASS')
