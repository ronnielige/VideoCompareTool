# -*- coding: utf-8 -*-
"""
两个对比工具共用的 macOS 风格主题模块。

对外接口:
    build_qss(theme)      生成整套 QSS (theme = 'light' / 'dark')
    load_theme()          读取用户上次选择的主题
    save_theme(theme)     记住主题选择
    get_colors()          供 paintEvent 自绘使用的当前配色
    ThemeController       一键切换按钮控制器

接入方式(两个工具保持一致):
    from ui_theme import ThemeController, build_qss, load_theme
    app.setStyle('Fusion')
    app.setStyleSheet(build_qss(load_theme()))
    # 窗口 __init__ 内:
    self.theme_ctl = ThemeController(app)
    tool_layout.addWidget(self.theme_ctl.make_button(self))
"""
from string import Template
import os
import tempfile

from PySide6.QtCore import Qt, QSettings, QSize, QPoint, QRectF, QResource
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap, QPolygon
from PySide6.QtWidgets import QApplication, QPushButton

# 勾选框的对勾图标: QSS 一旦给 indicator 设了 border/background 就会接管
# 绘制、丢掉 Qt 原生的勾, 必须用 image 提供。这里内嵌一个 rcc 资源(白色勾
# PNG, 258 字节), 注册为 :/checkmark.png, 无外部文件依赖, 打包后同样可用。
_CHECKMARK_RCC = (
    b'\x71\x72\x65\x73\x00\x00\x00\x03\x00\x00\x00\xd6\x00\x00\x00\x18'
    b'\x00\x00\x00\xb6\x00\x00\x00\x00\x00\x00\x00\x9a\x89\x50\x4e\x47'
    b'\x0d\x0a\x1a\x0a\x00\x00\x00\x0d\x49\x48\x44\x52\x00\x00\x00\x10'
    b'\x00\x00\x00\x10\x08\x06\x00\x00\x00\x1f\xf3\xff\x61\x00\x00\x00'
    b'\x09\x70\x48\x59\x73\x00\x00\x0f\x61\x00\x00\x0f\x61\x01\xa8\x3f'
    b'\xa7\x69\x00\x00\x00\x4c\x49\x44\x41\x54\x38\x8d\x63\x60\x18\x79'
    b'\xe0\x3f\x14\xc0\xf8\x4c\xa4\x6a\x46\x17\x63\x24\x47\x33\x23\x23'
    b'\x23\x5c\x1f\x49\x2e\xc0\x06\xe0\x26\xc1\x6c\x40\x36\x9d\x90\xed'
    b'\x58\x5d\x80\xee\x4f\x7c\x9a\x51\x5c\x80\x4d\x31\x21\xcd\x18\x06'
    b'\x60\x73\x01\xc9\x06\x60\x33\x04\x97\x66\xbc\x00\x3d\xc1\x0c\x63'
    b'\x00\x00\xe2\x68\x37\xf4\x26\x64\xbf\xd4\x00\x00\x00\x00\x49\x45'
    b'\x4e\x44\xae\x42\x60\x82\x00\x0d\x0b\x5d\x12\x87\x00\x63\x00\x68'
    b'\x00\x65\x00\x63\x00\x6b\x00\x6d\x00\x61\x00\x72\x00\x6b\x00\x2e'
    b'\x00\x70\x00\x6e\x00\x67\x00\x00\x00\x00\x00\x02\x00\x00\x00\x01'
    b'\x00\x00\x00\x01\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00'
    b'\x00\x00\x00\x00\x00\x01\x00\x00\x00\x00\x00\x00\x01\xa2\x2f\xb1'
    b'\x9b\x2f'
)


def _register_checkmark():
    """把内嵌的 rcc 注册到 Qt 资源系统 (幂等)。"""
    try:
        from PySide6.QtCore import QFile
        if QFile.exists(':/checkmark.png'):
            return
        path = os.path.join(tempfile.gettempdir(), '_comparetools_checkmark.rcc')
        with open(path, 'wb') as f:
            f.write(_CHECKMARK_RCC)
        QResource.registerResource(path)
    except Exception:
        pass  # 图标注册失败不影响功能, 只是选中态没有白勾


