# job-apply

Find, evaluate, tailor and track job applications at Indian companies, with a local dashboard
and Claude Code.

- **Find:** two steps, both driven by the `target_roles`, `experience_years` and `locations` in your
  profile.
  - **Find companies** checks about 11,500 company job boards on Greenhouse, Lever and Ashby (the
    list in `portals/registry.json`) and keeps the companies with jobs for your roles in
    `data/companies.json`. It takes several minutes, runs on its own when your roles or locations
    change and once a week (with `DAILY_SCAN_AT` set), and has its own button.
  - **Scan now** checks today's openings at those companies plus the starting list in
    `portals/india.yml`, then reads how many years of experience each job asks for. It also searches
    five free remote-job boards (Himalayas, Jobicy, We Work Remotely, Remote OK, Remotive) and keeps
    the remote jobs open to people in India (the board lists India, Asia / APAC or worldwide) that
    match your roles. They show as "remote, via <board>" and link to the board's page, where you apply.

  A job matches when its title names one of your roles (the role's words in order, at most one
  extra word between them, or "Engineer, Machine Learning" style). If your roles are AI/ML, other
  AI/ML titles (Data Scientist, SDE - AI…) also show, labelled adjacent and hidden on the Jobs page
  until you switch them on. Add `- Anywhere` to `locations` to search every country.

  Each listing shows once: postings with the same company and title count as one job, ignoring a
  place at the end of the title ("Software Engineer - Aarhus, Denmark", "... - Bangalore, India"), case
  and emoji. Of the copies, the scan keeps the one in your tracker, else the one in India, else a remote
  one, else the newest. A tracked copy that isn't the kept one still shows, marked not in latest scan.
- **LinkedIn alerts:** paste a LinkedIn job-alert email on the Jobs page (or drop `.eml` files in
  `data/linkedin-alerts/`) to add its jobs. Only the email is read; LinkedIn isn't contacted.
- **Evaluate:** grades a job A–F against your CV, using Claude Code in the background.
- **Tailor:** builds a one-page resume for the job with your own resume tailor (a separate repo
  with `tailor.py --json`).
- **Prepare:** after each scan, every job at your level gets a tailored resume and an answer for
  every field of its application form: profile values by rule, job-specific questions drafted by AI
  from your CV, and questions only you can answer left blank and flagged.
- **Apply:** two buttons per prepared job.
  - **Submit** (after you confirm): Chrome opens **on your machine**, fills everything, attaches the
    resume and presses the site's Submit button. It only presses it when no required field is empty
    and no CAPTCHA is showing; a CAPTCHA, an error or no confirmation page leaves the window for you.
    It's disabled until every answer is filled and every AI draft approved.
  - **Open filled form**: the same window, but you press the site's Submit button yourself.

  Either way, the confirmation page marks the job Applied.
