"""Rebuild the last ten interview premieres from local publication evidence."""

from calendar import monthrange
from datetime import date, datetime, timedelta, timezone


BEIJING = timezone(timedelta(hours=8))


def _instant(value):
    if not isinstance(value, str):
        return None
    if value.endswith("Z"):
        value = value[:-1] + "+00:00"
    try:
        stamp = datetime.fromisoformat(value)
    except ValueError:
        return None
    return stamp.astimezone(BEIJING) if stamp.utcoffset() is not None else None


def _cutoff(day):
    year, month = divmod(day.year * 12 + (day.month - 1) - 2, 12)
    month += 1
    return date(year, month, min(day.day, monthrange(year, month)[1]))


def _submissions(records):
    for record in records:
        if record.get("track") == "其他历史项目":
            continue
        yield record
        derived = record.get("derived_submissions") or {}
        for child in derived.values() if isinstance(derived, dict) else derived:
            # A clip inherits the interview's dates, never the parent's publication.
            inherited = {k: record[k] for k in ("date", "recorded_date", "date_basis", "early_recording")
                         if k in record}
            yield {**inherited, **child}


def selection(records: list, overrides: dict, before=None) -> dict:
    """Use the first public instant per BV, including subsequently hidden submissions.

    overrides maps BV to verified fields, e.g. first_published (offset ISO),
    recorded_date, date_basis='premiere' (date is the verified official premiere)
    or early_recording=True (known older recording with no exact recording day).
    Missing dates remain unresolved. 'before' is an exclusive, aware datetime.
    """
    if before is not None and before.utcoffset() is None:
        raise ValueError("before must include a time zone")
    published, unresolved = {}, set()
    for item in _submissions(records):
        bv = item.get("bv")
        if not bv:
            if item.get("status") == "已发布":
                unresolved.add(item.get("id") or "missing BV")
            continue
        row = {**item, **overrides.get(bv, {})}
        updates = [u for u in row.get("submission_updates", []) if u.get("status") == "已发布"]
        stamp = _instant(row.get("first_published"))
        if stamp is None:
            stamp = min(filter(None, (_instant(u.get("at")) for u in updates)), default=None)
        if stamp is None:
            if updates or row.get("status") == "已发布" or row.get("first_published"):
                unresolved.add(bv)
            continue
        if bv not in published or stamp < published[bv][0]:
            published[bv] = stamp, row

    ordered = sorted((stamp, bv) for bv, (stamp, _) in published.items()
                     if before is None or stamp < before)
    window = ordered[-10:][::-1]
    missing = sorted(unresolved.difference(published))
    recent, older, premieres, delayed = [], [], [], []
    for stamp, bv in window:
        row = published[bv][1]
        day = stamp.date()
        cutoff = _cutoff(day)
        recording = row.get("recorded_date")
        try:
            basis = date.fromisoformat(recording or row.get("date"))
        except (ValueError, TypeError):
            missing.append(bv)
            continue
        if basis > day:
            missing.append(bv)
            continue
        if row.get("early_recording") is True and not recording:
            delayed.append(bv)
            older.append(bv)
        elif basis < cutoff:
            older.append(bv)
            if row.get("early_recording") is True:
                delayed.append(bv)
        else:
            recent.append(bv)
        if not recording and row.get("date_basis") == "premiere" and bv not in delayed:
            premieres.append(bv)

    return {"recent": len(recent), "first_published": len(window), "recent_bvs": recent,
            "older_bvs": older, "missing": missing, "premiere_bvs": premieres,
            "delayed_bvs": delayed}
