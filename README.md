# QA Job Scout

The command-line agent searches DOU Jobs, Djinni, and LinkedIn for senior/lead QA automation and SDET roles requiring Playwright or Cypress plus TypeScript or Python. It rejects hybrid/junior/intern/trainee roles, applies the 5+ years experience filter, and verifies vacancy data. LinkedIn uses public guest endpoints without cookies or authentication; it stops on HTTP 429 and applies a configurable delay. The LinkedIn UI link is also included for manual browsing.

## Feed URL

The DOU and Djinni RSS URLs are read from `DOU_FEED_URL` and `DJINNI_FEED_URL` in `.env`. LinkedIn guest search and detail endpoints are configured by `LINKEDIN_SEARCH_API` and `LINKEDIN_DETAIL_API`; `LINKEDIN_JOBS_URL` controls the manual LinkedIn link. Djinni and LinkedIn company, location, and experience metadata are read from vacancy details.

## Editable filters

Edit `filters.yaml` to change role terms, required automation tools and languages, exclusions, location rules, closed-job phrases, score weights, minimum score, and LinkedIn query/page/rate settings. `experience.dou_level` controls DOU's server-side experience filter (`5plus` by default); Djinni and LinkedIn experience is read from vacancy details and checked against the configured minimum. Accepted DOU values are `5plus`, `3-5`, `1-3`, `0-1`, or an empty string to disable the facet. To use another filter file, pass `--filters path/to/filters.yaml`.

## Install and run

```sh
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python dou_scout.py
```

By default, the search does not create or write to SQLite and prints all current matches. URLs are clickable in terminals that support OSC 8 hyperlinks. Add `--store` to save seen vacancies in `jobs.db` and show only new matches on later runs.

Use `python dou_scout.py --json` for JSON output with the source on each result. Generate `jobs.html` with links that open in new tabs using `python dou_scout.py --html`; choose another report path with `python dou_scout.py --html report.html`. To list distinct matching companies grouped by source, run `python dou_scout.py --companies-only`. Tests: `python -m pytest`.

## Standalone macOS build

With the project virtual environment active, run:

```sh
sh build_macos.sh
```

The standalone folder is `dist/QAJobScout/`; launch it with `./dist/QAJobScout/QAJobScout`. The build script copies `.env` and `filters.yaml` beside the executable so they remain editable. The SQLite database and default HTML report are also created beside the executable. Build on each target operating system separately; this script builds for the current macOS architecture.