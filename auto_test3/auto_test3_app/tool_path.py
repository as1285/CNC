"""
CNC G 代码刀路预览工具。

这个脚本是一个独立的小窗口程序，用 PySide6 + pyqtgraph.opengl 实现：

1. 选择 .nc / .ngc / .gcode / .tap / .txt 等 CNC G 代码文件。
2. 解析常见运动指令：
   - G0：快移路径，显示为绿色；
   - G1：直线切削/进给路径，显示为蓝色；
   - G2 / G3：圆弧路径，会被离散成多段短直线后显示为浅蓝色。
3. 在 3D 视图中预览完整刀路。
4. 点击“播放刀路”后，按 G 代码原始顺序逐步画出路径，模拟刀路生成过程。

注意：
- 这是可视化预览工具，不会向 CNC 设备发送任何指令。
- 当前解析器覆盖常见 G90/G91、G17/G18/G19、G0/G1/G2/G3；复杂宏、子程序、刀补等不做完整解释。
"""

from __future__ import annotations

import math
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import (QApplication, QCheckBox, QDialog, QFileDialog,
                               QHBoxLayout, QStatusBar, QVBoxLayout, QWidget)
from qfluentwidgets import (BodyLabel, ComboBox, PrimaryBorderPushButton)
from pyqtgraph.opengl import (
    GLAxisItem,
    GLGridItem,
    GLLinePlotItem,
    GLMeshItem,
    GLViewWidget,
    MeshData,
)

# 匹配一段 G 代码里的“字”（word）。
# 例如：
#   G1 X10.5 Y-2 F800
# 会被解析为：
#   ("G", "1"), ("X", "10.5"), ("Y", "-2"), ("F", "800")
# 这里只负责词法拆分，后面的 parse_gcode_file() 再解释这些字代表什么。
WORD_RE = re.compile(r"([a-zA-Z])\s*([+\-]?(?:\d+(?:\.\d*)?|\.\d+))")

# G 代码常见两类注释：
#   (comment) 这种括号注释
#   ; comment 这种分号到行尾注释
# 解析刀路前先把注释去掉，避免注释里的 X/Y/Z 被误认为坐标。
COMMENT_PAREN_RE = re.compile(r"\([^)]*\)")
COMMENT_SEMI_RE = re.compile(r";.*$")


class ColoredAxisItem(GLAxisItem):
    """GLAxisItem with custom X/Y/Z colors."""

    def updateLines(self):
        if self.lineplot is None:
            return

        x, y, z = self.size()
        pos = np.array(
            [
                [0, 0, 0, 0, 0, z],
                [0, 0, 0, 0, y, 0],
                [0, 0, 0, x, 0, 0],
            ],
            dtype=np.float32,
        ).reshape((-1, 3))

        color = np.array(
            [
                [0.55, 0.25, 0.95, 0.85],  # Z: purple
                [1.00, 0.55, 0.00, 0.85],  # Y: orange
                [0.55, 0.95, 0.55, 0.85],  # X: light green
            ],
            dtype=np.float32,
        )
        color = np.hstack((color, color)).reshape((-1, 4))

        self.lineplot.setData(pos=pos, color=color)
        self.update()


@dataclass
class ToolPathData:
    """
    解析后的刀路数据。

    rapid:
        仅保存 G0 快移的点序列，用绿色显示。

    line_feed:
        保存 G1 直线进给路径的点序列，用蓝色显示。

    arc_feed:
        保存 G2/G3 圆弧进给路径的点序列，用浅蓝色显示。

    moves:
        按 G 代码原始顺序保存所有运动段，每个元素是 ("rapid"/"line"/"arc", start, end)。
        播放动画时用它来保证“先快移、后切削、再快移……”的真实顺序。

    bounds:
        预览包围盒：(xmin, xmax, ymin, ymax, zmin, zmax)。
        用来自动把相机对准刀路中心。
    """

    # G0 快移路径点；每个点是 (X, Y, Z)
    rapid: list[tuple[float, float, float]] = field(default_factory=list)
    # G1 直线进给路径点
    line_feed: list[tuple[float, float, float]] = field(default_factory=list)
    # G2/G3 圆弧进给路径点；圆弧已经被离散为折线点
    arc_feed: list[tuple[float, float, float]] = field(default_factory=list)
    # 原始运动顺序，用于动画播放
    moves: list[
        tuple[str, tuple[float, float, float], tuple[float, float, float]]
    ] = field(default_factory=list)
    # 所有运动点的边界；没有刀路时为 None
    bounds: tuple[float, float, float, float, float, float] | None = None

    @property
    def point_count(self) -> int:
        """总点数，用于状态栏显示。"""
        return len(self.rapid) + len(self.line_feed) + len(self.arc_feed)


def _strip_comments(line: str) -> str:
    """删除一行 G 代码中的注释，并统一转成大写。"""
    # 删除 ( ... ) 括号注释
    line = COMMENT_PAREN_RE.sub("", line)
    # 删除 ; 之后的行尾注释
    line = COMMENT_SEMI_RE.sub("", line)
    # strip 去掉首尾空格，upper 让 g1/x10 这种小写也能识别
    return line.strip().upper()


