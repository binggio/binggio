"""Binggio rule test bench: python -m bench <command> (run from the repository root).

  sources                    the public sources, their licences and how to download them
  import SOURCE FOLDER       make draft labels from a downloaded dataset (spider or bird)
  list                       every labelled database with its counts
  show ID                    one database's labels, for example spider/world_1
  review ID --who NAME [--what roles|masters|hierarchies] [--redo]
                             label roles (default), master tables or hierarchies, one key each
  todo SET                   progress on a set of databases, e.g. spider_core30
  validate                   check every label file
  stats                      totals across the bench
  score [--source S] [--db ID] [--set SET] [--limit N] [--who NAME]
  questions [--split dev|train] [--set SET] [--db ID] [--limit N]
                             run Binggio on the labelled databases and score it (report saved)

Downloads and labels live in BINGGIO_BENCH_HOME (default ~/.binggio-bench), not in the repository.
"""
from __future__ import annotations

import argparse
import sys

from . import labels as L
from .importer import ImportProblem, import_source
from pathlib import Path

from .review import run as review_run, run_masters, run_hierarchies, pending, _parts_done
from .sources import SOURCES


def _sources(_):
    for key, s in SOURCES.items():
        print('%s (%s): %s' % (s['name'], key, s['license']))
        print('  %s' % s['homepage'])
        print('  gives: %s' % s['gives'])
        print('  how: %s' % s['download'])
        print('  cite: %s' % s['attribution'])
        print()
    print('Downloads folder: %s' % L.downloads_dir())


def _import(a):
    r = import_source(a.source, a.folder, downloads_root=L.downloads_dir())
    print('%s: %d databases imported into %s' % (a.source, r['imported'], L.labels_dir() / a.source))
    if r['no_database_file']:
        print('  skipped %d with no SQLite file: %s' % (len(r['no_database_file']), ', '.join(r['no_database_file'][:10])))
    for p in r['invalid']:
        print('  invalid: %s' % p)


def _list(_):
    ids = L.all_ids()
    if not ids:
        print('No labels yet. Run: python -m bench sources')
        return
    print('%-40s %6s %7s %4s %5s %8s %6s  %s' % ('database', 'tables', 'columns', 'keys', 'links', 'meanings', 'roles', 'status'))
    for i in ids:
        c = L.counts(L.load(i))
        print('%-40s %6d %7d %4d %5d %8d %6d  %s' % (i, c['tables'], c['columns'], c['primary_keys'], c['links'],
                                                    c['meanings'], c['roles_labelled'], c['status']))


def _show(a):
    doc = L.load(a.id)
    c = L.counts(doc)
    print('%s  (%s, %s)  status %s' % (doc['id'], doc['license'], doc.get('db_file'), c['status']))
    for t, cols in doc['tables'].items():
        print('  %s: %s' % (t, ', '.join(cols)))
    for i in doc['labels']:
        if i['kind'] == 'primary_key':
            print('  key %s(%s) [%s]' % (i['table'], ', '.join(i['columns']), i['by']))
        elif i['kind'] in ('link', 'not_link'):
            print('  %s %s.%s -> %s.%s %s [%s]' % (i['kind'], i['child']['table'], i['child']['column'],
                                                  i['parent']['table'], i['parent']['column'], i.get('cardinality', ''), i['by']))


def _review(a):
    if a.what == 'masters':
        run_masters(a.id, a.who, redo=a.redo)
    elif a.what == 'hierarchies':
        run_hierarchies(a.id, a.who, redo=a.redo)
    else:
        review_run(a.id, a.who, all_columns=a.all or a.redo)


SETS = Path(__file__).resolve().parent / 'sets'


def read_set(name: str) -> list[str]:
    p = SETS / (name + '.txt')
    if not p.exists():
        raise L.LabelError('no set called %s; sets: %s' % (name, ', '.join(x.stem for x in SETS.glob('*.txt'))))
    return [x.strip() for x in p.read_text(encoding='utf-8').splitlines() if x.strip() and not x.startswith('#')]


