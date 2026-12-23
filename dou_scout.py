from __future__ import annotations

import argparse
import html
import json
import os
import re
import sqlite3
import sys
import time
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote, unquote_plus, urlsplit, urlunsplit

import feedparser
import httpx
import yaml
from bs4 import BeautifulSoup
from dotenv import load_dotenv

def application_directory() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


APP_DIR = application_directory()
DATABASE = APP_DIR / "jobs.db"
DEFAULT_FILTERS = APP_DIR / "filters.yaml"
DEFAULT_ENV_FILE = APP_DIR / ".env"
DEFAULT_REPORT = APP_DIR / "jobs.html"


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
    source: str = "DOU"
    experience_months: int | None = None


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
    minimum_experience_years: int | None
    linkedin_keywords: str
    linkedin_location: str
    linkedin_remote: bool
    linkedin_last_seconds: int | None
    linkedin_pages: int
    linkedin_delay_seconds: float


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
    default_minimum_years = {"": None, "0-1": 0, "1-3": 1, "3-5": 3, "5plus": 5}
    minimum_years = experience.get("minimum_years", default_minimum_years[experience_level])
    if minimum_years is not None and (not isinstance(minimum_years, int) or minimum_years < 0):
        raise ValueError("filters.experience.minimum_years must be a non-negative integer")
    linkedin = data.get("linkedin", {})
    if not isinstance(linkedin, dict):
        raise ValueError("filters.linkedin must be a mapping")
    linkedin_keywords = linkedin.get("keywords", "")
    linkedin_location = linkedin.get("location", "Ukraine")
    linkedin_remote = linkedin.get("remote", True)
    linkedin_last_seconds = linkedin.get("last_seconds", 604800)
    linkedin_pages = linkedin.get("pages", 1)
    linkedin_delay_seconds = linkedin.get("delay_seconds", 1.5)
    if not isinstance(linkedin_keywords, str) or not isinstance(linkedin_location, str):
        raise ValueError("filters.linkedin keywords/location must be strings")
    if not isinstance(linkedin_remote, bool):
        raise ValueError("filters.linkedin.remote must be boolean")
    if linkedin_last_seconds is not None and (
        not isinstance(linkedin_last_seconds, int) or linkedin_last_seconds < 0
    ):
        raise ValueError("filters.linkedin.last_seconds must be a non-negative integer or null")
    if not isinstance(linkedin_pages, int) or not 1 <= linkedin_pages <= 10:
        raise ValueError("filters.linkedin.pages must be between 1 and 10")
    if not isinstance(linkedin_delay_seconds, (int, float)) or linkedin_delay_seconds < 1:
        raise ValueError("filters.linkedin.delay_seconds must be at least one second")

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
        minimum_experience_years=minimum_years,
        linkedin_keywords=linkedin_keywords.strip(),
        linkedin_location=linkedin_location.strip(),
        linkedin_remote=linkedin_remote,
        linkedin_last_seconds=linkedin_last_seconds,
        linkedin_pages=linkedin_pages,
        linkedin_delay_seconds=float(linkedin_delay_seconds),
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


def parse_feed(content: bytes, source: str = "DOU") -> list[Job]:
    parsed = feedparser.parse(content)
    jobs = []
    for entry in parsed.entries:
        raw_title = str(entry.get("title", "")).strip()
        if source.casefold() == "dou":
            match = re.search(r"\s+(?:в|у)\s+(.+?)(?:,\s*(.*))?$", raw_title, re.I)
        else:
            match = None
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
                source=source,
            )
        )
    return jobs


