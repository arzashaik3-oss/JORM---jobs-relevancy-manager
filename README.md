# JORM — Jobs Relevancy Manager

JORM finds Product Manager, Program Manager, Technical Program Manager and Product Owner jobs in the countries you
choose. It checks how relevant each job is to your resume, tailors your resume for the good matches, and fills in and
submits the application forms for you in a real Chrome window.

**It only writes what you told it.** Every answer on a form comes from your resume or from your answers during setup.
When a form asks something it has no answer for, it does not guess: the job waits and you are asked once. Your answer
is then reused on later forms.

**It never solves CAPTCHAs.** Jobs that show a CAPTCHA or "verify you are human" page are filled in and then left open
for you to finish.

---

## Contents

1. [What you need](#what-you-need)
2. [Part A — Install (about 10 minutes)](#part-a--install-about-10-minutes)
3. [Part B — Keys and passwords (about 10 minutes)](#part-b--keys-and-passwords-about-10-minutes)
4. [Part C — Your details (about 15 minutes)](#part-c--your-details-about-15-minutes)
5. [Part D — First run](#part-d--first-run)
6. [Everyday use](#everyday-use)
7. [Changing your information later](#changing-your-information-later)
8. [Troubleshooting](#troubleshooting)
9. [Privacy and safety](#privacy-and-safety)

---

## What you need

- A **Windows, Mac or Linux** computer that can stay on while the agent runs (a run takes 2–4 hours).
- Your **resume as a PDF**. Several versions are fine (for example one for Product and one for Program roles).
- A **Gmail address** you use for job applications.
- A credit card for the **Anthropic API** (pay-as-you-go; a typical run costs a few US dollars).
- Optional: free keys from Adzuna or Reed for more job sources.

---

## Part A — Install (about 10 minutes)

### A1. Install Python

**Windows**

1. Go to https://www.python.org/downloads/ and click the yellow **Download Python 3.x** button.
2. Open the downloaded file.
3. On the first screen, **tick "Add python.exe to PATH"** at the bottom. This is important.
4. Click **Install Now** and wait until it says "Setup was successful".

**Mac**

1. Go to https://www.python.org/downloads/ and download the macOS installer.
2. Open it and click **Continue** until it finishes.
3. On a Mac, type `python3` wherever this guide says `python`.

**Check it worked.** Open a terminal (see A4 if you don't know how) and type:

```
python --version
```

You should see something like `Python 3.12.4`. Any version from 3.11 up is fine.

### A2. Install Google Chrome

If you don't have it already, install it from https://www.google.com/chrome/. The agent applies in Chrome windows.

### A3. Download JORM

1. On this page, click the green **Code** button, then **Download ZIP**.
2. Find the ZIP in your Downloads folder and unzip it (Windows: right-click → **Extract All**; Mac: double-click it).
3. Move the unzipped folder somewhere easy, for example `Documents\JORM` (Windows) or `Documents/JORM` (Mac).

Tip: **don't put it inside OneDrive, Dropbox or iCloud Drive.** Sync tools can lock files while the agent runs.

(If you know git: copy the address under the green **Code** button and run `git clone <that address>`.)

### A4. Open a terminal in the JORM folder

**Windows**

1. Open the JORM folder in File Explorer.
2. Click the address bar at the top (where the folder path is shown).
3. Type `cmd` and press **Enter**. A black window opens, already in the right folder.

**Mac**

1. Open **Terminal** (press Cmd+Space, type `Terminal`, press Enter).
2. Type `cd ` (with a space after it), drag the JORM folder from Finder into the Terminal window, and press **Enter**.

Every command below is typed into this window, one line at a time, followed by **Enter**.

### A5. Install the agent's parts

```
python -m pip install -r requirements.txt
python -m playwright install chromium
```

The first line downloads the Python packages (1–3 minutes). The second downloads a browser engine the agent uses to
make PDF resumes (about 1 minute). When both finish without a red "ERROR", you're done with Part A.

---

## Part B — Keys and passwords (about 10 minutes)

Keep a note open while you do this part. You will paste these values in Part C.

### B1. Anthropic API key (required)

The agent uses Claude to check job fit, tailor resumes and write cover letters.

1. Go to https://console.anthropic.com/ and sign up or sign in.
2. Click **Settings → Billing** and add some credit (start with US $10–20).
3. Click **API Keys → Create Key**. Give it a name like `jorm`.
4. Copy the key (it starts with `sk-ant-`). You can only see it once, so paste it into your note now.

### B2. Gmail app password (required)

Job sites often email a code when you sign in or submit. The agent reads those emails, so it needs to read your inbox.
It uses a special **app password**, never your real Gmail password.

1. Use the Gmail address you want employers to contact you on.
2. Turn on 2-Step Verification: https://myaccount.google.com/signinoptions/two-step-verification
3. Open https://myaccount.google.com/apppasswords
4. Type the name `jorm` and click **Create**.
5. Google shows a 16-letter password, like `abcd efgh ijkl mnop`. Copy it into your note (spaces don't matter).
6. Turn on IMAP in Gmail: open Gmail → gear icon → **See all settings** → **Forwarding and POP/IMAP** → **Enable IMAP** →
   **Save Changes**.

You can delete this app password any time; the agent then simply stops reading codes.

### B3. A password for job-site accounts (recommended)

Workday and some other career sites need an account for each company. Choose **one new password** that the agent
will use to create and sign in to those accounts. Don't reuse your email or bank password.

Use 12+ characters with upper and lower case letters, a number and a symbol (Workday asks for that).

### B4. Extra job sources (optional, you can skip this)

- Adzuna (free): https://developer.adzuna.com → register → copy the **App ID** and **App Key**.
- Reed, UK jobs (free): https://www.reed.co.uk/developers → copy the API key.

---

## Part C — Your details (about 15 minutes)

### C1. The three things you fill in

The JORM folder already contains them, empty and ready:

| In the JORM folder | What it is |
|---|---|
| `.env` | your keys and passwords (every key is listed, the values are empty) |
| `profile_private.yaml` | **the questions file**: every question job forms ask, with empty answers |
| `resumes/` | an empty folder for your resume PDF(s) |

You can fill them in two ways: with the setup wizard (C2, easiest), or by hand (C3). Either way, they stay on your
computer.

**Your resume:** copy your resume PDF(s) into the `resumes` folder now. Name each file by its type if you have
several, e.g. `Product_Manager.pdf`, `Program_Manager.pdf`. The agent uses **only** the facts in these files: it
picks, reorders and rewords them for each job, but never adds new ones.

### C2. Run the setup wizard

In the terminal (still in the JORM folder), type:

```
python -m jobagent.cli setup
```

The wizard asks you questions in four parts. Type your answer and press **Enter**. Press **Enter** on its own to skip a
question or keep what is already there. Keys and passwords don't show on screen as you type them; that's normal.

1. **Keys** — paste the values from Part B:
   - `ANTHROPIC_API_KEY` → your `sk-ant-...` key
   - `JOBAGENT_EMAIL` → your Gmail address
   - `JOBAGENT_IMAP_PASSWORD` → the 16-letter app password
   - `JOBAGENT_WORKDAY_PASSWORD` and `JOBAGENT_PASSWORD` → the password you chose in B3
   - The Adzuna / Reed keys if you have them; otherwise just press Enter
2. **About you**:
   - Name, email, phone (with country code, e.g. `+44 7700 900123`), LinkedIn link.
   - Where you live (`City, Country`), your country's 2-letter code (e.g. `GB`, `DE`, `IN`), nationality.
   - Whether you need visa sponsorship outside your home country, and the countries where you can already work.
   - Your jobs, newest first, exactly as on your resume (company, title, start `YYYY-MM`, end `YYYY-MM` or `present`).
   - Then the longer list of form questions: salary expectations per currency, notice period, education, GPA,
     languages, diversity questions (you can answer "Prefer not to say"), and so on. Skip anything you'd rather answer
     only when a form asks.
3. **Resume** — if your PDFs are already in the `resumes` folder, just press Enter. Otherwise type the path of the
   folder they're in (or drag that folder into the terminal window and press Enter); the wizard copies them in. Then it
   reads them.
4. **Check** — the wizard tests your Anthropic key and lists anything still missing.

The wizard writes your answers into `.env` and `profile_private.yaml`, and tells git never to upload them.

You can run `python -m jobagent.cli setup` again at any time to change an answer.

### C3. Or fill the files in by hand

1. Open `.env` in a text editor (Notepad / TextEdit). Paste each value right after its `=` sign, no quotes, e.g.
   `ANTHROPIC_API_KEY=sk-ant-...`. Save.
2. Open `profile_private.yaml`. Each line is one question, with the question explained after the `#`. Type your answer
   after the colon, e.g. `notice_period: "1 month"`. Leave `""` for anything you'd rather answer only when a form asks.
   Save.
3. Open `config.yaml` and fill in the `profile:` section near the bottom (name, email, phone, location, home country,
   nationality, jobs). Save.
4. With your PDFs in `resumes/`, type `python -m jobagent.cli init resumes/*.pdf`
5. If you downloaded with git, type `git update-index --skip-worktree .env profile_private.yaml` once, so git never
   picks up your answers. (The wizard does this for you; the ZIP download doesn't need it.)

### C4. Choose what to search for

Open `config.yaml` in the JORM folder with any text editor (Notepad on Windows, TextEdit on Mac). Change only these
lines at the top:

| Line | What to put there |
|---|---|
| `countries:` | the countries to search, as 2-letter codes, e.g. `[GB, DE, NL, IE]` |
| `limits:` → `country_priority:` | the same countries in the order you want them applied to; your home country first |
| `exclude_companies:` | companies never to apply to, e.g. your current employer: `["Acme Corp"]` |
| `search_queries:` | the job titles to search for, one per line |
| `limits:` → `workers:` | how many Chrome windows at once: 2–4 on a normal laptop, 8 on a powerful one |
| `mode:` | leave `dry-run` for now (see Part D) |

Save the file.

---

## Part D — First run

### D1. A practice run that submits nothing

With `mode: dry-run` in `config.yaml`, type:

```
python -m jobagent.cli go
```

(Windows shortcut: double-click `go.bat` in the JORM folder.)

The agent:

1. finds new jobs (this can take a while the first time),
2. checks each one against your resume,
3. tailors your resume for the good matches,
4. opens Chrome windows and fills in the forms, **without pressing Submit**,
5. prints a summary and a scorecard.

Leave it running. You can watch the windows but don't click in them. To stop at any time, click the terminal and press
**Ctrl+C**.

### D2. Check what it did

Open these files in the JORM folder:

- `queue/run_report.txt` — what happened to every job.
- `queue/<job>/` — one folder per job: the tailored resume, the answers it gave (`answers.json`) and screenshots.
- `queue/run_flags.txt` — answers worth a second look.

### D3. Answer the questions it couldn't answer

If a form asked something you never told it, the question is kept for you.

1. Type `python -m jobagent.cli answers`. This writes every waiting question to `queue/answers_needed.yaml`.
2. Open that file in a text editor. Each question looks like this:
   ```
   - key: notice period
     question: What is your notice period?
     type: text
     options: []
     answer: ''
   ```
3. Type your answer between the quotes after `answer:` (for a list, copy one of the `options` exactly), then save.
   Leave `answer: ''` empty for any you want to skip.
4. Type `python -m jobagent.cli answers --import`

The agent now knows those answers for every later form.

### D4. Go live

When the practice run looks right:

1. Open `config.yaml` and change `mode: dry-run` to `mode: live`. Save.
2. Run `python -m jobagent.cli go` (or double-click `go.bat`).

### D5. Finish the CAPTCHA jobs

Near the end of a live run, jobs that stopped at a CAPTCHA, a "verify you are human" page or a question only you can
answer open one at a time in a Chrome window, already filled in.

1. Solve the check or answer the question.
2. Press the site's **Submit** button.

Anything you type there is remembered for later forms. If you're not at the computer, the window gives up after a few
minutes and moves on; the job stays on your list for later.

Each run also adds a sheet to **`queue/captcha_jobs.xlsx`** listing those jobs: company, role, country, site, a
clickable link, the kind of check, and a status that updates after every run. Open them again any time with:

```
python -m jobagent.cli finish
```

### D6. Read the scorecard

Every run ends with a scorecard (also saved in `queue/scorecard.txt`):

| Benchmark | Target | What it means |
|---|---|---|
| Application rate | 85% or more | jobs submitted ÷ jobs that could be submitted |
| Error rate | under 10% | jobs the agent failed on |
| Incorrect answers | under 10% | sent applications with a wrong answer (from your own checks, below) |
| Reliability | 95% or more | jobs that ended with a clear, correctly recorded result |
| Decision accuracy | 95% or more | apply / skip decisions that were right (from your own checks, below) |
| Duplicates | 0 | the same job sent twice |

Closed postings, a company's own application limit, honest "no" answers to knockout questions and CAPTCHA jobs are
left out of the first two numbers. To record your own checks of answers or decisions, add lines to
`queue/bench/answer_audit.jsonl` and `queue/bench/decision_audit.jsonl` (the format is at the top of
`jobagent/scorecard.py`).

---

## Everyday use

| What you want | Type this |
|---|---|
| A full run: find jobs, apply, finish, report | `python -m jobagent.cli go` (Windows: double-click `go.bat`) |
| Only the jobs waiting for you (CAPTCHAs, questions) | `python -m jobagent.cli finish` |
| How many jobs are in each state | `python -m jobagent.cli status` |
| A summary of applications and replies | `python -m jobagent.cli report` |
| The scorecard of the last run | `python -m jobagent.cli scorecard` |
| Rewrite the CAPTCHA list for the last run | `python -m jobagent.cli captcha-list` |
| Which applications got interviews or rejections | `python -m jobagent.cli inbox-report` |
| Save your own login for one careers site | `python -m jobagent.cli account <site>` |
| Change your keys, answers or resume | `python -m jobagent.cli setup` |

**Run it every day (Windows).** Open **Task Scheduler** → **Create Basic Task** → name it `JORM` → **Daily** → pick a
time → **Start a program** → browse to `run_daily.bat` in the JORM folder → **Finish**. It does the same as `go`
without the CAPTCHA step and writes its log to `logs/daily.log`. Clear the waiting CAPTCHA jobs later with `finish`.

---

## Changing your information later

| What | Where |
|---|---|
| API keys, Gmail, passwords | run `setup` again, or edit `.env` (`.env.example` lists every key) |
| Name, contact, location, jobs, salary, education, diversity answers | run `setup` again, or edit `profile_private.yaml` (`profile_private.example.yaml` explains every line) |
| Resume | put the new PDFs in `resumes/`, then `python -m jobagent.cli init resumes/*.pdf` |
| Countries, job titles, excluded companies, number of windows | `config.yaml` |
| A password for one careers site | `.env`: add `JOBAGENT_PASSWORD_<SITE>=...` (e.g. `JOBAGENT_PASSWORD_AMAZON=...`), or run `account <site>` |

### Every `.env` key

| Key | Needed? | What it is |
|---|---|---|
| `ANTHROPIC_API_KEY` | yes | your Anthropic API key (`sk-ant-...`) |
| `JOBAGENT_EMAIL` | yes | the Gmail address you apply with |
| `JOBAGENT_IMAP_PASSWORD` | yes | that Gmail account's 16-letter app password |
| `JOBAGENT_WORKDAY_PASSWORD` | recommended | the password for the Workday accounts the agent creates |
| `JOBAGENT_PASSWORD` | recommended | the password for other careers-site accounts |
| `JOBAGENT_PASSWORD_<SITE>` | optional | the password for one site whose web address contains `<SITE>` |
| `JOBAGENT_MODEL` | optional | the Claude model to use (leave as it is) |
| `ADZUNA_APP_ID`, `ADZUNA_APP_KEY` | optional | Adzuna job search |
| `REED_API_KEY` | optional | Reed (UK) job search |
| `SERPAPI_KEY` | optional | Google Jobs via SerpApi (paid) |

---

## Troubleshooting

| You see | Do this |
|---|---|
| `'python' is not recognized` (Windows) | Python isn't on PATH. Run the Python installer again, choose **Modify**, and tick **Add Python to environment variables**. Close and reopen the terminal. |
| `command not found: python` (Mac) | Type `python3` instead of `python`. |
| `No module named jobagent` | The terminal isn't in the JORM folder. Repeat step A4. |
| `No module named ...` (another name) | Run `python -m pip install -r requirements.txt` again. |
| `Setup is not finished` | Run `python -m jobagent.cli setup` and fill in name, email, phone, location and home country, and give it your resume. |
| A banner saying "credit balance is too low" | Add credit at https://console.anthropic.com → Settings → Billing. |
| Sign-in codes never arrive / Gmail errors | Check IMAP is on (B2 step 6) and the app password in `.env` is right. Create a new app password if unsure. |
| A site keeps refusing your password | Run `python -m jobagent.cli account <site>` and type the right password (hidden as you type). |
| Chrome doesn't open | Make sure Google Chrome is installed, then run `python -m playwright install chromium` again. |
| The laptop gets slow or hot | Lower `workers:` in `config.yaml` to 2 or 3. |
| The run stopped when the laptop slept | Set your power settings so it doesn't sleep while plugged in, then run `go` again. It continues where it stopped. |
| You want to stop a run | Click the terminal and press **Ctrl+C**. Nothing is lost. |

---

## Privacy and safety

- Your keys, answers, resumes, the job database and site logins stay on your computer. `.env` and
  `profile_private.yaml` come blank with JORM; `setup` tells git never to pick up what you write in them, and
  `.gitignore` keeps your resumes, database and logins out. If you ever publish your own copy, run `git status` first
  and check none of them are listed.
- Your details go only to the job sites you apply to, and to the Anthropic API (the job text and facts from your
  resume, for the fit check, tailoring, cover letters and answers).
- Before every Submit, a final check reads all the answers on the form. If one would be untrue (for example, claiming
  a right to work you never stated), that job is held back and not sent.
- Work-authorisation questions are answered from your `needs_sponsorship` and `authorized_countries` answers.
- CAPTCHAs and "verify you are human" checks are never solved or bypassed by the agent.
- Use it responsibly: follow the terms of the sites you apply on, and only apply to jobs you would really take.

---

## For developers: tests

```
python -m pytest -q tests --ignore=tests/e2e_local.py --deselect tests/test_otp.py
```

The tests use a made-up applicant (`tests/persona.yaml`), never your own files.
