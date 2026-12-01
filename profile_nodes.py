import math

import numpy as np
import pandas as pd
from pandas.api import types as ptypes

from comfy_api.latest import io

from .duplicates import cell_key, duplicate_rows
from .i18n import language_input, localized, tr


DataFrame = io.Custom("PANDAS_DATAFRAME")
COLUMN_WINDOW = 64


def display_value(value, limit=180):
    if pd.api.types.is_scalar(value) and pd.isna(value):
        return None
    text = str(value)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def preview(frame, offsets):
    return [
        [int(pos) + 1, display_value(frame.index[pos]), *map(display_value, values)]
        for pos, values in zip(offsets, frame.iloc[offsets].itertuples(index=False, name=None))
    ] if len(frame.columns) else [[int(pos) + 1, display_value(frame.index[pos])] for pos in offsets]


def column_counts(valid):
    try:
        return valid.value_counts(sort=False)
    except TypeError:
        return valid.map(cell_key).value_counts(sort=False)


def numeric_profile(series, factor):
    values = series.to_numpy(dtype=np.float64, na_value=np.nan)
    finite = np.isfinite(values)
    clean = values[finite]
    stats = {"count": int(clean.size), "infinite": int(np.isinf(values).sum())}
    outliers = np.isinf(values)
    if not clean.size:
        stats["outliers"] = int(outliers.sum())
        stats["examples"] = [[int(i) + 1, display_value(series.iloc[i])] for i in np.flatnonzero(outliers)[:8]]
        return stats
    with np.errstate(over="ignore", invalid="ignore", divide="ignore"):
        # Scaling at float64 extremes keeps interpolation, variance and histogram edges finite.
        magnitude = np.abs(clean).max()
        scale = magnitude if magnitude > 1e150 or 0 < magnitude < 1e-150 else 1.0
        scaled = clean / scale
        minimum, q1, median, q3, maximum = np.quantile(scaled, [0, .25, .5, .75, 1])
        iqr = q3 - q1
        low, high = q1 - factor * iqr, q3 + factor * iqr
        outliers[finite] = (scaled < low) | (scaled > high)
        count = int(outliers.sum())
        for name, value in (("min", minimum), ("q1", q1), ("median", median), ("q3", q3),
                            ("max", maximum), ("mean", scaled.mean()), ("low", low), ("high", high)):
            value *= scale
            stats[name] = float(value) if math.isfinite(value) else None
        stats["std"] = None
        if len(clean) > 1:
            std = scaled.std(ddof=1) * scale
            stats["std"] = float(std) if math.isfinite(std) else None
        stats["outliers"] = count
        stats["examples"] = [[int(i) + 1, display_value(series.iloc[i])] for i in np.flatnonzero(outliers)[:8]]
        if minimum == maximum:
            stats["hist"] = [int(clean.size)]
        elif np.isfinite(maximum - minimum):
            edges = np.unique(np.linspace(minimum, maximum, 11))
            stats["hist"] = np.histogram(scaled, bins=edges)[0].tolist() if len(edges) > 1 else []
    return stats


def column_profile(series, name, position, factor, missing):
    valid = series.dropna()
    numeric = (ptypes.is_numeric_dtype(series.dtype) and not ptypes.is_bool_dtype(series.dtype)
               and not ptypes.is_complex_dtype(series.dtype) and not ptypes.is_timedelta64_dtype(series.dtype))
    field = {"name": name, "position": position, "dtype": str(series.dtype), "missing": missing,
             "sample": display_value(valid.iloc[0]) if len(valid) else None}
    if numeric:
        field["unique"] = int(valid.nunique())
        field["stats"] = numeric_profile(series, factor)
    else:
        counts = column_counts(valid)
        counts = counts[counts > 0]
        field["unique"] = len(counts)
        top = counts.reset_index(drop=True).nlargest(3)
        field["top"] = [[display_value(counts.index[i], 80), int(v)] for i, v in top.items()]
    return field


