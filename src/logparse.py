import re
import pandas as pd


def mask(text: str) -> str:
    text = re.sub(r"\b[0-9a-fA-F]{8,}\b", "<ID>", str(text))
    text = re.sub(r"\b\d+\b", "<NUM>", text)
    text = re.sub(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", "<IP>", text)
    return re.sub(r"\s+", " ", text).strip()


def template_changes(logs: pd.DataFrame, alert_time: float, limit: int = 15) -> list[dict]:
    if logs.empty:
        return []
    df = logs.copy()
    df["_template"] = df["message"].map(mask)
    before = df[df["_time"] < alert_time].copy()
    after = df[(df["_time"] >= alert_time) & (df["_time"] <= alert_time + 300)].copy()
    before["_minute"] = ((before["_time"] - alert_time) // 60).astype(int)
    after["_minute"] = ((after["_time"] - alert_time) // 60).astype(int)
    before_counts = before.groupby(["service", "_template"]).size()
    after_counts = after.groupby(["service", "_template"]).size()
    changes = []
    for key in set(before_counts.index) | set(after_counts.index):
        a = float(after_counts.get(key, 0))
        b = float(before_counts.get(key, 0))
        ratio = (a + 1) / (b + 1)
        template = str(key[1])
        error = any(word in template.lower() for word in ("error", "timeout", "refused", "fail", "exception"))
        if a >= 3 and (ratio >= 5 or error):
            changes.append({"service": key[0], "template": template, "before": int(b), "after": int(a), "ratio": ratio})
    changes.sort(key=lambda x: (x["ratio"] + (5 if "error" in x["template"].lower() else 0)), reverse=True)
    return changes[:limit]
