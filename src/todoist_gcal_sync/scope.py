"""Which tasks are synced: those outside the excluded projects (and their
sub-projects) and without the exclude label. And the new-task project, which
has to be one of them."""

import logging
from collections.abc import Iterable

from todoist_gcal_sync.config import Config
from todoist_gcal_sync.domain import Project, Task

log = logging.getLogger(__name__)


class NewTaskProjectError(Exception):
    """`new_task_project` names no project, more than one, or an excluded
    one, so a task created from an event would have nowhere to go. Every
    cycle fails until the config or the projects are fixed."""


def excluded_project_ids(config: Config, projects: Iterable[Project]) -> frozenset[str]:
    """The ids of the projects named in the exclude list and of all their
    sub-projects. Names that match no project are logged."""
    projects = list(projects)
    excluded = {p.id for p in projects if p.name in config.exclude_projects}
    for name in config.exclude_projects:
        if not any(p.name == name for p in projects):
            log.warning("excluded project %r does not exist", name)
    grown = True
    while grown:
        children = {p.id for p in projects if p.parent_id in excluded} - excluded
        excluded |= children
        grown = bool(children)
    return frozenset(excluded)


def new_task_project(
    config: Config, projects: Iterable[Project], excluded_projects: frozenset[str]
) -> Project:
    """The new-task project. `Inbox` is the account's Inbox, whatever
    Todoist calls it and whatever else is named so; any other name matches
    exactly, like the exclude list.

    Raises `NewTaskProjectError` if there is no such project, more than one,
    or an excluded one."""
    name = config.new_task_project
    if name.casefold() == "inbox":
        matches = [p for p in projects if p.is_inbox]
    else:
        matches = [p for p in projects if p.name == name]
    if not matches:
        raise NewTaskProjectError(
            f"new_task_project: there is no project named {name!r} (names match exactly,"
            " including case)"
        )
    if len(matches) > 1:
        raise NewTaskProjectError(
            f"new_task_project: {len(matches)} projects are named {name!r}; rename all but one"
        )
    [project] = matches
    if project.id in excluded_projects:
        raise NewTaskProjectError(
            f"new_task_project: project {name!r} is excluded from the sync (exclude_projects),"
            " so its tasks would get no events"
        )
    return project


def in_scope(task: Task, config: Config, excluded_projects: frozenset[str]) -> bool:
    exclude_label = config.exclude_label.casefold()  # Todoist label names are case-insensitive
    return task.project_id not in excluded_projects and all(
        label.casefold() != exclude_label for label in task.labels
    )
