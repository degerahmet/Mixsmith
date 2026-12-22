# Contributing

Thanks for helping improve Mixsmith. The goal is a small, readable, local-first studio, so the best
contributions fix bugs, improve clarity, or add something nearly every project needs.

## Getting set up

```bash
python3 scripts/dev.py --demo
```

Or with Docker: `cp .env.example .env && make up`. The app runs at http://localhost:5173 and the API docs at http://localhost:8000/docs.

## Before you open a pull request

1. Open an issue first for anything bigger than a small fix, so we can agree on the approach.
2. Keep the change focused. One pull request, one idea.
3. Run the checks:

   ```bash
   cd backend
   .venv/bin/ruff check . && .venv/bin/ruff format --check . && .venv/bin/mypy app && .venv/bin/pytest
   cd ../frontend
   npm run lint && npm run format:check && npm run typecheck && npm test && npm run build
   npx playwright install chromium && npm run e2e   # for changes to playback or the studio
   ```

   With the Docker stack running, `make lint` and `make test` do the backend and lint parts.
   [docs/testing.md](docs/testing.md) says what each suite covers.

4. If you changed a model, add a migration with `make revision m="describe the change"` and
   review the generated file.
5. If you changed dependencies in `backend/pyproject.toml`, run `make lock` (needs
   [uv](https://docs.astral.sh/uv/)). Check the license of anything new with `make licenses`
   and mention it in the pull request.
6. Update the README or `.env.example` if behavior or configuration changed.

## Style

- Python: Ruff handles linting and formatting (`make format`). Type hints everywhere.
- TypeScript: ESLint and Prettier (`make format`). Strict mode stays on.
- Comments explain why, not what. Prefer plain, obvious code over clever code.
- Write docs in clear, simple English.

## Audio and privacy

- Use generated signals in tests. Never commit music, project files, or databases, even your own.
- Do not claim that a change "sounds better" from measurements. Describe what changed, and what
  you heard on which playback system. `python -m app.evaluation` helps with a blind comparison.
- Never replace a check that cannot run with one that always passes. Say that it was not run.

## Reporting security issues

Please do not open a public issue for security problems. Use GitHub's private
vulnerability reporting on this repository instead.