def score_job(job: Job, filters: FilterSettings | None = None) -> int | None:
    filters = filters or load_filters()
    title = job.title
    text = f"{job.title} {job.description} {job.location}"
    if job.source.casefold() in {"djinni", "linkedin"} and filters.minimum_experience_years is not None:
        if job.experience_months is None or job.experience_months < filters.minimum_experience_years * 12:
            return None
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
    if parsed.scheme != "https":
        return False
    if parsed.host == "jobs.dou.ua":
        return bool(re.fullmatch(r"/companies/[^/]+/vacancies/\d+/?", parsed.path))
    if parsed.host in {"djinni.co", "www.djinni.co"}:
        return bool(re.fullmatch(r"/jobs/\d+-[^/]+/?", parsed.path))
    if parsed.host in {"linkedin.com", "www.linkedin.com"}:
        return bool(re.fullmatch(r"/jobs/view/\d+/?", parsed.path))
    return False


def enrich_djinni_job(job: Job, page_html: str) -> None:
    soup = BeautifulSoup(page_html, "html.parser")
    for script in soup.select('script[type="application/ld+json"]'):
        try:
            payload = json.loads(script.string or script.get_text())
        except (json.JSONDecodeError, TypeError):
            continue
        records = payload if isinstance(payload, list) else [payload]
        for record in records:
            if not isinstance(record, dict):
                continue
            if isinstance(record.get("@graph"), list):
                records.extend(item for item in record["@graph"] if isinstance(item, dict))
                continue
            types = record.get("@type", [])
            if isinstance(types, str):
                types = [types]
            if "JobPosting" not in types:
                continue

            job.title = str(record.get("title") or job.title).strip()
            organization = record.get("hiringOrganization", {})
            if isinstance(organization, dict) and organization.get("name"):
                job.company = str(organization["name"]).strip()
            description = record.get("description")
            if description:
                job.description = plain_text(str(description))
            locations = record.get("jobLocation", [])
            if isinstance(locations, dict):
                locations = [locations]
            location_parts = []
            for location in locations if isinstance(locations, list) else []:
                address = location.get("address", {}) if isinstance(location, dict) else {}
                if not isinstance(address, dict):
                    continue
                for key in ("addressCountry", "addressLocality", "addressRegion"):
                    value = address.get(key)
                    if isinstance(value, list):
                        location_parts.extend(str(item) for item in value)
                    elif value:
                        location_parts.append(str(value))
            if location_parts:
                job.location = ", ".join(dict.fromkeys(location_parts))
            if str(record.get("jobLocationType", "")).upper() == "TELECOMMUTE":
                job.description = f"{job.description} Remote"
            requirements = record.get("experienceRequirements", {})
            if isinstance(requirements, dict):
                months = requirements.get("monthsOfExperience")
                if isinstance(months, (int, float)):
                    job.experience_months = int(months)
            return

    page_title = soup.title.get_text(" ", strip=True) if soup.title else ""
    company_match = re.search(r"\s+(?:в|у|at)\s+(.+?)\s+[–—-]\s+Djinni$", page_title, re.I)
    if company_match:
        job.company = company_match.group(1).strip()
    locations = [item.get_text(" ", strip=True) for item in soup.select(".location-text")]
    if locations:
        job.location = ", ".join(dict.fromkeys(locations))


def is_live_job(
    url: str,
    client: httpx.Client,
    filters: FilterSettings | None = None,
    job: Job | None = None,
) -> bool:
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
    if contains_any(body, filters.closed_phrases):
        return False
    if job and job.source.casefold() == "djinni":
        enrich_djinni_job(job, response.text)
    return True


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


def get_feed_url(env_file: str | Path = DEFAULT_ENV_FILE) -> str:
    load_dotenv(dotenv_path=env_file, override=True)
    url = os.getenv("DOU_FEED_URL", "").strip()
    if not url:
        raise ValueError(f"DOU_FEED_URL is missing in {env_file}")
    if not url.startswith("https://jobs.dou.ua/"):
        raise ValueError("DOU_FEED_URL must be an HTTPS URL on jobs.dou.ua")
    return url


