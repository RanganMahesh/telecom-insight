import streamlit as st

import insight
import model_client


def show_findings(run):
    snapshot = run['snapshot']
    result = snapshot['outcome']
    waiting = bool(run['process'].get_state(run['tracking']).next)
    assessment = result['risk']
    st.caption('Churn risk')
    if assessment is None:
        st.info('Unknown: more information is needed')
    else:
        label = f"**{assessment['level'].title()} | score {assessment['score']}**"
        if assessment['level'] == 'high':
            st.error(label)
        elif assessment['level'] == 'medium':
            st.warning(label)
        else:
            st.success(label)
    st.caption('Recommended action')
    recommendation = result['recommended_action']
    if recommendation:
        label = recommendation['action'].replace('_', ' ').capitalize()
        detail = recommendation['reasoning']
        if recommendation['action'] == 'network_escalation':
            detail = 'NET-ESC threshold met. Arrange a follow-up callback.'
        st.success(f'**{label}**  \n{detail}')
    else:
        st.info('No action recommended')
    st.caption('Drivers')
    if result['drivers']:
        display = []
        for item in result['drivers']:
            refs = item['citations']
            short = refs[0].split('@')[0]
            if len(refs) > 1:
                short += f' (+{len(refs) - 1})'
            explanation = item['evidence']
            if item['driver'] == 'network_quality' and 'same cell within 30 days' in explanation:
                explanation = f'{len(refs)} drops at the same cell'
            elif item['driver'] == 'usage_decline':
                explanation = explanation.replace('Data usage down', 'Usage down').replace(' month on month', '')
            display.append({'Driver': item['driver'].replace('_', ' ').capitalize(), 'Evidence': explanation, 'Source': short})
        st.table(display, hide_index=True)
    else:
        st.caption('No verified dissatisfaction drivers')
    if assessment:
        names = {
            'network_complaints_3plus': 'network', 'billing_dispute_open': 'billing',
            'competitor_or_port_out': 'competitor intent', 'usage_drop_30pct': 'usage',
            'repeat_contact': 'repeat contact',
        }
        arithmetic = [f'{names[key]} +{insight.POINTS[key]}' for key in assessment['signals_used']]
        st.caption('Score: ' + ('; '.join(arithmetic) if arithmetic else '0'))
    for mismatch in result['data_conflicts']:
        st.warning('Conflicting records: ' + ', '.join(mismatch['citations']) + '. ' + mismatch['resolution'])
    if result['missing_information']:
        st.warning('Missing: ' + '; '.join(result['missing_information']))
    if result['unsupported']:
        st.info('Not supported: ' + ' '.join(result['unsupported']))
    if waiting:
        st.warning('Supervisor review required: ' + result['escalation_reason'])
        yes, no = st.columns(2)
        accepted = yes.button('Approve next step', key='accept_case')
        declined = no.button('Reject next step', key='decline_case')
        if accepted or declined:
            st.session_state['case_run'] = insight.submit_review(run, accepted)
            st.rerun()
    elif snapshot.get('review_outcome'):
        st.write('Supervisor review: ' + snapshot['review_outcome'])
    else:
        st.markdown(':green[●] Supervisor review: not needed')


def launch_screen():
    st.set_page_config(page_title='Telecom Customer Insight', layout='wide')
    model_client.configure_ollama()
    package = insight.read_cases()
    st.markdown('''
<style>
.block-container {max-width: 1080px; padding-top: 1.8rem;}
[data-testid="stVerticalBlock"] {gap: 0.65rem;}
[data-testid="stMarkdownContainer"] p, [data-testid="stTextInput"] input {font-size: 14px;}
[data-testid="stMarkdownContainer"] p {margin-bottom: 0 !important;}
[data-testid="stCaptionContainer"] {margin-bottom: 0 !important;}
[data-testid="stCaptionContainer"] p {font-size: 12px;}
hr {margin: 0.3rem 0 !important;}
[data-testid="stAlert"] {padding: 0.55rem 0.7rem; border-radius: 6px;}
[data-testid="stFormSubmitButton"] button {min-width: 125px; border-color: #168b8a;}
[data-testid="stTable"] td, [data-testid="stTable"] th {font-size: 13px; padding: 0.4rem;}
</style>
''', unsafe_allow_html=True)
    current = st.session_state.get('case_run')
    locked = bool(current and current['process'].get_state(current['tracking']).next)
    with st.container(border=True):
        st.markdown('**Telecom Customer Churn Insight**')
        st.divider()
        entry, findings = st.columns([1, 1.25], gap='large')
        with entry:
            with st.form('request_form', border=False):
                number = st.text_input('Customer ID', value='CUST-1001', key='customer_ref')
                question = st.text_input('Agent question', value='Why might this customer leave?')
                medium = st.text_input('Channel', value='Inbound call')
                reason = st.text_input("Customer's stated reason", value='Calls keep dropping at home')
                clicked = st.form_submit_button('Analyse', disabled=locked)
            if clicked:
                st.session_state['case_run'] = None
                try:
                    query = insight.build_query(number, question, reason, medium)
                    with st.spinner('Checking customer records...'):
                        st.session_state['case_run'] = insight.start_analysis(query, package, responder=model_client.select_evidence)
                    st.rerun()
                except (ValueError, RuntimeError) as problem:
                    st.error(str(problem))
        with findings:
            current = st.session_state.get('case_run')
            if current:
                show_findings(current)
            else:
                st.caption('Enter the customer details and select Analyse.')


launch_screen()
