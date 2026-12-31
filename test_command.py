import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

REPO = os.path.dirname(os.path.abspath(__file__))

# Stands in for docker: reports the container state, and prints exec arguments.
FAKE_DOCKER = """#!/bin/sh
if [ "$1" = inspect ]; then echo "$FAKE_RUNNING"; exit; fi
for arg in "$@"; do echo "[$arg]"; done
"""


class TestPalindexCommand(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = temp.name
        docker = os.path.join(self.folder, "docker")
        with open(docker, "w") as handle:
            handle.write(FAKE_DOCKER)
        os.chmod(docker, 0o755)
        self.command = os.path.join(self.folder, "palindex")
        os.symlink(os.path.join(REPO, "palindex"), self.command)

    def run_command(self, *args, running="true", **env):
        return subprocess.run(
            [self.command, *args], capture_output=True, text=True, timeout=30, cwd=self.folder,
            env={**os.environ, "PATH": f"{self.folder}:{os.environ['PATH']}",
                 "FAKE_RUNNING": running, **env},
        )

    def test_arguments_reach_the_container_unchanged(self):
        result = self.run_command("--small", '*my "file" $HOME*')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines(), [
            "[exec]", "[palindex-api]", "[python]", "[find.py]", "[--cache]",
            "[--small]", '[*my "file" $HOME*]',
        ])

    def test_stopped_container_is_a_clear_error(self):
        result = self.run_command("*.md", running="")
        self.assertEqual(result.returncode, 1)
        self.assertIn("make up", result.stderr)

    def test_read_runs_find_on_this_computer(self):
        # Nothing listens on port 1, so reaching find.py gives its own error.
        result = self.run_command("--read", "a.md", PALINDEX_API_URL="http://127.0.0.1:1")
        self.assertEqual(result.returncode, 1)
        self.assertIn("Could not connect to API", result.stderr)

    def test_unquoted_pattern_is_a_clear_error(self):
        result = subprocess.run(
            [os.path.join(REPO, "find.py"), "a.md", "b.md"],
            capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn("quotes", result.stderr)


class TestPort(unittest.TestCase):
    """make, docker compose and find.py must agree on the port."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = temp.name
        for name in ("Makefile", "find.py", "engine.py", "contains_index.py"):
            shutil.copy(os.path.join(REPO, name), self.folder)

    def ports(self, env_file=None, **env):
        if env_file is not None:
            with open(os.path.join(self.folder, ".env"), "w") as handle:
                handle.write(env_file)
        clean = {k: v for k, v in os.environ.items() if not k.startswith("PALINDEX_")}
        make, find = (
            subprocess.run(
                command, cwd=self.folder, env={**clean, **env},
                capture_output=True, text=True, timeout=30, check=True,
            ).stdout
            for command in (
                ["make", "-n", "up"],
                [sys.executable, "-c", "import find; print(find.DEFAULT_API_URL)"],
            )
        )
        return re.search(r"127\.0\.0\.1:(\S*):8080", make)[1], find.strip().rpartition(":")[2]

    def test_default(self):
        self.assertEqual(self.ports(), ("8080", "8080"))

    def test_env_file(self):
        for text in (
            "PALINDEX_PORT=9000\n", 'PALINDEX_PORT="9000"', "# PALINDEX_PORT=1\nPALINDEX_PORT=9000 # mine\n",
        ):
            with self.subTest(text=text):
                self.assertEqual(self.ports(text), ("9000", "9000"))
        self.assertEqual(self.ports("PALINDEX_PORT=\n"), ("8080", "8080"))

    def test_environment_wins_over_the_env_file(self):
        self.assertEqual(self.ports("PALINDEX_PORT=9000\n", PALINDEX_PORT="9100"), ("9100", "9100"))


if __name__ == "__main__":
    unittest.main()
