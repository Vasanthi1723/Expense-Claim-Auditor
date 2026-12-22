# Expense Claim Auditor

A web app that helps a finance team check expense receipts against company policy.
Built for Track 3 of the SIM AI Product Engineering Hackathon.

**Current state:** all screens are built. Receipts, corrections, decisions and policy changes are saved.

## How it works

1. Upload receipt photos or PDFs.
2. Gemini or Groq reads the details.
3. The user corrects anything that is wrong or missing.
4. Python rules check each line against the policy.
5. Finance approves, rejects or asks for information.
6. Export the month-end report.

The AI only reads receipts. Python code makes every policy check.

## Set up

You need Python 3.11 or later. In PowerShell, from this folder:

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
```

Create the file `.streamlit/secrets.toml` with your own Gemini API key:

```toml
GEMINI_API_KEY = "paste-your-key-here"
```

To use Groq instead of Gemini, or as a backup, add:

```toml
GROQ_API_KEY = "paste-your-key-here"
GROQ_MODEL = "qwen/qwen3.8-27b"
EXTRACTION_PROVIDER = "groq"
```

`EXTRACTION_PROVIDER` is the one tried first. If both keys are set, the other is the backup.

Git ignores this file. Never put the key in code, chat or GitHub.

## Run

```powershell
.venv\Scripts\python -m streamlit run app.py
```

## Test

```powershell
.venv\Scripts\python -m pytest
```

## Project files

| File | Purpose | Owner |
|---|---|---|
| `app.py` | Starts the app and its menu | Member 4 |
| `views/` | Upload, receipt, finance review, policy and report screens | Member 4 |
| `core/models.py` | Shared data structures | Everyone |
| `core/prompts.py`, `core/extractor.py`, `core/groq_reader.py` | AI instructions and calls | Member 1 |
| `core/rules.py`, `core/duplicates.py`, `core/text_tools.py` | Policy and duplicate checks | Member 2 |
| `core/database.py`, `core/reports.py` | Saving, loading and export | Member 3 |
| `data/default_policy.json` | Starting policy limits | Member 2 |
| `data/fake_receipts.json` | Made-up receipts with expected outcomes | Member 2 |
| `tests/` | Automatic checks for each part | Each owner |
| `sample_receipts/` | Local test receipts, ignored by Git | Member 1 |

## Data safety

Use only sample receipts. The hosted app has no login, so anyone with the link can open it.
The company GSTIN in the default policy is made up.
