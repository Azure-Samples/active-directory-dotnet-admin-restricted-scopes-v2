# Windows: requires Visual Studio/MSBuild with Web Application targets, the .NET
# Framework 4.7.2 targeting pack, and a .NET SDK for the net472 MSTest project.
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$resultDir = Join-Path $root 'artifacts\sample'
$null = New-Item $resultDir -ItemType Directory -Force
$scenarios = [ordered]@{
    UsersReturnsBasicDirectoryPage = 'NotRun'
    GroupsReturnsApprovedDirectoryPage = 'NotRun'
    GroupsMissingConsentShowsPermissionsRequired = 'NotRun'
    GroupsMissingAccountSignsInAndReturnsToGroups = 'NotRun'
    UsersInteractionRequiredSignsIn = 'NotRun'
}
$summary = [ordered]@{ revision = $null; target = 'net472'; build = 'NotRun'; phase = 'setup'; result = 'Failed'; scenarios = $scenarios }
$mapped = $null
Push-Location $root
try {
    $summary.revision = git rev-parse HEAD
    if ($LASTEXITCODE) { throw 'Cannot determine checkout revision.' }
    # Legacy packages.config restore still uses MAX_PATH-limited tooling.
    if ($root.Length -gt 60) {
        $drive = 90..68 | ForEach-Object { "$([char]$_):" } | Where-Object { -not (Test-Path "$_\") } | Select-Object -First 1
        if (-not $drive) { throw 'Use a shorter checkout path (no drive available for subst).' }
        & subst.exe $drive $root
        if ($LASTEXITCODE) { throw 'Could not map a short path to this checkout.' }
        $mapped = $drive
        Set-Location "$drive\"
    }

    $vswhere = "${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer\vswhere.exe"
    $msbuild = & $vswhere -latest -products '*' -requires Microsoft.Component.MSBuild Microsoft.VisualStudio.Component.Web -find 'MSBuild\Current\Bin\MSBuild.exe'
    if (-not $msbuild) {
        # Build Tools exposes its web workload under a different component ID.
        $msbuild = & $vswhere -latest -products '*' -requires Microsoft.Component.MSBuild Microsoft.VisualStudio.Web.BuildTools.ComponentGroup -find 'MSBuild\Current\Bin\MSBuild.exe'
    }
    if (-not $msbuild) { throw 'Install Visual Studio MSBuild and the ASP.NET web build tools.' }
    $summary.phase = 'build'
    $summary.build = 'Failed'
    & $msbuild GroupManager.sln /nologo /v:minimal /restore /p:RestorePackagesConfig=true /p:RestoreSources=https://api.nuget.org/v3/index.json /p:Configuration=Release
    if ($LASTEXITCODE) { throw 'GroupManager restore/build failed.' }
    $summary.build = 'Passed'

    $summary.phase = 'mock-tests'
    $trxDir = 'tests\sample\obj\results'
    $trx = Join-Path $trxDir 'sample.trx'
    if (Test-Path $trx) { Remove-Item $trx }
    & dotnet test tests\sample\GroupManager.Tests.csproj --configuration Release --framework net472 --results-directory $trxDir --logger 'trx;LogFileName=sample.trx' -p:RestoreSources=https://api.nuget.org/v3/index.json
    $exitCode = $LASTEXITCODE
    if (-not (Test-Path $trx)) { throw 'Missing GroupManager TRX.' }
    [xml]$results = Get-Content -LiteralPath $trx -Raw
    foreach ($name in @($scenarios.Keys)) {
        $rows = @($results.TestRun.Results.UnitTestResult | Where-Object { $_.testName -ceq $name })
        $scenarios[$name] = if ($rows.Count -eq 1 -and $rows[0].outcome -ceq 'Passed') { 'Passed' }
            elseif ($rows.Count -eq 0) { 'Missing' } else { 'Failed' }
    }
    if ($exitCode -or $scenarios.Values -contains 'Missing' -or $scenarios.Values -contains 'Failed') {
        throw 'One or more required GroupManager tests failed, were skipped, or were not discovered.'
    }
    $summary.result = 'Passed'
    $summary.phase = 'complete'
} finally {
    Pop-Location
    if ($mapped) { & subst.exe $mapped /d }
    # Publish only controlled names and outcomes, not raw test output or machine paths.
    $summary | ConvertTo-Json -Depth 4 | Set-Content (Join-Path $resultDir 'summary.json') -Encoding UTF8
}
