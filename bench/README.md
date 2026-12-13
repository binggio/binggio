# Binggio rule test bench

Binggio Cloud approves meanings automatically when its rules can prove them. Before any rule is
allowed to do that, it is measured here: on public databases whose right answers are known, how
often is the rule right (precision), and how much does it decide without a person (coverage)?

This folder is tasks 0.1 and 0.2 of the engineering plan: getting public databases with their
right answers, and a tool to label what they do not already say. The scoring harness (0.4) comes next.

## Sources and licences

| Source | Licence | What it gives |
|---|---|---|
| [Spider](https://yale-lily.github.io/spider) | CC BY-SA 4.0 | About 200 SQLite databases; primary and foreign keys for each, checked by its annotators |
| [BIRD](https://bird-bench.github.io) | CC BY-SA 4.0 | 95 larger, messier databases; keys, plus a description of every column and its values |

Run `python -m bench sources` for how to download each and how to cite it. Label files made from
these datasets are adaptations, so they carry CC BY-SA 4.0 and the dataset's attribution; they are
kept out of Binggio's AGPL code (see LICENSES.md). Check the licence of any new source before
adding it to `sources.py`.

## Getting started

```
python -m bench sources
# download and unzip Spider into ~/.binggio-bench/downloads/spider_data
python -m bench import spider ~/.binggio-bench/downloads/spider_data
python -m bench list
python -m bench todo spider_core30
python -m bench review spider/world_1 --who ashish
python -m bench review spider/world_1 --who ashish --what masters
python -m bench review spider/world_1 --who ashish --what hierarchies
python -m bench validate
python -m bench score --source spider
```

`sets/spider_core30.txt` lists 30 databases to label first, chosen across kinds of business.

Downloads and labels live in `BINGGIO_BENCH_HOME` (default `~/.binggio-bench`), not in this
repository: the databases are large and the labels carry the datasets' licence.

## Label format (`binggio-bench-labels/1`)

One JSON file per database, `labels/<source>/<database>.json`. Each label item says who it comes from:

- `dataset`: the public dataset's annotators (Spider's keys, BIRD's column descriptions)
- `person`: a Binggio reviewer, named in `who`
- `suggested`: a guess made on import to speed up review; never scored as a right answer

A person's label wins over the dataset's for the same column.

| Kind | Fields | Example |
|---|---|---|
| `primary_key` | table, columns | `store(store_id)` |
| `link` | child, parent, cardinality | `sale.store_id -> store.store_id`, many_to_one |
| `not_link` | child, parent | two columns that look linked but are not |
| `role` | table, column, role | `sale.amount` is a `MEASURE` (the library's own role names) |
| `meaning` | table, column, text | "Amount paid in rupees" |
| `master` / `not_master` | table (and entity) | `store` is the master list of stores |
| `hierarchy` / `not_hierarchy` | table, levels (coarsest first) | `region > district` |

A database's `status` becomes `reviewed` when every column has a role (from the dataset or a
person), every table is marked master or not, and its possible hierarchies have been answered.

## Labelling tool

`python -m bench review ID --who NAME` walks through every column without a person's role. For
each it shows the dataset's description, whether it is a key or a link, its row and distinct counts
and a few values read from the SQLite file, and the current suggestion. One key answers:
`p` primary key, `f` foreign key, `i` identifier, `m` measure, `d` date, `c` classification,
`s` status, `t` text, `u` unknown; Enter accepts the shown role, `n` skips, `q` saves and stops.
Columns whose role the dataset already gives (its keys) are skipped. Every answer is saved at once.

`--what masters` asks of each table whether it is a master list (y, n, or Enter for the
suggestion: a one-column key that other tables link to). `--what hierarchies` shows pairs of
category columns where each finer value sits under exactly one coarser value on every row,
and asks whether each is a real business hierarchy or only happens to hold.
