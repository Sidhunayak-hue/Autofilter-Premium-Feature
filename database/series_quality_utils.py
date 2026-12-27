"""Pure helpers for selecting the best available quality per series episode."""


def select_episode_quality_fallback(entries, selected_quality, quality_order):
    """Keep selected quality, then fill missing episodes with lower qualities.

    Each entry contains file, episode_key, quality and optionally size.
    episode_key includes the season so different seasons stay separate.
    Higher qualities are never used as fallback. For duplicate files at the
    same quality and episode, the largest file wins. Unparsed entries are
    retained only at the exact selected quality.
    """
    selected = str(selected_quality or "").strip().lower()
    order = [str(value).strip().lower() for value in (quality_order or [])]
    if not selected or selected not in order:
        return [
            entry["file"] for entry in entries
            if str(entry.get("quality") or "").strip().lower() == selected
        ]

    selected_rank = order.index(selected)
    best_by_episode = {}
    exact_quality_non_episode = []

    for entry in entries or []:
        quality = str(entry.get("quality") or "").strip().lower()
        if quality not in order:
            continue
        rank = order.index(quality)
        if rank > selected_rank:
            continue

        episode_key = entry.get("episode_key")
        if episode_key is None:
            if rank == selected_rank:
                exact_quality_non_episode.append(entry)
            continue

        current = best_by_episode.get(episode_key)
        candidate_size = int(entry.get("size") or 0)
        current_size = int(current.get("size") or 0) if current else -1
        if current is None:
            best_by_episode[episode_key] = entry
            continue

        current_rank = order.index(str(current.get("quality") or "").strip().lower())
        if rank > current_rank or (rank == current_rank and candidate_size > current_size):
            best_by_episode[episode_key] = entry

    selected_entries = exact_quality_non_episode + list(best_by_episode.values())
    return [entry["file"] for entry in selected_entries]
