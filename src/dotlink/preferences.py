SPEC = {
    "max_active": ("最大并发轮次", 3, 1, 5),
    "delay": ("聚合静默 · 毫秒", 1500, 200, 5000),
    "window": ("最大聚合等待 · 毫秒", 5000, 500, 15000),
    "batch": ("每轮消息上限", 10, 1, 20),
    "bubbles": ("进展气泡上限 · 0 为关闭", 10, 0, 10),
    "interval": ("气泡间隔 · 秒", 3, 3, 60),
    "lease": ("领取与续租 · 秒", 600, 60, 1800),
    "warn": ("未领取提醒 · 秒", 120, 30, 600),
    "hold": ("未领取隔离 · 秒", 300, 60, 1800),
}


def parse(s, f=None):
    values = {
        k: (s.start_limit if k == "max_active" else default)
        if f is None
        else int(f.get("cfg_" + k, ""))
        for k, (_, default, lo, hi) in SPEC.items()
    }
    if (
        any(not lo <= values[k] <= hi for k, (_, default, lo, hi) in SPEC.items())
        or values["warn"] >= values["hold"]
        or values["delay"] > values["window"]
    ):
        raise ValueError("invalid settings")
    return values
