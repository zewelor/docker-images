# Set up project Ruby

This action installs the Ruby version declared by the consumer's `Dockerfile`.
Check out the consumer repository before calling the action.

```yaml
- uses: zewelor/docker-images/.github/actions/setup-project-ruby@<full-commit-sha> # v1.0.0
```

Use the full commit SHA pointed to by the version tag. Renovate's built-in
`github-actions` manager uses the version comment to find the next tag and
updates both the SHA and the comment.

## Release the action

A merge or direct push to `main` that changes any file in this directory runs
the [release workflow](../../workflows/release-setup-project-ruby.yml). After the
reader tests and the composite action smoke test pass, it tags the tested
commit with the next major version (`v1.0.0`, `v2.0.0`, and so on). If a release
already includes the commit, the workflow reports the existing tag.

To recover after fixing the release workflow, merge the fix to `main`, then
select **Run workflow** on `main` in **Actions → Release setup-project-ruby**.
This starts a new run that tests and tags the selected `main` commit using
the corrected workflow.

The repository's `vX.Y.Z` Git tags are reserved for this action and stay fixed
once published.
