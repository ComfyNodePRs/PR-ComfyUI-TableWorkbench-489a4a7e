from io import StringIO

import pandas as pd
from comfy_api.latest import io

from .fields import resolve_columns
from .i18n import language_input, localized, tr


Table = io.Custom("PANDAS_DATAFRAME")
JOIN_TYPES = {"左连接": "left", "内连接": "inner", "全外连接": "outer", "右连接": "right"}
VALIDATION = {"不限": None, "一对一": "1:1", "多对一（右键唯一）": "m:1", "一对多（左键唯一）": "1:m"}
AGGREGATIONS = {
    "行数": "size", "求和": "sum", "平均值": "mean", "中位数": "median",
    "最小值": "min", "最大值": "max", "非空数量": "count", "不同值数量": "nunique",
    "标准差（样本）": "std",
}
FIELD_HELP = '多个列名用逗号分隔。含逗号的列名可写成 JSON 数组，如 ["省,市","月份"]。'


def field_input(name, label, hint=""):
    return io.String.Input(name, display_name=label, default="", dynamic_prompts=False, tooltip=hint + FIELD_HELP)


def table_schema(cls, name, category, inputs, description):
    return io.Schema(
        node_id=cls.__name__, display_name=name, category=f"Table Workbench/{category}",
        inputs=[*inputs, language_input()], outputs=[Table.Output(display_name="数据表")], description=description,
        has_intermediate_output=True,
    )


def table_output(frame):
    return io.NodeOutput(frame, ui={"pandas_columns": [[str(c) for c in frame.columns[:2048]]]})


