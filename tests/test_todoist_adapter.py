import json
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from fake_transport import FakeTransport, Request, fixture
from todoist_gcal_sync.domain import Project, Task
from todoist_gcal_sync.http import ApiError, Response
from todoist_gcal_sync.todoist_api import CommandRejected, TodoistAdapter


def test_incremental_sync_sends_the_token_and_returns_the_next_one() -> None:
    transport = FakeTransport()
    transport.respond(fixture("todoist/sync_02_after_complete.json"))
    adapter = TodoistAdapter(transport, timezone="Europe/Vienna")

    changes = adapter.fetch_changes("sync-token-1")

    [request] = transport.requests
    assert request.method == "POST"
    assert request.url == "https://api.todoist.com/api/v1/sync"
    assert request.data is not None
    assert request.data["sync_token"] == "sync-token-1"
    assert json.loads(request.data["resource_types"]) == ["items", "user", "projects"]
    assert changes.sync_token == "sync-token-2"
    assert [t.id for t in changes.tasks] == ["task-complete"]


def item(**fields: Any) -> dict[str, Any]:
    """A hand-written `/sync` item; only the fields the adapter reads."""
    base: dict[str, Any] = {
        "id": "t1",
        "content": "Write report",
        "description": "",
        "project_id": "inbox",
        "labels": [],
        "parent_id": None,
        "due": None,
        "duration": None,
        "is_deleted": False,
        "checked": False,
        "completed_at": None,
        "updated_at": "2026-10-17T08:00:00.000000Z",
    }
    return base | fields


def fetch_one(raw: dict[str, Any], timezone: str = "Europe/Vienna") -> Task:
    transport = FakeTransport()
    transport.respond({"full_sync": False, "items": [raw], "sync_token": "next"})
    [task] = TodoistAdapter(transport, timezone=timezone).fetch_changes("prev").tasks
    return task


def answering(fixture_name: str) -> FakeTransport:
    transport = FakeTransport()
    transport.respond(fixture(fixture_name))
    return transport


def test_floating_due_time_is_read_in_the_account_time_zone() -> None:
    task = fetch_one(
        item(due={"date": "2026-10-18T09:00:00", "timezone": None, "is_recurring": False})
    )

    assert task.due_datetime == datetime(2026, 10, 18, 9, 0, tzinfo=ZoneInfo("Europe/Vienna"))
    assert task.due_datetime is not None
    assert task.due_datetime.utcoffset() == timedelta(hours=2)


def test_due_time_with_fixed_time_zone_is_read_as_utc() -> None:
    task = fetch_one(
        item(
            due={
                "date": "2026-10-18T07:00:00Z",
                "timezone": "America/New_York",
                "is_recurring": False,
            }
        )
    )

    assert task.due_datetime == datetime(2026, 10, 18, 7, 0, tzinfo=UTC)


def test_date_only_task_has_a_due_date_and_no_due_time() -> None:
    [task, *_] = (
        TodoistAdapter(answering("todoist/sync_01_after_add.json"), timezone="UTC")
        .fetch_changes(None)
        .tasks
    )

    assert task.id == "task-complete"
    assert task.content == "probe: complete me"
    assert task.due_date == date(2026, 10, 18)
    assert task.due_datetime is None
    assert not task.is_deleted


def test_timed_task_has_no_due_date() -> None:
    task = fetch_one(
        item(due={"date": "2026-10-18T09:00:00", "timezone": None, "is_recurring": False})
    )

    assert task.due_date is None


def test_task_whose_date_was_removed_has_neither() -> None:
    [task] = (
        TodoistAdapter(answering("todoist/sync_04_after_remove_date.json"), timezone="UTC")
        .fetch_changes("t")
        .tasks
    )

    assert task.id == "task-undate"
    assert (task.due_date, task.due_datetime) == (None, None)


def test_duration_and_updated_at_are_translated() -> None:
    task = fetch_one(
        item(
            due={"date": "2026-10-18T09:00:00", "timezone": None, "is_recurring": False},
            duration={"amount": 45, "unit": "minute"},
            updated_at="2026-10-17T10:17:13.272964Z",
        )
    )

    assert task.duration_minutes == 45
    assert task.updated_at == datetime(2026, 10, 17, 10, 17, 13, 272964, tzinfo=UTC)


def test_duration_in_days_is_converted_to_minutes() -> None:
    task = fetch_one(item(duration={"amount": 2, "unit": "day"}))

    assert task.duration_minutes == 2 * 24 * 60


