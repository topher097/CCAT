# src/

## Responsibility

Python source root; contains only the installable `ccat` package.

## Design

Single top-level package (src layout), no namespace packages or sibling
modules. See `src/ccat/codemap.md` for the package entry point, acquisition
stage and external adapters.

## Flow

`pyproject.toml` maps console scripts `ccat`, `gdrive`, `zite` into
`ccat`, `ccat.gdrive`, and `ccat.zite`; tests and tooling import `ccat.*`
directly from this directory.

## Integration

Documented per subdirectory: start at `src/ccat/codemap.md`, then the codemaps
for `api/`, `db/`, `services/`, `jobs/`, `domain/`, `engines/`, `audit/`,
`clarify/`.