def _arc_points(
    start: tuple[float, float, float],
    end: tuple[float, float, float],
    ijk: tuple[float, float, float],
    clockwise: bool,
    plane: str,
    segments: int = 24,
) -> list[tuple[float, float, float]]:
    """
    把 G2/G3 圆弧拆成若干个 3D 折线点。

    参数说明：
    - start / end：圆弧起点和终点，都是 (X, Y, Z)。
    - ijk：圆心相对起点的偏移量，对应 G 代码里的 I/J/K。
      例如 G17 平面中，圆心 = (start.X + I, start.Y + J)。
    - clockwise：True 表示 G2 顺时针，False 表示 G3 逆时针。
    - plane：
      G17 = XY 平面圆弧，Z 线性插补；
      G18 = XZ 平面圆弧，Y 线性插补；
      G19 = YZ 平面圆弧，X 线性插补。
    - segments：离散段数，值越大圆弧越平滑，但点更多。

    返回值：
    - 不包含 start，包含中间点与 end。
      因为调用方已经知道当前刀位 start，只需要把后续点追加进刀路即可。
    """
    # 起点坐标
    sx, sy, sz = start
    # 终点坐标
    ex, ey, ez = end
    # I/J/K 圆心偏移
    ci, cj, ck = ijk

    if plane == "G17":
        # G17：XY 平面圆弧，I/J 表示圆心相对起点的 X/Y 偏移。
        # Z 不参与圆弧半径计算，只按 t 在线性方向插补。
        cx, cy, cz = sx + ci, sy + cj, sz
        rs = math.hypot(sx - cx, sy - cy)
        re = math.hypot(ex - cx, ey - cy)
        if rs < 1e-9 or re < 1e-9:
            return [start, end]
        # 起点角度与终点角度，atan2 返回弧度。
        a0 = math.atan2(sy - cy, sx - cx)
        a1 = math.atan2(ey - cy, ex - cx)
        # 起终半径可能有微小误差，取平均值让绘图更稳定。
        r = (rs + re) * 0.5
    elif plane == "G18":
        # G18：XZ 平面圆弧，I/K 表示圆心相对起点的 X/Z 偏移。
        # 为了复用同一套角度计算，这里把 X/Z 当作二维平面的 x/y。
        cx, cz, cy = sx + ci, sz + ck, sy
        rs = math.hypot(sx - cx, sz - cz)
        re = math.hypot(ex - cx, ez - cz)
        if rs < 1e-9 or re < 1e-9:
            return [start, end]
        a0 = math.atan2(sz - cz, sx - cx)
        a1 = math.atan2(ez - cz, ex - cx)
        r = (rs + re) * 0.5
    else:  # G19
        # G19：YZ 平面圆弧，J/K 表示圆心相对起点的 Y/Z 偏移。
        cy, cz, cx = sy + cj, sz + ck, sx
        rs = math.hypot(sy - cy, sz - cz)
        re = math.hypot(ey - cy, ez - cz)
        if rs < 1e-9 or re < 1e-9:
            return [start, end]
        a0 = math.atan2(sz - cz, sy - cy)
        a1 = math.atan2(ez - cz, ey - cy)
        r = (rs + re) * 0.5

    # da 是从起点角度转到终点角度需要走过的角度。
    # G2/G3 的顺逆方向不同，所以要把 da 调整到正确方向。
    da = a1 - a0
    if clockwise:
        # 顺时针：角度应减小；如果 da 是正数，就减一圈。
        if da > 0:
            da -= 2 * math.pi
    else:
        # 逆时针：角度应增加；如果 da 是负数，就加一圈。
        if da < 0:
            da += 2 * math.pi

    pts: list[tuple[float, float, float]] = []
    for k in range(1, segments):
        # t 从 0 到 1，表示当前离散点在圆弧上的比例。
        t = k / segments
        ang = a0 + da * t
        if plane == "G17":
            # XY 圆弧点，Z 做线性插值。
            x = cx + r * math.cos(ang)
            y = cy + r * math.sin(ang)
            z = sz + (ez - sz) * t
        elif plane == "G18":
            # XZ 圆弧点，Y 做线性插值。
            x = cx + r * math.cos(ang)
            z = cz + r * math.sin(ang)
            y = sy + (ey - sy) * t
        else:
            # YZ 圆弧点，X 做线性插值。
            y = cy + r * math.cos(ang)
            z = cz + r * math.sin(ang)
            x = sx + (ex - sx) * t
        pts.append((x, y, z))
    # 最后必须追加真实终点，避免离散误差导致刀路末端不到位。
    pts.append(end)
    return pts


