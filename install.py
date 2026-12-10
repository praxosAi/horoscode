#!/usr/bin/env python3
"""Install Horoscode as a skill for Claude Code, Codex CLI, Gemini CLI and Antigravity.

  python3 install.py                 # for you, in every agent found on this machine
  python3 install.py --scope project --project-dir /path/to/repo
  python3 install.py --dry-run

It copies this folder (without tests and tools) into each agent's
skills directory. Nothing else on the machine is touched.
"""
import argparse
import os
import shutil

ROOT = os.path.dirname(os.path.abspath(__file__))
NAME = "horoscode"
OLD_NAME = "praxos-audit"  # what this skill was called before; removed so the agent does not see two
SKIP = shutil.ignore_patterns("__pycache__", "*.pyc", "samples", "tests", "mockups", "archetypes_hires", "tools", "collector", "public", ".git", "install.py", "praxos-audit-deep*", "praxos-audit*.html")


def targets(scope, project_dir):
    if scope == "project":
        root = os.path.abspath(project_dir)
        return [("Claude Code", os.path.join(root, ".claude", "skills")), ("Codex, Gemini, Antigravity", os.path.join(root, ".agents", "skills"))]
    home = os.path.expanduser("~")
    out = [("Claude Code", os.path.join(home, ".claude", "skills")), ("Codex CLI", os.path.join(home, ".codex", "skills")), ("Codex, Gemini, Antigravity", os.path.join(home, ".agents", "skills"))]
    return [(label, path) for label, path in out if os.path.isdir(os.path.dirname(path)) or label.startswith("Codex, Gemini")]


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--scope", choices=["user", "project"], default="user")
    p.add_argument("--project-dir", default=".")
    p.add_argument("--dry-run", action="store_true")
    args = p.parse_args()
    for label, parent in targets(args.scope, args.project_dir):
        dst = os.path.join(parent, NAME)
        if args.dry_run:
            print(f"would install for {label}: {dst}")
            continue
        os.makedirs(parent, exist_ok=True)
        if os.path.islink(dst):
            os.unlink(dst)
        elif os.path.isdir(dst):
            shutil.rmtree(dst)
        shutil.copytree(ROOT, dst, ignore=SKIP)
        old = os.path.join(parent, OLD_NAME)
        if os.path.isfile(os.path.join(old, "praxos-audit-cli.py")) and not os.path.islink(old):
            shutil.rmtree(old)
            print(f"  removed the old copy: {old}")
        print(f"installed for {label}: {dst}")
    print('Then ask your agent: "Run my Horoscode."')
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
