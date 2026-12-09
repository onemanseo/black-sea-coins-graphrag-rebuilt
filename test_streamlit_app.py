import unittest
from streamlit.testing.v1 import AppTest


class StreamlitSmokeTests(unittest.TestCase):
    def test_app_starts_without_credentials_or_private_export(self):
        app = AppTest.from_file("app.py").run()
        self.assertEqual(len(app.exception), 0)
        self.assertEqual(len(app.title), 1)
        self.assertIn("Black Sea Numismatics", app.title[0].value)


if __name__ == "__main__":
    unittest.main()
