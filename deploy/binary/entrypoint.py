"""Run the bundled server or its official star map downloader."""

import sys

from scripts.run_server import main as run_server
from scripts.sync_sde import main as sync_sde

if __name__ == "__main__":
    if sys.argv[1:2] == ["sync-sde"]:
        del sys.argv[1]
        raise SystemExit(sync_sde())
    if sys.argv[1:2] == ["check-runtime"]:
        import eve_risk.bot
        import psycopg.pq
        import yaml

        if psycopg.pq.__impl__ != "binary":
            raise SystemExit("Bundled PostgreSQL driver is unavailable.")
        print("Server, PostgreSQL, YAML and QQ dependencies are available.")
    else:
        raise SystemExit(run_server(sys.argv[1:]))
