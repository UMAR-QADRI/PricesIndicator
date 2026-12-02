from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import case, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from models import ScraperExecution, SearchEvent, User
from relevance import normalize_query

SUCCESS_STATUSES = {"success", "partial"}
FAILED_STATUSES = {"failed", "error", "timeout", "unavailable"}


def _range_start(days: int | None) -> datetime | None:
    if not days or days < 1:
        return None

    today = datetime.now(timezone.utc).date()
    start_day = today - timedelta(days=days - 1)
    return datetime.combine(start_day, datetime.min.time()).replace(
        tzinfo=timezone.utc
    )


async def record_search_event(
    db: AsyncSession,
    user_id: int | None,
    keyword: str,
    category: str,
    result_source: str = "unknown",
) -> int | None:
    event = SearchEvent(
        user_id=user_id,
        keyword=keyword,
        keyword_normalized=normalize_query(keyword) or keyword.strip().lower(),
        category=category,
        result_source=result_source,
    )
    db.add(event)
    await db.flush()
    event_id = event.id
    await db.commit()
    return event_id


async def update_search_event_source(
    db: AsyncSession,
    search_event_id: int | None,
    result_source: str,
) -> None:
    if search_event_id is None:
        return

    await db.execute(
        update(SearchEvent)
        .where(SearchEvent.id == search_event_id)
        .values(result_source=result_source)
    )
    await db.commit()


async def record_scraper_executions(
    db: AsyncSession,
    search_event_id: int | None,
    statuses: dict[str, str],
    result_counts: dict[str, int],
    durations: dict[str, float],
) -> None:
    if search_event_id is None or not statuses:
        return

    for scraper_name, status in statuses.items():
        duration = durations.get(scraper_name)
        db.add(
            ScraperExecution(
                search_event_id=search_event_id,
                scraper_name=scraper_name,
                status=status,
                product_count=max(0, int(result_counts.get(scraper_name, 0))),
                duration_seconds=duration if duration is not None else None,
            )
        )

    await db.commit()


async def scraper_usage_stats(
    db: AsyncSession,
    days: int | None = None,
) -> dict[str, dict[str, Any]]:
    success_count = func.coalesce(
        func.sum(case((ScraperExecution.status.in_(SUCCESS_STATUSES), 1), else_=0)),
        0,
    )
    failed_count = func.coalesce(
        func.sum(case((ScraperExecution.status.in_(FAILED_STATUSES), 1), else_=0)),
        0,
    )
    empty_count = func.coalesce(
        func.sum(case((ScraperExecution.status == "empty", 1), else_=0)),
        0,
    )
    last_success = func.max(
        case(
            (
                ScraperExecution.status.in_(SUCCESS_STATUSES),
                ScraperExecution.executed_at,
            ),
            else_=None,
        )
    )

    query = select(
        ScraperExecution.scraper_name,
        func.count(ScraperExecution.id),
        success_count,
        failed_count,
        empty_count,
        last_success,
    ).group_by(ScraperExecution.scraper_name)
    range_start = _range_start(days)
    if range_start is not None:
        query = query.where(ScraperExecution.executed_at >= range_start)

    result = await db.execute(query)

    stats: dict[str, dict[str, Any]] = {}
    for (
        scraper_name,
        executions,
        successes,
        failures,
        empties,
        last_success_at,
    ) in result.all():
        stats[scraper_name] = {
            "execution_count": int(executions or 0),
            "success_count": int(successes or 0),
            "failed_count": int(failures or 0),
            "empty_count": int(empties or 0),
            "last_success_at": last_success_at,
        }
    return stats


async def user_counts(db: AsyncSession) -> dict[str, int]:
    result = await db.execute(
        select(
            func.count(User.id),
            func.coalesce(
                func.sum(case((User.email_verified.is_(True), 1), else_=0)),
                0,
            ),
            func.coalesce(
                func.sum(case((User.is_blocked.is_(True), 1), else_=0)),
                0,
            ),
        )
    )
    total, verified, blocked = result.one()
    return {
        "total": int(total or 0),
        "verified": int(verified or 0),
        "blocked": int(blocked or 0),
    }


