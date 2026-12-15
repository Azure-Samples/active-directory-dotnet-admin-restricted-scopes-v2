"""Usage: harness.py {plan,apply,validate,recheck} --repository OWNER/REPO
--branch DEFAULT --base SHA --plan FILE. Run from the trusted checkout root.

plan writes status=update|skip|blocked, base, current, target, release and files.
apply writes GroupManager/packages.config and GroupManager/GroupManager.csproj,
plus GroupManager/Web.config only for required dependency binding redirects.
validate examines the entire diff against base. recheck requires a clean base and
fresh release, default branch head and open-PR evidence with optional read-only
GH_TOKEN, before App token minting. No command publishes. Store plan and patch
outside checkout. plan skip exits 0; blocked, invalid or stale exit 1. apply and
validate require a .NET SDK (8+) on PATH for net472 resolution and metadata inspection.
"""
import argparse
import json
from pathlib import Path
import re
import subprocess
import sys

sys.dont_write_bytecode = True  # Never leave helper artifacts in the candidate checkout.
from candidate import NS, discover, render, resolve
from evidence import Blocked, FILES, MANIFEST, PROJECT, Sources, require, version_key


def git(*args):
    p = subprocess.run(["git", *args], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                       timeout=60, check=False)
    require(p.returncode == 0, "could not verify git checkout")
    return p.stdout


def trusted_inputs(sha):
    require(re.fullmatch(r"[a-f0-9]{40}", sha), "invalid base SHA")
    require(not git("rev-parse", "--show-prefix").strip(), "run from repository root")
    require(git("rev-parse", "HEAD").decode().strip() == sha, "checkout is not at requested base")
    return {f: git("show", f"{sha}:{f}").decode("utf-8").replace("\r\n", "\n") for f in FILES}


def changes(base):
    require(not git("ls-files", "--others", "--exclude-standard", "-z"), "untracked candidate files")
    for cached in (True, False):
        opts = ["--cached"] if cached else []
        raw = git("diff", "--no-ext-diff", "--no-renames", "--raw", "-z", *opts, base, "--")
        chunks = raw.split(b"\0")
        require(len(chunks) % 2 == 1 and chunks[-1] == b"", "invalid git diff")
        names = set()
        for header, path in zip(chunks[::2], chunks[1::2]):
            name = path.decode()
            require(header.startswith(b":100644 100644 ") and header.endswith(b" M")
                    and name in FILES, "unexpected file or mode in candidate")
            names.add(name)
        if cached and names:
            require(not git("diff", "--name-only", "-z"), "partially staged candidate")
    return names


def make_plan(base_files, repo, branch, sha, sources):
    require(re.fullmatch(r"[a-zA-Z0-9-]+/[a-zA-Z0-9_.-]+", repo), "invalid repository")
    current, _, _ = discover(base_files)
    sources.check_base(repo, branch, sha)
    target = sources.latest()
    require(version_key(target) >= version_key(current), "feed would downgrade current pin")
    plan = dict(schema=1, repository=repo, branch=branch, base=sha, current=current, target=target,
                files=FILES, **sources.release(target))
    if target == current:
        return dict(plan, status="skip", reason="up-to-date")
    overlap = sources.overlap(repo, branch)
    if overlap:
        return dict(plan, status="skip", reason="overlap", pull=overlap)
    return dict(plan, status="update")


def validate(base, candidate, deps, redirects):
    # Validate parsed identities/paths as well as a fresh byte-for-byte reconstruction.
    # No paths, replacements, or expected blobs come from the implementer.
    _, pkgs, refs = discover(candidate)
    for name, version, path in deps:
        require(pkgs[name.lower()].get("version") == version, "incorrect manifest pin")
        if path:
            hint = f"..\\packages\\{name}.{version}\\" + path.replace("/", "\\")
            require(refs[name.lower()].findtext(NS + "HintPath") == hint,
                    "incorrect resolved assembly path")
    require(candidate == render(base, deps, redirects), "diff differs from evidence-derived bounded edits")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["plan", "apply", "validate", "recheck"])
    for arg in ("repository", "branch", "base", "plan"):
        parser.add_argument("--" + arg, required=True)
    args = parser.parse_args(argv)
    artifact = Path(args.plan).resolve()
    # Artifacts must not mask untracked files, or overwrite trusted tracked files.
    if artifact.is_relative_to(Path.cwd().resolve()):
        print("BLOCKED: --plan must be outside the checkout", file=sys.stderr)
        return 1
    try:
        base = trusted_inputs(args.base)
        names = changes(args.base)
        require((names in ({MANIFEST, PROJECT}, set(FILES))) if args.command == "validate" else not names,
                "candidate or base checkout has unexpected changes")
        sources = Sources()
        expected = make_plan(base, args.repository, args.branch, args.base, sources)
        if args.command == "plan":
            artifact.write_text(json.dumps(expected, indent=2) + "\n", encoding="utf-8")
        else:
            require(artifact.stat().st_size <= 8192, "oversized plan")
            require(expected["status"] == "update"
                    and expected == json.loads(artifact.read_text(encoding="utf-8")),
                    "stale, invalid, overlapping or non-actionable plan")
            if args.command == "recheck":
                sources.check_base(args.repository, args.branch, args.base)
            if args.command in ("apply", "validate"):
                deps, redirects = resolve(expected)
                files = {f: Path(f) for f in FILES}
                before = {}
                for f, path in files.items():
                    require(not path.is_symlink() and path.resolve() == Path.cwd() / f
                            and path.stat().st_size <= 256 * 1024, "invalid project input")
                    before[f] = path.read_bytes()
                if args.command == "apply":
                    out = render(base, deps, redirects)
                    for f in FILES:
                        sep = "\r\n" if b"\r\n" in before[f] else "\n"
                        files[f].write_bytes(out[f].replace("\n", sep).encode("utf-8"))
                else:
                    validate(base, {f: b.decode("utf-8").replace("\r\n", "\n")
                                    for f, b in before.items()}, deps, redirects)
        print(f"{args.command}: {expected['status']} {expected['current']} -> {expected['target']}")
        return 0
    except Exception as exc:
        # Do not publish HTTP bodies, package content, PR text, or environment/credentials.
        reason = str(exc) if isinstance(exc, Blocked) else type(exc).__name__
        if args.command == "plan":
            artifact.write_text(json.dumps(dict(status="blocked", reason=reason, base=args.base)) + "\n",
                                encoding="utf-8")
        print("BLOCKED: " + reason, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
