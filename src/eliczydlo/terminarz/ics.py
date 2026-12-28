"""Budowniczy pliku iCalendar (RFC 5545) z terminów podmiotu: czysta
funkcja tekstu, bez wejścia-wyjścia.

Terminy, które program już liczy dla Skrzynki pracy i Pulpitu, mają
dać się zabrać do kalendarza właściciela (Outlook, Google Calendar,
telefon), a jedyny powszechnie obsługiwany format to iCalendar. Ten
moduł zamienia listę wydarzeń na gotowe bajty pliku i niczego więcej:
nie czyta bazy, nie zna configu, nie zapisuje na dysk. Zbieranie
terminów i zapis pliku to `uslugi.kalendarz`. Rozdział jest ten sam co
przy XML-u PIT-36L (`podatki.pit36l_xml` buduje, `uslugi.podatki`
zapisuje): budowniczego da się porównać bajt w bajt ze wzorcem, a
zapis ma jedno miejsce w warstwie usług (reguła twarda 4).

Format trzyma się RFC 5545 dosłownie, bo czytelników .ics jest wiele
i każdy bywa wybredny:
- koniec linii to CRLF (par. 3.1), nie LF systemu, na którym akurat
  działa program;
- linia dłuższa niż 75 OKTETÓW jest złamana, a ciąg dalszy zaczyna
  się jedną spacją (par. 3.1); łamanie nigdy nie tnie znaku
  wielobajtowego, bo polski opis ma w UTF-8 po dwa bajty na literę;
- tekst w polach jest escapowany (par. 3.3.11): przecinek, średnik,
  ukośnik odwrotny i nowa linia, które w pliku mają znaczenie
  składniowe;
- każde wydarzenie ma `UID` stały w czasie: ten sam termin w kolejnym
  eksporcie dostaje ten sam identyfikator, więc kalendarz aktualizuje
  wpis zamiast dublować;
- `VTIMEZONE` dla Europy/Warszawy jest w pliku dokładnie jeden, a
  godziny lokalne wskazują na niego przez `TZID`: bez tego czytelnik
  pokazuje termin o złej godzinie albo w złym dniu po zmianie czasu.

Godzina wydarzenia to stała (9:00): terminy podatkowe nie mają godziny,
a kalendarz wymaga punktu w czasie. `TRANSP:TRANSPARENT`, bo przypomnienie
o terminie nie blokuje właścicielowi kalendarza. `VALARM` dzień
wcześniej: termin dnia 20. przypomina się 19., więc jest czas
złożyć dokument w godzinach pracy urzędu.
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta

from eliczydlo.terminarz.model import Termin

__all__ = [
    "GODZINA_WYDARZENIA",
    "PRODID",
    "STREFA",
    "Wydarzenie",
    "buduj",
    "uid_dla",
]

#: Identyfikator strefy z bazy tz (IANA), nie po polsku: czytelniki .ics
#: rozpoznają `Europe/Warsaw`, a nazwa własna wymagałaby od nich zgadywania.
STREFA = "Europe/Warsaw"

#: Identyfikator produktu, RFC 5545 par. 3.7.3: `//właściciel//produkt//język`.
PRODID = "-//eLiczydlo//Terminarz//PL"

#: Terminy podatkowe nie mają godziny; kalendarz potrzebuje punktu w
#: czasie, więc wszystkie wydarzenia stają o 9:00 czasu polskiego.
GODZINA_WYDARZENIA = time(9, 0)

#: Limit długości linii z RFC 5545 par. 3.1, w oktetach bez końca linii.
_LIMIT_OKTETOW = 75


@dataclass(frozen=True)
class Wydarzenie:
    """Jedno wydarzenie kalendarza: `opis` to `SUMMARY`, a
    `opis_szczegolowy` to `DESCRIPTION` (może być wielolinijkowy)."""

    uid: str
    data: date
    opis: str
    opis_szczegolowy: str


def uid_dla(termin: Termin) -> str:
    """Stały identyfikator wydarzenia dla terminu:
    `termin-{data_ustawowa}-{skrót opisu}@eliczydlo.pl`.

    Do identyfikatora wchodzi data USTAWOWA, nie efektywna: termin
    przesunięty z niedzieli na poniedziałek to wciąż ten sam termin
    (ta sama reguła, ten sam okres), a w kalendarzu właściciela ma
    zostać jednym wpisem, nie dwoma. Skrót opisu rozdziela terminy o
    tej samej dacie ustawowej (DRA i zaliczka PIT-36L oba 20.).
    Identyfikator nie zależy od dnia eksportu, więc kolejny eksport
    tego samego okresu aktualizuje wpisy po `UID`.

    Cudzysłowy „ i ” nie wchodzą do skrótu: wersja 0.2.0 pisała nazwę
    okresu bez nich, a ten sam termin ma zostać tym samym wpisem.

    Do skrótu wchodzi tylko pierwsza linia opisu. Dopiski zależne od stanu (uwaga do JPK, „Sprawdź, czy płatnik…” w ZUS-IWA,
    komunikat o pozycji bez rodzaju w PIT-4) idą po znaku nowej linii, więc ich pojawienie się albo zniknięcie nie tworzy drugiego wpisu."""
    opis = termin.opis.replace("„", "").replace("”", "")
    skrot = hashlib.sha256(opis.partition("\n")[0].encode("utf-8")).hexdigest()[:16]
    return f"termin-{termin.data_ustawowa.isoformat()}-{skrot}@eliczydlo.pl"


def _uciejsciej(tekst: str) -> str:
    """Escaping wartości tekstowej, RFC 5545 par. 3.3.11. Ukośnik
    odwrotny idzie pierwszy, żeby nie uciec własnych ucieczeń. Znak
    nowej linii (każdy z trzech, jakie bywają w opisach z okna) to
    literał `\\n`."""
    tekst = tekst.replace("\r\n", "\n").replace("\r", "\n")
    return (
        tekst.replace("\\", "\\\\")
        .replace(";", "\\;")
        .replace(",", "\\,")
        .replace("\n", "\\n")
    )


def _granica(napis: str, limit: int) -> int:
    """Ile znaków od początku `napis` mieści się w `limit` oktetach
    UTF-8; granica nigdy nie przecina znaku wielobajtowego."""
    oktety = 0
    for pozycja, znak in enumerate(napis):
        oktety += len(znak.encode("utf-8"))
        if oktety > limit:
            return pozycja
    return len(napis)


def _zlam(napis: str) -> list[str]:
    """Linie po złamaniu (RFC 5545 par. 3.1): pierwsza do 75 oktetów,
    każda następna zaczyna się jedną spacją i razem z nią mieści się
    w 75 oktetach. Czytelnik usuwa koniec linii i tę jedną spację,
    więc wartość wraca w całości."""
    linie: list[str] = []
    pozostaly = napis
    while True:
        granica = _granica(pozostaly, _LIMIT_OKTETOW)
        linie.append(pozostaly[:granica])
        pozostaly = pozostaly[granica:]
        if not pozostaly:
            return linie
        pozostaly = " " + pozostaly


def _vtimezone() -> list[str]:
    """Jedna strefa `Europe/Warsaw`: CET (+01:00) i CEST (+02:00) z
    regułami unijnego czasu letniego (ostatnia niedziela marca i
    ostatnia niedziela października o 01:00 UTC, czyli o 02:00 CET
    i o 03:00 CEST). `RRULE` zamiast listy lat: plik ma być poprawny
    także za dziesięć lat, bez corocznego eksportu."""
    return [
        "BEGIN:VTIMEZONE",
        f"TZID:{STREFA}",
        "BEGIN:DAYLIGHT",
        "DTSTART:19700101T020000",
        "TZOFFSETFROM:+0100",
        "TZOFFSETTO:+0200",
        "TZNAME:CEST",
        "RRULE:FREQ=YEARLY;BYMONTH=3;BYDAY=-1SU",
        "END:DAYLIGHT",
        "BEGIN:STANDARD",
        "DTSTART:19700101T030000",
        "TZOFFSETFROM:+0200",
        "TZOFFSETTO:+0100",
        "TZNAME:CET",
        "RRULE:FREQ=YEARLY;BYMONTH=10;BYDAY=-1SU",
        "END:STANDARD",
        "END:VTIMEZONE",
    ]


def _vevent(wydarzenie: Wydarzenie, wytworzone: datetime) -> list[str]:
    """Jedno wydarzenie z przypomnieniem dzień wcześniej. `DTSTAMP`
    (moment wytworzenia wpisu) jest w UTC z literą `Z`, a `DTSTART`
    i `DTEND` w czasie polskim przez `TZID`."""
    start = datetime.combine(wydarzenie.data, GODZINA_WYDARZENIA)
    koniec = start + timedelta(hours=1)
    opis = _uciejsciej(wydarzenie.opis)
    return [
        "BEGIN:VEVENT",
        f"UID:{wydarzenie.uid}",
        f"DTSTAMP:{wytworzone.astimezone(UTC):%Y%m%dT%H%M%S}Z",
        f"DTSTART;TZID={STREFA}:{start:%Y%m%dT%H%M%S}",
        f"DTEND;TZID={STREFA}:{koniec:%Y%m%dT%H%M%S}",
        f"SUMMARY:{opis}",
        f"DESCRIPTION:{_uciejsciej(wydarzenie.opis_szczegolowy)}",
        "TRANSP:TRANSPARENT",
        "STATUS:CONFIRMED",
        "BEGIN:VALARM",
        "TRIGGER:-P1D",
        "ACTION:DISPLAY",
        f"DESCRIPTION:{opis}",
        "END:VALARM",
        "END:VEVENT",
    ]


def buduj(wydarzenia: Sequence[Wydarzenie], *, wytworzone: datetime) -> bytes:
    """Cały plik .ics jako bajty UTF-8 z końcami linii CRLF.

    Kolejność: rosnąco po dacie wydarzenia, potem po `UID`, więc ten
    sam zbiór terminów daje ten sam plik niezależnie od kolejności na
    wejściu (okno, strona i CLI nie mogą pokazywać różnych plików).
    `wytworzone` podaje wołający: funkcja nie czyta zegara, więc dla
    tych samych argumentów daje te same bajty. Pusta lista to
    poprawny kalendarz z samą strefą czasową.

    `wytworzone` musi znać strefę: wartość bez strefy nie ma
    określonego momentu w UTC, a zgadywanie (lokalna? UTC?) dałoby
    w pliku `DTSTAMP` o kilka godzin obok prawdy."""
    if wytworzone.tzinfo is None or wytworzone.utcoffset() is None:
        raise ValueError(
            "wytworzone musi być datą ze strefą czasową (np. datetime.now(UTC)), "
            f"a jest {wytworzone!r}."
        )
    linie = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        f"PRODID:{PRODID}",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        *_vtimezone(),
    ]
    for wydarzenie in sorted(wydarzenia, key=lambda w: (w.data, w.uid)):
        linie += _vevent(wydarzenie, wytworzone)
    linie.append("END:VCALENDAR")
    return b"".join(
        linia.encode("utf-8") + b"\r\n" for napis in linie for linia in _zlam(napis)
    )
