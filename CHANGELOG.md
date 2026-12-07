# Changelog

Notable changes to this project. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and versions follow [Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.2.0]

### Added

- `check_binary_architecture`: the CPU architectures in a Mach-O or ELF binary inside the allowed roots, read from the first 4 KiB without running it.
- `--tool NAME` (repeatable) adds tools to `check_tools`. Names are looked up on `PATH` like the defaults; a name with a slash is refused.
- `find_port_listeners` reports each process's working directory (`cwd`), to show which project a listener was started from.

## [0.1.0]

### Added

- MCP server over stdio with three read-only tools that return structured results: `check_tools`, `find_port_listeners` and `compare_env_keys`.
- `check_tools`: where common developer tools resolve on `PATH`, their versions, the copies they hide, and `PATH` problems.
- `find_port_listeners`: processes listening on a TCP port, parsed from `lsof` field output.
- `compare_env_keys`: missing and extra dotenv keys, and the first 20 file problems of each file by line number, with a total count; values never leave the server. Only files named `.env`, `.env.*` or `*.env` are read, files that are mostly not `KEY=value` are refused, and base64 padding lines are never taken for keys.
- `--root` limits file access to the given directories, after resolving `..` and symlinks, and the file is then opened from the root without following symlinks; without it, file tools refuse every path. FIFOs and devices are refused before they are opened, and reads are capped.
- External programs run only from absolute `PATH` directories, with fixed arguments, timeouts, capped output and no stdin; control characters in anything from the system are replaced.
