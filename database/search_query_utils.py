"""Pure search-query parsing helpers with regression coverage."""
from __future__ import annotations

import re
import difflib


def normalize_search_punctuation(value: str) -> str:
    """Normalize apostrophes and punctuation like the file indexer does."""
    separators = str.maketrans({
        "'": " ", "’": " ", "‘": " ", "ʼ": " ", "＇": " ",
        ".": " ", "_": " ", "-": " ", ":": " ", "/": " ",
        "\\": " ", "(": " ", ")": " ", "[": " ", "]": " ",
        "{": " ", "}": " ", "+": " ",
    })
    text = str(value or "").casefold().translate(separators)
    return re.sub(r"\s+", " ", text).strip()


_SEARCH_METADATA_WORDS = {
    "hd", "fhd", "uhd", "hdr", "hdr10", "sdr", "sd", "full",
    "audio", "audios", "language", "languages",
    "quality", "resolution", "print", "video", "file", "files",
    "movie", "movies", "series", "episode", "episodes", "ep", "eps",
    "season", "seasons", "esub", "sub", "subs", "subtitle", "subtitles",
    "webrip", "webdl", "bluray", "brrip", "bdrip", "hdrip", "hdcam",
    "hdtc", "camrip", "tvrip", "hdtv", "dvdrip", "dvdscr", "predvd",
    "mkv", "mp4", "avi", "mov", "webm", "aac", "ac3", "eac3", "dts",
    "hevc", "x264", "x265",
    "english", "eng", "hindi", "hin", "telugu", "tel", "thelugu",
    "telgu", "telegu", "tamil", "tam", "thamil", "malayalam", "mal",
    "kannada", "kan", "kannad", "punjabi", "pun", "bengali", "ben",
    "marathi", "mar", "gujarati", "guj", "korean", "kor", "japanese", "jpn",
}


def normalize_search_title_query(query: str) -> str:
    """Remove release, audio, quality, language, and episode-request metadata from a title query."""
    text = str(query or "").casefold()
    text = re.sub(r"(?<!\d)(?:19|20)\d{2}(?!\d)", " ", text)
    text = re.sub(r"\b(?:all\s+)?(?:episodes?|eps?)\b", " ", text)
    text = re.sub(r"\b(?:all\s+)?seasons?\b", " ", text)
    text = re.sub(r"\b(?:one|\d+(?:\.\d+)?)\s*(?:gb|mb)\b", " ", text)
    text = re.sub(r"\blanguage\s+(?:are\s+)?(?:normal|any|all)\b", " ", text)
    text = re.sub(r"\b(?:full\s*hd|high\s+definition)\b", " ", text)
    tokens = normalize_search_punctuation(text).split()
    # These are release/request suffixes, not global stop words: language names
    # and common quality terms can also be genuine words in movie titles
    # ("English Vinglish", "Hindi Medium"). Strip only a trailing metadata run.
    while tokens and tokens[-1] in _SEARCH_METADATA_WORDS:
        tokens.pop()
    return " ".join(tokens)


def build_search_tokens(*values: str | None) -> list[str]:
    """Build deterministic tokens for the MongoDB multikey search index.

    Existing regex matching remains the final relevance check; tokens only
    narrow the candidate set.
    """
    tokens: set[str] = set()
    for value in values:
        normalized = normalize_search_punctuation(value or "")
        tokens.update(normalized.split())
        # Index the season component of compact episode markers (S01E05).
        for marker in re.findall(r"(?<![a-z0-9])s\s*0*(\d{1,2})\s*e(?:p)?\s*0*\d{1,3}(?!\d)", str(value or ""), re.IGNORECASE):
            tokens.add(f"s{int(marker):02d}")
    return sorted(token for token in tokens if token)

def compact_title_key(value: str) -> str:
    """Return a punctuation/whitespace-insensitive key for title identity."""
    normalized = normalize_search_punctuation(str(value or ""))
    return re.sub(r"[^a-z0-9]", "", normalized)


def extract_requested_release_year(query: str) -> str | None:
    """Extract one explicit four-digit release year from a search query."""
    match = re.search(r"(?<!\d)((?:19|20)\d{2})(?!\d)", str(query or ""))
    return match.group(1) if match else None

