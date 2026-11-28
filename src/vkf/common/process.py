import os
import signal
import subprocess


def stop_process_group(
    process: subprocess.Popen[bytes] | subprocess.Popen[str], first_signal: signal.Signals = signal.SIGTERM,
    *, grace_s: float = 5,
) -> None:
    try:
        # Playwright handles SIGTERM and closes its separately grouped Chromium.
        os.killpg(process.pid, first_signal)
        process.wait(timeout=grace_s)
    except subprocess.TimeoutExpired:
        pass
    except ProcessLookupError:
        pass
    finally:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.wait()
