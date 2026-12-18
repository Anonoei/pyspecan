"""Settings that only some value of another setting uses (a trigger's mask under the mask mode, the tracking headroom under the
tracking gain modes): `when` is `(key, *values)`. The server decides which are in use, so each view only greys out what it is
told is `inactive`"""


def applies(when, values: dict) -> bool:
    """`when` holds for `values`; no `when`, or a setting that is not there, applies"""
    return not when or when[0] not in values or str(values[when[0]]) in [str(v) for v in when[1:]]


def inactive(when, values: dict, labels: dict | None = None) -> str | None:
    """Why a control with `when` is not used now (None when it is): `Used when Trigger is edge or mask`"""
    if applies(when, values):
        return None
    label = (labels or {}).get(when[0], when[0])
    return f"Used when {label} is {' or '.join(str(v) for v in when[1:])}"
