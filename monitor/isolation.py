"""Bounded isolation-band settings; no machine or geometry dependencies."""


def validate_isolation_passes(value=1):
    """Only the two supported, reviewed toolpath modes are accepted."""
    if type(value) is not int or value not in (1, 2):
        raise ValueError("Izolacja: wybierz 1 lub 2 przejazdy.")
    return value


def validate_isolation_overlap(passes, percent):
    allowed = (50, 75) if passes == 2 else (0,)
    if type(percent) is not int or percent not in allowed:
        raise ValueError("Izolacja: wybierz zakładkę 50% lub 75% dla dwóch przejazdów.")
    return percent


def isolation_settings(data):
    """Normalize requests and CAM records from before overlap was configurable."""
    passes = validate_isolation_passes(data.get("isolationPasses", 1))
    overlap = validate_isolation_overlap(
        passes, data.get("isolationOverlapPercent", 50 if passes == 2 else 0))
    return {"isolationPasses": passes, "isolationOverlapPercent": overlap}
