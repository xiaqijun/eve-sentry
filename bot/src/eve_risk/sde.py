"""CLI for synchronizing the shared EVE SDE index used by the legacy worker."""

from __future__ import annotations

import argparse
import logging

from app.combat_analysis.sde import sync_sde, validate_sde

logger = logging.getLogger(__name__)


def main(argv: list[str] | None = None) -> None:
    from eve_risk.config import get_settings

    parser = argparse.ArgumentParser(description="Synchronize or validate the local SDE index")
    parser.add_argument("--check-only", action="store_true", help="Validate without network access")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    settings = get_settings()
    if not args.check_only:
        logger.info("Starting official SDE synchronization")
        sync_sde(settings.sde_url, settings.sde_index_path)
    validate_sde(settings.sde_index_path)
    logger.info("SDE index validation passed")


if __name__ == "__main__":
    main()
