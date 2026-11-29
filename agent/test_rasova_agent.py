# test_rasova_agent.py
"""
Tests for rasova_agent.py's Windows auto-start / crash-restart watchdog.

Standalone script, not a Django app, so this uses plain unittest. It runs
with the rest (`manage.py test` finds agent/test_*.py) or on its own:

    python -m unittest agent.test_rasova_agent

Background: the Android/Termux path has always had real crash recovery --
its boot script is a shell loop ("run the agent; if it dies, sleep 3s and
run it again, forever"), restarted by the Termux:Boot watchdog even if
Android kills the whole process. The Windows path only ever had a VBS
launcher that starts the agent ONCE at login with no restart on crash --
if the process died mid-shift (a printer driver hang, an unhandled
exception, a Windows update killing background processes), it stayed dead
until the next login or reboot. Since this is the exact process keeping
every printer in the restaurant reachable, that gap matters.

Fix: install_autostart() now writes a small watchdog .bat (the same
"run it, wait, run it again forever" shape as the Termux shell script) and
points the VBS launcher at the watchdog instead of at the agent directly.
"""
import os
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from agent import rasova_agent


class _TempDirsMixin:
    def setUp(self):
        self._tmp = tempfile.mkdtemp(prefix="rasova_agent_test_")
        self._startup_dir = os.path.join(self._tmp, "Startup")
        self._config_dir = os.path.join(self._tmp, "Rasova")
        os.makedirs(self._startup_dir, exist_ok=True)
        os.makedirs(self._config_dir, exist_ok=True)

        self._patches = [
            patch.object(rasova_agent, "_startup_dir", lambda: self._startup_dir),
            patch.object(rasova_agent, "CONFIG_DIR", self._config_dir),
            patch.object(rasova_agent, "IS_WINDOWS", True),
            patch.object(subprocess, "run", return_value=None),
        ]
        for p in self._patches:
            p.start()

    def tearDown(self):
        for p in self._patches:
            p.stop()
        shutil.rmtree(self._tmp, ignore_errors=True)


class InstallWritesCrashRestartWatchdogTest(_TempDirsMixin, unittest.TestCase):
    def test_install_writes_a_watchdog_bat_with_a_restart_loop(self):
        rasova_agent.install_autostart()

        watchdog_path = rasova_agent._watchdog_bat_path()
        self.assertTrue(os.path.exists(watchdog_path))

        with open(watchdog_path, encoding="utf-8") as f:
            contents = f.read()
        # Structurally a "run it, wait, run it again forever" loop - the
        # same shape as the Termux boot script's `while true; do ...; done`.
        self.assertIn(":loop", contents)
        self.assertIn("goto loop", contents)
        self.assertIn("timeout", contents)
        self.assertIn(os.path.abspath(rasova_agent.__file__), contents)

    def test_vbs_launcher_points_at_the_watchdog_not_the_agent_directly(self):
        # This is the actual regression: before the fix, the VBS ran the
        # agent directly with no restart-on-crash at all.
        rasova_agent.install_autostart()

        vbs_path = rasova_agent._vbs_path()
        self.assertTrue(os.path.exists(vbs_path))
        with open(vbs_path, encoding="utf-8") as f:
            vbs_contents = f.read()

        watchdog_path = rasova_agent._watchdog_bat_path()
        self.assertIn(watchdog_path, vbs_contents)
        self.assertNotIn(os.path.abspath(rasova_agent.__file__), vbs_contents)

    def _watchdog_for(self, *interpreters):
        """The watchdog written when the Python folder holds `interpreters`
        and the agent runs under python.exe from it (a Windows install,
        on any OS the tests run on)."""
        python_dir = os.path.join(self._tmp, "Python313")
        os.makedirs(python_dir)
        for name in interpreters:
            open(os.path.join(python_dir, name), "w").close()
        with patch.object(rasova_agent.sys, "executable", os.path.join(python_dir, "python.exe")):
            rasova_agent.install_autostart()
        with open(rasova_agent._watchdog_bat_path(), encoding="utf-8") as f:
            return python_dir, f.read()

    def test_watchdog_bat_launches_pythonw_when_available(self):
        # pythonw.exe runs with no console window. It's still a real
        # interpreter started in the foreground of the loop (not "start"),
        # so the loop notices when the agent dies.
        python_dir, contents = self._watchdog_for("python.exe", "pythonw.exe")
        self.assertIn(f'"{os.path.join(python_dir, "pythonw.exe")}" "', contents)

    def test_watchdog_bat_falls_back_to_python_without_pythonw(self):
        python_dir, contents = self._watchdog_for("python.exe")
        self.assertIn(f'"{os.path.join(python_dir, "python.exe")}" "', contents)
        self.assertNotIn("pythonw", contents)


