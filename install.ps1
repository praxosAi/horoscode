# Installs the Horoscode skill for the coding agents on this machine. Nothing else is changed.
$ErrorActionPreference = "Stop"
$repo = if ($env:PRAXOS_AUDIT_REPO) { $env:PRAXOS_AUDIT_REPO } else { "https://github.com/praxosAi/horoscode" }
$py = $null
foreach ($c in @("py", "python3", "python")) { if (Get-Command $c -ErrorAction SilentlyContinue) { $py = $c; break } }
if (-not $py) { Write-Host "Horoscode needs Python 3.9 or newer. Install Python, or use: uvx horoscode"; exit 1 }
$tmp = Join-Path ([System.IO.Path]::GetTempPath()) ("praxos-audit-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $tmp | Out-Null
try {
  Write-Host "Fetching $repo"
  $zip = Join-Path $tmp "src.zip"
  Invoke-WebRequest -Uri "$repo/archive/refs/heads/main.zip" -OutFile $zip -UseBasicParsing
  Expand-Archive -Path $zip -DestinationPath $tmp
  $installer = Get-ChildItem -Path $tmp -Recurse -Filter install.py | Select-Object -First 1
  if ($py -eq "py") { & py -3 $installer.FullName @args } else { & $py $installer.FullName @args }
} finally {
  Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue
}
