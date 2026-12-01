import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";
import { bindNodeLocale, locale, onLocaleChange, t } from "./i18n.js";

const latestOutput = new WeakMap();
const buttonName = "选择关联字段…";
const localized = new WeakMap();

// Update an open dialog in place so changing language preserves focus and draft field names.
function label(el, property, zh, en) {
    if (!localized.has(el)) {
        localized.set(el, new Map());
        el.dataset.pdmI18n = "";
    }
    localized.get(el).set(property, [zh, en]);
    el[property] = t(zh, en);
    return el;
}

function element(tag, text, className) {
    const el = document.createElement(tag);
    if (text !== undefined) el.textContent = text;
    if (className) el.className = className;
    return el;
}

function copy(tag, zh, en, className) {
    return label(element(tag, undefined, className), "textContent", zh, en);
}

function button(zh, en, handler, className) {
    const el = copy("button", zh, en, className);
    el.type = "button";
    el.addEventListener("click", handler);
    return el;
}

function linkedColumns(node, inputName) {
    const slot = node.inputs.findIndex(input => input.name === inputName);
    const source = slot < 0 ? null : node.getInputNode(slot);
    if (!source) return { columns: [] };
    const outputSlot = node.getInputLink(slot)?.origin_slot ?? 0;
    const key = source.graph === app.rootGraph ? source.id : `${source.graph?.id}:${source.id}`;
    const message = latestOutput.get(source) ?? app.nodeOutputs?.[key];
    const names = message?.pandas_columns?.[outputSlot]
        ?? message?.pandas_profile?.[0]?.fields?.map(field => field.name);
    const cached = { columns: Array.isArray(names) ? [...new Set(names.filter(v => typeof v === "string"))] : [] };
    if (source.inputs?.some(input => input.link != null)) return cached;
    const widget = key => source.widgets?.find(w => w.name === key)?.value;
    if (source.comfyClass === "PandasReadFile") {
        const path = widget("path");
        if (!path?.trim()) return { columns: [] };
        return { columns: [], request: { path, sheet: widget("sheet") ?? "", encoding: widget("encoding") ?? "自动",
            delimiter: widget("delimiter") ?? "按扩展名", header_row: widget("header_row") ?? 1 } };
    }
    if (source.comfyClass === "PandasPasteTable") {
        try {
            const delimiter = {"逗号": ",", "分号": ";", "制表符": "\t"}[widget("delimiter")];
            const columns = readCsvFields(String(widget("content") ?? "").replace(/^\uFEFF/, ""), delimiter, true);
            // pandas creates names for blanks and duplicates. Let the executed result supply those.
            if (columns.length && columns.every(Boolean) && new Set(columns).size === columns.length)
                return { columns: columns.slice(0, 2048) };
        } catch { /* Incomplete input can still be edited manually. */ }
    }
    return cached;
}

// Mirror the CSV quoting used by fields.py, including doubled quotes and quoted newlines.
function fieldError(zh, en) {
    return Object.assign(new Error(t(zh, en)), { zh, en });
}

function parseKeys(raw) {
    if (!raw.trim()) return [];
    if (raw.trimStart().startsWith("[")) {
        let list;
        try { list = JSON.parse(raw); }
        catch { throw fieldError("字段列表不是有效的 JSON。", "The field list contains invalid JSON."); }
        if (!Array.isArray(list) || list.some(item => typeof item !== "string" || !item.length))
            throw fieldError("字段 JSON 必须是非空字符串组成的数组。", "Use a JSON array of nonempty field names.");
        return list;
    }
    const items = readCsvFields(raw, ",", false);
    if (items.some(name => !name.length)) throw fieldError("字段列表中有空名称。", "The field list contains an empty name.");
    return items;
}

function readCsvFields(raw, separator, headerOnly) {
    const items = [];
    let value = "", quoted = false, closed = false, started = false, lastComma = false;
    function finish() {
        items.push(headerOnly ? value : value.trim());
        value = ""; closed = false; started = false;
    }
    for (let i = 0; i < raw.length; i++) {
        const char = raw[i];
        if (quoted) {
            if (char !== '"') value += char;
            else if (raw[i + 1] === '"') { value += '"'; i++; }
            else { quoted = false; closed = true; }
        } else if (char === separator) {
            finish(); lastComma = true;
        } else if (char === "\r" || char === "\n") {
            if (started || lastComma) finish();
            if (headerOnly && items.length) return items;
            if (char === "\r" && raw[i + 1] === "\n") i++;
            lastComma = false;
        } else {
            if (closed) throw fieldError("CSV 引号后只能接分隔符或换行。", "A closing CSV quote must be followed by a separator or line break.");
            if (!headerOnly && !started && char === " ") continue;
            if (!started && char === '"') quoted = true;
            else value += char;
            started = true; lastComma = false;
        }
    }
    if (quoted) throw fieldError("CSV 字段有未闭合的引号。", "A CSV field has an unclosed quote.");
    if (started || lastComma) finish();
    return items;
}

