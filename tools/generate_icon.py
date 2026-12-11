from __future__ import annotations

import sys
from pathlib import Path

RAPIDPY_ROOT = Path(__file__).resolve().parents[2]
if str(RAPIDPY_ROOT) not in sys.path:
    sys.path.insert(0, str(RAPIDPY_ROOT))

from rapidpy_common.app_icon import TileStyle, generate_icon_files, generate_icns, run_icon_cli

TILE = TileStyle(start_color="#0D3B2E", end_color="#062018")
FILL_RATIO = 0.79
SMALL_FILL_RATIO = 0.84


def draw_icon(glyph_png: Path, output_png: Path, output_ico: Path) -> None:
    generate_icon_files(
        output_png=output_png,
        output_ico=output_ico,
        tile=TILE,
        glyph_path=glyph_png,
        fill_ratio=FILL_RATIO,
        small_fill_ratio=SMALL_FILL_RATIO,
    )


def main() -> int:
    root = Path(__file__).resolve().parent.parent
    return run_icon_cli(
        output_png=root / "assets" / "adwin_icon.png",
        output_ico=root / "assets" / "adwin_icon.ico",
        output_icns=root / "assets" / "adwin_icon.icns",
        iconset_name="adwin_comms",
        tile=TILE,
        glyph_path=root / "assets" / "adwin_icon_glyph.png",
        fill_ratio=FILL_RATIO,
        small_fill_ratio=SMALL_FILL_RATIO,
    )


if __name__ == "__main__":
    raise SystemExit(main())
