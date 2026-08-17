# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller onedir：输出 dist/auto_test3/auto_test3.exe + _internal。"""

from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

SPEC_DIR = Path(SPECPATH).resolve()

esptool_datas = collect_data_files("esptool")
qfluent_datas = collect_data_files("qfluentwidgets")
pyqtgraph_datas = collect_data_files("pyqtgraph")

image_dir = SPEC_DIR / "image"
datas = list(esptool_datas) + list(qfluent_datas) + list(pyqtgraph_datas)
if image_dir.is_dir():
    datas.append((str(image_dir), "image"))

hiddenimports = [
    "serial",
    "serial.tools.list_ports",
    "grpc",
    "google.protobuf",
    "google.protobuf.descriptor",
    "google.protobuf.descriptor_pool",
    "google.protobuf.runtime_version",
    "google.protobuf.symbol_database",
    "numpy",
    "pyqtgraph",
    "pyqtgraph.opengl",
    "OpenGL",
    "requests",
    "esptool",
    "qfluentwidgets",
    "qfluentwidgets.components.navigation.pivot",
    "qframelesswindow",
    "PySide6",
    "PySide6.QtCore",
    "PySide6.QtGui",
    "PySide6.QtWidgets",
    "PySide6.QtSerialPort",
    "grpcdata_pb2",
    "grpcdata_pb2_grpc",
    "resource_rc",
    "auto_test3_app.app",
    "auto_test3_app.clients",
    "auto_test3_app.config",
    "auto_test3_app.controllers",
    "auto_test3_app.executor",
    "auto_test3_app.main_window",
    "auto_test3_app.protocol",
    "auto_test3_app.result_windows",
    "auto_test3_app.signals",
    "auto_test3_app.sn_hwtd",
    "auto_test3_app.state",
    "auto_test3_app.tool_path",
    "auto_test3_app.widgets_auto_burn",
    "auto_test3_app.widgets_complete_machine",
    "auto_test3_app.widgets_electric_vise",
    "auto_test3_app.widgets_fourth_axis",
    "auto_test3_app.widgets_modules",
    "auto_test3_app.widgets_pivot_tab",
    "auto_test3_app.widgets_spindle_cooling",
    "auto_test3_app.widgets_tool_library",
    "auto_test3_app.widgets_xyz",
    "auto_test3_app.widgets_z_axis_probe",
    "auto_test3_app.soft_limit_xy",
    "auto_test3_app.limit_trigger_repeat",
]
hiddenimports += collect_submodules("qfluentwidgets")
hiddenimports += collect_submodules("qframelesswindow")

excludes = [
    "pandas",
    "matplotlib",
    "scipy",
    "pytest",
    "IPython",
    "jupyter",
    "tkinter",
    "unittest",
]

a = Analysis(
    [str(SPEC_DIR / "auto_test3.py")],
    pathex=[str(SPEC_DIR)],
    binaries=[],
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
    name="auto_test3",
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
    name="auto_test3",
)