def test_deleted_task_comes_back_as_a_tombstone() -> None:
    [task] = (
        TodoistAdapter(answering("todoist/sync_03_after_delete.json"), timezone="UTC")
        .fetch_changes("t")
        .tasks
    )

    assert task.id == "task-delete"
    assert task.is_deleted
    assert task.due_datetime is None
    assert task.updated_at is None


def with_user(payload: dict[str, Any], timezone: str, user_id: str = "4711") -> dict[str, Any]:
    """A `/sync` response that also reports the account, as Todoist does
    when `user` is among the resource types."""
    user = {"id": user_id, "tz_info": {"timezone": timezone, "gmt_string": "+09:00"}}
    return payload | {"user": user}


FLOATING_NINE = item(due={"date": "2026-10-18T09:00:00", "timezone": None, "is_recurring": False})


def test_account_time_zone_comes_from_the_same_sync_as_the_tasks() -> None:
    transport = FakeTransport()
    recorded = fixture("todoist/sync_01_after_add.json")
    transport.respond(with_user(recorded | {"items": [FLOATING_NINE]}, "Asia/Tokyo"))
    adapter = TodoistAdapter(transport)

    changes = adapter.fetch_changes("sync-token-0")

    [request] = transport.requests
    assert request.data is not None
    assert json.loads(request.data["resource_types"]) == ["items", "user", "projects"]
    assert changes.timezone == "Asia/Tokyo"
    [task] = changes.tasks
    assert task.due_datetime == datetime(2026, 10, 18, 9, 0, tzinfo=ZoneInfo("Asia/Tokyo"))


def test_changed_account_time_zone_is_followed_on_the_next_sync() -> None:
    transport = FakeTransport()
    transport.respond(with_user({"items": [], "sync_token": "s1"}, "Asia/Tokyo"))
    transport.respond(with_user({"items": [FLOATING_NINE], "sync_token": "s2"}, "America/New_York"))
    adapter = TodoistAdapter(transport)
    adapter.fetch_changes(None)

    changes = adapter.fetch_changes("s1")

    assert changes.timezone == "America/New_York"
    [task] = changes.tasks
    assert task.due_datetime == datetime(2026, 10, 18, 9, 0, tzinfo=ZoneInfo("America/New_York"))
    assert len(transport.requests) == 2


def test_calendar_edit_after_a_zone_change_is_written_as_floating_time_in_the_new_zone() -> None:
    transport = FakeTransport()
    transport.respond(with_user({"items": [], "sync_token": "s1"}, "Asia/Tokyo"))
    transport.respond(with_user({"items": [], "sync_token": "s2"}, "America/New_York"))
    transport.answer(sync_status("ok"))
    adapter = TodoistAdapter(transport)
    adapter.fetch_changes(None)
    adapter.fetch_changes("s1")

    adapter.edit_task(TIMED, replace(TIMED, due_datetime=datetime(2026, 10, 18, 14, 0, tzinfo=UTC)))

    assert transport.requests[2].data is not None
    [command] = json.loads(transport.requests[2].data["commands"])
    assert command["args"]["due"] == {"date": "2026-10-18T10:00:00"}


def test_sync_that_leaves_out_the_account_keeps_its_last_time_zone() -> None:
    transport = FakeTransport()
    transport.respond(with_user({"items": [], "sync_token": "s1"}, "Asia/Tokyo"))
    transport.respond({"items": [FLOATING_NINE], "sync_token": "s2"})
    adapter = TodoistAdapter(transport)
    adapter.fetch_changes(None)

    changes = adapter.fetch_changes("s1")

    assert changes.timezone == "Asia/Tokyo"
    [task] = changes.tasks
    assert task.due_datetime == datetime(2026, 10, 18, 9, 0, tzinfo=ZoneInfo("Asia/Tokyo"))
    assert len(transport.requests) == 2


def test_account_is_read_on_its_own_when_the_first_sync_leaves_it_out() -> None:
    transport = FakeTransport()
    transport.respond({"items": [FLOATING_NINE], "sync_token": "s2"})
    transport.respond(with_user({"sync_token": "u"}, "Asia/Tokyo"))
    adapter = TodoistAdapter(transport)

    changes = adapter.fetch_changes("s1")

    assert changes.timezone == "Asia/Tokyo"
    [task] = changes.tasks
    assert task.due_datetime == datetime(2026, 10, 18, 9, 0, tzinfo=ZoneInfo("Asia/Tokyo"))
    user_request = transport.requests[1]
    assert user_request.data is not None
    assert json.loads(user_request.data["resource_types"]) == ["user"]
    assert user_request.data["sync_token"] == "*"


