"""List the historic project inventory or clone currently accessible projects into a fresh directory."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess


def git(*arguments):
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never", "GH_PROMPT_DISABLED": "1"}
    return subprocess.run(["git", *map(str, arguments)], stdin=subprocess.DEVNULL,
                          capture_output=True, env=env)


def main():
    manifest = json.loads(Path(__file__).with_name("projects.json").read_text(encoding="utf-8"))
    owner = manifest["github_owner"]
    projects = {item["name"]: item for item in manifest["projects"]}
    if any(not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", name) for name in [owner, *projects]):
        raise SystemExit("Invalid project manifest.")
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--clone", type=Path, metavar="NEW_DIRECTORY",
                     help="Create this new directory and retrieve available repositories.")
    cli.add_argument("--only", nargs="+", choices=projects, help="Limit the inventory or clones to these names.")
    args = cli.parse_args()
    selected = list(dict.fromkeys(args.only or projects))
    if args.clone is None:
        for name in selected:
            item = projects[name]
            print(name, item["source"], item.get("branch", ""), item.get("commit", ""))
        return 0
    if not shutil.which("git"):
        cli.error("Git is required for cloning.")
    try:
        args.clone.mkdir()
    except FileExistsError:
        cli.error("Destination already exists. All existing files were preserved. Choose a new folder name.")
    except OSError:
        cli.error("Could not create the new directory. Choose an existing writable parent.")
    failures = []
    for name in selected:
        url = f"https://github.com/{owner}/{name}.git"
        if git("ls-remote", "--quiet", url, "HEAD").returncode:
            print(f"{name}: unavailable with current Git credentials or network")
            failures.append(name)
            continue
        target = args.clone / name
        if target.exists() or target.is_symlink():
            print(f"{name}: preserved an existing path")
            failures.append(name)
            continue
        if git("clone", "--", url, target).returncode:
            print(f"{name}: clone failed; inspect {target} if it exists")
            failures.append(name)
            continue
        if git("-C", target, "fsck", "--full").returncode:
            print(f"{name}: cloned; Git object check failed")
            failures.append(name)
            continue
        head = git("-C", target, "rev-parse", "--verify", "HEAD")
        rev = head.stdout.decode("ascii").strip() if head.returncode == 0 else "(empty repository)"
        print(f"{name}: {target}  {rev}")
    print(f"Verified {len(selected) - len(failures)} of {len(selected)} requested repositories.")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
