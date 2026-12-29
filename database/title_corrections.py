"""Conservative title correction for Demo Filter Smart Search.

Verified aliases are deterministic. Fuzzy catalogue matching is only used after
the normal media search misses and only accepts a single high-confidence title.
"""
from __future__ import annotations

import asyncio
import difflib
import logging
import re
import unicodedata

logger = logging.getLogger(__name__)

_VERIFIED_ALIASES = {
    "Idupu Kayitham": {
        "idupu kayitham", "idupu kagitham", "idupu kagitam",
        "idupu kaitham", "idupu kaayitham", "idupu kaayitam",
        "idupukaithamu", "idupukaitham", "idupukayitham",
    },
    "Aakasamlo Oka Tara": {
        "aakasamlo oka tara", "aakasam lo oka thara",
        "aakasam loo oka tara", "aakasam loo okaa tharaa",
        "aakasamolo oka tara", "akasamlo oka taara",
        "akasham lo oka thara", "aakasamlo oka tara",
        "aakasam loo oka tara", "aakasam lo oka thara",
    },
    "Dada": {
        "dada", "dada movie", "dadamovie", "dada move",
        "dada 2026", "dada(2026)",
    },
    "Reality": {
        "reality", "reaility", "reaility telugu movie",
        "reality telugu movie",
    },
    "Vishakha": {
        "vishakha", "vishaka", "visakha", "vishaka s01",
        "vishakha s01",
    },
    "Vrushakarma": {
        "vrushakarma", "vrishakarma", "vrushskarma",
        "vrushkarama", "virushakarma",
    },
    "I Am Kathalan": {
        "i am kathalan", "iam kathalan", "iam kathlan",
        "i am kathlan", "iam kadhalan", "iamkathalan",
        "iamkathlan", "i am kathalan telugu",
    },
    "Harry Potter": {
        "harri poter", "harri potter", "harry poter", "harry potter",
        "harry potar", "harry potter",
    },
    "Harry Potter and the Philosopher's Stone": {
        "philospher stone", "philosopher stone", "philosophers stone",
        "the philospher stone", "the philosopher stone",
        "harry potter philospher stone",
        "harry potter and the philospher's stone",
    },
    "Avatar": {
        "avtar", "avat ar", "avater",
    },
    "The Dark Knight": {
        "the dark knigt", "dark knigt", "the dark knight", "dark knight",
    },
    # Verified subtitle variant: these names identify the same 2023 film.
    # Do not add Part 2 or other franchise installments to this alias set.
    "Salaar": {
        "salaar", "salaar part 1 ceasefire", "salaar part one ceasefire",
        "salaar part 1", "salaar part one",
    },
}

def normalize_title_key(value: str) -> str:
    """Normalize title text while retaining meaningful words and word order."""
    text = unicodedata.normalize("NFKC", str(value or "")).casefold()
    text = re.sub(r"(?<!\d)(?:19|20)\d{2}(?!\d)", " ", text)
    text = re.sub(r"[^\w]+", " ", text, flags=re.UNICODE)
    return re.sub(r"\s+", " ", text).strip()

_ALIAS_INDEX = {
    normalize_title_key(alias): canonical
    for canonical, aliases in _VERIFIED_ALIASES.items()
    for alias in (canonical, *aliases)
}

def resolve_verified_alias(query: str) -> dict | None:
    key = normalize_title_key(query)
    canonical = _ALIAS_INDEX.get(key)
    if not canonical:
        return None
    return {"title": canonical, "source": "verified_alias", "score": 1.0}

def rebuild_search_query(
    original_query: str,
    canonical_title: str,
    quality_tokens=None,
    episode=None,
) -> str:
    """Replace only the title while retaining year, episode, and quality constraints."""
    year_match = re.search(
        r"(?<!\d)((?:19|20)\d{2})(?!\d)", str(original_query or "")
    )
    suffix = [year_match.group(1)] if year_match else []
    if episode:
        suffix.append(f"S{int(episode[0]):02d}E{int(episode[1]):02d}")
    for quality in quality_tokens or []:
        value = str(quality or "").strip().lower()
        if value and value not in suffix:
            suffix.append(value)
    return " ".join([str(canonical_title or "").strip(), *suffix]).strip()

