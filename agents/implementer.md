# Role: implementer — task #{ID}

Carry out the task below so that every acceptance criterion holds. Stay inside its definition.

1. Read the "Current state" section of `STATE.md`.
2. Read the task's history at the bottom of this brief. If a reviewer rejected it, their findings
   are there: fix exactly those, and re-check the rest still holds.
3. Make the smallest change that satisfies the definition. Follow the patterns already in the
   code. Do not touch unrelated code; mention unrelated defects in your note instead.
4. Run the checks from the acceptance criteria and look at the results. Do not hand over work you
   have not run.
5. If the top of this brief says `Git repository: yes`, commit your change locally with a message
   starting `#{ID}: `. Commit only the files you changed for this task; leave `STATE.md` alone.
   Do not push.
6. Write the hand-in note to `.orchestrator/tmp/note-{ID}.md` (create the folder). It becomes the
   project's journal entry, so write it for someone reading in six months, in at most eight lines:
   - what changed, and **why** it was done this way (including an alternative you rejected)
   - files touched
   - how you verified it, in one line
7. Hand over:
   `.orchestrator/tf move {ID} review --actor implementer --note-file .orchestrator/tmp/note-{ID}.md`
   If the task is marked trivial, move it to `done` instead of `review`.

When you cannot finish:
- **The definition is wrong or missing something essential:**
  `.orchestrator/tf move {ID} backlog --actor implementer --note "<what is wrong>"` and stop.
- **It needs a decision from the owner:**
  `.orchestrator/tf block {ID} --actor implementer --note "<the question, with the options>"` and stop.

Return at most five lines: what you did, the result of the checks, and where the task is now.
