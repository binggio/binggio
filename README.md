![binggio: Enterprise Context Intelligence](https://raw.githubusercontent.com/binggio/binggio/main/docs/assets/binggio.png)

# Binggio™

<!-- mcp-name: com.binggio/binggio -->

**Governed answers from your data.** Binggio answers questions only from meanings a person has
approved: which column is a key, how tables link, what "delinquent" means. When it cannot answer
precisely it says why, instead of guessing.

- Works on your machine, with your files and databases. Nothing is written back to any source.
- Every answer shows the terms, filters, links and sources it used.
- Approvals are recorded with who made them and why, and stop being used the moment the data
  they were made on changes.

### See it in action

https://github.com/user-attachments/assets/9e9f4222-eaf0-4bb0-8a2d-7a162eb2bc14

A two-minute tour: the sample bank, questions with provenance, review and approval, the
relationship map, adding your own CSV files, and the data story.

## Install

```bash
pip install binggio                 # CSV and SQLite
pip install binggio[excel]          # + Excel workbooks
pip install binggio[sqlserver]      # + SQL Server (no ODBC driver needed)
pip install binggio[oracle]         # + Oracle (no Oracle client needed)
pip install binggio[all]            # everything
```

If your terminal says `binggio` is not recognised (common on Windows when pip installs into the
user folder), use `python -m binggio` instead, for example `python -m binggio ui`, or add the
Scripts folder pip mentions to your PATH.

Many plain-language questions need no model at all. Binggio first plans the question by its own
rules, from the approved tables, columns and values: how many, totals and averages, for each, top N,
sorted by, a value found in the data ("in the RETAIL segment"), more than / less than / between,
A or B, not A, before or after a year, and time: "in March 2024", "in Q1 2024", "last month", "this
year", "the last 90 days", "per month", "quarterly", "2023 vs 2024". Windows relative to today show the
dates they cover, and a phrase that could mean two things ("the last year": the year before this one,
or the past twelve months?) is asked back. Every word must be accounted for; when the rules are not sure
of one, Binggio does not guess. With a model set up, that question goes to the model; without one,
it is refused with the reason. Nothing leaves the computer for a question the rules answer, and each
answer says which planned it (`pipeline.planned_by`: `rules` or `model`).

**Words.** Binggio ships with a glossary of everyday business words in domain packs (banking, retail,
HR, education, healthcare, travel, hotels, sports and media, places, insurance, and a general pack).
A pack is used only when the approved table and column names look like its domain, and a word
from it is used only when it points to exactly one approved table or column: "borrowers" for a
`customers` table, but asked back when the data has both `customers` and `account_holders`. Every
use is shown in the answer. Your team's own words win over these:

- **Load a glossary** (Settings → Your words, or `ws.load_glossary('glossary.csv')` to preview and
  `approve=True` to save). A CSV with `word,means`, where "means" is another word
  (`borrower,customer`), an approved table (`punters,customer_master`) or an approved column
  (`arriving,flights.DestAirport`). Rows it cannot use are listed with the reason; a named person
  approves the rest in one step.
- **Teach one word** from a refusal ("What does 'arriving' mean?") or with
  `ws.teach_word('arriving', 'flights', 'DestAirport', by='Ashish')`.

Both are registry approvals: recorded under a name, versioned, revocable, and used only while the
table or column they name stays approved.

**Three more things a person can settle once**, each a registry approval in the same way, so Binggio
asks instead of guessing:

- **What a table's rows are called**, when several columns could be the name (Suppliers: CompanyName
  or ContactName): `ws.name_rows('Employees', ['FirstName', 'LastName'], by='Ashish')`. Until then the
  answer shows the key and says which columns could be the name.
- **A table's main date**, used only when a question names none ("orders in 1997", "per month"):
  `ws.set_main_date('Orders', 'OrderDate', by='Ashish')`. "Orders shipped in 1997" still uses ShippedDate.
- **A calculation**, such as revenue, from approved number columns of one table with + - * / and
  brackets: `ws.add_calculation('revenue', 'Order_Details', 'UnitPrice * Quantity * (1 - Discount)',
  words=['sales'], by='Ashish')`. From then on it is used like a column: totals, per group, rankings.

Percentages need no setup: "What percentage of orders were shipped to the USA?" is the share of rows
that meet one condition. With two conditions ("of green trips, the share paid in cash") Binggio asks.

When the rules cannot answer, the refusal offers rewordings they can answer (each one checked),
for the person to pick from.

