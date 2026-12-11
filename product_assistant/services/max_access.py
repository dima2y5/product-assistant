import base64
import hmac
import re
from binascii import Error as Base64Error

from sqlalchemy import delete
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from max_messenger import Update
from product_assistant.core.database import get_db_connection
from product_assistant.models.schema import MaxAccessGrant


def normalize_phone(value: str) -> str | None:
    value = re.sub(r"[ \t().-]", "", value.strip())
    if re.fullmatch(r"8[0-9]{10}", value):
        value = "7" + value[1:]
    digits = value.removeprefix("+")
    return digits if re.fullmatch(r"[1-9][0-9]{1,14}", digits) else None


def _signature_bytes(signature: str) -> bytes:
    if re.fullmatch(r"[0-9a-fA-F]{64}", signature):
        return bytes.fromhex(signature)
    try:
        return base64.b64decode(signature + "=" * (-len(signature) % 4), altchars=b"-_", validate=True)
    except (Base64Error, ValueError):
        return b""


class MaxAccess:
    def __init__(self, bot_token: str, allowed_phones: str):
        self._key = bot_token.encode()
        self._allowed = set()
        for value in allowed_phones.split(","):
            if not value.strip():
                continue
            phone = normalize_phone(value)
            if phone is None:
                raise ValueError("MAX_ALLOWED_PHONES содержит номер в неверном формате")
            self._allowed.add(self._phone_hash(phone))

    def _phone_hash(self, phone: str) -> str:
        return hmac.digest(self._key, f"product-assistant/max-phone/{phone}".encode(), "sha256").hex()

    def allowed(self, user_id: int) -> bool:
        if not self._allowed:
            return False
        with get_db_connection() as session:
            grant = session.get(MaxAccessGrant, user_id)
            return grant is not None and grant.phone_hash in self._allowed

    def verified_phone(self, update: Update, contact: dict) -> str | None:
        vcard = contact.get("vcf_info")
        signature = contact.get("hash")
        if update.forwarded() or not isinstance(vcard, str) or not isinstance(signature, str):
            return None
        max_info = contact.get("max_info")
        if max_info is not None and max_info.get("user_id") != update.user():
            return None

        # MAX может передать переносы строк vCard в экранированном виде.
        vcard = vcard.replace(r"\r\n", "\r\n")
        expected = hmac.digest(self._key, vcard.encode(), "sha256")
        if not hmac.compare_digest(_signature_bytes(signature), expected):
            return None

        unfolded = re.sub(r"\r?\n[ \t]", "", vcard)
        numbers = re.findall(r"^TEL(?:;[^:\r\n]*)?:(?:tel:)?([^\r\n]+)", unfolded, re.M | re.I)
        return normalize_phone(numbers[0]) if len(numbers) == 1 else None

    def authorize(self, user_id: int, phone: str) -> bool:
        digest = self._phone_hash(phone)
        allowed = digest in self._allowed
        with get_db_connection() as session, session.begin():
            if allowed:
                insert = sqlite_insert if session.get_bind().dialect.name == "sqlite" else postgres_insert
                grant = insert(MaxAccessGrant).values(user_id=user_id, phone_hash=digest)
                session.execute(grant.on_conflict_do_update(
                    index_elements=[MaxAccessGrant.user_id],
                    set_={"phone_hash": grant.excluded.phone_hash},
                ))
            else:
                session.execute(delete(MaxAccessGrant).where(MaxAccessGrant.user_id == user_id))
        return allowed