def test_user_id_and_time_zone_come_from_one_user_read() -> None:
    transport = FakeTransport()
    transport.respond(
        {
            "user": {"id": "4711", "tz_info": {"timezone": "Asia/Tokyo", "gmt_string": "+09:00"}},
            "sync_token": "u",
        }
    )
    transport.respond({"items": [], "sync_token": "s1"})
    adapter = TodoistAdapter(transport)

    assert adapter.user_id() == "4711"
    assert adapter.user_id() == "4711"
    adapter.fetch_changes(None)

    assert len(transport.requests) == 2
    user_data = transport.requests[0].data
    assert user_data is not None
    assert json.loads(user_data["resource_types"]) == ["user"]


def test_error_response_raises_api_error() -> None:
    transport = FakeTransport()
    transport.respond({"error": "Unauthorized"}, status=401)

    with pytest.raises(ApiError, match="401"):
        TodoistAdapter(transport, timezone="UTC").fetch_changes(None)


def sync_status(status: Any) -> Callable[[Request], Response]:
    """Answer a commands request with `status` for every command it sent."""

    def answer(request: Request) -> Response:
        assert request.data is not None
        uuids = [c["uuid"] for c in json.loads(request.data["commands"])]
        return Response(
            200,
            {"sync_status": dict.fromkeys(uuids, status), "temp_id_mapping": {}, "sync_token": "s"},
        )

    return answer


def test_remove_due_date_sends_an_item_update_clearing_the_due_date() -> None:
    transport = FakeTransport()
    transport.answer(sync_status("ok"))

    TodoistAdapter(transport, timezone="UTC").remove_due_date("t1")

    [request] = transport.requests
    assert (request.method, request.url) == ("POST", "https://api.todoist.com/api/v1/sync")
    assert request.data is not None
    [command] = json.loads(request.data["commands"])
    assert command["type"] == "item_update"
    assert command["args"] == {"id": "t1", "due": None}


def test_rejected_command_raises() -> None:
    transport = FakeTransport()
    transport.answer(
        sync_status({"error": "Invalid argument value", "error_tag": "INVALID_ARGUMENT_VALUE"})
    )

    with pytest.raises(CommandRejected, match="Invalid argument value"):
        TodoistAdapter(transport, timezone="UTC").remove_due_date("t1")


def test_removing_the_due_date_of_a_deleted_task_counts_as_done() -> None:
    [rejection] = fixture("todoist/command_undate_deleted.json")["sync_status"].values()
    transport = FakeTransport()
    transport.answer(sync_status(rejection))

    TodoistAdapter(transport, timezone="UTC").remove_due_date("t1")

    assert len(transport.requests) == 1


def test_description_project_labels_and_parent_are_translated() -> None:
    task = fetch_one(
        item(
            description="Use the Q3 numbers.",
            project_id="work",
            labels=["urgent", "email"],
            parent_id="t0",
        )
    )

    assert task.description == "Use the Q3 numbers."
    assert task.project_id == "work"
    assert task.labels == ("urgent", "email")
    assert task.parent_id == "t0"


def test_projects_are_read_in_full() -> None:
    transport = FakeTransport()
    transport.respond(
        {
            "full_sync": True,
            "projects": [
                {
                    "id": "inbox",
                    "name": "Inbox",
                    "inbox_project": True,
                    "parent_id": None,
                    "is_deleted": False,
                },
                {"id": "work", "name": "Work", "parent_id": None, "is_deleted": False},
                {"id": "q4", "name": "Q4", "parent_id": "work", "is_deleted": False},
            ],
            "sync_token": "p",
        }
    )

    projects = TodoistAdapter(transport, timezone="UTC").projects()

    [request] = transport.requests
    assert request.data is not None
    assert request.data["sync_token"] == "*"
    assert json.loads(request.data["resource_types"]) == ["projects"]
    assert projects == [
        Project("inbox", "Inbox", is_inbox=True),
        Project("work", "Work"),
        Project("q4", "Q4", parent_id="work"),
    ]