def extract_requested_language(query: str) -> str | None:
    """Extract a supported language constraint from a Get Files deep link."""
    text = str(query or "").casefold()
    aliases = {
        "telugu": ("telugu", "tel", "thelugu", "telgu", "telegu"),
        "tamil": ("tamil", "tam"),
        "malayalam": ("malayalam", "mal"),
        "kannada": ("kannada", "kan"),
        "english": ("english", "eng"),
        "hindi": ("hindi", "hin"),
        "punjabi": ("punjabi", "pun"),
        "bengali": ("bengali", "ben"),
        "marathi": ("marathi", "mar"),
        "gujarati": ("gujarati", "guj"),
        "korean": ("korean", "kor"),
        "japanese": ("japanese", "jpn"),
    }
    for canonical, tokens in aliases.items():
        pattern = r"(?<![a-z0-9])(?:" + "|".join(re.escape(token) for token in tokens) + r")(?![a-z0-9])"
        if re.search(pattern, text):
            return canonical
    return None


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


def extract_requested_season(value: str) -> int | None:
    """Extract one season marker from a search or /start deep-link payload."""
    text = re.sub(r"[-_]+", " ", str(value or ""))
    match = re.search(
        r"(?<![A-Z0-9])(?:S\s*0*(1[0-9]|20|[1-9])|Season\s*0*(1[0-9]|20|[1-9]))(?![A-Z0-9])",
        text, re.IGNORECASE,
    )
    if match:
        return int(next(group for group in match.groups() if group))

    # A plain trailing number is a common shorthand for a season request:
    # "Vadhandhi 2" means Season 2. However, numbered chapter/part/volume
    # labels belong to the title, not the season selector (e.g. "Lokah Chapter 1").
    # Preserve shorthand only when the number is not attached to such a label.
    bare_season = re.search(r"(?<!\S)(?:0*([1-9]|1[0-9]|20))\s*$", text)
    if bare_season and text[:bare_season.start()].strip():
        title_prefix = text[:bare_season.start()].rstrip()
        if not re.search(
            r"\b(?:chapter|chap|part|volume|vol|book|episode|ep)\s*$",
            title_prefix,
            re.IGNORECASE,
        ):
            return int(bare_season.group(1))
    return None


def is_exact_numbered_movie_title(
    query: str,
    file_title: str,
    file_season: int | None = None,
) -> bool:
    """Identify an exact numbered movie title without confusing it with a season.

    The caller supplies the parsed candidate season. Bare trailing numbers
    remain valid season shorthand unless an exact non-episodic movie title
    exists in the same broad database candidate pool.
    """
    if file_season is not None:
        return False
    normalized_query = " ".join(str(query or "").casefold().split())
    if not re.search(r"(?:^|\s)(?:[1-9]|1[0-9]|20)$", normalized_query):
        return False
    query_key = compact_title_key(normalized_query)
    file_key = compact_title_key(file_title)
    if query_key == file_key:
        return True

    # Some sequel filenames spell the installment as a numbered chapter
    # (for example, the user searches "KGF 2" while the indexed title is
    # "KGF Chapter 2"). Accept only a single recognized label immediately
    # before the same trailing installment number; do not drop arbitrary
    # title words or accept a candidate with season metadata.
    query_tokens = normalize_search_punctuation(normalized_query).split()
    file_tokens = normalize_search_punctuation(file_title).split()
    labels = {"chapter", "chap", "part", "volume", "vol"}
    if (
        len(query_tokens) >= 2
        and len(file_tokens) == len(query_tokens) + 1
        and file_tokens[-1] == query_tokens[-1]
        and file_tokens[-2] in labels
        and file_tokens[:-2] == query_tokens[:-1]
    ):
        return True
    return False


