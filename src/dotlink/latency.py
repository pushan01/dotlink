from math import ceil
from statistics import mean, median
from collections import defaultdict
from datetime import datetime
from fastapi import HTTPException
from .store import now


def summary(xs):
    v = sorted(xs)
    return (
        len(v),
        *(
            round(x, 2)
            for x in (
                mean(v),
                median(v),
                v[ceil(0.9 * len(v)) - 1],
                v[ceil(0.95 * len(v)) - 1],
            )
        ),
    )


def report(d, bid, period):
    if period not in ("1", "7", "30"):
        raise HTTPException(400)
    end = now()
    groups = defaultdict(list)
    trend = defaultdict(list)
    slow = []
    rows = d.execute(
        """with spans as (
    select t.id ref,min(i.at) begin_at,st.at finish from turns t
    join inbox i on i.turn=t.id join replies r on r.turn=t.id
    join sent_times st on st.reply=r.id
    where t.bid=? and t.state='completed' and t.reason is null and r.state='accepted_by_ilink'
    and st.at between ? and ? group by t.id)
    select s.*,
    min(case when l.kind='turns' and l.state='queued' then l.at end) queued,
    min(case when l.kind in ('progress','replies') and l.state='accepted_by_ilink' then l.at end) first_at,
    min(case when l.kind='turns' and l.state='processing' then l.at end) claimed,
    min(case when l.kind='webhook' and l.state='accepted' then l.at end) delivered,
    sum(case when l.kind='webhook' then l.ms end) network,
    max(case when l.kind='replies' and l.state='replying' then l.at end) sending,
    sum(case when l.kind='turns' and l.state='waiting' then 1 else 0 end) waits
    from spans s left join timeline l on l.ref=s.ref group by s.ref order by begin_at""",
        (bid, end - int(period) * 86400, end),
    )
    previous_finish = 0
    for r in rows:
        total = r["finish"] - r["begin_at"]
        if total < 0:
            continue
        groups[
            "收信时有其他未完成样本"
            if previous_finish > r["begin_at"]
            else "收信时无其他重叠样本"
        ].append(total)
        previous_finish = max(previous_finish, r["finish"])
        slow.append((round(total, 2), r["ref"], r["begin_at"]))
        key = datetime.fromtimestamp(r["begin_at"]).strftime(
            "%m-%d %H时" if period == "1" else "%m-%d"
        )
        trend[key].append(total)
        if r["network"] is not None:
            groups["投递请求合计"].append(r["network"] / 1000)
        for k, a, b in [
            ("首次气泡", "begin_at", "first_at"),
            ("完整回复", "begin_at", "finish"),
            ("聚合及排队", "begin_at", "queued"),
            ("首次等待领取", "delivered", "claimed"),
            ("领取至提交（含依赖）", "claimed", "sending"),
            ("微信发送", "sending", "finish"),
        ]:
            if r[b] and r[a] and r[b] >= r[a]:
                groups[k].append(r[b] - r[a])
        groups["含依赖等待" if r["waits"] else "未记录依赖等待"].append(total)
    return dict(
        period=period,
        distribution=[(k, *summary(v)) for k, v in groups.items()],
        trend=[(k, len(v), round(median(v), 2)) for k, v in trend.items()],
        peak=max([1] + [median(v) for v in trend.values()]),
        slow=sorted(slow, reverse=True)[:10],
    )
