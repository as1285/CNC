"""用到 Excel 时才加载 openpyxl，并且不让它顺带导入 numpy。

openpyxl 发现装了 numpy 就会整个导入，慢电脑上要好几秒，会卡住界面。
本工具不往表格里写 numpy 数据，打包版也本来就不带 numpy，所以跳过它。
"""
from __future__ import annotations

import sys


def load_openpyxl():
    """返回 openpyxl 模块；导入期间临时屏蔽 numpy，之后别处仍可正常导入。"""
    if "openpyxl" in sys.modules or "numpy" in sys.modules:
        import openpyxl
    else:
        sys.modules["numpy"] = None  # type: ignore[assignment]
        try:
            import openpyxl
        finally:
            if sys.modules.get("numpy", 0) is None:
                del sys.modules["numpy"]
    import openpyxl.styles
    import openpyxl.utils

    return openpyxl
