import re
import difflib
import aiohttp
import warnings
import logging

from io import BytesIO
from PIL import Image, ImageOps
from info import DREAMXBOTZ_IMAGE_FETCH, TMDB_API_KEY
from imdb import Cinemagoer


logger = logging.getLogger(__name__)
ia = Cinemagoer()
LONG_IMDB_DESCRIPTION = False

PREFERRED_TEXT_LANGS = ("en", "te", "ta", "hi", "kn", "ml")


def list_to_str(lst):
    if lst:
        return ", ".join(map(str, lst))
    return ""


Image.MAX_IMAGE_PIXELS = None
warnings.simplefilter("ignore", Image.DecompressionBombWarning)


async def fetch_image(url, size=(1280, 720)):
    if not DREAMXBOTZ_IMAGE_FETCH:
        logger.info("Image fetching is disabled.")
        return None

    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(url) as response:
                if response.status != 200:
                    logger.error(
                        "Failed to fetch image: %s",
                        response.status
                    )
                    return None

                data = await response.read()
                img = Image.open(BytesIO(data)).convert("RGB")

                # Keep original proportions.
                # Fit the image inside a landscape canvas without stretching.
                img.thumbnail(size, Image.LANCZOS)

                canvas = Image.new("RGB", size, (0, 0, 0))

                x = (size[0] - img.width) // 2
                y = (size[1] - img.height) // 2

                canvas.paste(img, (x, y))

                out = BytesIO()
                canvas.save(out, format="JPEG", quality=90)
                out.seek(0)

                return out

    except aiohttp.ClientError as e:
        logger.error("HTTP request error in fetch_image: %s", e)

    except IOError as e:
        logger.error("I/O error in fetch_image: %s", e)

    except Exception as e:
        logger.exception("Unexpected error in fetch_image: %s", e)

    return None


def _pick_best_tmdb_images(
    images_data: dict,
    fallback_poster_path: str | None,
    fallback_backdrop_path: str | None,
    image_url: str,
):
    """
    Return (primary_image_url, best_poster_url, best_backdrop_url, image_type).
    Prioritizes TMDB images with non-null iso_639_1 (which contain title text/logos).
    """
    posters = images_data.get("posters") or []
    backdrops = images_data.get("backdrops") or []

    def _lang_rank(img_obj: dict) -> int:
        lang = (img_obj.get("iso_639_1") or "").lower()
        if not lang:
            return 999  # Unlabelled / textless artwork
        if lang in PREFERRED_TEXT_LANGS:
            return PREFERRED_TEXT_LANGS.index(lang)
        return len(PREFERRED_TEXT_LANGS) + 1

    # 1. Best portrait poster with title text
    text_posters = [p for p in posters if p.get("file_path") and p.get("iso_639_1")]
    if text_posters:
        text_posters.sort(
            key=lambda p: (
                _lang_rank(p),
                -(p.get("vote_average") or 0),
                -(p.get("width") or 0),
            )
        )
        best_poster = f"{image_url}/original{text_posters[0]['file_path']}"
    elif posters:
        any_posters = sorted(
            [p for p in posters if p.get("file_path")],
            key=lambda p: (-(p.get("vote_average") or 0), -(p.get("width") or 0)),
        )
        best_poster = f"{image_url}/original{any_posters[0]['file_path']}" if any_posters else None
    else:
        best_poster = f"{image_url}/original{fallback_poster_path}" if fallback_poster_path else None

    # 2. Best 16:9 landscape backdrop with title logo (iso_639_1 present)
    text_backdrops = [b for b in backdrops if b.get("file_path") and b.get("iso_639_1")]
    if text_backdrops:
        text_backdrops.sort(
            key=lambda b: (
                _lang_rank(b),
                -(b.get("vote_average") or 0),
                -(b.get("width") or 0),
            )
        )
        best_backdrop = f"{image_url}/original{text_backdrops[0]['file_path']}"
        image_type = "landscape_with_title"
    else:
        best_backdrop = None
        image_type = "poster_with_title" if text_posters else "fallback"

    # Prefer a title-bearing landscape backdrop first, then a title poster,
    # avoiding textless backdrop_path whenever possible.
    primary_image = best_backdrop or best_poster or (
        f"{image_url}/original{fallback_backdrop_path}" if fallback_backdrop_path else None
    )

    return primary_image, best_poster, best_backdrop, image_type


