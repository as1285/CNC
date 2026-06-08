# G-code 真实样例库

用于控制台「Gcode」页测试，避免随机 G91 程序累计位移超出机床软限位。

## 推荐（公制、小行程）

| 文件 | 说明 | 约略行程 |
|------|------|----------|
| `grbl-wiki-circle-20mm.gcode` | Grbl Wiki 画圆（20mm） | X/Y ±10mm |
| `grbl-sim-test-mm.gcode` | grbl-sim 主轴测试（已改 G21） | X 0–30mm，Y 0–25mm |
| `small-rect-pocket-25mm.gcode` | 矩形走刀 | 25×20mm |
| `small-star-30mm.gcode` | 五角星轮廓 | 约 33×39mm |
| `pcb-circle-top-etch-mm.gcode` | PCB 圆环蚀刻（英制转 mm） | 约 34×29mm |

## 英制原文件（大行程机台或需 G20）

| 文件 | 来源 |
|------|------|
| `grbl-sim-test.nc` | [grbl/grbl-sim](https://github.com/grbl/grbl-sim) |
| `pcb-circle-top-etch.tap` | [seiyable/pcb-gcode-examples](https://github.com/seiyable/pcb-gcode-examples) |

## 更新样例

```powershell
py -3 utils/fetch_sample_gcode.py
```

会从 GitHub 拉取远程文件、生成 `pcb-circle-top-etch-mm.gcode` 与 `manifest.json`。
