import asyncio
import codecs
import csv
import ctypes
import json
import os
import re
import stat
import tempfile
from datetime import datetime, time
from itertools import count
from pathlib import Path
from zipfile import BadZipFile

import pandas as pd
from aiohttp import web

import folder_paths
from comfy_api.latest import io

from .i18n import language_input, localized, tr, use_language


Table = io.Custom("PANDAS_DATAFRAME")
CATEGORY = "Table Workbench/Workbench Files"
FORMATS = {".csv", ".tsv", ".xlsx", ".json", ".jsonl", ".ndjson", ".parquet"}
SEPARATORS = {"逗号": ",", "制表符": "\t", "分号": ";", "竖线": "|"}
ENCODINGS = ["utf-8-sig", "utf-8", "gb18030", "utf-16", "cp1252"]
COLLISIONS = ["自动编号", "停止并提示", "替换原文件"]


def _local_path(text, base):
    text = text.strip().strip('"')
    path = Path(text).expanduser()
    if path.is_absolute():
        return path
    root = Path(base).resolve()
    path = (root / path).resolve()
    if not path.is_relative_to(root):
        raise ValueError(tr(
            "相对路径须位于 ComfyUI 对应目录内，其他位置请填写绝对路径。",
            "Use a path within the corresponding ComfyUI folder or enter an absolute path.",
        ))
    return path


def _extension(path):
    extension = path.suffix.lower()
    if extension not in FORMATS:
        raise ValueError(tr(
            f"不支持文件后缀 {extension or '（空）'}。支持 {', '.join(sorted(FORMATS))}",
            f"Unsupported file extension {extension or '(none)'}. Supported extensions: {', '.join(sorted(FORMATS))}",
        ))
    return extension


def _text_encoding(path):
    with path.open("rb") as source:
        prefix = source.read(4)
    if prefix.startswith((codecs.BOM_UTF32_BE, codecs.BOM_UTF32_LE)):
        return "utf-32"
    if prefix.startswith((codecs.BOM_UTF16_BE, codecs.BOM_UTF16_LE)):
        return "utf-16"
    return "utf-8-sig"


def _read_text(path, encoding, delimiter, header, limit, text_only, default_na):
    extension = path.suffix.lower()
    if extension in {".json", ".jsonl", ".ndjson"}:
        lines = extension != ".json"
        kwargs = {"nrows": limit} if lines and limit else {}
        result = pd.read_json(
            path, orient="records", lines=lines, encoding=encoding,
            dtype=False, convert_dates=False, convert_axes=False, precise_float=True, **kwargs
        )
        return result.head(limit) if limit and not lines else result
    if delimiter == "自动识别":
        with path.open(encoding=encoding, newline="") as source:
            try:
                sep = csv.Sniffer().sniff(source.read(65536), delimiters=",;\t|").delimiter
            except csv.Error:
                sep = "\t" if extension == ".tsv" else ","
    elif delimiter == "按扩展名":
        sep = "\t" if extension == ".tsv" else ","
    else:
        sep = SEPARATORS[delimiter]
    return pd.read_csv(path, sep=sep, encoding=encoding, header=header, nrows=limit,
                       dtype=str if text_only else None, keep_default_na=default_na)


