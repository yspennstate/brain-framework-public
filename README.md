# Brain Framework

A method for carrying work across sessions and sharing it among AI agents. The aim is to give the next person or agent enough evidence to pick up a task, question a finding and correct it.

These are basic working examples. They cover only part of the full Brain system.

## How a task moves through the system

1. **Recover the context.** Start with the question and the last verified result. Follow the source links and check what has changed since the previous session.
2. **Separate work that can proceed independently.** Give each part an owner. Record where the parts meet so two agents do not overwrite the same work.
3. **Preserve evidence.** Keep one claim or observation per note. Include its source, the conditions under which it holds and how someone else could check it.
4. **Test the result.** Ask a second reader to look for a failure case. If the result changes, link the correction to the earlier claim so a later search finds both.
5. **Hand off the work.** Record what was tried, what remains uncertain and the next check that would resolve it.

## Learning from a correction

Two reviewers count samples in a table with four rows. The sample IDs are A, B, B and C. One reviewer counts four samples and the other counts three.

A useful handoff records both counts and the rule behind them. There are four observations and three distinct sample IDs. Before combining the reports, check whether the repeated ID represents a second measurement or an accidental duplicate. The next reader can reproduce both counts and see which question remains open.

Try the same check on A, B, C and D. Both counts should now be four. A reminder about conflicting counts should stay quiet.

Between sessions, merge duplicate notes, flag conflicting claims and revisit reminders that no longer help. To evaluate the method, give comparable tasks to agents with and without the shared notes and compare the results against an independent check.

The [Math Brain methodology](https://github.com/yspennstate/math-brain-public) describes how this approach applies to mathematical research.
