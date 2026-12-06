param(
    [Parameter(Mandatory=$true)]
    [string]$PythonPath
)
$ErrorActionPreference = 'Stop'
$executable = (Get-Item -LiteralPath $PythonPath -ErrorAction Stop).FullName
if (-not (Test-Path -LiteralPath $executable -PathType Leaf) -or
    [IO.Path]::GetFileName($executable) -notmatch '^python(?:w)?\.exe$') {
    throw 'Choose a Python executable.'
}
& $executable -c 'import sys; sys.exit(sys.version_info < (3, 10))'
if ($LASTEXITCODE -ne 0) { throw 'Python 3.10 or newer is required.' }
$dataDir = if ($env:PLUGIN_DATA) {
    $env:PLUGIN_DATA
} else {
    Join-Path $env:USERPROFILE '.gemini\antigravity\plugin_data\agy-work-modes'
}
New-Item -ItemType Directory -Path $dataDir -Force | Out-Null
[IO.File]::WriteAllText(
    (Join-Path $dataDir 'python-path.txt'),
    $executable + [Environment]::NewLine,
    [Text.UTF8Encoding]::new($false)
)
Write-Output 'Python configured. Restart the modes MCP server in Antigravity.'