def build_profile(table, first_column=1, first_row=1, preview_rows=40, iqr_factor=1.5):
    if not isinstance(table, pd.DataFrame):
        raise ValueError(tr("数据体检需要连接 Pandas 数据表。", "Connect a pandas DataFrame to the data inspector."))
    rows, cols = table.shape
    c0 = max(0, int(first_column) - 1)
    r0 = max(0, int(first_row) - 1)
    if (cols and c0 >= cols) or (rows and r0 >= rows):
        raise ValueError(tr(f"起始位置超出数据范围。当前有 {rows} 行、{cols} 列，序号从 1 开始。",
                            f"The starting position is out of range for a {rows} × {cols} table. Positions start at 1."))
    count = int(preview_rows)
    if not 1 <= count <= 200 or not math.isfinite(iqr_factor) or iqr_factor < 0:
        raise ValueError(tr("预览行数应在 1 至 200 之间，IQR 倍数须为非负有限数。",
                            "Preview rows must be between 1 and 200. The IQR multiplier must be finite and non-negative."))
    window = table.iloc[:, c0:c0 + COLUMN_WINDOW]
    dup = duplicate_rows(table).to_numpy()
    missing_total = 0
    profiles = []
    for i in range(cols):
        series = table.iloc[:, i]
        missing = int(series.isna().sum())
        missing_total += missing
        if c0 <= i < c0 + COLUMN_WINDOW:
            name = display_value(table.columns[i])
            field = column_profile(series, "〈空列名〉" if name is None else name, i + 1, iqr_factor, missing)
            if name is None:
                field["unnamed"] = True
            profiles.append(field)
    memory = int(table.memory_usage(index=True, deep=True).sum())
    return {"rows": rows, "cols": cols, "missing": missing_total, "duplicates": int(dup.sum()),
            "memory": memory, "firstColumn": c0 + 1, "firstRow": r0 + 1,
            "fields": profiles, "factor": iqr_factor,
            "preview": preview(window, list(range(r0, min(r0 + count, rows)))),
            "duplicateRows": preview(window, np.flatnonzero(dup)[:min(count, 50)].tolist())}


class PandasInspect(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="PandasInspect", display_name="数据体检工具箱", category="Table Workbench/Workbench Inspection",
            description="运行后可在节点内切换数据预览、字段、缺失、分布、IQR 异常与重复记录。",
            is_output_node=True,
            inputs=[DataFrame.Input("table", display_name="数据表"),
                    io.Int.Input("first_column", display_name="明细起始列", default=1, min=1, max=2147483647,
                                 tooltip="从 1 开始，每次最多展示 64 列。表头指标始终统计全表。"),
                    io.Int.Input("first_row", display_name="预览起始行", default=1, min=1, max=2147483647),
                    io.Int.Input("preview_rows", display_name="预览行数", default=40, min=1, max=200),
                    io.Float.Input("iqr_factor", display_name="IQR 异常倍数", default=1.5, min=0.0, max=100.0, step=0.1),
                    language_input()],
            outputs=[DataFrame.Output("table", display_name="数据表"), io.String.Output("summary", display_name="体检摘要")],
        )

    @classmethod
    @localized
    def execute(cls, table, first_column=1, first_row=1, preview_rows=40, iqr_factor=1.5):
        report = build_profile(table, first_column, first_row, preview_rows, iqr_factor)
        summary = tr(
            "{rows:,} 行 × {cols:,} 列，缺失单元格 {missing:,} 个，整行重复 {duplicates:,} 行（首条保留）。",
            "Rows: {rows:,} · Columns: {cols:,} · Missing cells: {missing:,} · Duplicate rows after the first: {duplicates:,}.",
        ).format(**report)
        return io.NodeOutput(table, summary, ui={"pandas_profile": [report],
                                                "pandas_columns": [[str(col) for col in table.columns[:2048]]]})
