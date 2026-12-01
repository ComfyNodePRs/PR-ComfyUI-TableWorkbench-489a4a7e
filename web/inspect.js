import { app } from "../../scripts/app.js";
import { t, locale, bindNodeLocale } from "./i18n.js";

const tabs = {
    preview: ["预览", "Preview"], fields: ["字段", "Fields"], missing: ["缺失", "Missing"],
    distribution: ["分布", "Distribution"], outliers: ["异常", "Outliers"], duplicates: ["重复", "Duplicates"]
};
const pageSize = 8;
const panels = new WeakMap();
const numberFormats = Object.fromEntries(["zh", "en"].map(language => [language, {
    decimal: new Intl.NumberFormat(language, { maximumSignificantDigits: 7 }),
    integer: new Intl.NumberFormat(language, { maximumFractionDigits: 0 })
}]));
function formatNumber(value) {
    if (value == null) return "—";
    const formats = numberFormats[locale()];
    return (Number.isSafeInteger(value) ? formats.integer : formats.decimal).format(value);
}
const ratio = (count, total) => total ? `${(count / total * 100).toFixed(1)}%` : "—";

function el(tag, className, text) {
    const element = document.createElement(tag);
    if (className) element.className = className;
    if (text != null) element.textContent = text;
    return element;
}

function bytes(size) {
    const units = ["B", "KiB", "MiB", "GiB", "TiB"];
    let unit = 0;
    while (size >= 1024 && unit < units.length - 1) { size /= 1024; unit++; }
    return `${Number(size.toFixed(1))} ${units[unit]}`;
}

function action(label, click, className = "") {
    const button = el("button", className, label);
    button.type = "button";
    button.addEventListener("click", click);
    return button;
}

function histogram(hist) {
    const wrap = el("span", "hist");
    if (!hist?.length) return el("span", "muted", "—");
    const max = Math.max(...hist, 1);
    hist.forEach((count, i) => {
        const bar = el("i");
        bar.style.height = `${Math.max(2, 22 * count / max)}px`;
        bar.title = t(`第 ${i + 1} 个区间 · ${count} 条`, `Bin ${i + 1} · ${formatNumber(count)}`);
        wrap.append(bar);
    });
    wrap.setAttribute("aria-label", t(`从小到大各区间频数 ${hist.join("，")}`, `Counts per bin, lowest to highest: ${hist.join(", ")}`));
    return wrap;
}

function fieldLabel(field) {
    return field.unnamed ? t("〈空列名〉", "〈Unnamed column〉") : field.name;
}

function fieldName(field) {
    const label = fieldLabel(field);
    const name = el("span", "field-name", label);
    name.title = t(`第 ${field.position} 列 · ${label}`, `Column ${field.position} · ${label}`);
    return name;
}

