#!/usr/bin/env python3
"""Lead Action Pack generator for the @cibzzzzzzz coaching pipeline.

Usage:
    python leadpack.py inbox/johan.txt      # one submission (any path works)
    python leadpack.py --all                # everything new in inbox/, skips processed

Output: leads/YYYY-MM-DD-name.md (one Lead Action Pack per submission)
plus a regenerated leads/INDEX.md (the Status column survives hand edits).

Copy, prices, weights and thresholds live in config/ — edit those, not this
file. `--llm` is a v3 seam: see LLMComposer.
"""

import argparse
import hashlib
import json
import re
import sys
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent
MISSING = "[MISSING — setter to ask]"
STATE_FILE = ".leadpack_state.json"

# ---------------------------------------------------------------------------
# Form fields: canonical key, display label, accepted label variants
# ---------------------------------------------------------------------------

FIELDS = [
    ("name",           "Full Name",            ["name", "first name", "your name"]),
    ("email",          "Email",                ["email address", "e mail", "e mail address"]),
    ("whatsapp",       "WhatsApp",             ["whatsapp number", "phone", "phone number", "mobile", "mobile number"]),
    ("height_weight",  "Height & Weight",      ["height and weight", "height", "height weight"]),
    ("body_type",      "Body Type",            ["current body type", "how would you describe your body"]),
    ("main_goal",      "Main Goal",            ["goal", "your main goal", "primary goal", "what is your main goal"]),
    ("time_trying",    "Time Trying",          ["how long have you been trying", "how long trying", "time spent trying"]),
    ("already_tried",  "Already Tried",        ["what have you already tried", "what have you tried"]),
    ("why_not_worked", "Why Not Worked",       ["why hasn t it worked", "why has it not worked", "why it hasn t worked", "why do you think it hasn t worked"]),
    ("gym_access",     "Gym Access",           ["do you have gym access", "gym"]),
    ("training_days",  "Training Days",        ["days per week", "training days per week", "how many days can you train"]),
    ("seriousness",    "Seriousness Score",    ["seriousness", "how serious are you"]),
    ("investment",     "Investment Readiness", ["investment", "are you ready to invest", "readiness to invest"]),
    ("blockers",       "Potential Blockers",   ["blockers", "potential blocker", "anything that could stop you"]),
    ("additional",     "Additional Info",      ["additional information", "anything else", "extra info", "final notes"]),
    ("submitted",      "Submitted",            ["date", "submission date", "received"]),
]
CORE_KEYS = [k for k, _, _ in FIELDS if k != "submitted"]
LABELS = {k: label for k, label, _ in FIELDS}

NOTHING_VALUES = {"nothing selected", "none selected", "nothing", "none", "-", "n/a", "na"}
JUNK_LINE = re.compile(r"^([-=_*]{3,}|sent from .*|this email was sent.*|unsubscribe.*|view in browser.*)$", re.I)

_MONTHS = ["january", "february", "march", "april", "may", "june",
           "july", "august", "september", "october", "november", "december"]
_MONTH_ABBR = {"jan": 1, "feb": 2, "mar": 3, "apr": 4, "jun": 6, "jul": 7,
               "aug": 8, "sep": 9, "sept": 9, "oct": 10, "nov": 11, "dec": 12}


def _norm_label(s: str) -> str:
    s = re.sub(r"\([^)]*\)", " ", s)
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


_ALIAS = {}
for _key, _label, _aliases in FIELDS:
    for _a in [_label] + _aliases:
        _ALIAS[_norm_label(_a)] = _key


def _trim(s: str, n: int) -> str:
    s = re.sub(r"\s+", " ", s).strip()
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


def _strip_wrapping_quotes(v: str) -> str:
    pairs = [('"', '"'), ("'", "'"), ("“", "”"), ("‘", "’")]
    for a, b in pairs:
        if len(v) >= 2 and v.startswith(a) and v.endswith(b):
            return v[1:-1].strip()
    return v


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------

@dataclass
class Lead:
    fields: dict = field(default_factory=dict)   # canonical key -> raw answer text
    warnings: list = field(default_factory=list)

    def has(self, key):
        return key in self.fields

    def is_nothing(self, key):
        v = self.fields.get(key)
        return v is not None and v.lower().strip(" .!") in NOTHING_VALUES

    def get(self, key):
        """Usable answer text, or None when missing / 'Nothing selected'."""
        if not self.has(key) or self.is_nothing(key):
            return None
        return self.fields[key]

    def display(self, key):
        return self.fields[key] if self.has(key) else MISSING

    def first_name(self):
        name = self.get("name")
        if not name:
            return "there"
        return name.split()[0].capitalize()


def _match_label(line: str):
    """Return (canonical_key, inline_value_or_None) if the line is a field label."""
    if ":" in line:
        left, right = line.split(":", 1)
        key = _ALIAS.get(_norm_label(left))
        if key:
            return key, (right.strip() or None)
    key = _ALIAS.get(_norm_label(line.rstrip(":")))
    if key:
        return key, None
    return None, None


