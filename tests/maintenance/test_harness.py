"""Offline tests: no feed, token, GitHub service, or .NET SDK required."""
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts" / "maintenance"))
from candidate import assets, discover, render
from evidence import Blocked, CONFIG, FILES, MANIFEST, MSAL, PROJECT, REG, Sources, UPSTREAM
from harness import changes, make_plan, validate

SHA = "1" * 40
OLD = "4.7.1"
NEW = "4.93.0"
ASSET = f"lib/net472/{MSAL}.dll"
BASE = {
    CONFIG: '<configuration><runtime>\n    <assemblyBinding xmlns="urn:schemas-microsoft-com:asm.v1">\n'
    '    </assemblyBinding>\n</runtime></configuration>\n',
    MANIFEST: f'<packages>\n  <package id="{MSAL}" version="{OLD}" targetFramework="net472" />\n</packages>\n',
    PROJECT: f'<Project xmlns="http://schemas.microsoft.com/developer/msbuild/2003">\n'
    '  <PropertyGroup><TargetFrameworkVersion>v4.7.2</TargetFrameworkVersion></PropertyGroup>\n'
    f'  <ItemGroup>\n    <Reference Include="{MSAL}, Version={OLD}.0">\n'
    f'      <HintPath>..\\packages\\{MSAL}.{OLD}\\lib\\net45\\{MSAL}.dll</HintPath>\n'
    '    </Reference>\n  </ItemGroup>\n</Project>\n',
}
DEPS = [(MSAL, NEW, ASSET), ("System.Memory", "4.5.5", "lib/net461/System.Memory.dll")]
REDIRECTS = {"System.Memory": ["4.0.1.2", "cc7b13ffcd2ddd51"]}


class PlannerTests(unittest.TestCase):
    def setUp(self):
        self.api = Mock(spec=Sources)
        self.api.latest.return_value = NEW
        self.api.release.return_value = {"asset": ASSET}
        self.api.overlap.return_value = None

    def plan(self, base=BASE):
        return make_plan(base, "owner/repo", "master", SHA, self.api)

    def test_discovers_legacy_direct_dependency_and_plans(self):
        self.assertEqual(self.plan(), {
            "schema": 1, "repository": "owner/repo", "branch": "master", "base": SHA,
            "current": OLD, "target": NEW, "asset": ASSET, "files": FILES, "status": "update"})
        self.api.check_base.assert_called_once_with("owner/repo", "master", SHA)

    def test_current_or_overlapping_skips(self):
        self.api.latest.return_value = OLD
        self.assertEqual(self.plan()["reason"], "up-to-date")
        self.api.overlap.assert_not_called()
        self.api.latest.return_value = NEW
        self.api.overlap.return_value = 41
        self.assertEqual((self.plan()["status"], self.plan()["pull"]), ("skip", 41))

    def test_missing_evidence_and_downgrade_block(self):
        self.api.release.side_effect = Blocked("evidence unavailable")
        with self.assertRaisesRegex(Blocked, "unavailable"):
            self.plan()
        self.api.latest.return_value = "4.0.0"
        with self.assertRaisesRegex(Blocked, "downgrade"):
            self.plan()

    def test_discovery_blocks_project_manifest_or_runtime_drift(self):
        for mutation in (BASE[PROJECT].replace(OLD, NEW), BASE[PROJECT].replace("4.7.2", "4.8")):
            with self.subTest(mutation=mutation), self.assertRaises(Blocked):
                self.plan({**BASE, PROJECT: mutation})

    def test_latest_uses_all_pages_excludes_unlisted_and_prerelease(self):
        def page(*items):
            return [{"catalogEntry": {"id": MSAL, "version": v, "listed": listed}} for v, listed in items]
        api = Sources()
        api.get = Mock(side_effect=[
            {"count": 2, "items": [{"count": 1, "items": page(("4.9.9", True))},
                                   {"count": 3, "lower": "4.10.0", "upper": "5.0.0"}]},
            {"items": page(("4.10.0", True), ("5.0.0-beta", True), ("5.0.0", False))}])
        self.assertEqual(api.latest(), "4.10.0")
        api.get.assert_called_with(REG + "/page/4.10.0/5.0.0.json")

    def test_overlapping_rename_and_pagination(self):
        api = Sources()
        api.get = Mock(side_effect=[[{"number": 7}], [{"filename": "other"}] * 100,
                                    [{"filename": "new", "previous_filename": MANIFEST}]])
        self.assertEqual(api.overlap("owner/repo", "master"), 7)
        self.assertIn("page=2", api.get.call_args.args[0])

    def test_stale_default_branch_or_sha_blocks(self):
        api = Sources()
        api.get = Mock(side_effect=[{"full_name": "owner/repo", "default_branch": "master"},
                                    {"commit": {"sha": "2" * 40}}])
        with self.assertRaisesRegex(Blocked, "head changed"):
            api.check_base("owner/repo", "master", SHA)

    def test_package_must_prove_release_commit_and_compatible_dll(self):
        api = Sources()
        url = f"https://github.com/{UPSTREAM}/releases/tag/{NEW}"
        release = {"draft": False, "prerelease": False, "tag_name": NEW, "published_at": "date", "html_url": url}
        for commit, asset, success in ((SHA, ASSET, True), ("2"*40, ASSET, False),
                                       (SHA, f"lib/net8.0/{MSAL}.dll", False)):
            with self.subTest(commit=commit, asset=asset):
                data = io.BytesIO()
                with zipfile.ZipFile(data, "w") as archive:
                    archive.writestr(MSAL + ".nuspec", f"<package><metadata><id>{MSAL}</id>"
                                     f'<version>{NEW}</version><repository type="git" commit="{commit}" '
                                     f'url="https://github.com/{UPSTREAM}.git"/></metadata></package>')
                    archive.writestr(asset, b"fixture assembly")
                api.get = Mock(side_effect=[release, {"sha": SHA}, data.getvalue(), {"status": "diverged"}])
                if success:
                    self.assertEqual(api.release(NEW)["asset"], ASSET)
                else:
                    with self.assertRaises(Blocked):
                        api.release(NEW)