class PandasReadFile(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="PandasReadFile", display_name="读取数据文件", category=CATEGORY, has_intermediate_output=True,
            description="选择本地表格，或粘贴绝对路径。相对路径从 ComfyUI 的 input 目录读取。",
            search_aliases=["pandas read_csv", "read_excel", "读取表格"],
            inputs=[
                io.String.Input("path", display_name="文件路径", default="", dynamic_prompts=False,
                                placeholder="选择文件或粘贴路径（CSV / Excel / JSON / Parquet）"),
                io.String.Input("sheet", display_name="Excel 工作表", default="", optional=True, dynamic_prompts=False,
                                tooltip="留空读取第一张，填写名称或 #2（第二张）。"),
                io.Int.Input("row_limit", display_name="读取行数（0 = 全部）", default=0, min=0, max=2147483647, optional=True,
                             tooltip="只返回前 N 行。普通 JSON 数组需先解析整个文件，大文件可用 JSONL 或 Parquet。"),
                io.Combo.Input("encoding", display_name="文本编码", options=["自动", *ENCODINGS], default="自动", optional=True, advanced=True,
                               tooltip="自动识别 Unicode BOM，并依次尝试 UTF-8 和 GB18030。"),
                io.Combo.Input("delimiter", display_name="CSV / TSV 分隔符", options=["按扩展名", "自动识别", *SEPARATORS],
                               default="按扩展名", optional=True, advanced=True),
                io.Int.Input("header_row", display_name="表头行（从 1 开始）", default=1, min=0, max=100000,
                             optional=True, advanced=True, tooltip="CSV、TSV 和 Excel 生效。填 0 时自动生成列名。"),
                io.Boolean.Input("text_only", display_name="保留文本编号", default=False, optional=True, advanced=True,
                                 tooltip="CSV、TSV 和 Excel 按文本读取各列，可保留文本单元格中的前导零。"),
                io.Boolean.Input("default_na", display_name="识别默认空值标记", default=True, optional=True, advanced=True,
                                 tooltip="CSV、TSV 和 Excel 将空白、NA、NULL 等识别为缺失值。关闭可保留这些原始文本。"),
                language_input(),
            ],
            outputs=[Table.Output("table", display_name="数据表"), io.Int.Output("rows", display_name="行数"),
                     io.Int.Output("columns", display_name="列数")],
        )

    @classmethod
    def fingerprint_inputs(cls, path="", **kwargs):
        if not path:
            return None
        file = _local_path(path, folder_paths.get_input_directory())
        try:
            info = file.stat()
        except OSError:
            return None
        return (str(file), info.st_mtime_ns, info.st_size, info.st_ino)

    @classmethod
    @localized
    def execute(cls, path, sheet="", row_limit=0, encoding="自动", delimiter="按扩展名", header_row=1,
                text_only=False, default_na=True):
        if not path.strip():
            raise ValueError(tr(
                "请选择要读取的表格，或在文件路径中填写本机路径。",
                "Choose a data file or enter its local path.",
            ))
        file = _local_path(path, folder_paths.get_input_directory())
        extension = _extension(file)
        if not file.is_file():
            raise FileNotFoundError(tr(
                f"未找到数据文件：{file}",
                f"Data file not found: {file}",
            ))
        if row_limit < 0 or header_row < 0:
            raise ValueError(tr(
                "读取行数和表头行必须大于或等于 0。",
                "The row limit and header row must be zero or greater.",
            ))
        limit = row_limit or None
        header = header_row - 1 if header_row else None
        if extension == ".xlsx":
            name = sheet.strip()
            selection = int(name[1:]) - 1 if name.startswith("#") and name[1:].isdecimal() else name or 0
            if isinstance(selection, int) and selection < 0:
                raise ValueError(tr(
                    "工作表序号从 #1 开始。",
                    "Sheet numbers start at #1.",
                ))
            with pd.ExcelFile(file, engine="openpyxl") as book:
                if (isinstance(selection, str) and selection not in book.sheet_names
                        or isinstance(selection, int) and selection >= len(book.sheet_names)):
                    raise ValueError(tr(
                        f"找不到工作表 {name}。可选工作表：{'、'.join(book.sheet_names)}",
                        f"Sheet {name} was not found. Available sheets: {', '.join(book.sheet_names)}",
                    ))
                result = book.parse(sheet_name=selection, header=header, nrows=limit,
                                    dtype=str if text_only else None, keep_default_na=default_na)
        elif extension == ".parquet":
            if limit:
                import pyarrow.dataset as dataset

                result = dataset.dataset(file, format="parquet").head(limit).to_pandas()
            else:
                result = pd.read_parquet(file, engine="pyarrow")
        else:
            codec = _text_encoding(file) if encoding == "自动" else encoding
            if encoding != "自动" and encoding not in ENCODINGS:
                raise ValueError(tr(
                    f"不支持文本编码 {encoding}",
                    f"Unsupported text encoding: {encoding}",
                ))
            try:
                result = _read_text(file, codec, delimiter, header, limit, text_only, default_na)
            except UnicodeDecodeError:
                if encoding != "自动" or codec != "utf-8-sig":
                    raise
                result = _read_text(file, "gb18030", delimiter, header, limit, text_only, default_na)
        if header is None and extension in {".xlsx", ".csv", ".tsv"}:
            result.columns = [f"列{i + 1}" for i in range(result.shape[1])]
        else:
            result.columns = result.columns.map(str)
        if not result.columns.is_unique:
            raise ValueError(tr(
                "读取到重名字段，请在源文件中为各列设置不同的列名。",
                "The file contains duplicate column names. Give each column a unique name in the source file.",
            ))
        return io.NodeOutput(result, len(result), result.shape[1],
                             ui={"pandas_columns": [list(result.columns[:2048])]})


