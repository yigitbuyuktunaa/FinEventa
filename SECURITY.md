# Security Policy

## Reporting a vulnerability

If you discover a security vulnerability in FinEventa, please report it privately.
Do not open a public GitHub issue for security problems.

Email: **y2003buyuktuna@gmail.com** with the subject line `FinEventa security`.
Please include a description of the issue, steps to reproduce, and the potential
impact. You can expect an initial response within a few days.

## Supported versions

FinEventa is pre-1.0 and ships from `main`. Security fixes are applied to `main`;
there is no separate long-term-support branch yet.

## Self-hosted, bring-your-own-keys model

FinEventa is designed to be self-hosted. There is no hosted service operated by
the maintainers, and no shared multi-tenant infrastructure. Each operator runs
their own instance and supplies their own credentials (Anthropic, SEC, TCMB) via
a local `.env` file.

Consequences for security reporting:

- Secrets live only in your own environment. `.env` is gitignored and never
  committed. Keep your API keys out of logs, screenshots, and issues.
- API keys issued by the bootstrap CLI are bcrypt-hashed at rest; the plaintext
  key is shown once at creation and never stored.
- Because deployments are operator-controlled, infrastructure hardening (network
  exposure, TLS termination, firewalling Postgres/Redis) is the operator's
  responsibility. The runbook in `docs/operations-runbook.md` covers the basics.

Vulnerabilities in the code itself (auth bypass, injection, secret leakage in
responses or logs, dependency CVEs) are in scope and very much appreciated.