def _todo(a):
    ids = read_set(a.set)
    left = 0
    print('%-42s %13s %8s %12s' % ('database', 'roles to do', 'masters', 'hierarchies'))
    for i in ids:
        try:
            doc = L.load(i)
        except L.LabelError:
            print('%-42s not imported' % i)
            continue
        parts = _parts_done(doc)
        n = len(pending(doc))
        left += n
        print('%-42s %13d %8s %12s' % (i, n, 'done' if parts['masters'] else 'to do', 'done' if parts['hierarchies'] else 'to do'))
    print('%d columns still need a role. Next: python -m bench review ID --who NAME' % left)


def _validate(_):
    bad = 0
    for i in L.all_ids():
        errs = L.validate(L.load(i))
        if errs:
            bad += 1
            print('%s: %s' % (i, '; '.join(errs[:5])))
    print('%d label files, %d with problems' % (len(L.all_ids()), bad))
    return 1 if bad else 0


def _stats(_):
    tot = {}
    ids = L.all_ids()
    for i in ids:
        for k, v in L.counts(L.load(i)).items():
            if k == 'status':
                tot['reviewed'] = tot.get('reviewed', 0) + (v == 'reviewed')
            else:
                tot[k] = tot.get(k, 0) + v
    print('%d databases' % len(ids))
    for k, v in tot.items():
        print('  %s: %d' % (k.replace('_', ' '), v))


def _score(a):
    from .harness import run as harness_run
    if a.set:
        ids = read_set(a.set)
    else:
        ids = [a.db] if a.db else [i for i in L.all_ids() if not a.source or i.startswith(a.source + '/')]
    if a.limit:
        ids = ids[:a.limit]
    if not ids:
        print('Nothing to score. Import a source first.')
        return 1
    s, folder = harness_run(ids, who=a.who)
    print()
    print((folder / 'report.md').read_text(encoding='utf-8'))
    print('Saved in %s' % folder)


def _questions(a):
    from . import questions as Q
    qs = Q.spider_questions(a.split)
    if a.set:
        keep = set(read_set(a.set))
        qs = [q for q in qs if q['db'] in keep]
    if a.db:
        qs = [q for q in qs if q['db'] == a.db]
    if not qs:
        print('No questions for that choice.')
        return 1
    out = Q.run(qs, limit_per_db=a.limit)
    folder = Q.save(out, a.split)
    print()
    print((folder / 'report.md').read_text(encoding='utf-8'))
    print('Saved in %s' % folder)


def main(argv=None):
    p = argparse.ArgumentParser(prog='python -m bench', description='Binggio rule test bench')
    sub = p.add_subparsers(dest='cmd', required=True)
    sub.add_parser('sources').set_defaults(fn=_sources)
    s = sub.add_parser('import')
    s.add_argument('source', choices=sorted(SOURCES))
    s.add_argument('folder')
    s.set_defaults(fn=_import)
    sub.add_parser('list').set_defaults(fn=_list)
    s = sub.add_parser('show')
    s.add_argument('id')
    s.set_defaults(fn=_show)
    s = sub.add_parser('review')
    s.add_argument('id')
    s.add_argument('--who', required=True)
    s.add_argument('--all', action='store_true', help='review columns already answered too')
    s.add_argument('--what', choices=('roles', 'masters', 'hierarchies'), default='roles')
    s.add_argument('--redo', action='store_true', help='ask again about everything already answered')
    s.set_defaults(fn=_review)
    sub.add_parser('validate').set_defaults(fn=_validate)
    sub.add_parser('stats').set_defaults(fn=_stats)
    s = sub.add_parser('todo')
    s.add_argument('set')
    s.set_defaults(fn=_todo)
    s = sub.add_parser('score')
    s.add_argument('--source')
    s.add_argument('--db')
    s.add_argument('--set')
    s.add_argument('--limit', type=int)
    s.add_argument('--who', help="score against this person's labels only")
    s.set_defaults(fn=_score)
    s = sub.add_parser('questions', help='answer Spider questions without an LLM: right / refused / wrong')
    s.add_argument('--split', choices=('train', 'dev'), default='dev')
    s.add_argument('--set')
    s.add_argument('--db')
    s.add_argument('--limit', type=int, help='questions per database')
    s.set_defaults(fn=_questions)
    a = p.parse_args(argv)
    try:
        return a.fn(a) or 0
    except (L.LabelError, ImportProblem) as e:
        print('Stopped: %s' % e, file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