def _field_file_path(raw, depth=0):
    if depth > 32:
        raise ValueError(tr(
            "文件链接嵌套过深，请填写实际路径。",
            "Too many nested file links. Enter the actual file path.",
        ))
    raw = raw.strip().strip('"')
    # Windows readlink returns a verbatim DOS path for local junctions.
    if depth and re.match(r"^\\\\\?\\[A-Za-z]:[\\/]", raw):
        raw = raw[4:]
    if (not raw or raw.replace("/", "\\").startswith("\\\\")
            or re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", raw) and not re.match(r"^[A-Za-z]:[\\/]", raw)
            or ":" in raw[2:]):
        raise ValueError(tr(
            "请选择本机表格或填写本地路径，不能使用网址、网络共享或设备路径。",
            "Choose a local file or enter a local path. URLs, network shares, and device paths are unsupported.",
        ))
    path = Path(raw).expanduser()
    if not path.is_absolute():
        if path.drive or path.root:
            raise ValueError(tr(
                "请填写完整的本地路径。",
                "Enter the full local path.",
            ))
        base = _field_file_path(folder_paths.get_input_directory(), depth + 1)
        resolved = _field_file_path(str(base / path), depth + 1)
        if not resolved.is_relative_to(base):
            raise ValueError(tr(
                "相对路径须位于 ComfyUI 的 input 目录内。",
                "Relative paths must stay inside the ComfyUI input folder.",
            ))
        return resolved
    path = Path(os.path.abspath(path))
    if os.name == "nt" and (not re.fullmatch(r"[A-Za-z]:", path.drive)
                            or ctypes.windll.kernel32.GetDriveTypeW(str(path.anchor)) == 4):
        raise ValueError(tr(
            "请选择本机磁盘上的文件，不能使用映射网络驱动器。",
            "Choose a file on a local disk. Mapped network drives are unsupported.",
        ))
    # Check each redirect before advancing into its target, including network junctions.
    current = Path(path.anchor)
    for i, part in enumerate(path.parts[1:], start=1):
        current = current / part
        info = current.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            target = Path(os.readlink(current))
            target = current.parent / target
            return _field_file_path(str(target.joinpath(*path.parts[i + 1:])), depth + 1)
    return path


def _sample_large_json(file, encoding):
    codec = _text_encoding(file) if encoding == "自动" else encoding
    try:
        with file.open(encoding=codec) as stream:
            sample = stream.read(1024 * 1024).lstrip()
    except UnicodeDecodeError:
        if encoding != "自动" or codec != "utf-8-sig":
            raise
        return _sample_large_json(file, "gb18030")
    lines = file.suffix.lower() in {".jsonl", ".ndjson"}
    if not lines and not sample.startswith("["):
        raise ValueError(tr(
            "大型 JSON 的快速预览支持记录数组。请先运行读取节点获取完整字段。",
            "Quick preview for large JSON files expects an array of records. Run Read Data File to get the full column list.",
        ))
    decoder = json.JSONDecoder()
    keys = {}
    pos = 0 if lines else 1
    for _ in range(128):
        while pos < len(sample) and sample[pos] in " \t\r\n,":
            pos += 1
        if pos >= len(sample) or sample[pos] == "]":
            break
        try:
            record, pos = decoder.raw_decode(sample, pos)
        except json.JSONDecodeError:
            if keys:
                break
            raise ValueError(tr(
                "JSON 的首条记录超出快速预览范围，或格式有误。请先运行读取节点。",
                "The first JSON record exceeds the quick preview limit or is malformed. Run Read Data File first.",
            )) from None
        if not isinstance(record, dict):
            raise ValueError(tr(
                "大型 JSON 的快速预览需要对象数组。请先运行读取节点获取完整字段。",
                "Quick preview for large JSON files expects an array of objects. Run Read Data File to get the full column list.",
            ))
        keys.update(dict.fromkeys(record))
        if len(keys) >= 2048:
            break
    return list(keys)[:2048]


