# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Ashish Kumar
"""Questions in plain words to a canonical plan, with no language model.

Binggio's model has one job: turn a question into a canonical plan, which Binggio's own validator
then checks. This module does the same job by rules, from the approved meanings alone:

1. Words are matched to approved tables, columns, business definitions and concepts
   ("invoice total" -> invoices.total), longest phrase first.
2. Words that are values are found in the data itself ("San Jose" occurs in station.city), so a
   filter only ever uses a value that exists.
3. The question's shape is read from a small grammar: how many, total, average, highest and
   lowest, top N, for each, sorted by, more than / less than / between.
4. Every word must be accounted for. A word the planner cannot place ("never", "or", "per cent")
   may change the meaning, so the planner says it is not sure rather than drop it.

The result is a plan (run through the same validator as a model's plan), or a reason it is not sure,
with the choices when a word could mean more than one column. It never guesses.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from datetime import date, timedelta

from binggio.engine import core

# Words that carry no meaning of their own in an analytical question.
STOP = set('''a an the of in on at to for from with by as and is are was were be been being do does did
have has had there their its it this that these those which what who whom whose how
please show list give find return display tell me us we our you your all any each every
also either both one ones that's what's whats corresponding respectively listed among across about
they them he she his her him it's
'''.split())

# Verbs that say how two named things are linked ("employees who work in a department"). They are understood
# only when the question names two tables joined one way; words of state (won, lost, failed) are not here.
RELATION_VERBS = set('''work works worked working make makes made making provide provides provided providing
support supports supported supporting correspond corresponds corresponding belong belongs belonged belonging
place  placed  ordered prescribe prescribes prescribed trained teach teaches taught teaching
take takes took taken taking enroll enrolls enrolled register registered play  played playing write writes
wrote written own owns owned sell sells sold buy buys bought purchase purchases purchased visit  visited
serve serves served manage manages managed employ employs employed host  hosted produce produces produced
publish publishes published direct directs directed perform performs performed attend attends attended
participate participates participated use uses used receive receives received give gives given assign
assigns assigned cover  covered involve involves involved book  booked rent rents rented
ship  deliver delivers delivered issue  issued create creates created live lives lived located
appear appears appeared feature  featured study  studied apply applies applied
shipped handle handles handled supply supplies supplied pay pays paid'''.split())
# Words that are ignored only when no column is called that ("how many records").
SOFT_STOP = set('''record records database table tables entry entries'''.split())

# Words that set the shape; they are explained by the shape they set.
# Of these, the ones that change the meaning must be used by a rule that was applied.
MUST_APPLY = set('''than more less greater larger smaller fewer higher lower over above below under between
exceed exceeds exceeding equal highest lowest largest smallest biggest greatest most least fewest cheapest
top first last bottom order ordered sort sorted ascending descending increasing decreasing alphabetical alphabetically alphabetic
maximum max minimum min reached reaches reach range ranging'''.split())
SHAPE_WORDS = set('''how many much number count total sum average avg mean maximum max minimum min
highest lowest largest smallest biggest greatest most least fewest cheapest top first last bottom
different distinct unique order ordered sort sorted ascending descending increasing decreasing alphabetical
alphabetically alphabetic than more less greater larger smaller fewer higher lower over above below under between
least exceed exceeds exceeding equal per each every group grouped reached reaches reach times range ranging
'''.split())

NUMBER_WORDS = {'one': 1, 'two': 2, 'three': 3, 'four': 4, 'five': 5, 'six': 6, 'seven': 7, 'eight': 8,
                'nine': 9, 'ten': 10, 'twenty': 20}

# One-word column names that many tables have: settled only when one table in play has it.
MONTHS = ('january', 'february', 'march', 'april', 'june', 'july', 'august', 'september', 'october', 'november', 'december')


def idx_month_cols(p, idx):
    """{field: values} for columns holding three-letter month codes (jan, feb, ...), from the value index."""
    if getattr(p, '_month_cols', None) is None:
        cols = {}
        for v, hits in idx.items():
            if v in ('jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec'):
                for fid in hits:
                    cols.setdefault(fid, set()).add(v)
        p._month_cols = cols
    return p._month_cols


# a verb and the column word it shares a root with: "shipped to France" is ShipCountry, "paid in cash" payment
VERB_ROOTS = {'shipped': 'ship', 'paid': 'pay', 'pays': 'pay', 'pay': 'pay', 'delivered': 'deliver', 'supplied': 'suppl',
              'located': 'locat', 'based': 'base', 'born': 'birth', 'contacted': 'contact', 'booked': 'book'}
# verbs that only say a row happened ("orders placed in 1997", "trips taken on 23 March"): the table's main date
EVENT_VERBS = {'placed', 'made', 'taken', 'created', 'recorded', 'logged', 'booked', 'submitted', 'raised', 'issued',
               'entered', 'added', 'done', 'happened', 'occurred'}
GENERIC_WORDS = {'id', 'name', 'code', 'type', 'date', 'number', 'title', 'description', 'detail', 'status', 'amount'}

# Short forms in column names and the words people use for them.
ABBREVIATIONS = {'lat': 'latitude', 'long': 'longitude', 'lng': 'longitude', 'lon': 'longitude', 'dept': 'department',
                 'acc': 'account', 'acct': 'account', 'qty': 'quantity', 'amt': 'amount', 'no': 'number', 'num': 'number',
                 'nbr': 'number', 'desc': 'description', 'cust': 'customer', 'emp': 'employee', 'addr': 'address',
                 'dob': 'birth', 'pct': 'percent', 'yr': 'year', 'avg': 'average', 'cnt': 'count', 'tel': 'phone',
                 'max': 'maximum', 'min': 'minimum', 'apt': 'apartment', 'prod': 'product', 'temp': 'temperature',
                 'mgr': 'manager', 'org': 'organisation', 'dt': 'date', 'fname': 'first name', 'lname': 'last name',
                 'stu': 'student', 'crs': 'course', 'prof': 'professor', 'stuid': 'student id'}

# Words people use for a column, from how Spider's training questions (never its dev set) name them:
# question word -> word in the column's name. A match through these is used only when it is the one
# candidate among the tables in play.
SYNONYMS = {'gender': 'sex', 'born': 'birth', 'birthday': 'birth', 'cost': 'price', 'nation': 'nationality', 'resident': 'population',
            'attend': 'attendance', 'attendee': 'attendance', 'rated': 'rating', 'advise': 'advisor',
            'describ': 'description', 'phone': 'mobile'}

# Values people write for the codes in a sex or gender column.
VALUE_ALIASES = {'female': ('F', 'Female', 'female', 'f'), 'male': ('M', 'Male', 'male', 'm'),
                 'women': ('F', 'Female', 'female'), 'men': ('M', 'Male', 'male'), 'woman': ('F', 'Female'), 'man': ('M', 'Male')}

# Verbs that only connect a thing to a value named in the question ("cities located in France",
# "cars made by Ford"): explained when the question has such a value, otherwise not.
LINK_VERBS = set('''made produced located live lives living held hold holds belong belongs based born situated
come comes work works working registered stored kept called named'''.split())

# Words a column name carries that people leave out: "type" for product_type_code, "wind speed"
# for max_wind_speed_mph, "start station" for start_station_name.
FILLER = set('''code codes name names value values mph inch inches cm mm kg km usd dollar dollars percent pct yn flag
text info detail details f c mean max min avg is has millions million thousands billions inr eur gbp'''.split())

UNITS = set('mph kph km kg g lbs lb dollars dollar usd euros eur percent years year months days hours minutes inches inch cm mm'.split())

# Words a table name carries that people leave out ("customer" for customer_master).
TABLE_FILLER = {'master', 'data', 'info', 'details', 'detail', 'list', 'table', 'tbl', 'main', 'dim', 'fact', 'all', 'records'}

_PACKS = None
PACK_MIN_SIGNALS = 2      # a domain pack is used when at least this many of its signal words are in the names


def _packs():
    """The built-in glossary packs (engine/glossary/*.json), each with its stemmed phrases."""
    global _PACKS
    if _PACKS is None:
        import json
        from pathlib import Path
        _PACKS = {}
        for f in sorted(Path(__file__).with_name('glossary').glob('*.json')):
            try:
                d = json.loads(f.read_text(encoding='utf-8'))
            except Exception:
                continue
            _PACKS[d.get('pack', f.stem)] = {'title': d.get('title', f.stem), 'version': d.get('version'),
                                            'signals': {_stem(w) for w in d.get('signals') or []},
                                            'groups': [_group(g) for g in d.get('groups') or []]}
    return _PACKS


def _group(words):
    out = []
    for w in words:
        ph = _phrase(re.findall(r"[a-z0-9]+", str(w).lower()))
        if ph and not (len(ph) == 1 and (ph[0] in STOP or ph[0] in SHAPE_WORDS)):
            out.append(ph)
    return out


def active_packs(u):
    """The packs that fit these approved names: the general pack, and each domain pack with enough of its
    signal words among the table and column names."""
    names = set()
    for t in u.tables.values():
        names |= set(_phrase(_tokens(t.get('table', ''))))
    for f in u.fields.values():
        names |= set(_phrase(_tokens(f['name'])))
    out = []
    for name, p in _packs().items():
        if not p['signals'] or len(p['signals'] & names) >= PACK_MIN_SIGNALS:
            out.append(name)
    return out


def _vocabulary(u=None):
    """{phrase: [group index]}, [[phrase, ...]], [source] for this workspace: an approved glossary of the
    team's own first, then the built-in packs that fit. A word the team's glossary uses is not read
    through a built-in pack at all."""
    groups, sources, index = [], [], {}
    team = list((getattr(u, 'glossary', None) or {}).get('groups') or []) if u is not None else []
    team_words = set()
    for g in team:
        ph = _group(g)
        team_words |= set(ph)
        groups.append(ph); sources.append('your glossary')
    for name in (active_packs(u) if u is not None else list(_packs())):
        for g in _packs()[name]['groups']:
            g2 = [ph for ph in g if ph not in team_words]
            if len(g2) > 1:
                groups.append(g2); sources.append('built-in %s words' % name)
    for k, g in enumerate(groups):
        for ph in g:
            index.setdefault(ph, []).append(k)
    return index, groups, sources


MAX_PHRASE = 5
VALUE_ROWS = 5000          # rows read per column when looking for a value in the data
VALUE_DISTINCT = 3000      # columns with more distinct values than this are not searched
TEXT_ROLES = {'CLASSIFICATION', 'STATUS', 'TEXT', 'IDENTIFIER'}
NUMERIC = 'REAL'


@dataclass
class Word:
    text: str          # as written
    stem: str          # lower-case singular
    used: str = ''     # what explains it: field, table, value, number, shape, stop


@dataclass
class Mention:
    start: int
    end: int
    kind: str                      # field | table | metric
    ids: list = field(default_factory=list)


_VALUE_CACHE = {}


def _data_stamp(project):
    """Changes when a source changes: the prepared copies carry the source's fingerprint in their names."""
    from pathlib import Path
    try:
        return tuple(sorted(p.name for p in (Path(project) / 'data' / 'prepared').glob('*.sqlite3')))
    except OSError:
        return ()


class Unsure(Exception):
    def __init__(self, reason, choices=None):
        super().__init__(reason)
        self.reason = reason
        self.choices = choices or []


# ------------------------------------------------------------------ public

def plan_question(project, question, prior=None):
    """{'status': 'plan', 'plan', 'shape', 'verified_literals'} or {'status': 'unsure', 'reason', 'choices'}."""
    from binggio.context.context import approved_context
    u = core.Universe(approved_context(project))
    return plan(question, u, project=project, prior=prior)


def plan(question, u, project=None, prior=None, suggest=True):
    try:
        if prior is not None:
            raise Unsure('follow-up questions about an earlier answer are not planned by the rules')
        p = _Planner(question, u, project)
        result = p.run()
        out = {'status': 'plan', 'plan': result, 'shape': p.shape, 'verified_literals': p.literals,
               'planned_by': 'binggio rules', 'vocabulary': getattr(p, 'vocab_used', [])}
        shown = set(result['select']) | set(result['group_by'])
        choices = {u.tables[t].get('table'): sorted(u.fields[f]['name'] for f in c) for t, (key, c) in getattr(p, 'row_name_choices', {}).items()
                   if key in shown}
        if choices:
            out['row_name_choices'] = choices
        used = {t: f for t, f in getattr(p, 'main_dates_used', {}).items()
                if any(x['field'] == f for x in result['filters']) or any(x['field'] == f for x in result.get('periods', []))}
        if getattr(p, 'respelled', None):
            out['respelled'] = [{'said': a, 'read_as': b} for a, b in p.respelled]
        if used:
            out['main_dates'] = [{'table': u.tables[t].get('table'), 'column': u.fields[f]['name'], 'approval': u.main_dates[t]['id'],
                                  'by': u.main_dates[t].get('by')} for t, f in used.items()]
        return out
    except Unsure as e:
        out = {'status': 'unsure', 'reason': e.reason, 'choices': e.choices}
        if suggest and prior is None:
            out['suggestions'] = suggestions(question, u, project, e)
        return out


# ------------------------------------------------------------------ suggested rewordings
# Words that only pad a question ("give me", "the associated name", "along with"): a question that the
# rules can answer once one of them is left out is offered back, reworded, for the person to accept.
DROPPABLE = {'give', 'please', 'kindly', 'just', 'actually', 'really', 'simply', 'basically', 'also', 'exactly',
             'currently', 'overall', 'respectively', 'me', 's', 't', 'd'}
MAX_SUGGESTIONS = 3
# words whose meaning a respelling would change
NEVER_RESPELL = {'not', 'never', 'none', 'nothing', 'without', 'except', 'where', 'when', 'which', 'last', 'first',
                 'most', 'least', 'only', 'both', 'either', 'neither', 'more', 'less', 'than', 'before', 'after',
                 'each', 'every', 'some', 'any', 'all', 'best', 'worst'}


def _swap(question, phrase, new):
    pat = re.compile(r'(?<![A-Za-z0-9])' + r'\W+'.join(re.escape(x) for x in phrase.split()) + r'(?![A-Za-z0-9])', re.I)
    if not pat.search(question):
        return None
    q = re.sub(r'\s{2,}', ' ', pat.sub(new, question, count=1)).strip()
    q = re.sub(r'\s+([?.,!])', r'\1', q)
    return q[:1].upper() + q[1:]


def suggestions(question, u, project, e):
    """Rewordings of a question the rules did not answer, each one the rules can answer. Nothing is
    guessed: every rewording is shown to the person as a question, with how it would be answered."""
    reason, cands = e.reason, []
    quoted = re.findall(r'"([^"]+)"', reason)
    # "give a summary of customers by segment": a summary can be many things; offer the count, for the person to pick
    sm = re.match(r'\s*(?:please\s+)?(?:give|show|get)(?:\s+me)?\s+(?:a|an|the)\s+(?:summary|breakdown|overview|split)\s+of\s+(.+)$',
                  question, re.I)
    # "customers by segment": a count is the likely meaning, but it is offered, never assumed
    if reason.startswith('the rows are split into groups, but the question does not say') and not sm and \
            not re.match(r'\s*(?:how many|what|which|who|list|show|give)\b', question, re.I):
        cands.append(('How many ' + question.strip().rstrip(' ?.') + '?', 'a count of each group'))
    if sm:
        rest = re.sub(r'\b([A-Za-z_]+)[- ]wise\s+(\w+)', r'\2 by \1', sm.group(1)).rstrip(' ?.')
        cands.append(('How many ' + rest + '?', 'a count, for "summary"'))
    if reason.startswith('not sure what "') and 'means here' in reason:
        words = [w for w in quoted if w.lower() in DROPPABLE]
        q2 = question
        for w in list(words):
            one = (_swap(question, w + ' me', '') if w.lower() == 'give' else None) or _swap(question, w, '')
            if one:
                cands.append((one, 'without "%s"' % w))
            q2 = (_swap(q2, w + ' me', '') if w.lower() == 'give' else None) or _swap(q2, w, '') or q2
        if len(words) > 1:
            cands.append((q2, 'without %s' % ', '.join('"%s"' % w for w in words)))
        # a misspelling or another form of a word in the approved names ("airilne", "populated", "emails")
        vocab = {}
        for f in u.fields.values():
            for t in _tokens(f['name']):
                vocab.setdefault(t, ' '.join(_tokens(f['name'])))
        for t in u.tables.values():
            for x in _tokens(t.get('table', '')):
                vocab.setdefault(x, x)
        for w in quoted[:2]:
            lw = w.lower()
            if not lw.isalpha() or len(lw) < 4 or w[:1].isupper() and w.lower() != w and quoted.index(w) and False:
                continue
            if lw in STOP or lw in SHAPE_WORDS or lw in NEVER_RESPELL:
                continue
            near = []
            for v, full in vocab.items():
                if len(v) < 4 or v == lw:
                    continue
                d = _edits(lw, v)
                # "supplied" is a word, not a typo of "supplier": a verb form is never respelled into a noun
                typo = d <= 1 and len(lw) >= 5 and _stem(lw) != _stem(v) and not (lw.endswith(('ed', 'ing')) and not v.endswith(('ed', 'ing')))
                plural = (lw.startswith(v) or v.startswith(lw)) and 0 < abs(len(lw) - len(v)) <= 2 and min(len(lw), len(v)) >= 4
                if typo or plural:
                    near.append((d, v, full))
            for d, v, full in sorted(near)[:2]:
                rep_with = v
                new = _swap(question, w, rep_with)
                if new:
                    cands.append((new, '"%s" as "%s"' % (w, rep_with)))
    m = re.search(r'say "([^"]+)" or "([^"]+)"', reason)
    if m and quoted:
        for alt in m.groups():
            lead = 'in ' if quoted[0].lower().startswith('in ') and alt.startswith('the ') else ''
            new = _swap(question, quoted[0], ' ' + lead + alt + ' ')
            if new:
                cands.append((new, 'as "%s"' % alt, 'choice'))
    if quoted and e.choices and len(e.choices) <= MAX_SUGGESTIONS:
        phrase = quoted[0]
        names = [c.split('.', 1) for c in e.choices if '.' in c]
        if not names and 'several tables' in reason:
            # a table word that reaches several tables: the question once with each table's own name
            for t in e.choices:
                new = _swap(question, phrase, ' '.join(_tokens(t)).replace('_', ' '))
                cands.append((new, '"%s" as the %s table' % (phrase, t), 'choice'))
        cols = [' '.join(_tokens(c)) for t, c in names]
        for (t, c), cw in zip(names, cols):
            tw = ' '.join(_tokens(t))
            if 'occurs in' in reason:
                new = _swap(question, phrase, '%s %s' % (cw, phrase))
            elif phrase.lower().startswith('per '):
                new = _swap(question, phrase, '%s of %s' % (phrase, cw))
            else:
                label = cw if cols.count(cw) == 1 and cw.lower() != phrase.lower() else '%s %s' % (tw, cw)
                new = _swap(question, phrase, label)
            # every choice, or none: offering only the readings that happen to plan would hide the others
            cands.append((new, '"%s" as %s.%s' % (phrase, t, c), 'choice'))
    out, seen = [], {question.lower()}
    choice = [c for c in cands if len(c) == 3]
    planned_choices = []
    for q2, why, _ in choice:
        r = plan(q2, u, project=project, suggest=False) if q2 else {'status': 'unsure'}
        if r['status'] != 'plan':
            planned_choices = []
            break
        planned_choices.append((q2, why, r))
    if len({q2.lower() for q2, why, r in planned_choices}) < len(planned_choices):
        planned_choices = []         # two readings that come out as the same words are no choice at all
    for q2, why, r in planned_choices:
        seen.add(q2.lower())
        out.append({'question': q2, 'change': why, 'plan': r['plan'], 'shape': r['shape'], 'verified_literals': r['verified_literals']})
    for c in cands:
        if len(c) == 3:
            continue
        q2, why = c
        if q2.lower() in seen or len(out) >= MAX_SUGGESTIONS:
            continue
        seen.add(q2.lower())
        r = plan(q2, u, project=project, suggest=False)
        if r['status'] == 'plan':
            out.append({'question': q2, 'change': why, 'plan': r['plan'], 'shape': r['shape'],
                        'verified_literals': r['verified_literals']})
    return out


# ------------------------------------------------------------------ words

def _tokens(name):
    """Column and table names as words: CustomerFirstName, customer_first_name -> customer first name."""
    s = re.sub(r'([a-z0-9])([A-Z])', r'\1 \2', str(name))
    s = re.sub(r'([A-Z]+)([A-Z][a-z])', r'\1 \2', s)
    return [w for w in re.split(r'[^A-Za-z0-9]+', s.lower()) if w]


def _stem(w):
    w = w.lower()
    return 'id' if w == 'ids' else core._cstem(w)


def _phrase(words):
    return tuple(_stem(w) for w in words)


class _Planner:
    def __init__(self, question, u, project):
        core._need(isinstance(question, str) and 0 < len(question.strip()) <= 1200, 'Question must be 1..1200 characters')
        self.q = question.strip()
        self.u = u
        self.project = project
        self.shape = None
        self.literals = {}
        self.row_name_choices = {}
        self.main_dates_used = {}
        self.respelled = []
        self._values = None

    # -------------------------------------------------------------- lexicon
    def _lexicon(self):
        u = self.u
        lex = {}
        self.short_forms = set()
        self.full_names = {}

        def add(phrase, kind, ident):
            phrase = tuple(w for w in phrase if w)
            if phrase and phrase not in self.taught:
                lex.setdefault(phrase, set()).add((kind, ident))

        self.taught = {}
        team_words = dict((getattr(u, 'glossary', None) or {}).get('words') or {})
        team_words.update(getattr(u, 'words', None) or {})      # one word taught on its own wins over a glossary row
        for word, t in team_words.items():
            # a word a person taught names exactly what they said, ahead of anything the names suggest
            phrase = tuple(_phrase(word.split()))
            kind, ident = ('field', t['field']) if 'field' in t else ('table', t['table'])
            lex[phrase] = {(kind, ident)}
            self.taught[phrase] = (word, kind, ident)

        last_counts = {}
        for tid, t in u.tables.items():
            words = _tokens(t.get('table', tid))
            add(_phrase(words), 'table', tid)
            if len(words) > 1:
                last_counts.setdefault(_stem(words[-1]), []).append(tid)
        all_words = {}
        for tid, t in u.tables.items():
            for w in _tokens(t.get('table', tid)):
                all_words.setdefault(_stem(w), set()).add(tid)
        for last, tids in last_counts.items():
            # "allergies" for Has_Allergy only if no other table has the word (Allergy_Type does)
            if len(tids) == 1 and not any(k == (last,) for k in lex):
                add((last,), 'table', tids[0])
        self.partial = {}
        for fid, f in u.fields.items():
            words = _tokens(f['name'])
            add(_phrase(words), 'field', fid)
            if any(w in ABBREVIATIONS for w in words):
                add(_phrase(' '.join(ABBREVIATIONS.get(w, w) for w in words).split()), 'field', fid)
            # partial forms: a run of the name's words, the rest being filler or the table's own words
            full = _phrase(' '.join(ABBREVIATIONS.get(w, w) for w in words).split())
            own = set(_phrase(_tokens(u.tables[f['table_id']].get('table', ''))))
            for a in range(len(full)):
                for b in range(a + 1, len(full) + 1):
                    part = full[a:b]
                    rest = full[:a] + full[b:]
                    if part == full or not rest or not all(w in FILLER or w in own or (w == 'unit' and part in (('price',), ('cost',)))
                                                           for w in rest):
                        continue          # UnitPrice is also "price"

                    if len(part) == 1 and (part[0] in STOP or part[0] in SHAPE_WORDS):
                        continue
                    self.partial.setdefault(part, set()).add(fid)
            # the words people use for a column word ("gender" for sex): through the partial forms
            back = {}
            for w, t in SYNONYMS.items():
                back.setdefault(_stem(t), []).append(_stem(w))
            for k, t in enumerate(full):
                for w in back.get(t, []):
                    alt = full[:k] + (w,) + full[k + 1:]
                    self.partial.setdefault(alt, set()).add(fid)
                    rest = [x for x in full if x != t]
                    if all(x in FILLER or x in own for x in rest):
                        self.partial.setdefault((w,), set()).add(fid)
            twords = _phrase(_tokens(u.tables[f['table_id']].get('table', '')))
            stems = _phrase([ABBREVIATIONS.get(w, w) for w in words])
            # customer_first_name in customers: also "first name"
            for k in range(1, len(stems)):
                if set(stems[:k]) <= set(twords) and stems[k:]:
                    add(stems[k:], 'field', fid)
                    self.short_forms.add((tuple(stems[k:]), fid))
        # "customer name", "name of the customer": a table's label column; "full name": first and last name
        for tid, t in u.tables.items():
            tw = _phrase(_tokens(t.get('table', tid)))
            lab = self._label_field(tid)
            if lab:
                for word in ('name', 'title'):
                    if word in _tokens(u.fields[lab]['name']):
                        add(tw + (word,), 'field', lab)
            parts = {w: [f for f in u.by_table[tid] if _tokens(u.fields[f]['name'])[-2:] == [w, 'name']] for w in ('first', 'last')}
            if len(parts['first']) == 1 and len(parts['last']) == 1:
                self.full_names[tid] = [parts['first'][0], parts['last'][0]]
        for cid, c in u.concepts().items():
            for name in [c.get('name')] + list(c.get('aliases') or []):
                add(_phrase(_tokens(name or '')), 'table', c['primary_table'])
            for a in c.get('attributes') or []:
                for name in [a.get('name')] + list(a.get('aliases') or []):
                    if a.get('field') in u.fields:
                        add(_phrase(_tokens(name or '')), 'field', a['field'])
        self._glued_names(lex)
        self._builtin_words(lex)
        self.vocab = {w for k in list(lex) + list(self.partial) for w in k}
        usable, _ = core.business_definitions(u)
        for d in usable:
            add(_phrase(_tokens(d['name'])), 'metric', d['id'] if 'id' in d else d['name'])
        self.metrics = {d.get('id', d['name']): d for d in usable}
        return lex

    def _glued_names(self, lex):
        """Names written as one word (countrylanguage, releasedate, highschooler): split into words the
        database or the glossary already uses, so "country language" and "language" find them."""
        u = self.u
        known = set()
        for t in u.tables.values():
            known |= {w for w in _tokens(t.get('table', '')) if len(w) >= 3}
        for f in u.fields.values():
            known |= {w for w in _tokens(f['name']) if len(w) >= 3}
        _, groups, _ = _vocabulary(u)
        known |= {w for g in groups for ph in g for w in ph if len(w) >= 3}
        known |= {w for w in FILLER if len(w) >= 3} | {'date', 'year', 'name', 'type', 'code', 'number', 'count', 'total'}
        self.glued = {}

        def split(word):
            for k in range(3, len(word) - 2):
                a, b = word[:k], word[k:]
                if a in known and (b in known or _stem(b) in known) and a != word and b != word:
                    return [a, b]
            return None
        for kind, items in (('table', [(tid, t.get('table', tid)) for tid, t in u.tables.items()]),
                            ('field', [(fid, f['name']) for fid, f in u.fields.items()])):
            for ident, name in items:
                words = _tokens(name)
                new, changed = [], False
                for w in words:
                    parts = split(w) if len(w) >= 7 and w not in known - {w} else None
                    if parts and w not in {x for x in known if x != w and len(x) > len(w)}:
                        new += parts; changed = True
                        self.glued[w] = parts
                    else:
                        new.append(w)
                if changed:
                    ph = _phrase(new)
                    if ph not in lex:
                        lex.setdefault(ph, set()).add((kind, ident))
                    if kind == 'field':
                        own = set(_phrase(_tokens(u.tables[u.fields[ident]['table_id']].get('table', ''))))
                        for a in range(len(ph)):
                            for b in range(a + 1, len(ph) + 1):
                                part, rest = ph[a:b], ph[:a] + ph[b:]
                                if part != ph and rest and all(w in FILLER or w in own for w in rest) and \
                                        not (len(part) == 1 and (part[0] in STOP or part[0] in SHAPE_WORDS)):
                                    self.partial.setdefault(part, set()).add(ident)
                    else:
                        tw = tuple(w for w in ph if w not in TABLE_FILLER)
                        if tw and tw not in lex:
                            lex.setdefault(tw, set()).add(('table', ident))

    def _builtin_words(self, lex):
        """Built-in business words: a question word stands for a schema word of the same group
        ("borrowers" for customer_master, "clients" for customers). Only phrases the schema does not use
        itself are added, a taught word always wins, and a phrase that reaches two things stays ambiguous."""
        self.builtin, self.vocab_used = {}, []
        self.auto_keys = set()
        word_groups, groups, sources = _vocabulary(self.u)
        if not groups:
            return
        own = set(lex) | set(self.partial) | set(self.taught)
        # words the database's own names use are its own: a built-in word never stands in for them
        # ("mobile phone number" stays cell_mobile_phone_number, not phone_number)
        name_words = [set(_phrase(_tokens(f['name']))) for f in self.u.fields.values()] + \
                     [set(_phrase(_tokens(t.get('table', '')))) for t in self.u.tables.values()]

        def owned(alt):
            return any(set(alt) <= nw for nw in name_words)

        def alts(phrase):
            for i in range(len(phrase)):
                for j in range(i + 1, min(len(phrase), i + 3) + 1):
                    for g in word_groups.get(phrase[i:j], ()):
                        for syn in groups[g]:
                            if syn != phrase[i:j]:
                                yield phrase[:i] + syn + phrase[j:], (' '.join(phrase[i:j]), sources[g])
        new_lex, new_partial = {}, {}
        for key, ids in list(lex.items()):
            if any(k == 'metric' for k, _ in ids):
                continue
            for alt, means in alts(key):
                new_lex.setdefault(alt, (set(), means))[0].update(ids)
        # a table named by its main word ("customer" for customer_master)
        for tid, t in self.u.tables.items():
            words = _phrase(_tokens(t.get('table', tid)))
            core_words = tuple(w for w in words if w not in TABLE_FILLER)
            if core_words and core_words != words:
                for alt, means in alts(core_words):
                    new_lex.setdefault(alt, (set(), means))[0].add(('table', tid))
        for key, fids in list(self.partial.items()):
            for alt, means in alts(key):
                new_partial.setdefault(alt, (set(), means))[0].update(fids)
        # "arriving" for DestAirport: a one-word synonym reaches a column whose group word appears in no other
        # name in the database (only DestAirport has "dest")
        where = {}
        for fid, f in self.u.fields.items():
            for w in set(_phrase(_tokens(f['name']))):
                where.setdefault(w, set()).add(fid)
        for t in self.u.tables.values():
            for w in set(_phrase(_tokens(t.get('table', '')))):
                where.setdefault(w, set()).add('table')
        for w, owners in where.items():
            if len(owners) != 1 or 'table' in owners:
                continue
            fid = next(iter(owners))
            for g in word_groups.get((w,), ()):
                for syn in groups[g]:
                    if syn != (w,):
                        new_partial.setdefault(syn, (set(), (w, sources[g])))[0].add(fid)
        for alt, (ids, means) in new_lex.items():
            if alt and alt not in own and not owned(alt) and not (len(alt) == 1 and (alt[0] in STOP or alt[0] in SHAPE_WORDS)):
                lex[alt] = ids
                self.builtin[alt] = (alt, means)
        for alt, (fids, means) in new_partial.items():
            if alt and alt not in own and alt not in lex and not owned(alt) and not (len(alt) == 1 and (alt[0] in STOP or alt[0] in SHAPE_WORDS)):
                self.partial[alt] = fids
                self.builtin[alt] = (alt, means)

    # -------------------------------------------------------------- values
    def _value_index(self):
        """{casefolded value: {field id}} for text columns of approved tables, read from the data.
        Kept per workspace and approval revision, so the data is read once, not for every question."""
        if self._values is not None:
            return self._values
        idx = {}
        if self.project is None:
            self._values = idx
            return idx
        key = (str(self.project), self.u.revision, _data_stamp(self.project))
        if key in _VALUE_CACHE:
            self._values = _VALUE_CACHE[key]
            return self._values
        from binggio import prepared
        from binggio.catalog import catalog
        conns = {c['id']: c for c in catalog.list_connections(self.project)}
        by_table = {}
        for fid, f in self.u.fields.items():
            role = str(f.get('role', '')).upper()
            # codes kept in key columns (airports " APG") can be named in a question too; numbers cannot
            if role in TEXT_ROLES or (role in ('PRIMARY_KEY', 'PRIMARY_KEY_CANDIDATE', 'FOREIGN_KEY', 'FOREIGN_KEY_CANDIDATE', 'IDENTIFIER')
                                      and f.get('observed_type') == 'text'):
                by_table.setdefault(f['table_id'], []).append(fid)
        for tid, fids in by_table.items():
            t = self.u.tables[tid]
            conn = conns.get(t.get('connection_id'))
            if not conn:
                continue
            try:
                vals = prepared.column_distinct(self.project, conn, t['table'], [self.u.fields[f]['name'] for f in fids], VALUE_DISTINCT)
            except Exception:
                continue
            for fid in fids:
                seen = {str(v).strip() for v in vals.get(self.u.fields[fid]['name'], []) if v not in (None, '')}
                if len(seen) > VALUE_DISTINCT:
                    continue
                for v in seen:
                    if 2 <= len(v) <= 80:
                        idx.setdefault(v.casefold(), {}).setdefault(fid, v)
                        # "university degree" for the code university.degree, "blue collar" for blue-collar
                        spaced = re.sub(r'\s+', ' ', re.sub(r'(?<=[a-z])[._-](?=[a-z])', ' ', v.casefold())).strip()
                        if spaced != v.casefold() and re.fullmatch(r'[a-z ]+', spaced):
                            idx.setdefault(spaced, {}).setdefault(fid, v)
        _VALUE_CACHE.clear() if len(_VALUE_CACHE) > 8 else None
        _VALUE_CACHE[key] = idx
        self._values = idx
        return idx

    # -------------------------------------------------------------- run
    def run(self):
        q = self.q
        quoted = []

        def keep(value):
            quoted.append(value)
            return ' QVAL%d ' % (len(quoted) - 1)
        q = _written_dates(q)
        q, self.windows, self.grains = _time_phrases(q, self.u, today())
        text = re.sub(r'["\u201c\u2018](.+?)["\u201d\u2019]', lambda m: keep(m.group(1)), q)
        text = re.sub(r"(?<![A-Za-z])'([^']{1,80})'(?![A-Za-z])", lambda m: keep(m.group(1)), text)
        # words that are both a column and a ranking or comparison: say both
        for pat, rep_ in ((r'\b(?:the\s+)?most\s+expensive\b', 'highest price'), (r'\bleast\s+expensive\b', 'lowest price'),
                          (r'\bmore\s+expensive\s+than\b', 'price more than'), (r'\bcheaper\s+than\b', 'price less than'),
                          (r'\btallest\b', 'highest height'), (r'\btaller\s+than\b', 'height more than'),
                          (r'\bshorter\s+than\b', 'height less than'), (r'\blongest\b', 'highest length'),
                          (r'\bheaviest\b', 'highest weight'), (r'\blightest\b', 'lowest weight'),
                          (r'\bheavier\s+than\b', 'weight more than'), (r'\blighter\s+than\b', 'weight less than')):
            text = re.sub(pat, rep_, text, flags=re.I)
        if any('price' in _tokens(f['name']) for f in self.u.fields.values()) and not re.search(r'\bcheapest\b[^?.]*\bby\b', text, re.I):
            text = re.sub(r'\bcheapest\b', 'lowest price', text, flags=re.I)   # "the cheapest product", where prices are kept
        text = re.sub(r'\bday of the week\b', 'day of week', text, flags=re.I)   # day_of_week
        text = re.sub(r'\b([A-Za-z_]+)[- ]wise\b', r'by \1', text)   # "segment wise", "segment-wise": by segment
        # "have at least 1 active loan", "one or more loans": have a loan (the rows that have any)
        text = re.sub(r'\batleast\b', 'at least', text, flags=re.I)
        text = re.sub(r'\b(have|has|had|with)\s+(?:at least (?:1|one)|one or more|1 or more)\s+', r'\1 a ', text, flags=re.I)
        # "what percentage of orders were shipped to the USA": the orders counted, then the share that meet the condition
        pq = re.match(r'\s*(?:what|which)\s+(?:is\s+the\s+)?(percentage|percent|share|proportion|fraction)\s+of\s+', text, re.I)
        self.percent_q = bool(pq)
        if pq:
            text = 'How many ' + text[pq.end():]
        text = re.sub(r'\b(oldest|eldest)\b', 'highest age', text, flags=re.I)
        text = re.sub(r'\byoungest\b', 'lowest age', text, flags=re.I)
        text = re.sub(r'\b(older|younger)\s+than\b', lambda m: 'age ' + ('more' if m.group(1).lower() == 'older' else 'less') + ' than', text, flags=re.I)
        raw = re.findall(r"QVAL\d+|\d{4}-\d{2}-\d{2}(?:[ T]\d{2}:\d{2}(?::\d{2})?)?|\d+(?:\.\d+)?|[A-Za-z][A-Za-z0-9]*(?:'s)?", text)
        self.words = [Word(w, _stem(re.sub(r"'s$", '', w))) for w in raw]
        W = self.words
        lower = ' '.join(w.text.lower() for w in W)
        self._lower = lower

        # with a table of orders, "order" not used as a sort ("per order", "order lines") is that table's word
        self.order_is_noun = any('order' in {_stem(x) for x in _tokens(t.get('table', ''))} for t in self.u.tables.values()) and not re.search(
            r'\b(sorted|ordered|sort)\b|\border (?:by|of|them)\b|\bin\s+(?:\w+\s+){0,2}order\b|\border\s+(?:in|from)\b', lower)
        for k, w in enumerate(W):
            if w.text.lower() == 'order' and self.order_is_noun:
                continue
            if w.text.lower() == 'times' and not (k > 0 and (W[k - 1].text.lower() in ('many', 'of', 'most', 'least', 'than', 'twice')
                                                             or W[k - 1].text.lower() in NUMBER_WORDS or W[k - 1].text.isdigit())):
                continue          # "the times of elimination": a column word, not "how many times"
            if w.text.lower() in SHAPE_WORDS and not (w.text.lower() == 'first' and re.search(r'\bfirst name', lower)) \
                    and not (w.text.lower() == 'last' and re.search(r'\blast name', lower)):
                w.used = 'shape'

        # ----- numbers and quoted values
        for i, w in enumerate(W):
            if w.text.startswith('QVAL'):
                w.used = 'quoted'
            elif re.fullmatch(r'TWINDOW\d+', w.text):
                w.used = 'window'
            elif re.fullmatch(r'TGRAIN\d+', w.text):
                w.used = 'grain'
            elif re.fullmatch(r'\d+(?:\.\d+)?', w.text) or w.text.lower() in NUMBER_WORDS:
                w.used = 'number'
            elif re.fullmatch(r'\d{4}-\d{2}-\d{2}.*', w.text):
                w.used = 'date'

        # ----- approved business terms come first ("delinquent" is what the business approved, not a guess)
        self.terms_found = []
        try:
            term_ids = core.resolve_terms(self.q, self.u)
        except core.Blocked as e:
            raise Unsure(str(e))
        for tid in term_ids:
            t = self.u.terms()[tid]
            best = None
            for name in [t['name']] + list(t.get('aliases') or []):
                st = tuple(core._cstem(x) for x in re.findall(r'[a-z0-9]+', name.lower()))
                for i in range(len(W) - len(st) + 1):
                    if tuple(core._cstem(w.text.lower()) for w in W[i:i + len(st)]) == st and not any(w.used for w in W[i:i + len(st)]):
                        if best is None or len(st) > best[1] - best[0]:
                            best = (i, i + len(st))
            if best is None:
                raise Unsure('the approved term "%s" is named in a way the rules cannot place' % t['name'])
            neg = best[0] > 0 and W[best[0] - 1].text.lower() in ('not', 'non', 'never')
            if neg:
                W[best[0] - 1].used = 'shape'
            for w in W[best[0]:best[1]]:
                w.used = 'term'
            self.terms_found.append((best[0], best[1], tid, neg))
        self._term_words = [w for w in W if w.used == 'term']
        # ----- words to tables, columns, definitions (longest first)
        lex = self._lexicon()
        self.full_name_at = []
        for i in range(len(W) - 1):
            if W[i].text.lower() == 'full' and W[i + 1].stem == 'name' and not W[i].used:
                W[i].used = W[i + 1].used = 'fullname'
                self.full_name_at.append(i)
        # "how many by segment?": nothing is said to be counted; a follow-up the rules do not plan
        if re.match(r'\s*(?:how many|what is the number of|count)\s+(?:by|per|for each|for every|in each)\b', self._lower):
            raise Unsure('not sure what to count: say what, for example "how many customers by %s"'
                         % re.sub(r'^\s*(?:how many|what is the number of|count)\s+(?:by|per|for each|for every|in each)\s+', '',
                                  self._lower).strip(' ?.') or 'segment')
        # a misspelt table or column word ("deparments") counts when one known word is that close
        for w in W:
            if not w.used and len(w.stem) >= 6 and w.stem not in self.vocab and w.text.lower() not in STOP | SHAPE_WORDS:
                close = [v for v in self.vocab if len(v) >= 5 and abs(len(v) - len(w.stem)) <= 1 and _edits(w.stem, v) <= (1 if len(w.stem) < 10 else 2)
                         and not any(v == pre + w.stem or w.stem == pre + v for pre in ('un', 'in', 'im', 'non', 'dis', 'ir', 'il'))]
                if len(close) == 1:
                    self.respelled.append((w.text, close[0]))      # said in the answer: "segement" read as segment
                    w.stem = close[0]
        for k in range(len(W) - 1):
            pair = (W[k].text.lower(), W[k + 1].text.lower())
            if pair in (('number', 'of'), ('count', 'of'), ('how', 'many'), ('how', 'much')):
                W[k].reserved = W[k + 1].reserved = True
        for w in getattr(self, '_term_words', []):
            if any(k == 'table' for k, _ in lex.get((w.stem,), ())):
                w.used = ''          # "loans" in "delinquent loans" names the loans table
                w.in_term = True
        # "high schoolers" for the table Highschooler, "release date" for releasedate: two words that are
        # one name in the database, when neither word alone means anything there
        singles = {k[0] for k in lex if len(k) == 1}
        for k in range(len(W) - 1):
            a, b = W[k], W[k + 1]
            if a.used or b.used or not a.text.isalpha() or not b.text.isalpha():
                continue
            glued = _stem(a.text.lower() + b.text.lower())
            if glued in singles and (a.stem,) not in lex and (b.stem,) not in lex and (a.stem, b.stem) not in lex:
                a.stem = glued
                b.used = 'joined'
        self.mentions = []
        n = len(W)
        for size in range(MAX_PHRASE, 0, -1):
            for i in range(n - size + 1):
                self._match(lex, W, i, size, partial=False)
            for i in range(n - size + 1):
                self._match(lex, W, i, size, partial=True)
        self.mentions.sort(key=lambda m: m.start)
        for w in W:
            if w.text.lower() == 'times' and not w.used:
                w.used = 'shape'      # not a column word after all ("arrival times" -> Arrival)

        # ----- shape, read from the words that are not part of a column or table name ("room count")
        lower = ' '.join(('_' if w.used in ('field', 'table', 'metric') else w.text.lower()) for w in W)
        self._lower = lower
        self.count = bool(re.search(r'\bhow many\b|\bnumber of\b|\bcount of\b|\bcount the\b|^count\b', lower))
        self.distinct = bool(re.search(r'\b(different|distinct|unique)\b', lower))
        found = []
        for fn, pat in (('avg', r'\b(average|avg|mean)\b'), ('sum', r'\b(total|sum)\b(?! number)'),
                        ('max', r'\b(maximum|max)\b'), ('min', r'\b(minimum|min)\b')):
            for mm in re.finditer(pat, lower):
                found.append((len(lower[:mm.start()].split()), fn, mm.group(1)))
        self.agg_words = sorted(found)          # (word position, function, word)
        self.agg_word = found and sorted(found)[0][1] or None

        # ----- "contains 'CV'": a text search, only with the text in quotes
        self.contains = []
        for i, w in enumerate(W):
            if w.text.lower() in ('contain', 'contains', 'containing', 'include', 'includes', 'including'):
                j = i + 1
                while j < len(W) and W[j].text.lower() in ('the', 'word', 'letter', 'letters', 'substring', 'string', 'text', 'a'):
                    j += 1
                if j < len(W) and W[j].used == 'quoted':
                    self.contains.append((i, '%' + quoted[int(W[j].text[4:])].replace('%', '') + '%'))
                    w.used = 'shape'
                    W[j].used = 'contains'
                    for k in range(i + 1, j):
                        W[k].used = 'stop'
        # ----- "most often", "most popular", "appears the most": the commonest value
        self.mode_dir = None
        low = ' '.join(w.text.lower() for w in W)
        mm = re.search(r'\b(most|least)\s+(frequent(?:ly)?|often|common(?:ly)?|popular)\b', low) or \
            re.search(r'\b(?:appears?|occurs?|used)\s+(?:the\s+)?(most|least)\b(?:\s+(?:often|frequently|times|number of times))?', low) or \
            re.search(r'\b(?:the\s+)?(most|least)\s+(?:number of\s+)?times\b', low)
        if mm:
            self.mode_dir = 'desc' if mm.group(1) == 'most' else 'asc'
            words = set(mm.group(0).split()) | {'appear', 'appears', 'occur', 'occurs', 'frequently', 'often', 'common',
                                                'commonly', 'popular', 'times', 'frequent'}
            for w in W:
                if w.text.lower() in words and w.text.lower() not in ('most', 'least') and not w.used:
                    w.used = 'shape'
        # ----- "is null", "is not null"
        self.nulls = []
        for k in range(1, len(W) - 1):
            if W[k].text.lower() in ('is', 'are') and W[k + 1].text.lower() in ('null', 'empty', 'missing') or \
                    (k + 2 < len(W) and W[k].text.lower() in ('is', 'are') and W[k + 1].text.lower() == 'not' and W[k + 2].text.lower() in ('null', 'empty', 'missing')):
                neg = W[k + 1].text.lower() == 'not'
                self.nulls.append((k, neg))
                for x in W[k:k + (3 if neg else 2)]:
                    x.used = 'shape'
                    x.consumed = True
        # ----- "starts with the letter M", "ends with 'son'"
        for i, w in enumerate(W):
            t = w.text.lower()
            if t in ('start', 'starts', 'starting', 'begin', 'begins', 'beginning', 'end', 'ends', 'ending') and i + 1 < len(W) and W[i + 1].text.lower() == 'with':
                j = i + 2
                while j < len(W) and W[j].text.lower() in ('the', 'letter', 'letters', 'a', 'an', 'word', 'string') and \
                        not (W[j].text == 'A' or (W[j].text.lower() in ('a', 'an') and not (j + 1 < len(W) and
                             (len(W[j + 1].text) <= 2 or W[j + 1].text.lower() in ('letter', 'word'))))):
                    j += 1
                if j < len(W) and (W[j].used == 'quoted' or (len(W[j].text) <= 2 and W[j].text.isalpha())):
                    val = quoted[int(W[j].text[4:])] if W[j].used == 'quoted' else W[j].text
                    val = val.replace('%', '')
                    pattern = (val + '%') if t.startswith(('start', 'begin')) else ('%' + val)
                    self.contains.append((i, pattern))
                    for x in W[i:j + 1]:
                        x.used = 'shape' if x is w else 'stop'
                    W[j].used = 'contains'
            elif t in ('contain', 'contains', 'containing') and i + 2 < len(W) and W[i + 1].text.lower() in ('letter', 'the') :
                j = i + 1
                while j < len(W) and W[j].text.lower() in ('the', 'letter', 'letters', 'a'):
                    j += 1
                if j < len(W) and len(W[j].text) <= 2 and W[j].text.isalpha() and not W[j].used:
                    self.contains.append((i, '%' + W[j].text + '%'))
                    w.used = 'shape'
                    for x in W[i + 1:j]:
                        x.used = 'stop'
                    W[j].used = 'contains'
        # ----- "all the information about", "all details": every column
        self.all_columns = bool(re.search(r'\b(?:all|every)\s+(?:the\s+)?(?:information|info|details|columns|attributes|data)\b', low))
        if self.all_columns:
            for w in W:
                if w.text.lower() in ('information', 'info', 'details', 'columns', 'attributes', 'data') and not w.used:
                    w.used = 'stop'
        # ----- "most recent", "latest", "earliest": the date column decides
        self.recency = None
        mr = re.search(r'\b(?:the\s+)?(?:most\s+recent(?:ly)?|latest|newest|earliest|oldest|first|last)\b', low)
        if mr and not re.search(r'\b(?:first|last)\s+name', low) and not re.search(r'\b(?:first|last)\s+\d', low):
            self.recency = 'asc' if re.search(r'earliest|oldest|first', mr.group(0)) else 'desc'
            for w in W:
                if w.text.lower() in set(mr.group(0).split()) - {'the'} and w.used in ('', 'shape'):
                    w.used = 'shape'
                    w.consumed = True
        # ----- values found in the data
        self.value_filters = []
        idx = None
        for size in range(4, 0, -1):
            for i in range(n - size + 1):
                span = W[i:i + size]
                if any(x.used not in ('', 'quoted') for x in span):
                    continue
                if size == 1 and span[0].text.lower() in STOP | SHAPE_WORDS and not (len(span[0].text) > 1 and span[0].text.isupper()):
                    continue
                if any(x.used == 'quoted' for x in span) and size > 1:
                    continue
                phrase = quoted[int(span[0].text[4:])] if span[0].used == 'quoted' else ' '.join(re.sub(r"'s$", '', x.text) for x in span)
                if idx is None:
                    idx = self._value_index()
                hits = idx.get(phrase.strip().casefold())
                if not hits and size == 1 and phrase.lower() in VALUE_ALIASES:
                    # "female" for the code F, only in a column called sex or gender
                    hits = {}
                    for alt in VALUE_ALIASES[phrase.lower()]:
                        for fid, v in (idx.get(alt.casefold()) or {}).items():
                            if set(_tokens(self.u.fields[fid]['name'])) & {'sex', 'gender'}:
                                hits.setdefault(fid, v)
                if not hits and size == 1 and phrase.lower() in MONTHS:
                    # "June" for the code jun, in a column of month names only
                    hits = {fid: v for fid, v in (idx.get(phrase.lower()[:3]) or {}).items()
                            if {str(x).lower() for x in (idx_month_cols(self, idx) or {}).get(fid, ())} >= {'jan', 'feb', 'mar'}}
                if not hits and size == 1 and re.fullmatch(r'[a-z]{4,}ful', phrase.lower()):
                    # "successful" for the value success, in a column of categories only
                    hits = {fid: v for fid, v in (idx.get(phrase.lower()[:-3]) or {}).items()
                            if str(self.u.fields[fid].get('role', '')).upper() in ('CLASSIFICATION', 'STATUS')}
                if not hits and size == 1 and re.fullmatch(r'[a-z]{4,}s', phrase.lower()):
                    # "students" for the value student, in a column of categories only
                    sing = phrase.lower()[:-3] + 'y' if phrase.lower().endswith('ies') else phrase.lower()[:-1]
                    hits = {fid: v for fid, v in (idx.get(sing) or {}).items()
                            if str(self.u.fields[fid].get('role', '')).upper() in ('CLASSIFICATION', 'STATUS')}
                if not hits:
                    continue
                self.value_filters.append((i, i + size, hits))
                for x in span:
                    x.used = 'value'
        for w in W:
            if w.used == 'quoted':
                raise Unsure('"%s" was not found as a value in any approved column' % quoted[int(w.text[4:])])
        # "A or B" on one column: either value; "not A": any other value
        self.value_filters.sort()
        merged = []
        for vf in self.value_filters:
            s0, e0, hits = vf
            if merged and W[merged[-1][1]].text.lower() == 'or' and merged[-1][1] + 1 == s0 and set(hits) & set(merged[-1][2]):
                ps, pe, phits, pneg, pvals = merged[-1]
                common = {f: phits[f] for f in phits if f in hits}
                W[pe].used = 'shape'
                merged[-1] = (ps, e0, common, pneg, pvals + [{f: hits[f] for f in common}])
                continue
            k = s0 - 1
            while k >= 0 and s0 - k <= 3 and W[k].text.lower() in ('in', 'is', 'equal', 'to', 'a', 'an', 'the', 'from', 'of'):
                k -= 1
            neg = k >= 0 and W[k].text.lower() in ('not', 'except', 'excluding', 'besides')
            if not neg and k >= 1 and W[k].text.lower() == 'than' and W[k - 1].text.lower() == 'other':
                neg = True
                W[k - 1].used = 'shape'
            if neg:
                W[k].used = 'shape'
            merged.append((s0, e0, hits, neg, []))
        self.value_filters = merged
        self.count_conds = []
        # "after 2010", "before 1999", "since 2005": the one date column in play
        self.date_bounds = []
        for i, w in enumerate(W):
            if w.used == 'window':
                self.date_bounds.append((i, 'window', self.windows[int(w.text[7:])]))
                w.consumed = True
                continue
            if w.text.lower() in ('after', 'before', 'since', 'on', 'in', 'during') and i + 1 < len(W) and not w.used and \
                    (re.fullmatch(r'(1[89]|20)\d\d', W[i + 1].text) or W[i + 1].used == 'date') and not (w.text.lower() == 'on' and W[i + 1].used != 'date') \
                    and not (w.text.lower() in ('in', 'during') and W[i + 1].used == 'date'):
                v = W[i + 1].text
                self.date_bounds.append((i, w.text.lower(), int(v) if v.isdigit() else v))
                w.used = 'shape'
                W[i + 1].used = 'number' if v.isdigit() else 'date'
                W[i + 1].consumed = True
        self.date_hint, self.date_hint_word = {}, {}
        for i, word, when in self.date_bounds:
            k = i - 1
            while k >= 0 and W[k].text.lower() in ('are', 'is', 'was', 'were', 'been', 'be', 'that', 'which', 'who'):
                k -= 1
            if k >= 0 and W[k].used in ('value', '') and W[k].text.isalpha() and W[k].text.lower() not in STOP:
                verb = W[k].stem[:4]
                self.date_hint[i] = verb
                self.date_hint_word[i] = W[k].text.lower()
                self.value_filters = [vf for vf in self.value_filters if not (vf[0] <= k < vf[1])]
                W[k].used = 'stop'
        # "originated per quarter": the date column whose name says so
        self.grain_hint, self.grain_hint_word = {}, {}
        for i, w in enumerate(W):
            if w.used != 'grain':
                continue
            k = i - 1
            while k >= 0 and W[k].text.lower() in ('are', 'is', 'was', 'were', 'been', 'be', 'that', 'which', 'who'):
                k -= 1
            if k >= 0 and W[k].used in ('value', '') and W[k].text.isalpha() and W[k].text.lower() not in STOP and len(W[k].text) > 3:
                self.grain_hint[i] = W[k].stem[:4]
                self.grain_hint_word[i] = W[k].text.lower()
                self.value_filters = [vf for vf in self.value_filters if not (vf[0] <= k < vf[1])]
                W[k].used = 'stop'
        for w in W:
            if w.used == 'date' and not getattr(w, 'consumed', False):
                raise Unsure('not sure what the date %s refers to' % w.text)
        if self.value_filters:
            for w in W:
                if not w.used and w.text.lower() in LINK_VERBS:
                    w.used = 'stop'

        # ----- units after a number ("25 mph")
        for k in range(1, len(W)):
            if W[k].text.lower() in UNITS and W[k - 1].used == 'number' and not W[k].used:
                W[k].used = 'stop'
        # ----- verbs that name a column of the question ("hired" with hire_date)
        named_words = {t for m in self.mentions if m.kind == 'field' for f in m.ids for t in _tokens(self.u.fields[f]['name'])}
        for w in W:
            if not w.used and w.text.isalpha() and len(w.text) > 3 and w.text.lower() not in STOP and \
                    any(t[:4] == w.text.lower()[:4] and len(t) > 3 for t in named_words):
                w.used = 'stop'
        # ----- "never", "no", "without", "did not ... any" before a table: none of those rows exists
        self.negated_tables = set()
        self.has_tables = set()
        for m in self.mentions:
            if m.kind != 'table':
                continue
            k = m.start - 1
            between = []
            while k >= 0 and m.start - k <= 4 and (W[k].text.lower() in ('any', 'a', 'an', 'some', 'the', 'have', 'has', 'had',
                                                                         'do', 'does', 'did', 'been', 'ever', 'single')
                                                   or W[k].text.lower() in RELATION_VERBS):
                between.append(k)
                k -= 1
            if k >= 0 and W[k].text.lower() in ('never', 'no', 'without', 'not') and not W[k].used:
                self.negated_tables.add(m.ids[0] if len(m.ids) == 1 else None)
                for x in [k] + between:
                    W[x].used = W[x].used or 'shape'
                    W[x].consumed = True
                m.used_as = 'negated'
            elif k >= 0 and any(W[x].text.lower() in ('have', 'has', 'had', 'with') for x in between + [k]):
                self.has_tables.add(m.ids[0] if len(m.ids) == 1 else None)
        if None in self.negated_tables:
            raise Unsure('not sure which table "never" or "no" refers to')
        # ----- verbs that only say how two named things are linked ("employees who work in", "the artist who made")
        self.link_verbs = []
        for k, w in enumerate(W):
            if not w.used and w.text.lower() in RELATION_VERBS and not any(k == 'table' for k, _ in lex.get((w.stem,), ())):
                w.used = 'linkverb'
                self.link_verbs.append(w.text)
        # ----- "or" between two conditions: checked when the plan is built
        self.or_at = [k for k, w in enumerate(W) if w.text.lower() == 'or' and not w.used]
        for k in self.or_at:
            W[k].used = 'or'
        # ----- stop words
        for w in W:
            if not w.used and w.text.lower() in STOP | SOFT_STOP and not (len(w.text) > 1 and w.text.isupper()):
                w.used = 'stop'
        # "picked up", "dropped off" where columns say pickup / dropoff: they say which of those columns (in _build)
        names = {t for f in self.u.fields.values() for t in _tokens(f['name'])}
        for k in range(len(W) - 1):
            pair = (W[k].text.lower(), W[k + 1].text.lower())
            if pair in (('picked', 'up'), ('dropped', 'off')) and pair[0][:4] + pair[1] in ('pickup', 'dropoff', 'dropoff') \
                    and ('pickup' if pair[0] == 'picked' else 'dropoff') in names and not W[k].used and not W[k + 1].used:
                W[k].used = W[k + 1].used = 'stop'
        # "trips with no tip": "no" before an amount means 0 (in _build)
        for mm in self.mentions:
            if mm.kind == 'field' and len(mm.ids) == 1 and mm.start > 0 and W[mm.start - 1].text.lower() in ('no', 'without', 'negative', 'positive') \
                    and not W[mm.start - 1].used and str(self.u.fields[mm.ids[0]].get('role', '')).upper() == 'MEASURE':
                W[mm.start - 1].used = 'shape'
        left = [w.text for w in W if not w.used]
        if left:
            raise Unsure('not sure what %s means here' % ', '.join('"%s"' % x for x in left[:4]))
        return self._build()

    def _match(self, lex, W, i, size, partial):
        span = W[i:i + size]
        if any(x.used and x.used != 'shape' for x in span) or any(getattr(x, 'reserved', False) for x in span):
            return
        if size == 1 and span[0].text.lower() in STOP and not span[0].text.isupper():
            return
        if all(x.used == 'shape' for x in span) and (size == 1 or partial):
            return
        key = tuple(x.stem for x in span)
        if size == 3 and span[1].text.lower() == 'of':
            flipped = (span[2].stem, span[0].stem)
            if (flipped in lex and not partial) or (partial and flipped in self.partial):
                key = flipped
        if key in self.builtin and any(x.text[:1].isupper() for x in span) and i > 0:
            return          # "IT Staff" mid-sentence is a value in the data, not the built-in word "staff"
        if partial:
            hit = self.partial.get(key) if size <= 4 else None
            if not hit:
                return
            m = Mention(i, i + size, 'field', sorted(hit))
            m.partial = True
            m.tables_too, m.fields_too = [], []
        else:
            hit = lex.get(key)
            if not hit:
                return
            kinds = {k for k, _ in hit}
            full_table = any(k == 'table' and key == _phrase(_tokens(self.u.tables[t].get('table', ''))) for k, t in hit)
            kind = 'metric' if 'metric' in kinds else ('table' if full_table or 'field' not in kinds else 'field')
            m = Mention(i, i + size, kind, sorted(i2 for k, i2 in hit if k == kind))
            m.tables_too = sorted(i2 for k, i2 in hit if k == 'table') if kind == 'field' else []
            m.fields_too = sorted(i2 for k, i2 in hit if k == 'field') if kind == 'table' else []
        m.phrase = key
        if key in self.builtin:
            said, (means, source) = self.builtin[key]
            self.vocab_used.append({'word': ' '.join(x.text for x in span), 'read_as': means, 'source': source})
        self.mentions.append(m)
        for x in span:
            x.used = m.kind

    # -------------------------------------------------------------- build
    def _field_choice(self, m, context):
        if m.kind != 'field':
            return None
        # "continent id", "continent name": a plain column word right after a table word is that table's column
        before = [x for x in self.mentions if x.end == m.start and x.kind == 'table' and len(x.ids) == 1]
        if before and len(m.phrase) == 1 and (m.phrase[0] in GENERIC_WORDS or m.phrase[0] in FILLER or m.phrase[0] in ('id', 'date', 'year', 'number')):
            owner = before[0].ids[0]
            mine = [f for f in m.ids if self.u.fields[f]['table_id'] == owner]
            if not mine:
                mine = [f for f in self.u.by_table.get(owner, []) if m.phrase[0] in _phrase(_tokens(self.u.fields[f]['name']))]
            if not mine and m.phrase[0] in ('name', 'title'):
                lab = self._label_field(owner)          # continents.Continent is what a continent is called
                mine = [lab] if lab and str(self.u.fields[lab].get('role', '')).upper() not in ('PRIMARY_KEY', 'PRIMARY_KEY_CANDIDATE', 'FOREIGN_KEY', 'FOREIGN_KEY_CANDIDATE') else []
            if len(mine) == 1:
                return mine[0]
            raise Unsure('"%s %s": %s has %s' % (self.words[before[0].start].text, self.words[m.start].text, self.u.tables[owner].get('table'),
                         'no such column' if not mine else 'several: ' + ', '.join(self.u.fields[f]['name'] for f in mine[:4])))
        if getattr(m, 'partial', False):
            named = getattr(self, 'named_tables', set()) or context
            inside = [f for f in m.ids if self.u.fields[f]['table_id'] in named] or \
                     ([f for f in m.ids if self.u.fields[f]['table_id'] in context] if named is not context else [])
            if len(inside) == 1:
                return inside[0]
            names = sorted({self.u.tables[self.u.fields[f]['table_id']].get('table', '') + '.' + self.u.fields[f]['name'] for f in (inside or m.ids)})
            raise Unsure('"%s" could mean %s' % (' '.join(w.text for w in self.words[m.start:m.end]), ', '.join(names[:6])), names)
        if len(m.ids) == 1:
            return m.ids[0]
        named = getattr(self, 'named_tables', set())
        inside = [f for f in m.ids if self.u.fields[f]['table_id'] in named]
        generic = len(m.phrase) == 1 and m.phrase[0] in GENERIC_WORDS
        if len(inside) == 1 and not (generic and len([f for f in m.ids if self.u.fields[f]['table_id'] in context]) > 1):
            return inside[0]
        if generic or not inside:
            inside = [f for f in m.ids if self.u.fields[f]['table_id'] in context]
        if len(inside) == 1:
            return inside[0]
        names = sorted({self.u.tables[self.u.fields[f]['table_id']].get('table', '') + '.' + self.u.fields[f]['name'] for f in (inside or m.ids)})
        raise Unsure('"%s" could mean %s' % (' '.join(w.text for w in self.words[m.start:m.end]), ', '.join(names[:6])), names)

    def _owner_after(self, m):
        """The table named right after a column word: "names of (the) orchestras" -> orchestra."""
        W = self.words
        k = m.end
        if k < len(W) and W[k].text.lower() == 'of':
            k += 1
            while k < len(W) and W[k].text.lower() in ('the', 'all', 'each', 'every', 'a', 'an'):
                k += 1
            nxt = [x for x in self.mentions if x.start == k and x.kind == 'table' and len(x.ids) == 1]
            return nxt[0].ids[0] if nxt else None
        return None

    def _yes_value(self, fid):
        """The yes value of a column that holds only yes and no (1/0, Y/N, true/false; "unknown" allowed), read from the
        data; None for any other column."""
        f = self.u.fields[fid]
        if str(f.get('role', '')).upper() not in ('CLASSIFICATION', 'STATUS') or self.project is None:
            return None
        from binggio import prepared
        from binggio.catalog import catalog
        t = self.u.tables[f['table_id']]
        conn = next((c for c in catalog.list_connections(self.project) if c['id'] == t.get('connection_id')), None)
        if conn is None:
            return None
        try:
            vals = prepared.column_distinct(self.project, conn, t['table'], [f['name']], 4)[f['name']]
        except Exception:
            return None
        norm = {str(v).strip().lower(): v for v in vals if str(v).strip() != ''}
        if not 2 <= len(norm) <= 3 or not set(norm) <= {'yes', 'no', 'unknown', 'y', 'n', 'true', 'false', 't', 'f', '0', '1', '1.0', '0.0'}:
            return None
        pos = [k for k in norm if k in ('yes', 'y', 'true', 't', '1', '1.0')]
        neg = [k for k in norm if k in ('no', 'n', 'false', 'f', '0', '0.0')]
        if len(pos) != 1 or len(neg) != 1:
            return None
        v = norm[pos[0]]
        return v if isinstance(v, str) else str(v)

    def _main_date(self, dates, tables, verb=None):
        """Of several date columns, the one a person approved as the main date of the table the question is
        about, used only when the question names no date of its own; a verb must be a plain one ("placed",
        "taken"), never one that names a date of its own ("shipped")."""
        if verb and verb not in EVENT_VERBS:
            return None
        md = getattr(self.u, 'main_dates', {})
        hit = [md[t]['field'] for t in dict.fromkeys(tables) if t in md and (not dates or md[t]['field'] in dates)]
        if len(set(hit)) != 1:
            return None
        self.main_dates_used[self.u.fields[hit[0]]['table_id']] = hit[0]
        return hit[0]

    def _with_row_names(self, fields):
        """A row name a person approved as two columns (first and last name) shows both, side by side."""
        out = []
        for f in fields:
            out.append(f)
            rn = getattr(self.u, 'row_names', {}).get(self.u.fields[f]['table_id'])
            if rn and rn['fields'][0] == f:
                for extra in rn['fields'][1:]:
                    if extra not in fields and extra not in out:
                        out.append(extra)
                        self.auto_keys.add(extra)
        return out

    def _label_field(self, tid):
        """The column a table's rows are known by: the row name a person approved, else a name or title,
        else its key."""
        rn = getattr(self.u, 'row_names', {}).get(tid)
        if rn:
            return rn['fields'][0]
        fids = self.u.by_table[tid]
        texts = [f for f in fids if str(self.u.fields[f].get('role', '')).upper() == 'TEXT']
        tw = set(_phrase(_tokens(self.u.tables[tid].get('table', ''))))
        for want in ('name', 'title'):
            exact = [f for f in texts if _phrase(_tokens(self.u.fields[f]['name'])) in ((want,),) or
                     (set(_phrase(_tokens(self.u.fields[f]['name']))) - {want}) <= tw and want in _tokens(self.u.fields[f]['name'])]
            if len(exact) == 1:
                return exact[0]
            hit = [f for f in texts if want in _tokens(self.u.fields[f]['name'])]
            if len(hit) == 1:
                return hit[0]
        # a text column named after its table (airlines.Airline) is what its rows are called
        natural = [f for f in texts if set(_phrase(_tokens(self.u.fields[f]['name']))) <= tw and _tokens(self.u.fields[f]['name'])]
        if len(natural) == 1:
            return natural[0]
        # roles.role_description: a text column named for its table and ending in name / title / description
        described = [f for f in texts if len(_tokens(self.u.fields[f]['name'])) == 2 and _phrase(_tokens(self.u.fields[f]['name']))[0] in tw
                     and _tokens(self.u.fields[f]['name'])[-1] in ('name', 'title', 'description')]
        if len(described) == 1:
            return described[0]
        # the same, for a column approved under another non-key, non-number role (city.City as LOCATION)
        wordy = [f for f in fids if str(self.u.fields[f].get('role', '')).upper() not in
                 ('PRIMARY_KEY', 'PRIMARY_KEY_CANDIDATE', 'FOREIGN_KEY', 'FOREIGN_KEY_CANDIDATE', 'IDENTIFIER', 'MEASURE', 'DATE')
                 and self.u.fields[f].get('observed_type') not in ('integer', 'decimal')]
        natural = [f for f in wordy if _tokens(self.u.fields[f]['name']) and set(_phrase(_tokens(self.u.fields[f]['name']))) <= tw]
        if len(natural) == 1:
            return natural[0]
        keys = self.u.key_fields(tid)
        own = [f for f in keys if str(self.u.fields[f].get('role', '')).upper() in ('PRIMARY_KEY', 'PRIMARY_KEY_CANDIDATE')]
        key = own[0] if len(own) == 1 else keys[0] if len(keys) == 1 else None
        # several columns could be the name (CompanyName and ContactName): show the key, and say so, so a
        # person can approve which one the rows are called by (registry.row_names)
        named = [f for f in texts if {'name', 'title'} & set(_tokens(self.u.fields[f]['name']))]
        if key and len(named) >= 2:
            self.row_name_choices[tid] = (key, named)
        return key

    def _audit(self, entity, select, filters, where, aggregate, group_by, sort=()):
        group_by = [f for f in group_by if f not in getattr(self, 'auto_keys', set())]   # keys Binggio added itself
        """Last checks on a finished plan, each from a kind of wrong answer seen on the training databases.
        They only ever stop a plan; they never change one."""
        u, W, lower = self.u, self.words, self._lower
        at = {}
        for kind, m, fid in getattr(self, 'resolved', []):
            if kind == 'field':
                at.setdefault(fid, []).append(m)
        # 1. "nations that have both hosts older than 45 and hosts younger than 35": two rows, not one
        by_field = {}
        for f in filters:
            by_field.setdefault(f['field'], []).append(f)
        for fid, fs in by_field.items():
            lo = max([f['value'] for f in fs if f['op'] in ('gt', 'gte') and isinstance(f['value'], (int, float))], default=None)
            hi = min([f['value'] for f in fs if f['op'] in ('lt', 'lte') and isinstance(f['value'], (int, float))], default=None)
            if lo is not None and hi is not None and hi <= lo:
                raise Unsure('%s cannot be above %s and below %s in one row; "both" here asks about two different rows, '
                             'which the rules do not plan' % (u.fields[fid]['name'], lo, hi))
        # 2. "different" / "distinct" that the plan does not honour
        if re.search(r'\b(different|distinct|unique)\b', lower):
            fns = [a['fn'] for a in aggregate]
            own_key = [f for f in u.key_fields(entity) if str(u.fields[f].get('role', '')).upper() in ('PRIMARY_KEY', 'PRIMARY_KEY_CANDIDATE')]
            if fns == ['count'] and not group_by and len(own_key) != 1:
                # counting rows is counting distinct things only when each row is one thing (its own key)
                raise Unsure('not sure what to count without repeats ("%s")' % re.search(r'\b(different|distinct|unique)\b', lower).group(1))
        # 3. a column named as a condition with no value ("students who are on scholarship", "medicines that are FDA approved")
        for fid in select + group_by:
            for m in at.get(fid, []):
                before = [w.text.lower() for w in W[max(0, m.start - 3):m.start] if w.text.lower() != 'not']
                if len(before) >= 2 and ((before[-1] in ('are', 'is', 'were', 'was') and before[-2] in ('who', 'that', 'which'))
                                         or (before[-1] in ('have', 'has') and before[-2] == 'who')) \
                        and not any(f['field'] == fid for f in filters):
                    raise Unsure('"%s" reads as a condition, but no value for it was given' % ' '.join(w.text for w in W[m.start:m.end]))
        # 4. a total per the table's own key ("total money requested by entrepreneurs")
        if aggregate and any(a['fn'] != 'count' for a in aggregate):
            for fid in group_by:
                pk = [f for f in u.by_table[entity] if str(u.fields[f].get('role', '')).upper() in ('PRIMARY_KEY', 'PRIMARY_KEY_CANDIDATE')]
                if u.fields[fid]['table_id'] == entity and pk == [fid]:
                    raise Unsure('a total per %s is one row each; not sure a total per row was meant' % u.fields[fid]['name'])
        # 5. several columns listed without repeats: only when the question lists them together
        listed = [f for f in group_by if not any(x['field'] == f and x['op'] != 'not_null' for x in filters)]
        if self.shape in ('distinct_list', 'count_condition') and len(listed) > 1:
            ms = sorted({id(m): m for m in (min(at[f], key=lambda m: m.start) for f in listed if f in at)}.values(), key=lambda m: m.start)
            if any(f not in at for f in listed):
                raise Unsure('not sure the question lists %s' % ', '.join(u.fields[f]['name'] for f in listed if f not in at))
            for a, b in zip(ms, ms[1:]):
                gap = [w.text.lower() for w in W[a.end:b.start]]
                if set(gap) & {'ordered', 'sorted', 'order', 'sort', 'ranked', 'arranged'}:
                    continue
                if any(g not in ('and', ',', 'or', 'the', 'their', 'its', 'his', 'her') for g in gap):
                    raise Unsure('not sure the question groups by both %s and %s' % (' '.join(w.text for w in W[a.start:a.end]), ' '.join(w.text for w in W[b.start:b.end])))
        # 7. "the flight with the maximum price" asks for a row, not the maximum per group
        sup_words = r'(?:maximum|minimum|max|min|highest|lowest|largest|smallest|biggest|greatest|most|least|fewest)'
        if group_by and aggregate and not getattr(self, 'having', None) and \
                re.search(r'\b(?:with|has|have|had)\s+(?:the\s+)?' + sup_words + r'\b', lower) and \
                not re.search(r'\b(?:for each|each|per|for every|every|in each|for all|by)\b', lower) and \
                not (self.shape in ('most_count',) or getattr(self, 'rank_groups', None)):
            raise Unsure('"%s" asks for the row with that value, not a value per group' % re.search(r'\b(?:with|has|have|had)\s+(?:the\s+)?' + sup_words + r'\b', lower).group(0))
        # 8. a superlative swallowed by a column's name ("the room with the maximum occupancy" -> maxOccupancy)
        for k, w in enumerate(W):
            prev = [x.text.lower() for x in W[max(0, k - 2):k]]
            if w.used == 'field' and w.text.lower() in ('maximum', 'minimum', 'max', 'min', 'highest', 'lowest', 'largest', 'smallest', 'most', 'least') \
                    and not sort and not aggregate and (prev[-1:] in (['with'], ['has']) or prev in (['with', 'the'], ['has', 'the'])) \
                    and not any(m.start <= k < m.end for f in filters + list((where or {}).get('items') or []) for m in at.get(f.get('field'), [])):
                raise Unsure('"%s" is part of a column name here, and also reads as "the one with the %s"' % (w.text, w.text.lower()))
        # 9. two column words side by side from different tables ("pilot names": flight.Pilot, airport.name)
        fm = sorted([(m, fid) for kind, m, fid in getattr(self, 'resolved', []) if kind == 'field'], key=lambda x: x[0].start)
        for (m1, f1), (m2, f2) in zip(fm, fm[1:]):
            if m1.end == m2.start and f1 != f2 and u.fields[f1]['table_id'] != u.fields[f2]['table_id'] \
                    and [w.text.lower() for w in W[m2.start:m2.end]] in (['name'], ['names'], ['title'], ['titles']):
                raise Unsure('not sure "%s %s" means two columns (%s and %s)' % (' '.join(w.text for w in W[m1.start:m1.end]),
                             ' '.join(w.text for w in W[m2.start:m2.end]), u.fields[f1]['name'], u.fields[f2]['name']))
        # 10. a column taken from another table when the table asked about has its own column for that word
        keyish = ('PRIMARY_KEY', 'PRIMARY_KEY_CANDIDATE', 'FOREIGN_KEY', 'FOREIGN_KEY_CANDIDATE', 'IDENTIFIER')
        named = getattr(self, 'named_tables', set())
        for fid in list(dict.fromkeys(select + group_by)):
            ftab = u.fields[fid]['table_id']
            homes = [entity] if ftab != entity and ftab not in named else []
            for m in at.get(fid, []):
                words = {_stem(w.text.lower()) for w in W[m.start:m.end]} - FILLER - {'of', 'the'}
                for home in dict.fromkeys(homes):
                    own = [f for f in u.by_table.get(home, []) if f != fid and words and words <= set(_phrase(_tokens(u.fields[f]['name'])))
                           and str(u.fields[f].get('role', '')).upper() not in keyish and _tokens(u.fields[f]['name'])[-1:] != ['id']]
                    if own:
                        raise Unsure('"%s" could mean %s or %s' % (' '.join(w.text for w in W[m.start:m.end]),
                                     u.tables[ftab].get('table') + '.' + u.fields[fid]['name'],
                                     u.tables[home].get('table') + '.' + u.fields[own[0]]['name']))
        # 11. "the city and its GDP", "the players and the years played": a table listed with columns is shown too
        if not aggregate:
            for kind, m, tid in getattr(self, 'resolved', []):
                if kind != 'table':
                    continue
                nxt = [w.text.lower() for w in W[m.end:m.end + 1]]
                prv = [w.text.lower() for w in W[max(0, m.start - 1):m.start]]
                lab = self._label_field(tid)
                lead = W[m.start - 1].text.lower() if m.start > 0 else ''
                sel_at = [mm for f in select for mm in at.get(f, [])]
                k2 = m.end + 1
                while k2 < len(W) and W[k2].text.lower() in ('the', 'its', 'their', 'his', 'her'):
                    k2 += 1
                listed_with = (nxt in (['and'], [',']) and any(mm.start == k2 for mm in sel_at)) or \
                              (prv in (['and'], [',']) and any(mm.end == m.start - 1 for mm in sel_at))
                if listed_with and lead in ('the', 'and', 'show', 'list', 'return', 'give') and not (lab and lab in select):
                    raise Unsure('"%s" is listed with the columns to show, but not sure which of its columns to show' % ' '.join(w.text for w in W[m.start:m.end]))
        # 12. "the shop with the latest open year": the order must be by the column named after "latest"
        if getattr(self, 'recency', None) and sort:
            sf = sort[0]['field']
            for kind, m, fid in getattr(self, 'resolved', []):
                if kind == 'field' and fid != sf and m.start > 0 and W[m.start - 1].text.lower() in ('latest', 'earliest', 'newest', 'oldest', 'recent', 'first', 'last'):
                    raise Unsure('not sure the order is by %s rather than %s' % (u.fields[sf]['name'], u.fields[fid]['name']))
        # 19. counting a table of links ("allergies" in Has_Allergy, "train stations" in train_station) when
        #     another table is named by the same word
        if aggregate and [a['fn'] for a in aggregate] == ['count'] and not group_by:
            own = [f for f in u.by_table.get(entity, []) if str(u.fields[f].get('role', '')).upper() in ('PRIMARY_KEY', 'PRIMARY_KEY_CANDIDATE')]
            if len(own) != 1:
                for kind, m, t in getattr(self, 'resolved', []):
                    if kind == 'table' and t == entity and getattr(m, 'phrase', None) not in getattr(self, 'taught', {}) and \
                            not set(_phrase(_tokens(u.tables[entity].get('table', '')))) <= {_stem(w.text) for w in W[m.start:m.end]}:
                        words = {_stem(w.text) for w in W[m.start:m.end]}
                        other = [t2 for t2, tt in u.tables.items() if t2 != entity and words & set(_phrase(_tokens(tt.get('table', t2))))]
                        if other:
                            raise Unsure('"%s" could mean the rows of %s or of %s' % (' '.join(w.text for w in W[m.start:m.end]),
                                         u.tables[entity].get('table'), u.tables[other[0]].get('table')))
        # 21. "party name": a group column followed by a lone "name" that became another group column
        if aggregate and len(group_by) > 1:
            gm = sorted([(m, f) for f in group_by for m in at.get(f, [])], key=lambda x: x[0].start)
            for (m1, f1), (m2, f2) in zip(gm, gm[1:]):
                if m1.end == m2.start and f1 != f2 and [w.text.lower() for w in W[m2.start:m2.end]] in (['name'], ['names']):
                    raise Unsure('not sure "%s name" means two columns' % ' '.join(w.text for w in W[m1.start:m1.end]))
        # 22. "catalog publishers whose name": "whose" after a column, not a table
        for k, w in enumerate(W):
            tstems = {x for t in u.tables.values() for x in _phrase(_tokens(t.get('table', '')))}
            if w.text.lower() == 'whose' and k > 0 and _stem(W[k - 1].text) not in tstems and \
                    any(kind == 'field' and m.end == k for kind, m, f in getattr(self, 'resolved', [])):
                raise Unsure('not sure what "whose" refers to after "%s"' % W[k - 1].text)
        # 23. "the color code and description": the second column may belong to the first one's table
        fm2 = sorted([(m, fid) for kind, m, fid in getattr(self, 'resolved', []) if kind == 'field'], key=lambda x: x[0].start)
        for (m1, f1), (m2, f2) in zip(fm2, fm2[1:]):
            if m2.start == m1.end + 1 and W[m1.end].text.lower() == 'and' and m2.end - m2.start == 1:
                head = _phrase([W[m1.start].text.lower()])[0]
                generic = _stem(W[m2.start].text)
                alt = [f for f in u.fields if f != f2 and u.fields[f]['name'].lower() != u.fields[f2]['name'].lower()
                       and tuple(_phrase(_tokens(u.fields[f]['name']))) == (head, generic)]
                if alt:
                    raise Unsure('"%s" could mean %s or %s' % (W[m2.start].text, u.fields[f2]['name'], u.fields[alt[0]]['name']))
        # 24. "launch date": two columns side by side from different tables, the second a generic word,
        #     with no comma between them in the question
        for (m1, f1), (m2, f2) in zip(fm2, fm2[1:]):
            if m1.end == m2.start and u.fields[f1]['table_id'] != u.fields[f2]['table_id'] and m2.end - m2.start == 1 \
                    and _stem(W[m2.start].text) in ('date', 'type', 'code', 'year', 'time', 'description', 'detail', 'id'):
                if re.search(r'\b%s\s+%s\b' % (re.escape(W[m1.end - 1].text), re.escape(W[m2.start].text)), self.q, flags=re.I):
                    raise Unsure('not sure "%s %s" means two columns (%s and %s)' % (W[m1.end - 1].text, W[m2.start].text, u.fields[f1]['name'], u.fields[f2]['name']))
        # 25. "music artists": part of a column's name right before a table word
        for kind, m, fid in getattr(self, 'resolved', []):
            if kind == 'field' and fid in select:
                after_t = [t for k2, x, t in self.resolved if k2 == 'table' and x.start == m.end]
                if after_t and u.fields[fid]['table_id'] not in after_t and \
                        len(_tokens(u.fields[fid]['name'])) > m.end - m.start and \
                        str(u.fields[fid].get('role', '')).upper() not in ('FOREIGN_KEY', 'FOREIGN_KEY_CANDIDATE'):
                    raise Unsure('not sure whether "%s" is a column of %s' % (' '.join(w.text for w in W[m.start:m.end]), u.tables[after_t[0]].get('table')))
        # 26. "jobs with salaries over 9000": the column after "with" is taken from another table, though the
        #     table just named has columns for that word (jobs.min_salary, jobs.max_salary)
        res = getattr(self, 'resolved', [])
        for kind, m, t in res:
            if kind != 'table' or m.end >= len(W) or W[m.end].text.lower() not in ('with', 'whose', 'having'):
                continue
            for k2, m2, fid in res:
                if k2 == 'field' and m2.start == m.end + 1 and u.fields[fid]['table_id'] != t:
                    words = {_stem(w.text) for w in W[m2.start:m2.end]}
                    own = [f for f in u.by_table.get(t, []) if words <= set(_phrase(_tokens(u.fields[f]['name'])))
                           and str(u.fields[f].get('role', '')).upper() not in keyish]
                    if own:
                        raise Unsure('"%s" could mean %s or %s' % (' '.join(w.text for w in W[m2.start:m2.end]), u.fields[fid]['name'],
                                     ', '.join(u.fields[f]['name'] for f in own[:3])))
        # 27. an answer that can only repeat its own condition ("persons who are friends with Bob" shown through the
        #     same link the condition is on, or "Alice's friends" shown as friend = Alice)
        for f in filters:
            if f['op'] != 'eq':
                continue
            echo = [x for x in select if x == f['field']]
            for e in u.joins.values():
                if e.get('left') == f['field'] and e.get('right') in u.fields:
                    ptab = u.fields[e['right']]['table_id']
                    try:
                        through = e['id'] in u.path(entity, ptab) if ptab != entity else False
                    except Exception:
                        through = False
                    if through:
                        echo += [x for x in select if u.fields[x]['table_id'] == ptab]
            if echo and len(echo) == len(select):
                raise Unsure('the answer would only repeat "%s" from the question (%s); not sure what is asked'
                             % (f['value'], u.fields[f['field']]['name']))
        # 28. "movies and books": two tables listed together, the second shown too
        if not aggregate:
            tms = sorted([(m, t) for kind, m, t in getattr(self, 'resolved', []) if kind == 'table'], key=lambda x: x[0].start)
            for (m1, t1), (m2, t2) in zip(tms, tms[1:]):
                if t1 != t2 and m2.start == m1.end + 1 and W[m1.end].text.lower() in ('and', ',') and \
                        not any(u.fields[f]['table_id'] == t2 for f in select):
                    raise Unsure('"%s" is listed, but nothing of it would be shown' % ' '.join(w.text for w in W[m2.start:m2.end]))
        # 29. "greater than the average stars of the movies directed by James Cameron": a condition after
        #     "the average ... of" may belong inside the average
        subq = [f for f in filters if isinstance(f.get('value'), dict)]
        if subq:
            agg_at = next((k for k, w in enumerate(W) if w.text.lower() in ('average', 'avg', 'mean', 'maximum', 'minimum', 'total', 'max', 'min')
                           and k > 0 and any(x.text.lower() == 'than' for x in W[max(0, k - 4):k])), None)
            if agg_at is not None:
                later = [f for f in filters if f not in subq and any(m.start > agg_at for m in at.get(f['field'], []))]
                later += [vf for vf in getattr(self, 'value_filters', []) if vf[0] > agg_at]
                if later:
                    raise Unsure('not sure whether the condition after "%s" limits the rows compared or the %s itself'
                                 % (W[agg_at].text, W[agg_at].text.lower()))
        # 30. "the official language": a yes/no column (IsOfficial, has_insurance) named but given no value
        for fid in select:
            toks = _tokens(u.fields[fid]['name'])
            if ((toks[:1] in (['is'], ['has'], ['was']) and len(toks) > 1) or toks[-1:] in (['yn'], ['flag'], ['yesno'])) \
                    and not any(f['field'] == fid for f in filters):
                raise Unsure('"%s" is a yes/no column; say which (for example "%s is T")' % (u.fields[fid]['name'], ' '.join(toks[1:])))
        # 31. "names and ids of courses with less than 2 sections": the columns listed before "of courses" belong to
        #     courses; a column of another table for the same word would answer about the wrong rows
        for fid in list(dict.fromkeys(select + group_by)):
            ftab = u.fields[fid]['table_id']
            tnames = {tuple(_phrase(_tokens(t.get('table', '')))): tid for tid, t in u.tables.items()}
            for m in at.get(fid, []):
                owner = []
                for k in range(m.end, min(len(W), m.end + 7)):
                    if W[k].text.lower() == 'of':
                        k2 = k + 1
                        while k2 < len(W) and W[k2].text.lower() in ('the', 'all', 'each', 'every'):
                            k2 += 1
                        if k2 < len(W) and (W[k2].stem,) in tnames:
                            owner = [tnames[(W[k2].stem,)]]
                        break
                    if W[k].text.lower() not in ('and', ',') and not any(mm.start <= k < mm.end for kind, mm, x in getattr(self, 'resolved', []) if kind == 'field'):
                        break
                if True:
                    if owner and owner[0] != ftab:
                        words = {_stem(w.text) for w in W[m.start:m.end]} - {'of', 'the'}
                        theirs = [f for f in u.by_table.get(owner[0], []) if words and words <= set(_phrase(_tokens(u.fields[f]['name'])))]
                        if theirs and theirs[0] != fid:
                            raise Unsure('"%s" of %s could mean %s rather than %s' % (' '.join(w.text for w in W[m.start:m.end]),
                                         u.tables[owner[0]].get('table'), u.fields[theirs[0]]['name'], u.fields[fid]['name']))
        # 13. a question cut off ("... on the Appropriations committee and")
        if W and W[-1].text.lower() in ('and', 'or', 'but', 'with', 'of', 'the'):
            raise Unsure('the question seems to stop in the middle ("%s")' % W[-1].text)
        # 14. a count or total per several columns, one of them only implied by a table word
        full = {f for fs in self.full_names.values() for f in fs}
        if aggregate and len(group_by) > 1 and self.shape != 'distinct_list' and \
                any(f not in at and f not in full and f == self._label_field(entity) for f in group_by):
            raise Unsure('not sure the question groups by %s' % ', '.join(u.fields[f]['name'] for f in group_by))
        # 15. "names of all games played": a name of a column is not a column
        for kind, m, fid in getattr(self, 'resolved', []):
            if kind == 'field' and [_stem(w.text) for w in W[m.start:m.end]] in (['name'], ['title']):
                k = m.end
                if k < len(W) and W[k].text.lower() == 'of':
                    k += 1
                    while k < len(W) and W[k].text.lower() in ('the', 'all', 'each', 'every', 'a', 'an'):
                        k += 1
                    nxt = [x for kk, x, f in self.resolved if x.start == k]
                    if nxt and all(kk == 'field' for kk, x, f in self.resolved if x.start == k):
                        raise Unsure('not sure what "%s of %s" names' % (W[m.start].text, ' '.join(w.text for w in W[nxt[0].start:nxt[0].end])))
        # 16. "its number of companies": a count asked for and not made
        cnt = re.search(r'(?<!average )(?<!maximum )(?<!minimum )(?<!max )(?<!min )(?<!mean )(?<!avg )\b(number of|how many|count of|count the)\b', lower)
        if cnt and cnt.group(1) == 'number of' and lower[:cnt.start()].endswith('total '):
            # "total number of companies" counts; "total number of passengers" (a column) is a total
            k = len(lower[:cnt.end()].split())
            if not any(kind == 'table' and m.start == k for kind, m, t in getattr(self, 'resolved', [])):
                cnt = None
        if cnt and not any(a['fn'] in ('count', 'count_distinct', 'percent') for a in aggregate) \
                and not getattr(self, 'having', None) and not getattr(self, 'count_conds', None):
            used_num = any(w.used == 'field' and w.text.lower() == 'number' for w in W)
            if not used_num:
                raise Unsure('a count is asked for ("%s") but the plan has none' % cnt.group(1))
        # 17. two table words side by side ("movie ratings", "music artists"): one thing or two?
        tm = sorted([m for kind, m, t in getattr(self, 'resolved', []) if kind == 'table'], key=lambda m: m.start)
        for m1, m2 in zip(tm, tm[1:]):
            if m1.end == m2.start and m1.ids != m2.ids:
                raise Unsure('not sure whether "%s" is one thing or two' % ' '.join(w.text for w in W[m1.start:m2.end]))
        # 6. a value matched by a word that also names a table or column ("the product with the highest height",
        #    "artworks that are not nominated"): a coincidence unless the value's column is named
        names = set()
        for t in u.tables.values():
            names |= {x[:5] for x in _tokens(t.get('table', '')) if len(x) >= 5}
        for vf in getattr(self, 'value_filters', []):
            i, j, hits = vf[0], vf[1], vf[2]
            words = W[i:j]
            if j - i != 1 or words[0].text.startswith('QVAL') or len(words[0].text) < 5:
                continue
            colw = {w.text.lower()[:5] for w in W if w.used == 'field' and len(w.text) >= 5}
            fieldw = {x[:5] for f in u.fields if f not in hits for x in _tokens(u.fields[f]['name']) if len(x) >= 5}
            if words[0].text.lower()[:5] in names or words[0].text.lower()[:5] in colw or \
                    (words[0].text.lower()[:5] in fieldw and words[0].text.lower() == _stem(words[0].text.lower())):
                cols = [f['field'] for f in filters if f['op'] in ('eq', 'ne', 'in', 'not_in') and f['field'] in hits]
                if cols and not any(c in at for c in cols):
                    raise Unsure('"%s" is a value in %s and also a word for a table; not sure it is a condition' % (words[0].text, u.fields[cols[0]]['name']))

    def _numeric(self, fid):
        return core._type_for_field(self.u.fields[fid]) == NUMERIC

    def _rank_like(self, fid):
        return bool(set(_tokens(self.u.fields[fid]['name'])) & {'rank', 'ranking', 'position', 'place', 'seed', 'standing'})

    def _build(self):
        u, W = self.u, self.words
        lower = self._lower
        tables_named = [m for m in self.mentions if m.kind == 'table']
        context = {i for m in tables_named for i in m.ids}
        self.named_tables = set(context)
        for m in self.mentions:
            if m.kind == 'field' and len(m.ids) == 1:
                context.add(u.fields[m.ids[0]]['table_id'])
        for _, _, hits, _, _ in self.value_filters:
            if len(hits) == 1:
                context.add(u.fields[next(iter(hits))]['table_id'])
        # A word that is both a table and a column (country): a column when its table is in play.
        resolved = []
        for m in self.mentions:
            if m.kind == 'field':
                in_play = len(m.ids) == 1 or any(u.fields[f]['table_id'] in context for f in m.ids)
                if not in_play and getattr(m, 'tables_too', None):
                    resolved.append(('table', m, m.tables_too[0]))
                    continue
                owner = self._owner_after(m)
                if owner is not None and len(m.phrase) == 1 and m.phrase[0] in GENERIC_WORDS:
                    # "names of orchestras": the orchestra's own name column, not another table's "name"
                    own = [f for f in m.ids if u.fields[f]['table_id'] == owner]
                    if not own and m.phrase[0] in ('name', 'title'):
                        lab = self._label_field(owner)
                        own = [lab] if lab and str(u.fields[lab].get('role', '')).upper() == 'TEXT' else []
                    if not own:
                        # "names of poker players": the name of the person each player row points at
                        own = [f for f in m.ids if u.fields[f]['table_id'] != owner and u.preserves_rows(owner, u.fields[f]['table_id'])]
                    if len(own) != 1:
                        raise Unsure('not sure which column of %s "%s" means' % (u.tables[owner].get('table'),
                                     ' '.join(w.text for w in W[m.start:m.end])))
                    resolved.append(('field', m, own[0]))
                    context.add(owner)
                    if u.fields[own[0]]['table_id'] != owner:
                        self.preferred_entity = owner   # the rows are the poker players, the name comes with each
                    continue
                fid = self._field_choice(m, context)
                if (m.phrase, fid) in self.short_forms and self.named_tables and u.fields[fid]['table_id'] not in self.named_tables:
                    raise Unsure('"%s" would be %s.%s, a table the question does not name'
                                 % (' '.join(w.text for w in W[m.start:m.end]),
                                    u.tables[u.fields[fid]['table_id']].get('table'), u.fields[fid]['name']))
                resolved.append(('field', m, fid))
                context.add(u.fields[fid]['table_id'])
            elif m.kind == 'table':
                if len(m.ids) != 1:
                    raise Unsure('"%s" could mean several tables: %s' % (' '.join(w.text for w in W[m.start:m.end]),
                                 ', '.join(u.tables[t].get('table', t) for t in m.ids[:4])),
                                 [u.tables[t].get('table', t) for t in m.ids])
                resolved.append(('table', m, m.ids[0]))
            else:
                resolved.append(('metric', m, m.ids[0]))

        # ----- filters: values, comparisons, years
        filters = []
        for s, e, hits, neg, more in self.value_filters:
            near = [fid for kind, m, fid in resolved if kind == 'field' and m.end in (s, s - 1)]
            after_v = [fid for kind, m, fid in resolved if kind == 'field' and m.start in (e, e + 1) and fid in hits]
            if any(str(u.fields[f].get('role', '')).upper() in core.KEY_ROLES and f not in hits for f in near):
                raise Unsure('"%s" names another row (%s); the rules do not plan that'
                             % (' '.join(w.text for w in W[s:e]), ', '.join(u.fields[f]['name'] for f in near)))
            # a column named just before the value decides ("city San Jose"); otherwise it must occur in one column only
            before = [fid for fid in near if fid in hits]
            cands = before or after_v or list(hits)
            if len(cands) > 1:
                # the same code at both ends of an approved link (Products.category_code -> categories.code) is one
                # value: it is read on the child side, and the link brings the parent row
                parents = {e['right'] for e in u.joins.values() if e.get('left') in cands and e.get('right') in cands}
                cands = [f for f in cands if f not in parents] or cands
            if len(cands) > 1:
                # "customers in Germany", where Germany is also in Suppliers.Country and Orders.ShipCountry: the same
                # kind of column (all say country) in several tables, and the question names one of them
                kinds = [set(_tokens(u.fields[f]['name'])) - GENERIC_WORDS - {'ship', 'home', 'billing', 'shipping'} for f in cands]
                same_kind = all(kinds) and set.intersection(*kinds) - {'first', 'last', 'full', 'given', 'family', 'surname', 'middle'}
                # "Steve Johnson": a person's name, one value next to another, is not this kind of value
                beside = any(s2 == e or e2 == s for s2, e2, *_ in self.value_filters if (s2, e2) != (s, e))
                own = [f for f in cands if u.fields[f]['table_id'] in self.named_tables]
                if same_kind and not beside and len(own) == 1 and len({u.fields[f]['table_id'] for f in own}) == 1 and \
                        sum(1 for t in self.named_tables if any(u.fields[f]['table_id'] == t for f in cands)) == 1:
                    cands = own
            if len(cands) > 1 and len({u.fields[f]['table_id'] for f in cands}) == 1:
                # "trips picked up in the Bronx": pickup_borough, not dropoff_borough; the question says which
                toks = {f: set(_tokens(u.fields[f]['name'])) for f in cands}
                common = set.intersection(*toks.values())
                said = set(re.sub(r'\bpicked\s+up\b', 'pickup', re.sub(r'\bdropped\s+off\b', 'dropoff', self._lower)).split())
                said |= {_stem(x) for x in said}
                told = [f for f in cands if common and toks[f] - common and all(t in said for t in toks[f] - common)]
                if len(told) == 1:
                    cands = told
            if len(cands) != 1:
                names = sorted(u.tables[u.fields[f]['table_id']].get('table', '') + '.' + u.fields[f]['name'] for f in cands)
                raise Unsure('"%s" occurs in %s' % (' '.join(w.text for w in W[s:e]), ', '.join(names[:6])), names)
            fid = cands[0]
            glued = [g for kind, m, g in resolved if kind == 'field' and m.start == e and g not in hits and W[e].text[:1].isupper()
                     and u.fields[g]['table_id'] == u.fields[fid]['table_id']]
            if glued:
                # "customers in Mexico City": Mexico is a country, but "Mexico City" may be one name, of a city
                raise Unsure('not sure whether "%s %s" is one name; %s is found in %s, not in %s'
                             % (' '.join(w.text for w in W[s:e]), W[e].text, ' '.join(w.text for w in W[s:e]),
                                u.fields[fid]['name'], u.fields[glued[0]]['name']))
            values = [hits[fid]] + [m2[fid] for m2 in more if fid in m2]
            if len(values) > 1:
                filters.append({'field': fid, 'op': 'not_in' if neg else 'in', 'value': values})
            else:
                filters.append({'field': fid, 'op': 'ne' if neg else 'eq', 'value': values[0]})
            self.literals.setdefault(fid, []).extend(values)
            context.add(u.fields[fid]['table_id'])
            for kind, m, f2 in resolved:
                if kind == 'field' and f2 == fid and (m.end in (s, s - 1) or m.start in (e, e + 1)):
                    m.used_as = 'filter'
        comparisons = self._comparisons(resolved)
        filters += comparisons
        for i, word, year in self.date_bounds:
            def pick(all_dates):
                dates = [f for f in all_dates if u.fields[f]['table_id'] in context]
                named = [fid for kind, m, fid in resolved if kind == 'field' and fid in all_dates and getattr(m, 'used_as', '') != 'period']
                dates = named or dates
                hint = self.date_hint.get(i)
                if hint:
                    # "shipped after 2000": the date column whose name says so (shipment_date), wherever it is
                    dates = [f for f in all_dates if any(t.startswith(hint) for t in _tokens(u.fields[f]['name']))
                             and (u.fields[f]['table_id'] in context or any(u.preserves_rows(t, u.fields[f]['table_id']) or u.preserves_rows(u.fields[f]['table_id'], t) for t in context))]
                return list(dict.fromkeys(dates))
            is_date = [f for f in u.fields if str(u.fields[f].get('role', '')).upper() == 'DATE']
            text_dates = [f for f in is_date if u.fields[f].get('observed_type') not in ('integer', 'decimal')]
            year_cols = [f for f in is_date if u.fields[f].get('observed_type') == 'integer']
            dates, as_year = pick(text_dates), False
            if not dates and isinstance(year, int):
                # a column holding years as numbers (founded = 1998)
                dates, as_year = pick(year_cols), True
            what = ' '.join(w.text for w in W[max(0, i - 2):i]) if self.date_hint.get(i) else ''
            label = year[2] if word == 'window' else '%s %s' % (word, year)
            if len(dates) != 1 and not (as_year and dates):
                named = [fid for kind, m, fid in resolved if kind == 'field' and fid in text_dates]
                if not named:
                    verb = self.date_hint_word.get(i)
                    tdates = pick(text_dates) if as_year else dates
                    main = self._main_date([] if verb else tdates, [t for t in context if t in u.tables], verb)
                    if main and (verb or main in tdates):
                        dates, as_year = [main], False
            if len(dates) != 1:
                if what:
                    raise Unsure('not sure which date "%s" refers to' % what)
                raise Unsure('"%s" needs one date column, and %s' % (label, 'none is in play' if not dates else
                             'several are: ' + ', '.join(u.fields[f]['name'] for f in dates[:4])),
                             sorted(u.tables[u.fields[f]['table_id']].get('table', '') + '.' + u.fields[f]['name'] for f in dates[:6]))
            fid = dates[0]
            context.add(u.fields[fid]['table_id'])
            if word == 'window':
                filters.append({'field': fid, 'op': 'gte', 'value': year[0]})
                filters.append({'field': fid, 'op': 'lt', 'value': year[1]})
            elif as_year:
                op = {'after': 'gt', 'before': 'lt', 'since': 'gte', 'in': 'eq', 'during': 'eq', 'on': 'eq'}[word]
                filters.append({'field': fid, 'op': op, 'value': year})
            elif isinstance(year, int):
                # dates are compared as written (2007-03-05, 2007-03-05T10:22): a year runs to the next 1 January
                if word in ('in', 'during', 'on'):
                    filters.append({'field': fid, 'op': 'gte', 'value': '%d-01-01' % year})
                    filters.append({'field': fid, 'op': 'lt', 'value': '%d-01-01' % (year + 1)})
                else:
                    op, value = {'after': ('gte', '%d-01-01' % (year + 1)), 'before': ('lt', '%d-01-01' % year),
                                 'since': ('gte', '%d-01-01' % year)}[word]
                    filters.append({'field': fid, 'op': op, 'value': value})
            else:
                nxt = (date.fromisoformat(year[:10]) + timedelta(days=1)).isoformat()
                if word == 'on':
                    filters.append({'field': fid, 'op': 'gte', 'value': year[:10]})
                    filters.append({'field': fid, 'op': 'lt', 'value': nxt})
                else:
                    op, value = {'after': ('gte', nxt), 'before': ('lt', year[:10]), 'since': ('gte', year[:10])}[word]
                    filters.append({'field': fid, 'op': op, 'value': value})
            for kind, m, f2 in resolved:
                if f2 == fid and i - 1 <= m.end <= i:   # "hire date after 2007"; "dates of hire ... after" stays listed
                    m.used_as = 'filter'
        for i, text in self.contains:
            texts = [(m, fid) for kind, m, fid in resolved if kind == 'field' and m.end <= i and
                     str(u.fields[fid].get('role', '')).upper() in TEXT_ROLES]
            # "... the letter w in their description": the column named after it decides
            after_in = [(m, fid) for kind, m, fid in resolved if kind == 'field' and m.start > i and
                        str(u.fields[fid].get('role', '')).upper() in TEXT_ROLES and
                        re.search(r'\b(?:in|of)\s+(?:the|their|its|his|her)?\s*$', ' '.join(w.text.lower() for w in W[max(i, m.start - 3):m.start]))]
            if after_in:
                texts = after_in[:1]
                after_in[0][0].used_as = 'filter'
            # "include the text 'Korea'": a word just before the value that is part of one text column's name
            j = next((x for x in range(i + 1, min(len(W), i + 6)) if W[x].used == 'contains'), i)
            k = j - 1
            while k >= 0 and W[k].text.lower() in ('the', 'a', 'an', 'word', 'string', 'substring', 'phrase'):
                k -= 1
            if k >= 0 and not after_in:
                named = [f for f in u.fields if u.fields[f]['table_id'] in context and str(u.fields[f].get('role', '')).upper() in TEXT_ROLES
                         and W[k].stem in _phrase(_tokens(u.fields[f]['name']))]
                if len(named) == 1:
                    texts = [(None, named[0])]
                elif len(named) > 1 and W[k].text.lower() in FILLER:
                    raise Unsure('"%s" could be in %s' % (W[k].text, ', '.join(u.fields[f]['name'] for f in named[:4])))
            if not texts:
                raise Unsure('not sure which column should contain "%s"' % text)
            # the column named right before the value is the one meant; if it cannot hold text, do not fall back
            near = [(mm, f) for kind, mm, f in resolved if kind == 'field' and mm.end == k + 1] if k >= 0 else []
            if near and texts[-1][0] is not None and near[0][1] != texts[-1][1] and not after_in:
                raise Unsure('"%s" is named before "%s", but it is not approved as a text column'
                             % (u.fields[near[0][1]]['name'], text.strip('%')))
            m, fid = texts[-1]
            filters.append({'field': fid, 'op': 'like', 'value': text})
        for k, neg in self.nulls:
            near = [(m, fid) for kind, m, fid in resolved if kind == 'field' and m.end <= k]
            if not near:
                raise Unsure('not sure which column should be empty')
            m, fid = near[-1]
            filters.append({'field': fid, 'op': 'not_null' if neg else 'is_null', 'value': None})
            m.used_as = 'filter'
        self.full_name_fields = []
        for i in self.full_name_at:
            tabs = [t for t in (self.named_tables or context) if t in self.full_names]
            if len(tabs) != 1:
                raise Unsure('"full name" could belong to %s' % (', '.join(u.tables[t].get('table') for t in tabs) or 'no table in play'))
            self.full_name_fields += self.full_names[tabs[0]]
            context.add(tabs[0])

        # numbers left over must be a top N or part of a comparison
        top_n = None
        mt = re.search(r'\b(?:top|first|last|bottom)\s+(\d+|' + '|'.join(NUMBER_WORDS) + r')\b', lower) or \
            re.search(r'\b(\d+|' + '|'.join(NUMBER_WORDS) + r')\s+(?:most|highest|lowest|largest|smallest|least|cheapest|oldest|youngest|biggest)\b', lower)
        if mt:
            v = mt.group(1)
            top_n = int(v) if v.isdigit() else NUMBER_WORDS[v]
        for i, w in enumerate(W):
            if w.used == 'number' and not getattr(w, 'consumed', False):
                if top_n is not None and (w.text == str(top_n) or NUMBER_WORDS.get(w.text.lower()) == top_n):
                    w.consumed = True
                    continue
                raise Unsure('not sure what the number %s refers to' % w.text)

        # ----- "products that are discontinued", "customers who subscribed": a yes/no column named as what the
        #       rows are or did means its yes value (only for a column whose values are just yes and no)
        for kind, m, fid in resolved:
            if kind != 'field' or getattr(m, 'used_as', '') == 'filter' or len(m.ids) != 1:
                continue
            k = m.start - 1
            while k >= 0 and W[k].text.lower() in ('a', 'an', 'the'):
                k -= 1
            prev = W[k].text.lower() if k >= 0 else ''
            nxt = W[m.end].text.lower() if m.end < len(W) else ''
            verb_after_noun = k >= 0 and W[k].used in ('table', 'value') and W[m.start].text.lower().endswith('ed') and m.end - m.start == 1
            if prev in ('to', 'for', 'on', 'in') and any(f['field'] == fid and f['op'] == 'eq' for f in filters):
                prev = 'who'
            if (prev not in ('are', 'is', 'were', 'was', 'who', 'that', 'have', 'has', 'had', 'with', 'having', 'been') and not verb_after_noun) or \
                    nxt in ('is', 'are', 'was', 'were', 'of', 'by', 'per', '=', 'equal', 'equals', 'than', 'and', 'or'):
                continue
            yes = self._yes_value(fid)
            if yes is None:
                continue
            if any(f['field'] == fid and f['op'] == 'eq' and f['value'] == yes for f in filters):
                m.used_as = 'filter'        # "subscribed to a term deposit": the same yes, said twice
                continue
            filters.append({'field': fid, 'op': 'eq', 'value': yes})
            self.literals.setdefault(fid, []).append(yes)
            m.used_as = 'filter'
            context.add(u.fields[fid]['table_id'])
        # ----- "order lines that have a discount", "trips paid tolls": more than 0; "trips with no tip": exactly 0
        for kind, m, fid in resolved:
            if kind != 'field' or getattr(m, 'used_as', '') == 'filter' or len(m.ids) != 1 or not self._numeric(fid) or \
                    str(u.fields[fid].get('role', '')).upper() != 'MEASURE':
                continue
            before = ' '.join(w.text.lower() for w in W[max(0, m.start - 2):m.start])
            nxt = W[m.end].text.lower() if m.end < len(W) else ''
            if nxt in ('of', 'is', 'are', 'was', 'were', 'than', 'over', 'under', 'above', 'below', 'between', 'per', 'by'):
                continue
            op = None
            if re.search(r'(?:^|\s)(?:a|an)?\s*negative$', before) or before.endswith('negative'):
                op = 'lt'          # "a negative balance": below 0
            elif before.endswith('positive'):
                op = 'gt'
            elif re.search(r'(?:^|\s)(?:have|has|had|with) (?:a|an|any)$|(?:^|\s)paid$|(?:^|\s)(?:paid|pay) (?:any)$', before):
                op = 'gt'
            elif re.search(r'(?:^|\s)(?:have|has|had|with|paid) no$|(?:^|\s)without$|without any$', before):
                op = 'eq'
            if op is None:
                continue
            filters.append({'field': fid, 'op': op, 'value': 0})
            m.used_as = 'filter'
            for w in W[max(0, m.start - 2):m.start]:
                if w.text.lower() in ('no', 'without', 'any', 'a', 'an', 'paid', 'pay', 'negative', 'positive'):
                    w.used = w.used if w.used not in ('', 'linkverb') else 'stop'
                    w.consumed = True
                    if w.text in self.link_verbs:
                        self.link_verbs.remove(w.text)
            context.add(u.fields[fid]['table_id'])
        # ----- what is measured, grouped, listed
        fields_free = [(m, fid) for kind, m, fid in resolved if kind == 'field' and getattr(m, 'used_as', '') != 'filter']
        for k, fid in enumerate(self.full_name_fields):
            pos = self.full_name_at[k // 2]
            fields_free.append((Mention(pos, pos + 2, 'field', [fid]), fid))
        fields_free.sort(key=lambda x: x[0].start)
        self.resolved = resolved
        # ----- "per month" (of the order date)": the date column a time grouping is read from
        self.periods, self._period_pending = [], []
        for gi, w in enumerate(W):
            if w.used != 'grain':
                continue
            g = self.grains[int(w.text[6:])]
            if g == 'week':
                raise Unsure('"per week" is not planned by the rules yet (weeks start on different days in different places)')
            dated = [x for x in fields_free if str(u.fields[x[1]].get('role', '')).upper() == 'DATE']
            right = [x for x in dated if x[0].start == gi + 1 or (x[0].start == gi + 2 and W[gi + 1].text.lower() in ('of', 'on', 'by'))]
            pick = right or (dated if len(dated) == 1 else [])
            if len(dated) > 1 and not right:
                raise Unsure('not sure which date "per %s" goes by: %s' % (g, ', '.join(u.fields[x[1]]['name'] for x in dated)))
            if pick:
                m, fid = pick[0]
                m.used_as = 'period'
                fields_free = [x for x in fields_free if x is not pick[0]]
                self.periods.append((g, fid))
            else:
                self._period_pending.append((g, self.grain_hint.get(gi)))
            if gi + 1 < len(W) and W[gi + 1].text.lower() in ('of', 'on') and pick:
                W[gi + 1].used = 'stop'
        metrics = [(m, mid) for kind, m, mid in resolved if kind == 'metric']
        tables = [(m, tid) for kind, m, tid in resolved if kind == 'table' and getattr(m, 'used_as', '') != 'negated']
        self.plan_terms = [{'term': term, 'negate': neg} for s0, e0, term, neg in self.terms_found]

        sup = None
        for mm in re.finditer(r'\b(most|highest|largest|biggest|greatest|least|lowest|smallest|fewest|cheapest)\b', lower):
            if not getattr(W[len(lower[:mm.start()].split())], 'consumed', False):   # not part of "less than the highest"
                sup = mm
                break
        sup_dir = None
        if sup:
            sup_dir = 'asc' if sup.group(1) in ('least', 'lowest', 'smallest', 'fewest', 'cheapest', 'minimum') else 'desc'
        # "highest outstanding balance first": an order, not only the top one
        self.sup_is_order = bool(sup and re.search(r'^[\w\s_]{0,40}?\bfirst\b', lower[sup.end():]))
        if self.sup_is_order:
            fm = re.search(r'\bfirst\b', lower[sup.end():])
            k = len(lower[:sup.end() + fm.start()].split())
            if k < len(W):
                W[k].consumed = True
        order_dir = None
        # "order" is a sort only as one ("in descending order", "order by", "order of"), not as a noun ("per order",
        # "orders placed"), when the schema has a table of orders
        orders_table = any('order' in {_stem(x) for x in _tokens(t.get('table', ''))} for t in u.tables.values())
        order_word = (r'\b(sorted|ordered|sort)\b|\border (?:by|of|them)\b|\bin\s+(?:\w+\s+){0,2}order\b|\border\s+(?:in|from)\b'
                      if orders_table else r'\b(sorted|ordered|order|sort)\b')
        if re.search(order_word, lower):
            order_dir = 'desc' if re.search(r'\b(descending|decreasing|desc)\b', lower) else 'asc'
        alphabetical = bool(re.search(r'\balphabetic(?:al)?(?:ly)?\b', lower))
        if alphabetical:
            order_dir = 'asc'

        aggregate, group_by, select, sort, limit = [], [], [], [], 200
        entity = None

        # "countries with more than 3 languages": count the named rows per thing, keep those that pass
        if self.count_conds:
            if len(self.count_conds) > 1 or self.agg_words or self.count or metrics or self.mode_dir or sup:
                raise Unsure('a condition on a count together with another total is not planned by the rules yet')
            op, n, counted, at = self.count_conds[0]
            later = [m for m, f in fields_free if m.start > at]
            if later:
                raise Unsure('not sure how "%s" is used with the count' % ' '.join(w.text for w in W[later[0].start:later[0].end]))
            subjects = [t for m, t in tables if t != counted]
            if counted is None:
                # "more than 2 times": rows of the one table the question is about
                tabs = {u.fields[f]['table_id'] for m, f in fields_free} | set(subjects)
                if len(tabs) != 1:
                    raise Unsure('not sure what is counted')
                counted = tabs.pop()
                subjects = [t for t in subjects if t != counted]
            group_by = [f for m, f in fields_free]
            if not group_by:
                if len(subjects) != 1:
                    raise Unsure('not sure what has more than %s' % n)
                lab = self._label_field(subjects[0])
                if not lab:
                    raise Unsure('not sure which column of %s to show' % u.tables[subjects[0]].get('table'))
                group_by = [lab]
            if any(f in u.key_fields(counted) for f in group_by):
                raise Unsure('counting %s per its own key is not a meaningful count' % u.tables[counted].get('table'))
            entity = counted
            tables = [x for x in tables if x[1] != counted and x[1] not in {u.fields[f]['table_id'] for f in group_by}]
            aggregate = [{'fn': 'count', 'field': None, 'alias': 'count_value'}]
            self.having = [{'alias': 'count_value', 'op': op, 'value': n}]
            self.shape = 'count_condition'
            return self._finish(entity, [], filters, aggregate, list(dict.fromkeys(group_by)), [], 200, tables, None, None, top_n)

        # "which policy type appears most often": count rows per value, the commonest first
        if self.mode_dir and not self.agg_words and not self.count:
            if not fields_free:
                raise Unsure('not sure what is most common')
            group_by = list(dict.fromkeys(f for m, f in fields_free))
            tabs = {u.fields[f]['table_id'] for f in group_by}
            entity = tables[0][1] if tables and len(tables) == 1 and all(u.preserves_rows(tables[0][1], t) for t in tabs) else None
            if entity is None:
                if len(tabs) != 1:
                    raise Unsure('the values come from different tables')
                entity = next(iter(tabs))
            tables = [x for x in tables if x[1] != entity]
            aggregate = [{'fn': 'count', 'field': None, 'alias': 'count_value'}]
            sort = [{'field': 'count_value', 'direction': self.mode_dir}]
            limit = top_n or 1
            self.shape = 'most_common'
            self._check_applied(None, None, top_n, extra={'most', 'least'})
            return self._finish(entity, [], filters, aggregate, group_by, sort, limit, tables)

        def after(pos, items):
            return [x for x in items if x[0].start >= pos]

        if self.agg_words:
            # "average and maximum age": both of age; "average age and maximum salary": one each
            targets = []
            for k, (pos, fn, word) in enumerate(self.agg_words):
                nxt = self.agg_words[k + 1][0] if k + 1 < len(self.agg_words) else 10 ** 6
                nums = [(m, f) for m, f in fields_free if pos < m.start < nxt and self._numeric(f)]
                targets.append([fn, word, nums[0] if nums else None])
            shared = [t for t in targets if t[2]]
            for t in targets:
                if t[2] is None:
                    later = [x for x in targets if x[2] and x[2][0].start > 0]
                    if len(shared) == 1 and shared[0] is targets[-1]:
                        t[2] = shared[0][2]
                    else:
                        raise Unsure('not sure which column to take the %s of' % t[1])
            used = {id(t[2][0]) for t in targets}
            fields_free = [x for x in fields_free if id(x[0]) not in used]
            tables_of = {u.fields[t[2][1]]['table_id'] for t in targets}
            if len(tables_of) != 1:
                raise Unsure('the totals come from different tables')
            entity = tables_of.pop()
            for fn, word, (m, f) in targets:
                if fn in ('max', 'min') and self._rank_like(f):
                    raise Unsure('"%s %s": the best rank is the smallest number, so this is not planned by the rules' % (word, u.fields[f]['name']))
                alias = '%s_%s' % (fn, re.sub(r'[^A-Za-z0-9]', '_', u.fields[f]['name']))[:39]
                if alias.lower() in {a['alias'].lower() for a in aggregate}:
                    raise Unsure('the same total is asked twice')
                aggregate.append({'fn': fn, 'field': f, 'alias': alias})
            self.shape = self.agg_word if len(aggregate) == 1 else 'several_totals'
        if metrics:
            if aggregate or len(metrics) > 1:
                raise Unsure('the question names more than one measure')
            d = self.metrics[metrics[0][1]]
            fn = str(d['aggregation']).lower()
            aggregate.append({'fn': fn, 'field': d['field'] if fn != 'count' else None, 'alias': 'metric_value'})
            entity = d['table_id'] if 'table_id' in d else u.fields[d['field']]['table_id']
            self.shape = 'definition'
        counted = None
        if self.count and not aggregate:
            pos = re.search(r'\bhow many\b|\bnumber of\b|\bcount of\b|\bcount the\b|^count\b', lower)
            word_index = len(lower[:pos.end()].split())
            nxt_t = after(word_index, tables)
            nxt_f = after(word_index, fields_free)
            between = [t for m, t in nxt_t if nxt_f and m.start < nxt_f[0][0].start]
            distinct_here = re.search(r'\b(?:how many|number of|count of|count the|count)\s+(?:the\s+)?(?:different|distinct|unique)\b', lower)
            if distinct_here and nxt_f and all(t == u.fields[nxt_f[0][1]]['table_id'] for t in between):
                tables = [x for x in tables if not (nxt_f and x[0].start < nxt_f[0][0].start and x[1] in between)]
                m, f = nxt_f[0]
                aggregate.append({'fn': 'count_distinct', 'field': f, 'alias': 'count_value'})
                fields_free = [x for x in fields_free if x[1] != f]
                entity = u.fields[f]['table_id']
                self.shape = 'count_distinct'
            elif nxt_t:
                counted = nxt_t[0][1]
                tables = [x for x in tables if x is not nxt_t[0]]
                entity = counted
                aggregate.append({'fn': 'count', 'field': None, 'alias': 'count_value'})
                self.shape = 'count'
            elif re.search(r'\bhow many times\b|\bnumber of times\b', lower):
                # "how many times has the wind speed reached 25": rows of the one table the question is about
                tabs = {u.fields[f]['table_id'] for kind, m, f in resolved if kind == 'field'} | {t for m, t in tables}
                if len(tabs) != 1:
                    raise Unsure('not sure what to count')
                counted = entity = tabs.pop()
                tables = [x for x in tables if x[1] != counted]
                aggregate.append({'fn': 'count', 'field': None, 'alias': 'count_value'})
                self.shape = 'count'
            elif not tables and not fields_free and filters and word_index < len(W) and W[word_index].used == 'value' and \
                    re.search(r's$', W[word_index].text.lower()) and \
                    len({u.fields[f['field']]['table_id'] for f in filters}) == 1:
                # "how many students subscribed": the rows that are students (job = student), of the one table
                counted = entity = u.fields[filters[0]['field']]['table_id']
                aggregate.append({'fn': 'count', 'field': None, 'alias': 'count_value'})
                self.shape = 'count'
            else:
                raise Unsure('not sure what to count')
        # "which X has the most Y" with Y a table: count Y per X
        if sup and not aggregate:
            pos = sup.end()
            word_index = len(lower[:pos].split())
            nxt_t = after(word_index, tables)
            nxt_f = [x for x in after(word_index, fields_free) if self._numeric(x[1])]
            counts_rows = sup.group(1) in ('most', 'fewest', 'least') or re.search(
                r'\b(?:highest|largest|greatest|biggest|lowest|smallest)\s+number of\b', lower)
            if nxt_t and (not nxt_f or nxt_t[0][0].start < nxt_f[0][0].start) and not counts_rows:
                raise Unsure('"%s %s" does not say by what' % (sup.group(1), u.tables[nxt_t[0][1]].get('table')))
            if nxt_t and (not nxt_f or nxt_t[0][0].start < nxt_f[0][0].start):
                counted = nxt_t[0][1]
                tables = [x for x in tables if x is not nxt_t[0]]
                entity = counted
                aggregate.append({'fn': 'count', 'field': None, 'alias': 'count_value'})
                sort = [{'field': 'count_value', 'direction': sup_dir}]
                limit = top_n or 1
                self.shape = 'most_count'
            elif nxt_f:
                m, f = nxt_f[0]
                if self._rank_like(f):
                    raise Unsure('"%s %s": the best rank is the smallest number, so this is not planned by the rules'
                                 % (sup.group(1), u.fields[f]['name']))
                fields_free = [x for x in fields_free if x[0] is not nxt_f[0][0]]
                entity = u.fields[f]['table_id']
                sort = [{'field': f, 'direction': sup_dir}]
                limit = top_n or (200 if self.sup_is_order else 1)
                self.sort_field = f
                self.shape = 'top_rows'
            else:
                raise Unsure('not sure what "%s" is measured by' % sup.group(1))
        elif sup and aggregate:
            self.rank_groups = sup_dir

        # "the top 3 customers by number of orders": count orders per customer, the most first
        by_count = bool(top_n and aggregate and len(aggregate) == 1 and aggregate[0]['fn'] == 'count' and not sup
                        and re.search(r'\bby (?:the )?(?:number|count) of\b', lower))
        if by_count:
            self.rank_groups = 'asc' if re.search(r'\bbottom\b', lower) else 'desc'
            self.shape = 'top_by_count'
        # ----- grouping: "for each X", "per X", "by X", or columns listed next to a total
        group_fields = []
        self.rank_by = None
        for gm in re.finditer(r'\b(?:for each|for every|in each|each|per|by)\s+', lower):
            word_index = len(lower[:gm.end()].split())
            if gm.group(0).strip() == 'by':
                prev = lower[:gm.start()].split()[-1:] or ['']
                if prev[0] in ('sorted', 'ordered', 'order', 'sort', 'ranked', 'rank', 'arranged', 'them'):
                    continue
                nf = [x for x in fields_free if x[0].start == word_index]
                if top_n and not aggregate and nf and self._numeric(nf[0][1]):
                    self.rank_by = nf[0][1]
                    fields_free = [x for x in fields_free if x is not nf[0]]
                    continue
            nf = [x for x in fields_free if x[0].start == word_index]
            nt = [x for x in tables if x[0].start == word_index]
            if nf:
                group_fields.append(nf[0][1])
                fields_free = [x for x in fields_free if x is not nf[0]]
            elif nt:
                if gm.group(0).strip() == 'per' and aggregate and all(a['fn'] == 'avg' and a['field'] and
                                                                      u.fields[a['field']]['table_id'] == nt[0][1] for a in aggregate):
                    # "the average freight per order": freight is a column of orders, so it is the average over orders
                    tables = [x for x in tables if x is not nt[0]]
                    self.per_own_rows = True
                    continue
                if gm.group(0).strip() == 'per' and aggregate and any(a['fn'] == 'avg' for a in aggregate) and \
                        nt[0][0].phrase == ('order',) and getattr(self, 'order_is_noun', False):
                    # "the average order quantity per order": an average over orders, or one per order; not sure
                    raise Unsure('not sure whether "per order" asks for one average or an average for each order')
                lab = self._label_field(nt[0][1])
                if not lab:
                    raise Unsure('not sure which column of %s to group by' % u.tables[nt[0][1]].get('table'))
                group_fields.append(lab)
                tables = [x for x in tables if x is not nt[0]]
        for g, hint in self._period_pending:
            base = entity or (tables[0][1] if tables else None)
            cands = [f for f in u.by_table.get(base, []) if str(u.fields[f].get('role', '')).upper() == 'DATE'] if base else []
            all_c = cands
            if hint:
                cands = [f for f in cands if any(t.startswith(hint) for t in _tokens(u.fields[f]['name']))]
                if not cands:
                    gw = next((self.grain_hint_word[k] for k in self.grain_hint if self.grain_hint[k] == hint), None)
                    main = self._main_date(all_c, [base], gw or '?')
                    cands = [main] if main else []
                if not cands:
                    raise Unsure('"per %s": no date column of %s matches "%s"' % (g, u.tables[base].get('table'), ' '.join(w.text for w in W if w.stem[:4] == hint)[:40]),
                                 sorted(u.tables[base].get('table', '') + '.' + u.fields[f]['name'] for f in all_c[:6]))
            # "loans originated in 2024 by quarter": the date the question already limits
            limited = list(dict.fromkeys(f['field'] for f in filters if f['field'] in cands and f['op'] in ('gte', 'lt', 'gt', 'eq')))
            if len(cands) > 1 and len(limited) == 1:
                cands = limited
            if len(cands) > 1 and not hint and base:
                main = self._main_date(cands, [base])
                if main:
                    cands = [main]
            if len(cands) != 1:
                raise Unsure('"per %s" needs one date column, and %s' % (g, 'none is in play' if not cands else
                             'the table has several: ' + ', '.join(u.fields[f]['name'] for f in cands[:6])),
                             sorted(u.tables[base].get('table', '') + '.' + u.fields[f]['name'] for f in cands[:6]) if cands else None)
            self.periods.append((g, cands[0]))
        if self.periods:
            if not aggregate:
                raise Unsure('"per %s" needs a count or a total' % self.periods[0][0])
            if len(self.periods) > 1:
                raise Unsure('two time groupings in one question')
            g, fid = self.periods[0]
            if u.fields[fid].get('observed_type') in ('integer', 'decimal'):
                if g != 'year':
                    raise Unsure('%s holds numbers, not dates; it cannot be read per %s' % (u.fields[fid]['name'], g))
                group_fields.append(fid)            # a column of years: grouped as it is
                self.periods = []
            else:
                self.periods = [{'field': fid, 'grain': g, 'alias': g}]
        if aggregate:
            first_agg = re.search(r'\b(how many|number of|count|average|avg|mean|total|sum|maximum|max|minimum|min|most|least|fewest)\b', lower)
            agg_at = len(lower[:first_agg.start()].split()) if first_agg else 0
            listing = re.match(r'\s*(?:please\s+)?(what are|what is|show|list|give|display|find|return|tell)\b', lower)
            for m, f in fields_free:
                if order_dir and self._is_order_target(m):
                    continue
                if (listing or self.shape == 'top_by_count') and m.start < agg_at:
                    group_fields.append(f)
                elif (self.shape == 'most_count' or getattr(self, 'rank_groups', None)) and m.start < agg_at and re.match(r'\s*(?:which|what)\b', lower) and \
                        sum(1 for x, _ in fields_free if x.start < agg_at) == 1:
                    # "which country has the most customers": count customers per country, the most first
                    group_fields.append(f)
                else:
                    raise Unsure('not sure how "%s" is used with the %s' % (' '.join(w.text for w in W[m.start:m.end]),
                                 (aggregate[0]['fn'] if aggregate else 'total').replace('_', ' ')))
            fields_free = [x for x in fields_free if order_dir and self._is_order_target(x[0])]
            if not group_fields and self.shape in ('most_count', 'top_by_count'):
                # "which X has the most Y" names X as a table: group by its label
                if tables:
                    lab = self._label_field(tables[0][1])
                    if not lab:
                        raise Unsure('not sure which column of %s to group by' % u.tables[tables[0][1]].get('table'))
                    group_fields.append(lab)
                    tables = tables[1:]
                else:
                    raise Unsure('not sure what to group by')
            group_by = list(dict.fromkeys(group_fields))
            if getattr(self, 'rank_groups', None):
                if not group_by:
                    raise Unsure('"%s" needs something to rank' % sup.group(1))
                sort = [{'field': aggregate[0]['alias'], 'direction': self.rank_groups}]
                limit = top_n or 1
        else:
            if group_fields:
                raise Unsure('the rows are split into groups, but the question does not say what to show for each group '
                             '(how many, a total, an average)')
            select = [f for m, f in fields_free if not (order_dir and self._is_order_target(m))]
            if not select:
                tgt = [t for m, t in tables if t != entity]
                base = entity or (tables[0][1] if tables else None)
                if base is None:
                    raise Unsure('not sure what to list')
                lab = self._label_field(base)
                if not lab and self.shape == 'top_rows' and getattr(self, 'sort_field', None) and not tables and \
                        re.match(r'\s*what\s+(?:is|was)\s+the\s+(?:highest|lowest|largest|smallest|biggest|greatest)\b', lower):
                    lab = self.sort_field          # "what is the highest balance": the value itself; the rows have no name
                if not lab:
                    raise Unsure('not sure which column of %s to show' % u.tables[base].get('table'))
                select = [lab]
                tables = [x for x in tables if x[1] != base]
                others = [t for t in tgt if t != base]
                if entity is None and others and all(not u.preserves_rows(base, t) for t in others) and \
                        self.shape in (None, 'list') and not order_dir and not top_n and not sup:
                    # "list customers with active loans": the customers, each once (a related loan exists),
                    # never a customer's name once for each of their loans
                    if not any(u.fields[f['field']]['table_id'] in others and
                               f['field'] in (self._label_field(u.fields[f['field']]['table_id']), *u.key_fields(u.fields[f['field']]['table_id']))
                               for f in filters):
                        entity = self.list_subject = base
            if entity is None:
                pe = getattr(self, 'preferred_entity', None)
                entity = pe if pe and all(u.preserves_rows(pe, u.fields[f]['table_id']) for f in select) else u.fields[select[0]]['table_id']
            if self.all_columns:
                if len(tables) > 1 or any(u.fields[f]['table_id'] != entity for f in select):
                    raise Unsure('"all the information" about more than one table')
                select = list(u.by_table[entity])[:20]
            self.shape = self.shape or 'list'
            # "list customers with active loans": the rows listed are the customers, each once, not one per loan
            firsts = sorted((m.start, t) for kind, m, t in resolved if kind == 'table')
            owners = {u.fields[f]['table_id'] for f in select}
            if firsts and len(owners) == 1 and entity not in owners and firsts[0][1] in owners and \
                    self.shape == 'list' and not order_dir and not top_n and not sup and \
                    u.preserves_rows(entity, firsts[0][1]) and not u.preserves_rows(firsts[0][1], entity) and \
                    not any(u.fields[f['field']]['table_id'] == entity and f['field'] in (self._label_field(entity), *u.key_fields(entity))
                            for f in filters):
                entity = self.list_subject = firsts[0][1]

        # ----- ordering
        if order_dir:
            tgt = [(m, f) for kind, m, f in resolved if kind == 'field' and self._is_order_target(m)]
            if tgt:
                f = tgt[-1][1]
                if aggregate and f not in group_by:
                    raise Unsure('cannot sort a total by a column it is not grouped by')
                sort = [{'field': f, 'direction': order_dir}]
            elif aggregate and re.search(r'\border(?:ed)? by (?:the )?(?:number|count)\b|\bsort(?:ed)? by (?:the )?(?:number|count)\b', lower):
                sort = [{'field': aggregate[0]['alias'], 'direction': order_dir}]
            elif aggregate and self.count:
                sort = [{'field': aggregate[0]['alias'], 'direction': order_dir}]
            elif alphabetical and (select or group_by):
                f = (select or group_by)[0]
                if str(u.fields[f].get('role', '')).upper() not in TEXT_ROLES:
                    raise Unsure('alphabetical order of a column that is not text')
                sort = [{'field': f, 'direction': 'asc'}]
            else:
                raise Unsure('not sure what to sort by')
        if self.rank_by and not sort:
            sort = [{'field': self.rank_by, 'direction': 'asc' if re.search(r'\bbottom\b', lower) else 'desc'}]
            if entity is None or entity != u.fields[self.rank_by]['table_id'] and not u.preserves_rows(entity, u.fields[self.rank_by]['table_id']):
                raise Unsure('not sure how to rank by %s' % u.fields[self.rank_by]['name'])
        if sort and not aggregate and sort[0]['field'] in u.fields and sort[0]['field'] not in select:
            select.append(sort[0]['field'])
        if self.recency and not sort:
            dates = [f for f in (select + [fid for kind, m, fid in resolved if kind == 'field'])
                     if str(u.fields[f].get('role', '')).upper() == 'DATE']
            if not dates:
                dates = [f for f in u.by_table.get(entity, []) if str(u.fields[f].get('role', '')).upper() == 'DATE']
            dates = list(dict.fromkeys(dates))
            if len(dates) != 1 or aggregate:
                raise Unsure('not sure which date decides "%s"' % ('latest' if self.recency == 'desc' else 'earliest'))
            rec = re.search(r'\b(\w+)\s+(?:most|least)\s+recent(?:ly)?\b', lower)
            if rec and not any(m.kind == 'field' and dates[0] in m.ids for m in self.mentions) and \
                    any(W[s0].text.lower() == rec.group(1) for s0, e0, *_ in self.value_filters):
                # "the order which is shipped most recently": the date of shipping, not of the order
                raise Unsure('not sure which date "%s most recently" refers to' % rec.group(1))
            sort = [{'field': dates[0], 'direction': self.recency}]
            limit = top_n or 1
        if top_n and not sort:
            raise Unsure('"top %d" needs something to rank by' % top_n)
        if top_n:
            limit = top_n

        return self._finish(entity, select, filters, aggregate, group_by, sort, limit, tables, sup, order_dir, top_n)

    def _finish(self, entity, select, filters, aggregate, group_by, sort, limit, tables, sup=None, order_dir=None, top_n=None):
        u = self.u
        select = list(dict.fromkeys(select))
        # ----- every table named must be the entity or joined without repeating its rows
        pf = [t['field'] for t in getattr(self, 'periods', [])]
        used_tables = {entity} | {u.fields[f]['table_id'] for f in select + group_by + pf + [x['field'] for x in filters]}
        used_tables |= {u.fields[a['field']]['table_id'] for a in aggregate if a['field']}
        # ----- the table to start from: every other table must join to it without repeating its rows
        def joins_cleanly(e):
            return all(u.preserves_rows(e, t) for t in used_tables - {e})
        if not joins_cleanly(entity) and not aggregate and getattr(self, 'list_subject', None) != entity:
            # "the artist who made the album X": start from albums, each has one artist
            alts = [e for e in used_tables if joins_cleanly(e)]
            if len(alts) == 1:
                entity = alts[0]
        exists = []
        negated = getattr(self, 'negated_tables', set())
        if entity in negated:
            raise Unsure('not sure what "never" or "no" is said about')
        for t in sorted(negated):
            # "customers who never placed an order": no such row exists, with its conditions inside
            fs = [f for f in filters if u.fields[f['field']]['table_id'] == t]
            if not self._downward(entity, t):
                raise Unsure('%s rows are not directly related to %s; the rules do not plan "never" across a shared parent'
                             % (u.tables[t].get('table'), u.tables[entity].get('table')))
            exists.append({'table': t, 'filters': fs, 'negate': True})
            filters = [f for f in filters if f not in fs]
        used_tables = used_tables - negated
        for t in sorted(used_tables - {entity}):
            if u.preserves_rows(entity, t):
                continue
            # a condition on a "many" table: "branches that provide business loans" -> a related loan exists
            if any(u.fields[f]['table_id'] == t for f in select + group_by + pf) or any(a['field'] and u.fields[a['field']]['table_id'] == t for a in aggregate):
                raise Unsure('%s and %s are linked one-to-many; the rules plan only joins that do not repeat rows'
                             % (u.tables[entity].get('table'), u.tables[t].get('table')))
            fs = [f for f in filters if u.fields[f['field']]['table_id'] == t]
            if not self._downward(entity, t):
                raise Unsure('%s rows are not directly related to %s (only through a shared parent); the rules do not plan that'
                             % (u.tables[t].get('table'), u.tables[entity].get('table')))
            # "both Mortgages and Auto": one related row for each; "not Auto": no related row with it
            pos = [f for f in fs if f['op'] not in ('ne', 'not_in')]
            negs = [f for f in fs if f['op'] in ('ne', 'not_in')]
            eqf = [f['field'] for f in pos if f['op'] == 'eq']
            scopes = [[f] for f in pos] if len(eqf) != len(set(eqf)) else ([pos] if pos else [])
            for sc in scopes:
                exists.append({'table': t, 'filters': sc, 'negate': False})
            for f in negs:
                exists.append({'table': t, 'filters': [dict(f, op='eq' if f['op'] == 'ne' else 'in')], 'negate': True})
            if not scopes and not negs:
                exists.append({'table': t, 'filters': [], 'negate': False})
            filters = [f for f in filters if f not in fs]
        used_tables = {entity} | {u.fields[f]['table_id'] for f in select + group_by + pf + [x['field'] for x in filters]} | {e['table'] for e in exists}
        used_tables |= {u.fields[a['field']]['table_id'] for a in aggregate if a['field']}
        for m, t in tables:
            if t not in used_tables:
                # a table named only on the way between two others ("procedures a physician was trained in")
                on_path = False
                for a in used_tables:
                    for b in used_tables:
                        if a != b:
                            try:
                                on_path = on_path or t in u.tables_in_path(a, u.path(a, b))
                            except Exception:
                                pass
                if not on_path and t in getattr(self, 'has_tables', set()) and t != entity and self._downward(entity, t):
                    exists.append({'table': t, 'filters': [], 'negate': False})
                    continue
                if not on_path:
                    raise Unsure('not sure how %s is used in this question' % u.tables[t].get('table', t))
        self._check_link_verbs(used_tables, filters)
        cats = {'CLASSIFICATION', 'STATUS'}
        if not aggregate and len(select) == 1 and str(u.fields[select[0]].get('role', '')).upper() in cats and not filters:
            self.distinct = True
        if self.distinct and not aggregate:
            if len(select) > 3:
                raise Unsure('too many columns to list without repeats')
            group_by, select = select, []
            aggregate = [{'fn': 'count', 'field': None, 'alias': 'row_count'}]
            self.shape = 'distinct_list'
        # "high schoolers with at least 3 friends": two people can share a name, so a count per name is also
        # a count per row of that table (its key), or two Gabriels would be counted as one
        if aggregate and self.shape != 'distinct_list':
            for f in list(group_by):
                t = u.fields[f]['table_id']
                pk = [k for k in u.by_table[t] if str(u.fields[k].get('role', '')).upper() in ('PRIMARY_KEY', 'PRIMARY_KEY_CANDIDATE')]
                said = [m for kind, m, fid in getattr(self, 'resolved', []) if kind == 'field' and fid == f]
                # "event names that have ..." counts names; "names of high schoolers who ..." counts the people
                names_meant = any(not ((m.end < len(self.words) and self.words[m.end].text.lower() == 'of')
                                       or any(w.text.lower() == 'of' for w in self.words[m.start:m.end])) for m in said)
                if f == self._label_field(t) and len(pk) == 1 and pk[0] not in group_by and pk[0] != f and not names_meant:
                    group_by.insert(group_by.index(f), pk[0])
                    self.auto_keys.add(pk[0])
        # "students in each department": students with no matching department are counted in a row of their own
        # (no department name), so the totals still add up. A plain list of names leaves them out.
        for f in group_by:
            ranked = bool(sort) or bool(top_n) or bool(sup) or self.shape in ('most_count', 'most_common')
            # a ranking never names "no value" as the top ("which borough has the highest average tip": not the trips
            # with no borough recorded), whichever table the column is in
            if ((self.shape == 'distinct_list' and u.fields[f]['table_id'] != entity) or ranked) and not any(x['field'] == f for x in filters):
                filters.append({'field': f, 'op': 'not_null', 'value': None})
        where = None
        if self.or_at:
            if len(filters) != 2 or len(self.or_at) != 1 or filters[0]['field'] == filters[1]['field']:
                raise Unsure('not sure which conditions "or" joins')
            where = {'mode': 'any', 'items': filters}
            filters = []
        unique = []
        for f in filters:
            if f not in unique:
                unique.append(f)
        filters = unique
        eqs = [f['field'] for f in filters if f['op'] == 'eq']
        if len(eqs) != len(set(eqs)):
            # "both On Road and Shipped" is about several rows of one thing, not one row with two values
            raise Unsure('two values of one column are asked for together ("both ... and ..."); the rules do not plan that')
        if self.shape != 'most_common':
            self._check_applied(sup, order_dir, top_n)
        if getattr(self, 'percent_q', False):
            conds = [f for f in filters if f['op'] != 'not_null']
            if [a['fn'] for a in aggregate] != ['count'] or where is not None or exists or getattr(self, 'having', None):
                raise Unsure('not sure what the percentage is of')
            if len(conds) != 1:
                raise Unsure('a percentage needs one condition, the share of rows that meet it; this question has %d' % len(conds))
            if isinstance(conds[0].get('value'), dict):
                raise Unsure('not sure what the percentage is of')
            filters = [f for f in filters if f is not conds[0]]
            aggregate = [{'fn': 'percent', 'field': None, 'alias': 'percent', 'condition': conds[0]}]
            self.shape = 'percent'
        self._audit(entity, select, filters, where, aggregate, group_by, sort)
        select, group_by = self._with_row_names(select), self._with_row_names(group_by)
        if W0 := (self.words[0].text.lower() if self.words else ''):
            fk = [f for f in select if str(u.fields[f].get('role', '')).upper() in ('FOREIGN_KEY', 'FOREIGN_KEY_CANDIDATE')]
            if W0 == 'who' and fk and not aggregate:
                # "who does Nancy report to" answered with ReportsTo = 2: a key of another row, not who it is
                raise Unsure('%s holds the key of another row, not who it is; the rules cannot follow that link yet'
                             % u.fields[fk[0]]['name'])
        if getattr(self, 'having', None):
            for f in group_by:
                if u.fields[f]['table_id'] != entity and not u.preserves_rows(entity, u.fields[f]['table_id']):
                    raise Unsure('not sure how to count per %s' % u.fields[f]['name'])
        for a in getattr(self, 'plan_terms', []):
            ttab = u.terms()[a['term']]['table_id']
            try:
                u.path(entity, ttab)
            except Exception:
                raise Unsure('the approved term "%s" does not apply to %s' % (u.terms()[a['term']]['name'], u.tables[entity].get('table')))
        plan = {'entity': entity, 'select': select, 'filters': filters, 'where': where, 'exists': exists,
                'aggregate': aggregate, 'group_by': group_by, 'sort': sort, 'limit': limit,
                'cohort': None, 'latest': None, 'terms': list(getattr(self, 'plan_terms', []))}
        if getattr(self, 'having', None):
            plan['having'] = self.having
        if pf:
            # rows with no date belong to no period, and are left out
            plan['periods'] = self.periods
            for f in pf:
                if not any(x['field'] == f for x in filters):
                    plan['filters'] = filters + [{'field': f, 'op': 'not_null', 'value': None}]
                    filters = plan['filters']
        return plan

    def _downward(self, entity, t):
        """True when every step from entity to t goes to related rows (customer -> its loans), never up to a
        shared parent and back down (customer -> bank -> the bank's loans), which would mean something else."""
        u = self.u
        try:
            edges = u.path(entity, t)
            nodes = u.tables_in_path(entity, edges)
        except Exception:
            return False
        return all(not u.preserves_rows(a, b) for a, b in zip(nodes, nodes[1:]))

    def _check_link_verbs(self, used_tables, filters=()):
        """A linking verb is understood only when it links two tables joined one way: with two links
        between them (a match's winner and loser), the verb decides which, and the rules do not guess.
        In one table, a verb is understood when the column it filters says the same ("shipped to France":
        ShipCountry, "paid in cash": payment)."""
        if not self.link_verbs:
            return
        roots = {VERB_ROOTS.get(v.lower()) for v in self.link_verbs}
        if None not in roots and all(any(any(t.startswith(r) for t in _tokens(self.u.fields[f['field']]['name'])) for f in filters
                                         if f['op'] in ('eq', 'in', 'ne', 'not_in')) for r in roots):
            return
        if len(used_tables) < 2:
            raise Unsure('not sure what "%s" means here' % self.link_verbs[0])
        u = self.u
        tabs = sorted(used_tables)
        for i, a in enumerate(tabs):
            for b in tabs[i + 1:]:
                direct = [j for j in u.joins.values() if {u.fields.get(j.get('left'), {}).get('table_id'),
                                                          u.fields.get(j.get('right'), {}).get('table_id')} == {a, b}]
                if len(direct) > 1:
                    raise Unsure('"%s": %s and %s are linked in %d ways, and the verb decides which'
                                 % (self.link_verbs[0], u.tables[a].get('table'), u.tables[b].get('table'), len(direct)))

    def _check_applied(self, sup, order_dir, top_n, extra=()):
        """Comparison, ranking and ordering words must have been used by the plan."""
        lower = self._lower
        applied = set(extra)
        if sup:
            applied.add(sup.group(1))
        if order_dir:
            applied |= {'order', 'ordered', 'sort', 'sorted', 'ascending', 'descending', 'increasing', 'decreasing',
                        'alphabetical', 'alphabetically', 'alphabetic'}
        if top_n:
            applied |= {'top', 'first', 'last', 'bottom'}
        applied |= {word for _, _, word in getattr(self, 'agg_words', [])}
        for w in self.words:
            t = w.text.lower()
            if w.used == 'shape' and t in MUST_APPLY and t not in applied and not getattr(w, 'consumed', False):
                raise Unsure('not sure how "%s" applies here' % w.text)

    def _is_order_target(self, m):
        """A column named right after "sorted by" / "ordered by" / "in order of"."""
        before = ' '.join(w.text.lower() for w in self.words[max(0, m.start - 4):m.start])
        return bool(re.search(r'\b(?:sort|sorted|order|ordered|arrange|arranged|rank|ranked)\s+(?:them\s+)?by(?:\s+(?:the|their|its))?$', before)
                    or re.search(r'\border\s+of(?:\s+(?:the|their|its))?$', before))

    def _comparisons(self, resolved):
        """more than 30 / at least 5 / below 100 / between 3 and 9, tied to the nearest numeric column."""
        u, W = self.u, self.words
        out = []
        ops = [(r'(?:more|greater|higher|larger|bigger|older) than', 'gt'), (r'(?:over|above|exceeds?|exceeding)', 'gt'),
               (r'at least|no less than|reached|reaches|reach|of at least', 'gte'), (r'(?:less|fewer|lower|smaller|younger) than', 'lt'),
               (r'(?:below|under)', 'lt'), (r'at most|no more than', 'lte'), (r'equal to|equals', 'eq')]
        text = [w.text.lower() for w in W]
        joined = ' '.join(text)
        for m in re.finditer(r'\b(?:between|in the range of|in the range|range of|ranging from|from) (\d+(?:\.\d+)?) (?:and|to) (\d+(?:\.\d+)?)\b', joined):
            i = len(joined[:m.start()].split())
            fid = self._nearest_numeric(resolved, i)
            out.append({'field': fid, 'op': 'between', 'value': [_num(m.group(1)), _num(m.group(2))]})
            j1 = len(joined[:m.end(1)].split()) - 1
            j2 = len(joined[:m.end(2)].split()) - 1
            for k in range(i, j2 + 1):
                W[k].consumed = True
                if not W[k].used or W[k].used == 'stop':
                    W[k].used = 'shape'
        for pat, op in ops:
            for m in re.finditer(r'\b(?:' + pat + r')\s+(?:the\s+)?(\d+(?:\.\d+)?)\b', joined):
                i = len(joined[:m.start()].split())
                j = len(joined[:m.end()].split()) - 1
                nxt = [x for x in self.mentions if x.start == j + 1 and x.kind == 'table']
                if nxt or (j + 1 < len(W) and W[j + 1].text.lower() in ('times', 'rows', 'records', 'entries', 'items')):
                    # "countries with more than 3 languages": a condition on how many rows each one has
                    self.count_conds.append((op, _num(m.group(1)), nxt[0].ids[0] if nxt and len(nxt[0].ids) == 1 else None, i))
                    if nxt:
                        nxt[0].used_as = 'counted'
                    for k in range(i, j + 1 + (0 if nxt else 1)):
                        W[k].consumed = True
                        W[k].used = W[k].used or 'shape'
                    continue
                fid = self._nearest_numeric(resolved, i)
                out.append({'field': fid, 'op': op, 'value': _num(m.group(1))})
                W[j].consumed = True
                for k in range(i, j):
                    W[k].used = W[k].used or 'shape'
                    W[k].consumed = True
                if j + 1 < len(W) and W[j + 1].text.lower() in UNITS and not W[j + 1].used:
                    W[j + 1].used = 'stop'
        # "salary higher than the average", "price above average", "less than the maximum budget"
        totals = {'average': 'avg', 'avg': 'avg', 'mean': 'avg', 'maximum': 'max', 'max': 'max', 'highest': 'max',
                  'minimum': 'min', 'min': 'min', 'lowest': 'min'}
        for pat, op in ops + [(r'(?:above|over)', 'gt'), (r'(?:below|under)', 'lt')]:
            for m in re.finditer(r'\b(?:' + pat + r')\s+(?:that of\s+|the\s+)?(average|avg|mean|maximum|max|highest|minimum|min|lowest)\b', joined):
                i = len(joined[:m.start()].split())
                j = len(joined[:m.end()].split()) - 1
                if getattr(W[j], 'consumed', False):
                    continue
                right = [fid for kind, mm, fid in resolved if kind == 'field' and j < mm.start <= j + 4 and self._numeric(fid)]
                left = self._nearest_numeric(resolved, i, before_only=True)
                fid_r = right[0] if right else left
                if right:
                    for kind, mm, fid in resolved:
                        if fid == fid_r and j < mm.start <= j + 4:
                            mm.used_as = 'filter'
                if u.fields[fid_r]['table_id'] != u.fields[left]['table_id']:
                    raise Unsure('the total compared with comes from another table')
                out.append({'field': left, 'op': op, 'value': {'aggregate': totals[m.group(1)], 'field': fid_r, 'filters': []}})
                for k in range(i, j + 1):
                    W[k].consumed = True
                    W[k].used = W[k].used or 'shape'
                self.agg_words = [a for a in self.agg_words if a[0] != j]
                self.agg_word = self.agg_words[0][1] if self.agg_words else None
                self.compared_total = True
        return out

    def _nearest_numeric(self, resolved, i, before_only=False):
        cands = [(abs(m.start - i) + (0 if m.start < i else 0.5), fid) for kind, m, fid in resolved
                 if kind == 'field' and self._numeric(fid) and (m.start < i or not before_only)]
        if not cands:
            raise Unsure('a comparison needs a numeric column, and none is named')
        cands.sort()
        fid = cands[0][1]
        for kind, m, f in resolved:   # only the mention the comparison is tied to; the column may also be listed
            if f == fid and abs(m.start - i) + (0 if m.start < i else 0.5) == cands[0][0]:
                m.used_as = 'filter'
                break
        return fid


_MONTHS = {m: i for i, m in enumerate('january february march april may june july august september october november december'.split(), 1)}


def _written_dates(text):
    """November 5th, 2007 -> 2007-11-05 (and 5 November 2007)."""
    def iso(y, mo, d):
        return '%04d-%02d-%02d' % (int(y), _MONTHS[mo.lower()], int(d))
    months = '|'.join(_MONTHS)
    text = re.sub(r'\b(' + months + r')\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})\b', lambda m: iso(m.group(3), m.group(1), m.group(2)), text, flags=re.I)
    return re.sub(r'\b(\d{1,2})(?:st|nd|rd|th)?\s+(' + months + r'),?\s+(\d{4})\b', lambda m: iso(m.group(3), m.group(2), m.group(1)), text, flags=re.I)


def _edits(a, b):
    """Levenshtein distance, for short words."""
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def _num(s):
    return int(s) if re.fullmatch(r'\d+', s) else float(s)


# ---------------------------------------------------------------- 0.3.0 time questions
GRAINS = ('year', 'quarter', 'month', 'week', 'day')
_GRAIN_ADJ = {'yearly': 'year', 'annual': 'year', 'annually': 'year', 'quarterly': 'quarter', 'monthly': 'month',
              'weekly': 'week', 'daily': 'day'}
_ORDINAL_Q = {'first': 1, '1st': 1, 'second': 2, '2nd': 2, 'third': 3, '3rd': 3, 'fourth': 4, '4th': 4, 'last': 4}
_COUNT_WORDS = dict(NUMBER_WORDS, a=1, an=1, eleven=11, twelve=12, eighteen=18, thirty=30, sixty=60, ninety=90)


def today():
    """The day relative windows are counted from: BINGGIO_TODAY (YYYY-MM-DD) when set, for audits and tests."""
    v = os.environ.get('BINGGIO_TODAY', '').strip()
    return date.fromisoformat(v) if v else date.today()


def _add_months(d, n):
    m = d.month - 1 + n
    y, m = d.year + m // 12, m % 12 + 1
    last = (date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1)).day
    return date(y, m, min(d.day, last))


def _period_start(d, grain):
    if grain == 'year': return date(d.year, 1, 1)
    if grain == 'quarter': return date(d.year, 3 * ((d.month - 1) // 3) + 1, 1)
    if grain == 'month': return date(d.year, d.month, 1)
    if grain == 'week': return d - timedelta(days=d.weekday())        # weeks start on Monday
    return d


def _shift(d, grain, n):
    if grain == 'year': return _add_months(d, 12 * n)
    if grain == 'quarter': return _add_months(d, 3 * n)
    if grain == 'month': return _add_months(d, n)
    if grain == 'week': return d + timedelta(days=7 * n)
    return d + timedelta(days=n)


def _window(start, end, label):
    """[start, end): the end day is the first day not included, so times on the last day stay in."""
    return (start.isoformat(), end.isoformat(), label)


def _time_phrases(text, u, now):
    """Phrases about time become placeholders: TWINDOWn for a stretch of dates (start, end, label) and
    TGRAINn for "per month" / "monthly". Returns (text, windows, grains). Phrases that could mean two things
    ("the last year": the year before this one, or the past twelve months) stop the question instead."""
    windows, grains = [], []
    names = [_tokens(f['name']) for f in u.fields.values()]
    whole = {tuple(t) for t in names}
    parts = {t for n in names for t in n}

    def win(w):
        windows.append(w)
        return ' TWINDOW%d ' % (len(windows) - 1)

    def grain(g):
        grains.append(g)
        return ' TGRAIN%d ' % (len(grains) - 1)

    months = '|'.join(list(_MONTHS) + ['jan', 'feb', 'mar', 'apr', 'jun', 'jul', 'aug', 'sep', 'sept', 'oct', 'nov', 'dec'])
    prep = r'(?:(?:in|during|for|of|from)\s+(?:the\s+month\s+of\s+)?)?'

    def month_no(name):
        name = name.lower().rstrip('.')
        return next(i for m, i in _MONTHS.items() if m.startswith(name[:3]))

    def month_year(m):
        mo, y = month_no(m.group(1)), int(m.group(2))
        return win(_window(date(y, mo, 1), _add_months(date(y, mo, 1), 1), '%s %d' % (m.group(1).capitalize(), y)))
    text = re.sub(r'\b' + prep + r'(' + months + r')\.?,?\s+((?:19|20)\d\d)\b', month_year, text, flags=re.I)

    def quarter(m):
        q = int(m.group(1)) if m.group(1) else _ORDINAL_Q[m.group(2).lower()]
        y = int(m.group(3))
        return win(_window(date(y, 3 * q - 2, 1), _add_months(date(y, 3 * q - 2, 1), 3), 'Q%d %d' % (q, y)))
    text = re.sub(r'\b(?:(?:in|during|for|of)\s+)?(?:the\s+)?(?:q([1-4])|(first|second|third|fourth|1st|2nd|3rd|4th|last)\s+quarter(?:\s+of)?)\s*,?\s*((?:19|20)\d\d)\b',
                  quarter, text, flags=re.I)
    # "2023 vs 2024", "in 2023 and 2024", "compare 2022 with 2023": one total per year, for those years
    def years(m):
        y1, y2 = sorted((int(m.group(1)), int(m.group(2))))
        if y2 - y1 != 1:
            raise Unsure('comparing years that are not next to each other (%d and %d) is not planned by the rules yet' % (y1, y2))
        return win(_window(date(y1, 1, 1), date(y2 + 1, 1, 1), '%d and %d' % (y1, y2))) + grain('year')
    text = re.sub(r'\b(?:compare\s+)?(?:(?:in|during|for|of|between)\s+)?((?:19|20)\d\d)\s*,?\s+(?:and|vs\.?|versus|compared\s+(?:to|with)|against|with)\s+((?:19|20)\d\d)\b(?!\s*(?:-|to)\b)',
                  lambda m: m.group(0) if m.group(0).lower().startswith('between') else years(m), text, flags=re.I)
    if grains and re.search(r'\b(?:compare|comparing|comparison)\b', text, flags=re.I):
        text = re.sub(r'\b(?:compare|comparing|comparison(?:\s+of)?)\b', ' ', text, count=1, flags=re.I)
    # "in 2023" alone is read with the other year conditions (after 2010, before 1999)

    def to_date(m):
        g = m.group(1).lower()
        start = _period_start(now, {'ytd': 'year', 'mtd': 'month', 'qtd': 'quarter'}.get(g, g))
        return win(_window(start, now + timedelta(days=1), '%s to date (%s to %s)' % (g if len(g) > 3 else g.upper(), start, now)))
    text = re.sub(r'\b(?:(?:in|during|for|so far)\s+(?:the\s+)?)?(year|quarter|month)[- ]to[- ]date\b', to_date, text, flags=re.I)
    text = re.sub(r'\b(?:(?:in|during|for)\s+)?(ytd|qtd|mtd)\b', to_date, text, flags=re.I)

    def this(m):
        g = m.group(1).lower()
        start = _period_start(now, g)
        return win(_window(start, now + timedelta(days=1), 'this %s (%s to %s)' % (g, start, now)))
    text = re.sub(r'\b(?:(?:in|during|for)\s+)?(?:this|the\s+current)\s+(year|quarter|month|week)\b', this, text, flags=re.I)

    def day(m):
        d = now - timedelta(days=1) if m.group(1).lower() == 'yesterday' else now
        return win(_window(d, d + timedelta(days=1), '%s (%s)' % (m.group(1).lower(), d)))
    text = re.sub(r'\b(?:(?:on|for)\s+)?(today|yesterday)\b', day, text, flags=re.I)

    def rolling(m):
        word, n, g = m.group(1).lower(), m.group(2), m.group(3).lower().rstrip('s')
        n = int(n) if n.isdigit() else _COUNT_WORDS[n.lower()]
        if word in ('next', 'coming'):
            start, end = now, _shift(now, g, n)
            return win(_window(start, end, 'the next %d %s%s (%s to %s)' % (n, g, 's' if n > 1 else '', start, end - timedelta(days=1))))
        start = _shift(now, g, -n) + timedelta(days=1)
        return win(_window(start, now + timedelta(days=1), 'the last %d %s%s (%s to %s)' % (n, g, 's' if n > 1 else '', start, now)))
    counts = r'(\d+|' + '|'.join(_COUNT_WORDS) + r')'
    text = re.sub(r'\b(?:(?:in|during|over|within|for)\s+)?(?:the\s+)?(last|past|previous|next|coming)\s+' + counts + r'\s+(days?|weeks?|months?|quarters?|years?)\b',
                  rolling, text, flags=re.I)

    def past_one(m):
        g = m.group(1).lower()
        start = _shift(now, g, -1) + timedelta(days=1)
        return win(_window(start, now + timedelta(days=1), 'the past %s (%s to %s)' % (g, start, now)))
    text = re.sub(r'\b(?:(?:in|during|over|within|for)\s+)?(?:the\s+)?past\s+(day|week|month|quarter|year)\b', past_one, text, flags=re.I)
    m = re.search(r'\b(?:in|during|over|within|for)?\s*the\s+(?:last|previous)\s+(week|month|quarter|year)\b', text, flags=re.I)
    if m:
        raise Unsure('"%s" could mean the %s before this one or the past %s counted back from today; '
                     'say "last %s" or "the past %s"' % (m.group(0).strip(), m.group(1), m.group(1), m.group(1), m.group(1)))

    def calendar(m):
        word, g = m.group(1).lower(), m.group(2).lower()
        cur = _period_start(now, g)
        start = _shift(cur, g, 1 if word in ('next', 'coming') else -1)
        end = _shift(start, g, 1)
        return win(_window(start, end, '%s %s (%s to %s)' % (word, g, start, end - timedelta(days=1))))
    text = re.sub(r'\b(?:(?:in|during|for)\s+)?(last|previous|next|coming)\s+(week|month|quarter|year)\b', calendar, text, flags=re.I)

    def per(m):
        g = m.group('g').lower()
        if (g,) in whole:          # a column called "year": that column, as before
            return m.group(0)
        return m.group('lead') + grain(g)
    # not "ordered by year of opening" (an order) nor "each day of the week" (a weekday, not a date)
    text = re.sub(r'(?P<lead>(?<!sorted )(?<!ordered )(?<!order )(?<!sort )(?<!ranked )(?<!arranged ))\b(?:for\s+each|for\s+every|in\s+each|each|per|by|every)\s+(?P<g>year|quarter|month|week|day)\b(?!\s+of\s+(?:the\s+)?(?:week|month|year|opening|birth|\w+ing)\b)',
                  per, text, flags=re.I)
    text = re.sub(r'\b(year|quarter|month|week|day)[- ](?:by|over|on)[- ](?:the\s+)?\1\b', lambda m: grain(m.group(1).lower()), text, flags=re.I)

    def adj(m):
        w = m.group(1).lower()
        if w in parts:             # annual_salary, monthly_rental: part of a column name
            return m.group(0)
        return grain(_GRAIN_ADJ[w])
    text = re.sub(r'\b(' + '|'.join(_GRAIN_ADJ) + r')\b', adj, text, flags=re.I)
    return text, windows, grains
