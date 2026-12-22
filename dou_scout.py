from __future__ import annotations

import argparse
import html
import json
import os
import re
import sqlite3
import sys
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from html.parser import HTMLParser
from pathlib import Path

import feedparser
import httpx
from dotenv import load_dotenv

DATABASE = "jobs.db"

_SENIORITY = re.compile(r"\b(senior|lead|staff|principal|sdet)\b", re.I)
_QA_ROLE = re.compile(r"\b(qa|aqa|qc|sdet)\b", re.I)
_AUTOMATION_ROLE = re.compile(r"\b(automation|aqa|sdet)\b", re.I)
_TEST_TOOLS = re.compile(r"\b(playwright|cypress)\b", re.I)
_LANGUAGES = re.compile(r"\b(typescript|python)\b", re.I)
_JUNIOR = re.compile(r"\b(junior|intern|internship|trainee)\b|стажер|стажерка|стажування", re.I)
_HYBRID = re.compile(r"\bhybrid\b|гібрид", re.I)
_REMOTE = re.compile(r"\b(remote|remotely|work from home|віддалено|віддалена|віддалену)\b", re.I)
_KYIV = re.compile(r"\b(kyiv|kiev|київ|киев)\b", re.I)
_EXCLUDED = re.compile(r"\b(russia|crimea)\b|росія|крим|россия", re.I)
_RESTRICTED = re.compile(
    r"\b(eu|europe|european union|emea|poland|polish|uk|united kingdom|us|usa|united states)[ -]only\b",
    re.I,
)
_WORLDWIDE = re.compile(
    r"\b(remote (worldwide|anywhere)|work from anywhere|worldwide remote|no (location|residency|residence) restrictions?)\b",
    re.I,
)
_CLOSED = (
    "vacancy closed",
    "no longer available",
    "position has been filled",
    "job is closed",
    "архів",
    "архив",
    "вакансія закрита",
)


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


@dataclass(slots=True)
class Job:
    title: str
    company: str
    location: str
    url: str
    description: str
    published: str
    score: int = 0


def plain_text(markup: str) -> str:
    parser = _TextExtractor()
    parser.feed(html.unescape(markup))
    return re.sub(r"\s+", " ", " ".join(parser.parts)).strip()


def parse_feed(content: bytes) -> list[Job]:
    parsed = feedparser.parse(content)
    jobs = []
    for entry in parsed.entries:
        raw_title = str(entry.get("title", "")).strip()
        match = re.search(r"\s+(?:в|у)\s+(.+?)(?:,\s*(.*))?$", raw_title, re.I)
        if match:
            title = raw_title[: match.start()].strip()
            company = match.group(1).strip()
            location = (match.group(2) or "").strip()
        else:
            title, company, location = raw_title, "Unknown", ""
        url = str(entry.get("link", "")).strip()
        if not title or not url:
            continue
        jobs.append(
            Job(
                title=title,
                company=company,
                location=location,
                url=url,
                description=plain_text(str(entry.get("description", ""))),
                published=str(entry.get("published", "")),
            )
        )
    return jobs


def score_job(job: Job) -> int | None:
    title = job.title
    text = f"{job.title} {job.description} {job.location}"
    if _JUNIOR.search(title) or _HYBRID.search(text):
        return None
    if not _SENIORITY.search(title) or not _QA_ROLE.search(title) or not _AUTOMATION_ROLE.search(title):
        return None
    if not _TEST_TOOLS.search(text) or not _LANGUAGES.search(text):
        return None
    if _EXCLUDED.search(job.location):
        return None
    if _RESTRICTED.search(text) and not (_REMOTE.search(text) and _WORLDWIDE.search(text)):
        return None
    if not _REMOTE.search(text) and not _KYIV.search(job.location):
        return None
    return 3 + int(bool(re.search(r"\bplaywright\b", text, re.I))) + int(bool(re.search(r"\bcypress\b", text, re.I)))


def is_direct_job_url(url: str) -> bool:
    try:
        parsed = httpx.URL(url)
    except (httpx.InvalidURL, ValueError):
        return False
    return bool(
        parsed.scheme == "https"
        and parsed.host == "jobs.dou.ua"
        and re.fullmatch(r"/companies/[^/]+/vacancies/\d+/?", parsed.path)
    )


