# Run only on an approved, single-use Windows lab agent with trusted loopback TLS.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$results = [ordered]@{ SignIn='not run'; Users='not run'; Groups='not run' }
$scenario = 'SignIn'
$site = $env:LAB_SITE
$driverUrl = 'http://127.0.0.1:9515'
$origin = 'https://localhost:44321'
$conf = Join-Path $env:AGENT_TEMPDIRECTORY 'GroupManager-host.config'
$sessionUrl = $null
$driver = $web = $null
function Command($url, $body) {
    (Invoke-RestMethod $url -Method Post -ContentType application/json `
        -Body (ConvertTo-Json -Depth 8 -Compress -InputObject $body) -TimeoutSec 60).value
}
function Browser($script, [array]$arguments = @()) {
    Command "$sessionUrl/execute/sync" @{script=$script; args=$arguments}
}
function Wait-Until([scriptblock]$test) {
    $limit = [datetime]::UtcNow.AddSeconds(45)
    do {
        if (& $test) { return }
        Start-Sleep -Milliseconds 400
    } while ([datetime]::UtcNow -lt $limit)
    throw 'Timed out waiting for expected UI'
}
try {
    foreach ($key in 'LAB_CLIENT_ID','LAB_TENANT_ID','LAB_CLIENT_SECRET','LAB_USER','LAB_PASSWORD','LAB_SITE','LAB_HOST_TEMPLATE') {
        if (-not [Environment]::GetEnvironmentVariable($key)) { throw 'Lab input missing' }
    }
    $null = [guid]::Parse($env:LAB_TENANT_ID)
    $null = [guid]::Parse($env:LAB_CLIENT_ID)
    $webConfig = Join-Path $site 'Web.config'
    $config = [xml](Get-Content $webConfig -Raw)
    foreach ($entry in $config.configuration.appSettings.add) {
        switch ($entry.key) {
            'ida:ClientId' { $entry.value = $env:LAB_CLIENT_ID }
            'ida:TenantId' { $entry.value = $env:LAB_TENANT_ID }
            'ida:ClientSecret' { $entry.value = $env:LAB_CLIENT_SECRET }
        }
    }
    $config.Save($webConfig)
    $hostConfig = [xml](Get-Content $env:LAB_HOST_TEMPLATE -Raw)
    $labSite = $hostConfig.SelectSingleNode("/configuration/system.applicationHost/sites/site[@name='GroupManagerLab']")
    $bindings = @($labSite.bindings.binding)
    if ($bindings.Count -ne 1 -or $bindings[0].protocol -ne 'https' -or
        $bindings[0].bindingInformation -ne '127.0.0.1:44321:localhost') { throw 'Lab binding mismatch' }
    $labSite.SelectSingleNode("application[@path='/']/virtualDirectory[@path='/']").SetAttribute('physicalPath',$site)
    $hostConfig.Save($conf)
    $user = $env:LAB_USER
    $password = $env:LAB_PASSWORD
    $tenant = $env:LAB_TENANT_ID
    foreach ($key in 'LAB_CLIENT_SECRET','LAB_USER','LAB_PASSWORD') { Remove-Item "Env:\$key" }
    # Never attach to a pre-existing server/driver or share its browser profile.
    if (Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue | Where-Object LocalPort -in 44321,9515) {
        throw 'Lab ports in use'
    }
    $web = Start-Process "${env:ProgramFiles}\IIS Express\iisexpress.exe" `
        -ArgumentList "/config:`"$conf`" /site:GroupManagerLab /trace:none" -PassThru -WindowStyle Hidden
    $driver = Start-Process (Get-Command msedgedriver.exe).Source -ArgumentList '--port=9515' -PassThru -WindowStyle Hidden
    Wait-Until {
        if ($driver.HasExited -or $web.HasExited) { throw 'Lab host failed to start' }
        try { (Invoke-RestMethod "$driverUrl/status" -TimeoutSec 2).value.ready }
        catch [System.Net.Http.HttpRequestException] { $false }
    }
    $session = Command "$driverUrl/session" @{capabilities=@{alwaysMatch=@{browserName='MicrosoftEdge';
        'ms:edgeOptions'=@{args=@('--headless=new','--disable-sync','--inprivate')}}}}
    if (-not $session.sessionId) { throw 'No browser session' }
    $sessionUrl = "$driverUrl/session/$($session.sessionId)"
    $null = Command "$sessionUrl/url" @{url="$origin/Account/SignIn?redirectUrl=/Users"}
    # Check origin in the same browser operation as filling the field. No
    # federation, consent, MFA or conditional-access prompt is automated.
    $fillAndSubmit = @'
if (location.origin !== "https://login.microsoftonline.com") return false;
const field = document.querySelector(arguments[0]), button = document.querySelector("#idSIButton9");
if (!field || !button || !field.getClientRects().length || button.disabled) return false;
field.value = arguments[1]; field.dispatchEvent(new Event("input", {bubbles:true}));
field.dispatchEvent(new Event("change", {bubbles:true})); button.click(); return true;
'@
    Wait-Until { Browser $fillAndSubmit @('input[name=loginfmt]', $user) }
    Wait-Until { Browser $fillAndSubmit @('input[name=passwd]', $password) }
    Wait-Until {
        Browser @'
if (location.origin === arguments[0]) return location.pathname.toLowerCase() === "/users" &&
    document.querySelector("h1")?.textContent.trim().toLowerCase() === ("Users for Tenant: " + arguments[1]).toLowerCase();
if (location.origin === "https://login.microsoftonline.com" &&
    document.querySelector("#KmsiCheckboxField")) document.querySelector("#idBtn_Back")?.click();
return false;
'@ @($origin,$tenant)
    }
    $results.SignIn = 'passed'
    foreach ($scenario in 'Users','Groups') {
        $null = Command "$sessionUrl/url" @{url="$origin/$scenario"}
        Wait-Until {
            Browser @'
return location.origin === arguments[0] &&
    location.pathname.toLowerCase() === "/" + arguments[1].toLowerCase() &&
    document.querySelector("h1")?.textContent.trim().toLowerCase() ===
        (arguments[1] + " for Tenant: " + arguments[2]).toLowerCase() &&
    [...document.querySelectorAll("table tbody tr td:first-child")].some(
        cell => /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i.test(cell.textContent.trim()));
'@ @($origin,$scenario,$tenant)
        }
        $results[$scenario] = 'passed'
    }
} catch {
    # WebDriver exceptions may include page content, redirect URLs or PII.
    $results[$scenario] = 'failed'
    throw "Protected live scenario failed: $scenario (no browser diagnostics exported)"
} finally {
    try {
        if ($sessionUrl) { $null = Invoke-RestMethod $sessionUrl -Method Delete -TimeoutSec 5 }
    } finally {
        foreach ($p in $driver,$web) { if ($p -and -not $p.HasExited) { Stop-Process -Id $p.Id -Force } }
        if ($site -and $webConfig -and (Test-Path $webConfig)) { Remove-Item -LiteralPath $webConfig }
        if (Test-Path $conf) { Remove-Item -LiteralPath $conf }
        $cases = foreach ($key in $results.Keys) {
            $detail = switch ($results[$key]) { 'not run' {'<skipped/>'}; 'failed' {'<failure message="Live scenario failed"/>'} }
            "<testcase classname=`"GroupManager.Live`" name=`"$key`">$detail</testcase>"
        }
        $failed = @($results.Values | Where-Object { $_ -eq 'failed' }).Count
        $skipped = @($results.Values | Where-Object { $_ -eq 'not run' }).Count
        "<testsuite name=`"Live`" tests=`"3`" failures=`"$failed`" skipped=`"$skipped`">$($cases -join '')</testsuite>" |
            Set-Content (Join-Path $env:AGENT_TEMPDIRECTORY 'GroupManager-live.xml')
    }
}