def test_task_titles_are_fetched_one_by_one_and_tasks_that_are_gone_left_out() -> None:
    transport = FakeTransport()
    transport.respond(item(id="t0", content="Plan Q4"))
    transport.respond({"error": "Task not found"}, status=404)

    titles = TodoistAdapter(transport, timezone="UTC").task_titles(["t0", "gone"])

    assert [(r.method, r.url) for r in transport.requests] == [
        ("GET", "https://api.todoist.com/api/v1/tasks/t0"),
        ("GET", "https://api.todoist.com/api/v1/tasks/gone"),
    ]
    assert titles == {"t0": "Plan Q4"}


def test_completion_is_read_from_the_task() -> None:
    [task] = (
        TodoistAdapter(answering("todoist/sync_02_after_complete.json"), timezone="UTC")
        .fetch_changes("t")
        .tasks
    )

    assert task.checked
    assert task.completed_at == datetime(2026, 10, 17, 10, 17, 14, 288710, tzinfo=UTC)


def test_completed_tasks_are_read_for_the_given_period() -> None:
    transport = answering("todoist/completed_by_completion_date.json")
    since = datetime(2026, 10, 1, 8, 0, tzinfo=UTC)
    until = datetime(2026, 10, 22, 8, 0, tzinfo=UTC)

    [task] = TodoistAdapter(transport, timezone="UTC").completed_tasks(since, until)

    [request] = transport.requests
    assert (request.method, request.url) == (
        "GET",
        "https://api.todoist.com/api/v1/tasks/completed/by_completion_date",
    )
    assert request.params is not None
    assert request.params["since"] == "2026-10-01T08:00:00Z"
    assert request.params["until"] == "2026-10-22T08:00:00Z"
    assert (task.id, task.checked, task.due_date) == ("task-complete", True, date(2026, 10, 18))


def test_completed_tasks_are_read_page_by_page() -> None:
    transport = FakeTransport()
    transport.respond({"items": [item(id="t1", checked=True)], "next_cursor": "c1"})
    transport.respond({"items": [item(id="t2", checked=True)], "next_cursor": None})

    tasks = TodoistAdapter(transport, timezone="UTC").completed_tasks(
        datetime(2026, 10, 1, tzinfo=UTC), datetime(2026, 10, 22, tzinfo=UTC)
    )

    assert [t.id for t in tasks] == ["t1", "t2"]
    assert transport.requests[1].params is not None
    assert transport.requests[1].params["cursor"] == "c1"


def test_failing_completed_tasks_request_is_an_error() -> None:
    transport = FakeTransport()
    transport.respond({"error": "bad"}, status=400)

    with pytest.raises(ApiError):
        TodoistAdapter(transport, timezone="UTC").completed_tasks(
            datetime(2026, 10, 1, tzinfo=UTC), datetime(2026, 10, 22, tzinfo=UTC)
        )


def test_recurring_flag_and_completion_count_are_read_from_the_task() -> None:
    [task] = (
        TodoistAdapter(answering("todoist/sync_05_after_recurring_complete.json"), timezone="UTC")
        .fetch_changes("t")
        .tasks
    )

    assert (task.is_recurring, task.completed_count, task.checked) == (True, 1, False)


def test_a_task_with_a_one_off_date_is_not_recurring() -> None:
    task = fetch_one(item(due={"date": "2026-10-18", "is_recurring": False}))

    assert (task.is_recurring, task.completed_count) == (False, 0)


def test_recurring_completions_are_read_from_the_activity_log() -> None:
    transport = answering("todoist/activities.json")
    transport.respond({"results": [], "next_cursor": None})

    [completion] = TodoistAdapter(transport, timezone="UTC").recurring_completions(
        datetime(2026, 10, 1, tzinfo=UTC)
    )

    first = transport.requests[0]
    assert (first.method, first.url) == ("GET", "https://api.todoist.com/api/v1/activities")
    assert first.params is not None
    assert (first.params["object_type"], first.params["event_type"]) == ("item", "completed")
    assert completion.task_id == "task-recurring"
    assert completion.due_date == date(2026, 10, 17)
    assert completion.due_datetime is None
    assert completion.completed_at == datetime(2026, 10, 17, 10, 17, 16, 171519, tzinfo=UTC)


