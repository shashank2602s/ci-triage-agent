import threading
import time


def wait_for(predicate, timeout=0.05, interval=0.005):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return False


def start_job(done_flag, delay=0.04):
    def run():
        time.sleep(delay)
        done_flag.set()

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread
