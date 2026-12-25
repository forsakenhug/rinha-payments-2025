"""Model the Rinha payment wire contract without binary floating-point amounts."""

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
import json
from uuid import UUID

MAX_CENTS = 999_999_999_999
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def wire_time(value):
    return value.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def parse_time(value):
    timestamp = datetime.fromisoformat(value)
    if "T" not in value or timestamp.utcoffset() != timezone.utc.utcoffset(timestamp):
        raise ValueError("expected an ISO-8601 timestamp in UTC")
    elapsed = timestamp - EPOCH
    return (elapsed.days * 86400 + elapsed.seconds) * 1000000 + elapsed.microseconds


def money(cents):
    return f"{cents // 100}.{cents % 100:02d}"


def make_json(value):
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, dict):
        return "{" + ",".join(json.dumps(k) + ":" + make_json(v) for k, v in value.items()) + "}"
    return json.dumps(value, separators=(",", ":"), allow_nan=False)


@dataclass(frozen=True)
class Payment:
    key: str
    cents: int
    requested_at: str

    @classmethod
    def read(cls, data, clock=lambda: datetime.now(timezone.utc)):
        try:
            payload = json.loads(data, parse_int=Decimal, parse_float=Decimal)
            key = str(UUID(payload["correlationId"]))
            amount = payload["amount"]
            if not isinstance(amount, Decimal) or not amount.is_finite():
                raise ValueError("amount must be a number")
            # Bound input before multiplication, and reject fractions of a cent.
            if not Decimal("0.01") <= amount <= Decimal(MAX_CENTS) / 100:
                raise ValueError("amount is outside the accepted range")
            num, den = amount.as_integer_ratio()
            cents, remainder = divmod(num * 100, den)
            if remainder:
                raise ValueError("amount must have cent precision")
            return cls(key, cents, wire_time(clock()))
        except (KeyError, TypeError, AttributeError, ArithmeticError, OverflowError) as err:
            raise ValueError("invalid payment payload") from err

    def processor_body(self):
        return make_json({
            "correlationId": self.key,
            "amount": Decimal(money(self.cents)),
            "requestedAt": self.requested_at,
        }).encode()
