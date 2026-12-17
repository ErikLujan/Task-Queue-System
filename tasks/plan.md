# Implementation Plan: Phase 3 - mypy --strict (Target 0 errors)

## Overview

Resolve all 96 preexisting mypy --strict errors in `src/` to reach target 0 errors. Add type stubs for missing libraries (celery, asyncpg, redis, structlog, jose), add type hints to every function, fix untyped `dict`s without parameters and structlog logging types.

## Architecture Decisions

- Add dev-only stub packages via `uv add --dev` (types-redis, celery-stubs, types-asyncpg, types-python-jose). No runtime deps added.
- Fix `dict` -> `dict[str, Any]` / `dict[str, str]` where appropriate.
- Add explicit type annotations to all function signatures and return types.
- Add `# type: ignore[attr-defined]` only where PIL attributes (FLIP_LEFT_RIGHT, LANCZOS) are genuinely dynamic (PIL lacks stubs) — justified in FINAL_REPORT.md.
- Replace `builtins.callable` with `typing.Callable` in type aliases.
- Keep project conventions: router -> service -> repository layers, SQLAlchemy 2.x async + asyncpg, ORM only.

## Task List

### Phase 1: Dev stubs
- [ ] Task 1: Add dev stub packages via `uv add --dev` (types-redis, celery-stubs, types-asyncpg, types-python-jose)
- [ ] Task 2: Run `uv sync --frozen` to install stubs

### Phase 2: Models and schemas (untyped dicts)
- [ ] Task 3: Fix `src/models/job.py` - `payload: Mapped[dict]` -> `Mapped[dict[str, Any]]`, `result: Mapped[dict | None]` -> `Mapped[dict[str, Any] | None]`
- [ ] Task 4: Fix `src/models/audit_log.py` - `extra: Mapped[dict | None]` -> `Mapped[dict[str, Any] | None]`
- [ ] Task 5: Fix `src/schemas/job.py` - `payload: dict` -> `dict[str, Any]`, `result: dict | None` -> `dict[str, Any] | None`

### Phase 3: Core modules (config, logging, auth, security_middleware, metrics_middleware)
- [ ] Task 6: Fix `src/core/config.py` - `Settings()` instantiation missing required env fields (add defaults or handle via env)
- [ ] Task 7: Fix `src/core/logging.py` - JSONRenderer/ConsoleRenderer type mismatch, processors type, foreign_pre_chain type, Returning Any
- [ ] Task 8: Fix `src/core/auth.py` - jose stubs, Returning Any, dict type params
- [ ] Task 9: Fix `src/core/security_middleware.py` - no-untyped-def, Awaitable type params, Returning Any
- [ ] Task 10: Fix `src/core/metrics_middleware.py` - return type annotation, type annotations for arguments

### Phase 4: Workers (celery_app, beat_schedule)
- [ ] Task 11: Fix `src/workers/celery_app.py` - missing stubs (celery, kombu, celery.signals), untyped decorators (task_prerun, task_postrun, task_failure), no-untyped-def
- [ ] Task 12: Fix `src/workers/beat_schedule.py` - missing stubs for celery.schedules

### Phase 5: Tasks (email_tasks, report_tasks, image_tasks)
- [ ] Task 13: Fix `src/tasks/email_tasks.py` - missing stubs, dict type params, no-untyped-def, untyped decorator (@celery_app.task)
- [ ] Task 14: Fix `src/tasks/report_tasks.py` - builtins.callable -> typing.Callable, no-untyped-def, untyped decorators, dict type params
- [ ] Task 15: Fix `src/tasks/image_tasks.py` - builtins.callable -> typing.Callable, no-untyped-def, untyped decorators, PIL attributes (FLIP_LEFT_RIGHT, LANCZOS), dict type params, int/bool assignment

### Phase 6: Verification
- [ ] Task 16: Run `uv run mypy --strict src` - target 0 errors
- [ ] Task 17: Run full verification loop (ruff check, ruff format, pytest, pip-audit, bandit, health check)

## Checkpoints

### Checkpoint: After Tasks 1-5
- [ ] `uv run mypy --strict src` shows fewer errors
- [ ] Build succeeds

### Checkpoint: After Tasks 6-10
- [ ] `uv run mypy --strict src` shows fewer errors
- [ ] Build succeeds

### Checkpoint: After Tasks 11-15
- [ ] `uv run mypy --strict src` shows 0 errors or minimal
- [ ] All tests still pass

### Checkpoint: After Task 16-17
- [ ] `uv run mypy --strict src` = 0 errors
- [ ] Full verification loop passes

## Risks and Mitigations

| Risk | Impact | Mitigation |
|------|--------|------------|
| PIL Image attributes (FLIP_LEFT_RIGHT, LANCZOS) not in stubs | Med | Use `# type: ignore[attr-defined]` with justification in FINAL_REPORT.md |
| Celery stubs don't cover signal decorators | Med | Add explicit type annotations to decorated functions |
| `Settings()` requires env vars not set in test env | Low | Add defaults or Optional types with defaults |
| Breaking existing tests | Med | Run full test suite after each batch |

## Open Questions

- None identified yet.
