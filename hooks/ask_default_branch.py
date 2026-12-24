"""PreToolUse hook：在預設分支 commit 或 push 到預設分支前，要求使用者確認。

參數是直推清單的路徑，每行一個 GitHub 的 owner/repo，清單上的 repo 不詢問。
"""
import glob
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from shell_commands import ParseError, parse

ASSIGNMENT = re.compile(r"(\w+)=(.*)", re.S)
VARIABLE = re.compile(r"\$(?:\{(\w+)\}|(\w+))")
GITHUB_SLUG = re.compile(r"github\.com[:/]+([^/]+/[^/]+?)(?:\.git)?/?$", re.I)
CURRENT_BRANCH_QUERY = re.compile(r"\$\(git (?:branch --show-current|rev-parse --abbrev-ref HEAD)\)")
TOP_LEVEL_QUERY = "$(git rev-parse --show-toplevel)"
SHELL_KEYWORDS = {
    "if", "then", "elif", "else", "while", "until", "do", "!", "{", "time",
    "export", "local", "declare", "readonly",
}
WRAPPERS = {"sudo", "env", "timeout", "nohup", "nice", "command", "exec", "xargs", "stdbuf", "setsid", "flock"}
SHELLS = {"bash", "sh", "zsh", "dash", "sg"}
GIT_OPTIONS_WITH_VALUE = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env"}
PUSH_OPTIONS_WITH_VALUE = {"-o", "--push-option", "--receive-pack", "--exec", "--repo"}
HARMLESS_FLAGS = {"commit": {"--dry-run", "--help", "-h"}, "push": {"--dry-run", "-n", "--help", "-h"}}
NEW_BRANCH_OPTION = re.compile(r"(-[cCbB]|--create|--force-create|--orphan)(?:=?(.+))?")
COMMON_DEFAULT_BRANCHES = {"main", "master"}
DETACHED = ""


class NeedsConfirmation(Exception):
    pass


def run_git(directory, *args):
    result = subprocess.run(["git", "-C", str(directory), *args], capture_output=True, text=True, timeout=10)
    return result.stdout.strip() if result.returncode == 0 else None


def top_level_of(directory):
    """目錄可能要到指令執行時才建立，所以從最近的既有目錄找 repo。"""
    while not directory.is_dir():
        directory = directory.parent
    return run_git(directory, "rev-parse", "--show-toplevel")


