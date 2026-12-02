import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from hymnro_profile import reset_profile


class ResetProfileTests(unittest.TestCase):
    def test_parks_profile_in_nested_prefix_without_touching_login(self):
        with tempfile.TemporaryDirectory() as temporary:
            prefix = Path(temporary)
            parent = prefix / "pfx/drive_c/users/steamuser/AppData/Local/HymnROPatcher"
            profile = parent / "EBWebView"
            profile.mkdir(parents=True)
            (profile / "cache").write_text("cache")
            (parent / "login.protected").write_text("login")

            parked = reset_profile(prefix)

            self.assertFalse(profile.exists())
            self.assertEqual((parked / "cache").read_text(), "cache")
            self.assertEqual((parent / "login.protected").read_text(), "login")

    def test_missing_profile_is_reported(self):
        with tempfile.TemporaryDirectory() as temporary:
            with self.assertRaises(FileNotFoundError):
                reset_profile(Path(temporary))

    def test_multiple_profiles_are_not_changed(self):
        with tempfile.TemporaryDirectory() as temporary:
            prefix = Path(temporary)
            profiles = [
                prefix / f"drive_c/users/{user}/AppData/Local/HymnROPatcher/EBWebView"
                for user in ("first", "second")
            ]
            for profile in profiles:
                profile.mkdir(parents=True)
            with self.assertRaises(RuntimeError):
                reset_profile(prefix)
            self.assertTrue(all(profile.is_dir() for profile in profiles))


if __name__ == "__main__":
    unittest.main()
