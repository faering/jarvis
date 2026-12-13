# 0021. Memory layers for Jarvis's brain
Status: Proposed (open; to be revisited with the user when the Brain milestone starts,
grounded in neuroscience research on learning and memory; nothing accepted). Date: 2026-12-13.

## Context
The brain (epic #343) is a git-versioned Markdown vault (`faering/jarvis-brain`), with an
indexer (#348) and MCP tools (#349) on the device. #344 is to record its design. The first
sketch borrowed its layers loosely from complementary learning systems: episodes as the
hippocampus, atomic notes as the neocortex, hub notes as schemas, a nightly job as sleep.

The user studied neuroscience and wrote his thesis on learning and memory in the
hippocampus. He wants the design closer to the actual research, and more sparring before
anything is decided. This ADR records what is already agreed, the one open question the
assistant has a lean on, and the layers as questions for those sessions.

## Already agreed (user, 2026-12-13)
- **Consolidation is a nightly job whose output is a PR** for the user to review (at most
  about 10 changes, each with a one-line why), in Brain v2 (#354).
- **Strength and recall statistics live in the index**, not in the note files (#344), so
  recalling a note never rewrites it.
- **Every derived note links its sources** (`derived_from`); a check rejects notes without
  them (the confabulation guard, #354).
- **Facts are time-aware:** record time comes from git history, valid time sits on each
  fact line (`[from:: ...] [to:: ...]`); facts are closed and succeeded, never silently
  overwritten (#343, #344).
- **No decay in v1** (#343, #354).

## Open question: where do episodes live?
- **(A) In the vault** (`daily/`, `sessions/`), as first sketched. Pros: one store, visible
  and searchable in Obsidian, versioned and backed up by git, simple tools. Cons: every
  turn, capture and event becomes a commit, so git history and the vault fill with raw,
  low-value text; the review PRs drown in it; raw speech in a synced repo is a privacy
  risk.
- **(B) A separate append-only episodic store on the device**: every turn, capture and
  event, timestamped (likely SQLite next to the conversation memory, ADR 0005). Only
  consolidated session summaries and semantic notes enter the vault, through review.
  Pros: git and the vault stay curated; fast, cheap writes on the hot path; retention and
  privacy can be set per store; closer to the hippocampus to neocortex transfer of systems
  consolidation, where the fast store holds episodes and the slow store gets what was
  extracted. Cons: a second store to back up (ADR 0005 snapshots), not visible in
  Obsidian, and episodes not yet consolidated are lost with the device unless backed up;
  the history tools (#349) must search both.

**The assistant's current lean: B**, because it keeps the vault the curated, reviewed
semantic memory the user reads, keeps git history meaningful, and matches the research
model better. Session recaps from our sparring (#346) already arrive as summaries, so they
fit B unchanged. Not decided: the user decides in the sparring sessions.

## Layers to map onto the research (questions, not decisions)
| Layer | Digital counterpart | Questions for the sessions |
|-------|---------------------|-----------------------------|
| Working memory | The context window and the current turn | Is the per-request token budget (ADR 0020) Jarvis's capacity limit? Does it need something like Baddeley's episodic buffer, a small scratch space that binds the turn to what was retrieved? |
| Short-term memory | Conversation memory in SQLite (ADR 0005) | Where does short-term end and episodic begin: per conversation, per day, per session? What moves on, and when? |
| Episodic memory | The vault (A) or the episodic store (B) | What is one episode: a turn, a conversation, a day? What context (time, place, who, mood) must each carry so it can be recalled by cue, as Tulving defines it? |
| Semantic memory | The vault: one idea per note, densely linked | How much of an episode should survive in a semantic note? Should notes keep a trace of how many episodes support them? |
| Schemas | Hub notes (maps of content) | Tse et al. showed that information fitting an existing schema consolidates fast. Should notes that fit a hub skip the slow path or get a lighter review? |
| Index | The indexer: embeddings, link graph, strength (#348) | Hippocampal indexing theory treats the hippocampus as an index into the cortex. Is our index that, and should it then also be what consolidation replays from? |
| Consolidation | The nightly job and its PR (#354) | Systems consolidation and complementary learning systems: a fast learner that replays into a slow one, interleaved so new learning doesn't overwrite old. What do we interleave, and how do we avoid "catastrophic" rewrites of good notes? |
| Replay during sleep | Which episodes the nightly job processes | Hippocampal replay is selective. What decides what we replay: recency, how often something came up, salience, open questions? |
| Reconsolidation on recall | Recalling a note during a turn | Nader et al. showed recalled memories become labile and are stored again. Should a recall open a note for an update proposal, and how do we stop drift (the review PR, `derived_from`)? |
| Strength and forgetting | Strength and recall stats in the index | ACT-R base-level activation (recency and frequency, power-law decay) and the testing effect (retrieval itself strengthens). Is recall, not just reading, what counts? Which decay, and fade from retrieval or never deleted? (No decay in v1.) |

An engineering prior to compare against: Generative Agents (Park et al. 2023) keep a
timestamped memory stream, rank by recency, importance and relevance, and periodically
write "reflections" above it, which is close to option B plus consolidation.

## Decision
**Open, nothing accepted.** The agreed items above stand. The episode store (A or B) and
every layer question are for the sparring sessions when the Brain milestone starts; this
ADR is then updated or superseded with what the user decides.

## Consequences
- Until decided, the v1 work (#346, #348, #349) keeps episodes simple and the indexer's
  strength fields optional, so either A or B can follow without rewriting notes.
- If B is chosen: a new episodic table and retention policy in the state store (ADR 0005),
  the history tools search both stores, and backups cover the episodic store.

## Revisit when
The Brain milestone starts (the sparring sessions with the user), or when v1 data shows
the vault filling with raw episodes.

## Sources
- McClelland, McNaughton and O'Reilly 1995, complementary learning systems:
  [PubMed 7624455](https://pubmed.ncbi.nlm.nih.gov/7624455/),
  [doi:10.1037/0033-295X.102.3.419](https://doi.org/10.1037/0033-295X.102.3.419)
- Kumaran, Hassabis and McClelland 2016, CLS theory updated:
  [PubMed 27315762](https://pubmed.ncbi.nlm.nih.gov/27315762/)
- Frankland and Bontempi 2005, the organization of recent and remote memories (systems
  consolidation): [PubMed 15685217](https://pubmed.ncbi.nlm.nih.gov/15685217/)
- Teyler and DiScenna 1986, the hippocampal memory indexing theory:
  [PubMed 3008780](https://pubmed.ncbi.nlm.nih.gov/3008780/)
- Tulving 2002, Episodic memory: from mind to brain:
  [PubMed 11752477](https://pubmed.ncbi.nlm.nih.gov/11752477/)
- Baddeley 2000, the episodic buffer in working memory:
  [PubMed 11058819](https://pubmed.ncbi.nlm.nih.gov/11058819/)
- Tse et al. 2007, Schemas and memory consolidation:
  [PubMed 17412951](https://pubmed.ncbi.nlm.nih.gov/17412951/)
- Wilson and McNaughton 1994, reactivation of hippocampal ensemble memories during sleep:
  [PubMed 8036517](https://pubmed.ncbi.nlm.nih.gov/8036517/)
- Nader, Schafe and LeDoux 2000, reconsolidation after retrieval:
  [PubMed 10963596](https://pubmed.ncbi.nlm.nih.gov/10963596/)
- Anderson and Schooler 1991, reflections of the environment in memory (base-level
  activation): [doi:10.1111/j.1467-9280.1991.tb00174.x](https://doi.org/10.1111/j.1467-9280.1991.tb00174.x)
- Anderson et al. 2004, An integrated theory of the mind (ACT-R):
  [PubMed 15482072](https://pubmed.ncbi.nlm.nih.gov/15482072/)
- Roediger and Karpicke 2006, test-enhanced learning (the testing effect):
  [PubMed 16507066](https://pubmed.ncbi.nlm.nih.gov/16507066/)
- Park et al. 2023, Generative Agents: [arXiv 2304.03442](https://arxiv.org/abs/2304.03442)
