"""Układ strony: ikony pozycji menu i dolny pasek telefonu.

Tylko warstwa strony. Grupy i kolejność menu zostają w `ekrany.menu_dla`
(ta sama tabela co okno); tu jest wyłącznie to, czego okno nie ma:
nazwa ikony z arkusza `static/ikony.svg` dla każdego ekranu i pięć skrótów
dolnego paska na wąskim ekranie (Pulpit, Faktury, Bank, Podatki, Więcej).
Szablon niczego nie wybiera ani nie liczy (reguła 16).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Protocol

#: Klucz ekranu (`ekrany_gui.EKRANY`) → identyfikator `<symbol>` w
#: `static/ikony.svg`. Komplet kluczy i istnienie symboli pilnuje
#: `tests/web/test_statyki.py`.
IKONY_EKRANOW: dict[str, str] = {
    "pulpit": "pulpit",
    "skrzynka": "skrzynka",
    "dokumenty": "folder",
    "faktury_sprzedaz": "faktura-sprzedaz",
    "faktury_zakup": "faktura-zakup",
    "faktury_zaliczkowe": "faktura-sprzedaz",
    "faktury_korekty": "faktura-sprzedaz",
    "bank": "bank",
    "prognoza_gotowki": "portfel",
    "kontrola_miesiaca": "kontrola",
    "wyliczenia_miesiaca": "kalkulator",
    "wysylki_miesiaca": "wysylka",
    "platnosci_miesiaca": "portfel",
    "zamkniecie_krok7": "klodka",
    "podsumowanie_miesiaca": "raport",
    "ksiega": "ksiega",
    "srodki_trwale": "paczka",
    "remanenty": "spis",
    "ksiegi_plan_kont": "drzewo",
    "ksiegi_dziennik": "dziennik",
    "ksiegi_obroty_salda": "waga",
    "ksiegi_polityka": "tarcza",
    "sprawozdanie": "raport",
    "zamkniecia": "archiwum",
    "podatki": "podatek",
    "ryczalt": "podatek",
    "cit": "podatek",
    "estonski": "podatek",
    "jpk_kr_pd": "ksiega",
    "vat_jpk": "plik",
    "ile_odlozyc": "portfel",
    "vat_ue": "plik",
    "sme": "plik",
    "oss": "plik",
    "rozliczenie_roczne": "kalendarz-ok",
    "pit11_danina": "podatek",
    "podatki_lokalne": "podatek",
    "czynnosci_cywilnoprawne": "podatek",
    "kontrahenci": "ludzie",
    "rachunki_bankowe": "karta",
    "profile_podatkowe": "suwaki",
    "postepowania_podatkowe": "kontrola",
    "profile_ubezpieczeniowe": "tarcza",
    "korespondencja_urzedu": "karta",
    "wspolnicy_spolki": "ludzie",
    "kartoteka_placowa": "ludzie",
    "import_historii": "archiwum",
    "lista_plac": "ludzie",
    "dra_rca_platnika": "podatek",
    "deklaracje_place": "podatek",
    "historia": "historia",
    "centrum_podmioty": "budynek",
    "centrum_ustawienia_firmy": "teczka",
    "centrum_backup": "baza",
    "centrum_diagnostyka": "puls",
    "ustawienia": "zebatka",
}

#: Ikona zapasowa, gdy nowy ekran nie ma jeszcze wpisu (test i tak go wskaże).
IKONA_DOMYSLNA = "plik"

#: Ekran wyjęty z grup menu i pokazany w stopce menu bocznego (obok
#: „Wyloguj”). Pozycja zostaje w `menu_dla`; to tylko miejsce wyświetlenia.
KLUCZ_STOPKI = "ustawienia"


def ikona(klucz: str) -> str:
    return IKONY_EKRANOW.get(klucz, IKONA_DOMYSLNA)


class _Pozycja(Protocol):
    @property
    def etykieta(self) -> str: ...
    @property
    def sciezka(self) -> str: ...
    @property
    def aktywna(self) -> bool: ...
    @property
    def klucz(self) -> str: ...


class _Grupa(Protocol):
    @property
    def pozycje(self) -> tuple[_Pozycja, ...]: ...


@dataclass(frozen=True)
class Skrot:
    """Jedna pozycja dolnego paska telefonu."""

    etykieta: str
    sciezka: str
    ikona: str
    aktywna: bool


#: (etykieta skrótu, klucze ekranów w kolejności wyboru, ikona). Pierwszy
#: klucz obecny w menu podmiotu daje adres; każdy obecny podświetla skrót.
#: Podatki: `podatki` (KPiR) albo `cit` (księgi handlowe) — tor wybrał już
#: `menu_dla`, tu tylko bierzemy to, co jest.
_SKROTY: tuple[tuple[str, tuple[str, ...], str], ...] = (
    ("Pulpit", ("pulpit",), "pulpit"),
    ("Faktury", ("faktury_sprzedaz", "faktury_zakup"), "faktury"),
    ("Bank", ("bank",), "bank"),
    ("Podatki", ("podatki", "cit", "estonski"), "podatek"),
)


def dolny_pasek(menu: Iterable[_Grupa]) -> tuple[tuple[Skrot, ...], bool]:
    """Skróty dolnego paska z menu podmiotu i flaga „Więcej” aktywne
    (bieżący ekran nie jest żadnym ze skrótów)."""
    pozycje = {p.klucz: p for g in menu for p in g.pozycje}
    skroty: list[Skrot] = []
    for etykieta, klucze, znak in _SKROTY:
        obecne = [pozycje[k] for k in klucze if k in pozycje]
        if obecne:
            skroty.append(Skrot(etykieta, obecne[0].sciezka, znak, any(p.aktywna for p in obecne)))
    wiecej = not any(s.aktywna for s in skroty)
    return tuple(skroty), wiecej