def matches_catalogue_entry_identity(
    entry_title: str,
    entry_year: str | int | None,
    file_title: str,
    file_year: str | int | None,
    *,
    allow_missing_file_year: bool = False,
    ignore_conflicting_file_year: bool = False,
) -> bool:
    """Match picker entries by title and release-year identity.

    By default, a year-qualified entry requires an exact file year. Series
    callers may allow a missing episode-file year and ignore conflicting
    episode metadata because the catalogue entry's year identifies the show.
    """
    normalized_entry_title = " ".join(
        str(entry_title or "").casefold().split()
    )
    normalized_file_title = " ".join(
        str(file_title or "").casefold().split()
    )
    normalized_entry_year = str(entry_year or "").strip()
    normalized_file_year = str(file_year or "").strip()

    # Series catalogue titles may include the release year ("Dark 2017"),
    # while episode filenames commonly contain only the show title ("Dark").
    # The year is checked independently below, so remove it from the title
    # identity only on the series/missing-year-tolerant path.
    if allow_missing_file_year and normalized_entry_year:
        normalized_entry_title = re.sub(
            rf"\s+{re.escape(normalized_entry_year)}$", "",
            normalized_entry_title,
        ).strip()

    if normalized_entry_title and normalized_file_title != normalized_entry_title:
        if not ignore_conflicting_file_year:
            return False
        # For series, the episode filename is not required to reproduce the
        # catalogue title verbatim. Accept a close title when the requested
        # words are still represented (e.g. "Moon Night" -> "Moon Knight",
        # or "Orange is the Black" -> "Orange is the New Black").
        requested_tokens = normalized_entry_title.split()
        indexed_tokens = normalized_file_title.split()
        if not requested_tokens or not indexed_tokens:
            return False
        token_scores = [
            max(
                (difflib.SequenceMatcher(None, token, found).ratio() for found in indexed_tokens),
                default=0.0,
            )
            for token in requested_tokens
        ]
        title_ratio = difflib.SequenceMatcher(
            None, normalized_entry_title, normalized_file_title
        ).ratio()
        if min(token_scores) < 0.72 or title_ratio < 0.72:
            return False
    # A series year identifies the show, not each episode file. When the
    # caller marks a candidate as a series episode, neither missing nor
    # conflicting filename year metadata can reject the title match.
    if normalized_entry_year and not ignore_conflicting_file_year:
        if normalized_file_year and normalized_file_year != normalized_entry_year:
            return False
        if not normalized_file_year and not allow_missing_file_year:
            return False
    return True


def _title_identity_tokens(value: str) -> list[str]:
    """Compare base movie identities without articles or a trailing volume/part label."""
    tokens = normalize_search_punctuation(value).split()
    tokens = [token for token in tokens if token not in {"a", "an", "the"}]
    if (
        len(tokens) >= 2
        and tokens[-2] in {"vol", "volume", "part", "chapter"}
        and (tokens[-1].isdigit() or tokens[-1] in {"i", "ii", "iii", "iv", "v"})
    ):
        tokens = tokens[:-2]
    return tokens


def _single_edit_distance(left: str, right: str) -> int:
    """Return Levenshtein distance, stopping once it exceeds one edit."""
    if abs(len(left) - len(right)) > 1:
        return 2
    previous = list(range(len(right) + 1))
    for i, left_char in enumerate(left, 1):
        current = [i]
        row_min = i
        for j, right_char in enumerate(right, 1):
            cost = 0 if left_char == right_char else 1
            value = min(
                current[j - 1] + 1,
                previous[j] + 1,
                previous[j - 1] + cost,
            )
            current.append(value)
            row_min = min(row_min, value)
        if row_min > 1:
            return 2
        previous = current
    return previous[-1]


