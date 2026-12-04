# -*- coding: utf-8 -*-
"""验证: 安装器 VC 运行库检测/下载失败降级/复制流程, 全程无报错弹窗路径。"""
import os
import shutil
import sys
import tempfile

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import installer as inst
from pathlib import Path
from PySide6.QtWidgets import QApplication

app = QApplication(sys.argv)

print('1. system_vc_ok / bundled_vc_ok 检测')
real_ok = inst.system_vc_ok()
assert real_ok is True, '开发机应已安装 VC 运行库'
# 模拟无运行库机器: SYSTEM32 指向空目录
saved = inst.SYSTEM32
inst.SYSTEM32 = tempfile.gettempdir()
assert inst.system_vc_ok() is False, '空 System32 应判定为未安装'
inst.SYSTEM32 = saved
# payload 自包含检测: 真实 dist
real_payload = Path(ROOT) / 'dist' / '视频对比工具'
if real_payload.is_dir():
    assert inst.bundled_vc_ok(real_payload) is True, \
        'dist/视频对比工具 应内置 PySide6/MSVCP140.dll'
else:
    print('   (dist 不存在, 跳过真实 payload 检测)')
print('   OK')

print('2. 构造含内置运行库的假 payload')
fake_src = Path(tempfile.mkdtemp(prefix='_vc_payload_'))
(fake_src / '_internal' / 'PySide6').mkdir(parents=True)
(fake_src / (inst.APP_NAME + '.exe')).write_bytes(b'MZ')
(fake_src / '_internal' / 'PySide6' / 'MSVCP140.dll').write_bytes(b'dll')
(fake_src / '_internal' / 'other.dat').write_bytes(b'x' * 1024)
assert inst.bundled_vc_ok(fake_src) is True
dst_root = Path(tempfile.mkdtemp(prefix='_vc_dst_'))
print('   OK')

print('3. 系统有运行库 -> 直接复制, 不走下载 (真实线程)')
win = inst.InstallerWindow()
win.dir_edit.setText(str(dst_root))
stages = []
inst.InstallWorker.system_vc_ok = staticmethod(lambda: True)
w1 = inst.InstallWorker(fake_src, dst_root)
w1.stage.connect(stages.append)
w1.start()
w1.wait(30000)
app.processEvents()
assert w1.isFinished()
assert 'copy' in stages and 'download' not in stages, stages
target = dst_root / inst.APP_NAME
assert (target / (inst.APP_NAME + '.exe')).is_file()
assert (target / '_internal' / 'PySide6' / 'MSVCP140.dll').is_file()
print('   stage=%s, 文件已复制 OK' % stages)

print('4. 系统缺运行库 + 下载失败 + payload 内置 -> 温和提示并继续安装')
stages2 = []
notes = []
fails = []
dones = []
inst.InstallWorker.system_vc_ok = staticmethod(lambda: False)
inst.VC_REDIST_URL = 'http://127.0.0.1:1/vc_redist.x64.exe'   # 立即连接失败
w2 = inst.InstallWorker(fake_src, dst_root)
w2.stage.connect(stages2.append)
w2.vc_note.connect(notes.append)
w2.failed.connect(fails.append)
w2.finished_ok.connect(dones.append)
w2.start()
w2.wait(60000)
app.processEvents()
assert w2.isFinished()
assert 'download' in stages2, stages2
assert not fails, fails
assert dones, '应继续完成复制'
assert notes and '已内置运行库' in notes[0], notes
print('   vc_note=%s OK' % notes[0])

print('5. 安装窗口状态文案映射')
win2 = inst.InstallerWindow()
win2._on_stage('check')
assert '检测系统组件' in win2.status.text()
win2._on_stage('download')
assert '正在下载' in win2.status.text() and 'VC' in win2.status.text()
win2._on_stage('vc')
assert '安装 VC 运行库' in win2.status.text()
win2._on_stage('copy')
assert '复制' in win2.status.text()
win2._on_progress(5 * 1048576, 25 * 1048576, 'VC 运行库下载')
assert 'MB' in win2.status.text()
win2._on_vc_note('测试提示')
assert win2.status.text() == '测试提示'
print('   OK')

print('6. 系统缺运行库 + payload 未内置 + 下载失败 -> failed (唯一报错路径)')
fails2 = []
w3 = inst.InstallWorker(fake_src_no_vc := Path(tempfile.mkdtemp(
    prefix='_vc_nopayload_')), dst_root)
(fake_src_no_vc / (inst.APP_NAME + '.exe')).write_bytes(b'MZ')
inst.InstallWorker.system_vc_ok = staticmethod(lambda: False)
w3.failed.connect(fails2.append)
w3.stage.connect(lambda s: None)
w3.start()
w3.wait(60000)
app.processEvents()
assert w3.isFinished()
assert fails2 and '下载 VC 运行库失败' in fails2[0], fails2
print('   failed=%s OK' % fails2[0][:40] + '...')

shutil.rmtree(fake_src, ignore_errors=True)
shutil.rmtree(dst_root, ignore_errors=True)
shutil.rmtree(fake_src_no_vc, ignore_errors=True)
print('ALL PASS')
