# Build notes: Binggio 0.1 (open-source package)

Built 29 Oct 2026 from components of the POC (`C:\enterprise-intelligence-poc`, read only, never
modified). Eight parts.

| Part | What | Proof |
| --- | --- | --- |
| 1. Package | `binggio` package, standard library only; CLI and Python API; demo bank with its 429 approvals | `test_golden` (10 verified questions), `test_workspace`, `test_cli` |
| 1. Content fingerprints | Approvals bound to file content, not file times; `binggio migrate` re-binds older workspaces without losing approvals | `test_fingerprints`: touching files keeps 429 approvals; editing one file makes only its dependents stale |
| 2. Onboarding fixes | Hard stops removed (100 tables / 600 links); every candidate in the review list; better key suggestions; one-to-one and extension tables; links through non-ID names; auto-approval never takes one-to-one links; `binggio impact` | `test_onboarding` (10-table collections source): 12 links, all real (was 54 with 35 noise); 10 of 10 keys right (was 11 of 50 roles wrong); 0 existing approvals stale |
| 3. Whole-table answers, Excel | Answers read whole tables (up to 1,000,000 rows), not the 2,500-row sample; long lists show 200 rows and the total; queries stop after 120 s; Excel connector | `test_large_tables` (60,000 loans), `test_excel` |
| 4. Databases | SQL Server (pymssql), Oracle (python-oracledb thin), PostgreSQL, SQLite: read-only SELECT with a row limit; declared primary keys kept; password never stored | `test_database` (SQL each dialect sends, value types); live: `tools/check_database.py` |
| 5. Cross-source | The same bank as CSV, Excel and SQLite gives identical answers through the whole first-run path | `test_cross_source`; live SQL Server / Oracle: `tools/check_database.py --cross-source` |
| 6. First-run flow | `binggio onboard`: impact -> roles -> links -> concepts -> words for codes; `--accept-suggestions` | `test_onboard_flow`: onboard collections, define "broken promise" = kept N, ask; 11 loans, matching the independent count |
| 7. The app | `binggio ui`: start screen, data sources (CSV, Excel, SQLite, SQL Server, Oracle, PostgreSQL), explore, onboarding, review (roles, relationships, concepts, terms: approve / reject / revoke / reopen, bulk), relationship map, ask with provenance, activity, settings. Standard library server on 127.0.0.1 with a session token and host check; secrets in memory only | `test_ui` (token and host checks, overview, 10 sample questions match the verified answers, full new-user flow); simulator journey `web app` (installed command, API, and all 11 screens in a browser when Playwright is present) |
| 8. Speed | Within one status, review or answer call each table's profile and freshness are worked out once (`evaluation_scope`); nothing is reused across calls | demo `status`: 8.4 s -> 0.7 s, identical results |

## 0.3.1 (21 Dec 2026): fixes to what 0.3.0 shipped with

Found by trying 0.3.0 the way a person would, on the sample bank and the business demo workspaces.

- **Wrong answers fixed.**
  - "list customers with active loans" listed a customer's name once for each loan (92 rows for 38
    customers). A list of a table's rows now shows each row once, the rows that have a related loan.
  - "how many by segement?" counted the customer_segments table and dropped "by segment". A question that
    does not say what to count is now refused, with an example of how to ask it.
- **Follow-ups without a model.** "How many of these customers have an active loan?" is answered by the
  rules, limited to the rows of the earlier answer, and only when "these" are the same kind of rows. An
  answer of counts or totals keeps the rows it counted (up to 200), so it can be followed up.
- **Rules first, then the model, then a refusal that keeps both.** When neither answers, the refusal gives
  the rules' reason and the model's, and keeps the rewordings the rules can answer.
- **Groq and other services behind Cloudflare.** Binggio names itself (`binggio/<version>`) when it calls a
  model; Python's default client name was refused with HTTP 403, error code 1010, and reported as a bad key.
- **Data story page.** It showed "Unknown story" since 0.2.1: the saved-stories viewer had the same function
  name and replaced it. Both pages work again.
- **Clearer answers and refusals.** A spelling the rules corrected is said ('Read "segement" as segment');
  the answer says when it used a main date or which columns could name the rows; percentages say what they
  are of; counts are labelled "number of <table>". "customers by segment" offers "How many customers by
  segment?" to click instead of assuming a count; "segment wise" means by segment; "at least 1 X", "one or
  more X" mean having an X. The top bar says "Rules only" when BINGGIO_PLANNER=rules, and the Ask page no
  longer says a model is needed to ask.