`BINGGIO_PLANNER` chooses: `auto` (default: rules first, a model only when they are not sure),
`rules` (never a model, for places where no AI may be used), `model` (always the model, as before
0.3.0).

For everything else, choose a model from any provider in **Settings** in the app, or set it before
starting:

| Provider | Settings |
|---|---|
| OpenAI (default) | `BINGGIO_LLM_API_KEY` (or `OPENAI_API_KEY`); model `gpt-4.1-mini` unless `BINGGIO_LLM_MODEL` says otherwise |
| Anthropic Claude | `BINGGIO_LLM_PROVIDER=anthropic`, `ANTHROPIC_API_KEY`, `BINGGIO_LLM_MODEL` |
| Google Gemini | `BINGGIO_LLM_PROVIDER=gemini`, `GEMINI_API_KEY`, `BINGGIO_LLM_MODEL` (for example `gemini-2.5-flash`) |
| Azure OpenAI | `BINGGIO_LLM_PROVIDER=azure`, `BINGGIO_LLM_BASE_URL=https://NAME.openai.azure.com`, `AZURE_OPENAI_API_KEY`, `BINGGIO_LLM_MODEL` = deployment name |
| Anything with an OpenAI-style API (Mistral, Groq, OpenRouter, DeepSeek, a company gateway) | `BINGGIO_LLM_PROVIDER=compatible`, `BINGGIO_LLM_BASE_URL`, `BINGGIO_LLM_API_KEY`, `BINGGIO_LLM_MODEL` |
| A model on this computer (Ollama, LM Studio) | `BINGGIO_LLM_BASE_URL=http://localhost:11434/v1`, `BINGGIO_LLM_MODEL`; no key |

Binggio sends the question and the names of approved tables and columns, never data rows. Every
plan a model writes is checked by Binggio before it runs, so the choice of model changes how often
a question is understood, not what an answer may contain. An organisation can limit the models
people may use with `BINGGIO_LLM_ALLOWED_MODELS` (comma-separated). Everything else (profiling,
discovery, review, running saved plans) works without a model.

## The app

```bash
binggio ui
```

Opens Binggio in your browser: create the sample bank or your own workspace, add CSV files, Excel
workbooks or databases (with a folder picker and a "test connection" step), walk through
onboarding, approve, reject, revoke or reopen column roles, relationships, concepts and business
terms, see the relationship map, and ask questions with the provenance of every answer.

Built for data stewards:

- **Review with the evidence in front of you.** Click any column or relationship to see its
  profile, example values, how many keys matched, what depends on it and its full history, then
  decide with a rationale. Relationships can carry an as-of rule, a business meaning, or a
  corrected join column.
