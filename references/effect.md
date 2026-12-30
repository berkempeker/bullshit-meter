# Effect test

How to test whether a skill, plugin or other add-on changes what an agent produces. "Skill" below means whatever is being tested.

## 1. Fix the plan first

Write these down before any run, and do not change them after seeing results:

- **What is tested**, at which commit, and the model that does the tasks.
- **Tasks**: at least three, each something the skill says it helps with. Write them yourself. Do not take them from the skill's own examples.
- **Rounds**: three is the standard. With fewer than six pairs in total the script gives no better or worse label.

Do not add rounds because the result is close, and do not drop a task because of how it came out. If you test several skills, say how many: out of twenty that do nothing, about one will look better or worse by luck.

Each task is a `brief.md` with the source material a person would really have, who the result is for, and what to deliver. Give tasks room. A skill that adds process cannot show anything in a 100-word answer.

## 2. Check that it is safe to run

Read the skill and any script or hook it calls. Do not test one that needs code you have not read. If part of it cannot run in your setup, say so in the notes: that part was not tested.

Note anything it writes outside the run's own folder, such as state files in the home folder. After the runs, remove what the test left there and nothing else, and say in the notes what it was.

## 3. Run both sides

For every task and round, two runs: one with the skill, one without.

- Each run is a fresh session in its own folder that holds only the task's files. Nothing carries over from this session.
- Make the run folders, and later the judge folders, in a temp folder outside any project or git repo. A session started inside a project can pick up that project's skills and settings, including this one. Copy what each run delivered back into `work/` and delete the temp folders when you are done.
- **Install the skill properly** on the "with" side, the way its users would, with every file it needs. Do not paste it into the prompt.
- On the "without" side it must be absent, and so must similar skills on both sides, including ones that come with the agent.
- Everything else is identical: model, prompt, tools, limits. The only extra on the "with" side is one line telling the agent to use the skill.
- Give the run folders neutral names in random order, so a name never says which side it is.

With Claude Code, one run looks like this, started inside the run's folder, with the skill in `.claude/skills/` on the "with" side only:

    claude -p "<prompt>" --model <model> --setting-sources project --strict-mcp-config \
      --permission-mode acceptEdits --no-session-persistence --output-format stream-json --verbose > <log>

Check the flags against the installed version. From each log take the time, the tokens, and whether the skill was actually used. A "with" run that never used the skill still counts: that is what its users would get.

If a run crashes or delivers nothing, run it again once. If it fails again, leave that pair out and say so.

## 4. Lay out a round

One folder per round:

    r1/key.json     run folder -> task and side: {"x07": {"task": "t1", "arm": "with"}, ...}
    r1/usage.json   optional: {"x07": {"ms": 61000, "tokens": 90000, "used": true}, ...}
    r1/runs/x07/    what that run delivered, and nothing else

Then blind it:

    python3 meter.py blind r1/runs r1/key.json r1/judge

This makes `r1/judge/j1/<task>` and `r1/judge/j2/<task>`, with the two results as A and B in opposite order. The letters are kept in `r1/blind.json`. Do not open it. Copy each task's `brief.md` into both of its judge folders.

## 5. Judge

Each judge folder gets one fresh judge that sees only that folder. Use the same model for every judge, and a different one from the model that did the tasks if you can. Prompt:

> Read brief.md, then deliverables A and B in this folder. They were made independently for the same brief; the letters are random. Decide which one the person who wrote the brief would be better served by. Check each against the brief's facts and requirements, look for errors, invented facts, missed requirements and padding, and weigh how usable it is as delivered. Length alone is neither a merit nor a fault. Do not call a tie to be safe, but do call one if you could not defend a preference to a sceptical reader. Reply with only a JSON object: {"pick": "A" | "B" | "tie", "strength": "slight" | "clear" | "strong" | "", "reason": "one or two sentences naming what decided it"}

Save each reply as `r1/verdicts/<task>-j1.json` or `-j2.json`. When the two judges disagree, the pair counts as "same".

For something people look at, give the judge screenshots. For code, give it the original project and the change, and run the same hidden tests on both sides. Write the hidden tests with the tasks and try them on a solution of your own before any run. If a test turns out to be wrong after the runs, correct it for both sides and say so in the notes.

**Test the judge once** for each new judge model or new kind of task: give it a few pairs where the answer is known, such as a good result against the same one with the last 40% cut off. If it misses those, its verdicts mean nothing.

## 6. Score

    python3 meter.py collect r1 r2 r3 --skill <name> --model <model> --judge-model <model> > effect.json
    python3 meter.py score --effect effect.json

`collect` turns the letters back into sides, so nobody does that by hand. It stops if a verdict is missing or a "without" run used the skill. `--skip-missing` leaves those pairs out and says so on the card. Add anything else a reader should know to "notes" in `effect.json`.

Show the card as printed, then say in a few sentences what decided the pairs, from the judges' reasons.
