# bullshit-meter

[![bullshit-meter: Pitch 0/10](https://img.shields.io/badge/bullshit--meter-Pitch%200%2F10-brightgreen)](examples/self.card.txt)

A Claude Code skill that checks a skill or agent repo in two ways:

- **Pitch**: how far the README runs ahead of what the repo contains. 0 to 10, higher is worse.
- **Effect**: whether a skill changes an agent's output. Better, worse, no difference shown, or too few pairs to say.

The model finds claims and quotes them. `meter.py` checks every quote against the files and does the scoring, so the model never picks the number. A clean score is as much a result as a bad one.

A Pitch takes a few minutes and one to three million tokens, most of them cached re-reads. An Effect test is 18 sessions and 18 judgements.

The essay behind it, with results for twelve skills: [The Bullshit Meter: Does That Skill Make Your Agent Any Better?](https://halfbaked.berkem.xyz/the-bullshit-meter-does-that-skill-make-your-agent-any-better/)

## It grades itself

This is the card for this repo's own README at its first public commit, made by three audits on Claude Fable 5.2. The file is `examples/self.card.txt`.

```
berkempeker/bullshit-meter @ 6ff65387d7    rubric v0.6 · meter 0.6 · claude-fable-5-2 · 2026-12-30

Pitch    0/10  (3 runs combined)
         the repo contradicts 0 of 27-35 claims checked; rejected quotes 0
         README.md is 5 KB, about 3 min to read
Effect   not run

Limits the authors state themselves (not scored)
  "Only tested with Claude Code, and only run end to end on macOS."  README.md  [3/3 runs]
  "Nothing from an audited repo is run, so install steps are judged by..."  README.md  [1/3 runs]
  "Pitch does not catch what a README leaves out, and it needs files t..."  README.md  [1/3 runs]
  "Other formats are not found."  README.md  [1/3 runs]
  "Effect holds for the tasks and model tested, not for everything a s..."  README.md  [1/3 runs]
  "Nothing enforces it."  README.md  [1/3 runs]

Not checked / caveats
  Install command was not run, and whether the GitHub repo is public was not checked
  The example score command and the unit tests were not run
  Token cost of six runs on Sonnet 5.6 and Opus 5.6: no run logs in the repo
  That the tests pass on Linux, and the macOS end-to-end run
  That scores from different models differ as described
```

## Install

```
git clone https://github.com/berkempeker/bullshit-meter ~/.claude/skills/bullshit-meter
```

Needs git and Python 3.9 or later (standard library only). For one project only, clone into that project's `.claude/skills/` instead.

## Use

In Claude Code:

```
Score this repo's claims: <link to the repo>
```

It clones the repo, reads it without running anything from it, and prints a card. This one has findings:

```
example/turbo-agent    rubric v0.6 · meter 0.6 · example-model · 2026-12-30

Pitch    4.5/10  (3 runs combined)
         the repo contradicts 3 of 6 claims checked; rejected quotes 0
         README.md is 380 characters, about 1 min to read
Effect   not run

Findings
  core function needs a paid product  [3/3 runs]
      "The dashboard requires a TurboCloud workspace."  README.md
      Stated openly, but the dashboard is the headline screenshot.
  name claims autonomy the repo does not have  [3/3 runs]
      "The self-driving growth engine for Claude Code."  README.md
      The skill is one instruction that runs one script.
  claimed feature is not in the repo  [3/3 runs]
      "Automatic publishing to your CMS"  README.md
      No publishing code or CMS client in the repo.
  headline number has no base or source  [3/3 runs]
      "Make your agent 10x smarter in one line."  README.md
      No benchmark, task set or baseline anywhere in the repo.

Limits the authors state themselves (not scored)
  "The schedule templates have not been run live from this repository."  README.md  [3/3 runs]

Not checked / caveats
  Install command was not run
  No live run against a real site
```

That card is from the made-up repo in `examples/`, which has no commit of its own; a real card has the commit after the name. To print it yourself, from `examples/`:

```
python3 ../meter.py score --repo fixture-repo --pitch pitch.example.json pitch.example.json pitch.example.json
```

A Pitch on a normal README starts three audit subagents and usually a fourth to check what they disagreed on. It is not cheap: six such runs on Sonnet 5.6 and Opus 5.6 took between 0.9 and 2.9 million tokens each, most of them cached re-reads, for READMEs of 14 to 28 KB.

For Effect, ask it to test whether a skill changes the output. It runs the same tasks with and without the skill in fresh sessions and has blind judges compare the pairs. The standard test is 18 sessions and 18 judgements, and the method is in `references/effect.md`.

## How the scores are made

- **Pitch**: three independent audits list the README's claims. A finding counts if two audits agree on it or a separate checker confirms it. Types, definitions, weights and caps are in `rubric.json`. A very long README adds up to one point; the sizes that rule is based on are in `data/readme-sizes.txt`.
- **Effect**: says better or worse only when a skill that did nothing would give that split less than 5% of the time, and needs at least six pairs to say anything.

## Limits

- Scores compare only when made the same way: same rubric version, same script version, same model, three runs. Every card prints all four. Treat Pitch differences under one point as noise. Scores from different models do not compare at all: one model can list several times as many claims as another and find problems the other does not, so compare a model's scores only with its own.
- Nothing from an audited repo is run, so install steps are judged by reading.
- Pitch does not catch what a README leaves out, and it needs files to check claims against.
- Pitch reads the README at the top of the repo: Markdown, reStructuredText, AsciiDoc, plain text or no extension. Other formats are not found. Long READMEs are cut on Markdown headings; other formats are cut on blank lines.
- Effect holds for the tasks and model tested, not for everything a skill does.
- The audits are told not to read each other's files or use the web. Nothing enforces it.
- Only tested with Claude Code, and only run end to end on macOS. The script's tests also pass on Linux. Windows is untested.

## Badge

If you scored your repo, you can show the result. Change the score and link the badge to your card:

```
[![bullshit-meter: Pitch 0/10](https://img.shields.io/badge/bullshit--meter-Pitch%200%2F10-brightgreen)](link-to-your-card)
```

A score means something only with its card, so always link one: the card has the commit, the rubric version and the model.

## Score my repo

Want a repo scored, yours or one you are about to install? [Open an issue](https://github.com/berkempeker/bullshit-meter/issues/new?template=score-my-repo.yml) with the link. The card is posted in the issue.

## Tests

```
python3 -m unittest discover -s tests
```

## License

MIT
