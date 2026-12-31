# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec：避免 collect_all 扫入无用测试包，缩短 Analysis。"""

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
    'grpc',
    # 主窗口内惰性 import，需显式收录
    'ui.modules.single_board_test',
    'ui.modules.single_board_fields_qt',
    'ui.modules.ota_upgrade',
    'ui.modules.nes_device_query',
    'ui.modules.production_test',
    'ui.modules.production_test_complete_machine',
    'ui.modules.production_test_auto_burn',
    'ui.modules.production_test_xyz',
    'ui.modules.production_test_z_probe',
    'ui.modules.production_test_fourth_axis',
    'ui.modules.realtime_cmd_test',
    'ui.modules.peripheral_test',
    'ui.modules.machine_info',
    'ui.modules.machine_params',
    'ui.modules.efficiency_tools',
    'ui.modules.auto_test_runner',
    'ui.modules.homing_test',
    'ui.modules.tool_change_special_test',
    'ui.modules.z_centering_stress_test',
    'utils.z_centering_stress',
    'ui.modules.screen_file_transfer',
    'common',
    'common.state',
    'common.port',
    'common.executor',
    'common.ms_verify',
    'core.controllers',
    'core.dispatch',
    'core.grating',
    'utils.limit_aging',
    'core.limit_trigger_repeat',
    'core.soft_limit_xy',
    'utils.suite_registry',
    'utils.suite_item_details',
    'ui.modules.suite',
    'ui.modules.suite.wiring',
    'ui.modules.suite_runners',
    'utils.spindle_principle_auto',
    'utils.peripheral_principle_auto',
    'utils.branch53_regression_auto',
    'utils.packet_loss_stability_auto',
    'utils.win_software',
    'config.config_loader',
    'core.send_serial_payload',
    'utils.tool_setting_snapshot',
    'utils.z_centering_excel',
    'utils.feed_override_auto',
    'utils.tool_change_cmd',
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
    # gscrib 只用于简单 G 代码生成，缺失时走标准库 random。它会拖进 numpy / Pillow。
    'gscrib',
    'numpy',
    'PIL',
    'grpc_tools',
    'PySide6.QtQuick',
    'PySide6.QtQml',
    'PySide6.QtPdf',
    'PySide6.QtPdfWidgets',
    'PySide6.QtOpenGL',
    'PySide6.QtOpenGLWidgets',
    'PySide6.QtNetwork',
    'PySide6.QtSvg',
    'PySide6.QtSvgWidgets',
    'PySide6.QtVirtualKeyboard',
]

# 界面实际只用 Qt Widgets / Gui / Core / SerialPort。这些 DLL 不在它们的导入表里。
_DROP_DLLS = {
    'opengl32sw.dll',
    'qt6quick.dll',
    'qt6qml.dll',
    'qt6qmlmodels.dll',
    'qt6qmlmeta.dll',
    'qt6qmlworkerscript.dll',
    'qt6pdf.dll',
    'qt6opengl.dll',
    'qt6svg.dll',
    'qt6virtualkeyboard.dll',
    'qt6network.dll',
    'qtnetwork.pyd',
}
_KEEP_PLUGINS = {
    'platforms/qwindows.dll',
    'imageformats/qgif.dll',
    'imageformats/qico.dll',
    'imageformats/qjpeg.dll',
}
_KEEP_QM = {
    'qtbase_zh_cn.qm',
    'qtserialport_zh_cn.qm',
}


def _norm(path):
    return str(path).replace('\\', '/').lower()


def _keep_binary(entry):
    name = _norm(entry[0])
    base = name.rsplit('/', 1)[-1]
    if base in _DROP_DLLS:
        return False
    if 'numpy' in name or name.startswith('pil/') or '/pil/' in name:
        return False
    if '/plugins/' in name:
        return name.split('/plugins/', 1)[1] in _KEEP_PLUGINS
    return True


def _keep_data(entry):
    name = _norm(entry[0])
    if 'numpy' in name or name.startswith('pil/') or '/pil/' in name or 'grpc_tools' in name:
        return False
    if '/translations/' in name and name.endswith('.qm'):
        return name.rsplit('/', 1)[-1] in _KEEP_QM
    return True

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
a.binaries = [entry for entry in a.binaries if _keep_binary(entry)]
a.datas = [entry for entry in a.datas if _keep_data(entry)]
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