def is_live_job(url: str, client: httpx.Client) -> bool:
    if not is_direct_job_url(url):
        return False
    try:
        response = client.get(url, follow_redirects=False, timeout=15)
    except httpx.HTTPError:
        return False
    if response.status_code != 200 or response.is_redirect:
        return False
    body = re.sub(r"\s+", " ", response.text).casefold()
    return not any(phrase in body for phrase in _CLOSED)


class JobStore:
    def __init__(self, path: str | Path):
        self.connection = sqlite3.connect(path)
        self.connection.execute(
            """CREATE TABLE IF NOT EXISTS dou_seen_jobs (
                url TEXT PRIMARY KEY,
                company TEXT NOT NULL,
                title TEXT NOT NULL,
                score INTEGER NOT NULL,
                first_seen_at TEXT NOT NULL,
                last_checked_at TEXT NOT NULL,
                status TEXT NOT NULL
            )"""
        )
        self.connection.commit()

    def record(self, job: Job) -> bool:
        now = datetime.now(UTC).isoformat()
        existing = self.connection.execute(
            "SELECT url FROM dou_seen_jobs WHERE url = ?", (job.url,)
        ).fetchone()
        if existing:
            self.connection.execute(
                "UPDATE dou_seen_jobs SET score = ?, last_checked_at = ?, status = 'live' WHERE url = ?",
                (job.score, now, job.url),
            )
            self.connection.commit()
            return False
        self.connection.execute(
            """INSERT INTO dou_seen_jobs
               (url, company, title, score, first_seen_at, last_checked_at, status)
               VALUES (?, ?, ?, ?, ?, ?, 'live')""",
            (job.url, job.company, job.title, job.score, now, now),
        )
        self.connection.commit()
        return True

    def close(self) -> None:
        self.connection.close()


def get_feed_url(env_file: str | Path = ".env") -> str:
    load_dotenv(dotenv_path=env_file, override=True)
    url = os.getenv("DOU_FEED_URL", "").strip()
    if not url:
        raise ValueError(f"DOU_FEED_URL is missing in {env_file}")
    if not url.startswith("https://jobs.dou.ua/"):
        raise ValueError("DOU_FEED_URL must be an HTTPS URL on jobs.dou.ua")
    return url


def search(
    feed_url: str,
    database: str,
    include_seen: bool = False,
    record_results: bool = True,
) -> list[Job]:
    headers = {"User-Agent": "DOU-QA-Job-Scout/1.0"}
    with httpx.Client(headers=headers, follow_redirects=True, timeout=30) as client:
        response = client.get(feed_url)
        response.raise_for_status()
        candidates = parse_feed(response.content)
        store = JobStore(database)
        try:
            results = []
            for job in candidates:
                score = score_job(job)
                if score is None or not is_live_job(job.url, client):
                    continue
                job.score = score
                is_new = store.record(job) if record_results else True
                if is_new or include_seen:
                    results.append(job)
            return sorted(results, key=lambda job: (-job.score, job.company.casefold(), job.title.casefold()))
        finally:
            store.close()


def print_results(jobs: list[Job], json_output: bool, companies_only: bool) -> None:
    if companies_only:
        companies = sorted({job.company for job in jobs}, key=str.casefold)
        if json_output:
            print(json.dumps(companies, ensure_ascii=False, indent=2))
        else:
            print("\n".join(companies) if companies else "No matching companies found.")
        return
    if json_output:
        print(json.dumps([asdict(job) for job in jobs], ensure_ascii=False, indent=2))
        return
    if not jobs:
        print("No new live DOU vacancies matched the filters.")
        return
    for job in jobs:
        print(f"[{job.score}] {job.title} | {job.company} | {job.location}\n{job.url}\n")


def main() -> None:
    parser = argparse.ArgumentParser(description="Search DOU Jobs for senior QA automation roles")
    parser.add_argument("--db", default=DATABASE, help="SQLite database path")
    parser.add_argument("--json", action="store_true", help="Print JSON")
    parser.add_argument("--companies-only", action="store_true", help="List distinct matching companies")
    args = parser.parse_args()
    try:
        feed_url = get_feed_url()
        jobs = search(
            feed_url,
            args.db,
            include_seen=args.companies_only,
            record_results=not args.companies_only,
        )
        print_results(jobs, args.json, args.companies_only)
    except (OSError, ValueError, httpx.HTTPError) as error:
        print(f"dou-scout: {error}", file=sys.stderr)
        raise SystemExit(1) from error


if __name__ == "__main__":
    main()