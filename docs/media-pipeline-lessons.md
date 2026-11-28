# Lessons from an agent-run media pipeline

Several agents on the reference deployment render short videos, review them, publish them and clear the local
disk afterwards, with no person in the loop for most of a day. Each rule below was learned the hard way: the
pipeline did the wrong thing quietly, and the fault surfaced only when somebody counted the output. They are
written for any pipeline in which agents make files and other agents ship them.

## 1. Balance by what was published today, not by what each target holds

The publisher chose its destination by the smallest lifetime count, so that output would spread evenly. The
destination with the largest back catalogue therefore never came up, however little it had received that day:
it held several times more than the others, and a rule that ranks by lifetime holdings ranks it last forever. A
morning's output went everywhere except where it was most wanted.

Rank by the count published in the current quota period, and let any destination with a stated share go first
until that share is met. Lifetime holdings answer a different question.

## 2. The publisher does not review its own file

The agent that made a file knows what it meant to put there and reads that into what it sees. The second agent
reads what is there. Publishing waits for a receipt from a different agent that names the file by its sha256, so
a file re-rendered after review needs a fresh receipt; a receipt that names only the file is worth nothing once
the file changes. `dreaming/receipt_gate.py` is a minimal version of this gate as a PreToolUse hook
(`python dreaming/receipt_gate.py --selftest` runs its controls both ways).

Two details matter in practice. A receipt records what the reviewer read (the script, the frames, both), so the
next reader knows how much it covers. And the check belongs inside the publishing script as well as in the hook:
a hook that times out on a loaded machine is a silent allow.

## 3. Delete locally only after the remote copy is checked

"Uploaded" is not "safe to delete". The offload step compares the remote copy's size and digest with the local
file, and deletes only on a match; a mismatch, or a remote listing that does not yet show the file, leaves it in
place and says so in the log. Remote listings can be paginated or capped: an asset that exists can still be absent
from the first page, so a missing entry is a reason to look again, never a reason to upload a second copy or to
give up silently.

## 4. Time the stages before adding lanes

Two render lanes in parallel produced no more files per hour than one, because the slow stage was the copy through
a relay host, not the render, and the two lanes simply shared it. One copy also dropped mid-transfer and passed on a
retry. Before adding parallel workers, log each stage's wall time; if the transfer dominates, send one archive
stream over one connection instead of many small copies, and keep a single lane until the bottleneck moves.

## 5. Wrappers do not expand globs for you

A file pattern passed through a wrapper to a remote shell arrived as a literal string, matched nothing there, and
the step failed in seconds with a line that was easy to miss in a long log. Resolve names on the side that has the
files, pass exact names, and treat a step that finishes far faster than usual as a failure until shown otherwise.

## 6. Do not edit a script while it runs

Shells read a script in pieces as they execute it. Rewriting a running script in place shifted the bytes under the
reader, and the run ended with "command not found" on a line that was never written. Write the new version beside
the old one and rename it into place, or wait for the run to finish.

## 7. Make a held item say why it is held

A queue that only counts "held" items invites an agent to release them in bulk. Have each hold record its reason
(no receipt, receipt for different contents, a reviewer's flag, a remote check that did not match), so the next
agent can clear the ones whose reason has gone and leave the rest alone.

## 8. A changed input must invalidate the render cache

The remote renderer kept each segment of a short in a work folder and reused any segment whose length was right.
After one picture was replaced for review reasons, the re-render came back byte-identical to the rejected file: the
old segment had been reused and the new picture never reached the video. An identical hash after a changed input is
the alarm. Clear the work folder with the output folder on every upload, or key cached segments by a hash of their
inputs, never by name and length.

## 9. Measure the link before choosing a faster carrier

Splitting one run into stages showed upload 666 s, render 25 s, download 46 s: the link, not the machine, was the
limit, because the overlay network could only relay traffic (about 68 KB/s) and never set up a direct path. A
second carrier looked forty times faster from its download side, but the sending side measured three times faster
at best. Shrinking the payload did more than either: pictures sent as high-quality JPEG at source size and turned
back into PNG on the far side cut the upload from about 600 s to 103-182 s on the next four reels, with no visible change in the frames. A
link that slow also drops: one upload failed three tries in a row, so the step retries and the lane logs the failure
and moves on.
The same link was shared with other uploads from the sending machine. On three consecutive reels the upload took
800, 323 and 1085 s while bulk archive uploads ran beside it, and 169 s on the next one when nothing else was
sending. Time the stage with the machine otherwise quiet before crediting or blaming any one change, and schedule
bulk uploads for the stages that do not use the uplink.

## 10. Check the publishing rules when the item is planned, not when it is uploaded

The upload guard refused some finished shorts on their metadata alone: a word from one list in a song title next
to a word from another. No review clears that rule, so every render of such an item was wasted remote time. The
fix was a plan-time filter that imports the guard's own patterns, never a copy of them, and runs them over the text
the metadata will be built from (titles, captions and every track and artist name). Run against the items that
already had metadata, it gave the guard's verdict on every one, with no misses and no extra flags; only then was
it trusted to drop unrendered items from the queue. The render lane reads the drop list before each item, so an
addition takes effect without restarting it.

## 11. Find a shrinking disk by who is writing, not by what is large

Free space fell by about 4 GB an hour on the machine that holds the finished renders. The largest files and the
page file were the first suspects; neither grew while the drop continued. Sampling each process's cumulative
write count twice, a few minutes apart, and then listing the open files of the top writer found the cause in
one pass: a background job had started the interpreter with no script, so it fell into the interactive prompt.
With no console attached the prompt failed on every redraw and wrote the same error again, about 1 MB a second,
into the job's log, which had reached 34 GB. Stopping the job and deleting the log returned the space at once.
Two rules came out of it: feed a background interpreter a script file, never an empty pipe, and measure free
space with one tool in one unit (a GB and GiB mix made a steady drain look bursty).

## 12. A transfer that reports success can still deliver nothing

Two of four finished renders came back as empty streams over the same slow link: the remote render had exited
cleanly, but the archive stream carrying it home arrived with no bytes, and the unpacker said only that the
input was not an archive. The render itself was intact on the far side and a second transfer fetched it with a
matching checksum. The download step now retries, and a render is passed on for review only after its local
checksum has been compared with the remote copy and it has decoded to the end.

## 13. A probe that waits less than the link takes reads a slow machine as a dead one

A remote render machine reached over a relayed private network answered handshakes in 13 to 38 seconds, while
every check in the pipeline gave up after 20. One check in three failed on a machine that was up, and because the
reachability test and the readiness test each tried only once, a single slow handshake counted as a failure. Two
of those in a row stopped the render lane, and when the next reel's upload failed the lane ended without a line
in its log, since it simply had nothing left to render. Three changes fixed it: the connect timeout was set from
the measured handshake time rather than a round number, every remote check goes through the same retrying call
as the transfers, and a small keeper waits for the machine to answer and then relaunches the lane, so an outage
pauses the work instead of ending it.