_register_checkmark()

LIGHT = 'light'
DARK = 'dark'
_THEME_KEY = 'ui/theme'
_ORG = 'ArcVideo'
_APP = 'CompareTools'
_FONT = '"Segoe UI", "Microsoft YaHei UI", "PingFang SC", sans-serif'

# 当前主题(供自绘代码查询), 切换后由 ThemeController 更新
_CURRENT = {'theme': LIGHT}


# ---------------------------------------------------------------- 配色表
_PALETTES = {
    LIGHT: dict(
        window='#f5f5f7', panel='#f2f2f7', toolbar='#fbfbfc',
        surface='#ffffff', surface_hover='#f0f4fa', surface_pressed='#e4ecf7',
        text='#1d1d1f', text_2='#6e6e73', text_3='#9a9aa0',
        border='#e3e3e6', border_strong='#cfcfd4',
        accent='#007aff', accent_hover='#0062cc', accent_soft='#e8f1ff',
        accent_text='#0066cc', selected='#e5efff',
        groove='#e3e3e6', scroll_handle='#c7c7cc',
        tooltip_bg='rgba(28, 28, 30, 238)', tooltip_fg='#f5f5f7',
        status_bg='#f5f5f7',
        canvas_bg='#1c1c1e', overlay_bg='rgba(0, 0, 0, 155)',
        overlay_text='#f2f2f7',
    ),
    DARK: dict(
        window='#1c1c1e', panel='#232325', toolbar='#2c2c2e',
        surface='#3a3a3c', surface_hover='#48484a', surface_pressed='#555558',
        text='#f5f5f7', text_2='#a1a1a6', text_3='#7c7c81',
        border='#3a3a3c', border_strong='#545458',
        accent='#0a84ff', accent_hover='#409cff', accent_soft='#1b3a5c',
        accent_text='#64b5ff', selected='#22456b',
        groove='#48484a', scroll_handle='#636366',
        tooltip_bg='rgba(60, 60, 62, 242)', tooltip_fg='#f5f5f7',
        status_bg='#1c1c1e',
        canvas_bg='#141416', overlay_bg='rgba(0, 0, 0, 175)',
        overlay_text='#f5f5f7',
    ),
}


def load_theme():
    """读取用户上次选择的主题, 非法值回落到浅色。"""
    try:
        value = QSettings(_ORG, _APP).value(_THEME_KEY, LIGHT)
        return value if value in (LIGHT, DARK) else LIGHT
    except Exception:
        return LIGHT


def save_theme(theme):
    try:
        QSettings(_ORG, _APP).setValue(_THEME_KEY, theme)
        QSettings(_ORG, _APP).sync()
    except Exception:
        pass


def colors(theme=None):
    return _PALETTES.get(theme or _CURRENT['theme'], _PALETTES[LIGHT])


def get_colors():
    """当前主题的配色字典(浅拷贝), 供 paintEvent 自绘使用。"""
    return dict(colors())