class UninstallRemovesWatchdogTest(_TempDirsMixin, unittest.TestCase):
    def test_uninstall_removes_both_vbs_and_watchdog_bat(self):
        rasova_agent.install_autostart()
        self.assertTrue(os.path.exists(rasova_agent._vbs_path()))
        self.assertTrue(os.path.exists(rasova_agent._watchdog_bat_path()))

        rasova_agent.uninstall_autostart()

        self.assertFalse(os.path.exists(rasova_agent._vbs_path()))
        self.assertFalse(os.path.exists(rasova_agent._watchdog_bat_path()))

    def test_uninstall_on_clean_system_does_not_raise(self):
        # Nothing was ever installed - must be a clean no-op, not an error.
        try:
            rasova_agent.uninstall_autostart()
        except Exception as e:
            self.fail(f"uninstall_autostart() raised on a clean system: {e}")

    def test_uninstall_survives_process_kill_failure(self):
        # The best-effort "kill it right now" step must never make uninstall
        # look like it failed just because wmic isn't available/erroring.
        rasova_agent.install_autostart()
        with patch.object(subprocess, "run", side_effect=OSError("wmic not found")):
            try:
                rasova_agent.uninstall_autostart()
            except Exception as e:
                self.fail(f"uninstall_autostart() raised when process-kill failed: {e}")
        # The files must still have been removed despite the kill step failing.
        self.assertFalse(os.path.exists(rasova_agent._vbs_path()))


# -- 28 Nov 2026: the sign-in start collects the restaurant's print queue ------
#
# Before 1.3.0 the restaurant's address and key were only ever on the
# command line, and the Windows sign-in start ran the agent with no
# arguments: a counter PC set up with --install ran the local bridge only
# and never collected a queued bill or KOT. Now --server/--key/--install
# saves them, and a start with no arguments runs the queue and the bridge.

KEY = "3f2b8a1c-9d4e-4f6a-8b7c-1a2b3c4d5e6f"
NEW_KEY = "0b1c2d3e-4f5a-4b6c-8d7e-9f0a1b2c3d4e"
SERVER = "https://spice.rasova.net"


