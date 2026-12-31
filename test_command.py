import os
import subprocess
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


if __name__ == "__main__":
    unittest.main()
