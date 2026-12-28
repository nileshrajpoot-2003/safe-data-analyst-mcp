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


def build_school_db(directory: Path) -> Path:
    """A second, differently shaped database, to prove nothing is tied to the demo shop."""
    import sqlite3

    path = directory / "school.db"
    conn = sqlite3.connect(path)
    conn.executescript(
        "CREATE TABLE students(sid INTEGER PRIMARY KEY, full_name TEXT, email_address TEXT, mobile TEXT, grade TEXT);"
        "CREATE TABLE marks(sid INTEGER, subject TEXT, score REAL);"
        "CREATE TABLE staff_notes(id INTEGER PRIMARY KEY, note TEXT);"
    )
    for i in range(1, 41):
        conn.execute("INSERT INTO students VALUES(?,?,?,?,?)",
                     (i, f"Student {i}", f"s{i}@school.test", f"98765{i:05d}", "A" if i % 2 else "B"))
        conn.execute("INSERT INTO marks VALUES(?,?,?)", (i, "math", 50 + i))
    conn.execute("INSERT INTO staff_notes VALUES(1, 'confidential')")
    conn.commit()
    conn.close()
    return path
