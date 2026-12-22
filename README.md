# Expense Claim Auditor

A web app that checks expense receipts against company policy and explains every problem.
Built for Track 3 of the SIM AI Product Engineering Hackathon.

AI reads the receipt. Python rules check it. An accountant decides.

## Roles

| | Employee | Accountant |
|---|---|---|
| Account | Registers in the app, then waits for an accountant to activate it | Created only in the terminal |
| Claims | Submits, corrects and tracks their own | Sees everyone's, but cannot submit |
| Decisions | Replies when asked for information | Approves, rejects or asks for information |
| Policy, reports and CSV | No | Yes |
| Employee accounts | No | Activates and deactivates them |

Employees cannot see each other's claims, receipts or names.

## Features

- Reads JPG, PNG and PDF receipts, including bills in Hindi and Telugu
- Lets people correct every detail, and asks when something is missing or unreadable
- Gives every line one outcome with a reason: Within policy, Over limit, Needs info,
  Possible duplicate or Not reimbursable
- Finds bills claimed twice, even by different employees
- Applies daily and monthly limits to each account
- Rejects alcohol, tobacco, fines and personal items, including well-known brand names
- Accepts small claims without a receipt, up to the policy limits
- Warns before an incomplete claim is approved
- Keeps a history of every claim, with comments
- Lets accountants change limits and add rules without touching code
- Exports a CSV report

## How it works

1. **Submit:** an employee uploads a receipt, or enters a small claim without one.
2. **Check:** the employee corrects anything the AI read wrongly.
3. **Audit:** Python checks the claim together with all the others.
4. **Review:** an accountant approves, rejects or asks for information.
5. **Reply:** if asked, the employee corrects the claim and sends it back.
6. **Export:** an accountant downloads the month-end report.

A new receipt joins the employee's open claim for that month. If a policy change alters the
result of a decided claim, it goes back for review.

## Architecture

```text
app.py  ->  views/portal.py  ->  login, then the pages for the person's role
                 |
                 v
          core/access.py     every permission check
            |         |
            v         v
     core/rules.py   SQLite  claims, accounts, receipt files and history
```

- Every page gets its data through `core/access.py`, which reads the person's role from the
  database each time. For employees, the owner is part of the database search.
- Passwords are stored only as scrypt hashes. Five wrong tries lock an account for 15 minutes.
- If two people change a claim at the same time, the second is asked to reload.

## Technology

| Part | Used for |
|---|---|
| Python and Streamlit | The app and its screens |
| Google Gemini or Groq | Reading receipts |
| Pydantic | Checking that data is valid |
| SQLite | Saving accounts, claims, receipts and the policy |
| Pandas | Tables and totals |
| pytest | Automatic tests |

## Set up

You need Python 3.11 or later. Run these commands in PowerShell, from this folder.

**1. Install**

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
```

**2. Add an API key**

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

**3. Create the database**

It is kept outside the project folder, so that OneDrive does not sync it while it is in use.

```powershell
$db = "$env:LOCALAPPDATA\ExpenseClaimAuditor\claims.db"
.venv\Scripts\python manage_users.py --database $db set-up
```

If you have claims from the older version without accounts, use this instead. It makes an
upgraded copy and only reads the older file:

```powershell
.venv\Scripts\python manage_users.py --database $db set-up --copy-from data\claims.db
```

Older claims have no account, so only accountants can see them. An accountant links each one to
the right employee in **Review claims**.

**4. Create the first accountant**

The password is asked for separately and stays hidden.

```powershell
.venv\Scripts\python manage_users.py --database $db create-accountant meena "Meena Iyer"
```

## Run

```powershell
.venv\Scripts\python -m streamlit run app.py
```

Employees register on the first screen. An accountant then activates them in **Employees**.

To use another database, such as a test copy, set this first:

```powershell
$env:EXPENSE_DATABASE = "C:\path\to\test.db"
```

## Manage accounts

```powershell
.venv\Scripts\python manage_users.py --database $db list
.venv\Scripts\python manage_users.py --database $db reset-password asha
.venv\Scripts\python manage_users.py --database $db deactivate asha
.venv\Scripts\python manage_users.py --database $db activate asha
```

To test one receipt without the app:

```powershell
.venv\Scripts\python -m core.extractor sample_receipts/bill.jpg "Asha Rao" "Project visit"
```

## Test

```powershell
.venv\Scripts\python -m pytest
```

The tests use made-up AI answers and temporary databases, so they need no API key and cost nothing.

To try both roles with a pretend AI and a separate test database:

```powershell
.venv\Scripts\python -m streamlit run tests/portal_preview.py
```

## Project files

| File | Purpose |
|---|---|
| `app.py` | Starts the app |
| `manage_users.py` | Sets up the database and manages accounts |
| `views/portal.py`, `views/login.py` | Login, and the pages for each role |
| `views/employee_*.py`, `views/accountant_*.py` | The screens for each role |
| `core/access.py` | Permissions and claim ownership |
| `core/auth.py` | Accounts and passwords |
| `core/migrations.py`, `core/settings.py` | Database upgrade, backup and location |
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
- Each employee can have 10 receipts read by AI each day.
- Refreshing the browser signs you out.
- There is no password reset by email. Someone with access to the server uses `manage_users.py`.
- Use HTTPS if the app is opened from another computer, so passwords cannot be read on the way.
- Receipt files are stored in the database, so keep that file and its backups private.
- The company GSTIN in the starting policy is made up.

## Who built this

This is a solo project, completed independently by one person.

It was built with AI assistance. Claude Code, an AI coding assistant, wrote much of the code,
tests and documentation at the author's direction.
