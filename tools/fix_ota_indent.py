from pathlib import Path
import re

p = Path(__file__).resolve().parents[1] / "ui" / "modules" / "ota_upgrade.py"
lines = p.read_text(encoding="utf-8").splitlines(True)
out = lines[:321]
for line in lines[321:]:
    out.append(line[4:] if line.startswith("        ") else line)
text = "".join(out)
text = re.sub(
    r'QFileDialog\.getOpenFileName\([^\)]+\)\[0\]\([^\)]+\)',
    'QFileDialog.getOpenFileName(self.parent, "选择固件文件", "", "BIN files (*.bin);;All files (*.*)")[0]',
    text,
    count=1,
)
p.write_text(text, encoding="utf-8")
print("fixed")
