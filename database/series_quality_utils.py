"""Pure helpers for selecting the best available quality per series episode."""


def select_episode_quality_fallback(entries, selected_quality, quality_order):
    """Choose one best file per episode, preferring the requested quality.

    If the requested quality is missing for an episode, choose the nearest
    recognized quality in either direction. If no recognized quality exists
    for that episode, use the largest unknown-quality file. The episode key
    includes the season, so seasons never satisfy each other's gaps.

    For equal-distance quality tiers, prefer the higher resolution. Duplicate
    files at the chosen tier are resolved by largest file size. Non-episode
    entries are retained only when their quality exactly matches the request.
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
        episode_key = entry.get("episode_key")
        quality = str(entry.get("quality") or "").strip().lower()
        size = int(entry.get("size") or 0)

        if episode_key is None:
            if quality == selected:
                exact_quality_non_episode.append(entry)
            continue

        candidate_rank = order.index(quality) if quality in order else None
        current = best_by_episode.get(episode_key)

        if current is None:
            best_by_episode[episode_key] = {
                "entry": entry,
                "rank": candidate_rank,
                "distance": abs(candidate_rank - selected_rank) if candidate_rank is not None else None,
                "size": size,
            }
            continue

        current_rank = current["rank"]
        current_distance = current["distance"]

        # A recognized quality always beats an unknown-quality candidate.
        if candidate_rank is None:
            if current_rank is None and size > current["size"]:
                current.update(entry=entry, size=size)
            continue

        candidate_distance = abs(candidate_rank - selected_rank)
        if current_rank is None:
            best_by_episode[episode_key] = {
                "entry": entry,
                "rank": candidate_rank,
                "distance": candidate_distance,
                "size": size,
            }
            continue

        candidate_is_better = (
            candidate_distance < current_distance
            or (
                candidate_distance == current_distance
                and (
                    candidate_rank > current_rank
                    or (candidate_rank == current_rank and size > current["size"])
                )
            )
        )
        if candidate_is_better:
            best_by_episode[episode_key] = {
                "entry": entry,
                "rank": candidate_rank,
                "distance": candidate_distance,
                "size": size,
            }

    selected_entries = exact_quality_non_episode + [
        item["entry"] for item in best_by_episode.values()
    ]
    return [entry["file"] for entry in selected_entries]
