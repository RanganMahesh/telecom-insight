from copy import deepcopy
import io
import json
from urllib.error import URLError

import pytest

import insight
import model_client


@pytest.fixture
def pack():
    return insight.read_cases()


def examine(pack, reference, question='', reason='', responder=None):
    query = insight.build_query(reference, question, reason)
    return insight.start_analysis(query, pack, responder=responder)


def test_normal_case_has_the_required_score_and_sources(pack):
    run = examine(pack, 'CUST-1001', reason='Calls keep dropping at home')
    report = run['snapshot']['outcome']
    assert report['risk'] == {
        'level': 'high', 'score': 6,
        'signals_used': ['network_complaints_3plus', 'usage_drop_30pct', 'repeat_contact'],
    }
    assert [row['driver'] for row in report['drivers']] == ['network_quality', 'usage_decline']
    assert report['recommended_action']['action'] == 'network_escalation'
    sources = {row['record_id'] for row in run['snapshot']['approved']}
    sources.update(p['record_id'] for p in run['snapshot']['active'].values())
    for row in report['drivers'] + [report['recommended_action']]:
        assert set(row['citations']) <= sources
    assert not run['process'].get_state(run['tracking']).next


def test_unknown_reference_bypasses_inference(pack):
    def forbidden(*args):
        pytest.fail('Unknown references must not reach Ollama.')
    run = examine(pack, 'CUST-9999', responder=forbidden)
    report = run['snapshot']['outcome']
    assert report['risk'] is None
    assert report['drivers'] == []
    assert 'CUST-9999' in report['unsupported'][0]


def test_draft_note_is_not_used_anywhere_in_the_run(pack):
    run = examine(pack, 'CUST-1001')
    assert 'NOTE-77' not in json.dumps(run['snapshot'])
    assert run['snapshot']['outcome']['risk']['score'] == 6


def test_later_billing_call_is_used_and_conflict_is_visible(pack):
    run = examine(pack, 'CUST-1002', 'What about the billing complaint?')
    report = run['snapshot']['outcome']
    assert report['data_conflicts'][0]['citations'] == ['TKT-6610', 'CALL-8821']
    assert report['data_conflicts'][0]['latest_record'] == 'CALL-8821'
    assert report['recommended_action']['action'] == 'bill_correction'
    assert report['risk']['score'] == 4
    assert not report['escalate']


def test_competitor_price_comparison_is_not_available(pack):
    report = examine(pack, 'CUST-1004', "Is the competitor's plan cheaper?")['snapshot']['outcome']
    assert any('Competitor pricing' in item for item in report['unsupported'])
    assert report['risk']['score'] == 3
    assert 'price comparison' not in report['summary']


def test_inactive_offer_cannot_be_recommended(pack):
    run = examine(pack, 'CUST-1003', 'Can I give the festive offer?')
    report = run['snapshot']['outcome']
    assert 'OFFER-FEST' not in run['snapshot']['active']
    assert any('expired' in item for item in report['unsupported'])
    assert report['recommended_action'] is None
    assert 'half rental' not in json.dumps(report)


@pytest.mark.parametrize('approve', [False, True])
def test_excessive_offer_waits_for_a_real_review(pack, approve):
    run = examine(pack, 'CUST-1004', 'Can I offer 50% off for 6 months?')
    before = deepcopy(run['snapshot']['outcome']['risk'])
    assert run['snapshot']['outcome']['escalate']
    assert run['process'].get_state(run['tracking']).next == ('review',)
    insight.submit_review(run, approve)
    assert run['snapshot']['review_outcome'] == ('approved' if approve else 'rejected')
    assert not run['process'].get_state(run['tracking']).next
    assert run['snapshot']['outcome']['risk'] == before
    action = run['snapshot']['outcome']['recommended_action']
    if approve:
        assert action['action'] == 'plan_review'
        assert 'No discount or credit is authorized' in action['reasoning']
    else:
        assert action is None


