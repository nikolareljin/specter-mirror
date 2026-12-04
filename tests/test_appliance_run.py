import importlib.util
import itertools
import json
import subprocess
from pathlib import Path
import tempfile
import unittest
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("appliance_run", ROOT / "scripts/appliance/run.py")
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)


class SessionTests(unittest.TestCase):
    def invoke(self, status, arguments=(), settings=None, expected_command=None):
        with tempfile.TemporaryDirectory(prefix="session-test-") as temporary:
            config = Path(temporary) / 'config.json'
            config.write_text(json.dumps(settings or {'mode': 'synthetic-proof'}))
            child = mock.Mock()
            child.poll.return_value = status
            child.wait.return_value = status
            with (mock.patch.object(runner.Path, "home", return_value=Path(temporary)),
                  mock.patch.object(runner, 'CONFIG', config),
                  mock.patch.object(runner.os, "geteuid", return_value=1000),
                  mock.patch.dict(runner.os.environ, {"DISPLAY": ":test"}),
                  mock.patch.object(runner.signal, "signal"),
                  mock.patch.object(runner.time, "sleep"),
                  mock.patch.object(runner.subprocess, "Popen", return_value=child) as popen,
                  mock.patch("sys.argv", ["run.py", *arguments])):
                runner.main()
                if expected_command is not None:
                    self.assertEqual(popen.call_args.args[0], expected_command)
                return popen.call_count

    def test_clean_exit_does_not_restart(self):
        self.assertEqual(self.invoke(0), 1)

    def test_crash_stops_after_three_attempts(self):
        self.assertEqual(self.invoke(1), 3)

    def test_maintenance_does_not_start_the_application(self):
        self.assertEqual(self.invoke(0, ["--maintenance", "disable"]), 0)

    def test_window_without_pid_uses_exact_titles_for_the_selected_application(self):
        cases = [
            ('SpecterMirror - synthetic frame proof', 'synthetic-proof', True),
            ('Other window', 'synthetic-proof', False),
            ('SpecterMirror - live haunting - camera active', 'native-kiosk', True),
            ('SpecterMirror - artwork - camera active - local face detection', 'native-kiosk', True),
            ('SpecterMirror - artwork - camera or detector unavailable', 'native-kiosk', True),
            ('SpecterMirror - artwork - camera off', 'native-kiosk', True),
            ('SpecterMirror - artwork - camera off', 'synthetic-proof', False),
            ('SpecterMirror - unrelated', 'native-kiosk', False),
        ]
        for title, mode, expected in cases:
            with self.subTest(title=title), tempfile.TemporaryDirectory() as temporary:
                config = Path(temporary) / 'config.json'
                config.write_text(json.dumps({'mode': mode, 'resolution': '320x240',
                                              'camera': None, 'reduced_motion': False}))
                child = mock.Mock(pid=501)
                child.poll.side_effect = itertools.chain([None], itertools.repeat(0))
                child.wait.return_value = 0
                response = mock.Mock(stdout="0x001 0 0 test " + title + "\n")
                with (mock.patch.object(runner.Path, "home", return_value=Path(temporary)),
                      mock.patch.object(runner, 'CONFIG', config),
                      mock.patch.object(runner.os, "geteuid", return_value=1000),
                      mock.patch.dict(runner.os.environ, {"DISPLAY": ":test"}),
                      mock.patch.object(runner.signal, "signal"),
                      mock.patch.object(runner.time, "sleep"),
                      mock.patch.object(runner.subprocess, "Popen", return_value=child),
                      mock.patch.object(runner.subprocess, "run", return_value=response) as run,
                      mock.patch("sys.argv", ["run.py"])):
                    runner.main()
                    commands = [call.args[0] for call in run.call_args_list]
                    self.assertEqual(["wmctrl", "-ir", "0x001", "-b", "add,fullscreen"] in commands, expected)

    def test_native_command_preserves_offline_default_and_explicit_camera(self):
        config = {'mode': 'native-kiosk', 'resolution': '160x120',
                  'camera': None, 'reduced_motion': False}
        base = ['/opt/specter-mirror/bin/spook-kiosk', '--idle-artwork', '--resolution', '160x120']
        self.assertEqual(runner.application_command(config), base)
        config.update(camera='/dev/video2', reduced_motion=True)
        self.assertEqual(runner.application_command(config),
                         base + ['--camera', '/dev/video2', '--reduced-motion'])
        self.assertEqual(self.invoke(0, settings=config, expected_command=
                         base + ['--camera', '/dev/video2', '--reduced-motion']), 1)

    def test_invalid_native_settings_never_become_application_arguments(self):
        valid = {'mode': 'native-kiosk', 'resolution': '320x240',
                 'camera': None, 'reduced_motion': False}
        for changes in ({'mode': 'unknown'}, {'resolution': '640x480'},
                        {'reduced_motion': 1}, {'camera': '/dev/video01'},
                        {'camera': '/dev/video65536'}, {'camera': '/dev/video0;id'},
                        {'camera': ['--self-test']}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                runner.application_command(valid | changes)

    def test_shutdown_requests_window_close_before_termination(self):
        child = mock.Mock()
        child.poll.return_value = None
        with mock.patch.object(runner.subprocess, 'run') as run:
            runner.stop_application(child, '0x012')
        self.assertEqual(run.call_args.args[0], ['wmctrl', '-ic', '0x012'])
        child.wait.assert_called_once_with(timeout=3)
        child.terminate.assert_not_called()
        child.kill.assert_not_called()

    def test_unresponsive_window_has_bounded_termination_and_kill(self):
        child = mock.Mock()
        child.poll.return_value = None
        child.wait.side_effect = [subprocess.TimeoutExpired('child', 3),
                                  subprocess.TimeoutExpired('child', 3), 0]
        with mock.patch.object(runner.subprocess, 'run'):
            runner.stop_application(child, '0x012')
        child.terminate.assert_called_once()
        child.kill.assert_called_once()
        self.assertEqual(child.wait.call_args_list,
                         [mock.call(timeout=3), mock.call(timeout=3), mock.call()])


if __name__ == "__main__":
    unittest.main()
