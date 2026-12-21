# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Changed
- Docs: corrected drift in the documentation — removed `similarity_computation` from the `POST /execute` task types (use the dedicated `/similarity-computation` endpoint; `400 UNSUPPORTED_TASK_TYPE`), documented the optional `confidence_cutoff` field on `POST /execute`, added the missing `RefreshToken`/`BehavioralScanReport` models, `refresh_tokens` table, and missing service/repository/utility/auth modules to the architecture docs, fixed stale line-number links, added the taint-analysis endpoints to the summary tables, and noted that the OpenAPI/Swagger endpoints are disabled in production

## [0.5.0] - 2026-12-17

### Added
- Binary similarity: a similarity service (`app/services/binary_similarity_service.py`) and dashboard for comparing function similarity between a source binary and a target binary (API reference in `docs/BINARY_SIMILARITY.md`)
- Call graph visualization: a call graph service (`app/services/call_graph_service.py`) with an interactive canvas UI for exploring how functions relate within a binary
- Binary library: persistent, per-user storage and management of uploaded binaries (`templates/binary_library.html`, `app/services/binary_upload_service.py`)
- Shared scan framework: a common scan endpoint base (`app/api/v1/endpoints/scan_endpoint_base.py`) and scan catalog base (`app/services/scan_catalog_base.py`) that dangerous-function and behavioral scans now build on, with scan reports persisted via a dedicated scan report repository
- Login lockout protection for web login (shared `verify_login` helper in `app/auth/credential_verification.py`)
- Refresh-token revocation via `jti` with a `RefreshTokenRepository`; refresh-token TTL shortened to 2 days
- One-time, idempotent migration `python -m scripts.migrate_llm_keys` to re-encrypt legacy plaintext LLM API keys

