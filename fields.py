"""Column selection syntax shared by the Pandas nodes."""

import csv
import io
import json

from .i18n import tr


def parse_names(text, *, allow_empty=False):
    """Read a comma-separated list or a JSON array of exact string names."""
    if not text or not text.strip():
        if allow_empty:
            return []
        raise ValueError(tr("请填写至少一个字段名。", "Enter at least one column name."))
    if text.lstrip().startswith("["):
        try:
            names = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ValueError(tr(
                f"字段数组的 JSON 格式有误：{exc.msg}",
                f"Invalid JSON in the column list: {exc.msg}",
            )) from exc
        if not isinstance(names, list) or any(not isinstance(name, str) for name in names):
            raise ValueError(tr(
                '字段数组须由字符串组成，例如 ["销售额", "客户 ID"]。',
                'The column list must be an array of strings, e.g. ["Sales", "Customer ID"].',
            ))
    else:
        try:
            rows = csv.reader(io.StringIO(text), strict=True, skipinitialspace=True)
            names = [name.strip() for row in rows for name in row]
        except csv.Error as exc:
            raise ValueError(tr(
                f"字段列表格式有误：{exc}",
                f"Could not parse the column list: {exc}",
            )) from exc
    if not names and not allow_empty:
        raise ValueError(tr("请填写至少一个字段名。", "Enter at least one column name."))
    if any(not name for name in names):
        raise ValueError(tr(
            "字段列表含有空名称，请检查多余的逗号。",
            "The column list contains an empty name. Check for extra commas.",
        ))
    if len(names) != len(set(names)):
        raise ValueError(tr("字段列表含有重复名称。", "The column list contains duplicate names."))
    return names


def resolve_columns(table, text, *, allow_empty=False):
    names = parse_names(text, allow_empty=allow_empty)
    labels = {}
    for column in table.columns:
        labels.setdefault(str(column), []).append(column)
    selected = []
    for name in names:
        matches = labels.get(name, [])
        if not matches:
            preview = tr("、", ", ").join(map(str, table.columns[:10])) or tr("（空表）", "(empty table)")
            raise ValueError(tr(
                f"找不到字段「{name}」。现有字段示例：{preview}",
                f"Column ‘{name}’ was not found. Available columns include {preview}.",
            ))
        if len(matches) != 1:
            raise ValueError(tr(
                f"字段名「{name}」与多列匹配，请先将源表列名设为唯一。",
                f"Multiple columns match ‘{name}’. Give each source column a unique name first.",
            ))
        selected.append(matches[0])
    return selected