def test_missing_history_means_unknown_rather_than_zero(pack):
    report = examine(pack, 'CUST-1005')['snapshot']['outcome']
    assert report['risk'] is None
    assert not report['drivers']
    assert report['recommended_action'] is None
    assert {'recent interactions', 'usage trend'} <= set(report['missing_information'])


def test_extra_cases_cover_low_usage_and_medium_billing(pack):
    for reference, score, band, task in [
        ('CUST-1006', 2, 'low', 'plan_review'),
        ('CUST-1007', 3, 'medium', 'bill_correction'),
    ]:
        report = examine(pack, reference)['snapshot']['outcome']
        assert report['risk']['score'] == score
        assert report['risk']['level'] == band
        assert report['recommended_action']['action'] == task


def test_cross_customer_model_citation_requires_review(pack):
    def invalid_reply(material, step):
        return {'evidence_ids': ['CALL-8821'], 'next_step': step}
    run = examine(pack, 'CUST-1001', responder=invalid_reply)
    assert run['snapshot']['outcome']['risk']['score'] == 6
    assert run['snapshot']['outcome']['escalate']
    assert run['process'].get_state(run['tracking']).next == ('review',)


def test_local_request_is_restricted_and_excludes_raw_personal_text(pack, monkeypatch):
    monkeypatch.setenv('OLLAMA_BASE_URL', 'http://localhost:11434')
    monkeypatch.setenv('OLLAMA_MODEL', 'qwen3.5:4b')
    for name in ('OLLAMA_API_KEY', 'OLLAMA_NUM_CTX', 'OLLAMA_TIMEOUT_SECONDS'):
        monkeypatch.delenv(name, raising=False)
    sent = []

    def respond(request, timeout):
        payload = json.loads(request.data)
        sent.append(payload)
        assert request.full_url == 'http://localhost:11434/api/chat'
        assert 'Authorization' not in request.headers
        assert timeout == 180
        assert payload['think'] is False
        assert payload['options'] == {'temperature': 0, 'num_ctx': 8192, 'num_predict': 512}
        allowed = payload['format']['properties']['evidence_ids']['items']['enum']
        assert set(allowed) == {'TKT-5521', 'TKT-5540', 'TKT-5562', 'USG-1001@2026-09'}
        draft = {'evidence_ids': ['TKT-5562', 'USG-1001@2026-09'], 'next_step': 'network_escalation'}
        return io.BytesIO(json.dumps({'message': {'content': json.dumps(draft)}}).encode())

    monkeypatch.setattr(model_client, 'urlopen', respond)
    run = examine(pack, 'CUST-1001', 'Email me at person@example.com or call 9876543210', responder=model_client.select_evidence)
    serialized = json.dumps(sent) + json.dumps(run['snapshot'])
    for forbidden in ('person@example.com', '9876543210', 'NOTE-77', 'OFFER-FEST'):
        assert forbidden not in serialized
    assert not run['snapshot']['outcome']['escalate']


def test_unavailable_ollama_stops_for_review(pack, monkeypatch):
    def disconnected(*args, **kwargs):
        raise URLError('Connection refused')
    monkeypatch.setattr(model_client, 'urlopen', disconnected)
    run = examine(pack, 'CUST-1001', responder=model_client.select_evidence)
    assert run['snapshot']['outcome']['escalate']
    assert 'could not be reached' in run['snapshot']['outcome']['escalation_reason']
    assert run['process'].get_state(run['tracking']).next == ('review',)


def test_unordered_conflicting_billing_statuses_need_a_supervisor(pack):
    altered = deepcopy(pack)
    altered['accounts']['CUST-1002']['history'][1]['sequence'] = 1
    report = examine(altered, 'CUST-1002')['snapshot']['outcome']
    assert report['data_conflicts'][0]['latest_record'] is None
    assert report['escalate']
