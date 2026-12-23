import importlib.machinery
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

SCRIPT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "claude-top")
sys.dont_write_bytecode = True
loader = importlib.machinery.SourceFileLoader("claude_top", SCRIPT)
app = importlib.util.module_from_spec(importlib.util.spec_from_loader("claude_top", loader))
loader.exec_module(app)

# Close to real time, because old files are detected by modification time.
NOW = int(time.time())


def payload(session_id="s1", five=41, week=12, reset=NOW + 7980, **extra):
    return {
        "session_id": session_id,
        "session_name": "fix-parser",
        "model": {"display_name": "Opus"},
        "effort": {"level": "high"},
        "workspace": {"current_dir": "/home/user/project"},
        "cost": {"total_api_duration_ms": 100},
        "context_window": {"used_percentage": 23, "total_input_tokens": 5},
        "rate_limits": {
            "five_hour": {"used_percentage": five, "resets_at": reset},
            "seven_day": {"used_percentage": week, "resets_at": NOW + 367200},
        },
        **extra,
    }


def plain(text):
    return re.sub(r"\033\[\d+m", "", text)


class DirectoryTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.dir = temporary.name
        patcher = mock.patch.dict(os.environ, {"CLAUDE_TOP_DIR": self.dir})
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop("COLUMNS", None)

    def collect(self, data, now=NOW):
        return app.collect(io.StringIO(json.dumps(data)), now)

    def screen(self, now=NOW, width=100):
        lines = app.screen_lines(self.dir, now, width)
        return "\n".join("".join(text for text, _ in line) for line in lines)

    def percent(self, now=NOW):
        limits = app.merge_limits(app.load_records(self.dir), now)
        return limits["five_hour"]["used_percentage"] if "five_hour" in limits else None


class StatusLineTest(DirectoryTest):
    FULL = "Effort: high | Context: 23% | Limit: 41%, resets in 2h 13m | Week: 12%"

    def test_full_line(self):
        self.assertEqual(plain(self.collect(payload())), self.FULL)

    def test_narrow_terminal_drops_reset_then_context(self):
        for columns, expected in (
            (len(self.FULL) + 4, self.FULL),
            (len(self.FULL) + 3, "Effort: high | Context: 23% | Limit: 41% | Week: 12%"),
            (50, "Effort: high | Limit: 41% | Week: 12%"),
        ):
            with self.subTest(columns), mock.patch.dict(os.environ, {"COLUMNS": str(columns)}):
                self.assertEqual(plain(self.collect(payload())), expected)

    def test_missing_and_null_fields(self):
        self.assertEqual(self.collect({"session_id": "x"}), "Limit: -- | Week: --")
        empty = {"session_id": "y", "effort": None, "rate_limits": None,
                 "context_window": {"used_percentage": None}}
        self.assertEqual(self.collect(empty), "Limit: -- | Week: --")
        self.assertIn("waiting for next response", self.screen())

    def test_new_session_shows_limits_of_others(self):
        self.collect(payload())
        self.assertIn("Limit: 41%", plain(self.collect({"session_id": "new"})))

    def test_missing_directory_still_prints(self):
        os.environ["CLAUDE_TOP_DIR"] = self.dir + "/missing"
        with mock.patch("sys.stderr", io.StringIO()):
            self.assertEqual(plain(self.collect(payload())), self.FULL)

    def test_unsafe_session_id_is_rejected(self):
        for bad in ("../evil", "", None, "a/b", "a\n"):
            with self.subTest(bad), self.assertRaises(ValueError):
                self.collect({"session_id": bad})


class LimitsTest(DirectoryTest):
    def test_idle_session_does_not_override_newer_value(self):
        self.collect(payload("old", five=40))
        self.collect(payload("new", five=45), NOW + 10)
        self.collect(payload("old", five=40), NOW + 20)
        self.assertEqual(self.percent(NOW + 20), 45)

    def test_value_can_decrease(self):
        self.collect(payload("a", five=80))
        self.collect(payload("b", five=3), NOW + 10)
        self.assertEqual(self.percent(NOW + 10), 3)

    def test_newer_window_wins(self):
        self.collect(payload("a", five=2, reset=NOW + 18000))
        self.collect(payload("b", five=95, reset=NOW + 600), NOW + 5)
        self.assertEqual(self.percent(NOW + 5), 2)

    def test_expired_window_is_dropped(self):
        self.collect(payload(reset=NOW + 60))
        self.assertEqual(self.percent(NOW + 59), 41)
        self.assertIsNone(self.percent(NOW + 60))

    def test_resumed_session_keeps_known_limits(self):
        self.collect(payload())
        self.collect(payload(rate_limits=None), NOW + 10)
        self.assertEqual(self.percent(NOW + 10), 41)

    def test_limits_outlive_hidden_session(self):
        self.collect(payload())
        self.assertIn("LOST", self.screen(NOW + 1200))
        screen = self.screen(NOW + 1201)
        self.assertIn("41%", screen)
        self.assertIn("No Claude Code sessions", screen)


class StateTest(DirectoryTest):
    def state(self, now):
        return app.session_state(app.load_records(self.dir)[0], now)

    def test_transitions(self):
        self.collect(payload())
        self.assertEqual(self.state(NOW), "IDLE")
        self.collect(payload(prompt_id="p"), NOW + 10)
        self.assertEqual(self.state(NOW + 10), "ACTIVE")
        for step in (20, 30, 40, 50):
            self.collect(payload(prompt_id="p"), NOW + step)
        self.assertEqual(self.state(NOW + 50), "IDLE")
        self.assertEqual(self.state(NOW + 90), "LOST")


