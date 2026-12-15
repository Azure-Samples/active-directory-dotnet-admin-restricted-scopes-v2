"""Read-only, bounded NuGet.org and GitHub evidence (no PR-controlled URLs)."""
import base64
import hashlib
import io
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile

MSAL = "Microsoft.Identity.Client"
UPSTREAM = "AzureAD/microsoft-authentication-library-for-dotnet"
REG = "https://api.nuget.org/v3/registration5-gz-semver2/microsoft.identity.client"
FLAT = "https://api.nuget.org/v3-flatcontainer/microsoft.identity.client"
GITHUB = "https://api.github.com/repos/"
MANIFEST = "GroupManager/packages.config"
PROJECT = "GroupManager/GroupManager.csproj"
CONFIG = "GroupManager/Web.config"
FILES = [MANIFEST, PROJECT, CONFIG]
TFMS = ["net472", "net471", "net47", "net462", "net461", "net46", "net452",
        "net451", "net45", "net40", "netstandard2.0"]
VERSION = re.compile(r"(?:0|[1-9]\d{0,7})(?:\.(?:0|[1-9]\d{0,7})){2,3}", re.ASCII)


class Blocked(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise Blocked(message)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        raise Blocked("evidence endpoint redirected")


class Sources:
    def __init__(self):
        self.opener = urllib.request.build_opener(NoRedirect)

    def get(self, url, limit=8 << 20, binary=False):
        headers = {"User-Agent": "GroupManager-maintenance"}
        # Send a read token only to GitHub's API. Never follow redirects with it.
        if url.startswith(GITHUB) and os.environ.get("GH_TOKEN"):
            headers["Authorization"] = "Bearer " + os.environ["GH_TOKEN"]
        req = urllib.request.Request(url, headers=headers)
        with self.opener.open(req, timeout=30) as response:
            data = response.read(limit + 1)
            require(len(data) <= limit, "evidence response too large")
            if response.headers.get("Content-Encoding") == "gzip":
                import gzip
                with gzip.GzipFile(fileobj=io.BytesIO(data)) as gz:
                    data = gz.read(limit + 1)
                require(len(data) <= limit, "inflated response too large")
        return data if binary else json.loads(data)

    def latest(self):
        stable = []
        index = self.get(REG + "/index.json")
        require(0 < index["count"] == len(index["items"]) <= 64, "invalid NuGet index")
        for page in index["items"]:
            items = page.get("items")
            if items is None:
                # Construct page URL from verified version boundaries, not arbitrary metadata.
                for key in ("lower", "upper"):
                    require(re.fullmatch(r"[a-zA-Z0-9.-]{1,80}", page[key]), "invalid page")
                items = self.get(f"{REG}/page/{page['lower']}/{page['upper']}.json")["items"]
            require(len(items) == page["count"], "incomplete NuGet page")
            for entry in items:
                catalog = entry["catalogEntry"]
                require(catalog["id"].lower() == MSAL.lower() and type(catalog["listed"]) is bool,
                        "unexpected NuGet entry")
                v = catalog["version"]
                if catalog["listed"] and VERSION.fullmatch(v):
                    stable.append(v)
        require(stable, "no listed stable MSAL release")
        return max(stable, key=version_key)

    def release(self, target):
        source = GITHUB + UPSTREAM
        # Historical releases use both bare and v-prefixed tags.
        for tag in (target, "v" + target):
            try:
                release = self.get(f"{source}/releases/tags/{tag}")
                break
            except urllib.error.HTTPError as ex:
                if ex.code != 404 or tag != target:
                    raise
        url = f"https://github.com/{UPSTREAM}/releases/tag/{tag}"
        require(release["tag_name"] == tag and release["draft"] is False
                and release["prerelease"] is False and release["published_at"]
                and release["html_url"] == url, "no matching published upstream release")
        commit = self.get(f"{source}/commits/{tag}")["sha"]
        require(re.fullmatch("[0-9a-f]{40}", commit), "invalid upstream commit")
        package_url = f"{FLAT}/{target}/microsoft.identity.client.{target}.nupkg"
        data = self.get(package_url, 32 << 20, True)
        with zipfile.ZipFile(io.BytesIO(data)) as pkg:
            names = pkg.namelist()
            require(len(names) < 10000 and len(set(names)) == len(names), "ambiguous package")
            spec = [n for n in names if n.lower() == MSAL.lower() + ".nuspec"]
            require(len(spec) == 1 and pkg.getinfo(spec[0]).file_size < 1 << 20, "invalid nuspec")
            meta = ET.fromstring(pkg.read(spec[0])).find("{*}metadata")
            require(meta is not None and meta.findtext("{*}id") == MSAL
                    and meta.findtext("{*}version") == target, "NuGet identity mismatch")
            repo = meta.find("{*}repository")
            require(repo is not None and repo.get("type") == "git" and
                    repo.get("url", "").lower().removesuffix(".git").rstrip("/") ==
                    ("https://github.com/" + UPSTREAM).lower(), "package source repository mismatch")
            source_commit = repo.get("commit", "")
            require(re.fullmatch("[0-9a-f]{40}", source_commit), "invalid package source commit")
            if source_commit != commit:
                # The release tag can include a release-preparation commit after the
                # package build. Keep the two SHAs distinct; reject divergent histories.
                compare = self.get(f"{source}/compare/{source_commit}...{commit}")
                require(compare["status"] == "ahead" and compare["merge_base_commit"]["sha"] == source_commit
                        and compare["base_commit"]["sha"] == source_commit and compare["behind_by"] == 0
                        and 0 < compare["ahead_by"] <= 5, "package/release source mismatch")
            asset = next((f"lib/{tfm}/{MSAL}.dll" for tfm in TFMS
                          if f"lib/{tfm}/{MSAL}.dll" in names), None)
            require(asset, "latest release lacks supported net472 assets; migration review required")
        return dict(release=url, source_commit=source_commit, tag_commit=commit, package=package_url, asset=asset,
                    sha512=base64.b64encode(hashlib.sha512(data).digest()).decode())

    def check_base(self, repository, branch, base):
        repo = GITHUB + repository
        metadata = self.get(repo)
        require(metadata["full_name"].lower() == repository.lower()
                and metadata["default_branch"] == branch, "not the trusted default branch")
        head = self.get(f"{repo}/branches/{urllib.parse.quote(branch, safe='')}")
        require(head["commit"]["sha"] == base, "default branch head changed")

    def pages(self, endpoint):
        for n in range(1, 32):
            rows = self.get(endpoint + f"&per_page=100&page={n}")
            require(isinstance(rows, list) and len(rows) <= 100, "invalid GitHub page")
            yield from rows
            if len(rows) < 100:
                return
        raise Blocked("GitHub pagination limit exceeded")

    def overlap(self, repository, branch):
        repo = GITHUB + repository
        for pr in self.pages(f"{repo}/pulls?state=open&base=" + urllib.parse.quote(branch, safe="")):
            n = pr["number"]
            require(type(n) is int and n > 0, "invalid PR number")
            count = 0
            for f in self.pages(f"{repo}/pulls/{n}/files?"):
                count += 1
                if f["filename"] in FILES or f.get("previous_filename") in FILES:
                    return n
            require(count < 3000, "GitHub PR file list may be truncated")
        return None


def version_key(value):
    require(VERSION.fullmatch(value), "unsupported version")
    numbers = tuple(map(int, value.split(".")))
    return numbers + (0,) * (4 - len(numbers))
