from __future__ import annotations

from typing import Any

from ..cache import RateLimitedHttpClient


LIQUIPEDIA_API = "https://liquipedia.net/leagueoflegends/api.php"
HOST_KEY = "liquipedia.net"


class LiquipediaClient:
    """Polite gzip-enabled Liquipedia API fallback for team page lookup."""

    def __init__(self, http: RateLimitedHttpClient) -> None:
        self.http = http

    async def search_team(self, query: str) -> list[dict[str, Any]]:
        clean = query.strip()
        if not clean:
            return []
        try:
            data = await self.http.get_json(
                LIQUIPEDIA_API,
                host_key=HOST_KEY,
                min_interval_sec=2.5,
                headers={
                    "User-Agent": "RaybetLoLIntel/1.0 (esports-research)",
                    "Accept-Encoding": "gzip",
                },
                params={
                    "action": "opensearch",
                    "search": clean,
                    "limit": "8",
                    "namespace": "0",
                    "format": "json",
                },
                cache_namespace="liquipedia",
                ttl_sec=86400,
            )
            if isinstance(data, list) and len(data) >= 2:
                titles = data[1] or []
                urls = data[3] if len(data) > 3 else [""] * len(titles)
                return [
                    {"title": t, "url": u}
                    for t, u in zip(titles, urls)
                    if isinstance(t, str)
                ]
        except Exception:
            return []
        return []
