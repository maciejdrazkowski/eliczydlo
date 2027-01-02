"""Ekran przekształcenia JDG w spółkę: formularz zapisu albo poprawy, księgi spółki i pochodzenie spółki z o.o.

Ekran niczego nie liczy. Stan bierze z usługi, pola i odmowy z operacji, a szablon `ekrany/przeksztalcenie.html`
składa tylko makra. Spółka cywilna dostaje samo zdanie z odmowy, bo przekształcenia nie przyjmuje.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING

from eliczydlo.moduly.rdzen import usluga_przeksztalcenie
from eliczydlo.moduly.rdzen.reguly_przeksztalcenie import PRZEKSZTALCENIE_JDG, daty_przeksztalcenia
from eliczydlo.operacje.deklaracja import Menu
from eliczydlo.silnik.firma import Forma
from eliczydlo.strona.ekrany import Ekran, WidokEkranu
from eliczydlo.strona.widok import Czynnosc, RodzajCzynnosci

if TYPE_CHECKING:
    from eliczydlo.silnik.kontekst import Kontekst
    from eliczydlo.silnik.rejestr_firm import WpisFirmy
    from eliczydlo.strona.ekrany import StanEkranu
    from eliczydlo.strona.widok import Formularz, Komunikat

EKRAN_ADRES = "/firma/przeksztalcenie"
OPERACJA_ZAPISU = "rdzen.przeksztalcenie_zapisz"
OPERACJA_POPRAWY = "rdzen.przeksztalcenie_popraw"
OPERACJA_COFNIECIA = "rdzen.przeksztalcenie_cofnij"
OPERACJA_POCHODZENIA = "rdzen.pochodzenie_zapisz"
OPERACJA_ZALOZENIA_FIRMY = "rdzen.firma_zaloz"


@dataclass(frozen=True, slots=True)
class Otwarcie:
    """Formularz POST, który otwiera księgi firmy z listy firm."""

    adres: str
    przycisk: str


@dataclass(frozen=True, slots=True)
class EkranPrzeksztalcenia:
    # Dane szablonu `ekrany/przeksztalcenie.html`; `baza.html` czyta `komunikat`
    tytul: str
    formularz: Formularz | None
    zdania: tuple[str, ...]
    czynnosci: tuple[Czynnosc, ...]
    otworz: Otwarcie | None
    komunikat: Komunikat | None = None


def ksiegi_spolki(
    nip: str | None, dzien: date, firmy: tuple[WpisFirmy, ...]
) -> tuple[Otwarcie | None, Czynnosc | None]:
    """Otwarcie ksiąg spółki, gdy jest na liście firm; inaczej odsyłacz do jej założenia z dniem wpisu."""
    if nip is not None and any(firma.id == nip for firma in firmy):
        return Otwarcie(f"/firmy/{nip}/otworz", "Otwórz księgi spółki"), None
    from eliczydlo.strona.menu import adres_operacji

    adres = f"{adres_operacji(OPERACJA_ZALOZENIA_FIRMY)}?data_rozpoczecia={dzien:%Y-%m-%d}"
    return None, Czynnosc(etykieta="Załóż księgi spółki", adres=adres, rodzaj=RodzajCzynnosci.ODSYLACZ)


def _formularz(k: Kontekst, stan: StanEkranu, klucz: str) -> tuple[Formularz, Komunikat | None]:
    # Import w czasie pracy: `strona.operacje` importuje pakiet `strona.ekrany`, więc na poziomie modułu byłby cykl
    from eliczydlo.strona.operacje import formularz_operacji
    from eliczydlo.strona.przeklad import formularz_z_odmowa

    formularz = formularz_operacji(k, stan.rejestr.operacja(klucz), stan)
    komunikat = stan.komunikat
    if stan.odmowy:
        formularz, komunikat = formularz_z_odmowa(formularz, stan.odmowy)
    return formularz, komunikat


def _odmowy(stan: StanEkranu) -> tuple[str, ...]:
    return tuple(f"{odmowa.komunikat} {odmowa.co_dalej}" for odmowa in stan.odmowy)


def _dane_jdg(k: Kontekst, stan: StanEkranu) -> EkranPrzeksztalcenia:
    from eliczydlo.strona.menu import adres_operacji

    zapis = usluga_przeksztalcenie.zapisane_przeksztalcenie(k)
    if zapis is None:
        formularz, komunikat = _formularz(k, stan, OPERACJA_ZAPISU)
        return EkranPrzeksztalcenia(
            tytul="Przekształcenie w spółkę",
            formularz=formularz,
            zdania=("Przekształcenie zapisuje się jednym wpisem. Ostatni dzień JDG to dzień przed wpisem spółki do KRS.",),
            czynnosci=(),
            otworz=None,
            komunikat=komunikat,
        )
    ostatni, pierwszy = daty_przeksztalcenia(zapis.dzien_wpisu)
    otworz, zaloz = ksiegi_spolki(zapis.nip_spolki, zapis.dzien_wpisu, stan.firmy)
    czynnosci: tuple[Czynnosc, ...] = (
        Czynnosc(etykieta="Popraw dzień wpisu", adres=adres_operacji(OPERACJA_POPRAWY)),
        Czynnosc(etykieta="Cofnij przekształcenie", adres=adres_operacji(OPERACJA_COFNIECIA)),
    )
    if zaloz is not None:
        czynnosci = (*czynnosci, zaloz)
    return EkranPrzeksztalcenia(
        tytul="Przekształcenie w spółkę",
        formularz=None,
        zdania=(
            f"Działalność przekształcono w spółkę z dniem {pierwszy:%d.%m.%Y}. Ostatni dzień JDG: {ostatni:%d.%m.%Y}.",
            *_odmowy(stan),
        ),
        czynnosci=czynnosci,
        otworz=otworz,
        komunikat=stan.komunikat,
    )


def _dane_zoo(k: Kontekst, stan: StanEkranu) -> EkranPrzeksztalcenia:
    pochodzenie = usluga_przeksztalcenie.pochodzenie(k)
    if pochodzenie is None:
        formularz, komunikat = _formularz(k, stan, OPERACJA_POCHODZENIA)
        return EkranPrzeksztalcenia(
            tytul="Przekształcenie w spółkę",
            formularz=formularz,
            zdania=("Wpisz NIP działalności, z której powstała ta spółka.", *_odmowy(stan)),
            czynnosci=(),
            otworz=None,
            komunikat=komunikat,
        )
    wpis = next((firma for firma in stan.firmy if firma.id == pochodzenie.nip_jdg), None)
    nazwa = "" if wpis is None else f" {wpis.nazwa}"
    otworz = None
    if wpis is not None:
        otworz = Otwarcie(f"/firmy/{pochodzenie.nip_jdg}/otworz", "Popraw datę w księgach działalności")
    return EkranPrzeksztalcenia(
        tytul="Przekształcenie w spółkę",
        formularz=None,
        zdania=(f"Spółka powstała z działalności{nazwa}, NIP {pochodzenie.nip_jdg}.", *_odmowy(stan)),
        czynnosci=(),
        otworz=otworz,
        komunikat=stan.komunikat,
    )


def _dane_cywilnej(k: Kontekst) -> EkranPrzeksztalcenia:
    dzis = k.zegar.dzis()
    odmowa = PRZEKSZTALCENIE_JDG.dostepnosc(k.firma.na_dzien(dzis), dzis).odmowa
    zdania = () if odmowa is None else (f"{odmowa.komunikat} {odmowa.co_dalej}",)
    return EkranPrzeksztalcenia(
        tytul="Przekształcenie w spółkę",
        formularz=None,
        zdania=zdania,
        czynnosci=(),
        otworz=None,
    )


def _widok(k: Kontekst, stan: StanEkranu) -> WidokEkranu:
    forma = k.firma.na_dzien(k.zegar.dzis()).forma
    if forma is Forma.JDG:
        dane = _dane_jdg(k, stan)
    elif forma is Forma.SPOLKA_ZOO:
        dane = _dane_zoo(k, stan)
    else:
        dane = _dane_cywilnej(k)
    return WidokEkranu(szablon="ekrany/przeksztalcenie.html", dane=dane)


EKRAN = Ekran(
    adres=EKRAN_ADRES,
    nazwa="Przekształcenie w spółkę",
    operacje=(OPERACJA_ZAPISU, OPERACJA_POPRAWY, OPERACJA_COFNIECIA, OPERACJA_POCHODZENIA),
    widok=_widok,
    menu=Menu("Firma", 45),
)
