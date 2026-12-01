"""Use the language of the submitting client for this execution or request."""

from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps

from comfy_api.latest import io


# API prompts saved before localization have no language input.
_language = ContextVar("table_workbench_language", default="zh")
_language_type = io.Custom("TABLE_WORKBENCH_LOCALE")


def language_input():
    return _language_type.Input("ui_language", optional=True, extra_dict={"socketless": True, "hidden": True})


def tr(zh, en):
    return zh if _language.get() == "zh" else en


@contextmanager
def use_language(language):
    preferred = str(language).split(",", 1)[0].split(";", 1)[0].strip().lower().replace("_", "-")
    token = _language.set("zh" if preferred.split("-", 1)[0] == "zh" else "en")
    try:
        yield
    finally:
        _language.reset(token)


def localized(execute):
    @wraps(execute)
    def run(cls, *args, ui_language=None, **kwargs):
        if ui_language is None:
            return execute(cls, *args, **kwargs)
        with use_language(ui_language):
            return execute(cls, *args, **kwargs)

    return run
