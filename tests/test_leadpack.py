"""End-to-end and unit tests for leadpack.py.

Run from the repo root:  python -m pytest
"""
import shutil
from datetime import date
from pathlib import Path

import yaml

import leadpack as lp

ROOT = Path(lp.__file__).resolve().parent
FIX = ROOT / "tests" / "fixtures"
CFG = ROOT / "config"

JOHAN_DATE = "2026-07-07"


def read_fix(name):
    return (FIX / name).read_text(encoding="utf-8")


def run_cli(tmp_path, *args, config=CFG):
    leads = tmp_path / "leads"
    rc = lp.main([*[str(a) for a in args], "--leads", str(leads), "--config", str(config)])
    return rc, leads


def johan_pipeline(config=CFG):
    cfg = lp.load_config(config)
    lead = lp.parse_lead(read_fix("johan.txt"))
    score = lp.score_lead(lead, cfg, date.fromisoformat(JOHAN_DATE))
    rec = lp.recommend_package(lead, score, cfg)
    return cfg, lead, score, rec


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------

def test_johan_parses_every_field():
    lead = lp.parse_lead(read_fix("johan.txt"))
    assert lead.get("name") == "Johan"
    assert lead.get("email") == "hushed752@gmail.com"
    assert lead.get("whatsapp") == "+2348143514237"
    assert lead.get("main_goal") == "Build muscle and develop a V-Taper frame"
    assert lead.get("blockers") == "No gym/nutrition access until September move"
    # wrapping quotes stripped from Additional Info
    assert lead.get("additional") == "puffy nipples, hate it, not glandular but puffy"
    # "Nothing selected" is present-but-empty: a beginner signal, not an error
    assert lead.has("already_tried") and lead.is_nothing("already_tried")
    assert lead.get("already_tried") is None
    assert not lead.warnings  # complete form -> no warnings


def test_labels_tolerate_casing_spacing_and_inline_colons():
    lead = lp.parse_lead("FULL  NAME: Ana Lee\nemail\nana@x.com\nMain goal :\nlose fat\n")
    assert lead.get("name") == "Ana Lee"
    assert lead.get("email") == "ana@x.com"
    assert lead.get("main_goal") == "lose fat"


# ---------------------------------------------------------------------------
# Scoring / banding
# ---------------------------------------------------------------------------

def test_johan_scores_future_hot_with_resurrection():
    _, _, score, _ = johan_pipeline()
    assert score.total >= 80  # hot base score
    assert score.band.startswith("Future-Hot")
    assert score.blocker_month == "September"
    assert score.resurrection == date(2026, 8, 15)  # 15th of the month before
    assert not score.dq


def test_johan_package_is_kickstart_september_deposit():
    _, _, score, rec = johan_pipeline()
    assert rec["key"] == "kickstart_deferred"
    assert "September" in rec["title"]
    assert "deposit" in rec["title"].lower()
    assert rec["short"] == "Kickstart-September + deposit"
    assert "deposit" in rec["rationale"].lower()


def test_missing_fields_lead_scores_low_not_crash():
    cfg = lp.load_config(CFG)
    lead = lp.parse_lead(read_fix("missing-fields.txt"))
    score = lp.score_lead(lead, cfg, date.fromisoformat(JOHAN_DATE))
    assert score.total < 40
    assert score.band == "Low priority"
    assert lead.warnings  # partial form warned about


def test_disqualified_overrides_score():
    cfg = lp.load_config(CFG)
    lead = lp.parse_lead(read_fix("disqualified.txt"))
    score = lp.score_lead(lead, cfg, date.fromisoformat(JOHAN_DATE))
    assert score.dq
    assert score.band_key == "dq"
    assert any("under-18" in r for r in score.dq_reasons)
    assert lp.recommend_package(lead, score, cfg) is None


# ---------------------------------------------------------------------------
# Contact links
# ---------------------------------------------------------------------------