class PandasPasteTable(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return table_schema(cls, "粘贴表格", "Workbench Files", [
            io.Combo.Input("delimiter", display_name="分隔符", options=["逗号", "制表符", "分号"]),
            io.String.Input("content", display_name="表格内容", multiline=True, dynamic_prompts=False,
                            default="城市,销售额\n杭州,120\n上海,160",
                            tooltip="第一行是字段名。从 Excel 复制时选择制表符。"),
            io.Boolean.Input("as_text", display_name="按文本读入（保留前导零）", default=False),
        ], "在节点中直接编辑 CSV，或从 Excel 复制一块含表头的区域。")

    @classmethod
    @localized
    def execute(cls, delimiter, content, as_text=False):
        if not content.strip():
            raise ValueError(tr("请粘贴至少一行表头。", "Paste at least a header row."))
        sep = {"逗号": ",", "制表符": "\t", "分号": ";"}[delimiter]
        frame = pd.read_csv(StringIO(content.lstrip("\ufeff")), sep=sep,
                            dtype="string" if as_text else None)
        return table_output(frame)


class PandasMerge(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return table_schema(cls, "按键合并两表", "Workbench Joins and Summaries", [
            Table.Input("left", display_name="左表"), Table.Input("right", display_name="右表"),
            field_input("left_keys", "左表关联键", "两边均留空时，使用唯一同名列。"),
            field_input("right_keys", "右表关联键", "留空时沿用左键名称。"),
            io.Combo.Input("how", display_name="连接方式", options=list(JOIN_TYPES)),
            io.Combo.Input("validate", display_name="键唯一性校验", options=list(VALIDATION),
                           tooltip="为订单匹配客户资料时，选“多对一”可发现重复的客户编号。"),
            io.Boolean.Input("indicator", display_name="添加匹配来源列", default=False,
                             tooltip="标明该行来自左表、右表或双方。"),
        ], "按一个或多个字段匹配。按顺序配对左右键。与 pandas 一致，两侧空键也可匹配，多对多匹配会增加行数。")

    @classmethod
    @localized
    def execute(cls, left, right, left_keys, right_keys, how, validate, indicator=False):
        if not left_keys.strip() and not right_keys.strip():
            common = left.columns.intersection(right.columns, sort=False).tolist()
            if len(common) != 1:
                choices = tr("、", ", ").join(map(str, common[:12])) or tr("无", "none")
                raise ValueError(tr(
                    f"请填写关联键。同名字段有 {len(common)} 个：{choices}。",
                    f"Enter the join keys. The tables have {len(common)} shared column names: {choices}.",
                ))
            lk = rk = common
        else:
            lk = resolve_columns(left, left_keys if left_keys.strip() else right_keys)
            rk = resolve_columns(right, right_keys if right_keys.strip() else left_keys)
        if len(lk) != len(rk):
            raise ValueError(tr(
                "左右表的关联键数量必须相同，多个键按填写顺序配对。",
                "Enter the same number of join keys on both sides. Keys are paired in the order listed.",
            ))
        try:
            result = left.merge(right, left_on=lk, right_on=rk, how=JOIN_TYPES[how],
                                validate=VALIDATION[validate], suffixes=("_左", "_右"),
                                indicator=indicator)
        except pd.errors.MergeError as exc:
            raise ValueError(tr(
                f"合并失败，请检查关联键是否满足唯一性校验、重名字段是否冲突。{exc}",
                f"Join failed. Check whether keys meet the uniqueness requirement and whether column names conflict. {exc}",
            )) from exc
        if indicator:
            result["_merge"] = result["_merge"].cat.rename_categories(
                {"left_only": "仅左表", "right_only": "仅右表", "both": "双方匹配"})
        return table_output(result)


class PandasConcat(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return table_schema(cls, "拼接两张表", "Workbench Joins and Summaries", [
            Table.Input("first", display_name="第一张表"), Table.Input("second", display_name="第二张表"),
            io.Combo.Input("mode", display_name="拼接方式", options=[
                "追加行 · 保留全部字段", "追加行 · 仅共同字段", "并排放列 · 按行位置"]),
        ], "追加月份明细时，按字段名对齐。并排放列时按行位置对齐，较短的表会补空值。")

    @classmethod
    @localized
    def execute(cls, first, second, mode):
        if mode.startswith("并排"):
            if len(first.columns.intersection(second.columns)):
                raise ValueError(tr(
                    "并排列存在同名字段，请先用字段重命名节点区分。",
                    "These tables share column names. Use Rename Columns before placing columns side by side.",
                ))
            result = pd.concat([first.reset_index(drop=True), second.reset_index(drop=True)], axis=1)
        else:
            result = pd.concat([first, second], ignore_index=True, sort=False,
                               join="inner" if "共同" in mode else "outer")
        return table_output(result)


def unused_name(name, occupied):
    while name in occupied:
        name += "_"
    return name


def aggregate(groups, columns, method):
    if method == "size":
        return groups.size()
    selected = groups[columns]
    if method == "sum":
        return selected.sum(min_count=1)
    return selected.agg(method)


class PandasGroupSummary(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return table_schema(cls, "分组汇总", "Workbench Joins and Summaries", [
            Table.Input("table", display_name="数据表"),
            field_input("keys", "分组字段"), field_input("values", "统计字段", "统计行数时留空。"),
            io.Combo.Input("metric", display_name="计算方式", options=list(AGGREGATIONS)),
            io.Boolean.Input("keep_null", display_name="保留空分组", default=True),
        ], "例如按地区、月份统计销售额，或按类别统计记录数。")

    @classmethod
    @localized
    def execute(cls, table, keys, values, metric, keep_null=True):
        by = resolve_columns(table, keys)
        method = AGGREGATIONS[metric]
        cols = [] if method == "size" else resolve_columns(table, values)
        if set(cols) & set(by):
            raise ValueError(tr(
                "分组字段和统计字段重名；统计每组记录数可选择“行数”。",
                "Grouping and value columns overlap. Choose Row count to count records in each group.",
            ))
        groups = table.groupby(by, sort=False, observed=True, dropna=not keep_null)
        result = aggregate(groups, cols, method)
        if method == "size":
            result = result.rename(unused_name("行数", by))
        return table_output(result.reset_index())


class PandasPivot(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return table_schema(cls, "透视 · 长表转宽表", "Workbench Joins and Summaries", [
            Table.Input("table", display_name="数据表"), field_input("rows", "行分组字段"),
            field_input("column", "展开为列的字段", "填写一个字段。"),
            field_input("value", "统计字段", "填写一个字段，统计行数时留空。"),
            io.Combo.Input("metric", display_name="计算方式", options=list(AGGREGATIONS), default="求和"),
        ], "例如行选门店，列选月份，值选销售额，即可生成每家门店一行、每月一列的表。")

    @classmethod
    @localized
    def execute(cls, table, rows, column, value, metric):
        by = resolve_columns(table, rows)
        pivot = resolve_columns(table, column)
        method = AGGREGATIONS[metric]
        vals = [] if method == "size" else resolve_columns(table, value)
        if len(pivot) != 1 or len(vals) > 1 or pivot[0] in by:
            raise ValueError(tr(
                "请分别指定一个列字段和一个统计字段，列字段须与行分组字段不同。",
                "Choose one column to pivot and one value column (leave the value blank for a row count). The pivot column must differ from the row groups.",
            ))
        groups = table.groupby(by + pivot, sort=False, observed=True, dropna=False)
        series = aggregate(groups, vals, method)
        if vals:
            series = series.iloc[:, 0]
        result = series.unstack(level=-1)
        result.columns = [str(col) for col in result.columns]
        if not result.columns.is_unique or set(by) & set(result.columns):
            raise ValueError(tr(
                "透视后的字段名发生冲突，请先调整行字段名或列分组值。",
                "Pivoting produced duplicate column names. Change the row group names or pivot values first.",
            ))
        return table_output(result.reset_index())


class PandasMelt(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return table_schema(cls, "逆透视 · 宽表转长表", "Workbench Joins and Summaries", [
            Table.Input("table", display_name="数据表"),
            field_input("ids", "保留的标识字段"), field_input("values", "堆叠的字段", "留空表示所有剩余字段。"),
            io.String.Input("variable_name", display_name="字段名写入列", default="项目", dynamic_prompts=False),
            io.String.Input("value_name", display_name="数值写入列", default="数值", dynamic_prompts=False),
        ], "例如保留门店，把多个月份列堆叠为月份、销售额两列。")

    @classmethod
    @localized
    def execute(cls, table, ids, values, variable_name, value_name):
        by = resolve_columns(table, ids, allow_empty=True)
        cols = resolve_columns(table, values, allow_empty=True)
        if set(by) & set(cols):
            raise ValueError(tr(
                "同一字段不能同时保留和堆叠。",
                "A column cannot be both an identifier and a column to unpivot.",
            ))
        if (not variable_name.strip() or not value_name.strip() or variable_name == value_name
                or variable_name in by or value_name in by):
            raise ValueError(tr(
                "请为新列指定两个不同的非空名称，且与标识字段名称不同。",
                "Give the two new columns distinct, nonempty names that differ from the identifier columns.",
            ))
        selected = cols or [c for c in table.columns if c not in by]
        if not selected:
            raise ValueError(tr("请至少保留一个可堆叠字段。", "Choose at least one column to unpivot."))
        # pandas reserves value_name even when the source column will disappear.
        temp = object()
        result = table.melt(id_vars=by, value_vars=selected, var_name=variable_name, value_name=temp)
        return table_output(result.rename(columns={temp: value_name}))


class PandasFrequency(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return table_schema(cls, "频数与占比", "Workbench Joins and Summaries", [
            Table.Input("table", display_name="数据表"), field_input("columns", "统计字段"),
            io.Boolean.Input("include_na", display_name="计入缺失值", default=True),
        ], "统计单列取值或多列组合的出现次数及百分比，按频数从高到低排列。")

    @classmethod
    @localized
    def execute(cls, table, columns, include_na=True):
        by = resolve_columns(table, columns)
        counts = table.value_counts(subset=by, dropna=not include_na)
        count_name = unused_name("频数", by)
        share_name = unused_name("占比（%）", by)
        result = counts.rename(count_name).reset_index()
        result[share_name] = result[count_name].div(counts.sum()).mul(100)
        return table_output(result)


class PandasCorrelation(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return table_schema(cls, "数值相关矩阵", "Workbench Joins and Summaries", [
            Table.Input("table", display_name="数据表"),
            field_input("columns", "数值字段", "留空自动选取实数列。"),
            io.Combo.Input("method", display_name="相关系数", options=["Pearson", "Spearman"]),
            io.Int.Input("min_pairs", display_name="最少有效配对数", default=2, min=2, max=2147483647),
        ], "逐对使用双方都有有限数值的行。常量列或有效配对不足时结果为空。")

    @classmethod
    @localized
    def execute(cls, table, columns, method, min_pairs=2):
        available = table.select_dtypes(include="number").columns
        real = [c for c in available if not pd.api.types.is_complex_dtype(table[c].dtype)
                and not pd.api.types.is_timedelta64_dtype(table[c].dtype)]
        selected = resolve_columns(table, columns, allow_empty=True) or real
        if not selected or not set(selected).issubset(real):
            raise ValueError(tr(
                "请选择实数数值字段，文本数字可先用“转换字段类型”节点处理。",
                "Choose real numeric columns. For numbers stored as text, run Convert Column Types first.",
            ))
        values = table[selected].replace([float("inf"), -float("inf")], float("nan"))
        matrix = values.corr(method=method.lower(), min_periods=min_pairs)
        return table_output(matrix.rename_axis(unused_name("字段", selected)).reset_index())


NODE_CLASSES = [
    PandasPasteTable, PandasMerge, PandasConcat, PandasGroupSummary, PandasPivot,
    PandasMelt, PandasFrequency, PandasCorrelation,
]
