"""
Role: Idempotent deployment registration script.
Author: Dennies Bor
Description:
    Run by the prefect-init container on each `docker compose up`. Creates
    or updates the work pool and registers all deployments with their
    cron schedules. All schedules deliberately avoid minute :00 to stay
    off space-track's heavy-load window. TLE refresh runs at 04:37 and
    16:37 UTC, trajectory generation 15 minutes after each TLE refresh
    so SGP4 reads fresh elements, cleanup hourly at :23, live refresh
    every 5 minutes offset by 2 so no run lands on :00.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from prefect import serve
from prefect.client.schemas.schedules import CronSchedule

from tasks.live import refresh_live_flow
from tasks.tles import refresh_tles_flow
from tasks.trajectories import (
    cleanup_trajectories_flow,
    propagate_trajectories_flow,
)


def main() -> None:
    live = refresh_live_flow.to_deployment(
        name="every-5-min",
        schedule=CronSchedule(cron="2-59/5 * * * *", timezone="UTC"),
    )

    tles = refresh_tles_flow.to_deployment(
        name="twice-daily",
        schedule=CronSchedule(cron="37 4,16 * * *", timezone="UTC"),
    )

    trajectories = propagate_trajectories_flow.to_deployment(
        name="twice-daily-offset",
        schedule=CronSchedule(cron="52 4,16 * * *", timezone="UTC"),
    )

    cleanup = cleanup_trajectories_flow.to_deployment(
        name="hourly",
        schedule=CronSchedule(cron="23 * * * *", timezone="UTC"),
    )

    serve(live, tles, trajectories, cleanup, limit=2)


if __name__ == "__main__":
    main()