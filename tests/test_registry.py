import argparse
import contextlib
import io
import sqlite3
import subprocess
from datetime import timedelta
from unittest import mock

import orchestrator
from tests.helpers import TemporaryDatabaseTestCase, database


def tmux_info(target="session:0.0", output_target=None, **overrides):
    values = {
        "pane_id": "%1",
        "window_id": "@1",
        "target": output_target or target,
        "window_target": (output_target or target).rsplit(".", 1)[0],
        "window_name": "developer",
        "command": "node",
        "dead": "0",
        "activity": str(int(orchestrator.now().timestamp())),
        "pid": "123",
        "pane_count": "1",
    }
    values.update(overrides)
    return values


class RegistryTestCase(TemporaryDatabaseTestCase):
    def register(self, output="baseline", **info_overrides):
        info = tmux_info(**info_overrides)
        args = argparse.Namespace(
            target="session:0", name="developer", role="developer",
            project="demo", kind="agent",
        )
        with mock.patch.object(orchestrator, "inspect_tmux_target", return_value=info), mock.patch.object(
            orchestrator, "capture_agent_output", return_value=output
        ):
            self.assertEqual(0, orchestrator.cmd_register_agent(args))
        with database() as conn:
            return conn.execute("SELECT * FROM agents").fetchone()

    def agent(self, agent_id):
        with database() as conn:
            return conn.execute("SELECT * FROM agents WHERE id = ?", (agent_id,)).fetchone()

    def create_task(self, agent_id=None, dependencies=None, title="Implement registry"):
        args = argparse.Namespace(
            title=title, spec="Persistent task state", accept="Tests pass",
            project="demo", agent=agent_id, depends_on=dependencies or [], send=False,
        )
        with mock.patch.object(orchestrator, "capture_agent_output", return_value="baseline"):
            rc = orchestrator.cmd_create_task(args)
        with database() as conn:
            row = conn.execute("SELECT * FROM tasks ORDER BY id DESC LIMIT 1").fetchone()
        return rc, row


class SchemaV2MigrationTests(TemporaryDatabaseTestCase):
    def test_version_one_database_gains_registry_without_losing_history(self):
        conn = sqlite3.connect(self.db_file)
        conn.executescript(
            """
            CREATE TABLE schedules (
              id INTEGER PRIMARY KEY AUTOINCREMENT, target TEXT NOT NULL, note TEXT NOT NULL,
              created_at TEXT NOT NULL, due_at TEXT NOT NULL, pid INTEGER,
              status TEXT NOT NULL DEFAULT 'pending', worker_token TEXT, claim_token TEXT,
              claimed_at TEXT, fire_attempts INTEGER NOT NULL DEFAULT 0, last_error TEXT
            );
            CREATE TABLE messages (
              id INTEGER PRIMARY KEY AUTOINCREMENT, target TEXT NOT NULL, body TEXT NOT NULL,
              sent_at TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 1, delivered INTEGER,
              delivery_id TEXT, status TEXT, error TEXT
            );
            CREATE TABLE heartbeats (target TEXT PRIMARY KEY, last_seen TEXT NOT NULL, source TEXT);
            PRAGMA user_version = 1;
            INSERT INTO schedules (target, note, created_at, due_at)
            VALUES ('old:0', 'retain schedule', '2026-01-01T00:00:00+00:00', '2026-01-01T01:00:00+00:00');
            INSERT INTO messages (target, body, sent_at, delivery_id, status)
            VALUES ('old:0', 'retain message', '2026-01-01T00:00:00+00:00', 'old-delivery', 'verified');
            """
        )
        conn.commit()
        conn.close()

        migrated = orchestrator.get_db()
        try:
            self.assertEqual(2, migrated.execute("PRAGMA user_version").fetchone()[0])
            schedule = migrated.execute("SELECT * FROM schedules").fetchone()
            message = migrated.execute("SELECT * FROM messages").fetchone()
            self.assertEqual("retain schedule", schedule["note"])
            self.assertEqual("retain message", message["body"])
            self.assertIsNone(schedule["agent_id"])
            self.assertIsNone(message["task_id"])
            self.assertEqual(0, migrated.execute("SELECT COUNT(*) FROM tasks").fetchone()[0])
        finally:
            migrated.close()


