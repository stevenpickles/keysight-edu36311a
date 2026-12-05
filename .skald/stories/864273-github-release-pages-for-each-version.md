---
title: "GitHub Release pages for each version"
status: "review"
rank: 80
tags: ["gh:17", "process", "v0.2.0"]
blocked_by: []
assignee: "claude"
created_at: "2026-12-04T15:14:49Z"
updated_at: "2026-12-05T15:58:01Z"
---
## Requirements

Publish a GitHub Release for each version tag, with notes from CHANGELOG.md, so people can see what changed without reading the repository.

- A Release for `v0.1.0` (already tagged), notes from its CHANGELOG entry.
- From v0.2.0 on, part of the release steps in CONTRIBUTING: after tagging, `gh release create vX.Y.Z --notes-file <the version's changelog entry>`. Or automate it: a GitHub Actions workflow on `v*` tags that extracts the entry and creates the Release.
- The source archives GitHub attaches are enough; no extra files.

## Acceptance
- [ ] v0.1.0 Release published with its changelog notes.
- [x] CONTRIBUTING release steps include the Release (or the workflow exists and has run on a tag).
- [ ] v0.2.0 gets its Release the same way.

## [claude] 2026-12-05 15:58 UTC
Workflow .github/workflows/release.yml: on v* tags, and by hand for an existing tag. Left: once it is on dev, run it for v0.1.0 (gh workflow run release -f tag=v0.1.0), which publishes the v0.1.0 Release; v0.2.0 gets its Release when tagged.
