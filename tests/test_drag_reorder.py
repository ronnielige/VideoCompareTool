# -*- coding: utf-8 -*-
"""v22.15 验证: 左栏视频列表拖动重排修复 + 左键长按拖动手势。

回归背景:
1. dropEvent 里同步 clear()/重建列表 —— 拖拽机制仍持有列表项引用,
   use-after-free 导致列表空白 + APP 闪退 (用户用右键长按拖动复现);
2. 行被 item widget 整个盖住, 视图收不到鼠标事件, 左键拖动拉不起来。
"""
import os, sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

import video_compare as vc
from PySide6.QtCore import Qt, QMimeData, QPointF, QEvent
from PySide6.QtGui import QDropEvent, QMouseEvent
from PySide6.QtWidgets import QApplication

app = QApplication(sys.argv)
win = vc.CompareWindow()

VIDS = [
    r"\\172.17.20.5\ForAVT\lr\stream\sr_validations\1080-50fps-京剧-梁红玉_Hitpaw.mp4",
    r"\\172.17.20.5\ForAVT\lr\stream\sr_validations\1080-50fps-京剧-梁红玉_Topaz.mp4",
    r"\\172.17.20.5\ForAVT\lr\stream\sr_validations\1080-50fps-京剧-梁红玉-当虹.mp4",
]
win.add_paths(VIDS, rebuild=False)
lst = win.video_list


def order():
    return [w.path for w in win.videos]


def row_paths():
    return [lst.itemWidget(lst.item(i)).path for i in range(lst.count())]


import gc


def gc_stable():
    """gc 后行 widget 必须全部健在 (clear() 删 widget 复用悬垂对象是闪退根因)。"""
    gc.collect()
    app.processEvents()
    for i in range(lst.count()):
        w = lst.itemWidget(lst.item(i))
        assert w is not None, '第 %d 行 widget 被 GC/C++ 释放!' % i
        assert w.checkbox is not None


class FakeDrop(QDropEvent):
    """source() 返回指定 widget 的 QDropEvent 替身 (原生 source 只认 QDrag)。

    注意: QDropEvent 不接管 mime data 所有权, 必须在 Python 侧持有引用,
    否则 md 被 GC 后 C++ 侧悬垂, e.mimeData() 段闪退。
    """

    def __init__(self, pos, md, src):
        super().__init__(pos, Qt.MoveAction, md, Qt.NoButton, Qt.NoModifier)
        self._md = md            # 持引用防 GC
        self._src = src

    def source(self):
        return self._src


def fake_drop(src_row, pos=QPointF(10, 5)):
    md = QMimeData()
    md.setData(vc.VideoList.MIME, str(src_row).encode())
    return FakeDrop(pos, md, lst)


# ---- 1. dropEvent 不再同步清空列表 (闪退根因) ----
before = order()
lst.dropEvent(fake_drop(2))          # 第 3 行拖到第 1 行上半 -> 移到最前
assert order() == before, 'dropEvent 内被同步重建了!'
assert lst.count() == 3, 'dropEvent 内列表被清空!'
for _ in range(20):
    app.processEvents()
assert order()[0].endswith('当虹.mp4'), '第3行应移到最前: %s' % [p[-9:] for p in order()]
assert row_paths() == order(), '列表 UI 行与 videos 数据不同步'
gc_stable()
print('1. dropEvent 异步重建 + 排序正确 + gc 后行健在 OK: %s' %
      [p[-9:] for p in order()])

# ---- 2. 行 widget 左键长按拖动手势 -> dragStart ----
P = lambda x, y: QPointF(float(x), float(y))
fired = []
w0 = lst.itemWidget(lst.item(0))
w0.dragStart.connect(lambda w_: fired.append(w_))
orig_srd = lst.start_row_drag          # 保存真方法供第 5 节恢复
# 替身: 避免 QDrag.exec 阻塞
lst.start_row_drag = lambda w_, pos=None: fired.append(w_)
cb = w0.checkbox
app.sendEvent(cb, QMouseEvent(QEvent.MouseButtonPress, P(5, 5),
                              Qt.LeftButton, Qt.LeftButton, Qt.NoModifier))