def test_a_timed_recurring_completion_carries_the_instant_of_the_occurrence() -> None:
    transport = FakeTransport()
    transport.respond(
        {
            "results": [
                {
                    "event_date": "2026-10-17T10:00:00.000000Z",
                    "event_type": "completed",
                    "object_id": "t1",
                    "extra_data": {
                        "is_recurring": True,
                        "has_time": True,
                        "completed_due_date": "2026-10-17T07:00:00.000000Z",
                        "completed_due_date_local": "2026-10-17T09:00:00",
                    },
                }
            ],
            "next_cursor": None,
        }
    )

    [completion] = TodoistAdapter(transport, timezone="Europe/Vienna").recurring_completions(
        datetime(2026, 10, 1, tzinfo=UTC)
    )

    assert completion.due_datetime == datetime(2026, 10, 17, 7, 0, tzinfo=UTC)
    assert completion.due_date is None


def test_the_activity_log_is_read_page_by_page_until_it_is_older_than_asked_for() -> None:
    def completed(task_id: str, at: str) -> dict[str, Any]:
        return {
            "event_date": at,
            "event_type": "completed",
            "object_id": task_id,
            "extra_data": {
                "is_recurring": True,
                "has_time": False,
                "completed_due_date_local": "2026-10-17T23:59:59",
            },
        }

    transport = FakeTransport()
    transport.respond({"results": [completed("t1", "2026-10-17T10:00:00Z")], "next_cursor": "c1"})
    transport.respond(
        {
            "results": [
                completed("t2", "2026-10-16T10:00:00Z"),
                completed("t3", "2026-09-01T10:00:00Z"),
            ],
            "next_cursor": "c2",
        }
    )

    completions = TodoistAdapter(transport, timezone="UTC").recurring_completions(
        datetime(2026, 10, 10, tzinfo=UTC)
    )

    assert [c.task_id for c in completions] == ["t1", "t2"]
    assert len(transport.requests) == 2
    assert transport.requests[1].params is not None
    assert transport.requests[1].params["cursor"] == "c1"


def test_failing_activity_request_is_an_error() -> None:
    transport = FakeTransport()
    transport.respond({"error": "bad"}, status=400)

    with pytest.raises(ApiError):
        TodoistAdapter(transport, timezone="UTC").recurring_completions(
            datetime(2026, 10, 1, tzinfo=UTC)
        )


def _sent_args(before: Task, after: Task) -> dict[str, Any]:
    transport = FakeTransport()
    transport.answer(sync_status("ok"))
    TodoistAdapter(transport, timezone="Europe/Vienna").edit_task(before, after)
    [request] = transport.requests
    assert request.data is not None
    [command] = json.loads(request.data["commands"])
    assert command["type"] == "item_update"
    return command["args"]


TIMED = Task(id="t1", content="Write report", due_datetime=datetime(2026, 10, 18, 9, 0, tzinfo=UTC))


def test_edit_task_sends_one_item_update_with_only_the_changes() -> None:
    after = replace(
        TIMED,
        content="Write the report",
        due_datetime=datetime(2026, 10, 18, 10, 0, tzinfo=UTC),
        duration_minutes=45,
    )

    assert _sent_args(TIMED, after) == {
        "id": "t1",
        "content": "Write the report",
        "due": {"date": "2026-10-18T12:00:00"},
        "duration": {"amount": 45, "unit": "minute"},
    }


def test_edit_task_sends_only_the_date_for_a_date_only_task() -> None:
    after = replace(TIMED, due_datetime=None, due_date=date(2026, 10, 20))

    assert _sent_args(TIMED, after) == {"id": "t1", "due": {"date": "2026-10-20"}}


def test_edit_task_sends_the_recurrence_rule_with_a_new_date() -> None:
    before = replace(TIMED, is_recurring=True, due_string="every day at 11:00", due_lang="en")
    after = replace(before, due_datetime=datetime(2026, 10, 18, 12, 30, tzinfo=UTC))

    assert _sent_args(before, after) == {
        "id": "t1",
        "due": {"date": "2026-10-18T14:30:00", "string": "every day at 11:00", "lang": "en"},
    }


def test_the_recurrence_rule_is_read_from_the_due_date() -> None:
    task = fetch_one(
        item(
            due={
                "date": "2026-10-18T09:00:00",
                "is_recurring": True,
                "string": "every day",
                "lang": "en",
            }
        )
    )

    assert (task.due_string, task.due_lang) == ("every day", "en")


