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


def test_history_window_defaults_to_30_days(tmp_path: Path) -> None:
    assert load(tmp_path, "").history_window_days == 30
    assert load(tmp_path, "history_window_days: 14\n").history_window_days == 14


@pytest.mark.parametrize("days", ["0", "91", "soon"])
def test_history_window_must_be_between_1_and_90_days(tmp_path: Path, days: str) -> None:
    with pytest.raises(ConfigError, match="history_window_days"):
        load(tmp_path, f"history_window_days: {days}\n")
