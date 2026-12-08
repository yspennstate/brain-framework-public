# Layered draws

`layered_draw.py` takes a draft and draws several rewordings of it at random, each in three layers, while holding the
facts of every sentence fixed. It is meant for academic prose: papers, research statements, cover letters, referee
replies. One run writes the draft unchanged as `c0.txt` and one candidate per seed as `c1.txt`, `c2.txt`, and so on.
A person then reads the candidates and keeps what reads well.

## The three layers

For each sentence that is not locked:

1. Shape. If the caller supplies alternative shapes for the sentence (in a JSON file mapping a sentence number to a
   list of rewrites: split it, join it to the next one, put a clause first, lead with the subject), one is chosen at
   random.
2. Phrase. Every phrase from the phrase tree that occurs in the sentence is replaced with probability `--p2`
   (default 0.5).
3. Word. Every word-in-context from the word tree is replaced with probability `--p3` (default 0.4). A span that the
   phrase layer has already changed is left alone.

A tree is a JSON object whose keys are lower-case phrases and whose values are lists of branches, each branch a list
of leaves:

    "in the other direction": [["in the reverse direction"], ["in the opposite direction"]]

A replacement picks a branch uniformly, then a leaf uniformly inside it, so a branch with one strong leaf is drawn as
often as a branch with four weaker ones. The word tree keys words together with their neighbours ("the main result",
"code and data") so that a word is only replaced in the sense the entry was written for. When a replacement follows a
bare "a" or "an", the article is corrected to agree with the new leaf; nothing else in the sentence is rewritten.

`phrase_tree.json` has 3,637 keys and `word_tree.json` 5,831. They were collected from academic writing in
probability and related fields, and entries whose replacement changes the meaning of a mathematical term were removed
by hand. Some still do in particular contexts ("a lower bound" to "a lower estimate"), which is why every candidate is
read before it is used, and why `--keep` exists.

## Controls

- `--lock 1,4` leaves sentences 1 and 4 exactly as written.
- `--only 7,9` redraws only sentences 7 and 9 and copies the rest.
- `--keep "S7:result"` stops the key `result` from being replaced in sentence 7.
- `--seeds N` and `--seed0 K` fix the random streams; the same seed gives the same candidate.

Sentences are numbered over the whole file. Paragraphs are separated by blank lines.

## What it prints

For each candidate, a facts gate and a line of rhythm statistics:

    c1 facts OK | {"sents": 5, "max": 24, "ge32": 0, "cv": 0.37, "run_lt26": 5, "neg_per_1k": 14.1, "emdash": 0, "colons": 0} | swaps 5: ...

The facts gate compares, sentence by sentence, the numbers and the capitalised names after a lower-case word before and
after the draw; a sentence whose numbers or names changed is reported as `FACT GATE FAIL S<n>`, and that candidate
should be dropped or that sentence redrawn. The statistics are the sentence count, the longest sentence in words, the
number of sentences of 32 words or more, the coefficient of variation of sentence length, the longest run of
sentences under 26 words, negations per thousand words, em-dashes, and colons inside prose. They describe the rhythm of
the text, which word swaps alone do not change; a draft built entirely from short declarative sentences keeps that
shape under any number of word draws, and needs the shape layer or a rewrite by hand.

## Use

    python layered_draw.py draft.txt out/ --seeds 4
    python layered_draw.py draft.txt out/ --shapes shapes.json --lock 1,2,5 --only 7,9 --keep "S7:result"

Nothing in the tool reaches the network. `test_layered_draw.py` covers seed determinism, the unchanged candidate, the
lock, only and keep controls, the facts gate, article agreement, and the rule that a phrase swap is not swapped again
by the word layer:

    python -m unittest test_layered_draw
