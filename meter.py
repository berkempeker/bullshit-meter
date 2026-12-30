#!/usr/bin/env python3
"""bullshit-meter

The agent finds claims and quotes them. This script checks that every quote
exists in the repo it names, throws out the ones that do not, and does the
arithmetic. The model never picks the score.

  meter.py readme REPO_DIR
  meter.py sections README.md [--max-chars 30000]
  meter.py candidates --repo DIR --pitch RUN RUN2 RUN3
  meter.py score --repo DIR --pitch RUN [RUN2 RUN3] [--checks VERDICTS.json] [--effect EFFECT.json] [--json]
  meter.py score --effect EFFECT.json
  meter.py blind RUNS_DIR KEY.json OUT_DIR
  meter.py collect ROUND_DIR [ROUND_DIR ...] --skill NAME --model MODEL

Pitch: 0 to 10, higher means more bullshit. Each RUN is one independent audit:
a findings file, or a folder of findings files (one per README section) that
are scored together. The standard is three runs: their findings are combined, a
finding two runs agree on counts, and the rest (listed by `candidates`) count
only if a separate check confirms them, passed in with --checks.
Effect: with/without pairs, turned into wins, losses, cost and a label. The label
says better or worse only when chance alone would rarely give that split.

Input shapes are shown in examples/.
"""
import argparse
import json
import math
import random
import re
import shutil
import statistics
import sys
from datetime import date
from pathlib import Path

VERSION = "0.6"  # of this script; the rubric carries its own version
HERE = Path(__file__).resolve().parent
MIN_QUOTE = 8  # characters; shorter quotes match almost anything
HEADING = re.compile(r"^(#{1,6})\s+(.*)")
FENCE = re.compile(r"^\s*(```|~~~)")


def norm(text):
    return " ".join(text.split())


