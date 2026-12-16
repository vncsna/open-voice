from __future__ import annotations

import logging


def get_logger(name: str = "open_voice") -> logging.Logger:
    """Return a logger that writes to Anki's per-add-on log when available.

    Anki stores add-on logs under ``<base>/logs/addons/<module>/<module>.log``.
    Outside a running Anki instance (for example in unit tests), fall back to
    the standard Python logger.
    """
    module = name or "open_voice"
    try:
        from aqt import mw

        manager = getattr(mw, "addonManager", None)
        if manager is not None:
            return manager.get_logger(module)
    except Exception:
        pass
    return logging.getLogger(module)