def parse_gcode_file(path: str | Path) -> ToolPathData:
    """
    解析 G 代码文件，提取 G0/G1/G2/G3 运动轨迹。

    解析策略：
    - 逐行读取文本。
    - 去掉注释后，用 WORD_RE 把 G/X/Y/Z/I/J/K/F 等字拆出来。
    - 维护一个“当前刀位 pos”和“目标刀位 target”。
    - 遇到 G0/G1/G2/G3 时记录当前运动模式。
    - 遇到坐标字 X/Y/Z 后，根据 G90/G91 计算目标位置。
    - 一行结束后，如果有运动，就调用 flush_move() 把运动点写入 ToolPathData。

    这个解析器是预览用途，不做完整 CNC 解释器能力：
    - 支持常见绝对/相对坐标、三种圆弧平面；
    - 不处理刀补、坐标系偏置、宏变量、子程序等高级语法。
    """
    path = Path(path)
    text = path.read_text(encoding="utf-8", errors="ignore")

    # G90 / G91 模态：默认按绝对坐标 G90。
    absolute = True
    # 圆弧平面模态：默认 G17，也就是 XY 平面。
    plane = "G17"
    # pos 是当前刀尖位置；未指定轴保持上一次值。
    pos = {"X": 0.0, "Y": 0.0, "Z": 0.0}
    # target 是本行解析出的目标位置，会在 flush_move() 后变成新的 pos。
    target = dict(pos)

    # 分开保存快移、直线进给和圆弧进给，便于用不同颜色绘制。
    rapid_segments: list[tuple[float, float, float]] = []
    line_feed_segments: list[tuple[float, float, float]] = []
    arc_feed_segments: list[tuple[float, float, float]] = []
    # 保存原始顺序，用于“播放刀路”功能。
    ordered_moves: list[
        tuple[str, tuple[float, float, float], tuple[float, float, float]]
    ] = []

    # 下面三个变量记录当前行/当前模态下是否有待提交的运动。
    pending_rapid = False
    pending_feed = False
    pending_arc: tuple[bool, dict[str, float]] | None = None

    def flush_move(is_rapid: bool, is_feed: bool):
        """
        把当前 start -> target 的运动写入点列表。

        这个内部函数会：
        - 判断是直线还是圆弧；
        - 直线直接追加终点；
        - 圆弧先调用 _arc_points() 离散成折线，再逐点追加；
        - 最后把 pos 更新为 target，并清理 pending 状态。
        """
        nonlocal pos, pending_rapid, pending_feed, pending_arc
        start = (pos["X"], pos["Y"], pos["Z"])
        end = (target["X"], target["Y"], target["Z"])

        if pending_arc is not None:
            # pending_arc = (是否顺时针, 当前行里的 I/J/K 等参数)
            cw, params = pending_arc
            ijk = (
                params.get("I", 0.0),
                params.get("J", 0.0),
                params.get("K", 0.0),
            )
            # 圆弧需要转成一串折线点，GLLinePlotItem 才能画出来。
            arc_pts = _arc_points(start, end, ijk, cw, plane)
            seg = arc_feed_segments if is_feed else rapid_segments
            kind = "arc" if is_feed else "rapid"
            prev = start
            for p in arc_pts:
                seg.extend((prev, p))
                ordered_moves.append((kind, prev, p))
                prev = p
            # 提交后，终点变成新的当前位置。
            pos = dict(target)
            pending_arc = None
            pending_rapid = False
            pending_feed = False
            return

        if start != end:
            # 普通直线：按独立两点线段保存，避免 line_strip 跨段串线。
            seg = rapid_segments if is_rapid else line_feed_segments
            seg.extend((start, end))
            ordered_moves.append(("rapid" if is_rapid else "line", start, end))
        pos = dict(target)
        pending_rapid = False
        pending_feed = False

    for raw_line in text.splitlines():
        # 先去注释、转大写；空行直接跳过。
        line = _strip_comments(raw_line)
        if not line:
            continue

        # words 保存本行的坐标/参数字，例如 {"X": 10.0, "F": 800.0}。
        words: dict[str, float] = {}
        # 同一行可能有多个 G 字，例如 G90 G1 X10。
        g_codes: list[int] = []
        # 当前脚本没有使用 M 码，但保留解析结果，方便后续扩展。
        m_codes: list[int] = []

        for m in WORD_RE.finditer(line):
            letter = m.group(1).upper()
            try:
                val = float(m.group(2))
            except ValueError:
                continue
            if letter in ("X", "Y", "Z", "I", "J", "K", "R", "F"):
                words[letter] = val
            elif letter == "G":
                g_codes.append(int(val))
            elif letter == "M":
                m_codes.append(int(val))

        for g in g_codes:
            if g == 90:
                # G90：后续 X/Y/Z 坐标按绝对坐标解释。
                absolute = True
            elif g == 91:
                # G91：后续 X/Y/Z 坐标按相对当前位置增量解释。
                absolute = False
            elif g in (17, 18, 19):
                # G17/G18/G19：选择圆弧所在平面。
                plane = f"G{g}"
            elif g in (0, 1, 2, 3):
                # 如果上一段运动还没提交，先提交，避免模式切换导致丢路径。
                if pending_rapid or pending_feed or pending_arc:
                    flush_move(pending_rapid, pending_feed)
                pending_arc = None
                if g == 0:
                    # G0 快移
                    pending_rapid = True
                    pending_feed = False
                elif g == 1:
                    # G1 直线进给
                    pending_feed = True
                    pending_rapid = False
                elif g in (2, 3):
                    # G2/G3 圆弧：True 表示 G2 顺时针，False 表示 G3 逆时针。
                    pending_feed = True
                    pending_rapid = False
                    pending_arc = (g == 2, dict(words))

        for axis in ("X", "Y", "Z"):
            if axis not in words:
                continue
            if absolute:
                # 绝对坐标：X10 表示目标 X=10。
                target[axis] = words[axis]
            else:
                # 相对坐标：X10 表示从当前位置 X 增加 10。
                target[axis] = pos[axis] + words[axis]

        if pending_rapid or pending_feed or pending_arc:
            # 只要本行有坐标变化，或本身是圆弧运动，就提交当前运动。
            if any(axis in words for axis in ("X", "Y", "Z")) or pending_arc:
                flush_move(pending_rapid, pending_feed)

    # 文件结束时，如果还有未提交的运动，最后提交一次。
    if pending_rapid or pending_feed or pending_arc:
        flush_move(pending_rapid, pending_feed)

    # 计算所有路径点的包围盒，用于自动缩放/居中视图。
    bounds = None
    all_pts = rapid_segments + line_feed_segments + arc_feed_segments
    if all_pts:
        xs = [p[0] for p in all_pts]
        ys = [p[1] for p in all_pts]
        zs = [p[2] for p in all_pts]
        bounds = (min(xs), max(xs), min(ys), max(ys), min(zs), max(zs))

    return ToolPathData(
        rapid=rapid_segments,
        line_feed=line_feed_segments,
        arc_feed=arc_feed_segments,
        moves=ordered_moves,
        bounds=bounds,
    )