def get_djinni_feed_url(env_file: str | Path = DEFAULT_ENV_FILE) -> str | None:
    load_dotenv(dotenv_path=env_file, override=True)
    url = os.getenv("DJINNI_FEED_URL", "").strip()
    if not url:
        return None
    parsed = httpx.URL(url)
    if parsed.scheme != "https" or parsed.host not in {"djinni.co", "www.djinni.co"}:
        raise ValueError("DJINNI_FEED_URL must be an HTTPS URL on djinni.co")
    if not parsed.path.startswith("/jobs/rss/"):
        raise ValueError("DJINNI_FEED_URL must point to a Djinni jobs RSS feed")
    return url


def get_linkedin_jobs_url(env_file: str | Path = DEFAULT_ENV_FILE) -> str | None:
    load_dotenv(dotenv_path=env_file, override=True)
    url = os.getenv("LINKEDIN_JOBS_URL", "").strip()
    if not url:
        return None
    parsed = httpx.URL(url)
    if parsed.scheme != "https" or not parsed.host or not parsed.host.endswith("linkedin.com"):
        raise ValueError("LINKEDIN_JOBS_URL must be an HTTPS URL on linkedin.com")
    if not parsed.path.startswith("/jobs"):
        raise ValueError("LINKEDIN_JOBS_URL must point to LinkedIn Jobs")
    return url


def get_linkedin_api_urls(env_file: str | Path = DEFAULT_ENV_FILE) -> tuple[str, str] | None:
    load_dotenv(dotenv_path=env_file, override=True)
    search_url = os.getenv("LINKEDIN_SEARCH_API", "").strip()
    detail_url = os.getenv("LINKEDIN_DETAIL_API", "").strip()
    if not search_url and not detail_url:
        return None
    if not search_url or not detail_url:
        raise ValueError("Set both LINKEDIN_SEARCH_API and LINKEDIN_DETAIL_API in .env")
    search = httpx.URL(search_url)
    detail = httpx.URL(detail_url.replace("{job_id}", "0"))
    if search.scheme != "https" or search.host not in {"linkedin.com", "www.linkedin.com"}:
        raise ValueError("LINKEDIN_SEARCH_API must be an HTTPS LinkedIn URL")
    if not search.path.endswith("/jobs-guest/jobs/api/seeMoreJobPostings/search"):
        raise ValueError("LINKEDIN_SEARCH_API must use the public jobs-guest search endpoint")
    if detail.scheme != "https" or detail.host not in {"linkedin.com", "www.linkedin.com"}:
        raise ValueError("LINKEDIN_DETAIL_API must be an HTTPS LinkedIn URL")
    if not detail.path.endswith("/jobs-guest/jobs/api/jobPosting/0"):
        raise ValueError("LINKEDIN_DETAIL_API must use the public jobs-guest detail endpoint")
    return search_url, detail_url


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


def extract_experience_months(description: str) -> int | None:
    text = plain_text(description)
    unit = r"(?:years?|yrs?|років|роки|року|рік|лет)"
    context = re.compile(r"\bexperience\b|\bexp\b|\bqa\b|\btesting\b|quality assurance|досвід|тестув", re.I)
    ranges = list(re.finditer(rf"(?<!\d)(\d+)\s*(?:-|–|—|to)\s*\d+\s*{unit}\b", text, re.I))
    years = []
    for match in ranges:
        snippet = text[max(0, match.start() - 50):match.end() + 70]
        if context.search(snippet):
            years.append(int(match.group(1)))
    for match in re.finditer(rf"(?<!\d)(\d+)\s*\+?\s*{unit}\b", text, re.I):
        if any(start <= match.start() < end for start, end in (item.span() for item in ranges)):
            continue
        snippet = text[max(0, match.start() - 50):match.end() + 70]
        if context.search(snippet):
            years.append(int(match.group(1)))
    return max(years) * 12 if years else None


