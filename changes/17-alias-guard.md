- **Fixed: a learned correction could silently corrupt what you actually said.** Aliases are
  applied before every other tier with no spell check in front of them, which is right for
  "coobernetties" and wrong for "air france". Three corrections in one real alias file were
  verified to be rewriting ordinary text: `we flew Air France to Berlin` became `we flew Erfurt
  to Berlin`, `Vladimir Putin said` became `Wladimir Putin said`, and `the VX metric` became
  `the Vexley metric`.
- **An alias can now be `careful`**: applied only where the words around it show a
  mistranscription. `tacheles fix --careful` sets it, and a correction held back is *offered* for
  `tacheles review` rather than dropped, so one that was right this time is a confirmation away.
- **No alias of any tier corrects away a term that is in your vocabulary.** No dictionary contains
  VX, pnpm or Dokploy, so the spell check cannot defend them; the profile is the list of words
  you say on purpose. Teaching a correction whose misheard form is already a vocabulary entry
  makes it careful automatically — that is the one automatic downgrade, because a vocabulary
  entry is an explicit statement of intent rather than a guess.
- **Ordinary language is reported, not downgraded.** The shipped aliases include `cloud code` for
  `Claude Code`, which is made entirely of ordinary words and is nonetheless always a mishearing;
  downgrading it would stop it firing at all and nobody would notice until the corrections quietly
  stopped working. Whether a phrase is wrong in *every* context is judgement, and judgement stays
  with the person.
- **`tacheles fix` now checks its work.** It says when the misheard form is ordinary language or
  already in your vocabulary, and when the replacement itself looks misspelled — offering the
  vocabulary's own spelling where there is a close match. The shipped alias file has stated this
  rule in a comment from the beginning — "The misheard form must not be ordinary English" — and
  nothing enforced it, so the rule bound the file the project maintains and not the path that
  writes most of the aliases.
- **`tacheles aliases --check`** audits what is already stored and **changes nothing**. These are
  corrections somebody taught on purpose, and rewriting them because a heuristic disagrees would
  be a worse betrayal than the bug. Every suggestion comes with the command that would apply it.
  On a real 40-alias file it finds 11 worth a look, including `carromeer -> Carromere`, where
  the vocabulary spells it Carrowmere and the typo had been corrupting transcripts silently since
  the day it was taught.
- Aliases taught before tiers existed keep behaving exactly as before, and an always-apply alias
  is still stored as a bare string, so the file reads the way it always has.
