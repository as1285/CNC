# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_all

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
tmp_ret = collect_all('matplotlib')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
tmp_ret = collect_all('numpy')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
tmp_ret = collect_all('pandas')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]


a = Analysis(
    ['main.py'],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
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
