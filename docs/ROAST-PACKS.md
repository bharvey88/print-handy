# Roast Engine 2.0: externally sourced packs

The existing corpus already has a floor of 1,500 entries. This project targets
1,000 additional distinct, reviewed external jokes, not generated variants.

## Import and use

Prepare local JSON files containing an array (or an object with an entries array).
Each entry must have text, source (canonical URL or source work), license
(verified rights basis), reviewed=true, category, and optionally keywords
and family. Review the actual joke rights separately from the repository's
software license. The tool trusts your review; it cannot establish copyright
ownership. A keyword list (up to 12 explicit aliases or phrases) makes a
joke title-only; omit it for a general joke. The one-sentence, 20-word contract remains the default. A literal entry with
format=setup_punchline may contain two complete sentences within the existing
framed 36-word/260-character budget. Keep both parts in text.

From the repo root:

    python -m scripts.import_roast_pack --output /path/roast-pack.json approved-dad.json approved-science.json approved-satire.json

The command defaults to 1,000 accepted unique entries, checks shipped and
imported duplicates and the existing blocklist, and reports categories and
rejected rows. It does not overwrite the output when the threshold fails.
Configure vision.roast_custom_bank to the resulting file accessible to Print
Handy, then restart. The existing local pack setting accepts up to 5,000
entries and 2 MiB. There are no runtime network calls or AI dependencies.

The selector preserves first-draw fact preference and gives title matches
a turn after three prior selections without one. Explicit multiword tags
beat single-word tags; failed/cancelled/spaghetti still use their own banks.

## Research and remaining work

- https://icanhazdadjoke.com/api : searchable dad jokes; check https://icanhazdadjoke.com/tos.
- https://jokeapi.dev/ : programming/puns/dark categories and content flags.
- https://github.com/jonas-werner/dad-joke-api : curated corpus and stable IDs.
- https://huggingface.co/datasets/yoonholee/humor-greats-public-domain : public domain candidate; check original works.
- https://github.com/taivop/joke-dataset and https://github.com/amoudgl/short-jokes-dataset : research corpora, not blanket redistribution permission.

No third-party jokes are bundled by this first PR. Follow-up issue #1955
tracks rights-cleared acquisition, the 1,000-entry curated pack, two-part
jokes, adjustable intensity, topical packs with expiry, celebrity/political
and pop culture satire, and human quality review. Keep satire aimed at the
print and avoid treating jokes as factual allegations.


## Tone and quality

Use optional per-entry tone labels: dad, sarcastic, or harsh. Within a
matching pool, sarcastic and harsh entries are tried before dad or unlabelled
entries; ordinary cooldown and validation still apply. Aim for at least 60%
sharp entries in the eventual reviewed external pack. The goal is dry,
specific satire at the print's expense, not a status message with an adjective.
The labels are editorial judgments, not an automatic humor classifier.


## Topical packs and intensity

Optional expires_on uses YYYY-MM-DD (UTC). An entry is eligible before that
date; it is excluded on and after the date, even when the corpus stays cached.
Previously delivered job keys replay their original line to preserve idempotence.
Invalid dates are rejected; expired entries do not count toward import acceptance.
Use expiry for genuinely time-sensitive references. No runtime news lookup.

Set vision.roast_intensity to mild, sharp (default), or harsh. Mild excludes
labelled harsh entries and prefers dad; sharp prefers sarcastic/harsh; harsh
prefers harsh. Normal cooldown and status gates still apply. Unlabelled legacy
lines remain eligible: this is a preference, not a content safety filter.
Setup/punchline pairs are not given extra framing. The importer reports accepted
counts by tone, category and source and a sharp-entry count.

## Rights research

Project Gutenberg identifies The Jest Book (https://www.gutenberg.org/ebooks/20352),
Joe Miller's Jests (https://www.gutenberg.org/ebooks/43326), and The American Joe
Miller (https://www.gutenberg.org/ebooks/43996) as public domain in the United
States. These are acquisition candidates, not accepted entries: inspect each
text, edition provenance, local rights and editorial suitability. Historic
material often contains dated or discriminatory humor; exclude it.
The humor-greats-public-domain dataset is labelled CC0 but individual source
works still need verification. JokeAPI's MIT software license does not by itself
establish rights in every joke. No third-party text is bundled in this phase.
