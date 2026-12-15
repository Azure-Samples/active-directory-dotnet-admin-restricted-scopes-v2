# No network or stored credentials: exercise the reporter against a fake GitHub API.
$ErrorActionPreference = 'Stop'
$env:BUILD_REPOSITORY_NAME = 'hossnrabbit/active-directory-dotnet-admin-restricted-scopes-v2'
$env:BUILD_SOURCEBRANCH = 'refs/heads/master'
$env:BUILD_SOURCEVERSION = 'a' * 40
$env:BUILD_BUILDID = '42'
$env:SYSTEM_COLLECTIONURI = 'https://example.invalid/'
$env:SYSTEM_TEAMPROJECTID = 'lab'
$env:STATUS_CLIENT_ID = 'mock'
$key = [Security.Cryptography.RSA]::Create(2048)
$env:STATUS_PRIVATE_KEY = $key.ExportPkcs8PrivateKeyPem()
$key.Dispose()
$head = 'b' * 40
$mockLive = @{ currentHead=$head; history=@() }
function Invoke-RestMethod($Uri, $Method, $Headers, $ContentType, $Body) {
    switch -Wildcard ($Uri) {
        '*/pulls/7' { return @{ state='open'; head=@{sha=$mockLive.currentHead; repo=@{full_name=$env:BUILD_REPOSITORY_NAME}};
            base=@{ref='master'; repo=@{full_name=$env:BUILD_REPOSITORY_NAME}}; user=@{login='id4s-groupmanager-fork-validation[bot]'} } }
        '*/git/ref/heads/master' { return @{object=@{sha=$env:BUILD_SOURCEVERSION}} }
        '*/commits/*/status' { return @{statuses=@($mockLive.history[-1])} }
        '*/installation' { return @{id=1} }
        '*/access_tokens' { return @{token='mock'} }
        '*/installation/token' { return }
        '*/statuses/*' {
            if ($Uri.Split('/')[-1] -cne $head) { throw 'Reported on wrong SHA' }
            $mockLive.history += ($Body | ConvertFrom-Json)
            return
        }
        default { throw 'Unexpected API endpoint' }
    }
}
$report = Join-Path $PSScriptRoot '..\..\build\Set-LiveStatus.ps1'
try {
    foreach ($outcome in 'success','failure','stale') {
        & $report -Number 7 -Head $head -State pending
        $terminal = $outcome
        if ($outcome -eq 'stale') { $mockLive.currentHead='c'*40; $terminal='success' }
        & $report -Number 7 -Head $head -State $terminal
    }
    if (($mockLive.history.state -join ',') -cne 'pending,success,pending,failure,pending,error') { throw 'Wrong terminal status' }
    'PASS: exact-head success, failure and stale approval'
} finally {
    Remove-Item Env:\STATUS_PRIVATE_KEY
}
