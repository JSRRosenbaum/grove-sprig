# Optional MCP servers for Sprig

Sprig does **not** edit any agent harness's MCP configuration during installation. This keeps existing user configs untouched and avoids injecting unexpected tools into every session.

When the user asks to enable a companion MCP server, verify the binary is installed, confirm which harness config to update, back up that file first, and merge only the requested server entry.

## `artifact-server`

Self-hosted publishing, versioning, review, and commenting for finished HTML/file artifacts (`https://github.com/plannotator/artifact-server`).

### Check installation

```sh
which artifactserver
artifactserver --version
artifactserver doctor
```

If missing, install a verified release tarball from the repository's GitHub releases (note: the bundled `bin/artifactserver` resolves `../dist` relative to `dirname "$0"`, so use a wrapper script in `~/.local/bin/artifactserver` that `exec`s the real binary rather than a bare symlink).

### Server definition (stdio)

- **Name:** `artifact-server`
- **Transport:** `stdio`
- **Command:** `artifactserver` (or absolute path, e.g. `~/.local/bin/artifactserver`)
- **Args:** `["mcp"]`

Starting `artifactserver mcp` lazily starts/connects to the managed local service under `~/.artifact-server` on loopback.

### Example harness entries

**OMP (`~/.omp/agent/mcp.json`, under `mcpServers`):**

```json
"artifact-server": {
  "type": "stdio",
  "command": "artifactserver",
  "args": ["mcp"]
}
```

**Claude Code:**

```sh
claude mcp add --scope user artifact-server -- artifactserver mcp
```

**Codex:**

```sh
codex mcp add artifact-server -- artifactserver mcp
```

### Usage notes

- Running `artifactserver publish` outside `$HOME` defaults `--data` to `./.artifact-server`. Pass `--data ~/.artifact-server` to target the default managed instance.
- For private (default) artifacts, share `links.review`; `links.artifact` redirects to the content host and requires a content session unless published with `--public`.
- Restart the harness (or reload MCP) after editing its MCP config.

## Adding more Sprig companion MCPs

List new optional MCPs in this file with their binary check, stdio/HTTP transport, exact registration snippets, and any platform caveats. Keep registration explicit and opt-in rather than mutating harness configs in `sprig/install.py`.
