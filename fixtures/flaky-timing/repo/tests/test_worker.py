import threading

from app.worker import start_job, wait_for


def test_job_completes():
    done = threading.Event()
    start_job(done)
    assert wait_for(done.is_set), "job did not finish in time"
