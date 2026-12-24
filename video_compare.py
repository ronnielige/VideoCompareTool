# -*- coding: utf-8 -*-
"""
视频对比工具 v2 —— 最多 9 个视频分屏同步对比
- 左侧视频列表(可勾选/拖动排序/移除), 分屏数量随勾选实时切换 (1~9)
- 主时钟按时间戳驱动, 并跟随最慢一路解码进度 -> 帧级同步(不同码率/编码器输出也能对齐)
- 解码线程多线程软解 (h264 4K50 单线程 18fps -> 8 线程 95fps)
- 滚轮缩放 / 左键拖拽平移 / 双击切换 适配窗口 <-> 100%; 顶部进度条单击/拖动全路 seek,
  悬浮显示时间点, 右键设入/出点循环播放某一段 (竖线可拖动/悬浮 ✕ 删除)
- 单击分屏无动作; 鼠标所在内容点在其他分屏画橙色准星; 空格=播放/暂停, <- / -> 帧步进
- F11 全屏对比模式: 只留分屏, Esc 退出
- 解码: PyAV(进程内 libav), 每路视频独立解码线程
"""
import os
import math
import sys
import time
import zlib
import hashlib
import queue
import threading
from collections import deque
from pathlib import Path

import numpy as np
import av

from PySide6.QtCore import (Qt, QTimer, QElapsedTimer, Signal, QObject, QRectF,
                            QPointF, QSettings, QSize, QEvent, QRect,
                            QMimeData, QPropertyAnimation, QEasingCurve,
                            Property)
from PySide6.QtGui import (QImage, QPainter, QColor, QFont, QFontMetrics,
                           QPen, QKeySequence, QShortcut, QPalette, QPixmap, QIcon,
                           QCursor, QDrag, QPainterPath)
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QGridLayout, QVBoxLayout, QHBoxLayout,
    QLabel, QPushButton, QSlider, QFileDialog, QSizePolicy, QListWidget,
    QListWidgetItem, QCheckBox, QFrame, QSplitter, QAbstractItemView,
    QDialog, QTextBrowser, QStyle, QToolTip, QRadioButton, QButtonGroup,
    QStyleOptionSlider, QMessageBox,
)

# 共享主题模块位于两级目录之上(两个对比工具共用同一份美化代码)
_THEME_PARENT = str(Path(__file__).resolve().parent.parent)
if _THEME_PARENT not in sys.path:
    sys.path.insert(0, _THEME_PARENT)
from ui_theme import (ThemeController, build_qss, load_theme, transport_icon,
                      get_colors, apply_titlebar_theme)