def parse_linkedin_search_page(page_html: str) -> list[Job]:
    soup = BeautifulSoup(page_html, "html.parser")
    jobs = []
    seen_ids = set()
    for card in soup.select("li"):
        urn = card.select_one("[data-entity-urn]")
        link = card.select_one("a.base-card__full-link")
        title_element = card.select_one("h3.base-search-card__title")
        company_element = card.select_one("h4.base-search-card__subtitle")
        location_element = card.select_one("span.job-search-card__location")
        time_element = card.select_one("time")
        entity_urn = urn.get("data-entity-urn", "") if urn else ""
        job_id_match = re.search(r"jobPosting:(\d+)", entity_urn)
        href = str(link.get("href", "")) if link else ""
        if not job_id_match:
            job_id_match = re.search(r"/jobs/view/(\d+)", href)
        if not job_id_match:
            continue
        job_id = job_id_match.group(1)
        if job_id in seen_ids:
            continue
        seen_ids.add(job_id)
        title = title_element.get_text(" ", strip=True) if title_element else ""
        if not title:
            continue
        jobs.append(
            Job(
                title=title,
                company=company_element.get_text(" ", strip=True) if company_element else "Unknown",
                location=location_element.get_text(" ", strip=True) if location_element else "",
                url=f"https://www.linkedin.com/jobs/view/{job_id}/",
                description="",
                published=time_element.get("datetime") if time_element else "",
                source="LinkedIn",
            )
        )
    return jobs


def search(
    feed_url: str,
    database: str,
    filters: FilterSettings | None = None,
    include_seen: bool = False,
    record_results: bool = False,
    source: str = "DOU",
) -> list[Job]:
    filters = filters or load_filters()
    if source.casefold() == "dou":
        feed_url = with_experience_filter(feed_url, filters.dou_experience_level)
    headers = {"User-Agent": "DOU-QA-Job-Scout/1.0"}
    with httpx.Client(headers=headers, follow_redirects=True, timeout=30) as client:
        response = client.get(feed_url)
        response.raise_for_status()
        candidates = parse_feed(response.content, source=source)
        store = JobStore(database) if record_results else None
        try:
            results = []
            for job in candidates:
                if source.casefold() == "djinni":
                    if not is_live_job(job.url, client, filters, job):
                        continue
                    score = score_job(job, filters)
                    if score is None:
                        continue
                else:
                    score = score_job(job, filters)
                    if score is None or not is_live_job(job.url, client, filters):
                        continue
                job.score = score
                is_new = store.record(job) if store else True
                if is_new or include_seen:
                    results.append(job)
            return sorted(results, key=lambda job: (-job.score, job.company.casefold(), job.title.casefold()))
        finally:
            if store:
                store.close()


def _linkedin_title_matches(title: str, filters: FilterSettings) -> bool:
    return (
        not contains_any(title, filters.excluded_titles)
        and contains_any(title, filters.seniority)
        and contains_any(title, filters.qa_roles)
        and contains_any(title, filters.automation_roles)
    )


