"""Menu strony: pięć działów z pozycjami, zwinięta lista otwartego Rozliczenia i kontrola ekranów wobec rejestru."""

from __future__ import annotations

from typing import TYPE_CHECKING

from eliczydlo.operacje.deklaracja import WynikLista
from eliczydlo.silnik.wybor import Stan
from eliczydlo.strona.dzialy import (
    Dzial,
    PozycjaDzialu,
    adres_operacji as adres_operacji,
    dzial_adresu,
    indeks_grupy,
    pozycje,
)
from eliczydlo.strona.widok import GrupaMenu, PozycjaMenu

if TYPE_CHECKING:
    from eliczydlo.operacje.deklaracja import PoleWejscia
    from eliczydlo.operacje.rejestr import Rejestr
    from eliczydlo.silnik.kontekst import Kontekst
    from eliczydlo.silnik.okres import Okres
    from eliczydlo.strona.ekrany import Ekran


def menu(
    k: Kontekst, miesiac: Okres, adres: str, rejestr: Rejestr, ekrany: tuple[Ekran, ...]
) -> tuple[GrupaMenu, ...]:
    # Stan pozycji liczy się na ostatni dzień miesiąca z ramy, bo tak liczy się wykonanie tego miesiąca
    wszystkie = pozycje(k, miesiac.do, rejestr, ekrany)
    otwarty = dzial_adresu(adres, rejestr, ekrany)
    # Każdy adres niesie miesiąc z ramy, żeby kliknięcie nie wracało do miesiąca bieżącego
    miesiac_adresu = f"miesiac={miesiac.od.year:04d}-{miesiac.od.month:02d}"
    glowna: list[PozycjaMenu] = []
    for dzial in Dzial:
        w_dziale = tuple(p for p in wszystkie if p.dzial is dzial)
        if not w_dziale:
            # Dział bez pozycji znika z menu
            continue
        wybrana = _pozycja_dzialu(w_dziale)
        glowna.append(
            PozycjaMenu(
                etykieta=dzial.value,
                adres=_z_miesiacem(wybrana.adres, miesiac_adresu),
                # Zaznaczony jest dział otwarty, nie konkretna pozycja, bo adres otwartej strony może być spoza menu
                aktywna=dzial is otwarty,
                powod=wybrana.powod,
            )
        )
    grupy: list[GrupaMenu] = []
    if glowna:
        grupy.append(GrupaMenu(nazwa="", pozycje=tuple(glowna)))
    # Zwinięta lista istnieje tylko w Rozliczeniu, bo tylko tam działy z wieloma pozycjami pod jednym wejściem
    if otwarty is Dzial.ROZLICZENIE:
        rozliczenie = tuple(p for p in wszystkie if p.dzial is Dzial.ROZLICZENIE)
        if len(rozliczenie) >= 2:
            grupy.append(
                GrupaMenu(
                    nazwa=Dzial.ROZLICZENIE.value,
                    pozycje=tuple(_pozycja_menu(p, adres, miesiac_adresu) for p in rozliczenie),
                )
            )
    return tuple(grupy)


def _pozycja_dzialu(pozycje_dzialu: tuple[PozycjaDzialu, ...]) -> PozycjaDzialu:
    # Pozycja LICZY o najmniejszej kolejności; przy remisie miejsce grupy, potem adres.
    # Gdy żadna nie jest LICZY, ta sama reguła wybiera NIEOBSLUGIWANĄ razem z powodem.
    liczace = tuple(p for p in pozycje_dzialu if p.stan is Stan.LICZY)
    kandydaci = liczace or pozycje_dzialu
    return min(kandydaci, key=lambda p: (p.kolejnosc, indeks_grupy(p.grupa), p.adres))


def _pozycja_menu(pozycja: PozycjaDzialu, adres: str, miesiac_adresu: str) -> PozycjaMenu:
    return PozycjaMenu(
        etykieta=pozycja.nazwa,
        adres=_z_miesiacem(pozycja.adres, miesiac_adresu),
        aktywna=pozycja.adres == adres,
        powod=pozycja.powod,
    )


def _z_miesiacem(adres: str, miesiac_adresu: str) -> str:
    # Adres z parametrami dostaje miesiąc za `&`, a goły adres za `?`
    return f"{adres}{'&' if '?' in adres else '?'}{miesiac_adresu}"


def sprawdz_ekrany(rejestr: Rejestr, ekrany: tuple[Ekran, ...]) -> tuple[str, ...]:
    # Każde naruszenie to jedno zdanie dla programisty, a pusta krotka znaczy, że ekrany zgadzają się z rejestrem
    uwagi: list[str] = []
    adresy = {ekran.adres for ekran in ekrany}
    for ekran in ekrany:
        # Trasy operacji przyjmują POST, a ekran ma tylko GET, więc adres operacji nie może być ekranem
        if ekran.adres.startswith("/op/"):
            uwagi.append(f"Ekran {ekran.adres} leży na trasie operacji, która przyjmuje POST.")
        for indeks, klucz in enumerate(ekran.operacje):
            try:
                op = rejestr.operacja(klucz)
            except KeyError:
                uwagi.append(f"Ekran {ekran.adres} wskazuje operację {klucz}, a jej nie ma w rejestrze.")
                continue
            if indeks == 0 and op.ekran != ekran.adres:
                uwagi.append(f"Główna operacja {klucz} ekranu {ekran.adres} ma ekran {op.ekran or 'brak'}.")
            elif op.ekran not in ("", ekran.adres):
                uwagi.append(f"Operacja {klucz} wskazuje ekran {op.ekran}, a jest na ekranie {ekran.adres}.")
    for op in rejestr.wszystkie():
        if op.ekran and op.ekran not in adresy:
            uwagi.append(f"Operacja {op.klucz} ma ekran {op.ekran}, którego nie ma w EKRANY.")
    return tuple(uwagi)


# Ponad tyle widocznych pól operacja potrzebuje ekranu ręcznego
NAJWYZEJ_WIDOCZNYCH_POL_BEZ_EKRANU = 8


def wymaga_ekranu(pola: tuple[PoleWejscia, ...]) -> bool:
    widoczne = sum(1 for pole in pola if not pole.ukryte)
    return widoczne > NAJWYZEJ_WIDOCZNYCH_POL_BEZ_EKRANU or any(pole.pozycje for pole in pola)


def bez_ekranu(rejestr: Rejestr) -> tuple[str, ...]:
    # Operacje z kryterium ekranu, które nie mają `ekran`
    return tuple(op.klucz for op in rejestr.wszystkie() if wymaga_ekranu(op.pola) and not op.ekran)


def nieosiagalne(rejestr: Rejestr, ekrany: tuple[Ekran, ...]) -> tuple[str, ...]:
    # Droga: pozycja menu, dodaj, czynność wiersza, ekran, po_niepewnym albo czynność Cofnij po zapisie
    osiagalne: set[str] = set()
    for op in rejestr.wszystkie():
        if op.menu is not None:
            osiagalne.add(op.klucz)
        if isinstance(op.wynik, WynikLista):
            if op.wynik.dodaj:
                osiagalne.add(op.wynik.dodaj)
            osiagalne.update(czynnosc.operacja for czynnosc in op.wynik.czynnosci)
        osiagalne.update(op.po_niepewnym)
        if op.cofa_operacja is not None:
            osiagalne.add(op.cofa_operacja.operacja)
    for ekran in ekrany:
        osiagalne.update(ekran.operacje)
    return tuple(op.klucz for op in rejestr.wszystkie() if op.klucz not in osiagalne)
