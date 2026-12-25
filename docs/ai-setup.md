# Set up TaroDisk for an AI program

These steps are written for an AI assistant running on the user's own Windows 10/11 PC. The user asked you to do this by pasting a prompt from tarokit.com or the TaroDisk README. A person can follow them too.

You are adding two things: the **MCP server** (`TaroDiskMCP.exe`), which gives you the tools, and the **skill**, which tells you how to use them well. Both come with TaroDisk 0.3.11 or later. Use PowerShell, and do not run anything as administrator.

## 1. Find TaroDisk

```powershell
$key = 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{8E7B4F2A-6C3D-4F1E-9A5B-2D8C1E7F4A90}_is1'
$dir = 'HKCU:', 'HKLM:' | ForEach-Object { (Get-ItemProperty "$_\$key" -ErrorAction SilentlyContinue).InstallLocation } | Select-Object -First 1
$dir; if ($dir) { Test-Path (Join-Path $dir 'TaroDiskMCP.exe') }
```

- A folder and `True`: go to step 3.
- A folder and `False`: the installed version is too old. Do step 2, which updates it in place and keeps its settings.
- Nothing: do step 2. If the user has the portable ZIP, set `$dir` to the folder that holds `TaroDiskMCP.exe` and go to step 3.

## 2. Install or update it

Tell the user you are about to download and install TaroDisk (free, open source, no administrator rights needed, not code-signed) from its GitHub release, and wait for their OK. If TaroDisk is open, ask them to close it.

```powershell
$release = Invoke-RestMethod https://api.github.com/repos/usetarokit/tarodisk/releases/latest
$tmp = New-Item -ItemType Directory (Join-Path $env:TEMP "tarodisk-$([guid]::NewGuid())")
foreach ($asset in $release.assets | Where-Object name -match 'Setup-.*\.exe$|^SHA256SUMS') {
    Invoke-WebRequest $asset.browser_download_url -OutFile (Join-Path $tmp $asset.name) -UseBasicParsing
}
$setup = Get-ChildItem $tmp -Filter '*Setup-*.exe'
$line = Get-Content (Get-ChildItem $tmp -Filter 'SHA256SUMS*').FullName | Where-Object { $_ -like "*$($setup.Name)*" }
if (-not $line -or ($line -split '\s+')[0] -ne (Get-FileHash $setup.FullName).Hash) { throw 'The checksum does not match. Do not run this file.' }
Start-Process -Wait $setup.FullName -ArgumentList '/VERYSILENT', '/NORESTART', '/SP-'
```

Run step 1 again. If `TaroDiskMCP.exe` is still missing, the latest release is older than 0.3.11: stop and tell the user.

> A person can skip steps 3 and 4: open TaroDisk > **Settings** > **AI Assistants** and press **Connect** next to the AI program. It does the same thing.

## 3. Add the MCP server

Run this for the AI program you are:

```powershell
$mcp = Join-Path $dir 'TaroDiskMCP.exe'
claude mcp add --scope user tarodisk -- $mcp    # Claude Code
codex mcp add tarodisk -- $mcp                  # Codex
gemini mcp add --scope user tarodisk $mcp       # Gemini CLI
```

Any other MCP program (Claude Desktop, Cursor and so on): add this entry to its MCP settings file. Keep the entries that are already there, and write each `\` in the path as `\\`.

```json
{ "mcpServers": { "tarodisk": { "command": "C:\\full\\path\\to\\TaroDiskMCP.exe" } } }
```

If `tarodisk` is already registered with this path, leave it. If it has another path, replace only that entry.

## 4. Add the skill

Skip this if your program has no skills folder. Use `.claude\skills` for Claude Code, `.agents\skills` for Codex and Gemini CLI.

```powershell
$skills = Join-Path $HOME '.claude\skills'
New-Item -ItemType Directory -Force $skills | Out-Null
Copy-Item (Join-Path $dir '_internal\skills\tarodisk') $skills -Recurse -Force
```

## 5. Check and finish

```powershell
& $mcp overview
```

JSON with the drives and their free space means it works. This only reads. Then tell the user:

- what you installed and where;
- to restart this AI program, or start a new session, so the tools load;
- a first question to try, such as "What is filling my C: drive?";
- that nothing is cleaned until they press **Start Cleaning** in the TaroDisk window;
- that TaroDisk > **Settings** > **AI Assistants** is where they limit you to looking, hide folders from you, and see what you asked for;
- that with a cloud AI, the file and folder names in the results are sent to that AI's provider.

Do not scan or clean anything during setup.

## Undo

In TaroDisk > **Settings** > **AI Assistants**, press **Disconnect**. Or by hand:

```powershell
claude mcp remove --scope user tarodisk    # or: codex mcp remove tarodisk, gemini mcp remove --scope user tarodisk
Remove-Item (Join-Path $HOME '.claude\skills\tarodisk') -Recurse
```

Uninstall TaroDisk itself in Windows Settings > Apps.
