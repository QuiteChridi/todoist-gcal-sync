# Releasing

Versions follow [semantic versioning](https://semver.org/): `MAJOR.MINOR.PATCH`, where a patch fixes bugs, a minor adds features, and a major breaks compatibility. While on 0.x, a change that requires editing `config.yaml` or `.env` bumps the minor version.

1. Bump the version: `uv version --bump patch` (or `minor`, `major`).
2. In [`CHANGELOG.md`](../CHANGELOG.md), move the `Unreleased` entries under a new heading for the version, and call out any operator action.
3. Commit, then tag the commit: `git tag vX.Y.Z`.
4. Push the commit and the tag: `git push && git push --tags`.
5. The tag starts the [release workflow](../.github/workflows/release.yml). Nothing is published unless all of these pass:
   - the checks CI runs,
   - the tag is `v` plus the version in `pyproject.toml`,
   - `CHANGELOG.md` has a section for that version.

   It then publishes:
   - the image on GHCR as `X.Y.Z`, `X.Y` and `latest`, for amd64 and arm64, with a provenance attestation,
   - the GitHub Release, with the version's changelog section as notes and `compose.yaml`, `env.example` and `config.example.yaml` as assets. `env.example` is `.env.example`, renamed because GitHub renames assets with a leading dot.
6. Check that the workflow run succeeded and the release and image are there, then redeploy: `docker compose pull && docker compose up -d`.

To fix a refused tag, delete it (`git tag -d vX.Y.Z && git push --delete origin vX.Y.Z`), fix the cause, and tag again.
