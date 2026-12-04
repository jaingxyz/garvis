# Security Policy

## Reporting a vulnerability

Please do **not** open a public issue for security vulnerabilities.

Use GitHub's [private vulnerability reporting](https://github.com/jaingxyz/garvis/security/advisories/new) on this repository instead. That channel notifies the maintainer privately and creates a draft advisory.

You can expect an initial response within ~7 days. Fix timelines depend on severity and reachability — this is a personal project, not a service.

## Scope

In scope:

- Code in `garvis/` (the SQLite memory store and the profile loader).
- Dependency vulnerabilities flagged by Dependabot or `pip-audit`.

Out of scope:

- Vulnerabilities in Python, SQLite or PyYAML themselves — report those upstream.
- Anything about applications that use this library (for example the model or agent that
  reads the memory text). How you use the stored text is up to the calling application.

## Threat model notes

- **The memory is personal and plaintext.** The SQLite database (default `state/garvis.db`)
  holds the names, handles and notes you put in it, with no encryption. Protect the host and
  keep the file out of version control (`state/` and `*.db` are gitignored).
- **Your profile is personal and gitignored.** `config/profile.yaml` describes you and the
  people you know. Only `config/profile.example.yaml` is committed. Never commit the real file.
- **SQL is parameterized.** All values reach SQLite through bound parameters. Inputs are
  not escaped for display, so treat text read back from the store as untrusted if it came
  from untrusted sources (for example, before putting it in a prompt).
- **YAML is loaded safely.** Profiles are read with `yaml.safe_load`.
- **No network access.** The library makes no network calls.

## Supported versions

Only the latest commit on `main` is supported. There are no maintained release branches.
