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
from urllib.parse import quote, unquote_plus, urlsplit, urlunsplit

import feedparser
import httpx
import yaml
from dotenv import load_dotenv

DATABASE = "jobs.db"
DEFAULT_FILTERS = Path(__file__).with_name("filters.yaml")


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


@dataclass(slots=True)
class FilterSettings:
    seniority: list[str]
    qa_roles: list[str]
    automation_roles: list[str]
    excluded_titles: list[str]
    excluded_text: list[str]
    automation_tools: list[str]
    languages: list[str]
    excluded_locations: list[str]
    restricted_only: list[str]
    worldwide_remote: list[str]
    remote_terms: list[str]
    kyiv_terms: list[str]
    closed_phrases: list[str]
    score_weights: dict[str, int]
    minimum_score: int
    dou_experience_level: str


def load_filters(path: str | Path = DEFAULT_FILTERS) -> FilterSettings:
    try:
        with Path(path).open(encoding="utf-8") as file:
            data = yaml.safe_load(file) or {}
    except yaml.YAMLError as error:
        raise ValueError(f"Invalid filters YAML in {path}: {error}") from error
    if not isinstance(data, dict):
        raise ValueError(f"Filters file must contain a YAML mapping: {path}")

    def values(section: str, key: str) -> list[str]:
        section_data = data.get(section, {})
        if not isinstance(section_data, dict):
            raise ValueError(f"filters.{section} must be a mapping")
        items = section_data.get(key, [])
        if not isinstance(items, list) or not all(isinstance(item, str) for item in items):
            raise ValueError(f"filters.{section}.{key} must be a list of strings")
        return [item.strip() for item in items if item.strip()]

    scoring = data.get("scoring", {})
    if not isinstance(scoring, dict):
        raise ValueError("filters.scoring must be a mapping")
    weights = scoring.get("weights", {})
    if not isinstance(weights, dict) or not all(isinstance(weight, int) for weight in weights.values()):
        raise ValueError("filters.scoring.weights must map terms to integer weights")
    experience = data.get("experience", {})
    if not isinstance(experience, dict):
        raise ValueError("filters.experience must be a mapping")
    experience_level = experience.get("dou_level", "5plus")
    allowed_experience_levels = {"", "0-1", "1-3", "3-5", "5plus"}
    if not isinstance(experience_level, str) or experience_level not in allowed_experience_levels:
        raise ValueError("filters.experience.dou_level must be empty, 0-1, 1-3, 3-5, or 5plus")

    return FilterSettings(
        seniority=values("roles", "seniority"),
        qa_roles=values("roles", "qa"),
        automation_roles=values("roles", "automation"),
        excluded_titles=values("exclude", "title"),
        excluded_text=values("exclude", "text"),
        automation_tools=values("skills", "automation_tools"),
        languages=values("skills", "languages"),
        excluded_locations=values("geo", "excluded_locations"),
        restricted_only=values("geo", "restricted_only"),
        worldwide_remote=values("geo", "worldwide_remote"),
        remote_terms=values("geo", "remote_terms"),
        kyiv_terms=values("geo", "kyiv"),
        closed_phrases=values("liveness", "closed_phrases"),
        score_weights={str(term).casefold(): weight for term, weight in weights.items()},
        minimum_score=int(scoring.get("minimum", 0)),
        dou_experience_level=experience_level,
    )


def contains_any(text: str, terms: list[str]) -> bool:
    normalized_text = re.sub(r"[^\w]+", " ", text.casefold()).strip()
    normalized_text = f" {normalized_text} "
    for term in terms:
        normalized_term = re.sub(r"[^\w]+", " ", term.casefold()).strip()
        if normalized_term and f" {normalized_term} " in normalized_text:
            return True
    return False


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


def score_job(job: Job, filters: FilterSettings | None = None) -> int | None:
    filters = filters or load_filters()
    title = job.title
    text = f"{job.title} {job.description} {job.location}"
    if contains_any(title, filters.excluded_titles) or contains_any(text, filters.excluded_text):
        return None
    if not contains_any(title, filters.seniority):
        return None
    if not contains_any(title, filters.qa_roles) or not contains_any(title, filters.automation_roles):
        return None
    if not contains_any(text, filters.automation_tools) or not contains_any(text, filters.languages):
        return None
    if contains_any(job.location, filters.excluded_locations):
        return None
    remote = contains_any(text, filters.remote_terms)
    if contains_any(text, filters.restricted_only) and not (
        remote and contains_any(text, filters.worldwide_remote)
    ):
        return None
    if not remote and not contains_any(job.location, filters.kyiv_terms):
        return None
    score = sum(
        weight for term, weight in filters.score_weights.items() if contains_any(text, [term])
    )
    return score if score >= filters.minimum_score else None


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


def is_live_job(url: str, client: httpx.Client, filters: FilterSettings | None = None) -> bool:
    if not is_direct_job_url(url):
        return False
    try:
        response = client.get(url, follow_redirects=False, timeout=15)
    except httpx.HTTPError:
        return False
    if response.status_code != 200 or response.is_redirect:
        return False
    body = re.sub(r"\s+", " ", response.text).casefold()
    filters = filters or load_filters()
    return not contains_any(body, filters.closed_phrases)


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


def with_experience_filter(feed_url: str, level: str) -> str:
    parts = urlsplit(feed_url)
    query = [
        item
        for item in parts.query.split("&")
        if item and unquote_plus(item.partition("=")[0]).casefold() != "exp"
    ]
    if level:
        query.append(f"exp={quote(level, safe='')}")
    return urlunsplit((parts.scheme, parts.netloc, parts.path, "&".join(query), parts.fragment))


def search(
    feed_url: str,
    database: str,
    filters: FilterSettings | None = None,
    include_seen: bool = False,
    record_results: bool = True,
) -> list[Job]:
    filters = filters or load_filters()
    feed_url = with_experience_filter(feed_url, filters.dou_experience_level)
    headers = {"User-Agent": "DOU-QA-Job-Scout/1.0"}
    with httpx.Client(headers=headers, follow_redirects=True, timeout=30) as client:
        response = client.get(feed_url)
        response.raise_for_status()
        candidates = parse_feed(response.content)
        store = JobStore(database)
        try:
            results = []
            for job in candidates:
                score = score_job(job, filters)
                if score is None or not is_live_job(job.url, client, filters):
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
    parser.add_argument("--filters", default=str(DEFAULT_FILTERS), help="YAML file with editable search filters")
    parser.add_argument("--json", action="store_true", help="Print JSON")
    parser.add_argument("--companies-only", action="store_true", help="List distinct matching companies")
    args = parser.parse_args()
    try:
        feed_url = get_feed_url()
        filters = load_filters(args.filters)
        jobs = search(
            feed_url,
            args.db,
            filters=filters,
            include_seen=args.companies_only,
            record_results=not args.companies_only,
        )
        print_results(jobs, args.json, args.companies_only)
    except (OSError, ValueError, httpx.HTTPError) as error:
        print(f"dou-scout: {error}", file=sys.stderr)
        raise SystemExit(1) from error


if __name__ == "__main__":
    main()