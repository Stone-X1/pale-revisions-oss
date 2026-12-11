# PALE Revisions

An experimental local revision history for Obsidian Desktop. Try it in a **new, disposable vault**, not a vault containing real writing. It is not a substitute for an independent backup.

## Try a sample vault

You need a desktop environment with Python 3.10+ and Git. Node.js is used for the build smoke test. This experimental snapshot was exercised on macOS only.

    python3 -IB test_candidate.py
    python3 -IB demo_vault.py /path/to/new-demo

The second command requires a directory that does **not** already exist. Open the resulting directory as a vault in Obsidian Desktop and, if you choose to trust the code, enable the local plugin. Edit the supplied Example.md and look for PALE Revisions in the command palette. The plugin records locally; no remote service or account is needed for the demo. The desktop demo workflow has not yet passed native UI acceptance for this source distribution.

To build just the plugin files into a new directory:

    python3 -IB build.py /path/to/new-output

The bundle on its own does not configure a vault; use the disposable-vault command to generate the required machine-local installation settings. Never share the demo vault, installation settings, journal, project history, backups or exported note content.

## What was tested

Byte-identical builds into two destinations, JavaScript syntax checking, refusal to overwrite an existing directory, generated sample-vault settings, and reading both revisions of synthetic text using the built Python backend. Physical editing, input methods, compatibility with other plugins and real-world recovery are not established by these checks.

## Development

[Working on PALE Revisions](CONTRIBUTING.md) covers where to edit, how to test a change and what requires an Obsidian check. The [changelog](CHANGELOG.md) separates the public snapshot from unreleased work.
