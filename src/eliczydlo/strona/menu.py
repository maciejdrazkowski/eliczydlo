"""Menu strony: pozycje z operacji i ekranów, z których wchodzi się na stronę, oraz kontrola ekranów wobec rejestru."""

from __future__ import annotations

from typing import TYPE_CHECKING

from eliczydlo.operacje.deklaracja import WynikLista
from eliczydlo.silnik.wybor import Stan
from eliczydlo.strona.widok import GrupaMenu, PozycjaMenu

if TYPE_CHECKING:
    from collections.abc import Callable
    from datetime import date

    from eliczydlo.operacje.deklaracja import Menu, PoleWejscia
    from eliczydlo.operacje.rejestr import Rejestr
    from eliczydlo.silnik.kontekst import Kontekst
    from eliczydlo.silnik.okres import Okres
    from eliczydlo.silnik.wybor import Dostepnosc
    from eliczydlo.strona.ekrany import Ekran


# Działy, w które wpada pozycja menu (N12-1-1, kontrakt FB, `Menu.grupa`). Nowy dział to zmiana planu, nie kodu.
DZIALY: tuple[str, ...] = (
    "Miesiąc",
    "Sprzedaż",
    "Zakupy",
    "Bank",
    "Rozrachunki",
    "Podatki",
    "PIT",
    "CIT",
    "Podatki spółki",
    "VAT i JPK",
    "ZUS",
    "Urząd",
    "Płace",
    "Środki trwałe",
    "Kontrahenci",
    "Księga",
    "Ryczałt",
    "Księgi",
    "Kontrola ksiąg",
    "Doradca",
    "Ustawienia",
    "Firma",
)


def adres_operacji(klucz: str) -> str:
    # Ta sama trasa służy pokazaniu formularza (GET) i zapisowi (POST), więc menu wskazuje ją jednakowo
    modul, _, nazwa = klucz.partition(".")
    return f"/op/{modul}/{nazwa}"


def menu(
    k: Kontekst, miesiac: Okres, adres: str, rejestr: Rejestr, ekrany: tuple[Ekran, ...]
) -> tuple[GrupaMenu, ...]:
    # Stan pozycji liczy się na ostatni dzień miesiąca z ramy, bo tak liczy się wykonanie tego miesiąca
    dzien = miesiac.do
    wpisy: list[tuple[Menu, PozycjaMenu]] = []
    for op in rejestr.wszystkie():
        if op.menu is None:
            continue
        pozycja = _pozycja(k, dzien, adres, op.menu, op.nazwa, adres_operacji(op.klucz), op.dostepnosc)
        if pozycja is not None:
            wpisy.append((op.menu, pozycja))
    for ekran in ekrany:
        if ekran.menu is None:
            continue
        # Ekran nie ma własnego warunku, więc jego stan to stan głównej operacji
        glowna = rejestr.operacja(ekran.operacje[0])
        pozycja = _pozycja(k, dzien, adres, ekran.menu, ekran.nazwa, ekran.adres, glowna.dostepnosc)
        if pozycja is not None:
            wpisy.append((ekran.menu, pozycja))
    return _grupy(wpisy)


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


# Ponad tyle widocznych pól operacja potrzebuje ekranu ręcznego (FB, rozdz. 5)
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


def _pozycja(
    k: Kontekst,
    dzien: date,
    adres: str,
    menu_: Menu,
    etykieta: str,
    adres_pozycji: str,
    dostepnosc: Callable[[Kontekst, date], Dostepnosc] | None,
) -> PozycjaMenu | None:
    if menu_.widoczne is not None and not menu_.widoczne(k):
        return None
    powod = ""
    if dostepnosc is not None:
        wynik = dostepnosc(k, dzien)
        # Forma, której pozycja nie dotyczy, nie dostaje wiersza. Pozycja jeszcze nieobsługiwana zostaje z powodem.
        if wynik.stan is Stan.NIE_DOTYCZY:
            return None
        if wynik.stan is Stan.NIEOBSLUGIWANE and wynik.odmowa is not None:
            powod = wynik.odmowa.komunikat
    return PozycjaMenu(etykieta=etykieta, adres=adres_pozycji, aktywna=adres_pozycji == adres, powod=powod)


def _grupy(wpisy: list[tuple[Menu, PozycjaMenu]]) -> tuple[GrupaMenu, ...]:
    # Grupa stoi według najmniejszej kolejności swoich pozycji, a pozycje w grupie według własnej kolejności
    po_grupach: dict[str, list[tuple[int, PozycjaMenu]]] = {}
    for m, pozycja in wpisy:
        po_grupach.setdefault(m.grupa, []).append((m.kolejnosc, pozycja))
    nazwy = sorted(po_grupach, key=lambda nazwa: min(kolejnosc for kolejnosc, _ in po_grupach[nazwa]))
    return tuple(
        GrupaMenu(
            nazwa=nazwa,
            pozycje=tuple(pozycja for _, pozycja in sorted(po_grupach[nazwa], key=lambda para: para[0])),
        )
        for nazwa in nazwy
    )