def parse_lead(text: str) -> Lead:
    """Tolerant parse: 'Label' then value on following line(s), or 'Label: value'.
    Labels may vary in casing/spacing; unknown lines join the current value."""
    lead = Lead()
    current, buf = None, []

    def flush():
        nonlocal current, buf
        if current:
            val = " ".join(x for x in (b.strip() for b in buf) if x).strip()
            val = _strip_wrapping_quotes(val)
            if val:
                lead.fields[current] = val
        current, buf = None, []

    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if JUNK_LINE.match(stripped):
            flush()
            continue
        key, inline = _match_label(stripped)
        if key:
            flush()
            current = key
            buf = [inline] if inline else []
        elif current is not None:
            buf.append(stripped)
    flush()

    recognised = sum(1 for k in CORE_KEYS if lead.has(k))
    if recognised == 0:
        lead.warnings.append("no recognisable form fields in the input — wrote a partial pack, check the paste")
    elif recognised < 8:
        lead.warnings.append(f"only {recognised} of {len(CORE_KEYS)} form fields recognised — pack is partial")
    missing = [LABELS[k] for k in CORE_KEYS if not lead.has(k)]
    if missing and recognised:
        lead.warnings.append("missing answers (marked in pack): " + ", ".join(missing))
    return lead


def parse_submitted(lead: Lead):
    raw = lead.get("submitted")
    if not raw:
        return None
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d %b %Y", "%d %B %Y", "%B %d, %Y"):
        try:
            return datetime.strptime(raw.strip()[:20].strip(), fmt).date()
        except ValueError:
            continue
    return None


# ---------------------------------------------------------------------------
# Contact links
# ---------------------------------------------------------------------------

def wa_link(raw):
    """Build a wa.me deep link from any phone format (non-UK numbers included)."""
    if not raw:
        return None
    digits = re.sub(r"\D", "", raw)
    if digits.startswith("00"):            # international 00-prefix
        digits = digits[2:]
    elif digits.startswith("0") and len(digits) == 11:   # UK local mobile 07…
        digits = "44" + digits[1:]
    digits = digits.lstrip("0")
    if len(digits) < 7:
        return None
    return f"https://wa.me/{digits}"


# ---------------------------------------------------------------------------
# Scoring
# ---------------------------------------------------------------------------

@dataclass
class ScoreResult:
    total: int = 0
    breakdown: list = field(default_factory=list)    # (label, pts, max, note)
    band: str = ""                                   # display, e.g. "Future-Hot 🔥"
    band_key: str = ""                               # hot/warm/future/low/dq
    resurrection: date | None = None
    blocker_month: str | None = None                 # e.g. "September"
    dq: bool = False
    dq_reasons: list = field(default_factory=list)
    tiers: dict = field(default_factory=dict)        # per-component classification


def _first_match(text, phrases):
    t = text.lower()
    for p in phrases:
        if p.lower() in t:
            return p
    return None


def _detect_month(text):
    """Earliest month mentioned in text -> (display_name, month_index) or None."""
    t = text.lower()
    best = None
    for i, name in enumerate(_MONTHS, 1):
        m = re.search(rf"\b{name}\b", t)
        if m and (best is None or m.start() < best[0]):
            best = (m.start(), i)
    for ab, i in _MONTH_ABBR.items():
        m = re.search(rf"\b{ab}\b", t)
        if m and (best is None or m.start() < best[0]):
            best = (m.start(), i)
    if best:
        return _MONTHS[best[1] - 1].capitalize(), best[1]
    return None


def _resurrection_for_month(month_idx, submitted, rcfg):
    """Dated blocker in <month> -> resurrect around the 15th of the month before."""
    year = submitted.year + 1 if month_idx < submitted.month else submitted.year
    first = date(year, month_idx, 1)
    prev_last = first - timedelta(days=1)
    res = prev_last.replace(day=min(int(rcfg.get("day_of_month_before", 15)), prev_last.day))
    if res <= submitted:
        res = submitted + timedelta(days=3)
    return res


def _blocker_timing(lead, submitted, rcfg):
    """-> (month_display or None, resurrection date or None) from the blockers field."""
    text = lead.get("blockers") or ""
    found = _detect_month(text)
    if found:
        name, idx = found
        return name, _resurrection_for_month(idx, submitted, rcfg)
    if "next month" in text.lower():
        nm = submitted.month % 12 + 1
        return _MONTHS[nm - 1].capitalize(), _resurrection_for_month(nm, submitted, rcfg)
    return None, None