function fieldControl(zh, en, names, value) {
    const group = element("div", undefined, "pdm-value");
    const manual = element("textarea");
    manual.rows = 1;
    label(manual, "placeholder", "填写字段名", "Enter field name");
    label(manual, "ariaLabel", zh + " · 手动输入", en + " · manual entry");
    manual.value = value;
    const select = element("select");
    label(select, "ariaLabel", zh, en);
    let typed = false;
    manual.addEventListener("input", () => { typed = true; });
    function setOptions(next, current) {
        names = next;
        select.hidden = !next.length;
        if (!next.length) { manual.hidden = false; return; }
        const options = [label(new Option("", ""), "textContent", "选择字段…", "Select a field…"),
            ...next.map((name, i) => new Option(name, String(i))),
            label(new Option("", "manual"), "textContent", "手动填写…", "Enter manually…")];
        select.replaceChildren(...options);
        const index = next.indexOf(current);
        select.value = typed ? "manual" : index >= 0 ? String(index) : current ? "manual" : "";
        const wasFocused = document.activeElement === manual;
        manual.hidden = select.value !== "manual";
        if (wasFocused && manual.hidden) select.focus();
    }
    function read() {
        if (select.hidden || select.value === "manual") return manual.value;
        return select.value ? names[Number(select.value)] : "";
    }
    select.addEventListener("change", () => {
        manual.hidden = select.value !== "manual";
        if (!manual.hidden) manual.focus();
    });
    group.append(select, manual);
    setOptions(names, value);
    return { element: group, value: read, update: next => setOptions(next, read()) };
}

