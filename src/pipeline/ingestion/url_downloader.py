"""
Async URL Downloader
Downloads policy documents from a manifest of URLs using httpx with
per-domain rate limiting, retries, and content-type detection.
"""

import asyncio
import hashlib
import json
import logging
import re
import time
from pathlib import Path
from typing import Dict, Any, List, Optional
from urllib.parse import urlparse

import httpx

logger = logging.getLogger(__name__)

# Content-Type to file extension mapping
CONTENT_TYPE_MAP = {
    "application/pdf": ".pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
    "application/msword": ".doc",
    "text/html": ".html",
    "text/plain": ".txt",
    "text/csv": ".csv",
    "application/json": ".json",
}


class URLDownloader:
    """Async downloader for policy document URLs with per-domain rate limiting."""

    def __init__(
        self,
        download_dir: str = "data/raw",
        concurrency_per_domain: int = 2,
        timeout_seconds: int = 30,
        max_retries: int = 3,
        user_agent: str = "ARCTIC-PolicyBot/5.0 (Academic Research; GMU DAEN Capstone)",
    ):
        self.download_dir = Path(download_dir)
        self.concurrency_per_domain = concurrency_per_domain
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries
        self.user_agent = user_agent
        self._domain_semaphores: Dict[str, asyncio.Semaphore] = {}
        self._results: List[Dict[str, Any]] = []

    def download_all(self, manifest: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """
        Synchronous wrapper to download all URLs in a manifest.

        Args:
            manifest: List of manifest entries with 'url' key.

        Returns:
            List of result dicts with download status for each URL.
        """
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        
        if loop and loop.is_running():
            # Already inside an async context (e.g. FastAPI) — run in a new thread
            import concurrent.futures
            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                return pool.submit(asyncio.run, self._download_all_async(manifest)).result()
        else:
            return asyncio.run(self._download_all_async(manifest))

    async def _download_all_async(
        self, manifest: List[Dict[str, Any]]
    ) -> List[Dict[str, Any]]:
        """Download all URLs asynchronously with rate limiting."""
        self._results = []

        # Group by domain for rate limiting
        domain_groups: Dict[str, List[Dict[str, Any]]] = {}
        for entry in manifest:
            domain = urlparse(entry["url"]).netloc
            domain_groups.setdefault(domain, []).append(entry)

        logger.info(
            f"Downloading {len(manifest)} URLs across {len(domain_groups)} domains"
        )

        async with httpx.AsyncClient(
            timeout=httpx.Timeout(self.timeout_seconds),
            follow_redirects=True,
            headers={"User-Agent": self.user_agent},
            limits=httpx.Limits(
                max_connections=20, max_keepalive_connections=10
            ),
        ) as client:
            tasks = []
            for domain, entries in domain_groups.items():
                self._domain_semaphores[domain] = asyncio.Semaphore(
                    self.concurrency_per_domain
                )
                for entry in entries:
                    tasks.append(self._download_one(client, entry))

            await asyncio.gather(*tasks)

        succeeded = sum(1 for r in self._results if r["status"] == "success")
        failed = sum(1 for r in self._results if r["status"] == "failed")
        skipped = sum(1 for r in self._results if r["status"] == "skipped")
        logger.info(
            f"Download complete: {succeeded} succeeded, {failed} failed, {skipped} skipped"
        )

        return self._results

    async def _download_one(
        self, client: httpx.AsyncClient, entry: Dict[str, Any]
    ) -> None:
        """Download a single URL with retry and rate limiting."""
        url = entry["url"]
        domain = urlparse(url).netloc
        semaphore = self._domain_semaphores[domain]

        # Determine output path
        jurisdiction = entry.get("jurisdiction", "other")
        safe_jurisdiction = re.sub(r"[^\w\-]", "_", jurisdiction)
        filename = self._url_to_filename(url, entry.get("expected_format", "html"))
        output_path = self.download_dir / safe_jurisdiction / filename

        # Skip if already downloaded
        if output_path.exists() and output_path.stat().st_size > 0:
            self._results.append(
                {
                    "url": url,
                    "status": "skipped",
                    "reason": "already_exists",
                    "path": str(output_path),
                    "jurisdiction": jurisdiction,
                }
            )
            logger.debug(f"Skipped (exists): {url}")
            return

        # Download with retries
        last_error = None
        for attempt in range(1, self.max_retries + 1):
            async with semaphore:
                try:
                    # Polite delay between requests to same domain
                    await asyncio.sleep(0.5 + (attempt - 1) * 1.0)

                    response = await client.get(url)
                    response.raise_for_status()

                    # Detect actual content type
                    content_type = response.headers.get("content-type", "")
                    actual_ext = self._detect_extension(content_type, url)
                    if actual_ext and not filename.endswith(actual_ext):
                        filename = Path(filename).stem + actual_ext
                        output_path = self.download_dir / safe_jurisdiction / filename

                    # Save file
                    output_path.parent.mkdir(parents=True, exist_ok=True)
                    output_path.write_bytes(response.content)

                    self._results.append(
                        {
                            "url": url,
                            "status": "success",
                            "path": str(output_path),
                            "content_type": content_type.split(";")[0].strip(),
                            "size_bytes": len(response.content),
                            "jurisdiction": jurisdiction,
                            "title": entry.get("title", ""),
                            "category": entry.get("category", ""),
                        }
                    )
                    logger.info(
                        f"Downloaded: {url} -> {output_path} ({len(response.content)} bytes)"
                    )
                    return

                except httpx.HTTPStatusError as e:
                    last_error = f"HTTP {e.response.status_code}"
                    if e.response.status_code in (404, 410, 451):
                        break  # Don't retry permanent errors
                except httpx.TimeoutException:
                    last_error = "timeout"
                except httpx.ConnectError:
                    last_error = "connection_error"
                except Exception as e:
                    last_error = str(e)

                if attempt < self.max_retries:
                    logger.warning(
                        f"Retry {attempt}/{self.max_retries} for {url}: {last_error}"
                    )

        # All retries failed
        self._results.append(
            {
                "url": url,
                "status": "failed",
                "error": last_error,
                "jurisdiction": jurisdiction,
                "title": entry.get("title", ""),
            }
        )
        logger.error(f"Failed after {self.max_retries} attempts: {url} ({last_error})")

    def _url_to_filename(self, url: str, expected_format: str) -> str:
        """Generate a safe filename from a URL."""
        parsed = urlparse(url)
        path = parsed.path.strip("/")

        if path:
            # Use the last path component as filename
            name = path.split("/")[-1]
            # Clean it up
            name = re.sub(r"[^\w\.\-]", "_", name)
            if len(name) > 100:
                name = name[:100]
        else:
            # Fallback: hash the URL
            name = hashlib.md5(url.encode()).hexdigest()[:12]

        # Ensure proper extension
        if not any(name.endswith(ext) for ext in (".pdf", ".html", ".docx", ".txt", ".csv", ".json")):
            ext = f".{expected_format}" if expected_format else ".html"
            name = f"{name}{ext}"

        return name

    def _detect_extension(self, content_type: str, url: str) -> Optional[str]:
        """Detect file extension from Content-Type header."""
        ct = content_type.split(";")[0].strip().lower()
        if ct in CONTENT_TYPE_MAP:
            return CONTENT_TYPE_MAP[ct]
        # Fallback: check URL
        lower = url.lower()
        if lower.endswith(".pdf"):
            return ".pdf"
        return None

    def save_report(
        self, results: List[Dict[str, Any]], output_dir: str = "data/manifests"
    ) -> Path:
        """Save download report to JSON."""
        output_path = Path(output_dir) / "download_report.json"
        output_path.parent.mkdir(parents=True, exist_ok=True)

        report = {
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "total": len(results),
            "succeeded": sum(1 for r in results if r["status"] == "success"),
            "failed": sum(1 for r in results if r["status"] == "failed"),
            "skipped": sum(1 for r in results if r["status"] == "skipped"),
            "results": results,
        }

        with open(output_path, "w", encoding="utf-8") as f:
            json.dump(report, f, indent=2, ensure_ascii=False)

        logger.info(f"Download report saved to {output_path}")
        return output_path
