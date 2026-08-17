"""Compatibility exports for module-level test widgets.

Each widget lives in a focused file now; keep this module so existing imports
from ``auto_test3_app.widgets_modules`` continue to work.
"""

from .widgets_auto_burn import AotoBurn, AutoBurnWidget
from .widgets_electric_vise import ElectricTigerPliersWidget
from .widgets_fourth_axis import FourthAxisWidget
from .widgets_spindle_cooling import SpindleCoolingWidget
from .widgets_z_axis_probe import ZAxisProbeWidget

__all__ = [
    "AotoBurn",
    "AutoBurnWidget",
    "ElectricTigerPliersWidget",
    "FourthAxisWidget",
    "SpindleCoolingWidget",
    "ZAxisProbeWidget",
]
