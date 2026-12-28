"""Wykrywacze sytuacji: skąd program wie, że sytuacja istnieje, i jaka jest jej kwota.

Wykrywacz czyta stan (`Stan`) i zwraca trafienia. Kwota bez danych to `None` z powodem, a nie zero. Zero
oznacza tylko to, że program wie, iż nie ma czego zapłacić (np. VAT zapłacony albo nadwyżka naliczonego).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.uslugi import zaleglosci as uslugi_zaleglosci
from eliczydlo.uslugi.sytuacje.stan import Stan


@dataclass(frozen=True)
class Trafienie:
    karta: str
    klucz: str
    okres: str | None
    termin: date | None
    kwota: Decimal | None
    pozycja_skrzynki: str | None
    podejrzenie: bool = False
    zaleglosc: uslugi_zaleglosci.Zaleglosc | None = None
    powod_kwoty: str = ""


def z_zaleglosci(
    stan: Stan, karta: str, pasuje: Callable[[uslugi_zaleglosci.Zaleglosc], bool]
) -> tuple[Trafienie, ...]:
    """Trafienie za każdą pozycję zaległości, która pasuje: kwota to brakująca wpłata."""
    trafienia: list[Trafienie] = []
    for pozycja in stan.zaleglosci.pozycje:
        if not pasuje(pozycja):
            continue
        trafienia.append(
            Trafienie(
                karta=karta,
                klucz=f"{pozycja.obowiazek}:{pozycja.okres}",
                okres=pozycja.okres,
                termin=pozycja.termin,
                kwota=pozycja.brakuje,
                pozycja_skrzynki=f"zalegle:{pozycja.obowiazek}:{pozycja.okres}:{pozycja.czego_brak}",
                zaleglosc=pozycja,
            )
        )
    return tuple(trafienia)


def ze_skrzynki(stan: Stan, karta: str, przedrostek: str) -> tuple[Trafienie, ...]:
    """Trafienie za każdą pozycję skrzynki, której identyfikator zaczyna się od `przedrostek`. Kluczem jest
    identyfikator pozycji, a kwoty skrzynka nie podaje, więc kwota zostaje nieznana."""
    trafienia: list[Trafienie] = []
    for pozycja in stan.skrzynka.pozycje:
        if not pozycja.identyfikator.startswith(przedrostek):
            continue
        trafienia.append(
            Trafienie(
                karta=karta,
                klucz=pozycja.identyfikator,
                okres=None,
                termin=pozycja.termin,
                kwota=None,
                pozycja_skrzynki=pozycja.identyfikator,
                powod_kwoty="Kwoty tej sytuacji program jeszcze nie zna.",
            )
        )
    return tuple(trafienia)


def b01(stan: Stan) -> tuple[Trafienie, ...]:
    """Brak złożenia JPK_V7M albo JPK_V7K. Kwota to VAT do zapłaty za ten okres, a bez pozycji VAT zero, gdy
    VAT jest zapłacony albo jest nadwyżka, i odmowa, gdy program nie umie policzyć wpłaty."""
    vat_za_okres = {
        pozycja.okres: pozycja
        for pozycja in stan.zaleglosci.pozycje
        if pozycja.obowiazek in ("VAT", "VAT (kwartał)") and pozycja.czego_brak == "wpłata"
    }
    odmowy = {wpis.okres: wpis for wpis in stan.zaleglosci.nie_sprawdzono if wpis.obowiazek == "wpłata VAT"}
    trafienia: list[Trafienie] = []
    for pozycja in stan.zaleglosci.pozycje:
        if pozycja.obowiazek not in ("JPK_V7M", "JPK_V7K") or pozycja.czego_brak != "złożenie":
            continue
        okres = pozycja.okres
        zaleglosc: uslugi_zaleglosci.Zaleglosc | None = None
        kwota: Decimal | None = Decimal("0")
        powod = ""
        if okres in vat_za_okres:
            zaleglosc = vat_za_okres[okres]
            kwota = zaleglosc.brakuje
        elif okres in odmowy:
            kwota = None
            powod = odmowy[okres].powod
        trafienia.append(
            Trafienie(
                karta="B01",
                klucz=f"{pozycja.obowiazek}:{okres}",
                okres=okres,
                termin=pozycja.termin,
                kwota=kwota,
                pozycja_skrzynki=f"zalegle:{pozycja.obowiazek}:{okres}:{pozycja.czego_brak}",
                zaleglosc=zaleglosc,
                powod_kwoty=powod,
            )
        )
    return tuple(trafienia)


WYKRYWACZE: Mapping[str, Callable[[Stan], tuple[Trafienie, ...]]] = {"B01": b01}
