# TaroDisk MCP discovery and release verification

## Public identity

| Field | Value |
| --- | --- |
| Name | TaroDisk |
| Official Registry ID | `io.github.usetarokit/tarodisk-cleanup-windows` |
| npm | [tarodisk-mcp](https://www.npmjs.com/package/tarodisk-mcp) |
| Repository | https://github.com/usetarokit/tarodisk |
| Install guide | [Windows AI clients](mcp-clients.md) |
| Platform | Windows 10 and 11 x64, local stdio |
| License | GPL-3.0-only |
| Short description | Windows disk space analyzer and cleanup for AI agents. Find duplicates, large files and caches. |
| Categories | Developer tools, file management, storage |
| Search terms | Windows, disk cleanup, disk space, duplicate files, Claude Code, Codex, Antigravity, Grok Build |

**Directory description**

TaroDisk helps Windows users investigate a full drive from their AI assistant. Check free space and Recycle Bin usage, compare scans to see which folders grew, and verify duplicate files by content. Review proposed cleanups in TaroDisk before anything is removed. Users can restrict access to read-only tools and exclude private folders. Local stdio requires TaroDisk for Windows. The npm package launches the installed app. Results shared with a cloud AI can include file names and paths.

**Demo prompt**

> What grew on my C: drive? Check when TaroDisk last scanned it and show changes if two scans are available. Do not delete anything.

## Publication order

1. Verify the Windows build and installed launcher. Assemble the Setup EXE, portable ZIP, checksums, signed update JSON and extension for the same release. The signing key stays on the release PC.
2. Check npm ownership with `npm whoami`, inspect `npm pack --dry-run` under `mcp/`, then publish the reviewed tarball as public. The account owner may need browser verification. Confirm the package's `mcpName` matches the Registry ID exactly. [npm publishing](https://docs.npmjs.com/creating-and-publishing-unscoped-public-packages/)
3. With both npm and MCPB available, attach the generated **server.json** to the GitHub release. Keep server-mcpb.json for manual MCPB-only recovery. The automated publication requires both packages. Verify the download URL and SHA-256 against the actual public bytes. [Registry package requirements](https://modelcontextprotocol.io/registry/package-types)
4. Run the repository's **Publish TaroDisk MCP metadata** workflow on master with the published desktop version. It uses GitHub OIDC for this namespace. Check the public record before declaring success. Previously published versions cannot be edited in place. [GitHub OIDC](https://modelcontextprotocol.io/registry/github-actions) · [Registry versioning](https://modelcontextprotocol.io/registry/versioning)
5. Check both keyword search and downstream directories. Publication, indexing and downloads are separate observations. None measures unique desktop users.

## Reproducible audit

From the repository root, run the read-only checker. It uses Python's standard library, public HTTPS requests and no account credentials. It opens the extension in memory without running its code.

```powershell
py -3.12 tools/check_mcp_discovery.py --version 0.3.12
py -3.12 tools/check_mcp_discovery.py --require-directories
```

The desktop version defaults to app.py and the launcher version to `mcp/package.json`. Pass `--npm-version` if the launcher has its own version. Repeat `--keyword` to replace the four default Registry queries. The checker verifies the active record, the two package entries, the public npm package, the npm search result, the extension manifest and matching GitHub, Registry and downloaded SHA-256 values. It checks the first 100 latest results for each query. Once superseded, an older version can still exist even though latest-version search no longer returns it.

| Output | Interpretation |
| --- | --- |
| `publication_verified` | The npm package, extension, GitHub metadata and active Registry listing match, including all three hashes. |
| distribution_verified | Publication passed and both listings also link the pinned npm launcher. |
| search_verified | npm brand search and each requested Registry search returned the expected versions. The default exit status requires this and distribution verification. |
| Glama deployment | A matching page alone leaves deployment unknown. An explicit missing-release warning marks it unavailable. |
| `directory_probes_verified` | Both probed third-party URLs returned matching content. This is independent of primary publication. |
| `not_found`, `no_match`, `unverified` | Respectively HTTP 404, no matching entry in the response, or an inconclusive network or parsing failure. Recheck the directory manually if its URL pattern has changed. |
| Exit codes | 0 for primary success, 1 for failed primary checks, 2 if primary checks passed and required third-party probes did not. |

The [official search interface](https://registry.modelcontextprotocol.io/?q=tarodisk) searches names. Check [tarodisk](https://registry.modelcontextprotocol.io/?q=tarodisk), [disk](https://registry.modelcontextprotocol.io/?q=disk), [cleanup](https://registry.modelcontextprotocol.io/?q=cleanup) and [windows](https://registry.modelcontextprotocol.io/?q=windows) separately. A phrase with spaces may behave differently from the hyphenated name. npm keywords and the website help broader searches.

## Follow-up by directory

Checked 2026-12-26, Taiwan time. A directory policy or submission form is not proof of a live listing.

| Destination | Action and account requirements |
| --- | --- |
| [VerifyMCP](https://verifymcp.io/about) | Syncs the official Registry continuously. Check its search after publication. No separate submission is documented for sync. |
| [The World of AI](https://theworldofai.org/mcp/) | Refreshes a selection from the official Registry daily. Inclusion is discretionary. |
| [PulseMCP](https://www.pulsemcp.com/submit) | Currently pauses submissions and says Registry imports will resume when the pipeline reopens. Check [search](https://www.pulsemcp.com/servers?q=tarodisk) before following up. |
| [MCP Central](https://mcpcentral.io/) | Check the catalog by Registry ID. Its use of Registry data does not establish a guaranteed ingestion time. |
| [Glama](https://glama.ai/mcp/faq) | Search [TaroDisk](https://glama.ai/mcp/servers?query=tarodisk) first. For a missing local stdio server, use Add Server with the GitHub repository, name and description above. Use the GitHub owner identity to claim the page. Glama's hourly automatic connector sync applies to Streamable HTTP. |
| [GitHub MCP Registry](https://docs.github.com/en/copilot/concepts/customizations/mcp) | A separate curated catalog. Check [GitHub](https://github.com/mcp) separately. An official Registry record does not guarantee inclusion. |
| [MCP Market](https://mcpmarket.com/submit) and [MCP.so](https://mcp.so/submit) | Optional commercial submission forms. Check current terms, contact information, and obtain explicit spending approval before placing any paid order. |

### Glama

Approved, claimed and first released on 2026-12-26. Do not submit it again. The `usetarokit` account manages [the listing](https://glama.ai/mcp/servers/usetarokit/tarodisk) under **Admin**. Auto-Release is on, so Glama builds a new version from each GitHub release. If a build fails, run **Repository → Sync Server**, then **Dockerfile → Build & Release** with these settings:

- CMD arguments: `["python", "mcp_server.py"]`
- Python version: 3.12. No build steps or environment variables are needed.

In the container the server starts and lists its tools. Every tool call answers that TaroDisk needs Windows. The listing must keep saying that TaroDisk is for Windows only.

Keep a dated record of each confirmed listing URL. Do not report a pending submission, HTTP error, or a matching product name from another publisher as an inclusion.
