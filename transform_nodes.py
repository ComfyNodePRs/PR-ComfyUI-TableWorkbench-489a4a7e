"""Interactive table transforms. Input frames can safely feed multiple branches."""

import operator
from decimal import Decimal, InvalidOperation

import numpy as np
import pandas as pd
from pandas.api import types as pt
from comfy_api.latest import io

from .fields import parse_names, resolve_columns
from .i18n import language_input, localized, tr
from .duplicates import duplicate_rows


TABLE = io.Custom("PANDAS_DATAFRAME")
FIELDS_HELP = '多个字段用英文逗号分隔，例如 城市,销售额。含逗号或首尾空格的字段可写成 JSON 数组，如 ["门店,区域","金额"]。'


def _text(key, label, *, default="", tip=None, placeholder=None):
    return io.String.Input(key, display_name=label, default=default, tooltip=tip,
                           placeholder=placeholder, dynamic_prompts=False)


def _fields(label="字段", *, blank=None, key="columns"):
    return _text(key, label, tip=FIELDS_HELP + (blank or ""), placeholder="例如 城市,销售额")


def _choice(key, label, options, tip=None):
    return io.Combo.Input(key, options=options, display_name=label, tooltip=tip)


def _schema(cls, title, description, controls, outputs=("结果表",)):
    return io.Schema(
        node_id=cls.__name__, display_name=title, category="Table Workbench/Workbench Transforms",
        description=description, has_intermediate_output=True,
        inputs=[TABLE.Input("table", display_name="数据表"), *controls, language_input()],
        outputs=[TABLE.Output(display_name=name) for name in outputs],
    )


def _table_output(*frames):
    columns = [[str(c) for c in frame.columns[:2048]] for frame in frames]
    return io.NodeOutput(*frames, ui={"pandas_columns": columns})


def _real_numeric(series):
    return pt.is_numeric_dtype(series.dtype) and not (
        pt.is_bool_dtype(series.dtype) or pt.is_complex_dtype(series.dtype)
    )


def _numeric_columns(table, columns):
    if columns:
        invalid = [str(c) for c in columns if not _real_numeric(table[c])]
        if invalid:
            raise ValueError(tr(
                f"以下字段需要先转换为数值：{'、'.join(invalid)}",
                f"Convert these columns to numeric types first: {', '.join(invalid)}",
            ))
        return columns
    result = [c for c in table.columns if _real_numeric(table[c])]
    if not result:
        raise ValueError(tr(
            "表中没有可用的数值字段。请先转换字段类型。",
            "The table has no eligible numeric columns. Run Convert Column Types first.",
        ))
    return result


def _allow_fill_value(series, value):
    if isinstance(series.dtype, pd.CategoricalDtype) and value not in series.cat.categories:
        return series.cat.add_categories([value])
    if pt.is_integer_dtype(series.dtype):
        if isinstance(value, (float, np.floating)) and not float(value).is_integer():
            return series.astype("Float64")
        value = int(value)
        native = getattr(series.dtype, "numpy_dtype", series.dtype)
        bounds = np.iinfo(native)
        if not int(bounds.min) <= value <= int(bounds.max):
            present = series.dropna()
            low = min(value, int(present.min())) if not present.empty else value
            high = max(value, int(present.max())) if not present.empty else value
            if -(2**63) <= low and high <= 2**63 - 1:
                return series.astype("Int64")
            if 0 <= low and high <= 2**64 - 1:
                return series.astype("UInt64")
            raise ValueError(tr(
                f"填充值超出字段「{series.name}」可表示的整数范围。",
                f"The fill value is outside the integer range for column ‘{series.name}’.",
            ))
    return series


TRUE_VALUES = {"true", "1", "1.0", "yes", "y", "是", "真"}
FALSE_VALUES = {"false", "0", "0.0", "no", "n", "否", "假"}


def _parse_bool(value):
    text = str(value).strip().casefold()
    if text in TRUE_VALUES:
        return True
    if text in FALSE_VALUES:
        return False
    raise ValueError(tr(
        f"无法把「{value}」转换为布尔值，可使用 true/false、1/0 或 是/否。",
        f"Cannot convert ‘{value}’ to a Boolean. Use true/false, 1/0, or yes/no.",
    ))


