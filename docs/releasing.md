# Releasing

Versions follow [semantic versioning](https://semver.org/): `MAJOR.MINOR.PATCH`, where a patch fixes bugs, a minor adds features, and a major breaks compatibility. While on 0.x, a change that requires editing `config.yaml` or `.env` bumps the minor version.

1. Bump the version: `uv version --bump patch` (or `minor`, `major`).
2. In [`CHANGELOG.md`](../CHANGELOG.md), move the `Unreleased` entries under a new heading for the version, and call out any operator action.
3. Commit, then tag the commit: `git tag vX.Y.Z`.
4. Push the commit and the tag: `git push && git push --tags`.
5. Redeploy: `docker compose up -d --build`.
