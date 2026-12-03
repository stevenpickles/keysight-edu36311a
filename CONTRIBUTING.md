# Contributing

## Branches

| Branch | Purpose |
|---|---|
| `main` | Released code only. Every commit on `main` is a release, tagged `vX.Y.Z`. |
| `dev` | Development. Features are merged here; it should always pass the tests. |
| `feature/<issue#>/<short-description>` | One change, branched from `dev`, for example `feature/12/daily-log-files`. |
| `release/<X.Y.Z>` | Preparing a release, branched from `dev`, for example `release/0.1.0`. |

### A change

1. Open an issue describing it, and note its number.
2. Branch from `dev`: `git switch dev && git pull && git switch -c feature/12/daily-log-files`.
3. Commit, run the tests (below), and push.
4. Open a pull request into `dev`.
5. Once it is merged into `dev`, close the issue by hand, with a comment naming the pull request.
   (GitHub closes issues automatically only for merges into the default branch, `main`.)

### A release

1. Branch from `dev`: `git switch -c release/0.1.0 dev`.
2. On that branch only release work: set the version in `server.py` (`VERSION`), date the
   `CHANGELOG.md` entry, and fix anything the release testing finds.
3. Open a pull request from `release/0.1.0` into `main` and merge it.
4. Tag the merge on `main` and push the tag:
   `git switch main && git pull && git tag -a v0.1.0 -m "v0.1.0" && git push origin v0.1.0`.
5. Merge `main` back into `dev` so the release fixes are not lost:
   `git switch dev && git merge main && git push`.

## Tests

```
python -m unittest            # tests against a simulated supply
node tests/ui_test.mjs        # browser test; finds Edge or Chrome, or set BROWSER
python tests/fake_app.py      # the page against the simulated supply, on http://127.0.0.1:8399/
node tests/screenshot.mjs     # retake docs/screenshot.png (about a minute)
```

The unit tests run on every push and pull request (GitHub Actions). The browser test runs locally.
Neither needs a real supply. Before a release, also try the change on a real EDU36311A, with nothing
connected and then with a known load.

## Keep out of commits

- Keysight's programming guide (it is copyrighted; `*.pdf` is ignored).
- Your local data: `limits.json`, `presets.json`, `sequences.json`, `settings.json`, `logs/`.
- Your supply's serial number and addresses in examples: use placeholders such as `192.168.1.50`.
