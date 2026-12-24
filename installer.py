#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""视频对比工具 - 图形安装程序

打包时把 onedir 应用目录作为 payload 嵌入:
  PyInstaller 视频对比工具安装程序.spec (datas: dist/视频对比工具 -> payload)
安装时把 payload 复制到用户选择的目录, 并创建桌面/开始菜单快捷方式。

安装前检测系统 VC 运行库: 缺失时在界面内显示"正在下载/安装 VC 运行库"
(带进度条), 全程无报错弹窗; 即使运行库装不上也不拦截安装 —— 应用 payload
已内置全套 VC 运行库 (PySide6/MSVCP140*.dll 等), 自包含可运行。
"""
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (QApplication, QFileDialog, QFrame, QHBoxLayout,
                               QLabel, QLineEdit, QMessageBox, QProgressBar,
                               QPushButton, QVBoxLayout, QWidget)

APP_NAME = '视频对比工具'
INSTALLER_TITLE = '视频对比工具'
DEFAULT_DIR = os.path.join(
    os.environ.get('LOCALAPPDATA', os.path.expanduser('~')),
    'Programs', APP_NAME)
CREATE_NO_WINDOW = 0x08000000

# VC 运行库检测/下载 (仅系统缺失时才需要; payload 已内置, 双保险)
VC_REDIST_URL = 'https://aka.ms/vs/17/release/vc_redist.x64.exe'
VC_REDIST_SIZE_MB = 25   # 官方包约 25 MB, 用于下载提示
SYSTEM32 = os.path.join(os.environ.get('SystemRoot', r'C:\Windows'),
                        'System32')
VC_RT_FILES = ('msvcp140.dll', 'vcruntime140.dll', 'vcruntime140_1.dll')
VC_INSTALL_OK = (0, 3010, 1638)   # 成功 / 需重启 / 已装更新版本

# ----------------------------------------------------------- 界面样式 (QSS)
QSS = '''
#root { background: #f5f6f8; }
#banner {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
                stop:0 #16324f, stop:0.55 #24527d, stop:1 #2d6ca3);
    border-radius: 0px;
}
#bannerTitle { color: #ffffff; font-size: 21px; font-weight: 600; }
#bannerSub   { color: #b9d0e6; font-size: 12px; }
#bodyTitle   { color: #2b3440; font-size: 14px; font-weight: 600; }
#hint        { color: #6b7684; font-size: 12px; }
#feature     { color: #35507a; font-size: 12px; }
QLineEdit {
    border: 1px solid #cfd6dd; border-radius: 4px;
    padding: 6px 9px; background: #ffffff; font-size: 13px;
}
QLineEdit:focus { border: 1px solid #2d6ca3; }
#browseBtn {
    background: #ffffff; border: 1px solid #cfd6dd; border-radius: 4px;
    padding: 6px 16px; color: #2b3440;
}
#browseBtn:hover { border-color: #2d6ca3; color: #1b4b7a; }
#primaryBtn {
    background: #2563eb; color: #ffffff; border: none; border-radius: 4px;
    padding: 8px 34px; font-size: 14px; font-weight: 600;
}
#primaryBtn:hover  { background: #1d4ed8; }
#primaryBtn:pressed{ background: #1e40af; }
#primaryBtn:disabled { background: #a9c0ea; color: #eef2fb; }
#secondaryBtn {
    background: #ffffff; border: 1px solid #cfd6dd; border-radius: 4px;
    padding: 8px 24px; color: #2b3440; font-size: 14px;
}
#secondaryBtn:hover { border-color: #9aa6b4; background: #f0f2f5; }
QProgressBar {
    border: none; background: #e2e7ee; border-radius: 5px;
    min-height: 10px; max-height: 10px;
}
QProgressBar::chunk {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                stop:0 #2563eb, stop:1 #3b82f6);
    border-radius: 5px;
}
#statusLabel { color: #55606e; font-size: 12px; }
#divider { background: #e4e8ee; max-height: 1px; border: none; }
'''


def payload_dir():
    base = getattr(sys, '_MEIPASS', Path(__file__).resolve().parent)
    return Path(base) / 'payload'


def find_app_icon():
    """从 payload 里找应用图标 (onedir 布局: payload/_internal/icon.ico)。"""
    for name in ('_internal/icon.ico', '_internal/icon.png', 'icon.ico',
                 'icon.png'):
        p = payload_dir() / name
        if p.exists():
            return p
    return None


def create_shortcut(lnk_path, target):
    """用 WScript.Shell COM 创建 .lnk 快捷方式 (无窗口)。"""
    ps = (
        "$ws=New-Object -ComObject WScript.Shell;"
        f"$s=$ws.CreateShortcut('{lnk_path}');"
        f"$s.TargetPath='{target}';"
        f"$s.WorkingDirectory='{os.path.dirname(target)}';"
        f"$s.IconLocation='{target}';"
        "$s.Save()"
    )
    subprocess.run(['powershell', '-NoProfile', '-Command', ps],
                   creationflags=CREATE_NO_WINDOW,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def desktop_dir():
    ps = "[Environment]::GetFolderPath('Desktop')"
    r = subprocess.run(['powershell', '-NoProfile', '-Command', ps],
                       capture_output=True, text=True,
                       creationflags=CREATE_NO_WINDOW)
    return r.stdout.strip() or os.path.join(
        os.environ.get('USERPROFILE', os.path.expanduser('~')), 'Desktop')


def system_vc_ok():
    """系统是否已装 VC 2015-2022 运行库 (检查 System32 关键 DLL)。"""
    return all(os.path.isfile(os.path.join(SYSTEM32, f))
               for f in VC_RT_FILES)


def bundled_vc_ok(payload_dir):
    """payload 是否内置了 VC 运行库 (自包含, 系统缺失时也能跑)。"""
    p = Path(payload_dir) / '_internal' / 'PySide6'
    return p.is_dir() and (p / 'MSVCP140.dll').is_file()


# ------------------------------------------------- 后台安装线程 (不卡界面)
class InstallWorker(QThread):
    """检测/下载/安装 VC 运行库 (如系统缺失) + 复制 payload 到目标目录。"""
    progress = Signal(int, int, str)   # 已完成数(或字节), 总数, 当前项
    stage = Signal(str)                # 阶段切换 (check/download/vc/copy/done)
    finished_ok = Signal(str)          # 安装目标目录
    vc_note = Signal(str)              # 运行库非致命异常时的温和提示
    failed = Signal(str)

    def __init__(self, src, dst, parent=None):
        super().__init__(parent)
        self.src = src
        self.dst = dst
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def system_vc_ok(self):
        """系统 VC 运行库检测 (测试可重写)。"""
        return system_vc_ok()

    # ---- VC 运行库: 下载 (静默, 进度经 progress 信号上报) ----
    def _download_vc(self):
        import ssl
        req = urllib.request.Request(
            VC_REDIST_URL,
            headers={'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)'})
        with urllib.request.urlopen(req, timeout=30,
                                    context=ssl.create_default_context()) as r:
            total = int(r.headers.get('Content-Length') or 0)
            if total <= 0:
                total = VC_REDIST_SIZE_MB * 1024 * 1024
            tmp = os.path.join(tempfile.gettempdir(), 'vc_redist.x64.exe')
            done = 0
            with open(tmp, 'wb') as f:
                while True:
                    if self._cancel:
                        return None
                    chunk = r.read(65536)
                    if not chunk:
                        break
                    f.write(chunk)
                    done += len(chunk)
                    self.progress.emit(done, total, 'VC 运行库下载')
            if done < 1024 * 512:   # 小于 512KB 视为下载失败 (错误页)
                return None
            return tmp

    # ---- VC 运行库: 安装 (passive 模式, UAC 授权由系统弹出) ----
    def _install_vc(self, exe_path):
        ps = (
            "$p=Start-Process -FilePath '%s' -ArgumentList "
            "'/install','/passive','/norestart' -Verb RunAs -Wait -PassThru;"
            "$p.ExitCode" % exe_path.replace("'", "''")
        )
        r = subprocess.run(
            ['powershell', '-NoProfile', '-Command', ps],
            capture_output=True, text=True, timeout=600,
            creationflags=CREATE_NO_WINDOW)
        try:
            return int(r.stdout.strip().splitlines()[-1])
        except (ValueError, IndexError):
            return -1   # UAC 被拒绝或 PowerShell 失败

    def run(self):
        try:
            # ---------- 阶段 1: 检测系统 VC 运行库 ----------
            self.stage.emit('check')
            self.progress.emit(0, 1, '检测系统组件')
            if not self.system_vc_ok():
                self.stage.emit('download')
                try:
                    tmp = self._download_vc()
                    if tmp is None:
                        raise RuntimeError('下载失败')
                except Exception as e:
                    # 下载失败不拦截: payload 已内置运行库
                    if bundled_vc_ok(self.src):
                        self.vc_note.emit(
                            'VC 运行库下载失败 (%s)。本工具已内置运行库, '
                            '不影响使用, 继续安装。' % e)
                    else:
                        self.failed.emit(
                            '下载 VC 运行库失败且安装包未内置运行库: %s' % e)
                        return
                else:
                    self.stage.emit('vc')
                    self.progress.emit(0, 1, '安装 VC 运行库')
                    code = self._install_vc(tmp)
                    if code not in VC_INSTALL_OK:
                        if bundled_vc_ok(self.src):
                            self.vc_note.emit(
                                'VC 运行库安装未完成 (代码 %s)。本工具已内置'
                                '运行库, 不影响使用, 继续安装。' % code)
                        else:
                            self.failed.emit(
                                'VC 运行库安装未完成 (代码 %s), 且安装包未'
                                '内置运行库。' % code)
                            return
                    try:
                        os.remove(tmp)
                    except OSError:
                        pass
            elif bundled_vc_ok(self.src):
                self.vc_note.emit('系统 VC 运行库检测通过, 无需额外安装。')

            # ---------- 阶段 2: 复制文件 ----------
            self.stage.emit('copy')
            target = self.dst / APP_NAME
            files = [f for f in self.src.rglob('*') if f.is_file()]
            total = len(files)
            done = 0
            for f in files:
                if self._cancel:
                    return
                rel = f.relative_to(self.src)
                dest = target / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(f, dest)
                done += 1
                if done % 5 == 0 or done == total:
                    self.progress.emit(done, total, str(rel))
            # 旧版安装目录残留的明文打分模型 (<= v1.0.0.10) 与旧命名加密模型
            # (v1.0.0.11 的 prap-v3-fp32.dat) 一并清理, 避免升级后安装目录里
            # 仍能看到可识别的模型文件名或原始 onnx 文件
            for legacy in (target / '_internal' / 'prap-v3-fp32.onnx',
                           target / 'prap-v3-fp32.onnx',
                           target / '_internal' / 'prap-v3-fp32.dat',
                           target / 'prap-v3-fp32.dat'):
                try:
                    if legacy.exists():
                        legacy.unlink()
                except OSError:
                    pass
            self.finished_ok.emit(str(target))
        except Exception as e:
            self.failed.emit(str(e))


class InstallerWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.setObjectName('root')
        self.setWindowTitle(f'{INSTALLER_TITLE} - 安装向导')
        icon = find_app_icon()
        if icon:
            self.setWindowIcon(QIcon(str(icon)))
        self.setFixedSize(640, 460)
        self.worker = None

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        # ---------------- 顶部横幅 ----------------
        banner = QFrame()
        banner.setObjectName('banner')
        banner.setFixedHeight(128)
        bl = QHBoxLayout(banner)
        bl.setContentsMargins(32, 20, 32, 20)
        bl.setSpacing(18)
        icon_lbl = QLabel()
        icon_p = find_app_icon()
        if icon_p:
            pm = QPixmap(str(icon_p)).scaled(
                72, 72, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            icon_lbl.setPixmap(pm)
        icon_lbl.setFixedSize(72, 72)
        bl.addWidget(icon_lbl, 0, Qt.AlignVCenter)
        text_col = QVBoxLayout()
        text_col.setSpacing(6)
        t1 = QLabel(APP_NAME)
        t1.setObjectName('bannerTitle')
        t2 = QLabel('最多 9 路视频分屏同步播放 · 帧级时间戳对齐 · 缩放平移对比细节')
        t2.setObjectName('bannerSub')
        text_col.addWidget(t1)
        text_col.addWidget(t2)
        bl.addLayout(text_col, 1)
        lay.addWidget(banner)

        # ---------------- 内容区 ----------------
        body = QVBoxLayout()
        body.setContentsMargins(32, 22, 32, 10)
        body.setSpacing(10)

        title = QLabel('选择安装位置')
        title.setObjectName('bodyTitle')
        body.addWidget(title)

        row = QHBoxLayout()
        row.setSpacing(8)
        self.dir_edit = QLineEdit(DEFAULT_DIR)
        b_browse = QPushButton('浏览...')
        b_browse.setObjectName('browseBtn')
        b_browse.setCursor(Qt.PointingHandCursor)
        b_browse.clicked.connect(self.browse)
        row.addWidget(self.dir_edit, 1)
        row.addWidget(b_browse)
        body.addLayout(row)

        hint = QLabel(f'将安装到所选目录下的 "{APP_NAME}" 文件夹, '
                      '并在桌面和开始菜单创建快捷方式 (无需管理员权限)。')
        hint.setObjectName('hint')
        hint.setWordWrap(True)
        body.addWidget(hint)

        feat = QLabel('✓  9 分屏同步播放    '
                      '✓  进度条拖动全屏对齐    '
                      '✓  双击 适配/100% 切换    '
                      '✓  帧级步进对比')
        feat.setObjectName('feature')
        body.addWidget(feat)

        body.addStretch(1)

        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setTextVisible(False)
        body.addWidget(self.progress)

        self.status = QLabel('准备就绪')
        self.status.setObjectName('statusLabel')
        body.addWidget(self.status)
        lay.addLayout(body)

        # ---------------- 分隔线 + 底部按钮 ----------------
        divider = QFrame()
        divider.setObjectName('divider')
        divider.setFixedHeight(1)
        lay.addWidget(divider)

        foot = QHBoxLayout()
        foot.setContentsMargins(32, 12, 32, 18)
        foot.setSpacing(10)
        foot.addStretch(1)
        b_exit = QPushButton('退出')
        b_exit.setObjectName('secondaryBtn')
        b_exit.setCursor(Qt.PointingHandCursor)
        b_exit.clicked.connect(self.close)
        self.b_install = QPushButton('立即安装')
        self.b_install.setObjectName('primaryBtn')
        self.b_install.setCursor(Qt.PointingHandCursor)
        self.b_install.clicked.connect(self.install)
        foot.addWidget(b_exit)
        foot.addWidget(self.b_install)
        lay.addLayout(foot)

        self.setStyleSheet(QSS)

    def browse(self):
        d = QFileDialog.getExistingDirectory(self, '选择安装目录',
                                             self.dir_edit.text())
        if d:
            self.dir_edit.setText(d)

    def install(self):
        if self.worker is not None:
            return
        src = payload_dir()
        dst = Path(self.dir_edit.text().strip())
        # onedir payload 布局: payload/图片对比工具.exe + payload/_internal/
        if not src.is_dir() or not (src / f'{APP_NAME}.exe').exists():
            QMessageBox.critical(self, '错误',
                                 '安装包数据缺失, 请重新下载安装程序。')
            return
        self.b_install.setEnabled(False)
        self.status.setText('正在检测系统组件...')
        self.worker = InstallWorker(src, dst)
        self.worker.stage.connect(self._on_stage)
        self.worker.progress.connect(self._on_progress)
        self.worker.vc_note.connect(self._on_vc_note)
        self.worker.finished_ok.connect(self._on_done)
        self.worker.failed.connect(self._on_fail)
        self.worker.start()

    def _on_stage(self, name):
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.status.setText({
            'check': '正在检测系统组件 (VC 运行库)...',
            'download': '系统缺少 VC 运行库, 正在下载 (约 %d MB)...'
                        % VC_REDIST_SIZE_MB,
            'vc': '正在安装 VC 运行库, 如弹出授权窗口请点击"是"...',
            'copy': '正在复制文件...',
        }.get(name, '正在安装, 请稍候...'))

    def _on_vc_note(self, msg):
        # 温和提示: 不弹错误框, 状态栏显示 8 秒
        self.status.setText(msg)
        QApplication.processEvents()

    def _on_progress(self, done, total, name):
        self.progress.setRange(0, 100)
        self.progress.setValue(int(done * 100 / max(total, 1)))
        if name == 'VC 运行库下载':
            self.status.setText(
                f'正在下载 VC 运行库 {done / 1048576:.1f} / '
                f'{total / 1048576:.1f} MB ...')
        else:
            self.status.setText(f'复制文件 {done}/{total} ...')

    def _on_fail(self, msg):
        self.worker = None
        self.b_install.setEnabled(True)
        self.progress.setValue(0)
        self.status.setText('安装失败')
        QMessageBox.critical(self, '安装失败', f'错误: {msg}')

    def _on_done(self, target_str):
        self.progress.setValue(100)
        self.status.setText('创建快捷方式...')
        QApplication.processEvents()
        target = Path(target_str)
        exe = target / f'{APP_NAME}.exe'
        try:
            # 写卸载脚本
            uninstall = target / f'卸载{APP_NAME}.cmd'
            uninstall.write_text(
                '@echo off\r\n'
                f'taskkill /f /im "{APP_NAME}.exe" >nul 2>&1\r\n'
                f'rd /s /q "{target}"\r\n'
                'del "%USERPROFILE%\\Desktop\\'
                f'{APP_NAME}.lnk" >nul 2>&1\r\n'
                'del "%APPDATA%\\Microsoft\\Windows\\Start Menu\\Programs\\'
                f'{APP_NAME}.lnk" >nul 2>&1\r\n',
                encoding='gbk')
            # 快捷方式 (桌面 + 开始菜单)
            create_shortcut(os.path.join(desktop_dir(), f'{APP_NAME}.lnk'),
                            str(exe))
            sm = os.path.join(os.environ.get('APPDATA', ''),
                              r'Microsoft\Windows\Start Menu\Programs')
            create_shortcut(os.path.join(sm, f'{APP_NAME}.lnk'), str(exe))
        except Exception as e:
            self.worker = None
            self.b_install.setEnabled(True)
            self.status.setText('安装失败')
            QMessageBox.critical(self, '安装失败', f'错误: {e}')
            return
        self.worker = None
        self.status.setText(f'安装完成: {target}')
        self.b_install.setEnabled(True)
        # 按钮改义为「完成」: 断开 install, 改绑关闭窗口,
        # 否则点击完成会再装一遍
        self.b_install.setText('完成')
        try:
            self.b_install.clicked.disconnect(self.install)
        except (RuntimeError, TypeError):
            pass
        self.b_install.clicked.connect(self.close)
        r = QMessageBox.question(
            self, '安装完成',
            f'已安装到:\n{target}\n\n桌面和开始菜单已创建快捷方式。\n\n'
            '是否立即启动?',
            QMessageBox.Yes | QMessageBox.No)
        if r == QMessageBox.Yes:
            subprocess.Popen([str(exe)], cwd=str(target))
        self.close()


def main():
    app = QApplication(sys.argv)
    app.setStyle('Fusion')
    win = InstallerWindow()
    win.show()
    sys.exit(app.exec())


if __name__ == '__main__':
    main()
