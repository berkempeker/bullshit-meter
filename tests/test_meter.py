import argparse, contextlib, io, json, sys, tempfile, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import meter

RUBRIC = json.loads((ROOT / "rubric.json").read_text())
REPO = ROOT / "examples" / "fixture-repo"
load = lambda name: json.loads((ROOT / "examples" / name).read_text())


class Pitch(unittest.TestCase):
    def test_valid_run_scores_from_rubric(self):
        r = meter.score_pitch(load("pitch.example.json"), REPO, RUBRIC)
        self.assertTrue(r["valid"])
        self.assertEqual(r["rejected"], [])
        # unbased 1 + name 1 + phantom 1.5 + funnel 1; the admitted limit scores 0
        self.assertEqual(r["score"], 4.5)
        self.assertEqual(r["kept"], 6)
        self.assertEqual(r["contradicted"], 3)
        self.assertEqual([c["id"] for c in r["limits"]], ["c5"])
        self.assertNotIn("c5", [c["id"] for c in r["findings"]])

    def test_fabricated_run_is_not_valid(self):
        r = meter.score_pitch(load("pitch.fabricated.json"), REPO, RUBRIC)
        self.assertFalse(r["valid"])
        reasons = {x["id"]: x["reason"] for x in r["rejected"]}
        self.assertEqual(reasons["h1"], "quote not found in file")
        self.assertEqual(reasons["h2"], "file not found")
        self.assertEqual(reasons["h3"], "path is outside the repo")

    def test_caps_and_ceiling(self):
        quotes = ["Make your agent 10x smarter in one line.", "Weekly scoreboard", "Works with any agent"]
        run = {"claims": [{"id": f"c{i}", "file": "README.md", "quote": q, "finding": "unbased_number"}
                          for i, q in enumerate(quotes)]}
        # three findings at weight 1 stop at the type's cap of 2
        self.assertEqual(meter.score_pitch(run, REPO, RUBRIC)["score"], 2.0)

    def test_bad_evidence_rejects_the_finding(self):
        run = {"claims": [{"id": "c1", "file": "README.md", "quote": "Weekly scoreboard", "finding": "phantom_feature",
                           "evidence": {"file": "skill/SKILL.md", "quote": "this text is not there"}}]}
        self.assertFalse(meter.score_pitch(run, REPO, RUBRIC)["valid"])

    def test_range_over_runs(self):
        a = meter.score_pitch(load("pitch.example.json"), REPO, RUBRIC)
        fewer = load("pitch.example.json")
        fewer["claims"] = fewer["claims"][1:]
        b = meter.score_pitch(fewer, REPO, RUBRIC)
        c = meter.combine_pitch([a, b, a])
        self.assertEqual((c["low"], c["score"], c["high"]), (3.5, 4.5, 4.5))
        self.assertEqual(c["limits"][0]["runs"], 3)
        runs = {f["finding"]: f["runs"] for f in c["findings"]}
        self.assertEqual(runs["unbased_number"], 2)
        self.assertEqual(runs["funnel"], 3)

    def test_same_claim_quoted_at_different_lengths_is_one_finding(self):
        def run(quote):
            return meter.score_pitch({"claims": [{"id": "c", "file": "README.md", "quote": quote,
                                                  "finding": "unbased_number"}]}, REPO, RUBRIC)
        c = meter.combine_pitch([run("Make your agent 10x smarter in one line."), run("10x smarter"),
                                 run("Make your agent 10x smarter")])
        self.assertEqual(len(c["findings"]), 1)
        self.assertEqual(c["findings"][0]["runs"], 3)
        self.assertEqual(c["findings"][0]["quote"], "10x smarter")

    @unittest.skipUnless((ROOT / "rubric-history").is_dir(), "old rubrics are kept locally, not in the public repo")
    def test_old_rubric_still_scores_old_files(self):
        old = json.loads((ROOT / "rubric-history" / "rubric-0.1.json").read_text())
        self.assertEqual(meter.score_pitch(load("pitch.example.json"), REPO, old)["score"], 8.0)
        v2 = json.loads((ROOT / "rubric-history" / "rubric-0.2.json").read_text())
        self.assertEqual(meter.score_pitch(load("pitch.example.json"), REPO, v2)["score"], 4.5)