- **Automatic apply:** tick jobs on the Jobs page (each has a 0–100 match score; every job also gets an
  AI grade from Claude Opus 5.5 through your signed-in `claude` CLI: a job you open at once, the rest
  once a day, best match first, until Claude's usage limit stops it for the day) and press **Apply to N jobs**. Each job gets its tailored
  resume and answers, then a hidden browser fills the form and presses Submit, with nothing on screen.
  You follow it on the Apply page. It comes back to you only for what software must not do for you:
  an email code the site sends to "confirm you're a human" (type it on the Apply page and the waiting
  form finishes), a CAPTCHA, a question only you can answer, or an "are you a human / an AI?" question.
  A job counts as applied only when the site's confirmation page shows.
- **Track:** a status board from "to apply" to "offer".

Nothing is submitted without your click: the Submit button for one job, Apply for the jobs you ticked,
the site's own button, or telling Claude Code to, job by job (see `modes/apply.md`). CAPTCHAs are never
solved or worked around, email codes are never read from your inbox, and the hidden browser isn't
disguised to get past bot checks.

## Screens

| Screen | What it does |
|---|---|
| Overview | Matches, jobs that fit your experience, a funnel, and what needs your attention |
| Jobs | Filterable table (match, experience, grade, status, company, posted, remote), best match first, with an experience badge (fits / stretch / too senior). Tick jobs and press Apply to N jobs. Click a job for its description, match details and AI grade, evaluation, resume preview and actions. Import LinkedIn alert is here |
| Pipeline | Drag-and-drop board of tracked jobs by status |
| Apply | The automatic apply run (progress, a box for each email code, Stop), then prepared applications: check or edit any answer, approve AI drafts, then Submit (it presses the site's button for you) or Open filled form (you press it) |
| Profile | The answers application forms ask for (notice period, CTC, LinkedIn…) |
| Settings | Checks that Node, the tailor and Claude Code are set up |

## Setup

Requires Python 3.11+, Node 18+, Google Chrome (reading and filling forms), an OpenAI-compatible
AI key (drafting answers; your tailor's `.env` is reused if this repo has none), and, for grades,
Claude Code.

```bash
git clone https://github.com/Mitovoid-AI/job-apply && cd job-apply
pip install -r requirements.txt
npm --prefix frontend install
npm --prefix frontend run build

cp config/profile.example.yml config/profile.yml   # then fill it in
cp .env.example .env                              # set TAILOR_DIR to your resume tailor repo
```

Also create `cv.md` (your CV in Markdown). Evaluate compares jobs against it.

For **Evaluate**, Claude Code must be signed in on the command line: run `claude` once in a
terminal and use `/login`.

## Run

```bash
python -m backend          # or double-click start-dashboard.cmd
```

It prints a link like `http://127.0.0.1:8765/#token=…` and opens it in your default browser, or in
`DASHBOARD_BROWSER` if set (for a Chromium-based browser that wraps Brave or Chrome, also set
`DASHBOARD_BROWSER_PROFILE` to its profile folder so the link opens in the running window; for Gamblium,
point it at `app\gamblium.exe`, which is started as `launch --auto-dark` like its own shortcuts). Double-click `dashboard.pyw`
to run it without a console window (logs go to `data/dashboard.log`). To scan every morning, set
`DAILY_SCAN_AT=09:00` in `.env`; the scan runs while the dashboard is running. When the company list
is missing, a week old or out of date with your profile, that morning run is Find companies instead
(it ends with a scan).

On a new install, save your roles on the Profile page: that starts Find companies. From the
command line: `node scripts/scan.mjs --discover`, then `npm run scan`.

Frontend development: run the backend, then `npm --prefix frontend run dev` and open the Vite
URL with the same `#token=…`.

## Using it with Claude Code

Open Claude Code in this folder. `CLAUDE.md` routes requests to the modes in `modes/`:

- `scan` / `/scan` — find jobs (same as the dashboard's Scan button)
- `/evaluate <url>` — full A–F report in `reports/`
- `/pdf <job>` — tailored resume through the resume-tailor skill
- `/apply <jobs>` — read the forms, build resumes, save a batch to `data/apply/`, show the review table
- `submit 1, 3 from batch <name>` — submits only those jobs, after re-checking anything you changed
  on the dashboard
- `/tracker` — update statuses

### Bulk apply (command line)

```
python -m backend.bulk run data/bulk/targets-<date>.json --windows 0 --keep-going
```

Prepares every job in a target list you froze beforehand: a tailored resume per job
(`data/resumes/<job id>.pdf`, built from the cached job description) and every form answer, saved to
the `bulk-<date>` batch on the Apply page, where you check each one and press Submit. Jobs of one
company are prepared one after another because the tailor names its output after the company.
`--windows N` (N > 0) also submits in N Chrome windows, under the same rules as the Submit button.
Questions only you can answer are never guessed: those jobs show "needs you". `--guess` answers them
from your profile instead (marked "made up from your profile" on the Apply page); it never fills in ID
numbers, your birth date, file uploads or are-you-human questions. With Groq's free tier (8,000 tokens a
minute) expect a few minutes per job; `--keep-going` waits out daily limits and continues.
`python -m backend.bulk status <targets.json>` prints the tally.

Groq's free tier also caps `qwen/qwen3.8-27b` at 1,000 output tokens a minute, too little for a resume
rewrite. `openai/gpt-oss-120b` works with `--workers 1` and an explicit output cap: set `LLM_MODEL`,
`LLM_EXTRA_BODY='{"reasoning_effort":"low","max_completion_tokens":3000}'` (form answers) and
`TAILOR_LLM_EXTRA_BODY='{"reasoning_effort":"low","max_completion_tokens":5800}'` (the tailor, which needs
room for the model's reasoning) in the shell before the command.

`--claude` sends every LLM call (tailor, answers, guesses) through your signed-in `claude` CLI instead,
with no API key and no Groq limits; `BULK_CLAUDE_MODEL=claude-opus-5-5` in the shell picks Opus
(default Haiku 5.5). With `--keep-going` it waits 30 minutes after Claude's usage limit and continues.

## Data and privacy

Everything stays in local files; there is no database:

| File | What |
|---|---|
| `config/profile.yml` | your answers, target roles, salary |
| `cv.md` | your CV |
| `data/pipeline.json` | tracked jobs |
| `data/scan_results.json`, `data/jd/` | latest scan and cached job descriptions |
| `data/remote_boards.json` | the remote job boards' descriptions and per-board result from the last scan |
| `data/companies.json`, `data/registry_dead.json` | your company list from Find companies; boards that answered 404 (skipped for 30 days) |
| `data/linkedin_jobs.json`, `data/linkedin-alerts/` | jobs imported from LinkedIn alerts (kept 30 days); the folder for alert `.eml` files |
| `data/apply/*.json` | apply batches |
| `reports/` | evaluation reports |

All of these are gitignored. The dashboard only listens on `127.0.0.1`, rejects requests whose
`Host` isn't localhost, and needs the token in `data/.dashboard-token` for every API call.

## Limits

- Remote job boards: jobs from them can't be auto-prepared or sent by automatic apply; open the
  board's page to apply. "Open to India" is the board's own location field, so a job can still turn out
  to want another country; Remote OK jobs with no location are kept and labelled "location not
  stated". Himalayas is searched without an API key, sharing one public allowance, so a scan may stop
  it early ("HTTP 429", listed with the unreachable boards) and keep the jobs found so far. Remotive is
  asked at most every 6 hours, as its terms request.
- The Jobs page's Remote filter puts a company-board remote job under "Remote, India or anywhere" when
  its location names India, APAC / Asia or worldwide, or no place at all. A plain "Remote" can still
  mean remote within the company's own country.
- Only Greenhouse, Lever and Ashby boards (plus the remote job boards above) are searched. Companies on Workday (blocked by a bot
  check from most machines), Darwinbox, Keka, Zoho Recruit, TurboHire or their own sites aren't.
  A measurement of Keka, Zoho Recruit and TurboHire tenants for 238 Indian companies found 12
  AI/ML jobs in all, so they aren't added yet. `portals/india-unverified.yml` keeps the
  career-ops-india companies whose boards didn't respond.
- `portals/registry.json` is a snapshot; refresh it with `node scripts/update-registry.mjs`.
- The experience badge reads the first required "N years" in the description (time frames like
  "over the next 2 years", degrees and company history are skipped; "preferred" years cap the badge
  at stretch). It's a quick filter, not a grade.
- LinkedIn alert jobs can't be auto-prepared, evaluated or turned into a resume automatically,
  because their pages aren't read. The alert parser was tested on hand-written samples, not on a
  real alert.
- Application forms with a CAPTCHA or a login stop and hand over to you. There is no CAPTCHA
  workaround, by design.
- Form filling is tested on Greenhouse, Lever and Ashby forms. Searchable dropdowns (school, city)
  are matched by closest name; anything that doesn't fill is listed so you fill it in the window.
  Ashby's yes/no button questions aren't read yet.
- An automated Submit click can still be scored as a bot by a site's hidden check (Greenhouse runs
  one), so a few applications sent with the dashboard's Submit button might be quietly flagged. The
  dashboard can't tell. Use Open filled form for jobs you care most about.
- The Submit button was tested on local fake forms (normal, CAPTCHA, error, empty field) and its
  button finder on real Greenhouse, Lever and Ashby forms without clicking; no real application was
  sent while building it.
- AI drafts only use your CV and profile, but read them before you press Submit: they're marked
  "draft" on the Apply page.
- "Applied" is set when the site's confirmation page appears. If you close the window first, the
  Apply page asks whether you submitted it.

## Credits

The scanner, Claude Code modes and company list are adapted from
[career-ops-india](https://github.com/AnojSKunte/career-ops-india) by Anoj S K (MIT), itself
inspired by [career-ops](https://github.com/santifer/career-ops). The company registry in
`portals/registry.json` comes from career-ops's employer registry (CC BY 4.0, see
`portals/registry-NOTICE.md`). See `THIRD_PARTY_NOTICES.md`.