APP_NAME = "视频对比工具"
APP_VERSION = "1.0.0.11"     # 重大更新后由用户指定升级
MAX_PANES = 9
LOW_MEM_THRESHOLD_MB = 500   # 系统可用内存低于此值时新分屏暂不自动加载(等用户强行加载)
FRAME_CACHE = 3          # 每路帧缓存上限(播放时解码线程领先上限)
WHEEL_STEP = 1.25        # 滚轮缩放系数
DRAG_THRESH = 5          # 判定拖动的像素阈值
DECODE_THREADS = 8       # 单路软解线程数上限 (h264 帧级多线程; 多路时按分屏数自适应)
FRAME_AV_FMT = 'bgra'    # PyAV 输出 32 位 BGRA, 内存布局 = QImage.Format_RGB32
# 多路软解时按分屏数分摊 CPU 线程, 避免每路各开 8 线程导致严重超订 (如 9 路 x 8 = 72 线程)
def decode_threads_for_panes(n_panes):
    """按当前分屏数计算每路解码线程数: 总解码线程数不超过 CPU 逻辑核数。"""
    cpu = os.cpu_count() or 8
    return max(1, min(DECODE_THREADS, cpu // max(1, int(n_panes))))
HW_BACKENDS_ALL = ('cuda', 'qsv', 'amf', 'd3d11va', 'dxva2', 'd3d12va')
# 后端 -> 标题徽章显示名 (cuda 是 NVIDIA 的 NVDEC 引擎)
HW_LABEL = {'cuda': 'NVDEC', 'qsv': 'QSV', 'amf': 'AMF',
            'd3d11va': 'D3D11VA', 'dxva2': 'DXVA2', 'd3d12va': 'D3D12VA'}
# 编码器名称 -> 标题显示名 (其余直接大写, 如 AV1 / VP9 / MPEG4)
CODEC_LABEL = {'h264': 'H264', 'avc1': 'H264', 'hevc': 'HEVC', 'h265': 'HEVC',
               'mpeg2video': 'MPEG2', 'mpeg4': 'MPEG4', 'vc1': 'VC1',
               'prores': 'ProRes', 'dnxhd': 'DNxHD', 'av1': 'AV1'}


def fmt_bitrate(kbps):
    """码率(kbps) -> 标题显示文案: 1000 以上用 Mbps。"""
    if not kbps or kbps <= 0:
        return ''
    if kbps >= 1000:
        s = '%.1f' % (kbps / 1000.0)
        if s.endswith('.0'):
            s = s[:-2]
        return s + ' Mbps'
    return '%d kbps' % int(kbps)


def meta_title_info(meta):
    """分屏标题信息: 分辨率/帧率 + 编码格式 + 文件码率 (HEVC/H264 等)。"""
    if not meta:
        return ''
    parts = ['%dx%d %.2ffps' % (meta['width'], meta['height'], meta['fps'])]
    if meta.get('codec'):
        parts.append(str(meta['codec']))
    br = fmt_bitrate(meta.get('bitrate'))
    if br:
        parts.append(br)
    return '  '.join(parts)

# 模块级硬解后端探测缓存: 首次使用时逐个构造 hwdevice, 成功的后端记下,
# 后续所有解码线程直接复用探测结果, 避免每路视频重复构造 hwdevice
_HW_CACHE_LOCK = threading.Lock()
_HW_ALL_PROBES = None                 # {backend: bool} 逐后端探测缓存


def _probe_all_backends():
    """逐个探测所有硬解后端的可用性 (设置浮窗置灰不可用项)。"""
    global _HW_ALL_PROBES
    with _HW_CACHE_LOCK:
        if _HW_ALL_PROBES is None:
            _HW_ALL_PROBES = {}
            for be in HW_BACKENDS_ALL:
                try:
                    av.codec.hwaccel.HWAccel(be)
                    _HW_ALL_PROBES[be] = True
                except Exception:
                    _HW_ALL_PROBES[be] = False
        return _HW_ALL_PROBES


def available_backends():
    """本机可用的硬解后端列表 (按 HW_BACKENDS_ALL 顺序)。"""
    probes = _probe_all_backends()
    return [be for be in HW_BACKENDS_ALL if probes.get(be)]


def resource_path(name):
    """资源文件路径: 源码运行用脚本目录, PyInstaller 打包后用解包目录。"""
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, name)


def app_icon():
    """应用图标(窗口标题栏/任务栏): 多尺寸 ico, 缺失时退回 png。"""
    ico = resource_path("icon.ico")
    if os.path.isfile(ico):
        return QIcon(ico)
    return QIcon(resource_path("icon.png"))


def clamp(v, lo, hi):
    return max(lo, min(hi, v))


def system_free_mem_mb():
    """系统可用物理内存(MB)。获取失败返回 None(此时不做内存保护, 照常加载)。"""
    try:
        if sys.platform == "win32":
            import ctypes

            class _MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong),
                            ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong),
                            ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong),
                            ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong),
                            ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]

            st = _MEMORYSTATUSEX()
            st.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
                return int(st.ullAvailPhys // (1024 * 1024))
        else:
            with open("/proc/meminfo", "r") as f:
                for line in f:
                    if line.startswith("MemAvailable"):
                        return int(line.split()[1]) // 1024
    except Exception:
        pass
    return None


# ------------------------------------------------------------ 主观打分 (PRAP 模型)
# Topaz prap-3 auto-params 网络 (prap-v3-fp32.onnx), 与图片对比工具同模型/同口径:
#   输入 auto6params/input:0, NHWC [1,H,W,6] (两帧 RGB 拼接; 满帧同帧重复两遍)
#   输出 [1,6]: 第 1 项不显示, 其余五项为 噪声/细节/光晕/模糊/压缩 (0..1)
# 视频工具只在暂停状态调用 (播放中多路解码 + 推理同时跑会严重争抢 CPU)。
PRAP_DIMS = ['noise', 'details', 'halo', 'blur', 'compression']
PRAP_LABELS = {'noise': '噪声', 'details': '细节', 'halo': '光晕',
               'blur': '模糊', 'compression': '压缩'}
PRAP_INPUT_NAME = 'auto6params/input:0'
# 打分模型不以原始 onnx 明文随安装包分发: 打包为压缩 + 流加密的 .dat,
# 加载时在内存解密后直接交给 onnxruntime (磁盘上全程没有明文模型文件)。
PRAP_MODEL_NAME = 'prap-v3-fp32.dat'
_PRAP_MAGIC = b'VCX1'
_PRAP_KEY = bytes.fromhex('b2881e9330c276d01f626308fafe9205') + bytes.fromhex('9bab1efafc3d778690603f022894ef8f')
PRAP_4K_W = 3840        # ≤4K 整帧一次推理; 更大按 4K 分块逐块推理取平均
PRAP_4K_H = 2160
_prap_session = None    # 懒加载的 CPU 会话 (仅打分 worker 线程使用, 串行调用)
_prap_failed = False    # 会话加载失败只尝试一次
_prap_sess_lock = threading.Lock()


def _prap_keystream(n):
    """按 32 字节块生成 SHA-256 密钥流 (计数器模式, 仅用于模型文件混淆保护)。"""
    out = bytearray()
    ctr = 0
    while len(out) < n:
        out += hashlib.sha256(_PRAP_KEY + ctr.to_bytes(4, 'little')).digest()
        ctr += 1
    return bytes(out[:n])


def _prap_xor(data):
    """与密钥流逐字节异或 (加解密同一函数)。"""
    if not data:
        return b''
    ks = _prap_keystream(len(data))
    return (int.from_bytes(data, 'big')
            ^ int.from_bytes(ks, 'big')).to_bytes(len(data), 'big')


def pack_prap_model(src_path, dst_path=None):
    """维护用: 把明文打分模型压缩加密写成 .dat (与 _load_prap_model 互逆)。"""
    raw = Path(src_path).read_bytes()
    blob = _PRAP_MAGIC + _prap_xor(zlib.compress(raw, 6))
    dst = Path(dst_path) if dst_path else Path(__file__).parent / PRAP_MODEL_NAME
    dst.write_bytes(blob)
    return dst


def _load_prap_model(path):
    """读取加密模型文件, 解压解密后返回 onnx 字节串 (仅内存, 不落盘)。"""
    raw = Path(path).read_bytes()
    if raw[:len(_PRAP_MAGIC)] != _PRAP_MAGIC:
        raise ValueError('bad prap model header')
    return zlib.decompress(_prap_xor(raw[len(_PRAP_MAGIC):]))


def prap_model_path():
    """查找加密打分模型: 打包后在 exe 目录 / _internal (_MEIPASS), 源码在脚本目录。"""
    bases = []
    if getattr(sys, 'frozen', False):
        bases.append(Path(sys.executable).parent)
        meipass = getattr(sys, '_MEIPASS', None)
        if meipass:
            bases.append(Path(meipass))
    else:
        bases.append(Path(__file__).parent)
    for base in bases:
        p = base / PRAP_MODEL_NAME
        if p.exists():
            return p
    return None


def prap_check_error():
    """开启打分前的快速自检: 返回错误说明; None 表示可以尝试打分。"""
    if prap_model_path() is None:
        return '未找到内置打分组件\n请确认程序文件完整后重新安装'
    try:
        import onnxruntime  # noqa: F401
    except Exception:
        return '打分组件加载失败, 无法开启主观打分'
    return None


def get_prap_session():
    """懒加载 onnxruntime CPU 会话; 失败只尝试一次并返回 None。"""
    global _prap_session, _prap_failed
    with _prap_sess_lock:
        if _prap_session is not None:
            return _prap_session
        if _prap_failed:
            return None
        p = prap_model_path()
        if p is None:
            _prap_failed = True
            return None
        try:
            import onnxruntime as ort
            so = ort.SessionOptions()
            so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
            # 限系统一半线程 (留线程给 UI / 解码), 实测全核反而因争用更慢
            so.intra_op_num_threads = max(1, (os.cpu_count() or 8) // 2)
            so.inter_op_num_threads = 1
            model_bytes = _load_prap_model(p)   # 内存解密, 不写回磁盘
            _prap_session = ort.InferenceSession(
                model_bytes, so, providers=['CPUExecutionProvider'])
        except Exception:
            _prap_failed = True
            return None
        return _prap_session


def prap_tile_rects(w, h, max_w=None, max_h=None):
    """>4K 帧分块: 均匀切 nx×ny 网格, 每块 ≤ 4K, 合起来恰好覆盖整帧。

    该网络对分辨率敏感 (valid padding 卷积 + GAP), 不降采样, 逐块全分辨率
    推理取 6 维平均; 单次推理峰值内存压到 ~0.9GB。
    """
    if max_w is None:
        max_w = PRAP_4K_W
    if max_h is None:
        max_h = PRAP_4K_H
    nx = max(1, math.ceil(w / max_w))
    ny = max(1, math.ceil(h / max_h))
    rects = []
    for j in range(ny):
        y0 = round(j * h / ny)
        y1 = round((j + 1) * h / ny)
        for i in range(nx):
            x0 = round(i * w / nx)
            x1 = round((i + 1) * w / nx)
            rects.append((x0, y0, x1 - x0, y1 - y0))
    return rects


def _prap_rgb_array(img):
    """QImage(RGB888) -> HxWx3 float32 (0..1), 处理 bytesPerLine 行对齐。"""
    w, h = img.width(), img.height()
    arr = np.frombuffer(img.constBits(), np.uint8).reshape(h, img.bytesPerLine())
    return arr[:, :w * 3].reshape(h, w, 3).astype(np.float32) / 255.0


def prap_score_qimage(img):
    """打分线程: QImage -> 六维分数 (dims, vals) 或 None。"""
    sess = get_prap_session()
    if sess is None or img is None or img.isNull():
        return None
    if img.format() != QImage.Format.Format_RGB888:
        img = img.convertToFormat(QImage.Format.Format_RGB888).copy()
    w, h = img.width(), img.height()
    if w <= PRAP_4K_W and h <= PRAP_4K_H:
        a = _prap_rgb_array(img)
        x = np.concatenate([a, a], axis=2)[None]   # [1,H,W,6]: 同帧重复两遍
        out = sess.run(None, {PRAP_INPUT_NAME: np.ascontiguousarray(x)})[0]
        vals = out[0]
    else:
        rects = prap_tile_rects(w, h)
        acc = np.zeros(6, np.float64)
        for x0, y0, tw, th in rects:
            sub = img.copy(x0, y0, tw, th)
            a = _prap_rgb_array(sub)
            x = np.concatenate([a, a], axis=2)[None]
            acc += sess.run(None, {PRAP_INPUT_NAME: np.ascontiguousarray(x)})[0][0]
        vals = acc / len(rects)
    # 模型输出 6 项, 第 1 项不展示, 只取后五项 (噪声/细节/光晕/模糊/压缩)
    return (PRAP_DIMS, [round(float(v), 4) for v in vals[1:]])


def prap_score_frame(arr):
    """打分线程: 一帧 BGRA ndarray (解码线程产出, 显示布局 RGB32) -> 分数。"""
    if arr is None:
        return None
    if get_prap_session() is None:
        return None
    h, w = arr.shape[:2]
    qimg = QImage(arr.data, w, h, arr.strides[0], QImage.Format.Format_RGB32)
    return prap_score_qimage(qimg)


def prap_score_icon(fg):
    """矢量自绘的「主观打分」星形图标 (QSS 管不到按钮图标颜色, 由调用方传入)。"""
    pm = QPixmap(20, 20)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    path = QPainterPath()
    cx, cy, ro, ri = 10.0, 10.6, 8.3, 3.5
    for i in range(10):
        ang = -math.pi / 2 + i * math.pi / 5
        r = ro if i % 2 == 0 else ri
        x, y = cx + r * math.cos(ang), cy + r * math.sin(ang)
        if i == 0:
            path.moveTo(x, y)
        else:
            path.lineTo(x, y)
    path.closeSubpath()
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(fg))
    p.drawPath(path)
    p.end()
    return QIcon(pm)


# ---- 分屏内分数表绘制 (样式与图片对比工具一致: 上行维度名, 下行数值) ----
def _prap_col_layout(data, pt=8):
    dims, vals = data
    f = QFont(); f.setPointSize(pt)
    fm = QFontMetrics(f)
    head = [PRAP_LABELS.get(d, d) for d in dims]
    nums = [('%.2f' % v) if v == v else '--' for v in vals]
    col_w = [max(fm.horizontalAdvance(head[i]), fm.horizontalAdvance(nums[i])) + 8
             for i in range(len(head))]
    rh = fm.height() + 3
    return f, head, nums, col_w, rh


def prap_table_width(data):
    return sum(_prap_col_layout(data)[3])


def draw_prap_table(p, data, x0, bottom, widget_w):
    """底部两行列对齐的 PRAP 分数表: 上行维度名(灰), 下行数值(白), 半透明黑底。"""
    for pt in (8, 7):    # 分屏较窄时缩一号字号, 尽量少遮挡画面
        f, head, nums, col_w, rh = _prap_col_layout(data, pt)
        total = sum(col_w)
        if x0 + total <= widget_w - 4 or pt == 7:
            break
    y0 = bottom - 2 * rh
    p.save()
    p.fillRect(QRectF(x0, y0, total, 2 * rh), QColor(0, 0, 0, 150))
    p.setFont(f)
    cx = x0
    for i, w in enumerate(col_w):
        p.setPen(QColor(150, 160, 172))
        p.drawText(QRectF(cx, y0, w, rh), Qt.AlignRight | Qt.AlignVCenter, head[i])
        p.setPen(QColor(235, 235, 235))
        p.drawText(QRectF(cx, y0 + rh, w, rh),
                   Qt.AlignRight | Qt.AlignVCenter, nums[i])
        cx += w
    p.restore()


def prap_pending_width(text='正在计算主观打分…'):
    f = QFont(); f.setPointSize(8)
    return QFontMetrics(f).horizontalAdvance(text) + 12


def draw_prap_pending(p, x0, bottom, text='正在计算主观打分…', align_right=False):
    """打分进行中的提示框: "正在计算主观打分…" (分数出来前显示)。"""
    f = QFont(); f.setPointSize(8)
    fm = QFontMetrics(f)
    w = fm.horizontalAdvance(text) + 12
    rh = fm.height() + 3
    if align_right:
        x0 -= w
    y0 = bottom - rh
    p.save()
    p.fillRect(QRectF(x0, y0, w, rh), QColor(0, 0, 0, 150))
    p.setPen(QColor(150, 205, 255))
    p.setFont(f)
    p.drawText(QRectF(x0 + 6, y0, w - 6, rh),
               Qt.AlignLeft | Qt.AlignVCenter, text)
    p.restore()


# ------------------------------------------------------------ 帮助窗口
def _help_style():
    """帮助正文 CSS (跟随当前主题配色)。"""
    c = get_colors()
    return (
        '<style>'
        'body { font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif; font-size: 13px; color: %s; }'
        'h1 { font-size: 20px; font-weight: 600; color: %s; margin: 0 0 10px 0; }'
        'h1 .ver { color: %s; font-size: 12px; font-weight: 400; }'
        'h2 { font-size: 15px; font-weight: 600; color: %s; margin: 20px 0 8px 0; }'
        'h2 .bar { color: %s; font-weight: 700; }'
        'ul { margin: 0; }'
        'li { margin: 4px 0; }'
        'b { color: %s; }'
        'code { font-family: Consolas, "Courier New", monospace; color: %s; background-color: %s; }'
        'table { border-collapse: collapse; width: 100%%; margin-top: 4px; }'
        'td { padding: 7px 10px; border-bottom: 1px solid %s; vertical-align: top; }'
        'td.k { color: %s; font-weight: 600; white-space: nowrap; width: 130px; }'
        'td.k span { color: %s; background-color: transparent; font-family: Consolas, "Courier New", monospace; font-size: 12px; }'
        '</style>'
    ) % (c['text'], c['text'], c['text_2'], c['accent_text'], c['accent'],
         c['text'], c['accent_text'], c['accent_soft'], c['border'],
         c['accent_text'], c['accent_text'])


def _help_dialog_qss(c):
    """帮助弹窗专属样式 (只作用于 objectName=helpDialog 的弹窗及其子控件)。"""
    return '''
QDialog#helpDialog { background: %(window)s; }
QDialog#helpDialog QFrame#helpHeader {
    background: %(toolbar)s; border: none; border-bottom: 1px solid %(border)s;
}
QDialog#helpDialog QLabel#helpBadge {
    background: %(accent)s; color: #ffffff; border-radius: 12px;
    font-size: 22px; font-weight: 700; padding: 0;
}
QDialog#helpDialog QLabel#helpTitle { color: %(text)s; font-size: 18px; font-weight: 600; }
QDialog#helpDialog QLabel#helpSub { color: %(text_2)s; font-size: 12px; }
QDialog#helpDialog QFrame#helpNav {
    background: %(panel)s; border: 1px solid %(border)s; border-radius: 12px;
}
QDialog#helpDialog QLabel#helpNavTitle {
    color: %(text_3)s; font-size: 11px; font-weight: 600; padding: 4px 8px 2px 8px;
}
QDialog#helpDialog QPushButton#helpNavBtn {
    background: transparent; border: none; border-radius: 8px; color: %(text)s;
    text-align: left; padding: 8px 12px; font-size: 13px; font-weight: 400;
}
QDialog#helpDialog QPushButton#helpNavBtn:hover { background: %(surface_hover)s; }
QDialog#helpDialog QPushButton#helpNavBtn:checked {
    background: %(selected)s; color: %(accent_text)s; font-weight: 600;
}
QDialog#helpDialog QLabel#helpNavTip {
    color: %(text_3)s; font-size: 11px; padding: 4px 8px 6px 8px;
}
QDialog#helpDialog QFrame#helpCard {
    background: %(surface)s; border: 1px solid %(border)s; border-radius: 12px;
}
QDialog#helpDialog QTextBrowser#helpContent {
    background: transparent; border: none; color: %(text)s;
    padding: 10px 14px 10px 16px;
}
QDialog#helpDialog QFrame#helpFooter {
    background: %(window)s; border: none; border-top: 1px solid %(border)s;
}
QDialog#helpDialog QLabel#helpFootTip { color: %(text_2)s; font-size: 12px; }
QDialog#helpDialog QPushButton#helpCloseBtn {
    background: %(accent)s; color: #ffffff; border: none; border-radius: 8px;
    padding: 8px 22px; font-size: 13px; font-weight: 600;
}
QDialog#helpDialog QPushButton#helpCloseBtn:hover { background: %(accent_hover)s; }
QDialog#helpDialog QPushButton#helpCloseBtn:pressed { background: %(accent_hover)s; }
''' % c


_HELP_TITLE = ('<h1>视频对比工具 - 使用帮助 <span class="ver">v%s</span></h1>\n'
               % APP_VERSION)

_HELP_BODY = ("""<a name="sec-func"></a>
<h2><span class="bar">▍</span>功能说明</h2>
<ul>
<li><b>添加视频</b>：点「打开视频」或拖入文件 / 文件夹（记住上次目录）。</li>
<li><b>切换分屏</b>：左侧勾选实时切换，最多 9 路（3×3）；添加后默认勾选前两路。</li>
<li><b>同步播放</b>：所有分屏按帧时间戳对齐，解码慢时等最慢一路。</li>
<li><b>帧进 / 帧退</b>：← / → 或工具栏按钮，所有分屏同步步进。<b>单分屏步进</b>：暂停时每屏右上角「⏮ / ⏭」只让<b>该分屏</b>前进 / 后退一帧，用于手动对齐（播放中隐藏，双击可连续步进）；<b>帧进</b>顺序取下一帧、即时切换，不弹“正在跳转”，<b>帧退</b>需向前定位，稍慢。单分屏偏移<b>延续到播放阶段</b>，暂停、拖进度条后仍保持，复位或重新勾选后清除；AB 分割模式左右两半也各有一对步进按钮。</li>
<li><b>进度条</b>：拖动 / 点击，所有分屏跳到同一时间点。</li>
<li><b>片段循环</b>：进度条上<b>右键</b>设<b>入点</b>（橙线）/ <b>出点</b>（蓝线），播放自动循环；拖竖线微调，悬浮 ✕ 可删除；全屏条同样支持。</li>
<li><b>复位</b>：工具栏旋转箭头按钮（或 Home 键）让所有视频回到 00:00 并暂停，清除单分屏偏移；全屏控制条也有复位按钮。</li>
<li><b>AB 对比</b>：恰好勾选 2 路时显示「⇔ AB」，两路合为一屏分割对比，分割线可拖动；暂停时 A / B 两半也各有一对步进按钮。</li>
<li><b>全屏控制条</b>：全屏下鼠标移至底部浮现播放 / 复位按钮与进度条，移开自动隐藏。</li>
<li><b>缩放平移</b>：滚轮缩放、拖拽平移，所有分屏联动；双击或按 1 切换适配 / 100%。</li>
<li><b>跨屏准星</b>：鼠标位置在其他分屏同步显示橙色定位准星。</li>
<li><b>缩放徽章</b>：分屏右下角显示缩放比例。</li>
<li><b>分屏标题</b>：左上依次显示文件名、分辨率与帧率、编码格式、文件平均码率及解码方式（绿=硬解，灰 CPU=软解）。</li>
<li><b>实时帧率 / 码率</b>：播放中右上角显示实测帧率（整数，每秒刷新一次）与码率；暂停时该位置改为步进按钮。</li>
<li><b>主观打分（仅暂停时）</b>：暂停后点工具栏 ★ 或按 M 给各分屏当前画面打分，结果显示在左下角；播放中禁用，暂停后自动重算。</li>
<li><b>多分辨率归一</b>：不同分辨率以最高分辨率为基准对齐画面。</li>
<li><b>内存保护</b>：可用内存低于 500MB 时，新勾选分屏需点「强行加载」。</li>
<li><b>解码设置</b>：⚙ 中切换软解 / 自动分配 / 指定硬解后端。</li>
<li><b>全屏对比</b>：F 或 F11 进入 / 退出，Esc 退出。</li>
</ul>

<a name="sec-score"></a>
<h2><span class="bar">▍</span>主观打分</h2>
<ul>
<li><b>操作</b>：暂停后点 ★ 或按 M（高亮蓝色），各分屏左下角先显示「正在计算主观打分…」，算完显示五项分数表；再点 ★ 或再按 M 关闭并清除。</li>
<li><b>评分项</b>：噪声 / 细节 / 光晕 / 模糊 / 压缩。</li>
<li><b>数值含义</b>：五项取值均为 0~1，越大表示该项特征越明显——噪声：画面颗粒/噪点；细节：纹理细节的丰富度；光晕：边缘亮边/过锐光晕；模糊：发虚/失焦程度；压缩：块效应等压缩损伤。</li>
<li><b>仅暂停可用</b>：播放中 ★ 禁用（多路解码时打分太耗性能），暂停后自动重算。</li>
<li><b>逐帧更新</b>：暂停下帧进 / 帧退、拖进度条等画面变化后自动重打分；同一帧结果缓存秒显。</li>
<li><b>AB 分割模式</b>：A / B 两侧分别打分，显示在各自底角。</li>
<li><b>性能</b>：CPU 后台推理，一次一路；≤4K 整帧计算，超过 4K 分块计算（1080p 约 0.2 秒，4K 约 1~2 秒）。</li>
<li><b>异常提示</b>：打分组件缺失或加载失败时，点击 ★ 会提示原因且不开启。</li>
</ul>

<a name="sec-keys"></a>
<h2><span class="bar">▍</span>快捷键</h2>
<table>
<tr><td class="k"><span>空格</span></td><td>播放 / 暂停</td></tr>
<tr><td class="k"><span>← / →</span></td><td>后退 / 前进一帧（全部分屏）</td></tr>
<tr><td class="k"><span>Home</span></td><td>复位到开头并暂停</td></tr>
<tr><td class="k"><span>滚轮</span></td><td>以鼠标为中心缩放</td></tr>
<tr><td class="k"><span>拖拽</span></td><td>平移画面</td></tr>
<tr><td class="k"><span>双击分屏</span></td><td>适配窗口 ↔ 100%</td></tr>
<tr><td class="k"><span>1</span></td><td>适配窗口 ↔ 100% 切换</td></tr>
<tr><td class="k"><span>F / F11</span></td><td>进入 / 退出全屏对比</td></tr>
<tr><td class="k"><span>Esc</span></td><td>退出全屏</td></tr>
<tr><td class="k"><span>M</span></td><td>切换主观打分（仅暂停可用）</td></tr>
<tr><td class="k"><span>F1</span></td><td>打开本帮助</td></tr>
</table>

<a name="sec-about"></a>
<h2><span class="bar">▍</span>关于</h2>
<table>
<tr><td class="k"><span>版本</span></td><td>视频对比工具 v""" + APP_VERSION + """</td></tr>
<tr><td class="k"><span>联系人</span></td><td>lirizkd@qq.com</td></tr>
</table>
""")

_HELP_STYLE = _help_style()
_HELP_HTML = _HELP_STYLE + _HELP_TITLE + _HELP_BODY


def show_help_dialog(parent=None, section=None):
    """模态帮助窗口: 顶部标题 + 左侧章节导航 + 右侧卡片式内容 + 底部关闭。"""
    c = get_colors()
    dlg = QDialog(parent)
    dlg.setObjectName('helpDialog')
    dlg.setWindowTitle('使用帮助 - %s' % APP_NAME)
    if parent is not None:
        dlg.setWindowIcon(parent.windowIcon())
    dlg.setModal(True)
    dlg.resize(900, 700)
    dlg.setMinimumSize(760, 560)
    dlg.setStyleSheet(_help_dialog_qss(c))

    root = QVBoxLayout(dlg)
    root.setContentsMargins(0, 0, 0, 0)
    root.setSpacing(0)

    # ---- 顶部标题栏 ----
    header = QFrame()
    header.setObjectName('helpHeader')
    hl = QHBoxLayout(header)
    hl.setContentsMargins(24, 18, 18, 18)
    hl.setSpacing(14)
    badge = QLabel('?')
    badge.setObjectName('helpBadge')
    badge.setFixedSize(44, 44)
    badge.setAlignment(Qt.AlignCenter)
    hl.addWidget(badge)
    tbox = QVBoxLayout()
    tbox.setContentsMargins(0, 0, 0, 0)
    tbox.setSpacing(2)
    title = QLabel('%s · 使用帮助' % APP_NAME)
    title.setObjectName('helpTitle')
    sub = QLabel('版本 v%s  ·  功能说明与快捷键' % APP_VERSION)
    sub.setObjectName('helpSub')
    tbox.addWidget(title)
    tbox.addWidget(sub)
    hl.addLayout(tbox)
    hl.addStretch(1)
    root.addWidget(header)

    # ---- 主体: 左侧目录 + 右侧内容卡片 ----
    tb = QTextBrowser()
    tb.setObjectName('helpContent')
    tb.setFrameShape(QFrame.NoFrame)
    tb.setHtml(_help_style() + _HELP_BODY)

    body = QHBoxLayout()
    body.setContentsMargins(18, 16, 18, 16)
    body.setSpacing(14)

    nav = QFrame()
    nav.setObjectName('helpNav')
    nav.setFixedWidth(168)
    nav_lay = QVBoxLayout(nav)
    nav_lay.setContentsMargins(10, 12, 10, 10)
    nav_lay.setSpacing(4)
    nav_title = QLabel('目录')
    nav_title.setObjectName('helpNavTitle')
    nav_lay.addWidget(nav_title)
    nav_btns = []
    syncing_nav = [False]

    def _go(anchor, btn):
        syncing_nav[0] = True
        try:
            if anchor == 'sec-func':
                tb.verticalScrollBar().setValue(0)
            else:
                tb.scrollToAnchor(anchor)
            for b in nav_btns:
                b.setChecked(b is btn)
        finally:
            syncing_nav[0] = False

    def _sync_nav_by_scroll(_value=None):
        """正文滚动时联动左侧目录: 高亮当前所在章节; 滚到底则高亮最后一节。"""
        if syncing_nav[0] or not nav_btns:
            return
        sb = tb.verticalScrollBar()
        doc = tb.document()
        layout = doc.documentLayout()
        ys = []
        blk = doc.begin()
        while blk.isValid():
            if blk.text().startswith('▍'):
                ys.append(layout.blockBoundingRect(blk).top())
            blk = blk.next()
        if not ys:
            return
        v = sb.value()
        vh = tb.viewport().height()
        total = doc.size().height()
        if sb.maximum() > 0 and (v >= sb.maximum() - 2
                                 or v + vh >= total - 12):
            idx = min(len(nav_btns), len(ys)) - 1
        else:
            idx = 0
            for i, y in enumerate(ys[:len(nav_btns)]):
                if y <= v + 28:
                    idx = i
        for i, b in enumerate(nav_btns):
            b.setChecked(i == idx)

    nav_items = (('功能说明', 'sec-func'), ('主观打分', 'sec-score'),
                 ('快捷键', 'sec-keys'), ('关于', 'sec-about'))
    for i, (label, anchor) in enumerate(nav_items):
        nb = QPushButton(label)
        nb.setObjectName('helpNavBtn')
        nb.setCheckable(True)
        nb.setAutoExclusive(True)
        nb.setCursor(Qt.PointingHandCursor)
        nb.setFixedHeight(36)
        if i == 0:
            nb.setChecked(True)
        nb.clicked.connect(lambda _checked=False, a=anchor, b=nb: _go(a, b))
        nav_lay.addWidget(nb)
        nav_btns.append(nb)
    if section:
        for nb, (_label, anchor) in zip(nav_btns, nav_items):
            if anchor == section:
                nb.setChecked(True)
                QTimer.singleShot(0, lambda a=anchor, b=nb: _go(a, b))
                break
    tb.verticalScrollBar().valueChanged.connect(_sync_nav_by_scroll)
    nav_lay.addStretch(1)
    nav_tip = QLabel('按 F1 可随时\n打开本帮助')
    nav_tip.setObjectName('helpNavTip')
    nav_lay.addWidget(nav_tip)
    body.addWidget(nav)

    card = QFrame()
    card.setObjectName('helpCard')
    card_lay = QVBoxLayout(card)
    card_lay.setContentsMargins(0, 0, 0, 0)
    card_lay.setSpacing(0)
    card_lay.addWidget(tb)
    body.addWidget(card, 1)
    root.addLayout(body, 1)

    # ---- 底部操作栏 ----
    footer = QFrame()
    footer.setObjectName('helpFooter')
    fl = QHBoxLayout(footer)
    fl.setContentsMargins(24, 12, 20, 14)
    fl.setSpacing(10)
    tip = QLabel('提示：按 Esc 或点右下角「关闭」返回主界面')
    tip.setObjectName('helpFootTip')
    fl.addWidget(tip)
    fl.addStretch(1)
    b_close = QPushButton('关闭')
    b_close.setObjectName('helpCloseBtn')
    b_close.setFixedWidth(98)
    b_close.setCursor(Qt.PointingHandCursor)
    b_close.setDefault(True)
    b_close.clicked.connect(dlg.accept)
    fl.addWidget(b_close)
    root.addWidget(footer)

    apply_titlebar_theme(dlg)       # 深色主题时系统标题栏同步变深
    dlg.exec()


def open_video_meta(path):
    """打开视频, 返回元数据 dict。失败抛异常。"""
    ctn = av.open(path)
    try:
        st = ctn.streams.video[0]
    except IndexError:
        ctn.close()
        raise ValueError("文件中没有视频流: %s" % path)
    fps = 30.0
    try:
        fps = float(st.average_rate)
    except Exception:
        try:
            fps = float(st.guessed_rate)
        except Exception:
            pass
    if not fps or fps <= 0 or fps != fps:
        fps = 30.0
    dur = None
    try:
        if st.duration is not None:
            dur = float(st.duration * st.time_base)
    except Exception:
        pass
    if dur is None and ctn.duration is not None:
        dur = ctn.duration / float(av.time_base)
    # 流起始时间: TS 等容器起始 PTS 常非 0 (如 1.4s), MP4 一般为 0。
    # 帧级同步用「绝对时间戳 = 原始 PTS - start_time」归一化到 0 起步,
    # 否则 src(TS) 在主时钟 0 起步时久久不出画面, 且多路互相错位。
    start = 0.0
    try:
        if st.start_time is not None:
            start = float(st.start_time * st.time_base)
        elif ctn.start_time is not None:
            start = float(ctn.start_time) / float(av.time_base)
    except Exception:
        start = 0.0
    if start < 0:
        start = 0.0    # ffmpeg 用 -1 表示 start_time 未知, 视为从 0 开始
    # 旋转探测: 解码首帧读 DISPLAYMATRIX (逆时针度数)。
    # 带 rotate 元数据的视频(手机竖拍/Rokid 等)存储是横倒的,
    # 显示前需按角度旋转回来。
    rotation = 0
    try:
        for fr in ctn.decode(video=0):
            r = int(round(getattr(fr, "rotation", 0) or 0)) % 360
            if r % 90 == 0:
                rotation = r
            break
    except Exception:
        rotation = 0
    w = st.codec_context.width
    h = st.codec_context.height
    if rotation in (90, 270):       # 90/270 时显示宽高互换
        w, h = h, w
    # 编码格式: h264 / hevc / av1 / vp9 ... 统一映射为简洁显示名
    codec = ''
    try:
        cname = (st.codec_context.name or '').strip().lower()
        codec = CODEC_LABEL.get(cname, cname.upper())
    except Exception:
        codec = ''
    # 文件平均码率(kbps): 优先视频流码率, 其次容器码率, 最后按文件大小/时长估算
    bitrate = None
    try:
        if st.bit_rate:
            bitrate = int(st.bit_rate) // 1000
    except Exception:
        bitrate = None
    if not bitrate:
        try:
            if ctn.bit_rate:
                bitrate = int(ctn.bit_rate) // 1000
        except Exception:
            bitrate = None
    if not bitrate and dur and dur > 0:
        try:
            bitrate = int(os.path.getsize(path) * 8.0 / dur / 1000.0)
        except Exception:
            bitrate = None
    if bitrate is not None and bitrate <= 0:
        bitrate = None
    meta = {
        "path": str(path),
        "name": Path(path).name,
        "fps": fps,
        "duration": dur,
        "width": w,
        "height": h,
        "time_base": float(st.time_base),
        "start_time": start,        # 流起始时间(秒), 帧时间戳按此归一化
        "rotation": rotation,       # 逆时针度数(0/90/180/270), 显示前旋转
        "codec": codec,             # 编码格式显示名, 如 HEVC / H264 / AV1
        "bitrate": bitrate,         # 文件平均码率(kbps, 整数) 或 None
    }
    return meta


# ============================================================ 解码线程
class _SequentialReader:
    """顺序解码游标: 包装 demux + decode, 保留预读帧, 支持不 seek 逐帧前进。

    原实现用 ctn.decode(video=0) 解到目标帧后 break, 生成器关闭会丢掉已经
    解出的后续帧, 且 seek 后线程回到 idle 命令循环, 帧进只能重新 seek 从
    关键帧一路解到目标(长 GOP 的 4K 视频很慢)。这里把 demux 生成器与已解
    出的帧队列持久化: seek 定位到目标帧后保留游标, 之后的单帧前进只需从
    游标顺序吐下一帧, 无需任何 seek。
    """
    def __init__(self, ctn, st, tb, t0, log_packet):
        self._demux = ctn.demux(st)
        self._tb = tb
        self._t0 = t0
        self._log_packet = log_packet
        self._frames = deque()           # 已解出但尚未被取走的 (归一化 pts, frame)
        self._eof = False

    def next_frame(self):
        """返回下一帧 (归一化 pts, av.VideoFrame); 到 EOF 返回 None。"""
        while not self._frames:
            if self._eof:
                return None
            try:
                pkt = next(self._demux)
            except StopIteration:
                self._eof = True
                return None
            if pkt is None:
                continue
            pp = (float(pkt.pts * self._tb) - self._t0
                  if pkt.pts is not None else None)
            psz = int(pkt.size or 0)
            if pp is not None and psz > 0:
                self._log_packet(pp, psz)
            for fr in pkt.decode():
                pts = (float(fr.pts * self._tb) - self._t0
                       if fr.pts is not None else
                       (pp if pp is not None else 0.0))
                self._frames.append((pts, fr))
        return self._frames.popleft()

    def push_front(self, item):
        self._frames.appendleft(item)

    def close(self):
        try:
            self._demux.close()
        except Exception:
            pass
        self._frames.clear()
        self._eof = True


class VideoSource(QObject):
    """一路视频的解码线程封装。UI 通过命令队列交互, 帧写共享缓存。"""
    frameReady = Signal(int, float, object)   # pane_idx, pts, seek 代数(gen)
    statusChanged = Signal(int, str)     # pane_idx, 'error:..' / 'eof'
    hwStarted = Signal(int, object)      # pane_idx, 实际解码后端名 (None=软解)

    def __init__(self, idx, meta, frames, frames_lock, hw=None, threads=None):
        super().__init__()
        self.idx = idx
        self.meta = meta
        # 硬解设置: None=软解, 或指定后端名('cuda'/'qsv'/...)。
        # (auto 模式由窗口端先按分屏序号分配好后端名再传入; 打开失败自动换后端/回退软解)
        self._hw = hw
        # 软解线程数: 窗口按当前分屏数传入自适应值 (未传时按单路上限)
        self._threads = max(1, int(threads or DECODE_THREADS))
        # 流起始时间(秒): 内部所有 pts 均为归一化值 (原始 PTS - start_time),
        # seek 定位时再加回去换算成容器原始时间
        self._t0 = float(meta.get("start_time", 0.0) or 0.0) if meta else 0.0
        self.frames = frames             # 与 VideoPane 共享的 list, 元素 (pts, BGRA ndarray)
        self.frames_lock = frames_lock
        self._cmd = queue.Queue()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self.mode = "idle"               # idle / seeking / playing / eof
        self._can_resume = False         # 解码线程是否停留在播放现场(可暂停续播)
        self._parked = False             # 解码线程是否正停车等 resume/play/seek
        self._play_end_reason = "eof"    # _play_from 退出原因: eof/seek/stop
        # UI 期望的播放状态 (request_play/resume=True, request_seek/pause=False):
        # 队列中可能残留先前的 seek/play 命令, 解码线程处理到 play 命令时
        # 以该标记为准, 避免旧命令覆盖更新的暂停/请求。
        self._want_play = False
        self._decoded_pts = None         # 最新解码到的 pts (线程写, UI 读)
        # 顺序解码游标: seek 定位/暂停停车后保留, 帧进时直接顺序取下一帧(免 seek)
        self._reader = None
        # 实时码率: 解码线程记录每个 packet 的 (归一化 pts, size), UI 按
        # 播放头位置取最近 1 秒视频时间内的字节和换算 kbps。按 PTS 而非
        # wall clock 统计, 预解码领先/背压等待都不会让码率虚高虚低。
        self._bitrate_log = deque()
        self._bitrate_lock = threading.Lock()
        # 码率节流: 按视频时间整秒分桶缓存。paintEvent 每帧都会问码率,
        # 但每秒只需统计一次窗口 (约 fps 帧的 bits), 同秒内直接回缓存。
        self._br_bucket = -1
        self._br_cache = None
        self._thread.start()

    # ---------- UI 调用的接口 ----------
    def request_seek(self, t, gen=None):
        self._want_play = False
        self.mode = "seeking"
        self._clear_frames()
        self._clear_bitrate()
        self._cmd.put(("seek", (float(t), gen)))

    def request_play(self, t):
        self._want_play = True
        self.mode = "playing"
        self._decoded_pts = float(t)     # 播放起点, 防止时钟领跑
        self._clear_bitrate()
        # 丢弃 seek 遗留帧(pts=播放点): 否则起步爬行帧(pts 更小)会被它挡在
        # display_at 的消费规则之外, 缓存被 seek 帧占位导致爬行被背压节流
        self._clear_frames()
        self._cmd.put(("play", float(t)))

    def request_resume(self, t):
        """暂停后接着播: 不 seek、不清帧缓存, 解码线程从停车处继续解码。

        返回 True 表示已沿用现有解码现场续播(秒起播); 返回 False 时调用方
        需改用 request_play(t) 重新定位 (刚 seek 过 / 已到 EOF / 线程未就绪)。
        """
        if not self._can_resume or self.mode != "idle":
            return False
        self._want_play = True
        self.mode = "playing"
        self._cmd.put(("resume", float(t)))
        return True

    def can_advance(self):
        """当前是否有可用的顺序解码游标 (单帧前进可免 seek)。"""
        th = getattr(self, "_thread", None)
        return self._reader is not None and (th is None or th.is_alive())

    def request_advance(self, target_pts, gen=None):
        """暂停态单帧前进: 不清缓存、不 seek, 顺序解码到 target_pts。"""
        self._cmd.put(("advance", (float(target_pts), gen)))

    def _close_reader(self):
        if self._reader is not None:
            self._reader.close()
            self._reader = None

    def _advance_reader(self, reader, target_pts, gen=None):
        """从顺序游标解码推进到 target_pts, 帧入缓存并回 frameReady(gen)。

        不改变 mode、不 seek、不清已有缓存。即使已到 EOF 也回一次信号,
        避免 UI 栅栏白等 600ms 超时。
        """
        last = None
        if reader is not None:
            while True:
                item = reader.next_frame()
                if item is None:
                    break
                pts, fr = item
                arr = self._rotate(self._frame_to_array(fr))
                self._decoded_pts = pts
                last = pts
                self._push(pts, arr)
                if pts >= float(target_pts) - 1e-6:
                    break
        done = last if last is not None else (
            self._decoded_pts if self._decoded_pts is not None else 0.0)
        self.frameReady.emit(self.idx, done, gen)

    def _do_advance_cmd(self, arg):
        target_pts, gen = arg
        self._advance_reader(self._reader, target_pts, gen)

    def stop(self):
        self._want_play = False
        self.mode = "idle"   # 打断播放/背压循环, 保证线程能取到 stop 命令
        self._cmd.put(("stop", None))

    def decoded_pts(self):
        return self._decoded_pts

    def _clear_frames(self):
        with self.frames_lock:
            del self.frames[:]

    def _clear_bitrate(self):
        with self._bitrate_lock:
            self._bitrate_log.clear()
            self._br_bucket = -1
            self._br_cache = None

    def _note_packets(self, packets, t_end):
        """记录一批 packet 的 (pts, size); pts 归一化到与显示帧同一时间轴。

        t_end 为本批的结束时间(秒), 用于丢弃远早于播放头的旧记录, 防止
        长时间播放时队列无限增长。B 帧的 packet.pts 可能乱序, 统计窗口
        按 pts 值过滤, 不受入队顺序影响。
        """
        if not packets:
            return
        with self._bitrate_lock:
            for pts, size in packets:
                self._bitrate_log.append((pts, size))
            # 保留最近约 3 秒, 足够 1s 统计窗口 + seek 抖动
            cut = t_end - 3.0
            while self._bitrate_log and self._bitrate_log[0][0] < cut:
                self._bitrate_log.popleft()

    def measured_bitrate(self, playhead):
        """播放头附近最近 1 秒视频时间的码率(kbps 整数); 样本不足返回 None。

        按 PTS 窗口 [playhead-1, playhead] 累加 packet 字节, 再按实际
        时间跨度归一到 1s。这样解码领先/卡顿都不影响, 反应的是视频本身
        在这一秒的码率。

        节流: UI 每帧都会调用, 但结果按视频时间整秒缓存 —— 同一秒内
        直接返回上次算出的值, 跨秒才重新统计窗口 (约 fps 帧的 bits)。
        """
        if playhead is None:
            return None
        bucket = int(playhead)      # 视频时间整秒边界
        with self._bitrate_lock:
            if bucket == self._br_bucket and self._br_cache is not None:
                return self._br_cache
            items = list(self._bitrate_log)
        value = None
        if len(items) >= 2:
            lo = playhead - 1.0
            sel = [(p, s) for p, s in items if lo <= p <= playhead + 1e-6]
            if len(sel) >= 2:
                span = max(p for p, _ in sel) - min(p for p, _ in sel)
                if span >= 0.25:
                    total = sum(s for _, s in sel)
                    if total > 0:
                        value = int(total * 8 / span / 1000.0 + 0.5)
        with self._bitrate_lock:
            self._br_bucket = bucket
            self._br_cache = value
        return value

    # ---------- 解码线程 ----------
    def _run(self):
        try:
            ctn = None
            hw_used = None
            if self._hw:
                # 指定后端名打开; 失败(编码不支持等)则依次尝试其余可用后端,
                # 尽量让每路都跑在硬解上, 全部失败才回退软解
                tried = []
                for be in ([self._hw] + [b for b in available_backends()
                                         if b != self._hw]):
                    if be in tried:
                        continue
                    tried.append(be)
                    try:
                        ctn = av.open(self.meta["path"],
                                      hwaccel=av.codec.hwaccel.HWAccel(be))
                        hw_used = be
                        break
                    except Exception:
                        ctn = None
            if ctn is None:
                ctn = av.open(self.meta["path"])
            st = ctn.streams.video[0]
            cc = st.codec_context
            if hw_used is None:
                # 软解: 多线程加速; 硬解时 FFmpeg 自行管理, 不设置
                cc.thread_count = self._threads
                if self._threads > 1:
                    cc.thread_type = av.codec.context.ThreadType.FRAME
            self.hwStarted.emit(self.idx, hw_used)   # None=软解 (标题徽章用)
        except Exception as e:
            self.statusChanged.emit(self.idx, "error:%s" % e)
            return
        tb = float(st.time_base)
        try:
            while True:
                try:
                    kind, arg = self._cmd.get(timeout=0.2)
                except queue.Empty:
                    continue
                if kind == "stop":
                    break
                try:
                    if kind == "seek":
                        self._do_seek_cmd(ctn, st, tb, arg)
                    elif kind == "play":
                        self._do_play_cmd(ctn, st, tb, arg)
                    elif kind == "advance":
                        self._do_advance_cmd(arg)
                    elif kind == "resume":
                        # 续播请求与 seek 完成竞态时(UI 看到刚 idle 就 resume),
                        # 线程已退回命令循环: 按普通播放处理, 不能丢弃否则卡住
                        if self._want_play:
                            self._do_play_cmd(ctn, st, tb, arg)
                except Exception as e:
                    # 解码阶段异常兜底 (探测只是弱探测: 硬解容器可能打开成功
                    # 但实际解码不支持该编码/规格, PyAV 在 decode 时抛错)。
                    # 不兜底的话线程直接死亡 -> 分屏永久黑屏且无任何提示,
                    # 表现为"多路只有个别分屏有画面, 其他全黑"。
                    # 硬解时换软解重开容器重试一次; 软解仍失败才报错置黑屏为错误提示。
                    if hw_used is not None:
                        reopened = self._reopen_sw(ctn)
                        if reopened is not None:
                            ctn, st, tb = reopened
                            hw_used = None
                            self.hwStarted.emit(self.idx, None)   # 徽章回软解
                            try:
                                if kind == "seek":
                                    self._do_seek_cmd(ctn, st, tb, arg)
                                elif kind == "advance":
                                    self._do_advance_cmd(arg)
                                else:
                                    self._do_play_cmd(ctn, st, tb, arg)
                                continue
                            except Exception as e2:
                                e = e2
                    self.mode = "idle"
                    self.statusChanged.emit(self.idx, "error:解码失败: %s" % e)
        finally:
            self._close_reader()
            try:
                ctn.close()
            except Exception:
                pass

    def _reopen_sw(self, old_ctn):
        """硬解开成功但解码失败时: 关掉旧容器换软解重开。失败返回 None。"""
        self._close_reader()
        try:
            old_ctn.close()
        except Exception:
            pass
        try:
            ctn = av.open(self.meta["path"])
            st = ctn.streams.video[0]
            cc = st.codec_context
            cc.thread_count = self._threads
            if self._threads > 1:
                cc.thread_type = av.codec.context.ThreadType.FRAME
            return ctn, st, float(st.time_base)
        except Exception:
            return None

    def _do_seek_cmd(self, ctn, st, tb, arg):
        """执行 seek 命令 (含命令合并; 解码异常由 _run 统一兜底)。"""
        # 命令合并: 拖进度条时队列里可能积压多个 seek, 只执行最新的。
        # 非 seek 命令(如 play)不能丢弃, 暂存后按序放回——
        # 否则 seek 期间到达的播放请求会被吞掉, 播不动
        arg, gen = arg
        deferred = []
        while True:
            try:
                kind2, arg2 = self._cmd.get_nowait()
            except queue.Empty:
                break
            if kind2 == "stop":
                self._cmd.put(("stop", None))   # 还给主循环结束线程
                break
            if kind2 == "seek":
                arg, gen = arg2
            else:
                deferred.append((kind2, arg2))
        for d in deferred:
            self._cmd.put(d)
        arr, pts = self._decode_at(ctn, st, tb, arg)
        if arr is not None:
            self._decoded_pts = pts
            self._push(pts, arr)
            self.frameReady.emit(self.idx, pts, gen)
            # seek 期间 UI 可能已下发播放请求(mode=playing),
            # 不能覆盖: 否则随后的 play 命令到达时循环立即退出,
            # 播放请求被吞 -> seek 后按空格播不动
            if self.mode != "playing":
                self.mode = "idle"
        else:
            self.mode = "eof"
            self.statusChanged.emit(self.idx, "eof")

    def _do_play_cmd(self, ctn, st, tb, arg):
        """执行播放命令 (解码异常由 _run 统一兜底)。

        _can_resume 在 _play_from 整个生命周期(含暂停停车)内为 True,
        退出(seek/EOF/停止/换片)后立刻清掉, UI 据此决定能否原地续播。
        """
        if self._want_play:
            # 队列中可能有更早的 seek 把 mode 改成 idle, 只要 UI 最新意图
            # 仍是播放(未被 pause 覆盖), 就恢复到 playing 正常起播
            self.mode = "playing"
        self._can_resume = True
        self._play_end_reason = "eof"
        try:
            self._play_from(ctn, st, tb, arg)
        finally:
            self._can_resume = False
            self._parked = False
        # 只有真正解码到 EOF 才置 eof; 因 seek/stop 退出时(尤其 seek 期间
        # 又收到新的 play 请求, mode 仍为 playing)不能误判 EOF 吞掉播放
        if self.mode == "playing" and self._play_end_reason == "eof":
            self.mode = "eof"
            self.statusChanged.emit(self.idx, "eof")

    def _frame_to_array(self, fr):
        """视频帧 -> 32 位 BGRA ndarray (内存布局对应 QImage.Format_RGB32)。

        用 32 位直出替代 rgb24: QPixmap.fromImage 对 Format_RGB32 是原生拷贝
        (实测 4K 约 0.3ms), 对 Format_RGB888 需格式转换 (约 8.3ms, 慢 27 倍);
        多路分屏每帧都要转 QPixmap, 该转换直接决定播放帧率上限。
        """
        return np.ascontiguousarray(fr.to_ndarray(format=FRAME_AV_FMT))

    def _rotate(self, arr):
        """按元数据旋转角(逆时针度数)转正画面。np.rot90 逆时针 k=1 对应 90°。"""
        r = self.meta.get("rotation", 0) if self.meta else 0
        if r:
            arr = np.ascontiguousarray(np.rot90(arr, (r // 90) % 4))
        return arr

    def _decode_at(self, ctn, st, tb, t):
        """seek 到归一化时间 t, 返回 (pts<=t 的最后一帧 ndarray, 归一化 pts)。
        找不到返回 (None, None)。

        TS 等容器 seek 粒度粗(按字节估算, 可向前偏 1s+), 落点可能已在目标
        之后 -> 逐步回退重试 (0.5/1/2/4/8s), 回退到 0 仍越过则接受首帧。
        定位成功后保留顺序游标 self._reader (停在目标帧的下一帧处): 后续
        帧进直接顺序取帧即可, 无需再次 seek 从关键帧解码。
        """
        t0 = self._t0
        for back in (0.0, 0.5, 1.0, 2.0, 4.0, 8.0):
            tt = t - back
            if tt < 0.0:
                tt = 0.0
            self._close_reader()
            try:
                ctn.seek(int((tt + t0) / tb), stream=st,
                         backward=True, any_frame=False)
            except Exception:
                continue
            reader = _SequentialReader(
                ctn, st, tb, t0,
                lambda p, sz: self._note_packets([(p, sz)], p))
            self._reader = reader
            best, best_pts = None, None
            while True:
                item = reader.next_frame()
                if item is None:
                    break
                pts, fr = item
                if pts > t + 1e-6:
                    reader.push_front(item)   # 目标之后的帧留在游标里, 不丢帧
                    break
                best, best_pts = fr, pts
            if best is not None:
                arr = self._rotate(self._frame_to_array(best))
                return arr, best_pts
            if tt <= 0.0:
                # 已回退到起点仍越过目标 (首帧 pts > t): 接受首帧
                item = reader.next_frame()
                if item is not None:
                    pts, fr = item
                    arr = self._rotate(self._frame_to_array(fr))
                    return arr, pts
        return None, None

    def _play_from(self, ctn, st, tb, t):
        """从归一化时间 t 开始顺序解码, 持续 append 到帧缓存(带背压), 直到新命令/EOF。

        收到新的 play 命令时重新定位到新起点 (外层循环重跑)。
        暂停(mode=idle)时不退出线程: 保留顺序解码游标(_SequentialReader)停车
        (_park_paused), 收到 resume 后从暂停处接着解码 —— 免去重新 seek
        定位, 暂停后按播放秒续播。暂停期间的 advance(单帧前进) 也直接
        从游标顺序吐帧, 不 seek; 期间收到 play/seek/stop 照常处理。
        解码异常不在此捕获, 上抛 _run 统一做硬解->软解兜底。
        """
        while True:
            # 用 _decode_at 精确定位 (处理 TS 粗粒度 seek 的回退重试),
            # 顺带产出 t 处的定格帧, 播放起步画面不空窗; 定位成功后
            # _decode_at 保留顺序游标, 后续帧直接从游标顺序解出。
            arr, pts = self._decode_at(ctn, st, tb, t)
            reader = self._reader
            self._clear_frames()
            self._clear_bitrate()
            if arr is not None:
                self._decoded_pts = pts
                self._push(pts, arr)
                self.frameReady.emit(self.idx, pts, None)
            if reader is None:
                return                # 无法顺序解码(EOF/全部重试失败)
            restart = False
            while True:
                if self.mode != "playing":
                    # 暂停: 不退出、不 seek, 保留解码现场停车等命令
                    action, arg = self._park_paused()
                    if action == "resume":
                        continue          # 原地续播: 用同一个游标接着解
                    if action == "advance":
                        target_pts, gen = arg
                        self._advance_reader(reader, target_pts, gen)
                        continue          # 仍保持暂停, 继续等命令
                    if action == "seek":
                        # 离开停车现场: 立即清除可续播标记, 避免 UI 在 seek
                        # 刚完成时误判可续播发起 resume 而落空
                        self._can_resume = False
                        self._play_end_reason = "seek"
                        self._do_seek_in_play(ctn, st, tb, arg)
                        return
                    if action == "play":
                        self.mode = "playing" if self._want_play else "idle"
                        t = arg
                        restart = True
                        break
                    self._can_resume = False
                    self._play_end_reason = "stop"
                    return                # stop
                try:
                    kind, arg = self._cmd.get_nowait()
                except queue.Empty:
                    kind = None
                if kind == "stop":
                    self.mode = "idle"
                    self._can_resume = False
                    self._play_end_reason = "stop"
                    return
                if kind == "seek":
                    self._can_resume = False
                    self._play_end_reason = "seek"
                    self._do_seek_in_play(ctn, st, tb, arg)
                    return
                if kind == "play":
                    # 新的播放请求(重新起播/入出点回绕): 重新定位到新起点
                    t = arg
                    restart = True
                    break
                if kind == "resume":
                    continue              # 已在播放中, 忽略(暂停瞬间下发的续播)
                if kind == "advance":
                    target_pts, gen = arg
                    self._advance_reader(reader, target_pts, gen)
                    continue
                # 背压: 缓存满时等 UI 消费再解下一帧。暂停续播恢复时缓存
                # 可能仍是满的 —— 若不在此先等, 续播首包会把最靠近播放头
                # 的那帧挤掉(_push 超限丢最旧), 续播瞬间跳一帧
                if len(self.frames) >= FRAME_CACHE:
                    time.sleep(0.004)
                    continue
                item = reader.next_frame()
                if item is None:
                    return  # EOF
                pts, fr = item
                arr = self._rotate(self._frame_to_array(fr))
                self._decoded_pts = pts
                self._push(pts, arr)
                # 背压: 缓存满时等 UI 消费
                while self.mode == "playing" and len(self.frames) >= FRAME_CACHE:
                    time.sleep(0.004)
            if not restart:
                return

    def _park_paused(self):
        """暂停停车: 停在命令队列上等命令, 返回 (action, arg)。

        不清帧缓存、不做 seek, 顺序解码游标原样保留:
        收到 resume 后回到 _play_from 继续解码(秒续播);
        收到 advance 则顺序解出下一帧(单帧前进免 seek);
        期间收到 play(重新起播)/seek/stop 按各自语义处理。
        """
        self._parked = True
        try:
            while True:
                try:
                    kind, arg = self._cmd.get(timeout=0.2)
                except queue.Empty:
                    continue
                if kind == "stop":
                    self.mode = "idle"
                    return "stop", None
                if kind == "resume":
                    if not self._want_play:
                        continue          # pause 已覆盖: 丢弃过期续播
                    self.mode = "playing"
                    return "resume", arg
                if kind == "play":
                    return "play", arg
                if kind == "seek":
                    self.mode = "seeking"
                    return "seek", arg
                if kind == "advance":
                    return "advance", arg
        finally:
            self._parked = False

    def _do_seek_in_play(self, ctn, st, tb, arg):
        """播放中收到 seek: 定位目标帧入缓存; 调用方随后返回命令循环。"""
        self.mode = "seeking"
        st_t, st_gen = arg
        arr, pts = self._decode_at(ctn, st, tb, st_t)
        self._clear_bitrate()
        if arr is not None:
            self._decoded_pts = pts
            self._push(pts, arr)
            self.frameReady.emit(self.idx, pts, st_gen)
            # 同 _do_seek_cmd: UI 可能在 seek 期间下发了新的播放请求,
            # 不覆盖 mode=playing (seek 后的帧由 display_at 自然显示)
            if self.mode != "playing":
                self.mode = "idle"
        else:
            self.mode = "eof"
            self.statusChanged.emit(self.idx, "eof")

    def _push(self, pts, arr):
        with self.frames_lock:
            self.frames.append((pts, arr))
            while len(self.frames) > FRAME_CACHE:
                self.frames.pop(0)


class ViewState:
    """所有分屏共享的缩放/中心点, 参照图片对比工具的联动方式。"""

    def __init__(self):
        self.zoom = 1.0
        self.cx = 0.0
        self.cy = 0.0
        self.fit = True
        self.watchers = []
        self.on_change = None            # UI 同步回调(更新缩放chip等)
        # 多视频分辨率归一基准: zoom/center 以最高分辨率视频的像素坐标为准(0=未设)
        self.base_w = 0
        self.base_h = 0

    def notify(self):
        for w in self.watchers:
            w.update()
        if self.on_change:
            self.on_change()

    def set_fit(self):
        self.fit = True
        self.notify()

    def set_100(self, img_w, img_h, anchor=None):
        self.fit = False
        self.zoom = 1.0
        if anchor is None:
            self.cx, self.cy = img_w / 2.0, img_h / 2.0
        else:
            self.cx, self.cy = anchor
        self.notify()


# ============================================================ 左栏视频列表
class VideoListItemWidget(QWidget):
    removeClicked = Signal(object)
    dragStart = Signal(object)          # 左键长按拖动手势 -> 发出本行 widget

    def __init__(self, path, checked=True, parent=None):
        super().__init__(parent)
        self.path = str(path)
        self._full_name = Path(path).name
        lay = QHBoxLayout(self)
        lay.setContentsMargins(6, 4, 4, 4)   # 上下 4px: 勾选框边框不贴边
        lay.setSpacing(6)
        self.checkbox = QCheckBox(self._full_name)
        self.checkbox.setChecked(checked)
        self.checkbox.setCursor(Qt.PointingHandCursor)
        self.checkbox.setToolTip('勾选参与对比，长按拖动排序')
        # 允许勾选框被压缩到比文字更窄: 文件名再长 ✕ 也固定在最右可见,
        # 超宽部分由 resizeEvent 中段省略号截断
        self.checkbox.setMinimumWidth(1)
        # 悬浮显示完整绝对路径(文件名可能被截断)
        self.setToolTip(self.path)
        self.checkbox.setToolTip(self.path + '\n勾选参与对比')
        lay.addWidget(self.checkbox, 1)
        self.btn = QPushButton('✕')
        self.btn.setObjectName('btnRemove')
        self.btn.setFixedSize(20, 20)
        self.btn.setToolTip('从列表移除')
        self.btn.clicked.connect(lambda: self.removeClicked.emit(self))
        lay.addWidget(self.btn)
        # 左键长按拖动: 行背景与勾选框上都支持 (✕ 按钮除外)。
        # 行被 item widget 整个盖住, 视图收不到鼠标事件, 原生 InternalMove
        # 拖拽从行上根本拉不起来 —— 必须在行 widget 里自己识别手势。
        self._press_pos = None
        self._dragging = False
        self.installEventFilter(self)
        self.checkbox.installEventFilter(self)

    def eventFilter(self, obj, ev):
        t = ev.type()
        if obj in (self, self.checkbox) and t in (QEvent.MouseButtonPress,
                                                 QEvent.MouseMove,
                                                 QEvent.MouseButtonRelease):
            if t == QEvent.MouseButtonPress and ev.button() == Qt.LeftButton:
                self._press_pos = ev.position().toPoint()
                self._dragging = False
            elif t == QEvent.MouseMove and self._press_pos is not None \
                    and (ev.buttons() & Qt.LeftButton) and not self._dragging:
                d = ev.position().toPoint() - self._press_pos
                if d.manhattanLength() >= QApplication.startDragDistance():
                    self._press_pos = None
                    self._dragging = True
                    self.dragStart.emit(self)      # 拖拽接管鼠标, 勾选不会误触
                    return True
            elif t == QEvent.MouseButtonRelease:
                dragging = self._dragging
                self._press_pos = None
                self._dragging = False
                if dragging:
                    return True    # 拖拽结束的 release 不下发给勾选框
        return super().eventFilter(obj, ev)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        # 勾选框文字中段省略, 避免文字把 ✕ 挤出可视区
        fm = QFontMetrics(self.checkbox.font())
        avail = self.checkbox.width() - 15 - 6 - 4
        t = fm.elidedText(self._full_name, Qt.ElideMiddle, max(24, avail))
        if t != self.checkbox.text():
            self.checkbox.setText(t)


class VideoList(QListWidget):
    """支持拖动重排序的视频列表 (分屏顺序跟随列表顺序)。

    行被 item widget 覆盖, 原生 InternalMove 从行上拉不起来, 因此提供
    start_row_drag 由行 widget 的左键长按手势触发 (MIME 带源行号)。
    """

    MIME = 'application/x-videolist-row'

    def __init__(self, win, parent=None):
        super().__init__(parent)
        self.win = win
        self.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.setDefaultDropAction(Qt.MoveAction)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)

    def start_row_drag(self, w, _pos=None):
        """由行 widget 左键长按手势调用: 起一个携带源行号的自定义拖拽。"""
        if w not in self.win.videos:
            return
        self.setCurrentRow(self.win.videos.index(w))
        drag = QDrag(self)
        md = QMimeData()
        md.setData(self.MIME, str(self.win.videos.index(w)).encode())
        md.setText(w.path)
        drag.setMimeData(md)
        drag.exec(Qt.MoveAction)   # dropEvent 已在拖拽过程中完成排序登记

    def dragEnterEvent(self, e):
        if e.source() is self:
            e.acceptProposedAction()
        else:
            super().dragEnterEvent(e)

    def dragMoveEvent(self, e):
        if e.source() is self:
            e.acceptProposedAction()
        else:
            super().dragMoveEvent(e)

    def dropEvent(self, e):
        if e.source() is not self:
            super().dropEvent(e)
            return
        e.accept()
        if e.mimeData().hasFormat(self.MIME):
            try:
                src = int(bytes(e.mimeData().data(self.MIME)))
            except ValueError:
                src = self.currentRow()
        else:
            src = self.currentRow()   # 原生 InternalMove 拖拽兜底
        if src < 0 or src >= len(self.win.videos):
            return
        pos = e.position().toPoint()
        target_item = self.itemAt(pos)
        if target_item is None:
            dst = self.count()
        else:
            r = self.visualItemRect(target_item)
            dst = self.row(target_item)
            if pos.y() > r.center().y():
                dst += 1
        if dst > src:
            dst -= 1
        if dst == src:
            return
        # 关键: 不能在 dropEvent 里同步 clear()/重建列表 —— 此时拖拽机制
        # 内部仍持有对本列表项的引用, 同步清空会得到空白列表并
        # use-after-free 闪退。登记参数, 等事件循环里拖拽彻底结束再重建。
        QTimer.singleShot(0, lambda: self._apply_reorder(src, dst))

    def _apply_reorder(self, src, dst):
        if not (0 <= src < len(self.win.videos)):
            return
        entry = self.win.videos.pop(src)
        self.win.videos.insert(min(dst, len(self.win.videos)), entry)
        self.win.rebuild_video_list()
        self.win.rebuild_panes()


# ============================================================ 分屏
class VideoPane(QWidget):
    """单分屏: 显示一帧画面, 支持缩放/平移/双击适应窗口与100%切换。"""

    hoverMoved = Signal(object)   # 鼠标所在虚拟坐标 (QPointF) 或 None (离开)

    def __init__(self, idx, view_state, step_cb, parent=None):
        super().__init__(parent)
        self.idx = idx
        self.vs = view_state
        self.vs.watchers.append(self)
        self._step_cb = step_cb          # step_cb(direction, pane) 单屏/全局帧步进
        self._step_hover = 0             # 本分屏帧步进按钮悬浮态: -1 / 0 / +1
        self._step_icons = {
            -1: transport_icon('prev', '#e8ecf2').pixmap(20, 20),
            1: transport_icon('next', '#e8ecf2').pixmap(20, 20),
        }
        self._hover_ref = None           # 其他分屏广播来的准星位置 (虚拟坐标)
        self.source = None
        self.meta = None
        self._status = "empty"           # empty/ready/error/eof
        self._err = ""
        self._disp = None                # (pts, ndarray) 当前显示帧
        self._pm_pts = None
        self._pm = None                  # 当前帧的 QPixmap(设备优化格式, 绘制零转换)
        self._prap_vals = None           # 主观打分结果 (dims, vals) 或 None
        self._prap_pending = False       # 该帧打分任务已提交、尚未返回
        self._prap_key = None            # 分数/提示对应的帧缓存键
        self._frames = []
        self._frames_lock = threading.Lock()
        self._play_t0 = None             # 播放起点(追帧过滤用), pause/seek 时清除
        self._fps_marks = deque(maxlen=240)  # 播放中画面切换时刻(近 1.2s 窗口, 实测帧率)
        self._fps_playing = False        # 上一次 display_at 时的播放状态(检测起步清零)
        self._fps_show_val = None        # 最近一次锁存的整数帧率(每秒最多刷新一次)
        self._fps_show_t = 0.0           # 上述锁存值的时刻
        self._hw_backend = None          # 本路解码后端 ('cuda'/None=软解, 解码线程上报)
        self._load_t0 = None             # 本轮加载开始时刻(看门狗/解码中提示用)
        self._load_retries = 0           # 看门狗对本路已自动重试的次数(上限 3)
        self._sync_offset = 0.0          # 相对全局时钟的时间偏移(秒, 单分屏步进累计; 播放延续)
        self._press_pos = None
        self._press_button = None
        self._moved = False
        self._pan_from = None
        self.setMinimumSize(120, 90)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setFocusPolicy(Qt.NoFocus)
        # paintEvent 每次都完整填满不透明背景, 免去与窗口底色的混合(与图片工具一致)
        self.setAttribute(Qt.WA_OpaquePaintEvent)
        # 鼠标追踪: 悬浮到左上角视频名称上时浮窗显示绝对路径
        self.setMouseTracking(True)
        # 内存保护: 可用内存不足时分屏内提示 + 强行加载按钮(延迟加载状态)
        self._deferred_meta = None       # 等待用户决定的视频元数据
        self._lowmem_msg = ""
        self._force_cb = None            # 窗口回调: force_cb(idx, meta)
        self._load_btn = QPushButton('⚠ 强行加载', self)
        self._load_btn.setToolTip('内存不足，强行加载可能卡顿')
        self._load_btn.setCursor(Qt.PointingHandCursor)
        self._load_btn.setStyleSheet(
            'QPushButton { background: #fff3cd; color: #7a5b00;'
            ' border: 1px solid #d9b94a; border-radius: 6px;'
            ' padding: 6px 18px; font-size: 13px; font-weight: 600; }'
            'QPushButton:hover { background: #ffe9a8; }')
        self._load_btn.setVisible(False)
        self._load_btn.clicked.connect(self._force_load)

    # ---------- 内存保护: 延迟加载 ----------
    def set_deferred(self, meta, msg):
        """内存不足: 不创建解码源, 分屏内提示原因, 等用户点「强行加载」。"""
        self.clear_source()
        self.meta = meta
        self._deferred_meta = meta
        self._lowmem_msg = msg
        self._status = "lowmem"
        self._place_load_btn()
        self._load_btn.setVisible(True)
        self._load_btn.raise_()
        self.update()

    def _force_load(self):
        """用户点击强行加载: 清除延迟状态, 交由窗口回调创建解码源。"""
        if self._deferred_meta is None:
            return
        meta = self._deferred_meta
        self._deferred_meta = None
        self._lowmem_msg = ""
        self._load_btn.setVisible(False)
        if self._force_cb:
            self._force_cb(self.idx, meta)

    def _place_load_btn(self):
        b = self._load_btn
        b.adjustSize()
        b.move(max(0, (self.width() - b.width()) // 2), self.height() // 2 + 44)

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        # 延迟状态下按钮先于分屏获得尺寸, 显示后随 resize 重新居中
        if self._load_btn.isVisible() or self._deferred_meta is not None:
            self._place_load_btn()

    # ---------- 资源管理 ----------
    def set_source(self, source, meta):
        self.clear_source()
        self.source = source
        self.meta = meta
        self._status = "ready"
        self._disp = None
        self._pm = None
        self._pm_pts = None
        self._step_hover = 0
        self._sync_offset = 0.0            # 新视频源/重载: 偏移归零
        self._load_t0 = time.monotonic()   # 看门狗: 无画面超时检测起点
        self.update()

    def clear_source(self):
        if self.source is not None:
            self.source.stop()
        self.source = None
        self.meta = None
        self._status = "empty"
        self._disp = None
        self._pm = None
        self._pm_pts = None
        self._prap_vals = None
        self._prap_pending = False
        self._prap_key = None
        self._deferred_meta = None
        self._lowmem_msg = ""
        self._step_hover = 0
        self._sync_offset = 0.0
        self._load_btn.setVisible(False)
        self.update()

    # ---------- 帧显示(主时钟每 tick 调用) ----------
    def display_at(self, t):
        """显示 pts<=t 的最新缓存帧; 返回显示内容是否变化。"""
        if self.source is None:
            return False
        half = 0.5 / max(self.meta["fps"], 1.0) if self.meta else 0.0
        target = None
        with self._frames_lock:
            for pts, arr in self._frames:
                # 容差半帧: 有的视频首帧 pts>0 (如 0.0019), 严格 0 会一直空屏
                if pts <= t + half + 1e-6:
                    target = (pts, arr)
            if target is not None:
                # 消费: 丢掉已显示之前的旧帧, 腾出缓存让解码线程继续推帧
                self._frames[:] = [f for f in self._frames if f[0] >= target[0]]
        # 追帧过滤: 播放起步时解码从 keyframe 爬向播放点, 中间的旧帧(早于播放起点)
        # 不显示, 保持 seek 时的画面, 避免起步闪播
        if target is not None and self._play_t0 is not None:
            if target[0] < self._play_t0 - half:
                target = None
        changed = False
        if target is not None and (self._disp is None or target[0] != self._disp[0]):
            self._disp = target
            changed = True
        # 实测播放帧率: 仅播放中且画面切换时记录时刻(起步/续播清零重计)
        playing = bool(getattr(self.window(), "playing", False))
        if playing and changed:
            if not self._fps_playing:
                self._fps_marks.clear()
                self._fps_show_val = None
                self._fps_show_t = 0.0
                self._fps_playing = True
            self._fps_marks.append(time.monotonic())
        elif not playing:
            self._fps_playing = False
        return changed

    def measured_fps(self):
        """近约 1s 的实测显示帧率(整数, 四舍五入); 每秒最多刷新一次防闪烁。

        只使用最近约 1.2s 的画面切换时刻计算; 显示值按 1s 周期锁存,
        同一秒内多次重绘返回同一个整数; 样本不足时返回上一次锁存值/None。
        """
        m = self._fps_marks
        now = time.monotonic()
        while m and now - m[0] > 1.2:
            m.popleft()
        if len(m) < 2:
            return self._fps_show_val
        span = m[-1] - m[0]
        if span < 0.25:
            return self._fps_show_val
        if self._fps_show_val is None or now - self._fps_show_t >= 1.0:
            self._fps_show_val = int(round((len(m) - 1) / span))
            self._fps_show_t = now
        return self._fps_show_val

    def measured_bitrate(self):
        """当前显示帧附近的实时码率(kbps 整数); 无源/样本不足返回 None。"""
        if self.source is None or self._disp is None:
            return None
        return self.source.measured_bitrate(self._disp[0])

    def displayed_pts(self):
        return self._disp[0] if self._disp else None

    def needs_frame(self, t):
        if self.source is None or self.source.mode != "idle":
            return False
        half = 0.5 / max(self.meta["fps"], 1.0) if self.meta else 0.0
        latest = None
        with self._frames_lock:
            if self._frames:
                latest = self._frames[-1][0]
        return latest is None or latest < t - half

    # 说明: 帧到达后不再由分屏各自立即显示/重绘 —— 那会让解码快的分屏
    # 先切画面、慢的分屏晚几十 ms 才切(割裂感)。帧只入缓存, 显示统一由
    # 窗口的同步渲染点(display_at + 全体 repaint)执行, 所有分屏同帧切换。

    # ---------- 坐标变换 ----------
    def _virt_scale(self):
        """分辨率归一系数: 本路视频需放大多少倍才能对齐基准分辨率。
        基准 = 所有分屏中最高分辨率视频; 低于基准的视频 v>1。
        所有视图坐标(缩放/中心/适配)都在'虚拟尺寸 = 原生尺寸 x v'上计算,
        保证不同分辨率视频在分屏内显示的内容区域一致。"""
        bw = self.vs.base_w if self.vs else 0
        if not bw or self._disp is None:
            return 1.0
        h, w = self._disp[1].shape[:2]
        return bw / max(w, 1)

    def _fit_zoom(self):
        if self._disp is None:
            return 1.0
        h, w = self._disp[1].shape[:2]
        v = self._virt_scale()
        zw = self.width() / max(w * v, 1)
        zh = self.height() / max(h * v, 1)
        return min(zw, zh)

    def _img_center(self):
        if self._disp is None:
            return (0.0, 0.0)
        h, w = self._disp[1].shape[:2]
        v = self._virt_scale()
        return (w * v / 2.0, h * v / 2.0)

    def _draw_rect(self):
        if self._disp is None:
            return None
        if self.vs.fit:
            zoom = self._fit_zoom()
            cx, cy = self._img_center()
        else:
            zoom = self.vs.zoom
            cx, cy = self.vs.cx, self.vs.cy
        h, w = self._disp[1].shape[:2]
        v = self._virt_scale()
        dw, dh = w * v * zoom, h * v * zoom
        return (self.width() / 2.0 - cx * zoom, self.height() / 2.0 - cy * zoom,
                dw, dh, zoom, cx, cy)

    # ---------- 交互: 缩放 / 平移 / 双击 / 帧步进 ----------
    def wheelEvent(self, ev):
        if self._disp is None:
            return
        delta = ev.angleDelta().y()
        if delta == 0:
            return
        rect = self._draw_rect()
        _, _, _, _, zoom, cx, cy = rect
        mx, my = ev.position().x(), ev.position().y()
        ix = cx + (mx - self.width() / 2.0) / zoom
        iy = cy + (my - self.height() / 2.0) / zoom
        factor = WHEEL_STEP if delta > 0 else 1.0 / WHEEL_STEP
        new_zoom = clamp(zoom * factor, 0.01, 64.0)
        self.vs.fit = False
        self.vs.zoom = new_zoom
        self.vs.cx = ix - (mx - self.width() / 2.0) / new_zoom
        self.vs.cy = iy - (my - self.height() / 2.0) / new_zoom
        self.vs.notify()

    # ---------- 分屏内单帧步进按钮 (暂停态右上角, 仅作用于本分屏) ----------
    STEP_BTN_W = 26
    STEP_BTN_H = 20
    STEP_BTN_GAP = 4
    STEP_BTN_MARGIN = 6

    def _step_btn_rects(self):
        """返回 (帧退按钮矩形, 帧进按钮矩形); 播放中/无画面/分屏过小时返回 None。"""
        if self.source is None or self._disp is None:
            return None
        if getattr(self.window(), "playing", False):
            return None
        if self.width() < 96 or self.height() < 48:
            return None
        x2 = self.width() - self.STEP_BTN_MARGIN - self.STEP_BTN_W
        x1 = x2 - self.STEP_BTN_GAP - self.STEP_BTN_W
        y = 2
        return (QRect(x1, y, self.STEP_BTN_W, self.STEP_BTN_H),
                QRect(x2, y, self.STEP_BTN_W, self.STEP_BTN_H))

    def step_btn_rect(self, direction):
        """供测试/外部获取某一方向按钮矩形 (-1 帧退 / +1 帧进)。"""
        rects = self._step_btn_rects()
        if not rects:
            return QRect()
        return rects[0] if direction < 0 else rects[1]

    def _step_btn_hit(self, pos):
        rects = self._step_btn_rects()
        if not rects:
            return None
        p = pos.toPoint() if hasattr(pos, "toPoint") else pos
        if rects[0].contains(p):
            return -1
        if rects[1].contains(p):
            return 1
        return None

    def _update_step_hover(self, pos):
        hit = self._step_btn_hit(pos) if self._disp is not None else None
        hit = hit or 0
        if hit != self._step_hover:
            self._step_hover = hit
            rects = self._step_btn_rects()
            if rects:
                self.update(rects[0].united(rects[1]))
            self.setCursor(Qt.PointingHandCursor if hit else Qt.ArrowCursor)

    def mousePressEvent(self, ev):
        if ev.button() == Qt.LeftButton:
            hit = self._step_btn_hit(ev.position())
            if hit is not None:
                # 单分屏帧步进按钮: 消费点击, 不触发拖拽/平移
                self._press_pos = None
                self._pan_from = None
                self._press_button = None
                self._moved = False
                self._step_cb(hit, self)
                return
        self._press_pos = ev.position()
        self._press_button = ev.button()
        self._moved = False
        if self._disp is not None and ev.button() == Qt.LeftButton:
            rect = self._draw_rect()
            _, _, _, _, zoom, cx, cy = rect
            self._pan_from = ((cx, cy), ev.position())

    def mouseMoveEvent(self, ev):
        self._hover_title_tooltip(ev.position())
        self._update_step_hover(ev.position())
        # 广播鼠标所在虚拟坐标, 其他分屏在相同内容点画准星
        ref = self._pos_to_ref(ev.position())
        if ref is not None:
            self.hoverMoved.emit(ref)
        if self._press_pos is None or self._disp is None:
            return
        dx = ev.position().x() - self._press_pos.x()
        dy = ev.position().y() - self._press_pos.y()
        if not self._moved and (dx * dx + dy * dy) > DRAG_THRESH * DRAG_THRESH:
            self._moved = True
        if self._moved and self._pan_from is not None and self._press_button == Qt.LeftButton:
            (pcx, pcy), pm = self._pan_from
            rect = self._draw_rect()
            zoom = rect[4]
            self.vs.fit = False
            self.vs.zoom = zoom
            self.vs.cx = pcx - (ev.position().x() - pm.x()) / zoom
            self.vs.cy = pcy - (ev.position().y() - pm.y()) / zoom
            self.vs.notify()

    def _title_hit(self, pos):
        """返回鼠标是否悬浮在左上角标题条的视频名称文字上。"""
        if self.meta is None:
            return False
        name = self.meta["name"]
        info = meta_title_info(self.meta)
        f = QFont(); f.setPointSize(9)
        tw = QFontMetrics(f).horizontalAdvance("%s  %s" % (name, info)) + 12
        return pos.y() <= 24 and pos.x() <= tw

    def _hover_title_tooltip(self, pos):
        hit = self._step_btn_hit(pos)
        if hit is not None:
            tip = '本屏后退一帧' if hit < 0 else '本屏前进一帧'
        else:
            tip = self.meta["path"] if (self._title_hit(pos) and self.meta) else ""
        if self.toolTip() != tip:
            self.setToolTip(tip)
            if not tip:
                QToolTip.hideText()

    def _pos_to_ref(self, pos):
        """widget 坐标 -> 虚拟坐标 (基准分辨率空间, 全分屏/WipePane 统一)。"""
        rect = self._draw_rect()
        if rect is None:
            return None
        _, _, _, _, zoom, cx, cy = rect
        return QPointF(cx + (pos.x() - self.width() / 2.0) / zoom,
                       cy + (pos.y() - self.height() / 2.0) / zoom)

    def _ref_to_pos(self, ref):
        """虚拟坐标 -> widget 坐标。"""
        _, _, _, _, zoom, cx, cy = self._draw_rect()
        return QPointF(self.width() / 2.0 + (ref.x() - cx) * zoom,
                       self.height() / 2.0 + (ref.y() - cy) * zoom)

    HOVER_MARKER_HALF = 14   # 准星包围盒半宽(px, 圆半径9/十字10/线宽2 + 抗锯齿余量)

    def _hover_marker_rect(self, ref):
        """准星在分屏坐标下的包围盒(供局部刷新); 无准星/未出帧/在屏外返回空矩形。"""
        if ref is None or self._disp is None:
            return QRect()
        pos = self._ref_to_pos(ref)
        # 与 _draw_hover_marker 的可见判断一致
        if not (-30 <= pos.x() <= self.width() + 30
                and -30 <= pos.y() <= self.height() + 30):
            return QRect()
        h = self.HOVER_MARKER_HALF
        return QRect(int(pos.x()) - h, int(pos.y()) - h, 2 * h + 1, 2 * h + 1)

    def set_hover(self, ref):
        """接收其他分屏广播的鼠标位置 (虚拟坐标), None 表示清除。

        只局部刷新旧/新准星所在的小方块(约 29x29), 不整屏重绘 ——
        播放中移动鼠标不再触发所有分屏全量重画, 不会掉帧。
        """
        old = self._hover_ref
        new = QPointF(ref) if ref is not None else None
        if old == new:      # 同一位置重复广播/连续清除: 无需重绘
            return
        old_rect = self._hover_marker_rect(old)
        self._hover_ref = new
        dirty = old_rect.united(self._hover_marker_rect(new))
        if not dirty.isEmpty():
            self.update(dirty)

    def _draw_hover_marker(self, p):
        """跨屏鼠标位置指示: 橙色圆圈 + 十字准星 (与图片对比工具同款)。"""
        if self._hover_ref is None or self._disp is None:
            return
        pos = self._ref_to_pos(self._hover_ref)
        # 仅当位置在本屏附近才画 (拖到视口外就没必要画)
        if not (-30 <= pos.x() <= self.width() + 30
                and -30 <= pos.y() <= self.height() + 30):
            return
        p.setRenderHint(QPainter.Antialiasing, True)
        pen = p.pen()
        pen.setColor(QColor(255, 110, 20))
        pen.setWidthF(2.0)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        r = 9.0
        p.drawEllipse(pos, r, r)
        d = 6.0
        p.drawLine(QPointF(pos.x() - d - 4, pos.y()), QPointF(pos.x() - d, pos.y()))
        p.drawLine(QPointF(pos.x() + d, pos.y()), QPointF(pos.x() + d + 4, pos.y()))
        p.drawLine(QPointF(pos.x(), pos.y() - d - 4), QPointF(pos.x(), pos.y() - d))
        p.drawLine(QPointF(pos.x(), pos.y() + d), QPointF(pos.x(), pos.y() + d + 4))
        p.setRenderHint(QPainter.Antialiasing, False)

    def leaveEvent(self, ev):
        if self.toolTip():
            self.setToolTip("")
            QToolTip.hideText()
        if self._step_hover:
            self._step_hover = 0
            rects = self._step_btn_rects()
            if rects:
                self.update(rects[0].united(rects[1]))
            self.setCursor(Qt.ArrowCursor)
        self.hoverMoved.emit(None)      # 鼠标离开分屏, 清除所有准星

    def mouseReleaseEvent(self, ev):
        # v22.16: 单击不再帧步进 (误触太多), 帧步进走工具栏按钮或左右方向键
        self._press_pos = None
        self._pan_from = None

    def mouseDoubleClickEvent(self, ev):
        # 快速连点分屏右上角帧进/帧退按钮时, Qt 会把第二次按下合并成双击
        # 事件: 这里必须继续按"步进"处理, 否则会掉进下方的画面双击缩放逻辑,
        # 把视角以按钮位置(多在画面外黑边)为锚点切到 100%, 所有分屏一起变黑。
        if ev.button() == Qt.LeftButton:
            hit = self._step_btn_hit(ev.position())
            if hit is not None:
                self._press_pos = None
                self._pan_from = None
                self._press_button = None
                self._moved = False
                self._step_cb(hit, self)
                return
        if self._disp is None:
            return
        h, w = self._disp[1].shape[:2]
        v = self._virt_scale()
        if self.vs.fit:
            rect = self._draw_rect()
            _, _, _, _, zoom, cx, cy = rect
            mx, my = ev.position().x(), ev.position().y()
            ix = cx + (mx - self.width() / 2.0) / zoom
            iy = cy + (my - self.height() / 2.0) / zoom
            # 画面外留白处双击: 锚点夹回画面内容范围, 避免 100% 视角对着黑边
            ix = clamp(ix, 0.0, w * v)
            iy = clamp(iy, 0.0, h * v)
            self.vs.set_100(w * v, h * v, anchor=(ix, iy))
        else:
            self.vs.set_fit()

    # ---------- 绘制 ----------
    def ensure_pixmap(self):
        """把当前帧 32 位 BGRA ndarray 转成设备优化的 QPixmap(按 pts 键控, 每帧只转一次)。

        转一次 QPixmap 后缩放/平移期间 paint 直接 drawPixmap 源裁剪绘制,
        零格式转换 —— QPixmap.fromImage 对 Format_RGB32 原生直转(约 0.3ms/4K),
        且内部已深拷贝, 不能再 img.copy() (那会白白多拷一份 33MB 帧)。
        WipePane(隐藏分屏不触发 paint)也调用本方法构建。
        """
        pts, arr = self._disp
        if self._pm is None or self._pm_pts != pts:
            h, w = arr.shape[:2]
            img = QImage(arr.data, w, h, arr.strides[0], QImage.Format.Format_RGB32)
            self._pm = QPixmap.fromImage(img)
            self._pm_pts = pts
        return self._pm

    def _display_pixmap(self):
        """返回 (QPixmap, 目标矩形)。"""
        pm = self.ensure_pixmap()
        return pm, self._draw_rect()

    def paintEvent(self, ev):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(16, 16, 16))
        if self._disp is None or self._status in ("empty", "error", "lowmem"):
            p.setPen(QColor(140, 146, 156))
            f = QFont(); f.setPointSize(10)
            p.setFont(f)
            if self._status == "error":
                p.drawText(self.rect(), Qt.AlignCenter, "加载失败\n%s" % self._err[:80])
            elif self._status == "lowmem":
                # 内存保护提示(强行加载按钮为子控件, 绘制在文字下方)
                name = self.meta["name"] if self.meta else ""
                p.setPen(QColor(230, 180, 60))
                p.drawText(self.rect().adjusted(0, 0, 0, -90), Qt.AlignCenter,
                           "⚠ 内存不足, 暂未加载\n%s\n%s\n点击下方按钮强行加载"
                           % (name, self._lowmem_msg))
            elif self._status == "empty":
                p.drawText(self.rect(), Qt.AlignCenter, "未加载\n勾选左侧视频进行对比")
            elif self._status == "eof":
                p.drawText(self.rect(), Qt.AlignCenter, "该时间点无画面 (已到结尾)")
            else:
                # ready 但一帧都没解出来: 显式提示解码中, 不留静默黑屏
                # (此前这种情况只画纯黑背景, 一旦解码线程卡住/死亡,
                #  分屏就是"纯黑无文字", 用户无法分辨是没加载还是卡住了)
                name = self.meta["name"] if self.meta else ""
                secs = int(time.monotonic() - self._load_t0) if self._load_t0 else 0
                p.drawText(self.rect(), Qt.AlignCenter,
                           "正在解码 %s … %ds\n(长时间无画面会自动重试)" % (name, secs))
            return
        pm, rect = self._display_pixmap()
        x, y, dw, dh, zoom, cx, cy = rect
        # 源裁剪绘制: 只把画面可见区域缩放到分屏, 开销与源图分辨率无关(流畅关键)
        tx0, ty0 = max(x, 0.0), max(y, 0.0)
        tx1 = min(x + dw, float(self.width()))
        ty1 = min(y + dh, float(self.height()))
        if tx1 > tx0 and ty1 > ty0:
            k = zoom * self._virt_scale()   # 每个原生像素对应的屏幕像素
            p.setRenderHint(QPainter.SmoothPixmapTransform, k <= 4.0)
            p.drawPixmap(QRectF(tx0, ty0, tx1 - tx0, ty1 - ty0), pm,
                         QRectF((tx0 - x) / k, (ty0 - y) / k,
                                (tx1 - tx0) / k, (ty1 - ty0) / k))
        # 标题条: 名称 + 分辨率帧率 + 编码格式/文件码率 + 解码后端徽章(绿色=硬解, 灰=软解)
        name = self.meta["name"] if self.meta else ""
        info = meta_title_info(self.meta)
        hw_label = (HW_LABEL.get(self._hw_backend, str(self._hw_backend).upper())
                    if self._hw_backend else 'CPU')
        hw_txt = "  ·  %s" % hw_label
        p.fillRect(0, 0, self.width(), 24, QColor(0, 0, 0, 150))

        # ---- 右上角实时码率(青色) + 播放帧率(绿色): 先算占位, 标题据此避让 ----
        # 从右往左排: fps 最右, 码率紧邻其左; 标题/解码方式不得压到它们下面
        playing = bool(getattr(self.window(), "playing", False))
        f2 = QFont(); f2.setPointSize(8)
        p.setFont(f2)
        fm2 = p.fontMetrics()
        right_x = self.width() - 6
        stat_boxes = []    # (x, w, text, color)
        if playing:
            br = self.measured_bitrate()
            if br is not None:
                btxt = "%d kbps" % br
                bw_ = fm2.horizontalAdvance(btxt) + 12
                bx = right_x - bw_
                stat_boxes.append((bx, bw_, btxt, QColor(120, 200, 255)))
                right_x = bx - 4
            fps_m = self.measured_fps()
            if fps_m is not None:
                ftxt = "%d fps" % fps_m
                fw_ = fm2.horizontalAdvance(ftxt) + 12
                fx = right_x - fw_
                stat_boxes.append((fx, fw_, ftxt, QColor(120, 230, 140)))
                right_x = fx - 44

        # ---- 左侧标题: 必须用 painter 的真实字体度量 (高 DPI 缩放下
        # QFontMetrics(f) 比 drawText 实际字宽偏大, 会在解码徽章前空出一大段);
        # 右侧给步进按钮 / 实时帧率码率让位, 过长时省略中间文件名保证编码、
        # 码率、解码方式可见; 极端窄窗口裁剪标题, 绝不压到右侧数据 ----
        f = QFont(); f.setPointSize(9)
        p.setFont(f)
        fm_t = p.fontMetrics()
        rects = self._step_btn_rects()
        if rects:
            right_edge = rects[0].left() - 6
        elif stat_boxes:
            right_edge = min(b[0] for b in stat_boxes) - 6
        else:
            right_edge = self.width() - 8
        right_edge = max(8.0, float(right_edge))
        avail = max(0.0, right_edge - 12.0)
        tail = "  %s%s" % (info, hw_txt)
        name_avail = avail - fm_t.horizontalAdvance(tail)
        if name and fm_t.horizontalAdvance(name) > name_avail:
            if name_avail > 24:
                name = fm_t.elidedText(name, Qt.ElideMiddle, int(name_avail))
            else:
                name = ""
        base_txt = ("%s  %s" % (name, info)) if name else info
        p.save()
        p.setClipRect(QRectF(0, 0, right_edge, 24))
        p.setPen(QColor(240, 240, 240))
        p.drawText(8, 16, base_txt)
        if hw_txt:
            p.setPen(QColor(140, 235, 160) if self._hw_backend
                     else QColor(150, 155, 165))
            p.drawText(8 + fm_t.horizontalAdvance(base_txt), 16, hw_txt)
        p.restore()

        for bx, bw_, txt, col in stat_boxes:
            p.fillRect(bx, 3, bw_, 18, QColor(0, 0, 0, 150))
            p.setPen(col)
            p.setFont(f2)
            p.drawText(bx + 6, 16, txt)
        if self._status == "eof":
            stats_left = min([b[0] for b in stat_boxes],
                             default=self.width() - 6.0)
            eof_x = max(8.0, stats_left - 6.0 - fm2.horizontalAdvance("EOF"))
            p.setPen(QColor(210, 170, 70))
            p.setFont(f2)
            p.drawText(eof_x, 16, "EOF")
        # 右下角缩放徽章: 相对本路视频原生像素的缩放比例
        if self._disp is not None:
            z = rect[4] * self._virt_scale()
            f2 = QFont(); f2.setPointSize(8)
            fm = QFontMetrics(f2)
            txt = "%.1f%%" % (z * 100) if z < 0.995 else "%.0f%%" % (z * 100)
            bw_ = fm.horizontalAdvance(txt) + 12
            bx, by = self.width() - bw_ - 6, self.height() - 24
            p.fillRect(bx, by, bw_, 19, QColor(0, 0, 0, 150))
            p.setPen(QColor(120, 190, 255))
            p.setFont(f2)
            p.drawText(bx + 6, by + 14, txt)
        self._draw_step_buttons(p)
        self._draw_prap_overlay(p)
        self._draw_hover_marker(p)

    def _draw_step_buttons(self, p):
        """暂停态右上角: 单分屏帧退 / 帧进两个小按钮 (播放中不显示)。"""
        rects = self._step_btn_rects()
        if not rects:
            return
        p.save()
        p.setRenderHint(QPainter.Antialiasing, True)
        for direction, rect in zip((-1, 1), rects):
            hovered = (self._step_hover == direction)
            p.setPen(QPen(QColor(255, 255, 255, 140 if hovered else 70), 1))
            p.setBrush(QColor(52, 108, 190, 235) if hovered
                       else QColor(0, 0, 0, 165))
            p.drawRoundedRect(QRectF(rect).adjusted(0.5, 0.5, -0.5, -0.5), 4, 4)
            ic = self._step_icons.get(direction)
            if ic is not None:
                p.drawPixmap(QRect(rect.x() + 5, rect.y() + 2, 16, 16), ic)
        p.restore()

    def _draw_prap_overlay(self, p):
        """主观打分: 左下角显示六维分数表 / 计算中提示 (仅暂停态有内容)。"""
        if self._prap_vals is None and not self._prap_pending:
            return
        f8 = QFont(); f8.setPointSize(8)
        fm8 = QFontMetrics(f8)
        badge_w = 0
        if self._disp is not None:
            z = self._draw_rect()[4] * self._virt_scale()
            ztxt = "%.1f%%" % (z * 100) if z < 0.995 else "%.0f%%" % (z * 100)
            badge_w = fm8.horizontalAdvance(ztxt) + 12
        x0 = 6
        if self._prap_vals is not None:
            tw = prap_table_width(self._prap_vals)
            bottom = self.height() - 6
            if x0 + tw > self.width() - badge_w - 16:
                bottom -= 24          # 与右下角缩放徽章横向重叠: 上移一行
            draw_prap_table(p, self._prap_vals, x0, bottom, self.width())
        else:
            tw = prap_pending_width()
            bottom = self.height() - 6
            if x0 + tw > self.width() - badge_w - 16:
                bottom -= 24
            draw_prap_pending(p, x0, bottom)


# ============================================================ 分割对比(2 视频)
class WipePane(QWidget):
    """两视频分割对比视图: 同一画面内, 分割线左侧显示 A 视频、右侧显示 B 视频,
    分割线可左右拖拽, 对比同一内容区域的不同部分。

    缩放/平移坐标与分屏模式共用 ViewState(基准分辨率虚拟坐标系),
    两路视频按归一系数对齐, 分割线两侧显示的必然是同一内容位置;
    解码/帧缓存仍由两个隐藏的 VideoPane 负责, 本视图只做合成绘制。
    """

    hoverMoved = Signal(object)   # 鼠标所在虚拟坐标 (QPointF) 或 None (离开)

    # AB 分割模式下 A / B 两半右上角各有一对单分屏帧退/帧进按钮(尺寸同分屏)
    STEP_BTN_W = VideoPane.STEP_BTN_W
    STEP_BTN_H = VideoPane.STEP_BTN_H
    STEP_BTN_GAP = VideoPane.STEP_BTN_GAP
    STEP_BTN_MARGIN = VideoPane.STEP_BTN_MARGIN

    def __init__(self, pane_a, pane_b, view_state, step_cb, parent=None):
        super().__init__(parent)
        self.pa = pane_a
        self.pb = pane_b
        self.vs = view_state
        self._step_cb = step_cb
        self._step_hover = None          # 命中的步进按钮 (side, direction) 或 None
        self._step_icons = {
            -1: transport_icon('prev', '#e8ecf2').pixmap(20, 20),
            1: transport_icon('next', '#e8ecf2').pixmap(20, 20),
        }
        self._hover_ref = None           # 其他分屏广播来的准星位置 (虚拟坐标)
        self.vs.watchers.append(self)
        self._frac = 0.5                 # 分割线位置(0~1, 相对宽度)
        self._drag = None                # 'divider' / 'pan' / None
        self._pan_from = None
        self._moved = False
        self.setMinimumSize(120, 90)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setFocusPolicy(Qt.NoFocus)
        self.setAttribute(Qt.WA_OpaquePaintEvent)
        self.setMouseTracking(True)

    # ---- 视图几何: 与 VideoPane 相同的虚拟坐标系(基准分辨率) ----
    def _rect(self):
        bw = max(self.vs.base_w, 1)
        bh = max(self.vs.base_h, 1)
        if self.vs.fit:
            zoom = min(self.width() / bw, self.height() / bh)
            cx, cy = bw / 2.0, bh / 2.0
        else:
            zoom, cx, cy = self.vs.zoom, self.vs.cx, self.vs.cy
        dw, dh = bw * zoom, bh * zoom
        return (self.width() / 2.0 - cx * zoom, self.height() / 2.0 - cy * zoom,
                dw, dh, zoom, cx, cy)

    def _divider_x(self):
        return self._frac * self.width()

    def _near_divider(self, pos):
        return abs(pos.x() - self._divider_x()) <= 12

    # ---- A/B 各自右上角的单分屏帧退 / 帧进按钮 (仅暂停态显示) ----
    def _side_pane(self, side):
        return self.pa if side == 0 else self.pb

    def _step_btn_rects_side(self, side):
        """返回该半屏 (0=A 左半, 1=B 右半) 的 (帧退, 帧进) 按钮矩形。

        播放中 / 该路无画面 / 半屏过窄时返回 None。
        """
        if getattr(self.window(), "playing", False):
            return None
        if self._side_pane(side)._disp is None:
            return None
        if self.height() < 48:
            return None
        W = self.width()
        dx = self._divider_x()
        if side == 0:
            avail_w = dx
            x2 = dx - self.STEP_BTN_MARGIN - self.STEP_BTN_W
        else:
            avail_w = W - dx
            x2 = W - self.STEP_BTN_MARGIN - self.STEP_BTN_W
        x1 = x2 - self.STEP_BTN_GAP - self.STEP_BTN_W
        if avail_w < 96 or x1 < 4:
            return None
        y = 2
        return (QRect(int(x1), y, self.STEP_BTN_W, self.STEP_BTN_H),
                QRect(int(x2), y, self.STEP_BTN_W, self.STEP_BTN_H))

    def step_btn_rect(self, side, direction):
        """供测试/外部: 某半屏 (0=A, 1=B) 的帧退(-1)/帧进(+1)按钮矩形。"""
        rects = self._step_btn_rects_side(side)
        if not rects:
            return QRect()
        return rects[0] if direction < 0 else rects[1]

    def _step_btn_hit(self, pos):
        """返回命中的 (side, direction) 或 None。"""
        if getattr(self.window(), "playing", False):
            return None
        p = pos.toPoint() if hasattr(pos, "toPoint") else pos
        for side in (0, 1):
            rects = self._step_btn_rects_side(side)
            if not rects:
                continue
            if rects[0].contains(p):
                return (side, -1)
            if rects[1].contains(p):
                return (side, 1)
        return None

    def _hover_step_of(self, pos):
        hit = self._step_btn_hit(pos) if self._disp_ready() else None
        if hit != self._step_hover:
            self._step_hover = hit
            self.update()
        return hit

    def _disp_ready(self):
        return self.pa._disp is not None or self.pb._disp is not None

    # ---- 标题条布局 (给步进按钮让位, 过长文件名省略) ----
    def _title_entries(self, fm=None):
        """返回 [(side, pt, txt, bar_x, bar_w, text_x)] (与 paint/tooltip 共用)。

        fm 传入 painter.fontMetrics() 时与 drawText 使用同一缩放后度量,
        避免高 DPI 下 QFontMetrics(f) 与实际字宽不一致导致错位/空隙。
        """
        W = float(self.width())
        dx = self._divider_x()
        if fm is None:
            f = QFont(); f.setPointSize(10)
            fm = QFontMetrics(f)
        out = []
        for side, pt in ((0, self.pa), (1, self.pb)):
            meta = pt.meta
            name = meta["name"] if meta else ""
            info = meta_title_info(meta)
            hw_label = (HW_LABEL.get(pt._hw_backend,
                                     str(pt._hw_backend).upper())
                        if pt._hw_backend else 'CPU')
            hw_txt = "  ·  %s" % hw_label
            rects = self._step_btn_rects_side(side)
            if side == 0:
                limit = (rects[0].left() - 6) if rects else (dx - 6)
                avail = limit - 6.0
            else:
                limit = (rects[0].left() - 6) if rects else (W - 6)
                # 右半标题不得越过分割线侵占左半 (否则长文件名会盖住 A 标题)
                avail = limit - (dx + 6.0) - 6.0
            max_w = max(0.0, avail)
            tail = "  %s%s" % (info, hw_txt)
            name_avail = max_w - 12.0 - fm.horizontalAdvance(tail)
            if name_avail > 36 and fm.horizontalAdvance(name) > name_avail:
                name = fm.elidedText(name, Qt.ElideMiddle, int(name_avail))
            txt = "%s%s" % (name, tail)
            tw = min(fm.horizontalAdvance(txt) + 12, int(max_w + 6))
            tw = max(tw, 0)
            bar_x = 0 if side == 0 else int(max(dx + 6.0, limit - tw))
            if side == 1:
                tw = min(tw, int(limit - bar_x))
            out.append((side, pt, txt, bar_x, tw, bar_x + 6))
        return out

    def _draw_step_buttons(self, p):
        """暂停态: A / B 两半右上角的单分屏帧退 / 帧进按钮。"""
        p.save()
        p.setRenderHint(QPainter.Antialiasing, True)
        for side in (0, 1):
            rects = self._step_btn_rects_side(side)
            if not rects:
                continue
            for direction, rect in zip((-1, 1), rects):
                hovered = (self._step_hover == (side, direction))
                p.setPen(QPen(QColor(255, 255, 255, 140 if hovered else 70), 1))
                p.setBrush(QColor(52, 108, 190, 235) if hovered
                           else QColor(0, 0, 0, 165))
                p.drawRoundedRect(QRectF(rect).adjusted(0.5, 0.5, -0.5, -0.5), 4, 4)
                ic = self._step_icons.get(direction)
                if ic is not None:
                    p.drawPixmap(QRect(rect.x() + 5, rect.y() + 2, 16, 16), ic)
        p.restore()

    # ---- 绘制 ----
    def paintEvent(self, ev):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(16, 16, 16))
        ok = all(pt._disp is not None and pt.ensure_pixmap() is not None
                 for pt in (self.pa, self.pb))
        f = QFont(); f.setPointSize(10)
        p.setFont(f)
        p.setPen(QColor(140, 146, 156))
        if not ok:
            p.drawText(self.rect(), Qt.AlignCenter,
                       "等待两路视频出帧...\n(拖动进度条或按空格播放)")
            return
        x, y, dw, dh, zoom, cx, cy = self._rect()
        dx = self._divider_x()
        W, H = float(self.width()), float(self.height())
        # 分割线左右两段, 各自源裁剪绘制(A 取可见区∩左半, B 取可见区∩右半)
        for pt, x0, x1 in ((self.pa, 0.0, dx), (self.pb, dx, W)):
            tx0, ty0 = max(x, x0), max(y, 0.0)
            tx1, ty1 = min(x + dw, x1), min(y + dh, H)
            if tx1 <= tx0 or ty1 <= ty0:
                continue
            k = zoom * pt._virt_scale()   # 该路每个原生像素对应的屏幕像素
            p.setRenderHint(QPainter.SmoothPixmapTransform, k <= 4.0)
            p.drawPixmap(QRectF(tx0, ty0, tx1 - tx0, ty1 - ty0), pt._pm,
                         QRectF((tx0 - x) / k, (ty0 - y) / k,
                                (tx1 - tx0) / k, (ty1 - ty0) / k))
        # 分割线 + 中央拖拽手柄
        p.setRenderHint(QPainter.Antialiasing, True)
        p.fillRect(int(dx) - 1, 0, 3, self.height(), QColor(238, 240, 246, 235))
        hy = H / 2.0
        p.setPen(QColor(40, 42, 48))
        p.setBrush(QColor(245, 246, 250, 240))
        p.drawEllipse(QPointF(dx, hy), 13.0, 13.0)
        p.drawLine(QPointF(dx - 3.5, hy - 5), QPointF(dx - 3.5, hy + 5))
        p.drawLine(QPointF(dx + 3.5, hy - 5), QPointF(dx + 3.5, hy + 5))
        p.setRenderHint(QPainter.Antialiasing, False)
        # 标题: 左 A / 右 B(半透明黑条, 与分屏标题一致); 暂停时给各自右上角
        # 的单分屏步进按钮让位, 标题过长时省略中间文件名
        for _side, _pt, txt, bar_x, tw, text_x in self._title_entries(p.fontMetrics()):
            if tw <= 0:
                continue
            p.fillRect(bar_x, 0, tw, 22, QColor(0, 0, 0, 150))
            p.save()
            p.setClipRect(QRectF(bar_x, 0, tw, 22))
            p.setPen(QColor(240, 240, 240))
            p.drawText(QPointF(text_x, 15), txt)
            p.restore()
        # 缩放徽章: 左下 A 路 / 右下 B 路(相对各自原生像素的缩放比例, 同分屏)
        for pt, align_left in ((self.pa, True), (self.pb, False)):
            if pt._disp is None:
                continue
            z = zoom * pt._virt_scale()
            f2 = QFont(); f2.setPointSize(8)
            fm2 = QFontMetrics(f2)
            ztxt = "%.1f%%" % (z * 100) if z < 0.995 else "%.0f%%" % (z * 100)
            bw2 = fm2.horizontalAdvance(ztxt) + 12
            by = H - 24
            bx = 6 if align_left else W - bw2 - 6
            p.fillRect(int(bx), int(by), bw2, 19, QColor(0, 0, 0, 150))
            p.setPen(QColor(120, 190, 255))
            p.setFont(f2)
            p.drawText(int(bx) + 6, int(by) + 14, ztxt)
        # 实时码率(青色) + 播放帧率(绿色): A 在分割线左侧 / B 在右上角,
        # 都在标题条下方; 各自从右往左排 fps 最右、码率紧邻其左
        if getattr(self.window(), "playing", False):
            f2 = QFont(); f2.setPointSize(8)
            fm2 = QFontMetrics(f2)
            for pt, rx in ((self.pa, dx), (self.pb, W)):
                edge = rx - 6
                br = pt.measured_bitrate()
                if br is not None:
                    btxt = "%d kbps" % br
                    bw3 = fm2.horizontalAdvance(btxt) + 12
                    bx = edge - bw3
                    p.fillRect(int(bx), 26, bw3, 18, QColor(0, 0, 0, 150))
                    p.setPen(QColor(120, 200, 255))
                    p.setFont(f2)
                    p.drawText(int(bx) + 6, 39, btxt)
                    edge = bx - 4
                fps_m = pt.measured_fps()
                if fps_m is None:
                    continue
                ftxt = "%d fps" % fps_m
                fw3 = fm2.horizontalAdvance(ftxt) + 12
                fx = edge - fw3
                p.fillRect(int(fx), 26, fw3, 18, QColor(0, 0, 0, 150))
                p.setPen(QColor(120, 230, 140))
                p.setFont(f2)
                p.drawText(int(fx) + 6, 39, ftxt)
        self._draw_prap_overlay(p)
        self._draw_hover_marker(p)
        self._draw_step_buttons(p)

    def _draw_prap_overlay(self, p):
        """AB 分割模式主观打分: A 左下 / B 右下, 各在自身缩放徽章上方一行。"""
        W, H = float(self.width()), float(self.height())
        bottom = H - 30          # 缩放徽章行(底边 H-5, 高 19)上方留 6px 间隙
        for pt, align_right in ((self.pa, False), (self.pb, True)):
            if pt._prap_vals is not None:
                tw = prap_table_width(pt._prap_vals)
                x0 = (W - 6 - tw) if align_right else 6
                draw_prap_table(p, pt._prap_vals, x0, bottom, self.width())
            elif pt._prap_pending:
                if align_right:
                    draw_prap_pending(p, W - 6, bottom, align_right=True)
                else:
                    draw_prap_pending(p, 6, bottom)

    # ---- 交互 ----
    def wheelEvent(self, ev):
        delta = ev.angleDelta().y()
        if delta == 0:
            return
        _, _, _, _, zoom, cx, cy = self._rect()
        mx, my = ev.position().x(), ev.position().y()
        ix = cx + (mx - self.width() / 2.0) / zoom
        iy = cy + (my - self.height() / 2.0) / zoom
        factor = WHEEL_STEP if delta > 0 else 1.0 / WHEEL_STEP
        new_zoom = clamp(zoom * factor, 0.01, 64.0)
        self.vs.fit = False
        self.vs.zoom = new_zoom
        self.vs.cx = ix - (mx - self.width() / 2.0) / new_zoom
        self.vs.cy = iy - (my - self.height() / 2.0) / new_zoom
        self.vs.notify()

    def mousePressEvent(self, ev):
        self._moved = False
        if ev.button() == Qt.LeftButton:
            hit = self._step_btn_hit(ev.position())
            if hit is not None:
                # A / B 半屏的单分屏帧步进按钮: 消费点击, 不触发拖拽/分割线
                side, direction = hit
                self._drag = None
                self._pan_from = None
                self._step_cb(direction, self._side_pane(side))
                return
            if self._near_divider(ev.position()):
                self._drag = "divider"
            else:
                self._drag = "pan"
                r = self._rect()
                self._pan_from = ((r[5], r[6]), QPointF(ev.position()))
        else:
            self._drag = None

    def mouseMoveEvent(self, ev):
        # 广播鼠标所在虚拟坐标, 其他分屏在相同内容点画准星
        self.hoverMoved.emit(self._pos_to_ref(ev.position()))
        if self._drag == "divider":
            self._frac = clamp(ev.position().x() / max(self.width(), 1), 0.02, 0.98)
            self._moved = True
            self.update()
            return
        if self._drag == "pan" and self._pan_from is not None:
            (pcx, pcy), pm = self._pan_from
            dx_ = ev.position().x() - pm.x()
            dy_ = ev.position().y() - pm.y()
            if not self._moved and dx_ * dx_ + dy_ * dy_ > DRAG_THRESH * DRAG_THRESH:
                self._moved = True
            if self._moved:
                zoom = self._rect()[4]
                self.vs.fit = False
                self.vs.zoom = zoom
                self.vs.cx = pcx - dx_ / zoom
                self.vs.cy = pcy - dy_ / zoom
                self.vs.notify()
            return
        # 悬停: 步进按钮高亮 / 指针, 分割线附近变左右分割光标
        hit = self._hover_step_of(ev.position())
        if hit is not None:
            self.setCursor(Qt.PointingHandCursor)
        else:
            self.setCursor(Qt.SplitHCursor if self._near_divider(ev.position())
                           else Qt.ArrowCursor)
        self._hover_title_tooltip(ev.position())

    def _hover_title_tooltip(self, pos):
        """悬浮在步进按钮 / A(左上) / B(右上)标题条上时显示对应提示。"""
        tip = ""
        hit = self._step_btn_hit(pos)
        if hit is not None:
            side, direction = hit
            tip = '%s 屏%s一帧' % ('A' if side == 0 else 'B',
                                  '后退' if direction < 0 else '前进')
        elif pos.y() <= 22:
            for _side, pt, _txt, bar_x, tw, _tx in self._title_entries():
                if bar_x <= pos.x() <= bar_x + tw and pt.meta is not None:
                    tip = pt.meta["path"]
                    break
        if self.toolTip() != tip:
            self.setToolTip(tip)
            if not tip:
                QToolTip.hideText()

    def mouseReleaseEvent(self, ev):
        # v22.16: 单击不再帧步进 (误触太多), 帧步进走工具栏按钮或左右方向键
        self._drag = None
        self._pan_from = None

    def mouseDoubleClickEvent(self, ev):
        # 快速连点步进按钮: Qt 把第二次按下合成为双击, 这里要继续按步进处理,
        # 不能掉进下方的画面双击缩放(会把两半一起切到 100% / 黑边)
        if ev.button() == Qt.LeftButton:
            hit = self._step_btn_hit(ev.position())
            if hit is not None:
                side, direction = hit
                self._drag = None
                self._pan_from = None
                self._step_cb(direction, self._side_pane(side))
                return
        if self.vs.fit:
            _, _, _, _, zoom, cx, cy = self._rect()
            mx, my = ev.position().x(), ev.position().y()
            ix = cx + (mx - self.width() / 2.0) / zoom
            iy = cy + (my - self.height() / 2.0) / zoom
            ix = clamp(ix, 0.0, self.vs.base_w)
            iy = clamp(iy, 0.0, self.vs.base_h)
            self.vs.set_100(self.vs.base_w, self.vs.base_h, anchor=(ix, iy))
        else:
            self.vs.set_fit()

    def leaveEvent(self, ev):
        self.setCursor(Qt.ArrowCursor)
        if self._step_hover is not None:
            self._step_hover = None
            self.update()
        if self.toolTip():
            self.setToolTip("")
            QToolTip.hideText()
        self.hoverMoved.emit(None)      # 鼠标离开, 清除所有准星

    # ---- 跨屏准星 (与 VideoPane 同一虚拟坐标系) ----
    def _pos_to_ref(self, pos):
        """widget 坐标 -> 虚拟坐标 (基准分辨率空间)。"""
        _, _, _, _, zoom, cx, cy = self._rect()
        return QPointF(cx + (pos.x() - self.width() / 2.0) / zoom,
                       cy + (pos.y() - self.height() / 2.0) / zoom)

    def _ref_to_pos(self, ref):
        """虚拟坐标 -> widget 坐标。"""
        _, _, _, _, zoom, cx, cy = self._rect()
        return QPointF(self.width() / 2.0 + (ref.x() - cx) * zoom,
                       self.height() / 2.0 + (ref.y() - cy) * zoom)

    def _hover_marker_rect(self, ref):
        """准星在分割视图坐标下的包围盒(供局部刷新)。"""
        if ref is None or self.pa._disp is None or self.pb._disp is None:
            return QRect()
        pos = self._ref_to_pos(ref)
        if not (-30 <= pos.x() <= self.width() + 30
                and -30 <= pos.y() <= self.height() + 30):
            return QRect()
        h = 14
        return QRect(int(pos.x()) - h, int(pos.y()) - h, 2 * h + 1, 2 * h + 1)

    def set_hover(self, ref):
        """接收其他视图广播的鼠标位置 (虚拟坐标), None 表示清除。

        与 VideoPane 一致: 只局部刷新旧/新准星所在的小方块, 不整屏重画。
        """
        old = self._hover_ref
        new = QPointF(ref) if ref is not None else None
        if old == new:      # 同一位置重复广播/连续清除: 无需重绘
            return
        old_rect = self._hover_marker_rect(old)
        self._hover_ref = new
        dirty = old_rect.united(self._hover_marker_rect(new))
        if not dirty.isEmpty():
            self.update(dirty)

    def _draw_hover_marker(self, p):
        """跨屏鼠标位置指示: 橙色圆圈 + 十字准星 (与图片对比工具同款)。"""
        if self._hover_ref is None:
            return
        pos = self._ref_to_pos(self._hover_ref)
        if not (-30 <= pos.x() <= self.width() + 30
                and -30 <= pos.y() <= self.height() + 30):
            return
        p.setRenderHint(QPainter.Antialiasing, True)
        pen = p.pen()
        pen.setColor(QColor(255, 110, 20))
        pen.setWidthF(2.0)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        r = 9.0
        p.drawEllipse(pos, r, r)
        d = 6.0
        p.drawLine(QPointF(pos.x() - d - 4, pos.y()), QPointF(pos.x() - d, pos.y()))
        p.drawLine(QPointF(pos.x() + d, pos.y()), QPointF(pos.x() + d + 4, pos.y()))
        p.drawLine(QPointF(pos.x(), pos.y() - d - 4), QPointF(pos.x(), pos.y() - d))
        p.drawLine(QPointF(pos.x(), pos.y() + d), QPointF(pos.x(), pos.y() + d + 4))
        p.setRenderHint(QPainter.Antialiasing, False)


# ============================================================ 进度条
class SeekSlider(QSlider):
    """支持单击跳转 + 悬浮时间提示 + 入/出点循环标记的进度条。

    - 单击跳转: 默认 QSlider 点击滑块外区域只会翻页步进, 这里拦截鼠标
      按下, 点在 groove(滑轨)上时直接把滑块设到该位置并走与拖拽完全
      相同的 pressed/released 信号链 (pause -> 预览 seek -> 松开最终
      seek); 点在滑块上则保持原生拖拽行为不变。
    - 悬浮提示: 鼠标移动时上方浮窗显示该位置对应的时间点, 以及入/出点
      设置提示。
    - 入/出点循环: 右键依次设置入点/出点(已设满时再次右键=清除重设),
      播放在两点间循环; 左键按住竖线可拖动移动; 悬浮竖线时上方显示
      ✕ 操作条, 点击可删除该点或全部。
    """

    LOOP_MIN = 0.1     # 入/出点最小间隔(秒)
    HIT_R = 6          # 竖线命中半径(px)
    CHIP_H = 14        # 顶部 ✕ 操作条高度(y<CHIP_H 为删除热区, 下方为拖动区)
    COLOR_IN = QColor('#ff9f43')    # 入点: 橙
    COLOR_OUT = QColor('#38bdf8')   # 出点: 蓝

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._click_jump = False
        self.win = None                 # CompareWindow 回引用(循环点真值)
        self.setMouseTracking(True)     # 悬浮时间提示需要 move 无按键也触发
        self.setMinimumHeight(24)       # 顶部留给 ✕ 操作条, 下方留给拖动
        self._hover_marker = None       # 'in'/'out'/None: 悬浮中的标记线
        self._mk_drag = None            # 正在左键拖动的标记
        self._tip_key = None            # 上次提示 (x, y, 文本), 防重复闪烁

    # ---------------- 几何 ----------------
    def _groove_rect(self):
        opt = QStyleOptionSlider()
        self.initStyleOption(opt)
        return self.style().subControlRect(
            QStyle.CC_Slider, opt, QStyle.SC_SliderGroove, self)

    def _pos_to_value(self, x):
        """groove 内横坐标 -> 滑块值 (越界钳到两端)。"""
        groove = self._groove_rect()
        if groove.width() <= 0 or self.maximum() <= self.minimum():
            return None
        frac = clamp((x - groove.x()) / groove.width(), 0.0, 1.0)
        return round(self.minimum() + frac * (self.maximum() - self.minimum()))

    def _x_to_sec(self, x):
        """groove 内横坐标 -> 秒 (未就绪返回 None)。"""
        groove = self._groove_rect()
        if groove.width() <= 0 or self.maximum() <= self.minimum():
            return None
        frac = clamp((x - groove.x()) / groove.width(), 0.0, 1.0)
        return (self.minimum() + frac * (self.maximum() - self.minimum())) / 1000.0

    def _marker_x(self, which):
        """入/出点时刻 -> 本滑条上的横坐标 (未设置/未就绪返回 None)。"""
        win = self.win
        if win is None:
            return None
        t = getattr(win, '_loop_' + which, None)
        if t is None:
            return None
        groove = self._groove_rect()
        if groove.width() <= 0 or self.maximum() <= self.minimum():
            return None
        frac = clamp(t * 1000.0 / (self.maximum() - self.minimum()), 0.0, 1.0)
        return groove.x() + frac * groove.width()

    def _marker_hit(self, x):
        """横坐标命中的标记 ('in'/'out'/None), 两线都命中取更近者。"""
        best, bd = None, self.HIT_R
        for which in ('in', 'out'):
            mx = self._marker_x(which)
            if mx is not None:
                d = abs(x - mx)
                if d <= bd:
                    best, bd = which, d
        return best

    # ---------------- 悬浮提示 ----------------
    @staticmethod
    def _fmt_t(t):
        m = int(t // 60)
        return "%02d:%06.3f" % (m, t - m * 60)

    def _hover_text(self, x, hit):
        win = self.win
        t = self._x_to_sec(x)
        if t is None:
            return None
        if win is None:
            return self._fmt_t(t)
        if hit:
            cur = getattr(win, '_loop_' + hit, None)
            txt = '%s %s\n点击顶部 ✕: 删除  ·  按住竖线(下半段)拖动: 移动' % (
                '入点' if hit == 'in' else '出点', self._fmt_t(cur or 0.0))
        else:
            txt = self._fmt_t(t)
            if win._loop_in is None:
                txt += '\n右键: 设置入点'
            elif win._loop_out is None:
                txt += '\n右键: 设置出点 (须在入点之后)'
            else:
                txt += '\n右键: 清除入/出点并重新设置'
        return txt

    def _show_tip(self, x, hit):
        txt = self._hover_text(x, hit)
        if txt is None:
            return
        pos = QCursor.pos()
        # 内容和位置都没变时不再调用, 避免部分平台下提示框闪烁
        key = (pos.x(), pos.y(), txt)
        if self._tip_key == key:
            return
        self._tip_key = key
        QToolTip.showText(pos, txt, self)

    # ---------------- 标记操作条 (悬浮竖线时顶部 ✕) ----------------
    def _chip_font(self):
        f = self.font()
        f.setPointSize(8)
        return f

    def _chip_actions(self, which):
        """悬浮标记线时顶部的操作条 [(文本, 动作, 矩形)]。"""
        win = self.win
        mx = self._marker_x(which)
        if mx is None:
            return []
        fm = QFontMetrics(self._chip_font())
        acts = []
        x = int(mx)
        for label, act in (('✕ 入点' if which == 'in' else '✕ 出点', 'one'),):
            w = fm.horizontalAdvance(label) + 14
            rx = clamp(x - w // 2, 0, max(self.width() - w, 0))
            acts.append((label, act, QRect(rx, 0, w, self.CHIP_H)))
        if win is not None and win._loop_in is not None and win._loop_out is not None:
            label = '✕ 全部'
            w = fm.horizontalAdvance(label) + 14
            # 排在第一个操作条左侧, 避免重叠
            rx = clamp(acts[-1][2].x() - w - 4, 0, max(self.width() - w, 0))
            ry = acts[-1][2].y()
            acts.append((label, 'all', QRect(rx, ry, w, self.CHIP_H)))
        return acts

    # ---------------- 绘制 ----------------
    def paintEvent(self, ev):
        super().paintEvent(ev)
        win = self.win
        if win is None or self.maximum() <= self.minimum():
            return
        g = self._groove_rect()
        if g.width() <= 0:
            return
        p = QPainter(self)
        hover_chips = None
        for which, color in (('in', self.COLOR_IN), ('out', self.COLOR_OUT)):
            mx = self._marker_x(which)
            if mx is None:
                continue
            # 竖线贯穿滑条(比 groove 稍高一点, 便于发现); 悬浮时加粗高亮
            w = 5 if which == self._hover_marker else 3
            p.fillRect(QRect(int(mx) - w // 2, 0, w, self.height()), color)
            if which == self._hover_marker:
                hover_chips = self._chip_actions(which)
        # ✕ 操作条最后画, 避免被加粗竖线盖住
        if hover_chips:
            p.setFont(self._chip_font())
            for label, act, r in hover_chips:
                p.fillRect(r, QColor(30, 34, 40, 235))
                p.setPen(QColor('#e8ecf2'))
                p.drawText(r, Qt.AlignCenter, label)

    # ---------------- 鼠标交互 ----------------
    def mousePressEvent(self, ev):
        x = ev.position().x()
        # 右键: 设置/重设入出点 (循环设置的入口)
        if ev.button() == Qt.RightButton and self.win is not None:
            t = self._x_to_sec(x)
            if t is not None:
                self.win._loop_right_click(t)
                ev.accept()
                return
        if ev.button() == Qt.LeftButton and self.win is not None:
            y = ev.position().y()
            # 顶部 ✕ 操作条区 (y<CHIP_H): 点击删除单点/全部。
            # 独立于竖线命中判定(操作条可能比命中半径宽); 两标记的操作条
            # 重叠时取标记横坐标离点击点最近者。
            if y < self.CHIP_H:
                cands = []
                for which in ('in', 'out'):
                    mx = self._marker_x(which)
                    if mx is None:
                        continue
                    for _label, act, r in self._chip_actions(which):
                        if r.contains(ev.position().toPoint()):
                            cands.append((abs(mx - x), which, act))
                if cands:
                    cands.sort()
                    _, which, act = cands[0]
                    self.win._loop_delete(which if act == 'one' else None)
                    self._hover_marker = None
                    ev.accept()
                    return
            # 竖线下半段: 开始拖动该标记 (不暂停播放, 不触发 seek)
            hit = self._marker_hit(x)
            if hit is not None and y >= self.CHIP_H:
                self._mk_drag = hit
                ev.accept()
                return
        self._mk_drag = None
        if ev.button() == Qt.LeftButton:
            opt = QStyleOptionSlider()
            self.initStyleOption(opt)
            on_handle = self.style().subControlRect(
                QStyle.CC_Slider, opt, QStyle.SC_SliderHandle,
                self).contains(ev.position().toPoint())
            if not on_handle:
                v = self._pos_to_value(x)
                if v is not None:
                    self._click_jump = True
                    self.sliderPressed.emit()   # 复用拖拽入口: 暂停+置拖拽态
                    self.setValue(v)            # valueChanged -> 预览 seek
                    ev.accept()
                    return
        self._click_jump = False
        super().mousePressEvent(ev)

    def mouseMoveEvent(self, ev):
        x = ev.position().x()
        if self._mk_drag and self.win is not None:
            t = self._x_to_sec(x)
            if t is not None:
                self.win._loop_marker_moved(self._mk_drag, t)
            ev.accept()
            return
        hit = self._marker_hit(x)
        if hit != self._hover_marker:
            self._hover_marker = hit
            self.update()
        # 顶部 ✕ 条区用手指光标, 竖线拖动区用左右调整光标
        if hit and ev.position().y() < self.CHIP_H:
            self.setCursor(Qt.PointingHandCursor)
        else:
            self.setCursor(Qt.SizeHorCursor if hit else Qt.ArrowCursor)
        self._show_tip(x, hit)
        if not hit:
            super().mouseMoveEvent(ev)

    def mouseReleaseEvent(self, ev):
        if self._mk_drag:
            self._mk_drag = None
            ev.accept()
            return
        if self._click_jump and ev.button() == Qt.LeftButton:
            self._click_jump = False
            self.sliderReleased.emit()          # 复用拖拽出口: 最终 seek
            ev.accept()
            return
        super().mouseReleaseEvent(ev)

    def leaveEvent(self, ev):
        self._hover_marker = None
        self._tip_key = None
        self.setCursor(Qt.ArrowCursor)
        QToolTip.hideText()
        self.update()
        super().leaveEvent(ev)


# ============================================================ 主窗口
class CompareWindow(QMainWindow):
    prapScored = Signal(object, object)   # (帧 key, (epoch, 结果|None)) 后台打分完成

    # QSplitter 的 sizes() 不能直接动画, 用伪属性驱动每帧 setSizes()
    def _left_width_get(self):
        return int(getattr(self, '_left_anim_w', 0))

    def _left_width_set(self, w):
        w = int(w)
        self._left_anim_w = w
        total = self.splitter.width()
        if total <= 0:
            return
        # QSplitter 会卡在左栏 minimumSizeHint(~362px), 动画期间临时
        # 放宽为 Ignored, 让 0~362 的中间宽度也能生效
        if self.left_panel.sizePolicy().horizontalPolicy() != QSizePolicy.Policy.Ignored:
            self.left_panel.setSizePolicy(QSizePolicy.Policy.Ignored,
                                          QSizePolicy.Policy.Preferred)
        self.splitter.setSizes([w, max(0, total - w)])

    _leftPanelWidth = Property(int, _left_width_get, _left_width_set)

    def __init__(self):
        super().__init__()
        self.setWindowTitle('%s v%s' % (APP_NAME, APP_VERSION))
        self.setWindowIcon(app_icon())   # 标题栏/任务栏窗口图标
        # 窗口尺寸自适应屏幕: 默认 1500x900, 但不超过屏幕可用区域的 92%
        # (高 DPI 缩放/小屏下 900 逻辑高度会把下边缘顶出屏幕外)
        scr = QApplication.primaryScreen()
        if scr is not None:
            ag = scr.availableGeometry()
            self.resize(min(1500, int(ag.width() * 0.92)),
                        min(900, int(ag.height() * 0.92)))
        else:
            self.resize(1500, 900)
        self.setAcceptDrops(True)   # 支持拖放视频文件/文件夹到窗口添加

        self.vs = ViewState()
        self.videos = []                 # [VideoListItemWidget] 列表顺序 = 分屏顺序
        self.panes = []
        self.metas = []
        self._split_mode = False         # 分割对比模式(仅 2 个视频)
        self._wipe_pane = None
        # 共享主题: 浅色/深色一键切换, 跨启动记忆 (样式在 ThemeController 内应用到 app)
        self.theme_ctl = ThemeController()
        # 持久化设置(QSettings, Windows 下存注册表): 记住上次打开视频的目录
        self._settings = QSettings("ArcVideoTools", "VideoCompareTool")
        self._last_dir = self._settings.value("last_dir", "", str) or ""
        # ---- 主观打分 (暂停态 PRAP 实时打分) ----
        self._prap_on = False             # 打分模式开关 (★ 按钮高亮); 播放中不生效
        self._prap_cache = {}             # 帧 key -> (dims, vals)
        self._prap_queued = set()         # 已提交后台、尚未返回的帧 key
        self._prap_epoch = 0              # 跳转/起播/关闭自增: 旧任务结果只入缓存不显示
        self._prap_inbox = queue.Queue()  # 后台串行打分队列 (epoch, key, ndarray)
        self._prap_thread = None
        self._prap_err_shown = False
        self.prapScored.connect(self._on_prap_score)
        # 解码方式: None=软解(默认), 'auto'=自动分配, 或指定后端名; 跨启动记忆
        self._hw_mode = None
        _saved_hw = self._settings.value("hwMode", "", str)
        if _saved_hw == "auto" or _saved_hw in HW_BACKENDS_ALL:
            self._hw_mode = _saved_hw
        self.duration = 0.0
        self.playing = False
        self._resume_ok = False        # 上次停止是"暂停"而非 seek/跳转: 可按续播方案起播
        self._start_barrier = None     # 播放起步栅栏: set(pane idx) 等各自首帧就绪
        self._clock_t = 0.0
        self._elapsed = QElapsedTimer()
        self._t0 = 0.0
        self._last_tick_ms = None
        self._fs_mode = False
        self._fs_prev_left = None

        splitter = QSplitter(Qt.Horizontal)
        self.setCentralWidget(splitter)
        # 左栏显隐动画: 记住展开宽度, 用伪属性动画驱动 QSplitter.sizes()
        self.splitter = splitter
        self._left_anim_w = 0
        self._left_width_saved = 0
        self._left_want_visible = True
        self._left_anim = QPropertyAnimation(self, b'_leftPanelWidth')
        self._left_anim.setDuration(220)
        self._left_anim.setEasingCurve(QEasingCurve.InOutCubic)
        self._left_anim.finished.connect(self._on_left_anim_finished)

        # ---- 左栏 ----
        left = QFrame()
        left.setObjectName('leftPanel')
        self._left_policy_saved = left.sizePolicy()  # 动画期间临时放宽, 结束后恢复
        lv = QVBoxLayout(left)
        lv.setContentsMargins(8, 8, 8, 8)
        lv.setSpacing(6)
        lab = QLabel('视频 (勾选 = 显示分屏, 拖动可排序, 最多 9 个):')
        lab.setObjectName('sectionLabel')
        lv.addWidget(lab)
        # 按钮放列表上方: 列表拖到窗口底部时按钮也始终在可视区附近
        grid = QGridLayout()
        grid.setSpacing(4)
        b_add = QPushButton('添加视频...')
        b_add.clicked.connect(self.add_files)
        grid.addWidget(b_add, 0, 0)
        b_clear = QPushButton('清空')
        b_clear.clicked.connect(self.clear_videos)
        grid.addWidget(b_clear, 0, 1)
        lv.addLayout(grid)
        self.video_list = VideoList(self)
        self.video_list.setObjectName('videoList')
        self.video_list.setToolTip('拖动调整分屏顺序')
        lv.addWidget(self.video_list, 1)
        self.left_panel = left
        splitter.addWidget(left)

        # ---- 右侧 ----
        right = QWidget()
        rv = QVBoxLayout(right)
        rv.setContentsMargins(0, 0, 0, 0)
        rv.setSpacing(0)
        self.rv = rv

        tool = QHBoxLayout()
        tool.setContentsMargins(10, 8, 10, 8)
        tool.setSpacing(6)
        self.btn_toggle_left = QPushButton('⟨')
        self.btn_toggle_left.setObjectName('btnToggleLeft')
        self.btn_toggle_left.setFixedWidth(32)
        self.btn_toggle_left.setToolTip('显示/隐藏视频列表')
        self.btn_toggle_left.clicked.connect(self.toggle_left_panel)
        tool.addWidget(self.btn_toggle_left)
        # 播放控制: 纯图标按钮, 文字去掉(快捷键说明移到 tooltip)
        c = get_colors()
        self._ic_play = transport_icon('play', '#ffffff')   # 蓝底白图标
        self._ic_pause = transport_icon('pause', '#ffffff')
        self.btn_play = QPushButton()
        self.btn_play.setObjectName('btnPlay')
        self.btn_play.setIcon(self._ic_play)
        self.btn_play.setIconSize(QSize(18, 18))
        self.btn_play.setFixedWidth(38)
        self.btn_play.setCursor(Qt.PointingHandCursor)
        self.btn_play.setToolTip('播放/暂停 (空格)')
        self.btn_play.clicked.connect(self.toggle_play)
        tool.addWidget(self.btn_play)
        b_prev = QPushButton()
        b_prev.setObjectName('btnPrevFrame')
        b_prev.setIcon(transport_icon('prev', c['text_2']))
        b_prev.setIconSize(QSize(18, 18))
        b_prev.setFixedWidth(34)
        b_prev.setCursor(Qt.PointingHandCursor)
        b_prev.setToolTip('后退一帧 (←)')
        b_prev.clicked.connect(lambda: self.step(-1))
        tool.addWidget(b_prev)
        b_next = QPushButton()
        b_next.setObjectName('btnNextFrame')
        b_next.setIcon(transport_icon('next', c['text_2']))
        b_next.setIconSize(QSize(18, 18))
        b_next.setFixedWidth(34)
        b_next.setCursor(Qt.PointingHandCursor)
        b_next.setToolTip('前进一帧 (→)')
        b_next.clicked.connect(lambda: self.step(+1))
        tool.addWidget(b_next)
        self._btn_prev, self._btn_next = b_prev, b_next
        # 复位按钮: 纯旋转箭头图标 (不带文字, 宽度与帧进/帧退按钮一致)
        self._ic_reset = transport_icon('reset', c['text_2'])
        self.btn_reset = QPushButton()
        self.btn_reset.setObjectName('btnReset')
        self.btn_reset.setIcon(self._ic_reset)
        self.btn_reset.setIconSize(QSize(18, 18))
        self.btn_reset.setFixedWidth(34)
        self.btn_reset.setCursor(Qt.PointingHandCursor)
        self.btn_reset.setToolTip('复位到开头并清除偏移 (Home)')
        self.btn_reset.clicked.connect(self.reset_all)
        tool.addWidget(self.btn_reset)
        self.slider = SeekSlider(Qt.Horizontal)
        self.slider.win = self
        self.slider.setRange(0, 0)
        self.slider.setToolTip('单击/拖动跳转所有分屏')
        self.slider.sliderPressed.connect(self._on_slider_press)
        self.slider.sliderReleased.connect(self._on_slider_release)
        self.slider.valueChanged.connect(self._on_slider_moved)
        tool.addWidget(self.slider, 1)
        self.time_label = QLabel('00:00.000 / 00:00.000')
        self.time_label.setObjectName('timeLabel')
        tool.addWidget(self.time_label)
        # 适配(F) / 100%(1) 按钮已移除, 快捷键 F / 1 与双击分屏切换仍可用
        self.btn_split = QPushButton('⇔ AB')
        self.btn_split.setObjectName('btnSplit')
        self.btn_split.setCheckable(True)
        # 仅恰好勾选 2 个视频时显示(其他时候隐藏), rebuild_panes 维护
        self.btn_split.setVisible(False)
        self.btn_split.setToolTip('AB 对比: 两路合为一屏分割对比')
        self.btn_split.clicked.connect(self._toggle_split_mode)
        tool.addWidget(self.btn_split)
        self.btn_fs = QPushButton('⛶')
        self.btn_fs.setObjectName('btnFs')
        self.btn_fs.setToolTip('全屏对比 (F / F11)')
        self.btn_fs.clicked.connect(self.toggle_fullscreen_mode)
        tool.addWidget(self.btn_fs)
        # 主观打分按钮 (星形纯图标, 不占文字和进度条宽度): 仅暂停时可用
        self._ic_score_on = prap_score_icon('#ffffff')   # 开启(蓝底)时白星
        self._ic_score_off = prap_score_icon(c['text_2'])
        self.btn_score = QPushButton()
        self.btn_score.setObjectName('btnScore')
        self.btn_score.setCheckable(True)
        self.btn_score.setIcon(self._ic_score_off)
        self.btn_score.setIconSize(QSize(18, 18))
        self.btn_score.setFixedWidth(30)
        self.btn_score.setCursor(Qt.PointingHandCursor)
        self.btn_score.setToolTip('主观打分: 仅暂停可用 (播放中禁用)')
        self.btn_score.clicked.connect(self._on_score_btn)
        tool.addWidget(self.btn_score)
        # 解码设置按钮(齿轮): 点击弹出浮窗配置软解/自动分配/指定硬解后端。
        # 默认软解: GPU 解码引擎通常只有 1 个, 多路并发硬解会排队;
        # 自动分配模式会把各路分摊到不同后端, 尽量都跑硬解
        self.btn_hw = QPushButton()
        self.btn_hw.setObjectName('btnGear')
        pm_gear = QPixmap(18, 18)
        pm_gear.fill(Qt.transparent)
        pg = QPainter(pm_gear)
        pg.setRenderHint(QPainter.Antialiasing, True)
        gf = QFont(); gf.setPointSize(13)
        pg.setFont(gf)
        pg.setPen(QColor(120, 126, 136))
        pg.drawText(pm_gear.rect(), Qt.AlignCenter, '⚙')
        pg.end()
        self.btn_hw.setIcon(QIcon(pm_gear))
        self.btn_hw.setIconSize(QSize(18, 18))
        self.btn_hw.setFixedWidth(30)   # 高度不锁, 与左侧按钮取同一布局高度
        self.btn_hw.setToolTip('解码设置: 软解 / 硬解')
        self.btn_hw.setCursor(Qt.PointingHandCursor)
        self.btn_hw.clicked.connect(self._show_decode_settings)
        tool.addWidget(self.btn_hw)
        b_help = QPushButton()
        b_help.setIcon(self.style().standardIcon(QStyle.SP_MessageBoxQuestion))
        b_help.setFixedWidth(30)
        b_help.setIconSize(QSize(16, 16))
        b_help.setToolTip('使用帮助 (F1)')
        b_help.setCursor(Qt.PointingHandCursor)
        self.b_help = b_help
        b_help.clicked.connect(lambda: show_help_dialog(self))
        tool.addWidget(b_help)
        # 关于按钮: 打开帮助的「关于」页 (版本 + 联系人)
        self.btn_about = QPushButton()
        self.btn_about.setObjectName('btnAbout')
        self.btn_about.setIcon(self.style().standardIcon(QStyle.SP_MessageBoxInformation))
        self.btn_about.setFixedWidth(30)
        self.btn_about.setIconSize(QSize(16, 16))
        self.btn_about.setToolTip('关于: 版本与联系方式')
        self.btn_about.setCursor(Qt.PointingHandCursor)
        self.btn_about.clicked.connect(
            lambda: show_help_dialog(self, section='sec-about'))
        tool.addWidget(self.btn_about)
        # 浅色/深色主题切换按钮 (共享主题模块提供图标与记忆)
        self.btn_theme = self.theme_ctl.make_button(self)
        tool.addWidget(self.btn_theme)
        # 主题切换后重画帧步进图标(QSS color 管不到 button icon)
        self.theme_ctl.on_change(self._on_transport_theme)
        # 统一工具栏按钮高度: 全部垂直 Expanding, 取同一布局高度
        # (纯图标按钮 sizeHint 偏高, 文字按钮偏矮, 锁死任意高度都会错位)
        for b in (self.btn_toggle_left, self.btn_play, b_prev, b_next,
                  self.btn_reset, self.btn_split, self.btn_fs, self.btn_score,
                  self.btn_hw, b_help, self.btn_about, self.btn_theme):
            sp = b.sizePolicy()
            sp.setVerticalPolicy(QSizePolicy.Expanding)
            b.setSizePolicy(sp)
        tool_widget = QFrame()
        tool_widget.setObjectName('toolBar')
        tool_widget.setLayout(tool)
        rv.addWidget(tool_widget)
        self.tool_bar_widget = tool_widget

        self.pane_host = QWidget()
        self.pane_host.setAutoFillBackground(True)
        pal = self.pane_host.palette()
        pal.setColor(QPalette.Window, QColor(45, 45, 48))
        self.pane_host.setPalette(pal)
        self.pane_layout = QGridLayout(self.pane_host)
        self.pane_layout.setContentsMargins(0, 0, 0, 0)
        self.pane_layout.setSpacing(2)
        rv.addWidget(self.pane_host, 1)
        splitter.addWidget(right)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([280, 1220])
        self.splitter = splitter

        # 拖动进度条预览防抖
        self._seek_timer = QTimer(self)
        self._seek_timer.setSingleShot(True)
        self._seek_timer.setInterval(80)
        self._seek_timer.timeout.connect(self._seek_preview)
        self._slider_dragging = False
        self._drag_slider = None             # 正在拖动的进度条(主条/全屏条)

        # 入/出点循环播放 (进度条右键设置, 两点间循环对比某一段)
        self._loop_in = None                 # 入点(秒) / None
        self._loop_out = None                # 出点(秒) / None

        # 全屏悬浮控制条: 鼠标移到屏幕底部浮现, 支持播放/暂停与 seek
        self._fs_bar = QFrame(self)
        self._fs_bar.setObjectName('fsBar')
        fl = QHBoxLayout(self._fs_bar)
        fl.setContentsMargins(12, 6, 12, 6)
        fl.setSpacing(8)
        self.btn_play_fs = QPushButton('▶')
        self.btn_play_fs.setFixedWidth(36)
        self.btn_play_fs.setToolTip('播放/暂停 (空格)')
        self.btn_play_fs.clicked.connect(self.toggle_play)
        fl.addWidget(self.btn_play_fs)
        # 全屏悬浮条复位按钮: 深色底用亮色旋转箭头, 与工具栏复位同功能
        self._ic_reset_fs = transport_icon('reset', '#eef1f5')
        self.btn_reset_fs = QPushButton()
        self.btn_reset_fs.setObjectName('btnResetFs')
        self.btn_reset_fs.setIcon(self._ic_reset_fs)
        self.btn_reset_fs.setIconSize(QSize(16, 16))
        self.btn_reset_fs.setFixedWidth(34)
        self.btn_reset_fs.setCursor(Qt.PointingHandCursor)
        self.btn_reset_fs.setToolTip('复位到开头并清除偏移 (Home)')
        self.btn_reset_fs.clicked.connect(self.reset_all)
        fl.addWidget(self.btn_reset_fs)
        self.slider_fs = SeekSlider(Qt.Horizontal)
        self.slider_fs.win = self
        self.slider_fs.setRange(0, 0)
        self.slider_fs.setToolTip('拖动跳转所有分屏')
        self.slider_fs.sliderPressed.connect(self._on_slider_press)
        self.slider_fs.sliderReleased.connect(self._on_slider_release)
        self.slider_fs.valueChanged.connect(self._on_slider_moved)
        fl.addWidget(self.slider_fs, 1)
        self.time_label_fs = QLabel('00:00.000 / 00:00.000')
        self.time_label_fs.setObjectName('timeLabel')
        fl.addWidget(self.time_label_fs)
        self._fs_bar.hide()
        self._fs_bar_timer = QTimer(self)    # 悬浮条自动隐藏
        self._fs_bar_timer.setSingleShot(True)
        self._fs_bar_timer.setInterval(2500)
        self._fs_bar_timer.timeout.connect(self._fs_bar_timeout)
        self._fs_poll = QTimer(self)         # 全屏时轮询鼠标位置(底部区浮现)
        self._fs_poll.setInterval(120)
        self._fs_poll.timeout.connect(self._fs_poll_cursor)

        # 全屏切换几何缩放动画: 窗口逐帧放大/缩小, 到位后才切 showFullScreen/Normal,
        # 是连续位移(与左栏滑动同一观感), 而非暗场淡入淡出的"藏跳变"。
        # 动画 self.geometry (QRect), 用原生属性无需伪属性。
        self._fs_geo_anim = QPropertyAnimation(self, b'geometry')
        self._fs_geo_anim.setDuration(420)
        self._fs_geo_anim.setEasingCurve(QEasingCurve.InOutCubic)
        self._fs_geo_anim.finished.connect(self._on_fs_geo_done)
        self._fs_transitioning = False
        self._fs_pending = None              # 'enter' / 'exit'
        self._fs_normal_geo = None           # 进入前记录的普通窗口几何(退出时缩回)
        # 工具栏/状态栏随窗口缩放同步做高度收缩/展开, 避免瞬间消失/出现的突兀。
        # 动画 maximumHeight(布局会据此重新分配空间), 与窗口几何动画同时长同曲线。
        FS_CHROME_MS = 420
        self._tb_anim = QPropertyAnimation(self.tool_bar_widget, b'maximumHeight')
        self._tb_anim.setDuration(FS_CHROME_MS)
        self._tb_anim.setEasingCurve(QEasingCurve.InOutCubic)
        self._sb_anim = QPropertyAnimation(self.statusBar(), b'maximumHeight')
        self._sb_anim.setDuration(FS_CHROME_MS)
        self._sb_anim.setEasingCurve(QEasingCurve.InOutCubic)
        self._tb_normal_h = 0                # 进入前记录的工具栏/状态栏高度
        self._sb_normal_h = 0
        self._fs_left_width = 0              # 进入前记录的左栏宽度(退出时展开回)

        # 帧栅栏(seek 同步渲染): seek 后等所有路出帧, 再统一绘制,
        # 避免各分屏因解码快慢不同先后切换画面(割裂感)。
        # 超时兜底: 个别路长时间无帧时也强制刷新(保持旧画面不卡死 UI)。
        self._barrier_pending = None      # None=未激活; set(pane idx)=等待中
        self._barrier_scope = None        # 本次 seek/步进涉及的分屏 idx 集合(单分屏步进只刷该屏)
        self._barrier_gen = None          # 当前栅栏对应的 seek 代数
        self._seek_gen = 0                # seek 请求代数计数(防旧通知错配)
        self._step_targets = {}           # 各路最近一次步进/seek 的目标 pts
        self._barrier_timer = QTimer(self)
        self._barrier_timer.setSingleShot(True)
        self._barrier_timer.setInterval(600)
        self._barrier_timer.timeout.connect(
            lambda: self._flush_display(keep_pending=True))

        # 播放起步栅栏: 起播/入出点回绕时等所有分屏的首帧就绪, 统一渲染后
        # 再启动时钟, 避免快路先播慢路晚几帧再追齐。超时兜底防个别路卡死。
        self._start_barrier_timer = QTimer(self)
        self._start_barrier_timer.setSingleShot(True)
        self._start_barrier_timer.setInterval(3000)
        self._start_barrier_timer.timeout.connect(self._finish_start_barrier)

        # 解码看门狗: 分屏处于 ready 但迟迟没有第一帧时 ——
        # ① 解码线程已静默退出(异常路径之外死亡) -> 立即重建解码源;
        # ② 线程活着但 >12s 无画面(网络盘卡死/驱动挂起等) -> 重建解码源;
        # 每路最多自动重试 3 次, 分屏内同步显示"正在解码…"提示。
        self._wd_timer = QTimer(self)
        self._wd_timer.setInterval(2000)
        self._wd_timer.timeout.connect(self._watchdog_tick)
        self._wd_timer.start()

        # ---- seek 等待浮窗: seek 超过 300ms 未完成时在进度条上方弹出,
        # 提示"正在跳转 + 已等待时长", 避免长距离 seek(网络盘/粗粒度容器)
        # 时用户以为软件卡死没反应。栅栏真正完成后隐藏 ----
        self._seek_tip = QLabel(self)
        self._seek_tip.setObjectName('seekTip')
        self._seek_tip.setStyleSheet(
            'QLabel#seekTip { background: rgba(30,34,42,235); color: #e8ecf2;'
            ' border: 1px solid rgba(255,255,255,30); border-radius: 8px;'
            ' padding: 8px 14px; font-size: 13px; }')
        self._seek_tip.setVisible(False)
        self._seek_tip_t0 = 0.0
        self._seek_tip_kind = 'seek'               # 浮窗类型: seek / play
        self._seek_tip_timer = QTimer(self)       # 延迟弹出 (300ms 内完成不闪窗)
        self._seek_tip_timer.setSingleShot(True)
        self._seek_tip_timer.setInterval(300)
        self._seek_tip_timer.timeout.connect(self._show_seek_tip)
        self._seek_tip_anim = QTimer(self)        # 已等待时长刷新
        self._seek_tip_anim.setInterval(250)
        self._seek_tip_anim.timeout.connect(self._update_seek_tip)
        # 播放启动等待: 按播放后画面迟迟不动(解码起步慢/慢一路拖时钟)时提示
        self._play_pending = False
        self._play_tip_timer = QTimer(self)       # 延迟弹出 (300ms 内起来不闪窗)
        self._play_tip_timer.setSingleShot(True)
        self._play_tip_timer.setInterval(300)
        self._play_tip_timer.timeout.connect(self._show_play_tip)

        # 播放时钟
        self._tick = QTimer(self)
        self._tick.setInterval(15)
        self._tick.timeout.connect(self._on_tick)

        # 快捷键 (与图片对比工具相同写法: 位置参数 connect)
        QShortcut(QKeySequence(Qt.Key_Space), self, self.toggle_play)
        QShortcut(QKeySequence(Qt.Key_Left), self, lambda: self.step(-1))
        QShortcut(QKeySequence(Qt.Key_Right), self, lambda: self.step(+1))
        QShortcut(QKeySequence(Qt.Key_Home), self, self.reset_all)
        QShortcut(QKeySequence(Qt.Key_F), self, self.toggle_fullscreen_mode)
        QShortcut(QKeySequence(Qt.Key_F11), self, self.toggle_fullscreen_mode)
        QShortcut(QKeySequence(Qt.Key_Escape), self, self._escape_pressed)
        QShortcut(QKeySequence(Qt.Key_1), self, self.toggle_fit_100)
        QShortcut(QKeySequence(Qt.Key_M), self, self.toggle_score_shortcut)
        QShortcut(QKeySequence(Qt.Key_F1), self, lambda: show_help_dialog(self))

        self.vs.on_change = None   # 缩放比例由各分屏/分割视图右下角徽章自绘
        self.statusBar().showMessage('添加视频并勾选后开始对比')

    # ---------------- 左栏列表 ----------------
    def add_files(self):
        # 从上次使用的目录开始(会话内接着上次, 跨启动由 QSettings 持久化)
        start = getattr(self, "_last_dir", "") or os.path.expanduser("~")
        paths, _ = QFileDialog.getOpenFileNames(
            self, "选择视频文件(可多选, 列表会累积不同目录的视频)", start,
            "视频文件 (*.mp4 *.mov *.avi *.mkv *.ts *.m2ts *.flv *.webm *.wmv);;所有文件 (*)")
        if not paths:
            return
        self._remember_dir(os.path.dirname(paths[0]))
        self.add_paths(paths)

    def _remember_dir(self, d):
        """记住目录并持久化(下次启动直接定位到该目录)。"""
        self._last_dir = d
        self._settings.setValue("last_dir", d)

    # ---------------- 拖放视频文件 ----------------
    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        paths = []
        for u in e.mimeData().urls():
            if u.isLocalFile():
                paths.append(os.path.normpath(u.toLocalFile()))
        if paths:
            files = [p for p in paths if os.path.isfile(p)]
            dirs = [p for p in paths if os.path.isdir(p)]
            for d in dirs:
                for root, _dirs, names in os.walk(d):
                    files.extend(os.path.join(root, n) for n in names)
            exts = {'.mp4', '.mov', '.avi', '.mkv', '.ts', '.m2ts', '.flv',
                    '.webm', '.wmv'}
            vids = [p for p in files if os.path.splitext(p)[1].lower() in exts]
            if vids:
                # 拖放的目录也记住(下次打开对话框从那里开始)
                src = os.path.dirname(vids[0])
                if src:
                    self._remember_dir(src)
                self.add_paths(vids)
        e.acceptProposedAction()

    def add_paths(self, paths, rebuild=True):
        added = 0
        for p in paths:
            if len(self.videos) >= 24:
                break
            try:
                open_video_meta(p)   # 预检: 不是视频就不入列表
            except Exception as e:
                self.statusBar().showMessage('无法打开 %s: %s' % (Path(p).name, e), 5000)
                continue
            item, w = self._mk_row(p)
            self.videos.append(w)
            self.video_list.addItem(item)
            self.video_list.setItemWidget(item, w)
            added += 1
        if added:
            # 添加视频后默认勾选前两个, 直接进入双视频对比播放
            if len(self.checked_widgets()) < 2:
                self._batch_loading = True
                for w in self.videos[:2]:
                    w.checkbox.setChecked(True)
                self._batch_loading = False
        if added and rebuild:
            self.rebuild_panes()

    def _remove_video_item(self, w):
        if w in self.videos:
            row = self.videos.index(w)
            self.videos.remove(w)
            self.video_list.takeItem(row)
            w.deleteLater()
            self.rebuild_panes()

    def clear_videos(self):
        self.pause()
        self._resume_ok = False
        self._cancel_start_barrier()
        for p in self.panes:
            p.clear_source()
        for w in self.videos:
            w.deleteLater()
        self.videos = []
        self.video_list.clear()
        self.metas = []
        self.duration = 0.0
        self._clock_t = 0.0
        self._loop_in = None
        self._loop_out = None
        # 主观打分: 清空缓存与任务, 回到未开启状态
        self._stop_prap_display()
        self._prap_cache.clear()
        self.btn_score.setChecked(False)
        self._sync_score_icon()
        self.slider.setRange(0, 0)
        self._update_time_label()
        self.rebuild_panes()
        self.statusBar().showMessage('已清空')

    def checked_widgets(self):
        return [w for w in self.videos if w.checkbox.isChecked()]

    def on_video_checked(self, item):
        if getattr(self, '_batch_loading', False):
            return
        n = len(self.checked_widgets())
        if n > MAX_PANES:
            self.statusBar().showMessage(
                '勾选了 %d 个视频, 只显示前 %d 个分屏' % (n, MAX_PANES), 5000)
        self.rebuild_panes()

    def rebuild_video_list(self):
        """拖动排序后重建列表 UI (保持勾选状态)。

        关键坑: QListWidget.clear() 会连 setItemWidget 的行 widget 一并
        删除 (Qt 文档: "Removes all items and widgets in the view"),
        复用旧 widget 重新 setItemWidget 等于使用已释放的 C++ 对象 ——
        表现为列表空白 + 闪退。因此必须彻底重建全新行 widget, 旧的不再复用。
        """
        lst = self.video_list
        lst.blockSignals(True)
        states = [(w.path, w.checkbox.isChecked()) for w in self.videos]
        lst.clear()
        self.videos = []
        for p, chk in states:
            item, w = self._mk_row(p, chk)
            self.videos.append(w)
            lst.addItem(item)
            lst.setItemWidget(item, w)
        lst.blockSignals(False)

    def _mk_row(self, p, checked=False):
        """造一行 (item + 行 widget) 并接好信号, add_paths/rebuild 共用。"""
        item = QListWidgetItem()
        item.setData(Qt.UserRole, str(p))
        w = VideoListItemWidget(p, checked=checked)
        item.setSizeHint(QSize(1, w.sizeHint().height()))
        w.removeClicked.connect(self._remove_video_item)
        w.dragStart.connect(lambda w_: self.video_list.start_row_drag(w_))
        w.checkbox.toggled.connect(lambda _c, it=item: self.on_video_checked(it))
        return item, w

    # ---------------- 分屏重建 ----------------
    def on_hover_moved(self, ref):
        """分屏/分割视图广播鼠标位置: 除来源外, 其他视图同内容点画准星。"""
        src = self.sender()
        for pane in self.panes:
            if pane is not src:
                pane.set_hover(ref)
        if self._wipe_pane is not None and self._wipe_pane is not src:
            self._wipe_pane.set_hover(ref)

    def rebuild_panes(self, force_reload=False):
        """按勾选情况调整分屏。

        默认增量复用: 仍被勾选且已加载的分屏保留原 VideoPane/解码源/帧缓存
        与当前画面 —— 勾选新视频、取消勾选、拖动排序或切换分割视图时,
        原来在播的分屏不被暂停、不重新定位、不重建解码线程; 只新建新增的
        视频分屏、销毁被取消的分屏并重排网格。force_reload=True(切换解码
        方式)才全部销毁重建。
        """
        ws = self.checked_widgets()[:MAX_PANES]
        n = len(ws)
        was_playing = self.playing
        old_panes = list(self.panes)
        reuse = [None] * n
        if not force_reload:
            # 按路径匹配可复用的旧分屏(同一路径勾了多条时依次消费)
            used = set()
            for i, w in enumerate(ws):
                for q in old_panes:
                    if id(q) in used:
                        continue
                    if getattr(q, '_video_path', None) != w.path:
                        continue
                    reuse[i] = q
                    used.add(id(q))
                    break
        keep_ids = {id(q) for q in reuse if q is not None}
        if force_reload or n == 0:
            self.pause()                # 全量重建/清空: 回到暂停态
        self._cancel_start_barrier()
        if not force_reload:
            # 旧 seek 栅栏的下标随重建/重排失效; 暂停态稍后对新建或未完成
            # 定位的分屏重新 seek, 复用分屏保持画面与现场不动
            self._barrier_pending = None
            self._barrier_timer.stop()
        else:
            self._resume_ok = False
        # 旧分割视图先销毁(重建后按需重建)
        if self._wipe_pane is not None:
            self.pane_layout.removeWidget(self._wipe_pane)
            if self._wipe_pane in self.vs.watchers:
                self.vs.watchers.remove(self._wipe_pane)
            self._wipe_pane.hide()
            self._wipe_pane.deleteLater()
            self._wipe_pane = None
        # 清空布局但保留复用分屏(下面按新网格重新加入)
        while self.pane_layout.count():
            self.pane_layout.takeAt(0)
        # 销毁不再需要的旧分屏(连同解码线程)
        for q in old_panes:
            if id(q) in keep_ids:
                continue
            q.clear_source()
            self.pane_layout.removeWidget(q)
            if q in self.vs.watchers:
                self.vs.watchers.remove(q)
            q.hide()
            q.deleteLater()
        for q in reuse:
            if q is not None:
                self.pane_layout.removeWidget(q)
        self.panes = []
        self.metas = []
        for c in range(self.pane_layout.columnCount()):
            self.pane_layout.setColumnStretch(c, 0)
        for r in range(self.pane_layout.rowCount()):
            self.pane_layout.setRowStretch(r, 0)

        # 内存保护: 开局整体判定一次(分割模式两路共用单屏, 无法各自放按钮,
        # 内存不足时退回普通分屏, 让每个分屏都能独立提示/强行加载)
        free0 = system_free_mem_mb()
        low_mem = free0 is not None and free0 < LOW_MEM_THRESHOLD_MB
        # 分割对比仅支持恰好 2 个视频; 条件不满足自动退回分屏模式
        if self._split_mode and (n != 2 or low_mem):
            self._split_mode = False
            if low_mem and n == 2:
                self.statusBar().showMessage('内存不足, 已退回分屏模式 (可逐路强行加载)', 5000)
        split = self._split_mode and n == 2
        if self.btn_split is not None:
            # 仅恰好 2 个视频时显示 AB 对比按钮, 其他时候隐藏
            self.btn_split.setVisible(n == 2)
            self.btn_split.setEnabled(n == 2)
            self.btn_split.setChecked(split)

        dur_new = 0.0
        ok_metas = []
        for i, w in enumerate(ws):
            q = reuse[i]
            meta = None
            if q is not None:
                meta = q.meta if q.meta is not None else q._deferred_meta
            if meta is None:
                try:
                    meta = open_video_meta(w.path)
                except Exception:
                    meta = None
            ok_metas.append(meta)
            if meta and meta["duration"]:
                dur_new = max(dur_new, meta["duration"])
        self.duration = dur_new
        if self.duration > 0:
            self._clock_t = clamp(self._clock_t, 0.0, self.duration)
        # 分辨率归一基准: 像素数最高的一路。其他视频按宽度比例放大到同基准,
        # 所有分屏的视图坐标(缩放/中心/适配/100%)统一在基准坐标系上。
        ok_all = [m for m in ok_metas if m]
        if ok_all:
            bm = max(ok_all, key=lambda m: m["width"] * m["height"])
            if (self.vs.base_w, self.vs.base_h) != (bm["width"], bm["height"]):
                self.vs.base_w, self.vs.base_h = bm["width"], bm["height"]
        self.slider.blockSignals(True)
        self.slider.setRange(0, int(self.duration * 1000))
        self.slider.setValue(int(self._clock_t * 1000))
        self.slider.blockSignals(False)
        self.slider_fs.blockSignals(True)
        self.slider_fs.setRange(0, int(self.duration * 1000))
        self.slider_fs.setValue(int(self._clock_t * 1000))
        self.slider_fs.blockSignals(False)

        new_active = []      # 本次新建/重新加载、需要起播或定位的分屏
        if n:
            if split:
                cols = rows = 1          # 分割模式: 单个合成视图占满
            else:
                cols = max(1, math.ceil(math.sqrt(n)))
                rows = math.ceil(n / cols)
            for i in range(n):
                w = ws[i]
                meta = ok_metas[i]
                pane = reuse[i]
                fresh = pane is None
                if fresh:
                    pane = VideoPane(i, self.vs, self.step, self.pane_host)
                    pane._force_cb = self._force_load_pane
                    pane._video_path = w.path
                    pane.hoverMoved.connect(self.on_hover_moved)
                else:
                    pane.idx = i
                    pane._video_path = w.path
                    if pane.source is not None:
                        pane.source.idx = i
                self.panes.append(pane)
                self.metas.append(meta)
                # 先把分屏放进布局(分割模式则隐藏), 再做加载分支 ——
                # 加载失败/内存不足时用 continue 跳过后续步骤, 分屏仍须可见,
                # 否则错误提示与"强行加载"按钮根本没机会显示 (v22.16 缩进回归)
                r, c = divmod(i, cols)
                if split:
                    # 分割模式: 分屏隐藏不显示, 只负责解码与帧缓存
                    pane.hide()
                else:
                    pane.show()
                    self.pane_layout.addWidget(pane, r, c)
                # 复用分屏: 已有解码源(播放/暂停现场)或内存保护延迟状态 -> 保持原样
                if not fresh:
                    if pane.source is not None:
                        continue
                    if pane._deferred_meta is not None:
                        continue
                if meta is None:
                    pane._status = "error"
                    pane._err = "无法打开视频"
                    pane.update()
                    continue
                # 内存保护: 可用内存低于阈值时不自动解码, 分屏内提示等用户选择。
                # 每路加载前实时重读内存(前一路加载后会消耗内存)。
                free = system_free_mem_mb()
                if free is not None and free < LOW_MEM_THRESHOLD_MB:
                    pane.set_deferred(
                        meta, "系统可用内存 %d MB (< %d MB)"
                        % (free, LOW_MEM_THRESHOLD_MB))
                    continue
                src = VideoSource(i, meta, pane._frames, pane._frames_lock,
                                  hw=self._hw_arg_for_index(i),
                                  threads=decode_threads_for_panes(max(1, n)))
                src.frameReady.connect(self._on_frame_ready)
                src.statusChanged.connect(self._on_source_status)
                src.hwStarted.connect(self._on_hw_started)
                pane.set_source(src, meta)
                pane._err = ""
                pane._load_retries = 0
                new_active.append(pane)
            if split:
                self._wipe_pane = WipePane(self.panes[0], self.panes[1],
                                           self.vs, self.step, self.pane_host)
                self._wipe_pane.hoverMoved.connect(self.on_hover_moved)
                self.pane_layout.addWidget(self._wipe_pane, 0, 0)
            for c in range(cols):
                self.pane_layout.setColumnStretch(c, 1)
            for r in range(rows):
                self.pane_layout.setRowStretch(r, 1)

            if was_playing and not force_reload:
                # 播放中勾选变化: 原来在播的分屏继续播(不暂停、不 seek、不清缓存),
                # 新加载的分屏从当前时钟起播, 直接加入同一播放节奏
                self._last_tick_ms = None
                for p, _m in self._active_panes():
                    p._play_t0 = None
                    if p in new_active:
                        p._status = "ready"
                        tj = self._eff_time(p)
                        p._play_t0 = tj
                        p.source.request_play(tj)
                if not self._tick.isActive():
                    self._tick.start()
            else:
                # 暂停态: 只对新建/重新加载(及重建前定位未完成)的分屏 seek,
                # 已有暂停分屏保留当前画面与解码现场不动
                if force_reload:
                    self.seek_all(self._clock_t)
                else:
                    # 重建前定位未完成的分屏(其栅栏已被清掉)需重新下发 seek
                    mid_seek = [p for p, _m in self._active_panes()
                                if p.source.mode == "seeking"]
                    if new_active or mid_seek:
                        targets = {}
                        for p in new_active + mid_seek:
                            targets[p.idx] = self._eff_time(p)
                        self._seek_to(targets, clock=self._clock_t)
        else:
            self.metas = []
        self._update_time_label()
        self.vs.set_fit()

    def _hw_arg_for_index(self, i, mode=None):
        """第 i 路应使用的硬解后端。

        'auto' 模式: 按 cuda/qsv/amf/d3d11va/dxva2/d3d12va 顺序对可用后端
        轮转分配(不同后端对应不同解码引擎/GPU), 尽量让多路分摊硬解、
        降低整机 CPU 消耗; 没有可用后端时退回软解。
        """
        mode = self._hw_mode if mode is None else mode
        if mode is None:
            return None
        if mode != 'auto':
            return mode
        avail = available_backends()
        return avail[i % len(avail)] if avail else None

    def _set_hw_mode(self, mode):
        """设置浮窗选择新解码方式: 记忆并按当前时间点重建所有分屏。"""
        if mode == self._hw_mode:
            return
        self._hw_mode = mode
        self._settings.setValue('hwMode', mode or 'sw')
        self._on_hw_toggled()

    def _show_decode_settings(self):
        """齿轮按钮弹出解码设置浮窗 (点击浮窗外自动关闭)。"""
        dlg = QDialog(self, Qt.Popup | Qt.FramelessWindowHint)
        v = QVBoxLayout(dlg)
        v.setContentsMargins(16, 12, 16, 12)
        v.setSpacing(6)
        lab = QLabel('解码设置')
        f0 = lab.font(); f0.setBold(True); lab.setFont(f0)
        v.addWidget(lab)
        probes = _probe_all_backends()
        opts = [
            (None, '软解 (CPU)'),
            ('auto', '自动分配 (多路分摊不同硬解后端)'),
            ('cuda', 'NVIDIA (NVDEC)'),
            ('qsv', 'Intel (QSV)'),
            ('amf', 'AMD (AMF)'),
            ('d3d11va', 'D3D11VA'),
            ('dxva2', 'DXVA2'),
        ]
        grp = QButtonGroup(dlg)
        for val, label in opts:
            rb = QRadioButton(label)
            if isinstance(val, str) and val != 'auto' and not probes.get(val):
                rb.setEnabled(False)
                rb.setToolTip('本机不可用')
            rb.setChecked(self._hw_mode == val)
            rb.toggled.connect(
                lambda on, val=val: self._set_hw_mode(val) if on else None)
            grp.addButton(rb)
            v.addWidget(rb)
        tip = QLabel('硬解失败会自动回退软解; 多路同一 GPU 硬解会排队,'
                     '自动分配可把各路分摊到不同设备')
        tip.setWordWrap(True)
        tip.setObjectName('hintText')   # 颜色由共享 QSS 按主题提供
        v.addWidget(tip)
        dlg.adjustSize()
        btn_pos = self.btn_hw.mapToGlobal(self.btn_hw.rect().bottomLeft())
        scr = QApplication.primaryScreen().availableGeometry()
        x = min(btn_pos.x(), scr.right() - dlg.width() - 8)
        y = btn_pos.y() + 4
        if y + dlg.height() > scr.bottom():
            y = btn_pos.y() - dlg.height() - 4   # 下方放不下改挂上方
        dlg.move(max(8, x), max(8, y))
        dlg.show()
        self._hw_popup = dlg   # 持引用防被回收; Qt.Popup 点击浮窗外自动关闭

    def _on_hw_toggled(self, _idx=None):
        """切换解码方式: 重建解码源, rebuild_panes 末尾按当前时钟 seek_all 恢复画面。"""
        self.rebuild_panes(force_reload=True)

    def _on_hw_started(self, idx, backend):
        """某一路解码线程就绪: 更新分屏标题解码徽章, 硬解时状态栏提示。"""
        pane = self._pane_for_signal(idx)
        if pane is not None:
            pane._hw_backend = backend
            pane.update()
            idx = pane.idx
        if backend:
            self.statusBar().showMessage(
                '第 %d 路使用 GPU 硬解 (%s)' % (idx + 1, backend), 3000)

    def _show_seek_tip(self):
        """seek 超过 300ms 未完成: 在当前可见进度条上方弹出等待提示。"""
        if self._barrier_pending is None:
            return
        self._seek_tip_kind = 'seek'
        self._show_wait_tip()

    def _show_play_tip(self):
        """按播放后画面迟迟不动: 同样在进度条旁弹出等待提示。"""
        if not self._play_pending or not self.playing:
            return
        self._seek_tip_kind = 'play'
        self._show_wait_tip()

    def _show_wait_tip(self):
        self._update_seek_tip()
        sld = self.slider_fs if self._fs_mode else self.slider
        self._seek_tip.adjustSize()
        x = sld.mapTo(self, sld.rect().center()).x() - self._seek_tip.width() // 2
        x = max(4, min(x, self.width() - self._seek_tip.width() - 4))
        top_y = sld.mapTo(self, sld.rect().topLeft()).y()
        above_y = top_y - self._seek_tip.height() - 10
        below_y = sld.mapTo(self, sld.rect().bottomLeft()).y() + 10
        # 优先放进度条上方; 上方放不下(主窗口进度条贴顶)时挂下方
        y = above_y if above_y >= 4 else below_y
        self._seek_tip.move(x, max(4, y))
        self._seek_tip.show()
        self._seek_tip.raise_()
        self._seek_tip_anim.start()

    def _update_seek_tip(self):
        waited = time.monotonic() - self._seek_tip_t0
        if self._seek_tip_kind == 'play':
            self._seek_tip.setText('⟳ 正在启动播放, 请稍候… (已等待 %.1f 秒)' % waited)
        else:
            self._seek_tip.setText('⟳ 正在跳转, 请稍候… (已等待 %.1f 秒)' % waited)
        self._seek_tip.adjustSize()

    def _hide_seek_tip(self):
        self._seek_tip_timer.stop()
        self._play_tip_timer.stop()
        self._seek_tip_anim.stop()
        self._seek_tip.hide()

    def _force_load_pane(self, idx, meta):
        """用户点「强行加载」: 忽略内存保护, 立即创建解码源并 seek 到当前时间。"""
        if not (0 <= idx < len(self.panes)):
            return
        pane = self.panes[idx]
        if pane.source is not None or meta is None:
            return
        src = VideoSource(idx, meta, pane._frames, pane._frames_lock,
                          hw=self._hw_arg_for_index(idx),
                          threads=decode_threads_for_panes(max(1, len(self.panes))))
        src.frameReady.connect(self._on_frame_ready)
        src.statusChanged.connect(self._on_source_status)
        src.hwStarted.connect(self._on_hw_started)
        pane.set_source(src, meta)
        if idx < len(self.metas):
            self.metas[idx] = meta
        self.seek_all(self._clock_t)
        self.statusBar().showMessage(
            '已强行加载 %s (可用内存不足, 多路播放可能卡顿)' % meta["name"], 5000)

    def _toggle_split_mode(self):
        if len(self.checked_widgets()) != 2:
            self.statusBar().showMessage('AB 对比需要恰好勾选 2 个视频', 4000)
            self.btn_split.setChecked(self._split_mode)
            return
        self._split_mode = not self._split_mode
        self.btn_split.setChecked(self._split_mode)
        self.rebuild_panes()

    # ---------------- 播放控制 ----------------
    def _active_panes(self):
        return [(p, m) for p, m in zip(self.panes, self.metas)
                if m is not None and p.source is not None]

    def master_fps(self):
        for m in self.metas:
            if m:
                return m["fps"]
        return 30.0

    # ---------------- 单分屏时间偏移 (帧进/帧退效果延续到播放) ----------------
    def _off(self, pane):
        """该分屏相对全局时钟的时间偏移(秒): 单分屏帧进/帧退累计, 播放时延续。"""
        return float(getattr(pane, "_sync_offset", 0.0) or 0.0)

    def _eff_time(self, pane, t=None):
        """分屏实际时间戳 = 全局时钟 + 该路偏移 (钳在 [0, 该路时长])。"""
        t = self._clock_t if t is None else t
        tt = t + self._off(pane)
        if tt < 0.0:
            tt = 0.0
        m = self.metas[pane.idx] if 0 <= pane.idx < len(self.metas) else None
        if m and m.get("duration"):
            tt = min(tt, max(m["duration"] - 1e-3, 0.0))
        return tt

    def _clear_offsets(self):
        for p in self.panes:
            p._sync_offset = 0.0

    def _pane_for_signal(self, idx):
        """按信号来源对象定位分屏。

        勾选变化/排序会重排分屏数组并改写 idx; 解码线程在途信号携带的
        可能是旧 idx, 因此优先按 sender(解码源)对象匹配当前分屏。
        来源已被移除(取消勾选/重建)时返回 None, 其迟到信号直接丢弃。
        """
        src = self.sender()
        if src is not None:
            for p in self.panes:
                if p.source is src:
                    return p
            if isinstance(src, VideoSource):
                return None
        if 0 <= idx < len(self.panes):
            return self.panes[idx]
        return None

    def _on_frame_ready(self, idx, pts, gen=None):
        # 帧只入缓存, 不在此处单独绘制(否则解码快的分屏先切画面)。
        # seek 栅栏激活时: 等所有路都到齐后由 _flush_display 统一渲染;
        # 播放中: 由 _on_tick 的统一渲染点显示, 严格跟主时钟节奏。
        # gen 匹配: 快速连续 seek 时, 旧 seek 迟到的完成通知不算数,
        # 否则会错误满足新栅栏、提前刷新出旧帧。
        pane = self._pane_for_signal(idx)
        if pane is None:
            return
        idx = pane.idx
        if (self._start_barrier is not None and idx in self._start_barrier
                and gen is None):
            # 起播/回绕首帧就绪(frameReady 的 gen=None 即 _play_from 起步帧)
            self._start_barrier.discard(idx)
            if not self._start_barrier:
                self._finish_start_barrier()
            return
        if self._barrier_pending is not None and idx in self._barrier_pending:
            # 必须严格匹配本次 seek 的代数: 极短 play->pause->seek 时,
            # 播放起点的旧首帧(gen=None)可能晚到, 不能让它提前满足新栅栏
            if gen is not None and gen == self._barrier_gen:
                self._barrier_pending.discard(idx)
                if not self._barrier_pending:
                    self._flush_display()

    def _on_source_status(self, idx, status):
        pane = self._pane_for_signal(idx)
        if pane is None:
            return
        idx = pane.idx
        if status.startswith("error"):
            pane._status = "error"
            pane._err = status[6:]
        elif status == "eof":
            if pane._status == "ready":
                pane._status = "eof"
        pane.update()
        # 出错/EOF 的路不会再发 frameReady, 从栅栏中移除以免白等
        if (self._start_barrier is not None and idx in self._start_barrier
                and (status.startswith("error") or status == "eof")):
            self._start_barrier.discard(idx)
            if not self._start_barrier:
                self._finish_start_barrier()
        if self._barrier_pending is not None and idx in self._barrier_pending:
            self._barrier_pending.discard(idx)
            if not self._barrier_pending:
                self._flush_display()

    def _watchdog_tick(self):
        """解码看门狗: 分屏 ready 但始终没有第一帧时自动重建解码源。

        覆盖两类此前"纯黑无文字"的静默故障:
        ① 解码线程在异常兜底路径之外死亡(不发 error 也不发 frame);
        ② 线程活着但卡死 >12s(网络盘无响应/硬解驱动挂起等)。
        """
        healed = False
        for p, m in self._active_panes():
            if p._disp is not None or p._status != "ready" or p._load_t0 is None:
                continue
            stuck_s = time.monotonic() - p._load_t0
            th = getattr(p.source, "_thread", None)
            dead = not (th.is_alive() if th is not None else True)
            if p._load_retries >= 3:
                continue   # 重试上限已到: 分屏内保持"正在解码"提示, 不无限循环
            # 远距离 seek 在网络盘/粗粒度容器上可能合法耗时 10s 以上,
            # 该场景放宽到 30s, 避免误杀正在工作的解码线程
            limit = 30.0 if getattr(p.source, "mode", "") == "seeking" else 12.0
            if not dead and stuck_s < limit:
                p.update()   # 刷新"正在解码… Ns"的秒数显示
                continue
            p._load_retries += 1
            reason = "线程已退出" if dead else "%.0f 秒无画面" % stuck_s
            self._rebuild_pane_source(p, m)
            self.statusBar().showMessage(
                "检测到 [%s] 解码无响应(%s), 已自动重试 (%d/3)"
                % (m["name"], reason, p._load_retries), 6000)
            healed = True
        if healed:
            if self.playing:
                for p, m in self._active_panes():
                    if p._disp is None and p.source is not None:
                        tj = self._eff_time(p)
                        p._play_t0 = tj
                        p.source.request_play(tj)
            else:
                self.seek_all(self._clock_t)

    def _rebuild_pane_source(self, pane, meta):
        """停掉旧解码源并为本路重建一个新的 (看门狗自愈/强行加载共用)。"""
        pane.clear_source()          # stop 旧线程 (重试计数保留在 pane 上)
        src = VideoSource(pane.idx, meta, pane._frames, pane._frames_lock,
                          hw=self._hw_arg_for_index(pane.idx),
                          threads=decode_threads_for_panes(
                              max(1, len(self.panes))))
        src.frameReady.connect(self._on_frame_ready)
        src.statusChanged.connect(self._on_source_status)
        src.hwStarted.connect(self._on_hw_started)
        pane.set_source(src, meta)
        if pane.idx < len(self.metas):
            self.metas[pane.idx] = meta

    def _flush_display(self, keep_pending=False):
        """同步渲染点: 所有分屏在同一事件轮次内更新数据并一起重绘。

        seek(帧进/帧退/拖进度条)后各路解码先后完成, 只有全部到齐
        (或超时兜底)才在这里统一取帧 + repaint —— 所有分屏画面
        同帧切换, 消除"前几个分屏先到、后面分屏晚几十 ms"的割裂感。

        keep_pending=True(超时兜底): 先显示已有帧防卡死, 但不清栅栏 ——
        迟到的路解码到齐后仍会触发一次刷新, 最终所有分屏停在最新帧。
        (连点帧进时若中途超时, 这是保证最后一帧不被吞掉的关键。)
        """
        scope = self._barrier_scope
        if not keep_pending:
            self._barrier_pending = None
            self._barrier_scope = None
            self._barrier_timer.stop()
            self._hide_seek_tip()            # 栅栏完成: 收起 seek 等待浮窗
        changed = []
        for p, m in self._active_panes():
            # 单分屏步进只刷新被点的那一路: 全局时钟已推进到它的目标帧,
            # 若让其他暂停分屏也 display_at(时钟) 会消费它们的预解码缓存而"跟着跳帧"
            if scope is not None and p.idx not in scope:
                continue
            if p.display_at(self._eff_time(p)):
                changed.append(p)
        if changed:
            self._repaint_changed(changed)
        # 暂停态 seek/步进到齐渲染后: 打分模式开着则对刚显示的新帧补打/秒显缓存
        if self._prap_on and not self.playing and self._barrier_pending is None:
            self._refresh_prap_display()

    def _repaint_changed(self, panes):
        """只重绘画面有变化的分屏(按需重绘)。

        update() 不是立即重绘, 而是登记脏区由事件循环在同一轮统一绘制:
        多个分屏同一 tick 变化仍同帧呈现, 但没变化的分屏不再重画整张画面。
        AB 分割模式下两个解码分屏是隐藏的, 画面由合成视图 WipePane 负责,
        任一路变化就刷新合成视图一次。
        """
        if not panes:
            return
        if self._wipe_pane is not None:
            self._wipe_pane.update()
            return
        for p in panes:
            if p.isVisible():
                p.update()

    def _repaint_all(self):
        """强制重绘所有可见视图(布局/主题等整屏变化时用)。"""
        for p, m in self._active_panes():
            if p.isVisible():
                p.update()
        if self._wipe_pane is not None:
            self._wipe_pane.update()

    def showEvent(self, ev):
        super().showEvent(ev)
        # 窗口显示后(句柄已稳定)让系统标题栏跟随当前浅/深色主题
        apply_titlebar_theme(self)

    def toggle_fit_100(self):
        """1 键: 适配窗口 ↔ 100% 像素显示 切换 (与双击分屏一致)。"""
        if self.vs.fit:
            self.apply_100()
        else:
            self.vs.set_fit()

    def toggle_score_shortcut(self):
        """M 键: 切换主观打分开关 (与点击 ★ 按钮一致; 播放中禁用并提示)。"""
        if self.playing:
            self.statusBar().showMessage('播放中不调用主观打分, 请先暂停', 4000)
            return
        want = not self._prap_on
        if want and not self.btn_score.isEnabled():
            return
        self.btn_score.setChecked(want)
        self._on_score_btn(want)

    def _on_transport_theme(self, theme):
        """主题切换后重画帧步进/打分图标, 保持与按钮文字色一致。"""
        apply_titlebar_theme(self, theme == 'dark')
        fg = get_colors()['text_2']
        self._btn_prev.setIcon(transport_icon('prev', fg))
        self._btn_next.setIcon(transport_icon('next', fg))
        self._ic_reset = transport_icon('reset', fg)
        self.btn_reset.setIcon(self._ic_reset)
        self._ic_score_off = prap_score_icon(fg)
        self._sync_score_icon()

    def toggle_play(self):
        if self.playing:
            self.pause()
        else:
            self.play()

    def play(self):
        if self.playing or not self._active_panes():
            return
        jumped = False
        if self.duration > 0 and self._clock_t >= self.duration - 1e-3:
            self._clock_t = 0.0
            jumped = True
        # 入/出点循环: 起点不在 [入, 出) 区间时从入点开始
        # (出点=片尾时同样覆盖"播完从头"的逻辑)
        if self._loop_active() and not (
                self._loop_in <= self._clock_t < self._loop_out):
            self._clock_t = self._loop_in
            jumped = True
        self.playing = True
        self.btn_play.setIcon(self._ic_pause)
        self.btn_play_fs.setText('⏸')
        # 播放中不调用主观打分 (避免与多路解码争抢 CPU): 按钮置灰并隐藏分数
        self._drop_prap_jobs()         # 作废在途/排队打分任务
        self.btn_score.setEnabled(False)
        self._sync_score_icon()
        self._clear_prap_views()
        self._t0 = self._clock_t
        self._elapsed.restart()
        self._last_tick_ms = None
        fresh = []
        for p, m in self._active_panes():
            p._status = "ready"
            # 暂停后续播: 解码线程停在暂停现场, 不清缓存不 seek, 直接接着解
            # 是否可续播由解码源自身现场决定(_can_resume + 停在 idle);
            # 勾选新增分屏等只对局部 seek 时, 原有暂停分屏的现场仍可续播
            tj = self._eff_time(p)       # 该路时间戳 = 全局时钟 + 单屏步进偏移
            if not jumped and p.source.request_resume(tj):
                p._play_t0 = None        # 续播缓存里全是后续帧, 无需追帧过滤
            else:
                p._play_t0 = tj          # 追帧过滤: 起步前旧帧不显示
                p.source.request_play(tj)
                fresh.append(p.idx)
        self._resume_ok = False
        self._tick.start()
        if fresh:
            # 有需要重新定位的分屏: 等它们首帧就绪再统一渲染起步(同步启动)
            self._begin_start_barrier(fresh)
        else:
            self._cancel_start_barrier()
        # 播放启动等待提示: 画面真正动起来(_on_tick 有新帧)前, 超 300ms 弹浮窗
        self._play_pending = True
        self._seek_tip_t0 = time.monotonic()
        self._play_tip_timer.start()
        self._repaint_panes_step_hot()   # 右上角单分屏步进按钮在播放中隐藏

    def _repaint_panes_step_hot(self):
        """播放状态变化后重绘可见分屏, 刷新右上角单分屏步进按钮显隐。"""
        if self._wipe_pane is not None:
            self._wipe_pane.update()
        for p, _m in self._active_panes():
            if getattr(p, "isVisible", lambda: True)() and hasattr(p, "update"):
                p.update()

    def pause(self):
        if not self.playing:
            return
        self.playing = False
        self._resume_ok = True           # 暂停(而非跳转): 下次播放优先原地续播
        self._cancel_start_barrier()
        self.btn_play.setIcon(self._ic_play)
        self.btn_play_fs.setText('▶')
        self._tick.stop()
        for p, m in self._active_panes():
            p._play_t0 = None
            p.source.mode = "idle"
            p.source._want_play = False
            if hasattr(p, "_fps_marks"):
                p._fps_playing = False
                p._fps_marks.clear()
                p._fps_show_val = None
                p._fps_show_t = 0.0
        self._play_pending = False
        self._play_tip_timer.stop()
        if self._seek_tip.isVisible() and self._seek_tip_kind == 'play':
            self._hide_seek_tip()
        self._repaint_panes_step_hot()   # 暂停后显示单分屏帧进/帧退按钮
        # 暂停后可打分: 按钮恢复; 打分模式开着则自动对当前帧补打 (延后到
        # 本轮事件结束, 若紧接着是 seek/步进由栅栏完成后的刷新统一处理)
        self.btn_score.setEnabled(True)
        self._sync_score_icon()
        if self._prap_on:
            QTimer.singleShot(0, self._refresh_prap_display)

    # ---------------- 主观打分 (暂停态 PRAP, 播放中禁用) ----------------
    def _sync_score_icon(self):
        """★ 图标按状态配色: 开启且可用=白星(蓝底), 其余=主题灰星。"""
        b = getattr(self, 'btn_score', None)
        if b is None:
            return
        active = self._prap_on and b.isEnabled()
        b.setIcon(self._ic_score_on if active else self._ic_score_off)

    def _frame_prap_key(self, pane):
        """分屏当前显示帧的缓存键; 无显示帧返回 None。"""
        if pane._disp is None:
            return None
        pts, arr = pane._disp
        h, w = arr.shape[:2]
        meta = pane.meta or {}
        path = meta.get('path') or getattr(pane, '_video_path', '')
        return (str(path), round(float(pts), 6), int(w), int(h))

    def _on_score_btn(self, checked):
        """★ 按钮: 暂停状态下开关主观打分 (播放中拒绝调用)。"""
        if checked:
            if self.playing:
                self.btn_score.setChecked(False)
                self._sync_score_icon()
                self.statusBar().showMessage('播放中不调用主观打分, 请先暂停', 4000)
                return
            err = prap_check_error()
            if err:
                self.btn_score.setChecked(False)
                self._sync_score_icon()
                QMessageBox.warning(self, '主观打分', err)
                return
            self._prap_on = True
            self._prap_err_shown = False
            self._sync_score_icon()
            self.statusBar().showMessage(
                '主观打分: 正在对当前暂停画面打分, 结果显示在各分屏左下角', 4000)
            self._refresh_prap_display()
        else:
            self._stop_prap_display()
            self.statusBar().showMessage('主观打分已关闭', 3000)

    def _stop_prap_display(self):
        """关闭打分: 作废排队任务并清除各分屏分数/提示 (已算好的帧缓存保留)。"""
        self._prap_on = False
        self._drop_prap_jobs()
        self._sync_score_icon()
        self._clear_prap_views()

    def _clear_prap_views(self):
        """清除各分屏上显示的打分结果/提示 (不改缓存, 不动开关状态)。"""
        changed = False
        for p, _m in self._active_panes():
            if (getattr(p, '_prap_vals', None) is not None
                    or getattr(p, '_prap_pending', False)):
                p._prap_vals = None
                p._prap_pending = False
                changed = True
                if p.isVisible():
                    p.update()
        if self._wipe_pane is not None and changed:
            self._wipe_pane.update()

    def _refresh_prap_display(self):
        """按各分屏当前显示帧刷新打分显示: 命中缓存秒显, 未命中提交后台任务。"""
        if not self._prap_on or self.playing:
            return
        if self._slider_dragging or self._seek_timer.isActive():
            return    # 拖动进度条期间不抢先打分, 松手定位完成后再统一刷新
        if self._barrier_pending is not None or _prap_failed:
            return
        new_jobs = 0
        for p, _m in self._active_panes():
            if p._disp is None:
                continue
            key = self._frame_prap_key(p)
            if key is None:
                continue
            if key != p._prap_key:
                p._prap_key = key
                p._prap_vals = None
                p._prap_pending = False
            if p._prap_vals is not None:
                continue
            cached = self._prap_cache.get(key)
            if cached is not None:
                p._prap_vals = cached
                p._prap_pending = False
                if p.isVisible():
                    p.update()
                continue
            if key in self._prap_queued:
                if not p._prap_pending:
                    p._prap_pending = True
                    if p.isVisible():
                        p.update()
                continue
            p._prap_pending = True
            self._prap_queued.add(key)
            if new_jobs == 0:
                self._ensure_prap_worker()
            new_jobs += 1
            # 任务持有该帧 ndarray 引用: 后台线程据此建 QImage, 无需主线程拷贝
            self._prap_inbox.put((self._prap_epoch, key, p._disp[1]))
            if p.isVisible():
                p.update()
        if new_jobs and self._wipe_pane is not None:
            self._wipe_pane.update()

    def _drop_prap_jobs(self):
        """作废在途/排队打分任务: 推进 epoch 并清空队列 (释放待打分帧内存)。"""
        self._prap_epoch += 1
        self._prap_queued.clear()
        while True:
            try:
                self._prap_inbox.get_nowait()
            except queue.Empty:
                break

    def _ensure_prap_worker(self):
        th = getattr(self, '_prap_thread', None)
        if th is None or not th.is_alive():
            self._prap_thread = threading.Thread(
                target=self._prap_worker, daemon=True)
            self._prap_thread.start()

    def _prap_worker(self):
        """后台线程: 串行推理 (一次只算一路, 峰值内存 ~0.9GB, 低优先级)。"""
        try:
            import ctypes
            ctypes.windll.kernel32.SetThreadPriority(
                ctypes.windll.kernel32.GetCurrentThread(), -1)   # BELOW_NORMAL
        except Exception:
            pass
        while True:
            epoch, key, arr = self._prap_inbox.get()
            if epoch != self._prap_epoch:
                continue             # 已跳转/起播/关闭: 旧帧任务直接丢弃
            r = None
            try:
                r = prap_score_frame(arr)
            except Exception:
                r = None
            try:
                self.prapScored.emit(key, (epoch, r))
            except RuntimeError:
                return               # 主窗口已销毁

    def _prap_cache_put(self, key, result):
        if len(self._prap_cache) > 128:    # 简单限容, 防长时间浏览膨胀
            self._prap_cache.clear()
        self._prap_cache[key] = result

    def _on_prap_score(self, key, payload):
        """主线程: 打分完成 -> 入缓存; 仍是当前帧/仍开启时回填显示。"""
        epoch, result = payload
        if epoch != self._prap_epoch:
            # 旧任务: 结果仍按帧缓存 (切回同一帧可直接显示), 不回填当前画面
            if result is not None:
                self._prap_cache_put(key, result)
            return
        self._prap_queued.discard(key)
        if result is not None:
            self._prap_cache_put(key, result)
        elif not self._prap_err_shown:
            self._prap_err_shown = True
            self.statusBar().showMessage(
                '主观打分失败: 模型或 onnxruntime 加载异常, 详见帮助', 8000)
        hit = False
        for p, _m in self._active_panes():
            if self._frame_prap_key(p) != key:
                continue
            p._prap_pending = False
            p._prap_vals = result
            hit = True
            if p.isVisible():
                p.update()
        if hit and self._wipe_pane is not None:
            self._wipe_pane.update()

    # ---------------- 播放起步栅栏(同步启动) ----------------
    def _begin_start_barrier(self, idxs):
        """起播/入出点回绕: 等这些分屏的首帧就绪(或超时)再统一渲染放行时钟。"""
        self._start_barrier = set(idxs)
        self._start_barrier_timer.start()

    def _cancel_start_barrier(self):
        self._start_barrier = None
        self._start_barrier_timer.stop()

    def _finish_start_barrier(self):
        """所有分屏首帧就绪(或超时兜底): 统一渲染首帧, 时钟从起点开始走。"""
        if self._start_barrier is None:
            return
        self._start_barrier = None
        self._start_barrier_timer.stop()
        if not self.playing:
            return
        changed = []
        for p, m in self._active_panes():
            p._play_t0 = None            # 首帧到位, 放行后续帧
            if p.display_at(self._eff_time(p)):
                changed.append(p)
        if changed:
            self._repaint_changed(changed)
        # 起步等待时间不计入播放时钟: 下一 tick dt=0 从起点重新起步
        self._last_tick_ms = None
        self._elapsed.restart()
        if self._play_pending:
            self._play_pending = False
            self._play_tip_timer.stop()
            if self._seek_tip.isVisible() and self._seek_tip_kind == 'play':
                self._hide_seek_tip()

    def _loop_wrap_play(self):
        """入/出点循环回绕: 所有分屏先各自定位到入点首帧, 全部就绪后统一起步。"""
        self._clock_t = self._loop_in
        self._resume_ok = False
        self._play_pending = False
        self._play_tip_timer.stop()
        if self._seek_tip.isVisible() and self._seek_tip_kind == 'play':
            self._hide_seek_tip()
        self._elapsed.restart()
        self._last_tick_ms = None
        ms = int(self._clock_t * 1000)
        for s in (self.slider, self.slider_fs):
            s.blockSignals(True)
            s.setValue(ms)
            s.blockSignals(False)
        self._update_time_label()
        fresh = []
        for p, m in self._active_panes():
            p._status = "ready"
            tj = self._eff_time(p)
            p._play_t0 = tj
            p.source.request_play(tj)
            fresh.append(p.idx)
        if fresh:
            self._begin_start_barrier(fresh)

    def reset_all(self):
        """复位: 所有视频回到开头 00:00 并暂停, 清除单分屏帧偏移 (工具栏按钮 / Home)。"""
        if not self._active_panes():
            return
        self.pause()
        self._clear_offsets()
        self.seek_all(0.0)
        self.statusBar().showMessage('已复位到开头', 2000)

    def seek_all(self, t):
        """所有视频 seek 到时间 t(暂停状态下)。

        帧栅栏: 各路 seek 完成后只入缓存, 等全部到齐(或 600ms 超时兜底)
        才统一渲染。seek 期间保留旧画面(不清屏), 所有分屏画面同帧切换。
        """
        self.pause()
        t = clamp(float(t), 0.0, self.duration if self.duration else float(t))
        actives = self._active_panes()
        targets = {}
        for p, m in actives:
            targets[p.idx] = self._eff_time(p, t)   # 各路保留自己的时间偏移
        self._seek_to(targets, clock=t)

    def _seek_to(self, targets, clock=None):
        """按各路目标时间 seek + 帧栅栏(全部到齐才统一渲染)。

        targets: {pane_idx: 该路 seek 目标时间}。统一 seek(拖进度条)
        各路目标相同; 帧步进时各路基于自身显示帧计算目标(见 step),
        抵消各路帧时间网格的微偏移, 保证每路都恰好前进/后退一帧。
        """
        actives = [p for p, m in self._active_panes() if p.idx in targets]
        if not actives:
            return
        if clock is None:
            # 未显式给全局时钟时按各路目标反推(扣除各自偏移)
            clock = max(targets[p.idx] - self._off(p) for p in actives)
        self._clock_t = clock
        self._drop_prap_jobs()          # 作废在途打分任务(旧帧), 渲染后重算新帧
        self._seek_gen += 1
        gen = self._seek_gen
        self._barrier_gen = gen
        self._barrier_pending = {p.idx for p in actives}
        self._barrier_scope = {p.idx for p in actives}
        self._barrier_timer.start()
        self._resume_ok = False          # 跳转后不能再原地续播
        self._cancel_start_barrier()
        for p in actives:
            p._status = "ready"
            p.source.request_seek(targets[p.idx], gen)
        self._step_targets = dict(targets)   # 步进基准: 最近请求的目标帧
        # 进度条同步: _on_tick 只在播放中跑, 帧步进/暂停态 seek 必须在这里
        # 手动同步, 否则滑块不动
        for s in (self.slider, self.slider_fs):
            s.blockSignals(True)
            s.setValue(int(self._clock_t * 1000))
            s.blockSignals(False)
        self._update_time_label()
        # seek 等待提示: 300ms 后仍未完成就弹浮窗 (连续 seek 会重置计时)
        self._seek_tip_t0 = time.monotonic()
        self._seek_tip_timer.start(300)

    def _next_cached_pts(self, pane, base):
        """分屏缓存中严格大于 base 的最近一帧 pts; 没有返回 None。"""
        if base is None:
            return None
        best = None
        with pane._frames_lock:
            for pts, _arr in pane._frames:
                if pts > base + 1e-6 and (best is None or pts < best):
                    best = pts
        return best

    def _show_step_offset_msg(self, pane, actives):
        if pane is None or not actives:
            return
        np_, nm_ = actives[0]
        self.statusBar().showMessage(
            '分屏 %d 已相对全局时间轴偏移 %+.1f 帧 (播放时保持, 复位清除)'
            % (np_.idx + 1, np_._sync_offset * max(nm_["fps"], 1.0)), 2500)

    def _sync_step_transport(self):
        """帧步进后同步进度条与时间标签 (不触发滑块信号)。"""
        for s in (self.slider, self.slider_fs):
            s.blockSignals(True)
            s.setValue(int(self._clock_t * 1000))
            s.blockSignals(False)
        self._update_time_label()

    def _step_forward_fast(self, actives, bases, targets, single):
        """无 seek 快进一帧: 先用缓存里的下一帧, 缓存没有则顺序解码游标补一帧。

        返回 True 表示已走快进路径(立即渲染或已向解码线程请求 advance,
        由 frameReady 完成栅栏); False 表示没有可用顺序解码游标, 调用方
        回退到原来的 seek 步进。
        """
        plan = {}      # pane_idx -> 实际目标时间戳
        need = []
        for p, _m in actives:
            nx = self._next_cached_pts(p, bases[p.idx])
            if nx is not None:
                plan[p.idx] = nx
            else:
                if p.source is None or not p.source.can_advance():
                    return False
                plan[p.idx] = targets[p.idx]
                need.append(p)
        # 更新偏移/时钟 (与 seek 路径同语义: 单屏只改本路偏移, 全局步进重算时钟)
        if single:
            np_, _nm = actives[0]
            np_._sync_offset = plan[np_.idx] - self._clock_t
        else:
            new_clock = max(plan[p.idx] - self._off(p) for p, _m in actives)
            for p, _m in actives:
                p._sync_offset = plan[p.idx] - new_clock
            self._clock_t = new_clock
        self._drop_prap_jobs()
        self._step_targets = dict(plan)
        self._sync_step_transport()
        if not need:
            # 缓存命中: 立即显示下一帧, 无需栅栏/等待解码线程
            if self._barrier_pending is not None:
                self._barrier_pending = None
                self._barrier_scope = None
                self._barrier_timer.stop()
            self._hide_seek_tip()
            changed = []
            for p, _m in actives:
                if p.display_at(self._eff_time(p)):
                    changed.append(p)
            if changed:
                self._repaint_changed(changed)
            if self._prap_on and not self.playing:
                self._refresh_prap_display()
            return True
        # 缓存不足: 顺序解码一帧, 栅栏等 frameReady 后统一渲染;
        # 不启动 _seek_tip_timer —— 单帧进不是跳转, 不弹“正在跳转”
        self._hide_seek_tip()
        self._seek_gen += 1
        gen = self._seek_gen
        self._barrier_gen = gen
        self._barrier_pending = {p.idx for p, _m in actives}
        self._barrier_scope = {p.idx for p, _m in actives}
        self._barrier_timer.start()
        self._cancel_start_barrier()
        for p, _m in actives:
            p._status = "ready"
        for p in need:
            p.source.request_advance(plan[p.idx], gen)
        return True

    def step(self, direction, pane=None):
        """帧步进: 各路从自己的当前基准帧出发前进/后退一帧。

        pane 指定时(分屏内帧进/帧退按钮): 只步进该分屏, 其余分屏画面与
        解码现场保持不动, 用于多路帧时间不完全对齐时手动对齐; pane=None
        时(工具栏按钮 / ← → 快捷键)所有分屏同步步进。
        多路视频的帧时间网格有微偏移(起播时间/封装不同), 若按统一时钟
        步进, 有的路恰好落在"无新帧"区间 -> 帧进时部分分屏不动。
        以各路自身基准 +1/-1 帧, 每路必然命中相邻帧。
        帧进免 seek: 解码游标一直在解码现场, 优先直接取缓存里的下一帧,
        没有则让解码线程顺序解一帧(不重新 seek、不弹“正在跳转”)。
        帧退/无游标兜底仍走 seek 路径。
        基准选择: 该路步进请求尚在解码中(栅栏激活)时用最近请求的
        目标帧, 否则用当前显示帧 —— 连续快速点击时每次都从上一次
        请求的位置继续 +1, 不会重复落在同一帧上。
        """
        actives = self._active_panes()
        if not actives:
            return
        if pane is not None:
            actives = [(p, m) for p, m in actives if p is pane]
            if not actives:
                return
        self.pause()
        bases = {}
        targets = {}
        for p, m in actives:
            fps = max(m["fps"], 1.0)
            disp = p.displayed_pts()
            if self._barrier_pending is not None and p.idx in self._barrier_pending:
                base = self._step_targets.get(
                    p.idx, disp if disp is not None else self._eff_time(p))
            else:
                base = disp if disp is not None else self._eff_time(p)
            bases[p.idx] = base
            if direction > 0:
                # 下一帧网格点(帧进精确到下一帧即可, 无需半帧容差)
                tt = base + 1.0 / fps
            else:
                # 回退一帧: 半帧间隔以内必落在前一帧, 且排除当前帧
                tt = base - 0.5 / fps - 1e-6
            if m["duration"]:
                tt = clamp(tt, 0.0, max(m["duration"] - 1e-3, 0.0))
            targets[p.idx] = tt
        if direction > 0 and self._step_forward_fast(
                actives, bases, targets, single=(pane is not None)):
            self._show_step_offset_msg(pane, actives)
            return
        if pane is not None:
            # 单分屏步进: 全局时钟(其他分屏)不动, 只把该路时间戳相对时钟偏移
            # 一帧; 偏移保存在该分屏上, 后续播放/暂停/拖动进度条都延续该偏移
            np_, nm_ = actives[0]
            np_._sync_offset = targets[np_.idx] - self._clock_t
            self._seek_to(targets, clock=self._clock_t)
            self._show_step_offset_msg(pane, actives)
            return
        # 全局步进: 每路按自身帧网格前进/后退一帧; 更新全局时钟并重算各路
        # 偏移, 保证 时钟+偏移 恰好等于本次请求的目标时间戳
        new_clock = max(targets[p.idx] - self._off(p) for p, _m in actives)
        for p, _m in actives:
            p._sync_offset = targets[p.idx] - new_clock
        self._seek_to(targets, clock=new_clock)

    def _on_tick(self):
        if self._start_barrier is not None:
            return   # 起步栅栏等待中: 时钟不前进, 等所有分屏首帧就绪统一起步
        # ---- 同步优先于实时: 时钟步进推进 ----
        # 每 tick 最多前进一个 tick 间隔(约等于实时), 且不超过最慢一路的
        # 解码进度 + 半帧。解码跟不上时整体慢放, 绝不快进追赶。
        now = self._elapsed.elapsed()
        if self._last_tick_ms is None:
            dt = 0.0
        else:
            dt = (now - self._last_tick_ms) / 1000.0
            dt = clamp(dt, 0.0, 0.1)   # 系统挂起/卡顿后的时间尖峰防护
        self._last_tick_ms = now
        fps = self.master_fps()
        half = 0.5 / max(fps, 1.0)
        slowest = None
        for p, m in self._active_panes():
            if p._status == "eof" or p.source.mode == "eof":
                continue  # 已播完的路不阻塞时钟
            dp = p.source.decoded_pts()
            if dp is None:
                dp = self._clock_t
            else:
                dp = dp - self._off(p)   # 换算回全局时钟域(扣除该路偏移)
            slowest = dp if slowest is None else min(slowest, dp)
        t = self._clock_t + dt
        if slowest is not None:
            t = min(t, slowest + half)
        if self.duration > 0:
            t = min(t, self.duration)
        t = max(t, self._clock_t)   # 时钟单调不回退
        self._clock_t = t
        # 入/出点循环: 播放越过出点 -> 回到入点继续 (重新走 play 链路,
        # 保证所有路从入点同步起播)
        if (self._loop_active() and t >= self._loop_out - 1e-6):
            self._loop_wrap_play()
            return
        changed = []
        for p, m in self._active_panes():
            # 每路时间戳 = 全局时钟 + 该路单分屏步进偏移, 播放时保持对齐偏差
            ti = self._eff_time(p, t)
            if p.display_at(ti):
                changed.append(p)
            if p.needs_frame(ti) and p.source.mode == "idle" and p._status != "eof":
                p.source.request_seek(ti)
        if changed:
            # 播放真正起来了: 收起启动等待浮窗
            if self._play_pending:
                self._play_pending = False
                self._play_tip_timer.stop()
                if self._seek_tip.isVisible() and self._seek_tip_kind == 'play':
                    self._hide_seek_tip()
            # 同一 tick 内统一刷新: 只重绘本 tick 画面有变化的分屏,
            # 没新帧的分屏不再白白重画; update 合并到同一轮绘制, 整屏仍同帧切换
            self._repaint_changed(changed)
        # 时间文案/滑块只在值变化时更新, 避免每 15ms 触发无关重排与重绘
        ms = int(t * 1000)
        for s in (self.slider, self.slider_fs):
            if s.value() != ms:
                s.blockSignals(True)
                s.setValue(ms)
                s.blockSignals(False)
        self._update_time_label()
        if self.duration > 0 and t >= self.duration:
            self.pause()

    def _update_time_label(self):
        def fmt(s):
            if s is None:
                s = 0.0
            m = int(s // 60)
            return "%02d:%06.3f" % (m, s - m * 60)
        txt = "%s / %s" % (fmt(self._clock_t), fmt(self.duration))
        if getattr(self, "_time_txt", None) != txt:
            self._time_txt = txt
            self.time_label.setText(txt)
            if getattr(self, "time_label_fs", None) is not None:
                self.time_label_fs.setText(txt)

    def apply_100(self):
        for p, m in self._active_panes():
            if p._disp is not None:
                h, w = p._disp[1].shape[:2]
                v = p._virt_scale()
                self.vs.set_100(w * v, h * v)
                return

    # ---------------- 进度条 ----------------
    def _on_slider_press(self):
        self._drag_slider = self.sender()    # 主条/全屏条都可能触发
        self._slider_dragging = True
        self.pause()

    def _on_slider_moved(self, v):
        if self._slider_dragging:
            self._seek_timer.start()

    def _seek_preview(self):
        if self._slider_dragging:
            s = self._drag_slider if isinstance(self._drag_slider, QSlider) else self.slider
            self.seek_all(s.value() / 1000.0)

    def _on_slider_release(self):
        self._slider_dragging = False
        self._seek_timer.stop()
        s = self._drag_slider if isinstance(self._drag_slider, QSlider) else self.slider
        self._drag_slider = None
        self.seek_all(s.value() / 1000.0)

    # ---------------- 入/出点循环 ----------------
    def _sync_loop_sliders(self):
        """循环点变化后刷新两条进度条的标记绘制。"""
        for s in (self.slider, self.slider_fs):
            s.update()

    def _loop_right_click(self, t):
        """进度条右键: 依次设入点 -> 出点; 已设满时清除并重设入点。"""
        if self._loop_in is None:
            self._loop_in = t
        elif self._loop_out is None:
            if t > self._loop_in + SeekSlider.LOOP_MIN:
                self._loop_out = t
            else:
                self._loop_in = t     # 点在入点之前/重叠: 视为移动入点
        else:
            self._loop_in, self._loop_out = t, None
        self._sync_loop_sliders()

    def _loop_marker_moved(self, which, t):
        """左键拖动竖线: 移动入/出点 (保持 min 间隔, 钳在时长内)。"""
        t = clamp(t, 0.0, self.duration)
        if which == 'in':
            if self._loop_out is not None:
                t = min(t, self._loop_out - SeekSlider.LOOP_MIN)
            self._loop_in = max(t, 0.0)
        else:
            if self._loop_in is not None:
                t = max(t, self._loop_in + SeekSlider.LOOP_MIN)
            self._loop_out = min(t, self.duration)
        self._sync_loop_sliders()

    def _loop_delete(self, which):
        """删除入/出点; which=None 全部删除。"""
        if which == 'in' or which is None:
            self._loop_in = None
        if which == 'out' or which is None:
            self._loop_out = None
        self._sync_loop_sliders()

    def _loop_active(self):
        return self._loop_in is not None and self._loop_out is not None

    # ---------------- 全屏 ----------------
    def _escape_pressed(self):
        if self._fs_mode:
            self.toggle_fullscreen_mode()

    def _fs_screen_geo(self):
        """当前窗口所在屏幕的完整几何(含任务栏区域), 作为全屏目标矩形。"""
        scr = self.screen() or QApplication.primaryScreen()
        return scr.geometry() if scr is not None else QRect(0, 0, self.width(), self.height())

    def toggle_fullscreen_mode(self):
        """全屏切换: 窗口几何逐帧缩放(连续位移), 到位后才切窗口状态。"""
        if self._fs_transitioning:
            return  # 动画中忽略重复触发(F11 连按/按钮连点)
        self._fs_pending = 'exit' if self._fs_mode else 'enter'
        self._fs_transitioning = True
        scr_geo = self._fs_screen_geo()

        if self._fs_pending == 'enter':
            self._fs_normal_geo = QRect(self.geometry())   # 记住进入前的普通几何
            self._fs_prev_left = self.left_panel.isVisible()
            # 左栏: 宽度逐帧收缩到 0 (与窗口/工具栏同一条 420ms 时间轴),
            # 不再瞬间 setVisible(False)。记下原宽度供退出时展开。
            self._fs_left_width = (max(0, self.splitter.sizes()[0])
                                   if self._fs_prev_left else 0)
            self._left_anim.setDuration(420)
            self._left_anim.setStartValue(self._fs_left_width)
            self._left_anim.setEndValue(0)
            # 工具栏/状态栏: 记录高度, 用 maximumHeight 逐帧收缩到 0
            self._tb_normal_h = self.tool_bar_widget.height()
            self._sb_normal_h = self.statusBar().height()
            self.tool_bar_widget.setMaximumHeight(self._tb_normal_h)
            self.statusBar().setMaximumHeight(self._sb_normal_h)
            self._tb_anim.setStartValue(self._tb_normal_h)
            self._tb_anim.setEndValue(0)
            self._sb_anim.setStartValue(self._sb_normal_h)
            self._sb_anim.setEndValue(0)
            # 从当前矩形平滑放大到整屏; showFullScreen 留到动画结束再调
            self._fs_geo_anim.setStartValue(QRect(self.geometry()))
            self._fs_geo_anim.setEndValue(scr_geo)
        else:
            self._fs_poll.stop()
            self._fs_bar_timer.stop()
            self._fs_bar.hide()
            # 先退出全屏状态, 但立刻把窗口撑回整屏矩形(否则会瞬间缩成小窗),
            # 这样接下来的缩放动画是从整屏连续缩回, 无跳变。
            self.showNormal()
            self.setGeometry(QRect(scr_geo))
            # 左栏: 从 0 逐帧展开回原宽度(与窗口缩小同步)。
            # 必须先置可见并把宽度设 0(hidden 控件不参与布局, 宽度动画不会生效);
            # _left_width_set(0) 会临时放宽尺寸策略, 让 0 宽不被 minimumSizeHint 弹回。
            if self._fs_left_width > 0:
                self.left_panel.setVisible(True)
                self._left_width_set(0)
            self._left_anim.setDuration(420)
            self._left_anim.setStartValue(0)
            self._left_anim.setEndValue(self._fs_left_width)
            # 工具栏/状态栏从 0 逐帧展开回原高度(与窗口缩小同步)。
            # 必须先 setVisible(True) 让它们参与布局, 否则 hidden 控件高度为 0 不动。
            self.tool_bar_widget.setMaximumHeight(0)
            self.statusBar().setMaximumHeight(0)
            self.tool_bar_widget.setVisible(True)
            self.statusBar().setVisible(True)
            self._tb_anim.setStartValue(0)
            self._tb_anim.setEndValue(self._tb_normal_h)
            self._sb_anim.setStartValue(0)
            self._sb_anim.setEndValue(self._sb_normal_h)
            self._fs_geo_anim.setStartValue(QRect(scr_geo))
            self._fs_geo_anim.setEndValue(self._fs_normal_geo or QRect(self.geometry()))

        self.btn_fs.setText('⛶')
        self._fs_geo_anim.start()
        self._tb_anim.start()                # 四条动画同时长同曲线, 严格同步
        self._sb_anim.start()
        self._left_anim.start()

    def _on_fs_geo_done(self):
        """几何动画到位: 等四条动画都结束, 画完最后一帧再切全屏状态。"""
        # 四条动画同时长, 但 finished 信号先后顺序不保证; 提前收尾会让
        # 左栏最小宽度/工具栏高度还没恢复就被测试或后续操作读到。
        if (self._left_anim.state() == QPropertyAnimation.Running
                or self._tb_anim.state() == QPropertyAnimation.Running
                or self._sb_anim.state() == QPropertyAnimation.Running):
            QTimer.singleShot(0, self._on_fs_geo_done)
            return
        enter = self._fs_pending == 'enter'
        if enter:
            # 先隐藏再复位 maximumHeight, 否则工具栏会在下一帧弹回原高度
            self.tool_bar_widget.setVisible(False)
            self.statusBar().setVisible(False)
        # 工具栏/状态栏高度动画与几何动画同步结束, 复位 maximumHeight 到默认
        # (16777215=Qt 默认最大), 恢复正常的 sizeHint 驱动布局
        self.tool_bar_widget.setMaximumHeight(16777215)
        self.statusBar().setMaximumHeight(16777215)
        # 左栏宽度动画与几何动画同步结束, 显隐/尺寸策略已由
        # _on_left_anim_finished 处理; 这里只把手动切换按钮的常规时长恢复回来
        self._left_anim.setDuration(220)
        if enter:
            # 先把"已铺满屏幕但还没改窗口样式"的这一帧画出来, 再切状态。
            # showFullScreen() 改原生样式时可能露出未绘制的一帧 (闪一下)。
            self.repaint()
            QTimer.singleShot(0, self._finish_fs_enter)
            return
        # 退出: showNormal 已在动画开始处完成, 这里只收尾
        self._fs_mode = False
        self.tool_bar_widget.setVisible(True)
        self.statusBar().setVisible(True)
        self._fs_transitioning = False
        self._fs_pending = None

    def _finish_fs_enter(self):
        """下一事件循环切全屏: 抑制原生重绘闪烁, 切完强制补画一帧。"""
        self.setUpdatesEnabled(False)
        try:
            self.showFullScreen()
            self._fs_mode = True
            self._fs_poll.start()
        finally:
            self.setUpdatesEnabled(True)
            self.repaint()
        self._fs_transitioning = False
        self._fs_pending = None

    # ---------------- 全屏悬浮控制条 ----------------
    def _fs_poll_cursor(self):
        """全屏时轮询鼠标位置: 移到底部区域浮现控制条, 离开后自动隐藏。"""
        if not self._fs_mode:
            return
        pos = self.mapFromGlobal(QCursor.pos())
        in_zone = pos.y() >= self.height() - 80
        over_bar = self._fs_bar.isVisible() and self._fs_bar.geometry().contains(pos)
        if in_zone or over_bar:
            if not self._fs_bar.isVisible():
                self._show_fs_bar()
            self._fs_bar_timer.start()   # 持续停留则持续延后隐藏

    def _show_fs_bar(self):
        bw = min(max(560, self.width() // 2), self.width() - 32)
        self._fs_bar.setGeometry((self.width() - bw) // 2,
                                 self.height() - 58, bw, 44)
        self.slider_fs.blockSignals(True)
        self.slider_fs.setValue(self.slider.value())
        self.slider_fs.blockSignals(False)
        self._fs_bar.show()
        self._fs_bar.raise_()
        self._fs_bar_timer.start()

    def _fs_bar_timeout(self):
        """悬浮条隐藏前确认鼠标已离开底部区/条本身, 否则延后再藏。"""
        pos = self.mapFromGlobal(QCursor.pos())
        if self._fs_mode and (pos.y() >= self.height() - 80
                              or self._fs_bar.geometry().contains(pos)):
            self._fs_bar_timer.start()
        else:
            self._fs_bar.hide()

    def _on_left_anim_finished(self):
        """收起动画结束后真正隐藏左栏; 展开时恢复原尺寸策略并记住宽度。"""
        w = self._left_anim_w
        if w <= 0:
            # 先 hide 再恢复策略, 避免 QSplitter 把 0 弹回 minimumSizeHint
            self.left_panel.setVisible(False)
            self.left_panel.setSizePolicy(self._left_policy_saved)
        else:
            self.left_panel.setSizePolicy(self._left_policy_saved)
            self.left_panel.setVisible(True)
            self._left_width_saved = w

    def toggle_left_panel(self):
        """隐藏/显示左侧列表: 220ms 缓入缓出宽度动画, 避免生硬闪现。"""
        if self._fs_transitioning:
            return  # 全屏转场中左栏由转场动画驱动, 忽略手动切换避免打断
        if self._left_anim.state() == QPropertyAnimation.Running:
            self._left_anim.stop()
        self._left_want_visible = not self._left_want_visible
        if self._left_want_visible:
            # 展开: 先让 widget 可见, 从 0 宽滑到上次展开宽度
            width = self._left_width_saved or max(220, self.width() // 5)
            self.left_panel.setVisible(True)
            self._left_anim.setStartValue(0)
            self._left_anim.setEndValue(width)
            self.btn_toggle_left.setText('⟨')
            self.btn_toggle_left.setToolTip('隐藏视频列表')
        else:
            # 收起: 记住当前宽度, 滑到 0 后再真正 hide
            width = max(0, self.splitter.sizes()[0])
            self._left_width_saved = width
            self._left_anim.setStartValue(width)
            self._left_anim.setEndValue(0)
            self.btn_toggle_left.setText('⟩')
            self.btn_toggle_left.setToolTip('显示视频列表')
        self._left_anim.start()

    def closeEvent(self, e):
        for p in self.panes:
            p.clear_source()
        super().closeEvent(e)


MODERN_QSS = build_qss(load_theme())   # 兼容旧引用; 实际主题由 ThemeController 应用


def main():
    app = QApplication(sys.argv)
    app.setWindowIcon(app_icon())   # 应用级图标(窗口未单独设置时兜底)
    win = CompareWindow()           # 构造时 ThemeController 已应用主题 QSS
    win.show()
    args = [a for a in sys.argv[1:] if os.path.isfile(a)]
    if args:
        win.add_paths(args[:24], rebuild=False)
        win._batch_loading = True
        for w in win.videos[:2]:
            w.checkbox.setChecked(True)
        win._batch_loading = False
        win.rebuild_panes()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