class Effect(unittest.TestCase):
    def test_example(self):
        e = meter.score_effect(load("effect.example.json"))
        self.assertEqual((e["wins"], e["losses"], e["ties"]), (4, 1, 1))
        self.assertEqual((e["pairs"], e["tasks"], e["tasks_leaning"]), (6, 2, [1, 0, 1]))
        self.assertEqual(e["label"], "no difference shown")
        self.assertEqual(e["judge_agreement"], [5, 6])
        self.assertEqual((e["time_multiple"], e["token_multiple"]), (2.0, 1.5))

    def score(self, wins, losses, ties=0):
        picks = ["with"] * wins + ["without"] * losses + ["tie"] * ties
        return meter.score_effect({"tasks": [{"id": f"t{i % 3}", "judges": [{"pick": p}, {"pick": p}]}
                                             for i, p in enumerate(picks)]})

    def test_labels_need_enough_pairs_and_an_uneven_split(self):
        for split, label in {(3, 0): "too few pairs to say", (5, 0): "too few pairs to say",
                             (6, 0): "better", (8, 1): "better", (0, 9): "worse",
                             (6, 3): "no difference shown", (1, 7): "no difference shown",
                             (0, 0, 9): "no difference shown", (3, 0, 6): "no difference shown"}.items():
            self.assertEqual(self.score(*split)["label"], label, split)

    def test_chance_matches_the_sign_test(self):
        self.assertAlmostEqual(meter.sign_test(0, 9), 2 / 512)
        self.assertAlmostEqual(meter.sign_test(8, 1), 20 / 512)
        self.assertEqual(meter.sign_test(3, 3), 1.0)
        self.assertEqual(meter.sign_test(0, 0), 1.0)

    def test_rounds_of_a_task_are_one_task(self):
        e = self.score(9, 0)
        self.assertEqual((e["pairs"], e["tasks"], e["tasks_leaning"]), (9, 3, [3, 0, 0]))


