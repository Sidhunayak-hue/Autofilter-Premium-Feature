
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
    Priority:
    1. Landscape TMDB backdrop.
    2. Original portrait TMDB poster as fallback.

    No artificial title text or image overlays.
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

                        # Accept results with either image type.
                        if not (
                            item.get("backdrop_path")
                            or item.get("poster_path")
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

            # First select the closest title match.
            # For similarly matching titles, prefer landscape artwork.
            candidates.sort(
                key=lambda x: (
                    x["similarity"],
                    bool(x["item"].get("backdrop_path")),
                    x["item"].get("popularity", 0)
                ),
                reverse=True
            )

            selected = candidates[0]

            item = selected["item"]
            media_type = selected["media_type"]

            title = (
                item.get("name")
                if media_type == "tv"
                else item.get("title")
            )

            poster_path = item.get("poster_path")
            backdrop_path = item.get("backdrop_path")

            # LANDSCAPE FIRST.
            # Use portrait only when landscape is unavailable.
            if backdrop_path:
                poster = f"{image_url}/original{backdrop_path}"
                image_type = "landscape"

            elif poster_path:
                poster = f"{image_url}/original{poster_path}"
                image_type = "portrait_fallback"

            else:
                poster = None
                image_type = "none"

            # Keep the original landscape backdrop separately.
            backdrop = (
                f"{image_url}/original{backdrop_path}"
                if backdrop_path
                else None
            )

            # Keep the original portrait poster separately.
            original_poster = (
                f"{image_url}/original{poster_path}"
                if poster_path
                else None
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

            tmdb_id = item.get("id")

            if media_type == "tv":
                tmdb_url = (
                    f"https://www.themoviedb.org/tv/{tmdb_id}"
                )

            else:
                tmdb_url = (
                    f"https://www.themoviedb.org/movie/{tmdb_id}"
                )

            details = {
                "title": title,
                "localized_title": title,
                "year": year,
                "release_date": release_date,
                "rating": item.get("vote_average", 0),
                "votes": item.get("vote_count", 0),
                "plot": item.get("overview"),

                # Main image: landscape preferred.
                "poster_url": poster,

                # Additional image URLs.
                "backdrop_url": backdrop,
                "original_poster_url": original_poster,

                "image_type": image_type,

                "tmdb_id": tmdb_id,
                "tmdb_url": tmdb_url,
                "url": tmdb_url,

                "kind": (
                    "tv series"
                    if media_type == "tv"
                    else "movie"
                ),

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
                "tagline": None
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