class StableAgentTests(RegistryTestCase):
    def test_schedule_and_delivery_follow_agent_id_after_rename(self):
        agent = self.register()
        renamed = tmux_info(target="session:0.0", output_target="renamed:7.0")
        with mock.patch.object(orchestrator, "inspect_tmux_target", return_value=renamed), mock.patch.object(
            orchestrator, "capture_agent_output", return_value="baseline"
        ), mock.patch.object(orchestrator, "spawn_sleeper", return_value=1234):
            rc = orchestrator.cmd_schedule(
                argparse.Namespace(minutes=5, note="review", target=agent["id"])
            )
        self.assertEqual(0, rc)
        with database() as conn:
            schedule = conn.execute("SELECT * FROM schedules").fetchone()
        self.assertEqual(agent["id"], schedule["agent_id"])
        self.assertEqual("renamed:7.0", schedule["target"])

        with database() as conn, mock.patch.object(
            orchestrator, "inspect_tmux_target", return_value=renamed
        ), mock.patch.object(
            orchestrator, "capture_agent_output", return_value="baseline"
        ), mock.patch.object(
            orchestrator, "tmux",
            side_effect=[
                subprocess.CompletedProcess([], 0, "", ""),
                subprocess.CompletedProcess([], 0, "", ""),
                subprocess.CompletedProcess([], 0, "assignment [orchestrator-delivery: delivery-1]", ""),
            ],
        ), mock.patch.object(orchestrator.time, "sleep"), mock.patch.object(
            orchestrator.uuid, "uuid4", return_value=mock.Mock(hex="delivery")
        ):
            result = orchestrator.send_message(conn, agent["id"], "assignment", max_attempts=1)
            self.assertTrue(result.verified, result.error)
            message = conn.execute("SELECT * FROM messages").fetchone()
        self.assertEqual("renamed:7.0", message["target"])
        self.assertEqual(agent["id"], message["agent_id"])
        self.assertIsNotNone(self.agent(agent["id"])["last_outbound_at"])

    def test_missing_agent_never_falls_back_to_a_similar_name(self):
        agent = self.register()
        with database() as conn, mock.patch.object(
            orchestrator, "inspect_tmux_target", return_value=None
        ), mock.patch.object(orchestrator, "target_exists") as exists:
            with self.assertRaisesRegex(ValueError, "unavailable"):
                orchestrator.registered_destination(conn, agent["id"])
            exists.assert_not_called()
        self.assertEqual("missing", self.agent(agent["id"])["process_status"])

    def test_window_fallback_refreshes_recreated_pane(self):
        agent = self.register()
        replacement = tmux_info(pane_id="%9", target="session:0.9")
        with database() as conn, mock.patch.object(
            orchestrator, "inspect_tmux_target", side_effect=[None, replacement]
        ), mock.patch.object(orchestrator, "capture_agent_output", return_value="baseline"):
            target, agent_id = orchestrator.registered_destination(conn, agent["id"])
        self.assertEqual("session:0.9", target)
        self.assertEqual(agent["id"], agent_id)
        self.assertEqual("%9", self.agent(agent["id"])["pane_id"])
    def test_missing_pane_in_multi_pane_window_is_not_guessed(self):
        agent = self.register()
        ambiguous = tmux_info(pane_id="%9", target="session:0.9", pane_count="2")
        with database() as conn, mock.patch.object(
            orchestrator, "inspect_tmux_target", side_effect=[None, ambiguous]
        ):
            with self.assertRaisesRegex(ValueError, "multiple panes"):
                orchestrator.registered_destination(conn, agent["id"])
        self.assertEqual("%1", self.agent(agent["id"])["pane_id"])


