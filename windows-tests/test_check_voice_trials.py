"""Offline parser regression for check_voice_trials.py."""
import unittest

from check_voice_trials import recent


class RecentTest(unittest.TestCase):
    def test_calendar_rollover_and_filter(self):
        log = """
12-31 23:50:00.123 I/Nexus6Lab( 1234): v2 capture first_read_ms=-1 audio_ms=3000 stop=END error=false
01-01 00:00:10.123 I/Nexus6Lab( 1234): v2 result after_close_ms=936
12-31 23:44:01.101 I/Nexus6Lab( 1234): v2 result after_close_ms=111
01-01 00:00:10.123 I/Other( 1234): v2 result after_close_ms=222
01-01 00:00:10.123 I/Nexus6Lab( 1234): v2 result after_close_ms=936 transcript=private
"""
        rows = recent(log, "20170101000030")
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0], dict(kind="capture", age_s=630, pid=1234,
                                       first_read_ms=-1, audio_ms=3000, stop="END", error=False))
        self.assertEqual(rows[1]["after_close_ms"], 936)

    def test_bounded(self):
        log = "\n".join(f"02-29 23:59:59.333 I/Nexus6Lab(12345): v2 result after_close_ms={n}"
                        for n in range(20))
        self.assertEqual([r["after_close_ms"] for r in recent(log, "20240301000000")], list(range(8, 20)))

    def test_recover_expired_wait(self):
        log = "\n".join(f"12-05 00:{minute}:00.000 I/Nexus6Lab(123): v2 result after_close_ms=4000"
                        for minute in ("01", "06", "19", "29"))
        rows = recent(log, "20261205003000", ended_ago=600)
        self.assertEqual([r["age_s"] for r in rows], [1440, 660])


if __name__ == "__main__":
    unittest.main()