def segments_to_gl_lines(
    segments: list[tuple[float, float, float]],
) -> np.ndarray | None:
    """
    将 Python 点列表转换为 GLLinePlotItem 需要的 Nx3 numpy 数组。

    GLLinePlotItem 的 pos 参数需要形如：
        [[x0, y0, z0],
         [x1, y1, z1],
         ...]

    如果没有点，返回 None，让调用方不要创建线条对象。
    """
    if not segments:
        return None
    return np.array(segments, dtype=float)


def _point_close(
    a: tuple[float, float, float], b: tuple[float, float, float], eps: float = 1e-6
) -> bool:
    return (
        abs(a[0] - b[0]) <= eps
        and abs(a[1] - b[1]) <= eps
        and abs(a[2] - b[2]) <= eps
    )


def _turn_angle_degrees(
    a: tuple[float, float, float],
    b: tuple[float, float, float],
    c: tuple[float, float, float],
) -> float:
    v1 = np.array([b[0] - a[0], b[1] - a[1], b[2] - a[2]], dtype=float)
    v2 = np.array([c[0] - b[0], c[1] - b[1], c[2] - b[2]], dtype=float)
    n1 = float(np.linalg.norm(v1))
    n2 = float(np.linalg.norm(v2))
    if n1 < 1e-9 or n2 < 1e-9:
        return 0.0
    cos_v = float(np.clip(np.dot(v1, v2) / (n1 * n2), -1.0, 1.0))
    return math.degrees(math.acos(cos_v))


def _rebuild_toolpath_from_moves(
    moves: list[tuple[str, tuple[float, float, float], tuple[float, float, float]]],
    bounds: tuple[float, float, float, float, float, float] | None,
) -> ToolPathData:
    rapid_segments: list[tuple[float, float, float]] = []
    line_feed_segments: list[tuple[float, float, float]] = []
    arc_feed_segments: list[tuple[float, float, float]] = []

    for kind, start, end in moves:
        if kind == "rapid":
            rapid_segments.extend((start, end))
        elif kind == "arc":
            arc_feed_segments.extend((start, end))
        else:
            line_feed_segments.extend((start, end))

    return ToolPathData(
        rapid=rapid_segments,
        line_feed=line_feed_segments,
        arc_feed=arc_feed_segments,
        moves=moves,
        bounds=bounds,
    )


def fit_g1_arcs(data: ToolPathData) -> ToolPathData:
    """
    将连续 G1 小线段中“持续小角度转向”的部分标成拟合圆弧。

    这不是修改 G-code，只是为了预览：CAM 已把圆弧打散成很多 G1 时，
    用相邻线段夹角判断哪些线段更像平滑曲线。
    """
    moves = list(data.moves)
    if not moves:
        return data

    arc_line_indices: set[int] = set()
    current_run: list[int] = []

    def flush_run():
        if len(current_run) < 4:
            current_run.clear()
            return

        turn_ok: list[bool] = []
        for i in range(1, len(current_run)):
            _kind0, a, b = moves[current_run[i - 1]]
            _kind1, _b2, c = moves[current_run[i]]
            angle = _turn_angle_degrees(a, b, c)
            turn_ok.append(2.0 <= angle <= 35.0)

        start = 0
        while start < len(turn_ok):
            if not turn_ok[start]:
                start += 1
                continue
            end = start
            while end < len(turn_ok) and turn_ok[end]:
                end += 1
            if end - start >= 3:
                for move_pos in range(start, end + 1):
                    arc_line_indices.add(current_run[move_pos])
            start = end

        current_run.clear()

    for index, move in enumerate(moves):
        kind, start, _end = move
        if kind != "line":
            flush_run()
            continue
        if current_run:
            _prev_kind, _prev_start, prev_end = moves[current_run[-1]]
            if not _point_close(prev_end, start):
                flush_run()
        current_run.append(index)
    flush_run()

    if not arc_line_indices:
        return data

    fitted_moves = [
        ("arc" if index in arc_line_indices else kind, start, end)
        for index, (kind, start, end) in enumerate(moves)
    ]
    return _rebuild_toolpath_from_moves(fitted_moves, data.bounds)


