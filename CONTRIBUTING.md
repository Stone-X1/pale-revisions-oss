# Working on PALE Revisions

## Make a change

Start from a new checkout of this public repository. Python 3.10+ and Node.js on your path are enough to run the smoke suite; there are no packages to install. Use a feature branch so that you can change or discard it without altering your last working version.

    git switch -c my-change
    python3 -IB test_candidate.py

Edit source, not the generated bundle. The language boundary is explicit:

- **Editing and UI:** `product/main.cjs` registers the Obsidian plugin; `product/runtime.cjs` connects the editor to the writer; `product/project-ui.cjs` renders the project view.
- **History and storage:** `product/writer.py` handles requests, `product/history.py` resolves revisions, and `product/project.py` handles project operations.
- **Packaging:** `build.py` lists the backend, styles and JavaScript fragments that ship, including the selected sources under `lab-*` and `research-05`. When you change that boundary, test the *built copy*, not just the source module.

Add a test using invented text before fixing a history bug. Run the suite again, then inspect your change with `git diff --check` and `git diff`. Stage only the files you intend to share; review `git diff --cached` before committing. Do not attach a real vault, journal, configuration, backup, screenshot of notes or machine log to an issue or pull request.

## Verify a change in Obsidian

A passing smoke suite is **not** a test of native editing or recovery. For a change in editor capture, focus or the history view, use the README's demo-vault command with a fresh destination. In Obsidian Desktop:

1. Open only that disposable vault. Edit and save two distinct invented versions of `Example.md`.
2. Open the history view. Read back each version and check that viewing the older one does not replace the current document.
3. Close and reopen the demo vault, then repeat the readback. If the change concerns keyboard or composition behavior, try it with a real keyboard and input method.

Report the platform, Obsidian version, reproduction steps and actual result. If you did not perform a step, say so. Never reproduce data-loss reports in a vault that contains someone's writing.

## Review and release

Use one pull request per change. State the failure or improvement, which test demonstrates it, and what was **not** tested. For user-visible changes, add an entry under Unreleased in the changelog. A tag or plugin version bump is a separate maintainer decision. A smoke-test pass does not automatically publish a package.

The CI workflow runs the same test command on GitHub's Ubuntu runner. It uses a read-only token to check out public source, does not persist Git credentials, and does not upload job artifacts. To update the pinned checkout action, confirm the new full commit ID on its [official releases page](https://github.com/actions/checkout/releases) and review the update in its own change. Hosted runs are not evidence of native Obsidian compatibility.
