"""Background jobs: long work runs in a thread while the tool that started
it answers within seconds. get_job gives a job's progress and, once it is
done, its result; cancel_job stops it."""

import secrets
import threading
import time
import traceback
from typing import Any, Callable, Dict, List, Optional

from .tools import (Cancelled, Context, Result, Tool, ToolError, as_result,
                    integer, obj, string)

FINISHED = ("done", "failed", "cancelled")


class Job:
    def __init__(self, kind: str, title: str):
        self.id = "j" + secrets.token_hex(3)
        self.kind = kind
        self.title = title
        self.state = "queued"
        self.done = 0.0
        self.total: Optional[float] = None
        self.message = ""
        self.started = time.time()
        self.ended: Optional[float] = None
        self.result: Optional[Result] = None
        self.finished = threading.Event()
        self.ctx = Context(self._progress)

    def _progress(self, done: float, total: Optional[float], message: str) -> None:
        self.done, self.total = done, total
        if message:
            self.message = message

    def cancel(self) -> None:
        self.ctx.cancel()

    def where(self) -> str:
        parts = []
        if self.total:
            parts.append(f"{int(self.done)} of {int(self.total)}")
        if self.message:
            parts.append(self.message)
        return ", ".join(parts)

    def snapshot(self) -> dict:
        out: Dict[str, Any] = {
            "id": self.id, "kind": self.kind, "title": self.title, "state": self.state,
            "done": self.done, "total": self.total, "message": self.message,
            "started": self.started, "ended": self.ended,
        }
        if self.result is not None:
            out["text"] = self.result.text
            out["files"] = list(self.result.files)
            out["failed"] = self.result.is_error
            if self.result.data is not None:
                out["data"] = self.result.data
        return out


class Jobs:
    def __init__(self, workers: int = 2, keep: int = 40):
        self._slots = threading.Semaphore(max(1, workers))
        self._keep = keep
        self._lock = threading.Lock()
        self._jobs: Dict[str, Job] = {}

    def start(self, kind: str, title: str, work: Callable[[Context], Any]) -> Job:
        job = Job(kind, title)
        with self._lock:
            self._jobs[job.id] = job
            finished = [j for j in self._jobs.values() if j.finished.is_set()]
            for old in finished[: max(0, len(finished) - self._keep)]:
                del self._jobs[old.id]
        threading.Thread(target=self._run, args=(job, work), name="job-" + job.id, daemon=True).start()
        return job

    def _run(self, job: Job, work: Callable[[Context], Any]) -> None:
        with self._slots:
            try:
                job.ctx.check()
                job.state = "running"
                job.result = as_result(work(job.ctx))
                job.state = "failed" if job.result.is_error else "done"
            except Cancelled:
                job.state, job.result = "cancelled", Result(f"{job.title} was stopped before it finished.", is_error=True)
            except ToolError as e:
                job.state, job.result = "failed", Result(str(e), is_error=True)
            except Exception as e:
                traceback.print_exc()
                job.state, job.result = "failed", Result(f"{job.title} failed: {type(e).__name__}: {e}", is_error=True)
            finally:
                job.ended = time.time()
                job.finished.set()

    def get(self, job_id: str) -> Optional[Job]:
        with self._lock:
            return self._jobs.get((job_id or "").strip())

    def all(self) -> List[Job]:
        with self._lock:
            return sorted(self._jobs.values(), key=lambda j: j.started, reverse=True)

    def running(self, kind: str = "") -> List[Job]:
        return [j for j in self.all() if not j.finished.is_set() and (not kind or j.kind == kind)]

    def run(self, ctx: Context, kind: str, title: str, work: Callable[[Context], Any], wait: float = 20.0,
            lead: str = "") -> Result:
        job = self.start(kind, title, work)
        return self.watch(ctx, job, wait, lead)

    def watch(self, ctx: Context, job: Job, wait: float = 20.0, lead: str = "") -> Result:
        deadline = time.monotonic() + max(0.0, wait)
        seen = None
        while not job.finished.wait(0.1):
            if ctx.cancelled:
                job.cancel()
                raise Cancelled("stopped")
            now = (job.done, job.total, job.message)
            if now != seen:
                seen = now
                ctx.progress(*now)
            if time.monotonic() >= deadline:
                return Result((lead.rstrip() + " " if lead else "") + self.pending(job), data={"job": job.snapshot()})
        return job.result or Result("Done.")

    @staticmethod
    def pending(job: Job) -> str:
        where = job.where()
        return (f"Still working: {job.title}" + (f" ({where})" if where else "") + ". "
                f"It goes on in the background as job {job.id}. Call get_job with id \"{job.id}\" for its result "
                f"(it waits for it up to 25 seconds a call), or cancel_job to stop it.")

    def tools(self) -> List[Tool]:
        return [GetJob(self), CancelJob(self)]


class GetJob(Tool):
    name = "get_job"
    description = ("Get the result of background work another tool of this module started (the tool gave a job id), "
                   "or how far it is. Waits up to `wait` seconds for it to finish. Without an id: the recent jobs.")
    input_schema = obj({
        "id": string("The job id the other tool gave, like j3fa9c1. Leave out to list the recent jobs."),
        "wait": integer("Seconds to wait for it to finish before answering with its progress.", minimum=0, maximum=50, default=25),
    })
    read_only = True

    def __init__(self, jobs: Jobs):
        self._jobs = jobs

    def run(self, args: dict, ctx: Context) -> Any:
        job_id = args.get("id", "")
        if not job_id:
            jobs = self._jobs.all()
            if not jobs:
                return "No background jobs: nothing was started, or this module restarted since."
            return "\n".join(f"{j.id} | {j.state} | {j.title}" + (f" | {j.where()}" if j.where() else "") for j in jobs[:20])
        job = self._jobs.get(job_id)
        if job is None:
            known = ", ".join(j.id for j in self._jobs.all()[:10]) or "none"
            raise ToolError(f"No job {job_id} (jobs end when the module restarts). Jobs now: {known}.")
        return self._jobs.watch(ctx, job, args.get("wait", 25))


class CancelJob(Tool):
    name = "cancel_job"
    description = ("Stop background work of this module by its job id. What it finished so far is kept; "
                   "a job that already ended is left as it is. Gives back whether it stopped and the job's title.")
    input_schema = obj({"id": string("The job id to stop, like j3fa9c1.")}, required=["id"])
    idempotent = True

    def __init__(self, jobs: Jobs):
        self._jobs = jobs

    def run(self, args: dict, ctx: Context) -> Any:
        job = self._jobs.get(args["id"])
        if job is None:
            raise ToolError(f"No job {args['id']}.")
        if job.finished.is_set():
            return f"Job {job.id} had already ended ({job.state})."
        job.cancel()
        job.finished.wait(5)
        return f"Job {job.id} ({job.title}) " + ("was stopped." if job.finished.is_set() else "is stopping.")