function reportView(report, tab, query, categoryView) {
    const fields = report.fields.filter(f => `${fieldLabel(f)} ${f.dtype}`.toLocaleLowerCase().includes(query.toLocaleLowerCase()));
    const numeric = fields.filter(f => f.stats);
    const numericRows = numeric.map(f => ({ field: f, s: f.stats }));
    const total = report.rows;
    if (tab === "preview" || tab === "duplicates") {
        const duplicates = tab === "duplicates";
        const duplicateCount = formatNumber(report.duplicates);
        return {
            headers: [t("行号", "Row"), t("索引", "Index"), ...report.fields.map(fieldLabel)],
            rows: duplicates ? report.duplicateRows : report.preview,
            note: duplicates ? t(`全表 ${duplicateCount} 行重复 · 按全部字段比较，保留首条。最多展示前 50 条重复记录。`,
                `Duplicate rows in the full table: ${duplicateCount}. All columns are compared and the first occurrence is kept. Up to 50 duplicates are shown.`) :
                t("按原表行序展示 · 行号从 1 开始，索引保留原值。", "Rows follow the original order. Row numbers start at 1 and index labels retain their original values."),
            empty: duplicates ? t("按全部字段比较，没有重复记录。", "No duplicate rows across all columns.") :
                t("数据表中没有可预览的记录。", "The table has no rows to preview.")
        };
    }
    if (tab === "fields") return {
        headers: [t("位置", "Position"), t("字段名", "Field"), t("数据类型", "Data type"), t("非空数", "Non-missing"),
            t("唯一值数", "Unique values"), t("首个非空值", "First non-missing value")],
        rows: fields.map(f => [f.position, fieldName(f), el("code", "type", f.dtype), total - f.missing, f.unique, f.sample]),
        note: t("唯一值数按非空值计算。位置从 1 开始。", "Unique counts exclude missing values. Column positions start at 1.")
    };
    if (tab === "missing") return {
        headers: [t("字段名", "Field"), t("缺失数", "Missing"), t("非空数", "Non-missing"), t("缺失率", "Missing rate")],
        rows: [...fields].sort((a, b) => b.missing - a.missing).map(f => {
            const track = el("span", "ratio-track");
            const bar = el("i");
            bar.style.width = `${total ? 100 * f.missing / total : 0}%`;
            track.append(bar);
            const cell = el("span", "ratio", ratio(f.missing, total));
            cell.append(track);
            return [fieldName(f), f.missing, total - f.missing, cell];
        }), note: t("按缺失数降序 · 使用 pandas.isna() 识别缺失，空字符串和空格属于有效文本。",
            "Fields are sorted by missing count. pandas.isna() identifies missing values. Empty strings and whitespace count as text.")
    };
    if (tab === "distribution" && categoryView) return {
        headers: [t("字段名", "Field"), t("唯一值数", "Unique values"), t("高频值", "Frequent value"), t("次数", "Count"), t("非空占比", "Share of non-missing")],
        rows: fields.filter(f => !f.stats).flatMap(f => f.top?.map(([value, count]) =>
            [fieldName(f), f.unique, value, count, ratio(count, total - f.missing)]) || []),
        note: t("各非数值字段的前三个高频值，按频数降序。非空占比按该字段的非空行数计算。",
            "The three most frequent values per non-numeric field, sorted by count. Percentages use the non-missing rows in that field."),
        empty: t("没有符合筛选的非数值字段或非空值。", "No matching non-numeric fields with non-missing values.")
    };
    if (tab === "distribution") return {
        headers: [t("字段名", "Field"), t("分布", "Distribution"), t("均值", "Mean"), t("中位数", "Median"), t("最小值", "Min"),
            t("最大值", "Max"), t("样本标准差", "Sample SD"), "Q1", "Q3", t("有限值数", "Finite values")],
        rows: numericRows.map(({field, s}) => [fieldName(field), histogram(s.hist),
            ...[s.mean, s.median, s.min, s.max, s.std, s.q1, s.q3].map(formatNumber), s.count]),
        note: t("数值统计使用有限值。直方条按从小到大等宽分箱，Q1 和 Q3 是第 25 和 75 百分位数。",
            "Statistics use finite values. The histogram shows equal-width bins from low to high. Q1 and Q3 are the 25th and 75th percentiles."),
        empty: t("没有符合筛选的实数数值列。切换到分类频数可查看其他字段。", "No matching real-valued numeric columns. Select Category counts to inspect other fields.")
    };
    return {
        headers: [t("字段名", "Field"), t("异常数", "Outliers"), t("异常率", "Outlier rate"), t("下界", "Lower bound"),
            t("上界", "Upper bound"), t("无穷值", "Infinite values"), t("样例（行号 → 值）", "Examples (row → value)")],
        rows: numericRows.sort((a, b) => (b.s.outliers || 0) - (a.s.outliers || 0)).map(({ field, s }) =>
            [fieldName(field), s.outliers ?? 0, ratio(s.outliers ?? 0, s.count + s.infinite), formatNumber(s.low), formatNumber(s.high), s.infinite,
                s.examples?.map(([n, v]) => `${n} → ${v}`).join(t("、", ", ")) || "—"]),
        note: t(`IQR = Q3 − Q1 · 用有限值计算上下界（Q1 − ${report.factor} × IQR、Q3 + ${report.factor} × IQR）。越界值和正负无穷均计为异常，异常率以非空数为分母。`,
            `Finite values set the bounds at Q1 − ${report.factor} × IQR and Q3 + ${report.factor} × IQR, where IQR = Q3 − Q1. Out-of-range and infinite values count as outliers. The rate uses all non-missing values.`),
        empty: t("当前字段范围内没有符合筛选的实数数值列。", "No matching real-valued numeric columns in this range.")
    };
}

