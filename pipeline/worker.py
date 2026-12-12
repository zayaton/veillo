"""The pipeline worker: the consumer side of the job queue.

The website must not run a 10-minute pipeline inside an HTTP request (the request would time out).
So the website only INSERTS a job {project_id, status: "queued"} into MongoDB and answers at once
(producer). This process loops, CLAIMS the oldest queued job atomically (find_one_and_update: two
workers can never take the same job) and runs it (consumer). Same idea as Kafka/Celery, much lighter.

It is also the SCHEDULER of continuous storage: every 30 s it asks MongoDB which monitored projects
are due (monitoring.next_run_at in the past) and queues a new collection for them. A cron-like
loop instead of Airflow: one rule ("every day" / "every week" per project) does not need a DAG engine.
"""
import time
import traceback

from storage import mongo

POLL_SECONDS = 2
SCHEDULE_EVERY = 30


def main():
    print("Veillo worker: waiting for jobs...", flush=True)
    while True:
        try:
            mongo.ensure_indexes()
            mongo.reset_stale_jobs()
            break
        except Exception as e:
            print("MongoDB not ready yet:", e, flush=True)
            time.sleep(3)
    from pipeline.run import run_project, new_run_id
    last_schedule = 0
    while True:
        job = None
        try:
            if time.time() - last_schedule >= SCHEDULE_EVERY:
                last_schedule = time.time()
                for pid, run_id in mongo.enqueue_due_projects(new_run_id):
                    print(f"scheduler: project {pid} is due, collection {run_id} queued", flush=True)
            job = mongo.claim_next_job()
            if not job:
                time.sleep(POLL_SECONDS)
                continue
            print(f"job {job['_id']} -> project {job['project_id']} run {job['run_id']}", flush=True)
            run_project(job["project_id"], job["run_id"])
            mongo.finish_job(job["_id"], "done")
        except KeyboardInterrupt:
            break
        except Exception as e:
            traceback.print_exc()
            if job:
                mongo.finish_job(job["_id"], "failed", str(e))
            time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    main()
