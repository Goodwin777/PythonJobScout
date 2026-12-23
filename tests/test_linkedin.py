import httpx

from dou_scout import get_linkedin_api_urls, load_filters, search_linkedin_jobs


def test_linkedin_api_urls_load_from_env(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text(
        "LINKEDIN_SEARCH_API=https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search\n"
        "LINKEDIN_DETAIL_API=https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/{job_id}\n",
        encoding="utf-8",
    )

    assert get_linkedin_api_urls(env_file) == (
        "https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search",
        "https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/{job_id}",
    )


def test_linkedin_search_parses_job_details_and_experience(tmp_path, monkeypatch):
    search_html = """<ul><li><div data-entity-urn="urn:li:jobPosting:123">
      <a class="base-card__full-link" href="https://www.linkedin.com/jobs/view/123/"></a>
      <h3 class="base-search-card__title">Senior QA Automation Engineer</h3>
      <h4 class="base-search-card__subtitle">Example</h4>
      <span class="job-search-card__location">Ukraine</span>
    </div></li></ul>"""
    detail_html = """<div class="show-more-less-html__markup">
      6+ years of commercial QA experience. Playwright and TypeScript.
    </div>"""

    class MockClient:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

        def get(self, url, params=None):
            request = httpx.Request("GET", url)
            if url.endswith("/search"):
                assert params["f_WT"] == "2"
                assert params["f_TPR"] == "r604800"
                return httpx.Response(200, text=search_html, request=request)
            return httpx.Response(200, text=detail_html, request=request)

    monkeypatch.setattr("dou_scout.httpx.Client", lambda **kwargs: MockClient())
    monkeypatch.setattr("dou_scout.time.sleep", lambda _delay: None)

    jobs = search_linkedin_jobs(
        "https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search",
        "https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/{job_id}",
        str(tmp_path / "unused.db"),
        load_filters(),
    )

    assert len(jobs) == 1
    assert jobs[0].source == "LinkedIn"
    assert jobs[0].company == "Example"
    assert jobs[0].experience_months == 72
    assert jobs[0].score > 0
    assert not (tmp_path / "unused.db").exists()