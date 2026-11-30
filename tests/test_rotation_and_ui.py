# -*- coding: utf-8 -*-
"""v18 验证: 列表路径悬浮 / 旋转视频 / 帮助按钮图标 / AB 对比按钮显隐。"""
import os
import sys
import time

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import video_compare as vc
from PySide6.QtWidgets import QApplication, QPushButton
from PySide6.QtCore import Qt

app = QApplication(sys.argv)
win = vc.CompareWindow()

ROKID = '//172.17.20.5/ForAVT/lr/stream/Rokid眼睛端夜视增强/地下停车场.mp4'
VIDS = [
    r'\\172.17.20.5\ForAVT\lr\stream\sr_validations\1080-50fps-京剧-梁红玉_Hitpaw.mp4',
    r'\\172.17.20.5\ForAVT\lr\stream\sr_validations\1080-50fps-京剧-梁红玉_Topaz.mp4',
    ROKID,
]

# ---------- 1. 列表悬浮显示绝对路径 ----------
win.add_paths(VIDS, rebuild=False)
w0 = win.videos[0]
assert w0.toolTip() == w0.path == VIDS[0], w0.toolTip()
assert VIDS[0] in w0.checkbox.toolTip()
print('1. 列表悬浮 tooltip = 绝对路径 OK')

# ---------- 4. AB 对比按钮显隐 ----------
btn = win.btn_split
# 清空默认勾选, 从 0 开始测显隐
win._batch_loading = True
for w in win.videos:
    w.checkbox.setChecked(False)
win._batch_loading = False
# 勾选 1 个
win.videos[0].checkbox.setChecked(True)
win.rebuild_panes()
assert not btn.isVisibleTo(win), '勾选1个时 AB 按钮应隐藏'
print('2. 勾选 1 个 -> AB 按钮隐藏 OK')

# 勾选 2 个
win.videos[1].checkbox.setChecked(True)
win.rebuild_panes()
assert btn.isVisibleTo(win), '勾选2个时 AB 按钮应显示'
assert btn.text() == '⇔ AB 对比', btn.text()
print('3. 勾选 2 个 -> AB 按钮显示, 文字「⇔ AB 对比」OK')

# 勾选 3 个
win.videos[2].checkbox.setChecked(True)
win.rebuild_panes()
assert not btn.isVisibleTo(win), '勾选3个时 AB 按钮应隐藏'
print('4. 勾选 3 个 -> AB 按钮隐藏 OK')

# ---------- 2. 旋转视频 ----------
meta = open_meta = vc.open_video_meta(ROKID)
assert meta['rotation'] == 90, f"rotation={meta['rotation']}"
assert meta['width'] == 2400 and meta['height'] == 1800, \
    f"meta 尺寸: {meta['width']}x{meta['height']} (应为 2400x1800)"
print('5. Rokid 视频旋转元数据 rotation=90, 显示尺寸 2400x1800 OK')

# 勾选回 2 个京剧 + 旋转视频单独验证解码
win.videos[2].checkbox.setChecked(False)
win.rebuild_panes()

win2 = vc.CompareWindow()
win2.add_paths([ROKID], rebuild=False)
win2._batch_loading = True
win2.videos[0].checkbox.setChecked(True)
win2._batch_loading = False
win2.rebuild_panes()
t0 = time.time()
arr = None
while time.time() - t0 < 15:
    app.processEvents()
    if win2.panes and win2.panes[0]._disp is not None:
        break
    time.sleep(0.01)
pane = win2.panes[0]
assert pane._disp is not None, '旋转视频未出帧'
pts, arr = pane._disp
assert arr.shape == (1800, 2400, 3), f'帧形状 {arr.shape} 应为 (1800,2400,3) 横屏'
print('6. 旋转视频解码帧形状 (1800,2400,3) = 转正后横屏 OK')

# 画面转正验证: 保存帧人工核对(上方应是天花板/管道)
try:
    import numpy as np
    small = arr[::8, ::8]
    from PIL import Image
    Image.fromarray(small).save('_rot_final_check.png')
    print('7. 帧已保存 _rot_final_check.png (人工核对方向)')
except Exception as e:
    print('7. 保存帧失败(不影响):', e)

# ---------- 3. 帮助按钮图标 ----------
help_btns = [b for b in win.findChildren(QPushButton)
             if b.toolTip() and '使用帮助' in b.toolTip()]
assert len(help_btns) == 1, f'帮助按钮数量 {len(help_btns)}'
hb = help_btns[0]
assert hb.text() == '', '帮助按钮不应有文字'
assert not hb.icon().isNull(), '帮助按钮应有图标'
assert hb.icon().availableSizes(), '图标应有可用尺寸'
print('8. 帮助按钮为纯图标(问号) 无文字 OK')

print('ALL PASS')