def build_surface_mesh_from_feed(data: ToolPathData) -> MeshData | None:
    """
    用进给线段生成一个半透明扫掠面。

    这不是严格 CAM 曲面重建，而是按刀路线段生成窄带三角面，
    用于快速观察 G1 打散曲线或曲面加工区域的整体“面”效果。
    """
    feed_moves = [move for move in data.moves if move[0] != "rapid"]
    if not feed_moves:
        return None

    if data.bounds is not None:
        xmin, xmax, ymin, ymax, _zmin, _zmax = data.bounds
        span_xy = max(xmax - xmin, ymax - ymin, 1.0)
        ribbon_width = max(0.08, span_xy * 0.003)
    else:
        ribbon_width = 0.2

    max_segments = 12000
    step = max(1, len(feed_moves) // max_segments)
    vertexes: list[tuple[float, float, float]] = []
    faces: list[tuple[int, int, int]] = []

    for _kind, start, end in feed_moves[::step]:
        sx, sy, sz = start
        ex, ey, ez = end
        dx = ex - sx
        dy = ey - sy
        length = math.hypot(dx, dy)
        if length < 1e-9:
            continue

        nx = -dy / length * ribbon_width
        ny = dx / length * ribbon_width
        base = len(vertexes)
        vertexes.extend(
            (
                (sx + nx, sy + ny, sz),
                (sx - nx, sy - ny, sz),
                (ex + nx, ey + ny, ez),
                (ex - nx, ey - ny, ez),
            )
        )
        faces.extend(((base, base + 1, base + 2), (base + 1, base + 3, base + 2)))

    if not faces:
        return None
    return MeshData(vertexes=np.array(vertexes, dtype=float), faces=np.array(faces, dtype=np.uint32))


class ToolPathViewerWindow(QDialog):
    """主窗口：负责文件选择、刀路显示、相机控制与动画播放。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setModal(False)
        self.setWindowTitle("CNc刀路预览")
        self.resize(1000, 720)
        self.setStyleSheet("ToolPathViewerWindow { background: white; }")

        # 当前加载的刀路数据；未选择文件前为 None。
        self._path_data: ToolPathData | None = None
        self._raw_path_data: ToolPathData | None = None
        self._current_path: str | None = None
        # 快移线条对象（绿色）；重新加载/播放时会先移除再重建。
        self._rapid_item: GLLinePlotItem | None = None
        # G1 直线进给线条对象（蓝色）；重新加载/播放时会先移除再重建。
        self._line_feed_item: GLLinePlotItem | None = None
        # G2/G3 圆弧进给线条对象（浅蓝色）；重新加载/播放时会先移除再重建。
        self._arc_feed_item: GLLinePlotItem | None = None
        # 曲面拟合预览：由进给线段扫掠出的半透明网格面。
        self._surface_item: GLMeshItem | None = None
        # 播放动画用定时器：每 35 ms 追加一批点，让刀路逐步出现。
        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(35)
        self._anim_timer.timeout.connect(self._animate_next_step)
        # 动画当前播放到 moves 的第几个点。
        self._anim_index = 0
        # 动画播放过程中已显示的快移点。
        self._anim_rapid: list[tuple[float, float, float]] = []
        # 动画播放过程中已显示的直线进给点。
        self._anim_line_feed: list[tuple[float, float, float]] = []
        # 动画播放过程中已显示的圆弧进给点。
        self._anim_arc_feed: list[tuple[float, float, float]] = []
        # 简化刀具模型：播放时跟随当前刀位，并用侧边标记显示旋转。
        self._tool_item: GLMeshItem | None = None
        self._tool_marker_item: GLLinePlotItem | None = None
        self._tool_angle = 0.0
        self._tool_radius = 1.0
        self._tool_length = 10.0
        self._play_speed = 0.5

        # QDialog 直接使用主布局承载内容。
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)

        # 顶部工具栏：选择文件、重置视角、播放/停止动画、显示当前文件名。
        bar = QHBoxLayout()
        self.btn_open = PrimaryBorderPushButton("选择 G 代码文件…")
        self.btn_open.clicked.connect(self.open_gcode_file)
        self.btn_reset_view = PrimaryBorderPushButton("重置视角")
        self.btn_reset_view.clicked.connect(self.reset_camera)
        self.btn_play = PrimaryBorderPushButton("播放刀路")
        self.btn_play.clicked.connect(self.play_toolpath)
        self.btn_play.setEnabled(False)
        self.btn_stop = PrimaryBorderPushButton("停止播放")
        self.btn_stop.clicked.connect(self.stop_toolpath_animation)
        self.btn_stop.setEnabled(False)
        self.speed_combo = ComboBox()
        self.speed_combo.addItems(["0.25x", "0.5x", "1x", "2x", "4x", "8x"])
        self.speed_combo.setCurrentText("1x")
        self.speed_combo.currentTextChanged.connect(self.on_play_speed_changed)
        self.chk_fit_arcs = QCheckBox("圆弧拟合")
        self.chk_fit_arcs.setToolTip("将连续 G1 小折线中方向平滑变化的部分按圆弧颜色显示")
        self.chk_fit_arcs.toggled.connect(self.on_arc_fit_toggled)
        self.chk_fit_surface = QCheckBox("曲面拟合")
        self.chk_fit_surface.setToolTip("按进给刀路线段生成半透明扫掠面，辅助观察曲面加工区域")
        self.chk_fit_surface.toggled.connect(self.on_surface_fit_toggled)
        self.lbl_file = BodyLabel("未加载文件")
        # 文件名允许鼠标选中复制，方便确认当前加载的是哪个文件。
        self.lbl_file.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        bar.addWidget(self.btn_open)
        bar.addWidget(self.btn_reset_view)
        bar.addWidget(self.btn_play)
        bar.addWidget(self.btn_stop)
        bar.addWidget(BodyLabel("播放速度:"))
        bar.addWidget(self.speed_combo)
        bar.addWidget(self.chk_fit_arcs)
        bar.addWidget(self.chk_fit_surface)
        bar.addWidget(self.lbl_file, 1)
        layout.addLayout(bar)

        hint = BodyLabel(
            "蓝色：直线切削 (G1)　浅蓝色：圆弧 (G2/G3)　绿色：快移 (G0)　"
            "支持圆弧/曲面拟合；拖拽旋转，滚轮缩放。"
        )
        hint.setStyleSheet("color: #666;")
        layout.addWidget(hint)

        # OpenGL 3D 视图。pyqtgraph.opengl 内部使用 OpenGL 渲染线条、网格、坐标轴。
        self.view = GLViewWidget()
        # 白色背景更接近 CAD/CAM 预览风格。
        self.view.setBackgroundColor("w")
        # 初始相机距离；加载文件后会根据刀路边界重新调整。
        self.view.setCameraPosition(distance=100)
        layout.addWidget(self.view, 1)

        # 参考网格，帮助判断 XY 平面上的相对位置。
        self._grid = GLGridItem()
        # 白底下用半透明浅灰，避免网格太抢眼。
        self._grid.setColor((180, 180, 180, 120))
        # 网格默认尺寸较小，这里放大 10 倍。
        self._grid.scale(10, 10, 1)
        self.view.addItem(self._grid)

        # 坐标轴，默认显示 X/Y/Z 方向参考。
        self._axis = ColoredAxisItem()
        self._axis.setSize(250, 250, 130)
        self.view.addItem(self._axis)

        self._build_tool_model()

        # 底部状态栏，用于显示解析结果、播放进度和错误信息。
        self._status_bar = QStatusBar()
        layout.addWidget(self._status_bar)
        self.statusBar().showMessage("请选择 G 代码文件进行预览")

    def statusBar(self):
        return self._status_bar

    def on_play_speed_changed(self, text: str):
        try:
            # 当前 1x 观感偏快，整体按半速作为基准。
            self._play_speed = float(text.rstrip("x")) * 0.5
        except ValueError:
            self._play_speed = 0.5

    def open_gcode_file(self):
        """弹出文件选择框，读取并解析用户选择的 G 代码文件。"""
        path, _ = QFileDialog.getOpenFileName(
            self,
            "选择 G 代码文件",
            str(Path.cwd()),
            "G 代码 (*.nc *.ngc *.gcode *.tap *.txt);;所有文件 (*.*)",
        )
        if not path:
            return
        try:
            # 解析可能因为文件编码、格式异常等失败，所以用 try 捕获并显示到状态栏。
            data = parse_gcode_file(path)
        except Exception as exc:
            self.statusBar().showMessage(f"解析失败: {exc}")
            return
        if data.point_count == 0:
            self.statusBar().showMessage("文件中未解析到有效刀路 (G0/G1/G2/G3)")
            return
        self._raw_path_data = data
        self._current_path = path
        self.load_toolpath(path, self._display_data_for_current_options())

    def _display_data_for_current_options(self) -> ToolPathData:
        if self._raw_path_data is None:
            return ToolPathData()
        if self.chk_fit_arcs.isChecked():
            return fit_g1_arcs(self._raw_path_data)
        return self._raw_path_data

    def on_arc_fit_toggled(self, _checked: bool):
        if self._raw_path_data is None or self._current_path is None:
            return
        self.load_toolpath(self._current_path, self._display_data_for_current_options())

    def on_surface_fit_toggled(self, _checked: bool):
        self._update_surface_fit()

    def _build_tool_model(self):
        """Create a simple cutter body plus an off-center marker for spin feedback."""
        mesh = MeshData.cylinder(
            rows=24,
            cols=32,
            radius=[self._tool_radius, self._tool_radius * 0.75],
            length=self._tool_length,
        )
        self._tool_item = GLMeshItem(
            meshdata=mesh,
            smooth=True,
            color=(0.62, 0.62, 0.66, 0.9),
            shader="shaded",
            drawEdges=False,
        )
        self.view.addItem(self._tool_item)

        self._tool_marker_item = GLLinePlotItem(
            pos=np.empty((0, 3)),
            color=(1.0, 1.0, 1.0, 1.0),
            width=3.0,
            antialias=True,
            mode="lines",
        )
        self.view.addItem(self._tool_marker_item)
        self._set_tool_visible(False)

    def _set_tool_visible(self, visible: bool):
        if self._tool_item is not None:
            self._tool_item.setVisible(visible)
        if self._tool_marker_item is not None:
            self._tool_marker_item.setVisible(visible)

    def _update_tool_model(self, point: tuple[float, float, float]):
        """Move the cutter to point and rotate its side marker around Z."""
        if self._tool_item is None or self._tool_marker_item is None:
            return
        x, y, z = point
        self._tool_item.resetTransform()
        self._tool_item.translate(x, y, z)

        angle = math.radians(self._tool_angle)
        dx = self._tool_radius * math.cos(angle)
        dy = self._tool_radius * math.sin(angle)
        marker = np.array(
            [
                [x + dx, y + dy, z + 0.8],
                [x + dx, y + dy, z + self._tool_length - 0.8],
            ],
            dtype=float,
        )
        self._tool_marker_item.setData(pos=marker)

    def load_toolpath(self, path: str, data: ToolPathData):
        """
        把解析出的 ToolPathData 加载到 3D 视图。

        这里会：
        - 停止正在播放的动画；
        - 移除旧线条；
        - 显示完整新刀路；
        - 调整相机到刀路中心；
        - 更新按钮和状态栏。
        """
        self.stop_toolpath_animation(show_full=False)
        self._path_data = data
        self.lbl_file.setText(Path(path).name)

        self._clear_toolpath_items()
        self._clear_surface_item()
        self._show_full_toolpath(data)
        self._update_surface_fit()
        self.fit_camera_to_bounds(data.bounds)
        self.btn_play.setEnabled(bool(data.moves))
        self.btn_stop.setEnabled(False)
        n_r = len(data.rapid) // 2
        n_l = len(data.line_feed) // 2
        n_a = len(data.arc_feed) // 2
        self.statusBar().showMessage(
            f"已加载: {Path(path).name}　快移段 {n_r}　直线段 {n_l}　圆弧点 {n_a}　顶点 {data.point_count}"
        )

    def _clear_toolpath_items(self):
        """从 3D 视图移除当前刀路线条。"""
        if self._rapid_item is not None:
            self.view.removeItem(self._rapid_item)
            self._rapid_item = None
        if self._line_feed_item is not None:
            self.view.removeItem(self._line_feed_item)
            self._line_feed_item = None
        if self._arc_feed_item is not None:
            self.view.removeItem(self._arc_feed_item)
            self._arc_feed_item = None

    def _clear_surface_item(self):
        if self._surface_item is not None:
            self.view.removeItem(self._surface_item)
            self._surface_item = None

    def _update_surface_fit(self):
        self._clear_surface_item()
        if not self.chk_fit_surface.isChecked() or self._path_data is None:
            return
        mesh = build_surface_mesh_from_feed(self._path_data)
        if mesh is None:
            self.statusBar().showMessage("当前刀路没有可用于曲面拟合的进给线段")
            return
        self._surface_item = GLMeshItem(
            meshdata=mesh,
            smooth=False,
            color=(0.35, 0.85, 1.0, 0.24),
            shader="shaded",
            drawEdges=False,
            glOptions="translucent",
        )
        self.view.addItem(self._surface_item)

    def _show_full_toolpath(self, data: ToolPathData):
        """一次性显示完整刀路，不做动画。"""
        # 绿色快移线：G0。
        rapid_pos = segments_to_gl_lines(data.rapid)
        if rapid_pos is not None and len(rapid_pos) >= 2:
            self._rapid_item = GLLinePlotItem(
                pos=rapid_pos,
                color=(0.1, 0.8, 0.25, 1.0),
                width=1.5,
                antialias=True,
                mode="lines",
            )
            self.view.addItem(self._rapid_item)

        # 蓝色直线进给线：G1。
        line_feed_pos = segments_to_gl_lines(data.line_feed)
        if line_feed_pos is not None and len(line_feed_pos) >= 2:
            self._line_feed_item = GLLinePlotItem(
                pos=line_feed_pos,
                color=(0.05, 0.35, 1.0, 1.0),
                width=2.0,
                antialias=True,
                mode="lines",
            )
            self.view.addItem(self._line_feed_item)

        # 浅蓝色圆弧线：G2/G3。
        arc_feed_pos = segments_to_gl_lines(data.arc_feed)
        if arc_feed_pos is not None and len(arc_feed_pos) >= 2:
            self._arc_feed_item = GLLinePlotItem(
                pos=arc_feed_pos,
                color=(0.25, 0.75, 1.0, 1.0),
                width=2.0,
                antialias=True,
                mode="lines",
            )
            self.view.addItem(self._arc_feed_item)

    def play_toolpath(self):
        """按原始 G 代码顺序逐步绘制刀路，模拟加工轨迹生成。"""
        if not self._path_data or not self._path_data.moves:
            self.statusBar().showMessage("请先加载包含有效刀路的 G 代码文件")
            return
        # 如果用户重复点击播放，先清掉上一次动画状态。
        self.stop_toolpath_animation(show_full=False)
        self._clear_toolpath_items()
        self._anim_index = 0
        self._anim_rapid = []
        self._anim_line_feed = []
        self._anim_arc_feed = []
        # 动画开始时先创建空线条，后续 _animate_next_step() 里不断 setData 更新。
        self._rapid_item = GLLinePlotItem(
            pos=np.empty((0, 3)),
            color=(0.1, 0.8, 0.25, 1.0),
            width=1.5,
            antialias=True,
            mode="lines",
        )
        self._line_feed_item = GLLinePlotItem(
            pos=np.empty((0, 3)),
            color=(0.05, 0.35, 1.0, 1.0),
            width=2.0,
            antialias=True,
            mode="lines",
        )
        self._arc_feed_item = GLLinePlotItem(
            pos=np.empty((0, 3)),
            color=(0.25, 0.75, 1.0, 1.0),
            width=2.0,
            antialias=True,
            mode="lines",
        )
        self.view.addItem(self._rapid_item)
        self.view.addItem(self._line_feed_item)
        self.view.addItem(self._arc_feed_item)
        self._tool_angle = 0.0
        if self._path_data.moves:
            self._update_tool_model(self._path_data.moves[0][1])
        self._set_tool_visible(True)
        # 播放时禁用播放按钮，启用停止按钮。
        self.btn_play.setEnabled(False)
        self.btn_stop.setEnabled(True)
        self.statusBar().showMessage("正在播放刀路...")
        self._anim_timer.start()

    def stop_toolpath_animation(self, show_full: bool = True):
        """停止动画；可选恢复完整刀路显示。"""
        if self._anim_timer.isActive():
            self._anim_timer.stop()
        self._set_tool_visible(False)
        self.btn_stop.setEnabled(False)
        if self._path_data and self._path_data.moves:
            self.btn_play.setEnabled(True)
            if show_full:
                # 停止后恢复完整刀路，方便用户继续观察。
                self._clear_toolpath_items()
                self._show_full_toolpath(self._path_data)
                self.statusBar().showMessage("已停止播放，显示完整刀路")

    def _animate_next_step(self):
        """定时器回调：每次追加一小段刀路。"""
        if not self._path_data:
            self.stop_toolpath_animation(show_full=False)
            return
        moves = self._path_data.moves
        if self._anim_index >= len(moves):
            # 已播放到最后一个点，停止定时器并恢复按钮。
            self._anim_timer.stop()
            self.btn_play.setEnabled(True)
            self.btn_stop.setEnabled(False)
            self.statusBar().showMessage("刀路播放完成")
            return

        # 每帧追加一批点，而不是只追加 1 个点。
        # 这样大文件不会播放得过慢，小文件也至少每帧走 1 点。
        base_batch = max(1, len(moves) // 600)
        batch = max(1, int(base_batch * self._play_speed))
        last_end = None
        for _ in range(batch):
            if self._anim_index >= len(moves):
                break
            kind, start, end = moves[self._anim_index]
            # 根据运动类型分别追加到快移/直线/圆弧点列表，保持颜色区分。
            if kind == "rapid":
                self._anim_rapid.extend((start, end))
            elif kind == "arc":
                self._anim_arc_feed.extend((start, end))
            else:
                self._anim_line_feed.extend((start, end))
            last_end = end
            self._anim_index += 1

        if last_end is not None:
            self._tool_angle = (self._tool_angle + 28.0 * batch) % 360.0
            self._update_tool_model(last_end)

        # 更新绿色快移线。
        rapid_pos = segments_to_gl_lines(self._anim_rapid)
        if rapid_pos is not None and self._rapid_item is not None:
            self._rapid_item.setData(pos=rapid_pos)

        # 更新蓝色直线进给线。
        line_feed_pos = segments_to_gl_lines(self._anim_line_feed)
        if line_feed_pos is not None and self._line_feed_item is not None:
            self._line_feed_item.setData(pos=line_feed_pos)

        # 更新浅蓝色圆弧线。
        arc_feed_pos = segments_to_gl_lines(self._anim_arc_feed)
        if arc_feed_pos is not None and self._arc_feed_item is not None:
            self._arc_feed_item.setData(pos=arc_feed_pos)

        self.statusBar().showMessage(
            f"正在播放刀路: {self._anim_index}/{len(moves)}"
        )

    def fit_camera_to_bounds(
        self, bounds: tuple[float, float, float, float, float, float] | None
    ):
        """根据刀路包围盒自动居中并设置合适的相机距离。"""
        if bounds is None:
            self.reset_camera()
            return
        xmin, xmax, ymin, ymax, zmin, zmax = bounds
        # 包围盒中心点作为相机旋转中心。
        cx = (xmin + xmax) * 0.5
        cy = (ymin + ymax) * 0.5
        cz = (zmin + zmax) * 0.5
        # 取 X/Y/Z 最大跨度作为整体尺寸，再乘系数得到观察距离。
        span = max(xmax - xmin, ymax - ymin, zmax - zmin, 1.0)
        dist = span * 1.8
        try:
            # pyqtgraph 的 GLViewWidget 在不同版本中 center 类型兼容性略有差异。
            from pyqtgraph import Vector

            self.view.opts["center"] = Vector(cx, cy, cz)
        except Exception:
            # 如果 Vector 不可用，则退回 tuple。
            self.view.opts["center"] = (cx, cy, cz)
        self.view.setCameraPosition(distance=dist, elevation=25, azimuth=45)

    def reset_camera(self):
        """重置视角：有刀路则重新适配刀路范围，否则回到默认视角。"""
        if self._path_data and self._path_data.bounds:
            self.fit_camera_to_bounds(self._path_data.bounds)
        else:
            self.view.setCameraPosition(distance=100, elevation=30, azimuth=45)
            self.view.opts["center"] = (0, 0, 0)


# def main():
#     """程序入口：创建 QApplication 和主窗口。"""
#     app = QApplication(sys.argv)
#     win = ToolPathViewerWindow()
#     win.show()
#     sys.exit(app.exec())


# if __name__ == "__main__":
#     main()
