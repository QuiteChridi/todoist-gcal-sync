"""Which tasks are synced: those outside the excluded projects (and their
sub-projects) and without the exclude label."""

import logging
from collections.abc import Iterable

from todoist_gcal_sync.config import Config
from todoist_gcal_sync.domain import Project, Task

log = logging.getLogger(__name__)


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


def in_scope(task: Task, config: Config, excluded_projects: frozenset[str]) -> bool:
    exclude_label = config.exclude_label.casefold()  # Todoist label names are case-insensitive
    return task.project_id not in excluded_projects and all(
        label.casefold() != exclude_label for label in task.labels
    )
