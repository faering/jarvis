# 0020. Brain retrieval within a context budget
Status: Proposed (undecided; the user asked for the options and recommendations on
2026-12-13; proposed by the assistant). Date: 2026-12-13.

## Context
The brain (epic #343) is a git-versioned Markdown vault, `faering/jarvis-brain`. The user
expects it to grow large. The hot-path model is small (qwen2.5 1.5B on the Pi CPU today,
ADR 0012), so every token in the prompt costs latency, and a long, noisy context also costs
accuracy: models use the start and end of a long context better than the middle ("lost in
the middle"). A request must pull in only what it needs, however big the vault gets (#364).

The pieces this builds on: the indexer (#348) chunks notes by heading, embeds them, builds
the link graph and parses dated fact lines; the agent reaches the brain only through MCP
tools (#349: `search_notes`, `read_note`, `get_backlinks`, the history tools); tool calls
run under ADR 0019's limits (2 rounds, 3 s per call), which #361 is to revisit.

## Options
1. **Top-k chunks with a token budget.** Hybrid search: keyword (BM25, e.g. SQLite FTS5)
   plus vector similarity, fused (reciprocal rank fusion); take the best chunks until the
   budget is used. Pros: simple, one call, well understood. Cons: returns fragments without
   the note around them, loses the big picture on broad questions, and fills the budget
   whether or not the question needs it.
   **Recommendation: the fallback**, because it always gives an answer cheaply when the
   other steps find nothing or the model can't call tools.
2. **Progressive disclosure.** The indexer (and later the nightly job) writes a short
   summary per note and per section. Search returns titles and summaries first; the model
   asks for a section or the full note only when it needs it (`read_note(id, section)`).
   Close to RAPTOR's tree of summaries, but following the vault's own structure. Pros: the
   prompt stays small, the model sees the big picture first and decides the depth.
   Cons: summaries cost compute to make and go stale; a bad summary hides a good note; one
   more round trip for detail.
   **Recommendation: the core**, because it is the only option that keeps the prompt small
   as the vault grows while still letting the model reach any detail.
3. **Metadata filters before search.** Narrow by `type`, `voice`, time range, project and
   `sensitivity` before ranking, with the filters parsed from the question ("in 2028",
   "about Faelab", "what did I decide"). Pros: cheap (an index lookup), cuts noise before
   it reaches the model, enforces sensitivity, and sends time questions to the history
   tools (`facts_about(subject, at=date)`, `note_at`) instead of similarity search.
   Cons: a wrong parse filters out the answer; needs consistent frontmatter (#358 lints it).
   **Recommendation: yes**, because it is the cheapest quality gain and the only way time
   questions get the right answer.
4. **Hub-first navigation.** Start from the domain's hub note (map of content) and follow
   links a bounded number of hops. Pros: good for broad questions ("what's the state of the
   enclosure?"), uses structure the user curates. Cons: only as good as the hubs; hops grow
   fast; adds rounds. **Recommendation: useful for broad questions**, as one more tool the
   model can choose, not the default path.
5. **Agentic retrieval.** The model calls the brain tools step by step (filter and search,
   then read, then maybe a backlink), deciding when it has enough (ReAct style). Pros: depth
   follows the question; it composes 2, 3 and 4. Cons: each round is a model call on a
   small CPU model; small models may loop or stop early; bounded by ADR 0019.
   **Recommendation: on top of 2 and 3**, but 2 rounds and 3 s per call are too low for
   search, then read, then answer: #361 must revisit the limits before this ships.
6. **Reranking** the candidates with a small local cross-encoder, keeping only the best few.
   Pros: clearly better precision in the literature. Cons: another model on the Pi, more
   latency per request. **Recommendation: add if the eval shows quality needs it.**
7. **Caching** answers to frequent questions and the hub summaries. Pros: near-zero cost
   for repeats. Cons: invalidation on every vault change, stale answers about changing
   facts. **Recommendation: later**, once we see which questions repeat.

## Decision
**Undecided; the user decides.** The assistant recommends: **3 + 2 + 5 inside a
per-request token budget that the brain tools enforce** (in config; a tool never returns
more than its share, and says when it truncated), **1 as the fallback**, **6 only if the
measured quality needs it**, 4 as an optional tool and 7 later.

## Alternatives
- **Long context instead of retrieval** (put whole notes or the vault in the prompt):
  impossible on a 1.5B CPU model, and accuracy drops in the middle of long contexts anyway.
- **Fine-tuning the model on the vault:** facts change, need sources and time; retrieval
  keeps them editable, reviewable and cited.

## Consequences
- The indexer (#348) also makes and refreshes summaries per note and section.
- The MCP tools (#349) take filters, return summaries before content, take a section, and
  enforce the token budget; every result carries its source.
- #361 has to raise the tool-calling limits (rounds and time) for brain questions.
- An eval on a fixture vault at 10x and 100x today's size measures answer quality and
  tokens used, so the choice rests on data (#364).

## Revisit when
- The eval at 10x or 100x vault size shows quality or latency problems.
- A bigger model on the Hailo NPU (#285) changes the budget.

## Sources
- Lewis et al. 2020, Retrieval-Augmented Generation for Knowledge-Intensive NLP Tasks:
  [arXiv 2005.11401](https://arxiv.org/abs/2005.11401)
- Sarthi et al. 2024, RAPTOR, tree-organized retrieval with recursive summaries:
  [arXiv 2401.18059](https://arxiv.org/abs/2401.18059)
- Liu et al. 2023, Lost in the Middle: How Language Models Use Long Contexts:
  [arXiv 2307.03172](https://arxiv.org/abs/2307.03172)
- Yao et al. 2022, ReAct, reasoning and acting with tools:
  [arXiv 2210.03629](https://arxiv.org/abs/2210.03629)
- Nogueira and Cho 2019, Passage Re-ranking with BERT:
  [arXiv 1901.04085](https://arxiv.org/abs/1901.04085)
- BM25: [Okapi BM25](https://en.wikipedia.org/wiki/Okapi_BM25) and
  [SQLite FTS5](https://www.sqlite.org/fts5.html) (its `bm25()` ranking)
- Cormack, Clarke and Buettcher 2009, Reciprocal Rank Fusion:
  [paper (PDF)](https://cormack.uwaterloo.ca/cormacksigir09-rrf.pdf)
- Anthropic 2024, Contextual Retrieval (hybrid BM25 + embeddings, then reranking):
  [anthropic.com](https://www.anthropic.com/research/contextual-retrieval)