def _file_columns(config):
    if not isinstance(config, dict) or not isinstance(config.get("path"), str):
        raise ValueError(tr(
            "请选择数据文件。",
            "Choose a data file.",
        ))
    sheet = config.get("sheet", "")
    codec = config.get("encoding", "自动")
    separator = config.get("delimiter", "按扩展名")
    header = config.get("header_row", 1)
    if (not isinstance(sheet, str) or codec not in ["自动", *ENCODINGS]
            or separator not in ["按扩展名", "自动识别", *SEPARATORS]
            or type(header) is not int or not 0 <= header <= 100000):
        raise ValueError(tr(
            "请检查工作表、编码、分隔符和表头行设置。",
            "Check the sheet, encoding, delimiter, and header row settings.",
        ))
    file = _field_file_path(config["path"])
    extension = _extension(file)
    if not file.is_file():
        raise ValueError(tr(
            "请选择一个普通表格文件。",
            "Choose a regular data file.",
        ))
    if extension == ".parquet":
        import pyarrow.parquet as pq

        columns = pq.read_schema(file).empty_table().to_pandas().columns
        return list(map(str, columns[:2048]))
    if extension in {".json", ".jsonl", ".ndjson"} and file.stat().st_size > 4 * 1024 * 1024:
        return _sample_large_json(file, codec)
    limit = 128 if extension in {".jsonl", ".ndjson"} else 1
    result = PandasReadFile.execute(str(file), sheet, limit, codec, separator, header)
    return result.ui["pandas_columns"][0]


async def file_fields(request):
    with use_language(request.headers.get("Accept-Language", "zh")):
        try:
            config = await request.json()
            columns = await asyncio.to_thread(_file_columns, config)
        except (ValueError, TypeError, OSError, BadZipFile, LookupError, EOFError, SyntaxError, OverflowError, RecursionError) as exc:
            message = tr("读取字段失败，请检查文件和读取设置。", "Could not read the columns. Check the file and its settings.")
            return web.json_response({"error": f"{message} {exc}"}, status=400)
    return web.json_response({"columns": columns})


def _excel_time_values(values):
    dtype = values.dtype
    if dtype.kind not in {"O", "M"} or isinstance(dtype, pd.StringDtype):
        return None
    if dtype.kind == "M" and getattr(getattr(dtype, "pyarrow_dtype", dtype), "tz", None) is None:
        return None
    converted = None
    for position, value in enumerate(values):
        if isinstance(value, (datetime, time)) and value.tzinfo is not None:
            if converted is None:
                converted = values.to_numpy(dtype=object, copy=True)
            converted[position] = value.isoformat()
    return converted


def _excel_labels(index):
    if isinstance(index, pd.MultiIndex):
        return pd.MultiIndex.from_arrays(
            [_excel_labels(index.get_level_values(i)) for i in range(index.nlevels)], names=index.names
        )
    converted = _excel_time_values(index)
    return index if converted is None else pd.Index(converted, dtype=object, name=index.name)


def _write_table(table, destination, encoding, delimiter, sheet, include_index):
    extension = destination.suffix.lower()
    if extension in {".csv", ".tsv"}:
        if encoding not in ENCODINGS:
            raise ValueError(tr(
                f"不支持文本编码 {encoding}",
                f"Unsupported text encoding: {encoding}",
            ))
        sep = ("\t" if extension == ".tsv" else ",") if delimiter == "按扩展名" else SEPARATORS[delimiter]
        table.to_csv(destination, index=include_index, encoding=encoding, sep=sep)
    elif extension == ".xlsx":
        sheet_name = sheet.strip() or "Sheet1"
        if len(sheet_name) > 31 or re.search(r"[\\/*?:\[\]]", sheet_name):
            raise ValueError(tr(
                "Excel 工作表名最多 31 个字符，且不能含有 \\ / * ? : [ ]。",
                "Excel sheet names must be at most 31 characters and cannot contain \\ / * ? : [ ].",
            ))
        export = table.copy(deep=False)
        for i in range(table.shape[1]):
            converted = _excel_time_values(table.iloc[:, i])
            if converted is not None:
                export.isetitem(i, converted)
        if include_index:
            export.index = _excel_labels(table.index)
        export.columns = _excel_labels(table.columns)
        with pd.ExcelWriter(destination, engine="openpyxl") as writer:
            export.to_excel(writer, sheet_name=sheet_name, index=include_index)
            # DataFrame strings such as '=A1' or '#N/A' are values, not executable Excel cells.
            for row in writer.sheets[sheet_name].iter_rows():
                for cell in row:
                    if cell.data_type in {"f", "e"}:
                        cell.data_type = "s"
    elif extension == ".parquet":
        table.to_parquet(destination, engine="pyarrow", index=include_index)
    else:
        data = table.reset_index() if include_index else table
        data.to_json(destination, orient="records", lines=extension != ".json", date_format="iso",
                     double_precision=15, force_ascii=False)