def _scalar(series, value):
    dtype = series.dtype
    if isinstance(dtype, pd.CategoricalDtype):
        dtype = dtype.categories.dtype
    if pt.is_bool_dtype(dtype):
        return _parse_bool(value)
    if pt.is_numeric_dtype(dtype):
        try:
            return pd.to_numeric(value, errors="raise")
        except (ValueError, TypeError) as exc:
            raise ValueError(tr(
                f"「{value}」无法作为字段「{series.name}」的数值。",
                f"‘{value}’ is not a valid number for column ‘{series.name}’.",
            )) from exc
    if pt.is_datetime64_any_dtype(dtype):
        stamp = pd.Timestamp(value)
        zone = getattr(dtype, "tz", None)
        if zone is not None:
            return stamp.tz_localize(zone) if stamp.tzinfo is None else stamp.tz_convert(zone)
        if stamp.tzinfo is not None:
            raise ValueError(tr(
                f"字段「{series.name}」不含时区，请使用本地日期时间。",
                f"Column ‘{series.name}’ has no time zone. Use a timezone-naive datetime.",
            ))
        return stamp
    if pt.is_timedelta64_dtype(dtype):
        return pd.Timedelta(value)
    return value


class PandasSelectColumns(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return _schema(cls, "选择与排列字段", "按填写的顺序提取字段，或移除列出的字段。", [
            _choice("action", "操作", ["保留所选字段", "移除所选字段"]),
            _fields(),
        ])

    @classmethod
    @localized
    def execute(cls, table, action, columns):
        names = resolve_columns(table, columns)
        result = table.drop(columns=names) if action == "移除所选字段" else table.loc[:, names]
        return _table_output(result.copy())


class PandasRenameColumns(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return _schema(cls, "重命名字段", "按位置一一对应。可以同时重命名多个字段，也支持交换两个字段名。", [
            _fields("原字段"),
            _text("new_names", "新字段", tip=FIELDS_HELP, placeholder="原字段与新字段数量须一致"),
        ])

    @classmethod
    @localized
    def execute(cls, table, columns, new_names):
        old = resolve_columns(table, columns)
        new = parse_names(new_names)
        if len(old) != len(new):
            raise ValueError(tr(
                f"原字段有 {len(old)} 个，新字段有 {len(new)} 个，请逐一对应。",
                f"There are {len(old)} original columns and {len(new)} new names. Enter one new name per column.",
            ))
        result = table.rename(columns=dict(zip(old, new)))
        if len(set(map(str, result.columns))) != len(result.columns):
            raise ValueError(tr(
                "新名称与其他字段重名，请为每个字段使用唯一名称。",
                "A new name conflicts with another column. Use a unique name for every column.",
            ))
        return _table_output(result)


COMPARISONS = {"等于": operator.eq, "不等于": operator.ne, "大于": operator.gt,
               "大于等于": operator.ge, "小于": operator.lt, "小于等于": operator.le}
FILTERS = [*COMPARISONS, "区间内（含边界）", "包含文本", "以文本开头", "以文本结尾", "为空", "非空"]


class PandasFilterRows(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return _schema(cls, "条件筛选", "两路分别输出满足条件的行与其余行。比较使用字段类型，文本匹配按字面值并区分大小写。", [
            _text("column", "字段", tip="填写一个准确的字段名。"),
            _choice("condition", "条件", FILTERS),
            _text("value", "比较值 / 下限"),
            _text("upper", "区间上限", tip="仅区间条件使用。"),
        ], ("符合条件", "其余行"))

    @classmethod
    @localized
    def execute(cls, table, column, condition, value, upper):
        # A single field widget accepts exact names, including commas.
        name = _single_column(table, column)
        series = table[name]
        if condition == "为空":
            mask = series.isna()
        elif condition == "非空":
            mask = series.notna()
        elif condition in ("包含文本", "以文本开头", "以文本结尾"):
            text = series.astype("string").str
            if condition == "包含文本":
                mask = text.contains(value, regex=False, na=False)
            elif condition == "以文本开头":
                mask = text.startswith(value, na=False)
            else:
                mask = text.endswith(value, na=False)
        elif condition == "区间内（含边界）":
            lower, limit = _scalar(series, value), _scalar(series, upper)
            if lower > limit:
                raise ValueError(tr(
                    "区间下限不能大于上限。",
                    "The lower bound cannot exceed the upper bound.",
                ))
            mask = series.between(lower, limit, inclusive="both") & series.notna()
        else:
            if condition not in COMPARISONS:
                raise ValueError(tr(
                    f"未知比较条件：{condition}",
                    f"Unknown comparison condition: {condition}",
                ))
            mask = COMPARISONS[condition](series, _scalar(series, value)) & series.notna()
        mask = mask.fillna(False)
        return _table_output(table.loc[mask].copy(), table.loc[~mask].copy())


def _single_column(table, text):
    matches = [c for c in table.columns if str(c) == text]
    if len(matches) != 1:
        raise ValueError(tr(
            f"请填写表中唯一的字段名，「{text}」匹配到 {len(matches)} 列。",
            f"Enter an exact, unique column name. ‘{text}’ matched {len(matches)} columns.",
        ))
    return matches[0]


class PandasSortRows(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return _schema(cls, "多字段排序", "第一个字段优先级最高。可单独指定降序字段，其他字段升序。", [
            _fields("排序字段"),
            _fields("其中降序的字段", key="descending", blank="留空表示全部升序。"),
            _choice("null_position", "缺失值位置", ["排在最后", "排在最前"]),
        ])

    @classmethod
    @localized
    def execute(cls, table, columns, descending, null_position):
        names = resolve_columns(table, columns)
        reverse = set(resolve_columns(table, descending, allow_empty=True))
        if not reverse.issubset(names):
            raise ValueError(tr(
                "降序字段须包含在排序字段中。",
                "Each descending column must also be listed under Sort by.",
            ))
        return _table_output(table.sort_values(
            names, ascending=[k not in reverse for k in names], kind="stable",
            na_position="first" if null_position == "排在最前" else "last",
        ))


MISSING_ACTIONS = [
    "删除含缺失值的行", "删除所选字段全为空的行", "填入指定值", "填入均值", "填入中位数",
    "填入众数", "用上一行填充", "用下一行填充",
]


class PandasHandleMissing(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return _schema(cls, "处理缺失值", "对所选字段删除缺失行或逐列填充。全空列缺少可计算的统计量，保留为空。", [
            _choice("action", "处理方式", MISSING_ACTIONS),
            _fields(blank="留空作用于全部字段；均值和中位数默认只处理数值字段。"),
            _text("value", "指定值", tip="按字段类型解释，文本字段允许填入空字符串。"),
        ])

    @classmethod
    @localized
    def execute(cls, table, action, columns, value):
        names = resolve_columns(table, columns, allow_empty=True)
        if action in ("填入均值", "填入中位数"):
            names = _numeric_columns(table, names)
        else:
            names = names or list(table.columns)
        if action in MISSING_ACTIONS[:2]:
            how = "any" if action == MISSING_ACTIONS[0] else "all"
            return _table_output(table.dropna(how=how, subset=names).copy())
        result = table.copy()
        for col in names:
            s = table[col]
            if not s.hasnans:
                continue
            if action == "用上一行填充":
                result[col] = s.ffill()
            elif action == "用下一行填充":
                result[col] = s.bfill()
            else:
                if action == "填入指定值":
                    fill = _scalar(s, value)
                elif action == "填入均值":
                    fill = s.mean()
                elif action == "填入中位数":
                    fill = s.median()
                elif action == "填入众数":
                    modes = s.mode(dropna=True)
                    if modes.empty:
                        continue
                    fill = modes.iloc[0]
                else:
                    raise ValueError(tr(
                        f"未知的缺失值操作：{action}",
                        f"Unknown action for missing values: {action}",
                    ))
                if pd.api.types.is_scalar(fill) and pd.isna(fill):
                    continue
                s = _allow_fill_value(s, fill)
                result[col] = s.fillna(fill)
        return _table_output(result)


class PandasDeduplicate(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return _schema(cls, "重复行处理", "比较指定字段的组合。第二路输出被剔除的原始行，便于核查。", [
            _fields("判重字段", blank="留空按整行判重。"),
            _choice("keep", "重复组保留", ["第一行", "最后一行", "全部移除"]),
        ], ("保留行", "剔除行"))

    @classmethod
    @localized
    def execute(cls, table, columns, keep):
        names = resolve_columns(table, columns, allow_empty=True)
        keep_mode = {"第一行": "first", "最后一行": "last", "全部移除": False}[keep]
        duplicate = duplicate_rows(table[names] if names else table, keep_mode)
        return _table_output(table.loc[~duplicate].copy(), table.loc[duplicate].copy())


def _parse_int(value):
    if isinstance(value, (bool, np.bool_)):
        return int(value)
    try:
        number = Decimal(str(value))
        if (number.is_finite() and -(2**63) <= number <= 2**63 - 1
                and number == number.to_integral_value()):
            return int(number)
    except (InvalidOperation, ValueError):
        pass
    raise ValueError(tr(
        f"「{value}」无法转换成 64 位整数。",
        f"Cannot convert ‘{value}’ to a 64-bit integer.",
    ))


def _parse_elements(series, parse, dtype, errors):
    values = []
    for value, missing in zip(series, series.isna()):
        if missing:
            values.append(pd.NA)
            continue
        try:
            values.append(parse(value))
        except (ValueError, TypeError):
            if errors == "raise":
                raise
            values.append(pd.NA)
    return pd.Series(values, dtype=dtype, index=series.index)


TARGET_TYPES = {
    "小数": "Float", "整数": "Integer", "文本": "Text",
    "日期时间（UTC）": "Datetime (UTC)", "布尔": "Boolean", "分类": "Categorical",
}


class PandasConvertTypes(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return _schema(cls, "转换字段类型", "批量转换字段，整数和布尔字段可以同时保存缺失值。日期时间统一输出 UTC。", [
            _fields(),
            _choice("target", "目标类型", list(TARGET_TYPES)),
            _choice("invalid", "无效值", ["报错并指出字段", "设为缺失"]),
            _text("date_format", "日期格式", tip="仅日期转换使用。留空自动解析；可指定 %Y-%m-%d 或 %d/%m/%Y。"),
        ])

    @classmethod
    @localized
    def execute(cls, table, columns, target, invalid, date_format):
        names = resolve_columns(table, columns)
        result = table.copy()
        errors = "coerce" if invalid == "设为缺失" else "raise"
        for col in names:
            series = table[col]
            try:
                if target == "文本":
                    values = series.astype("string")
                elif target == "分类":
                    values = series.astype("category")
                elif target == "整数":
                    values = _parse_elements(series, _parse_int, "Int64", errors)
                elif target == "小数":
                    values = pd.to_numeric(series, errors=errors).astype("Float64")
                elif target == "日期时间（UTC）":
                    # Treat flat-file numeric dates (e.g. 20240101) as text.
                    values = pd.to_datetime(series.astype("string"), format=date_format or "mixed",
                                            errors=errors, utc=True)
                elif target == "布尔":
                    values = _parse_elements(series, _parse_bool, "boolean", errors)
                else:
                    raise ValueError(tr(f"未知目标类型：{target}", f"Unknown target type: {target}"))
            except (ValueError, TypeError, OverflowError) as exc:
                raise ValueError(tr(
                    f"字段「{col}」转换为{target}失败：{exc}",
                    f"Could not convert column ‘{col}’ to {TARGET_TYPES.get(target, target)}: {exc}",
                )) from exc
            result[col] = values
        return _table_output(result)


class PandasOutlierTreatment(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return _schema(cls, "异常值处理 · IQR", "逐列以有限数值计算四分位距。任一字段超界即为异常行。正负无穷视为异常，缺失值独立处理。", [
            _fields("检测字段", blank="留空检测所有数值字段。"),
            _choice("action", "处理方式", ["添加标记列", "剔除异常行", "将异常值设为缺失", "截尾至上下界"]),
            io.Float.Input("factor", display_name="IQR 倍数", default=1.5, min=0, max=100, step=0.1,
                           tooltip="下界 = Q1 − 倍数 × IQR；上界 = Q3 + 倍数 × IQR。"),
            _text("flag_name", "标记列名", default="是否异常", tip="仅添加标记时使用。"),
        ], ("处理后", "异常原始行"))

    @classmethod
    @localized
    def execute(cls, table, columns, action, factor, flag_name):
        names = _numeric_columns(table, resolve_columns(table, columns, allow_empty=True))
        if not np.isfinite(factor) or factor < 0:
            raise ValueError(tr(
                "IQR 倍数应为非负有限数值。",
                "The IQR multiplier must be a finite, nonnegative number.",
            ))
        flagged = pd.Series(False, index=table.index)
        result = table.copy()
        for col in names:
            s = table[col]
            finite = np.isfinite(s).fillna(False)
            outliers = ~finite & s.notna()
            bounds = s.loc[finite].quantile([0.25, 0.75])
            low = high = None
            if bounds.notna().all():
                q1, q3 = bounds.iloc[0], bounds.iloc[1]
                spread = factor * (q3 - q1)
                low, high = q1 - spread, q3 + spread
                outliers = outliers | ((s < low) | (s > high)).fillna(False)
            flagged |= outliers
            if not outliers.any():
                continue
            if action == "将异常值设为缺失":
                result[col] = s.mask(outliers)
            elif action == "截尾至上下界":
                if low is None:
                    raise ValueError(tr(
                        f"字段「{col}」没有有限值，无法计算截尾边界。",
                        f"Column ‘{col}’ has no finite values from which to calculate clipping bounds.",
                    ))
                values = s
                if pt.is_integer_dtype(s.dtype):
                    # Nullable integers cannot accept fractional Tukey fences.
                    values = s.astype("Float64")
                result[col] = values.clip(lower=low, upper=high)
        if action == "添加标记列":
            if not flag_name.strip() or flag_name in map(str, table.columns):
                raise ValueError(tr(
                    "请为标记列填写尚未使用的名称。",
                    "Choose an unused name for the flag column.",
                ))
            result[flag_name] = flagged
        elif action == "剔除异常行":
            result = result.loc[~flagged].copy()
        return _table_output(result, table.loc[flagged].copy())


class PandasTextClean(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return _schema(cls, "整理文本", "逐列处理文本并保留缺失值。所选字段将转换为 pandas 文本类型。", [
            _fields(),
            _choice("action", "操作", ["去除首尾空白", "合并连续空白", "空白文本设为缺失", "转为小写", "转为大写", "替换指定文本"]),
            _text("find", "查找文本", tip="仅替换时使用，按字面值匹配。"),
            _text("replace", "替换为", tip="替换为空字符串即可删除匹配文本。"),
        ])

    @classmethod
    @localized
    def execute(cls, table, columns, action, find, replace):
        names = resolve_columns(table, columns)
        result = table.copy()
        for col in names:
            s = table[col].astype("string")
            if action == "去除首尾空白":
                values = s.str.strip()
            elif action == "合并连续空白":
                values = s.str.replace(r"\s+", " ", regex=True).str.strip()
            elif action == "空白文本设为缺失":
                values = s.mask(s.str.strip().eq(""))
            elif action == "转为小写":
                values = s.str.lower()
            elif action == "转为大写":
                values = s.str.upper()
            elif action == "替换指定文本":
                if not find:
                    raise ValueError(tr("请填写要查找的文本。", "Enter the text to find."))
                values = s.str.replace(find, replace, regex=False)
            else:
                raise ValueError(tr(f"未知文本操作：{action}", f"Unknown text action: {action}"))
            result[col] = values
        return _table_output(result)


class PandasSampleRows(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return _schema(cls, "取行与抽样", "提取前几行、后几行，或进行可复现的无放回随机抽样。行数超过表长时取全部。", [
            _choice("mode", "方式", ["前 N 行", "后 N 行", "随机 N 行"]),
            io.Int.Input("count", display_name="行数", default=10, min=0, max=2147483647),
            io.Int.Input("seed", display_name="随机种子", default=42, min=0, max=4294967295),
        ])

    @classmethod
    @localized
    def execute(cls, table, mode, count, seed):
        if mode == "随机 N 行":
            result = table.sample(n=min(count, len(table)), random_state=seed)
        elif mode == "后 N 行":
            result = table.tail(count)
        else:
            result = table.head(count)
        return _table_output(result.copy())


def _new_field(table, name):
    if not name.strip() or name in map(str, table.columns):
        raise ValueError(tr(
            "结果字段名须非空且与现有字段区分。",
            "The result column needs a nonempty name that differs from every existing column.",
        ))


class PandasCalculateColumn(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return _schema(cls, "计算新字段", "逐行进行加、减、乘、除，结果写入新的 64 位浮点字段。遇缺失值或分母为零时留空。", [
            _text("column", "左侧数值字段"),
            _choice("operation", "运算", ["加", "减", "乘", "除"]),
            _choice("source", "右侧取值", ["另一字段", "固定数值"]),
            _text("operand", "右侧字段名 / 固定数值"),
            _text("new_name", "结果字段名", default="计算结果"),
        ])

    @classmethod
    @localized
    def execute(cls, table, column, operation, source, operand, new_name):
        _new_field(table, new_name)
        left_name = _single_column(table, column)
        _numeric_columns(table, [left_name])
        left = table[left_name].astype("Float64")
        if source == "另一字段":
            right_name = _single_column(table, operand)
            _numeric_columns(table, [right_name])
            right = table[right_name].astype("Float64")
        else:
            try:
                right = float(operand)
            except ValueError as exc:
                raise ValueError(tr(
                    f"固定数值「{operand}」无法解析。",
                    f"Cannot parse ‘{operand}’ as a numeric constant.",
                )) from exc
            if not np.isfinite(right):
                raise ValueError(tr("固定数值须为有限数值。", "The constant must be a finite number."))
        ops = {"加": operator.add, "减": operator.sub, "乘": operator.mul, "除": operator.truediv}
        with np.errstate(divide="ignore", invalid="ignore", over="ignore"):
            values = ops[operation](left, right)
        result = table.copy()
        result[new_name] = values.mask(~np.isfinite(values))
        return _table_output(result)


class PandasDatePart(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return _schema(cls, "提取日期字段", "从日期时间列提取年、月、星期等，可接入分组汇总。文本日期请先用转换字段类型节点解析。", [
            _text("column", "日期时间字段"),
            _choice("part", "提取内容", ["年月（YYYY-MM）", "日期（YYYY-MM-DD）", "年", "季度", "月", "日", "星期（一至日为 1 至 7）", "小时"]),
            _text("zone", "显示时区", tip="留空使用字段自身时区。有时区的数据会转换至所填时区，例如 Asia/Shanghai。"),
            _text("new_name", "结果字段名", default="年月"),
        ])

    @classmethod
    @localized
    def execute(cls, table, column, part, zone, new_name):
        _new_field(table, new_name)
        series = table[_single_column(table, column)]
        if not pt.is_datetime64_any_dtype(series.dtype):
            raise ValueError(tr(
                f"「{column}」需要日期时间类型，可先使用「转换字段类型」。",
                f"Column ‘{column}’ must contain datetimes. Run Convert Column Types first.",
            ))
        if zone.strip():
            try:
                if series.dt.tz is None:
                    series = series.dt.tz_localize(zone.strip())
                else:
                    series = series.dt.tz_convert(zone.strip())
            except (KeyError, ValueError) as exc:
                raise ValueError(tr(
                    f"无法使用时区「{zone}」：{exc}",
                    f"Cannot use the time zone ‘{zone}’: {exc}",
                )) from exc
        dt = series.dt
        if part == "年月（YYYY-MM）":
            values = dt.strftime("%Y-%m").astype("string")
        elif part == "日期（YYYY-MM-DD）":
            values = dt.strftime("%Y-%m-%d").astype("string")
        elif part == "星期（一至日为 1 至 7）":
            values = (dt.dayofweek + 1).astype("Int64")
        else:
            parts = {"年": "year", "季度": "quarter", "月": "month", "日": "day", "小时": "hour"}
            values = getattr(dt, parts[part]).astype("Int64")
        result = table.copy()
        result[new_name] = values
        return _table_output(result)


NODE_CLASSES = [
    PandasSelectColumns, PandasRenameColumns, PandasFilterRows, PandasSortRows,
    PandasHandleMissing, PandasDeduplicate, PandasConvertTypes,
    PandasOutlierTreatment, PandasTextClean, PandasSampleRows,
    PandasCalculateColumn, PandasDatePart,
]
