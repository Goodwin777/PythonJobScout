# QA Job Scout

Multi-source command-line vacancy scout for senior and lead QA automation roles. DOU Jobs is the first implemented source; the project is intended to grow with additional job boards and company ATS feeds.

## Sources

Implemented:
- DOU Jobs public QA/remote RSS feed.

Planned:
- Djinni listings/RSS, RemoteOK, WeWorkRemotely, and Remotive.
- Public Greenhouse, Lever, Ashby, Workable, and SmartRecruiters feeds for configured companies.

The current DOU agent matches senior/lead QA automation and SDET roles requiring Playwright or Cypress plus TypeScript or Python, rejects hybrid/junior/intern/trainee roles, checks direct vacancy pages, and records live jobs in SQLite.

## DOU Feed URL

The currently implemented DOU RSS URL is read only from `DOU_FEED_URL` in `.env`. Edit that value to change the DOU listing; the URL is not set by a command-line option or hard-coded in the worker.

## Install and run

```sh
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python dou_scout.py
```

Print JSON with `python dou_scout.py --json`. Print distinct companies from all current matching live jobs with `python dou_scout.py --companies-only`. The default SQLite database is `jobs.db`. Tests: `python -m pytest`.