from pathlib import Path

import pytest

from todoist_gcal_sync.config import ConfigError, load_config


def load(tmp_path: Path, body: str):
    path = tmp_path / "config.yaml"
    path.write_text(body)
    return load_config(path)


def test_scope_defaults_to_no_excluded_projects_and_the_nocal_label(tmp_path: Path) -> None:
    config = load(tmp_path, "")

    assert config.exclude_projects == ()
    assert config.exclude_label == "nocal"


def test_exclude_list_and_label_are_read_and_a_leading_at_sign_is_dropped(tmp_path: Path) -> None:
    config = load(tmp_path, "exclude_projects: [Work, Private]\nexclude_label: '@skip'\n")

    assert config.exclude_projects == ("Work", "Private")
    assert config.exclude_label == "skip"


def test_inbox_in_the_exclude_list_is_a_config_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="Inbox"):
        load(tmp_path, "exclude_projects: [Work, Inbox]\n")
