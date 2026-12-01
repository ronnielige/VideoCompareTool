# 视频对比工具 (VideoCompareTool)

多视频同步对比播放工具，面向超分 / 增强算法的效果验收场景：将同一源视频经不同算法（或商用软件）处理后的多个版本加载到分屏中，帧级同步播放、逐帧对比、局部缩放检查细节差异。

基于 **PySide6 + PyAV**（进程内 ffmpeg libav 解码），单文件实现，无需额外依赖服务。

![icon](icon_512.png)

## 功能特性

- **多分屏对比**：最多 9 路视频同时分屏显示（3×3），左侧列表勾选即时切换参与对比的视频
- **帧级同步**：每路独立解码线程 + 主时钟统一调度，**帧栅栏机制**保证 seek / 帧进时所有分屏等全部解码到齐后一次性同帧切换，消除分屏间先后切换的割裂感
- **同步优先于实时**：解码性能不足时自动降低播放速度，优先保证多屏间画面同步
- **分割（AB）对比**：恰好勾选 2 个视频时可用「⇔ AB 对比」，两个视频合为一屏，中间分割线可拖拽，对比同一内容区域的不同部分
- **缩放 / 平移**：滚轮缩放、拖拽平移、双击归位；QPixmap 键控缓存 + 源裁剪绘制，4K 视频下依然流畅
- **多分辨率归一**：不同分辨率视频以像素数最高的一路为基准归一，所有分屏显示同一内容区域，右下角徽章显示相对各路原生像素的缩放比例
- **实时帧率 / 码率**：播放中每个分屏右上角显示实测帧率（绿色 fps）与实时码率（青色 kbps，按最近 1 秒视频时间内的 packet 字节数统计、每秒更新一次），解码掉帧与码率波动一目了然
- **内存保护**：系统可用内存低于 500MB 时新分屏暂不自动解码，分屏内显示提示和「强行加载」按钮，由用户决定是否加载
- **全屏控制条**：全屏模式下鼠标移到屏幕底部浮现播放 / 暂停与进度条（深色半透明），支持拖动 seek，移开后自动隐藏
- **旋转视频**：自动读取 rotate 元数据（DISPLAYMATRIX）并转正显示
- **逐帧步进**：左右键帧进 / 帧退，各路独立按自身帧网格步进，快速连点不丢帧
- **进度条**：单击直接跳转、拖动滑块 seek；鼠标悬浮显示该位置时间点；右键设入 / 出点后循环播放指定片段（竖线可拖动、悬浮 ✕ 删除）
- **跨屏定位准星**：鼠标停在任一分屏时，其余分屏在相同内容位置画出橙色准星，便于对齐细节
- **便捷体验**：拖放文件 / 文件夹添加、打开目录跨启动记忆、添加后默认勾选前两个、左侧列表「⟨ / ⟩」按钮带 220ms 缓动宽度动画隐藏 / 显示列表、F11 全屏、F1 帮助（含完整快捷键表）
- **macOS 风格双主题**：工具栏右侧月亮 / 太阳按钮一键切换浅色 / 深色外观，跨启动记忆选择；分屏画布始终保持深色，不影响画质判断
- **打包分发**：附单文件安装器（安装 + 桌面 / 开始菜单快捷方式）

## 快捷键

| 快捷键 | 功能 |
|---|---|
| 空格 | 播放 / 暂停 |
| ← / → | 帧退 / 帧进 |
| 单击进度条 | 跳转到该时间点 |
| 进度条右键 | 设入点 / 出点（循环播放该片段） |
| 滚轮 | 缩放（以鼠标位置为中心） |
| 拖拽 | 平移画面 |
| 双击 | 适配窗口 ↔ 100% 像素切换 |
| F | 适配窗口 |
| 1 | 1:1 像素显示 |
| ⇔ AB 对比 | 恰好勾选 2 个视频时可用，拖动分割线对比 |
| F11 / Esc | 进入 / 退出全屏 |
| F1 | 使用帮助 |

## 安装

### 方式一：安装器（推荐）

运行 `视频对比工具.exe`（安装包），按提示安装（默认安装到 `%LOCALAPPDATA%\Programs\视频对比工具`），自动创建桌面和开始菜单快捷方式。

> 窗口标题会显示正式版本号（如 `视频对比工具 v1.0.0.2`），可据此确认装的是不是最新版本。

### 方式二：从源码运行

```bash
pip install PySide6 av numpy pillow
python video_compare.py [视频文件或目录...]
```

要求：Python 3.10+，Windows / macOS / Linux 均可运行（打包脚本以 Windows 为例）。

## 构建

两个 spec 均已就绪，直接按顺序打包即可（安装包内嵌上一步的 onedir 产物）：

```bash
python -m PyInstaller --noconfirm "视频对比工具.spec"          # 主程序 (onedir)
python -m PyInstaller --noconfirm "视频对比工具安装程序.spec"    # 单文件安装包
```

