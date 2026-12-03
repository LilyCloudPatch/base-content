# Local I/O shared by content builders and channel staging tools.

function Invoke-LilyPatchSqlite {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory)][string]$Executable,
        [Parameter(Mandatory)][string]$Database,
        [Parameter(Mandatory)][AllowEmptyString()][string[]]$Lines,
        [switch]$ReadOnly,
        [switch]$Json,
        [string]$WorkingDirectory
    )

    $databasePath = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Database)
    if ([string]::IsNullOrWhiteSpace($WorkingDirectory)) {
        $WorkingDirectory = [IO.Path]::GetDirectoryName($databasePath)
    } else {
        $WorkingDirectory = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($WorkingDirectory)
    }
    $utf8 = [Text.UTF8Encoding]::new($false)
    $process = [Diagnostics.Process]::new()
    try {
        $start = $process.StartInfo
        $start.FileName = $Executable
        $start.WorkingDirectory = $WorkingDirectory
        $start.UseShellExecute = $false
        $start.CreateNoWindow = $true
        $start.RedirectStandardInput = $true
        $start.RedirectStandardOutput = $true
        $start.RedirectStandardError = $true
        $start.StandardInputEncoding = $utf8
        $start.StandardOutputEncoding = $utf8
        $start.StandardErrorEncoding = $utf8
        foreach ($argument in @('-batch', '-bail', '-init', 'NUL')) {
            $start.ArgumentList.Add($argument)
        }
        if ($ReadOnly) { $start.ArgumentList.Add('-readonly') }
        if ($Json) { $start.ArgumentList.Add('-json') }
        # sqlite3's Windows argv is ANSI. A percent-encoded file URI opens
        # the database without making its path depend on the child CWD.
        $start.ArgumentList.Add([Uri]::new($databasePath).AbsoluteUri)
        if (-not $process.Start()) { throw 'Unable to start sqlite3.' }

        # Drain both pipes while sending the SQL. An early -bail failure can
        # close stdin before the remaining statements have been written.
        $stdout = $process.StandardOutput.ReadToEndAsync()
        $stderr = $process.StandardError.ReadToEndAsync()
        $writeError = $null
        $inputWriter = $process.StandardInput
        try {
            $inputWriter.Write(($Lines -join [char]10) + [char]10)
            $inputWriter.Close()
        }
        catch [IO.IOException] {
            $writeError = $_
            $inputWriter.BaseStream.Dispose()
        }
        $process.WaitForExit()
        $output = $stdout.GetAwaiter().GetResult()
        $diagnostics = $stderr.GetAwaiter().GetResult()
        if ($process.ExitCode -ne 0) {
            throw "sqlite3 failed for $databasePath (exit $($process.ExitCode)). $($diagnostics.Trim())"
        }
        if ($null -ne $writeError) { throw $writeError }
        return $output.TrimEnd([char[]]([char]13, [char]10))
    }
    finally {
        $process.Dispose()
    }
}

function Copy-LilyPatchDatabaseSnapshot([string]$Sqlite, [IO.FileInfo]$Source, [string]$Destination) {
    # The SQLite backup API reads a consistent snapshot including committed WAL
    # pages. Both filenames use file URIs so the shell preserves Unicode paths.
    $destinationPath = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Destination)
    if (Test-Path -LiteralPath $destinationPath) {
        throw "Database snapshot already exists: $destinationPath"
    }
    $destinationUri = [Uri]::new($destinationPath).AbsoluteUri
    Invoke-LilyPatchSqlite $Sqlite $Source.FullName -ReadOnly -Lines @(
        '.timeout 5000',
        ".backup `"$destinationUri`""
    ) | Out-Null
}

function Move-LilyPatchFileAtomically([string]$Source, [string]$Destination) {
    # Callers stage on the destination volume and verify the staged file first.
    if ($null -eq ('LilyPatch.ContentTools.NativeFile' -as [type])) {
        Add-Type -TypeDefinition @'
using System.Runtime.InteropServices;
namespace LilyPatch.ContentTools {
    public static class NativeFile {
        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        public static extern bool MoveFileEx(string source, string destination, uint flags);
    }
}
'@
    }
    $replaceExisting = [uint32]0x00000001
    $writeThrough = [uint32]0x00000008
    if (-not [LilyPatch.ContentTools.NativeFile]::MoveFileEx($Source, $Destination, $replaceExisting -bor $writeThrough)) {
        $code = [Runtime.InteropServices.Marshal]::GetLastWin32Error()
        throw "Unable to atomically replace $Destination (Win32 error $code)."
    }
}
