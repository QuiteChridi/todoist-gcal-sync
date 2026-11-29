import pytest

from release_notes import ReleaseRefused, release_notes

PYPROJECT = '[project]\nname = "todoist-gcal-sync"\nversion = "0.2.0"\n'

CHANGELOG = """\
# Changelog

Intro text.

## [Unreleased]

- Not yet released.

## [0.2.0]

### Added

- A new option.

## [0.1.0]

The first public version.

[Unreleased]: https://example.com/compare/v0.2.0...HEAD
[0.2.0]: https://example.com/releases/tag/v0.2.0
"""


def test_matching_tag_gives_only_that_versions_section() -> None:
    notes = release_notes("v0.2.0", PYPROJECT, CHANGELOG)

    assert notes == "### Added\n\n- A new option.\n"


def test_tag_that_differs_from_the_project_version_is_refused() -> None:
    with pytest.raises(ReleaseRefused, match=r"v0\.2\.1.*0\.2\.0"):
        release_notes("v0.2.1", PYPROJECT, CHANGELOG)


@pytest.mark.parametrize(
    "changelog",
    [
        pytest.param(CHANGELOG.replace("## [0.2.0]", "## [0.2.0-rc]"), id="missing"),
        pytest.param(CHANGELOG.replace("### Added\n\n- A new option.\n", ""), id="empty"),
    ],
)
def test_version_without_changelog_notes_is_refused(changelog: str) -> None:
    with pytest.raises(ReleaseRefused, match=r"CHANGELOG\.md has no notes for 0\.2\.0"):
        release_notes("v0.2.0", PYPROJECT, changelog)


def test_last_version_section_stops_before_the_link_definitions() -> None:
    pyproject = PYPROJECT.replace("0.2.0", "0.1.0")

    notes = release_notes("v0.1.0", pyproject, CHANGELOG)

    assert notes == "The first public version.\n"