# ---------------------------------------------------------------- QSS 模板
_TPL = Template('''
* { font-family: $font; font-size: 13px; }
QMainWindow, QDialog { background: $window; color: $text; }
QWidget { color: $text; }

/* ---------- 按钮: 淡边框 + 圆角, hover 才浮现底色 ---------- */
QPushButton {
    background: $surface; color: $text;
    border: 1px solid $border; border-radius: 6px;
    padding: 5px 12px; min-height: 20px;
}
QPushButton:hover  { background: $surface_hover; border-color: $border_strong; }
QPushButton:pressed { background: $surface_pressed; }
QPushButton:disabled { color: $text_3; background: $window; border-color: $border; }
QPushButton:focus { outline: none; }
QPushButton:checked { background: $accent; color: #ffffff; border-color: $accent; }
QPushButton:checked:hover { background: $accent_hover; }

/* 主操作按钮 */
QPushButton#btnPlay {
    background: $accent; color: #ffffff; border-color: $accent; font-weight: 600;
}
QPushButton#btnPlay:hover { background: $accent_hover; border-color: $accent_hover; }
QPushButton#btnPlay:pressed { background: $accent_hover; }

/* 纯图标按钮: 收紧左右 padding, 固定宽度下图标才不被挤小 */
QPushButton#btnPlay, QPushButton#btnPrevFrame, QPushButton#btnNextFrame,
QPushButton#btnReset {
    padding: 4px 6px;
}

/* 次级强调按钮 */
QPushButton#btnSplit { padding: 5px 8px; }
QPushButton#btnFs, QPushButton#btnSplit:checked {
    background: $accent_soft; color: $accent_text; border-color: $border;
}
QPushButton#btnFs:hover { background: $surface_hover; }

/* 主观打分按钮 (星形纯图标): 收紧 padding; 播放中禁用时不保留高亮蓝底 */
QPushButton#btnScore { padding: 4px 6px; }
QPushButton#btnScore:disabled {
    background: $window; border-color: $border; color: $text_3;
}

/* 主题切换按钮: 无边框图标按钮 */
QPushButton#btnTheme {
    background: transparent; border: none; padding: 3px; margin: 0;
}
QPushButton#btnTheme:hover { background: $surface_hover; border-radius: 6px; }
QPushButton#btnTheme:pressed { background: $surface_pressed; border-radius: 6px; }

/* 左栏折叠按钮 */
QPushButton#btnToggleLeft {
    background: transparent; border: none; color: $text_2;
    padding: 3px 7px; font-size: 15px;
}
QPushButton#btnToggleLeft:hover { background: $surface_hover; border-radius: 6px; }

/* ---------- 列表: 卡片式 ---------- */
QListWidget {
    background: $surface; border: 1px solid $border; border-radius: 8px;
    padding: 4px; outline: 0;
}
QListWidget::item { padding: 5px 8px; margin: 1px 2px; border-radius: 6px; color: $text; }
QListWidget::item:hover { background: $surface_hover; }
QListWidget::item:selected { background: $selected; color: $accent_text; }

/* setItemWidget 的整行控件不可再挤内边距, 否则文字被裁 */
QListWidget#videoList::item, QListWidget#folderList::item { padding: 0px 2px; margin: 0px; }

/* 列表行删除按钮: 透明底 + hover 淡红 (视频工具为文字, 图片工具为自绘图标) */
QPushButton#btnRemove {
    background: transparent; border: none; border-radius: 10px; padding: 0;
    color: $text_3;
}
QPushButton#btnRemove:hover { color: #e24b4a; background: rgba(229, 75, 74, 70); }

/* ---------- 勾选框 ---------- */
QCheckBox { color: $text; spacing: 8px; background: transparent; }
/* 勾选框必须显式画出边框, 否则部分主题下只剩一个孤立的对勾, 用户看不出哪里能点 */
QCheckBox::indicator {
    width: 16px; height: 16px;
    border: 1.5px solid $border_strong;
    border-radius: 4px;
    background: $surface;
}
QCheckBox::indicator:hover { border-color: $accent; }
QCheckBox::indicator:checked {
    background: $accent;
    border-color: $accent;
    image: url(:/checkmark.png);
}
QRadioButton { color: $text; spacing: 6px; }

/* ---------- 左栏 / 工具栏 / 标签 ---------- */
QFrame#leftPanel { background: $panel; border: none; border-right: 1px solid $border; }
QFrame#toolBar { background: $toolbar; border: none; border-bottom: 1px solid $border; }
/* 画布容器固定深色, 与分屏底色一致, 不随浅色/深色主题变化 */
QWidget#paneHost { background: $canvas_bg; }
QLabel#sectionLabel {
    color: $text_2; font-size: 11px; font-weight: 600; padding: 2px;
}
QLabel#timeLabel { color: $text; font-family: Consolas, monospace; font-size: 12px; }
QLabel#zoomChip {
    background: $accent_soft; color: $accent_text; border: none;
    border-radius: 11px; padding: 4px 12px; font-weight: 600;
}
QLabel#seekTip {
    background: $tooltip_bg; color: $tooltip_fg; border: none;
    padding: 8px 14px; border-radius: 8px; font-size: 13px;
}
QLabel#hintText { color: $text_2; font-size: 11px; }

/* ---------- 进度条: 细轨道 + 圆形滑块 ---------- */
QSlider::groove:horizontal { height: 5px; background: $groove; border-radius: 3px; }
QSlider::sub-page:horizontal { background: $accent; border-radius: 3px; }
QSlider::add-page:horizontal { background: $groove; border-radius: 3px; }
QSlider::handle:horizontal {
    width: 14px; height: 14px; margin: -5px 0;
    background: #ffffff; border: 1px solid $border_strong; border-radius: 7px;
}
QSlider::handle:horizontal:hover { background: $accent_soft; border-color: $accent; }
QSlider::handle:horizontal:pressed { background: $accent; }

/* ---------- 状态栏 / 分隔手柄 ---------- */
QStatusBar { background: $status_bg; color: $text_2; border-top: 1px solid $border; }
QStatusBar::item { border: none; }
QSplitter::handle { background: $panel; }
QSplitter::handle:hover { background: $accent_soft; }

/* ---------- 滚动条 ---------- */
QScrollBar:vertical { background: transparent; width: 10px; margin: 2px; }
QScrollBar::handle:vertical { background: $scroll_handle; border-radius: 4px; min-height: 30px; }
QScrollBar::handle:vertical:hover { background: $text_3; }
QScrollBar:horizontal { background: transparent; height: 10px; margin: 2px; }
QScrollBar::handle:horizontal { background: $scroll_handle; border-radius: 4px; min-width: 30px; }
QScrollBar::handle:horizontal:hover { background: $text_3; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }

/* ---------- 提示气泡 / 内容区 ---------- */
QToolTip {
    background: $tooltip_bg; color: $tooltip_fg; border: none;
    padding: 6px 9px; border-radius: 6px; font-size: 12px;
}
QTextBrowser { background: $surface; color: $text; border: 1px solid $border; border-radius: 8px; }

/* ---------- 弹出菜单 / 下拉框: 必须显式配色, 否则深色下白底白字 ---------- */
QMenu {
    background: $surface; color: $text;
    border: 1px solid $border_strong; border-radius: 8px;
    padding: 5px 5px;
}
QMenu::item {
    background: transparent; color: $text;
    padding: 6px 20px 6px 24px; border-radius: 6px;
}
QMenu::item:selected { background: $selected; color: $accent_text; }
QMenu::item:disabled { color: $text_3; }
QMenu::separator { height: 1px; background: $border; margin: 4px 8px; }
/* 菜单勾选框: QSS 接管 indicator 后必须自己画框和勾, 否则可勾选项左侧一片空白 */
QMenu::indicator {
    width: 14px; height: 14px; left: 6px;
    border: 1.5px solid $border_strong; border-radius: 3px;
    background: $surface;
}
QMenu::indicator:hover { border-color: $accent; }
QMenu::indicator:checked {
    background: $accent; border-color: $accent;
    image: url(:/checkmark.png);
}
QComboBox {
    background: $surface; color: $text; border: 1px solid $border;
    border-radius: 6px; padding: 4px 10px; min-height: 20px;
}
QComboBox:hover { background: $surface_hover; border-color: $border_strong; }
QComboBox:focus { border-color: $accent; }
QComboBox:disabled { color: $text_3; background: $window; }
QComboBox::drop-down { border: none; width: 22px; }
QComboBox QAbstractItemView {
    background: $surface; color: $text;
    border: 1px solid $border_strong; border-radius: 6px;
    selection-background-color: $selected; selection-color: $accent_text;
    outline: 0;
}

/* ---------- 非原生 QFileDialog (文件夹多选/保存等): 内部控件必须跟随主题 ----------
   默认 Fusion 对话框内部视图/输入框用系统浅色 palette, 深色主题下会白底浅字看不清 */
QFileDialog { background: $window; color: $text; }
QFileDialog QLabel { color: $text; background: transparent; }
QFileDialog QLineEdit {
    background: $surface; color: $text; border: 1px solid $border_strong;
    border-radius: 6px; padding: 4px 8px;
    selection-background-color: $accent; selection-color: #ffffff;
}
QFileDialog QLineEdit:focus { border-color: $accent; }
QFileDialog QLineEdit:disabled { color: $text_3; background: $window; }
QFileDialog QTreeView, QFileDialog QListView, QFileDialog QTableView,
QFileDialog QColumnView {
    background: $surface; color: $text;
    alternate-background-color: $panel;
    border: 1px solid $border; border-radius: 6px;
    selection-background-color: $selected; selection-color: $accent_text;
    outline: 0;
}
QFileDialog QTreeView::item, QFileDialog QListView::item, QFileDialog QTableView::item {
    padding: 4px 6px; color: $text;
}
QFileDialog QTreeView::item:hover, QFileDialog QListView::item:hover,
QFileDialog QTableView::item:hover { background: $surface_hover; }
QFileDialog QTreeView::item:selected, QFileDialog QListView::item:selected,
QFileDialog QTableView::item:selected { background: $selected; color: $accent_text; }
QFileDialog QHeaderView::section {
    background: $panel; color: $text_2; border: none;
    border-bottom: 1px solid $border; padding: 4px 8px;
}
QFileDialog QToolButton {
    background: $surface; color: $text; border: 1px solid $border;
    border-radius: 5px; padding: 3px;
}
QFileDialog QToolButton:hover { background: $surface_hover; border-color: $border_strong; }
QFileDialog QToolButton:pressed, QFileDialog QToolButton:checked {
    background: $accent_soft; border-color: $accent;
}
QFileDialog QToolButton:disabled { background: $window; color: $text_3; }
QFileDialog QSplitter::handle { background: $border; }
QFileDialog QDialogButtonBox QPushButton { min-width: 76px; }

/* ---------- 全屏底部悬浮控制条(始终深色) ---------- */
QFrame#fsBar {
    background: rgba(18, 20, 26, 215);
    border: 1px solid rgba(255, 255, 255, 32);
    border-radius: 12px;
}
QFrame#fsBar QPushButton {
    background: rgba(255, 255, 255, 42); color: #eef1f5;
    border: none; border-radius: 7px; padding: 4px 0; font-size: 15px;
}
QFrame#fsBar QPushButton:hover  { background: rgba(255, 255, 255, 72); }
QFrame#fsBar QPushButton:pressed { background: rgba(255, 255, 255, 96); }
QFrame#fsBar QLabel { color: #d7dde5; font-size: 12px; }
QFrame#fsBar QSlider { height: 22px; }
QFrame#fsBar QSlider::groove:horizontal {
    height: 5px; background: rgba(255, 255, 255, 58); border-radius: 2px;
}
QFrame#fsBar QSlider::sub-page:horizontal { background: #4d94e8; border-radius: 2px; }
QFrame#fsBar QSlider::handle:horizontal {
    width: 13px; margin: -5px 0; border-radius: 7px; background: #ffffff;
    border: 1px solid rgba(255, 255, 255, 90);
}
QFrame#fsBar QSlider::handle:horizontal:hover { background: #7ab2f2; }
''')