class Rounds(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.runs, self.round, self.out = self.dir / "runs", self.dir / "r1", self.dir / "judge"
        self.round.mkdir()
        for run, text in (("x1", "with"), ("x2", "without")):
            (self.runs / run / ".claude").mkdir(parents=True)
            (self.runs / run / ".claude" / "skill.md").write_text("gives the side away")
            (self.runs / run / "output.md").write_text(text)
        self.key = {"x1": {"task": "t1", "arm": "with"}, "x2": {"task": "t1", "arm": "without"}}

    def blind(self):
        (self.round / "key.json").write_text(json.dumps(self.key))
        with contextlib.redirect_stdout(io.StringIO()):
            meter.cmd_blind(argparse.Namespace(runs=str(self.runs), key=str(self.round / "key.json"), out=str(self.out)))

    def judge(self, arm, judges=("j1", "j2")):
        """Write verdicts from what the judge folders hold, as a judge would."""
        (self.round / "verdicts").mkdir(exist_ok=True)
        for j in judges:
            pick = next(l for l in "AB" if (self.out / j / "t1" / f"{l}.md").read_text() == arm)
            (self.round / "verdicts" / f"t1-{j}.json").write_text(json.dumps({"pick": pick}))

    def test_blind_then_collect_gives_the_right_side_back(self):
        for arm in ("with", "without"):
            (self.round / "blind.json").unlink(missing_ok=True)
            self.blind()
            self.judge(arm)
            pairs, problems = meter.collect_rounds([self.round])
            self.assertEqual(problems, [])
            self.assertEqual(meter.task_outcome(pairs[0]), arm)

    def test_judges_never_see_hidden_files_and_get_every_file(self):
        for run in ("x1", "x2"):
            (self.runs / run / "second.md").write_text("more")
        self.blind()
        seen = {str(f.relative_to(self.out / "j1" / "t1")) for f in self.out.glob("j1/t1/**/*") if f.is_file()}
        self.assertEqual(seen, {"A/output.md", "A/second.md", "B/output.md", "B/second.md"})

    def test_blinding_twice_is_refused(self):
        self.blind()
        with self.assertRaises(SystemExit):
            self.blind()

    def test_empty_run_is_refused(self):
        (self.runs / "x2" / "output.md").unlink()
        with self.assertRaises(SystemExit):
            self.blind()

    def test_missing_verdict_and_leaked_skill_are_reported(self):
        self.blind()
        self.judge("with", judges=("j1",))
        pairs, problems = meter.collect_rounds([self.round])
        self.assertEqual((pairs, len(problems)), ([], 1))
        self.judge("with")
        (self.round / "usage.json").write_text(json.dumps({"x1": {"used": True}, "x2": {"used": True}}))
        pairs, problems = meter.collect_rounds([self.round])
        self.assertEqual(pairs, [])
        self.assertIn("without the skill used it", problems[0])

    def test_cost_and_use_are_carried_over(self):
        self.blind()
        self.judge("with")
        (self.round / "usage.json").write_text(json.dumps({"x1": {"ms": 30, "tokens": 20, "used": False}, "x2": {"ms": 10, "tokens": 10}}))
        e = meter.score_effect({"tasks": meter.collect_rounds([self.round])[0]})
        self.assertEqual((e["time_multiple"], e["token_multiple"], e["adherence"]), (3.0, 2.0, {"no": 1}))


class Sections(unittest.TestCase):
    def make(self):
        parts = ["# Title", "intro " * 40]
        for h in ("Install", "Features", "FAQ"):
            parts += [f"## {h}", f"{h} text. " * 60, "```", "# not a heading", "```", "### Detail", "more " * 50]
        return "\n".join(parts)

    def test_sections_cover_every_line_once_and_repeat(self):
        text = self.make()
        secs = meter.split_sections(text, 900)
        self.assertGreater(len(secs), 2)
        self.assertEqual(secs[0]["start"], 1)
        self.assertEqual(secs[-1]["end"], len(text.splitlines()))
        for a, b in zip(secs, secs[1:]):
            self.assertEqual(b["start"], a["end"] + 1)
        self.assertEqual(secs, meter.split_sections(text, 900))
        self.assertNotIn("not a heading", [s["heading"] for s in secs])

    def test_short_readme_is_one_section(self):
        self.assertEqual(len(meter.split_sections(self.make(), 30000)), 1)


class Runs(unittest.TestCase):
    def test_quote_outside_its_section_is_rejected(self):
        run = {"section": {"id": "s1", "file": "README.md", "start": 1, "end": 5},
               "claims": [{"id": "a", "file": "README.md", "quote": "Make your agent 10x smarter in one line.", "finding": "unbased_number"},
                          {"id": "b", "file": "README.md", "quote": "Automatic publishing to your CMS", "finding": "phantom_feature"}]}
        r = meter.score_pitch(run, REPO, RUBRIC)
        self.assertEqual(r["score"], 1.0)
        self.assertEqual(r["rejected"][0]["id"], "s1.b")
        self.assertIn("outside the assigned section", r["rejected"][0]["reason"])

    def test_sections_of_one_run_are_scored_together(self):
        s1 = {"section": {"id": "s1", "file": "README.md", "start": 1, "end": 5},
              "claims": [{"id": "a", "file": "README.md", "quote": "Make your agent 10x smarter in one line.", "finding": "unbased_number"}],
              "not_checked": ["x"]}
        s2 = {"section": {"id": "s2", "file": "README.md", "start": 6, "end": 99},
              "claims": [{"id": "a", "file": "README.md", "quote": "Automatic publishing to your CMS", "finding": "phantom_feature"}],
              "not_checked": ["x", "y"]}
        r = meter.score_run([s1, s2], REPO, RUBRIC)
        self.assertEqual(r["score"], 2.5)
        self.assertEqual(r["kept"], 2)
        self.assertEqual(r["not_checked"], ["x", "y"])

    def test_same_claim_twice_in_one_run_counts_once(self):
        run = {"claims": [{"id": "a", "file": "README.md", "quote": "Make your agent 10x smarter in one line.", "finding": "unbased_number"},
                          {"id": "b", "file": "README.md", "quote": "10x smarter", "finding": "unbased_number"}]}
        r = meter.score_pitch(run, REPO, RUBRIC)
        self.assertEqual((r["score"], r["repeats"], len(r["findings"])), (1.0, 1, 1))

    def test_precedence_lists_every_scored_type_once(self):
        scored = [n for n, spec in RUBRIC["types"].items() if spec["weight"] > 0]
        self.assertEqual(sorted(RUBRIC["precedence"]), sorted(scored))

    def test_every_type_has_a_definition(self):
        for name, spec in RUBRIC["types"].items():
            self.assertTrue(spec.get("definition"), name)


class Confirm(unittest.TestCase):
    Q1 = "Make your agent 10x smarter in one line."
    Q2 = "Automatic publishing to your CMS"
    Q3 = "Works with any agent"

    def run_with(self, *pairs):
        claims = [{"id": f"c{i}", "file": "README.md", "quote": q, "finding": t} for i, (q, t) in enumerate(pairs)]
        return meter.score_pitch({"claims": claims}, REPO, RUBRIC)

    def three(self):
        # Q1: all three agree. Q2: two runs, two different types. Q3: one run only.
        return [self.run_with((self.Q1, "unbased_number"), (self.Q2, "phantom_feature")),
                self.run_with((self.Q1, "unbased_number"), (self.Q2, "self_contradiction"), (self.Q3, "superlative")),
                self.run_with(("10x smarter", "unbased_number"))]

    def ids(self):
        c = meter.candidates(self.three(), RUBRIC)
        return {k["quote"]: k["id"] for k in c["to_check"]}, c

    def test_only_agreed_findings_count_before_the_check(self):
        r = meter.confirm_pitch(self.three(), REPO, RUBRIC)
        self.assertEqual(r["score"], 1.0)
        self.assertTrue(r["provisional"])
        self.assertEqual(len(r["pending"]), 2)
        self.assertEqual(r["findings"][0]["quote"], "10x smarter")

    def test_candidates_lists_singles_and_type_disputes(self):
        ids, c = self.ids()
        self.assertEqual(set(ids), {self.Q2, self.Q3})
        self.assertEqual(len(c["already_agreed"]), 1)
        disputed = next(k for k in c["to_check"] if k["quote"] == self.Q2)
        self.assertEqual(disputed["proposed_types"], ["phantom_feature", "self_contradiction"])

    def test_check_confirms_settles_type_and_drops(self):
        ids, _ = self.ids()
        verdicts = {"verdicts": [
            {"id": ids[self.Q2], "confirm": True, "finding": "phantom_feature"},
            {"id": ids[self.Q3], "confirm": False, "reason": "true of any markdown skill"}]}
        r = meter.confirm_pitch(self.three(), REPO, RUBRIC, verdicts)
        self.assertEqual(r["score"], 2.5)
        self.assertFalse(r["provisional"])
        tags = {f["quote"]: f["tag"] for f in r["findings"]}
        self.assertEqual(tags[self.Q2], "2/3 runs, type settled by check")
        self.assertEqual(r["dropped"][0]["reason"], "true of any markdown skill")

    def test_check_cannot_add_a_type_or_fake_evidence(self):
        ids, _ = self.ids()
        verdicts = {"verdicts": [
            {"id": ids[self.Q2], "confirm": True, "finding": "made_up"},
            {"id": ids[self.Q3], "confirm": True, "finding": "superlative",
             "evidence": {"file": "README.md", "quote": "this sentence is not in the file"}}]}
        r = meter.confirm_pitch(self.three(), REPO, RUBRIC, verdicts)
        self.assertEqual(r["score"], 1.0)
        self.assertEqual(len(r["dropped"]), 2)

    def test_restated_problem_counts_once(self):
        ids, c = self.ids()
        agreed = c["already_agreed"][0]["id"]
        verdicts = {"verdicts": [
            {"id": ids[self.Q2], "confirm": True, "finding": "phantom_feature", "same_as": agreed},
            {"id": ids[self.Q3], "confirm": False}]}
        r = meter.confirm_pitch(self.three(), REPO, RUBRIC, verdicts)
        self.assertEqual(r["score"], 1.0)
        self.assertTrue(any("counted once" in d["reason"] for d in r["dropped"]))

    def test_different_stretches_of_one_line_are_one_finding(self):
        runs = [self.run_with(("Make your agent 10x", "unbased_number")),
                self.run_with(("smarter in one line.", "unbased_number")),
                self.run_with((self.Q3, "superlative"))]
        r = meter.confirm_pitch(runs, REPO, RUBRIC)
        agreed = [f for f in r["findings"] if f["finding"] == "unbased_number"]
        self.assertEqual(len(agreed), 1)
        self.assertEqual(agreed[0]["runs"], 2)
        self.assertEqual(len(r["pending"]), 1)

    def test_size_tiers_match_the_published_sample(self):
        sizes = [int(x) for x in (ROOT / "data" / "readme-sizes.txt").read_text().split("\n") if x and not x.startswith("#")]
        self.assertEqual(len(sizes), 954)
        self.assertIn("954", RUBRIC["size"]["sample"])
        for tier, share in zip(sorted(RUBRIC["size"]["tiers"], key=lambda t: t["min_chars"]), (0.95, 0.99)):
            shorter = sum(s < tier["min_chars"] for s in sizes) / len(sizes)
            self.assertAlmostEqual(shorter, share, delta=0.002)
            self.assertIn(f"{share:.0%}", tier["note"])

    def test_readme_size_is_measured_and_tiered(self):
        small = meter.measure_readme(REPO, RUBRIC)
        self.assertEqual(small["points"], 0)
        self.assertGreater(small["words"], 20)
        tight = dict(RUBRIC, size={"file": "README.md", "tiers": [{"min_chars": 10, "points": 0.5, "note": "long"}]})
        self.assertEqual(meter.measure_readme(REPO, tight)["points"], 0.5)
        self.assertEqual(meter.measure_readme(REPO, tight, "skill/SKILL.md")["file"], "skill/SKILL.md")
        self.assertEqual(meter.confirm_pitch(self.three(), REPO, tight)["score"], 1.5)


class Card(unittest.TestCase):
    def test_a_mix_of_models_shows_on_the_card(self):
        with tempfile.TemporaryDirectory() as d:
            paths = []
            for i, model in enumerate(("model-a", "model-b")):
                path = Path(d) / f"run{i}.json"
                path.write_text(json.dumps({**load("pitch.example.json"), "model": model}))
                paths.append(str(path))
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                meter.cmd_score(argparse.Namespace(rubric=str(ROOT / "rubric.json"), pitch=paths, repo=str(REPO),
                                                   checks=None, effect=None, label=None, json=False))
            self.assertIn("model-a + model-b", out.getvalue())

    def run_score(self, *pitch, repo=REPO):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            meter.cmd_score(argparse.Namespace(rubric=str(ROOT / "rubric.json"), pitch=list(pitch), repo=str(repo),
                                               checks=None, effect=None, label=None, json=False))
        return out.getvalue()

    def test_card_names_both_versions_and_sizes_a_small_readme(self):
        card = self.run_score(str(ROOT / "examples" / "pitch.example.json"))
        self.assertIn(f"rubric v{RUBRIC['version']} · meter {meter.VERSION}", card)
        self.assertNotIn("0 KB", card)
        self.assertNotIn("0 min", card)

    def test_a_folder_inside_another_checkout_gets_no_commit(self):
        self.assertIsNone(meter.repo_commit(REPO))
        self.assertNotIn("@", self.run_score(str(ROOT / "examples" / "pitch.example.json")).splitlines()[0])


class Inputs(unittest.TestCase):
    def test_readme_is_found_whatever_its_case_or_extension(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertIsNone(meter.find_readme(d))
            (Path(d) / "readme.rst").write_text("Title\n=====\n\nIt does a thing.\n")
            self.assertEqual(meter.find_readme(d), "readme.rst")
            self.assertEqual(meter.measure_readme(d, RUBRIC)["file"], "readme.rst")
            (Path(d) / "docs.md").write_text("# other\n")
            self.assertEqual(meter.find_readme(d), "readme.rst")
        self.assertEqual(meter.find_readme(REPO), "README.md")

    def test_markdown_readme_wins_over_other_formats(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "README.txt").write_text("plain\n")
            (Path(d) / "README.md").write_text("# md\n")
            self.assertEqual(meter.find_readme(d), "README.md")

    def test_bad_json_stops_with_one_line_naming_the_file(self):
        with tempfile.TemporaryDirectory() as d:
            for name, text in (("broken.json", '{"claims": ['), ("list.json", "[]")):
                path = Path(d) / name
                path.write_text(text)
                with self.assertRaises(SystemExit) as stop:
                    meter.load_run(path)
                self.assertIn(name, str(stop.exception))
                self.assertNotIn("\n", str(stop.exception))
            with self.assertRaises(SystemExit) as stop:
                meter.read_json(Path(d) / "absent.json", "verdicts file")
            self.assertIn("absent.json", str(stop.exception))


if __name__ == "__main__":
    unittest.main()