def score_lead(lead: Lead, cfg: dict, submitted: date) -> ScoreResult:
    s = cfg["scoring"]
    w = s["weights"]
    r = ScoreResult()

    def add(component, label, frac, note):
        pts = min(w[component], round(w[component] * frac))
        r.breakdown.append((label, pts, w[component], note))
        r.total += pts

    # --- disqualifiers (checked first; they override everything) ---
    all_text = " ".join(v for k, v in lead.fields.items() if k != "whatsapp").lower()
    dq = s["disqualifiers"]
    for pat in dq.get("under_18_patterns", []):
        if re.search(pat, all_text, re.I):
            r.dq_reasons.append("possible under-18 applicant")
            break
    for kw in dq.get("medical_keywords", []):
        if kw.lower() in all_text:
            r.dq_reasons.append(f'medical red flag: "{kw}"')
    r.dq = bool(r.dq_reasons)

    # --- investment readiness ---
    inv_cfg = s["investment"]
    fr = inv_cfg["fractions"]
    inv = lead.get("investment")
    if inv is None:
        tier, frac = "missing", fr["missing"]
        note = "nothing selected — beginner signal" if lead.is_nothing("investment") else "not answered"
    else:
        tier = None
        matched = None
        for t in ("low", "mid", "full"):
            matched = _first_match(inv, inv_cfg[t])
            if matched:
                tier = t
                break
        if tier == "full":
            frac, note = fr["full"], f'explicit — "{matched}"'
        elif tier == "mid":
            frac, note = fr["mid"], "hesitation signals"
        elif tier == "low":
            frac, note = fr["low"], "needs to save / low readiness"
        else:
            tier, frac, note = "unknown", fr["unknown"], "answer unclear — setter to probe"
    r.tiers["investment"] = tier
    add("investment", "Investment readiness", frac, note)

    # --- seriousness ---
    ser = lead.get("seriousness")
    m = re.search(r"\d+(?:\.\d+)?", ser or "")
    if m:
        n = min(10.0, float(m.group()))
        add("seriousness", "Seriousness score", n / 10.0, f"{n:g}/10 self-rated")
        r.tiers["seriousness"] = n
    else:
        add("seriousness", "Seriousness score", s["seriousness"]["missing_fraction"], "not answered")
        r.tiers["seriousness"] = None

    # --- goal specificity ---
    g_cfg = s["goal"]
    gfr = g_cfg["fractions"]
    goal = lead.get("main_goal")
    if goal is None:
        gtier, gfrac, gnote = "missing", gfr["missing"], "not answered"
    elif _first_match(goal, g_cfg["named_keywords"]):
        kw = _first_match(goal, g_cfg["named_keywords"])
        gtier, gfrac, gnote = "named", gfr["named"], f'named physique goal ("{kw}")'
    elif _first_match(goal, g_cfg["specific_terms"]):
        gtier, gfrac, gnote = "specific", gfr["specific"], "concrete, but not a named physique goal"
    else:
        gtier, gfrac, gnote = "vague", gfr["vague"], "vague — pin down on the call"
    r.tiers["goal"] = gtier
    add("goal", "Goal specificity", gfrac, gnote)

    # --- timeline / blockers ---
    t_cfg = s["timeline"]
    tfr = t_cfg["fractions"]
    r.blocker_month, r.resurrection = _blocker_timing(lead, submitted, s["resurrection"])
    blockers_raw = lead.fields.get("blockers")
    if blockers_raw is None:
        ttier, tfrac, tnote = "missing", tfr["missing"], "not answered"
    elif lead.is_nothing("blockers") or blockers_raw.lower().strip(" .!") in [x.lower() for x in t_cfg["none_answers"]]:
        ttier, tfrac, tnote = "none", tfr["none"], "no blockers — can start now"
    elif r.blocker_month:
        ttier, tfrac = "dated", tfr["dated"]
        tnote = f"dated blocker ({r.blocker_month}) — partial credit, never zero"
    else:
        ttier, tfrac, tnote = "vague", tfr["vague"], "undated blocker — probe on the call"
    r.tiers["timeline"] = ttier
    add("timeline", "Timeline / blockers", tfrac, tnote)

    # --- training days ---
    d_cfg = s["training_days"]
    dfr = d_cfg["fractions"]
    days_raw = lead.get("training_days")
    days = None
    if days_raw:
        if re.search(r"\bevery ?day\b|\bdaily\b", days_raw.lower()):
            days = 7
        else:
            nums = [int(x) for x in re.findall(r"\d+", days_raw)]
            days = max(nums) if nums else None
    if days is None:
        add("training_days", "Training days", dfr["missing"], "not answered")
    elif days >= d_cfg["full_min_days"]:
        add("training_days", "Training days", dfr["full"], f"{days} days/week committed")
    else:
        add("training_days", "Training days", dfr["partial"], f"only {days} days/week")
    r.tiers["training_days"] = days

    # --- coachability ---
    c_cfg = s["coachability"]
    cfr = c_cfg["fractions"]
    honesty_text = " ".join(filter(None, [lead.get("why_not_worked"), lead.get("additional"),
                                          lead.get("already_tried")])).lower()
    frac, notes = 0.0, []
    if any(mk in honesty_text for mk in c_cfg["honesty_markers"]):
        frac += cfr["honesty"]
        notes.append("honest self-assessment")
    add_info = lead.get("additional")
    if add_info and len(add_info) >= c_cfg["detail_min_chars"]:
        frac += cfr["detail"]
        notes.append("detailed answers")
    answered = sum(1 for k in CORE_KEYS if lead.has(k))
    if answered >= c_cfg["completeness_min_fields"]:
        frac += cfr["completeness"]
        notes.append(f"{answered}/{len(CORE_KEYS)} fields answered")
    add("coachability", "Coachability", frac, ", ".join(notes) or "no strong signals")

    # --- band ---
    b = s["bands"]
    labels = s["band_labels"]
    if r.total >= b["hot"]:
        r.band_key = "hot"
    elif r.total >= b["warm"]:
        r.band_key = "warm"
    elif r.total >= b["future"]:
        r.band_key = "future"
    else:
        r.band_key = "low"

    if r.dq:
        r.band = "⛔ DISQUALIFIED"
        r.band_key = "dq"
        r.resurrection = None
    elif r.blocker_month and r.band_key in ("hot", "warm"):
        r.band = f"Future-{labels[r.band_key]}"     # e.g. Future-Hot 🔥
    elif r.band_key == "future":
        r.band = labels["future"]
        if r.resurrection is None:
            r.resurrection = submitted + timedelta(days=int(s["resurrection"]["default_days"]))
    else:
        r.band = labels[r.band_key]
        if r.band_key in ("hot", "warm", "low") and not r.blocker_month:
            r.resurrection = None
    return r


