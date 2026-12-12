<#
.SYNOPSIS
    Build, verify and package the Windows release of PatronHubDevs DBF Editor with Nuitka.

.DESCRIPTION
    1. Validates the project .venv and Python version.
    2. Installs the pinned build/test requirements into that .venv.
    3. Finds a C compiler (MSVC via vswhere). Nothing is downloaded unless -AllowDownloads.
    4. Runs the test suite (stop on failure).
    5. Cleans ONLY build\nuitka* and dist\ (paths checked to be inside the project).
    6. Compiles a standalone build with explicit Nuitka options; log kept in build\nuitka\build.log.
    7. Copies the result to a folder OUTSIDE the project and runs "--self-test" there with a
       minimal PATH (no .venv, no source tree).
    8. Writes release\BUILD-INFO.txt, release\SHA256SUMS.txt, a release zip + .sha256, and
       re-verifies every hash.
    Optional: -Onefile also builds a single-file exe and keeps it only if ITS self-test passes.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File packaging\build_nuitka.ps1
.EXAMPLE
    powershell -ExecutionPolicy Bypass -File packaging\build_nuitka.ps1 -Onefile
#>
[CmdletBinding()]
param(
    [switch]$Onefile,
    [switch]$AllowDownloads,
    [switch]$SkipTests,
    [ValidateSet('auto', 'msvc', 'mingw64', 'clang')]
    [string]$Compiler = 'auto'
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
$Name     = 'PatronHubDevs-DBF-Editor'
$VenvPy   = Join-Path $Root '.venv\Scripts\python.exe'
$BuildDir = Join-Path $Root 'build\nuitka'
$OneDir   = Join-Path $Root 'build\nuitka-onefile'
$DistRoot = Join-Path $Root 'dist'
$DistDir  = Join-Path $DistRoot $Name
$Release  = Join-Path $DistDir 'release'
$Log      = Join-Path $BuildDir 'build.log'

function Step([string]$Message) { Write-Host "`n==> $Message" -ForegroundColor Cyan }
function Fail([string]$Message) { Write-Host "`nBUILD FAILED: $Message" -ForegroundColor Red; exit 1 }

function Invoke-Native {
    # Runs a native command; PowerShell must not treat its stderr as a terminating error.
    param([string]$Exe, [string[]]$ArgList, [string]$LogFile)
    $old = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        if ($LogFile) { & $Exe @ArgList 2>&1 | Tee-Object -FilePath $LogFile -Append | Out-Host }
        else          { & $Exe @ArgList 2>&1 | Out-Host }
        $code = $LASTEXITCODE
    } finally { $ErrorActionPreference = $old }
    if ($code -ne 0) { Fail "$([IO.Path]::GetFileName($Exe)) $($ArgList[0..1] -join ' ') ... exited with code $code" }
}

