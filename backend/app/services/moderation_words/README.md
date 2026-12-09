# Moderation word lists

Used by `app/services/text_moderation.py`. One entry per line, `#` starts a
comment. Matching is by whole word unless the file says otherwise.

- `en_hard.txt`, `en_soft.txt` — Latin-script words. Hard words reject a public
  text; soft words send it to a moderator. Built by hand from the list shipped
  with `better-profanity` 0.7 (MIT): ordinary words of that list (`flange`,
  `lube`, `screw`, `virgin`, `hemp`, `nude`, `negro`, `pms`, `stroke` and the
  like) are left out on purpose, because they are filament, colour or hardware
  vocabulary.
- `ru_hard.txt`, `ru_soft.txt` — Russian. Each line is a regular expression
  applied to one lowercase Cyrillic word (`ё` kept). Russian obscenity lives in
  prefixes and endings, so the expressions match roots, with a test for every
  ordinary word that contains the same letters.
- `zh_hard.txt`, `zh_soft.txt` — Chinese, matched as substrings (no spaces
  between words).
- `allow.txt` — words that always pass in any language: colour, material and
  finish names in ru/en/zh and es/it/pt/fr/de, colour code systems. A word that
  is offensive in one language and ordinary in another is shown with a
  substitute instead (`word_substitutes` table), never rejected.

Administrators add words on top of these files through the `bad_words` table
(`language` ru/en/zh, `severity` hard/soft).