def test_wa_links_for_any_country():
    assert lp.wa_link("+2348143514237") == "https://wa.me/2348143514237"
    assert lp.wa_link("07123 456789") == "https://wa.me/447123456789"     # UK local
    assert lp.wa_link("+1 (555) 123-4567") == "https://wa.me/15551234567"
    assert lp.wa_link("0034 612 345 678") == "https://wa.me/34612345678"  # 00 prefix
    assert lp.wa_link(None) is None
    assert lp.wa_link("n/a") is None


# ---------------------------------------------------------------------------
# Composition (rule-based v1)
# ---------------------------------------------------------------------------

def test_johan_opener_references_his_answers():
    cfg, lead, score, rec = johan_pipeline()
    opener = lp.RuleComposer(cfg).opener(lead, score, rec)
    low = opener.lower()
    assert "johan" in low
    assert "v-taper" in low          # his goal, his words
    assert "home" in low             # no-gym reframed as home programme
    assert "deposit" in low          # September handled with the deposit play
    assert "september" in low


def test_johan_followup_schedule_24h_72h_7d():
    cfg, lead, score, _ = johan_pipeline()
    fus = lp.RuleComposer(cfg).followups(lead, score, date.fromisoformat(JOHAN_DATE))
    assert [d for _, d, _ in fus] == [date(2026, 7, 8), date(2026, 7, 10), date(2026, 7, 14)]
    assert all(text for _, _, text in fus)


def test_johan_closer_and_coach_sections():
    cfg, lead, score, rec = johan_pipeline()
    comp = lp.RuleComposer(cfg)
    closer = comp.closer_brief(lead, score, rec)
    assert '"Can I just start in September?"' in closer
    assert "puffy nipples" in closer          # emotional driver in his own words
    assert "Do NOT promise" in closer
    coach = comp.coach_preview(lead, score, rec).lower()
    assert "bodyweight" in coach and "band" in coach
    assert "lat" in coach                     # v-taper bias
    assert "never diagnose" in coach and "gp" in coach
    assert "beginner" in coach                # Nothing selected -> beginner signal


# ---------------------------------------------------------------------------
# CLI end-to-end
# ---------------------------------------------------------------------------

def test_cli_johan_full_pack(tmp_path):
    rc, leads = run_cli(tmp_path, FIX / "johan.txt", "--date", JOHAN_DATE)
    assert rc == 0
    pack = leads / f"{JOHAN_DATE}-johan.md"
    assert pack.exists()
    text = pack.read_text(encoding="utf-8")
    assert text.startswith("⚡ NEXT:")
    assert "Kickstart-September + deposit" in text
    assert "Future-Hot" in text and "resurrection 2026-08-15" in text
    assert "https://wa.me/2348143514237" in text
    assert "mailto:hushed752@gmail.com" in text
    for heading in ("## 🎯 Score", "## 📦 Package", "## 📲 Setter", "## ☎️ Closer",
                    "## 🏋️ Coach preview", "## 📋 Raw answers"):
        assert heading in text, f"missing section: {heading}"
    assert lp.MISSING not in text             # complete form -> nothing missing
    assert (leads / "INDEX.md").exists()
    assert f"{JOHAN_DATE}-johan.md" in (leads / "INDEX.md").read_text(encoding="utf-8")


def test_cli_missing_fields_partial_pack(tmp_path):
    rc, leads = run_cli(tmp_path, FIX / "missing-fields.txt", "--date", JOHAN_DATE)
    assert rc == 0
    pack = leads / f"{JOHAN_DATE}-sam-carter.md"
    text = pack.read_text(encoding="utf-8")
    assert lp.MISSING in text
    assert "⚠️" in text


def test_cli_disqualified_routes_to_decline(tmp_path):
    rc, leads = run_cli(tmp_path, FIX / "disqualified.txt", "--date", JOHAN_DATE)
    assert rc == 0
    text = (leads / f"{JOHAN_DATE}-liam.md").read_text(encoding="utf-8")
    assert "DISQUALIFIED" in text
    assert "decline" in text.lower()
    assert "18+" in text                      # polite decline rendered
    assert "## ☎️ Closer" not in text         # no call brief for declines


