# -*- mode: python ; coding: utf-8 -*-
import os
from pathlib import Path

from PyInstaller.utils.hooks import collect_all

# Use cwd() because __file__ is not available in PyInstaller 6.x exec namespace
project_root = Path.cwd()

# 版本资源（2026-12-23 验收 P3-2）：打包时按 pyproject.toml 版本号生成 PyInstaller
# version file，写入 exe 的 FileVersion/ProductVersion/FileDescription/ProductName，
# 右键 exe → 属性 → 详细信息 可见版本号。生成到 build/downloadkit/（已 gitignore）。
import tomllib as _tomllib

_app_version = _tomllib.loads(
    (project_root / 'pyproject.toml').read_text(encoding='utf-8')
)['project']['version']
_ver_parts = [int(p) for p in _app_version.split('.') if p.isdigit()]
_ver_tuple = tuple((_ver_parts + [0, 0, 0, 0])[:4])
_version_info_file = project_root / 'build' / 'downloadkit' / 'version_info.txt'
_version_info_file.parent.mkdir(parents=True, exist_ok=True)
_version_info_file.write_text(f"""# UTF-8
VSVersionInfo(
  ffi=FixedFileInfo(
    filevers={_ver_tuple},
    prodvers={_ver_tuple},
    mask=0x3f,
    flags=0x0,
    OS=0x40004,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0)
  ),
  kids=[
    StringFileInfo(
      [
        StringTable(
          '040904B0',
          [StringStruct('CompanyName', 'DownloadKit'),
          StringStruct('FileDescription', 'DownloadKit'),
          StringStruct('FileVersion', '{_app_version}'),
          StringStruct('InternalName', 'downloadkit'),
          StringStruct('OriginalFilename', 'downloadkit_v{_app_version}.exe'),
          StringStruct('ProductName', 'DownloadKit'),
          StringStruct('ProductVersion', '{_app_version}')])
      ]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
""", encoding='utf-8')

# 抖音路线靠 Playwright 驱动系统 Edge / 自带 Chromium。两处特殊性：
#   1) douyin_browser._launch() 是在函数体内延迟导入，静态分析扫不全
#   2) 它自带一个 89MB 的 node.exe driver，不在包里就起不来
# 必须显式收进包，否则 exe 里点「登录抖音」只会抛 ImportError。
# collect_all 只收 site-packages 里的 playwright，不会碰
# %LOCALAPPDATA%\ms-playwright 的浏览器缓存（那是 400MB+，不进包）。
pw_data, pw_binaries, pw_hiddenimports = collect_all('playwright')

# P2 嗅探引擎：sniffer._get_page() 在函数体内延迟 import DrissionPage，
# 且 DrissionPage 4.x 内部有动态子模块加载——静态分析会漏，必须 collect_all
# （纯 py 仅 0.5MB，收全无代价）。
dp_data, dp_binaries, dp_hiddenimports = collect_all('DrissionPage')

# P0/P5 解析与下载：generic_video 在函数体内延迟 import yt_dlp，且 yt-dlp
# 的 extractor 靠插件机制动态加载（load_plugins），不收全会在 exe 里变成
# 「Unsupported URL」全废——collect_all 收全部子模块（~15MB 纯 py）。
yt_data, yt_binaries, yt_hiddenimports = collect_all('yt_dlp')


def _plugin_datas(root: Path):
    """桌面版内置「一键准备插件」素材：extension/ + native-host/dist/bridge_host.exe。

    私钥（key.pem、key_pub.*）与隐藏文件绝不进包；分发与运行时释放都再校验一遍。
    """
    ext_root = root / 'extension'
    out = []
    for path in sorted(ext_root.rglob('*')):
        if not path.is_file():
            continue
        rel = path.relative_to(ext_root)
        if any(part.startswith('.') for part in rel.parts):
            continue
        if path.name == 'key.pem' or path.name.startswith('key_pub.'):
            continue
        out.append((str(path), str(Path('extension') / rel.parent)))
    host_exe = root / 'native-host' / 'dist' / 'bridge_host.exe'
    if host_exe.is_file():
        out.append((str(host_exe), 'native-host/dist'))
    return out


plugin_datas = _plugin_datas(project_root)

