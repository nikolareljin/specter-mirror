import importlib.util
from pathlib import Path
import signal
import subprocess
import unittest
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("appliance_login", ROOT / "scripts/appliance/login.py")
login = importlib.util.module_from_spec(spec)
spec.loader.exec_module(login)


class LoginTests(unittest.TestCase):
    def exercise(self, interrupt, background_error=None):
        manager = mock.Mock()
        manager.poll.return_value = None
        installer = mock.Mock()
        installer.poll.return_value = None
        runner = mock.Mock()
        runner.poll.return_value = 0
        handlers = {}

        def register(number, handler):
            handlers[number] = handler

        def sleep(_seconds):
            if interrupt:
                handlers[signal.SIGTERM](signal.SIGTERM, None)
            if interrupt is not None:
                manager.poll.return_value = 0
            installer.poll.return_value = 0

        with (mock.patch.object(login.Path, "read_text", return_value='{"user":"mirror"}'),
              mock.patch.object(login.Path, "is_file", return_value=True),
              mock.patch.object(login.os, "geteuid", return_value=1000),
              mock.patch.object(login.os.path, "ismount", return_value=True),
              mock.patch.object(login.pwd, "getpwuid", return_value=mock.Mock(pw_name="mirror")),
              mock.patch.object(login.signal, "signal", side_effect=register),
              mock.patch.object(login.time, "sleep", side_effect=sleep),
              mock.patch.object(login.shutil, 'which', return_value='/usr/bin/xsetroot'),
              mock.patch.object(login.subprocess, "run", side_effect=background_error) as run,
              mock.patch.object(login.subprocess, "Popen", side_effect=[manager, installer, runner]) as popen):
            login.main()
        self.assertEqual(popen.call_count, 3 if interrupt is None else 2)
        if login.shutil.which('xsetroot'):
            run.assert_called_once_with(['xsetroot', '-solid', '#10231b'], timeout=3, check=False)

    def test_shutdown_during_installer_does_not_launch_application(self):
        self.exercise(interrupt=True)

    def test_window_manager_exit_during_installer_does_not_launch_application(self):
        self.exercise(interrupt=False)

    def test_normal_installer_completion_starts_application(self):
        self.exercise(interrupt=None)

    def test_background_timeout_does_not_prevent_installer_or_kiosk_startup(self):
        self.exercise(interrupt=None, background_error=subprocess.TimeoutExpired('xsetroot', 3))


if __name__ == "__main__":
    unittest.main()
