"""Validate the release index with the same queries as production."""

import json
import sqlite3
import zipfile

import pytest

from app.combat_analysis.sde import build_sde_index
from scripts.sync_combat_sde import check_combat_index


def test_release_requires_build_and_chinese_ship_and_system(tmp_path):
    archive = tmp_path / "sde.zip"
    path = tmp_path / "index.sqlite3"
    with zipfile.ZipFile(archive, "w") as output:
        for table, record in {
            "groups": {"groupID": 25, "categoryID": 6},
            "types": {"typeID": 587, "groupID": 25, "name": {"zh": "裂谷级"}},
            "mapRegions": {"regionID": 10000002},
            "mapSolarSystems": {
                "solarSystemID": 30000142, "regionID": 10000002, "name": {"zh": "吉他"},
            },
        }.items():
            output.writestr(f"{table}.jsonl", json.dumps(record))
    build_sde_index(archive, path, "123")
    assert check_combat_index(path) == "123"
    connection = sqlite3.connect(path)
    try:
        with connection:
            connection.execute("UPDATE types SET name_zh = 'Rifter'")
        with pytest.raises(RuntimeError, match="translations"):
            check_combat_index(path)
        with connection:
            connection.execute("DELETE FROM metadata WHERE key = 'build_number'")
        with pytest.raises(RuntimeError, match="build"):
            check_combat_index(path)
    finally:
        connection.close()
