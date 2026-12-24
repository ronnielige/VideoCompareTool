# -*- coding: utf-8 -*-
"""v1.0.0.11 回归: 帮助样式/含义说明, 加密打分模型, 安装器清理旧明文模型。"""
import os
import sys
import tempfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(ROOT))   # 共享 ui_theme.py

import video_compare as vc


def main():
    # ---- 1. 帮助: 快捷键/关于左列文字不再有蓝色底块 ----
    style = vc._HELP_STYLE
    line = [ln for ln in style.splitlines() if 'td.k span' in ln]
    assert line, '缺少 td.k span 样式'
    assert 'background-color: transparent' in line[0], line[0]
    assert 'background-color: %' not in line[0], line[0]
    html = vc._HELP_HTML
    for kw in ('数值含义', '0~1', '越大',
               '噪声：画面颗粒/噪点', '细节：纹理细节的丰富度',
               '光晕：边缘亮边/过锐光晕', '模糊：发虚/失焦程度',
               '压缩：块效应等压缩损伤'):
        assert kw in html, '帮助缺: ' + kw
    for banned in ('preBlur', 'PRAP', 'prap', 'onnx', 'Topaz', '模型',
                   'noise', 'details', 'halo', 'blur', 'compression'):
        assert banned not in html, '帮助不应出现: ' + banned
    print('1. 帮助左列无底色块 + 五项维度取值/含义说明 OK')

    # ---- 2. 打分模型: 只有加密资源文件, 没有明文 .onnx; 解密后内容完整 ----
    mp = vc.prap_model_path()
    assert mp is not None and mp.name == vc.PRAP_MODEL_NAME, mp
    for hint in ('prap', 'onnx', 'fp32', 'model', 'score', 'v3'):
        assert hint not in mp.name.lower(), '资源文件名泄露出用途: ' + mp.name
    assert not (vc.Path(ROOT) / 'prap-v3-fp32.onnx').exists(), '仓库根目录不应再放明文模型'
    assert not (mp.parent / 'prap-v3-fp32.onnx').exists(), '模型目录不应有明文 onnx'
    raw = mp.read_bytes()
    assert raw[:4] == vc._PRAP_MAGIC and vc._PRAP_MAGIC != b'VCX1'
    assert b'ONNX' not in raw[:256] and b'onnx' not in raw[:256].lower()
    dec = vc._load_prap_model(mp)
    assert dec[:1] == b'\x08' and len(dec) > 1000000, (dec[:8], len(dec))
    # 重新打包 (与 pack_prap_model 一致) 应得到相同密文
    tmpd = tempfile.mkdtemp(prefix='vc_enc_')
    src = os.path.join(tmpd, 'plain.bin')
    with open(src, 'wb') as f:
        f.write(dec)
    out = vc.pack_prap_model(src, os.path.join(tmpd, 'repacked.bin'))
    with open(out, 'rb') as f:
        assert f.read() == raw, '加密打包不可重现'
    print('2. 打分模型已加密为随机名资源文件, 无明文 onnx, 解密/重打包一致 OK')

    # ---- 3. 安装器: 升级时清理旧版残留明文模型与旧命名加密模型 ----
    with open(vc.resource_path('installer.py') if os.path.exists(
            vc.resource_path('installer.py')) else
            os.path.join(ROOT, 'installer.py'), encoding='utf-8') as f:
        ins = f.read()
    assert "'prap-v3-fp32.onnx'" in ins and 'legacy.unlink()' in ins, \
        '安装器应清理旧版明文模型'
    assert "'prap-v3-fp32.dat'" in ins, '安装器应同时清理旧命名的加密模型'
    with open(os.path.join(ROOT, '视频对比工具.spec'), encoding='utf-8') as f:
        spec = f.read()
    assert ("('%s', '.')" % vc.PRAP_MODEL_NAME) in spec and 'prap-v3-fp32.onnx' not in spec
    assert 'prap-v3-fp32.dat' not in spec
    print('3. 安装器清理旧明文/旧命名模型 + spec 只打包新资源文件 OK')
    print('ALL PASS')


if __name__ == '__main__':
    main()