class StorageTest(DirectoryTest):
    def test_broken_records_are_ignored(self):
        for name, content in (("a", "{"), ("b", "[]"), ("c", '{"seen_at": "x"}'), ("d", "\0")):
            with open(f"{self.dir}/{name}.json", "w") as file:
                file.write(content)
        with open(f"{self.dir}/e.json", "w") as file:
            json.dump({"seen_at": NOW, "limits": [1], "context": "x", "dir": 5}, file)
        self.assertIn("IDLE", self.screen())

    def test_file_is_readable_by_other_users(self):
        old = os.umask(0o077)
        self.addCleanup(os.umask, old)
        self.collect(payload())
        self.assertEqual(os.stat(f"{self.dir}/s1.json").st_mode & 0o777, 0o644)
        self.assertEqual(os.listdir(self.dir), ["s1.json"])

    def test_old_files_are_deleted(self):
        now = time.time()
        self.collect(payload("old"), now)
        os.utime(f"{self.dir}/old.json", (0, now - app.DELETE_SECONDS - 1))
        self.collect(payload("new"), now)
        self.assertEqual(os.listdir(self.dir), ["new.json"])


class DisplayTest(DirectoryTest):
    def test_colors_follow_thresholds(self):
        for function, percent, color in (
            (app.limit_color, 59.4, "green"), (app.limit_color, 59.5, "yellow"),
            (app.limit_color, 79, "yellow"), (app.limit_color, 80, "red"),
            (app.context_color, 39, "green"), (app.context_color, 40, "yellow"),
            (app.context_color, 70, "red"),
        ):
            with self.subTest(percent=percent, function=function):
                self.assertEqual(function(percent), color)

    def test_remaining_time(self):
        for seconds, expected in ((5, "<1m"), (300, "5m"), (7980, "2h 13m"), (367200, "4d 6h")):
            self.assertEqual(app.format_remaining(seconds), expected)

    def test_columns_align_with_wide_and_long_names(self):
        names = ("日本語", "исправить парсер", "x" * 90, "e\u0301")
        for index, name in enumerate(names):
            self.collect(payload(f"s{index}", session_name=name))
        rows = self.screen().splitlines()[-4:]
        starts = {app.text_width(row[: row.index("/home")]) for row in rows}
        self.assertEqual(len(starts), 1)

    def test_long_session_name_leaves_room_for_other_columns(self):
        self.collect(payload(session_name="x" * 90))
        self.assertIn("x" * 47 + "…", self.screen(width=120))
        row = self.screen(width=79).splitlines()[-1]
        self.assertLessEqual(app.text_width(row), 79)
        self.assertIn("23%", row)
        self.assertTrue(row.endswith("project"))

    def test_escape_sequences_are_removed(self):
        self.collect(payload(session_name="a\033[31mb\nc"))
        self.assertNotIn("\033", self.screen())

    def test_signal_depends_on_reports_not_on_changes(self):
        self.assertIn("no active data", self.screen())
        self.collect(payload())
        self.collect(payload(), NOW + 100)
        self.assertNotIn("no active data", self.screen(NOW + 120))
        self.assertIn("no active data", self.screen(NOW + 121))

    def test_spinner_is_in_the_middle(self):
        self.collect(payload())
        self.assertEqual(self.screen(width=100).splitlines()[0].index("|"), 50)
        self.assertIn("| no active data", self.screen(NOW + 60, width=30).splitlines()[0])

    def test_help_hint_gives_way_to_the_signal(self):
        def title(width):
            line = app.screen_lines(self.dir, NOW, width, app.HELP_HINT)[0]
            return "".join(text for text, _ in line)

        signal = "| no active data"
        self.assertEqual(title(80), "claude-top".ljust(40) + signal + "h: help".rjust(24))
        self.assertEqual(title(50), "claude-top".ljust(25) + signal + "  h: help")
        self.assertEqual(title(49), "claude-top".ljust(24) + signal + "  h: help")
        self.assertEqual(title(48), "claude-top".ljust(24) + signal)

    def test_lines_fit_any_width(self):
        self.collect(payload())
        for width in range(1, 120):
            for line in app.screen_lines(self.dir, NOW, width):
                used = sum(app.text_width(text) for text, _ in app.fit_line(line, width))
                self.assertLessEqual(used, width)


class CommandTest(DirectoryTest):
    def test_invalid_input_exits_zero_with_output(self):
        for data in ("", "{", "[]", "null"):
            with self.subTest(data):
                result = subprocess.run([SCRIPT, "collect"], input=data, capture_output=True, text=True)
                self.assertEqual((result.returncode, result.stdout), (0, "claude-top: no data\n"))

    def test_collect_then_once(self):
        data = payload(reset=time.time() + 7980)
        subprocess.run([SCRIPT, "collect"], input=json.dumps(data), check=True,
                       capture_output=True, text=True)
        result = subprocess.run([SCRIPT, "--once"], capture_output=True, text=True, check=True)
        self.assertIn("fix-parser", result.stdout)
        self.assertIn("41%", result.stdout)
        self.assertNotIn("\033", result.stdout)

    def test_uninstalled_locale(self):
        os.environ["LC_ALL"] = "xx_XX.UTF-8"
        data = json.dumps(payload(session_name="парсер"), ensure_ascii=False)
        for arguments, expected in ((["collect"], "Limit: "), (["--once"], "парсер")):
            with self.subTest(arguments):
                result = subprocess.run([SCRIPT, *arguments], input=data, capture_output=True,
                                        encoding="utf-8")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(expected, result.stdout)


if __name__ == "__main__":
    unittest.main()