产物：`dist/视频对比工具/`（免安装版）、`dist/视频对比工具.exe`（安装包）。

> 改动代码后打包若「秒完成」且 exe 时间戳没变，是 PyInstaller 增量缓存导致的假构建 ——
> 先 `rm -rf build/视频对比工具 build/视频对比工具安装程序` 再全量重建。

## 常见问题

### 启动报错 "DLL load failed while importing frame: 应用程序控制策略已阻止此文件"

这不是程序 bug，是电脑上的**安全策略拦截了未签名的解码器 DLL**（`_internal\av.libs\` 下的 ffmpeg DLL）。代码层无法绕过，按下面顺序处理：

1. **Windows 11 智能应用控制 (Smart App Control)**：设置 → 隐私和安全性 → Windows 安全中心 → 应用和浏览器控制 → 智能应用控制设置 → 选择"关闭"（注意：一旦关闭无法重新开启）。个人电脑推荐此方式。
2. **第三方安全软件**（360 / 火绒 / 深信服 EDR 等）：在信任区 / 白名单中添加整个安装目录（如 `C:\Program Files\视频对比工具`），并检查隔离区是否误删了 `av.libs` 下的 DLL，若有则恢复。
3. **公司管控电脑 (WDAC / AppLocker 策略)**：企业策略只允许白名单内已签名程序运行，需联系 IT 将安装目录加入白名单或为程序申请代码签名。

## 项目结构

```
../ui_theme.py             # 共享主题模块 (与图片对比工具共用, 浅色/深色 QSS + 切换按钮)
video_compare.py           # 主程序 (全部功能单文件实现)
installer.py               # 单文件安装器 (解包 onedir 产物 + 快捷方式)
视频对比工具.spec           # 主程序打包配置 (onedir, pathex=['..'] 引入共享主题)
视频对比工具安装程序.spec    # 安装包打包配置 (onefile, 内嵌 onedir)
icon.ico/.png/icon_512.png # 应用图标 (标题栏 / 任务栏 / exe 嵌入)
tests/                     # 离屏自动化测试 (offscreen 平台, 无需显示器)
```

> **共享主题依赖**：`ui_theme.py` 位于上级目录（两个对比工具共用同一份，改一处两边生效）。
> 源码运行时主程序会自动把上级目录加入 `sys.path`；打包时两个 spec 的 `pathex=['..']`
> 会让 PyInstaller 把该模块收进 exe。**单独拷贝本项目文件夹时，需一并带上 `../ui_theme.py`**，
> 否则程序无法启动。

## 测试

全部用例基于 `QT_QPA_PLATFORM=offscreen` 离屏运行，测试素材自动生成到系统临时目录（不污染仓库），需要外部视频的用例在脚本开头按需改路径：

```bash
cd tests
python test_sync_render.py        # 多分屏同帧同步渲染
python test_step_sync.py          # 帧步进同步 / 连点不丢帧
python test_play_after_seek.py    # seek / 帧进后播放正常
python test_fps_badge.py          # 实时帧率徽章
python test_bitrate.py            # 实时码率: demux packet 统计 / PTS 窗口 / seek 清空
python test_ui_toolbar.py         # 工具栏与默认勾选
python test_toolbar_icons.py      # 播放/帧步进纯图标, 缩放按钮移除后 F/1 快捷键仍在
python test_rotation_and_ui.py    # 路径悬浮 / 旋转视频 / AB 按钮
python test_help.py               # 帮助按钮与内容
python test_installer_done.py     # 安装器「完成」行为
python test_pane_layout.py        # 勾选 N 路 -> N 个分屏可见且已布局
python test_decode_fallback.py    # 硬解失败回退软解 / 播放命令重启
python test_watchdog.py           # 解码无响应自愈 / 无帧提示
python test_loop_points.py        # 进度条入出点循环
python test_slider_click_seek.py  # 进度条单击跳转
python test_hover_crosshair.py    # 跨屏准星
python test_drag_reorder.py       # 拖动重排
```

> 批量执行：`for t in test_*.py; do python "$t" || echo "FAIL $t"; done`

## 设计说明（关键机制）

- **帧栅栏同步**：seek 后各路解码完成只入缓存不绘制，全部到齐（或超时兜底，迟到路径到齐后补一次统一刷新）才在同一渲染点取帧 + 全体 repaint
- **seek 代数标记**：旧 seek 的迟到完成通知不会错误满足新栅栏，快速连点不错乱
- **虚拟分辨率坐标系**：所有分屏共用 ViewState（zoom / center / fit），每路按归一系数换算，缩放平移天然联动
- **解码线程状态机**：seek 命令合并时保留 play 请求、播放起步清空遗留帧全速爬行，避免「seek 后播不动」

## License

仅供内部工具使用。
