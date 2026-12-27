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
    def test_1080p_fills_only_missing_episodes_with_best_lower_quality(self):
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
        self.assertCountEqual(result, ["E01-1080", "E02-720", "E03-480"])

    def test_lower_selected_quality_never_uses_higher_quality(self):
        files = [
            item("E01-1080", 1, 1, "1080p"),
            item("E01-720", 1, 1, "720p"),
            item("E02-480", 1, 2, "480p"),
        ]
        result = select_episode_quality_fallback(files, "720p", QUALITY_ORDER)
        self.assertCountEqual(result, ["E01-720", "E02-480"])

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

    def test_unparsed_files_do_not_fill_episode_gaps(self):
        files = [
            item("E01-1080", 1, 1, "1080p"),
            item("unknown-720", None, None, "720p"),
            item("unknown-1080", None, None, "1080p"),
        ]
        result = select_episode_quality_fallback(files, "1080p", QUALITY_ORDER)
        self.assertCountEqual(result, ["E01-1080", "unknown-1080"])


if __name__ == "__main__":
    unittest.main()