class SavedTargetTest(_TempDirsMixin, unittest.TestCase):
    def saved(self):
        return rasova_agent.queue_target(rasova_agent._load_config())

    def test_install_with_the_restaurant_saves_its_address_and_key(self):
        rasova_agent.install_autostart(target=(SERVER, KEY))
        self.assertEqual(self.saved(), (SERVER, KEY))

    def test_the_sign_in_start_runs_the_agent_with_no_arguments_so_it_reads_them(self):
        rasova_agent.install_autostart(target=(SERVER, KEY))
        with open(rasova_agent._watchdog_bat_path(), encoding="utf-8") as f:
            watchdog = f.read()
        self.assertIn('"' + os.path.abspath(rasova_agent.__file__) + '"\n', watchdog)
        self.assertNotIn(KEY, watchdog, "the key is in the config, not in a script in the Startup chain")

    def test_installing_again_with_a_new_key_replaces_the_old(self):
        rasova_agent.install_autostart(target=(SERVER, KEY))
        rasova_agent.install_autostart(target=(SERVER, NEW_KEY))
        self.assertEqual(self.saved(), (SERVER, NEW_KEY))

    def test_the_printers_already_remembered_are_kept(self):
        rasova_agent._save_config({"version": 1, "printers": {"spice": {"last_seen_ip": "192.168.1.60"}}})
        rasova_agent.install_autostart(target=(SERVER, KEY))
        self.assertEqual(rasova_agent._load_config()["printers"], {"spice": {"last_seen_ip": "192.168.1.60"}})

    def test_uninstall_forgets_the_key(self):
        rasova_agent.install_autostart(target=(SERVER, KEY))
        rasova_agent.uninstall_autostart()
        self.assertIsNone(self.saved())
        with open(rasova_agent._config_path(), encoding="utf-8") as f:
            self.assertNotIn(KEY, f.read())

    def test_only_an_address_and_a_key_that_look_right_are_used(self):
        self.assertEqual(rasova_agent.usable_target("https://spice.rasova.net/ ", " " + KEY),
                         ("https://spice.rasova.net", KEY))
        self.assertEqual(rasova_agent.usable_target("http://localhost:8000", KEY), ("http://localhost:8000", KEY))
        for server, key in [("https://spice.rasova.net/orders/", KEY), ("spice.rasova.net", KEY),
                            ("https://spice rasova.net", KEY), ('https://x" & del *', KEY),
                            (SERVER, "not-a-key"), (SERVER, KEY + "0"), (None, KEY), (SERVER, None)]:
            self.assertIsNone(rasova_agent.usable_target(server, key), (server, key))


class StartNowTest(_TempDirsMixin, unittest.TestCase):
    def test_setting_up_the_restaurant_stops_an_old_agent_and_starts_the_new_one(self):
        calls = []
        with patch.object(rasova_agent, "_stop_running_agents", lambda: calls.append("stop")), \
             patch.object(rasova_agent, "_start_now", lambda vbs: calls.append(("start", vbs)) or True):
            rasova_agent.install_autostart(target=(SERVER, KEY), start_now=True)
        self.assertEqual(calls, ["stop", ("start", rasova_agent._vbs_path())])

    def test_an_install_without_start_now_starts_nothing(self):
        with patch.object(rasova_agent, "_start_now", side_effect=AssertionError("started")):
            rasova_agent.install_autostart(target=(SERVER, KEY))

    def test_stopping_old_agents_never_stops_this_process(self):
        seen = []
        with patch.object(subprocess, "run", lambda args, **kw: seen.append(args)):
            rasova_agent._stop_running_agents()
        me = str(os.getpid())
        self.assertTrue(seen)
        self.assertTrue(all(me in " ".join(a) for a in seen), seen)
        self.assertIn("$PID", " ".join(seen[0]), "PowerShell leaves itself out")


class CommandLineTest(unittest.TestCase):
    def run_cli(self, *args):
        with patch.object(rasova_agent, "install_autostart") as install:
            code = rasova_agent.run(["rasova_agent.py", *args])
        return code, install

    def test_server_key_install_sets_up_the_restaurant_and_starts_it(self):
        code, install = self.run_cli("--server", SERVER + "/", "--key", KEY, "--install")
        self.assertEqual(code, 0)
        install.assert_called_once_with(target=(SERVER, KEY), start_now=True)

    def test_a_plain_install_is_the_local_bridge_only_as_before(self):
        code, install = self.run_cli("--install")
        self.assertEqual(code, 0)
        install.assert_called_once_with(target=None, start_now=False)

    def test_a_mistyped_key_installs_nothing(self):
        for args in (("--server", SERVER, "--key", "abc", "--install"), ("--server", SERVER, "--install"),
                     ("--server", "spice.rasova.net", "--key", KEY, "--install")):
            with self.subTest(args=args):
                code, install = self.run_cli(*args)
                self.assertEqual(code, 1)
                install.assert_not_called()