# ---------------------------------------------------------------------------
# Package recommendation
# ---------------------------------------------------------------------------

def recommend_package(lead: Lead, score: ScoreResult, cfg: dict):
    """-> dict(key, title, short, rationale) or None when disqualified."""
    if score.dq:
        return None
    pk = cfg["packages"]
    cur = pk["currency"]
    mon, kick = pk["packages"]["monthly"], pk["packages"]["kickstart"]
    dep = pk["deposit"]
    kick_price = f"{cur}{kick['price']}"
    mon_price = f"{cur}{mon['price']}{mon.get('unit', '')}"

    tried_before = lead.get("already_tried") is not None
    hesitant = score.tiers.get("investment") not in ("full",)

    if score.blocker_month:
        m = score.blocker_month
        title = f"{kick['name']} ({kick_price}) starting {m} — take the {cur}{dep['amount']} deposit now"
        short = f"Kickstart-{m} + deposit"
        rationale = (
            f"They can't fully start until {m}, so don't sell a start date — sell certainty. "
            f"Take the {cur}{dep['amount']} deposit now ({dep['note']}), build the programme and "
            f"nutrition plan before {m}, and frame the wait as a head start: day one they execute "
            f"instead of planning. The waitlist angle is real — if they don't hold a slot, {m} intake "
            f"may be full. {kick['name']} ({kick['term']}) is the right vehicle: {kick['pitch']}."
        )
        return {"key": "kickstart_deferred", "title": title, "short": short, "rationale": rationale}

    if score.tiers.get("investment") == "full" and score.tiers.get("goal") == "named":
        title = f"{mon['name']} — {mon_price} × {mon['months']} months ({mon['term']})"
        short = f"Monthly {cur}{mon['price']}×{mon['months']}"
        rationale = (
            f"High investment readiness plus a specific long-term physique goal — this is a "
            f"{mon['name']} lead, not a short-block lead. Pitch {mon_price} on a {mon['term']}: "
            f"{mon['pitch']}. Don't discount to a smaller package they didn't ask for."
        )
        return {"key": "monthly", "title": title, "short": short, "rationale": rationale}

    title = f"{kick['name']} — {kick_price} ({kick['term']})"
    short = f"Kickstart {kick_price}"
    reasons = []
    if hesitant:
        reasons.append("investment readiness isn't a clear yes")
    if tried_before:
        reasons.append("they've been burned before and need a contained win first")
    if lead.is_nothing("already_tried"):
        reasons.append("complete beginner — a defined 6-week block is an easier first yes")
    reason_txt = "; ".join(reasons) or "default entry offer"
    rationale = (
        f"Recommend {kick['name']} at {kick_price} because {reason_txt}. "
        f"One payment, clear end date, visible result — then upgrade the relationship to "
        f"{mon['name']} ({mon_price}) once trust is earned."
    )
    return {"key": "kickstart", "title": title, "short": short, "rationale": rationale}


# ---------------------------------------------------------------------------
# Composers (rule-based v1; --llm swaps in LLMComposer in v3)
# ---------------------------------------------------------------------------

class SafeDict(dict):
    def __missing__(self, key):
        return "{" + key + "}"


def _gym_no(lead):
    v = lead.get("gym_access")
    return bool(v) and (v.lower().startswith("no") or "home" in v.lower() or "bodyweight" in v.lower())


def _is_beginner(lead):
    if lead.is_nothing("already_tried"):
        return True
    tt = lead.get("time_trying") or ""
    return "less than" in tt.lower() or "just started" in tt.lower()


def _chest_sensitive(lead):
    text = " ".join(filter(None, [lead.get("additional"), lead.get("body_type"),
                                  lead.get("main_goal")])).lower()
    return any(kw in text for kw in ("puffy nipple", "gyno", "man boob", "moob", "chest fat"))


