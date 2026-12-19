"""Exercise the stable helper runner without touching systemd or a live dashboard."""
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import run_dashboard_deploy as runner

fetch_real_candidate = runner.source_candidate


class HelperRunnerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.state = self.root / "state"
        self.state.mkdir()
        self.live = self.root / "deploy_dashboard.py"
        self.old = Path(__file__).with_name(self.live.name).read_bytes()
        self.new = self.old + b"\n# reviewed helper update\n"
        self.live.write_bytes(self.old)
        self.rev = "a" * 40
        self.seen = []
        self.exit_code = 0
        self.fetch = patch.object(runner, "source_candidate", side_effect=lambda _: (self.rev, self.new))
        patcher = self.fetch
        self.fetch = patcher.start()
        self.addCleanup(patcher.stop)
        run_patch = patch.object(runner, "run_helper", side_effect=self.run_helper)
        run_patch.start()
        self.addCleanup(run_patch.stop)

    def run_helper(self, path):
        self.seen.append(path.read_bytes())
        return self.exit_code

    def test_stages_exact_bytes_and_runs_only_on_next_tick(self):
        self.assertEqual(runner.cycle(self.root, self.state), 0)
        self.assertEqual(self.live.read_bytes(), self.old)
        self.assertEqual(self.seen, [self.old])
        self.assertEqual((self.root / ".deploy-helper-staged").read_bytes(), self.new)
        self.assertEqual(runner.cycle(self.root, self.state), 0)
        self.assertEqual(self.live.read_bytes(), self.new)
        self.assertEqual(self.seen, [self.old, self.new])
        self.assertEqual((self.root / ".deploy-helper-previous").read_bytes(), self.old)
        self.assertFalse((self.root / ".deploy-helper-update.json").exists())

    def test_unchanged_helper_is_not_staged(self):
        self.new = self.old
        self.assertEqual(runner.cycle(self.root, self.state), 0)
        self.assertEqual(self.seen, [self.old])
        self.assertFalse((self.root / ".deploy-helper-staged").exists())

    def test_bad_first_run_rolls_back_and_quarantines_bytes_not_head(self):
        self.assertEqual(runner.cycle(self.root, self.state), 0)
        self.exit_code = 1
        self.assertEqual(runner.cycle(self.root, self.state), 1)
        self.assertEqual(self.seen, [self.old, self.new])
        self.assertEqual(self.live.read_bytes(), self.old)
        self.rev = "b" * 40
        self.exit_code = 0
        self.assertEqual(runner.cycle(self.root, self.state), 0)
        self.assertEqual(self.seen, [self.old, self.new, self.old])
        self.assertFalse((self.root / ".deploy-helper-staged").exists())

    def test_interrupted_promotion_recovers_without_starting_a_helper(self):
        self.assertEqual(runner.cycle(self.root, self.state), 0)
        with patch.object(runner, "run_helper", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                runner.cycle(self.root, self.state)
        self.assertEqual(self.live.read_bytes(), self.new)
        self.assertEqual(runner.cycle(self.root, self.state), 1)
        self.assertEqual(self.live.read_bytes(), self.old)
        self.assertEqual(self.seen, [self.old])

    def test_incompatible_or_invalid_helper_does_not_get_executed(self):
        examples = (self.old.replace(b'DEPLOY_GATE_VERSION = "1"', b'DEPLOY_GATE_VERSION = "9"'),
                    self.old + b"\nif !!:\n")
        for content in examples:
            with self.subTest(content=content[-30:]):
                self.new = content
                self.assertEqual(runner.cycle(self.root, self.state), 1)
                self.assertEqual(self.live.read_bytes(), self.old)
        self.assertEqual(self.seen, [self.old, self.old])

    def test_changed_or_tampered_stage_never_runs(self):
        self.assertEqual(runner.cycle(self.root, self.state), 0)
        (self.root / ".deploy-helper-staged").write_bytes(self.new + b"# tampered\n")
        self.assertEqual(runner.cycle(self.root, self.state), 0)
        self.assertEqual(self.live.read_bytes(), self.old)
        self.assertEqual(self.seen, [self.old, self.old])

    def test_network_error_during_confirmation_leaves_old_helper_running(self):
        self.assertEqual(runner.cycle(self.root, self.state), 0)
        self.fetch.side_effect = subprocess.TimeoutExpired("git", 1)
        self.assertEqual(runner.cycle(self.root, self.state), 0)
        self.assertEqual(self.seen, [self.old, self.old])

    def test_fetch_checks_object_type_size_and_exact_bytes(self):
        obj = "5" * 40
        values = [b"", (self.rev + "\n").encode(), obj.encode(), b"blob\n",
                  str(len(self.new)).encode(), self.new, b"wrong\n"]
        cache = self.state / "helper-source.git"
        cache.mkdir()
        (cache / "HEAD").touch()
        with patch.object(runner, "git", side_effect=values) as git:
            with self.assertRaisesRegex(runner.UpdateError, "did not match"):
                fetch_real_candidate(self.state)
        self.assertIn(runner.REPOSITORY, git.call_args_list[0].args)
        self.assertIn(f"{self.rev}:{runner.SOURCE}", git.call_args_list[2].args)
        with patch.object(runner, "git", side_effect=[*values[:-1], obj.encode()]):
            self.assertEqual(fetch_real_candidate(self.state), (self.rev, self.new))


if __name__ == "__main__":
    unittest.main()
