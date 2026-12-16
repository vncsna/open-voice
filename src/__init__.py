from __future__ import annotations

from typing import Any, Optional

from aqt import gui_hooks, mw
from aqt.qt import QAction, QMessageBox
from aqt.reviewer import Reviewer

from .addon_log import get_logger
from .audio_client import OpenRouterClient
from .config import normalize_config
from .permissions import PermissionBridge
from .reviewer_controller import ReviewerController

_controller: Optional[ReviewerController] = None
_registered = False
logger = get_logger(__name__)


def _load_config() -> dict:
    try:
        raw = mw.addonManager.getConfig(__name__)
    except Exception:
        raw = None
    return normalize_config(raw)


def _inject_assets(web_content: Any, context: Any) -> None:
    if not isinstance(context, Reviewer):
        return
    package = __name__
    web_content.js.append(f"/_addons/{package}/web/recorder.js")
    web_content.css.append(f"/_addons/{package}/web/diff_panel.css")


def _test_connection() -> None:
    config = _load_config()
    client = OpenRouterClient.from_config(config)
    if not client.api_key:
        QMessageBox.warning(
            mw,
            "Open Voice",
            "Add an OpenRouter API key in Tools → Add-ons → Open Voice → Config first.",
        )
        return

    def op(_col: Any) -> Any:
        return client.test_key()

    def success(data: Any) -> None:
        label = ""
        if isinstance(data, dict):
            label = str(data.get("label") or data.get("name") or "")
        suffix = f"\n\nKey: {label}" if label else ""
        logger.info("OpenRouter connection test succeeded%s", f" ({label})" if label else "")
        QMessageBox.information(
            mw,
            "Open Voice",
            f"OpenRouter accepted the API key.{suffix}",
        )

    def failure(exc: Exception) -> None:
        logger.warning("OpenRouter connection test failed: %s", exc)
        QMessageBox.warning(
            mw,
            "Open Voice",
            f"Connection test failed:\n\n{exc}",
        )

    from aqt.operations import QueryOp

    QueryOp(parent=mw, op=op, success=success).without_collection().failure(
        failure
    ).run_in_background()


def _add_menu_action() -> None:
    menu = getattr(getattr(mw, "form", None), "menuTools", None)
    if menu is None:
        return
    action = QAction("Open Voice: Test connection", mw)
    action.triggered.connect(_test_connection)
    menu.addAction(action)


def _init() -> None:
    global _controller, _registered
    if _registered:
        return
    _registered = True

    mw.addonManager.setWebExports(__name__, r"web/.*")

    permissions = PermissionBridge()
    _controller = ReviewerController(mw, _load_config, permissions=permissions)

    gui_hooks.webview_will_set_content.append(_inject_assets)
    gui_hooks.webview_will_set_content.append(_controller.on_webview_will_set_content)
    gui_hooks.webview_did_receive_js_message.append(_controller.on_js_message)
    gui_hooks.reviewer_did_show_question.append(_controller.on_reviewer_did_show_question)
    gui_hooks.reviewer_did_show_answer.append(_controller.on_reviewer_did_show_answer)
    gui_hooks.reviewer_will_end.append(_controller.on_reviewer_will_end)

    _add_menu_action()
    logger.info("Open Voice add-on initialized")


if mw is not None and getattr(mw, "addonManager", None) is not None:
    _init()
