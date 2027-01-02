"""Plik kalendarza ICS z wydarzeń: strefa, ucieczki, zawijanie linii i kolejność. Bez zegara, bazy i reguł."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime

MAKS_OKTETOW_LINII = 75
# Część zawinięta zaczyna się spacją, więc na treść zostaje o jeden oktet mniej.
MAKS_OKTETOW_ZAWIJKI = MAKS_OKTETOW_LINII - 1

# Reguły strefy w postaci RFC 5545: zmiana na letni w ostatnią niedzielę marca o 2:00, na zimowy w ostatnią niedzielę października o 3:00 czasu letniego.
_STREFA_WARSZAWA: tuple[str, ...] = (
    "BEGIN:VTIMEZONE",
    "TZID:Europe/Warsaw",
    "BEGIN:STANDARD",
    "DTSTART:19701025T030000",
    "RRULE:FREQ=YEARLY;BYMONTH=10;BYDAY=-1SU",
    "TZOFFSETFROM:+0200",
    "TZOFFSETTO:+0100",
    "TZNAME:CET",
    "END:STANDARD",
    "BEGIN:DAYLIGHT",
    "DTSTART:19700329T020000",
    "RRULE:FREQ=YEARLY;BYMONTH=3;BYDAY=-1SU",
    "TZOFFSETFROM:+0100",
    "TZOFFSETTO:+0200",
    "TZNAME:CEST",
    "END:DAYLIGHT",
    "END:VTIMEZONE",
)


@dataclass(frozen=True, slots=True)
class Wydarzenie:
    uid: str
    dzien: date
    tytul: str
    opis: str
    przypomnienie: bool


def zbuduj(wydarzenia: tuple[Wydarzenie, ...], *, wytworzono: datetime) -> bytes:
    # Bez strefy nie wiadomo, jaki to moment w UTC, więc DTSTAMP nie miałby sensu.
    if wytworzono.tzinfo is None:
        raise ValueError("Czas wytworzenia kalendarza musi mieć strefę.")
    znacznik = wytworzono.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
    linie: list[str] = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//eLiczydlo//Terminy//PL",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        *_STREFA_WARSZAWA,
    ]
    # Kolejność zależy tylko od dnia i UID, więc ta sama lista daje te same bajty niezależnie od wejścia.
    for wydarzenie in sorted(wydarzenia, key=lambda w: (w.dzien, w.uid)):
        linie.extend(_wydarzenie(wydarzenie, znacznik))
    linie.append("END:VCALENDAR")
    return _zloz(linie)


def _wydarzenie(wydarzenie: Wydarzenie, znacznik: str) -> list[str]:
    linie = [
        "BEGIN:VEVENT",
        f"UID:{_tekst(wydarzenie.uid)}",
        f"DTSTAMP:{znacznik}",
        f"DTSTART;TZID=Europe/Warsaw:{_czas(wydarzenie.dzien, 9)}",
        f"DTEND;TZID=Europe/Warsaw:{_czas(wydarzenie.dzien, 10)}",
        f"SUMMARY:{_tekst(wydarzenie.tytul)}",
    ]
    if wydarzenie.opis:
        linie.append(f"DESCRIPTION:{_tekst(wydarzenie.opis)}")
    linie.append("TRANSP:TRANSPARENT")
    if wydarzenie.przypomnienie:
        linie += [
            "BEGIN:VALARM",
            "ACTION:DISPLAY",
            "TRIGGER:-P1D",
            f"DESCRIPTION:{_tekst(wydarzenie.tytul)}",
            "END:VALARM",
        ]
    linie.append("END:VEVENT")
    return linie


def _czas(dzien: date, godzina: int) -> str:
    return f"{dzien:%Y%m%d}T{godzina:02d}0000"


def _tekst(wartosc: str) -> str:
    # Ukośnik idzie pierwszy, bo inaczej zaczepiłby o ucieczki dopisane przez kolejne zamiany.
    return (
        wartosc.replace("\r\n", "\n")
        .replace("\r", "\n")
        .replace("\\", "\\\\")
        .replace(";", "\\;")
        .replace(",", "\\,")
        .replace("\n", "\\n")
    )


def _zloz(linie: list[str]) -> bytes:
    fizyczne: list[str] = []
    for linia in linie:
        fizyczne.extend(_zawin(linia))
    return "".join(f"{linia}\r\n" for linia in fizyczne).encode("utf-8")


def _zawin(linia: str) -> list[str]:
    # Cięcie po znaku, nie po bajcie, bo polska litera w UTF-8 ma dwa oktety i rozcięta psuje plik.
    czesci: list[str] = []
    bierzaca = ""
    oktety = 0
    limit = MAKS_OKTETOW_LINII
    for znak in linia:
        rozmiar = len(znak.encode("utf-8"))
        if oktety + rozmiar > limit:
            czesci.append(bierzaca)
            bierzaca = ""
            oktety = 0
            limit = MAKS_OKTETOW_ZAWIJKI
        bierzaca += znak
        oktety += rozmiar
    czesci.append(bierzaca)
    return [czesci[0], *(f" {czesc}" for czesc in czesci[1:])]
