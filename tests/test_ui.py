import unittest
from pathlib import Path

APP = str(Path(__file__).resolve().parents[1] / "app.py")

try:
    from streamlit.testing.v1 import AppTest
except ImportError:  # the UI is optional
    AppTest = None


@unittest.skipIf(AppTest is None, "streamlit not installed (pip install -e '.[ui]')")
class UiTests(unittest.TestCase):
    def run_playground(self, example: str):
        at = AppTest.from_file(APP, default_timeout=30).run()
        self.assertFalse(at.exception, at.exception)
        next(s for s in at.selectbox if s.label == "Examples").select(example).run()
        run_button = next(b for b in at.button if b.label == "Run")
        run_button.click().run()
        return at

    def test_page_loads_without_a_secrets_file_or_key(self):
        at = AppTest.from_file(APP, default_timeout=30).run()
        self.assertFalse(at.exception, at.exception)

    def test_blocked_query_shows_an_error_not_a_crash(self):
        at = self.run_playground("DROP TABLE")
        self.assertFalse(at.exception, at.exception)
        self.assertTrue(any("Blocked" in e.value for e in at.error))

    def test_masked_emails_stay_masked(self):
        at = self.run_playground("Try to un-mask")
        self.assertFalse(at.exception, at.exception)
        self.assertTrue(any("***@" in str(df.value.to_dict()) for df in at.dataframe))

    def test_connect_to_another_sqlite_file_by_path(self):
        import os
        import tempfile

        from tests.helpers import build_school_db

        school = build_school_db(Path(tempfile.mkdtemp(prefix="sda_ui_school_")))
        os.environ["SDA_UI_ALLOW_PATH"] = "1"
        try:
            at = AppTest.from_file(APP, default_timeout=30).run()
            at.radio[0].set_value("Path on this computer").run()
            at.text_input[next(i for i, t in enumerate(at.text_input) if t.label == "Path to a .db file")].set_value(str(school)).run()
            self.assertFalse(at.exception, at.exception)
            self.assertTrue(any("masked" in c.value and "students.email_address" in c.value for c in at.sidebar.caption))
            at.text_area[0].set_value("SELECT email_address, mobile FROM students LIMIT 3").run()
            next(b for b in at.button if b.label == "Run").click().run()
            self.assertFalse(at.exception, at.exception)
            self.assertTrue(any("***@" in str(df.value.to_dict()) for df in at.dataframe))
        finally:
            os.environ.pop("SDA_UI_ALLOW_PATH", None)

    def test_a_file_that_is_not_sqlite_is_rejected(self):
        import os
        import tempfile

        fake = Path(tempfile.mkdtemp()) / "notes.db"
        fake.write_text("hello")
        os.environ["SDA_UI_ALLOW_PATH"] = "1"
        try:
            at = AppTest.from_file(APP, default_timeout=30).run()
            at.radio[0].set_value("Path on this computer").run()
            at.text_input[next(i for i, t in enumerate(at.text_input) if t.label == "Path to a .db file")].set_value(str(fake)).run()
            self.assertFalse(at.exception, at.exception)
            self.assertTrue(any("not a SQLite" in w.value for w in at.sidebar.warning))
        finally:
            os.environ.pop("SDA_UI_ALLOW_PATH", None)


if __name__ == "__main__":
    unittest.main()