class PlanTest(unittest.TestCase):
    SAVED = {"version": 1, "printers": {}, "server": SERVER, "key": KEY}

    def test_the_sign_in_start_runs_the_queue_and_the_bridge(self):
        self.assertEqual(rasova_agent.plan(["a"], self.SAVED, True), {"queue": (SERVER, KEY), "bridge": True})

    def test_without_websockets_the_queue_still_runs(self):
        self.assertEqual(rasova_agent.plan(["a"], self.SAVED, False), {"queue": (SERVER, KEY), "bridge": False})

    def test_nothing_saved_is_the_bridge_only(self):
        self.assertEqual(rasova_agent.plan(["a"], {"printers": {}}, True), {"queue": None, "bridge": True})

    def test_server_and_key_on_the_command_line_is_the_queue_only(self):
        self.assertEqual(rasova_agent.plan(["a", "--server", SERVER, "--key", KEY], {}, True),
                         {"queue": (SERVER, KEY), "bridge": False})


class _FakeThread:
    started = joined = False
    last = None

    def __init__(self, target, name, daemon):
        self.target, self.daemon = target, daemon
        _FakeThread.last = self

    def start(self):
        _FakeThread.started = True

    def join(self):
        _FakeThread.joined = True


class RunBothTest(unittest.TestCase):
    def test_the_queue_runs_beside_the_bridge(self):
        bridge = []
        rasova_agent.run_both((SERVER, KEY), start_bridge=lambda: bridge.append("on"), thread_cls=_FakeThread)
        self.assertTrue(_FakeThread.started)
        self.assertTrue(_FakeThread.last.daemon)
        self.assertEqual(bridge, ["on"])

    def test_a_bridge_that_cannot_open_its_port_leaves_the_queue_running(self):
        _FakeThread.joined = False

        def taken():
            raise OSError(10048, "address already in use")

        with self.assertLogs("rasova.agent", level="ERROR"):
            rasova_agent.run_both((SERVER, KEY), start_bridge=taken, thread_cls=_FakeThread)
        self.assertTrue(_FakeThread.joined, "the main thread waits on the queue instead of exiting")


