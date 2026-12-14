"""
Role: Fetch latest TLEs from Space-Track for satellites in our catalog.
Author: Dennies Bor
Description:
    Single epoch-filtered query per scheduled run. Pulls only GP elements
    with EPOCH > last successful fetch, filters to NORAD IDs in our
    catalog, and upserts. No in-run retries or binary splits: on failure,
    skip and let the next scheduled run cover the gap. This complies with
    space-track's API usage policy by guaranteeing at most one GP request
    per scheduled run.
"""

import asyncio
import os
from datetime import datetime, timedelta, timezone

from spacetrack import SpaceTrackClient
from spacetrack import operators as op
from sqlalchemy import select, text

from cswim_api.db import session_scope
from cswim_api.models import Satellite


# Used only on first run when we have no last_fetch timestamp.
COLD_START_LOOKBACK = timedelta(days=7)


def _credentials() -> tuple[str, str]:
    user = os.environ.get("SPACETRACK_USERNAME", "").strip()
    pw = os.environ.get("SPACETRACK_PASSWORD", "").strip()
    if not user or not pw:
        raise RuntimeError("Set SPACETRACK_USERNAME and SPACETRACK_PASSWORD")
    return user, pw


def _parse_tle_block(text_block: str) -> list[dict]:
    lines = [ln.rstrip() for ln in text_block.splitlines() if ln.strip()]
    rows = []
    for i in range(0, len(lines) - 1, 2):
        l1, l2 = lines[i], lines[i + 1]
        if not l1.startswith("1 ") or not l2.startswith("2 "):
            continue
        try:
            norad_id = int(l1[2:7].strip())
            yy = int(l1[18:20])
            year = 2000 + yy if yy < 57 else 1900 + yy
            doy = float(l1[20:32])
            epoch = datetime(year, 1, 1, tzinfo=timezone.utc) + timedelta(days=doy - 1)
        except (ValueError, IndexError):
            continue
        rows.append({"norad_id": norad_id, "epoch": epoch, "line1": l1, "line2": l2})

    latest: dict[int, dict] = {}
    for row in rows:
        prev = latest.get(row["norad_id"])
        if prev is None or row["epoch"] > prev["epoch"]:
            latest[row["norad_id"]] = row
    return list(latest.values())


async def _known_norad_ids() -> set[int]:
    async with session_scope() as session:
        result = await session.execute(select(Satellite.norad_id))
        return set(result.scalars().all())


async def _last_fetch_epoch() -> datetime | None:
    async with session_scope() as session:
        result = await session.execute(text("SELECT max(epoch) FROM tles"))
        return result.scalar()


async def run() -> dict:
    known = await _known_norad_ids()
    if not known:
        return {"fetched": 0, "stored": 0, "skipped": "empty catalog"}

    user, pw = _credentials()
    st = SpaceTrackClient(identity=user, password=pw)

    last_epoch = await _last_fetch_epoch()
    since = last_epoch or (datetime.now(timezone.utc) - COLD_START_LOOKBACK)
    since_iso = since.strftime("%Y-%m-%d %H:%M:%S")

    print(f"querying space-track for EPOCH > {since_iso}, catalog={len(known)} sats")

    # Single request. No retries, no chunking, no binary split.
    # If this fails, we log and exit cleanly. Next scheduled run picks up the gap
    # via the same EPOCH > last_max query.
    try:
        raw = st.gp(
            epoch=op.greater_than(since_iso),
            decay_date="null-val",
            orderby="norad_cat_id,epoch",
            format="tle",
        ) or ""
    except Exception as e:
        print(f"space-track query failed, will retry on next schedule: {e}")
        return {"fetched": 0, "stored": 0, "error": str(e)}

    tles = _parse_tle_block(raw)
    in_catalog = [t for t in tles if t["norad_id"] in known]
    unknown = len(tles) - len(in_catalog)

    rows = [{**t, "object_name": None, "source": "SPACETRACK"} for t in in_catalog]

    async with session_scope() as session:
        if rows:
            await session.execute(
                text("""
                INSERT INTO tles (norad_id, epoch, line1, line2, object_name, source)
                VALUES (:norad_id, :epoch, :line1, :line2, :object_name, :source)
                ON CONFLICT (norad_id) DO UPDATE SET
                    epoch = EXCLUDED.epoch,
                    line1 = EXCLUDED.line1,
                    line2 = EXCLUDED.line2,
                    object_name = EXCLUDED.object_name,
                    source = EXCLUDED.source,
                    fetched_at = now()
                """),
                rows,
            )

    return {
        "fetched": len(tles),
        "stored": len(rows),
        "unknown_skipped": unknown,
        "since": since_iso,
    }


if __name__ == "__main__":
    print(asyncio.run(run()))