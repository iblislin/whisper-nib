# Short sentences: Chinese documents, and issues (maintainer, 2026-12-25)

The idea is Simplified Technical English (ASD-STE100), taken over for Chinese. No `paths:` on purpose:
issues and release notes are written without opening a file of the repository.

## Chinese documents: README, `docs/`, CHANGELOG, release notes, model cards

1. **One sentence says one thing.** About 25 characters, 40 at most. Names of files, commands and links
   do not count.
2. **Steps are numbered.** One step is one action and begins with the verb.
3. **At most three sentences in a paragraph.** More: a list, or a table when things are compared.
4. **First what to do, then why.** The why is one sentence or a link.

With them:

- One thing has one name everywhere, the one that the program shows.
- Plain words. A technical term is explained where it comes up first, or left out.
- No history of versions in a document (「從 0.3.4 起」). That is what the CHANGELOG is for.
- Details that few readers need go to a page of their own under `docs/`, one subject a page.

| Too long | Better |
|---|---|
| 辨識預設在你自己的電腦上執行，模型已經包在安裝檔裡，不需要網路，錄音也不會離開這台電腦。 | 辨識在你的電腦上執行。<br>不需要網路。<br>錄音不會離開這台電腦。 |

A new or rewritten text follows this. An old text is not rewritten just because a line in it changes, but
the new lines follow the rule. `docs/rewrite-specs/` and `docs/research/` are exempt: exact meaning goes
before short sentences there.

**Short is not incomplete.** A limit, a price or a number that somebody needs for a decision stays. If it
makes the sentence too long, it gets a sentence of its own.

## Issues: the same spirit, no count

Issues are in English and hold measurements and reasons, so there is no limit of length. Still:

- The first two sentences say what is wrong or wanted, and for whom.
- A list or a table instead of a long paragraph.
- What has to be done is a list of check boxes, each of which can be seen to be done.
- What is not known or not measured is said.
