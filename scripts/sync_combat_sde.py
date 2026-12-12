"""Build and verify the Web Console's Chinese SDE index before packaging."""

from __future__ import annotations

import argparse
from pathlib import Path

from app.combat_analysis.sde import SDELocalization, sync_sde, validate_sde

SDE_URL = "https://developers.eveonline.com/static-data/eve-online-static-data-latest-jsonl.zip"


def check_combat_index(path: Path) -> str:
    """Reject an empty export or an export that lost its Chinese translations."""
    validate_sde(path)
    index = SDELocalization(path)
    try:
        hull = index.type_info(587)
        system = index.solar_system_info(30000142)
        build = index.build_number
        if not hull or hull[5] != 6 or not system or not build or not build.isdecimal():
            raise RuntimeError("Missing SDE build, ship category or solar system")
        for name in (hull[0], system.name):
            if not any("\u4e00" <= char <= "\u9fff" for char in name):
                raise RuntimeError("Missing Chinese SDE translations")
        return build
    finally:
        index.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    parser.add_argument("--check-only", action="store_true")
    args = parser.parse_args()
    if not args.check_only:
        sync_sde(SDE_URL, args.path)
    print(f"Verified Chinese combat SDE build {check_combat_index(args.path)}")


if __name__ == "__main__":
    main()
