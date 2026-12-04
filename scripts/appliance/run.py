"""Run the configured kiosk without privileged execution or unbounded restarts."""

import argparse
import fcntl
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import time


CONFIG = Path('/etc/specter-mirror/config.json')
PROOF_TITLE = 'SpecterMirror - synthetic frame proof'
NATIVE_TITLES = {
    PROOF_TITLE,
    'SpecterMirror - live haunting - camera active',
    'SpecterMirror - artwork - camera active - local face detection',
    'SpecterMirror - artwork - camera or detector unavailable',
    'SpecterMirror - artwork - camera off',
}


def application_command(config):
    if not isinstance(config, dict):
        raise ValueError('Kiosk settings must be an object')
    command = ['/opt/specter-mirror/bin/spook-kiosk']
    if config.get('mode') == 'synthetic-proof':
        return command
    if config.get('mode') != 'native-kiosk':
        raise ValueError('Unsupported kiosk mode')
    resolution = config.get('resolution')
    reduced = config.get('reduced_motion')
    camera = config.get('camera')
    if resolution not in ('160x120', '320x240') or not isinstance(reduced, bool):
        raise ValueError('Invalid native display settings')
    command += ['--idle-artwork', '--resolution', resolution]
    if camera is not None:
        if (not isinstance(camera, str)
                or not re.fullmatch(r'/dev/video(?:0|[1-9][0-9]{0,4})', camera)
                or int(camera[10:]) > 65535):
            raise ValueError('Camera must be an explicit /dev/videoN path')
        command += ['--camera', camera]
    if reduced:
        command += ['--reduced-motion']
    return command


def stop_application(child, window):
    if child.poll() is not None:
        return
    if window is not None:
        try:
            subprocess.run(['wmctrl', '-ic', window], timeout=3, check=False,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            child.wait(timeout=3)
            return
        except (OSError, subprocess.TimeoutExpired):
            pass
    child.terminate()
    try:
        child.wait(timeout=3)
    except subprocess.TimeoutExpired:
        child.kill()
        child.wait()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--maintenance", choices=("status", "disable", "enable"))
    args = parser.parse_args()
    if os.geteuid() == 0:
        parser.exit(1, "Run the kiosk or maintenance command as the desktop user, not root.\n")
    state = Path.home() / ".local/state/specter-mirror"
    state.mkdir(parents=True, exist_ok=True, mode=0o700)
    disabled = state / "disabled"
    if args.maintenance:
        if args.maintenance == "disable":
            disabled.touch(mode=0o600)
        elif args.maintenance == "enable":
            disabled.unlink(missing_ok=True)
        print("disabled" if disabled.exists() else "enabled")
        return
    with (state / "session.lock").open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        if not os.environ.get("DISPLAY") or disabled.exists():
            return
        config = json.loads(CONFIG.read_text())
        command = application_command(config)
        titles = NATIVE_TITLES if config['mode'] == 'native-kiosk' else {PROOF_TITLE}
        log = state / "session.log"
        stopped = False
        child = None

        def stop(_signal, _frame):
            nonlocal stopped
            stopped = True

        for value in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            signal.signal(value, stop)
        for attempt in range(3):
            if stopped or disabled.exists():
                break
            if log.exists() and log.stat().st_size > 65536:
                log.replace(state / "session.log.1")
            with log.open("a") as stream:
                stream.write(f"{int(time.time())} start attempt={attempt + 1} mode={config['mode']}\n")
            child = subprocess.Popen(['/opt/specter-mirror/bin/spook-kiosk', *command[1:]],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            window = None
            for _ in range(30):
                if stopped or child.poll() is not None:
                    break
                try:
                    windows = subprocess.run(["wmctrl", "-lp"], capture_output=True, text=True,
                                             timeout=3, check=False)
                except (OSError, subprocess.TimeoutExpired):
                    break
                matched = False
                for line in windows.stdout.splitlines():
                    fields = line.split()
                    identity = len(fields) >= 5 and (
                        fields[2] == str(child.pid)
                        or (fields[2] == "0" and " ".join(fields[4:]) in titles)
                    )
                    if identity:
                        window = fields[0]
                        try:
                            subprocess.run(["wmctrl", "-ir", fields[0], "-b", "add,fullscreen"],
                                           timeout=3, check=False, stdout=subprocess.DEVNULL,
                                           stderr=subprocess.DEVNULL)
                        except (OSError, subprocess.TimeoutExpired):
                            pass
                        matched = True
                if matched:
                    break
                time.sleep(0.1)
            while child.poll() is None:
                if disabled.exists() or stopped:
                    stop_application(child, window)
                    break
                time.sleep(0.2)
            result = child.wait()
            with log.open("a") as stream:
                stream.write(f"{int(time.time())} exit status={result}\n")
            if result == 0 or stopped or disabled.exists():
                break
            time.sleep(2 ** attempt)


if __name__ == "__main__":
    main()
