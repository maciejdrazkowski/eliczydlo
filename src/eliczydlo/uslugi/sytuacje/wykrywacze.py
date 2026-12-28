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
    #: Dlaczego odsetek program nie zna, gdy kwota jest znana (np. wpłata po terminie). Pusty: odsetki liczy się zwykle.
    powod_odsetek: str = ""
    #: Sprawa, której żaden wykrywacz dziś nie widzi (człowiek w nią wszedł albo zgłosił ją ręcznie). Nie przykrywa innych
    #: kart i nie jest przykrywana; w wierszu reprezentuje kartę tylko wtedy, gdy nie ma sprawy z sygnałem.
    bez_sygnalu: bool = False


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


_OBOWIAZKI_VAT = ("VAT", "VAT (kwartał)")


def _pozycje_vat_za_okres(stan: Stan) -> dict[str, list[uslugi_zaleglosci.Zaleglosc]]:
    """Niezapłacony VAT za okres: zwykła wpłata i raty z decyzji organu. Raty mają własny okres z decyzji, więc łączą się
    z okresem JPK po tym samym `RRRR-MM`."""
    pozycje: dict[str, list[uslugi_zaleglosci.Zaleglosc]] = {}
    for pozycja in stan.zaleglosci.pozycje:
        if pozycja.obowiazek not in _OBOWIAZKI_VAT:
            continue
        if pozycja.czego_brak == "wpłata" or pozycja.czego_brak.startswith("wpłata rat"):
            pozycje.setdefault(pozycja.okres, []).append(pozycja)
    return pozycje


def b01(stan: Stan) -> tuple[Trafienie, ...]:
    """Brak złożenia JPK_V7M albo JPK_V7K, z kwotą VAT za okres.

    Kwota: niezapłacony VAT za okres (wpłata albo raty z decyzji) to suma `brakuje`; odsetki liczy karta z terminu.
    Zapłata VAT w terminie daje 0 zł i 0 zł odsetek. Zapłata po terminie zamyka zaległość, więc pozycji nie ma: kwota to
    0, a odsetki są nieznane z powodem i datą wpłaty. Wpisy JPK z `nie_sprawdzono` idą osobno, pod B01, w `silnik`."""
    vat_za_okres = _pozycje_vat_za_okres(stan)
    odmowy = {wpis.okres: wpis for wpis in stan.zaleglosci.nie_sprawdzono if wpis.obowiazek == "wpłata VAT"}
    trafienia: list[Trafienie] = []
    for pozycja in stan.zaleglosci.pozycje:
        if pozycja.obowiazek not in ("JPK_V7M", "JPK_V7K") or pozycja.czego_brak != "złożenie":
            continue
        okres = pozycja.okres
        zaleglosc: uslugi_zaleglosci.Zaleglosc | None = None
        kwota: Decimal | None = Decimal("0")
        powod = ""
        powod_odsetek = ""
        pozycje_vat = vat_za_okres.get(okres, [])
        if pozycje_vat:
            if any(p.brakuje is None for p in pozycje_vat):
                kwota = None
                powod = f"Nie znamy kwoty VAT za {okres}."
            else:
                kwota = sum((p.brakuje for p in pozycje_vat if p.brakuje is not None), Decimal("0"))
            if len(pozycje_vat) == 1 and pozycje_vat[0].czego_brak == "wpłata":
                zaleglosc = pozycje_vat[0]
            else:
                powod_odsetek = (
                    f"VAT za {okres} składa się z rat z decyzji, każda ma swój termin i odsetki. "
                    "Program nie łączy ich w jedną kwotę odsetek: policz je z decyzji."
                )
        elif okres in odmowy:
            kwota = None
            powod = odmowy[okres].powod
        else:
            po_terminie = _ostatnia_wplata_vat_po_terminie(stan, okres, pozycja.termin)
            if po_terminie is not None:
                powod_odsetek = (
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
                powod_odsetek=powod_odsetek,
            )
        )
    return tuple(trafienia)


WYKRYWACZE: Mapping[str, Callable[[Stan], tuple[Trafienie, ...]]] = {"B01": b01}