class RuleComposer:
    """Composes the judgement sections (opener, closer brief, coach preview)
    from parsed fields with rules. LLMComposer (v3) overrides the same three
    methods to route them through the Claude API instead — everything else
    in the pipeline stays identical."""

    def __init__(self, cfg):
        self.cfg = cfg

    def _template(self, name):
        p = self.cfg["templates"] / name
        if not p.exists():
            raise SystemExit(f"❌ template missing: {p}")
        return p.read_text(encoding="utf-8")

    def _merge(self, lead, score):
        goal = lead.get("main_goal")
        return SafeDict(
            first_name=lead.first_name().replace("There", "there"),
            name=lead.get("name") or "there",
            goal_short=_trim(goal, 60).lower().rstrip(".") if goal else "the goal you applied with",
            month=score.blocker_month or "this month",
        )

    # -- setter opener -------------------------------------------------------
    def opener(self, lead, score, rec):
        goal = lead.get("main_goal")
        if score.tiers.get("goal") == "named":
            goal_hook = (f'Love the goal — "{_trim(goal, 80)}" is a proper target, '
                         f"and it's exactly the kind of frame I build programmes around.")
        elif goal:
            goal_hook = f'So the aim is "{_trim(goal, 80)}" — good, that gives us something real to work towards.'
        else:
            goal_hook = "First thing I'd want is to nail down exactly what you're building — we'll do that on the call."

        if _gym_no(lead):
            situation_hook = ("And no gym is genuinely not a problem — I'd build you a custom home "
                              "programme (bodyweight + bands) so you're progressing from day one, "
                              "zero equipment excuses.")
        elif lead.get("training_days"):
            situation_hook = f"With {_trim(lead.get('training_days'), 20)} a week we've got plenty to work with."
        else:
            situation_hook = ""

        if score.blocker_month and rec and rec["key"] == "kickstart_deferred":
            m = score.blocker_month
            dep = self.cfg["packages"]["deposit"]
            cur = self.cfg["packages"]["currency"]
            blocker_hook = (f"I also saw the {m} situation — honestly, that can work in your favour. "
                            f"Most guys in your spot lock their place now with a small deposit "
                            f"({cur}{dep['amount']}, comes off the package): I build the whole programme "
                            f"before {m}, and you start day one sprinting instead of starting from zero. "
                            f"Spots for {m} do go.")
        elif lead.get("blockers") and score.tiers.get("timeline") == "vague":
            blocker_hook = (f'You mentioned "{_trim(lead.get("blockers"), 70)}" — bring that to the call, '
                            f"there's usually a way round it.")
        else:
            blocker_hook = ""

        txt = self._template("opener.txt").format_map(
            SafeDict(self._merge(lead, score),
                     goal_hook=goal_hook, situation_hook=situation_hook, blocker_hook=blocker_hook))
        return re.sub(r"\n{3,}", "\n\n", txt).strip()

    # -- follow-up schedule ---------------------------------------------------
    def followups(self, lead, score, submitted):
        out = []
        for fu in self.cfg["scoring"]["followups"]:
            due = submitted + timedelta(hours=int(fu["hours"]))
            text = self._template(fu["template"]).format_map(self._merge(lead, score)).strip()
            out.append((fu["label"], due, text))
        return out

    # -- closer call brief ----------------------------------------------------
    def closer_brief(self, lead, score, rec):
        objs = []
        if score.blocker_month:
            m = score.blocker_month
            objs.append(f'**"Can I just start in {m}?"** → Yes — that\'s literally the plan. Deposit locks '
                        f"the slot, the programme gets built before {m}, so day one is execution, not admin. "
                        f'Starting "when things calm down" with no plan is how the last year went.')
        if _gym_no(lead):
            objs.append('**"Can I really build muscle without a gym?"** → Yes — the programme is designed '
                        "for it (bodyweight + bands, progression via tempo and volume). Don't oversell: a gym "
                        "would be faster, but home is absolutely enough to transform.")
        if score.tiers.get("investment") != "full":
            objs.append('**Price.** No clear "ready to invest" on the form — anchor on the cost of another '
                        "year of no progress before naming numbers.")
        if lead.get("already_tried"):
            objs.append(f'**"How is this different from what I\'ve tried?"** → They\'ve tried: '
                        f'{_trim(lead.get("already_tried"), 90)}. The difference is 1-2-1 accountability plus '
                        f"a programme built around their exact situation, not a PDF.")
        if _is_beginner(lead):
            objs.append('**"Am I too much of a beginner for coaching?"** → Flip it: beginners see the fastest '
                        "visible results — no bad habits to unlearn, everything works.")
        if not objs:
            objs.append("No obvious objections from the form — probe budget and timeline early.")

        quote_src = lead.get("additional") or lead.get("body_type") or lead.get("main_goal")
        if quote_src:
            driver = f'> "{_trim(quote_src, 140)}"\n\n'
            if _chest_sensitive(lead):
                driver += ("This is a confidence and body-image driver, not a fitness-jargon one. Sell how "
                           "they'll feel with their shirt off — and handle the chest topic with zero banter.")
            else:
                driver += "Use their exact words back at them — that's the sentence that made them apply."
        else:
            driver = f"No emotional driver captured on the form. {MISSING}"

        pitch = rec["rationale"] if rec else "—"

        donts = ['Specific timeframes or "guaranteed" visual results — anchor to consistency, not weeks.']
        if _chest_sensitive(lead):
            donts.append("Anything medical about the chest concern. Never diagnose. The honest line: training "
                         "plus fat loss usually improves it a lot; if it persists once lean, that's a GP "
                         "conversation, and we'd support that.")
        if score.blocker_month:
            donts.append(f"An early start before {score.blocker_month} if their access genuinely begins then — "
                         f"sell the prep phase honestly (programme + nutrition education now, execution from "
                         f"{score.blocker_month}).")
        if _gym_no(lead):
            donts.append("Gym-level barbell numbers or equipment-dependent methods — the pitch is the custom "
                         "home programme.")

        parts = ["**Predicted objections**", ""]
        parts += [f"- {o}" for o in objs]
        parts += ["", "**Emotional driver (their own words)**", "", driver]
        parts += ["", "**Pitch angle**", "", pitch]
        parts += ["", "**Do NOT promise**", ""]
        parts += [f"- {d}" for d in donts]
        return "\n".join(parts)

    # -- coach preview ----------------------------------------------------
    def coach_preview(self, lead, score, rec):
        bullets = []
        goal = (lead.get("main_goal") or "").lower()
        body = (lead.get("body_type") or "").lower()

        if _gym_no(lead):
            bullets.append("Bodyweight + resistance-band hypertrophy block — progression via tempo, density "
                           "and mechanical drop sets rather than added load.")
        if "v-taper" in goal or "v taper" in goal:
            bullets.append("V-taper bias: high lateral-delt and lat volume, minimal direct oblique work, "
                           "waist controlled through nutrition.")
        elif score.tiers.get("goal") == "named" and lead.get("main_goal"):
            bullets.append(f'Bias the split toward the stated goal: "{_trim(lead.get("main_goal"), 70)}".')
        if "skinny" in body and "fat" in body:
            bullets.append("Skinny-fat frame → recomposition, not a classic bulk/cut: train for muscle, keep "
                           "calories at maintenance or a small deficit.")
        if _chest_sensitive(lead):
            bullets.append("Chest-development emphasis plus overall body-fat reduction for the chest concern. "
                           "⚠️ Never diagnose — if the puffiness persists once lean, gently recommend a GP "
                           "check.")
        if _is_beginner(lead):
            bullets.append("True beginner — newbie-gain window: keep the programme simple, master 6–8 "
                           "movements, progress something every week.")
        if len(bullets) < 3:
            bullets.append("Standard onboarding: movement screen + adherence baseline in week 1 before "
                           "loading volume.")

        flags = []
        blockers = lead.get("blockers")
        if blockers and score.blocker_month:
            flags.append(f"Restricted access until {score.blocker_month} "
                         f'("{_trim(blockers, 80)}") — onboard with a bridge phase: habits, nutrition '
                         f"education and what's trainable now.")
        elif blockers:
            flags.append(f'Blocker to resolve at onboarding: "{_trim(blockers, 80)}".')
        missing = [LABELS[k] for k in CORE_KEYS if not lead.has(k)]
        if missing:
            flags.append("Answers to collect at onboarding: " + ", ".join(missing) + ".")
        if not flags:
            flags.append("None from the form.")

        sensitive = []
        if _chest_sensitive(lead):
            sensitive.append(f'Body image — they wrote "{_trim(lead.get("additional") or "", 90)}". Mirror '
                             f"their language, never joke about it, no before/after pressure early on.")
        if not sensitive:
            sensitive.append("None flagged.")

        parts = ["**Training approach**", ""]
        parts += [f"- {b}" for b in bullets[:5]]
        parts += ["", "**Red flags for onboarding**", ""]
        parts += [f"- {f}" for f in flags]
        parts += ["", "**Handle carefully**", ""]
        parts += [f"- {s}" for s in sensitive]
        return "\n".join(parts)

    # -- polite decline ---------------------------------------------------
    def decline(self, lead, score):
        if any("under-18" in x for x in score.dq_reasons):
            reason = ("I only coach adults (18+). Apply again after your 18th birthday and I'll bump you "
                      "to the front of the queue — until then, consistency with the basics will put you "
                      "ahead of everyone.")
        else:
            reason = ("based on what you've shared, I'd want you cleared by your GP before starting any "
                      "programme. Get that sorted and I'll happily look at your application again.")
        return self._template("decline.txt").format_map(
            SafeDict(self._merge(lead, score), reason=reason)).strip()


