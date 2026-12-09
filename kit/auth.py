"""Key auth: a request is let in when it carries "Authorization: Bearer
<key>". A browser opened on the module by hand (its page at ?key=<key>)
gets the key as a cookie of this module's own name, so several modules
on 127.0.0.1 never log each other out."""

import hmac
import re


class KeyAuth:
    def __init__(self, key: str, module_id: str = "module", cookies: bool = True):
        self._key = key.encode("utf-8")
        self._cookies = cookies
        self.cookie_name = "agi_key_" + re.sub(r"[^a-z0-9]", "_", module_id.lower())

    def _same(self, got: str) -> bool:
        return bool(self._key) and hmac.compare_digest(got.encode("utf-8"), self._key)

    def allows(self, authorization: str = "", cookie: str = "") -> bool:
        scheme, _, token = (authorization or "").strip().partition(" ")
        if scheme.lower() == "bearer" and self._same(token.strip()):
            return True
        if self._cookies:
            for part in (cookie or "").split(";"):
                name, _, value = part.strip().partition("=")
                if name == self.cookie_name and self._same(value):
                    return True
        return False

    def allows_key(self, key: str) -> bool:
        return self._cookies and self._same(key or "")

    def cookie(self) -> str:
        return f"{self.cookie_name}={self._key.decode('utf-8')}; HttpOnly; SameSite=Strict; Path=/"
