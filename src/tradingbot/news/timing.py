"""Saf zaman dönüştürme ve BIST kapanış saati sinyal eşleme modülü.

Kurallar:
- Ağ, disk (YAML/SQLite) ve sistem saati (datetime.now) kullanmaz.
- Tüm zaman damgaları UTC (timezone.utc) olarak döndürülür ve karşılaştırılır.
- Sinyal günü eşlemesi Europe/Istanbul yerel saatine göre yapılır:
  * Normal işlem günü kapanışı: 18:10 (dahil)
  * Arife / yarım gün kapanışı: 12:40 (dahil; gün listesi config'ten gelir)
  * Saat bilgisi olmayan haberler muhafazakâr biçimde o günün 23:59'una atanır.
"""
from __future__ import annotations

import bisect
import re
from collections.abc import Sequence, Set
from datetime import datetime, time, timedelta, timezone, tzinfo
from email.utils import parsedate_to_datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

try:
    IST_TZ: tzinfo = ZoneInfo("Europe/Istanbul")
except ZoneInfoNotFoundError:
    IST_TZ = timezone(timedelta(hours=3))

UTC_TZ = timezone.utc

_YMD_RE = re.compile(
    r"^(?P<y>\d{4})[.\-/](?P<m>\d{2})[.\-/](?P<d>\d{2})"
    r"(?:[T\s]+(?P<H>\d{2}):(?P<M>\d{2})(?::(?P<S>\d{2}))?)?$"
)
_DMY_RE = re.compile(
    r"^(?P<d>\d{2})[.\-/](?P<m>\d{2})[.\-/](?P<y>\d{4})"
    r"(?:[T\s]+(?P<H>\d{2}):(?P<M>\d{2})(?::(?P<S>\d{2}))?)?$"
)


def parse_hhmm(val: str) -> time:
    """'HH:MM' metnini datetime.time nesnesine çevirir."""
    parts = str(val).strip().split(":")
    if len(parts) != 2:
        raise ValueError(f"Geçersiz saat biçimi (HH:MM bekleniyor): {val!r}")
    hh, mm = int(parts[0]), int(parts[1])
    return time(hour=hh, minute=mm)


def format_utc(dt: datetime) -> str:
    """Farkındalıklı (aware) datetime nesnesini UTC ISO-8601 metnine çevirir."""
    if dt.tzinfo is None:
        raise ValueError("Naive datetime kabul edilmez; önce saat dilimi atanmalı.")
    return dt.astimezone(UTC_TZ).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_to_utc(
    raw: str,
    assume_tz: tzinfo = IST_TZ,
    treat_midnight_as_missing: bool = False,
) -> tuple[datetime, bool]:
    """Haber yayın zamanını UTC datetime'a çevirir ve saat bilgisi varlığını döndürür.

    Returns:
        (available_at_utc, has_explicit_time)
        Saat bilgisi yoksa Europe/Istanbul 23:59:00 atanıp UTC'ye çevrilir.
    """
    text = str(raw).strip()
    if not text:
        raise ValueError("Boş tarih metni")

    # 1) RFC-2822 (Google News RSS pubDate: 'Thu, 03 Dec 2026 15:15:00 GMT')
    if "," in text:
        dt = parsedate_to_datetime(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=assume_tz)
        dt_ist = dt.astimezone(IST_TZ)
        has_time = True
        if treat_midnight_as_missing and (dt_ist.hour, dt_ist.minute, dt_ist.second) == (0, 0, 0):
            dt_ist = dt_ist.replace(hour=23, minute=59, second=0, microsecond=0)
            has_time = False
        return dt_ist.astimezone(UTC_TZ), has_time

    # 2) Türkiye yerel formatsız / noktalı / tireli tarih-saat ('2026.11.11 18:10:44' veya '11.11.2026')
    for pat in (_YMD_RE, _DMY_RE):
        m = pat.match(text)
        if m:
            y, mo, d = int(m.group("y")), int(m.group("m")), int(m.group("d"))
            if m.group("H") is None:
                dt_ist = datetime(y, mo, d, 23, 59, 0, tzinfo=IST_TZ)
                return dt_ist.astimezone(UTC_TZ), False
            hh = int(m.group("H"))
            mm = int(m.group("M"))
            ss = int(m.group("S") or 0)
            if treat_midnight_as_missing and (hh, mm, ss) == (0, 0, 0):
                dt_ist = datetime(y, mo, d, 23, 59, 0, tzinfo=IST_TZ)
                return dt_ist.astimezone(UTC_TZ), False
            dt_ist = datetime(y, mo, d, hh, mm, ss, tzinfo=assume_tz).astimezone(IST_TZ)
            return dt_ist.astimezone(UTC_TZ), True

    # 3) Genel ISO-8601 (örn. '2026-12-03T18:10:00+03:00' veya '...Z')
    iso_text = text[:-1] + "+00:00" if text.endswith("Z") else text
    dt = datetime.fromisoformat(iso_text)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=assume_tz)
    dt_ist = dt.astimezone(IST_TZ)
    has_time = True
    if treat_midnight_as_missing and (dt_ist.hour, dt_ist.minute, dt_ist.second) == (0, 0, 0):
        dt_ist = dt_ist.replace(hour=23, minute=59, second=0, microsecond=0)
        has_time = False
    return dt_ist.astimezone(UTC_TZ), has_time


def assign_signal_date(
    available_at_utc: datetime,
    trading_dates: Sequence[str],
    half_days: Set[str] = frozenset(),
    regular_close: time = time(18, 10),
    half_day_close: time = time(12, 40),
) -> str | None:
    """Haberin hangi işlem gününün (T) kapanış sinyaline gireceğini belirler.

    - available_at_utc UTC farkındalıklı olmalıdır.
    - d = yerel (Europe/Istanbul) takvim günü.
    - d işlem günü ise ve yerel saat <= kapanış(d) ise T = d (T+1 açılışta icra).
    - Aksi halde T = d'den sonraki ilk işlem günü.
    - Takvim aralığı dışındaysa None döner.
    """
    if available_at_utc.tzinfo is None:
        raise ValueError("available_at_utc timezone-aware (UTC) olmalıdır.")
    if not trading_dates:
        return None

    dt_ist = available_at_utc.astimezone(IST_TZ)
    day_iso = dt_ist.date().isoformat()
    local_t = dt_ist.timetz().replace(tzinfo=None)

    idx = bisect.bisect_left(trading_dates, day_iso)
    if idx >= len(trading_dates):
        return None

    candidate = trading_dates[idx]
    if candidate == day_iso:
        cutoff = half_day_close if day_iso in half_days else regular_close
        if local_t <= cutoff:
            return candidate
        return trading_dates[idx + 1] if (idx + 1) < len(trading_dates) else None

    # Hafta sonu veya resmî tatil gününde gelen haber sonraki ilk işlem gününe atanır
    return candidate