def apply_titlebar_theme(widget, dark=None):
    """Windows: 让系统标题栏跟随浅/深色主题 (DWM 沉浸式深色标题栏)。

    仅 Windows 10 2004+ / Windows 11 生效; 其他平台或调用失败时静默无操作。
    dark=None 时取当前全局主题 (_CURRENT['theme'])。
    """
    if dark is None:
        dark = _CURRENT.get('theme', LIGHT) == DARK
    if os.name != 'nt':
        return False
    try:
        import ctypes
        from ctypes import wintypes
        hwnd = int(widget.winId())
        if not hwnd:
            return False
        dwmapi = ctypes.windll.dwmapi
        user32 = ctypes.windll.user32
        try:
            dwmapi.DwmSetWindowAttribute.argtypes = [
                wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
            dwmapi.DwmSetWindowAttribute.restype = ctypes.c_long
            user32.SetWindowPos.argtypes = [
                wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                ctypes.c_int, ctypes.c_int, ctypes.c_uint]
            user32.SetWindowPos.restype = ctypes.c_int
        except Exception:
            pass
        value = ctypes.c_int(1 if dark else 0)
        ok = False
        # 20 = DWMWA_USE_IMMERSIVE_DARK_MODE (Win10 2004+), 19 = 早期预览版
        for attr in (20, 19):
            try:
                res = dwmapi.DwmSetWindowAttribute(
                    wintypes.HWND(hwnd), wintypes.DWORD(attr),
                    ctypes.cast(ctypes.byref(value), ctypes.c_void_p),
                    ctypes.sizeof(value))
            except Exception:
                continue
            if res == 0:
                ok = True
                break
        # 立即刷新标题栏(非客户区): 仅设属性时 Windows 10 不会马上重绘,
        # 要等最大化 / 失焦 / 点击按钮才变色。先 SetWindowPos 触发非客户区
        # 重算, 再发 WM_NCACTIVATE FALSE -> TRUE 强制标题栏按新属性完整重绘
        # (Win10 19045 实测: 只做前者无效, 必须补 NCACTIVATE 往返)。
        try:
            if user32.IsWindowVisible(wintypes.HWND(hwnd)) and \
                    not user32.IsIconic(wintypes.HWND(hwnd)):
                user32.SetWindowPos(
                    wintypes.HWND(hwnd), None, 0, 0, 0, 0,
                    0x0001 | 0x0002 | 0x0004 | 0x0020)
                user32.SendMessageW.argtypes = [
                    wintypes.HWND, ctypes.c_uint, ctypes.c_size_t,
                    ctypes.c_ssize_t]
                user32.SendMessageW.restype = ctypes.c_ssize_t
                # 注意结束必须是 wParam=TRUE: 实测以 FALSE 收尾会把非激活
                # 标题栏画成浅色, 属性看似没生效
                user32.SendMessageW(wintypes.HWND(hwnd), 0x0086, 0, 0)
                user32.SendMessageW(wintypes.HWND(hwnd), 0x0086, 1, 0)
        except Exception:
            pass
        return ok
    except Exception:
        return False


def build_qss(theme):
    """按主题生成完整 QSS。"""
    palette = dict(colors(theme))
    palette['font'] = _FONT
    return _TPL.substitute(palette)


# ---------------------------------------------------------------- 切换按钮
def theme_icon(theme, fg, bg):
    """小图标: 当前浅色显示月亮(点击转深色), 当前深色显示太阳(点击转浅色)。"""
    pm = QPixmap(20, 20)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    if theme == LIGHT:
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(fg))
        p.drawEllipse(2, 2, 14, 14)
        p.setBrush(QColor(bg))
        p.drawEllipse(8, 0, 14, 14)
    else:
        p.setPen(QPen(QColor(fg), 1.6, Qt.SolidLine, Qt.RoundCap))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(6, 6, 8, 8)
        for i in range(8):
            import math
            a = i * math.pi / 4
            p.drawLine(int(10 + 6.5 * math.cos(a)), int(10 + 6.5 * math.sin(a)),
                       int(10 + 9.0 * math.cos(a)), int(10 + 9.0 * math.sin(a)))
    p.end()
    return QIcon(pm)


