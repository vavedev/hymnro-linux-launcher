import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from hymnro_relay import find_client_launch, run_split_session


class RelayTests(unittest.TestCase):
    def make_process(self, proc, pid, prefix, args, name=b"HymnRO.exe"):
        process = proc / str(pid)
        process.mkdir()
        (process / "comm").write_bytes(name + b"\n")
        (process / "environ").write_bytes(f"STEAM_COMPAT_DATA_PATH={prefix}".encode() + b"\0")
        (process / "cmdline").write_bytes(b"\0".join(args) + b"\0")

    def test_captures_token_only_from_requested_prefix(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            prefix = root / "launcher"
            self.make_process(root, 1, root / "other", [b"HymnRO.exe", b"-t:wrong"])
            self.make_process(root, 2, prefix, [b"HymnRO.exe", b"1rag1", b"-t:test", b"42"])
            self.assertEqual(
                find_client_launch(root, prefix),
                ["HymnRO.exe", "1rag1", "-t:test", "42"],
            )

    def test_missing_or_empty_token_is_not_captured(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            prefix = root / "launcher"
            self.make_process(root, 1, prefix, [b"HymnRO.exe", b"-t:"])
            self.make_process(root, 2, prefix, [b"HymnRO.exe", b"1rag1"])
            self.assertIsNone(find_client_launch(root, prefix))

    def test_handoff_cleans_patcher_before_starting_client_without_logging_token(self):
        with tempfile.TemporaryDirectory() as temporary:
            backend = Mock()
            backend.find_client.return_value = ["HymnRO.exe", "1rag1", "-t:secret", "42"]
            backend.start_client.return_value = 0
            events = []
            backend.stop_patcher.side_effect = lambda: events.append("stop")
            backend.start_client.side_effect = lambda args: events.append(("client", args)) or 0

            self.assertEqual(run_split_session(backend, Path(temporary) / "patch.log"), 0)
            self.assertEqual(events, ["stop", ("client", ["1rag1", "-t:secret", "42"])])
            self.assertNotIn("secret", str(backend.report.call_args_list))

    def test_closing_patcher_does_not_restart_or_start_client(self):
        with tempfile.TemporaryDirectory() as temporary:
            backend = Mock()
            backend.find_client.return_value = None
            backend.start_patcher.return_value.poll.return_value = 0
            self.assertEqual(run_split_session(backend, Path(temporary) / "patch.log"), 0)
            backend.start_patcher.assert_called_once()
            backend.stop_patcher.assert_called_once()
            backend.start_client.assert_not_called()

    def test_closing_patcher_with_a_nonzero_wine_status_is_still_a_normal_close(self):
        with tempfile.TemporaryDirectory() as temporary:
            backend = Mock()
            backend.find_client.return_value = None
            backend.start_patcher.return_value.poll.return_value = 1
            self.assertEqual(run_split_session(backend, Path(temporary) / "patch.log"), 0)
            backend.start_client.assert_not_called()

    def test_update_restart_requires_new_pending_log_entry(self):
        with tempfile.TemporaryDirectory() as temporary:
            log = Path(temporary) / "patch.log"
            log.write_text("4 pending\n")
            backend = Mock()
            first = Mock()
            first.poll.return_value = 0
            second = Mock()
            backend.start_patcher.side_effect = [first, second]

            def poll():
                if backend.start_patcher.call_count == 1:
                    with log.open("a") as stream:
                        stream.write("2 pending\n")
                    return None
                return ["HymnRO.exe", "-t:test"]

            backend.find_client.side_effect = poll
            backend.start_client.return_value = 0
            self.assertEqual(run_split_session(backend, log), 0)
            self.assertEqual(backend.start_patcher.call_count, 2)

    @patch("hymnro_relay.time.monotonic", side_effect=[0, 0, 2])
    @patch("hymnro_relay.time.sleep")
    def test_timeout_stops_patcher(self, sleep, clock):
        with tempfile.TemporaryDirectory() as temporary:
            backend = Mock()
            backend.find_client.return_value = None
            backend.start_patcher.return_value.poll.return_value = None
            with self.assertRaises(TimeoutError):
                run_split_session(backend, Path(temporary) / "patch.log", timeout=1)
            backend.stop_patcher.assert_called_once()
            backend.start_client.assert_not_called()


if __name__ == "__main__":
    unittest.main()
