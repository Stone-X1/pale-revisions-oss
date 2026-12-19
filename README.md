# PALE Revisions

An experimental local editing history for Obsidian Desktop. Find an earlier sentence, compare it with the preceding version, and copy it without replacing your current draft. Try it in a **new, disposable vault**, not a vault containing real writing. It is not a substitute for an independent backup.

## See it work in 30 seconds

From this repository, run `python3 -IB demo_history.py` with Python 3.10 or later. It builds the plugin in a temporary directory, sends two fictional edits through its Python history backend, and prints the retrieved difference:

```diff
--- Example.md (earlier)
+++ Example.md (current)
@@ -1 +1 @@
-The ferry left at six.
+The ferry left at seven.
```

The demo checks that the current note stays byte-for-byte unchanged, then removes its temporary sandbox. No Obsidian installation, existing vault, or account is needed for this backend demo. This is terminal output, not an Obsidian screenshot or a native-interface test.

## Install into a disposable vault

Use Obsidian Desktop on macOS, Python 3.10+, and Git (or download and extract the source). This is a source preview, not an Obsidian Community Plugins release. From the repository root:

```sh
python3 -IB demo_vault.py "$HOME/Desktop/pale-revisions-demo"
```

The destination must not already exist. In Obsidian, select **Open folder as vault** and choose that folder. If you trust the source, allow community plugins in this disposable vault and confirm **PALE Revisions** is enabled. The generated installation settings contain machine-local paths, so regenerate the demo if you switch machines or move the vault. Do not install it in an existing vault. The desktop walkthrough below is documented from the code, not a native acceptance result.

### Find a sentence without rolling back the note

1. In the disposable vault, open **Example.md**. Replace the supplied sentence with “The ferry left at six.” Let the note save, then change *six* to *seven* and let it save again.
2. In the command palette, type **PALE Revisions** and choose **打开编辑历史** (*Open editing history*). The preview currently ships with Chinese interface labels. **打开项目与维护** opens a different panel; it is not the history reader.
3. Choose **Example.md**, then **刷新** (*Refresh*). Select an earlier numbered entry and inspect its differences. Choose **复制此版全文** (*Copy this version’s full text*) to copy that revision without changing the current editor. If the expected revision is absent, do not assume it was recorded; try the backend check below separately.

**预览恢复** previews a change; **确认恢复** applies it to the current editor. Neither is needed to read or copy. This walkthrough identifies the controls in the [shipped plugin](product/main.cjs); it does not claim a native compatibility pass.

## Plugin bundle versus workspace snapshots

If you want to recover a whole folder, including attachments, to another location, use [PALE Snapshot](https://github.com/Stone-X1/pale-snapshot-oss). Revisions is for editing history within a vault. Its sample enables strict tracking on **Example.md**; do not assume that every file has the same recording policy or that a journal stored in the vault protects against losing that vault.

To build just the plugin files into a new directory:

    python3 -IB build.py /path/to/new-output

The bundle on its own does not configure a vault; use the disposable-vault command to generate the required machine-local installation settings. Never share the demo vault, installation settings, journal, project history, backups or exported note content.

## What was tested

Run `python3 -IB test_candidate.py` with Python 3.10+ and Node.js. The smoke tests cover byte-identical builds into two destinations, JavaScript syntax checking, refusal to overwrite an existing directory, generated sample-vault settings, and reading both revisions of synthetic text using the built Python backend. Physical editing, input methods, compatibility with other plugins and real-world recovery are not established by these checks.

## Development

[Working on PALE Revisions](CONTRIBUTING.md) covers where to edit, how to test a change and what requires an Obsidian check. The [changelog](CHANGELOG.md) separates the public snapshot from unreleased work.