def test_cli_malformed_input_partial_pack_and_warning(tmp_path, capsys):
    bad = tmp_path / "garbage.txt"
    bad.write_text("hello, this is not a form submission at all\njust some words\n", encoding="utf-8")
    rc, leads = run_cli(tmp_path, bad, "--date", JOHAN_DATE)
    assert rc == 0                            # never crash
    out = capsys.readouterr().out
    assert "⚠️" in out and "recognisable" in out
    packs = list(leads.glob("*unknown-lead*.md"))
    assert len(packs) == 1
    assert lp.MISSING in packs[0].read_text(encoding="utf-8")


def test_cli_duplicate_email_appends_suffix_and_flags(tmp_path):
    first = tmp_path / "johan1.txt"
    second = tmp_path / "johan2.txt"
    first.write_text(read_fix("johan.txt"), encoding="utf-8")
    second.write_text(read_fix("johan.txt") + "\nP.S. still keen, following up\n", encoding="utf-8")
    rc1, leads = run_cli(tmp_path, first, "--date", JOHAN_DATE)
    rc2, _ = run_cli(tmp_path, second, "--date", JOHAN_DATE)
    assert rc1 == rc2 == 0
    dup = leads / f"{JOHAN_DATE}-johan-2.md"
    assert dup.exists()
    text = dup.read_text(encoding="utf-8")
    assert "RE-APPLICATION" in text
    assert f"previously {JOHAN_DATE}-johan.md" in text


def test_cli_all_skips_already_processed(tmp_path, capsys):
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    shutil.copy(FIX / "johan.txt", inbox / "johan.txt")
    shutil.copy(FIX / "missing-fields.txt", inbox / "sam.txt")
    rc1, leads = run_cli(tmp_path, "--all", "--inbox", inbox, "--date", JOHAN_DATE)
    assert rc1 == 0
    assert len(list(leads.glob("2026-*.md"))) == 2
    capsys.readouterr()
    rc2, _ = run_cli(tmp_path, "--all", "--inbox", inbox, "--date", JOHAN_DATE)
    assert rc2 == 0
    out = capsys.readouterr().out
    assert out.count("already processed") == 2
    assert len(list(leads.glob("2026-*.md"))) == 2   # no duplicate packs


def test_index_preserves_hand_edited_status(tmp_path):
    rc, leads = run_cli(tmp_path, FIX / "johan.txt", "--date", JOHAN_DATE)
    index = leads / "INDEX.md"
    edited = index.read_text(encoding="utf-8").replace("| New |", "| Booked ✅ |", 1)
    index.write_text(edited, encoding="utf-8")
    # processing another lead regenerates INDEX.md
    run_cli(tmp_path, FIX / "missing-fields.txt", "--date", JOHAN_DATE)
    text = index.read_text(encoding="utf-8")
    johan_row = next(l for l in text.splitlines() if f"{JOHAN_DATE}-johan.md" in l)
    assert "Booked ✅" in johan_row
    sam_row = next(l for l in text.splitlines() if "sam-carter" in l)
    assert sam_row.strip().startswith("| New |")


def test_prices_come_from_config_not_code(tmp_path):
    cfg_dir = tmp_path / "config"
    shutil.copytree(CFG, cfg_dir)
    pkg_file = cfg_dir / "packages.yaml"
    pkg = yaml.safe_load(pkg_file.read_text(encoding="utf-8"))
    pkg["packages"]["kickstart"]["price"] = 725
    pkg["deposit"]["amount"] = 150
    pkg_file.write_text(yaml.safe_dump(pkg, allow_unicode=True), encoding="utf-8")
    rc, leads = run_cli(tmp_path, FIX / "johan.txt", "--date", JOHAN_DATE, config=cfg_dir)
    assert rc == 0
    text = (leads / f"{JOHAN_DATE}-johan.md").read_text(encoding="utf-8")
    assert "£725" in text and "£150" in text
    assert "£650" not in text


def test_llm_flag_is_a_seam_not_a_feature(tmp_path, capsys):
    rc, _ = run_cli(tmp_path, FIX / "johan.txt", "--llm")
    assert rc == 2
    assert "v3" in capsys.readouterr().out