function Assert-InsideProject([string]$Path) {
    $full = [IO.Path]::GetFullPath($Path)
    if (-not $full.StartsWith($Root + '\', [StringComparison]::OrdinalIgnoreCase)) {
        Fail "Refusing to delete '$full' - it is outside the project folder."
    }
    if ($full -match '\\(app|core|services|tests|assets|packaging|\.venv)(\\|$)') {
        Fail "Refusing to delete '$full' - it is a source/environment folder."
    }
}

function Remove-BuildPath([string]$Path) {
    if (Test-Path -LiteralPath $Path) {
        Assert-InsideProject $Path
        Remove-Item -LiteralPath $Path -Recurse -Force
    }
}

function Invoke-SelfTest([string]$ExePath, [string[]]$ArgList) {
    # Run from a copy outside the project with a minimal PATH so nothing from the
    # development environment can be picked up.
    $savedPath = $env:PATH; $savedPyPath = $env:PYTHONPATH; $savedHome = $env:PYTHONHOME
    try {
        $env:PATH = "$env:SystemRoot\System32;$env:SystemRoot"
        Remove-Item Env:PYTHONPATH -ErrorAction SilentlyContinue
        Remove-Item Env:PYTHONHOME -ErrorAction SilentlyContinue
        $quoted = $ArgList | ForEach-Object { if ($_ -match '^--') { $_ } else { "`"$_`"" } }
        $p = Start-Process -FilePath $ExePath -ArgumentList $quoted `
                           -WorkingDirectory ([IO.Path]::GetTempPath()) -Wait -PassThru
        return $p.ExitCode
    } finally {
        $env:PATH = $savedPath
        if ($savedPyPath) { $env:PYTHONPATH = $savedPyPath }
        if ($savedHome)   { $env:PYTHONHOME = $savedHome }
    }
}

# ---------------------------------------------------------------- 1. Python / venv
Step 'Checking Python virtual environment'
if (-not (Test-Path -LiteralPath $VenvPy)) {
    Fail ".venv not found at $VenvPy. Create it with:  py -3.12 -m venv .venv"
}
$pyInfo = & $VenvPy -c "import sys,platform; print(sys.prefix); print(sys.base_prefix); print(platform.python_version()); print(platform.architecture()[0]); print(platform.machine())"
if ($LASTEXITCODE -ne 0) { Fail 'The .venv Python does not run.' }
$pyPrefix, $pyBase, $PyVersion, $PyBits, $PyMachine = $pyInfo
if ($pyPrefix -eq $pyBase) { Fail "$VenvPy is not a virtual environment interpreter." }
if ([version]$PyVersion -lt [version]'3.10') { Fail "Python $PyVersion is too old (3.10+ required)." }
Write-Host "Python $PyVersion ($PyBits, $PyMachine) at $VenvPy"

# ---------------------------------------------------------------- 2. dependencies
Step 'Installing pinned build and test requirements into .venv'
Invoke-Native $VenvPy @('-m', 'pip', 'install', '--disable-pip-version-check', '-r', 'requirements-build.txt', '-r', 'requirements-dev.txt')
$versions = & $VenvPy -c "import PySide6, dbf, openpyxl, defusedxml, nuitka.Version as v; print(PySide6.__version__); print('.'.join(map(str, dbf.version))); print(openpyxl.__version__); print(v.getNuitkaVersion())"
if ($LASTEXITCODE -ne 0) { Fail 'A required package failed to import.' }
$PySideVersion, $DbfVersion, $OpenpyxlVersion, $NuitkaVersion = $versions
$AppVersion = (& $VenvPy -c "from app.version import VERSION; print(VERSION)").Trim()
if (-not ($AppVersion -match '^\d+\.\d+\.\d+$')) { Fail "app/version.py VERSION '$AppVersion' is not X.Y.Z" }
$FileVersion = "$AppVersion.0"
Write-Host "App $AppVersion | Nuitka $NuitkaVersion | PySide6 $PySideVersion | dbf $DbfVersion | openpyxl $OpenpyxlVersion"

# ---------------------------------------------------------------- 3. compiler
Step 'Checking for a C compiler'
$CompilerArgs = @()
$CompilerName = ''
$vswhere = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio\Installer\vswhere.exe'
$msvc = $null
if (Test-Path -LiteralPath $vswhere) {
    $msvc = & $vswhere -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
}
switch ($Compiler) {
    'auto' {
        if ($msvc) { $CompilerArgs = @('--msvc=latest'); $CompilerName = "MSVC ($msvc)" }
        elseif ($AllowDownloads) { $CompilerArgs = @('--mingw64'); $CompilerName = 'MinGW64 (downloaded by Nuitka)' }
    }
    'msvc'    { if (-not $msvc) { Fail 'MSVC requested but not found (vswhere).' }
                $CompilerArgs = @('--msvc=latest'); $CompilerName = "MSVC ($msvc)" }
    'mingw64' { $CompilerArgs = @('--mingw64'); $CompilerName = 'MinGW64' }
    'clang'   { $CompilerArgs = @('--clang'); $CompilerName = 'clang' }
}
if (-not $CompilerName) {
    Fail ("No C compiler found. Either install 'Visual Studio Build Tools' with the " +
          "'Desktop development with C++' workload (several GB), or re-run with " +
          "-Compiler mingw64 -AllowDownloads to let Nuitka download MinGW64 (about 100-400 MB).")
}
Write-Host "Compiler: $CompilerName"
$DownloadArgs = @()
if ($AllowDownloads) { $DownloadArgs = @('--assume-yes-for-downloads') }

# ---------------------------------------------------------------- 4. tests
if (-not $SkipTests) {
    Step 'Running the test suite'
    Invoke-Native $VenvPy @('-m', 'pytest', '-q', '-p', 'no:cacheprovider')
} else {
    Write-Host 'Tests skipped (-SkipTests) - BUILD-INFO will say so.' -ForegroundColor Yellow
}

# ---------------------------------------------------------------- 5. clean
Step 'Cleaning build output folders'
Remove-BuildPath $BuildDir
Remove-BuildPath $OneDir
Remove-BuildPath $DistDir
New-Item -ItemType Directory -Force -Path $BuildDir, $DistRoot | Out-Null

# ---------------------------------------------------------------- 6. compile
$Common = @(
    'main.py',
    '--enable-plugin=pyside6',
    '--include-data-dir=assets=assets',
    '--nofollow-import-to=tests,pytest,_pytest,pytestqt,tools,PIL',
    '--windows-console-mode=disable',
    "--windows-icon-from-ico=$(Join-Path $Root 'assets\icons\app.ico')",
    '--company-name=PatronHubDevs IT Services',
    '--product-name=PatronHubDevs DBF Editor',
    "--file-version=$FileVersion",
    "--product-version=$FileVersion",
    '--file-description=DBF Database Editor',
    '--copyright=Copyright (c) PatronHubDevs',
    "--output-filename=$Name.exe",
    '--deployment'
) + $CompilerArgs + $DownloadArgs

Step "Compiling standalone build (log: $Log)"
Invoke-Native $VenvPy (@('-m', 'nuitka', '--mode=standalone', "--output-dir=$BuildDir",
                         "--output-folder-name=$Name", "--report=$BuildDir\nuitka-report.xml") + $Common) $Log
$BuiltDir = Join-Path $BuildDir "$Name.dist"      # Nuitka names the folder <output-folder-name>.dist
if (-not (Test-Path -LiteralPath (Join-Path $BuiltDir "$Name.exe"))) { Fail "Nuitka finished but $Name.exe was not produced." }
Move-Item -LiteralPath $BuiltDir -Destination $DistDir
$Exe = Join-Path $DistDir "$Name.exe"
New-Item -ItemType Directory -Force -Path $Release | Out-Null

# ---------------------------------------------------------------- 7. runtime verification
Step 'Self-test of the compiled program from a folder outside the project'
$Outside = Join-Path ([IO.Path]::GetTempPath()) ("phd-dbf-release-check-" + [guid]::NewGuid().ToString('N'))
Copy-Item -LiteralPath $DistDir -Destination $Outside -Recurse
$Report  = Join-Path $Release 'SELFTEST.txt'
$Report2 = Join-Path $Release 'SELFTEST-restart.txt'
$Data    = Join-Path $Outside 'selftest-data'
$OutsideExe = Join-Path $Outside "$Name.exe"
$code  = Invoke-SelfTest $OutsideExe @('--self-test', $Report, '--keep', $Data)
# second, separate launch: reopen the table written by the first run
$code2 = Invoke-SelfTest $OutsideExe @('--verify-persisted', $Data, $Report2)
Remove-Item -LiteralPath $Outside -Recurse -Force
if (-not (Test-Path -LiteralPath $Report)) { Fail 'The compiled program did not write a self-test report (it may not have started: missing DLL or Qt plugin).' }
Get-Content -LiteralPath $Report | Select-Object -First 6 | Out-Host
if ($code -ne 0) { Fail "Compiled self-test FAILED (exit $code). See $Report" }
if ($code2 -ne 0 -or -not (Test-Path -LiteralPath $Report2)) { Fail "Persistence check after restart FAILED (exit $code2). See $Report2" }
$SelfTest  = (Get-Content -LiteralPath $Report  | Select-String -Pattern '^result:' | Select-Object -First 1).Line
$SelfTest2 = (Get-Content -LiteralPath $Report2 | Select-String -Pattern '^result:' | Select-Object -First 1).Line

# ---------------------------------------------------------------- optional onefile
$OnefileStatus = 'not built'
if ($Onefile) {
    Step 'Compiling onefile build'
    New-Item -ItemType Directory -Force -Path $OneDir | Out-Null
    Invoke-Native $VenvPy (@('-m', 'nuitka', '--mode=onefile', "--output-dir=$OneDir") + $Common) (Join-Path $OneDir 'build.log')
    $OneExe = Join-Path $OneDir "$Name.exe"
    if (-not (Test-Path -LiteralPath $OneExe)) { Fail 'Onefile build produced no exe.' }
    $OneReport = Join-Path $OneDir 'SELFTEST-onefile.txt'
    $Outside = Join-Path ([IO.Path]::GetTempPath()) ("phd-dbf-onefile-" + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $Outside | Out-Null
    Copy-Item -LiteralPath $OneExe -Destination $Outside
    $oc = Invoke-SelfTest (Join-Path $Outside "$Name.exe") @('--self-test', $OneReport)
    Remove-Item -LiteralPath $Outside -Recurse -Force
    if ($oc -eq 0 -and (Test-Path -LiteralPath $OneReport)) {
        Copy-Item -LiteralPath $OneExe -Destination (Join-Path $DistRoot "$Name-$AppVersion-onefile.exe")
        Copy-Item -LiteralPath $OneReport -Destination (Join-Path $Release 'SELFTEST-onefile.txt')
        $OnefileStatus = 'built, self-test passed'
    } else {
        $OnefileStatus = "built but self-test FAILED (exit $oc) - not included in the release"
        Write-Host $OnefileStatus -ForegroundColor Yellow
    }
}

# ---------------------------------------------------------------- 8. docs, metadata, hashes
Step 'Writing release metadata'
Copy-Item -LiteralPath (Join-Path $Root 'README.md') -Destination (Join-Path $DistDir 'README.txt')
foreach ($doc in 'LICENSE', 'LICENSE.txt') {
    $p = Join-Path $Root $doc
    if (Test-Path -LiteralPath $p) { Copy-Item -LiteralPath $p -Destination $DistDir }
}
$sig = Get-AuthenticodeSignature -FilePath $Exe
$Signed = if ($sig.Status -eq 'Valid') { "Valid ($($sig.SignerCertificate.Subject))" } else { "$($sig.Status) - the executable is NOT digitally signed" }
$size = (Get-ChildItem -LiteralPath $DistDir -Recurse -File | Measure-Object -Property Length -Sum).Sum
@"
Product:          PatronHubDevs DBF Editor
Version:          $AppVersion  (file version $FileVersion)
Publisher:        PatronHubDevs IT Services
Build date:       $((Get-Date).ToString('yyyy-MM-dd HH:mm:ss zzz'))
Build host:       $env:COMPUTERNAME / $([Environment]::OSVersion.VersionString)
Python:           $PyVersion ($PyBits, $PyMachine)
Nuitka:           $NuitkaVersion
C compiler:       $CompilerName
PySide6:          $PySideVersion
dbf:              $DbfVersion
openpyxl:         $OpenpyxlVersion
Target:           Windows $PyMachine
Build mode:       standalone (folder)
Onefile:          $OnefileStatus
Tests:            $(if ($SkipTests) { 'SKIPPED' } else { 'passed (pytest)' })
Compiled self-test (run outside the project, minimal PATH): $SelfTest
Restart persistence check (second launch):                 $SelfTest2
Code signature:   $Signed
Distribution size: $([math]::Round($size / 1MB, 1)) MB
Build status:     SUCCESS
"@ | Set-Content -LiteralPath (Join-Path $Release 'BUILD-INFO.txt') -Encoding UTF8

$SumsFile = Join-Path $Release 'SHA256SUMS.txt'
$lines = Get-ChildItem -LiteralPath $DistDir -Recurse -File |
    Where-Object { $_.FullName -ne $SumsFile } |
    Sort-Object FullName |
    ForEach-Object {
        $rel = $_.FullName.Substring($DistDir.Length + 1).Replace('\', '/')
        "{0}  {1}" -f (Get-FileHash -Algorithm SHA256 -LiteralPath $_.FullName).Hash.ToLower(), $rel
    }
$lines | Set-Content -LiteralPath $SumsFile -Encoding ASCII

$Zip = Join-Path $DistRoot "$Name-$AppVersion-win-$($PyMachine.ToLower()).zip"
if (Test-Path -LiteralPath $Zip) { Remove-Item -LiteralPath $Zip -Force }
Compress-Archive -Path $DistDir -DestinationPath $Zip
$zipHash = (Get-FileHash -Algorithm SHA256 -LiteralPath $Zip).Hash.ToLower()
"$zipHash  $([IO.Path]::GetFileName($Zip))" | Set-Content -LiteralPath "$Zip.sha256" -Encoding ASCII

Step 'Re-verifying SHA-256 hashes'
foreach ($line in Get-Content -LiteralPath $SumsFile) {
    $hash, $rel = $line -split '  ', 2
    $actual = (Get-FileHash -Algorithm SHA256 -LiteralPath (Join-Path $DistDir $rel)).Hash.ToLower()
    if ($actual -ne $hash) { Fail "Hash mismatch for $rel" }
}
if ((Get-FileHash -Algorithm SHA256 -LiteralPath $Zip).Hash.ToLower() -ne $zipHash) { Fail 'Zip hash mismatch' }

Write-Host "`nBUILD SUCCEEDED" -ForegroundColor Green
Write-Host "  Folder:     $DistDir"
Write-Host "  Executable: $Exe"
Write-Host "  Zip:        $Zip  (sha256 $zipHash)"
Write-Host "  Self-test:  $SelfTest"
Write-Host "  Restart:    $SelfTest2"
Write-Host "  Signature:  $Signed"
