import os
import shutil
import subprocess
import tempfile
import unittest

REPO = os.path.dirname(os.path.abspath(__file__))


class TestRunFromAnywhere(unittest.TestCase):
    """Run the real scripts from a folder that isn't the project folder."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = os.path.realpath(temp.name)
        self.install, self.bin, self.elsewhere, self.docs = (
            self.make_dir(name) for name in ("palindex", "bin", "elsewhere", "docs")
        )

        for script in ("find.py", "index.py"):
            shutil.copy(os.path.join(REPO, script), self.install)
        os.symlink(os.path.join(self.install, "find.py"), os.path.join(self.bin, "palindex"))
        os.symlink(os.path.join(self.install, "index.py"), os.path.join(self.bin, "palindex-index"))

        with open(os.path.join(self.docs, "draft.md"), "w"):
            pass

    def make_dir(self, name):
        path = os.path.join(self.root, name)
        os.mkdir(path)
        return path

    def write_list(self, text):
        with open(os.path.join(self.install, "list.idx"), "w") as handle:
            handle.write(text)

    def run_script(self, *command):
        result = subprocess.run(
            command, cwd=self.elsewhere, capture_output=True, text=True, timeout=30
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def check_search(self, index_command, find_command):
        self.run_script(index_command)
        self.assertEqual(os.listdir(self.elsewhere), [])
        expected = os.path.join(self.docs, "draft.md") + "\n"
        for pattern in ("*.md", "draft.md"):
            self.assertEqual(self.run_script(find_command, "--small", pattern), expected)
        self.assertIn("1 total indexed files", self.run_script(find_command, "--info"))

    def test_symlinks(self):
        self.write_list(self.docs + "\n")
        self.check_search(
            os.path.join(self.bin, "palindex-index"), os.path.join(self.bin, "palindex")
        )

    def test_scripts_called_directly(self):
        self.write_list(self.docs + "\n")
        self.check_search(
            os.path.join(self.install, "index.py"), os.path.join(self.install, "find.py")
        )

    def test_relative_folders_and_blank_lines_in_list(self):
        self.write_list("../docs\n\n")
        self.check_search(
            os.path.join(self.bin, "palindex-index"), os.path.join(self.bin, "palindex")
        )


if __name__ == "__main__":
    unittest.main()
