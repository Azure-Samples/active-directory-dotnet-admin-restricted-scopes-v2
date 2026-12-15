"""Generate legacy packages.config+HintPath edits from NuGet's net472 resolution."""
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import xml.etree.ElementTree as ET

from evidence import CONFIG, MANIFEST, MSAL, PROJECT, TFMS, VERSION, require, version_key

NS = "{http://schemas.microsoft.com/developer/msbuild/2003}"
IDENT = re.compile(r"[A-Za-z][A-Za-z0-9]*(?:\.[A-Za-z0-9]+)*", re.ASCII)


def discover(base):
    root = ET.fromstring(base[MANIFEST])
    require(root.tag == "packages", "not a packages.config project")
    pkgs = {}
    for row in root:
        name = row.get("id")
        require(row.tag == "package" and name and name.lower() not in pkgs, "ambiguous package")
        pkgs[name.lower()] = row
    msal = pkgs.get(MSAL.lower())
    require(msal is not None and msal.get("targetFramework") == "net472"
            and VERSION.fullmatch(msal.get("version", "")), "unsupported MSAL pin/runtime")
    project = ET.fromstring(base[PROJECT])
    require([n.text for n in project.iter(NS + "TargetFrameworkVersion")] == ["v4.7.2"],
            "runtime migration requires explicit policy and review")
    refs = references(project)
    ref = refs.get(MSAL.lower())
    current = msal.get("version")
    require(ref is not None and re.fullmatch(
        re.escape(f"..\\packages\\{MSAL}.{current}\\lib\\") + r"[A-Za-z0-9.]+\\"
        + re.escape(MSAL + ".dll"), ref.findtext(NS + "HintPath", ""), re.I),
        "MSAL manifest/project mismatch")
    return current, pkgs, refs


def references(project):
    refs = {}
    for ref in project.iter(NS + "Reference"):
        key = ref.get("Include", "").split(",")[0].lower()
        require(key and key not in refs, "ambiguous assembly reference")
        refs[key] = ref
    return refs


def assets(lock, plan):
    targets = lock["targets"]
    require(len(targets) == 1 and next(iter(targets)) in (".NETFramework,Version=v4.7.2", "net472"),
            "resolver did not select net472")
    target = next(iter(targets.values()))
    require(0 < len(target) <= 32, "dependency closure outside bounds")
    found = {}
    for key, node in target.items():
        name, v = key.split("/")
        require(IDENT.fullmatch(name) and VERSION.fullmatch(v) and
                (name == MSAL or name == "Microsoft.IdentityModel.Abstractions"
                 or name.startswith(("System.", "Microsoft.Bcl."))), "unsupported package in closure")
        require(node["type"] == "package" and name.lower() not in found, "invalid resolved package")
        # buildTransitive/ is a PackageReference convention (e.g. analyzer selection);
        # packages.config would not import it. Block any legacy install behavior.
        files = lock["libraries"][key]["files"]
        require(not any(p.lower().startswith(("build/", "content/", "tools/install.ps1",
                                               "tools/uninstall.ps1", "tools/init.ps1"))
                        and not p.endswith("/_._") for p in files), "legacy install actions require review")
        require(all(p.startswith("buildTransitive/") or p.endswith("/_._") for p in node.get("build", {})),
                "unsupported install behavior: build")
        for kind in ("buildMultiTargeting", "native", "contentFiles", "runtimeTargets"):
            require(all(p.endswith("/_._") for p in node.get(kind, {})),
                    "package requires unsupported install behavior: " + kind)
        runtime = [p for p in node.get("runtime", {}) if not p.endswith("/_._")]
        compile_assets = [p for p in node.get("compile", {}) if not p.endswith("/_._")]
        require(len(runtime) <= 1 and bool(runtime) == bool(compile_assets),
                "unsupported asset layout")
        path = runtime[0] if runtime else None
        if path:
            parts = path.split("/")
            require(len(parts) == 3 and parts[0] == "lib" and parts[1] in TFMS
                    and parts[2] == name + ".dll" and len(compile_assets) == 1
                    and compile_assets[0].split("/")[-1] == parts[2], "incompatible resolved asset")
        if name == MSAL:
            require(v == plan["target"] and path == plan["asset"],
                    "resolver and verified upstream package differ")
        found[name.lower()] = (name, v, path)
    require(MSAL.lower() in found, "MSAL missing in resolution")
    return [found[key] for key in sorted(found)]


