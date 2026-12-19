# Changelog

## Unreleased

- Add a contributor guide and a synthetic smoke-test workflow. Add a no-Obsidian terminal demo that shows an actual retrieved text diff without modifying the current note, plus a disposable-vault setup guide. No plugin behavior changed.

## Initial public source snapshot · eacf77c

The first MIT-licensed public snapshot contains the local history backend, desktop plugin source, build script and disposable demo-vault generator. This entry identifies a source commit, not a tagged binary release.

**Checked locally:** the bundle is byte-identical across two builds on the same machine, the generated JavaScript parses, demo configuration points to its new vault, existing output is refused, and the built writer can read two saved versions of synthetic text.

**Still unverified for this distribution:** editing in native Obsidian, IME and physical keyboard behavior, interaction with other plugins, and recovery of real-world data. Do not use the experimental snapshot as your only backup.