class CandidateTests(unittest.TestCase):
    def test_apply_and_independent_validation(self):
        result = render(BASE, DEPS, REDIRECTS)
        validate(BASE, result, DEPS, REDIRECTS)
        self.assertEqual(discover(result)[0], NEW)
        self.assertIn(r"..\packages\System.Memory.4.5.5\lib\net461\System.Memory.dll", result[PROJECT])
        self.assertIn('newVersion="4.0.1.2"', result[CONFIG])

    def test_tampered_in_scope_edits_rejected(self):
        good = render(BASE, DEPS, REDIRECTS)
        for candidate in ({**good, PROJECT: good[PROJECT].replace("</Project>", '<Import Project="other"/></Project>')},
                          {**good, MANIFEST: good[MANIFEST].replace("4.5.5", "4.5.6")},
                          {**good, PROJECT: good[PROJECT].replace("net472\\Microsoft", "net8.0\\Microsoft")},
                          {**good, CONFIG: good[CONFIG].replace("4.0.1.2", "4.9.9.9")}):
            with self.subTest(candidate=candidate), self.assertRaises(Blocked):
                validate(BASE, candidate, DEPS, REDIRECTS)

    def test_resolver_rejects_asset_and_build_drift(self):
        key = f"{MSAL}/{NEW}"
        plan = {"target": NEW, "asset": ASSET, "sha512": "digest"}
        node = {"type": "package", "runtime": {ASSET: {}}, "compile": {ASSET: {}}}
        lock = {"targets": {"net472": {key: node}}, "libraries": {key: {"files": [ASSET]}}}
        self.assertEqual(assets(lock, plan), [DEPS[0]])
        with self.assertRaises(Blocked):
            assets(lock, {**plan, "asset": "lib/net8.0/other.dll"})
        node["build"] = {"build/installer.targets": {}}
        with self.assertRaisesRegex(Blocked, "unsupported install"):
            assets(lock, plan)

    def test_git_diff_rejects_extra_files_staged_unstaged_and_untracked(self):
        root = Path.cwd()
        with tempfile.TemporaryDirectory(dir=root) as work:
            try:
                os.chdir(work)
                def git(*args):
                    return subprocess.check_output(["git", *args], stderr=subprocess.DEVNULL).decode().strip()
                git("init", "--quiet")
                Path("GroupManager").mkdir()
                for f, text in BASE.items():
                    Path(f).write_text(text, encoding="utf-8")
                Path("extra").write_text("trusted\n")
                git("add", ".")
                git("-c", "user.name=Offline Test", "-c", "user.email=test@example.invalid",
                    "-c", "commit.gpgsign=false", "commit", "-qm", "fixture")
                head = git("rev-parse", "HEAD")
                for f, text in render(BASE, DEPS, REDIRECTS).items():
                    Path(f).write_text(text, encoding="utf-8")
                self.assertEqual(changes(head), set(FILES))
                Path("untracked").touch()
                with self.assertRaisesRegex(Blocked, "untracked"):
                    changes(head)
                Path("untracked").unlink()
                Path("extra").write_text("changed\n")
                with self.assertRaisesRegex(Blocked, "unexpected file"):
                    changes(head)
                git("add", "extra")
                with self.assertRaises(Blocked):
                    changes(head)
            finally:
                os.chdir(root)


if __name__ == "__main__":
    unittest.main()
