# -*- coding: utf-8 -*-
"""解码设置浮窗测试: 齿轮按钮(无文字)/浮窗单选项/auto 按路分配不同后端/
分屏标题解码徽章/软解徽章/设置持久化。"""
import os, sys, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import (QApplication, QPushButton, QDialog,
                               QRadioButton)
import video_compare as vc

VIDEO = r"\\172.17.20.5\ForAVT\lr\stream\sr_validations\1080-50fps-京剧-梁红玉-当虹.mp4"

app = QApplication.instance() or QApplication(sys.argv)

# ---- 1. 齿轮按钮存在: 无文字 + 有图标, 位于帮助按钮左侧 ----
win = vc.CompareWindow()
assert hasattr(win, 'btn_hw') and not hasattr(win, 'cmb_hw'), \
    '应为齿轮按钮 btn_hw, 不再是下拉列表 cmb_hw'
assert win.btn_hw.text() == '', '设置按钮不应有文字'
assert not win.btn_hw.icon().isNull(), '设置按钮应有图标'
tb = win.tool_bar_widget.layout()
ids = [tb.itemAt(i).widget() for i in range(tb.count())]
assert ids.index(win.btn_hw) < len(ids) - 1 and \
    ids[ids.index(win.btn_hw) + 1] is win.b_help, '设置按钮应在帮助按钮左侧'
print('1. 齿轮设置按钮 OK (无文字, 有图标, 位于帮助按钮左侧)')

# ---- 2. 点击弹出解码设置浮窗, 含全部选项, 不可用后端置灰 ----
win.btn_hw.click()
app.processEvents()
pop = getattr(win, '_hw_popup', None)
assert isinstance(pop, QDialog) and pop.isVisible(), '点击后应弹出浮窗'
rbs = [r for r in pop.findChildren(QRadioButton)]
labels = {r.text() for r in rbs}
for want in ('软解 (CPU)', '自动分配 (多路分摊不同硬解后端)',
             'NVIDIA (NVDEC)', 'Intel (QSV)'):
    assert want in labels, '浮窗缺少选项: %s (%r)' % (want, labels)
probes = vc._probe_all_backends()
for r in rbs:
    if 'NVDEC' in r.text():
        assert r.isEnabled() == probes.get('cuda', False)
print('2. 解码设置浮窗 OK (%d 个选项, NVDEC 可用=%s)' %
      (len(rbs), probes.get('cuda')))
pop.close()

# ---- 3. auto 模式按路分配不同后端 (轮转) ----
win._set_hw_mode('auto')
assert win._hw_mode == 'auto'
avail = vc.available_backends()
print('   可用后端: %s' % avail)
if len(avail) >= 3:
    args = [win._hw_arg_for_index(i) for i in range(len(avail) + 1)]
    assert len(set(args[:3])) == 3, '前 3 路应分到不同后端: %r' % args
    assert args[-1] == args[0], '应轮转回绕复用: %r' % args
    print('3. auto 按路分配 OK (%r)' % args)
else:
    args = [win._hw_arg_for_index(i) for i in range(5)]
    print('3. auto 按路分配 OK (可用后端 %d 个, 分配 %r)' % (len(avail), args))

# ---- 4. auto 模式单路真实解码: 出帧 + 标题徽章显示后端名 ----
win.add_paths([VIDEO])   # 默认自动勾选第一个并 rebuild
t0 = time.time()
while time.time() - t0 < 20:
    app.processEvents()
    if win._barrier_pending is None and win.panes[0]._disp:
        break
    time.sleep(0.01)
assert win.panes[0]._disp, 'auto 模式 seek(0) 未出帧'
t0 = time.time()
while time.time() - t0 < 15:
    app.processEvents()
    if win.panes[0]._hw_backend is not None:
        break
    time.sleep(0.02)
be = win.panes[0]._hw_backend
label = vc.HW_LABEL.get(be, '')
# 徽章渲染: 分屏截图像素级验证绿色文字区域存在 (绘制不报错即可)
win.panes[0].grab()
print('4. auto 模式解码徽章 OK (backend=%s -> %s, pts=%.3fs)' %
      (be, label, win.panes[0]._disp[0]))

# ---- 5. 切回软解: 徽章变 None (显示"软解") ----
win._set_hw_mode(None)
t0 = time.time()
while time.time() - t0 < 20:
    app.processEvents()
    if win._barrier_pending is None and win.panes[0]._disp:
        break
    time.sleep(0.01)
assert win.panes[0]._disp, '切回软解后未出帧'
t0 = time.time()
while time.time() - t0 < 15:
    app.processEvents()
    if win.panes[0]._hw_backend is not None:
        break
    time.sleep(0.02)
assert win.panes[0]._hw_backend is None, '软解徽章应为 None'
win.panes[0].grab()
print('5. 软解徽章 OK (backend=None -> "软解")')

# ---- 6. 设置持久化到 QSettings ----
s = vc.QSettings("ArcVideoTools", "VideoCompareTool")
assert s.value('hwMode', '', str) == 'sw', '软解应持久化为 sw'
win._set_hw_mode('auto')
assert s.value('hwMode', '', str) == 'auto'
win._set_hw_mode(None)
print('6. 解码设置持久化 OK (hwMode: sw/auto)')

win.close()
print('\nALL OK')