- **Command line.** `-w` works after the command too (`binggio ui -w my-data`).
- Measured: business set 72 of 98 right, 0 wrong; Spider dev 248 of 1,005 right, 0 open wrong; train 1,622 of 8,549 right, 1 open wrong (train_station, known).
  Full suite 207 passed.

## 0.3.0 (20 Dec 2026): measured on business questions, and what a person settles once

- **A person-checked business question set** (`bench`, not shipped): 100 questions over Northwind (MIT),
  the UCI bank marketing data (CC BY 4.0) and seaborn's NYC taxi trips (BSD), written with reference SQL
  before Binggio ran on them, every answer checked by a person. With the column roles, links, row names,
  main dates, a 14-word glossary and one calculation approved by that person: **72 of 98 right with no
  model, 0 wrong**, 26 refused with the reason (two questions are being reworded). Before this work: 17.
- **Row names** (`registry.row_names`, `Workspace.name_rows`): which column, or two side by side, a
  table's rows are called by. Without one, an answer that could show several name columns shows the key
  and says which columns could be the name (`provenance.row_name_choices`).
- **Main dates** (`registry.main_dates`, `Workspace.set_main_date`): used only when a question names no
  date ("orders in 1997", "per month", "placed in March"); a verb that names a date column decides first.
  Every answer that used one says so (`provenance.main_dates`).
- **Calculations** (`registry.calculations`, `Workspace.add_calculation`): a formula over approved number
  columns of one table, numbers, + - * / and brackets, with the words people use for it; used like a
  column. Anything else in a formula is refused at approval.
- **Percentages**: the share of rows that meet exactly one condition, also per group.
- **Grammar**: which X has the most Y; top N by number of; the question's own table decides a value found
  in several ("customers in Germany"); "Mexico City" is asked about, not read as Mexico; a person's name
  next to another value is never resolved that way; average per its own table is one average; cheapest;
  "price" for UnitPrice; "order" as a noun; yes/no columns ("products that are discontinued"); having an
  amount (> 0), no amount (= 0), negative / positive; plural and spelled-out values ("students",
  "university degree", "June" for jun, "successful" for success); verbs for columns ("shipped to",
  "paid in", "picked up in", "dropped off in"); which X has the highest average Y. A ranking never names
  "no value" as its top.
- **Safety fixes**: values are looked up over every row, not the first 5,000 (a value seen only late in a
  table was invisible, and a value seen early in one column could be taken as found there only). "Who"
  is never answered with another row's key. The question guard no longer refuses "age of" or "25 years
  old" when an approved column holds it, nor a word a team glossary defines. The benches now apply the
  same question guard as `Workspace.ask`.
- **Spider** (rules only, same guard as `ask`): dev 247 of 1,005 right, 0 open wrong (5 reviewed Spider
  mistakes); train 1,619 of 8,549 right, 1 open wrong (train_station, known since 0.3.0 work began). Entries Claude reviewed are marked "to confirm by ashish" in
  `bench/spider_reviewed.json`.
- **A raw file from a person** (UCI bank-full, 45,211 rows, `train.csv`, semicolons): out of the box 3 of
  30 questions right, 0 wrong: the file name says nothing, so "customers" is unknown and is asked about.
  After teaching 10 words (customers = the table, subscribed = y, ...): 26 of 30 right, 0 wrong.
- Proof: `tests/test_business_grammar.py`; full suite 206 passed.

## 0.3.0 (14 Dec 2026): questions answered without an LLM

- **Binggio's own rules plan a question first** (`binggio.engine.planner`), from approved meanings
  only: words to approved tables, columns, definitions and concepts (longest phrase first, short
  forms such as `dept`, "full name"); values looked up in the data, so a filter only uses a value
  that exists; shapes: how many, count of different, total / average / maximum / minimum (several
  at once), for each / per / by, top N and ranked by, which X has the most Y, sorted by, more than /
  less than / between, A or B, not A, before / after / since a year. The plan goes through the same
  validator as a model's plan.
- **Never a guess.** Every word must be accounted for; ranking, comparison and ordering words must be
  used by a rule that was applied; a value found in several columns, a generic word ("id", "name")
  that several tables in play have, a short column name from a table the question does not name, two
  values of one column asked for together ("both A and B"), a join that would repeat rows: each
  makes the planner say it is not sure, with the reason and the choices.
