from collections.abc import Mapping

import numpy as np
import pandas as pd


def cell_key(value):
    """Keep structured JSON values distinct from strings when comparing rows."""
    if isinstance(value, Mapping):
        return (dict, frozenset((cell_key(k), cell_key(v)) for k, v in value.items()))
    if isinstance(value, np.ndarray):
        return (np.ndarray, value.shape, cell_key(value.tolist()))
    if isinstance(value, (list, tuple)):
        return (type(value), tuple(cell_key(v) for v in value))
    if isinstance(value, (set, frozenset)):
        return (set, frozenset(cell_key(v) for v in value))
    return value


def duplicate_rows(frame, keep="first"):
    if not len(frame.columns):
        return pd.Series(0, index=frame.index, dtype="int8").duplicated(keep=keep)
    try:
        return frame.duplicated(keep=keep)
    except TypeError:
        keys = {i: frame.iloc[:, i].map(cell_key) for i in range(len(frame.columns))}
        return pd.DataFrame(keys, index=frame.index).duplicated(keep=keep)
