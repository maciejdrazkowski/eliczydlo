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


def _ostatnia_wplata_vat_po_terminie(stan: Stan, okres: str, termin: date) -> date | None:
    """Dzień ostatniej wpłaty VAT za `okres`, jeśli była po terminie; w terminie albo bez wpłaty `None`.

    Ewidencja niesie daty wpłat, a `zaleglosci` ich nie ma: wpłata po terminie zamyka zaległość, więc bez tej
    ewidencji pozycji VAT nie byłoby wcale."""
    daty = [w.data_wplaty for w in stan.wplaty_vat if w.okres == okres]
    if not daty:
        return None
    ostatnia = max(daty)
    return ostatnia if ostatnia > termin else None


def b01(stan: Stan) -> tuple[Trafienie, ...]:
    """Brak złożenia JPK_V7M albo JPK_V7K, z kwotą VAT za okres.

    Kwota: niezapłacony VAT za okres to `brakuje` z pozycji (odsetki liczy karta z terminu). Zapłata w terminie daje 0.
    Zapłata VAT po terminie zamyka zaległość, więc pozycji nie ma: kwota to 0 z powodem „nie wiadomo” i datą wpłaty,
    bez odtwarzania kwoty należnej (uwaga 9). Raty VAT za okres dokładają się do kwoty; tu kwota jest „nie wiadomo”
    z powodem (uwaga 11). Wpisy JPK z `nie_sprawdzono` idą pod B01 z okresem i powodem (uwaga 4)."""
    vat_za_okres = {
        pozycja.okres: pozycja
        for pozycja in stan.zaleglosci.pozycje
        if pozycja.obowiazek in ("VAT", "VAT (kwartał)") and pozycja.czego_brak == "wpłata"
    }
    raty_vat = {
        pozycja.okres
        for pozycja in stan.zaleglosci.pozycje
        if pozycja.obowiazek in ("VAT", "VAT (kwartał)") and pozycja.czego_brak.startswith("wpłata raty")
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
        if okres in raty_vat:
            kwota = None
            powod = "Raty VAT za ten okres są w decyzji organu, a program nie łączy ich z kwotą okresu: sprawdź decyzję."
        if okres not in vat_za_okres and okres not in odmowy and okres not in raty_vat:
            po_terminie = _ostatnia_wplata_vat_po_terminie(stan, okres, pozycja.termin)
            if po_terminie is not None:
                kwota = None
                powod = (
                    f"VAT za {okres} wpłacono po terminie ({po_terminie:%d.%m.%Y}). Program nie zna kwoty odsetek: "
                    f"policz je od kwoty wpłaconej po terminie do dnia wpłaty."
                )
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
