"""日志着色：错误、警告和上报一眼可分。只看行首级别标记，不扫描全文。"""
from __future__ import annotations

from PySide6.QtGui import QColor, QSyntaxHighlighter, QTextCharFormat

from ui.qt_style import current_palette

# 行格式固定为 ``[时间] [级别] 内容``，级别只会出现在前 40 个字符里。
_HEAD_CHARS = 40


class LogHighlighter(QSyntaxHighlighter):
    def highlightBlock(self, text: str) -> None:
        head = text[:_HEAD_CHARS]
        palette = current_palette()
        if "[ERROR]" in head:
            color = palette.danger
        elif "[WARNING]" in head:
            color = palette.warning
        elif "[MONITOR]" in head or "[DEBUG]" in head:
            color = palette.muted_fg
        else:
            return
        fmt = QTextCharFormat()
        fmt.setForeground(QColor(color))
        self.setFormat(0, len(text), fmt)
