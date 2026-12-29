import unittest

from database.title_corrections import (
    rank_catalog_candidates,
    resolve_verified_alias,
    rebuild_search_query,
)

class VerifiedAliasTests(unittest.TestCase):
    def test_idupu_variants(self):
        self.assertEqual(resolve_verified_alias("idupu kagitham")["title"], "Idupu Kayitham")
        self.assertEqual(resolve_verified_alias("idupukaithamu")["title"], "Idupu Kayitham")

    def test_aakasam_phonetic_variants(self):
        self.assertEqual(resolve_verified_alias("aakasam lo oka thara")["title"], "Aakasamlo Oka Tara")

    def test_unavailable_title_aliases(self):
        self.assertEqual(resolve_verified_alias("dada move")["title"], "Dada")
        self.assertEqual(resolve_verified_alias("reaility")["title"], "Reality")

    def test_uploaded_title_aliases(self):
        self.assertEqual(resolve_verified_alias("vishaka")["title"], "Vishakha")
        self.assertEqual(resolve_verified_alias("vrushskarma")["title"], "Vrushakarma")
        self.assertEqual(resolve_verified_alias("iam kathlan")["title"], "I Am Kathalan")

    def test_common_english_title_typos(self):
        self.assertEqual(resolve_verified_alias("Harri Poter")["title"], "Harry Potter")
        self.assertEqual(resolve_verified_alias("Harry Potar")["title"], "Harry Potter")
        self.assertEqual(
            resolve_verified_alias("philospher stone")["title"],
            "Harry Potter and the Philosopher's Stone",
        )
        self.assertEqual(resolve_verified_alias("avtar")["title"], "Avatar")
        self.assertEqual(resolve_verified_alias("the dark knigt")["title"], "The Dark Knight")

    def test_salaar_verified_movie_subtitle_aliases(self):
        self.assertEqual(resolve_verified_alias("Salaar")["title"], "Salaar")
        self.assertEqual(
            resolve_verified_alias("Salaar Part 1 Ceasefire")["title"], "Salaar"
        )
        self.assertEqual(
            resolve_verified_alias("Salaar Part One Ceasefire")["title"], "Salaar"
        )
        self.assertIsNone(resolve_verified_alias("Salaar Part 2"))

    def test_unverified_variants_are_not_forced(self):
        self.assertIsNone(resolve_verified_alias("avesvakarama"))
        self.assertIsNone(resolve_verified_alias("aakadam lo oka tara"))

    def test_query_rebuild_preserves_year_episode_and_quality(self):
        rebuilt = rebuild_search_query(
            "misspelled title 2026 S01E02 1080p",
            "Canonical Title",
            quality_tokens=["1080p"],
            episode=(1, 2),
        )
        self.assertEqual(rebuilt, "Canonical Title 2026 S01E02 1080p")

class CatalogueScoringTests(unittest.TestCase):
    def test_joined_split_and_phonetic_spelling(self):
        result = rank_catalog_candidates(
            "aakasam lo oka thara",
            [{"title": "Aakasamlo Oka Tara", "title_key": "aakasamlo oka tara"}],
        )
        self.assertEqual(result["title"], "Aakasamlo Oka Tara")

    def test_english_typo(self):
        result = rank_catalog_candidates(
            "hary potter",
            [{"title": "Harry Potter", "title_key": "harry potter"}],
        )
        self.assertEqual(result["title"], "Harry Potter")

    def test_long_single_word_typo(self):
        result = rank_catalog_candidates(
            "reaility",
            [{"title": "Reality", "title_key": "reality"}],
        )
        self.assertEqual(result["title"], "Reality")

    def test_ambiguous_short_single_word_is_not_forced(self):
        result = rank_catalog_candidates(
            "batmen",
            [{"title": "Batman", "title_key": "batman"}],
        )
        self.assertIsNone(result)

    def test_year_is_a_constraint(self):
        result = rank_catalog_candidates(
            "Dada 2026",
            [
                {"title": "Dada", "title_key": "dada", "year": 2018},
                {"title": "Dada", "title_key": "dada", "year": 2026},
            ],
        )
        self.assertEqual(result["year"], "2026")

    def test_ambiguous_candidates_are_rejected(self):
        result = rank_catalog_candidates(
            "abcdef",
            [
                {"title": "Abcdeg", "title_key": "abcdeg"},
                {"title": "Abcdeh", "title_key": "abcdeh"},
            ],
        )
        self.assertIsNone(result)

if __name__ == "__main__":
    unittest.main()
