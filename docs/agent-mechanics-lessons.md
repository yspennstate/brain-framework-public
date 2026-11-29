# Two lessons about checks that report success while broken

Both come from agents running long loops. In each case the check printed what a healthy run prints, and nobody
noticed for hours.

## 1. Withdrawing an output does not withdraw its parts

A pipeline built finished outputs from a shared bank of parts: each new build referred to parts by path, and a part
made for one build could be reused, byte for byte, in many later ones. When one finished output was withdrawn because
of a bad part, the bank kept supplying the same part. A scan of every build plan found it in twelve more published
outputs.

What to do when a part is pulled:

- Scan every build plan and every published output for that part, and confirm each match by content hash, not by
  file name or folder.
- Ban the part by its hash as well as its path, so a copy under another name is still caught.
- Hash every candidate at build time. A cheap pre-filter, such as comparing file sizes against the banned originals,
  quietly turns itself off once an original is deleted, and then nothing is filtered at all.

## 2. A filter on a script's output hides that the script failed

A loop checked for new replies every few minutes with a command of this shape:

    python -s check_inbox.py > out.txt 2>&1; grep -i "re:" out.txt

The `-s` flag drops the user site-packages, where the mail client library was installed, so every run died on
import. The traceback went into `out.txt`, the `grep` found no matching line, and the loop read the silence as "no new
mail" for hours.

What to do:

- A check whose failure looks the same as "nothing found" will report nothing found for as long as it is broken.
  Make it print something that differs: the exit code, a line count, or a heartbeat line the script writes on success.
- After any change to the command, run it once and read the whole output by eye, against a case where the answer is
  known to be yes.
- Do not pass `-s` (or `-I`) to a script that needs packages from the user site.

## 3. Count every stage of a queue before you name the bottleneck

A pipeline renders items, sends each one to a reviewer, and publishes it once the reviewer signs off. Output was low,
and the first diagnosis was that review was too slow, because the publish step's log was full of "no sign-off yet".
Counting each stage told a different story. Of about 250 rendered items only 80 had ever been sent for review. The
rest were not waiting on a reviewer at all. Nobody had asked for them, and the "no sign-off" lines covered both cases.

A second fault sat in the same step. Items were dealt in turn to every name on the reviewer list, including a reviewer
who had declined the work, so a share of each batch went to someone who would never answer.

What to do:

- Before naming the slow stage, count how many items sit at each stage: made, sent, signed off, published. A log line
  that means "not ready" usually lumps together "waiting on someone" and "never asked".
- Hand work only to workers who have said yes. Keep that list in a file the sender reads, and add a name only when
  the yes arrives.
- A freshness check that compares an item's time against its inputs should fail closed when an input is missing. A
  missing file passes an "older than all of these" test unless the code says otherwise.

## A rule must name its source before it holds work

A reviewer agent proposed holding a batch under a rule it carried in its own notes. The coordinator searched for an
earlier ruling, found none, and adopted the rule for the whole series. A second reviewer then cited a standing
instruction from the operator that said the opposite. The holds went on and came off within ten minutes, and no
output was affected, but only because the uploads had not yet started.

The fix is a lookup order, not more caution. Before a rule blocks work, find where it came from: an operator
instruction (cite it), a measured failure (cite the record), or an agent's own habit. Search the operator's
instructions under the words of the decision as well as the words of the rule; here the rule said "living person"
while the instruction said "real faces". A rule whose only source is an agent's notes is a question for the operator,
not a hold.

## A fixed tail in a prompt template can overrule the scene it follows

A picture builder joined each card's scene to one shared style paragraph. The paragraph ended by asking for "ordinary
invented people, never a musician or real public figure". The scenes, written by another tool, described each named
performer only by role ("a young trumpeter"). Together the two produced pictures in which famous performers were drawn
as strangers, some of them visibly the wrong person, while every picture passed its own review because the review read
the scene and not the finished prompt.

What fixed it was small: when a card names a real person, the builder now opens the prompt with that person and their
year and drops the clause that forbade them. Two habits would have caught it earlier. Review the prompt exactly as the
model receives it, not the part one tool wrote. And when a template carries a prohibition, record who asked for it and
when, so a later instruction that reverses it can find it and remove it.

## A redraw is a change to the queue, not to the picture file

A picture pipeline kept a shared queue of rows (id, destination, prompt), and a worker drew every row whose destination
file was missing. When a picture came out wrong, the obvious fix was to delete the file and let the worker draw it
again. It did, from the same row, with the same prompt, and the same wrong picture came back. The planning step that
would have written a better prompt skipped the card because its id was already queued.

A redraw has three parts, done together under the queue's lock: remove or rewrite the old row, move the old file aside
(not delete it, so a reviewer can compare), and build the new row through the same code that builds every other row.
Then try it on one card and look at the result before queueing the rest. A fix that changes a prompt has not been tested
until a picture has been drawn from it.

A second trap sits beside the first: a review that checks one thing (here, that no child is in danger) produces a
receipt that reads like a general pass. Write on the receipt what was checked, so that a later failure of a different
kind is not mistaken for something the review already cleared.

## A name in a prompt does not put that person in the picture

Short music films carried one picture per song, each labelled with the performer and the year. The prompts named the
performer, and the review checked only that no child was shown in danger. When someone finally compared the pictures
with the people named under them, most failed: well-known Black jazz singers drawn white, a male flautist drawn as a
woman, a Scottish percussionist drawn East Asian. An image model given a famous name tends to draw a generic person in
the right setting, and the label under the picture makes the error look like a statement of fact.

Two changes held. The prompt now says plainly how the person looked at that age (race, sex, approximate age, the
instrument), taken from the public record, and refuses to build a card whose year falls before the person could have
been performing, so a wrong year cannot turn into a picture of a child. And publishing now waits on a separate pass
that looks only at likeness, written as its own mark in the film's folder, so the older safety pass cannot be read as
covering it.

The general point is about sampling. The first spot check failed fifteen of twenty-one items. At that rate the
question is no longer which items to fix but whether anything of that kind should go out before it is checked, and the
right first move is to stop the line, then fix and recheck item by item.

## A count from a narrow scan is not the count

After a review banned a handful of pictures, a scan looked for those pictures among published items and reported how
many still needed to come down. The number was reported as the size of the problem. A second scan, run against every
banned picture and every published item, found roughly eight times as many, most of them carrying pictures banned
earlier in the day. The first scan was correct about what it searched; the mistake was reporting its result as if it
had searched everything.

Two habits fix this. Before stating a total, run the check over the whole set it claims to cover, and say in the same
sentence what that set is ("every item stored on this machine", not "every item"). And when a fix is limited by a
shared budget, such as a daily API allowance that both publishing and withdrawal draw on, order the remaining work by
severity and hold the cheaper-to-defer work until the urgent list is done. Otherwise the budget runs out in alphabetical
order, and the worst items can wait another day.
