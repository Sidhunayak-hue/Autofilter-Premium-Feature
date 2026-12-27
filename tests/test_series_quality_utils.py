import unittest

from database.series_quality_utils import select_episode_quality_fallback


QUALITY_ORDER = ["360p", "480p", "540p", "720p", "1080p", "1440p", "2160p", "4k"]


def item(name, season, episode, quality, size=100):
    return {
        "file": name,
        "episode_key": (season, episode) if episode is not None else None,
        "quality": quality,
        "size": size,
    }


class SeriesQualityFallbackTests(unittest.TestCase):
    def test_exact_quality_wins_and_missing_episodes_use_nearest_lower(self):
        files = [
            item("E01-1080", 1, 1, "1080p"),
            item("E01-720", 1, 1, "720p"),
            item("E02-720", 1, 2, "720p"),
            item("E02-480", 1, 2, "480p"),
            item("E03-480", 1, 3, "480p"),
            item("E03-360", 1, 3, "360p"),
            item("E04-2160", 1, 4, "2160p"),
        ]
        result = select_episode_quality_fallback(files, "1080p", QUALITY_ORDER)
        self.assertCountEqual(result, ["E01-1080", "E02-720", "E03-480", "E04-2160"])

    def test_missing_episode_can_fall_back_to_higher_quality(self):
        files = [
            item("E01-720", 1, 1, "720p"),
            item("E02-1080", 1, 2, "1080p"),
        ]
        result = select_episode_quality_fallback(files, "720p", QUALITY_ORDER)
        self.assertCountEqual(result, ["E01-720", "E02-1080"])

    def test_nearest_quality_wins_and_higher_wins_equal_distance_tie(self):
        files = [
            item("E01-480", 1, 1, "480p"),
            item("E01-1080", 1, 1, "1080p"),
        ]
        result = select_episode_quality_fallback(files, "720p", QUALITY_ORDER)
        self.assertEqual(result, ["E01-1080"])

    def test_unknown_quality_is_used_only_when_no_recognized_quality_exists(self):
        files = [
            item("E01-unknown", 1, 1, None, 900),
            item("E02-unknown-small", 1, 2, None, 100),
            item("E02-unknown-large", 1, 2, None, 200),
            item("E03-480", 1, 3, "480p"),
            item("E03-unknown", 1, 3, None, 999),
        ]
        result = select_episode_quality_fallback(files, "720p", QUALITY_ORDER)
        self.assertCountEqual(result, ["E01-unknown", "E02-unknown-large", "E03-480"])

    def test_seasons_are_kept_separate(self):
        files = [
            item("S01E01-1080", 1, 1, "1080p"),
            item("S02E01-720", 2, 1, "720p"),
        ]
        result = select_episode_quality_fallback(files, "1080p", QUALITY_ORDER)
        self.assertCountEqual(result, ["S01E01-1080", "S02E01-720"])

    def test_same_episode_and_quality_prefers_larger_file(self):
        files = [
            item("E01-small", 1, 1, "1080p", 100),
            item("E01-large", 1, 1, "1080p", 200),
        ]
        result = select_episode_quality_fallback(files, "1080p", QUALITY_ORDER)
        self.assertEqual(result, ["E01-large"])

    def test_non_episode_files_remain_exact_quality_only(self):
        files = [
            item("movie-720", None, None, "720p"),
            item("movie-1080", None, None, "1080p"),
            item("movie-unknown", None, None, None),
        ]
        result = select_episode_quality_fallback(files, "720p", QUALITY_ORDER)
        self.assertEqual(result, ["movie-720"])


if __name__ == "__main__":
    unittest.main()