class LLMComposer(RuleComposer):
    """v3 seam: same interface as RuleComposer, but opener / closer_brief /
    coach_preview come from the Claude API. Not implemented in v1 by design."""

    def __init__(self, cfg):
        raise NotImplementedError(
            "--llm is reserved for v3: implement LLMComposer.opener/closer_brief/coach_preview "
            "(Claude API) and remove this guard. Run without --llm to use the rule-based composer."
        )


def get_composer(cfg, use_llm=False):
    return LLMComposer(cfg) if use_llm else RuleComposer(cfg)


# ---------------------------------------------------------------------------
# Pack rendering
# ---------------------------------------------------------------------------

def _md_cell(v):
    return str(v).replace("|", "\\|").replace("\n", " ")


def next_action_line(score, rec, cfg, reapplication=False):
    if score.dq:
        return (f"⚡ NEXT: Send polite decline (message in Setter section). Do NOT book a call. "
                f"Reason: {'; '.join(score.dq_reasons)}.")
    urgency = "within 15 min" if score.total >= cfg["scoring"]["bands"]["warm"] else "within 24 h"
    res = f", resurrection {score.resurrection.isoformat()}" if score.resurrection else ""
    tag = " 🔁 RE-APPLICATION — hot signal." if reapplication else ""
    return (f"⚡ NEXT: Setter sends opener {urgency}. Package: {rec['short']}. "
            f"Score {score.total} ({score.band}{res}).{tag}")


