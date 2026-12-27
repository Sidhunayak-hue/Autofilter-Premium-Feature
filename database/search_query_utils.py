"""Pure search-query parsing helpers with regression coverage."""
from __future__ import annotations

import re


def extract_requested_release_year(query: str) -> str | None:
    """Extract one explicit four-digit release year from a search query."""
    match = re.search(r"(?<!\d)((?:19|20)\d{2})(?!\d)", str(query or ""))
    return match.group(1) if match else None


def extract_multi_season_request(value: str) -> tuple[list[int], str]:
    """Extract explicit season lists without interpreting quality digits as seasons."""
    text = str(value or "")
    patterns = (
        re.compile(
            r"\bseasons?\s*0*(\d{1,2})(?!\d)"
            r"(?P<tail>(?:\s*(?:,|&|\+|and|or)?\s*"
            r"(?:seasons?\s*)?0*(\d{1,2})(?!\d))+)",
            re.IGNORECASE,
        ),
        re.compile(
            r"(?<![A-Z0-9])S\s*0*(\d{1,2})(?!\d)"
            r"(?P<tail>(?:\s*(?:,|&|\+|and|or)?\s*"
            r"(?:S\s*)?0*(\d{1,2})(?!\d))+)",
            re.IGNORECASE,
        ),
    )
    for pattern in patterns:
        match = pattern.search(text)
        if not match:
            continue
        numbers = [int(n) for n in re.findall(r"\d{1,2}", match.group(0))]
        seasons = sorted({n for n in numbers if 1 <= n <= 20})
        if len(seasons) < 2:
            continue
        title = re.sub(
            r"\s+", " ", text[:match.start()] + " " + text[match.end():]
        ).strip(" ,&+.-_")
        if title:
            return seasons, title
    return [], text


def matches_requested_title_year(
    query_title: str,
    query_year: str,
    file_title: str,
    file_year: str,
) -> bool:
    """A year-qualified title must match the exact parsed title identity."""
    query_title = re.sub(r"\s+", " ", str(query_title or "").casefold()).strip()
    file_title = re.sub(r"\s+", " ", str(file_title or "").casefold()).strip()
    query_year = str(query_year or "").strip()
    file_year = str(file_year or "").strip()
    if query_year:
        # A requested release year must be verified from the indexed file.
        # Missing filename years are ambiguous (e.g. multiple Joker releases),
        # so never treat an unlabelled file as a confirmed year match.
        if not file_year or file_year != query_year:
            return False
        # Indexed filenames may prefix the canonical title with a character/
        # franchise label (e.g. "Batman the Dark Knight 2008"), or append a
        # subtitle (e.g. "Pirates of the Caribbean: The Curse of the Black Pearl").
        # Accept the complete requested phrase at token boundaries anywhere in
        # the parsed title, but only after the exact release year is verified.
        title_pattern = rf"(?:^| ){re.escape(query_title)}(?: |$)"
        title_match = re.search(title_pattern, file_title)
        if not title_match:
            return False
        # Permit a short leading label (e.g. "Batman") but not a query
        # buried deep inside an unrelated title/description.
        leading_words = file_title[:title_match.start()].strip().split()
        if len(leading_words) > 2:
            return False
    return True


def is_plausible_release_year(year: str | int, current_year: int | None = None, max_future_years: int = 2) -> bool:
    """Reject nonsensical far-future release years while allowing upcoming titles."""
    from datetime import datetime

    try:
        value = int(str(year).strip())
    except (TypeError, ValueError):
        return False
    if value < 1888:
        return False
    now_year = int(current_year if current_year is not None else datetime.now().year)
    return value <= now_year + max(0, int(max_future_years))
