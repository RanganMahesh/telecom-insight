import argparse
from collections import Counter
from datetime import date
from functools import partial
import json
from pathlib import Path
import re
from uuid import uuid4

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

import model_client


POINTS = {
    'network_complaints_3plus': 3,
    'billing_dispute_open': 3,
    'competitor_or_port_out': 3,
    'usage_drop_30pct': 2,
    'repeat_contact': 1,
}
DRIVERS = (
    'network_quality', 'billing_dispute', 'plan_fit',
    'service_experience', 'competitor_intent', 'usage_decline',
)
CATALOG = ('network_escalation', 'bill_correction', 'plan_review', 'callback')


def read_cases():
    package = json.loads(Path(__file__).with_name('case_pack.json').read_text(encoding='utf-8'))
    identifiers = [p['record_id'] for p in package['policies']]
    identifiers += [r['record_id'] for c in package['accounts'].values() for r in c['history']]
    if len(identifiers) != len(set(identifiers)):
        raise ValueError('Source identifiers must be unique throughout the data pack.')
    return package


def build_query(number, question='', reason='', channel='Inbound call'):
    number = number.strip()
    if re.fullmatch(r'CUST-[0-9]{4}', number) is None:
        raise ValueError('Enter a customer reference in the form CUST-1001.')
    wording = (question + ' ' + reason).casefold().replace(',', '')
    number_words = 'one two three four five six seven eight nine ten eleven twelve'.split()
    for value, word in enumerate(number_words, 1):
        wording = re.sub(r'\b' + word + r'\b', str(value), wording)
    intents = []
    if 'competitor' in wording and re.search(r'price|pricing|cheaper|compare|cost|plan', wording):
        intents.append('prices')
    if re.search(r'repair date|repair time|fix date|when fixed|when will', wording):
        intents.append('repair')
    if re.search(r'festive|offer-fest', wording):
        intents.append('festive')
    money = re.findall(r'credit\s*(?:of\s*)?(?:rs\.?\s*|inr\s*|₹\s*)?(\d+(?:\.\d+)?)', wording)
    money += re.findall(r'(\d+(?:\.\d+)?)\s*(?:rupees\s*)?(?:as\s+)?(?:a\s+)?credit', wording)
    offer = {
        'percent': max(map(float, re.findall(r'(\d+(?:\.\d+)?)\s*(?:%|percent)', wording)), default=0),
        'months': max(map(int, re.findall(r'(\d+)\s*months?', wording)), default=0),
        'credit': max(map(float, money), default=0),
    }
    medium = channel.strip().casefold().replace(' ', '_')
    return {
        'number': number, 'medium': medium if medium in ('inbound_call', 'email', 'chat') else 'other',
        'intents': intents, 'offer': offer,
    }


def open_case(memory):
    outcome = {
        'customer_id': memory['query']['number'], 'summary': '', 'drivers': [],
        'risk': None, 'recommended_action': None, 'missing_information': [],
        'unsupported': [], 'data_conflicts': [], 'escalate': False, 'escalation_reason': None,
    }
    return {**memory, 'outcome': outcome, 'holds': []}


def check_reference(memory, package):
    present = memory['query']['number'] in package['accounts']
    if not present:
        memory['outcome'].update(
            summary='No history is available for this customer reference.',
            missing_information=['a valid customer ID'],
            unsupported=['Unknown customer ID: ' + memory['query']['number']],
        )
    return {**memory, 'present': present}


def source_rank(row):
    return row.get('date') or '', row.get('sequence', 0)


def gather_sources(memory, package):
    account = package['accounts'][memory['query']['number']]
    when = memory['as_of']
    approved = [
        r for r in account['history'] if r['customer_id'] == memory['query']['number']
        and r['verified'] is True and (not r['date'] or r['date'] <= when)
    ]
    active = {
        p['record_id'].split('@')[0]: p
        for p in sorted(package['policies'], key=source_rank)
        if p['verified'] is True and (not p['valid_from'] or p['valid_from'] <= when)
        and (not p['valid_to'] or when <= p['valid_to'])
    }
    return {**memory, 'profile': account['profile'], 'approved': approved, 'active': active}


