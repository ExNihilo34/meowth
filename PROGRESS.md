# Progress

Latest checkpoint first.

## 2.0.0 (run 1): a new desktop window

- Done: native Qt window in `meowth/desk/` with nine pages; classic window kept as the fallback; install, rollback and
  package tools that work for every version; the public clone is complete again.
- Tested: 90 window tests against a made-up Meowth, plus the unit, acceptance and held-out suites; pictures of every
  page at 760 x 520, 1180 x 760, 1366 x 768 with 150% text, and 3440 x 1440.
- Known limits: the window needs PySide6 6.12.1; the installer has to be run by the owner.
- Next: rehearse install and rollback on a made-up home folder.
