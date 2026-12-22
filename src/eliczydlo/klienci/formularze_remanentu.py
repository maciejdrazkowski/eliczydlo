"""Spis z natury z formularza: napisy → pozycje remanentu i ich suma.

Jedno miejsce reguł wpisu pozycji spisu dla okna (`gui/screens/zamkniecia.py`)
i strony (`web/trasy/remanenty.py`), wzorem `formularze_faktury` z:
walidacja i odmowa są tutaj, nie w widżecie ani w szablonie. Kwoty i ilości
parsuje `core.kwoty.parsuj_kwote`; iloczyn `ilość × cena` liczy
`kpir.model.PozycjaRemanentu.wartosc`, a sumę — ta funkcja (strona ani okno
nie dodają niczego same).

Trzy stany spisu, te same co domena (`kpir.model.zapisz_pozycje_remanentu`):
pozycje wpisane, jawny spis pusty („nic nie było do wymienienia”) albo
odmowa — brak pozycji bez deklaracji pustego spisu to nie spis.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from eliczydlo.bledy import NieprawidloweDaneError

from eliczydlo.core.kwoty import formatuj_kwote, parsuj_kwote
from eliczydlo.kpir.model import PozycjaRemanentu

# `Decimal` tylko dla adnotacji (reguła 3: `klienci/**` nie importuje `decimal` w czasie działania).
if TYPE_CHECKING:
    from decimal import Decimal

#: Wiersz formularza: (nazwa, ilość, j.m., cena jednostkowa, wartość z arkusza).
WierszSpisu = tuple[str, str, str, str, str]


@dataclass(frozen=True)
class SpisRemanentu:
    #: Pusta lista = jawnie pusty spis (nie `None`).
    pozycje: list[PozycjaRemanentu]
    wartosc: Decimal


#: Wartości, jakie okno wstawia do nowego, niewypełnionego wiersza (ilość 1, j.m. szt., cena 0,00).
#: Wiersz z samymi nimi, bez nazwy i bez wartości z arkusza, nie jest wpisem: nikt go nie wypełnił.
_WARTOSCI_NOWEGO_WIERSZA = {"ilosc": "1", "jm": "szt.", "cena": "0,00"}


def _wiersz_niewpisany(wiersz: WierszSpisu) -> bool:
    nazwa, ilosc, jm, cena, arkusz = (tekst.strip() for tekst in wiersz)
    return (
        not nazwa
        and not arkusz
        and ilosc in ("", _WARTOSCI_NOWEGO_WIERSZA["ilosc"])
        and jm in ("", _WARTOSCI_NOWEGO_WIERSZA["jm"])
        and cena in ("", _WARTOSCI_NOWEGO_WIERSZA["cena"])
    )


def zbierz_spis(wiersze: Sequence[WierszSpisu], *, spis_pusty: bool) -> SpisRemanentu:
    """Spis z wierszy formularza. Wiersz niewpisany (bez nazwy, bez wartości z arkusza,
    z samymi pustymi albo domyślnymi wartościami nowego wiersza) jest pomijany. Wiersz
    z ilością, ceną albo wartością z arkusza, a bez nazwy, to odmowa z jego numerem: po
    cichu pominięta pozycja zmieniałaby sumę remanentu.

    Odmowy: `NieprawidloweDaneError` z kodem `remanent.pozycja_bez_nazwy`, z kodem
    `remanent.niezgodnosc_z_arkuszem` (wartość z arkusza nie zgadza się z ilość × cena)
    albo z kodem `remanent.brak_pozycji_spisu` (brak pozycji bez deklaracji pustego
    spisu); zła ilość albo cena to kod `kwoty.nieprawidlowa_kwota`."""
    if spis_pusty:
        if any(not _wiersz_niewpisany(w) for w in wiersze):
            raise NieprawidloweDaneError(
                "Zaznaczono „spis wykonany — nic nie było do wymienienia”, a wpisano pozycje — "
                "wybierz jedno z dwojga.", kod="remanent.brak_pozycji_spisu")
        return SpisRemanentu(pozycje=[], wartosc=parsuj_kwote("0"))
    pozycje: list[PozycjaRemanentu] = []
    for numer, wiersz in enumerate(wiersze, start=1):
        nazwa_surowa, ilosc_tekst, jm_tekst, cena_tekst, arkusz_tekst = wiersz
        nazwa = nazwa_surowa.strip()
        if not nazwa:
            if _wiersz_niewpisany(wiersz):
                continue
            raise NieprawidloweDaneError(
                f"Wiersz {numer} spisu ma ilość, cenę albo wartość z arkusza, a nie ma nazwy — "
                "podaj nazwę towaru albo wyczyść ten wiersz.", kod="remanent.pozycja_bez_nazwy")
        # Spis z natury na 31.12 nie ma stawki VAT, więc każdy składnik to składnik remanentu KPiR.
        pozycja = PozycjaRemanentu(
            nazwa=nazwa,
            ilosc=parsuj_kwote(ilosc_tekst),
            jm=jm_tekst.strip() or "szt.",
            cena_jednostkowa=parsuj_kwote(cena_tekst),
            zbior="remanent",
        )
        if arkusz_tekst.strip():
            z_arkusza = parsuj_kwote(arkusz_tekst)
            if z_arkusza != pozycja.wartosc:
                raise NieprawidloweDaneError(
                    f"Pozycja „{nazwa}”: ilość × cena daje {formatuj_kwote(pozycja.wartosc)} zł, "
                    f"a wpisana wartość z arkusza to {formatuj_kwote(z_arkusza)} zł — "
                    "sprawdź, który zapis jest błędny, i popraw go ręcznie.", kod="remanent.niezgodnosc_z_arkuszem")
        pozycje.append(pozycja)
    if not pozycje:
        raise NieprawidloweDaneError(
            "Podaj co najmniej jedną pozycję spisu albo zaznacz „Spis wykonany — nic nie było do wymienienia”. "
            "Spis z natury wymienia towary, nie samą sumę (§ 21 ust. 2 rozporządzenia DU/2025/1299) — "
            "remanent bez żadnego z nich nie jest sporządzonym spisem.", kod="remanent.brak_pozycji_spisu")
    return SpisRemanentu(pozycje=pozycje, wartosc=sum((p.wartosc for p in pozycje), parsuj_kwote("0")))
