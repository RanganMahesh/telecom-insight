from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

import model_client


SCREEN = Path(__file__).resolve().parents[1] / 'dashboard.py'


def fixed_selection(material, step):
    ids = []
    covered = set()
    for item in material['evidence']:
        if item['driver'] not in covered:
            ids.append(item['id'])
            covered.add(item['driver'])
    return {'evidence_ids': ids[:3], 'next_step': step}


def test_screen_keeps_the_four_inputs_and_reuses_its_result(monkeypatch):
    calls = []

    def reply(material, step):
        calls.append(material)
        return fixed_selection(material, step)

    monkeypatch.setattr(model_client, 'select_evidence', reply)
    view = AppTest.from_file(str(SCREEN), default_timeout=15).run()
    assert len(view.text_input) == 4
    assert not view.checkbox and not view.date_input and not view.selectbox
    view.button[0].click().run()
    assert not view.exception
    assert view.session_state['case_run']['snapshot']['outcome']['risk']['score'] == 6
    assert any('Network escalation' in item.value for item in view.success)
    view.run()
    assert len(calls) == 1
    view.text_input(key='customer_ref').set_value('CUST-9999')
    view.button[0].click().run()
    assert view.session_state['case_run']['snapshot']['outcome']['risk'] is None
    assert len(calls) == 1


@pytest.mark.parametrize('button,expected', [('accept_case', 'approved'), ('decline_case', 'rejected')])
def test_screen_can_complete_a_pending_review(monkeypatch, button, expected):
    monkeypatch.setattr(model_client, 'select_evidence', fixed_selection)
    view = AppTest.from_file(str(SCREEN), default_timeout=15).run()
    view.text_input(key='customer_ref').set_value('CUST-1004')
    view.button[0].click().run()
    assert view.button[0].disabled
    view.button(key=button).click().run()
    assert not view.exception
    snapshot = view.session_state['case_run']['snapshot']
    assert snapshot['review_outcome'] == expected
    assert not view.button[0].disabled
    if expected == 'rejected':
        assert snapshot['outcome']['recommended_action'] is None
