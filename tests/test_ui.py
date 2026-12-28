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


if __name__ == "__main__":
    unittest.main()
