import hashlib
import tempfile
import unittest
from pathlib import Path

from safe_data_analyst_mcp import sample_db
from safe_data_analyst_mcp.config import Policy
from safe_data_analyst_mcp.engine import SafeDatabase

_cache: dict[str, Path] = {}


def shared_db_file() -> Path:
    """Build the fake shop once per test run (it is read-only for every test)."""
    if "db" not in _cache:
        directory = Path(tempfile.mkdtemp(prefix="sda_tests_"))
        _cache["db"] = sample_db.build(directory / "shop.db")
    return _cache["db"]


def file_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class DbTestCase(unittest.TestCase):
    max_rows = 200
    timeout = 2.0

    def setUp(self):
        self.path = shared_db_file()
        self.policy = Policy(database_path=self.path, max_rows=self.max_rows, timeout_seconds=self.timeout)
        self.db = SafeDatabase(self.policy)