def _publish(temporary, target, collision):
    if collision == "替换原文件":
        os.replace(temporary, target)
        return target
    for i in count():
        candidate = target if i == 0 else target.with_name(f"{target.stem}_{i:03d}{target.suffix}")
        try:
            # Both operations publish the fully written file and refuse an existing name.
            if os.name == "nt":
                os.rename(temporary, candidate)
            else:
                os.link(temporary, candidate)
            return candidate
        except FileExistsError:
            if collision == "停止并提示":
                raise FileExistsError(tr(
                    f"文件已存在：{candidate}。可更改文件名或同名处理方式。",
                    f"File already exists: {candidate}. Change the file name or the file conflict setting.",
                )) from None


class PandasWriteFile(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="PandasWriteFile", display_name="导出数据文件", category=CATEGORY, is_output_node=True,
            description="按文件后缀导出整表。目录留空时写入 ComfyUI 的 output 目录。每次运行都会执行导出。",
            search_aliases=["pandas to_csv", "to_excel", "保存表格"],
            inputs=[
                Table.Input("table", display_name="数据表"),
                io.String.Input("filename", display_name="文件名", default="result.csv", dynamic_prompts=False,
                                tooltip="支持 .csv、.tsv、.xlsx、.json、.jsonl、.ndjson、.parquet，后缀决定格式。"),
                io.String.Input("directory", display_name="输出目录", default="", optional=True, dynamic_prompts=False,
                                placeholder="默认 output，或填写文件夹绝对路径"),
                io.Combo.Input("collision", display_name="同名文件", options=COLLISIONS, default=COLLISIONS[0], optional=True),
                io.Boolean.Input("include_index", display_name="写入行索引", default=False, optional=True, advanced=True),
                io.Combo.Input("encoding", display_name="CSV / TSV 编码", options=ENCODINGS, default="utf-8-sig",
                               optional=True, advanced=True),
                io.Combo.Input("delimiter", display_name="CSV / TSV 分隔符", options=["按扩展名", *SEPARATORS],
                               default="按扩展名", optional=True, advanced=True),
                io.String.Input("sheet", display_name="Excel 工作表", default="Sheet1", optional=True, advanced=True, dynamic_prompts=False),
                language_input(),
            ],
            outputs=[io.String.Output("saved_path", display_name="已保存路径")],
        )

    @classmethod
    def fingerprint_inputs(cls, **kwargs):
        return float("nan")

    @classmethod
    @localized
    def execute(cls, table, filename, directory="", collision="自动编号", include_index=False,
                encoding="utf-8-sig", delimiter="按扩展名", sheet="Sheet1"):
        name = filename.strip()
        if not name or Path(name).name != name or any(c in name for c in '/\\:'):
            raise ValueError(tr(
                "文件名请只填写名称和后缀，保存位置请填入「输出目录」。",
                "Enter only the file name and extension. Set the destination folder under Output directory.",
            ))
        _extension(Path(name))
        if collision not in COLLISIONS:
            raise ValueError(tr(
                f"不支持同名处理方式 {collision}",
                f"Unsupported file conflict setting: {collision}",
            ))
        folder = _local_path(directory, folder_paths.get_output_directory())
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / name
        with tempfile.NamedTemporaryFile(prefix=".pandas-", suffix=target.suffix.lower(), dir=folder, delete=False) as tmp:
            temporary = Path(tmp.name)
        try:
            _write_table(table, temporary, encoding, delimiter, sheet, include_index)
            saved = _publish(temporary, target, collision)
        finally:
            temporary.unlink(missing_ok=True)
        rows, columns = table.shape
        summary = tr(f"{rows:,} 行 × {columns:,} 列", f"{rows:,} rows × {columns:,} columns")
        return io.NodeOutput(str(saved), ui={
            "pandas_saved": [f"{summary} · {saved}"],
            "pandas_saved_info": [{"rows": rows, "columns": columns, "path": str(saved)}],
        })


NODE_CLASSES = [PandasReadFile, PandasWriteFile]