a = Analysis(
    [str(project_root / 'run.py')],
    pathex=[str(project_root)],
    binaries=pw_binaries + dp_binaries + yt_binaries,
    datas=[
        (str(project_root / 'downloadkit' / 'static'), 'downloadkit/static'),
        (str(project_root / 'server.py'), '.'),
        # 网易云扫码登录：scripts/mda_login.py 由 DLK 用 MDA 的 venv 子进程跑
        # （需要 pyncm/qrcode，DLK 的 venv 没有）。打包进 exe 的 scripts/ 下，
        # netease_login._find_login_script() 运行时会从 sys._MEIPASS 找到它。
        (str(project_root / 'scripts' / 'mda_login.py'),
         'scripts'),
        # 网易云账号歌单（登录后「我的歌单」页读账号用）：
        # netease_login._find_account_script() 运行时从 sys._MEIPASS/scripts/ 找。
        # 漏进去的话打包版「我的歌单」读网易云账号会报「缺少脚本」。
        (str(project_root / 'scripts' / 'mda_account_playlists.py'),
         'scripts'),
        # 托盘图标：只写下面的 icon= 只是把图标嵌进 exe 的资源段，
        # 运行时拿不到实体文件，Pillow 就打不开。必须再作为数据文件
        # 放一份进包，run.py 的 _tray_image() 才读得到。
        (str(project_root / 'downloadkit.ico'), '.'),
    ] + pw_data + dp_data + yt_data + plugin_datas,
    hiddenimports=[
        # uvicorn
        'uvicorn.logging',
        'uvicorn.loops.auto',
        'uvicorn.protocols.http.auto',
        'uvicorn.protocols.websockets.auto',
        # pywebview (used for the native desktop window on Windows)
        'webview',
        'webview.platforms.edgechromium',
        'webview.platforms.winforms',
        'webview.platforms.win32',
        'webview.platforms.mshtml',
        'webview.platforms.qt',
        'webview.platforms.cef',
        'webview.platforms.gtk',
        'webview.platforms.cocoa',
        'webview.platforms.android',
        'webview.http',
        'webview.util',
        'webview.localization',
        'webview.guilib',
        'webview.menu',
        'webview.models',
        'webview.screen',
        'webview.state',
        'webview.event',
        'webview.dom',
        'webview.dom.dom',
        'webview.dom.element',
        'webview.dom.event',
        'webview.dom.classlist',
        'webview.dom.propsdict',
        # pywebview dependencies
        'bottle',
        'proxy_tools',
        'clr_loader',
        'clr_loader',
        'pythonnet',
        'bottle',
        # R4 统一任务接口（/api/agent/*）：路由在 server.py 函数体内延迟
        # import agent_service，agent_service 又在函数体内延迟 import 批量
        # 链路各模块（同 playwright 的收集问题，静态分析必漏），
        # 必须显式收进包，否则新 exe 里 agent 路由 ImportError → 500。
        'downloadkit.agent_service',
        'downloadkit.batch_adapter',
        'downloadkit.batch_runner',
        'downloadkit.batch_download',
        'downloadkit.creator_collector',
        'downloadkit.work_index',
        'downloadkit.download_queue',
    ] + pw_hiddenimports + dp_hiddenimports + yt_hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        # Project dirs
        'tests',
        'frontend',
        'backend',
        # Heavy ML/AI libs — NOT used by downloadkit
        'torch',
        'torchvision',
        'torchaudio',
        'tensorflow',
        'tensorboard',
        'scipy',
        'scipy.signal',
        'scipy.optimize',
        'scipy.sparse',
        'scipy.linalg',
        'scipy.io',
        'scipy.integrate',
        'scipy.interpolate',
        'scipy.stats',
        'scipy.ndimage',
        'scipy.fft',
        'matplotlib',
        'pandas',
        'numpy',
        'sympy',
        'sklearn',
        'cv2',
        'opencv',
        # 注意：这里历史上曾排除 'PIL'/'Pillow'（按「大而无用的库」一刀切）。
        # 2026-09-26 实测踩到：托盘图标 run.py:_tray_image() 要
        # `from PIL import Image, ImageDraw`，被排除后 exe 里必然
        # ImportError，托盘直接哑掉降级成「关闭即退出」，1.5 白做。
        # 同一排除还让实况照片（motion_photo）在 exe 里拿不到 PIL。
        # Pillow 只有几 MB，换两个功能可用，划算 —— 不要再加回去。
        'onnxruntime',
        'numba',
        'llvmlite',
        'jedi',
        'parso',
        'black',
        'IPython',
        'ipykernel',
        'jupyter',
        'nbformat',
        'notebook',
        'pytest',
        'unittest',
        'nose',
        'mypy',
        'flake8',
        'pylint',
        'sphinx',
        'docutils',
        'bokeh',
        'plotly',
        'dash',
        'dask',
        'networkx',
        'nltk',
        'gensim',
        'statsmodels',
        'scrapy',
        'celery',
        'redis',
        'kafka',
        'zmq',
        'pyzmq',
        'cryptography',
        'bcrypt',
        'nacl',
        'opentelemetry',
        # 注意：这里曾经排除过 'playwright'，导致打包出的 exe 点抖音必抛
        # ImportError（抖音登录/抓取全废）。playwright 已改为在顶部用
        # collect_all 显式收集，绝不能放回 excludes。
        'selenium',
        'django',
        'flask',
        'sanic',
        'aiohttp',
        'gunicorn',
        'uvicorn.workers',
    ],
    noarchive=False,
    optimize=2,
)
pyz = PYZ(a.pure)

# onefile mode: a.binaries and a.datas are embedded into the EXE.
# No COLLECT step — produces a single self-contained downloadkit.exe.
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='downloadkit',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    # UPX 压缩是杀软误报重灾区（朋友双击就弹 SmartScreen/拦截），
    # 体积换信任，关掉。要进一步降误报可上代码签名（codesign_identity）。
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(project_root / 'downloadkit.ico'),
    version=str(_version_info_file),
)
