# Contributing

Thanks for helping improve Mixsmith. The goal is a small, readable, local-first studio, so the best
contributions fix bugs, improve clarity, or add something nearly every project needs.

## Getting set up

```bash
cp .env.example .env
make up
```

The app runs at http://localhost:5173 and the API docs at http://localhost:8000/docs.

## Before you open a pull request

1. Open an issue first for anything bigger than a small fix, so we can agree on the approach.
2. Keep the change focused. One pull request, one idea.
3. Run the checks:

   ```bash
   make lint
   make test
   ```

4. If you changed a model, add a migration with `make revision m="describe the change"` and
   review the generated file.
5. Update the README or `.env.example` if behavior or configuration changed.

## Style

- Python: Ruff handles linting and formatting (`make format`). Type hints everywhere.
- TypeScript: ESLint and Prettier (`make format`). Strict mode stays on.
- Comments explain why, not what. Prefer plain, obvious code over clever code.
- Write docs in clear, simple English.

## Reporting security issues

Please do not open a public issue for security problems. Use GitHub's private
vulnerability reporting on this repository instead.
