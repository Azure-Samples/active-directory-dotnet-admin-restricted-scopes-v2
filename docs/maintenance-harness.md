# GroupManager maintenance

Inventory baseline: upstream `master` at `357fd7ae05ec1d120f723afa34a7bf280f723e83`.
There is one web application, [GroupManager](../GroupManager/GroupManager.csproj),
in one solution. No in-tree pipeline, test project, agent definition, SDK-style
project or NuGet lock file was present. Hosted checks on that revision included
CodeQL C#, JavaScript/TypeScript and Adjust Configuration; leave them enabled.
Design reference: [maintenance harness, publisher and pipeline at 6d7240e](https://github.com/Azure-Samples/active-directory-aspnetcore-webapp-openidconnect-v2/tree/6d7240ee0aebf52c260a26e65c6d212d643468f1).

| Sample / scenario | Dependency / feed | Runtime, command | Expected outcome | Required resource / lane |
|---|---|---|---|---|
| GroupManager build | Microsoft.Identity.Client (MSAL.NET), nuget.org, `packages.config` + explicit assembly references | Windows, VS MSBuild WebApplication targets, .NET Framework 4.7.2 targeting pack; `.\build\test-sample.ps1` | Restore and compile the classic MVC/OWIN application | Windows build agent / PR |
| Users | same | same test command | Request `user.readbasic.all`, deserialize Graph users and return Users view | Mock; no tenant |
| Groups | same | same test command | Request `group.read.all`, deserialize groups; handle interaction-required separately from missing admin consent | Mock; no tenant |
| Users live | same | Windows CLR 4.x + IIS Express HTTPS, Edge; `.\build\Test-LivePages.ps1` | Ordinary interactive sign-in, correct tenant heading and a real user row | Approved isolated web registration / protected only |
| Groups live | same | Same signed-in browser, visit `/Groups` | Correct tenant heading and a real group row with already-approved delegated rights | Same lab / protected only |

This is not `dotnet run` or an ASP.NET Core sample. `Global.asax` and OWIN
startup run under System.Web. A newer in-place Windows CLR is not a retarget:
compile the actual v4.7.2 project and tests against its reference assemblies.
`packages.config` is a flat installed-package list, not a declaration that all
entries are direct updater targets. Scope automation to the explicitly selected
MSAL dependency; independent OWIN, Wilson/JWT middleware upgrades, Graph HTTP
API revisions, UI libraries and telemetry are not separate MSAL updates. The
provisioning scripts are administrative examples, not CI tests. No application
Graph roles, API registration, confidential daemon or mobile target is needed.

## Trust and publication

Use the Actions **Maintenance update** manual dispatch on the reviewed default
branch. A PR has read-only build/test jobs and cannot request a publisher
token. Review the release, framework support and generated patch before
merging any dependency PR. Changing the supported framework is a separately
reviewed migration: attach vendor evidence, evaluate host compatibility and
update the sample, tests and pipeline together. An incompatible update is not
permission to change targets automatically.

Run `python -B tests/maintenance/test_harness.py -v` and
`pwsh -File tests/maintenance/live-status.tests.ps1` for the offline acceptance
suite. The planner records the source commit, release tag commit, NuGet package
hash and compatible assembly asset in `plan.json`. Inspect this artifact for
`skip` (current or overlapping), `blocked` (evidence missing or incompatible),
or `update`. On update the implementer and validator use different fresh
checkouts; the publisher consumes only the verified patch digest and plan.
The credential-free Windows sample command writes `artifacts/sample/summary.json`,
including failed or missing scenarios. Only that summary is published.

The upstream owner must verify the **id4s-sample-maintenance-automation** App
installation selects this repository and grants contents/write, pull
requests/write and implicit metadata/read only. Set `MAINTENANCE_APP_CLIENT_ID`
and `MAINTENANCE_APP_PRIVATE_KEY` **in the publisher environment only**; configure
branch restrictions and required reviewers, with no self-approval. Do not copy
these into repository-wide, PR, planner, Azure Pipelines or lab settings.
Use `maintenance-upstream` upstream and `maintenance-fork` on the fork.
Only the latter repo should set the repository variable `MAINTENANCE_FORK_VALIDATION=true`.
No PAT fallback. The validation fork uses a **different App and key** (slug
`id4s-groupmanager-fork-validation`) installed only on its single allowed
fork. A separate installation of the upstream App would not isolate its
private key. Do not share installations, secrets, connections, agent pools or
Key Vault access across the two owners.

## Protected lab: owner checklist (repeatable, no CI provisioning)

1. The identity lab owner records the disposable tenant, registration object ID,
   ordinary cloud-only member, one non-sensitive group and expiry date. Look up
   resources by ID before making changes; reuse only inside the same lab/trust
   boundary. Use an existing compatible confidential **Web** registration, or
   have the owner create one once. The sample uses the `/common` authority and
   its existing multitenant sign-in settings. Match the Web redirect
   `https://localhost:44321/`, legacy admin callback
   `https://localhost:44321/Account/AADTenantConnected`, and logout
   `https://localhost:44321/Account/EndSession`. Match the sample's ID-token
   support for its OWIN flow. No public client/device/password grant.
2. Verify existing delegated Microsoft Graph `User.ReadBasic.All` and
   `Group.Read.All` grants and sign-in scopes (`openid profile email
   offline_access`; the sample manifest also declares `User.Read`). No application
   permissions. Owner handles privileged approvals outside CI. Do not use
   [Configure.ps1](../AppCreationScripts/Configure.ps1) or its cleanup script
   automatically; neither is an idempotent permission check. Never make the
   test user an admin, click consent, or change grants/tenant policies in CI.
   If existing policy requires MFA/federation or browser UI cannot complete
   ordinary sign-in, mark live blocked rather than weakening the tenant.
3. Store the dedicated client secret, username and password in a lab-only
   vault (`lab-client-secret`, `lab-user`, `lab-password`). Keep tenant ID,
   client ID and vault name in protected pipeline configuration (`labTenantId`,
   `labClientId`, `labVault`). Authorize only `GroupManager-Lab-WIF` to read
   these secrets; no write, directory, scope-grant or subscription-wide roles.
   The environment owner checks expirations before each run, rotates via the
   vault, verifies the replacement and retires the old credential.
4. The agent owner provides an **existing single-use** isolated Windows agent,
   VS Web Build Tools, 4.7.2 targeting pack, IIS Express, a trusted TLS binding
   for localhost:44321, Edge and matching `msedgedriver.exe` on PATH. Set
   `LAB_HOST_TEMPLATE` on that image to the absolute path of a known-good IIS
   Express applicationhost.config, with one `GroupManagerLab` root application
   and only `https` / `127.0.0.1:44321:localhost` binding. The runner replaces
   the physical path on a temporary copy. No TLS bypass, shared host, persistent
   browser profile, screenshots, HTTP traces, Graph output or credentialed build
   logs. Restrict egress to the approved lab dependencies. Destroy the agent
   after every run, including cancellation. Do not create billable resources to
   unblock validation.
5. Pipeline owner connects the intended repository with Azure Pipelines'
   GitHub App. Register [the live pipeline](../build/azure-pipelines-live.yml)
   from reviewed `master` and disable PR/fork triggers for it in the service.
   **Outside YAML**, allow only protected `refs/heads/master` on both WIF service
   connections, the single-use pool, protected variable group(s), and the
   `GroupManager-Isolated-Lab` environment. Do not grant access to all
   pipelines. Restrict queue/edit permissions and queue-time variable overrides.
   Require a separate reviewer to approve the **actual PR number, immutable
   head, diff (including package/build code) and build artifact** before the
   live job runs. Decline unreviewed code even if the App authored it.
6. Configure a separate status-only GitHub App and `GroupManager-Status-WIF`
   connection in this boundary: selected single repository, commit statuses/write
   and metadata/read, no contents or PR write. Store its PEM in a separate
   vault as `status-private-key`; configure `statusVault` and `statusClientId`.
   The reporter only runs trusted baseline code on a separate agent. Queue with
   the generated PR number and reviewed 40-hex `head`; the pending and terminal
   `GroupManager/protected-live` status must link to the same Azure run on the
   **head**, not the base or synthetic merge. On cancellation or infrastructure
   loss, reconcile a pending status before treating the run as terminal.
   Run once with a controlled failing lab check to verify a failing terminal
   status; make the context required only after verifying both outcomes.
7. Retain only sanitized per-scenario results. At teardown revoke disposable
   connections, remove only owner-recorded test resources and destroy the VM
   image instance/profile; never delete a registration, vault or tenant grant
   shared with other workloads.

## Fork acceptance order

Open the **draft upstream implementation PR first**. Do not merge. A fork
owner must independently review its exact head before installing it on fork
`master`; record both SHAs (and any fork-only baseline diff). The fork guard
requires the explicit allowlisted fork, its own App, environment and protected
lab. Lack of any prerequisite is BLOCKED, never PASS.

1. On a reviewed fork baseline pinned to the latest stable compatible MSAL,
   dispatch the updater. Expect skip/no branch/no PR; record run and SHA.
2. On a controlled reviewed **fork-only** older compatible baseline, dispatch
   again. Expect one new PR entirely within the fork, authored by the fork App.
   Record its head, base and author. Rerun against the same base: expect overlap
   skip and no second update. Do not seed an old version on upstream.
3. Inspect the automated build/mock results and queue protected live for that
   exact head after approval. Verify `gh api repos/OWNER/REPO/commits/SHA/status`
   and `.../check-runs`, the linked run SHAs and individual sign-in/Users/Groups
   results, including the terminal failure control. Record PASS, FAIL, BLOCKED
   or NOT RUN per leg in the original draft. Close disposable fork PRs and
   branches only after preserving evidence. Never merge as a validation step.