async def get_movie_details(query, id=False, file=None):
    try:
        if not id:
            query = query.strip().lower()
            title = query

            year = re.findall(r'[1-2]\d{3}$', query, re.IGNORECASE)

            if year:
                year = list_to_str(year[:1])
                title = query.replace(year, "").strip()

            elif file is not None:
                year = re.findall(r'[1-2]\d{3}', file, re.IGNORECASE)

                if year:
                    year = list_to_str(year[:1])

            else:
                year = None

            movieid = ia.search_movie(title.lower(), results=10)

            if not movieid:
                return None

            if year:
                filtered = list(
                    filter(
                        lambda k: str(k.get('year')) == str(year),
                        movieid
                    )
                )

                if not filtered:
                    filtered = movieid

            else:
                filtered = movieid

            movieid = list(
                filter(
                    lambda k: k.get('kind') in ['movie', 'tv series'],
                    filtered
                )
            )

            if not movieid:
                movieid = filtered

            movieid = movieid[0].movieID

        else:
            movieid = query

        movie = ia.get_movie(movieid)
        ia.update(movie, info=['main', 'vote details'])

        if movie.get("original air date"):
            date = movie["original air date"]

        elif movie.get("year"):
            date = movie.get("year")

        else:
            date = "N/A"

        plot = movie.get('plot')

        if plot and len(plot) > 0:
            plot = plot[0]

        else:
            plot = movie.get('plot outline')

        if plot and len(plot) > 800:
            plot = plot[:800] + "..."

        poster_url = movie.get('full-size cover url')

        return {
            'title': movie.get('title'),
            'votes': movie.get('votes'),
            "aka": list_to_str(movie.get("akas")),
            "seasons": movie.get("number of seasons"),
            "box_office": movie.get('box office'),
            'localized_title': movie.get('localized title'),
            'kind': movie.get("kind"),
            "imdb_id": f"tt{movie.get('imdbID')}",
            "cast": list_to_str(movie.get("cast")),
            "runtime": list_to_str(movie.get("runtimes")),
            "countries": list_to_str(movie.get("countries")),
            "certificates": list_to_str(movie.get("certificates")),
            "languages": list_to_str(movie.get("languages")),
            "director": list_to_str(movie.get("director")),
            "writer": list_to_str(movie.get("writer")),
            "producer": list_to_str(movie.get("producer")),
            "composer": list_to_str(movie.get("composer")),
            "cinematographer": list_to_str(movie.get("cinematographer")),
            "music_team": list_to_str(movie.get("music department")),
            "distributors": list_to_str(movie.get("distributors")),
            'release_date': date,
            'year': movie.get('year'),
            'genres': list_to_str(movie.get("genres")),
            'poster_url': poster_url,
            'plot': plot,
            'rating': str(movie.get("rating", "N/A")),
            'url': f'https://www.imdb.com/title/tt{movieid}'
        }

    except Exception as e:
        logger.error("An error occurred in get_movie_details: %s", e)
        return None