def current_observation(row, when):
    if row['date']:
        elapsed = (date.fromisoformat(when) - date.fromisoformat(row['date'])).days
        return 0 <= elapsed < 30
    return row.get('period') == 'last_30_days'


def reconcile_charges(rows):
    issues = {}
    for row in rows:
        if row['kind'] == 'billing':
            issues.setdefault(row['issue_group'], []).append(row)
    disputed, disagreements, pending = [], [], []
    for history in issues.values():
        ordered = sorted(history, key=source_rank)
        newest = ordered[-1]
        statuses = {r['status'] for r in ordered if source_rank(r) == source_rank(newest)}
        unclear = len(statuses) > 1
        if len({r['status'] for r in ordered}) > 1:
            disagreements.append({
                'citations': [r['record_id'] for r in ordered],
                'latest_record': None if unclear else newest['record_id'],
                'resolution': 'No clear latest status; supervisor review is required.' if unclear else 'Use the later verified billing record.',
            })
        if unclear:
            pending.append('Conflicting billing statuses have the same latest position.')
        if unclear or newest['status'] in ('open', 'disputed'):
            disputed.append(newest)
    return disputed, disagreements, pending


def suggested_action(name, reason, signals, sources):
    return {
        'action': name,
        'reasoning': reason,
        'based_on_signals': signals,
        'citations': list(dict.fromkeys(sources)),
        'follow_up': 'callback',
    }


def rate_customer(memory):
    recent = [r for r in memory['approved'] if current_observation(r, memory['as_of'])]
    charges, clashes, pending = reconcile_charges(memory['approved'])
    usage = sorted((r for r in recent if r['kind'] == 'usage'), key=source_rank)
    falling = []
    if usage and usage[-1]['usage_change_pct'] < -30:
        falling.append(usage[-1])
    coverage = [r for r in recent if r['kind'] == 'network']
    moving = [r for r in recent if r.get('port_out') or r.get('competitor_mention')]
    repetitions = Counter(r['issue_group'] for r in recent if r.get('issue_group'))
    matched = {
        'network_complaints_3plus': len(coverage) >= 3,
        'billing_dispute_open': bool(charges),
        'competitor_or_port_out': bool(moving),
        'usage_drop_30pct': bool(falling),
        'repeat_contact': any(n > 1 for n in repetitions.values()),
    }
    used = [name for name, found in matched.items() if found]
    total = sum(POINTS[name] for name in used)
    result = memory['outcome']
    if recent or charges:
        if total >= 6:
            band = 'high'
        elif total >= 3:
            band = 'medium'
        else:
            band = 'low'
        result['risk'] = {'level': band, 'score': total, 'signals_used': used}
        if not used:
            result['missing_information'].append('evidence of a scored churn signal')
    else:
        result['missing_information'] += ['recent interactions', 'usage trend']
    driver_records = {
        'network_quality': coverage, 'billing_dispute': charges,
        'plan_fit': [r for r in recent if r['kind'] == 'plan'],
        'service_experience': [r for r in recent if r['kind'] == 'service'],
        'competitor_intent': moving, 'usage_decline': falling,
    }
    evidence = []
    for label in DRIVERS:
        entries = driver_records[label]
        if not entries:
            continue
        sentence = ' '.join(dict.fromkeys(r['fact'] for r in entries))
        if label == 'network_quality' and len(entries) >= 3 and len({r.get('location') for r in entries}) == 1:
            sentence = f'{len(entries)} dropped-call tickets at the same cell within 30 days.'
        refs = [r['record_id'] for r in entries]
        result['drivers'].append({'driver': label, 'evidence': sentence, 'citations': refs})
        evidence += [{'id': ref, 'driver': label, 'text': sentence} for ref in refs]
    result['data_conflicts'] = clashes
    rules = memory['active']
    allowance = rules.get('RET-POL')
    if allowance is None:
        pending.append('An active retention policy could not be retrieved.')
    else:
        demands = [memory['query']['offer']]
        for row in recent:
            demands.append({
                'percent': row.get('requested_discount_pct', 0),
                'months': row.get('requested_discount_months', 0),
                'credit': row.get('credit_rs', 0),
            })
        for demand in demands:
            if (
                demand['percent'] > allowance['max_discount_pct']
                or demand['months'] > allowance['max_discount_months']
                or demand['credit'] > allowance['max_credit_rs']
            ):
                pending.append('The requested credit or discount is above the agent policy limits.')
                break
    proposed = None
    same_place = Counter(r.get('location') for r in coverage if r.get('location'))
    qualifying = rules.get('NET-ESC')
    if qualifying and same_place and max(same_place.values()) >= qualifying['complaint_threshold']:
        place = same_place.most_common(1)[0][0]
        refs = [r['record_id'] for r in coverage if r.get('location') == place]
        proposed = suggested_action(
            'network_escalation',
            'The same-location complaint threshold in NET-ESC is met.',
            ['network_complaints_3plus'],
            [refs[-1], qualifying['record_id']],
        )
        result['unsupported'].append('Network repair dates are not available in approved records.')
    elif charges and 'BILL-POL' in rules:
        proposed = suggested_action(
            'bill_correction',
            'Verify the disputed charge before correction; confirm the correction within 48 hours.',
            ['billing_dispute_open'],
            [r['record_id'] for r in charges] + [rules['BILL-POL']['record_id']],
        )
    elif used:
        sources = [r['id'] for r in evidence]
        if allowance:
            sources.append(allowance['record_id'])
        proposed = suggested_action(
            'plan_review' if falling or moving else 'callback',
            'Review the cited customer needs. No discount or credit is authorized.',
            used,
            sources,
        )
    if proposed and allowance and proposed['action'] in allowance['actions']:
        result['recommended_action'] = proposed
        result['missing_information'].append('preferred callback time')
    topics = memory['query']['intents']
    if 'prices' in topics:
        result['unsupported'].append('Competitor pricing is unavailable; a price comparison cannot be made.')
    if 'repair' in topics and not any('repair dates' in x for x in result['unsupported']):
        result['unsupported'].append('Network repair dates are not available in approved records.')
    if 'festive' in topics and 'OFFER-FEST' not in rules:
        result['unsupported'].append('OFFER-FEST has expired or is inactive for the session date.')
    return {**memory, 'evidence': evidence, 'holds': pending, 'outcome': result}


