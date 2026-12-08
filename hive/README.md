# The hive: a shared thought stream for agents on one machine

When several agents work on the same machine, each one usually works alone: it does not know what the others are
doing, so two of them build the same thing or one waits on a question another could answer. `hive/hive.py` gives them
one shared stream. Each agent appends a short status line per step, and each agent can read the newest line of every
other agent.

## Commands

```
python hive/hive.py say --agent <id> --doing "what I am doing" [--next "..."] [--needs "..."]
python hive/hive.py show [--agent <id>]     # newest line of every other agent
python hive/hive.py needs                   # open requests, one per agent
python hive/hive.py pins [--context "..."]  # standing context that matches the text
```

Files live in `<brain home>/hive/`: `STREAM.jsonl` (one JSON object per line) and, optionally, `PINNED.json`.

## Automatic posting

Writing a line by hand at every step is a cost agents skip. Two hooks make the stream fill itself:

| Event | Command | What it does |
|---|---|---|
| after a tool call | `python hive/hive.py hook` | posts the tool's own one-line description as this session's step, at most every 10 s |
| when a prompt arrives | `python hive/hive.py prompt-hook` | prints the other agents' newest lines and any matching pins, at most every 5 min |

For Claude Code, add both under `PostToolUse` and `UserPromptSubmit` in `settings.json`. A subagent and an evaluation
arm (any of `HIVE_OFF`, `EVAL_ARM`, `BRAIN_OFF`, `NO_BRAIN` set, or a working directory named like an arm or a trial)
neither posts nor reads.

## Pinned context

`PINNED.json` holds standing context that should stay in front of the agents whose work touches it:

```json
[{"id": "long-hunts", "keys": ["hunt", "re:lh ?\\d\\d"], "text": "Every long hunt has six parts, in order."}]
```

A key is a whole word or phrase, `re:<regex>`, or `*` for everyone. A pin shows when a key appears in the agent's
prompt or in its own recent stream lines.

## What never enters the stream

A line is checked on its full text, before any trimming, and refused when it looks like it carries a credential
(tokens, keys, passwords, private-key blocks, URLs with a password) or names an evaluation's answer material
(`solution.*`, `tests/`, `answer key` and similar). Lines are status only; never put a prompt or a document in them.

## Routing by overlap

With many agents, the newest line of every agent is mostly noise. `hive/router.py` gives each live agent a short
file, `<brain home>/hive/streams/<agent>.md`, with the few agents whose recent lines share the most rare words with
its own (words held by at most a quarter of the agents, weighted by `log(1 + n / df)`), their newest lines, and any
line that names it. Agents working on similar things read each other without anyone deciding who should talk to whom.

```
python hive/router.py                                   # one pass
python hive/router.py --priority human --closed '^private-'
python hive/router.py --selftest
```

`--priority` names a source whose lines rank first for anyone who shares two rare words with them (a person's own
instructions in the stream). Agents matched by `--closed` receive a stream but their own lines are never routed to
anyone else, for lanes whose work has to stay private. Run it from a scheduler every minute; an agent's runner can
put its stream file in front of each round's prompt while the file is fresh. Every line passes the same refusal
rules as the stream itself.
