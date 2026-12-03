[CmdletBinding()]
param(
    [string]$SourceDirectory,

    [Parameter(Mandatory)]
    [string]$Sqlite,

    [Parameter(Mandatory)]
    [string]$OutputDatabase,

    [string]$ImageGuardManifest,

    [switch]$Force
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot '../../tools/content-db-io.ps1')

if ([string]::IsNullOrWhiteSpace($SourceDirectory)) {
    $SourceDirectory = Join-Path $PSScriptRoot '..\source'
}
if ([string]::IsNullOrWhiteSpace($ImageGuardManifest)) {
    $ImageGuardManifest = Join-Path $PSScriptRoot '..\image-guards\th14_100b.json'
}

foreach ($path in @($SourceDirectory, $Sqlite)) {
    if (-not (Test-Path -LiteralPath $path)) { throw "Required path not found: $path" }
}
$sourcePath = (Resolve-Path -LiteralPath $SourceDirectory).Path
$sqlitePath = (Resolve-Path -LiteralPath $Sqlite).Path
$imageGuardPath = [IO.Path]::GetFullPath(
    $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($ImageGuardManifest))
if (-not (Test-Path -LiteralPath $imageGuardPath -PathType Leaf)) {
    throw "Image guard manifest not found: $imageGuardPath"
}
$outputPath = [IO.Path]::GetFullPath($ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($OutputDatabase))
if ([IO.Path]::GetFileName($outputPath) -cne 'lilypatch.th14.db') {
    throw 'The formal TH14 content database must be named lilypatch.th14.db.'
}
$outputParent = Split-Path -Parent $outputPath
[IO.Directory]::CreateDirectory($outputParent) | Out-Null
if (Test-Path -LiteralPath $outputPath -PathType Container) {
    throw "A directory exists where the content DB is required: $outputPath"
}
if ((Test-Path -LiteralPath $outputPath -PathType Leaf) -and -not $Force) {
    throw "Output database already exists: $outputPath. Pass -Force to replace it."
}

$utf8 = [Text.UTF8Encoding]::new($false, $true)
$sourceVerifier = Join-Path $PSScriptRoot 'verify_source.py'
$sourceReport = & python $sourceVerifier $sourcePath --image-guards $imageGuardPath
if ($LASTEXITCODE -ne 0) { throw 'Source or image guard validation failed.' }
$entries = [Collections.Generic.List[object]]::new()
$paths = [Collections.Generic.HashSet[string]]::new([StringComparer]::Ordinal)
$totalBytes = [long]0
$snapshot = ConvertFrom-Json -InputObject $sourceReport
foreach ($item in $snapshot.resources) {
    $bytes = [Convert]::FromBase64String($item.payload)
    $totalBytes += $bytes.Length
    [void]$paths.Add($item.resource)
    $entries.Add([pscustomobject]@{ Resource = $item.resource; Bytes = $bytes; Hash = $item.sha256; Encoding = $item.encoding })
}

$dialogCompiler = Join-Path $PSScriptRoot '..\..\tools\startup_dialog_text.py'
$dialogReport = & python $dialogCompiler --game th14 --guard
if ($LASTEXITCODE -ne 0) { throw 'Startup dialog layout/guard validation failed.' }
$startupGuard = $dialogReport | ConvertFrom-Json
$contentBytes = $totalBytes

# Old custom tables remain hash-locked provenance, but never enter the delivery DB.
$active = [Collections.Generic.List[object]]::new()
foreach ($entry in $entries) {
    if ($entry.Resource.ToLowerInvariant() -in @('spellcard.txt', 'nonstd.txt')) {
        $contentBytes -= $entry.Bytes.Length
    } else { $active.Add($entry) }
}
$entries = $active
$archiveCompiler = Join-Path $PSScriptRoot '..\..\tools\archive_text_json.py'
$archiveFolder = Join-Path $outputParent ('.archive-text-' + [Guid]::NewGuid().ToString('N'))
$archiveGuards = @()
try {
    $archiveReport = & python $archiveCompiler --game th14 --export $archiveFolder
    if ($LASTEXITCODE -ne 0) { throw 'Archive text source validation failed.' }
    $archiveGuards = @($archiveReport | ConvertFrom-Json)
    $retired = @($archiveGuards | ForEach-Object { $_.imported_resource_path })
    $active = [Collections.Generic.List[object]]::new()
    foreach ($entry in $entries) {
        if ($entry.Resource -in $retired) { $contentBytes -= $entry.Bytes.Length }
        else { $active.Add($entry) }
    }
    $entries = $active
    foreach ($item in $archiveGuards) {
        $bytes = [IO.File]::ReadAllBytes($item.file)
        if (-not $paths.Add($item.resource_path)) { throw 'Archive text resource collision.' }
        $entries.Add([pscustomobject]@{Resource=$item.resource_path; Bytes=$bytes; Hash=$item.sha256; Encoding='UTF-8'})
        $contentBytes += $bytes.Length
    }
} finally {
    foreach ($item in $archiveGuards) {
        if (Test-Path -LiteralPath $item.file -PathType Leaf) { Remove-Item -LiteralPath $item.file }
    }
    if (Test-Path -LiteralPath $archiveFolder -PathType Container) { Remove-Item -LiteralPath $archiveFolder }
}
$fixedCompiler = Join-Path $PSScriptRoot '..\..\tools\text_json_pairs.py'
$fixedFolder = Join-Path $outputParent ('.fixed-text-' + [Guid]::NewGuid().ToString('N'))
try {
    $fixedReport = & python $fixedCompiler --game th14 --export $fixedFolder
    if ($LASTEXITCODE -ne 0) { throw 'Fixed text source validation failed.' }
    foreach ($item in @($fixedReport | ConvertFrom-Json)) {
        $bytes = [IO.File]::ReadAllBytes($item.file)
        if (-not $paths.Add($item.resource_path)) { throw 'Fixed text resource collision.' }
        $entries.Add([pscustomobject]@{Resource=$item.resource_path; Bytes=$bytes; Hash=$item.sha256; Encoding='UTF-8'})
        $contentBytes += $bytes.Length
    }
} finally {
    foreach ($name in @('spells.json','hardcoded.json')) {
        $file = Join-Path $fixedFolder $name
        if (Test-Path -LiteralPath $file -PathType Leaf) { Remove-Item -LiteralPath $file }
    }
    if (Test-Path -LiteralPath $fixedFolder -PathType Container) { Remove-Item -LiteralPath $fixedFolder }
}

