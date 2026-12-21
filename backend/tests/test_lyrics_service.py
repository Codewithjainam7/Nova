import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend.island.lyrics_service import LyricsService, clean_track_query, parse_lrc


class TestLyricsService(unittest.TestCase):
    def test_clean_track_query_and_parse_lrc(self):
        t, a = clean_track_query("The Local Train - Dil Mere (Official Video) | YouTube", "Unknown Artist")
        self.assertEqual(t, "Dil Mere")
        self.assertEqual(a, "The Local Train")

        t2, a2 = clean_track_query("Blinding Lights [Lyrics] (Remastered)", "The Weeknd, Daft Punk")
        self.assertEqual(t2, "Blinding Lights")
        self.assertEqual(a2, "The Weeknd")

        parsed = parse_lrc("[00:12.50]First line\n[00:05.000]Intro line\n[01:02.25]Chorus\n\n[00:30.00]")
        self.assertEqual(len(parsed), 3)
        self.assertEqual(parsed[0], {"time": 5.0, "text": "Intro line"})
        self.assertEqual(parsed[1], {"time": 12.5, "text": "First line"})
        self.assertEqual(parsed[2], {"time": 62.25, "text": "Chorus"})

    def test_lyrics_service_fallback_and_cache(self):
        with tempfile.TemporaryDirectory() as tmpd:
            svc = LyricsService(cache_path=Path(tmpd) / "cache.json")
            calls = []

            def fake_get(url, timeout=6.0):
                calls.append(url)
                if "/api/get?" in url:
                    return {"trackName": "Test Song", "artistName": "Test Artist", "plainLyrics": "plain only"}
                if "/api/search?track_name=" in url:
                    return [
                        {"trackName": "Test Song", "artistName": "Test Artist", "duration": 180, "plainLyrics": "plain only"},
                        {"trackName": "Test Song", "artistName": "Test Artist", "duration": 181, "syncedLyrics": "[00:01.00]Hello\n[00:04.50]World"},
                    ]
                return []

            with patch("backend.island.lyrics_service._http_get_json", side_effect=fake_get):
                res = svc.get_lyrics("Test Song (Official Audio)", "Test Artist", duration=180)
                self.assertTrue(res["found"])
                self.assertTrue(res["synced"])
                self.assertEqual(len(res["lines"]), 2)
                self.assertEqual(res["lines"][0]["text"], "Hello")

                # Second call served strictly from cache
                before = len(calls)
                res2 = svc.get_lyrics("Test Song", "Test Artist", duration=180)
                self.assertEqual(len(calls), before)
                self.assertEqual(res2["lines"][1]["text"], "World")

    def test_title_only_and_lyrics_ovh_fallbacks(self):
        with tempfile.TemporaryDirectory() as tmpd:
            svc = LyricsService(cache_path=Path(tmpd) / "cache.json")

            def fake_title_only(url, timeout=6.0):
                if "track_name=Kholo+Kholo" in url and "artist_name=" not in url:
                    return [
                        {"trackName": "Eber Kholo Kholo", "artistName": "Other", "duration": 220, "syncedLyrics": "[00:01.00]Wrong"},
                        {"trackName": "Kholo Kholo (Full Song)", "artistName": "Aesthetic", "duration": 313, "syncedLyrics": "[00:10.00]Kholo kholo"},
                    ]
                return []

            with patch("backend.island.lyrics_service._http_get_json", side_effect=fake_title_only):
                r1 = svc.get_lyrics("Kholo Kholo", "Raman Mahadevan", duration=312)
                self.assertTrue(r1["found"])
                self.assertTrue(r1["synced"])
                self.assertEqual(r1["source"], "lrclib_title")
                self.assertEqual(r1["lines"][0]["text"], "Kholo kholo")

            def fake_ovh(url, timeout=6.0):
                if "api.lyrics.ovh" in url:
                    return {"lyrics": "Line one\nLine two\nLine three"}
                return []

            with patch("backend.island.lyrics_service._http_get_json", side_effect=fake_ovh):
                r2 = svc.get_lyrics("Rare Song", "Some Singer", duration=200)
                self.assertTrue(r2["found"])
                self.assertFalse(r2["synced"])
                self.assertEqual(r2["source"], "lyrics_ovh")
                self.assertEqual(len(r2["plain_lines"]), 3)


if __name__ == "__main__":
    unittest.main()
