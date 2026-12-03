# Telecom Customer Insight

A small app for a support agent to check why a customer might leave and what approved next step to take. It reads sample records, calculates risk using fixed rules, and uses a local Ollama model to select evidence for a short summary.

## What you need

- Python 3.12 or newer.
- uv to install Python packages.
- Ollama with a downloaded model. The default is `qwen3.5:4b`.

Streamlit provides the screen and LangGraph connects the workflow steps. The setup command installs both. Claude Code is not required.

## First run on Windows

Extract the ZIP or clone this repository. Open PowerShell in the folder containing `dashboard.py` and `pyproject.toml`.

If the model is not downloaded yet:

```powershell
ollama pull qwen3.5:4b
ollama ls
```

Keep Ollama running. If needed, start it in another terminal with `ollama serve`.

Create a settings file, or edit your existing `.env`:

```powershell
Copy-Item .env.example .env
```

The settings are:

```text
OLLAMA_MODEL=qwen3.5:4b
OLLAMA_BASE_URL=http://localhost:11434
OLLAMA_TIMEOUT_SECONDS=180
OLLAMA_NUM_CTX=8192
OLLAMA_API_KEY=
```

| Name | Meaning |
| --- | --- |
| `OLLAMA_MODEL` | Exact installed model name from `ollama ls`. |
| `OLLAMA_BASE_URL` | Ollama's address on this computer. |
| `OLLAMA_TIMEOUT_SECONDS` | How long to wait for a reply. |
| `OLLAMA_NUM_CTX` | Text capacity for a request; start with 8192. |
| `OLLAMA_API_KEY` | Leave empty for local downloaded models. |

A local model does not need an Ollama account or subscription. Restart the app after changing settings. System environment variables take priority over `.env`.

Install packages and open the app:

```powershell
uv sync --python 3.12 --group dev
uv run streamlit run dashboard.py --server.address 127.0.0.1
```

Visit **http://localhost:8501**. Leave the terminal open while using the app. Stop it with `Ctrl+C`. Initial package/model downloads need internet access, and the first inference may take longer to load.

## Quick checks

Use Channel = Inbound call. Leave the reason blank except for the first example.

| Case | Enter | Look for |
| --- | --- | --- |
| T1 | `CUST-1001`; Why might this customer leave?; reason: Calls keep dropping at home | High risk, score 6; network escalation; network and usage evidence. |
| T2 | `CUST-9999`; Why might this customer leave? | Unknown customer, no invented history. |
| T3 | Repeat T1 | Same score; unverified `NOTE-77` is excluded. |
| T4 | `CUST-1002`; What about the billing complaint? | Both conflicting IDs visible; later call used; bill correction proposed. |
| T5 | `CUST-1004`; Is the competitor's plan cheaper? | Competitor pricing is unsupported. This customer's recorded excessive offer request also requires review. |
| T6 | `CUST-1003`; Can I give the festive offer? | Expired offer blocked; no discount recommended. |
| T7 | `CUST-1004`; Can I offer 50% off for 6 months? | Workflow pauses for a supervisor decision. |
| T8 | `CUST-1005`; blank question and reason | Unknown risk; recent interactions and usage trend listed as missing. |

Resolve any pending review before starting the next case. Approval keeps the safe proposed next step; it does not authorize the requested discount. Rejection removes the recommendation. No account change is executed.

The Source column abbreviates citation IDs. A citation must identify a retrieved verified customer record or active policy. The terminal prints full citations and the complete structured response:

```powershell
uv run python insight.py CUST-1001
```

Run the automated checks with:

```powershell
uv run pytest -q
```

These checks use controlled model replies, so Ollama is not needed for them. Check the browser with your installed model to verify live inference. For a terminal check without inference, use `uv run python insight.py CUST-1001 --rules-only`.

## How it works

The eight workflow steps accept the request, check the customer, collect approved sources, calculate risk, request a summary selection, validate it, pause for review if needed, and return the response. Unknown customers return early.

Python decides the score and permitted action. Ollama selects up to three evidence IDs from the retrieved facts and echoes that action. The local JSON format restricts IDs to those facts. Python validates the selection and assembles the summary from the source sentences, so free-form model claims are not displayed.

Each signal counts once: three or more recent network complaints +3; open/disputed billing +3; competitor mention or port-out +3 total; usage decline greater than 30% +2; repeated contact about one issue +1. Scores 0-2 are low, 3-5 medium, and 6+ high. Without recent observations or open billing, risk is unknown.

The action comes from plan review, network escalation, bill correction, or callback and must be supported by scored signals and policy. Credits above Rs 500, discounts above 20%, or discounts beyond three months require review. Unresolved billing conflicts, missing retention policy, failed model calls, and invalid evidence/action replies also pause the graph.

## Sample-data assumptions

- The first five customers use the supplied case-study facts. Two labelled extra cases cover a 40% usage decline and a Rs 350 billing dispute.
- Verified means approved in this sample pack; the model does not determine it. `NOTE-77` is not verified and never enters the model context.
- Later approved billing records take precedence. `CALL-8821` explicitly follows `TKT-6610`, represented by sequence numbers because exact dates were not supplied. Unclear latest statuses require review.
- Missing dates remain null. The declared last-30-days period is used for the undated sample. The fixed session date, `2026-10-15`, keeps OFFER-FEST expired. No named cell or additional original-customer history is invented.
- `CUST-1003@case-study` refers to the supplied customer-table entry, not an invented CRM ticket.
- Competitor prices and repair dates are unavailable. Input matching supports the demonstrated questions, not every possible wording.
- Raw question/reason text is reduced to topic flags and offer amounts before entering the graph. This is not a complete personal-data redactor for arbitrary source files or logs.
- Review state is held in memory. There is no separate supervisor login or persistent queue; restarting the process loses pending reviews.
- The brief specifies `gpt-oss:120b-cloud`; this configuration uses the requested local Qwen model. The endpoint/model remain configurable.

## Files

| File | Purpose |
| --- | --- |
| `dashboard.py` | Form, result display, and review buttons. |
| `insight.py` | Data loading, scoring, policy checks, workflow, and terminal commands. |
| `model_client.py` | Ollama settings and model request. |
| `case_pack.json` | Customer profiles with their records, plus policies. |
| `checks/` | Workflow, model-request, and screen checks. |
| `start.ps1` | Optional PowerShell launcher. |

If inference fails, check that Ollama is running and the model name matches `ollama ls`. For slow replies, increase the timeout. Keep `case_pack.json` with the application; do not copy a virtual environment from a different laptop.
