param([Parameter(Mandatory)][int]$Number, [Parameter(Mandatory)][string]$Head,
      [Parameter(Mandatory)][ValidateSet('pending','success','failure','error')][string]$State)
$ErrorActionPreference = 'Stop'
$repo = $env:BUILD_REPOSITORY_NAME
$name = 'active-directory-dotnet-admin-restricted-scopes-v2'
if ($repo -cnotin @("Azure-Samples/$name","hossnrabbit/$name") -or $Head -cnotmatch '^[0-9a-f]{40}$' -or
    $env:BUILD_SOURCEBRANCH -cne 'refs/heads/master') { throw 'Untrusted status target' }
$link = "$($env:SYSTEM_COLLECTIONURI)$($env:SYSTEM_TEAMPROJECTID)/_build/results?buildId=$($env:BUILD_BUILDID)"
if ($State -eq 'pending') {
    & "$PSScriptRoot\Review-LiveHead.ps1" -Number $Number -Head $Head
} else {
    $statuses = (Invoke-RestMethod "https://api.github.com/repos/$repo/commits/$Head/status").statuses
    if (-not ($statuses | Where-Object { $_.context -ceq 'GroupManager/protected-live' -and
        $_.target_url -ceq $link -and $_.state -eq 'pending' })) { throw 'No matching pending status for this run' }
    if ($State -eq 'success') {
        try { & "$PSScriptRoot\Review-LiveHead.ps1" -Number $Number -Head $Head }
        catch { $State = 'error' }
    }
}
function Encode([byte[]]$bytes) {
    [Convert]::ToBase64String($bytes).TrimEnd('=').Replace('+','-').Replace('/','_')
}
$now = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds()
$header = Encode ([Text.Encoding]::UTF8.GetBytes('{"alg":"RS256","typ":"JWT"}'))
$claims = @{iss=$env:STATUS_CLIENT_ID; iat=$now-60; exp=$now+300} | ConvertTo-Json -Compress
$payload = "$header.$(Encode ([Text.Encoding]::UTF8.GetBytes($claims)))"
$rsa = [Security.Cryptography.RSA]::Create()
try {
    $rsa.ImportFromPem($env:STATUS_PRIVATE_KEY)
    $signature = $rsa.SignData([Text.Encoding]::ASCII.GetBytes($payload),
        [Security.Cryptography.HashAlgorithmName]::SHA256,[Security.Cryptography.RSASignaturePadding]::Pkcs1)
} finally { $rsa.Dispose() }
$headers = @{ Authorization="Bearer $payload.$(Encode $signature)" }
$api = 'https://api.github.com'
$installation = Invoke-RestMethod "$api/repos/$repo/installation" -Headers $headers
$body = @{repositories=@($repo.Split('/')[1]); permissions=@{statuses='write'}} | ConvertTo-Json
$token = (Invoke-RestMethod "$api/app/installations/$($installation.id)/access_tokens" -Method Post `
    -Headers $headers -ContentType application/json -Body $body).token
$auth = @{Authorization="Bearer $token"}
try {
    $body = @{state=$State; context='GroupManager/protected-live'; target_url=$link;
        description="Protected Users and Groups live checks: $State"} | ConvertTo-Json
    $null = Invoke-RestMethod "$api/repos/$repo/statuses/$Head" -Headers $auth -Method Post -ContentType application/json -Body $body
} finally {
    $null = Invoke-RestMethod "$api/installation/token" -Method Delete -Headers $auth
}
