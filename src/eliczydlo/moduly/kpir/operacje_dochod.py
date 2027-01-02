"""Operacje dochodu KPiR: dochód roku, wpisy bez oznaczenia i ich oznaczanie. Bez reguł i SQL."""

from __future__ import annotations

from datetime import date
from typing import Never

from eliczydlo.moduly.kpir import usluga_dochod
from eliczydlo.moduly.kpir.dane_dochod import (
    PodgladOznaczenia,
    PokazBezOznaczenia,
    PokazDochod,
    UstalOznaczenie,
    WynikBezOznaczenia,
)
from eliczydlo.moduly.kpir.dane_wpis import OznaczenieWpisu
from eliczydlo.moduly.kpir.usluga_obowiazek import dostepnosc_ksiegi
from eliczydlo.operacje.deklaracja import (
    KolumnaWyniku,
    KrokPotwierdzenia,
    Operacja,
    PoleWejscia,
    Skutek,
    WynikKarta,
    WynikLista,
)
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import kwota_tekst
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja

_NAZWY_OZNACZENIA: tuple[tuple[OznaczenieWpisu, str], ...] = (
    (OznaczenieWpisu.ZWYKLY, "Nie"),
    (OznaczenieWpisu.ZBYCIE_SKLADNIKA, "Sprzedaż składnika"),
    (OznaczenieWpisu.SKLADKI_SPOLECZNE_WLASCICIELA, "Społeczne"),
    (OznaczenieWpisu.SKLADKA_ZDROWOTNA_WLASCICIELA, "Zdrowotna"),
)


def _ustal(k: Kontekst, p: UstalOznaczenie) -> int:
    with transakcja(k.conn):
        return usluga_dochod.ustal_oznaczenie(k, p)


def _dochod(k: Kontekst, p: PokazDochod) -> Obliczenie:
    return usluga_dochod.dochod_roku(k, p.rok)


def _bez_oznaczenia(k: Kontekst, p: PokazBezOznaczenia) -> WynikBezOznaczenia:
    return usluga_dochod.bez_oznaczenia(k, p.rok)


def _pytanie_oznaczenia(p: PodgladOznaczenia) -> str:
    return f"Oznaczyć {p.liczba} wpisów, razem {kwota_tekst(p.suma)} zł?"


type OperacjaDochodu = (
    Operacja[PokazDochod, Obliczenie, Never, Never]
    | Operacja[PokazBezOznaczenia, WynikBezOznaczenia, Never, Never]
    | Operacja[UstalOznaczenie, int, Never, PodgladOznaczenia]
)

OPERACJE: tuple[OperacjaDochodu, ...] = (
    Operacja(
        klucz="kpir.dochod_roku",
        nazwa="Dochód z KPiR",
        opis="Przychód, koszty i dochód roku z KPiR, z pokazanym wzorem. Bez spisu początkowego i zamykającego nie liczy.",
        skutek=Skutek.ODCZYT,
        polecenie=PokazDochod,
        wykonaj=_dochod,
        pola=(PoleWejscia("rok", "Rok"),),
        wynik=WynikKarta(
            lambda w: (
                f"Koszty {kwota_tekst(w.kwota('koszty_razem').wartosc)} zł, "
                f"dochód {kwota_tekst(w.kwota('dochod').wartosc)} zł."
            )
        ),
        dzien=lambda p: date(p.rok, 12, 31),
        dostepnosc=dostepnosc_ksiegi,
    ),
    Operacja(
        klucz="kpir.bez_oznaczenia",
        nazwa="Wpisy bez oznaczenia",
        opis="Wpisy roku, które nie mają oznaczenia. Bez oznaczenia nie da się policzyć zbycia ani składek właściciela.",
        skutek=Skutek.ODCZYT,
        polecenie=PokazBezOznaczenia,
        wykonaj=_bez_oznaczenia,
        pola=(PoleWejscia("rok", "Rok"),),
        wynik=WynikLista(
            kolumny=(
                KolumnaWyniku("lp", "Lp."),
                KolumnaWyniku("data", "Data"),
                KolumnaWyniku("opis", "Opis"),
                KolumnaWyniku("przychod", "Przychód"),
                KolumnaWyniku("koszt", "Koszt"),
            ),
            pusto="Wszystkie wpisy roku mają oznaczenie.",
        ),
        dzien=lambda p: date(p.rok, 12, 31),
        dostepnosc=dostepnosc_ksiegi,
    ),
    Operacja(
        klucz="kpir.ustal_oznaczenie",
        nazwa="Oznacz wpisy",
        opis="Dopina oznaczenie do wpisów bez oznaczenia. Działa także w zamkniętym miesiącu.",
        skutek=Skutek.ZAPIS,
        polecenie=UstalOznaczenie,
        wykonaj=_ustal,
        pola=(
            PoleWejscia("wpisy", "Numery wpisów", pozycje=()),
            PoleWejscia("oznaczenie", "Oznaczenie", nazwy=_NAZWY_OZNACZENIA),
        ),
        wynik=WynikKarta(lambda n: f"Oznaczono {n} wpisów."),
        cofniecie="Oznaczenia nie zmienisz. Błędny wpis stornuj i zapisz od nowa.",
        potwierdzenie=KrokPotwierdzenia(
            podglad=usluga_dochod.podglad_oznaczenia,
            pytanie=_pytanie_oznaczenia,
            dane=(KolumnaWyniku("liczba", "Liczba wpisów"), KolumnaWyniku("suma", "Suma")),
            przycisk="Oznacz wpisy",
        ),
    ),
)
