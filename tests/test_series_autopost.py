import ast
import unittest
from pathlib import Path

from database.series_autopost_utils import extract_episodes, format_post_text


class SeriesAutopostTests(unittest.TestCase):

    def test_runtime_module_has_valid_python_syntax(self):
        source = Path("database/language_autopost.py").read_text(encoding="utf-8")
        ast.parse(source, filename="database/language_autopost.py")

    def test_extracts_single_episode_without_reading_quality_as_episode(self):
        self.assertEqual(extract_episodes("Vikings S01E01 - 1080p.mkv"), [1])

    def test_extracts_episode_range(self):
        self.assertEqual(extract_episodes("Vikings S01E01-E03 720p.mkv"), [1, 2, 3])

    def test_extracts_episode_from_caption_when_filename_is_short(self):
        self.assertEqual(extract_episodes("Vikings.mkv", "Vikings S01EP02 Hindi"), [2])

    def test_series_post_shows_season_and_episode_list(self):
        text = format_post_text({
            "content_type": "series",
            "title": "Vikings",
            "season": 1,
            "episodes": ["1", "2"],
            "languages": ["hindi", "english"],
            "qualities": ["1080p", "720p"],
        })
        self.assertIn("Vikings — Season 01", text)
        self.assertIn("E01–E02", text)
        self.assertIn("English, Hindi", text)

    def test_new_language_and_episode_are_added_to_existing_caption(self):
        initial = format_post_text({
            "content_type": "series", "title": "Vikings", "season": 1,
            "episodes": [1], "languages": ["english"], "qualities": ["1080p"],
        })
        updated = format_post_text({
            "content_type": "series", "title": "Vikings", "season": 1,
            "episodes": [1, 2], "languages": ["english", "hindi"], "qualities": ["1080p", "720p"],
        })
        self.assertIn("Audio: English", initial)
        self.assertIn("Audio: English, Hindi", updated)
        self.assertIn("E01–E02", updated)
        self.assertIn("720p • 1080p", updated)


    def test_series_caption_shows_first_and_latest_episode_only(self):
        text = format_post_text({
            "content_type": "series", "title": "Vikings", "season": 3,
            "episodes": [1, 2, 3, 4, 5], "languages": ["english", "hindi"],
            "qualities": ["720p"],
        })
        self.assertIn("Episodes: E01–E05", text)
        self.assertNotIn("E01, E02", text)

    def test_movie_post_keeps_movie_heading(self):
        text = format_post_text({
            "content_type": "movie",
            "title": "Godavari",
            "year": "2006",
            "language": "telugu",
            "qualities": ["720p"],
        })
        self.assertIn("Godavari", text)
        self.assertIn("2006", text)
        self.assertNotIn("Season", text)


if __name__ == "__main__":
    unittest.main()