- **`BINGGIO_PLANNER`**: `auto` (default: rules first, a model only when they are not sure), `rules`
  (never a model), `model` (as before). Without a model, a question the rules are not sure of is
  refused with the reason (`MODEL_NOT_CONFIGURED`, so the app still offers to choose a model). Each
  answer says `pipeline.planned_by`: `rules` or `model`.
- **Measured** (`python -m bench questions`): Spider's 20 dev databases, which the rules were never
  tuned on, 1,005 questions: 149 answered right with no model (14.8%), 2 answered differently from
  Spider, both from Spider's quoting (its SQL compares against " Little Lever Urban District " with
  spaces), the rest refused. On the 24 training databases: 200 right; the 7 that differ are Spider SQL
  mistakes or debatable (for example tracks joined to albums through `genre_id`, a start date listed
  twice). Refused questions go to a model when one is set up.
- Proof: `tests/test_planner.py` (16 tests); full suite 146 passed.

## 0.3.0 also includes: rule test bench and discovery fixes (engineering plan tasks 0.1 to 0.5)

- **`bench/`** (repository only, not in the package): public databases with known right answers,
  for measuring every rule before it may approve automatically. `python -m bench sources` lists
  the sources and their licences (Spider and BIRD, both CC BY-SA 4.0); `import` turns a
  downloaded dataset into draft label files; `list`, `show`, `validate`, `stats`.