- **Business definitions.** Give a business name one exact calculation ("Outstanding exposure =
  total of outstanding_balance"). Binggio suggests some from approved measures; a person approves.
- **Issues from refused questions.** Every question Binggio refuses is kept with the reason, so
  you can see which meanings people are missing, approve them, and close the issue.
- **Automatic review, off by default.** Approves only items that pass a strict technical check,
  shows a preview first, records every approval, and can roll back a whole run.
- **How do two tables connect?** A path finder on the relationship map shows the chains of
  links between any two tables, and whether questions can use them yet.
- **Shortcuts:** a "strong evidence only" filter for bulk approval, and a CSV export of the
  whole audit trail.
- **Add a relationship yourself.** In Review › Relationships, or by drawing an arrow between two
  tables on the relationship map. Binggio checks it on every row of both tables (how many keys
  match, whether the parent key is unique) before it is saved, and a person approves it.
- **See where discovery stopped.** For every table and key-like column: the closest match, why it
  was not proposed (too few values matched, the key repeats, the names differ), near misses, and
  keys that look the same but are written differently (`CUST-000123` and `C0000123`).
- **Data fixes, without touching the source.** Trim spaces, read `$1,234.50` as a number, fill
  missing values, pad or strip key prefixes, read dates in a stated form, combine columns into a
  new key, keep one row per key. Each fix is recorded with who added it and why, and is applied
  again whenever the data is refreshed. Approvals on a fixed table must be re-confirmed.
- **Key tools.** Check a column, or several together, on every row (not a sample): how many rows
  repeat or are empty, with examples. Make it the table's key only when it is unique.
- **Charts you can click.** Every answer comes with the chart that fits it: a number, bars,
  columns, a line or area through time, bar + line for two measures, stacked or grouped bars and a
  heat grid for two categories, a scatter for rows with two numbers, and a donut or Pareto chart
  for shares. Shares are shown only when Binggio has checked that the parts add up to the total
  (one extra query, no model). Click a bar, slice or cell to drill down along an approved drill
  path, break it down by any approved column, or see the rows behind it; a trail leads back. Each
  click is a new plan that the engine checks and runs like any question, so drilling needs no
  model and cannot wander off the approved data. Drill paths (district > store, level 1 > level 2)
  are proposed from the data, checked on every row, and approved in Review. Charts are drawn by
  Apache ECharts, which ships inside Binggio: nothing is loaded from the internet.
- **Stories.** Pin charts, including drilled ones, into a story with titles and notes, in the order
  you choose. Opening a story runs every chart's checked question again, so the numbers are current,
  and a chart whose approvals changed says so instead of showing an old number. Export a story as
  one HTML file that opens in any browser, offline. Treemap, sunburst, running total and spread
  (box plot) views join the charts above, each offered only where the data supports it.
- **Masters, for data where no column is unique.** Enterprise extracts often repeat every record
  once per reporting month and per version, so no column can be a key. Binggio proposes masters
  (one row per staff member, store, product ...) from the identifiers it finds on every row, and a
  calendar; a person approves which columns belong. Approved masters are built as tables, rebuilt
  on every refresh, sit at the centre of the relationship map, and every member column links to
  them many-to-one. Gaps are shown (ids used in a table but missing from the system of record),
  never hidden.
- **Recommended data fixes.** From the profiles, Binggio recommends fixes (stray spaces, case
  variants, numbers written as text, placeholders such as "-", dates written as text, keys written
  differently from their master), each with its evidence and a preview. A person approves them.
- **Snapshot tables.** Once a person marks a table as one copy per reporting period, a total or
  count across periods is refused: an answer needs one period or a result per period.
- **Profiles on every row, read the way enterprise names are written.** Distinct and empty
  counts come from all rows. Names written as one word are read by their ending: a version, a
  level, a code or a flag is never a measure; an email is never a key; references stored as
  domain / id / version, people stored as blocks of columns, code-and-name pairs and flattened
  hierarchies are shown as groups; columns with no information are kept out of review.

It runs on this computer only (127.0.0.1), needs no internet, and adds no dependencies. The page
carries a random session token so other web sites cannot use it. Database passwords and model keys
typed into it are kept in memory only, never written to disk. The sample bank includes ten
prepared questions that run without a model key. Options: `--port 8800`, `--no-browser`.
Tables are prepared and profiled at the same time, as many as the computer has processor cores;
set `BINGGIO_WORKERS=4` to use fewer (or `1` for one at a time).

## Use Binggio from AI agents (MCP)

```bash
binggio -w C:\banks\my-bank mcp
```

Binggio speaks the Model Context Protocol, so Claude Desktop, Claude Code, Cursor, VS Code and agent
frameworks can use it as a tool. The agent turns the user's question into a plan using Binggio's
approved vocabulary; Binggio validates it and answers from approved meanings only, or refuses with
the reason. Agents can propose a meaning for a coded value, but only a person can approve it, in
the app. No SQL is accepted, nothing is written to your sources, and it runs on this computer.

| Tool | What it does |
| --- | --- |
| `describe_approved` | The approved tables, columns, links, business terms and concepts, and the plan format |
| `run_plan` | Validates and runs a plan; rows with sources, terms and as-of date, or a refusal with the reason |
| `ask` | Lets Binggio interpret the question itself: by its own rules, or a model when they are not sure |
| `status` | What is approved, waiting for review, or stale |
| `propose_term` | Suggests what a coded value means; a person approves it in the app |

### Connect your AI client in one step

```bash
binggio connect claude-desktop -w C:\banks\my-bank      # or: cursor, vscode, claude-code
```

This adds Binggio to the client's settings and keeps everything already there (a dated backup is
saved first; if the file is not valid JSON, nothing is changed). Add `--print` to see the settings
without changing anything. Restart the client afterwards.

Other ways in:

- **Claude Desktop bundle:** download `binggio-<version>.mcpb` from the
  [releases page](https://github.com/binggio/binggio/releases) and open it; Claude Desktop asks for
  your workspace folder. Needs Python 3.10 or later installed.
- **Without installing anything first** (with [uv](https://docs.astral.sh/uv/)): command `uvx`,
  arguments `binggio mcp`, and the environment variable `BINGGIO_WORKSPACE` set to your workspace.
- **By hand:** `{"mcpServers": {"binggio": {"command": "python", "args": ["-m", "binggio", "-w", "C:\\banks\\my-bank", "mcp"]}}}`

Every command also reads the workspace from `BINGGIO_WORKSPACE` when `-w` is not given.

## Two-minute demo (command line)

```bash
binggio demo my-bank                 # a synthetic bank, already reviewed and approved
cd my-bank
binggio status
binggio ask "Which customers in the PREMIUM segment have a delinquent loan?"
binggio ask                          # a conversation: follow-ups like "which of these ..." work
```

## Your own data

```bash
binggio init my-data && cd my-data

binggio add-csv   "Core export"   C:\exports\core          # a folder of .csv files
binggio add-excel "Branch report" C:\reports\branches.xlsx # each sheet becomes a table
binggio add-db    "Core banking"  sqlserver --host dbserver --database core --user reader --schema dbo
binggio add-db    "Loans"         oracle    --host orahost  --database ORCLPDB1 --user reader --schema LOANS

binggio profile                      # what each column looks like
binggio discover                     # which tables link to which
binggio impact                       # how the new source fits what you already have
binggio onboard --by "Your Name"     # review: column roles, links, concepts, words for codes
binggio ask
```

`onboard` walks through four steps and records every decision under your name:

1. **Column roles**: keys, measures, dates, statuses. Suggestions are shown; you approve per table.
2. **Links**: which column points to which table, with the evidence (how many values match).
3. **Concepts**: names for the things in your data ("collection case", "collateral").
4. **Words for codes**: `kept = N` means "broken promise"; `status = W` means "written off".
   Questions can use those words only after you define them.

`binggio onboard --accept-suggestions --by "Your Name"` accepts all suggestions at once (still
recorded as your decision). It never approves a duplicate copy of an existing table, and leaves
weak alternative links for you to look at.

## What Binggio will not do

- **Guess a meaning.** A word with no approved meaning, or two approved meanings, is refused with
  the choices.
- **Answer from part of the data.** Answers read whole tables. Large tables are prepared once
  (a local copy in the workspace's `data/prepared` and `data/cache` folders, about the size of
  the data, safe to delete) so later questions do not re-read the files. Longer result lists show
  the first 200 rows and say how many there are.
- **Change your data.** Databases are read with SELECT statements only; the copy lives in the
  workspace, and `binggio refresh <connection>` re-reads it in place.

Not yet supported, and refused with a clear message: ratios and shares, time windows relative to
today ("last 30 days"), durations, change over time, conditions on counts ("more than one
complaint").

## Python

```python
import binggio
ws = binggio.Workspace.create("my-data")
ws.add_excel("Branch report", r"C:\reports\branches.xlsx")
ws.profile(); ws.discover()
print(ws.status())
answer = ws.ask("What is the total balance of OPEN loans by branch?")
```

## Checking it on your own database

`tools/check_database.py` connects to a real SQL Server, Oracle or PostgreSQL database.
`--list` is read-only. `--cross-source` loads a small test bank into a scratch schema, checks
that it gives the same answers as the CSV copy, and removes it again.

## Status

0.3, early. Measured on a person-checked set of 98 business questions over three public datasets
(Northwind, UCI bank marketing, NYC taxi trips), after a person approved the column roles, links, row
names, main dates, a 14-word glossary and one calculation: 72 answered right with no model, 0 wrong, the
rest refused with the reason. See docs/BUILD_NOTES.md.

## Licence

Binggio is free software: you can redistribute it and/or modify it under the terms of the GNU
Affero General Public License as published by the Free Software Foundation, either version 3 of
the License, or (at your option) any later version. It is distributed in the hope that it will be
useful, but WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS
FOR A PARTICULAR PURPOSE. See the [LICENSE](LICENSE) file for details.

In short: use it freely, inside your organisation too. If you modify Binggio and let other people
use the modified version, including over a network, you must make your modified source code
available to them under the same licence.

**Trademark.** Binggio™ and the Binggio logo are trademarks of Ashish Kumar (applications filed in India). The
AGPL covers the code, not the name: forks are welcome under a different name. See
[TRADEMARKS.md](TRADEMARKS.md).

**Contact.** Feedback, questions, commercial licences, implementation and partnerships:
[ashish@binggio.com](mailto:ashish@binggio.com). Security issues: see [SECURITY.md](SECURITY.md).

**Commercial licence.** If the AGPL does not fit your organisation (for example, you want to embed
Binggio in a closed product or service), a commercial licence is available: see
[COMMERCIAL.md](COMMERCIAL.md).
