def _clean_poster_title(raw_query: str) -> str:
    q = re.sub(r"<[^>]+>", " ", raw_query or "")
    q = re.sub(r"@\S+", " ", q)
    q = re.sub(
        r"\b(s\d{1,2}\s*e\d{1,3}|s\d{1,2}|season\s*\d+|360p|480p|540p|720p|1080p|1440p|2160p|4k|"
        r"web\s*dl|webrip|bluray|brrip|hdrip|esub|hindi|tamil|telugu|malayalam|kannada|english)\b",
        " ",
        q,
        flags=re.IGNORECASE,
    )
    q = re.sub(r"\s+", " ", q).strip()
    return q or (raw_query or "").strip()


async def send_result_message(message, query_text: str, caption: str, reply_markup):
    poster_url = await get_search_poster_url(query_text)
    if poster_url and len(caption) <= 1024:
        try:
            return await message.reply_photo(
                photo=poster_url,
                caption=caption,
                reply_markup=reply_markup,
                parse_mode=enums.ParseMode.HTML,
            )
        except Exception as e:
            logger.warning("reply_photo failed for '%s', falling back to text: %s", query_text, e)

    return await message.reply_text(
        text=caption,
        reply_markup=reply_markup,
        parse_mode=enums.ParseMode.HTML,
    )