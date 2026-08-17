"""Compatibility launcher for the split CNC test application."""

import importlib
import sys
import os
from PySide6.QtCore import *
from PySide6.QtGui import *
from PySide6.QtSerialPort import *
from PySide6.QtWidgets import *

import esptool

import google.protobuf.descriptor
import google.protobuf.descriptor_pool
import google.protobuf.runtime_version
import google.protobuf.symbol_database
import grpc
import numpy
import pyqtgraph
import pyqtgraph.opengl
import qfluentwidgets
import qfluentwidgets.components.navigation.pivot
import qframelesswindow
import requests

sys.path.append(os.path.dirname(__file__))
sys.path.append(os.path.dirname(sys.executable))

PROJECT_DYNAMIC_MODULES = (
    # Generated project modules and Qt resources.
    "grpcdata_pb2",
    "grpcdata_pb2_grpc",
    "resource_rc",
    # Application code modules.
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
)


def _dynamic_import_modules(module_names):
    for module_name in module_names:
        importlib.import_module(module_name)


def _load_run_app():
    _dynamic_import_modules(PROJECT_DYNAMIC_MODULES)
    return importlib.import_module("auto_test3_app.app").run_app


run_app = _load_run_app()




if __name__ == "__main__":
    sys.exit(run_app())