def test_create_task_sends_an_item_add_into_the_project_and_returns_the_new_id() -> None:
    transport = FakeTransport()
    transport.answer(_item_add_answer)
    task = Task(
        id="",
        content="Dentist",
        due_datetime=datetime(2026, 10, 18, 9, 0, tzinfo=UTC),
        duration_minutes=45,
    )

    created = TodoistAdapter(transport, timezone="Europe/Vienna").create_task(task, "p-cal")

    [request] = transport.requests
    assert request.data is not None
    [command] = json.loads(request.data["commands"])
    assert command["type"] == "item_add"
    assert command["args"] == {
        "content": "Dentist",
        "project_id": "p-cal",
        "due": {"date": "2026-10-18T11:00:00"},
        "duration": {"amount": 45, "unit": "minute"},
    }
    assert (created.id, created.content, created.project_id) == ("new-id", "Dentist", "p-cal")


def _item_add_answer(request: Request) -> Response:
    assert request.data is not None
    [command] = json.loads(request.data["commands"])
    return Response(
        200,
        {"sync_status": {command["uuid"]: "ok"}, "temp_id_mapping": {command["temp_id"]: "new-id"}},
    )


def test_close_task_sends_an_item_close_and_returns_the_task_as_stored() -> None:
    transport = FakeTransport()
    transport.answer(_ok_answer)
    transport.respond(item(checked=True, completed_at="2026-10-17T10:17:14.288710Z"))

    closed = TodoistAdapter(transport, timezone="Europe/Vienna").close_task("t1")

    assert _first_command(transport) == {"type": "item_close", "args": {"id": "t1"}}
    assert [(r.method, r.url) for r in transport.requests][1] == (
        "GET",
        "https://api.todoist.com/api/v1/tasks/t1",
    )
    assert closed.checked
    assert closed.completed_at == datetime(2026, 10, 17, 10, 17, 14, 288710, tzinfo=UTC)


def test_reopen_task_sends_an_item_uncomplete() -> None:
    transport = FakeTransport()
    transport.answer(_ok_answer)

    TodoistAdapter(transport, timezone="Europe/Vienna").reopen_task("t1")

    assert _first_command(transport) == {"type": "item_uncomplete", "args": {"id": "t1"}}


def test_rejected_close_and_uncomplete_commands_raise() -> None:
    rejection = {"error": "Item not found", "error_code": 22, "http_code": 404}
    for call in (TodoistAdapter.close_task, TodoistAdapter.reopen_task):
        transport = FakeTransport()
        transport.answer(sync_status(rejection))

        with pytest.raises(CommandRejected, match="Item not found"):
            call(TodoistAdapter(transport, timezone="UTC"), "t1")


def _ok_answer(request: Request) -> Response:
    assert request.data is not None
    [command] = json.loads(request.data["commands"])
    return Response(200, {"sync_status": {command["uuid"]: "ok"}})


def _first_command(transport: FakeTransport) -> dict[str, Any]:
    request = transport.requests[0]
    assert request.data is not None
    [command] = json.loads(request.data["commands"])
    return {k: v for k, v in command.items() if k != "uuid"}


def test_deleted_and_archived_projects_are_reported_as_removed() -> None:
    for name, project in [
        ("sync_07_after_project_delete", "project-probe-doomed"),
        ("sync_08_after_project_archive", "project-probe-archived"),
    ]:
        adapter = TodoistAdapter(answering(f"todoist/{name}.json"), timezone="UTC")

        changes = adapter.fetch_changes("sync-token-6")

        assert changes.tasks == []
        assert changes.removed_projects == {project}


def test_missing_tasks_are_those_todoist_answers_404_for() -> None:
    transport = FakeTransport()
    for name in ["delete", "doomed", "complete", "archived"]:
        recorded = fixture(f"todoist/get_task_{name}.json")
        transport.respond(recorded["body"], status=recorded["status"])

    missing = TodoistAdapter(transport, timezone="UTC").missing_tasks(
        ["task-delete", "task-doomed", "task-complete", "task-archived"]
    )

    assert missing == {"task-delete", "task-doomed"}
    assert [r.url for r in transport.requests] == [
        f"https://api.todoist.com/api/v1/tasks/task-{name}"
        for name in ["delete", "doomed", "complete", "archived"]
    ]


def test_missing_tasks_raises_on_any_other_status() -> None:
    transport = FakeTransport()
    transport.respond({"error": "Service unavailable"}, status=503)

    with pytest.raises(ApiError, match="503"):
        TodoistAdapter(transport, timezone="UTC").missing_tasks(["t1"])