async def get_movie_detailsx(query, id=False, file=None):
    """
    Direct TMDB API integration.

    Supports movies and TV series.
    Prioritizes posters/backdrops with title text (iso_639_1 present) over textless images.
    """

    if not TMDB_API_KEY:
        logger.error("TMDB_API_KEY is missing.")
        return {}

    try:
        search_query = str(query).strip()

        # Extract release precision from the query or source filename before
        # cleaning it. Supports YYYY, YYYY-MM, YYYY-MM-DD and month-name dates.
        date_source = f"{search_query} {file or ''}"
        release_hint = {"year": None, "month": None, "day": None}
        iso_date = re.search(r"\b((?:19|20)\d{2})(?:[-/.](0?[1-9]|1[0-2]))?(?:[-/.](0?[1-9]|[12]\d|3[01]))?\b", date_source)
        if iso_date:
            release_hint["year"] = int(iso_date.group(1))
            if iso_date.group(2):
                release_hint["month"] = int(iso_date.group(2))
            if iso_date.group(3):
                release_hint["day"] = int(iso_date.group(3))
        else:
            month_match = re.search(
                r"\b(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\s+(19|20)\d{2}\b",
                date_source, re.IGNORECASE
            )
            if month_match:
                month_names = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
                release_hint["month"] = month_names.index(month_match.group(1)[:3].lower()) + 1
                release_hint["year"] = int(re.search(r"(?:19|20)\d{2}", month_match.group(0)).group(0))
            else:
                year_match = re.search(r"\b((?:19|20)\d{2})\b", date_source)
                if year_match:
                    release_hint["year"] = int(year_match.group(1))

        # Remove date tokens from the title query after retaining them as metadata.
        search_query = re.sub(
            r"\b(?:19|20)\d{2}(?:[-/.](?:0?[1-9]|1[0-2]))?(?:[-/.](?:0?[1-9]|[12]\d|3[01]))?\b",
            " ", search_query
        )
        search_query = re.sub(
            r"\b(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\s+(?:19|20)\d{2}\b",
            " ", search_query, flags=re.IGNORECASE
        ).strip()

        # Remove episode information.
        search_query = re.sub(
            r'\s+S\d{1,2}\s*E\d{1,3}.*$',
            '',
            search_query,
            flags=re.IGNORECASE
        )

        search_query = re.sub(
            r'\s+Season\s*\d+\s*Episode\s*\d+.*$',
            '',
            search_query,
            flags=re.IGNORECASE
        )

        # Remove video extensions.
        search_query = re.sub(
            r'\.(mkv|mp4|avi|mov|webm)$',
            '',
            search_query,
            flags=re.IGNORECASE
        )

        # Remove common filename prefixes.
        search_query = re.sub(
            r'^(?:ofcl|official)\s*[-:|]+\s*',
            '',
            search_query,
            flags=re.IGNORECASE
        ).strip()

        if not search_query:
            return {}

        # Detect TV episode filenames.
        is_episode = bool(
            re.search(
                r'\bS\d{1,2}\s*E\d{1,3}\b',
                str(query),
                re.IGNORECASE
            )
            or re.search(
                r'\bSeason\s*\d+\s*Episode\s*\d+',
                str(query),
                re.IGNORECASE
            )
        )

        base_url = "https://api.themoviedb.org/3"
        image_url = "https://image.tmdb.org/t/p"

        timeout = aiohttp.ClientTimeout(total=20)

        async with aiohttp.ClientSession(
            timeout=timeout
        ) as session:

            # Search TV first for episodes, otherwise movies first.
            endpoints = (
                ["tv", "movie"] if is_episode
                else ["movie", "tv"]
            )

            # Known subtitle-to-parent aliases are explicit and constrained
            # by media type/year. This handles the original Spartacus series
            # without accepting its unrelated Motion Comic.
            def _normalise_match_title(value):
                return re.sub(r"[^a-z0-9]+", "", str(value or "").casefold())

            title_aliases = {
                "spartacusbloodandsand": {
                    "search": "Spartacus",
                    "title": "Spartacus",
                    "media_type": "tv",
                    "year": "2010",
                },
            }
            known_alias = title_aliases.get(_normalise_match_title(search_query))
            if known_alias and (
                not release_hint["year"]
                or release_hint["year"] == int(known_alias["year"])
            ):
                search_queries = [search_query, known_alias["search"]]
            else:
                search_queries = [
                    search_query,
                    re.sub(
                        r'\b(19|20)\d{2}\b',
                        '',
                        search_query
                    ).strip()
                ]

            search_queries = list(
                dict.fromkeys(
                    q for q in search_queries if q
                )
            )

            candidates = []

            for media_type in endpoints:

                for current_query in search_queries:

                    url = f"{base_url}/search/{media_type}"

                    params = {
                        "api_key": TMDB_API_KEY,
                        "query": current_query,
                        "language": "en-US",
                        "include_adult": "false",
                        "page": 1
                    }
                    # Narrow TMDB's search when the filename/query supplies a year.
                    if release_hint["year"]:
                        params[
                            "first_air_date_year" if media_type == "tv"
                            else "primary_release_year"
                        ] = release_hint["year"]

                    async with session.get(
                        url,
                        params=params
                    ) as response:

                        if response.status != 200:
                            logger.error(
                                "TMDB %s search failed: %s",
                                media_type,
                                response.status
                            )
                            continue

                        data = await response.json()

                    results = data.get("results", [])

                    logger.info(
                        "TMDB search: %s | %s | %s results",
                        media_type,
                        current_query,
                        len(results)
                    )

                    for item in results:

                        title = (
                            item.get("name")
                            if media_type == "tv"
                            else item.get("title")
                        )

                        if not title:
                            continue

                        if not (
                            item.get("poster_path")
                            or item.get("backdrop_path")
                        ):
                            continue

                        # Reject weak fuzzy matches, except for the explicit
                        # parent-title alias above, which is tightly scoped.
                        query_key = _normalise_match_title(search_query)
                        candidate_key = _normalise_match_title(title)
                        if not query_key or not candidate_key:
                            continue

                        candidate_date = (
                            item.get("first_air_date")
                            if media_type == "tv"
                            else item.get("release_date")
                        ) or ""
                        candidate_year = candidate_date[:4] if re.match(r"^\d{4}", candidate_date) else None
                        alias_match = bool(
                            known_alias
                            and media_type == known_alias["media_type"]
                            and candidate_key == _normalise_match_title(known_alias["title"])
                            and candidate_year == known_alias["year"]
                            and (
                                not release_hint["year"]
                                or release_hint["year"] == int(known_alias["year"])
                            )
                        )

                        similarity = difflib.SequenceMatcher(
                            None,
                            query_key,
                            candidate_key
                        ).ratio()

                        length_ratio = (
                            min(len(query_key), len(candidate_key))
                            / max(len(query_key), len(candidate_key))
                        )
                        exact_title_match = query_key == candidate_key
                        strong_fuzzy_match = (
                            len(query_key) >= 6
                            and len(candidate_key) >= 6
                            and similarity >= 0.92
                            and length_ratio >= 0.85
                        )
                        if not (exact_title_match or strong_fuzzy_match or alias_match):
                            logger.info(
                                "TMDB poster candidate rejected: query=%r candidate=%r similarity=%.3f length_ratio=%.3f alias_match=%s",
                                search_query,
                                title,
                                similarity,
                                length_ratio,
                                alias_match,
                            )
                            continue

                        if alias_match:
                            similarity = 0.96
                            logger.info(
                                "TMDB known title alias accepted: query=%r candidate=%r media_type=%s year=%s",
                                search_query, title, media_type, candidate_year,
                            )

                        date_score = 0
                        if release_hint["year"]:
                            candidate_year_number = int(candidate_date[:4]) if re.match(r"^\d{4}", candidate_date) else None
                            if candidate_year_number == release_hint["year"]:
                                date_score += 0.30
                                if release_hint["month"]:
                                    candidate_month = int(candidate_date[5:7]) if len(candidate_date) >= 7 and candidate_date[5:7].isdigit() else None
                                    if candidate_month == release_hint["month"]:
                                        date_score += 0.20
                                        if release_hint["day"]:
                                            candidate_day = int(candidate_date[8:10]) if len(candidate_date) >= 10 and candidate_date[8:10].isdigit() else None
                                            if candidate_day == release_hint["day"]:
                                                date_score += 0.25
                                            elif candidate_day is not None:
                                                date_score -= 0.15
                                    elif candidate_month is not None:
                                        date_score -= 0.20
                            elif candidate_year is not None:
                                # A different release year is a strong mismatch, not a weak preference.
                                date_score -= 0.75

                        candidates.append({
                            "item": item,
                            "media_type": media_type,
                            "similarity": similarity,
                            "date_score": date_score,
                            "match_score": similarity + date_score
                        })

            if not candidates:
                logger.warning(
                    "TMDB found no poster for: %s",
                    search_query
                )
                return {}

            candidates.sort(
                key=lambda x: (
                    x["match_score"],
                    x["similarity"],
                    bool(x["item"].get("poster_path")),
                    x["item"].get("popularity", 0)
                ),
                reverse=True
            )

            # If a year/month/day was explicitly supplied, do not silently
            # return a different dated title when no candidate matches it.
            if release_hint["year"] and candidates[0]["date_score"] < 0:
                logger.warning(
                    "TMDB date mismatch for '%s' (requested %s): best candidate %s",
                    search_query, release_hint, candidates[0]["item"].get("release_date")
                    or candidates[0]["item"].get("first_air_date")
                )
                return {}

            selected = candidates[0]

            item = selected["item"]
            media_type = selected["media_type"]
            tmdb_id = item.get("id")

            title = (
                item.get("name")
                if media_type == "tv"
                else item.get("title")
            )

            poster_path = item.get("poster_path")
            backdrop_path = item.get("backdrop_path")

            images_data = {}
            if tmdb_id:
                try:
                    images_url = f"{base_url}/{media_type}/{tmdb_id}/images"
                    async with session.get(
                        images_url,
                        params={"api_key": TMDB_API_KEY}
                    ) as img_resp:
                        if img_resp.status == 200:
                            images_data = await img_resp.json()
                except Exception as img_err:
                    logger.warning(
                        "TMDB images fetch failed for %s/%s: %s",
                        media_type,
                        tmdb_id,
                        img_err
                    )

            primary_image, best_poster, best_backdrop, image_type = _pick_best_tmdb_images(
                images_data=images_data,
                fallback_poster_path=poster_path,
                fallback_backdrop_path=backdrop_path,
                image_url=image_url,
            )

            release_date = (
                item.get("first_air_date")
                if media_type == "tv"
                else item.get("release_date")
            )

            year = (
                release_date[:4]
                if release_date and len(release_date) >= 4
                else None
            )

            tmdb_url = (
                f"https://www.themoviedb.org/tv/{tmdb_id}"
                if media_type == "tv"
                else f"https://www.themoviedb.org/movie/{tmdb_id}"
            )

            details = {
                "title": title,
                "localized_title": title,
                "year": year,
                "release_date": release_date,
                "rating": item.get("vote_average", 0),
                "votes": item.get("vote_count", 0),
                "plot": item.get("overview"),
                "poster_url": primary_image,
                "backdrop_url": best_backdrop,
                "original_poster_url": best_poster,
                "image_type": image_type,
                "tmdb_id": tmdb_id,
                "tmdb_url": tmdb_url,
                "url": tmdb_url,
                "kind": "tv series" if media_type == "tv" else "movie",
                "genres": [],
                "languages": [],
                "countries": [],
                "cast": [],
                "director": [],
                "writer": [],
                "runtime": None,
                "certificates": None,
                "box_office": None,
                "imdb_id": None,
                "tagline": None,
            }

            logger.info(
                "TMDB image selected: %s (%s) - %s | Type: %s",
                title,
                year,
                media_type,
                image_type
            )

            return details

    except Exception as e:
        logger.exception(
            "Direct TMDB lookup failed for %s: %s",
            query,
            e
        )

        return {}