def matches_requested_title_year(
    query_title: str,
    query_year: str,
    file_title: str,
    file_year: str,
    *,
    allow_missing_file_year: bool = False,
    ignore_conflicting_file_year: bool = False,
) -> bool:
    """Match title identity while treating a series year as optional metadata."""
    query_title = re.sub(r"\s+", " ", str(query_title or "").casefold()).strip()
    file_title = re.sub(r"\s+", " ", str(file_title or "").casefold()).strip()
    # Telegram's indexed filename may abbreviate the final word in a known
    # sequel subtitle ("Generation" -> "Gen"). Expand this exact standalone
    # abbreviation on both sides before title identity checks; do not accept a
    # title that drops the word entirely ("The Next" is not "The Next Gen").
    query_title = re.sub(r"(?<![a-z0-9])gen(?![a-z0-9])", "generation", query_title)
    file_title = re.sub(r"(?<![a-z0-9])gen(?![a-z0-9])", "generation", file_title)
    query_year = str(query_year or "").strip()
    file_year = str(file_year or "").strip()
    if query_year:
        # Series years identify the show, but episode files may carry a
        # different/incorrect year or omit it entirely. Callers may therefore
        # treat the year as a hint while still requiring the title identity.
        if file_year and file_year != query_year and not ignore_conflicting_file_year:
            return False
        if not file_year and not allow_missing_file_year:
            return False
        # Indexed filenames may prefix a canonical title with a short label
        # (e.g. "Batman the Dark Knight"), append a subtitle, or include a
        # franchise installment number (e.g. "Pirates of the Caribbean 1:
        # Curse of the Black Pearl"). Permit only a standalone 1–5 marker
        # between requested title tokens; do not ignore arbitrary words.
        query_tokens = query_title.split()
        if not query_tokens:
            return False

        # Movie uploads may omit an article from the request and append a
        # volume/part suffix to the indexed filename. The release year has
        # already been checked above, so compare these narrowly normalized
        # base identities before applying the stricter fallback rules.
        query_identity = _title_identity_tokens(query_title)
        file_identity = _title_identity_tokens(file_title)
        if query_identity and query_identity == file_identity:
            return True

        # Series episode filenames are often incomplete or slightly
        # different from the canonical show title. For series candidates,
        # require the requested words to be represented by close indexed
        # tokens, but allow extra canonical words (e.g. "Orange is the Black"
        # -> "Orange is the New Black") and small spelling differences
        # (e.g. "Moon Night" -> "Moon Knight"). Keep this series-only so
        # movie title/year matching remains strict.
        file_tokens = file_title.split()
        if ignore_conflicting_file_year:
            token_scores = [
                max(
                    (difflib.SequenceMatcher(None, token, found).ratio() for found in file_tokens),
                    default=0.0,
                )
                for token in query_tokens
            ]
            title_ratio = difflib.SequenceMatcher(
                None, query_title, file_title
            ).ratio()
            if token_scores and min(token_scores) >= 0.72 and title_ratio >= 0.72:
                return True

        # One verified catalogue title has a stable shortened index form:
        # "The Further Mis-Adventures of Cliff Booth" is stored as
        # "The Further Mis Adventures of Cliff". Keep this exception exact
        # (both complete normalized strings and the release year are checked)
        # rather than allowing arbitrary missing trailing title words.
        known_shortened_titles = {
            "the further mis adventures of cliff booth":
                "the further mis adventures of cliff",
        }
        if known_shortened_titles.get(query_title) == file_title:
            return True

        # Some Telegram indexes store a shortened filename that omits the
        # sequel's trailing Roman numeral (e.g. "Leatherface Texas Chainsaw
        # Massacre" for "Leatherface Texas Chainsaw Massacre III"). Permit
        # only an exact base-title match for a trailing I–V marker. This is
        # deliberately narrower than fuzzy matching and keeps the year check
        # above mandatory.
        roman_sequel = {"i", "ii", "iii", "iv", "v"}
        if (
            query_tokens[-1] in roman_sequel
            and file_title == " ".join(query_tokens[:-1])
        ):
            return True

        # Telegram filenames can be cut off at the end of a title while
        # retaining the release year (e.g. "Sunrise on the Reap" for
        # "Sunrise on the Reaping"). Accept only a final-token prefix of at
        # least four characters, with every preceding title token identical.
        # This is deliberately one-way and limited to the final word so it
        # cannot turn broad partial-title searches into unrelated matches.
        file_tokens = file_title.split()
        if (
            len(file_tokens) == len(query_tokens)
            and len(file_tokens) >= 2
            and file_tokens[:-1] == query_tokens[:-1]
            and len(file_tokens[-1]) >= 4
            and query_tokens[-1].startswith(file_tokens[-1])
        ):
            return True

        flexible_title = r" ".join(
            re.escape(token) for token in query_tokens
        )
        flexible_title = flexible_title.replace(
            r" ", r"(?: [1-5])? "
        )
        title_pattern = rf"(?:^| ){flexible_title}(?: |$)"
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