def render_pack(lead, score, rec, composer, submitted, reapplication_of=None, today=None):
    today = today or date.today()
    name = lead.get("name") or "Unknown lead"
    email = lead.get("email")
    wa_raw = lead.get("whatsapp")
    wa = wa_link(wa_raw)
    days_ago = (today - submitted).days
    when = "today" if days_ago == 0 else f"{days_ago} day{'s' if days_ago != 1 else ''} ago"

    L = [next_action_line(score, rec, composer.cfg, bool(reapplication_of)), ""]
    L += [f"# {name} — Lead Action Pack", ""]

    if lead.warnings:
        L += [f"> ⚠️ {w}" for w in lead.warnings] + [""]

    email_cell = f"[{email}](mailto:{email})" if email else MISSING
    if wa:
        wa_cell = f"[{wa_raw}]({wa})"
    elif wa_raw:
        wa_cell = f"{wa_raw} (couldn't build wa.me link — check number)"
    else:
        wa_cell = MISSING
    reapp_cell = f"**YES — previously {reapplication_of}** (treat as hot signal)" if reapplication_of else "No"
    L += ["| | |", "|---|---|",
          f"| 📧 Email | {_md_cell(email_cell)} |",
          f"| 💬 WhatsApp | {_md_cell(wa_cell)} |",
          f"| 📅 Submitted | {submitted.isoformat()} ({when}) |",
          f"| 🔁 Re-application | {_md_cell(reapp_cell)} |", ""]

    # --- score ---
    L += [f"## 🎯 Score: {score.total}/100 — {score.band}", ""]
    if score.dq:
        L += ["**Hard disqualifier — overrides the score.** Reasons:", ""]
        L += [f"- {x}" for x in score.dq_reasons]
        L += ["", "Numeric score kept for records only. Route: polite decline below.", ""]
    L += ["| Signal | Pts | Max | Why |", "|---|---|---|---|"]
    for label, pts, mx, note in score.breakdown:
        L.append(f"| {label} | {pts} | {mx} | {_md_cell(note)} |")
    L.append("")
    if score.resurrection and not score.dq:
        angle = f"re-open with the {score.blocker_month} angle" if score.blocker_month else "re-open fresh"
        L += [f"**Resurrection date: {score.resurrection.isoformat()}** — after follow-up 3, park it; {angle} on that date.", ""]

    # --- package ---
    if rec:
        L += [f"## 📦 Package: {rec['title']}", "", rec["rationale"], ""]

    # --- setter ---
    if score.dq:
        L += ["## 📲 Setter — send this decline", "", "```", composer.decline(lead, score), "```", ""]
    else:
        L += ["## 📲 Setter — send this now", "", "```", composer.opener(lead, score, rec), "```", ""]
        L += ["**Follow-up schedule** (from submission date)", "",
              "| Touch | Date | Message |", "|---|---|---|"]
        for label, due, text in composer.followups(lead, score, submitted):
            L.append(f"| {label} | {due.isoformat()} | {_md_cell(text)} |")
        L.append("")

    # --- closer + coach (not for declines) ---
    if not score.dq:
        L += ["## ☎️ Closer — call brief", "", composer.closer_brief(lead, score, rec), ""]
        L += ["## 🏋️ Coach preview (Christian)", "", composer.coach_preview(lead, score, rec), ""]

    # --- raw answers ---
    L += ["## 📋 Raw answers", "", "| Field | Answer |", "|---|---|"]
    for k in CORE_KEYS:
        L.append(f"| {LABELS[k]} | {_md_cell(lead.display(k))} |")
    L += ["", "---",
          f"*Generated by leadpack.py on {today.isoformat()}. Track status in leads/INDEX.md — "
          f"this file is regenerated with `--force`.*", ""]
    return "\n".join(L)


# ---------------------------------------------------------------------------
# State + INDEX.md
# ---------------------------------------------------------------------------

def load_state(leads_dir: Path):
    p = leads_dir / STATE_FILE
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            pass
    return {"processed": {}, "leads": {}}


def save_state(leads_dir: Path, state):
    (leads_dir / STATE_FILE).write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")


def _existing_statuses(index_path: Path):
    """Pack filename -> hand-edited Status (first table column) from current INDEX.md."""
    statuses = {}
    if not index_path.exists():
        return statuses
    for line in index_path.read_text(encoding="utf-8").splitlines():
        if not line.strip().startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if not cells or cells[0].lower() == "status" or set(cells[0]) <= {"-", ":", " "}:
            continue
        m = re.search(r"\(([^)]+\.md)\)", line)
        if m:
            statuses[m.group(1)] = cells[0]
    return statuses


def write_index(leads_dir: Path, state, status_overrides=None):
    index_path = leads_dir / "INDEX.md"
    statuses = _existing_statuses(index_path)
    if status_overrides:
        statuses.update(status_overrides)
    rows = [(f, meta) for f, meta in state["leads"].items() if (leads_dir / f).exists()]
    rows.sort(key=lambda x: (-x[1].get("score", 0), x[0]))

    L = ["# 📇 Lead Index", "",
         "Regenerated by `leadpack.py` on every run — **edit only the Status column** "
         "(New / Contacted / Booked / Closed / Lost / Future-dated); everything else is overwritten.", "",
         "| Status | Score | Band | Name | Submitted | Package | Resurrection | Pack |",
         "|---|---|---|---|---|---|---|---|"]
    for f, meta in rows:
        status = statuses.get(f, "New")
        L.append("| {status} | {score} | {band} | {name} | {sub} | {pkg} | {res} | [{f}]({f}) |".format(
            status=_md_cell(status), score=meta.get("score", "—"), band=_md_cell(meta.get("band", "—")),
            name=_md_cell(meta.get("name", "—")), sub=meta.get("submitted", "—"),
            pkg=_md_cell(meta.get("package", "—")), res=meta.get("resurrection") or "—",
            f=f))
    L.append("")
    index_path.write_text("\n".join(L), encoding="utf-8")
    return len(rows)


# ---------------------------------------------------------------------------
# Processing pipeline
# ---------------------------------------------------------------------------

def _slug(name):
    if not name:
        return "unknown-lead"
    s = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return s or "unknown-lead"