function openKeyPicker(node) {
    const widgets = ["left_keys", "right_keys"].map(name => node.widgets?.find(w => w.name === name));
    if (widgets.some(w => !w)) return;
    const dialog = element("dialog", undefined, "pandas-merge-picker");
    label(dialog, "ariaLabel", "选择关联字段", "Select join keys");
    const css = element("link");
    css.rel = "stylesheet";
    css.href = new URL("./merge_keys.css", import.meta.url).href;
    if (!document.querySelector("link[data-pandas-merge]")) {
        css.dataset.pandasMerge = "";
        document.head.append(css);
    }
    const heading = copy("h2", "选择关联字段", "Select join keys");
    const subtitle = copy("p", "每行匹配一对字段。使用多个字段时，所有字段都相同的记录才会匹配。",
        "Choose one pair of fields per row. If you add more pairs, records must match on every pair.", "pdm-instruction");
    const fields = element("div", undefined, "pdm-fields");
    const labels = element("div", undefined, "pdm-labels");
    labels.append(copy("span", "左表字段", "Left table field"), copy("span", "右表字段", "Right table field"));
    const errorLine = element("p", "", "pdm-error");
    errorLine.setAttribute("role", "alert");
    const footer = element("div", undefined, "pdm-footer");
    const cancel = button("取消", "Cancel", () => dialog.close());
    const raw = widgets.map(w => String(w.value ?? ""));
    let initial;
    try {
        initial = raw.map((value, i) => {
            try { return parseKeys(value); }
            catch (error) {
                throw fieldError(
                    (i === 0 ? "左" : "右") + "表关联键：" + error.zh,
                    (i === 0 ? "Left" : "Right") + " table join keys: " + error.en,
                );
            }
        });
    } catch (error) {
        label(errorLine, "textContent", error.zh + " 请关闭窗口，在节点上修正原字段列表。",
            error.en + " Close this dialog and correct the field list on the node.");
        footer.append(cancel);
        dialog.append(heading, errorLine, footer);
        mount(dialog);
        return;
    }
    const sources = ["left", "right"].map(name => linkedColumns(node, name));
    const options = sources.map(source => source.columns);
    const summary = element("p", "", "pdm-status");
    const note = names => names.length
        ? [`${names.length} 个候选字段`, `${names.length} available ${names.length === 1 ? "field" : "fields"}`]
        : ["手动填写", "manual entry"];
    const status = sources.map(source => source.request ? ["正在读取表头…", "reading headers…"] : note(source.columns));
    function updateStatus() {
        label(summary, "textContent", `左表 · ${status[0][0]}　　右表 · ${status[1][0]}`,
            `Left table · ${status[0][1]}　　Right table · ${status[1][1]}`);
    }
    updateStatus();
    const rows = new Map();
    function addRow(left = "", right = "") {
        const row = element("div", undefined, "pdm-row");
        const pair = [fieldControl("左表字段", "Left table field", options[0], left),
            fieldControl("右表字段", "Right table field", options[1], right)];
        const remove = button("×", "×", () => {
            row.remove(); rows.delete(row); label(errorLine, "textContent", "", "");
        }, "pdm-remove");
        label(remove, "ariaLabel", "移除此对字段", "Remove this field pair");
        label(remove, "title", "移除此对字段", "Remove this field pair");
        pair.forEach(control => row.append(control.element));
        row.append(remove); rows.set(row, pair); fields.append(row);
    }
    const length = Math.max(initial[0].length, initial[1].length);
    for (let i = 0; i < length; i++)
        addRow(initial[0][i] ?? "", initial[1][i] ?? "");
    if (!length) addRow();

    function apply() {
        const pairs = [...rows.values()].map(pair => pair.map(control => control.value()))
            .filter(pair => pair[0] || pair[1]);
        const chosen = [pairs.map(p => p[0]), pairs.map(p => p[1])];
        if (chosen.some(side => side.some(Boolean) && side.some(name => !name))) {
            label(errorLine, "textContent", "每组请填写左右字段。同名匹配时，可以让一整侧留空。",
                "Fill in both fields for each pair, or leave one entire side blank to match fields by name.");
            return;
        }
        if (chosen.some(side => side.some(Boolean) && new Set(side).size !== side.length)) {
            label(errorLine, "textContent", "同一张表的关联字段不能重复。",
                "A join field can only be used once per table.");
            return;
        }
        const values = chosen.map((side, i) => {
            const names = side.filter(Boolean);
            return JSON.stringify(names) === JSON.stringify(initial[i]) ? raw[i] : names.length ? JSON.stringify(names) : "";
        });
        if (values.some((value, i) => value !== raw[i])) {
            node.graph?.beforeChange?.();
            try {
                widgets.forEach((w, i) => {
                    if (w.value === values[i]) return;
                    w.value = values[i];
                    w.callback?.call(w, values[i], app.canvas, node);
                });
                node.setDirtyCanvas(true, true);
            } finally { node.graph?.afterChange?.(); }
        }
        dialog.close();
    }
    const add = button("＋ 添加一对", "+ Add field pair", () => addRow(), "pdm-add");
    const hint = copy("p", "同名字段可只填一侧。全部留空时，自动使用两表唯一的同名字段。",
        "For fields with matching names, fill in just one side. Leave both sides blank to use the tables’ only shared field name.", "pdm-hint");
    footer.append(cancel, button("应用关联键", "Apply join keys", apply, "pdm-apply"));
    dialog.append(heading, subtitle, summary, labels, fields, add, hint, errorLine, footer);
    mount(dialog);
    const controller = new AbortController();
    dialog.addEventListener("close", () => controller.abort(), {once: true});
    sources.forEach(async (source, side) => {
        if (!source.request) return;
        try {
            const response = await api.fetchApi("/pandas-tools/file-fields", {
                method: "POST", headers: {"Content-Type": "application/json", "Accept-Language": locale()},
                body: JSON.stringify(source.request), signal: controller.signal,
            });
            if (!response.ok) throw new Error(String(response.status));
            const { columns } = await response.json();
            if (!Array.isArray(columns) || !columns.every(name => typeof name === "string"))
                throw new Error(t("字段格式无效", "Invalid field list"));
            if (!dialog.open) return;
            options[side] = columns.slice(0, 2048);
            for (const pair of rows.values()) pair[side].update(options[side]);
            status[side] = note(options[side]);
        } catch {
            if (!dialog.open) return;
            status[side] = ["表头读取失败，可手动填写", "could not read headers. Enter fields manually."];
        }
        updateStatus();
    });
}

function mount(dialog) {
    dialog.lang = locale();
    const unsubscribe = onLocaleChange(() => {
        dialog.lang = locale();
        for (const el of [dialog, ...dialog.querySelectorAll("[data-pdm-i18n]")]) {
            for (const [property, words] of localized.get(el)) el[property] = t(...words);
        }
    });
    dialog.addEventListener("close", () => { unsubscribe(); dialog.remove(); }, {once: true});
    dialog.addEventListener("keydown", event => event.stopPropagation());
    document.body.append(dialog);
    dialog.showModal();
}

app.registerExtension({
    name: "Comfyui-Pandas.MergeKeys",
    nodeCreated(node) {
        if (!node.comfyClass?.startsWith("Pandas")) return;
        const previous = node.onExecuted;
        node.onExecuted = function (output) {
            previous?.apply(this, arguments);
            if (output?.pandas_columns || output?.pandas_profile) latestOutput.set(this, output);
        };
        if (node.comfyClass === "PandasMerge") {
            const w = node.addWidget("button", buttonName, null, () => openKeyPicker(node));
            w.serialize = false;
            bindNodeLocale(node, () => {
                w.label = t(buttonName, "Select join keys…");
                node.setDirtyCanvas(true);
            });
        }
    },
});
