# Turning a mistake into a reflex

A line in `MISTAKES.md` is something you can read. A reflex is something that fires: the priming hook
(`dreaming/instinct_prime.py`) checks every prompt and every tool call against the compiled reflexes and,
on a match, puts the reflex in front of the agent before it acts. This page is the by-hand path from one
to the other. The nightly dream does the same thing when it runs (its agenda asks it to distil new
corrections), but a dream that misses nights compiles nothing, so do not wait for it.

## Where reflexes live

| File | Who writes it | What it is |
|---|---|---|
| `dreaming/instincts.py` | the framework | the curated seed reflexes, in code |
| `~/.claude/dreaming/instincts_learned.json` | you, or the dream | your own reflexes, a JSON list (absent on a fresh install) |
| `~/.claude/dreaming/instincts.tsv` | `instincts.py` | the compiled table the hook reads |
| `~/.claude/dreaming/INSTINCTS.md` | `instincts.py` | the same table for people, carried at wake |

The table and `INSTINCTS.md` are build outputs. Anything written into them by hand is gone at the next
compile; edit the JSON and compile again.

The seed reflexes cite the notes they were learned from. Those notes belong to the brain the framework was
built in and are not shipped, so on your machine `INSTINCTS.md` and the hook name such a source as text
("source <slug>, not in this memory") rather than as a link. The compile prints how many reflexes do this. The
same label appears on one of your own reflexes whose `source` slug is misspelt.

## One reflex, start to finish

Take a correction like this one:

    - 2026-01-15 push went out after a failed secret scan: the scan and the push were one command
      joined by a semicolon, so the push ran although the scan had found a token. Rule: the push
      runs only if the scan exits clean (scan && push).

1. Add an entry to `instincts_learned.json` (create the file as a list if it does not exist):

   ```json
   [
     {
       "id": "push_only_after_a_clean_scan",
       "mode": "fire",
       "trigger": "(?i)(?:scan|secret)[^\\n|&]{0,200};\\s*git\\s+push",
       "gut": "The push runs only if the secret scan exits clean: chain it with &&, never with a semicolon.",
       "sting": "The scan and the push were joined by ';', so the push ran although the scan had found a token.",
       "source": "MISTAKES"
     }
   ]
   ```

   - `id`: unique, lower case with underscores. A learned id equal to a seed id is ignored (the seed wins).
   - `mode`: `fire` surfaces on a match; `carry` rides along at wake but never fires; `guide` is a move that
     worked rather than a danger.
   - `trigger`: a Python regular expression, searched in the prompt text on UserPromptSubmit and in the
     JSON-serialised tool input on PreToolUse (so a Bash command is matched inside `{"command": "..."}`,
     with quotes and newlines escaped). Backslashes are doubled in JSON.
   - `gut`: the line the agent reads, first person or imperative, one or two sentences.
   - `sting`: what it cost the time it happened.
   - `source`: the memory slug the reflex came from, without `.md`. `MISTAKES` is fine.
   - `validity` (optional): `low` marks a domain where intuition is known to mislead; the hook adds a warning.

   An entry missing `id`, `trigger` or `gut` makes the compile refuse, by name, rather than drop it quietly.

2. Compile:

   ```bash
   python ~/.claude/dreaming/instincts.py
   ```

   It prints the reflex count, a trigger-cost line (a trigger with no literal word in it runs on every
   text, so give it one), and the seed-source and stale-source notes.

3. Check that it fires, and that it does not fire on the corrected form. Use a new `session_id` for each
   probe: a reflex that fired in a session is held back there for 30 minutes, then for longer windows up to
   eight hours.

   ```bash
   echo '{"hook_event_name":"PreToolUse","session_id":"probe-1","tool_name":"Bash","tool_input":{"command":"python scan.py; git push origin main"}}' \
     | python ~/.claude/dreaming/instinct_prime.py
   echo '{"hook_event_name":"PreToolUse","session_id":"probe-2","tool_name":"Bash","tool_input":{"command":"python scan.py && git push origin main"}}' \
     | python ~/.claude/dreaming/instinct_prime.py
   ```

   At most two reflexes are shown per action, the strongest first. A match held back by that cap is still
   listed by name on the last line ("also matched, held by the cap of 2"), so look for your id there too.
   On the test install the first probe listed `push_only_after_a_clean_scan` and the second did not.

4. Name the id in the correction, so the brain counts the mistake as covered: end the `MISTAKES.md` line with
   `Reflex: push_only_after_a_clean_scan.` instead of `Reflex: none yet.` `dreaming/mistake_graph.py` treats
   a correction as covered when a compiled reflex id appears in it, and reports the uncovered ones.

## Writing triggers that hold up

- Anchor on words the dangerous action always contains (`git push`, `rm -rf`, a tool or file name), then
  narrow with what makes it dangerous. A trigger that matches every push will be read past within a day.
- Write the negative probe before trusting the positive one: the corrected command, and an ordinary command
  that shares the words.
- Keep the gut to what to do. The sting carries the history; the source carries the detail.
- When a reflex fires where it should not, narrow the trigger and compile again; the nightly fire judge
  (`dreaming/fire_judge_nightly.py`) also lowers the rank of a reflex judged off-target on most of its fires.
