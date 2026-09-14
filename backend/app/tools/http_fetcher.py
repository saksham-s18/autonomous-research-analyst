"""HTTP source fetcher."""

import httpx

from app.tools.fetch import SourceFetcher


class HttpSourceFetcher(SourceFetcher):
    """Fetch source pages over HTTP."""

    def __init__(
        self,
        timeout: float = 15.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.timeout = timeout
        self._client = client

    async def fetch(self, url: str) -> str:
        """Fetch page content."""

        if self._client is not None:
            response = await self._client.get(
                url,
                headers={
                    "User-Agent": "AutonomousResearchAnalyst/1.0",
                },
            )
            response.raise_for_status()
            return response.text

        async with httpx.AsyncClient(
            timeout=self.timeout,
            follow_redirects=True,
        ) as client:
            response = await client.get(
                url,
                headers={
                    "User-Agent": "AutonomousResearchAnalyst/1.0",
                },
            )

            response.raise_for_status()

            return response.text