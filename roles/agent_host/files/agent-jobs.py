"""Makes the bot's scheduled jobs the ones of a JSON list, and says "changed" if it did. Runs in Hermes's own Python: agent-jobs.py <list>."""
import json
import sys

from cron.jobs import create_job, list_jobs, parse_schedule, remove_job, update_job

# No model or provider: a job runs on the bot's own model.
FIELDS = {"schedule": None, "prompt": None, "skills": [], "deliver": "local", "failure_deliver": None, "timezone": None,
          "reasoning_effort": None, "catch_up": None}
wanted = {}
for job in json.loads(sys.argv[1]):
    if job["name"] in wanted or set(job) - set(FIELDS) - {"name"} or not (job.get("schedule") and job.get("prompt")):
        sys.exit(f"job {job['name']}: named twice, a key other than {', '.join(['name', *FIELDS])}, or no schedule or prompt")
    wanted[job["name"]] = {**FIELDS, **job}
# Before the first change: a schedule Hermes cannot read raises here.
times = {name: parse_schedule(job["schedule"]) for name, job in wanted.items()}

changed, held = False, {}
for job in list_jobs(include_disabled=True):
    if job["name"] in wanted and job["name"] not in held:
        held[job["name"]] = job
    else:
        changed = bool(remove_job(job["id"])) or changed
for name, job in wanted.items():
    if name not in held:
        create_job(**job)
        changed = True
        continue
    there = {**held[name], "schedule": job["schedule"] if held[name]["schedule"] == times[name] else None}
    new = {key: job[key] for key, default in FIELDS.items() if there.get(key, default) != job[key]}
    if new:
        update_job(held[name]["id"], new)
        changed = True
if changed:
    print("changed")
