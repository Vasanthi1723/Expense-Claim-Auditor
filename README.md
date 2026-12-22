# Expense Claim Auditor

A web app that checks expense receipts against company policy and explains every problem.
Built for Track 3 of the SIM AI Product Engineering Hackathon.

AI reads the receipt. Python rules decide. A person in finance signs off.

## Features

- Reads JPG, PNG and PDF receipts, including bills in Hindi and Telugu
- Lets the user correct every detail, and asks when something is missing or unreadable
- Gives every line one outcome with a reason: Within policy, Over limit, Needs info,
  Possible duplicate or Not reimbursable
- Finds duplicate bills and applies daily caps across all saved claims
- Rejects alcohol, tobacco, fines and personal items, including well-known brand names
- Accepts small claims without a receipt, up to the policy limits
- Lets finance approve, reject or ask for information, with a note
- Lets finance change limits and add rules without touching code
- Shows claimed and approved totals, and exports a CSV report

## How it works

1. **Upload** a receipt, or enter a small claim that has no receipt.
2. **Check** what the AI read, and correct anything that is wrong.
3. **Audit:** Python checks the claim together with all the others.
4. **Review:** finance approves, rejects or asks for information.
5. **Export** the month-end report.

Each employee has one claim for each month. If a correction or policy change alters the result
of a decided claim, it goes back for review.

## Technology

| Part | Used for |
|---|---|
| Python and Streamlit | The app and its screens |
| Google Gemini or Groq | Reading receipts |
| Pydantic | Checking that data is valid |
| SQLite | Saving claims and the policy |
| Pandas | Tables and totals |
| pytest | Automatic tests |

## Set up

You need Python 3.11 or later. In PowerShell, from this folder:

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
```

Create the file `.streamlit/secrets.toml` with at least one API key:

```toml
GEMINI_API_KEY = "paste-your-key-here"

# Optional: Groq, as the main provider or as a backup
GROQ_API_KEY = "paste-your-key-here"
GROQ_MODEL = "qwen/qwen3.8-27b"

# Which one to try first: "gemini" or "groq"
EXTRACTION_PROVIDER = "gemini"
```

If both keys are set, the other provider is used when the first is unavailable.
Git ignores this file. Never put a key in code, chat or GitHub.

## Run

```powershell
.venv\Scripts\python -m streamlit run app.py
```

To test one receipt without the app:

```powershell
.venv\Scripts\python -m core.extractor sample_receipts/bill.jpg "Asha Rao" "Project visit"
```

## Test

```powershell
.venv\Scripts\python -m pytest
```

The tests use made-up AI answers, so they need no API key and cost nothing.

## Project files

| File | Purpose |
|---|---|
| `app.py` | Starts the app and its menu |
| `views/` | The screens |
| `core/models.py` | Shared data structures |
| `core/prompts.py` | Instructions for the AI |
| `core/extractor.py`, `core/groq_reader.py` | Read receipts and check the AI's answers |
| `core/rules.py`, `core/duplicates.py`, `core/text_tools.py` | Policy and duplicate checks |
| `core/database.py`, `core/reports.py` | Saving, loading and export |
| `data/default_policy.json` | Starting policy |
| `data/fake_receipts.json` | Made-up receipts with expected outcomes |
| `tests/` | Automatic tests |

## Known limits

- Telugu was misread by Groq in testing. Use Gemini first, and check names against the bill.
- Free API plans have low daily limits.
- Receipt photos are not stored, only the details read from them.
- The app has no login, so use only sample receipts on a public link.
- The company GSTIN in the starting policy is made up.

## Who built this

This is a solo project, completed independently by one person.

It was built with AI assistance. Claude Code, an AI coding assistant, wrote much of the code,
tests and documentation at the author's direction.
