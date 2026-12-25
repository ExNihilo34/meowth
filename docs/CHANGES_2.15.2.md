# Meowth 2.15.2: old requests leave nothing behind

**How Meowth trades did not change.** Use this version instead of 2.15.1.

## Fixed

- 2.15.1 also answered requests that were hours or days old, when nobody waits for an answer any more, and so left
  files behind in `data/requests`. As before, only a request that came a few seconds too late is answered. Old ones are
  removed and never carried out, in every version.