class TaskRegistryTests(RegistryTestCase):
    def test_ack_requires_a_new_standalone_line_and_is_applied_once(self):
        agent = self.register(output='Reply with "ACK task-1" on its own line')
        rc, task = self.create_task(agent["id"])
        self.assertEqual(0, rc)
        self.assertEqual("assigned", task["status"])
        assignment = orchestrator.task_assignment_text(task)
        self.assertNotIn("\n", assignment)
        self.assertEqual({}, orchestrator.ack_counts(assignment))

        with database() as conn, mock.patch.object(
            orchestrator, "inspect_tmux_target", return_value=tmux_info()
        ), mock.patch.object(
            orchestrator, "capture_agent_output",
            return_value='Reply with "ACK task-1" on its own line',
        ):
            info, acknowledged, _ = orchestrator.sync_agent(conn, agent)
            self.assertEqual([], acknowledged)
            self.assertEqual("assigned", conn.execute("SELECT status FROM tasks").fetchone()[0])

        ack_output = 'Reply with "ACK task-1" on its own line\nACK task-1\n'
        with database() as conn, mock.patch.object(
            orchestrator, "inspect_tmux_target", return_value=tmux_info()
        ), mock.patch.object(orchestrator, "capture_agent_output", return_value=ack_output):
            info, acknowledged, _ = orchestrator.sync_agent(conn, agent)
            self.assertEqual([task["id"]], acknowledged)
            acknowledged_at = conn.execute("SELECT ack_at FROM tasks").fetchone()[0]
            self.assertIsNotNone(acknowledged_at)
            current_agent = conn.execute(
                "SELECT * FROM agents WHERE id = ?", (agent["id"],)
            ).fetchone()
            info, acknowledged, _ = orchestrator.sync_agent(conn, current_agent)
            self.assertEqual([], acknowledged)
            self.assertEqual(acknowledged_at, conn.execute("SELECT ack_at FROM tasks").fetchone()[0])
        self.assertIsNotNone(self.agent(agent["id"])["last_ack_at"])
        self.assertIsNotNone(self.agent(agent["id"])["last_observed_output_at"])

    def test_reassignment_does_not_reuse_an_old_ack(self):
        agent = self.register()
        _rc, task = self.create_task(agent["id"])
        old_ack = f"ACK task-{task['id']}\n"
        with database() as conn, mock.patch.object(
            orchestrator, "inspect_tmux_target", return_value=tmux_info()
        ), mock.patch.object(orchestrator, "capture_agent_output", return_value=old_ack):
            orchestrator.sync_agent(conn, agent)
            conn.execute("UPDATE tasks SET status = 'failed' WHERE id = ?", (task["id"],))
        with mock.patch.object(orchestrator, "capture_agent_output", return_value=old_ack):
            self.assertEqual(0, orchestrator.cmd_assign_task(argparse.Namespace(
                id=task["id"], agent=agent["id"], handoff="Retry after failure", send=False,
            )))
        with database() as conn, mock.patch.object(
            orchestrator, "inspect_tmux_target", return_value=tmux_info()
        ), mock.patch.object(orchestrator, "capture_agent_output", return_value=old_ack):
            current = conn.execute("SELECT * FROM agents WHERE id = ?", (agent["id"],)).fetchone()
            _info, acknowledged, _ = orchestrator.sync_agent(conn, current)
            self.assertEqual([], acknowledged)
            self.assertEqual("assigned", conn.execute("SELECT status FROM tasks").fetchone()[0])
        with database() as conn, mock.patch.object(
            orchestrator, "inspect_tmux_target", return_value=tmux_info()
        ), mock.patch.object(
            orchestrator, "capture_agent_output", return_value=old_ack + old_ack
        ):
            current = conn.execute("SELECT * FROM agents WHERE id = ?", (agent["id"],)).fetchone()
            _info, acknowledged, _ = orchestrator.sync_agent(conn, current)
            self.assertEqual([task["id"]], acknowledged)

    def test_wrong_agent_cannot_ack_task(self):
        first = self.register()
        with database() as conn:
            conn.execute(
                """INSERT INTO agents (
                    id, pane_id, window_id, target, window_target, kind,
                    process_status, created_at, updated_at
                ) VALUES ('agent-other', '%2', '@2', 'other:0.0', 'other:0', 'agent',
                          'running', ?, ?)""",
                (orchestrator.iso(orchestrator.now()), orchestrator.iso(orchestrator.now())),
            )
        _rc, task = self.create_task(first["id"])
        with database() as conn:
            other = conn.execute("SELECT * FROM agents WHERE id = 'agent-other'").fetchone()
            with mock.patch.object(
                orchestrator, "inspect_tmux_target", return_value=tmux_info(pane_id="%2", window_id="@2")
            ), mock.patch.object(
                orchestrator, "capture_agent_output", return_value=f"ACK task-{task['id']}\n"
            ):
                _info, acknowledged, _ = orchestrator.sync_agent(conn, other)
        self.assertEqual([], acknowledged)
        with database() as conn:
            self.assertEqual("assigned", conn.execute("SELECT status FROM tasks").fetchone()[0])

    def test_dependencies_and_status_transitions_are_enforced(self):
        agent = self.register()
        rc, dependency = self.create_task(title="Prepare schema")
        self.assertEqual(0, rc)
        rc, dependent = self.create_task(dependencies=[str(dependency["id"])], title="Build UI")
        self.assertEqual(0, rc)

        with contextlib.redirect_stderr(io.StringIO()):
            rc = orchestrator.cmd_assign_task(
                argparse.Namespace(id=dependent["id"], agent=agent["id"], handoff="", send=False)
            )
        self.assertEqual(1, rc)

        with contextlib.redirect_stderr(io.StringIO()):
            rc = orchestrator.cmd_set_task_status(argparse.Namespace(
                id=dependency["id"], status="in-progress", note="", branch=None,
                worktree=None, handoff=None, result=None,
            ))
        self.assertEqual(1, rc)

        with database() as conn:
            conn.execute("UPDATE tasks SET status = 'review' WHERE id = ?", (dependency["id"],))
        self.assertEqual(0, orchestrator.cmd_set_task_status(argparse.Namespace(
            id=dependency["id"], status="done", note="complete", branch="feature/schema",
            worktree="/tmp/schema", handoff=None, result="Migrated",
        )))
        with mock.patch.object(orchestrator, "capture_agent_output", return_value="baseline"):
            self.assertEqual(0, orchestrator.cmd_assign_task(argparse.Namespace(
                id=dependent["id"], agent=agent["id"], handoff="", send=False,
            )))
        with database() as conn:
            self.assertEqual("assigned", conn.execute(
                "SELECT status FROM tasks WHERE id = ?", (dependent["id"],)
            ).fetchone()[0])
            self.assertEqual("feature/schema", conn.execute(
                "SELECT branch FROM tasks WHERE id = ?", (dependency["id"],)
            ).fetchone()[0])

    def test_reassignment_requires_handoff_and_preserves_event_history(self):
        first = self.register()
        with database() as conn:
            conn.execute(
                """INSERT INTO agents (
                    id, pane_id, window_id, target, window_target, kind,
                    process_status, created_at, updated_at
                ) VALUES ('agent-other', '%2', '@2', 'other:0.0', 'other:0', 'agent',
                          'running', ?, ?)""",
                (orchestrator.iso(orchestrator.now()), orchestrator.iso(orchestrator.now())),
            )
        _rc, task = self.create_task(first["id"])
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(1, orchestrator.cmd_assign_task(argparse.Namespace(
                id=task["id"], agent="agent-other", handoff="", send=False,
            )))
        with mock.patch.object(orchestrator, "capture_agent_output", return_value=""):
            self.assertEqual(0, orchestrator.cmd_assign_task(argparse.Namespace(
                id=task["id"], agent="agent-other", handoff="Schema complete; tests remain", send=False,
            )))
        with database() as conn:
            row = conn.execute("SELECT * FROM tasks").fetchone()
            events = conn.execute("SELECT event_type FROM task_events ORDER BY id").fetchall()
        self.assertEqual("agent-other", row["agent_id"])
        self.assertEqual("Schema complete; tests remain", row["handoff_summary"])
        self.assertIn("Handoff: Schema complete; tests remain.", orchestrator.task_assignment_text(row))
        self.assertEqual(["created", "assigned", "reassigned"], [event[0] for event in events])


