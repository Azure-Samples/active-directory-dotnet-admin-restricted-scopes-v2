param([Parameter(Mandatory)][int]$Number, [Parameter(Mandatory)][string]$Head)
$ErrorActionPreference = 'Stop'
$repo = $env:BUILD_REPOSITORY_NAME
$name = 'active-directory-dotnet-admin-restricted-scopes-v2'
if ($repo -cnotin @("Azure-Samples/$name", "hossnrabbit/$name") -or
    $env:BUILD_SOURCEBRANCH -cne 'refs/heads/master' -or
    $Number -le 0 -or $Head -cnotmatch '^[0-9a-f]{40}$') { throw 'Untrusted live request' }
$api = "https://api.github.com/repos/$repo"
$pr = Invoke-RestMethod "$api/pulls/$Number"
$base = (Invoke-RestMethod "$api/git/ref/heads/master").object.sha
$bot = if ($repo.StartsWith('Azure-Samples/')) { 'id4s-sample-maintenance-automation[bot]' } else { 'id4s-groupmanager-fork-validation[bot]' }
if ($pr.state -ne 'open' -or $pr.head.sha -cne $Head -or
    $pr.head.repo.full_name -cne $repo -or $pr.base.repo.full_name -cne $repo -or
    $pr.base.ref -cne 'master' -or $base -cne $env:BUILD_SOURCEVERSION -or
    $pr.user.login -cne $bot) {
    throw 'Expected an open same-repository maintenance App PR against the current trusted baseline'
}
