# Connect TaroDisk to a Windows AI assistant

Install [TaroDisk for Windows x64](https://github.com/usetarokit/tarodisk/releases/latest) 0.3.11 or later. Start the AI client once, open **TaroDisk → Settings → AI Assistants**, choose read-only access for a first test, and click **Connect** next to your client. Restart the client. This route works with the portable ZIP, needs no Node.js, and offers **Disconnect** in the same place.

Use **one** setup method per client. Keep the app on the Windows machine running the client. Remote, browser-only and WSL sessions may run on a different computer or operating system. To use the plugin or the npm launcher you need the Windows Setup edition and Node.js 18+. The launcher looks up the installed program. It cannot install TaroDisk for you.

## Claude Code and Claude Desktop

In a current [Claude Code session](https://code.claude.com/docs/en/plugins/install), install the plugin and skill together.

```text
/plugin install tarodisk --marketplace usetarokit/tarodisk
```

If your client rejects `--marketplace`, use these two lines in Claude Code. They also work as separate terminal commands if you replace the leading slash with `claude `.

```text
/plugin marketplace add usetarokit/tarodisk
/plugin install tarodisk@usetarokit
```

For **Claude Desktop** on Windows, open the [0.3.12 extension](https://github.com/usetarokit/tarodisk/releases/download/v0.3.12/tarodisk-mcp-0.3.12.mcpb) after installing the desktop application with Setup or [Scoop](https://github.com/usetarokit/scoop-bucket). Check the publisher and permissions in Claude. If extensions are disabled, check your organization's policy.

## Local CLIs

In PowerShell, choose one row. The npm commands require the [published package](https://registry.npmjs.org/tarodisk-mcp/0.3.12). Check that its `mcpName` is `io.github.usetarokit/tarodisk-cleanup-windows`. Windows uses `cmd.exe /d /c` to resolve the npx command shim.

| Client | Command |
| --- | --- |
| Codex | `codex mcp add tarodisk -- cmd.exe /d /c npx -y tarodisk-mcp@0.3.12` |
| [Antigravity CLI](https://antigravity.google/docs/mcp/) | `agy mcp add tarodisk cmd.exe /d /c npx -y tarodisk-mcp@0.3.12` |
| [Grok Build terminal](https://docs.grok.com/build/features/mcp-servers) | `grok mcp add tarodisk -- cmd.exe /d /c npx -y tarodisk-mcp@0.3.12` |

For **Gemini CLI**, use the native executable. In the extracted portable folder, run `gemini mcp add --scope user tarodisk (Resolve-Path .\TaroDiskMCP.exe).Path`. For a custom installation, use the [executable lookup and direct commands](ai-setup.md). This also works without npm for Claude Code and Codex.

**Grok Bot** executes stdio servers on its cloud computer. It cannot inspect this PC through that configuration. For local access choose Grok Build on Windows. [Grok Bot transports](https://docs.grok.com/grok-bot/mcp)

## JSON clients

Merge just the `tarodisk` entry into the client's existing server map. Keep other entries and settings. For the portable ZIP use the absolute path to your own `TaroDiskMCP.exe` as `command` with an empty `args` array. In JSON write Windows path separators as `\\`.

```json
{
  "mcpServers": {
    "tarodisk": {
      "command": "cmd.exe",
      "args": ["/d", "/c", "npx", "-y", "tarodisk-mcp@0.3.12"]
    }
  }
}
```

| Client | Where the entry belongs |
| --- | --- |
| [Antigravity App and CLI](https://antigravity.google/docs/build-mcp-servers/) | `%USERPROFILE%\.gemini\config\mcp_config.json`. Earlier installations can use their own `antigravity-ide` or `antigravity` folder under `.gemini`. Use the one opened by the client's MCP settings. |
| Cursor and [Grok Build Agents Window](https://docs.grok.com/build/agents-window/mcp) | `%USERPROFILE%\.cursor\mcp.json`. Check for shared entries before adding a second one. |
| Windsurf | `%USERPROFILE%\.codeium\windsurf\mcp_config.json` |
| [LM Studio](https://lmstudio.ai/docs/app/mcp) | Edit `mcp.json` in the app. |
| [VS Code](https://code.visualstudio.com/docs/agents/reference/mcp-configuration) | Editor-managed `mcp.json` uses **servers** instead of **mcpServers**. Set `"type": "stdio"` inside the tarodisk entry. Native Copilot configuration uses **mcpServers** in `.mcp.json` or user `mcp-config.json`. |
| Other local MCP clients | Select stdio and enter the command and arguments above in order. There is no remote URL or TaroDisk API key. |

## Check the connection

Try “Use TaroDisk overview to show free space on each drive. Do not scan or clean anything.” If unavailable, check the client's MCP tools list, desktop access level and the location of the installed executable. If moving a portable folder, reconnect it from its new location.

TaroDisk can hide private folders from its own tools. File names and paths returned to an AI may reach that AI's provider. Independent shell access is outside these controls. Use the desktop review window to approve or reject a proposed cleanup. To undo a manual setup, remove only the corresponding server or plugin in that client and restart it.