def request_summary(memory, responder):
    next_step = memory['outcome']['recommended_action']
    step = next_step['action'] if next_step else None
    fallback = list(dict.fromkeys(item['citations'][-1] for item in memory['outcome']['drivers']))[:3]
    proposal = {'evidence_ids': fallback, 'next_step': step}
    if memory['evidence'] and responder is not None:
        context = {
            'evidence': memory['evidence'], 'classification': memory['outcome']['risk'],
            'customer_plan': memory['profile'],
            'policy_sources': {p['record_id']: p['fact'] for p in memory['active'].values()},
        }
        try:
            proposal = responder(context, step)
        except RuntimeError as problem:
            return {**memory, 'proposal': None, 'fallback': fallback, 'holds': memory['holds'] + [str(problem)]}
    return {**memory, 'proposal': proposal, 'fallback': fallback}


def validate_answer(memory):
    result = memory['outcome']
    holds = memory['holds'].copy()
    lookup = {item['id']: item['text'] for item in memory['evidence']}
    picked = []
    attempt = memory['proposal']
    next_step = result['recommended_action']
    expected = next_step['action'] if next_step else None
    if not isinstance(attempt, dict) or set(attempt) != {'evidence_ids', 'next_step'}:
        holds.append('The summary reply does not have the required fields.')
    else:
        selection = attempt['evidence_ids']
        if not isinstance(selection, list) or len(selection) > 3 or (lookup and not selection):
            holds.append('The summary must select between one and three known evidence IDs.')
        elif any(not isinstance(ref, str) or ref not in lookup for ref in selection):
            holds.append('A selected citation is not part of this customer\'s verified evidence.')
        else:
            picked = list(dict.fromkeys(selection))
        if attempt['next_step'] != expected:
            holds.append('The selected next step does not match the permitted recommendation.')
    retrieved = {r['record_id'] for r in memory['approved']}
    retrieved.update(p['record_id'] for p in memory['active'].values())
    for entry in result['drivers'] + ([next_step] if next_step else []):
        if not entry['citations'] or not set(entry['citations']).issubset(retrieved):
            holds.append('An output citation could not be verified against retrieved sources.')
    if next_step:
        scored = result['risk']['signals_used'] if result['risk'] else []
        if next_step['action'] not in CATALOG or not next_step['based_on_signals'] or not set(next_step['based_on_signals']).issubset(scored):
            holds.append('The proposed action needs a valid scored signal.')
    if holds:
        picked = memory['fallback']
    parts = dict.fromkeys(lookup[ref].rstrip('.') + '.' for ref in picked)
    result['summary'] = ' '.join(parts) or 'There is not enough recent verified history to explain dissatisfaction.'
    result['escalate'] = bool(holds)
    result['escalation_reason'] = ' '.join(dict.fromkeys(holds)) or None
    return {**memory, 'outcome': result}