class Checker:
    def __init__(self, cwd, direct_push_repos):
        self.cwd = Path(cwd)
        self.direct_push_repos = direct_push_repos
        self.variables = {}
        self.pushed_directories = []
        self.switched_branches = {}
        self.previous_branches = {}
        self.creates_repo = False

    def check(self, commands):
        for command in commands:
            if isinstance(command, list):
                self.check_in_subshell(command)
                continue
            for substitution in command.substitutions:
                self.check_in_subshell(substitution)
            self.check_command([self.expand(word) for word in command.words])

    def check_in_subshell(self, commands):
        outer = self.cwd
        self.check(commands)
        self.cwd = outer

    def expand(self, word):
        word = CURRENT_BRANCH_QUERY.sub("HEAD", word)
        if TOP_LEVEL_QUERY in word and self.cwd:
            word = word.replace(TOP_LEVEL_QUERY, top_level_of(self.cwd) or TOP_LEVEL_QUERY)
        if self.cwd:
            word = word.replace("$(pwd)", str(self.cwd))
        return VARIABLE.sub(self.variable_value, word)

    def variable_value(self, match):
        name = match[1] or match[2]
        if name == "PWD" and self.cwd:
            return str(self.cwd)
        return self.variables.get(name, os.environ.get(name, match[0]))

    def check_command(self, words):
        while words:
            if assignment := ASSIGNMENT.fullmatch(words[0]):
                self.variables[assignment[1]] = assignment[2]
            elif words[0] not in SHELL_KEYWORDS:
                break
            words = words[1:]
        if words and Path(words[0]).name in WRAPPERS:
            targets = {"git"} | SHELLS
            start = next((i for i, word in enumerate(words) if Path(word).name in targets), len(words))
            words = words[start:]
        if not words:
            return
        name, args = Path(words[0]).name, words[1:]
        if name in {"cd", "pushd"}:
            if name == "pushd":
                self.pushed_directories.append(self.cwd)
            self.cwd = self.resolve(args[-1] if args else "~")
        elif name == "popd" and self.pushed_directories:
            self.cwd = self.pushed_directories.pop()
        elif name == "eval":
            self.check(parse(" ".join(args)))
        elif name in SHELLS:
            for flag, script in zip(args, args[1:]):
                if re.fullmatch(r"-\w*c", flag):
                    self.check_in_subshell(parse(script))
        elif name == "plyline" and args[:1] == ["start"]:
            self.creates_repo = True
        elif name == "git":
            self.check_git(args)

    def resolve(self, path, base=None):
        """回傳 None 表示從指令看不出是哪個目錄。"""
        base = base or self.cwd
        path = os.path.expanduser(path)
        if path == "-" or "$" in path or (base is None and not os.path.isabs(path)):
            return None
        resolved = Path(os.path.normpath(Path(base or "/", path)))
        matches = glob.glob(str(resolved))
        return Path(matches[0]) if matches else resolved

    def check_git(self, args):
        directory, unknown_repo = self.cwd, False
        while args and args[0].startswith("-"):
            option = args[0]
            if option == "-C" and len(args) > 1:
                directory = self.resolve(args[1], directory)
            unknown_repo |= option.startswith("--git-dir")
            args = args[2 if option in GIT_OPTIONS_WITH_VALUE else 1:]
        if not args:
            return
        subcommand, args = args[0], args[1:]
        if subcommand in {"init", "clone"} or (subcommand == "worktree" and args[:1] == ["add"]):
            self.creates_repo = True
        elif subcommand in {"commit", "push"}:
            if HARMLESS_FLAGS[subcommand].isdisjoint(args):
                self.check_write(subcommand, args, None if unknown_repo else directory)
        elif subcommand in {"switch", "checkout"} and directory and (repo := top_level_of(directory)):
            self.record_switch(repo, args)

    def check_write(self, subcommand, args, directory):
        is_missing = directory is None or not directory.is_dir()
        if is_missing and self.creates_repo and subcommand == "commit":
            return
        repo = top_level_of(directory) if directory and not (is_missing and self.creates_repo) else None
        if repo is None:
            if is_missing:
                raise NeedsConfirmation(f"看不出 git {subcommand} 是在哪個 repo 執行")
        elif subcommand == "commit":
            self.check_commit(repo)
        else:
            self.check_push(repo, args)

    def current_branch(self, repo):
        if repo in self.switched_branches:
            return self.switched_branches[repo]
        return run_git(repo, "symbolic-ref", "--short", "-q", "HEAD") or DETACHED

    def record_switch(self, repo, args):
        branch = self.switch_target(repo, args)
        if branch is not None:
            self.previous_branches[repo] = self.current_branch(repo)
            self.switched_branches[repo] = branch

    def switch_target(self, repo, args):
        """回傳 None 表示這個指令不會切換分支。"""
        for index, arg in enumerate(args):
            if option := NEW_BRANCH_OPTION.fullmatch(arg):
                name = option[2] or "".join(args[index + 1:index + 2])
                will_fail = option[1] in {"-c", "-b", "--create"} and self.has_branch(repo, name)
                return None if will_fail else name
        names = [arg for arg in args if arg == "-" or not arg.startswith("-")]
        if "--detach" in args or "-d" in args:
            return DETACHED
        if len(names) != 1 or "--" in args:
            return None
        name = names[0]
        if name in {"-", "@{-1}"}:
            return self.previous_branches.get(repo) or run_git(repo, "rev-parse", "--abbrev-ref", "@{-1}")
        if "--track" in args or "-t" in args:
            return name.partition("/")[2]
        is_file = not self.has_branch(repo, name) and Path(repo, name).exists()
        return None if is_file else name

    def has_branch(self, repo, name):
        return run_git(repo, "show-ref", "--verify", f"refs/heads/{name}") is not None

    def default_branches(self, repo, remote):
        for name in (remote, "origin"):
            if head := run_git(repo, "symbolic-ref", "--short", "-q", f"refs/remotes/{name}/HEAD"):
                return {head.removeprefix(f"{name}/")}
        return COMMON_DEFAULT_BRANCHES

    def pushes_directly(self, repo, remote):
        url = run_git(repo, "remote", "get-url", "--push", remote) or remote
        slug = GITHUB_SLUG.search(url)
        return bool(slug) and slug[1].lower() in self.direct_push_repos

    def check_commit(self, repo):
        branch = self.current_branch(repo)
        if branch in self.default_branches(repo, "origin") and not self.pushes_directly(repo, "origin"):
            raise NeedsConfirmation(f"要在 {repo} 的預設分支 {branch} 上 commit")

    def check_push(self, repo, args):
        positional, flags = [], set()
        remaining = iter(args)
        for arg in remaining:
            if arg in PUSH_OPTIONS_WITH_VALUE:
                next(remaining, None)
            elif arg.startswith("-"):
                flags.add(arg)
            else:
                positional.append(arg)
        remote = positional[0] if positional else self.push_remote(repo)
        if self.pushes_directly(repo, remote):
            return
        refspecs = positional[1:]
        pushes_every_match = any(refspec in {":", "+:"} or "*" in refspec for refspec in refspecs)
        if pushes_every_match or flags & {"--all", "--branches", "--mirror"}:
            raise NeedsConfirmation(f"要從 {repo} push 所有分支，包含預設分支")
        if refspecs:
            targets = {self.refspec_target(repo, refspec) for refspec in refspecs}
        elif "--tags" in flags:
            return
        else:
            targets = self.implicit_targets(repo)
        for target in targets & self.default_branches(repo, remote):
            raise NeedsConfirmation(f"要從 {repo} push 到 {remote} 的預設分支 {target}")

    def push_remote(self, repo):
        branch = self.current_branch(repo)
        return run_git(repo, "for-each-ref", "--format=%(push:remotename)", f"refs/heads/{branch}") or "origin"

    def refspec_target(self, repo, refspec):
        if "$" in refspec:
            raise NeedsConfirmation(f"看不出要從 {repo} push 到哪個分支")
        target = refspec.lstrip("+").rpartition(":")[2]
        return self.current_branch(repo) if target in {"HEAD", "@"} else target.removeprefix("refs/heads/")

    def implicit_targets(self, repo):
        branch = self.current_branch(repo)
        # push.default 設成 upstream 時，推送的目標可能跟本地分支不同名
        upstream = run_git(repo, "rev-parse", "--abbrev-ref", f"{branch}@{{push}}")
        return {branch, upstream.partition("/")[2]} if upstream else {branch}


def may_commit_or_push(command):
    return bool(re.search(r"\bgit\b", command) and re.search(r"\b(?:commit|push)\b", command))


def read_direct_push_repos(path):
    if not path.exists():
        return set()
    lines = (line.strip().lower() for line in path.read_text(encoding="utf-8").splitlines())
    return {line for line in lines if line and not line.startswith("#")}


def confirmation_reason():
    try:
        event = json.load(sys.stdin)
        # Monitor 監看 WebSocket 時沒有 command
        command = event["tool_input"].get("command") or ""
        if may_commit_or_push(command):
            Checker(event["cwd"], read_direct_push_repos(Path(sys.argv[1]))).check(parse(command))
    except NeedsConfirmation as reason:
        return str(reason)
    except ParseError as error:
        return f"無法解析這個指令：{error}"
    # 其他錯誤若讓 hook 以非零結束，Claude Code 會直接放行指令
    except Exception as error:
        return f"預設分支檢查出錯：{error!r}"
    return None


if __name__ == "__main__":
    if reason := confirmation_reason():
        json.dump(
            {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "ask",
                    "permissionDecisionReason": reason,
                }
            },
            sys.stdout,
            ensure_ascii=False,
        )