def process_text(text, cfg, state, leads_dir: Path, composer, submitted_override=None,
                 force=False, source="input"):
    """Parse one submission and write its pack. Returns a result dict, or a
    skip marker when this exact content was already processed."""
    h = hashlib.sha1(text.encode("utf-8", "replace")).hexdigest()[:16]
    if h in state["processed"] and not force:
        return {"skipped": True, "pack": state["processed"][h], "source": source}

    lead = parse_lead(text)
    submitted = submitted_override or parse_submitted(lead) or date.today()

    email = (lead.get("email") or "").lower()
    if h in state["processed"]:                     # --force on known content: rewrite in place
        packname = state["processed"][h]
    else:
        base = f"{submitted:%Y-%m-%d}-{_slug(lead.get('name'))}"
        packname, n = base + ".md", 2
        while packname in state["leads"] or (leads_dir / packname).exists():
            packname, n = f"{base}-{n}.md", n + 1
    prev = [f for f, meta in state["leads"].items()
            if email and f != packname and meta.get("email", "").lower() == email]
    reapplication_of = prev[0] if prev else None

    score = score_lead(lead, cfg, submitted)
    rec = recommend_package(lead, score, cfg)
    md = render_pack(lead, score, rec, composer, submitted, reapplication_of)

    leads_dir.mkdir(parents=True, exist_ok=True)
    (leads_dir / packname).write_text(md, encoding="utf-8")

    state["processed"][h] = packname
    state["leads"][packname] = {
        "name": lead.get("name") or "Unknown lead",
        "email": email,
        "score": score.total,
        "band": score.band,
        "submitted": submitted.isoformat(),
        "package": rec["short"] if rec else "— decline —",
        "resurrection": score.resurrection.isoformat() if score.resurrection else "",
        "reapplication": bool(reapplication_of),
        "source": source,
    }
    return {"skipped": False, "pack": packname, "lead": lead, "score": score, "rec": rec,
            "reapplication_of": reapplication_of, "source": source}


def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="leadpack.py",
        description="Turn a coaching application email into a Lead Action Pack (markdown).")
    ap.add_argument("paths", nargs="*", help="submission file(s), e.g. inbox/johan.txt")
    ap.add_argument("--all", action="store_true", help="process every new file in the inbox")
    ap.add_argument("--inbox", default=str(ROOT / "inbox"), help="inbox directory (default: inbox/)")
    ap.add_argument("--leads", default=str(ROOT / "leads"), help="output directory (default: leads/)")
    ap.add_argument("--config", default=str(ROOT / "config"), help="config directory (default: config/)")
    ap.add_argument("--date", help="override submission date, YYYY-MM-DD")
    ap.add_argument("--force", action="store_true", help="reprocess even if already seen (rewrites in place)")
    ap.add_argument("--llm", action="store_true", help="v3: compose judgement sections via the Claude API")
    args = ap.parse_args(argv)

    cfg = load_config(args.config)
    try:
        composer = get_composer(cfg, use_llm=args.llm)
    except NotImplementedError as e:
        print(f"❌ {e}")
        return 2

    submitted_override = None
    if args.date:
        try:
            submitted_override = date.fromisoformat(args.date)
        except ValueError:
            print(f"❌ --date must be YYYY-MM-DD (got {args.date!r})")
            return 2

    files = [Path(p) for p in args.paths]
    if args.all:
        inbox = Path(args.inbox)
        if inbox.is_dir():
            files += sorted(p for p in inbox.iterdir() if p.is_file() and not p.name.startswith("."))
        else:
            print(f"⚠️ inbox directory not found: {inbox}")
    if not files:
        ap.print_usage()
        print("Give me a submission file (e.g. inbox/johan.txt) or --all.")
        return 2

    leads_dir = Path(args.leads)
    leads_dir.mkdir(parents=True, exist_ok=True)
    state = load_state(leads_dir)

    wrote_any, errors = False, 0
    for f in files:
        if not f.exists():
            print(f"❌ {f}: file not found — skipping")
            errors += 1
            continue
        try:
            text = f.read_text(encoding="utf-8", errors="replace")
            res = process_text(text, cfg, state, leads_dir, composer,
                               submitted_override=submitted_override, force=args.force,
                               source=f.name)
        except Exception as e:  # never let one bad email kill the batch
            print(f"❌ {f}: {e.__class__.__name__}: {e} — skipping")
            errors += 1
            continue
        if res["skipped"]:
            print(f"⏭️  {f.name}: already processed → {leads_dir / res['pack']} (use --force to regenerate)")
            continue
        wrote_any = True
        lead, score, rec = res["lead"], res["score"], res["rec"]
        print(f"✅ {leads_dir / res['pack']}")
        pkg = rec["short"] if rec else "polite decline"
        reapp = "  🔁 re-application" if res["reapplication_of"] else ""
        print(f"   {lead.get('name') or 'Unknown lead'} — score {score.total} ({score.band}) — {pkg}{reapp}")
        for w in lead.warnings:
            print(f"   ⚠️ {w}")

    save_state(leads_dir, state)
    n = write_index(leads_dir, state)
    print(f"📇 {leads_dir / 'INDEX.md'} updated ({n} lead{'s' if n != 1 else ''})")
    return 1 if errors and not wrote_any else 0


def load_config(config_dir):
    config_dir = Path(config_dir)
    def _load(name):
        p = config_dir / name
        if not p.exists():
            raise SystemExit(f"❌ config file missing: {p}")
        with open(p, encoding="utf-8") as fh:
            return yaml.safe_load(fh)
    return {
        "scoring": _load("scoring.yaml"),
        "packages": _load("packages.yaml"),
        "templates": config_dir / "templates",
    }


if __name__ == "__main__":
    sys.exit(main())
