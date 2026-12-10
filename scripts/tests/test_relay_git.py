import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import relay_git as rg  # noqa: E402
from test_relay_worktree import RepositoryTest  # noqa: E402


class BranchTests(RepositoryTest):
    def add_remote_branch(self, name):
        self.git("update-ref", f"refs/remotes/{name}", "main")

    def test_a_local_branch_has_its_full_name(self):
        self.git("branch", "theirs", "main")

        self.assertEqual(rg.branch_ref(self.root, "theirs"), "refs/heads/theirs")

    def test_a_remote_branch_is_found_by_its_name_with_the_remote(self):
        self.add_remote_branch("origin/theirs")

        self.assertEqual(rg.branch_ref(self.root, "origin/theirs"), "refs/remotes/origin/theirs")

    def test_a_revision_and_a_tag_are_not_branches(self):
        self.git("tag", "v1", "main")

        for name in ("main~0", "v1", "missing"):
            with self.subTest(name=name):
                self.assertIsNone(rg.branch_ref(self.root, name))

    def test_a_branch_has_no_problem(self):
        self.assertIsNone(rg.branch_problem(self.root, "main"))

    def test_a_branch_that_is_only_on_remotes_names_them(self):
        self.add_remote_branch("origin/sam/fix")
        self.add_remote_branch("fork/sam/fix")
        self.add_remote_branch("origin/other/sam/fix")

        self.assertEqual(
            rg.branch_problem(self.root, "sam/fix"),
            "the branch sam/fix does not exist in the repository."
            " These remote branches have that name: fork/sam/fix, origin/sam/fix",
        )

    def test_a_branch_that_is_nowhere(self):
        self.assertEqual(
            rg.branch_problem(self.root, "missing"), "the branch missing does not exist in the repository"
        )


class OutsideRepositoryTests(unittest.TestCase):
    def test_a_folder_without_git_is_an_error(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(rg.GitError, "cannot list the remote branches"):
                rg.branch_problem(Path(folder), "main")


if __name__ == "__main__":
    unittest.main()