async def analytics_snapshot(
    db: AsyncSession,
    scrapers: list[dict[str, Any]],
    days: int | None = None,
) -> dict[str, Any]:
    range_start = _range_start(days)
    search_query = select(func.count(SearchEvent.id))
    cache_hit_query = select(func.count(SearchEvent.id)).where(
        SearchEvent.result_source == "database"
    )
    execution_query = select(
        func.count(ScraperExecution.id),
        func.coalesce(
            func.sum(
                case(
                    (ScraperExecution.status.in_(SUCCESS_STATUSES), 1),
                    else_=0,
                )
            ),
            0,
        ),
        func.coalesce(
            func.sum(
                case((ScraperExecution.status == "empty", 1), else_=0)
            ),
            0,
        ),
        func.coalesce(
            func.sum(
                case(
                    (ScraperExecution.status.in_(FAILED_STATUSES), 1),
                    else_=0,
                )
            ),
            0,
        ),
    )
    keyword_query = select(
        SearchEvent.keyword_normalized,
        func.count(SearchEvent.id),
    )
    activity_query = select(
        func.date(SearchEvent.created_at),
        func.count(SearchEvent.id),
    )

    if range_start is not None:
        search_query = search_query.where(SearchEvent.created_at >= range_start)
        cache_hit_query = cache_hit_query.where(
            SearchEvent.created_at >= range_start
        )
        execution_query = execution_query.where(
            ScraperExecution.executed_at >= range_start
        )
        keyword_query = keyword_query.where(
            SearchEvent.created_at >= range_start
        )
        activity_query = activity_query.where(
            SearchEvent.created_at >= range_start
        )

    total_searches = int((await db.execute(search_query)).scalar_one() or 0)
    cache_hits = int((await db.execute(cache_hit_query)).scalar_one() or 0)
    totals_result = await db.execute(execution_query)
    total_executions, successful_executions, empty_executions, failed_executions = (
        totals_result.one()
    )
    total_executions = int(total_executions or 0)
    successful_executions = int(successful_executions or 0)
    empty_executions = int(empty_executions or 0)
    failed_executions = int(failed_executions or 0)

    keywords_result = await db.execute(
        keyword_query.group_by(SearchEvent.keyword_normalized)
        .order_by(func.count(SearchEvent.id).desc(), SearchEvent.keyword_normalized)
        .limit(10)
    )
    top_keywords = [
        {"keyword": keyword, "count": int(count)}
        for keyword, count in keywords_result.all()
        if keyword
    ]

    usage = await scraper_usage_stats(db, days)
    scraper_rows: list[dict[str, Any]] = []
    for scraper in scrapers:
        scraper_id = str(scraper["id"])
        stats = usage.get(scraper_id, {})
        execution_count = int(stats.get("execution_count", 0))
        success_count = int(stats.get("success_count", 0))
        scraper_rows.append(
            {
                "id": scraper_id,
                "name": scraper.get("name", scraper_id),
                "enabled": bool(scraper.get("enabled", True)),
                "available": bool(scraper.get("available", False)),
                "cache_days": int(scraper.get("cache_days", 15)),
                "execution_count": execution_count,
                "success_count": success_count,
                "failed_count": int(stats.get("failed_count", 0)),
                "empty_count": int(stats.get("empty_count", 0)),
                "success_rate": (
                    round(success_count / execution_count * 100, 1)
                    if execution_count
                    else 0
                ),
                "last_success_at": stats.get("last_success_at"),
            }
        )

    scraper_rows.sort(
        key=lambda item: (-item["execution_count"], item["name"].lower())
    )
    most_used = next(
        (item for item in scraper_rows if item["execution_count"] > 0),
        None,
    )
    least_used = (
        min(scraper_rows, key=lambda item: (item["execution_count"], item["name"]))
        if total_executions
        else None
    )
    most_searched = top_keywords[0] if top_keywords else None
    usage_percentages = {
        item["id"]: (
            round(item["execution_count"] / total_executions * 100, 1)
            if total_executions
            else 0
        )
        for item in scraper_rows
    }

    activity: list[dict[str, Any]] = []
    if days:
        activity_result = await db.execute(
            activity_query.group_by(func.date(SearchEvent.created_at)).order_by(
                func.date(SearchEvent.created_at)
            )
        )
        counts = {
            str(day): int(count)
            for day, count in activity_result.all()
            if day is not None
        }
        today = datetime.now(timezone.utc).date()
        start_day = today - timedelta(days=days - 1)
        for offset in range(days):
            day = start_day + timedelta(days=offset)
            activity.append(
                {"date": day.isoformat(), "count": counts.get(day.isoformat(), 0)}
            )

    return {
        "days": days,
        "totals": {
            "total_searches": total_searches,
            "cache_hits": cache_hits,
            "total_executions": total_executions,
            "successful_executions": successful_executions,
            "failed_executions": failed_executions,
            "empty_executions": empty_executions,
            "total_users": int((await user_counts(db))["total"]),
            "most_used_scraper": (
                {
                    "id": most_used["id"],
                    "name": most_used["name"],
                    "count": most_used["execution_count"],
                }
                if most_used
                else None
            ),
            "least_used_scraper": (
                {
                    "id": least_used["id"],
                    "name": least_used["name"],
                    "count": least_used["execution_count"],
                }
                if least_used
                else None
            ),
            "most_searched_keyword": most_searched,
        },
        "scrapers": scraper_rows,
        "top_keywords": top_keywords,
        "distribution": [
            {
                "id": item["id"],
                "name": item["name"],
                "count": item["execution_count"],
                "percentage": usage_percentages[item["id"]],
            }
            for item in scraper_rows
        ],
        "activity": activity,
    }


async def overview_snapshot(
    db: AsyncSession,
    scrapers: list[dict[str, Any]],
) -> dict[str, Any]:
    users = await user_counts(db)
    analytics = await analytics_snapshot(db, scrapers)
    active = sum(1 for scraper in scrapers if scraper.get("enabled"))
    return {
        "users": users,
        "scrapers": {
            "total": len(scrapers),
            "active": active,
            "inactive": max(0, len(scrapers) - active),
        },
        "analytics": analytics["totals"],
    }
