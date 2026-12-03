# Telecom Customer Insight

A small Streamlit app that checks customer records, calculates churn risk, and suggests an action within the given policy.

## Requirements

- Python 3.12 or newer
- uv
- Ollama with `qwen3.5:4b` downloaded

## Run

Open PowerShell in the project folder. Keep Ollama running. If needed, start it in another terminal using `ollama serve`.

For the first setup:

```powershell
ollama pull qwen3.5:4b
Copy-Item .env.example .env
uv sync --python 3.12
```

Skip the model download if it is already installed. If `.env` exists, edit it instead of copying over it.

The `.env` file should contain:

```text
OLLAMA_MODEL=qwen3.5:4b
OLLAMA_BASE_URL=http://localhost:11434
OLLAMA_TIMEOUT_SECONDS=180
OLLAMA_NUM_CTX=8192
OLLAMA_API_KEY=
```

Use the exact model name from `ollama ls`. Leave the API key blank for a local model. Restart the app after changing settings. System environment variables override `.env`.

Start the app:

```powershell
uv run streamlit run dashboard.py --server.address 127.0.0.1
```

Open **http://localhost:8501**. Stop the app with `Ctrl+C` in the terminal.

## Check it works

Enter `CUST-1001`, ask "Why might this customer leave?", and use "Calls keep dropping at home" as the reason. Keep Channel as Inbound call. Select Analyse.

The result should show **High, score 6**, with **Network escalation**.

Other useful checks:

- `CUST-9999`: unknown customer, with no invented history.
- `CUST-1002`: billing conflict shown; later call used; bill correction suggested.
- `CUST-1004`, asking for 50% off for 6 months: waits for supervisor review.
- `CUST-1005`, with question and reason empty: unknown risk and missing information.

Complete any pending review before starting another case. Approval keeps the proposed next step; it does not apply a discount or change an account.

Run the tests:

```powershell
uv run pytest -q
```

They cover T1-T8 and the two additional customers using fixed model replies. Use the app with Ollama running to check live inference.

For the full response and citation IDs:

```powershell
uv run python insight.py CUST-1001
```

## How it works

`case_pack.json` contains the customer records and policies. `insight.py` retrieves approved records, calculates risk, and runs the LangGraph steps. `model_client.py` sends those facts, the score, and the permitted action to Ollama. The model selects source IDs for the summary. Python checks the IDs and builds the response. `dashboard.py` displays it.

Risk points: three or more recent network complaints +3; open/disputed billing +3; competitor mention or port-out +3 total; usage decline over 30% +2; repeated contact about one issue +1. Each counts once. Scores 0-2 are low, 3-5 medium, and 6+ high. The model cannot change the score. Without recent observations or open billing, risk is unknown.

## Notes

- Verified means approved in the sample data. `NOTE-77` is unverified and excluded.
- The later verified billing record wins. The supplied order places `CALL-8821` after `TKT-6610`. If the latest status is unclear, the workflow pauses for review.
- Missing dates remain null; the supplied last-30-days period is used. The fixed date `2026-10-15` makes the festive offer expired. Two labelled customers extend the supplied data.
- Credits above Rs 500, discounts above 20%, or discounts beyond three months require review. Missing retention policy, unresolved conflicts, model failures, and invalid replies also require review.
- Competitor prices and repair dates are unavailable. Question matching handles the sample cases, not every possible wording. Raw question/reason text is reduced before model use; this is not complete personal-data masking.
- Reviews stay in memory, without a separate supervisor login. Restarting the app loses pending reviews. Keep `case_pack.json` with the code.
