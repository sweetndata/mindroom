"""deliverables/src/*.html -> deliverables/*.pdf (크롬 헤드리스 인쇄).

    python deliverables/src/build_pdf.py [이름 ...] [--png DIR]

--png 를 주면 페이지별 미리보기 PNG 도 만든다(검수용).
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parent
OUT = SRC.parent
CHROME_CANDIDATES = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
]


def chrome() -> str:
    for c in CHROME_CANDIDATES:
        if Path(c).exists():
            return c
    found = shutil.which("chrome") or shutil.which("msedge")
    if not found:
        raise SystemExit("크롬/엣지를 찾지 못했습니다")
    return found


def build(name: str, png_dir: Path | None) -> Path:
    html = SRC / f"{name}.html"
    pdf = OUT / f"{name}.pdf"
    url = html.resolve().as_uri()
    subprocess.run([chrome(), "--headless=new", "--disable-gpu", "--no-pdf-header-footer",
                    f"--print-to-pdf={pdf}", "--virtual-time-budget=4000", url],
                   check=True, capture_output=True)
    if png_dir:
        from PIL import Image

        png_dir.mkdir(parents=True, exist_ok=True)
        n = html.read_text(encoding="utf-8").count('<section class="page')
        W, H, M = 1123, 794, 30.2          # 297x210 mm @96dpi, 화면 여백 8 mm
        shot = png_dir / f"{name}_all.png"
        subprocess.run([chrome(), "--headless=new", "--disable-gpu", "--hide-scrollbars",
                        f"--window-size=1250,{int(M + n * (H + M)) + 10}", f"--screenshot={shot}",
                        "--virtual-time-budget=4000", url], check=True, capture_output=True)
        im = Image.open(shot)
        x0 = (im.size[0] - W) // 2
        for i in range(n):
            y = int(M + i * (H + M))
            im.crop((x0, y, x0 + W, y + H)).save(png_dir / f"{name}_{i + 1:02d}.png")
    return pdf


if __name__ == "__main__":
    args = sys.argv[1:]
    png = None
    if "--png" in args:
        i = args.index("--png")
        png = Path(args[i + 1])
        del args[i:i + 2]
    for nm in args or [p.stem for p in SRC.glob("*.html")]:
        print(build(nm, png))
