import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";
import { bindNodeLocale, locale, t } from "./i18n.js";

const acceptedFiles = ".csv,.tsv,.xlsx,.json,.jsonl,.ndjson,.parquet";

function addFilePicker(node) {
  let uploading = false;
  const button = node.addWidget("button", "选择本地文件…", null, () => {
    if (uploading) return;
    const input = document.createElement("input");
    input.type = "file";
    input.accept = acceptedFiles;
    input.onchange = async () => {
      const file = input.files?.[0];
      if (!file) return;
      uploading = true;
      refresh();
      try {
        const body = new FormData();
        body.append("image", file);
        body.append("type", "input");
        body.append("subfolder", "pandas");
        const response = await api.fetchApi("/upload/image", { method: "POST", body });
        if (!response.ok) throw new Error(`HTTP ${response.status} ${response.statusText}`);
        const uploaded = await response.json();
        const path = [uploaded.subfolder, uploaded.name].filter(Boolean).join("/");
        const widget = node.widgets?.find(w => w.name === "path");
        if (!widget) throw new Error(t("找不到文件路径控件", "The file path widget is missing"));
        widget.value = path;
        widget.callback?.call(widget, path);
        node.graph?.change();
      } catch (error) {
        app.extensionManager.toast.add({
          severity: "error",
          summary: t("导入文件失败", "File import failed"),
          detail: `${error.message}\n${t("也可在文件路径中粘贴本机绝对路径。", "You can also paste an absolute path on the ComfyUI host into File path.")}`,
          life: 8000,
        });
      } finally {
        uploading = false;
        refresh();
      }
    };
    input.click();
  });
  button.serialize = false;
  function refresh() {
    button.label = uploading ? t("正在导入…", "Importing…") : t("选择本地文件…", "Choose local file…");
    node.setDirtyCanvas(true);
  }
  bindNodeLocale(node, refresh);
}

function addExportStatus(node) {
  const status = document.createElement("div");
  let saved, message;
  function refresh() {
    if (saved) {
      const format = new Intl.NumberFormat(locale());
      const rows = format.format(saved.rows), columns = format.format(saved.columns);
      status.textContent = t(
        `${rows} 行 × ${columns} 列 · ${saved.path}`,
        `${rows} ${saved.rows === 1 ? "row" : "rows"} × ${columns} ${saved.columns === 1 ? "column" : "columns"} · ${saved.path}`,
      );
    } else {
      status.textContent = message || t("运行后在此显示保存位置", "Run the node to see where the file was saved.");
    }
  }
  bindNodeLocale(node, refresh);
  status.style.cssText = "box-sizing:border-box;width:100%;height:100%;padding:7px 10px;overflow:auto;overflow-wrap:anywhere;background:#182b31;color:#d9eeef;border-left:3px solid #60adad;font:12px/1.4 system-ui,sans-serif;user-select:text";
  const widget = node.addDOMWidget("pandas_export_status", "pandas-export-status", status, {
    serialize: false, hideOnZoom: true, getMinHeight: () => 48,
  });
  widget.serialize = false;
  const previous = node.onExecuted;
  node.onExecuted = function (result) {
    previous?.apply(this, arguments);
    if (!result?.pandas_saved_info?.[0] && !result?.pandas_saved?.[0]) return;
    message = result?.pandas_saved?.[0];
    saved = result?.pandas_saved_info?.[0];
    if (!saved && typeof message === "string") {
      const parts = /^([\d,]+) 行 × ([\d,]+) 列 · ([\s\S]+)$/.exec(message);
      if (parts) saved = { rows: Number(parts[1].replaceAll(",", "")), columns: Number(parts[2].replaceAll(",", "")), path: parts[3] };
    }
    refresh();
  };
}

app.registerExtension({
  name: "ComfyuiPandas.Files",
  nodeCreated(node) {
    if (node.comfyClass === "PandasReadFile") addFilePicker(node);
    if (node.comfyClass === "PandasWriteFile") addExportStatus(node);
  },
});