### Changed
- Taint analysis extended with enumerated taint paths and binary-target support (`app/services/taint_analysis_service.py`)
- Behavioral scanner and signature catalog extended with new detection signatures
- Dangerous function scanning and reporting reworked on the shared scan framework
- Production startup now fails fast when `auth_enabled=false`
- `use_https=false` in production is now documented as a deliberate, non-fatal guard: it emits a CRITICAL startup log (no fail-fast) so deployments that cannot set HTTPS are not blocked — see SECURITY.md "Production Startup Guards"
- Documented the Docker Compose production startup pitfall: `config.yml` takes precedence over environment variables, so a committed default `jwt_secret_key` masks `GLYPH_JWT_SECRET_KEY` and the production guard crash-loops the container until a strong secret is set in `config.yml` (warning added to `docker-compose.yml` and README)
- Retained `style-src-attr 'unsafe-inline'` in the app CSP as a documented, accepted risk (inline *styles* cannot execute code; the remaining inline-attribute styles are tracked for migration to CSS classes / DOM `style` writes) — see SECURITY.md "Accepted Risks"
- `POST /config/save` no longer rewrites `config.yml` or reloads process-wide settings on per-user LLM saves (the rewrite was a no-op — global values are read-only via the API — and needlessly stripped comments / re-ordered the operator's config file and re-validated production settings on every save)
- **Upgrading:** the legacy-plaintext fallback for stored LLM API keys was retired — keys stored before encryption was introduced (no `enc1:` prefix) are now treated as unset until re-encrypted. Run `python -m scripts.migrate_llm_keys` (idempotent) after upgrading, or have affected users re-save their LLM API key

### Fixed
- `format_code` string-corruption bugs: comment stripping and brace/token matching are now string-aware and escape-tracking (`app/utils/common.py`)
- Partial-file leak in `store_file` on failed uploads is now cleaned up (`app/services/binary_upload_service.py`)
- The `Immutable` cache header is now a proper `Cache-Control` directive (`app/core/middleware.py`)
- `/ready` no longer leaks internal error details
- Static type checking (mypy) now passes cleanly: duplicate annotation removed, injected repository parameters annotated with their concrete types, and the `_FunctionLike` protocol widened to accept SQLAlchemy `Mapped[str]` columns
- E2E test suite repaired: fixture scope mismatch in the behavioral-scan flow, invalid ELF fixture bytes in upload tests, and user-owned seeding for detail-page tests (the suite is now fully green)

### Security
- Web-login lockout bypass closed via the shared `verify_login` helper
- Refresh tokens are revocable (jti-based) and expire after 2 days
- Production refuses to start with `auth_enabled=false`
- `.bin` MIME override removed; owner-scoped task status on `/getModels`; identifier validation in migration SQL
- Legacy-plaintext fallback for stored LLM API keys retired: values without the `enc1:` prefix are no longer returned as-is; they are treated as unset (with a warning log pointing at `scripts/migrate_llm_keys`), so plaintext keys no longer remain readable in the database after a read

## [0.4.1] - 2026-11-30

### Fixed
- Ghidra decompiler processing fixes (`app/processing/ghidra_processor.py`)

### Added
- Binary-target test suites for the dangerous function scanner and taint analysis

## [0.4.0] - 2026-11-25

### Added
- Behavioral scanning: a new scanner (`app/services/behavioral_scanner.py`) with a curated signature catalog (`app/services/behavioral_signatures_catalog.py`) that detects malware-associated behaviors (anti-debugging, anti-sandbox/anti-VM, process injection, credential harvesting, network C2, persistence, obfuscation/anti-analysis) using `api_call`, `string_pattern`, and `code_heuristic` detection methods, with per-finding evidence extraction from decompiled code
- Behavioral scan API endpoints (`/api/v1/behavioral-scans`) and a web UI page, with scan reports persisted in a new `behavioral_scan_reports` table
- Taint analysis for dangerous function findings: a call-graph-based reachability service (`app/services/taint_analysis_service.py`) that identifies which functions (especially entry points) can reach a dangerous call site, with enumerated taint paths
- SSRF guard (`app/utils/ssrf_guard.py`) for user-configured LLM `base_url` values: outbound server-side requests are resolved and validated against loopback, RFC1918, link-local (cloud metadata), reserved, and multicast ranges, with DNS-rebinding mitigation via address pinning
- Secret-at-rest encryption (`app/utils/secret_cipher.py`): per-user LLM API keys are now stored Fernet-encrypted using a new `secret_cipher_key` setting (`GLYPH_SECRET_CIPHER_KEY`), with legacy plaintext values re-encrypted on next upsert
- Diff highlighting for prediction function details (`static/js/diff.js`)
- Binary ownership enforcement helper (`assert_binary_owned`) for binary endpoints, returning the standard 403 `ACCESS_DENIED` envelope
- Behavioral scan documentation (`docs/BEHAVIORAL_SCAN.md`)

### Changed
- The navbar's single ANALYSIS dropdown was split into three category dropdowns — BINARIES (Library, Similarity), MACHINE LEARNING (Create Model, Models, Predictions), and SCANNING (Dangerous Functions, Behavioral Scan) — so each top-level menu is short and self-describing; CONFIG remains a top-level link
- Content-Security-Policy `style-src` was split into `style-src-elem` (strict: `'self'` + Google Fonts) and `style-src-attr` (`'unsafe-inline'` for the few JS-driven inline style attributes), blocking style-element injection while preserving dynamic styles
- `RequestBodyTooLarge` is now an `HTTPException` (413) so FastAPI's body-parsing layer re-raises it and Starlette's `ExceptionMiddleware` converts it into the intended 413 response; the manual 413 handling in `RequestSizeMiddleware` (previously unreachable dead code) was removed
- Task execution and ownership validation were refactored in `app/api/v1/task_runners.py`
- `app/database/session_handler.py` and `app/database/prediction_repository.py` were reworked to support the new behavioral scan and taint analysis flows

### Fixed
- The oversized request body limit now correctly returns a 413 response (previously FastAPI swallowed the exception into a generic 400 "error parsing the body")
- Click event conflicts in `predictions.js` that broke prediction function detail navigation

### Security
- `POST /api/v1/config/save` now rejects mutation of the global fields `max_file_size_mb` and `cpu_cores` with `403` and error code `GLOBAL_CONFIG_READONLY`; those system-wide limits are read-only for all users (there is no admin role) and operators change them by editing `config.yml` directly. Only the per-user LLM block can be saved from the API
- Single-resource ownership checks are now deny-by-default: a row with no registered owner (legacy `user_id` of `NULL`) is denied to every user (returning `404`) rather than being exposed to every authenticated user; ownership is backfilled from the owning binary at startup (`_backfill_owner_columns`)
- LLM API keys are now stored Fernet-encrypted at rest; run the one-time, idempotent migration `python -m scripts.migrate_llm_keys` after deploying to re-encrypt any legacy plaintext keys

## [0.3.0] - 2026-10-14

### Added
- LLM analysis now returns a structured verdict: the model is asked to end its answer with a `VERDICT: VULNERABLE|NOT_VULNERABLE|UNCERTAIN (confidence: <low|medium|high>)` line, which is parsed into `is_vulnerability`, `confidence`, and `verdict` fields on `FindingAnalysis`
- `llm_analysis_results` table stores the parsed verdict (`is_vulnerability`, `confidence`, `verdict` columns) with an idempotent startup migration for pre-existing databases
- Dangerous functions table LLM badges are now verdict-aware: vulnerable findings show a warning badge, safe findings a green check, and the LLM column sorts vulnerable findings first
- The LLM analysis modal shows a verdict pill (e.g. "Vulnerable (high confidence)") next to the function name when a verdict was parsed
- Health check endpoints (`/health` and `/ready`) for orchestrator integration
- Request body size limit middleware to prevent DoS attacks
- HSTS security header in CSPMiddleware
- JWT secret enforcement in production environments
- Comprehensive API reference documentation
- Contributor guide (CONTRIBUTING.md)
- Pre-commit hooks configuration
- Ruff linter and formatter configuration
- MyPy static type checking configuration
- GitHub Actions workflows for testing, dependency review, and CI
- Pytest markers for test categorization (slow, integration, e2e, auth, security)
- Coverage reporting configuration
- Environment-specific configuration support

### Changed
- Updated GitHub Actions to latest versions (checkout@v5, setup-python@v5)
- Dangerous functions table now shows a per-row "Analyzing…" spinner in each LLM cell while a finding's LLM analysis is in progress, so users can see which rows are still being processed
- Improved cookie security with path scoping and strict SameSite for refresh tokens
- Enhanced JWT secret validation with production enforcement
- Ruff workflow for linting checks
- Moved custom middleware classes (`CSPMiddleware`, `RequestSizeMiddleware`, `CachedStaticFiles`) from `main.py` to `app/core/middleware.py`
- Renamed `app/config/pipeline_configs.py` to `app/config/ml_pipeline.py` to distinguish it from `app/processing/pipeline_configs.py`
- Renamed the `UUID` type alias to `TaskUUID` in `app/api/types.py`
- Consolidated the `ACCEPT_TYPE` constant into `app/api/types.py`
- ProcessPoolExecutor worker count is now derived from `settings.cpu_cores`
- Relaxed Content-Security-Policy is now applied to `/redoc` and `/openapi.json`, matching the documented behavior
- Training and prediction requests no longer build a pandas DataFrame; only the function list is retained, skipping a pointless DataFrame build on every training/prediction task
- `close_async_session` docstring now describes it as the standard session-closing helper used across repositories, instead of labeling it legacy

### Fixed
- "Clear LLM Results" button on the dangerous functions page now updates dynamically: it becomes enabled as soon as LLM analysis results exist for the findings currently on screen (e.g., right after a scan's findings are analyzed), instead of only re-evaluating when the target is selected
- Docker image build failed because `README.md` and `license.md` were excluded by `.dockerignore` while still required by the build
- Loguru log calls that used `%s`/`%d` placeholders silently dropped their arguments (Loguru uses `{}`-style formatting)
- An empty or whitespace-only JWT secret is now treated as unset

### Removed
- Unused `oauth2_enabled` and `oauth2_session_secret` settings
- Unreachable legacy pipeline chain: `_run_pipeline_analysis` handler, `GhidraPipelineRunner`, `GhidraRequest`, and the `TRAINING_PIPELINE` / `PREDICTION_PIPELINE` compositions (the live flows use the `*_FROM_DB_PIPELINE` variants)
- Unreferenced `SimilarityComputationNotFoundError` and `SimilarityComputationAccessError` exceptions
- Test-only `BinarySimilarityService.get_similarity_color` helper (the frontend has its own JS implementation)
- Dead `DataHandler.bin_dictionary` state, unused `RequestContext` property setters, and unused `get_task_id` helper
- Unused `models/` directory from the Docker image and docker-compose volume
- `app/utils/helpers.py` (its single constant was consolidated into `app/api/types.py`)
- The `"UUID Not Found"` sentinel from the SSE terminal-status set (now handled explicitly)

### Security
- Added HSTS header with `max-age=31536000; includeSubDomains; preload`
- Request body size limiting based on `max_file_size_mb` configuration
- Refresh token cookie scoped to `/auth/refresh` path with `SameSite=strict`
- Application refuses to start in production with default JWT secret
- Production security checks are re-run when configuration is reloaded at runtime

## [0.2.0] - 2026-07-07

### Added
- Dangerous function detection and scanning with decompiled usage context
- Dashboard improvements and bug fixes across web endpoints
- Usage documentation (docs/USAGE.md) and danger function documentation
- Unit test coverage for new functionality

### Changed
- Reworked request handling and web endpoints for improved maintainability
- Updated logging configuration and utilities
- Added type stubs for PyGhidra and Ghidra/Java interop

### Fixed
- Various bug fixes across services, endpoints, and utilities

## [0.1.0] - 2024-01-01

### Added
- Initial release of Glyph binary analysis tool
- Architecture-independent binary analysis using NLP
- Function fingerprinting with TF-IDF vectorization
- ML-powered function classification using scikit-learn
- Ghidra integration via PyGhidra
- FastAPI REST API with comprehensive endpoints
- Jinja2-based web UI
- JWT authentication (HS256) with joserfc
- Argon2id password hashing
- Rate limiting with slowapi
- Structured logging with Loguru
- Pydantic-based configuration management with YAML support
- Pipeline pattern for pluggable processing steps
- Secure deserialization with class whitelist/blacklist
- SQLAlchemy ORM models for database abstraction
- Async SQLite database with WAL mode
- Dangerous function detection and scanning
- Code reuse detection across binaries
- Background task processing with queue-based service
- E2E testing with Playwright
- Comprehensive unit test suite

[0.5.0]: https://github.com/Xenios91/Glyph/releases/tag/v0.5.0
[0.4.1]: https://github.com/Xenios91/Glyph/releases/tag/v0.4.1
[0.4.0]: https://github.com/Xenios91/Glyph/releases/tag/v0.4.0
[0.3.0]: https://github.com/Xenios91/Glyph/releases/tag/v0.3.0
[0.2.0]: https://github.com/Xenios91/Glyph/releases/tag/v0.2.0
[0.1.0]: https://github.com/Xenios91/Glyph/releases/tag/v0.1.0
