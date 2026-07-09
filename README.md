# 121-Programme — Lead Action Pack generator

Turns a coaching application email into a **Lead Action Pack**: one markdown
file that tells the setter exactly what to send, gives the closer a call
brief, and gives Christian a training-approach preview. Zero manual analysis
per lead.

## Easiest way — launch the app

1. Double-click **`Start Leadpack.command`** (Mac) or **`Start Leadpack.bat`**
   (Windows). A terminal window opens (keep it open) and your browser lands on
   `http://127.0.0.1:8377`.
2. Paste the application email into the box, hit **⚡ Generate pack** — the
   pack opens rendered in the browser with a **Copy** button on the WhatsApp
   opener.
3. Manage the pipeline from the same page: every lead is listed by score with
   a Status dropdown that saves straight into `leads/INDEX.md`. The
   **📥 Process inbox/ folder** button runs everything new in `inbox/`.

Everything runs on your machine only — nothing is uploaded anywhere. The app
and the command line below share the same files, so you can mix them freely.

## Command line — 3 steps

1. **Save the email.** Open the application email, select all the text,
   and paste it into a new file inside the `inbox/` folder. Name it anything,
   e.g. `inbox/johan.txt`. Don't worry about tidying it up — messy is fine.
2. **Run one command** from this folder (Terminal on Mac, or the shortcut we set up):

   ```
   python leadpack.py --all
   ```

   It processes every new file in `inbox/` and skips ones it has already done.
3. **Open the pack.** A new file appears in `leads/`, e.g.
   `leads/2026-07-08-johan.md`. The top line (`⚡ NEXT: …`) tells you what to
   do; the **Setter** section has the exact WhatsApp message to send (tap the
   wa.me link in the header to open the chat) and the follow-up dates.

You can also run a single file: `python leadpack.py inbox/johan.txt`.

### Tracking leads

`leads/INDEX.md` lists every lead sorted by score. **Edit only the Status
column** (New / Contacted / Booked / Closed / Lost / Future-dated) — your
edits survive; everything else is regenerated on each run.

### What the pack contains

| Section | For | What it gives you |
|---|---|---|
| ⚡ NEXT line | everyone | The one thing to do right now |
| Header | setter | mailto: and wa.me links, submission date |
| Score + band | everyone | 0–100 score, Hot/Warm/Future/Low, resurrection date if they can't start yet |
| Package | closer | Which offer to pitch and why |
| Setter | setter | Ready-to-send opener + 24h/72h/7d follow-ups |
| Closer brief | closer | Predicted objections, their emotional driver, what NOT to promise |
| Coach preview | Christian | Training approach, red flags, sensitive topics |

Under-18 or medical red flags disqualify the lead automatically — the pack
then contains a polite decline message instead of an opener. **Do not book
those.**

## Changing prices, copy and scoring (no code needed)

Everything tunable lives in `config/`:

- `config/packages.yaml` — package prices, terms, deposit amount.
- `config/scoring.yaml` — score weights, band thresholds, keyword lists,
  disqualifier patterns, follow-up timing.
- `config/templates/` — the opener skeleton, follow-up messages and the
  decline message. `{first_name}`, `{goal_short}`, `{month}` are filled in
  per lead.

Edit, save, run again with `--force` to regenerate existing packs.

## Edge cases (handled, not fatal)

- Missing answers → marked `[MISSING — setter to ask]`, pack still generated.
- "Nothing selected" → treated as a beginner signal.
- Non-UK numbers → wa.me link still built (UK 07… numbers get +44 added).
- Same email applies again → new pack gets `-2` suffix and a 🔁 re-application
  flag (hot signal).
- Total garbage input → partial pack plus a warning, never a crash.

## For developers

```
python -m pytest          # all tests must pass
python leadpack.py tests/fixtures/johan.txt   # the reference lead
```

Requirements: Python 3.10+, PyYAML (`pip install pyyaml`), pytest for tests.

Layout: `leadpack.py` (parse → score → recommend → compose → render),
`config/` (all tunables), `tests/fixtures/` (Johan, missing-fields,
disqualified). `leads/` and `inbox/` contain personal data and are
git-ignored.

### Roadmap

- **v2** — watch a Gmail label via API; auto-run on new submission.
- **v3** — `--llm`: route the opener / closer brief / coach preview through
  the Claude API. The seam exists already: `LLMComposer` in `leadpack.py`
  shares the `RuleComposer` interface — implement its three methods and
  remove the guard; nothing else changes. Plus a weekly pipeline summary
  generated from `INDEX.md`.
