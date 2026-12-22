# QA Job Scout

The command-line agent searches DOU Jobs and Djinni for senior/lead QA automation and SDET roles requiring Playwright or Cypress plus TypeScript or Python. It rejects hybrid/junior/intern/trainee roles and checks live vacancy pages. SQLite recording is optional.

## Feed URL

The DOU and Djinni RSS URLs are read from `DOU_FEED_URL` and `DJINNI_FEED_URL` in `.env`. Edit either value to change its listing. Djinni company, location, and experience metadata are read from the vacancy page's structured data.

## Editable filters

Edit `filters.yaml` to change role terms, required automation tools and languages, exclusions, location rules, closed-job phrases, score weights, minimum score, and DOU experience level. `experience.dou_level` accepts `5plus` (default), `3-5`, `1-3`, `0-1`, or an empty string to disable the facet. To use another filter file, pass `--filters path/to/filters.yaml`.

## Install and run

```sh
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python dou_scout.py
```

By default, the search does not create or write to SQLite and prints all current matches. Add `--store` to save seen vacancies in `jobs.db` and show only new matches on later runs. Print JSON with `python dou_scout.py --json`. Generate an HTML report with all vacancy titles clickable and opening in new tabs using `python dou_scout.py --html` (or `--html report.html`). Print matching companies grouped under DOU and Djinni with `python dou_scout.py --companies-only`. Tests: `python -m pytest`.