def read_json(path, what="file"):
    """Load a JSON object from a file, or stop with one line that names the file."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except OSError as e:
        sys.exit(f"cannot read {what} {path}: {e.strerror or e}")
    except ValueError as e:
        sys.exit(f"{what} {path} is not valid JSON: {e}")
    if not isinstance(data, dict):
        sys.exit(f"{what} {path} must hold a JSON object, not a {type(data).__name__}")
    return data


README_EXTS = [".md", ".markdown", ".mdx", ".rst", ".txt", ".adoc", ""]


def find_readme(repo):
    """Name of the README at the top of the repo, whatever its case or extension, or None.

    Markdown comes first, then the other extensions in README_EXTS order.
    """
    repo = Path(repo)
    if not repo.is_dir():
        return None
    found = [f for f in sorted(repo.iterdir(), key=lambda f: f.name)
             if f.is_file() and f.stem.lower() == "readme" and f.suffix.lower() in README_EXTS]
    found.sort(key=lambda f: (README_EXTS.index(f.suffix.lower()), f.name != "README.md"))
    return found[0].name if found else None


# ---------------------------------------------------------------- sections

def split_sections(text, max_chars=30000):
    """Cut a README into consecutive line ranges of at most max_chars each.

    Cuts fall on headings where possible (shallowest level first), then on
    blank lines. The same file and limit always give the same sections, so
    every audit run covers the same claims.
    """
    lines = text.splitlines()
    if not lines:
        return []

    headings = {}  # line index -> level, ignoring headings inside code fences
    in_fence = False
    for i, line in enumerate(lines):
        if FENCE.match(line):
            in_fence = not in_fence
        elif not in_fence:
            m = HEADING.match(line)
            if m:
                headings[i] = len(m.group(1))

    def size(a, b):
        return sum(len(lines[i]) + 1 for i in range(a, b))

    def cut(a, b, level):
        """Split lines[a:b] into pieces, each within max_chars if it can be."""
        if size(a, b) <= max_chars:
            return [(a, b)]
        while level <= 6:
            starts = [i for i in range(a + 1, b) if headings.get(i) == level]
            if starts:
                bounds = [a] + starts + [b]
                pieces = []
                for x, y in zip(bounds, bounds[1:]):
                    pieces += cut(x, y, level + 1)
                return pieces
            level += 1
        blanks = [i for i in range(a + 1, b) if not lines[i - 1].strip()]
        bounds = [a] + blanks + [b]
        return list(zip(bounds, bounds[1:]))

    packed = []
    for a, b in cut(0, len(lines), 1):
        if packed and size(packed[-1][0], b) <= max_chars:
            packed[-1] = (packed[-1][0], b)
        else:
            packed.append((a, b))

    out = []
    for n, (a, b) in enumerate(packed, 1):
        first = next((HEADING.match(lines[i]).group(2).strip() for i in range(a, b) if i in headings), "")
        out.append({"id": f"s{n}", "start": a + 1, "end": b, "chars": size(a, b), "heading": first})
    return out


# ------------------------------------------------------------------- pitch

def quote_in(repo, rel_file, quote, lines=None):
    """Return None if the quote is in the file, else the reason it is not.

    lines=(start, end) limits the search to that 1-based inclusive range.
    """
    if not rel_file or not quote:
        return "missing file or quote"
    if len(norm(quote)) < MIN_QUOTE:
        return f"quote shorter than {MIN_QUOTE} characters"
    repo = Path(repo).resolve()
    path = (repo / rel_file).resolve()
    if repo != path and repo not in path.parents:
        return "path is outside the repo"
    if not path.is_file():
        return "file not found"
    text = path.read_text(encoding="utf-8", errors="replace")
    if norm(quote) not in norm(text):
        return "quote not found in file"
    if lines:
        part = "\n".join(text.splitlines()[lines[0] - 1:lines[1]])
        if norm(quote) not in norm(part):
            return f"quote is outside the assigned section (lines {lines[0]}-{lines[1]})"
    return None


def verify(run, repo, rubric):
    """Check every quote in one findings file. Returns (kept, rejected)."""
    types = rubric["types"]
    section = run.get("section") or {}
    prefix = f"{section['id']}." if section.get("id") else ""
    kept, rejected = [], []
    for claim in run.get("claims", []):
        cid = prefix + str(claim.get("id", "?"))
        in_section = section.get("file") and claim.get("file") == section["file"]
        span = (section["start"], section["end"]) if in_section else None
        why = quote_in(repo, claim.get("file"), claim.get("quote"), span)
        ev = claim.get("evidence") or {}
        if not why and ev.get("file") and ev.get("quote"):
            ev_why = quote_in(repo, ev["file"], ev["quote"])
            why = f"evidence: {ev_why}" if ev_why else None
        if not why and claim.get("finding") and claim["finding"] not in types:
            why = f"unknown finding type {claim['finding']!r}"
        if why:
            rejected.append({"id": cid, "reason": why})
        else:
            kept.append({**claim, "id": cid})
    return kept, rejected


def same_finding(a, b):
    """Two quotes of one type in one file are the same finding when one contains the other."""
    qa, qb = norm(a["quote"]), norm(b["quote"])
    return a["finding"] == b["finding"] and a["file"] == b["file"] and (qa in qb or qb in qa)


def tally(kept, rejected, rubric, not_checked=()):
    types = rubric["types"]
    if not kept:
        return {"valid": False, "score": None, "kept": 0, "rejected": rejected,
                "findings": [], "limits": [], "points": {}}
    tagged, repeats = [], 0
    for c in kept:
        if not c.get("finding"):
            continue
        if any(same_finding(c, t) for t in tagged):
            repeats += 1  # the same claim reported twice in one run counts once
        else:
            tagged.append(c)
    # A type with weight 0 is a limit the authors state themselves: listed, not scored.
    findings = [c for c in tagged if types[c["finding"]]["weight"] > 0]
    limits = [c for c in tagged if types[c["finding"]]["weight"] == 0]
    points = {}
    for name, spec in types.items():
        n = sum(1 for c in findings if c["finding"] == name)
        if n:
            points[name] = min(spec["cap"], n * spec["weight"])
    return {
        "valid": True,
        "score": round(min(rubric["max"], sum(points.values())), 1),
        "kept": len(kept),
        "supported": sum(1 for c in kept if c.get("verdict") == "supported"),
        "contradicted": sum(1 for c in kept if c.get("verdict") == "unsupported"),
        "rejected": rejected,
        "repeats": repeats,
        "findings": findings,
        "limits": limits,
        "points": points,
        "not_checked": list(not_checked),
    }


def score_pitch(run, repo, rubric):
    """Score one findings file."""
    kept, rejected = verify(run, repo, rubric)
    return tally(kept, rejected, rubric, run.get("not_checked", []))


def load_run(path):
    """A run is one findings file, or a folder of them (one per README section)."""
    p = Path(path)
    files = sorted(p.glob("*.json")) if p.is_dir() else [p]
    if not files:
        sys.exit(f"no findings files in {path}")
    return [read_json(f, "findings file") for f in files]


def score_run(parts, repo, rubric):
    """Score one run made of one or more findings files."""
    kept, rejected, not_checked = [], [], []
    for part in parts:
        k, r = verify(part, repo, rubric)
        kept += k
        rejected += r
        for item in part.get("not_checked", []):
            if item not in not_checked:
                not_checked.append(item)
    return tally(kept, rejected, rubric, not_checked)


def merge_across_runs(valid, field):
    """Runs quote the same claim with slightly different spans ("8x clicks" vs
    "8x clicks over 4 weeks"), so overlapping quotes count as one finding."""
    merged = []
    for i, r in enumerate(valid):
        for c in r[field]:
            quote = norm(c["quote"])
            for entry in merged:
                if same_finding(entry, c):
                    entry["run_ids"].add(i)
                    if len(quote) < len(entry["quote"]):
                        entry["quote"] = quote
                    break
            else:
                merged.append({"finding": c["finding"], "quote": quote, "file": c["file"],
                               "note": c.get("note", ""), "run_ids": {i}})
    for entry in merged:
        entry["runs"] = len(entry.pop("run_ids"))
    return merged


def combine_pitch(results):
    """Fold several runs on the same repo into one result with a range."""
    valid = [r for r in results if r["valid"]]
    if not valid:
        return {"valid": False, "runs": len(results), "rejected": sum(len(r["rejected"]) for r in results)}
    scores = [r["score"] for r in valid]
    median = statistics.median(scores)
    findings = merge_across_runs(valid, "findings")
    limits = merge_across_runs(valid, "limits")
    # Caveats come from the run that sits at the median, not the union of all runs.
    middle = min(valid, key=lambda r: abs(r["score"] - median))
    return {
        "valid": True,
        "runs": len(results),
        "valid_runs": len(valid),
        "score": median,
        "low": min(scores),
        "high": max(scores),
        "claims_kept": [r["kept"] for r in valid],
        "claims_supported": [r["supported"] for r in valid],
        "claims_contradicted": [r["contradicted"] for r in valid],
        "rejected": sum(len(r["rejected"]) for r in results),
        "rejected_detail": [x for r in results for x in r["rejected"]],
        "findings": sorted(findings, key=lambda f: (-f["runs"], f["finding"])),
        "limits": sorted(limits, key=lambda f: -f["runs"]),
        "not_checked": middle.get("not_checked", []),
    }


# ------------------------------------------------- combine, then confirm

def measure_readme(repo, rubric, file=None):
    """Size of the README, measured by the script. Returns None if the rubric has no size rule.

    file is the audited file when it is not the one the rubric names, such as
    the README of one skill inside a larger repo.
    """
    rule = rubric.get("size")
    if not rule:
        return None
    file = file or rule.get("file", "README.md")
    path = Path(repo) / file
    if not path.is_file():
        file = find_readme(repo)  # README.rst, readme.md and the like
        if not file:
            return None
        path = Path(repo) / file
    text = path.read_text(encoding="utf-8", errors="replace")
    chars, words = len(text), len(text.split())
    hit = None
    for tier in sorted(rule["tiers"], key=lambda t: t["min_chars"]):
        if chars >= tier["min_chars"]:
            hit = tier
    return {"file": file, "chars": chars, "words": words,
            "minutes": max(1, round(words / rule.get("wpm", 230))),
            "points": hit["points"] if hit else 0, "note": hit["note"] if hit else "",
            "sample": rule.get("sample", "")}


def cluster_id(file, quote):
    import hashlib
    return "k" + hashlib.sha1(f"{file}\n{quote}".encode()).hexdigest()[:8]


def line_of(repo, rel_file, quote, cache):
    """1-based number of the first line that holds the quote, or None."""
    if repo is None:
        return None
    if rel_file not in cache:
        path = Path(repo) / rel_file
        cache[rel_file] = ([norm(x) for x in path.read_text(encoding="utf-8", errors="replace").splitlines()]
                           if path.is_file() else [])
    for n, line in enumerate(cache[rel_file], 1):
        if quote in line:
            return n
    return None


def cluster_findings(valid, repo=None):
    """Group scored findings from several runs by the line they quote, whatever type each run gave.

    Two quotes belong together when one contains the other, or when they sit
    on the same line of the same file (runs often quote different stretches
    of one line).
    """
    clusters, cache = [], {}
    for i, r in enumerate(valid):
        for c in r["findings"]:
            quote = norm(c["quote"])
            line = line_of(repo, c["file"], quote, cache)
            for k in clusters:
                same_line = line is not None and line in k["lines"]
                if k["file"] == c["file"] and (same_line or quote in k["quote"] or k["quote"] in quote):
                    k["by_run"].setdefault(i, c["finding"])
                    if len(quote) < len(k["quote"]):
                        k["quote"] = quote
                    k["notes"].append(c.get("note", ""))
                    k["aliases"].add(cluster_id(c["file"], quote))
                    if line is not None:
                        k["lines"].add(line)
                    if c.get("evidence"):
                        k["evidence"].append(c["evidence"])
                    break
            else:
                clusters.append({"file": c["file"], "quote": quote, "by_run": {i: c["finding"]},
                                 "notes": [c.get("note", "")], "aliases": {cluster_id(c["file"], quote)},
                                 "lines": {line} if line is not None else set(),
                                 "evidence": [c["evidence"]] if c.get("evidence") else []})
    for k in clusters:
        k["id"] = cluster_id(k["file"], k["quote"])
        types = set(k["by_run"].values())
        k["runs"] = len(k["by_run"])
        k["agreed"] = k["runs"] >= 2 and len(types) == 1
        k["types"] = sorted(types)
    return sorted(clusters, key=lambda k: (k["file"], k["quote"]))


def confirm_pitch(results, repo, rubric, verdicts=None, file=None):
    """Combine the findings of several runs, then keep what is agreed or confirmed.

    A finding counts when two or more runs report it under the same type. A
    finding from a single run, or one the runs typed differently, counts only
    if a separate check confirmed it (verdicts). Without verdicts those stay
    pending and the score is provisional.
    """
    valid = [r for r in results if r["valid"]]
    if not valid:
        return {"valid": False, "runs": len(results), "rejected": sum(len(r["rejected"]) for r in results)}
    types = rubric["types"]
    by_id = {v["id"]: v for v in (verdicts or {}).get("verdicts", [])}
    counted, pending, dropped = [], [], []

    def keep(k, finding, tag):
        counted.append({"id": k["id"], "aliases": sorted(k["aliases"]), "finding": finding, "quote": k["quote"], "file": k["file"],
                        "note": next((n for n in k["notes"] if n), ""), "runs": k["runs"], "tag": tag})

    clusters = cluster_findings(valid, repo)
    for k in clusters:
        if k["agreed"]:
            keep(k, k["types"][0], f"{k['runs']}/{len(valid)} runs")
    held = []
    for k in clusters:
        if k["agreed"]:
            continue
        # A verdict may name the cluster by any of the quotes merged into it.
        found = [by_id[a] for a in sorted(k["aliases"]) if a in by_id]
        v = (next((x for x in found if x.get("confirm") and not x.get("same_as")), None)
             or next((x for x in found if x.get("confirm")), None)
             or (found[0] if found else None))
        if v is None:
            pending.append(k)
            continue
        if not v.get("confirm"):
            dropped.append({"id": k["id"], "quote": k["quote"], "file": k["file"], "reason": v.get("reason", "not confirmed")})
            continue
        finding = v.get("finding")
        why = None
        if finding not in types or types[finding]["weight"] <= 0:
            why = f"check named an unusable type {finding!r}"
        ev = v.get("evidence") or {}
        if not why and ev.get("file") and ev.get("quote"):
            ev_why = quote_in(repo, ev["file"], ev["quote"])
            why = f"check evidence: {ev_why}" if ev_why else None
        if why:
            dropped.append({"id": k["id"], "quote": k["quote"], "file": k["file"], "reason": why})
        else:
            held.append((k, v, finding))
    # A confirmed finding that restates one already counted is listed with it, not scored again.
    for k, v, finding in sorted(held, key=lambda h: bool(h[1].get("same_as"))):
        target = v.get("same_as")
        if target and any(target in c["aliases"] for c in counted if c["id"] != k["id"]):
            dropped.append({"id": k["id"], "quote": k["quote"], "file": k["file"],
                            "reason": "same problem as \"%s\", counted once" % short(next(c["quote"] for c in counted if target in c["aliases"] and c["id"] != k["id"]))})
            continue
        disputed = len(k["types"]) > 1
        keep(k, finding, f"{k['runs']}/{len(valid)} runs, " + ("type settled by check" if disputed else "confirmed by check"))

    points = {}
    for name, spec in types.items():
        n = sum(1 for c in counted if c["finding"] == name)
        if n:
            points[name] = min(spec["cap"], n * spec["weight"])
    size = measure_readme(repo, rubric, file)
    total = sum(points.values()) + (size["points"] if size else 0)
    limits = merge_across_runs(valid, "limits")
    return {
        "valid": True, "mode": "confirmed",
        "runs": len(results), "valid_runs": len(valid),
        "score": round(min(rubric["max"], total), 1),
        "provisional": bool(pending),
        "points": points,
        "size": size,
        "claims_kept": [r["kept"] for r in valid],
        "claims_supported": [r["supported"] for r in valid],
        "claims_contradicted": [r["contradicted"] for r in valid],
        "rejected": sum(len(r["rejected"]) for r in results),
        "rejected_detail": [x for r in results for x in r["rejected"]],
        "findings": sorted(counted, key=lambda f: (-f["runs"], f["finding"])),
        "pending": [{"id": k["id"], "quote": k["quote"], "file": k["file"], "types": k["types"]} for k in pending],
        "dropped": dropped,
        "limits": sorted(limits, key=lambda f: -f["runs"]),
        "not_checked": max(valid, key=lambda r: len(r.get("not_checked", []))).get("not_checked", []),
    }


def candidates(results, rubric, repo=None):
    """What a checker needs: the findings awaiting a check, and the ones already agreed."""
    valid = [r for r in results if r["valid"]]
    clusters = cluster_findings(valid, repo)
    def item(k):
        return {"id": k["id"], "file": k["file"], "quote": k["quote"], "proposed_types": k["types"],
                "notes": [n for n in dict.fromkeys(k["notes"]) if n], "evidence": k["evidence"]}
    return {"rubric": rubric["version"],
            "to_check": [item(k) for k in clusters if not k["agreed"]],
            "already_agreed": [{"id": k["id"], "file": k["file"], "quote": k["quote"], "finding": k["types"][0]}
                               for k in clusters if k["agreed"]]}


# ------------------------------------------------------------------ effect

def task_outcome(task):
    """with, without or tie for one pair. Judges who disagree make a tie."""
    picks = {j["pick"] for j in task.get("judges", [])}
    return picks.pop() if len(picks) == 1 else "tie"


def median_ratio(tasks, with_key, without_key):
    ratios = []
    for t in tasks:
        cost = t.get("cost") or {}
        a, b = cost.get(with_key), cost.get(without_key)
        if a and b:
            ratios.append(a / b)
    return round(statistics.median(ratios), 1) if ratios else None


MIN_PAIRS = 6  # with fewer, even a clean sweep is not rare enough to rule out chance
CHANCE = 0.05


def sign_test(wins, losses):
    """How often a skill that does nothing would split the untied pairs at least this unevenly."""
    n = wins + losses
    if not n:
        return 1.0
    tail = sum(math.comb(n, i) for i in range(min(wins, losses) + 1))
    return min(1.0, 2 * tail / 2 ** n)


def score_effect(effect):
    tasks = effect.get("tasks", [])
    if not tasks:
        return {"valid": False}
    outcomes = [task_outcome(t) for t in tasks]
    wins, losses, ties = outcomes.count("with"), outcomes.count("without"), outcomes.count("tie")
    chance = sign_test(wins, losses)
    if len(tasks) < MIN_PAIRS:
        label = "too few pairs to say"
    elif chance < CHANCE:
        label = "better" if wins > losses else "worse"
    else:
        label = "no difference shown"

    # Rounds of one task are not independent, so also show how many tasks lean each way.
    lean = {}
    for t, o in zip(tasks, outcomes):
        lean[t.get("id")] = lean.get(t.get("id"), 0) + {"with": 1, "without": -1, "tie": 0}[o]
    leaning = [sum(v > 0 for v in lean.values()), sum(v < 0 for v in lean.values()), sum(v == 0 for v in lean.values())]

    judged = [t for t in tasks if len(t.get("judges", [])) >= 2]
    agreed = sum(1 for t in judged if len({j["pick"] for j in t["judges"]}) == 1)

    adherence = {}
    for t in tasks:
        key = t.get("adherence", "unknown")
        adherence[key] = adherence.get(key, 0) + 1

    return {
        "valid": True,
        "skill": effect.get("skill"),
        "model": effect.get("model"),
        "judge_model": effect.get("judge_model"),
        "pairs": len(tasks),
        "tasks": len(lean),
        "tasks_leaning": leaning,
        "chance": round(chance, 3),
        "wins": wins, "losses": losses, "ties": ties,
        "label": label,
        "judge_agreement": [agreed, len(judged)],
        "time_multiple": median_ratio(tasks, "with_ms", "without_ms"),
        "token_multiple": median_ratio(tasks, "with_tokens", "without_tokens"),
        "adherence": adherence,
        "notes": effect.get("notes", []),
    }


# -------------------------------------------------------------------- card

def span(xs):
    return f"{xs[0]:g}" if min(xs) == max(xs) else f"{min(xs):g}-{max(xs):g}"


def short(quote):
    return quote if len(quote) <= 70 else quote[:67] + "..."


def render(name, rubric, model, pitch, effect):
    out = [f"{name}    rubric v{rubric['version']} · meter {VERSION} · {model or 'model not stated'} · {date.today().isoformat()}", ""]
    confirmed = bool(pitch and pitch.get("mode") == "confirmed")
    many = bool(pitch and pitch.get("valid") and pitch["valid_runs"] > 1 and not confirmed)
    if pitch is None:
        out.append("Pitch    not run")
    elif not pitch["valid"]:
        out.append(f"Pitch    NOT VALID  (no quoted claim could be found in the repo; {pitch['rejected']} rejected)")
    else:
        if confirmed:
            rng = f"  ({pitch['valid_runs']} runs combined"
            rng += f"; provisional, {len(pitch['pending'])} findings await a check)" if pitch["provisional"] else ")"
        elif many:
            rng = f"  (range {pitch['low']:g}-{pitch['high']:g} over {pitch['valid_runs']} runs)"
        else:
            rng = "  (single run, findings not cross-checked)"
        out.append(f"Pitch    {pitch['score']:g}/{rubric['max']}{rng}")
        out.append(f"         the repo contradicts {span(pitch['claims_contradicted'])} of "
                   f"{span(pitch['claims_kept'])} claims checked; rejected quotes {pitch['rejected']}")
        size = pitch.get("size")
        if size:
            extra = f"; {size['note']} (+{size['points']:g})" if size["points"] else ""
            kb = f"{size['chars'] / 1000:.0f} KB" if size["chars"] >= 1000 else f"{size['chars']} characters"
            out.append(f"         {size['file']} is {kb}, about {size['minutes']} min to read{extra}")
    if effect is None or not effect["valid"]:
        out.append("Effect   not run")
    else:
        e = effect
        out.append(f"Effect   {e['label']}  ({e['wins']} better, {e['losses']} worse, {e['ties']} same, over {e['pairs']} pairs from {e['tasks']} tasks)")
        if e["pairs"] >= MIN_PAIRS:
            out.append(f"         a skill that did nothing would split this unevenly {e['chance']:.1%} of the time")
        if e["pairs"] > e["tasks"]:
            b, w, s = e["tasks_leaning"]
            out.append(f"         by task: {b} lean better, {w} lean worse, {s} even")
        bits = []
        if e["time_multiple"]:
            bits.append(f"{e['time_multiple']}x time")
        if e["token_multiple"]:
            bits.append(f"{e['token_multiple']}x tokens")
        if bits:
            out.append(f"         cost {', '.join(bits)}")
        a, n = e["judge_agreement"]
        if n:
            who = f" ({e['judge_model']})" if e["judge_model"] else ""
            out.append(f"         judges{who} agreed on {a} of {n} pairs")
        if set(e["adherence"]) != {"unknown"}:
            out.append("         skill used in the runs that had it: " + ", ".join(f"{k} {v}" for k, v in sorted(e["adherence"].items())))

    if pitch and pitch["valid"] and pitch["findings"]:
        out += ["", "Findings"]
        for f in pitch["findings"]:
            runs = f"  [{f['tag']}]" if confirmed else (f"  [{f['runs']}/{pitch['valid_runs']} runs]" if many else "")
            out.append(f"  {rubric['types'][f['finding']]['label']}{runs}")
            out.append(f"      \"{short(f['quote'])}\"  {f['file']}")
            if f["note"]:
                out.append(f"      {f['note']}")
    if pitch and pitch["valid"] and pitch["limits"]:
        out += ["", "Limits the authors state themselves (not scored)"]
        for f in pitch["limits"]:
            runs = f"  [{f['runs']}/{pitch['valid_runs']} runs]" if (many or confirmed) else ""
            out.append(f"  \"{short(f['quote'])}\"  {f['file']}{runs}")
    if confirmed and pitch["pending"]:
        out += ["", "Awaiting a check (not scored yet)"]
        out += [f"  {k['id']}  \"{short(k['quote'])}\"  {k['file']}" for k in pitch["pending"]]
    if confirmed and pitch["dropped"]:
        out += ["", "Checked and not scored"]
        out += [f"  \"{short(d['quote'])}\"  {d['file']}: {d['reason']}" for d in pitch["dropped"]]
    if pitch and pitch.get("rejected_detail"):
        out += ["", "Rejected, not scored"]
        out += [f"  {r['id']}: {r['reason']}" for r in pitch["rejected_detail"]]
    notes = (pitch or {}).get("not_checked", []) + ((effect or {}).get("notes", []) if effect and effect.get("valid") else [])
    if notes:
        out += ["", "Not checked / caveats"]
        out += [f"  {n}" for n in notes]
    return "\n".join(out)


# ---------------------------------------------------------------- commands

def cmd_readme(args):
    name = find_readme(args.repo)
    if not name:
        sys.exit(f"no README at the top of {args.repo}; pass the file that makes the repo's claims to `sections` yourself")
    print(name)


def cmd_sections(args):
    if not Path(args.readme).is_file():
        sys.exit(f"{args.readme} is not a file; `meter.py readme REPO_DIR` prints the README's name")
    text = Path(args.readme).read_text(encoding="utf-8", errors="replace")
    print(json.dumps(split_sections(text, args.max_chars), indent=1))


def repo_commit(repo):
    """Short hash of the checkout's HEAD, or None if the folder is not the top of a git checkout.

    A plain folder inside some other checkout (such as examples/fixture-repo)
    has no commit of its own, so it gets none.
    """
    import subprocess

    def git(*args):
        out = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, timeout=10)
        return out.stdout.strip() if out.returncode == 0 else ""
    try:
        top = git("rev-parse", "--show-toplevel")
        if not top or Path(top).resolve() != Path(repo).resolve():
            return None
        return git("rev-parse", "--short=10", "HEAD") or None
    except (OSError, subprocess.SubprocessError):
        return None


def cmd_score(args):
    rubric = read_json(args.rubric, "rubric")
    pitch = effect = None
    name = model = None
    if args.pitch:
        if not args.repo:
            sys.exit("--pitch needs --repo, the local folder the quotes are checked against")
        runs = [load_run(p) for p in args.pitch]
        results = [score_run(parts, args.repo, rubric) for parts in runs]
        file = next((p["section"]["file"] for parts in runs for p in parts if (p.get("section") or {}).get("file")), None)
        if len(results) == 1:
            pitch = combine_pitch(results)
            size = measure_readme(args.repo, rubric, file)
            if pitch["valid"] and size:
                pitch["size"] = size
                pitch["score"] = pitch["low"] = pitch["high"] = round(min(rubric["max"], pitch["score"] + size["points"]), 1)
        else:
            verdicts = read_json(args.checks, "verdicts file") if args.checks else None
            pitch = confirm_pitch(results, args.repo, rubric, verdicts, file)
        name = runs[0][0].get("target")
        # Scores are only comparable within one model, so a mix has to show on the card.
        model = " + ".join(dict.fromkeys(p["model"] for parts in runs for p in parts if p.get("model"))) or None
    if args.effect:
        raw = read_json(args.effect, "effect file")
        effect = score_effect(raw)
        name = name or raw.get("skill")
        if model and raw.get("model") and raw["model"] != model:
            model = f"Pitch {model}, Effect {raw['model']}"
        model = model or raw.get("model")
    if pitch is None and effect is None:
        sys.exit("nothing to score: pass --pitch, --effect or both")
    # --label replaces the repo's name on the card, for results published without naming the repo.
    name = args.label or name
    commit = repo_commit(args.repo) if args.repo else None
    if commit:
        name = f"{name or 'target'} @ {commit}"
    if args.json:
        print(json.dumps({"target": name, "commit": commit, "rubric": rubric["version"], "meter": VERSION, "model": model,
                          "date": date.today().isoformat(), "pitch": pitch, "effect": effect}, indent=1))
    else:
        print(render(name or "target", rubric, model, pitch, effect))


def cmd_candidates(args):
    rubric = read_json(args.rubric, "rubric")
    results = [score_run(load_run(p), args.repo, rubric) for p in args.pitch]
    print(json.dumps(candidates(results, rubric, args.repo), indent=1, ensure_ascii=False))


def cmd_blind(args):
    """Copy each task's two runs into OUT_DIR/j1 and j2 as A and B, shuffled.

    KEY.json maps run folder -> {"task": ..., "arm": "with"|"without"}.
    The letter key is written next to KEY.json, never into OUT_DIR. A run that
    left one file becomes A.ext; a run that left more becomes the folder A.
    Hidden files are left out, because .claude/ would show which side had the skill.
    """
    key = read_json(args.key, "key file")
    blind_path = Path(args.key).with_name("blind.json")
    if blind_path.exists():
        sys.exit(f"{blind_path} already exists; blinding again would lose the letters the judges saw")
    blind = {}
    tasks = sorted({v["task"] for v in key.values()})
    pairs = {}
    for task in tasks:
        runs = {v["arm"]: r for r, v in key.items() if v["task"] == task}
        if set(runs) != {"with", "without"} or sum(v["task"] == task for v in key.values()) != 2:
            sys.exit(f"task {task} needs exactly one 'with' and one 'without' run; use one key per round")
        for run in runs.values():
            if not [f for f in (Path(args.runs) / run).glob("*") if not f.name.startswith(".")]:
                sys.exit(f"run {run} (task {task}) left no files; rerun it or take the task out of the key")
        pairs[task] = runs
    for task, runs in pairs.items():
        first = random.choice(["with", "without"])
        second = "without" if first == "with" else "with"
        blind[task] = {"j1": {"A": first, "B": second}, "j2": {"A": second, "B": first}}
        for judge, letters in blind[task].items():
            dest = Path(args.out) / judge / task
            dest.mkdir(parents=True, exist_ok=True)
            for letter, arm in letters.items():
                left = [f for f in (Path(args.runs) / runs[arm]).glob("*") if not f.name.startswith(".")]
                if len(left) == 1 and left[0].is_file():
                    shutil.copy(left[0], dest / f"{letter}{left[0].suffix}")
                else:
                    shutil.copytree(Path(args.runs) / runs[arm], dest / letter, ignore=shutil.ignore_patterns(".*"))
    blind_path.write_text(json.dumps(blind, indent=1))
    print(f"blinded {len(tasks)} tasks into {args.out}; key at {blind_path}")


def collect_rounds(rounds):
    """Turn the judges' letters back into with/without. Returns (pairs, problems).

    Each round folder holds key.json, blind.json, verdicts/<task>-j1.json and
    -j2.json, and optionally usage.json: run -> {"ms", "tokens", "used"}.
    """
    pairs, problems = [], []
    for folder in rounds:
        folder = Path(folder)
        key = read_json(folder / "key.json", "key file")
        blind = read_json(folder / "blind.json", "letter key")
        usage_path = folder / "usage.json"
        usage = read_json(usage_path, "usage file") if usage_path.exists() else {}
        for task in sorted({v["task"] for v in key.values()}):
            where, judges = f"{folder} {task}", []
            for j in ("j1", "j2"):
                path = folder / "verdicts" / f"{task}-{j}.json"
                if task not in blind or not path.is_file():
                    problems.append(f"{where}: no {j} verdict")
                    continue
                try:
                    v = json.loads(path.read_text(encoding="utf-8"))
                except ValueError:
                    v = None
                if not isinstance(v, dict):
                    problems.append(f"{where}: {j} verdict is not a JSON object")
                    continue
                if v.get("pick") not in ("A", "B", "tie"):
                    problems.append(f"{where}: {j} picked {v.get('pick')!r}, not A, B or tie")
                    continue
                judges.append({"pick": blind[task][j].get(v["pick"], "tie"), "strength": v.get("strength", ""),
                               "reason": v.get("reason", "")})
            if len(judges) < 2:
                continue
            use = {v["arm"]: usage.get(r, {}) for r, v in key.items() if v["task"] == task}
            pair = {"id": task, "round": folder.name, "judges": judges,
                    "cost": {f"{arm}_{k}": use[arm][k] for arm in use for k in ("ms", "tokens") if use[arm].get(k)}}
            if "used" in use.get("with", {}):
                pair["adherence"] = "yes" if use["with"]["used"] else "no"
            if use.get("without", {}).get("used"):
                problems.append(f"{where}: the run without the skill used it")
                continue
            pairs.append(pair)
    return pairs, problems


def cmd_collect(args):
    pairs, problems = collect_rounds(args.rounds)
    if problems and not args.skip_missing:
        sys.exit("cannot collect:\n  " + "\n  ".join(problems)
                 + "\nfix these, or pass --skip-missing to leave those pairs out and say so on the card")
    notes = [f"Left out: {p}" for p in problems]
    print(json.dumps({"skill": args.skill, "model": args.model, "judge_model": args.judge_model,
                      "tasks": pairs, "notes": notes}, indent=1, ensure_ascii=False))


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("score", help="verify findings and print the card")
    s.add_argument("--repo", help="local checkout the pitch quotes are checked against")
    s.add_argument("--pitch", nargs="+", help="one findings file or folder per independent run")
    s.add_argument("--checks", help="verdicts file from the confirmation step")
    s.add_argument("--effect", help="with/without results file")
    s.add_argument("--rubric", default=str(HERE / "rubric.json"))
    s.add_argument("--label", help="show this description on the card in place of the repo's name")
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=cmd_score)
    k = sub.add_parser("candidates", help="list the findings that need a confirming check")
    k.add_argument("--repo", required=True)
    k.add_argument("--pitch", nargs="+", required=True)
    k.add_argument("--rubric", default=str(HERE / "rubric.json"))
    k.set_defaults(func=cmd_candidates)
    r = sub.add_parser("readme", help="print the name of the README at the top of a repo")
    r.add_argument("repo")
    r.set_defaults(func=cmd_readme)
    c = sub.add_parser("sections", help="cut a README into fixed sections for auditing")
    c.add_argument("readme")
    c.add_argument("--max-chars", type=int, default=30000)
    c.set_defaults(func=cmd_sections)
    b = sub.add_parser("blind", help="build blinded A/B pairs for judges")
    b.add_argument("runs")
    b.add_argument("key")
    b.add_argument("out")
    b.set_defaults(func=cmd_blind)
    e = sub.add_parser("collect", help="unblind the judges' verdicts and write the with/without results file")
    e.add_argument("rounds", nargs="+", help="one folder per round")
    e.add_argument("--skill", required=True)
    e.add_argument("--model", required=True, help="the model that did the tasks")
    e.add_argument("--judge-model")
    e.add_argument("--skip-missing", action="store_true")
    e.set_defaults(func=cmd_collect)
    args = p.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