class QueuePollerTest(unittest.TestCase):
    JOB = {"id": 7, "network_host": "192.168.1.60", "network_port": 9100, "data_b64": "SGVsbG8="}

    def poller(self, answers, printer=None, saved_key=lambda: None):
        import urllib.error
        sent = []

        def fake_request(self_, url, body=None):
            sent.append((url, body, self_.key))
            answer = answers.pop(0) if answers else {}
            if answer == 403:
                raise urllib.error.HTTPError(url, 403, "Invalid key", {}, None)
            if isinstance(answer, Exception):
                raise answer
            return answer

        slept = []
        poller = rasova_agent.QueuePoller(SERVER, KEY, printer=printer or (lambda h, p, d: (True, "ok")),
                                          sleep=slept.append, saved_key=saved_key)
        patcher = patch.object(rasova_agent.QueuePoller, "_request", fake_request)
        patcher.start()
        self.addCleanup(patcher.stop)
        return poller, sent, slept

    def test_a_job_is_printed_and_reported_done(self):
        printed = []
        poller, sent, _ = self.poller([{"jobs": [self.JOB]}],
                                      printer=lambda h, p, d: printed.append((h, p, d)) or (True, "ok"))
        self.assertEqual(poller.once(), 1)
        self.assertEqual(printed, [("192.168.1.60", 9100, b"Hello")])
        self.assertEqual([s[0] for s in sent], [SERVER + "/orders/agent/jobs/", SERVER + "/orders/agent/done/7/"])

    def test_a_printer_that_fails_is_reported_with_its_reason(self):
        poller, sent, _ = self.poller([{"jobs": [self.JOB]}], printer=lambda h, p, d: (False, "Connection refused"))
        with self.assertLogs("rasova.agent", level="WARNING"):
            self.assertEqual(poller.once(), 0)
        self.assertEqual(sent[1][:2], (SERVER + "/orders/agent/failed/7/", {"error": "Connection refused"}))

    def test_a_job_with_nothing_to_print_is_reported_failed(self):
        poller, sent, _ = self.poller([{"jobs": [{"id": 8, "network_host": "", "data_b64": ""}]}])
        poller.once()
        self.assertEqual(sent[1][:2], (SERVER + "/orders/agent/failed/8/", {"error": "empty job payload"}))

    def test_a_refused_key_waits_then_takes_the_new_key_the_setup_saved(self):
        poller, sent, slept = self.poller([403, {"jobs": []}], saved_key=lambda: NEW_KEY)
        with self.assertLogs("rasova.agent", level="ERROR") as logs:
            poller.once()
        self.assertIn("Setup, Printers", logs.output[0])
        self.assertTrue(poller.refused)
        poller.wait()
        self.assertEqual(slept, [rasova_agent.QueuePoller.REFUSED_WAIT], "a minute, not a 2-second hammer")
        self.assertEqual(poller.key, NEW_KEY)
        poller.once()
        self.assertEqual(sent[-1][2], NEW_KEY)
        self.assertFalse(poller.refused)

    def test_a_refused_key_with_nothing_new_saved_keeps_waiting_quietly(self):
        poller, _, _ = self.poller([403, 403])
        with self.assertLogs("rasova.agent", level="ERROR") as logs:
            poller.once()
            poller.wait()
            poller.once()
        self.assertEqual(len(logs.output), 1, "said once, not every minute")
        self.assertEqual(poller.key, KEY)

    def test_the_network_failing_is_retried_at_the_usual_pace(self):
        poller, _, slept = self.poller([OSError("unreachable"), {"jobs": []}])
        with self.assertLogs("rasova.agent", level="WARNING"):
            self.assertEqual(poller.once(), 0)
        poller.wait()
        self.assertEqual(slept, [2.0])
        self.assertEqual(poller.once(), 0)
        self.assertEqual(poller.errors, 0)


if __name__ == "__main__":
    unittest.main()


class PollTargetTest(unittest.TestCase):
    """The agent's key goes in the X-Agent-Key header, never in a URL
    (the server no longer accepts it in the path, which logged it)."""

    KEY = "3f2b8a1c-9d4e-4f6a-8b7c-1a2b3c4d5e6f"

    def test_server_and_key(self):
        self.assertEqual(
            rasova_agent.poll_target(["agent", "--server", "https://rasova.net/", "--key", self.KEY]),
            ("https://rasova.net", self.KEY))

    def test_an_old_poll_url_still_works(self):
        old = f"https://rasova.net/orders/agent/{self.KEY}/"
        self.assertEqual(rasova_agent.poll_target(["agent", "--poll", old]), ("https://rasova.net", self.KEY))

    def test_nothing_usable(self):
        for argv in (["agent", "--poll"], ["agent", "--poll", "https://rasova.net/orders/agent/"],
                     ["agent", "--server", "https://rasova.net"]):
            self.assertIsNone(rasova_agent.poll_target(argv), argv)

    def test_every_request_carries_the_key_in_a_header_not_the_url(self):
        seen = []

        class _Response:
            def read(self):
                return b'{"jobs": []}'

        def fake_urlopen(request, timeout):
            seen.append(request)
            raise KeyboardInterrupt      # stop the loop after the first poll

        with patch("urllib.request.urlopen", fake_urlopen):
            with self.assertRaises(KeyboardInterrupt):
                rasova_agent.run_poll_mode("https://rasova.net", self.KEY, interval=0)
        [request] = seen
        self.assertEqual(request.full_url, "https://rasova.net/orders/agent/jobs/")
        self.assertEqual(request.get_header("X-agent-key"), self.KEY)
        self.assertNotIn(self.KEY, request.full_url)