- **Label format `binggio-bench-labels/1`**: one JSON file per database with primary keys, links,
  roles (the library's own role names), meanings, masters and hierarchies. Each label says who it
  comes from: the dataset's annotators, a named person, or a suggestion that is never scored.
- **Labelling tool**: `python -m bench review ID --who NAME` gives every column its role with one
  key, showing counts and values read from the SQLite file; saved after every answer.
- Downloads and labels live in `BINGGIO_BENCH_HOME` (default `~/.binggio-bench`); label files
  keep the datasets' licence and are not committed (`bench/LICENSES.md`).
- **Scoring harness (task 0.4)**: `python -m bench score` onboards every labelled database in a
  throw-away workspace (profile, discover, automatic approval as a dry run) and scores links and
  roles against the labels; reports hold names and counts only, never data values.
- **First baseline, Spider (166 databases, 793 labelled links)**: discovery finds 63.6% of links;
  at score 0.90 its candidates are 90.6% right. Automatic approval approved 14 links, all right
  (precision 100%) but only 1.8% of links, because Spider's tables are small and the policy needs
  at least 20 rows and 10 distinct keys; 218 more right links and 12 wrong ones are held back by
  that size rule alone. Automatic role approvals: 95 of 96 scored right.
- **Fix found by the bench**: a SQLite source with text that is not valid UTF-8 (Spider's wta_1)
  stopped discovery; such text is now read with the bad bytes replaced, as CSV files already are
  (`test_database.py`).
- **Labelled set `spider_core30` (task 0.3)**: 30 databases, 1,173 labelled columns, 133 masters.
  Ashish labelled twelve by hand and settled the open questions; the rules he worked out
  (`bench/LABEL_RULES.md`) were applied to the rest and are tagged `claude (ashish rules)`.
  `python -m bench score --who NAME` scores against one person's labels only.
- **Fix found by the bench: no automatic MEASURE approval for an ID column.** The measure-name check
  matched words inside words, so `car_makers.Country` (country IDs) passed as containing "count" and
  was approved as a measure. Names are now matched as whole words, and a column whose values match
  another table's key is never approved as a measure automatically (`test_autonomy_rules.py`).
  Automatic role approvals on all of Spider: 99 of 99 scored right.
- **Decisions report**: every score now puts each decision in one of three buckets (approved
  automatically and right, approved automatically and wrong, or asked) with the minutes of
  questions per database. The rule: never guess; wrong automatic approvals must stay at 0 and the
  questions should fit in about 15 minutes. On `spider_core30`: 75 automatic approvals, all right;
  median 9 minutes of questions, 20 of 30 databases within 15; 69% of link questions would be
  answered "no" and 86 right links are never asked about, which is the next work.
- **Link questions (`autonomy.link_questions`)**: a link Binggio cannot prove becomes a yes/no question
  only when the names match; a column whose name matches no candidate gets one "which table does it
  point at?" question (up to five tables, best first, plus "none of these") instead of a yes/no for
  each table its small numbers happen to fit. On `spider_core30`: link questions 475 -> 218, and 174 of
  the 179 yes/no questions would be answered yes (was 146 of 475).
- **Discovery finds more real links** (still only proposed; nothing is approved more easily):
  `album_id -> albums.id` counts as matching names; a link table's key columns are tried
  (`playlist_tracks.track_id`, `film_actor.film_id`); a column named after another table is tried
  whatever role the profiler gave it (`car_makers.country`); a column named after its own table is a
  key (`grapes.grape`); links to small tables (two stores) are proposed when names match and every
  value is found, marked `few_values`, and are only ever asked. Real links never asked about on
  `spider_core30`: 86 -> 50 (13 of them involve tables that are empty in Spider). All of Spider: links
  found 63.6% -> 77.9%; automatic approvals 17 links and 102 roles, all right.
- Ashish confirmed 8 links Spider does not record (for example `Accounts.customer_id -> Customers`);
  they are person labels in the bench.
- Proof: `tests/test_bench.py` (11 tests), `tests/test_autonomy_rules.py` (3),
  `tests/test_discovery_questions.py` (3); full suite 130 passed.

## 0.2.1 (12 Dec 2026)

Stories and four more charts.

- **Stories** (`binggio/stories.py`, a Stories page). "Pin to story" on any chart, including one
  reached by drilling, adds it to a new or existing story with a title and a note. A story keeps
  the checked plan behind each chart, never its numbers: opening it runs every plan again on the
  current approved data (values clicked while drilling are checked against the data again). A
  chart whose plan no longer passes, because an approval was withdrawn or a value has gone, says
  "This chart needs checking" with the reason instead of showing an old number. Charts can be
  retitled, annotated, moved up and down and removed; the view chosen on a card is kept.
- **Export** writes one HTML file with ECharts, the chart code, the numbers at that moment and the
  steps behind each chart inlined: it opens in any browser offline, with the views switchable.
  Drilling needs Binggio, and the file says so.
- **Treemap and sunburst** for an answer broken down by two columns that are consecutive levels of
  an approved drill path, with a count or total that can be added up and every row present (an
  answer cut off at 200 rows is not drawn as a tree). Clicking a block drills like a bar.
- **Running total (S-curve)** for one date breakdown and a count or sum. Not offered when the date
  is the period of an approved snapshot table: adding up periods would count the same records
  again.
- **Spread (box plot)**: lowest, quarter, median, three quarters and highest of the measure behind a
  one-category answer, per group, computed by the engine on every row (`POST /api/viz/spread`). A
  snapshot table needs one period first.
- The chart code is in `ui/static/charts.js`, shared by the app and the exported stories.
- The funnel waits for 0.2.2 with the other charts that need a new approval (a stage order).

## 0.2.0 (12 Dec 2026, released together with 0.2.1)

Charts and drilling (`binggio/viz.py`, `binggio/drill_paths.py`, the Ask page).

- **The chart is chosen from the answer, not guessed.** Each answer now says what every column is
  (a category, a date, a number and how it was computed). The Ask page offers only the views that
  fit: Number; Bar and Column; Line, Area and Column for a date; Bar + line for two measures;
  Stacked, Grouped and Heat grid for two categories; Scatter for rows with two or three numbers;
  Table always. When every bar would be the same height (one row per store, each counted once),
  the table comes first.
- **Shares are checked.** Donut and Pareto are offered only when the answer has one breakdown and
  an additive total, and Binggio has run the same question without the breakdown and found that
  the parts add up to it exactly. A count of distinct items that appear in several groups, rows
  with no value for the breakdown, or an answer cut off at 200 groups: no shares, and the card
  says why.
- **Clicks are checked plans.** A click on a bar, slice or cell opens a menu: drill down along an
  approved drill path, break down by any approved column of the table, or show the rows behind the
  number. Each is a new canonical plan (`POST /api/drill`) validated and run by the engine like a
  question's plan, so it needs no model call and keeps every rule (snapshot tables are still never
  added up across periods). A clicked category value is accepted only after Binggio finds it
  exactly in that column of the table's copy (`viz.verify_literals`); the engine treats it like a
  value from a short code list. A trail of steps on the card leads back.
- **Drill paths** are a new Review tab. Binggio proposes paths from approved columns: hierarchy
  columns, and pairs where every value of the lower level has one value of the level above on all
  rows (within each period for a snapshot table). Paths down to the table's own row identifier,
  and paths under a status, are not proposed (they are true of every column and say nothing). A
  person approves a path with a reason, or makes one; it is checked on every row again first. An
  approval is tied to the table's data and needs checking again when the data or its fixes change.
- **Drilling into a follow-up answer** ("which of these") is refused for now, with the reason.
- Apache ECharts 5.6.0 (Apache-2.0) is included as `ui/static/vendor/echarts.min.js` with its
  licence and notice (`THIRD_PARTY_NOTICES.md`). The page loads it from Binggio itself.

## 0.1.10 (23 Nov 2026)

Any model for questions in your own words (`binggio/llm.py`). Providers: OpenAI (still the default,
same settings as before), Anthropic Claude (its own API; the plan is returned through a tool with the
plan schema), Google Gemini (Google's OpenAI-compatible address), Azure OpenAI (deployment address,
`api-key` header), and any OpenAI-style service at `BINGGIO_LLM_BASE_URL`, including a model on this
computer, which needs no key. The fixed list of four GPT models is gone: any model name works, and
`BINGGIO_LLM_ALLOWED_MODELS` lets an organisation limit the choice. Where a service does not support
the strict JSON schema, Binggio uses JSON mode, then the schema in the instructions, and remembers
what worked for the session; a service that refuses a temperature setting is asked again without
one. The plan is checked by `validate()` exactly as before, whatever wrote it. Settings has a
provider choice, an address field where needed, and a "Check the connection" button (one short
model call, only when pressed). Error messages name the provider and the likely cause (refused key,
unknown model, rate limit) and never contain the key. The acceptance tests' second opinion uses the
same settings. `tests/test_llm.py` checks each provider's request against local stand-ins and asks
a demo question end to end through a Claude-style service.

Test data and examples use a fictional retail chain only (`tests/fixtures/retail_schema.py`: stores,
staff, districts, assortments, zones, products); the earlier test generator and the examples in
comments are replaced; the Masters page and README speak of staff, stores and products.

One fix (profiler 5.3.1): when a file is sorted by month, the first 2,500 rows read can all be the
same month. The all-rows check already saw more than one value, but the column kept the sample's
distinct count of 1 and was set aside as "no information", hiding the reporting month. Such columns,
and every period column, now get their distinct count from all rows
(`test_a_file_sorted_by_month_keeps_its_months`). Profiles made by 5.3.0 are refreshed on the next run.

## 0.1.9 (6 Nov 2026)

All tables at once. Tables are prepared in worker processes (one table each, started with
`python -c`, so it behaves the same on Windows, macOS and Linux) and profiled in threads (SQLite work
runs outside Python's lock); a table of 300,000 rows or more also has its columns counted by
several threads. Same results as one at a time (`tests/test_parallel.py` compares both, copies and
profiles). On a 2-core test machine with 1.5 million rows: preparing 10.7 s -> 5.9 s, profiling
33.5 s -> 17.8 s; more cores, more tables at once.

Found on the way: the "empty cell" test used lower() and trim() on every cell, which allocate
memory, and SQLite has one memory lock for all threads, so two threads ran ten times slower than
one. It now uses LIKE and GLOB (no allocation) with the same meaning of empty.

Also in 0.1.9: data fixes recommended from the profiles (`fix_advice.py`, Review > Data fixes): trim
stray spaces, one case for values that differ only by case, read numbers written as text ($1,234.50,
never in identifier columns), empty out placeholders ("-", "#N/A"), add a date column for dates
written as text (day/month order settled on every row), keep digits only where a key matches its
master only by digits. A person approves or sets them aside; approved ones are ordinary data fixes.
The masters analysis is saved and reused until a table's data or profile changes, and runs in the
background (the Masters page loaded slowly: it re-read every identifier column on every visit).
Overview tiles restored (a class renamed for the Masters cards had also caught them).

`BINGGIO_WORKERS` sets how many tables at once (default: the number of cores, at most 16; 1 = one
at a time); `BINGGIO_PROCESSES=0` prepares tables in the main process.

## 0.1.8 (6 Nov 2026)

Faster whole-table profiling (same results). On the 1.5-million-row test data the largest table
went from 32 s to 8 s: the check "identifier + reporting month is unique" called Python for every
cell (15 million calls on a 720,000-row table) and now runs in SQL; empty cells are counted for every
column in one pass; exact distinct counts are kept for keys, references, codes and columns unique
in the rows read (other columns show the distinct count of the rows read, their empty count stays
whole-table); "one value only" is checked on every row only where the rows read show one value.

## 0.1.7 (6 Nov 2026)

Built for the way large organisations export data: monthly snapshots, references stored as
domain / id / version, people stored as blocks of columns, flattened hierarchies. Tested on nine
tables of a fictional retail chain with those problems (`tests/fixtures/retail_schema.py`): every
name and value is invented.

| What | 0.1.6 | 0.1.7 |
| --- | --- | --- |
| Relationships found on the nine-table test data | 0 (no column unique: one row per record per month and version) | 8 masters proposed (Staff with 13 member columns in 6 tables, Store, District, Assortment, Zone, Cost centre, Legal entity, Calendar); 40 links once approved |
| Distinct / empty counts | first 2,500 rows | every row (1.5 million rows profiled in 51 s, prepared copies included) |
| Versions, levels, codes, flags as Measure | yes | no |
| Approvals after a profiler improvement | could go stale | kept: column approvals bind to the column and the table's content (signature rule 4; older workspaces are migrated before re-profiling, only approvals current under the old rule are carried) |

New: `masters.py` (recommend / approve / build / link), `profiling/shapes.py` (name endings and
groups), snapshot guard in the engine, data fix "Add a date column", Review › Masters, masters at
the centre of the map. Tests: `tests/test_masters.py`.

## 0.1.4 (6 Nov 2026)

Measured on a 100-table workspace with 10 million rows (372 MB of CSV), standard library only:

| What | 0.1.3 | 0.1.4 |
| --- | --- | --- |
| Profile 100 tables | 88 s (date detection tried six formats on every value) | 4 s |
| Find relationships | 125 s, 2,333 candidates (counters such as row_id linked to each other) and none of the 96 real account links (parent keys read on the first 200,000 rows only) | 24 s to prepare the tables once, then 30 s; 98 candidates, all real |
| Sum of 3,000,000 transactions by channel | refused (over 1,000,000 rows) | 24 s the first time, 2 s after |
| Same, grouped through a join to 600,000 accounts | refused | 11 s |
| Data story for the source | minutes; dimensions of linked tables from partial lookups | 10 s, then instant until data or decisions change |

New: data fixes (`prepared.py`), whole-table key checks, links a person adds (`links.py`), what
discovery tried (`graph.attempts`), answer cache (`engine/answer_cache.py`), navigation guard in
the app (late replies never write into the next page). Tests: `test_steward_tools`.

## Before publishing

- [ ] Run the UAT agent (`python uat\run_uat.py --with-model --sqlserver "host=localhost;database=master;windows"`),
      decide every AMBIGUOUS case in `uat\reports\UAT_results_<time>.xlsx`, and release when its
      Summary tab says "Ready to release: YES".

- [ ] Build the release from a clean checkout, or delete `build\` first: a leftover `build\lib`
      once put a stale `migrate.py` into the wheel (the simulator now checks every installed file
      against the source).

- [ ] Licence: AGPL-3.0-or-later. Add the official text, unchanged, as `LICENSE`:
      `Invoke-WebRequest https://www.gnu.org/licenses/agpl-3.0.txt -OutFile C:\binggio\LICENSE`
      (the UAT agent fails LIC-01 until it is there).
- [x] Copyright and trademark owner: Ashish Kumar (individual), in every header and notice. For
      dual licensing you must own all the code: use the CLA in CONTRIBUTING.md for outside contributions.
- [ ] Check the name `binggio` is free on PyPI; register it, and the matching GitHub organisation.
- [x] Trademark: device mark (logo + "BINGGIO - Enterprise Context Intelligence") filed in India,
      class 42 (temp. ref. 15548209) and class 9 (temp. ref. 15548358). Use ™, never ® until granted.
- [ ] Ask the attorney about a separate word mark BINGGIO (the device marks protect the logo design).
      Keep dated evidence of use from launch (PyPI release, repository, screenshots). Policy: TRADEMARKS.md.
- [ ] Run `pip install -e .[all]` and `pytest -q` on Windows, macOS and Linux.
- [ ] Run `tools/check_database.py sqlserver ... --cross-source` against SQL Server 2019 (installed
      on the development PC) and against an Oracle Free container.
- [ ] Decide which demo-bank data may be published (it is synthetic).

## Known limits in 0.1

- Ratios, relative time windows, durations, period change, conditions on counts: refused.
- A table over 1,000,000 rows is refused for answers (profiling and discovery still work).
- Composite primary keys are not used as declared keys.
- `binggio refresh` re-reads Excel and database sources in place; CSV folders are re-added.
