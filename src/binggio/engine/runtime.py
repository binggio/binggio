# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Ashish Kumar
"""Binggio v16: the only interpretation path for Ask Binggio.

Errors never return None. There is no fallback to Classic, legacy_session,
conversation_v3, or a second NL parser. Existing approved read-only source
readers remain execution adapters, not competing interpreters.
"""
from __future__ import annotations
import logging
import re
from binggio.engine import core

log = logging.getLogger('binggio.unified')

# v17.1: only genuine references to an earlier result. "above 8,000,000",
# "their latest assessment" and "previous assessment" are NOT references.
REFERENCE = re.compile(r'\b(?:these|those|them|of the above|the above (?:list|results?|answer|rows|ones|loans|customers|accounts|complaints|items)'
                       r'|previous (?:results?|answer|list|query)|earlier (?:results?|answer|list|query)|last (?:results?|answer|list|query)'
                       r'|that set|this set|this cohort|same (?:ones|set|list|group))\b', re.I)


class PipelineFailure(ValueError):
    def __init__(self, stage, code, message, hints=None, suggestions=None):
        self.stage, self.code = stage, code
        # 0.3.0: rewordings of the question that the rules can answer, for the person to pick from
        self.suggestions = list(suggestions or [])
        # 0.3.0: words of the question nothing approved explains; a person can teach what they mean
        import re as _re
        m = _re.search(r'not sure what ((?:"[^"]+",? ?)+) means? here', message)
        self.unknown_words = [w for w in _re.findall(r'"([^"]+)"', m.group(1)) if _re.fullmatch(r"[A-Za-z][A-Za-z'-]*", w)
                              and not w.isupper()] if m else []
        # v17: answerability hints - what is missing (for example an unapproved
        # column whose values match the question). Shown to the user; never
        # used to change the decision and never sent to the model.
        self.hints = list(hints or [])
        super().__init__(message)


def _hints(project, universe, question):
    try:
        return core.answerability_hints(project, universe, question)
    except Exception:
        log.exception('Answerability hints failed (non-fatal)')
        return []


def planner_mode():
    """BINGGIO_PLANNER: auto (default: Binggio's own rules first, a model only when they are not sure),
    rules (never a model), model (always the model, as before 0.3.0)."""
    import os
    m=os.environ.get('BINGGIO_PLANNER','auto').strip().lower()
    return m if m in ('auto','rules','model') else 'auto'


def _model_name():
    try:
        from binggio import llm
        st=llm.state();return '%s, %s'%(st.get('provider_name') or 'model',st.get('model') or '')
    except Exception:
        return 'model'


def _counted_rows(project,universe,plan,prior):
    """0.3.0: the rows an answer of counts or totals was worked out from ("customers by segment": those customers),
    kept as the conversation's cohort when there are at most 200 and the table has one key, so "these customers"
    can follow. None otherwise."""
    ent=plan['entity']
    keys=[f for f in universe.by_table.get(ent,[]) if str(universe.fields[f].get('role','')).upper() in ('PRIMARY_KEY','PRIMARY_KEY_CANDIDATE')]
    if len(keys)!=1:return None
    rows_plan=dict(plan,select=[keys[0]],aggregate=[],group_by=[],sort=[],limit=core.MAX_RESULT)
    for k in ('periods','having'):rows_plan.pop(k,None)
    try:
        rows_plan=core.validate(rows_plan,universe,prior if plan.get('cohort') else None)
        _,cohort=core.execute(project,universe,rows_plan,prior)
    except Exception:
        return None
    return cohort


def _plan_by_rules(project,universe,question,uses_reference,prior=None):
    """(plan, None) when Binggio's rules can plan the question, else (None, why not); no model is called."""
    if planner_mode()=='model':
        return None,'the rules are switched off (BINGGIO_PLANNER=model)'
    from binggio.engine import planner
    asked=question
    if uses_reference:
        # 0.3.0: "how many of these customers have an active loan": the question without "of these", limited to
        # the rows of the earlier answer (its verified cohort), and only when it is about those same rows
        if prior is None:
            return None,'"these" needs an earlier answer whose rows are known'
        question=re.sub(r'\s+',' ',re.sub(r'\b(?:of|among|from)\s+(?:these|those|them)\b|\b(?:these|those)\b','',question,flags=re.I)).strip()
        if REFERENCE.search(question):
            return None,'a follow-up about an earlier answer in these words needs a model'
    try:
        core.question_guard(question,universe,allow=('aggregate_filter','relative_time','ratio'))   # undefined business terms are refused the same way
    except Exception as e:
        return None,str(e).rstrip('.')
    res=planner.plan(question,universe,project=project)
    _plan_by_rules.vocabulary=res.get('vocabulary') or []
    _plan_by_rules.row_name_choices=res.get('row_name_choices') or {}
    _plan_by_rules.main_dates=res.get('main_dates') or []
    _plan_by_rules.respelled=res.get('respelled') or []
    if res['status']!='plan':
        _plan_by_rules.suggestions=[{'question':s['question'],'change':s['change']} for s in res.get('suggestions') or []]
        return None,res['reason']
    if uses_reference:
        ctid=universe.fields[prior['source_field']]['table_id'] if prior.get('source_field') in universe.fields else None
        if ctid is None or res['plan']['entity']!=ctid:
            return None,'"these" are %s from the earlier answer, but the question is about %s' % (
                prior.get('entity','rows'),universe.tables.get(res['plan']['entity'],{}).get('table',res['plan']['entity']))
        res['plan']=dict(res['plan'],cohort='active')
    try:
        plan=core.validate(res['plan'],universe,prior if uses_reference else None)
        domains=core.observed_status_domains(project,universe)
        for fid,vals in (res.get('verified_literals') or {}).items():
            domains[fid]=sorted(set(domains.get(fid) or [])|{str(v) for v in vals})
        plan=core.validate_status_literals(plan,universe,domains)
    except core.Blocked as e:
        return None,'its plan did not pass the checks ('+str(e)+')'
    return plan,None


