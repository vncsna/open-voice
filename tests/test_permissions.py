import time
import unittest

from open_voice.permissions import PermissionBridge

try:
    from PyQt6.QtWebEngineCore import QWebEnginePermission
except Exception:  # pragma: no cover
    QWebEnginePermission = None


class FakePermission:
    def __init__(self, permission_type):
        self.permission_type = permission_type
        self.granted = False
        self.denied = False

    def permissionType(self):
        return self.permission_type

    def grant(self):
        self.granted = True

    def deny(self):
        self.denied = True


class FakeSignal:
    def __init__(self):
        self.handler = None

    def connect(self, handler):
        self.handler = handler


class FakePage:
    def __init__(self):
        self.permissionRequested = FakeSignal()
        self.featurePermissionRequested = FakeSignal()
        self.feature_calls = []
        self._permission_signal = self.permissionRequested

    def setFeaturePermission(self, origin, feature, policy):
        self.feature_calls.append((origin, feature, policy))


@unittest.skipIf(QWebEnginePermission is None, "Qt 6.8+ permission API not available")
class PermissionBridgeTests(unittest.TestCase):
    def test_audio_granted_after_explicit_request(self):
        bridge = PermissionBridge(allow_window_seconds=30)
        bridge.allow_next_request()
        audio = QWebEnginePermission.PermissionType.MediaAudioCapture
        permission = FakePermission(audio)
        bridge._on_permission_requested(permission)
        self.assertTrue(permission.granted)
        self.assertFalse(permission.denied)

    def test_audio_denied_without_request(self):
        bridge = PermissionBridge()
        audio = QWebEnginePermission.PermissionType.MediaAudioCapture
        permission = FakePermission(audio)
        bridge._on_permission_requested(permission)
        self.assertFalse(permission.granted)
        self.assertTrue(permission.denied)

    def test_video_always_denied(self):
        bridge = PermissionBridge()
        bridge.allow_next_request()
        video = QWebEnginePermission.PermissionType.MediaVideoCapture
        permission = FakePermission(video)
        bridge._on_permission_requested(permission)
        self.assertTrue(permission.denied)

    def test_window_expires(self):
        bridge = PermissionBridge(allow_window_seconds=0)
        bridge._allow_until = time.monotonic() - 1
        self.assertFalse(bridge.is_allowed())


class PermissionBridgeLegacyTests(unittest.TestCase):
    def test_attach_connects_signals_once(self):
        bridge = PermissionBridge()
        page = FakePage()
        self.assertTrue(bridge.attach(page))
        self.assertFalse(bridge.attach(page))
        self.assertEqual(len(bridge._pages), 1)


if __name__ == "__main__":
    unittest.main()
