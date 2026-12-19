import tempfile
import unittest
from pathlib import Path

import quota_router as router


class QuotaRouterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.queue = self.root / "queue"
        self.project = self.root / "project"
        self.log = self.project / "routing.log"
        self.state_path = self.project / "engines.json"
        self.state = router.seed_state()

    def tearDown(self):
        self.temp.cleanup()

    def make_runner(self, engine):
        runner = self.queue / ("run-{}-runner.py".format(engine))
        runner.parent.mkdir(parents=True, exist_ok=True)
        runner.write_text("# runner marker\n", encoding="utf-8")
        return runner

    def test_failover_selects_next_free_engine_after_first_is_zero(self):
        self.make_runner("fcc")
        self.state["engines"][0]["quota_state"] = "zero"
        self.state["engines"][1]["working_dir"] = str(self.root / "fcc-work")
        spec = self.project / "spec.md"
        spec.parent.mkdir(parents=True)
        spec.write_text("Build a safe local tool.\n", encoding="utf-8")

        result = router.route_task(
            self.state, spec, "build", self.root / "artifact.txt",
            queue_root=self.queue, project_root=self.project, log_path=self.log,
            state_path=self.state_path,
        )

        self.assertEqual(result["engine"], "fcc")
        self.assertEqual(result["status"], "queued")
        self.assertTrue(Path(result["task_file"]).is_file())
        task_content = Path(result["task_file"]).read_text(encoding="utf-8")
        # Assert correct queue format
        self.assertRegex(Path(result["task_file"]).name, r"^\d{8}-\d{4}-.*\.md$")
        self.assertTrue(task_content.startswith("# Task:"))
        self.assertIn("---", task_content)
        self.assertIn("code_only: true", task_content)
        self.assertIn("engine: fcc", task_content)
        self.assertIn("ROUTE", self.log.read_text(encoding="utf-8"))

    def test_done_without_artifact_is_recorded_as_falsedone(self):
        passed, result = router.record_verification(
            self.state, self.root / "missing-output.txt", "copilot", self.log,
            state_path=self.state_path,
        )

        self.assertFalse(passed)
        self.assertEqual(result["result"], "falsedone")
        self.assertEqual(self.state["last_verification"]["result"], "falsedone")
        self.assertEqual(self.state["engines"][0]["last_run_result"], "falsedone")
        self.assertIn("falsedone", self.log.read_text(encoding="utf-8"))

    def test_falsedone_automatically_queues_next_free_engine(self):
        self.make_runner("copilot")
        self.make_runner("fcc")
        self.state["engines"][0]["working_dir"] = str(self.root / "copilot-work")
        self.state["engines"][1]["working_dir"] = str(self.root / "fcc-work")
        spec = self.project / "spec.md"
        spec.parent.mkdir(parents=True)
        spec.write_text("Produce a local artifact.\n", encoding="utf-8")
        expected = self.root / "expected.txt"
        first = router.route_task(
            self.state, spec, "build", expected, queue_root=self.queue,
            project_root=self.project, log_path=self.log, state_path=self.state_path,
        )

        passed, result = router.record_verification(
            self.state, expected, first["engine"], self.log,
            state_path=self.state_path, queue_root=self.queue,
            project_root=self.project,
        )

        self.assertFalse(passed)
        self.assertEqual(result["result"], "falsedone")
        self.assertEqual(result["failover"]["engine"], "fcc")
        self.assertIn("FAILOVER", self.log.read_text(encoding="utf-8"))

    def test_all_engines_zero_waits_with_recheck_time(self):
        for engine in self.state["engines"]:
            engine["quota_state"] = "zero"
        spec = self.root / "spec.md"
        spec.write_text("Task.\n", encoding="utf-8")
        result = router.route_task(
            self.state, spec, "simple", self.root / "out.txt",
            queue_root=self.queue, project_root=self.project, log_path=self.log,
            state_path=self.state_path,
        )
        self.assertEqual(result["status"], "waiting")
        self.assertTrue(result["recheck_at"])
        self.assertIn("WAIT", self.log.read_text(encoding="utf-8"))

    def test_spec_is_copied_into_engine_working_directory(self):
        self.make_runner("copilot")
        workdir = self.root / "copilot-work"
        self.state["engines"][0]["working_dir"] = str(workdir)
        spec = self.root / "outside" / "request.md"
        spec.parent.mkdir()
        spec.write_text("External specification contents.\n", encoding="utf-8")

        result = router.route_task(
            self.state, spec, "research", self.root / "answer.txt",
            dry_run=True, queue_root=self.queue, project_root=self.project,
            log_path=self.log, state_path=self.state_path,
        )

        copied = Path(result["spec_copy"])
        self.assertEqual(copied.parent, workdir)
        self.assertEqual(copied.read_text(encoding="utf-8"), spec.read_text(encoding="utf-8"))
        task_text = Path(result["task_file"]).read_text(encoding="utf-8")
        self.assertIn("code_only: true", task_text)
        self.assertIn("decomp: complete", task_text)
        self.assertIn("research_ref: {}".format(copied), task_text)
        # Assert correct queue format
        self.assertRegex(Path(result["task_file"]).name, r"^\d{8}-\d{4}-.*\.md$")
        self.assertTrue(task_text.startswith("# Task:"))
        self.assertIn("---", task_text)

    def test_health_records_result_for_each_registered_engine(self):
        self.make_runner("fcc")
        done = self.queue / "done"
        task_folder = done / "20261212-1200-test-task"
        task_folder.mkdir(parents=True)
        (task_folder / "20261212-1200-test-task.md").write_text(
            "# Task: Test task\nengine: fcc\ncode_only: true\n---\nbody\n", encoding="utf-8"
        )
        (task_folder / "summary.txt").write_text(
            "DONE 20261212-1200-test-task Test task\n", encoding="utf-8"
        )

        results = router.health_check(
            self.state, queue_root=self.queue, log_path=self.log,
            state_path=self.state_path,
        )

        self.assertEqual(len(results), len(self.state["engines"]))
        self.assertIn("fcc: result=live", results[1])
        self.assertTrue(self.state_path.is_file())
        self.assertEqual(
            self.state["engines"][1]["last_health_result"]["evidence"]["done"], 1
        )
        self.assertEqual(self.log.read_text(encoding="utf-8").count("HEALTH"), 5)

    def test_verify_requires_nonempty_artifact(self):
        output = self.root / "empty.txt"
        output.write_text("", encoding="utf-8")
        passed, result = router.record_verification(
            self.state, output, log_path=self.log, state_path=self.state_path,
            queue_root=self.queue, project_root=self.project,
        )
        self.assertFalse(passed)
        self.assertEqual(result["result"], "falsedone")

        output.write_text("artifact\n", encoding="utf-8")
        passed, result = router.record_verification(
            self.state, output, log_path=self.log, state_path=self.state_path,
            queue_root=self.queue, project_root=self.project,
        )
        self.assertTrue(passed)
        self.assertEqual(result["result"], "verified")

    def test_queue_counts_include_inbox_and_running_task_folders(self):
        inbox = self.queue / "inbox"
        running = self.queue / "running"
        inbox.mkdir(parents=True)
        running.mkdir()
        (inbox / "task-one.task").write_text("task", encoding="utf-8")
        (running / "task-two").mkdir()

        counts = router._queue_counts(self.queue)

        self.assertEqual(counts["inbox"], 1)
        self.assertEqual(counts["running"], 1)
        self.assertEqual(counts["done"], 0)
        self.assertEqual(counts["failed"], 0)

    def test_status_page_shows_quota_usage_and_unknown_values_honestly(self):
        self.state["engines"][0]["used_today"] = 17
        self.state["engines"][0]["remaining_today"] = 23
        self.state["last_verification"] = {
            "timestamp": "2026-12-13T00:00:00+02:00",
            "result": "verified",
            "expected_artifact": "private-path-not-for-display.txt",
        }
        inbox = self.queue / "inbox"
        inbox.mkdir(parents=True)
        (inbox / "task.task").write_text("task", encoding="utf-8")
        page_path = self.project / "status.html"

        router.generate_page(
            self.state, page_path, queue_root=self.queue, log_path=self.log
        )
        page = page_path.read_text(encoding="utf-8")

        self.assertIn('<html lang="he" dir="rtl"', page)
        self.assertIn("בשימוש היום", page)
        self.assertIn("נותרו היום", page)
        self.assertIn(">17<", page)
        self.assertIn(">23<", page)
        self.assertIn("לא ידוע (לא מתועד)", page)
        self.assertIn("לא ידוע (לא דווח)", page)
        self.assertIn("Quota Router", page)
        self.assertIn("2026-12-13T00:00:00+02:00", page)
        self.assertNotIn("private-path-not-for-display.txt", page)
        self.assertIn("בתיבת נכנסות: 1", page)
        self.assertIn("localStorage.setItem('quota-router-theme'", page)
        self.assertIn('href="quota-router-hackathon.md"', page)
        self.assertIn('href="README.md"', page)

    def test_status_page_shows_unknown_queue_counts_when_queue_is_missing(self):
        page_path = self.project / "status.html"
        router.generate_page(
            self.state,
            page_path,
            queue_root=self.root / "missing-queue",
            log_path=self.log,
        )
        page = page_path.read_text(encoding="utf-8")

        self.assertIn("בתיבת נכנסות: לא ידוע", page)
        self.assertIn("בריצה: לא ידוע", page)


if __name__ == "__main__":
    unittest.main()
