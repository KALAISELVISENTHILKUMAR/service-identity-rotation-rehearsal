import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parent


def cli(path="schedule.json", *args):
    return subprocess.run([sys.executable, "rehearsal.py", str(path), *args], cwd=ROOT,
                          capture_output=True, text=True, timeout=5)


def with_changes(mutator, *args):
    data = json.loads((ROOT / "schedule.json").read_text())
    mutator(data)
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "changed.json"
        path.write_text(json.dumps(data))
        return cli(path, *args)


class RehearsalTests(unittest.TestCase):
    def test_planned_overlap_keeps_all_paths(self):
        result = cli("schedule.json", "--fail-on-gap")
        self.assertEqual(result.returncode, 0, result.stderr)
        planned = json.loads(result.stdout)["planned"]
        self.assertTrue(planned["all_clients_covered"])
        self.assertEqual(planned["gap_intervals"], [])
        self.assertEqual(planned["timeline"][0]["paths"][0]["path"],
                         ["web-client", "trust-bundle", "previous-anchor"])
        self.assertEqual(planned["timeline"][-1]["paths"][0]["identity"], "identity-new")

    def test_revocation_is_separate_impact(self):
        result = cli("schedule.json", "--include-emergency", "--fail-on-gap")
        self.assertEqual(result.returncode, 1, result.stderr)
        data = json.loads(result.stdout)
        self.assertTrue(data["planned"]["all_clients_covered"])
        emergency = data["emergency"]
        self.assertFalse(emergency["all_clients_covered"])
        gap = emergency["gap_intervals"][0]
        self.assertEqual(gap["from"], "2026-12-09T10:05:00+00:00")
        self.assertEqual(gap["until"], "2026-12-09T10:10:00+00:00")
        self.assertEqual(gap["affected"], [{"client": "web", "service": "checkout"},
                                          {"client": "worker", "service": "checkout"}])
        preview = emergency["timeline"][1]["rollback_preview"]
        self.assertFalse(preview["would_restore_all_paths"])
        self.assertEqual(preview["excluded_by_cutoff_or_revocation"], [["checkout", "identity-old"]])

    def test_early_planned_retirement_can_be_rolled_back_in_model(self):
        def changes(data):
            data["planned"][1]["at"] = "2026-12-09T10:05:00Z"
            data["planned"].reverse()
        result = with_changes(changes, "--fail-on-gap")
        self.assertEqual(result.returncode, 1, result.stderr)
        timeline = json.loads(result.stdout)["planned"]["timeline"]
        self.assertTrue(timeline[1]["rollback_preview"]["would_restore_all_paths"])

    def test_expired_old_identity_cannot_restore_gap(self):
        def changes(data):
            data["planned"] = []
        result = with_changes(changes, "--fail-on-gap")
        self.assertEqual(result.returncode, 1, result.stderr)
        timeline = json.loads(result.stdout)["planned"]["timeline"]
        self.assertFalse(timeline[1]["rollback_preview"]["would_restore_all_paths"])
        self.assertEqual(timeline[1]["changes"][0]["action"], "cutoff")

    def test_initial_client_missing_trust(self):
        result = with_changes(lambda data: data["graph"].update({"web-client":[]}), "--fail-on-gap")
        self.assertEqual(result.returncode, 1, result.stderr)
        first = json.loads(result.stdout)["planned"]["timeline"][0]
        self.assertEqual(first["gaps"], [{"client":"web","service":"checkout"}])
        self.assertNotIn("rollback_preview", first)

    def test_cycle_in_graph_terminates(self):
        result = with_changes(lambda data: data["graph"]["trust-bundle"].append("web-client"))
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_invalid_order(self):
        result = with_changes(lambda data: data["planned"].reverse())
        self.assertEqual(result.returncode, 2)
        self.assertIn("ordered", result.stderr)

    def test_rejects_unknown_graph_edge(self):
        result = with_changes(lambda data: data["graph"]["web-client"].append("missing"))
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertIn("unknown graph target", result.stderr)

    def test_cannot_activate_identity_at_cutoff(self):
        def changes(data):
            data["services"]["checkout"]["identities"]["identity-new"]["cutoff"] = data["planned"][0]["at"]
        result = with_changes(changes)
        self.assertEqual(result.returncode, 2)
        self.assertIn("cannot activate", result.stderr)


if __name__ == "__main__":
    unittest.main()