for dx in range(0, 30, 6):
    app.sendEvent(cb, QMouseEvent(QEvent.MouseMove, P(5 + dx, 5),
                                  Qt.NoButton, Qt.LeftButton, Qt.NoModifier))
assert fired and fired[-1] is w0, '勾选框上长按拖动未触发 dragStart'
app.sendEvent(cb, QMouseEvent(QEvent.MouseButtonRelease, P(29, 5),
                              Qt.LeftButton, Qt.NoButton, Qt.NoModifier))
assert not w0.checkbox.isChecked(), '拖拽结束的 release 误触了勾选!'
print('2. 勾选框区域左键长按拖动 OK')

# ---- 3. 行背景 (非勾选框) 也能拖 ----
fired.clear()
app.sendEvent(w0, QMouseEvent(QEvent.MouseButtonPress, P(2, 2),
                              Qt.LeftButton, Qt.LeftButton, Qt.NoModifier))
for dx in range(0, 30, 6):
    app.sendEvent(w0, QMouseEvent(QEvent.MouseMove, P(2 + dx, 2),
                                  Qt.NoButton, Qt.LeftButton, Qt.NoModifier))
assert fired and fired[-1] is w0, '行背景长按拖动未触发 dragStart'
app.sendEvent(w0, QMouseEvent(QEvent.MouseButtonRelease, P(26, 2),
                              Qt.LeftButton, Qt.NoButton, Qt.NoModifier))
print('3. 行背景左键长按拖动 OK')

# ---- 4. 普通单击仍正常勾选 (第 0 行 未勾选态) ----
assert not w0.checkbox.isChecked(), '第 0 行初始应为未勾选'
app.sendEvent(w0.checkbox, QMouseEvent(QEvent.MouseButtonPress, P(5, 5),
                                       Qt.LeftButton, Qt.LeftButton, Qt.NoModifier))
app.sendEvent(w0.checkbox, QMouseEvent(QEvent.MouseButtonRelease, P(5, 5),
                                       Qt.LeftButton, Qt.NoButton, Qt.NoModifier))
app.processEvents()
assert w0.checkbox.isChecked(), '单击不再勾选, 手势误伤了点击!'
print('4. 普通单击勾选不受影响 OK')

# ---- 5. start_row_drag 生成携带源行号的自定义拖拽 ----


class FakeDrag:
    instances = []

    def __init__(self, src):
        self.src = src
        self.mime = None
        self.action = None
        FakeDrag.instances.append(self)

    def setMimeData(self, md):
        self.mime = md

    def exec(self, action):
        self.action = action
        return Qt.IgnoreAction


vc.QDrag = FakeDrag
lst.start_row_drag = orig_srd
lst.start_row_drag(win.videos[2])
d = FakeDrag.instances[-1]
assert d.mime.hasFormat(vc.VideoList.MIME), 'MIME 缺失'
assert bytes(d.mime.data(vc.VideoList.MIME)) == b'2', '源行号错'
assert lst.currentRow() == 2, '拖拽起手未选中源行'
vc.QDrag = __import__('PySide6.QtGui', fromlist=['QDrag']).QDrag
print('5. start_row_drag MIME/行号 OK')

# ---- 6. 再排一次往返不崩 ----
lst.dropEvent(fake_drop(2))          # 第 3 行 (Topaz) 拖到最前
for _ in range(20):
    app.processEvents()
assert order()[0].endswith('Topaz.mp4'), '第二次排序失败: %s' % order()
assert row_paths() == order()
assert lst.count() == 3
gc_stable()
print('6. 二次拖动往返 + gc 后行健在 OK')
print('ALL OK')