def transport_icon(kind, fg):
    """矢量自绘的播放控制图标: play / pause / prev / next / reset。

    QSS 的 color 管不到 button icon, 所以颜色由调用方按按钮底色传入
    (主按钮蓝底传白, 普通按钮传 text_2), 主题切换时重画即可。
    """
    pm = QPixmap(20, 20)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(fg))
    if kind == 'play':
        p.drawPolygon(QPolygon([QPoint(6, 3), QPoint(6, 17), QPoint(16, 10)]))
    elif kind == 'pause':
        p.drawRoundedRect(5, 3, 4, 14, 1.5, 1.5)
        p.drawRoundedRect(11, 3, 4, 14, 1.5, 1.5)
    elif kind == 'prev':
        p.drawPolygon(QPolygon([QPoint(17, 3), QPoint(17, 17), QPoint(9, 10)]))
        p.drawRoundedRect(4, 3, 3, 14, 1.2, 1.2)
    elif kind == 'next':
        p.drawPolygon(QPolygon([QPoint(3, 3), QPoint(3, 17), QPoint(11, 10)]))
        p.drawRoundedRect(13, 3, 3, 14, 1.2, 1.2)
    elif kind == 'reset':
        # 复位: 逆时针旋转圆弧 + 箭头 (纯图标按钮)
        import math
        r, cx, cy = 5.8, 10.0, 10.4
        p.setPen(QPen(QColor(fg), 2.0, Qt.SolidLine, Qt.RoundCap))
        p.setBrush(Qt.NoBrush)
        p.drawArc(QRectF(cx - r, cy - r, 2 * r, 2 * r), 40 * 16, 280 * 16)
        a = math.radians(40.0)
        ax, ay = cx + r * math.cos(a), cy - r * math.sin(a)
        tx, ty = -math.sin(a), -math.cos(a)      # 逆时针切线 (运动方向)
        nx, ny = math.cos(a), -math.sin(a)       # 径向向外
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(fg))
        p.drawPolygon(QPolygon([
            QPoint(round(ax + tx * 4.8), round(ay + ty * 4.8)),
            QPoint(round(ax + nx * 3.3 - tx * 1.6), round(ay + ny * 3.3 - ty * 1.6)),
            QPoint(round(ax - nx * 3.3 - tx * 1.6), round(ay - ny * 3.3 - ty * 1.6)),
        ]))
    p.end()
    return QIcon(pm)


