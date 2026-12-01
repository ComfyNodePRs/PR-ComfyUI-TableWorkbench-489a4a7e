import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";

const listeners = new Set();
const nodeBindings = new WeakMap();
const catalogs = {};

export function locale() {
    const setting = app.extensionManager?.setting?.get?.("Comfy.Locale")
        || app.ui?.settings?.getSettingValue?.("Comfy.Locale");
    const language = setting || document.documentElement.lang || navigator.language;
    return /^zh(?:[-_]|$)/i.test(language) ? "zh" : "en";
}

export function t(zh, en) {
    return locale() === "zh" ? zh : en;
}

export function onLocaleChange(refresh) {
    listeners.add(refresh);
    return () => listeners.delete(refresh);
}

function refreshAll() {
    for (const refresh of listeners) refresh();
}

export function bindNodeLocale(node, refresh) {
    let callbacks = nodeBindings.get(node);
    if (!callbacks) {
        callbacks = new Set();
        nodeBindings.set(node, callbacks);
        const update = () => {
            for (const fn of callbacks) fn();
            node.setDirtyCanvas?.(true, true);
        };
        if (node.graph) listeners.add(update);
        const added = node.onAdded;
        node.onAdded = function (...args) {
            const result = added?.apply(this, args);
            listeners.add(update);
            update();
            return result;
        };
        const removed = node.onRemoved;
        node.onRemoved = function (...args) {
            listeners.delete(update);
            return removed?.apply(this, args);
        };
    }
    callbacks.add(refresh);
    refresh();
}

function localizeWidgets(node) {
    const language = locale();
    const catalog = catalogs[language];
    const definition = catalog?.nodeDefs?.[node.comfyClass];
    if (!definition) return;
    const other = catalogs[language === "en" ? "zh" : "en"]?.nodeDefs?.[node.comfyClass];
    if ([node.comfyClass, definition.display_name, other?.display_name].includes(node.title)) {
        node.title = definition.display_name;
    }
    for (const input of node.inputs ?? []) {
        const text = definition.inputs[input.name];
        if (text) input.localized_name = text.name;
    }
    for (const [index, output] of (node.outputs ?? []).entries()) {
        const text = definition.outputs[index];
        if (text) output.localized_name = text.name;
    }
    const { comboOptions, placeholders } = catalog.tableWorkbench;
    for (const widget of node.widgets ?? []) {
        const text = definition.inputs[widget.name];
        if (!text) continue;
        widget.label = text.name;
        if (text.tooltip) widget.tooltip = text.tooltip;
        if (widget.type === "combo") {
            widget.options.getOptionLabel = value => Object.hasOwn(comboOptions, value)
                ? comboOptions[value] : String(value ?? "");
        }
        const placeholder = placeholders[node.comfyClass]?.[widget.name];
        if (placeholder) {
            widget.options.placeholder = placeholder;
            if (widget.inputEl) widget.inputEl.placeholder = placeholder;
        }
    }
}

app.registerExtension({
    name: "TableWorkbench.Localization",
    async init() {
        const translations = await api.getCustomNodesI18n();
        for (const language of ["en", "zh"]) {
            const catalog = translations[language];
            if (catalog?.tableWorkbench) catalogs[language] = catalog;
        }
        app.ui.settings.addEventListener("Comfy.Locale.change", refreshAll);
        refreshAll();
    },
    getCustomWidgets() {
        return {
            TABLE_WORKBENCH_LOCALE(node, name) {
                // Send the viewer's language in the API prompt, independent of saved widget values.
                const widget = node.addCustomWidget({
                    name, type: "hidden", hidden: true, serialize: false,
                    options: { socketless: true }, value: "", serializeValue: locale,
                    computeSize: () => [0, 0], draw() {},
                });
                return { widget };
            },
        };
    },
    nodeCreated(node) {
        if (node.widgets?.some(widget => widget.name === "ui_language" && widget.type === "hidden")) {
            bindNodeLocale(node, () => localizeWidgets(node));
        }
    },
    loadedGraphNode(node) {
        if (nodeBindings.has(node)) localizeWidgets(node);
    },
});
