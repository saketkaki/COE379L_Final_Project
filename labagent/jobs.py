"""The lab's state: users.json (who is a student or admin) and jobs.json (the job list)."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
USERS_FILE = ROOT / "users.json"
JOBS_FILE = ROOT / "jobs.json"


def load_users():
    """Return each user's role from users.json, for example {"alice": "student"}."""
    return json.loads(USERS_FILE.read_text())


def load_jobs():
    """Return the saved jobs from jobs.json, or an empty list if nothing is saved yet."""
    return json.loads(JOBS_FILE.read_text()) if JOBS_FILE.exists() else []


def save_jobs(jobs):
    """Write the job list to jobs.json."""
    JOBS_FILE.write_text(json.dumps(jobs, indent=2))


def add_job(jobs, name, user, status):
    """Add a new job with the next id and return it.
    The status is the one the Lean checker gave for submit (always "proposed")."""
    job = {"id": len(jobs) + 1, "name": name, "status": status,
           "history": [{"user": user, "action": "submit"}]}
    jobs.append(job)
    return job


def find_job(jobs, job_id):
    """Return the job with this id, or None if there is no such job."""
    return next((job for job in jobs if job["id"] == job_id), None)


def show_jobs(jobs):
    """Return the job list as text: one line per job with its name, status and history."""
    if not jobs:
        return "There are no jobs that can be found right now."
    lines = []
    for job in jobs:
        history = ", ".join(f"{h['user']}: {h['action']}" for h in job["history"])
        lines.append(f"job {job['id']}  {job['name']:<12} {job['status']:<10} ({history})")
    return "\n".join(lines)
