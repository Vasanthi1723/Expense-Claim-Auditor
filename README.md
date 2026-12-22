# ClaimWise — Intelligent Expense Management

ClaimWise is a web app that reads expense receipts, checks every line against company policy,
and gives an accountant a clear explanation to decide on.

**AI reads the receipt. Python rules check it. An accountant decides.**

Built for Track 3 (Expense Claim Auditor) of the SIM AI Product Engineering Hackathon.

Repository: <https://github.com/Vasanthi1723/Expense-Claim-Auditor>

## Contents

- [Problem and solution](#problem-and-solution)
- [Features](#features)
- [How it works](#how-it-works)
- [How receipts are read](#how-receipts-are-read)
- [Policy checks](#policy-checks)
- [Technology](#technology)
- [Architecture](#architecture)
- [Set up on Windows](#set-up-on-windows)
- [Run the app](#run-the-app)
- [Manage accounts](#manage-accounts)
- [Tests](#tests)
- [Security](#security)
- [Known limits](#known-limits)

## Problem and solution

**The problem.** Checking expense claims by hand is slow and easy to get wrong. The checker has to
read each bill, remember the limit for that city and category, add up daily totals, notice a bill
that was claimed twice, and explain every refusal.

**The solution.** ClaimWise separates reading, checking and deciding:

| Step | Done by | Why |
|---|---|---|
| Reading the receipt | Gemini or Groq | Receipts come in many layouts and languages |
| Checking the policy | Python rules, without AI | The same details always give the same result, with a reason |
| Approving or rejecting | An accountant | A person stays responsible for the decision |

The AI never approves or rejects a claim. If a detail cannot be read, the app asks for it instead
of guessing.

## Features

### Employees

| Page | What it does |
|---|---|
| **Dashboard** | Shows totals, claims that need a reply, recent claims and recent activity |
| **Submit Expense** | Uploads a JPG, PNG or PDF receipt, or enters a small claim without one |
| **My Claims** | Searches and filters their own claims, and opens one to see its details |

In a claim, an employee can:

- see the receipt, what was read from it, and the result and reason for every line
- correct details or remove a receipt until the claim is approved or rejected
- read the accountant's comments and the claim's history
- reply to a request for information and send the claim back

### Accountants

| Page | What it does |
|---|---|
| **Dashboard** | Shows figures for all employees, the waiting queue, charts and recent submissions |
| **All Claims** | Searches and filters every claim by employee, claim ID, status and date |
| **Pending Review** | Lists only the claims that are waiting for a decision |
| **Employee Management** | Activates and deactivates employee accounts |
| **Policy** | Changes limits and adds stricter rules, without touching code |
| **Reports** | Shows totals and charts for a month, and downloads a CSV report |

When reviewing a claim, an accountant sees the receipt beside its details and audit results. They
can approve, reject or ask for information. Asking for information needs a comment, and the app
warns before an incomplete claim is approved.

### Roles

| | Employee | Accountant |
|---|---|---|
| Account | Registers in the app, then waits to be activated | Created only in the terminal |
| Claims | Submits, corrects and tracks their own | Sees everyone's, but cannot submit |
| Decisions | Replies when asked | Approves, rejects or asks for information |
| Policy, reports and employee accounts | No | Yes |

The pages adapt to phones, tablets and computers.

## How it works

1. **Submit:** an employee uploads a receipt. It is saved as soon as the AI has read it.
2. **Check:** the employee corrects anything the AI read wrongly.
3. **Audit:** Python checks the claim together with all the others.
4. **Review:** an accountant approves, rejects or asks for information.
5. **Reply:** if asked, the employee corrects the claim and sends it back.
6. **Export:** an accountant downloads the month-end report.

A new receipt joins the employee's open claim for that month. If a policy change alters the
result of a decided claim, it goes back for review.

## How receipts are read

`core/extractor.py` manages the reading, and `core/groq_reader.py` talks to Groq.

1. **Check the file.** It must be a JPG, PNG or PDF of up to 10 MB. Empty, damaged and blank
   pictures are refused. Sideways photos are turned upright, and hidden photo details such as
   location are removed from the copy sent to the AI.
2. **Ask the AI.** Both providers get the same instructions and must answer in a fixed JSON format.
   The instructions cover receipts in English, Hindi and Telugu.
   - **Gemini** receives the picture or PDF directly.
   - **Groq** receives pictures. PDF pages are turned into pictures first, up to 3 pages.
3. **Use the backup if needed.** Gemini is tried first, unless the settings say otherwise. If the
   first provider is unavailable or out of quota and the other has a key, the other one is tried.
4. **Check every value.** Python checks each answer. Anything invalid or uncertain is left empty
   and marked for a person to check. It is never replaced with a guess.
5. **Refuse unsuitable files.** The app asks for another file if this one is not a receipt, is too
   blurry, or contains more than one bill.
6. **Hand over to people and rules.** The Python rules run on what was read, and run again each
   time somebody corrects a detail.

Each employee can have 10 receipts read each day.

## Policy checks

`core/rules.py` gives every line one outcome and a reason:

| Outcome | Meaning |
|---|---|
| Within policy | It can be paid in full |
| Over limit | Part or all of it is above what the policy allows |
| Needs info | Something is missing, unclear or contradictory |
| Possible duplicate | The bill seems to have been claimed already, even by someone else |
| Not reimbursable | The policy never pays for it, such as alcohol, tobacco or fines |

The starting policy in `data/default_policy.json` covers:

- hotels, meals and client meals, local travel, laundry, and flight and train classes
- how soon to claim, and small claims without a receipt
- when the finance head must also approve

## Technology

| Technology | Used for |
|---|---|
| Python 3.11 | The whole app |
| Streamlit 1.54 | Screens, navigation and forms |
| Google Gemini (`google-genai`) | Reading receipts |
| Groq API (over HTTPS) | Reading receipts, as the main provider or the backup |
| SQLite | Accounts, claims, receipt files, history and the policy |
| Pydantic | Checking that data is valid |
| Pandas and Altair | Tables and charts |
| Pillow and pypdfium2 | Preparing pictures and PDF pages |
| pytest | Automatic tests |

Altair is installed together with Streamlit. The exact package versions are in `requirements.txt`.

## Architecture

```text
Browser
   |
app.py                    checks that the database is ready
   |
views/portal.py           sign-in, then the pages for the person's role
   |
   +--> core/extractor.py       reads a receipt with Gemini or Groq
   |
   +--> core/access.py          checks permissions for every request
            |
            +--> core/rules.py  checks the policy and duplicates, without AI
            |
            +--> SQLite         accounts, claims, receipt files and history
```

### Folder structure

```text
Expense-Claim-Auditor/
|-- app.py                     Starts the app
|-- manage_users.py            Sets up the database and manages accounts
|-- requirements.txt           Packages to install
|-- .streamlit/
|   `-- config.toml            Colours and fonts
|-- core/                      Logic, without any screens
|   |-- access.py              Permissions and claim ownership
|   |-- auth.py                Accounts and passwords
|   |-- database.py            Saving and loading claims
|   |-- migrations.py          Creating and upgrading the database
|   |-- settings.py            Which database to use
|   |-- extractor.py           Reading receipts and checking the answers
|   |-- groq_reader.py         Talking to Groq
|   |-- prompts.py             Instructions for the AI
|   |-- rules.py               Policy checks
|   |-- duplicates.py          Finding bills claimed twice
|   |-- reports.py             CSV report
|   |-- models.py              Shared data structures
|   `-- text_tools.py          Small text helpers
|-- views/                     Screens
|   |-- portal.py, login.py    Sign-in and navigation
|   |-- employee_*.py          Employee pages
|   |-- accountant_*.py        Accountant pages
|   |-- policy.py, reports.py  Policy and Reports content
|   |-- claim_parts.py         Parts of a claim that both roles use
|   |-- receipt.py             Checking and correcting a receipt
|   |-- charts.py, theme.py    Charts, styles and layout
|   |-- shared.py              Small helpers
|   `-- dashboard.py, upload.py, review.py
|                              Older single-user screens. The app now only uses
|                              a few helpers from them
|-- data/
|   |-- default_policy.json    Starting policy
|   `-- fake_receipts.json     Made-up receipts with expected outcomes
|-- sample_receipts/           For your own test receipts, which Git ignores
`-- tests/                     Automatic tests, and previews with a pretend AI
```

## Set up on Windows

You need [Python 3.11](https://www.python.org/downloads/) or later and
[Git](https://git-scm.com/downloads). The project was tested with Python 3.11.9.

Run every command in PowerShell. Keep the same window open, because step 4 uses `$db` from step 3.

### 1. Download and install

```powershell
git clone https://github.com/Vasanthi1723/Expense-Claim-Auditor.git
cd Expense-Claim-Auditor
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
```

### 2. Add an API key

Get a key from [Google AI Studio](https://aistudio.google.com/) or the
[Groq Console](https://console.groq.com/). One is enough. With both, the app has a backup.

Create the file `.streamlit\secrets.toml`:

```toml
GEMINI_API_KEY = "paste-your-key-here"
GROQ_API_KEY = "paste-your-key-here"
```

Replace the example text with your own key. A key left as the example counts as missing.

> Git ignores this file. Never put a real key in code, screenshots, chat or GitHub.

| Setting | Needed? | Meaning |
|---|---|---|
| `GEMINI_API_KEY` | One of the two keys | Key for Google Gemini |
| `GROQ_API_KEY` | One of the two keys | Key for Groq |
| `EXTRACTION_PROVIDER` | No | Which to try first: `gemini` or `groq` |
| `GEMINI_MODEL` | No | Another Gemini model. The default is `gemini-3.8-flash` |
| `GROQ_MODEL` | No | Another Groq model. The default is `qwen/qwen3.8-27b` |

These can also be environment variables with the same names. If both exist, the file is used.

One more setting works **only** as an environment variable:

| Setting | Needed? | Meaning |
|---|---|---|
| `EXPENSE_DATABASE` | No | Another database file, such as a test copy |

### 3. Create the database

It is kept outside the project folder, so that OneDrive does not sync it while it is in use.

```powershell
$db = "$env:LOCALAPPDATA\ExpenseClaimAuditor\claims.db"
.venv\Scripts\python manage_users.py --database $db set-up
```

<details>
<summary>Upgrading from the older version without accounts</summary>

Use this instead. It makes an upgraded copy, and only reads the older file:

```powershell
.venv\Scripts\python manage_users.py --database $db set-up --copy-from data\claims.db
```

Older claims have no account, so only accountants can see them. An accountant links each one to
the right employee in **All Claims**.

</details>

### 4. Create the first accountant

Replace the example username and name. The password is asked for separately and stays hidden. It
needs at least 15 characters.

```powershell
.venv\Scripts\python manage_users.py --database $db create-accountant meena "Meena Iyer"
```

## Run the app

```powershell
.venv\Scripts\python -m streamlit run app.py
```

It opens at <http://localhost:8501>. Press `Ctrl+C` in PowerShell to stop it.

1. An employee chooses **Create employee account** on the first screen.
2. An accountant signs in and activates them in **Employee Management**.
3. The employee signs in and opens **Submit Expense**.

To use another database that has already been set up, run this before starting the app:

```powershell
$env:EXPENSE_DATABASE = "C:\path\to\test.db"
```

### Try it without an API key

This preview uses a pretend AI and a separate test database:

```powershell
.venv\Scripts\python -m streamlit run tests/portal_preview.py
```

Open **Test tools** at the bottom of the page for the command that creates a test accountant.
Start that command with `.venv\Scripts\python` instead of `python`.

### Read one receipt without the app

This uses your API quota. Replace `bill.jpg` with your own file:

```powershell
.venv\Scripts\python -m core.extractor sample_receipts/bill.jpg "Asha Rao" "Project visit"
```

## Manage accounts

If you open a new PowerShell window, set `$db` again as in step 3.

```powershell
.venv\Scripts\python manage_users.py --database $db list
.venv\Scripts\python manage_users.py --database $db reset-password asha
.venv\Scripts\python manage_users.py --database $db deactivate asha
.venv\Scripts\python manage_users.py --database $db activate asha
```

## Tests

```powershell
.venv\Scripts\python -m pytest
```

**Latest result: 612 passed, 0 failed** (22 December 2026, Python 3.11.9, Windows 11).

| Area | Tests |
|---|---|
| Policy rules and duplicates | 185 |
| Reading receipts with Gemini and Groq | 136 |
| Permissions, accounts and sign-in | 111 |
| Screens for both roles, and the whole app | 122 |
| Database, upgrades and CSV report | 58 |

The tests use made-up AI answers and temporary databases. They need no API key, cost nothing, and
do not measure how accurately the AI reads real receipts.

## Security

- Every page gets its data through `core/access.py`, which reads the person's role from the
  database each time. Employees cannot open each other's claims or receipts.
- Accountants cannot be created in the app, only in the terminal.
- Passwords are stored only as scrypt hashes. Five wrong tries lock an account for 15 minutes.
- If two people change a claim at the same time, the second is asked to reload.
- Git ignores API keys, databases, receipt photos and PDFs.
- Receipt files are stored in the database, so keep that file and its backups private.
- Use HTTPS if the app is opened from another computer, so passwords cannot be read on the way.

## Known limits

- Receipts are sent to Google or Groq to be read. Use made-up receipts when trying the app.
- The AI can make mistakes, so check every detail against the bill. In testing, Groq misread Telugu.
- Free API plans have low daily limits.
- Refreshing the browser signs you out.
- There is no password reset by email. Someone with access to the server uses `manage_users.py`.
- The PDF preview shows the first 3 pages. The download has them all.
- The sign-in page still shows the earlier name, Expense Claim Auditor, beside the ClaimWise logo.
- The company and GSTIN in the starting policy are made up.

## Who built this

This is a solo project, completed independently by one person.

It was built with AI assistance. Claude Code, an AI coding assistant, wrote much of the code,
tests and documentation at the author's direction.