function createPanel(node) {
    const host = el("div");
    host.style.cssText = "width:100%;height:100%;overflow:hidden;box-sizing:border-box;";
    const root = host.attachShadow({ mode: "open" });
    const css = el("link");
    css.rel = "stylesheet";
    css.href = new URL("./inspect.css", import.meta.url).href;
    const panel = el("section", "panel");
    root.append(css, panel);
    const heading = el("header");
    const title = el("h2");
    const range = el("span", "range");
    heading.append(title, range);
    const metrics = el("div", "metrics");
    const controls = el("nav");
    const filter = el("input", "filter");
    filter.type = "search";
    const note = el("p", "note");
    const scroll = el("div", "scroll");
    const foot = el("footer");
    const pageLabel = el("span");
    const pager = el("div", "pager");
    let report = null, tab = "preview", page = 0, categoryView = false;
    const distribution = el("div", "distribution");
    const numericButton = action("", () => { categoryView = false; page = 0; renderView(); });
    const categoryButton = action("", () => { categoryView = true; page = 0; renderView(); });
    distribution.append(numericButton, categoryButton);
    const filters = el("div", "filters");
    filters.append(distribution, filter);
    const prev = action("", () => { page--; renderView(); });
    const next = action("", () => { page++; renderView(); });
    pager.append(prev, next);
    foot.append(pageLabel, pager);
    const buttons = new Map(Object.keys(tabs).map(name => {
        const button = action("", () => { tab = name; page = 0; renderView(); });
        controls.append(button);
        return [name, button];
    }));
    filter.addEventListener("input", () => { page = 0; renderView(); });
    panel.append(heading, metrics, controls, filters, note, scroll, foot);
    for (const event of ["pointerdown", "mousedown", "dblclick", "wheel", "keydown"]) {
        panel.addEventListener(event, e => e.stopPropagation());
    }

    function renderView() {
        if (!report) return;
        for (const [name, button] of buttons) button.setAttribute("aria-pressed", String(name === tab));
        filters.hidden = tab === "preview" || tab === "duplicates";
        distribution.hidden = tab !== "distribution";
        numericButton.setAttribute("aria-pressed", String(!categoryView));
        categoryButton.setAttribute("aria-pressed", String(categoryView));
        const view = reportView(report, tab, filters.hidden ? "" : filter.value.trim(), categoryView);
        note.textContent = view.note;
        scroll.replaceChildren();
        scroll.scrollTop = 0;
        scroll.scrollLeft = 0;
        const pages = Math.max(1, Math.ceil(view.rows.length / pageSize));
        page = Math.max(0, Math.min(page, pages - 1));
        if (!view.rows.length) {
            scroll.append(el("p", "empty", view.empty || t("没有符合筛选的字段。", "No matching fields.")));
        } else {
            const table = el("table");
            table.setAttribute("aria-label", t(...tabs[tab]));
            const head = table.createTHead().insertRow();
            for (const name of view.headers) { const th = el("th", "", name); th.scope = "col"; th.title = name; head.append(th); }
            const body = table.createTBody();
            for (const values of view.rows.slice(page * pageSize, (page + 1) * pageSize)) {
                const tr = body.insertRow();
                for (const value of values) {
                    const td = tr.insertCell();
                    if (value instanceof HTMLElement) { td.append(value); td.title = value.title || value.textContent; }
                    else if (value == null) { td.append(el("span", "null", t("缺失", "Missing"))); }
                    else { td.textContent = typeof value === "number" ? formatNumber(value) : value; td.title = String(value); }
                }
            }
            scroll.append(table);
        }
        const count = formatNumber(view.rows.length);
        pageLabel.textContent = t(`共 ${count} 项 · ${page + 1} / ${pages} 页`, `${count} ${view.rows.length === 1 ? "item" : "items"} · Page ${page + 1} of ${pages}`);
        prev.disabled = page === 0;
        next.disabled = page >= pages - 1;
    }

    function renderOverview() {
        const data = report;
        metrics.replaceChildren();
        const cells = data.rows * data.cols;
        for (const [label, value, detail] of [
            [t("行数", "Rows"), formatNumber(data.rows), t("全表记录数", "Rows in the entire table")],
            [t("字段", "Fields"), formatNumber(data.cols), t("全表列数", "Columns in the entire table")],
            [t("缺失率", "Missing rate"), ratio(data.missing, cells), t(`${data.missing} 个缺失单元格`, `Missing cells: ${formatNumber(data.missing)}`)],
            [t("重复行", "Duplicates"), formatNumber(data.duplicates), t("整行重复，仅计首条以后的记录", "Rows identical across all fields, counting occurrences after the first")]
        ]) {
            const metric = el("div", "metric");
            metric.title = detail;
            metric.append(el("span", "", label), el("strong", "", value));
            metrics.append(metric);
        }
        const end = data.firstColumn + data.fields.length - 1;
        const columns = t(`第 ${data.firstColumn}–${end} 列`, `Columns ${data.firstColumn}–${end}`);
        range.textContent = `${data.fields.length ? columns + " · " : ""}${bytes(data.memory)}`;
        renderView();
    }

    function update(data) {
        if (!data || !Array.isArray(data.fields) || data === report) return;
        report = data;
        page = 0;
        panel.classList.remove("waiting");
        renderOverview();
    }

    function refreshLanguage() {
        host.lang = locale();
        title.textContent = t("数据概览", "Data overview");
        controls.setAttribute("aria-label", t("数据检查视图", "Data inspection views"));
        filter.placeholder = t("筛选字段名或类型…", "Filter by field or type…");
        filter.setAttribute("aria-label", t("筛选字段名或数据类型", "Filter by field name or data type"));
        numericButton.textContent = t("数值统计", "Numeric statistics");
        categoryButton.textContent = t("分类频数", "Category counts");
        prev.textContent = t("上一页", "Previous");
        next.textContent = t("下一页", "Next");
        for (const [name, button] of buttons) button.textContent = t(...tabs[name]);
        if (report) renderOverview();
        else scroll.replaceChildren(el("p", "empty", t("连接数据表并运行工作流，即可查看体检结果。", "Connect a table and run the workflow to inspect it.")));
    }

    function restore() {
        if (!node.graph || node.id == null) return;
        const key = node.graph === app.rootGraph || node.graph === app.graph ? node.id : `${node.graph.id}:${node.id}`;
        const cached = app.nodeOutputs?.[key]?.pandas_profile?.[0];
        if (cached) update(cached);
    }

    panel.classList.add("waiting");
    bindNodeLocale(node, refreshLanguage);
    const widget = node.addDOMWidget("pandas_inspector", "pandas-inspector", host, {
        serialize: false, hideOnZoom: false, getMinHeight: () => 335, getHeight: () => 405,
        onDraw: restore
    });
    widget.serialize = false;
    node.setSize([Math.max(node.size[0], 560), Math.max(node.size[1], 575)]);
    const onExecuted = node.onExecuted;
    node.onExecuted = function (output) {
        onExecuted?.call(this, output);
        update(output?.pandas_profile?.[0]);
    };
    return { restore };
}

app.registerExtension({
    name: "Comfyui-Pandas.Inspect",
    nodeCreated(node) {
        if (node.comfyClass === "PandasInspect") panels.set(node, createPanel(node));
    },
    loadedGraphNode(node) {
        if (panels.has(node)) requestAnimationFrame(() => panels.get(node)?.restore());
    }
});
