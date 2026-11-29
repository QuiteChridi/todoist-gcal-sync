# Coding standards

Judgement calls for review. `.github/workflows/checks.yml` enforces the mechanical rules.

## Prose

Applies to code comments, docstrings, README, `config.example.yaml` and workflow comments.

- A comment states a *why* the code cannot show: a non-obvious constraint, an ordering that looks arbitrary, a gotcha. When a test enforces the reason, one line naming it is enough.
- Each fact lives in one place. A comment or doc points to the README section, code or test that already says it.
- Use the fewest lines that keep the meaning. Flag any passage a reader could cut by a third without losing a fact.
- A script's module docstring is its `--help` text: what it does, how to run it, what it needs. Leave out ticket labels, and lists that the code or printed output already show.

## Scope

- In existing docs, the diff changes only the lines the issue needs. Flag every reworded sentence, removed flag or new row the issue did not ask for, and every one the implementer's report does not list as unrequested.
