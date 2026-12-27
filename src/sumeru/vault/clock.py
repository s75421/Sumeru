"""The historical store uses UTC microseconds and UTC+8 for unzoned inputs."""

import datetime as dt
import time

TZ = dt.timezone(dt.timedelta(hours=8))


def now():
    return time.time_ns() // 1000


def point(x, default=None, last=False):
    if x is None or x == "":
        return default
    if type(x) is int:
        return x
    d = dt.datetime.fromisoformat(str(x))
    if d.tzinfo is None:
        d = d.replace(tzinfo=TZ)
    if last and len(str(x)) == 10:
        d += dt.timedelta(days=1, microseconds=-1)
    return round(d.timestamp() * 1e6)


def iso(t):
    return None if t is None else dt.datetime.fromtimestamp(t / 1e6, TZ).isoformat()


def midnight(t):
    return point((dt.datetime.fromtimestamp(t / 1e6, TZ).date() + dt.timedelta(days=1)).isoformat())
