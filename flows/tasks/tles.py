"""
Role: Prefect flow for Space-Track TLE refresh.
Author: Dennies Bor
Description:
    Wraps cswim_api.tle_refresh.run as a Prefect flow. Scheduled twice
    daily off the top of the hour. No retries: a transient space-track
    failure is logged and the next scheduled run picks up the gap via
    the epoch-filtered query. This complies with space-track's API
    usage policy of at most one GP request per scheduled run.
"""

import asyncio

from prefect import flow, get_run_logger

from cswim_api import tle_refresh


@flow(
    name="refresh-tles",
    retries=0,
    log_prints=True,
)
def refresh_tles_flow() -> dict:
    logger = get_run_logger()
    result = asyncio.run(tle_refresh.run())
    logger.info(f"tle refresh: {result}")
    return result