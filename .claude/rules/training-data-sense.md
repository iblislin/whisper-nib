---
paths:
  - "tools/gpu-train/**"
  - "tools/streaming-c/**"
  - "tools/streaming-d/**"
  - "docs/research/**"
  - "docs/model-lineage.md"
  - "docs/model-rounds.json"
  - ".claude/rules/training-data-sense.md"
---

# Does the training data make sense? Ask before every training (maintainer, 2026-12-24)

"Built as designed" is one question. "Does the design teach the right thing?" is another, and a gate that
answers the first says nothing about the second. **When something looks odd, stop and bring it to the
maintainer: it is discussed first, and the training starts after that.**

**The incident.** From r3.2 to r8 every round passed its gates. On 2026-12-24 a doubt of the maintainer's
("context cannot be harmful, that is against intuition") led to a count in r8's list:

- 21,654 rows had a "text before", and none had the real one: it was the text of another row, drawn at random;
- 21,552 rows had a word list. The lists named 789,791 words, and 48 of them (0.006 %) were spoken.

So half of all rows taught the model not to look at the prompt. Afterwards "the text before does not help"
was measured on those models and nearly written down as a fact about context (#283, #291, #292).

## Before the first step of any training

Write these answers into the design, with numbers counted from the REAL list, not from the code:

1. **For each part that is synthesised, joined, mixed, drawn at random, repeated, labelled by a model or
   converted: what does a model learn from it?** One sentence each. "It learns to ignore X" is an answer too, and
   then X must be something it should ignore.
2. **In what share of the rows does the part HELP?** The listed word is spoken, the text really came before,
   the noise is a noise that users have, the joined pieces could follow each other. A share near 0 % or 100 % is a
   finding: near 0 the part teaches to ignore it, at 100 it teaches to trust it blindly (a list whose words are
   always spoken makes the model write words that nobody said).
3. **Is it as in use?** Prompt format and order, lengths, silence, sample rate, conversion of characters: compare with what
   the program sends. A difference is as bad as a wrong label.
4. **Ten to twenty rows drawn at random (public ones; of private recordings counts only), read by a person or an
   agent as a listener would:** sound, prompt, label. Would a sensible teacher give this exercise?
5. **Who has looked without knowing the plan?** An agent that did not write the design reads it with the
   stance "reject", before the training and not after.

## What counts as odd

- A share from question 2 near 0 % or 100 %, or one that nobody can give.
- A choice whose reason is "there was no other data" or "as in the round before". Write that reason down, and ask again
  each round whether it still holds: a stopgap for one fault (r3 broke with ANY prompt) lived on through five rounds.
- A result against intuition (context harms, more data is worse, noise helps clean speech). First look for our
  own hand in it: the data, the scorer, the conversion. Only then believe it.
- A comparison in which one side never had the chance: a model that can use context judged on single
  sentences (#229), a text converted with the wrong words (`s2twp`), references with other spaces than the output.

## How to bring it up

Tell the maintainer (a peer or a sub-agent: tell the coordinator) in plain words: what is odd, the number, what
the model may have learnt from it, which earlier conclusions rest on it, and the choices with your advice. Do not
repair it silently, do not start "because the gates are green", and do not wait for the end of the run.

A conclusion about a model names its limits: "these models, trained this way, gain nothing", never "it is useless".
