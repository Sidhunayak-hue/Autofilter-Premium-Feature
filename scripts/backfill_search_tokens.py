"""Backfill indexed search tokens for existing media documents.

This script is intentionally never called during bot startup. Run without
--apply to inspect the remaining work. Run with --apply during a quiet period
to create the multikey index and update documents in bounded batches.
"""
from __future__ import annotations

import argparse
import asyncio
import logging

from pymongo import UpdateOne

from database.ia_filterdb import Media, Media2, MULTIPLE_DB
from database.search_query_utils import build_search_tokens

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)
logger = logging.getLogger("search-token-backfill")


async def backfill_collection(name, collection, batch_size, max_batches, apply):
    missing_filter = {"search_tokens": {"$exists": False}}
    remaining = await collection.count_documents(missing_filter)
    logger.info("%s: %s documents still need search tokens", name, remaining)

    if not apply:
        return remaining

    # Index creation is explicit because building a large index can consume
    # database I/O. The operator opts in by passing --apply.
    await collection.create_index(
        [("search_tokens", 1)],
        name="search_tokens_1",
    )

    batches = 0
    updated = 0
    last_id = None

    while max_batches is None or batches < max_batches:
        query = dict(missing_filter)
        if last_id is not None:
            query["_id"] = {"$gt": last_id}

        documents = await (
            collection.find(
                query,
                {"_id": 1, "file_name": 1, "caption": 1},
            )
            .sort("_id", 1)
            .limit(batch_size)
            .to_list(length=batch_size)
        )
        if not documents:
            break

        operations = [
            UpdateOne(
                {"_id": document["_id"], "search_tokens": {"$exists": False}},
                {"$set": {
                    "search_tokens": build_search_tokens(
                        document.get("file_name"),
                        document.get("caption"),
                    )
                }},
            )
            for document in documents
        ]
        result = await collection.bulk_write(operations, ordered=False)
        updated += result.modified_count
        batches += 1
        last_id = documents[-1]["_id"]
        logger.info(
            "%s: batch=%s read=%s updated=%s",
            name, batches, len(documents), result.modified_count,
        )

    remaining = await collection.count_documents(missing_filter)
    logger.info(
        "%s: updated=%s remaining=%s batches=%s",
        name, updated, remaining, batches,
    )
    return remaining


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true",
                        help="create the index and update documents")
    parser.add_argument("--batch-size", type=int, default=250)
    parser.add_argument("--max-batches", type=int, default=None,
                        help="limit work per run; rerun to resume")
    args = parser.parse_args()

    if args.batch_size < 1:
        parser.error("--batch-size must be at least 1")
    if args.max_batches is not None and args.max_batches < 1:
        parser.error("--max-batches must be at least 1")

    collections = [("primary", Media.collection)]
    if MULTIPLE_DB:
        collections.append(("secondary", Media2.collection))

    total_remaining = 0
    for name, collection in collections:
        total_remaining += await backfill_collection(
            name,
            collection,
            args.batch_size,
            args.max_batches,
            args.apply,
        )

    if args.apply:
        logger.info("Backfill run finished; documents remaining=%s", total_remaining)
    else:
        logger.info(
            "Dry run only. Re-run with --apply to create indexes and backfill."
        )


if __name__ == "__main__":
    asyncio.run(main())
