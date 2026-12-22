import httpx

from dou_scout import Job, get_feed_url, is_direct_job_url, is_live_job, parse_feed, score_job


def make_job(**changes):
    values = {
        "title": "Senior QA Automation Engineer",
        "company": "Example",
        "location": "віддалено",
        "url": "https://jobs.dou.ua/companies/example/vacancies/123/",
        "description": "Playwright with Python; remote work from Ukraine.",
        "published": "",
    }
    values.update(changes)
    return Job(**values)


def test_feed_url_is_loaded_from_env_file(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("DOU_FEED_URL=https://jobs.dou.ua/custom/feed/\n", encoding="utf-8")
    assert get_feed_url(env_file) == "https://jobs.dou.ua/custom/feed/"


def test_parse_dou_feed_extracts_company_and_description():
    xml = """<rss version="2.0"><channel><item>
      <title>Senior QA Automation Engineer (Python, Playwright) в Example, віддалено</title>
      <link>https://jobs.dou.ua/companies/example/vacancies/123/?utm_source=feed</link>
      <description>&lt;p&gt;Playwright with Python&lt;/p&gt;</description>
      <pubDate>Mon, 21 Dec 2026 10:00:00 +0200</pubDate>
    </item></channel></rss>""".encode("utf-8")

    jobs = parse_feed(xml)

    assert len(jobs) == 1
    assert jobs[0].title.startswith("Senior QA Automation Engineer")
    assert jobs[0].company == "Example"
    assert "Playwright with Python" in jobs[0].description


def test_filter_requires_role_and_both_skill_groups():
    assert score_job(make_job()) is not None
    assert score_job(make_job(title="Junior QA Automation Engineer")) is None
    assert score_job(make_job(description="Playwright with Java")) is None
    assert score_job(make_job(description="Cypress and TypeScript")) is not None
    assert score_job(make_job(description="Hybrid role with Playwright and Python")) is None
    assert score_job(make_job(location="Remote, Crimea")) is None
    assert score_job(make_job(title="Senior Manual QA Engineer")) is None


def test_live_check_rejects_non_card_closed_and_redirect_urls():
    assert is_direct_job_url("https://jobs.dou.ua/companies/example/vacancies/123/")
    assert not is_direct_job_url("https://jobs.dou.ua/vacancies/?category=QA")

    def handler(request):
        if request.url.path.endswith("/closed/"):
            return httpx.Response(200, text="Vacancy closed")
        if request.url.path.endswith("/redirect/"):
            return httpx.Response(302, headers={"Location": "/companies/example/vacancies/123/"})
        return httpx.Response(200, text="Senior QA Automation Engineer")

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        assert is_live_job("https://jobs.dou.ua/companies/example/vacancies/123/", client)
        assert not is_live_job("https://jobs.dou.ua/companies/example/vacancies/closed/", client)
        assert not is_live_job("https://jobs.dou.ua/companies/example/vacancies/redirect/", client)