def search_linkedin_jobs(
    search_url: str,
    detail_url: str,
    database: str,
    filters: FilterSettings,
    include_seen: bool = False,
    record_results: bool = False,
) -> list[Job]:
    if not filters.linkedin_keywords.strip():
        return []
    headers = {
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
        "Accept-Language": "en-US,en;q=0.9",
    }
    store = JobStore(database) if record_results else None
    jobs = []
    seen_ids: set[str] = set()
    rate_limited = False
    try:
        with httpx.Client(headers=headers, follow_redirects=False, timeout=15) as client:
            for page in range(filters.linkedin_pages):
                params = {
                    "keywords": filters.linkedin_keywords,
                    "location": filters.linkedin_location,
                    "start": page * 25,
                }
                if filters.linkedin_remote:
                    params["f_WT"] = "2"
                if filters.linkedin_last_seconds:
                    params["f_TPR"] = f"r{filters.linkedin_last_seconds}"
                try:
                    response = client.get(search_url, params=params)
                except httpx.HTTPError:
                    break
                if response.status_code == 429:
                    break
                response.raise_for_status()
                candidates = parse_linkedin_search_page(response.text)
                if not candidates:
                    break

                for job in candidates:
                    id_match = re.search(r"/jobs/view/(\d+)", job.url)
                    if not id_match or id_match.group(1) in seen_ids:
                        continue
                    seen_ids.add(id_match.group(1))
                    if not _linkedin_title_matches(job.title, filters):
                        continue
                    if filters.linkedin_delay_seconds:
                        time.sleep(filters.linkedin_delay_seconds)
                    try:
                        detail_response = client.get(detail_url.format(job_id=id_match.group(1)))
                    except httpx.HTTPError:
                        continue
                    if detail_response.status_code == 429:
                        rate_limited = True
                        break
                    if detail_response.status_code != 200:
                        continue
                    detail_soup = BeautifulSoup(detail_response.text, "html.parser")
                    description = detail_soup.select_one("div.show-more-less-html__markup")
                    job.description = (
                        plain_text(description.get_text(" ", strip=True)) if description else ""
                    )
                    if filters.linkedin_remote:
                        job.description = f"{job.description} Remote"
                    if contains_any(detail_response.text, filters.closed_phrases):
                        continue
                    job.experience_months = extract_experience_months(job.description)
                    score = score_job(job, filters)
                    if score is None:
                        continue
                    job.score = score
                    is_new = store.record(job) if store else True
                    if is_new or include_seen:
                        jobs.append(job)

                if rate_limited:
                    break
                if page + 1 < filters.linkedin_pages and filters.linkedin_delay_seconds:
                    time.sleep(filters.linkedin_delay_seconds)
    finally:
        if store:
            store.close()
    return sorted(jobs, key=lambda job: (-job.score, job.company.casefold(), job.title.casefold()))


def print_results(
    jobs: list[Job],
    json_output: bool,
    companies_only: bool,
    sources: list[str] | None = None,
    linkedin_url: str | None = None,
) -> None:
    if companies_only:
        source_names = sources or sorted({job.source for job in jobs}, key=str.casefold)
        companies = {
            source: sorted({job.company for job in jobs if job.source == source}, key=str.casefold)
            for source in source_names
        }
        if json_output:
            print(json.dumps(companies, ensure_ascii=False, indent=2))
        else:
            if not any(companies.values()):
                print("No matching companies found.")
            else:
                for source, names in companies.items():
                    print(f"{source}:")
                    for name in names:
                        print(f"  {name}")
                print_manual_linkedin_link(linkedin_url)
        return
    if json_output:
        print(json.dumps([asdict(job) for job in jobs], ensure_ascii=False, indent=2))
        return
    if not jobs:
        print("No matching live vacancies found.")
        print_manual_linkedin_link(linkedin_url)
        return
    for job in jobs:
        url = terminal_link(job.url)
        print(f"Источник: {job.source} | [{job.score}] {job.title} | {job.company} | {job.location}\n{url}\n")
    print_manual_linkedin_link(linkedin_url)


def terminal_link(url: str) -> str:
    if not sys.stdout.isatty():
        return url
    return f"\033]8;;{url}\033\\{url}\033]8;;\033\\"


def print_manual_linkedin_link(url: str | None) -> None:
    if url:
        print(f"LinkedIn Jobs (manual search): {terminal_link(url)}")


