# TaroDisk MCP for Windows

Ask Claude Code, Codex, Cursor or VS Code what grew on C:, which AI models are duplicated, or how much space old build folders use. Review each cleanup in TaroDisk before it runs.

## Install

Install [TaroDisk for Windows 10/11 x64](https://github.com/usetarokit/tarodisk/releases/latest) **0.3.11 or later** with the Setup installer or [Scoop](https://github.com/usetarokit/scoop-bucket). This package is a local stdio launcher for TaroDiskMCP.exe. It has no dependencies and does not download the desktop application. For the portable ZIP or to connect without Node, use **Settings → AI Assistants** in TaroDisk.

Choose one connection per client. Restart the client after setup.

### Claude Code plugin with the TaroDisk skill

With Node.js 18+ on Windows, paste this into recent Claude Code sessions.

    /plugin install tarodisk --marketplace usetarokit/tarodisk

If your version does not recognize --marketplace, use these two commands in Claude Code.

    /plugin marketplace add usetarokit/tarodisk
    /plugin install tarodisk@usetarokit

### Claude Desktop

Open the tarodisk-mcp-*.mcpb attachment from the [GitHub release](https://github.com/usetarokit/tarodisk/releases/latest). This extension uses the same launcher.

### npm clients

The [npm launcher](https://www.npmjs.com/package/tarodisk-mcp/v/0.3.12) is available independently of the MCP Registry. Use Node.js 18+ with the pinned version below. In PowerShell for Codex run

    codex mcp add tarodisk -- cmd.exe /d /c npx -y tarodisk-mcp@0.3.12

For an MCP client that reads JSON, add this server under mcpServers (servers in VS Code).

    {
      "tarodisk": {
        "command": "cmd.exe",
        "args": ["/d", "/c", "npx", "-y", "tarodisk-mcp@0.3.12"]
      }
    }

### Antigravity and Grok Build

Use one of these on the Windows PC running TaroDisk. Antigravity App and CLI use the shared config in ~/.gemini/config/mcp_config.json. Grok Bot runs stdio tools on its cloud computer and cannot reach this local drive through that connection.

    agy mcp add tarodisk cmd.exe /d /c npx -y tarodisk-mcp@0.3.12
    grok mcp add tarodisk -- cmd.exe /d /c npx -y tarodisk-mcp@0.3.12

## Try it

- What is filling my C: drive? Start with overview. Do not scan yet.
- Which folders grew since my last scan?
- Check for duplicate model files in my project. Show me a preview only.

In Settings → AI Assistants, choose read-only access, exclude private folders, or turn access off. The app processes scans locally. Results can include file names and paths that your AI client shares with its provider. Folder exclusions apply to TaroDisk tools only. Removing the plugin or npm connection is done in the client that added it.

[Setup and removal guide](https://github.com/usetarokit/tarodisk/blob/master/docs/ai-setup.md) · [Source and issues](https://github.com/usetarokit/tarodisk) · GPL-3.0-only
