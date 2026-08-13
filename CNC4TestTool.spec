# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec：避免 collect_all 扫入 matplotlib 全套 tests，显著缩短 Analysis。"""

datas = []
binaries = []
hiddenimports = [
    'serial',
    'serial.tools.list_ports',
    'openpyxl',
    'docx',
    'PySide6',
    'PySide6.QtCore',
    'PySide6.QtGui',
    'PySide6.QtWidgets',
    'PySide6.QtSerialPort',
    'ymodem',
    'ymodem.Socket',
    'ymodem.Platform',
    'ymodem.Protocol',
    'pygcode',
    'gscrib',
    'grpc',
    # matplotlib：仅收录运行期实际用到的子模块（勿 collect_all）
    # numpy 不再被业务代码直接引用；图表仍可能经 matplotlib 间接带入
    'matplotlib',
    'matplotlib.backends.backend_qtagg',
    'matplotlib.figure',
    # 主窗口内惰性 import，需显式收录
    'ui.modules.single_board_test',
    'ui.modules.single_board_fields_qt',
    'ui.modules.ota_upgrade',
    'ui.modules.production_test',
    'ui.modules.production_test_tool_library',
    'ui.modules.production_test_complete_machine',
    'ui.modules.production_test_spindle_cooling',
    'ui.modules.production_test_auto_burn',
    'ui.modules.realtime_cmd_test',
    'ui.modules.peripheral_test',
    'ui.modules.machine_info',
    'ui.modules.machine_params',
    'ui.modules.efficiency_tools',
    'ui.modules.auto_test_runner',
    'ui.modules.homing_test',
    'ui.modules.tool_change_special_test',
    'auto_test',
    'auto_test.common',
    'auto_test.common.state',
    'auto_test.common.port',
    'auto_test.common.executor',
    'auto_test.controllers',
    'auto_test.dispatch',
    'auto_test.grating',
    'auto_test.limit_aging',
    'auto_test.limit_trigger_repeat',
    'auto_test.soft_limit_xy',
    'auto_test.win_software',
    'auto_test.config_loader',
    'auto_test.tool_library_t_info',
]

# 排除测试包与可选重型依赖，避免 Analysis 扫入数万行无用模块
excludes = [
    'pandas',
    'pandas.tests',
    'numpy.tests',
    'numpy.f2py.tests',
    'numpy.typing',
    'matplotlib.tests',
    'scipy',
    'pytest',
    'IPython',
    'jupyter',
    'notebook',
    'tkinter',
    'test',
    'unittest',
    'sphinx',
    'setuptools.tests',
    # esptool 可选依赖，烧录走外部工具时不打进包，可缩短 Analysis
    'cv2',
    'skimage',
]

a = Analysis(
    ['main.py'],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='CNC4TestTool',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='CNC4TestTool',
)