class RegisteredHealthTests(RegistryTestCase):
    def health(self, agent, output, activity=None):
        info = tmux_info(activity=str(int((activity or orchestrator.now()).timestamp())))
        row = orchestrator.FIELD_SEPARATOR.join((
            agent["target"], "developer", "node", "0", info["activity"],
        ))
        with mock.patch.object(orchestrator, "inspect_tmux_target", return_value=info), mock.patch.object(
            orchestrator, "capture_agent_output", return_value=output
        ), mock.patch.object(
            orchestrator, "tmux", return_value=subprocess.CompletedProcess([], 0, row + "\n", "")
        ):
            output_buffer = io.StringIO()
            with contextlib.redirect_stdout(output_buffer):
                rc = orchestrator.cmd_health(None)
        return rc, output_buffer.getvalue()

    def test_delivery_echo_is_rebaselined_not_counted_as_agent_output(self):
        agent = self.register(output="before")
        old_output = orchestrator.iso(orchestrator.now() - timedelta(hours=2))
        with database() as conn:
            conn.execute(
                "UPDATE agents SET last_observed_output_at = ? WHERE id = ?",
                (old_output, agent["id"]),
            )
        echo = "before\nscheduled check [orchestrator-delivery: delivery-1]\n"
        with database() as conn, mock.patch.object(
            orchestrator, "inspect_tmux_target", return_value=tmux_info()
        ), mock.patch.object(
            orchestrator, "capture_agent_output", return_value="before"
        ), mock.patch.object(
            orchestrator, "verify_delivery", return_value=(True, "", echo)
        ), mock.patch.object(orchestrator.time, "sleep"), mock.patch.object(
            orchestrator.uuid, "uuid4", return_value=mock.Mock(hex="delivery")
        ):
            def send_without_lock(*args):
                self.assertFalse(conn.in_transaction, f"write lock held during {args}")
                return subprocess.CompletedProcess([], 0, "", "")

            with mock.patch.object(orchestrator, "tmux", side_effect=send_without_lock):
                result = orchestrator.send_message(conn, agent["id"], "scheduled check")
            self.assertTrue(result.verified)
            current = conn.execute("SELECT * FROM agents WHERE id = ?", (agent["id"],)).fetchone()
            self.assertEqual(
                orchestrator.agent_output_fingerprint(conn, agent["id"], echo),
                current["output_hash"],
            )
            self.assertEqual(old_output, current["last_observed_output_at"])

        rc, report = self.health(self.agent(agent["id"]), echo)
        self.assertEqual(1, rc)
        self.assertIn("no observed output or ACK", report)
        rc, report = self.health(self.agent(agent["id"]), echo + "actual agent response\n")
        self.assertEqual(0, rc, report)

    def test_agent_response_inside_verification_capture_is_observed(self):
        agent = self.register(output="before")
        old_output = orchestrator.iso(orchestrator.now() - timedelta(hours=2))
        with database() as conn:
            conn.execute(
                "UPDATE agents SET last_observed_output_at = ? WHERE id = ?",
                (old_output, agent["id"]),
            )
        response = (
            "before\nscheduled check [orchestrator-delivery: delivery-1]\n"
            "actual agent response\n"
        )
        with database() as conn, mock.patch.object(
            orchestrator, "inspect_tmux_target", return_value=tmux_info()
        ), mock.patch.object(
            orchestrator, "capture_agent_output", return_value="before"
        ), mock.patch.object(
            orchestrator, "verify_delivery", return_value=(True, "", response)
        ), mock.patch.object(
            orchestrator, "tmux", return_value=subprocess.CompletedProcess([], 0, "", "")
        ), mock.patch.object(orchestrator.time, "sleep"), mock.patch.object(
            orchestrator.uuid, "uuid4", return_value=mock.Mock(hex="delivery")
        ):
            self.assertTrue(orchestrator.send_message(conn, agent["id"], "scheduled check").verified)
            current = conn.execute(
                "SELECT last_observed_output_at FROM agents WHERE id = ?", (agent["id"],)
            ).fetchone()
            self.assertNotEqual(old_output, current[0])
        rc, report = self.health(self.agent(agent["id"]), response)
        self.assertEqual(0, rc, report)

    def test_failed_verification_echo_is_ignored_on_next_sync(self):
        agent = self.register(output="before")
        old_output = orchestrator.iso(orchestrator.now() - timedelta(hours=2))
        with database() as conn:
            conn.execute(
                "UPDATE agents SET last_observed_output_at = ? WHERE id = ?",
                (old_output, agent["id"]),
            )
        with database() as conn, mock.patch.object(
            orchestrator, "inspect_tmux_target", return_value=tmux_info()
        ), mock.patch.object(
            orchestrator, "capture_agent_output", return_value="before"
        ), mock.patch.object(
            orchestrator, "verify_delivery", return_value=(False, "capture failed", None)
        ), mock.patch.object(
            orchestrator, "tmux", return_value=subprocess.CompletedProcess([], 0, "", "")
        ), mock.patch.object(orchestrator.time, "sleep"), mock.patch.object(
            orchestrator.uuid, "uuid4", return_value=mock.Mock(hex="delivery")
        ):
            result = orchestrator.send_message(conn, agent["id"], "scheduled check")
            self.assertEqual("unverified", result.status)
        echo = "before\nscheduled check [orchestrator-delivery: delivery-1]\n"
        rc, report = self.health(self.agent(agent["id"]), echo)
        self.assertEqual(1, rc)
        self.assertIn("no observed output or ACK", report)
        self.assertEqual(old_output, self.agent(agent["id"])["last_observed_output_at"])

    def test_missing_stable_agent_is_not_matched_by_reused_textual_target(self):
        agent = self.register()
        with database() as conn:
            conn.execute(
                "UPDATE agents SET last_observed_output_at = ? WHERE id = ?",
                (orchestrator.iso(orchestrator.now()), agent["id"]),
            )
        row = orchestrator.FIELD_SEPARATOR.join((
            agent["target"], "replacement", "node", "0",
            str(int(orchestrator.now().timestamp())),
        ))
        with mock.patch.object(orchestrator, "inspect_tmux_target", return_value=None), mock.patch.object(
            orchestrator, "tmux", return_value=subprocess.CompletedProcess([], 0, row + "\n", "")
        ):
            report = io.StringIO()
            with contextlib.redirect_stdout(report):
                rc = orchestrator.cmd_health(None)
        self.assertEqual(1, rc)
        self.assertIn(f"{agent['id']} target={agent['target']} MISSING", report.getvalue())

    def test_recent_outbound_does_not_hide_stale_agent(self):
        agent = self.register(output="unchanged")
        with database() as conn:
            conn.execute(
                "UPDATE agents SET last_outbound_at = ?, last_observed_output_at = ? WHERE id = ?",
                (
                    orchestrator.iso(orchestrator.now()),
                    orchestrator.iso(orchestrator.now() - timedelta(hours=2)),
                    agent["id"],
                ),
            )
        rc, report = self.health(self.agent(agent["id"]), "unchanged")
        self.assertEqual(1, rc)
        self.assertIn("no observed output or ACK", report)

    def test_new_output_is_liveness_evidence(self):
        agent = self.register(output="before")
        rc, report = self.health(agent, "after")
        self.assertEqual(0, rc, report)
        self.assertIsNotNone(self.agent(agent["id"])["last_observed_output_at"])

    def test_quiet_service_is_not_marked_stale(self):
        agent = self.register()
        with database() as conn:
            conn.execute("UPDATE agents SET kind = 'service' WHERE id = ?", (agent["id"],))
        rc, report = self.health(self.agent(agent["id"]), "unchanged", orchestrator.now() - timedelta(hours=3))
        self.assertEqual(0, rc, report)
