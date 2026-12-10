"""Client for the user's existing HAX_RESELLER service."""
from __future__ import annotations
import base64
import binascii
import threading
import time
from urllib.parse import quote
from typing import Any
import requests
from config import HAX_API_BASE_URL, HAX_ADMIN_USERNAME, HAX_ADMIN_PASSWORD

class HaxApiError(RuntimeError):
    pass

class HaxApi:
    def __init__(self) -> None:
        self.base_url = HAX_API_BASE_URL.rstrip("/")
        self.session = requests.Session()
        self._token = ""
        self._token_expiry = 0.0
        self._lock = threading.RLock()

    def _login(self) -> None:
        if not HAX_ADMIN_USERNAME or not HAX_ADMIN_PASSWORD:
            raise HaxApiError("أضف HAX_ADMIN_USERNAME و HAX_ADMIN_PASSWORD إلى متغيرات الاستضافة.")
        try:
            response = self.session.post(
                f"{self.base_url}/api/auth/admin/login",
                json={"username": HAX_ADMIN_USERNAME, "password": HAX_ADMIN_PASSWORD},
                timeout=15,
            )
            data = response.json() if response.content else {}
        except (requests.RequestException, ValueError) as exc:
            raise HaxApiError(f"تعذر تسجيل الدخول إلى خادم HAX: {exc}") from exc
        if not response.ok or not data.get("token"):
            raise HaxApiError(str(data.get("error", f"HTTP {response.status_code}")))
        self._token = str(data["token"])
        self._token_expiry = time.time() + max(60, int(data.get("expiresIn", 28800)) - 120)

    def _request(self, method: str, path: str, auth: bool = True, body: dict | None = None) -> dict[str, Any]:
        headers = {"Accept": "application/json"}
        if auth:
            with self._lock:
                if not self._token or time.time() >= self._token_expiry:
                    self._login()
                headers["Authorization"] = f"Bearer {self._token}"
        try:
            response = self.session.request(method, self.base_url + path, headers=headers, json=body, timeout=20)
            data = response.json() if response.content else {}
            if response.status_code == 401 and auth:
                with self._lock:
                    self._token = ""
                    self._login()
                    headers["Authorization"] = f"Bearer {self._token}"
                response = self.session.request(method, self.base_url + path, headers=headers, json=body, timeout=20)
                data = response.json() if response.content else {}
        except (requests.RequestException, ValueError) as exc:
            raise HaxApiError(f"تعذر الاتصال بخادم HAX: {exc}") from exc
        if not response.ok:
            raise HaxApiError(str(data.get("error", f"خطأ الخادم HTTP {response.status_code}")))
        return data if isinstance(data, dict) else {}

    def health(self): return self._request("GET", "/health", auth=False)
    def maintenance(self): return self._request("GET", "/api/public/maintenance", auth=False)
    def set_maintenance(self, active: bool):
        return self._request("PATCH", "/api/admin/settings/maintenance", body={"client": bool(active)})
    def overview(self): return self._request("GET", "/api/admin/overview")
    def list_keys(self): return self._request("GET", "/api/admin/keys").get("keys", [])
    def create_keys(self, duration_ms: int, quantity: int = 1, devices: int = 1):
        return self._request("POST", "/api/admin/keys", body={
            "durationMs": int(duration_ms), "quantity": int(quantity), "devices": int(devices)
        }).get("keys", [])

    # HAPP REDLINE site-only access keys: isolated from normal HAX subscription keys.
    def create_happ_site_keys(self, duration_ms: int, quantity: int = 1):
        return self._request("POST", "/api/admin/happ-site/keys", body={
            "durationMs": int(duration_ms), "quantity": int(quantity)
        }).get("keys", [])

    def list_happ_site_keys(self):
        return self._request("GET", "/api/admin/happ-site/keys").get("keys", [])

    def set_happ_site_key_active(self, key_id: str, active: bool):
        return self._request(
            "PATCH", f"/api/admin/happ-site/keys/{quote(key_id, safe='')}",
            body={"isActive": bool(active)}
        )

    def delete_happ_site_key(self, key_id: str):
        return self._request("DELETE", f"/api/admin/happ-site/keys/{quote(key_id, safe='')}")
    def reset_key(self, key_id: str):
        return self._request("POST", f"/api/admin/keys/{quote(key_id, safe='')}/reset", body={})

    def set_key_active(self, key_id: str, active: bool):
        return self._request("PATCH", f"/api/admin/keys/{quote(key_id, safe='')}", body={"isActive": bool(active)})

    def set_key_expired_message(self, key_id: str):
        return self._request(
            "POST",
            f"/api/admin/keys/{quote(key_id, safe='')}/expired-message",
            body={}
        )
    def check_key(self, code: str):
        return self._request("POST", "/api/check", auth=False, body={"code": code})

    def subscription_config_status(self):
        return self._request("GET", "/api/admin/subscription-config/status")

    def replace_subscription_config(self, content_base64: str, filename: str = "uploaded-file.bin",
                                     content_type: str = "application/octet-stream"):
        try:
            payload = base64.b64decode(content_base64, validate=True)
        except (ValueError, binascii.Error) as exc:
            raise HaxApiError("تعذر تجهيز الملف المرسل.") from exc
        if not payload:
            raise HaxApiError("الملف فارغ.")
        if len(payload) > 4 * 1024 * 1024:
            raise HaxApiError("حجم الملف يتجاوز 4 ميغابايت.")

        headers = {
            "Accept": "application/json",
            "Content-Type": "application/octet-stream",
            "X-HAX-Original-Filename": quote(str(filename)[:160], safe=""),
            "X-HAX-Original-Mime-Type": quote(str(content_type)[:120], safe=""),
        }
        with self._lock:
            if not self._token or time.time() >= self._token_expiry:
                self._login()
            headers["Authorization"] = f"Bearer {self._token}"
        try:
            response = self.session.put(
                self.base_url + "/api/admin/subscription-config",
                headers=headers, data=payload, timeout=45
            )
            data = response.json() if response.content else {}
            if response.status_code == 401:
                with self._lock:
                    self._token = ""
                    self._login()
                    headers["Authorization"] = f"Bearer {self._token}"
                response = self.session.put(
                    self.base_url + "/api/admin/subscription-config",
                    headers=headers, data=payload, timeout=45
                )
                data = response.json() if response.content else {}
        except (requests.RequestException, ValueError) as exc:
            raise HaxApiError(f"تعذر الاتصال بخادم HAX لتحديث ملف الاشتراك: {exc}") from exc
        if not response.ok:
            raise HaxApiError(str(data.get("error", f"خطأ الخادم HTTP {response.status_code}")))
        return data if isinstance(data, dict) else {}

    def site_overview(self):
        return self._request("GET", "/api/admin/site/overview")

    def security_overview(self):
        return self._request("GET", "/api/admin/security/overview")

    def security_events(self, limit: int = 30):
        return self._request(
            "GET",
            "/api/admin/security/events?limit=" + str(max(1, min(100, int(limit))))
        ).get("events", [])

    def security_devices(self):
        return self._request("GET", "/api/admin/security/devices").get("devices", [])

    def create_security_backup(self):
        return self._request("POST", "/api/admin/security/backup", body={}).get("backup", {})

    def unlink_security_device(self, key_id: str):
        return self._request(
            "POST",
            f"/api/admin/security/keys/{quote(str(key_id), safe='')}/unlink",
            body={}
        )

    def site_visitors(self, limit: int = 30, search: str = ""):
        from urllib.parse import urlencode
        query = urlencode({"limit": max(1, min(100, int(limit))), "search": str(search)[:100]})
        return self._request("GET", "/api/admin/site/visitors?" + query).get("visitors", [])

    def site_bans(self):
        return self._request("GET", "/api/admin/site/bans").get("bans", [])

    def site_blocked_devices(self):
        return self._request("GET", "/api/admin/site/blocked-devices").get("devices", [])

    def site_attacks(self, limit: int = 30):
        return self._request("GET", "/api/admin/security/attacks?limit=" + str(max(1, min(100, int(limit))))).get("attacks", [])

    def ban_site_attack(self, attack_id: str):
        return self._request(
            "POST",
            f"/api/admin/security/attacks/{quote(str(attack_id), safe='')}/ban",
            body={}
        )

    def ban_site_attack_key(self, attack_id: str):
        return self._request(
            "POST",
            f"/api/admin/security/attacks/{quote(str(attack_id), safe='')}/ban-key",
            body={}
        )

    def ban_site_ip(self, ip: str, reason: str = "حظر إداري"):
        return self._request("POST", "/api/admin/site/bans", body={"ip": ip, "reason": reason})

    def ban_site_visitor(self, visitor_id: str, reason: str = "حظر زائر من الموقع"):
        return self._request("POST", f"/api/admin/site/visitors/{quote(visitor_id, safe='')}/ban", body={"reason": reason})

    def unban_site_ip(self, ban_id: str):
        return self._request("DELETE", f"/api/admin/site/bans/{quote(ban_id, safe='')}")


hax_api = HaxApi()