class ThemeController:
    """管理一套应用的浅色/深色切换, 并生成切换按钮。"""

    def __init__(self, app=None):
        self.app = app or QApplication.instance()
        self.theme = load_theme()
        self._button = None
        self._listeners = []
        self.apply()

    def apply(self):
        _CURRENT['theme'] = self.theme
        if self.app is not None:
            self.app.setStyle('Fusion')
            self.app.setStyleSheet(build_qss(self.theme))
        self._update_button()
        for listener in self._listeners:
            try:
                listener(self.theme)
            except Exception:
                pass
        # 让自绘分屏跟随主题重画
        for w in QApplication.topLevelWidgets():
            w.update()

    def on_change(self, callback):
        """注册主题变化回调 callback(theme), 用于刷新自绘图标等缓存。"""
        self._listeners.append(callback)

    def toggle(self):
        self.theme = DARK if self.theme == LIGHT else LIGHT
        save_theme(self.theme)
        self.apply()

    def make_button(self, parent):
        btn = QPushButton(parent)
        btn.setObjectName('btnTheme')
        btn.setFixedSize(30, 26)
        btn.setCursor(Qt.PointingHandCursor)
        btn.setToolTip('切换到深色主题' if self.theme == LIGHT else '切换到浅色主题')
        btn.clicked.connect(self.toggle)
        self._button = btn
        self._update_button()
        return btn

    def _update_button(self):
        if self._button is None:
            return
        c = colors(self.theme)
        self._button.setIcon(theme_icon(self.theme, c['text_2'], c['toolbar']))
        self._button.setIconSize(QSize(18, 18))
        self._button.setToolTip('切换到深色主题' if self.theme == LIGHT else '切换到浅色主题')
