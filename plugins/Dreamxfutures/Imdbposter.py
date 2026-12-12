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


async def fetch_image(url, size=(1280, 720), crop_to_fill=False):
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

                if crop_to_fill:
                    canvas = ImageOps.fit(img, size, method=Image.LANCZOS)
                else:
                    # Keep original proportions without stretching.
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
    Prioritizes a landscape backdrop with title/language metadata while keeping
    unlabelled backdrops as a ranked fallback.
    """
    posters = images_data.get("posters") or []
    backdrops = images_data.get("backdrops") or []

    def _lang_tier(img_obj: dict) -> int:
        lang = (img_obj.get("iso_639_1") or "").strip().lower()
        if lang in PREFERRED_TEXT_LANGS:
            return 0  # Preferred language (most likely to include matching title art)
        if lang:
            return 1  # Other tagged language
        return 2      # iso_639_1 is None/empty (can still include title art on TMDB)

    def _lang_priority(img_obj: dict) -> int:
        lang = (img_obj.get("iso_639_1") or "").strip().lower()
        if lang in PREFERRED_TEXT_LANGS:
            return PREFERRED_TEXT_LANGS.index(lang)
        return len(PREFERRED_TEXT_LANGS)

    # 1. Best portrait poster
    valid_posters = [p for p in posters if p.get("file_path")]
    if valid_posters:
        valid_posters.sort(
            key=lambda p: (
                _lang_tier(p),
                _lang_priority(p),
                -(p.get("vote_average") or 0),
                -(p.get("width") or 0),
            )
        )
        best_poster = f"{image_url}/original{valid_posters[0]['file_path']}"
    else:
        best_poster = (
            f"{image_url}/original{fallback_poster_path}"
            if fallback_poster_path
            else None
        )

    # 2. Best landscape backdrop (prefer tagged/titled first, then highest-rated/widest backdrop)
    landscape_backdrops = [
        b for b in backdrops
        if b.get("file_path")
        and (b.get("width") or 16) >= (b.get("height") or 9)
    ]

    if landscape_backdrops:
        landscape_backdrops.sort(
            key=lambda b: (
                _lang_tier(b),
                _lang_priority(b),
                -(b.get("vote_average") or 0),
                -(b.get("width") or 0),
            )
        )
        chosen_backdrop = landscape_backdrops[0]
        best_backdrop = f"{image_url}/original{chosen_backdrop['file_path']}"
        image_type = (
            "landscape_with_title"
            if chosen_backdrop.get("iso_639_1")
            else "landscape_backdrop"
        )
    elif fallback_backdrop_path:
        best_backdrop = f"{image_url}/original{fallback_backdrop_path}"
        image_type = "landscape_fallback"
    else:
        best_backdrop = None
        image_type = "poster_fallback" if best_poster else "none"

    primary_image = best_backdrop or best_poster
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
            'backdrop_url': poster_url,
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
    Prioritizes landscape backdrops with title/language metadata over textless images.
    """

    if not TMDB_API_KEY:
        logger.error("TMDB_API_KEY is missing.")
        return {}

    try:
        search_query = str(query).strip()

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

            # Try original title and title without year.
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

                        similarity = difflib.SequenceMatcher(
                            None,
                            current_query.lower(),
                            title.lower()
                        ).ratio()

                        candidates.append({
                            "item": item,
                            "media_type": media_type,
                            "similarity": similarity
                        })

            if not candidates:
                logger.warning(
                    "TMDB found no poster for: %s",
                    search_query
                )
                return {}

            candidates.sort(
                key=lambda x: (
                    x["similarity"],
                    bool(x["item"].get("backdrop_path") or x["item"].get("poster_path")),
                    x["item"].get("popularity", 0)
                ),
                reverse=True
            )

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
                "backdrop_url": best_backdrop or primary_image,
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