---
title: "GitHub Release pages for each version"
status: "backlog"
rank: 30
tags: ["gh:17", "process", "v0.2.0"]
blocked_by: []
created_at: "2026-12-04T15:14:49Z"
updated_at: "2026-12-04T15:14:49Z"
---
## Requirements

Publish a GitHub Release for each version tag, with notes from CHANGELOG.md, so people can see what changed without reading the repository.

## Requirements
- A Release for `v0.1.0` (already tagged), notes from its CHANGELOG entry.
- From v0.2.0 on, part of the release steps in CONTRIBUTING: after tagging, `gh release create vX.Y.Z --notes-file <the version's changelog entry>`. Or automate it: a GitHub Actions workflow on `v*` tags that extracts the entry and creates the Release.
- The source archives GitHub attaches are enough; no extra files.

## Acceptance
- [ ] v0.1.0 Release published with its changelog notes.
- [ ] CONTRIBUTING release steps include the Release (or the workflow exists and has run on a tag).
- [ ] v0.2.0 gets its Release the same way.
