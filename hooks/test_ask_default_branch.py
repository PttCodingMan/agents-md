import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

HOOK = Path(__file__).with_name("ask_default_branch.py")
GIT_ENV = {
    **os.environ,
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_SYSTEM": os.devnull,
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.com",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.com",
}


class AskDefaultBranchTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.allowlist = self.root / "direct.local"
        self.allowlist.write_text("# 註解\nme/direct\n")
        self.repo = self.make_repo("repo", "me/normal")

    def git(self, cwd, *args):
        subprocess.run(["git", *args], cwd=cwd, env=GIT_ENV, check=True, capture_output=True)

    def make_repo(self, name, slug, branch="main", remote_head=True):
        path = self.root / name
        path.mkdir()
        self.git(path, "init", "-b", branch)
        self.git(path, "commit", "--allow-empty", "-m", "x")
        if slug:
            self.git(path, "remote", "add", "origin", f"https://github.com/{slug}.git")
            self.git(path, "update-ref", f"refs/remotes/origin/{branch}", "HEAD")
            if remote_head:
                self.git(path, "symbolic-ref", "refs/remotes/origin/HEAD", f"refs/remotes/origin/{branch}")
        return path

    def run_hook(self, stdin):
        result = subprocess.run(
            [sys.executable, str(HOOK), str(self.allowlist)],
            input=stdin, text=True, capture_output=True, env=GIT_ENV,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        if not result.stdout:
            return "pass"
        return json.loads(result.stdout)["hookSpecificOutput"]["permissionDecision"]

    def decide(self, command, cwd=None):
        return self.run_hook(json.dumps({"tool_input": {"command": command}, "cwd": str(cwd or self.repo)}))

    def assert_asks(self, *commands, cwd=None):
        for command in commands:
            with self.subTest(command=command):
                self.assertEqual(self.decide(command, cwd), "ask")

    def assert_passes(self, *commands, cwd=None):
        for command in commands:
            with self.subTest(command=command):
                self.assertEqual(self.decide(command, cwd), "pass")

    def test_asks_before_commit_or_push_on_the_default_branch(self):
        self.assert_asks("git commit -m x", "git push", "git push -u origin main", "git push origin HEAD")

    def test_passes_other_commands_on_the_default_branch(self):
        self.assert_passes(
            "git status", "git stash push", "ls", "echo 'git push origin main'", "git log --grep commit",
            "git push origin --tags", "# git push\nls",
        )

    def test_passes_commit_and_push_on_a_feature_branch(self):
        self.git(self.repo, "switch", "-c", "feat")
        self.assert_passes("git commit -m x", "git push -u origin feat", "git push", "git push origin HEAD 2>&1 | tail -3")

    def test_asks_when_a_feature_branch_pushes_to_the_default_branch(self):
        self.git(self.repo, "switch", "-c", "feat")
        self.assert_asks(
            "git push origin HEAD:main", "git push origin feat:refs/heads/main", "git push origin +HEAD:main",
            "git push origin main", "git push origin --delete main", "git push origin :main",
            "git push -o ci.skip origin HEAD:main", "git push --all", "git push --mirror",
        )

    def test_asks_when_the_upstream_push_target_is_the_default_branch(self):
        self.git(self.repo, "switch", "-c", "feat")
        self.git(self.repo, "config", "push.default", "upstream")
        self.git(self.repo, "branch", "--set-upstream-to", "origin/main")
        self.assert_asks("git push")

    def test_finds_the_repo_the_command_works_in(self):
        self.assert_asks(
            f"git -C {self.repo} commit -m x", f"cd {self.repo} && git commit -m x", "cd repo; git push",
            f"D={self.repo}; cd $D && git commit -m x", f'D={self.repo}\ngit -C "$D" push', cwd=self.root,
        )
        self.assert_passes("git commit -m x", "(cd repo && ls) && git commit -m x", cwd=self.root)

    def test_finds_git_behind_wrappers_and_nested_shells(self):
        self.assert_asks(
            "FOO=1 git commit -m x", "timeout 60 git push", "env A=1 git push", "/usr/bin/git push",
            "bash -c 'git push'", "sg docker -c 'git push'", "if true; then git push; fi",
            "git -c user.name=x commit -m x", "echo $(git push)", "git add . &&\n git commit -m x",
        )

    def test_reads_past_messages_and_heredocs(self):
        self.assert_asks("git commit -m \"it's; #1\" && ls", "git commit -m '#1' && git push")
        self.git(self.repo, "switch", "-c", "feat")
        self.assert_passes(
            "git commit -m \"$(cat <<'EOF'\nDon't run \"git push origin main\"\ngit push origin main\nEOF\n)\"",
            "cat > note.md <<EOF\ngit push origin main\nEOF",
        )
        self.assert_asks("cat > note.md <<EOF\nit's\nEOF\ngit push origin main", "git commit -m '#1' && git push origin main")

    def test_follows_branch_switches_in_the_same_command(self):
        self.assert_passes("git switch -c feat && git commit -m x && git push -u origin feat", "git checkout -b f2 && git commit -m x")
        self.git(self.repo, "switch", "-c", "feat")
        self.assert_asks("git switch main && git commit -m x", "git checkout main; git push")

    def test_checks_the_branch_of_a_worktree(self):
        self.git(self.repo, "worktree", "add", "-b", "task", str(self.root / "tree"))
        self.assert_passes("git commit -m x", "git push", cwd=self.root / "tree")

    def test_asks_in_plyline_repos_too(self):
        self.git(self.repo, "config", "plyline.check", "true")
        self.assert_asks("git push origin main")
        self.assert_passes("plyline wait")

    def test_passes_repos_on_the_direct_push_list(self):
        direct = self.make_repo("direct", "Me/Direct", branch="publish")
        self.assert_passes("git commit -m x && git push origin publish", cwd=direct)
        self.git(direct, "remote", "set-url", "origin", "git@github.com:me/direct.git")
        self.assert_passes("git push", cwd=direct)

    def test_asks_when_a_listed_repo_pushes_to_an_unlisted_remote(self):
        direct = self.make_repo("direct", "me/direct")
        self.git(direct, "remote", "add", "upstream", "https://github.com/other/direct.git")
        self.assert_asks("git push upstream main", cwd=direct)

    def test_uses_the_remote_default_branch_name(self):
        repo = self.make_repo("trunk", "me/trunk", branch="trunk")
        self.assert_asks("git commit -m x", cwd=repo)

    def test_falls_back_to_common_names_without_a_known_default(self):
        self.assert_asks("git commit -m x", cwd=self.make_repo("nohead", "me/nohead", "master", remote_head=False))
        self.assert_asks("git commit -m x", cwd=self.make_repo("local", None))

    def test_asks_when_it_cannot_tell(self):
        self.assert_asks("cd $UNKNOWN_DIR && git push", "cd $UNKNOWN_DIR && git commit -m x", "git -C missing push", "git push origin $B", "git commit -m 'x")
        self.assertEqual(self.run_hook("not json"), "ask")

    def test_passes_commits_in_a_repo_the_command_creates(self):
        self.assert_passes(
            "D=$(mktemp -d); cd $D; git init -q -b main r; cd r; git add . && git commit -qm x",
            "git worktree add ../new -b new && cd ../new && git commit -m x",
        )

    def test_passes_unparsable_commands_without_commit_or_push(self):
        self.assert_passes("""echo "$(git log | grep -o 'a[^"]*')"; echo "it's" """)

    def test_checks_commands_inside_substitutions(self):
        self.assert_asks(
            'out="$(git push origin main 2>&1)"; echo "$out"', "out=`git push 2>&1`", 'echo "`git commit -m x`"',
            "git -C $(pwd) push origin main", "git -c user.name=$(whoami) commit -m x", "git push\\\n origin main",
        )

    def test_reads_quotes_nested_in_substitutions(self):
        self.git(self.repo, "switch", "-c", "feat")
        self.assert_passes(
            """V="$(grep -o '"v": "[^"]*"' p.json)"; git commit -m x""", """git commit -m "$(printf "%s" "it's ok")" """,
            "git commit -m $'don\\'t'", "cat <<\\EOF\nit's\nEOF\ngit commit -m x",
            "cat <<A <<B\ngit push origin main\nA\ngit push origin main\nB\ngit push",
        )

    def test_follows_a_switch_back_to_the_previous_branch(self):
        self.assert_asks("git checkout -b feat && git commit -m x && git checkout - && git push")
        self.git(self.repo, "switch", "-c", "feat")
        self.assert_asks("git switch - && git commit -m x", "git checkout @{-1} && git commit -m x")

    def test_ignores_a_branch_creation_that_will_fail(self):
        self.git(self.repo, "branch", "exists")
        self.assert_asks("git switch -c exists; git commit -m x")

    def test_recognizes_other_ways_to_leave_the_default_branch(self):
        self.assert_passes(
            "git branch f && git checkout f && git commit -m x", "git switch --create=f && git commit -m x",
            "git checkout -bf && git commit -m x", "git checkout --detach && git commit -m x",
            "git checkout --track origin/f && git commit -m x",
        )
        (self.repo / "file").touch()
        self.assert_asks("git checkout file && git commit -m x")

    def test_treats_a_new_subdirectory_as_part_of_its_repo(self):
        self.assert_asks("mkdir -p docs && cd docs && git commit -m x", "cd ../typo; git commit -m x")
        self.assert_asks("cd rep* && git commit -m x", "pushd repo; git push; popd", cwd=self.root)
        self.git(self.repo, "switch", "-c", "feat")
        self.assert_passes("mkdir -p docs && cd docs && git commit -m x && git push")

    def test_keeps_directory_changes_inside_a_nested_shell(self):
        self.assert_asks("bash -c 'cd /tmp && ls' && git commit -m x", "pushd /tmp; popd; git commit -m x")

    def test_uses_the_remote_the_branch_pushes_to(self):
        direct = self.make_repo("direct", "me/direct")
        self.git(direct, "remote", "add", "upstream", "https://github.com/other/direct.git")
        self.git(direct, "config", "branch.main.pushRemote", "upstream")
        self.assert_asks("git push", cwd=direct)

    def test_understands_common_repo_queries(self):
        self.assert_asks('git push origin "$(git branch --show-current)"', 'cd "$(git rev-parse --show-toplevel)" && git commit -m x')
        self.git(self.repo, "switch", "-c", "feat")
        self.assert_passes(
            'git push -u origin "$(git branch --show-current)"', "B=$(git rev-parse --abbrev-ref HEAD) && git push origin $B",
            'cd "$(git rev-parse --show-toplevel)" && git commit -m x && git push', f"export D={self.repo}; cd $D && git push",
        )

    def test_passes_commits_in_temporary_clones_and_worktrees(self):
        self.assert_passes(
            "D=$(mktemp -d); git worktree add $D/w -b w && cd $D/w && git commit -m x",
            "D=$(mktemp -d) && git clone -q . $D/r && cd $D/r && git commit -m x",
        )
        self.assert_asks("D=$(mktemp -d) && git clone -q . $D/r && cd $D/r && git push")

    def test_passes_commands_that_change_nothing(self):
        self.assert_passes("git push --dry-run", "git push -n origin main", "git commit --dry-run", "git push --help")
        self.assert_asks("git commit -n -m x")

    def test_asks_before_pushing_every_matching_branch(self):
        self.git(self.repo, "switch", "-c", "feat")
        self.assert_asks("git push origin :", "git push origin 'refs/heads/*'")

    def test_passes_monitors_without_a_command(self):
        self.assertEqual(self.run_hook(json.dumps({"tool_input": {"ws": {"url": "wss://x"}}, "cwd": "/"})), "pass")

    def test_stays_fast_on_large_input(self):
        text = "use git here; cout << foo\n" * 20000
        started = time.monotonic()
        self.assert_asks(f"cat > a <<'EOF'\n{text}EOF\ngit commit -m '{text}'")
        self.assert_passes(f"cat > a <<'EOF'\n{text}EOF")
        self.assertLess(time.monotonic() - started, 5)

    def test_passes_without_an_allowlist_only_off_the_default_branch(self):
        self.allowlist.unlink()
        self.assert_asks("git push")
        self.assert_passes("ls")


if __name__ == "__main__":
    unittest.main()