def write_html_report(
    jobs: list[Job],
    path: str | Path,
    companies_only: bool = False,
    sources: list[str] | None = None,
    linkedin_url: str | None = None,
) -> None:
    if companies_only:
        source_names = sources or sorted({job.source for job in jobs}, key=str.casefold)
        sections = []
        for source in source_names:
            names = sorted({job.company for job in jobs if job.source == source}, key=str.casefold)
            items = "".join(f"<li>{html.escape(name)}</li>" for name in names)
            sections.append(f"<section><h2>{html.escape(source)}</h2><ul>{items}</ul></section>")
        body = "".join(sections) or "<p>No matching companies found.</p>"
    else:
        cards = []
        for job in jobs:
            href = html.escape(job.url, quote=True)
            cards.append(
                '<article class="job">'
                f'<p class="meta">{html.escape(job.source)} · Score {job.score}</p>'
                f'<h2><a href="{href}" target="_blank" rel="noopener noreferrer">{html.escape(job.title)}</a></h2>'
                f'<p>{html.escape(job.company)} · {html.escape(job.location)}</p>'
                "</article>"
            )
        body = "".join(cards) or "<p>No matching vacancies.</p>"

    linkedin_section = ""
    if linkedin_url:
        href = html.escape(linkedin_url, quote=True)
        linkedin_section = (
            '<section class="manual-source"><h2>Manual search</h2>'
            f'<a href="{href}" target="_blank" rel="noopener noreferrer">Open LinkedIn Jobs</a>'
            "</section>"
        )

    document = (
        "<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
        "<title>QA Job Scout</title><style>"
        "body{font:16px system-ui,sans-serif;max-width:900px;margin:40px auto;padding:0 20px;color:#18212b}"
        ".job{border-bottom:1px solid #d6dde5;padding:16px 0}.meta{color:#596979;font-size:14px}"
        "a{color:#075ca8}h2{font-size:20px;margin:8px 0}li{margin:8px 0}"
        "</style></head><body><h1>QA Job Scout</h1>"
        f"{body}{linkedin_section}</body></html>"
    )
    Path(path).write_text(document, encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Search DOU and Djinni for senior QA automation roles")
    parser.add_argument("--db", default=str(DATABASE), help="SQLite database path")
    parser.add_argument("--filters", default=str(DEFAULT_FILTERS), help="YAML file with editable search filters")
    output_mode = parser.add_mutually_exclusive_group()
    output_mode.add_argument("--json", action="store_true", help="Print JSON")
    output_mode.add_argument(
        "--html",
        nargs="?",
        const=str(DEFAULT_REPORT),
        metavar="FILE",
        help="Write an HTML report with vacancy links that open in new tabs",
    )
    parser.add_argument("--companies-only", action="store_true", help="List distinct matching companies")
    parser.add_argument("--store", action="store_true", help="Record jobs in SQLite and show only new matches")
    args = parser.parse_args()
    try:
        filters = load_filters(args.filters)
        sources = [("DOU", get_feed_url())]
        djinni_url = get_djinni_feed_url()
        if djinni_url:
            sources.append(("Djinni", djinni_url))
        linkedin_url = get_linkedin_jobs_url()
        linkedin_api_urls = get_linkedin_api_urls()
        jobs = []
        for source, feed_url in sources:
            jobs.extend(
                search(
                    feed_url,
                    args.db,
                    filters=filters,
                    include_seen=args.companies_only,
                    record_results=args.store and not args.companies_only,
                    source=source,
                )
            )
        if linkedin_api_urls:
            search_url, detail_url = linkedin_api_urls
            jobs.extend(
                search_linkedin_jobs(
                    search_url,
                    detail_url,
                    args.db,
                    filters,
                    include_seen=args.companies_only,
                    record_results=args.store and not args.companies_only,
                )
            )
            sources.append(("LinkedIn", search_url))
        jobs.sort(key=lambda job: (-job.score, job.company.casefold(), job.title.casefold()))
        source_names = [name for name, _ in sources]
        if args.html:
            report_path = Path(args.html)
            if not report_path.is_absolute():
                report_path = APP_DIR / report_path
            write_html_report(jobs, report_path, args.companies_only, source_names, linkedin_url)
            print(f"HTML report written: {report_path}")
        else:
            print_results(jobs, args.json, args.companies_only, source_names, linkedin_url)
    except (OSError, ValueError, httpx.HTTPError) as error:
        print(f"dou-scout: {error}", file=sys.stderr)
        raise SystemExit(1) from error


if __name__ == "__main__":
    main()