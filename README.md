# QA Job Scout

The DOU QA vacancy search works. The command-line agent reads the public DOU QA/remote RSS feed, filters senior/lead QA automation and SDET roles requiring Playwright or Cypress plus TypeScript or Python, rejects hybrid/junior/intern/trainee roles, verifies direct vacancy pages, and records live jobs in SQLite.

## Feed URL

The DOU RSS URL is read only from `DOU_FEED_URL` in `.env`. Edit that value to change the listing; the URL is not set by a command-line option or hard-coded in the worker.

## Editable filters

Edit `filters.yaml` to change role terms, required automation tools and languages, exclusions, location rules, closed-job phrases, score weights, minimum score, and DOU experience level. `experience.dou_level` accepts `5plus` (default), `3-5`, `1-3`, `0-1`, or an empty string to disable the facet. To use another filter file, pass `--filters path/to/filters.yaml`.

## Install and run

```sh
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python dou_scout.py
```

Print JSON with `python dou_scout.py --json`. Print distinct companies from all current matching live jobs with `python dou_scout.py --companies-only`. The default SQLite database is `jobs.db`. Tests: `python -m pytest`.