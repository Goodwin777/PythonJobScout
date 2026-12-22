# DOU QA Job Scout

Command-line search agent for DOU Jobs. It reads a DOU RSS feed, matches senior/lead QA automation and SDET roles requiring Playwright or Cypress plus TypeScript or Python, rejects hybrid/junior/intern/trainee roles, checks direct vacancy pages, and records live jobs in SQLite.

## Feed URL

The RSS URL is read only from `DOU_FEED_URL` in `.env`. Edit that value to change the listing or filters; the URL is not set by a command-line option or hard-coded in the worker.

## Install and run

```sh
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python dou_scout.py
```

Print JSON with `python dou_scout.py --json`. Print distinct companies from all current matching live jobs with `python dou_scout.py --companies-only`. The default SQLite database is `jobs.db`. Tests: `python -m pytest`.