def execute_question(project, session_id, question, referenced_turn_id=None, canonical_plan=None, verified_literals=None):
    """Canonical plan -> governed execution -> optional verified cohort.

    The reference is loaded only for genuine follow-ups. No implicit use of a
    previous cohort for a fresh standalone question. All failures are explicit.
    """
    from binggio.context.context import approved_context
    from binggio.engine import sessions as store

    uses_reference=bool(REFERENCE.search(question)) or bool(referenced_turn_id)
    prior=None
    if uses_reference:
        try:prior=store.current_cohort(project,session_id,referenced_turn_id)
        except store.SessionConflict as e:raise PipelineFailure('context','COHORT_NOT_AVAILABLE',str(e)) from e
        if prior is None:
            raise PipelineFailure('context','COHORT_NOT_AVAILABLE',
               'This question refers to previous results, but no complete verified cohort is saved in this conversation. Start a new conversation with the first query.')
        if prior.get('cohort_kind') not in ('phase7_approved','approved_entity'):
            raise PipelineFailure('context','COHORT_NOT_GOVERNED',
               'The previous result came from an older Classic-only path and cannot be reused as an approved cross-source cohort. Rerun the first question in a fresh v16 conversation.')
    try:
        ctx=approved_context(project)
        universe=core.Universe(ctx)
    except (core.Blocked, KeyError, ValueError) as e:
        if 'no tables or fields' in str(e):
            raise PipelineFailure('registry','NOTHING_APPROVED',
                'Nothing is approved yet, so there is nothing to answer from. Add a source, run profile and '
                'discover, then approve column roles and relationships (binggio review).') from e
        raise PipelineFailure('registry','REGISTRY_INVALID',str(e)) from e
    if canonical_plan is not None:
        try:
            plan=core.validate(canonical_plan,universe,prior)
            domains=core.observed_status_domains(project,universe)
            # 0.2.0: a value clicked on a chart, checked by binggio.viz to occur exactly in that
            # column of the table's copy, counts as an observed literal like a short code list
            for fid,vals in (verified_literals or {}).items():
                domains[fid]=sorted(set(domains.get(fid) or [])|{str(v) for v in vals})
            plan=core.validate_status_literals(plan,universe,domains)
        except core.Blocked as e:raise PipelineFailure('validation','PLAN_REJECTED',str(e)) from e
    else:
        _plan_by_rules.suggestions=[];_plan_by_rules.vocabulary=[];_plan_by_rules.row_name_choices={};_plan_by_rules.main_dates=[];_plan_by_rules.respelled=[]
        plan,why=_plan_by_rules(project,universe,question,uses_reference,prior)
        planned_by='rules'
    if canonical_plan is None and plan is None:
        if not core._llm_enabled() or planner_mode()=='rules':
            from binggio import llm
            if planner_mode()=='rules':
                raise PipelineFailure('interpretation','NOT_SURE',
                    'Binggio did not answer, rather than guess: '+why+'. Rephrase it, or allow a model (BINGGIO_PLANNER=auto).',
                    _hints(project,universe,question),_plan_by_rules.suggestions)
            raise PipelineFailure('interpretation','MODEL_NOT_CONFIGURED',
                'Binggio did not answer, rather than guess: '+why+'. Rephrase it more simply, or set up a model for '
                'questions the rules cannot plan ('+(llm.problem() or 'no model is set up')+'; any provider works: see Settings, or binggio --help).',
                _hints(project,universe,question),_plan_by_rules.suggestions)
        planned_by='model'
        unsupported_class=getattr(core,'UnsupportedClass',())
        rules_why,rules_sug=why,list(_plan_by_rules.suggestions or [])
        def both(code,msg,hints=None):
            # 0.3.0: the rules were tried first, then the model; when neither answers, the person sees why for both,
            # and the rewordings the rules can answer stay on offer
            return PipelineFailure('interpretation',code,
                'Binggio did not answer, rather than guess. Its own rules: %s. The model (%s): %s'
                % (rules_why,_model_name(),str(msg).rstrip('.')+'.'),hints,rules_sug)
        try:plan=core.interpret(question,universe,prior,project=project)
        except core.InvalidCanonicalPlan as e:
            # A malformed plan is a technical failure: no semantic hints.
            raise both('INVALID_CANONICAL_PLAN',e) from e
        except core.Unrecognized as e:
            raise both('MODEL_UNAVAILABLE',e) from e
        except unsupported_class as e:
            raise both('UNSUPPORTED_QUESTION_CLASS',e) from e
        except core.Blocked as e:
            raise both('UNSUPPORTED_OR_AMBIGUOUS',e,_hints(project,universe,question)) from e
    # Explicit core.validate enforces that a follow-up actually consumes its
    # referenced cohort. Without this, the model could silently drop "these".
    if uses_reference and plan.get('cohort')!='active':
        raise PipelineFailure('validation','CONTEXT_NOT_APPLIED',
            'Canonical plan omitted the explicitly referenced cohort. No query was executed.')
    if not uses_reference and plan.get('cohort')=='active':
        raise PipelineFailure('validation','UNREQUESTED_CONTEXT',
            'Canonical plan attempted to use an earlier cohort for a standalone question. No query was executed.')
    try:
        answer,cohort=core.execute(project,universe,plan,prior)
        # 0.3.0: "the year with the most concerts" when two years tie: every tied row is shown, not one picked
        if plan.get('limit')==1 and plan.get('sort') and answer.get('rows'):
            key=plan['sort'][0]['field']
            if key in (answer.get('columns') or []):
                wide,wide_cohort=core.execute(project,universe,dict(plan,limit=50),prior)
                k=wide['columns'].index(key)
                tied=[r for r in wide['rows'] if r[k]==wide['rows'][0][k]]
                if len(tied)>1:
                    answer,cohort=wide,wide_cohort
                    answer['rows']=tied;answer['row_count']=len(tied)
                    answer.setdefault('provenance',{})['ties']='%d rows share the top value, so all are shown'%len(tied)
        if cohort is None and not plan.get('having') and answer.get('rows') is not None and \
                (plan.get('aggregate') or (not plan.get('sort') and plan.get('limit',core.MAX_RESULT)>=core.MAX_RESULT)):
            cohort=_counted_rows(project,universe,plan,prior)
    except core.Blocked as e:
        raise PipelineFailure('execution','EXECUTION_REJECTED',str(e),None,
                              list(_plan_by_rules.suggestions or []) if canonical_plan is None and planned_by=='model' else None) from e
    answer.setdefault('provenance',{})['query_pipeline']='v16_canonical_only'
    answer['pipeline']={'version':'v16','engine':getattr(core,'ENGINE_VERSION','v17.2'),'stage':'completed','interpreter':'canonical_only',
                        'source':'approved_registry','fallback_used':False,
                        'planned_by':'given plan' if canonical_plan is not None else planned_by}
    answer['provenance']['planned_by']=answer['pipeline']['planned_by']
    # 0.3.0: taught words the question used, so the answer says how each word was read and on whose say-so
    import re as _re
    used=[]
    team=dict(((getattr(universe,'glossary',None) or {}).get('words')) or {});team.update(getattr(universe,'words',None) or {})
    for w,t in team.items():
        if _re.search(r'(?<![a-z])'+_re.escape(w)+r'(?![a-z])',question.lower()):
            target=universe.fields[t['field']]['name'] if 'field' in t else universe.tables[t['table']].get('table')
            used.append({'word':w,'means':target,'approval':t['id'],'source':('glossary "%s"'%t['glossary']) if t.get('glossary') else 'a taught word'})
    if used:answer['provenance']['taught_words']=used
    if answer['pipeline']['planned_by']=='rules' and getattr(_plan_by_rules,'vocabulary',None):
        # built-in business words the rules read ("borrowers" as customer), shown so nothing is read silently
        answer['provenance']['builtin_words']=list(_plan_by_rules.vocabulary)
    if answer['pipeline']['planned_by']=='rules' and getattr(_plan_by_rules,'row_name_choices',None):
        # rows shown by their key because several columns could be their name: a person can say which
        answer['provenance']['row_name_choices']=dict(_plan_by_rules.row_name_choices)
    if answer['pipeline']['planned_by']=='rules' and getattr(_plan_by_rules,'main_dates',None):
        # the question named no date: the table's main date, as a person approved it, is said
        answer['provenance']['main_dates']=list(_plan_by_rules.main_dates)
    if answer['pipeline']['planned_by']=='rules' and getattr(_plan_by_rules,'respelled',None):
        answer['provenance']['respelled']=list(_plan_by_rules.respelled)   # "segement" read as segment
    return answer,plan,cohort