def inspect_redirects(d, dlls, env):
    # Compile a trusted metadata reader against the installed SDK, not a package
    # or the candidate project. Keep its artifacts outside the candidate checkout.
    sdk = subprocess.check_output(["dotnet", "--version"], env=env, cwd=d, text=True, timeout=30)
    major = sdk.strip().split(".")[0]
    require(major.isdigit() and 8 <= int(major) <= 99, "a supported .NET SDK (8+) is required")
    helper = d / "reader"
    helper.mkdir()
    (helper / "Reader.csproj").write_text(
        f'<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>net{major}.0</TargetFramework>'
        '<OutputType>Exe</OutputType><NuGetAudit>false</NuGetAudit></PropertyGroup></Project>', encoding="utf-8")
    (helper / "Program.cs").write_bytes(Path(__file__).with_name("AssemblyRedirects.cs").read_bytes())
    (helper / "nuget.config").write_text("<configuration><packageSources><clear/></packageSources>"
                                          "</configuration>", encoding="utf-8")
    subprocess.run(["dotnet", "build", "Reader.csproj", "--nologo", "--disable-build-servers",
                    "-p:ImportDirectoryBuildProps=false", "-p:ImportDirectoryBuildTargets=false",
                    "-p:ManagePackageVersionsCentrally=false", "-p:RestoreConfigFile=nuget.config"],
                   env=env, cwd=helper, timeout=120, check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    check = subprocess.run(["dotnet", f"bin/Debug/net{major}.0/Reader.dll"],
                           input=json.dumps(dlls), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                           encoding="utf-8", cwd=helper, env=env, timeout=60, check=True)
    return json.loads(check.stdout)


def resolve(plan):
    # A new empty project avoids evaluating the sample, its Directory.Build.*,
    # its old compiler packages, or any candidate MSBuild code. Only nuget.org.
    require(VERSION.fullmatch(plan["target"]), "invalid restore version")
    with tempfile.TemporaryDirectory(prefix="msal-resolve-") as directory:
        d = Path(directory)
        (d / "nuget.config").write_text(
            '<configuration><packageSources><clear/><add key="nuget.org" '
            'value="https://api.nuget.org/v3/index.json" /></packageSources>'
            '<fallbackPackageFolders><clear/></fallbackPackageFolders></configuration>', encoding="utf-8")
        (d / "resolve.csproj").write_text(
            '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>net472</TargetFramework>'
            '<AutomaticallyUseReferenceAssemblyPackages>false</AutomaticallyUseReferenceAssemblyPackages>'
            '<DisableImplicitFrameworkReferences>true</DisableImplicitFrameworkReferences>'
            '<TreatWarningsAsErrors>true</TreatWarningsAsErrors><NuGetAudit>false</NuGetAudit>'
            '</PropertyGroup><ItemGroup><PackageReference Include="Microsoft.Identity.Client" '
            f'Version="[{plan["target"]}]" /></ItemGroup></Project>', encoding="utf-8")
        env = {k: v for k, v in os.environ.items() if k.upper() in {
            "PATH", "SYSTEMROOT", "WINDIR", "USERPROFILE", "APPDATA", "LOCALAPPDATA",
            "PROGRAMFILES", "PROGRAMFILES(X86)", "HOME", "TEMP", "TMP", "DOTNET_ROOT"}}
        env.update(DOTNET_CLI_HOME=str(d), DOTNET_NOLOGO="1", DOTNET_CLI_TELEMETRY_OPTOUT="1")
        p = subprocess.run(["dotnet", "restore", "resolve.csproj", "--configfile", "nuget.config",
                            "--packages", str(d / "packages"), "--no-http-cache",
                            "-p:ImportDirectoryBuildProps=false", "-p:ImportDirectoryBuildTargets=false",
                            "-p:ManagePackageVersionsCentrally=false"], cwd=d, env=env,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=300)
        require(p.returncode == 0, "net472 dependency resolution failed (dotnet restore)")
        v = plan["target"]
        archive = d / "packages" / MSAL.lower() / v / f"{MSAL.lower()}.{v}.nupkg"
        require(archive.stat().st_size <= 32 << 20 and
                base64.b64encode(hashlib.sha512(archive.read_bytes()).digest()).decode() == plan["sha512"],
                "restored MSAL package differs from release evidence")
        lock = json.loads((d / "obj" / "project.assets.json").read_text(encoding="utf-8-sig"))
        dependencies = assets(lock, plan)
        dlls = [str(d / "packages" / name.lower() / version / path)
                for name, version, path in dependencies if path]
        redirects = inspect_redirects(d, dlls, env)
        require(isinstance(redirects, dict) and set(redirects) <= {n for n, _, _ in dependencies},
                "unexpected assembly redirect")
        for version, token in redirects.values():
            require(VERSION.fullmatch(version) and re.fullmatch("[a-f0-9]{16}", token),
                    "invalid assembly identity")
        return dependencies, redirects


def render(base, dependencies, redirects):
    _, pkgs, refs = discover(base)
    manifest, project = base[MANIFEST], base[PROJECT]
    new_pkgs, new_refs = [], []
    for name, version, path in dependencies:
        old = pkgs.get(name.lower())
        ref = refs.get(name.lower())
        package_line = f'  <package id="{name}" version="{version}" targetFramework="net472" />'
        if old is None:
            require(ref is None, "assembly/name collision")
            new_pkgs.append(package_line)
        else:
            old_v = old.attrib["version"]
            require(version_key(old_v) <= version_key(version) and old.get("targetFramework") == "net472",
                    "downgrade or conflicting runtime")
            old_line = f'  <package id="{name}" version="{old_v}" targetFramework="net472" />'
            require(manifest.count(old_line + "\n") == 1, "unsupported existing package layout")
            manifest = manifest.replace(old_line + "\n", package_line + "\n")
        if path is None:
            require(ref is None, "cannot remove an existing assembly")
            continue
        hint = f"..\\packages\\{name}.{version}\\" + path.replace("/", "\\")
        new_ref = (f'    <Reference Include="{name}">\n'
                   f'      <HintPath>{hint}</HintPath>\n    </Reference>')
        if ref is None:
            new_refs.append(new_ref)
        else:
            require(old is not None and len(ref) == 1 and list(ref)[0].tag == NS + "HintPath"
                    and set(ref.attrib) == {"Include"}, "custom reference requires review")
            old_hint = ref.findtext(NS + "HintPath", "")
            require(old_hint.startswith(f"..\\packages\\{name}.{old_v}\\lib\\"),
                    "nonstandard existing assembly")
            if old_v == version and old_hint == hint:
                continue
            old_ref = (f'    <Reference Include="{ref.attrib["Include"]}">\n'
                       f'      <HintPath>{old_hint}</HintPath>\n    </Reference>')
            require(project.count(old_ref + "\n") == 1, "unsupported reference layout")
            project = project.replace(old_ref + "\n", new_ref + "\n")
    require(manifest.count("</packages>") == 1, "missing package insertion anchor")
    manifest = manifest.replace("</packages>", "".join(x + "\n" for x in new_pkgs) + "</packages>")
    anchor = f'    <Reference Include="{MSAL}">'
    require(project.count(anchor) == 1, "missing MSAL reference anchor")
    project = project.replace(anchor, "".join(x + "\n" for x in new_refs) + anchor)
    config = base[CONFIG]
    redirect_lines = []
    asm_ns = "{urn:schemas-microsoft-com:asm.v1}"
    root = ET.fromstring(config)
    binds = root.findall(f"./runtime/{asm_ns}assemblyBinding")
    require(len(binds) == 1, "unsupported binding redirect configuration")
    for name, (version, token) in sorted(redirects.items()):
        entries = [e for e in binds[0] if e.find(asm_ns + "assemblyIdentity") is not None
                   and e.find(asm_ns + "assemblyIdentity").get("name", "").lower() == name.lower()]
        def block(v):
            return (f'      <dependentAssembly>\n'
                    f'        <assemblyIdentity name="{name}" culture="neutral" publicKeyToken="{token}" />\n'
                    f'        <bindingRedirect oldVersion="0.0.0.0-{v}" newVersion="{v}" />\n'
                    f'      </dependentAssembly>')
        if entries:
            require(len(entries) == 1 and entries[0].find(asm_ns + "bindingRedirect") is not None,
                    "ambiguous existing redirect")
            old_v = entries[0].find(asm_ns + "bindingRedirect").get("newVersion", "")
            require(VERSION.fullmatch(old_v) and config.count(block(old_v)) == 1
                    and version_key(old_v) <= version_key(version), "custom redirect requires review")
            config = config.replace(block(old_v), block(version))
        else:
            redirect_lines.append(block(version))
    anchor = "    </assemblyBinding>"
    require(config.count(anchor) == 1, "missing assembly binding anchor")
    config = config.replace(anchor, "".join(x + "\n" for x in redirect_lines) + anchor)
    return {MANIFEST: manifest, PROJECT: project, CONFIG: config}
