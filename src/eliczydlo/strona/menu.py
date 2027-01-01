"""Menu strony: działy na pasku, sekcje otwartego działu i strony Więcej oraz kontrola ekranów wobec rejestru."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from eliczydlo.operacje.deklaracja import WynikLista
from eliczydlo.silnik.wybor import Stan
from eliczydlo.strona.dzialy import DODATKOWE_WIECEJ, GRUPY, Dzial, Miejsce, miejsce, nieznane_grupy
from eliczydlo.strona.widok import GrupaMenu, PozycjaMenu

if TYPE_CHECKING:
    from collections.abc import Callable
    from datetime import date

    from eliczydlo.operacje.deklaracja import Menu, Operacja, PoleWejscia
    from eliczydlo.operacje.rejestr import Rejestr
    from eliczydlo.silnik.kontekst import Kontekst
    from eliczydlo.silnik.okres import Okres
    from eliczydlo.silnik.wybor import Dostepnosc
    from eliczydlo.strona.ekrany import Ekran


@dataclass(frozen=True, slots=True)
class Nawigacja:
    # Działy na pasku, sekcje otwartego działu i sekcje strony Więcej. Dział bez pozycji nie wchodzi do żadnej z nich.
    dzialy: tuple[PozycjaMenu, ...]
    w_dziale: tuple[GrupaMenu, ...]
    wiecej: tuple[GrupaMenu, ...]


@dataclass(frozen=True, slots=True)
class _Przypisana:
    # Pozycja z miejscem, kolejnością w grupie i porządkiem grupy w `GRUPY`, który rozstrzyga remisy
    miejsce: Miejsce
    kolejnosc: int
    porzadek: int
    pozycja: PozycjaMenu


def adres_operacji(klucz: str) -> str:
    # Ta sama trasa służy pokazaniu formularza (GET) i zapisowi (POST), więc menu wskazuje ją jednakowo
    modul, _, nazwa = klucz.partition(".")
    return f"/op/{modul}/{nazwa}"


# Operacje zakresu PROGRAM, których serwer nie prowadzi: zakładanie firmy, skróty i motyw dotyczą komputera,
# na którym działa program
PROGRAM_TYLKO_LOKALNIE = frozenset({"rdzen.firma_zaloz", "rdzen.skroty_ustaw", "rdzen.motyw_ustaw"})


def menu(
    k: Kontekst,
    miesiac: Okres,
    adres: str,
    rejestr: Rejestr,
    ekrany: tuple[Ekran, ...],
    *,
    tylko_lokalnie: bool = False,
) -> Nawigacja:
    # Stan pozycji liczy się na ostatni dzień miesiąca z ramy, bo tak liczy się wykonanie tego miesiąca
    # `tylko_lokalnie` wycina operacje, których serwer nie wykona, więc ich pozycji nie ma na serwerze
    dzien = miesiac.do
    wpisy: list[tuple[str, Menu, PozycjaMenu]] = []
    for op in rejestr.wszystkie():
        if op.menu is None or (tylko_lokalnie and op.klucz in PROGRAM_TYLKO_LOKALNIE):
            continue
        pozycja = _pozycja(k, dzien, adres, op.menu, op.nazwa, adres_operacji(op.klucz), op.dostepnosc)
        if pozycja is not None:
            wpisy.append((op.menu.grupa, op.menu, pozycja))
    for ekran in ekrany:
        if ekran.menu is None:
            continue
        # Ekran nie ma własnego warunku, więc jego stan to stan głównej operacji
        glowna = rejestr.operacja(ekran.operacje[0])
        pozycja = _pozycja(k, dzien, adres, ekran.menu, ekran.nazwa, ekran.adres, glowna.dostepnosc)
        if pozycja is not None:
            wpisy.append((ekran.menu.grupa, ekran.menu, pozycja))
    przypisane = _przypisz(wpisy)
    otwarty = dzial_adresu(adres, rejestr, ekrany)
    return Nawigacja(
        dzialy=_dzialy(przypisane, otwarty),
        w_dziale=_grupy(_sekcje(przypisane, otwarty)) if otwarty is not None else (),
        wiecej=_grupy(_sekcje(przypisane, None)),
    )


def dzial_adresu(adres: str, rejestr: Rejestr, ekrany: tuple[Ekran, ...]) -> Dzial | None:
    # Najpierw pozycja o tym adresie, potem operacja bez menu, którą wymienia pozycja menu, i na końcu ekran z nią
    for op in rejestr.wszystkie():
        if op.menu is not None and adres_operacji(op.klucz) == adres:
            return miejsce(op.menu.grupa).dzial
    for ekran in ekrany:
        if ekran.menu is not None and ekran.adres == adres:
            return miejsce(ekran.menu.grupa).dzial
    # Operacja z ekranem jest pod tym adresem też wtedy, gdy formularz pokazuje ekran, np. `/pcc/czynnosc`
    bez_menu = {op.klucz for op in rejestr.wszystkie() if adres_operacji(op.klucz) == adres or op.ekran == adres}
    for op in rejestr.wszystkie():
        if op.menu is not None and bez_menu & _wymienione(op):
            return miejsce(op.menu.grupa).dzial
    for ekran in ekrany:
        if ekran.menu is not None and bez_menu & set(ekran.operacje):
            return miejsce(ekran.menu.grupa).dzial
    return None


def _wymienione(op: Operacja) -> set[str]:
    # Operacje, do których prowadzi pozycja menu jeden poziom niżej: dodaj, czynność wiersza i po niepewnym
    wynik = set(op.po_niepewnym)
    if isinstance(op.wynik, WynikLista):
        if op.wynik.dodaj:
            wynik.add(op.wynik.dodaj)
        wynik.update(czynnosc.operacja for czynnosc in op.wynik.czynnosci)
    return wynik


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
    for grupa in nieznane_grupy(rejestr, ekrany):
        uwagi.append(f"Grupa menu {grupa} nie ma miejsca w działach ani na stronie Więcej.")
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


def _przypisz(wpisy: list[tuple[str, Menu, PozycjaMenu]]) -> list[_Przypisana]:
    porzadek = {grupa: indeks for indeks, grupa in enumerate(GRUPY)}
    wynik: list[_Przypisana] = []
    for grupa, menu_, pozycja in wpisy:
        miejsca = [miejsce(grupa)]
        if grupa in DODATKOWE_WIECEJ:
            miejsca.append(DODATKOWE_WIECEJ[grupa])
        for m in miejsca:
            wynik.append(_Przypisana(m, menu_.kolejnosc, porzadek[grupa], replace(pozycja, ikona=m.ikona)))
    return wynik


def _dzialy(przypisane: list[_Przypisana], otwarty: Dzial | None) -> tuple[PozycjaMenu, ...]:
    # Dział stoi w kolejności `Dzial`, a otwiera go pozycja LICZY o najmniejszej kolejności, potem grupa, potem adres
    wynik: list[PozycjaMenu] = []
    for dzial in Dzial:
        kandydaci = [p for p in przypisane if p.miejsce.dzial is dzial]
        if not kandydaci:
            continue
        otwierajaca = min(kandydaci, key=lambda p: (p.pozycja.powod != "", p.kolejnosc, p.porzadek, p.pozycja.adres))
        wynik.append(
            PozycjaMenu(
                etykieta=dzial.value,
                adres=otwierajaca.pozycja.adres,
                aktywna=dzial is otwarty,
                powod=otwierajaca.pozycja.powod,
                ikona=dzial.ikona,
            )
        )
    return tuple(wynik)


def _sekcje(przypisane: list[_Przypisana], dzial: Dzial | None) -> dict[str, list[tuple[int, PozycjaMenu]]]:
    # Sekcje jednego działu, a dla `None` strony Więcej; klucz to nagłówek sekcji
    po_sekcjach: dict[str, list[tuple[int, PozycjaMenu]]] = {}
    for p in przypisane:
        if p.miejsce.dzial is dzial:
            po_sekcjach.setdefault(p.miejsce.tytul, []).append((p.kolejnosc, p.pozycja))
    return po_sekcjach


def _grupy(po_sekcjach: dict[str, list[tuple[int, PozycjaMenu]]]) -> tuple[GrupaMenu, ...]:
    # Główna lista działu, czyli sekcja bez nagłówka, stoi pierwsza, a reszta według najmniejszej kolejności
    nazwy = sorted(po_sekcjach, key=lambda tytul: (tytul != "", min(kolejnosc for kolejnosc, _ in po_sekcjach[tytul])))
    return tuple(
        GrupaMenu(
            nazwa=tytul,
            pozycje=tuple(pozycja for _, pozycja in sorted(po_sekcjach[tytul], key=lambda para: para[0])),
        )
        for tytul in nazwy
    )
