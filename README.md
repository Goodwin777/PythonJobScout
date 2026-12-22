# QA Job Scout

The command-line agent searches DOU Jobs and Djinni for senior/lead QA automation and SDET roles requiring Playwright or Cypress plus TypeScript or Python. It rejects hybrid/junior/intern/trainee roles, applies the 5+ years experience filter, and verifies direct vacancy pages.

## Feed URL

The DOU and Djinni RSS URLs are read from `DOU_FEED_URL` and `DJINNI_FEED_URL` in `.env`. Edit either value to change its listing. Djinni company, location, and experience metadata are read from the vacancy page's structured data.

## Editable filters

Edit `filters.yaml` to change role terms, required automation tools and languages, exclusions, location rules, closed-job phrases, score weights, and minimum score. `experience.dou_level` controls DOU's server-side experience filter (`5plus` by default); Djinni's required experience is read from the vacancy's structured data and checked against the corresponding minimum. Accepted DOU values are `5plus`, `3-5`, `1-3`, `0-1`, or an empty string to disable the facet. To use another filter file, pass `--filters path/to/filters.yaml`.

## Install and run

```sh
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python dou_scout.py
```

By default, the search does not create or write to SQLite and prints all current matches. URLs are clickable in terminals that support OSC 8 hyperlinks. Add `--store` to save seen vacancies in `jobs.db` and show only new matches on later runs.

Use `python dou_scout.py --json` for JSON output with the source on each result. Generate `jobs.html` with links that open in new tabs using `python dou_scout.py --html`; choose another report path with `python dou_scout.py --html report.html`. To list distinct matching companies grouped by source, run `python dou_scout.py --companies-only`. Tests: `python -m pytest`.