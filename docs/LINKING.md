# How the brain makes links between nodes

A memory is a node. Recall finds most of what it returns by following links from the memories a question
touches, so how links are made decides what the brain can find. Links come from four sources. Each one has a
builder, an output file, a weight, and something that has to run on a schedule or a hook. A source whose
builder never runs leaves its layer empty without any error, so every section ends with what must be running.

Paths are relative to the repository. At install time `dreaming/` becomes `~/.claude/dreaming/` and
`brain_graph/` becomes `~/.claude/brain_graph/`.

## 1. Links written by hand: `[[slug]]`

A memory body links to related memories with `[[their_slug]]`. This is the backbone of the graph: it is
stable, it carries meaning a machine cannot infer, and a link to a memory that does not exist yet is allowed
(it marks something worth writing later). The convention is in `docs/MEMORY_CONVENTIONS.md`.

- Resolution: a link matches a file after a trailing `_YYYY_MM_DD` is stripped and `-` and `_` are treated
  as the same, so `[[a-b]]` finds `a_b_2026_01_01.md`.
- Weight in the merged graph: `W_WIKI = 1.0`. Two files whose names differ only in the date tail are joined at
  `W_TWIN = 0.5`.
- Help for authors: `dreaming/suggest_links.py` ranks unlinked pairs by Adamic-Adar over shared neighbours
  (the sum of `1/log(1 + degree)` over the neighbours they have in common) and writes `link_suggestions.md`.
  It only proposes. A person or the dream decides which links to write, because adding edges automatically
  would change the graph the recall walk runs on. `suggest_orphan_links.py` does the same for nodes with no
  links at all.

Must be running: nothing for the links themselves. `suggest_links.py` runs in the nightly dream.

## 2. Links learned from co-reading (Hebbian)

Memories read together in one session are linked, and the link grows with repetition.

- `dreaming/coactivation_log.py` (PostToolUse hook) records each memory a session reads. It counts the Read
  tool on a memory file, a shell command that names one (`cat`, `head`, `sed` or `grep` on
  `memory/<slug>.md`), and `brain.py node|neighbors <slug>`. A command naming more than `MAX_PER_CMD = 6`
  memories is treated as a sweep and logs nothing.
- `dreaming/coactivation_end.py` (Stop hook) folds the session's co-reads into `dreaming/coactivation.tsv`.
  Links decay with elapsed time: an unreinforced link halves every `HALF_LIFE_DAYS = 14` and is pruned below
  a floor.
- Weight in the merged graph: `W_COACT = 1.6`. Reading two memories together is stronger evidence of a link
  than an author's cross-reference.

Must be running: both hooks, on every runtime that does the work. The Claude template
(`hooks/settings.hooks.flat.template.json`) wires them. `hooks/hooks.codex.template.json` does not, so a brain
whose sessions run mostly in Codex learns co-read links only if its host wires the two scripts some other way.

## 3. Links built at night by machine

These builders fill the gaps hand links leave. Each writes its own edge file and never edits a memory body,
so a builder can be removed by deleting its file. Each was accepted only after a held-out recall check showed
no regression.

| Builder (in `dreaming/`) | Output | What it links | Defaults |
|---|---|---|---|
| `build_orphan_edges.py` | `orphan_edges.tsv` | Every connected component outside the main one gets one bridge: the pair with the highest calibrated embedding cosine between the component and the main graph. One bridge makes a whole island reachable. | calibrated cosine 0.40, weight below a wiki link |
| `build_series_edges.py` | `series_edges.tsv` | Members of a research series (a shared stem before a cycle, round or date suffix) to their nearest siblings by content, so a walk from one member reaches the whole program. Status-ping series are left out. | `k = 4`, weight 0.15, `MIN_SERIES = 4` |
| `build_keyword_edges.py` | `keyword_edges.tsv` | Short isolated memories (often rules and corrections, too short to embed well) to the best connected memory by BM25 overlap of their bodies. | `--min-bm25 30`, weight 0.1 |
| `build_keyword_nodes.py` | `keyword_nodes.tsv`, `keyword_graph_edges.tsv`, `keyword_related.tsv` | The partner's own working vocabulary (terms in at least 3 of their prompts) as topic nodes, joined to their member memories and to each other. Alias rows map a misspelling to the corpus word only when the partner supplied that spelling. | `MIN_PROMPT_COUNT = 3`, `GRAPH_MIN_SHARED = 3`, `GRAPH_MIN_JACCARD = 0.06` |
| `build_spread_edges.py` | `spread_edges.tsv` | Merges wiki links, date twins, co-reads and the three edge files above into one undirected, deduplicated weighted list. This is the graph the live recall walk loads. | `W_COACT 1.6`, `W_WIKI 1.0`, `W_TWIN 0.5`; the other files carry their own weights |
| `build_communities.py` | `communities.tsv` | Louvain communities on `spread_edges.tsv` (resolution 1, seed 1), each named by its over-represented slug words. They group `TOPICS.md` and are not recall edges. | `MIN_SIZE = 20` |
| `build_mistake_weights.py` | `mistake_weights.tsv` | Not edges but a severity per node (0 to 1) for audit nodes, the sources of compiled reflexes, and their neighbours. The walk boosts inflow to severe nodes so scars surface faster than trivia. | `FLOOR = 0.20`, `ADJ_FACTOR = 0.6` |

