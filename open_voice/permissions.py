from __future__ import annotations

import time
from typing import Any, Optional

try:  # Qt is present inside Anki but not in the plain unit-test environment.
    from PyQt6.QtCore import QUrl
    from PyQt6.QtWebEngineCore import QWebEnginePage
except Exception:  # pragma: no cover - exercised only outside Anki
    QUrl = None  # type: ignore[assignment]
    QWebEnginePage = None  # type: ignore[assignment]

try:
    from PyQt6.QtWebEngineCore import QWebEnginePermission
except Exception:  # pragma: no cover - Qt < 6.8
    QWebEnginePermission = None  # type: ignore[assignment]


class PermissionBridge:
    """Grant microphone permission only after an explicit add-on request.

    The bridge supports both the legacy ``featurePermissionRequested`` signal
    and Qt 6.8+'s ``permissionRequested`` signal. Non-audio permissions are
    always denied so a card template cannot quietly ask for camera access.
    """

    def __init__(self, allow_window_seconds: float = 120.0) -> None:
        self.allow_window_seconds = max(5.0, float(allow_window_seconds))
        self._allow_until = 0.0
        self._pages: list[Any] = []

    def allow_next_request(self) -> None:
        self._allow_until = time.monotonic() + self.allow_window_seconds

    def is_allowed(self) -> bool:
        return time.monotonic() <= self._allow_until

    def attach(self, page: Any) -> bool:
        if page is None or page in self._pages:
            return False
        attached = False
        signal = getattr(page, "permissionRequested", None)
        if signal is not None:
            try:
                signal.connect(self._on_permission_requested)
                attached = True
            except Exception:
                pass
        signal = getattr(page, "featurePermissionRequested", None)
        if signal is not None:
            try:
                signal.connect(self._on_feature_permission_requested)
                attached = True
            except Exception:
                pass
        if attached:
            self._pages.append(page)
        return attached

    def detach(self, page: Any) -> None:
        if page in self._pages:
            self._pages.remove(page)

    def _on_permission_requested(self, permission: Any) -> None:
        try:
            permission_type = permission.permissionType()
        except Exception:
            return
        is_audio = self._is_modern_audio(permission_type)
        try:
            if is_audio and self.is_allowed():
                permission.grant()
            else:
                permission.deny()
        except Exception:
            pass

    def _on_feature_permission_requested(self, origin: Any, feature: Any) -> None:
        if not self.is_allowed() or not self._is_legacy_audio(feature):
            self._deny_legacy(origin, feature)
            return
        page = self._pages[-1] if self._pages else None
        setter = getattr(page, "setFeaturePermission", None)
        if setter is None or QWebEnginePage is None:
            return
        try:
            setter(origin, feature, QWebEnginePage.PermissionPolicy.PermissionGrantedByUser)
        except Exception:
            pass

    def _deny_legacy(self, origin: Any, feature: Any) -> None:
        page = self._pages[-1] if self._pages else None
        setter = getattr(page, "setFeaturePermission", None)
        if setter is None or QWebEnginePage is None:
            return
        try:
            setter(origin, feature, QWebEnginePage.PermissionPolicy.PermissionDeniedByUser)
        except Exception:
            pass

    @staticmethod
    def _is_modern_audio(permission_type: Any) -> bool:
        if QWebEnginePermission is None:
            return str(permission_type).endswith("MediaAudioCapture")
        try:
            return permission_type == QWebEnginePermission.PermissionType.MediaAudioCapture
        except Exception:
            return str(permission_type).endswith("MediaAudioCapture")

    @staticmethod
    def _is_legacy_audio(feature: Any) -> bool:
        if QWebEnginePage is None:
            return str(feature).endswith("MediaAudioCapture")
        try:
            return feature == QWebEnginePage.Feature.MediaAudioCapture
        except Exception:
            return str(feature).endswith("MediaAudioCapture")
