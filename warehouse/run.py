"""Build the ClickHouse warehouse from data/staged and export the marts.

    python -m warehouse.run                      # embedded ClickHouse (chDB)
    python -m warehouse.run --server http://localhost:8123

Both run the same SQL files. Marts are written to data/marts/*.parquet,
which is what the Power BI report imports.
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import tempfile
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STAGED = ROOT / "data" / "staged"
MARTS = ROOT / "data" / "marts"
SQL = sorted((ROOT / "warehouse" / "sql").glob("*.sql"))
RAW_TABLES = ["fca_source_month", "fca_month", "ismo_hourly_price", "ismo_profile", "plant_month",
              "capacity_energy_fy", "disco_losses", "disco_recovery"]
SETTINGS = {"input_format_csv_empty_as_default": 1, "input_format_null_as_default": 1}


def statements(path: Path) -> list[str]:
    text = re.sub(r"--[^\n]*", "", path.read_text())
    return [s.strip() for s in text.split(";") if s.strip()]


class Chdb:
    def __init__(self):
        from chdb import session
        self.dir = tempfile.mkdtemp(prefix="pk_power_ch_")
        self.s = session.Session(self.dir)

    def run(self, sql: str, fmt: str = "CSV") -> bytes:
        return self.s.query(sql, fmt or "CSV").bytes()

    def load(self, table: str, csv: Path) -> None:
        cols = self.run(f"SELECT name, type FROM system.columns WHERE database='raw' AND table='{table}' "
                        f"ORDER BY position", "TabSeparated").decode().strip().splitlines()
        structure = ", ".join(f"`{c.split(chr(9))[0]}` {c.split(chr(9))[1]}" for c in cols)
        opts = ", ".join(f"{k}={v}" for k, v in SETTINGS.items())
        self.run(f"INSERT INTO raw.{table} SELECT * FROM file('{csv}', 'CSVWithNames', '{structure}') "
                 f"SETTINGS {opts}")

    def close(self):
        self.s.close()
        shutil.rmtree(self.dir, ignore_errors=True)


class Http:
    def __init__(self, url: str):
        self.url = url.rstrip("/")
        self.user = os.environ.get("CLICKHOUSE_USER", "default")
        self.password = os.environ.get("CLICKHOUSE_PASSWORD", "")
        for _ in range(30):
            try:
                self.run("SELECT 1")
                return
            except Exception:
                time.sleep(2)
        raise RuntimeError(f"ClickHouse not reachable at {url}")

    def _post(self, params: dict, body: bytes) -> bytes:
        q = urllib.parse.urlencode({**params, "user": self.user, "password": self.password})
        req = urllib.request.Request(f"{self.url}/?{q}", data=body, method="POST")
        with urllib.request.urlopen(req, timeout=600) as r:
            return r.read()

    def run(self, sql: str, fmt: str = "CSV") -> bytes:
        if fmt and re.match(r"\s*(SELECT|WITH)\b", sql, re.I):
            sql = f"{sql} FORMAT {fmt}"
        return self._post({}, sql.encode())

    def load(self, table: str, csv: Path) -> None:
        self._post({"query": f"INSERT INTO raw.{table} FORMAT CSVWithNames", **SETTINGS}, csv.read_bytes())

    def close(self):
        pass


def build(engine) -> dict[str, int]:
    if isinstance(engine, Http):
        for db in ("marts", "core", "raw"):
            engine.run(f"DROP DATABASE IF EXISTS {db}", None)
    for path in SQL:
        if path.name.startswith("10"):
            for s in statements(path):
                engine.run(s, None)
            for t in RAW_TABLES:          # materialized views fill core as raw is loaded
                engine.load(t, STAGED / f"{t}.csv")
        else:
            for s in statements(path):
                engine.run(s, None)
    names = engine.run("SELECT name FROM system.tables WHERE database='marts' ORDER BY name",
                       "TabSeparated").decode().split()
    MARTS.mkdir(parents=True, exist_ok=True)
    for old in MARTS.glob("*.parquet"):
        old.unlink()
    counts = {}
    for n in names:
        (MARTS / f"{n}.parquet").write_bytes(engine.run(f"SELECT * FROM marts.{n}", "Parquet"))
        counts[n] = int(engine.run(f"SELECT count() FROM marts.{n}", "TabSeparated"))
    return counts


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--server", help="ClickHouse HTTP URL; default is embedded chDB")
    a = ap.parse_args()
    engine = Http(a.server) if a.server else Chdb()
    try:
        counts = build(engine)
    finally:
        engine.close()
    width = max(map(len, counts))
    for n, c in counts.items():
        print(f"{n:<{width}}  {c:>7,} rows")


if __name__ == "__main__":
    main()
