from .config import CONFIG


def build_evidence(metric_items, trace_items, log_items, candidate_services, sources="metrics,logs,traces"):
    sources = set(s.strip() for s in sources.split(","))
    metrics = [
        {"id": f"M{i+1}", **item}
        for i, item in enumerate(metric_items[:15])
        if "metrics" in sources
    ]
    traces = [
        {"id": f"T{i+1}", **item}
        for i, item in enumerate(trace_items[:10])
        if "traces" in sources
    ]
    logs = [
        {"id": f"L{i+1}", **item}
        for i, item in enumerate(log_items[:15])
        if "logs" in sources
    ]
    evidence = {
        "candidate_services": sorted(set(candidate_services)),
        "metrics": metrics,
        "traces": traces,
        "logs": logs,
    }
    assert_no_leak(evidence)
    return evidence


def assert_no_leak(evidence):
    text = repr(evidence)
    forbidden = ("inject_time.txt", "ground_truth", "case_id")
    if any(word in text for word in forbidden):
        raise ValueError("Evidence pack contains prohibited ground-truth metadata")
