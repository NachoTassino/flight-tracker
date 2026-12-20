# Daily real scan: refresh docs/data/latest.json and push it to main so the site shows it.
# A scan that finds no flights is not committed, so the last real scan stays up.
$ErrorActionPreference = 'Continue'
$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo
New-Item -ItemType Directory -Force logs | Out-Null
$log = Join-Path $repo 'logs\daily_scan.log'

& {
    "===== $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') ====="
    git checkout main
    git pull --ff-only
    if ($LASTEXITCODE -ne 0) { 'git pull failed; stopping.'; return }

    & .venv\Scripts\python.exe -m flightscan --to JAPAN --nights 14-21 --site

    $count = & .venv\Scripts\python.exe -c "import json;print(len(json.load(open('docs/data/latest.json',encoding='utf-8')).get('offers') or []))"
    "Offers in latest.json: $count"
    git diff --quiet -- docs/data/latest.json
    $changed = $LASTEXITCODE -ne 0
    if ([int]$count -lt 1) {
        'No flights found; keeping the last real scan.'
        git checkout -- docs/data/latest.json
    } elseif (-not $changed) {
        'Results unchanged; nothing to commit.'
    } else {
        git add docs/data/latest.json
        git commit -m "Scan results $(Get-Date -Format 'yyyy-MM-dd')"
        git push origin main
    }
} *>&1 | Out-File -Append -Encoding utf8 $log
