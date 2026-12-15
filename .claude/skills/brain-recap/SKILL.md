---
name: brain-recap
description: Keep the jarvis-brain vault (faering/jarvis-brain) current during a sparring session - one session note, new or updated concept/person/project/decision notes with dated fact lines, and voice:jarvis notes for the assistant's own contributions - as commits on one recap PR per session, every write announced in the chat. Use on your own whenever a decision, new idea or requirement, corrected fact or new working rule comes up, at the end of a session, or when the user says "recap this session", "brain recap" or "put this in the brain".
---

# brain-recap

The user doesn't write notes: the assistant turns each sparring session into notes in the
private vault `faering/jarvis-brain` (epic #343). One session, one branch, one PR, filled
with commits as the session goes. **Never merge** (the PR is the user's review gate) and
**never add AI attribution** to commits or the PR. The vault's `SCHEMA.md` and `README.md`
are the source of truth for note shape and write rules; if they differ from this skill, the
vault wins.

## When to write, and announcing every write (#365)
A standing rule from the user: the assistant decides what goes in the brain, without asking
each time, and announces every write, so "not announced" reliably means "not recorded".

- **Record on your own:** decisions, new ideas or requirements, corrected facts, new working
  rules, commitments with a date. Not chit-chat, not what the repo or an issue already
  records in full (link it instead). The sensitivity pass (step 3) still asks first for
  anything that looks secret.
- **Batch at natural points:** a decision settled, a topic closed, before handing over a
  long task, the end of the session. Each batch is a commit on the session's recap PR
  (steps 1 and 6); never one PR per batch, never a commit per message.
- **Announce in the same reply** as the write, on its own line:

  > 🧠 Brain: added <what> (<PR link>)

  then the notes touched (path, created or updated). One line per batch.
- **Until the user acknowledges it** (the keyword is "brain ok": it covers every pending
  write; a clear "noted" counts too), repeat the pending
  announcements at the end of every following reply ("🧠 Brain, not acknowledged yet: ...").
  A reply on another topic is not an acknowledgement. If he disagrees with a write, change
  it in the next batch (close and succeed facts, never overwrite) and announce that too.

## Steps
Step 1 once per session; steps 2-6 for every batch.

### 1. Fresh clone and branch
Work in the scratchpad, never in an existing clone (the user's desktop vault may be dirty):
```bash
B="<scratchpad>/jarvis-brain-recap-<YYYY-MM-DD>-<slug>"
env -u GIT_DIR -u GIT_WORK_TREE -u GIT_INDEX_FILE \
  git clone https://github.com/faering/jarvis-brain.git "$B"
git -C "$B" config user.name faering          # inside the clone only
git -C "$B" config user.email "$(git config user.email)"   # same as the jarvis repo's
git -C "$B" switch -c recap/<YYYY-MM-DD>-<slug>
(cd "$B" && pre-commit install)               # Betterleaks, commitizen, writing rules
```
- `<YYYY-MM-DD>` = the day the session took place (its start, if it spanned midnight);
  `<slug>` = 2-5 words for the main topic.
- Read `SCHEMA.md`, `README.md` and `templates/` from the clone. If `templates/` is missing,
  stop: the vault isn't set up yet (faering/jarvis-brain#1).
- **One recap PR per session.** Set up the clone once, at the first write; every later
  batch is a commit on the same branch. Lost the clone, or a re-run? Find the session's open
  PR (`recap/<YYYY-MM-DD>-<slug>`), clone, check out its branch and add to it instead of
  opening a second one. If the user merged it mid-session, branch again from `main`
  (`recap/<YYYY-MM-DD>-<slug>-2`) for the rest.

### 2. Extract (in your head, not in files yet)
From the conversation since the last batch, list:
- **Topics**, and per topic a short summary in the user's terms.
- **Mattias's statements, ideas and decisions**, each with the gist of his own wording.
- **Decisions and who made them:** his own, his acceptance of a proposal
  (`[by:: mattias] (proposed by jarvis)`), or the assistant's (only for things that live in
  `jarvis/`). A proposal he didn't accept is not a decision; it is an open thread or a
  `jarvis/` position.
- **Other speakers** (anyone besides Mattias and the assistant): who said what. They are
  attributed inline, not with `voice` (SCHEMA.md "Other speakers").
- **The assistant's contributions:** alternatives raised, counterarguments, risks,
  hypotheses, positions taken.
- **Open threads**, with who owns them.
- **Facts with a valid time** about people, projects and things ("since March", "until the
  move"), and any that replace a fact already in the vault.

Recap only what was said. No inferred facts, no gap-filling: if a date is vague, use a
fuzzy date (`2027`, `~2027-03`) or `[from:: ?]`.

### 3. Sensitivity pass (before writing anything)
- **Credentials never go in:** passwords, tokens, API keys, recovery codes, card, account
  or ID numbers, private keys. Drop them and tell the user they were left out.
- **Looks secret** (health, money, other people's private details, addresses, anything said
  in confidence): **ask the user first**, per item: write it as `secret`, as `private`, or
  leave it out. Don't write it before the answer.
- Everything else: `sensitivity: private` (the default). `open` only when the user said so.

### 4. Write the notes
Fill the vault's templates; frontmatter v0 on every note: `id` (now, `YYYYMMDD-HHmm`, add
`-2` on a clash), `type`, `voice`, `created` (today), `derived_from`, `tags`, `sensitivity`.
Delete the template's `%% %%` guidance comments once the section is filled.

1. **Session note** `sessions/YYYY-MM-DD-<slug>.md` (`type: session`, `voice: mattias`):
   date, where (Claude Code, claude.ai), topics with links, summary, decisions with
   `[by:: ...]`, open threads, links to the `jarvis/` notes, and every note touched.
   Created with the first batch and extended by each later one.
2. **Concept, person, project and decision notes** (`voice: mattias`):
   - **Find before creating:** search names, aliases and topics
     (`grep -ril "<name>" --include=*.md .` and the file names). Update a match; create a
     note only when none exists.
   - **New note:** from its template, in the folder `SCHEMA.md` gives for its type;
     `derived_from: ["[[<session note>]]"]`.
   - **Existing note:** add the session to `derived_from` (keep every existing entry), add
     content as new lines; never reword what's there.
   - Paraphrase closely; end each statement with its source: `... ([[<session note>]])`.
   - **Someone else's statement** ends with `[by:: <person>]`, the slug of their
     `people/<person>.md` note (find it first, create it from `templates/person.md` if
     missing). Unknown speaker: `[by:: speaker-1]`, `speaker-2` and so on per note; once
     the user names them, replace the placeholder in that note. Mattias's own lines stay
     unmarked, except decisions (always `[by:: ...]`). `voice` stays `mattias`.
   - **Facts** go in `## Timeline` as `- [from:: ...] [to:: ...] fact ([[<session note>]])`.
     A fact that changed is **closed and succeeded, never overwritten**: add `[to:: ...]`
     and `closed: [[<session note>]]` to the old line, then add the new fact as its own
     line (SCHEMA.md, the Jonas example). A fact that was wrong: close it with
     `corrected: [[<session note>]]`.
3. **The assistant's notes** in `jarvis/` (`voice: jarvis`, usually `type: concept`):
   one per substantial contribution (an alternative, a counterargument, a position), linking
   the `voice: mattias` notes it responds to and the session in `derived_from`. Never edit a
   `voice: mattias` note to argue; disagree here.
4. Write for people: short, no middle dot, em dash or en dash (the hook rejects them).
5. **Don't hard-wrap prose in notes:** one paragraph, list item or fact per line, however
   long; a blank line separates paragraphs. The vault turns Obsidian's Strict line breaks
   on (a single newline reads as a space, as on GitHub), but notes are edited in Obsidian,
   where wrapped lines show as ragged breaks, and a fact or statement on one line keeps
   diffs and the fact check line-exact.

### 5. Self-check
```bash
cd "$B" && git add -A && git diff --cached --stat origin/main
git diff --cached origin/main | grep '^-' | grep -v '^--- '   # every removed line
```
A removed line is allowed only if it is (a) a `derived_from:` or `tags:` frontmatter line
that came back extended, or (b) a Timeline fact that came back with `[to:: ...]` and
`closed:` / `corrected:` added. Anything else is an overwrite: restore it. Then check every
new or touched note has all seven frontmatter fields and every fact line has `[from::]` and
a source link.

### 6. Commit the batch, push, announce
```bash
git commit -m "docs: <what this batch adds>" -m "Session: sessions/<file>.md"
git push -u origin recap/<YYYY-MM-DD>-<slug>
```
- One commit per batch, named for what it adds (`docs: decision on tap to talk`). Hooks
  must pass (they include the vault lint where the vault has it); never `--no-verify`. If
  Betterleaks flags something, remove it from the note (and ask the user if it mattered);
  never allowlist it in the recap PR.
- **First batch:** open the PR with MCP `create_pull_request` (owner `faering`, repo
  `jarvis-brain`, base `main`, title `docs: recap <YYYY-MM-DD> <topic>`). **Later
  batches:** push, then refresh the body with `update_pull_request`. Body:
  - **Session:** the note's path, date, where.
  - **Notes:** created and updated, grouped by voice.
  - **Facts closed:** old line -> new line, one per change, so the review is a skim.
  - **Held back:** what the sensitivity pass left out or asked about (the kind, never the
    content).
  - Open questions for the user, if any. No attribution lines.
- **Announce** the batch with the PR link (see "When to write"). Never merge; don't wait
  for CI.
- **End of the session:** a last batch completes the session note (summary, open threads,
  notes touched) and the PR body; announce it as the final one.

## Later
On the Pi the same flow becomes a Jarvis capability (the agent writes `inbox/`, `daily/`
and `jarvis/` directly and proposes everything else as a PR); this skill is the reference.
