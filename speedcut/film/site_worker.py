"""Isolated last30days adapters. No user input in executable paths or network destinations."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
import json
import os
import sys
import time


def search(site, keyword):
    from lib import web_search_keyless

    today = date.today()
    dates = ((today - timedelta(days=30)).isoformat(), today.isoformat())
    key = os.getenv("SCRAPECREATORS_API_KEY")
    rows = []
    try:
        if site == "news.ycombinator.com":
            from lib import hackernews
            hits = hackernews.search_hackernews(keyword, *dates, "quick").get("hits", [])
            rows = [{"title": h["title"], "url": f"https://news.ycombinator.com/item?id={h['objectID']}"} for h in hits]
        elif site == "reddit.com":
            from lib import reddit_search
            rows = reddit_search.search(keyword, "quick", from_date=dates[0], to_date=dates[1],
                                        deadline=time.monotonic() + 10)
        elif site == "threads.com" and key:
            from lib import threads
            rows = threads.search_threads(keyword, *dates, "quick", token=key)["items"]
        elif site == "instagram.com" and key:
            from lib import instagram
            rows = instagram.search_instagram(keyword, *dates, "quick", token=key)["items"]
    except Exception:
        # A provider failure must not discard unrelated results.
        rows = []
    if not rows:
        rows, _ = web_search_keyless.keyless_search(f"site:{site} {keyword}", dates, {}, freshness="month",
                                                     deadline_monotonic=time.monotonic() + 8)
    return [{"title": row.get("title") or row.get("text") or row.get("caption"), "url": row.get("url")}
            for row in rows[:10]]


if __name__ == "__main__":
    sys.path.insert(0, sys.argv[1])
    sites, keywords = json.load(sys.stdin)
    with ThreadPoolExecutor(max_workers=6) as pool:
        tasks = [pool.submit(search, site, keywords) for site in sites]
        results = []
        for task in tasks:
            if not task.exception():
                results.extend(task.result())
    print(json.dumps(results))
