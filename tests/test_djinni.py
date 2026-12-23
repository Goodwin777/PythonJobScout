import json

import httpx

from dou_scout import (
    Job,
    get_linkedin_jobs_url,
    is_live_job,
    parse_feed,
    print_results,
    score_job,
    write_html_report,
)


def test_djinni_rss_parses_direct_job_and_marks_source():
    xml = """<rss version="2.0"><channel><item>
      <title>Senior QA Automation Engineer (Python)</title>
      <link>https://djinni.co/jobs/123-senior-qa-automation-engineer/</link>
      <description>Playwright, Python, remote.</description>
      <pubDate>Tue, 22 Dec 2026 10:00:00 +0200</pubDate>
    </item></channel></rss>""".encode("utf-8")

    jobs = parse_feed(xml, source="Djinni")

    assert len(jobs) == 1
    assert jobs[0].source == "Djinni"
    assert jobs[0].url == "https://djinni.co/jobs/123-senior-qa-automation-engineer/"


def test_djinni_job_page_enriches_company_location_and_experience():
    url = "https://djinni.co/jobs/123-senior-qa-automation-engineer/"
    job = Job(
        title="Senior QA Automation Engineer",
        company="Unknown",
        location="",
        url=url,
        description="",
        published="",
        source="Djinni",
    )
    posting = {
        "@context": "https://schema.org/",
        "@type": "JobPosting",
        "title": job.title,
        "description": "Playwright and Python; remote role.",
        "hiringOrganization": {"@type": "Organization", "name": "Example"},
        "jobLocationType": "TELECOMMUTE",
        "jobLocation": {"address": {"addressCountry": "Ukraine"}},
        "experienceRequirements": {"monthsOfExperience": 60},
    }
    body = f'<script type="application/ld+json">{json.dumps(posting)}</script>'

    with httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200, text=body))) as client:
        assert is_live_job(url, client, job=job)

    assert job.company == "Example"
    assert job.location == "Ukraine"
    assert job.experience_months == 60
    assert score_job(job) is not None
    job.experience_months = 48
    assert score_job(job) is None


def test_company_list_is_grouped_by_source(capsys):
    jobs = [
        Job("Senior QA Automation", "DouCo", "Remote", "https://a", "", "", source="DOU"),
        Job("Senior QA Automation", "DjinniCo", "Remote", "https://b", "", "", source="Djinni"),
    ]

    print_results(jobs, json_output=False, companies_only=True, sources=["DOU", "Djinni"])

    output = capsys.readouterr().out
    assert "DOU:\n  DouCo" in output
    assert "Djinni:\n  DjinniCo" in output


def test_vacancy_output_identifies_source_in_text_and_json(capsys):
    job = Job(
        "Senior QA Automation",
        "Example",
        "Remote",
        "https://djinni.co/jobs/123-senior-qa-automation/",
        "Playwright and Python",
        "",
        source="Djinni",
        score=4,
    )

    print_results([job], json_output=False, companies_only=False)
    assert "Источник: Djinni" in capsys.readouterr().out

    print_results([job], json_output=True, companies_only=False)
    assert json.loads(capsys.readouterr().out)[0]["source"] == "Djinni"


def test_linkedin_jobs_url_loads_from_env(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("LINKEDIN_JOBS_URL=https://www.linkedin.com/jobs/\n", encoding="utf-8")
    assert get_linkedin_jobs_url(env_file) == "https://www.linkedin.com/jobs/"


def test_manual_linkedin_url_appears_in_terminal_output(capsys):
    print_results([], json_output=False, companies_only=False, linkedin_url="https://www.linkedin.com/jobs/")

    assert "LinkedIn Jobs (manual search): https://www.linkedin.com/jobs/" in capsys.readouterr().out


def test_html_report_makes_every_vacancy_open_in_new_tab(tmp_path):
    jobs = [
        Job("DOU role", "DouCo", "Remote", "https://jobs.dou.ua/companies/dou/vacancies/1/", "", "", source="DOU"),
        Job("Djinni role", "DjinniCo", "Remote", "https://djinni.co/jobs/123-djinni-role/", "", "", source="Djinni"),
    ]
    report = tmp_path / "jobs.html"

    write_html_report(jobs, report, linkedin_url="https://www.linkedin.com/jobs/")

    content = report.read_text(encoding="utf-8")
    assert content.count('target="_blank"') == 3
    assert 'href="https://jobs.dou.ua/companies/dou/vacancies/1/"' in content
    assert 'href="https://djinni.co/jobs/123-djinni-role/"' in content
    assert 'href="https://www.linkedin.com/jobs/" target="_blank"' in content