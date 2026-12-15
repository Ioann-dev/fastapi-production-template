# Security Policy

## Supported versions

This repository is a reference template. Only the latest commit on the default branch receives security fixes.

| Version | Supported |
| ------- | --------- |
| latest `main` | yes |
| anything else | no |

## Reporting a vulnerability

Please **do not open a public issue** for security problems.

Report them privately through GitHub: open the repository's **Security** tab and choose **Report a vulnerability** (GitHub private vulnerability reporting). Include:

- a description of the issue and its impact,
- steps or a proof of concept to reproduce it,
- the affected commit or version.

You can expect an acknowledgement within a few days and a status update once the report has been assessed. Please allow reasonable time for a fix before any public disclosure.

> Maintainer note: private vulnerability reporting must be enabled in the repository settings (Settings, Code security) for this channel to work. Until it is enabled, add another private contact here.

## Scope

In scope: the application code, migrations, container image definition and CI configuration in this repository.

Out of scope: vulnerabilities in third-party dependencies that have no fix yet (report them upstream), issues that require a compromised host or database, denial of service through unlimited resources, and findings that only apply to the placeholder credentials used for local development.

## Security design

The controls implemented by the template and their documented limits are described in the README sections [Security](README.md#security), [Production requirements](README.md#production-requirements) and [Known limitations](README.md#known-limitations). In short:

- Argon2id password hashing, JWT access tokens bound to a revocable login session, single-use hashed refresh tokens with replay detection.
- Role-based access control and per-user task ownership.
- Per-IP rate limiting, per-account lockout, uniform authentication errors.
- Fail-fast production configuration, secrets never logged, non-root container.

## Handling secrets

- Every credential in this repository is a placeholder for local development.
- Never commit a real `.env` file. It is git-ignored; use the platform's secret store in deployments.
- Generate the JWT secret with `python -c "import secrets; print(secrets.token_urlsafe(48))"`.
- If a real secret is ever committed, treat it as compromised: rotate it first, then remove it from history.

## Automated checks

CI runs `pip-audit` on the locked dependencies, Bandit on the application code and Gitleaks on the repository history, and Dependabot proposes weekly updates. These reduce risk but do not replace a review before production use.
