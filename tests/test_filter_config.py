from dou_scout import Job, load_filters, main, score_job


def test_custom_yaml_changes_matching_terms(tmp_path):
    config = tmp_path / "filters.yaml"
    config.write_text(
        """roles:
  seniority: [principal]
  qa: [sdet]
  automation: [sdet]
exclude:
  title: []
  text: []
skills:
  automation_tools: [cypress]
  languages: [typescript]
geo:
  excluded_locations: []
  restricted_only: []
  worldwide_remote: []
  remote_terms: [remote]
  kyiv: []
liveness:
  closed_phrases: []
scoring:
  minimum: 2
  weights: {cypress: 1, typescript: 1}
""",
        encoding="utf-8",
    )
    filters = load_filters(config)
    job = Job(
        title="Principal SDET",
        company="Example",
        location="Remote",
        url="https://jobs.dou.ua/companies/example/vacancies/123/",
        description="Cypress and TypeScript",
        published="",
    )

    assert score_job(job, filters) == 2

    job.title = "Senior QA Automation Engineer"
    assert score_job(job, filters) is None


def test_companies_only_does_not_mark_jobs_seen(tmp_path, monkeypatch):
    monkeypatch.setattr("dou_scout.get_feed_url", lambda: "https://jobs.dou.ua/feed")

    def fake_search(feed_url, database, filters=None, include_seen=False, record_results=True):
        assert include_seen is True
        assert record_results is False
        return []

    monkeypatch.setattr("dou_scout.search", fake_search)
    monkeypatch.setattr(
        "sys.argv",
        ["dou_scout.py", "--companies-only", "--db", str(tmp_path / "jobs.db")],
    )

    main()