"""Put the made-up network and clock into each Python process of an entry-point run.

``entry_night.py`` puts this directory on PYTHONPATH, so Python loads this file
before the program, in the command it starts and in every worker process that the
command starts. Without PARITY_ENTRY it does nothing.
"""
import os


def _install(plan_path: str) -> None:
    import datetime
    import json
    import multiprocessing
    import pickle
    import sys
    import threading
    import time
    from pathlib import Path

    sys.path.append(str(Path(__file__).resolve().parents[1]))
    from transport import Routes, Transport

    plan = pickle.loads(Path(plan_path).read_bytes())
    log = Path(plan["log"]) / f"{os.getpid()}.jsonl"
    at = datetime.datetime.fromisoformat(plan["at"].replace("Z", "+00:00"))
    wait = time.sleep

    starting = threading.Lock()

    def is_worker() -> bool:
        return multiprocessing.parent_process() is not None

    def note(**row) -> None:
        with log.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(row) + "\n")

    class Sent(list):
        def append(self, row):
            note(**row)

    class Problems(list):
        def append(self, problem):
            note(problem=problem)

    class Logged(Transport):
        """Only the command itself visits careers pages; only workers ask sources."""

        def begin(self, name, routes):
            super().begin(name, routes)
            self.sent, self.unexpected = Sent(), Problems()

        def answer(self, request, **options):
            with starting:  # which process this is can't be told while Python starts
                if self.name is None:
                    self.start()
            return super().answer(request, **options)

        def start(self):
            import scenario

            if is_worker():
                table = Routes()
                table.replies = plan["replies"]
                self.begin("entry-point worker", table)
            else:
                self.begin("entry-point command", scenario.careers_page)

        def sleep(self, seconds):
            # The command waits for its workers, and that has to take real time.
            note(sleep=seconds) if is_worker() else wait(seconds)

    class Clock(datetime.datetime):
        @classmethod
        def now(cls, tz=None):
            return at.astimezone(tz) if tz else at.replace(tzinfo=None)

    transport = Logged()
    transport.install()
    time.sleep = transport.sleep
    datetime.datetime = Clock


if os.environ.get("PARITY_ENTRY"):
    try:
        _install(os.environ["PARITY_ENTRY"])
    except BaseException:
        # Python would report the error and carry on with the real network.
        import traceback

        traceback.print_exc()
        os._exit(97)
