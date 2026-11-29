from pathlib import Path

import pytest

from todoist_gcal_sync.config import ConfigError, Secrets, load_config, load_secrets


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


def test_secrets_need_no_key_file_path(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "TODOIST_API_TOKEN=token\nGOOGLE_CALENDAR_ID=cal@group.calendar.google.com\n"
    )

    secrets = load_secrets(env_file, environ={})

    assert secrets == Secrets(
        todoist_api_token="token", calendar_id="cal@group.calendar.google.com"
    )


def test_a_leftover_key_file_path_in_env_is_ignored(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("TODOIST_API_TOKEN=token\nGOOGLE_SERVICE_ACCOUNT_KEY_FILE=old/key.json\n")

    secrets = load_secrets(
        env_file, environ={"GOOGLE_CALENDAR_ID": "cal@group.calendar.google.com"}
    )

    assert secrets == Secrets(
        todoist_api_token="token", calendar_id="cal@group.calendar.google.com"
    )


def test_the_completed_color_and_prefix_default_to_basil_and_the_tick_mark(tmp_path: Path) -> None:
    config = load(tmp_path, "")

    assert (config.completed_color, config.completed_prefix) == ("10", "✓")


@pytest.mark.parametrize(
    ("name", "color_id"), [("lavender", "1"), ("Tomato", "11"), ("GRAPHITE", "8")]
)
def test_the_completed_color_is_a_google_color_name_in_any_case(
    tmp_path: Path, name: str, color_id: str
) -> None:
    assert load(tmp_path, f"completed_color: {name}\n").completed_color == color_id


@pytest.mark.parametrize("value", ["green", "10", "'10'", "''"])
def test_an_unknown_completed_color_is_a_config_error_naming_the_valid_colors(
    tmp_path: Path, value: str
) -> None:
    with pytest.raises(ConfigError, match="completed_color.*lavender, sage, grape.*tomato"):
        load(tmp_path, f"completed_color: {value}\n")


@pytest.mark.parametrize(("value", "prefix"), [("'[done]'", "[done]"), ("' ✓ '", "✓"), ("''", "")])
def test_the_completed_prefix_is_trimmed_and_may_be_empty(
    tmp_path: Path, value: str, prefix: str
) -> None:
    assert load(tmp_path, f"completed_prefix: {value}\n").completed_prefix == prefix


@pytest.mark.parametrize("value", ["", "5", "[a]"])
def test_a_completed_prefix_that_is_not_a_string_is_a_config_error(
    tmp_path: Path, value: str
) -> None:
    with pytest.raises(ConfigError, match="completed_prefix"):
        load(tmp_path, f"completed_prefix: {value}\n")


def test_new_tasks_go_to_the_inbox_and_events_have_no_reminders_by_default(
    tmp_path: Path,
) -> None:
    config = load(tmp_path, "")

    assert config.new_task_project == "Inbox"
    assert config.create_tasks_from_events is True
    assert config.event_reminders == "none"


def test_the_new_task_project_creation_switch_and_reminders_are_read(tmp_path: Path) -> None:
    config = load(
        tmp_path,
        "new_task_project: Calendar Tasks\n"
        "create_tasks_from_events: false\n"
        "event_reminders: default\n",
    )

    assert config.new_task_project == "Calendar Tasks"
    assert config.create_tasks_from_events is False
    assert config.event_reminders == "default"


@pytest.mark.parametrize("value", ["''", "5", "[Work]", "null"])
def test_a_new_task_project_that_is_not_a_project_name_is_a_config_error(
    tmp_path: Path, value: str
) -> None:
    with pytest.raises(ConfigError, match="new_task_project"):
        load(tmp_path, f"new_task_project: {value}\n")


@pytest.mark.parametrize("value", ["'yes'", "1", "null"])
def test_create_tasks_from_events_must_be_true_or_false(tmp_path: Path, value: str) -> None:
    with pytest.raises(ConfigError, match="create_tasks_from_events"):
        load(tmp_path, f"create_tasks_from_events: {value}\n")


@pytest.mark.parametrize("value", ["popup", "Default", "true", "10"])
def test_event_reminders_other_than_none_or_default_is_a_config_error(
    tmp_path: Path, value: str
) -> None:
    with pytest.raises(ConfigError, match="event_reminders must be none or default"):
        load(tmp_path, f"event_reminders: {value}\n")


def test_log_level_defaults_to_info(tmp_path: Path) -> None:
    assert load(tmp_path, "").log_level == "info"


@pytest.mark.parametrize("level", ["debug", "info", "warning", "error"])
def test_log_level_is_read(tmp_path: Path, level: str) -> None:
    assert load(tmp_path, f"log_level: {level}\n").log_level == level


@pytest.mark.parametrize("value", ["verbose", "DEBUG", "10", "true"])
def test_log_level_other_than_the_four_names_is_a_config_error(tmp_path: Path, value: str) -> None:
    with pytest.raises(ConfigError, match="log_level must be debug, info, warning or error"):
        load(tmp_path, f"log_level: {value}\n")