$imageGuards = $snapshot.image_guards
$directGuards = $snapshot.direct_resources

$databaseWriter = Join-Path $PSScriptRoot '..\..\tools\base_content_db.py'
$temporaryDatabasePath = Join-Path ([IO.Path]::GetTempPath()) "lilypatch-th14-content-$PID-$([Guid]::NewGuid().ToString('N')).db"
$stagedOutputPath = Join-Path $outputParent ".lilypatch-th14-$PID-$([Guid]::NewGuid().ToString('N')).pending"
$planPath = "$stagedOutputPath.json"
try {
    $plan = @{
        metadata = [ordered]@{
            format_name = 'lilypatch-content.db'
            schema_version = '2'
            content_version = 'lilypatch-source-v2'
            minimum_launcher_version = '0.1.4'
        }
        target = @('th14_100b', 'th14.exe', 'F08E885E28D2E0FC8C579E88034DD7DE8F2A648D8F08CE781CF08EADC9FFE353',
                   32, 'thdat', 'suspended-injection', 1)
        resources = @(
            foreach ($entry in $entries) {
                @{
                    path = $entry.Resource
                    encoding = $entry.Encoding
                    length = $entry.Bytes.Length
                    sha256 = $entry.Hash
                    payload = [Convert]::ToBase64String($entry.Bytes)
                }
            }
        )
        resource_guards = @(
            ,@($startupGuard.resource_path, $startupGuard.original_sha256, $startupGuard.original_bytes)
            foreach ($guard in ($archiveGuards + $directGuards)) {
                ,@($guard.resource_path, $guard.original_sha256, $guard.original_bytes)
            }
        )
        image_guards = @(
            foreach ($guard in $imageGuards) {
                ,@($guard.resource_path, $guard.original_sha256, $guard.original_bytes, $guard.width, $guard.height, $guard.thtx_format)
            }
        )
    }
    [IO.File]::WriteAllText($planPath, (ConvertTo-Json -InputObject $plan -Depth 8 -Compress), $utf8)
    & python $databaseWriter --plan $planPath --output $temporaryDatabasePath
    if ($LASTEXITCODE -ne 0) { throw 'Shared base content DB assembly failed.' }
    $verification = Invoke-LilyPatchSqlite -ReadOnly $sqlitePath $temporaryDatabasePath @(
        'PRAGMA foreign_keys = ON;', 'PRAGMA integrity_check;',
        "SELECT count(*) FROM resource_override WHERE target_id = 'th14_100b';",
        "SELECT count(*) FROM resource_guard WHERE target_id = 'th14_100b';",
        "SELECT count(*) FROM image_guard WHERE target_id = 'th14_100b';",
        "SELECT count(*) FROM resource_override WHERE target_id = 'th14_100b' AND resource_path = 'lilypatch/th14/spells.json';",
        "SELECT count(*) FROM resource_override WHERE target_id = 'th14_100b' AND resource_path = 'lilypatch/th14/hardcoded.json';")
    $lines = @($verification -split "`r?`n" | Where-Object { $_ -ne '' })
    if ($lines.Count -ne 6 -or $lines[0] -ne 'ok' -or [int]$lines[1] -ne $entries.Count -or
        [int]$lines[2] -ne (1 + $archiveGuards.Count + $directGuards.Count) -or [int]$lines[3] -ne $imageGuards.Count -or [int]$lines[4] -ne 1 -or
        [int]$lines[5] -ne 1) {
        throw 'Generated content DB failed integrity or override-count verification.'
    }
    [IO.File]::Copy($temporaryDatabasePath, $stagedOutputPath, $false)
    if ((Get-FileHash -LiteralPath $temporaryDatabasePath -Algorithm SHA256).Hash -ne
        (Get-FileHash -LiteralPath $stagedOutputPath -Algorithm SHA256).Hash) {
        throw 'Copied content DB failed byte-for-byte verification.'
    }
    Move-LilyPatchFileAtomically $stagedOutputPath $outputPath
}
finally {
    foreach ($path in @($temporaryDatabasePath, $stagedOutputPath, $planPath)) {
        if (Test-Path -LiteralPath $path -PathType Leaf) { [IO.File]::Delete($path) }
    }
}

[pscustomobject]@{
    database = $outputPath
    target_id = 'th14_100b'
    resources = $entries.Count
    image_guards = $imageGuards.Count
    direct_image_guards = $directGuards.Count
    startup_dialogs = 1
    bytes = $contentBytes
    sha256 = (Get-FileHash -LiteralPath $outputPath -Algorithm SHA256).Hash.ToUpperInvariant()
} | ConvertTo-Json