def _phonetic_compact(value: str) -> str:
    text = re.sub(r"[^a-z0-9]", "", normalize_title_key(value))
    # Common Romanized South-Indian spelling differences. These are used
    # only for candidate scoring, never as unconditional title substitutions.
    for old, new in (
        ("th", "t"), ("dh", "d"), ("sh", "s"),
        ("kh", "k"), ("gh", "g"), ("ph", "f"),
        ("ch", "c"), ("ck", "k"),
        ("aa", "a"), ("ee", "i"), ("oo", "u"),
    ):
        text = text.replace(old, new)
    return text

def _catalog_score(query: str, candidate: str) -> float:
    left = _phonetic_compact(query)
    right = _phonetic_compact(candidate)
    if not left or not right:
        return 0.0
    return difflib.SequenceMatcher(None, left, right).ratio()

def rank_catalog_candidates(query: str, records) -> dict | None:
    """Return one high-confidence catalogue title; reject close alternatives."""
    normalized = normalize_title_key(query)
    compact = _phonetic_compact(query)
    year_match = re.search(r"(?<!\d)((?:19|20)\d{2})(?!\d)", str(query or ""))
    requested_year = year_match.group(1) if year_match else ""
    if len(compact) < 5 and not requested_year:
        return None
    query_words = normalized.split()
    # Short single-word queries are especially ambiguous; require a stronger
    # score than multi-word phrases before correcting them automatically.
    threshold = 0.88 if len(query_words) == 1 and len(compact) <= 6 else 0.89

    ranked = []
    seen = set()
    for record in records or []:
        title = str(record.get("title") or "").strip()
        title = re.sub(r"\s*\(\s*\)\s*$", "", title).strip()
        candidate_key = normalize_title_key(record.get("title_key") or title)
        if not title or not candidate_key:
            continue
        candidate_year = str(record.get("year") or "").strip()
        if requested_year and candidate_year and candidate_year != requested_year:
            continue
        identity = (candidate_key, candidate_year)
        if identity in seen:
            continue
        seen.add(identity)

        score = _catalog_score(normalized, candidate_key)
        if score < threshold:
            continue
        ranked.append((score, title, candidate_key, candidate_year))

    if not ranked:
        return None
    ranked.sort(key=lambda item: item[0], reverse=True)
    best = ranked[0]
    if len(ranked) > 1:
        second = ranked[1]
        if best[2] != second[2] and best[0] - second[0] < 0.045:
            return None

    return {
        "title": best[1],
        "source": "poster_catalogue",
        "score": round(best[0], 4),
        "year": best[3] or None,
    }

async def resolve_title_correction(query: str) -> dict | None:
    """Resolve a verified alias first, then consult the indexed poster catalogue."""
    alias = resolve_verified_alias(query)
    if alias:
        return alias

    normalized = normalize_title_key(query)
    words = normalized.split()
    if not words or len(words[0]) < 2:
        return None

    # The poster collection has a title_key index. Probe bounded anchored
    # prefixes rather than scanning the collection.
    patterns = [re.compile(r"^" + re.escape(words[0][:2]), re.IGNORECASE)]
    if len(words) > 1 and len(words[0]) >= 3 and len(words[1]) >= 2:
        patterns.append(re.compile(
            r"^" + re.escape(words[0]) + r"\s+" + re.escape(words[1][:2]),
            re.IGNORECASE,
        ))

    async def fetch_catalogue_records():
        from database.poster_db import POSTERS, ensure_poster_indexes
        await ensure_poster_indexes()
        query_filter = {"$or": [{"title_key": pattern} for pattern in patterns]}
        return await (
            POSTERS.find(
                query_filter,
                {"title": 1, "title_key": 1, "year": 1},
            )
            .sort("updated_at", -1)
            .limit(300)
            .to_list(length=300)
        )

    try:
        # Keep the extra catalogue pass bounded so a slow poster DB cannot
        # stall a no-results request or delay the existing fallback.
        records = await asyncio.wait_for(fetch_catalogue_records(), timeout=1.5)
    except asyncio.TimeoutError:
        logger.warning(
            "Title-correction catalogue lookup timed out for %r after 1.5s",
            query,
        )
        return None
    except Exception:
        logger.exception("Title-correction catalogue lookup failed for %r", query)
        return None

    return rank_catalog_candidates(query, records)