A dream line such as
`spread_edges: 2377 edges from 1299 wiki-links + 20 date-twin + 743 coactivation pairs + 19 orphan + 477 series + 4 keyword edges over 625 nodes`
shows how much each source contributes. A zero for coactivation means the hooks in section 2 are not running.

Must be running: the nightly dream (`dreaming/run_dream.py`), which runs these steps in order: orphan edges,
series edges, keyword edges, keyword topic nodes, spread edges, communities, mistake weights, link suggestions.
Between dreams, `bm25.py refresh` (run after `brain.py remember`) writes the wiki links of memories newer than
the nightly build into `spread_edges_fresh.tsv`, and recall reads it beside `spread_edges.tsv` while it is
newer, so a new memory's links work before the next dream.

## 4. Links learned from use (the graph store)

The fourth source learns from everything a session touches, not only memories: files and folders opened,
tools called, errors, recalls and what was done after them.

- `brain_graph/bin/extract_touch_events.py` turns transcripts into touch events
  (`events_touch.jsonl`). `extract_codex_events.py` does the same for Codex rollouts (`events_codex.jsonl`).
- `brain_graph/bin/graph_store.py` builds the store: context-to-target counts (what was touched in the ten
  minutes before each touch) and co-occurrence counts.
- `dreaming/diffusion.py` walks it as a personalised PageRank. A context-to-target edge weighs
  `max(0, ln(P(j|i) / P(j))) * ln(1 + n_ij)`. The walker returns to the seed (the question's words and what
  the session is touching) with a fixed probability, and a node scores by how much more this seed reaches it
  than an average seed does.
- `brain_graph/bin/graph_learn.py` judges what was served. A served memory counts as taken up if the session
  reads, recalls or edits it within 30 minutes (`HORIZON = 1800`). Edges that keep bringing in used memories
  grow, ignored ones fade, and a memory served four or more times in a day and never used is rested for three
  days. The serving bar moves toward a target precision of `TARGET_P = 0.25`, and recall's graph weight moves
  0.05 at a time toward the weight under which the memory an agent actually opened ranked higher.

Must be running: `brain_graph/bin/run_graph.py` on a schedule.

- `capture` every hour.
- `fast` every five minutes (the same capture plus the fast layer, `live_delta.py`).
- `build` every six hours (rebuilds `store/` from all events and swaps it in atomically).

`python scripts/schedule_brain.py` installs these three jobs, the nightly dream and the 15-minute index refresh
on macOS (launchd agents), Linux (systemd user timers) or Windows (the task definitions and hidden launcher in
`docs/brain_for_all/windows_tasks/`). Without `--apply` it only prints the plan; `--apply` writes the files and
`--apply --load` also starts them. If no capture runs, `graph_learn.py --dry` reports
`judged 0` in every lane and the graph weight never moves; check for `~/.claude/brain_graph/live/LEARNING_LOG.md`
before treating this layer as learning. Builds leave Codex events out unless `BRAIN_GRAPH_ALLOW_CODEX_EVENTS=1`,
because Codex session ids in those events cannot yet be resolved to a session kind. The first capture reads up
to 40 days of transcripts, so check free disk before starting it.

## How recall uses the links

- `dreaming/spread_recall.py` (UserPromptSubmit, and after a memory is read) seeds the memories a prompt
  touches, spreads activation two hops along `spread_edges.tsv` (halving each hop, normalised by fan-out so a
  hub does not flood the walk), and surfaces a memory only when it beats the runner-up by a margin. These are
  the "this reminds me of" lines a session sees.
- `python dreaming/brain.py recall "<question>"` fuses three lanes: lexical (BM25), graph (the walk above and
  the diffusion over the graph store) and semantic (bge-small embeddings, when the model is installed).
- `python dreaming/brain.py neighbors <slug>` lists a node's links. `dreaming/spread.py "<cue>"` is the
  on-demand version of the walk.

## Checking that every layer is alive

| Layer | Evidence it is running |
|---|---|
| Hand links | `spread_edges` dream line shows wiki-links above zero |
| Co-reads | `dreaming/coactivation.tsv` modified within a day; coactivation pairs in the dream line above zero |
| Night builders | each builder's step `ok` in the latest dream log; its `.tsv` dated last night |
| Use-learned store | `brain_graph/logs/run_graph.log` has a capture line in the last hour and a build in the last six; `live/LEARNING_LOG.md` exists |
| Recall | `brain.py recall` prints no `graph lane skipped` warning |