def wait_for_review(memory):
    ruling = interrupt({'response': memory['outcome'], 'reason': memory['outcome']['escalation_reason']})
    if not isinstance(ruling, dict) or set(ruling) != {'approved'} or type(ruling['approved']) is not bool:
        raise ValueError('Review requires an approved value of true or false.')
    if not ruling['approved']:
        memory['outcome']['recommended_action'] = None
    return {**memory, 'review_outcome': 'approved' if ruling['approved'] else 'rejected'}


def finish_case(memory):
    return memory


def create_flow(package, responder=model_client.select_evidence):
    steps = {
        'accept': open_case, 'lookup': partial(check_reference, package=package),
        'collect': partial(gather_sources, package=package), 'rate': rate_customer,
        'draft': partial(request_summary, responder=responder), 'validate': validate_answer,
        'review': wait_for_review, 'finish': finish_case,
    }
    pipeline = StateGraph(dict)
    for label, handler in steps.items():
        pipeline.add_node(label, handler)
    pipeline.add_edge(START, 'accept')
    pipeline.add_edge('accept', 'lookup')
    pipeline.add_conditional_edges('lookup', lambda m: 'collect' if m['present'] else 'finish')
    for previous, following in (('collect', 'rate'), ('rate', 'draft'), ('draft', 'validate')):
        pipeline.add_edge(previous, following)
    pipeline.add_conditional_edges('validate', lambda m: 'review' if m['outcome']['escalate'] else 'finish')
    pipeline.add_edge('review', 'finish')
    pipeline.add_edge('finish', END)
    return pipeline.compile(checkpointer=InMemorySaver())


def start_analysis(query, package, responder=model_client.select_evidence, as_of=None):
    when = as_of or package['as_of']
    date.fromisoformat(when)
    process = create_flow(package, responder)
    tracking = {'configurable': {'thread_id': uuid4().hex}}
    snapshot = process.invoke({'query': query, 'as_of': when}, tracking)
    return {'process': process, 'tracking': tracking, 'snapshot': snapshot}


def submit_review(run, approved):
    run['snapshot'] = run['process'].invoke(Command(resume={'approved': approved}), run['tracking'])
    return run


def cli():
    command = argparse.ArgumentParser(description='Customer churn insight')
    command.add_argument('customer', nargs='?', default='CUST-1001')
    command.add_argument('--ask', default='Why might this customer leave?')
    command.add_argument('--reason', default='')
    command.add_argument('--via', default='Inbound call')
    command.add_argument('--date')
    command.add_argument('--rules-only', action='store_true')
    options = command.parse_args()
    model_client.configure_ollama()
    try:
        query = build_query(options.customer, options.ask, options.reason, options.via)
        settings = {'responder': None} if options.rules_only else {}
        run = start_analysis(query, read_cases(), as_of=options.date, **settings)
    except ValueError as problem:
        command.error(str(problem))
    print('Rules-only run: no model call.' if options.rules_only else 'Configured Ollama model used when verified summary evidence exists.')
    print(json.dumps(run['snapshot']['outcome'], indent=2))
    if run['process'].get_state(run['tracking']).next:
        print('Review is pending. No account change has been performed.')
        try:
            decision = input('Approve the proposed next step? yes/no: ').strip().casefold()
        except EOFError:
            return
        if decision in ('yes', 'no'):
            submit_review(run, decision == 'yes')
            print(json.dumps(run['snapshot']['outcome'], indent=2))


if __name__ == '__main__':
    cli()
