"""模拟盘 SQLite 初始化并发测试。"""

from __future__ import annotations

import tempfile
import threading
import unittest
from pathlib import Path

from chanlunascan.paper_trading.db import connect


class PaperDbConcurrencyTest(unittest.TestCase):
    def test_concurrent_first_connections_migrate_once(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "paper.db"
            errors: list[Exception] = []

            def worker() -> None:
                try:
                    con = connect(db_path)
                    con.execute("SELECT 1").fetchone()
                    con.close()
                except Exception as exc:  # pragma: no cover - failure path
                    errors.append(exc)

            threads = [threading.Thread(target=worker) for _ in range(8)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=20)

            self.assertFalse(errors, errors)
            con = connect(db_path, migrate=False)
            version = con.execute(
                "SELECT MAX(version) FROM schema_migrations"
            ).fetchone()[0]
            con.close()
            self.assertEqual(version, 5)


if __name__ == "__main__":
    unittest.main()
