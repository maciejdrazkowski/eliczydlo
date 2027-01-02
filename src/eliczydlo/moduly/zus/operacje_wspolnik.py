"""Operacje kartoteki wspólnika: poprawa okresu, decyzje o chorobowej i tytule, wycofanie wpisu i odczyt okresów.

Menu pokazuje okresy tylko w spółce. W JDG wspólników nie ma, więc pozycja jest ukryta.
"""

from __future__ import annotations

from datetime import date
from typing import Never

from eliczydlo.moduly.rdzen import usluga_osoby
from eliczydlo.moduly.rdzen.dane_osoby import Rola
from eliczydlo.moduly.zus import usluga_kartoteka, usluga_wspolnik_odczyt, usluga_wycofanie
from eliczydlo.moduly.zus.dane_kartoteka import (
    RodzajWspolnika,
    SkutekZapisu,
    TytulSkladek,
    WynikZapisu,
    WybierzTytul,
    ZapiszOkresWspolnika,
    ZmienChorobowa,
    ZmianaPodstawy,
)
from eliczydlo.moduly.zus.dane_wspolnik import (
    CofnijDecyzjeWspolnika,
    DecyzjaWspolnika,
    ListaOkresowWspolnika,
    PokazOkresyWspolnika,
    TabelaOkna,
    WierszOkresuWspolnika,
    WycofajOkno,
    WynikTytulu,
    nazwa_tytulu,
)
from eliczydlo.operacje.deklaracja import (
    CzynnoscWiersza,
    KolumnaWyniku,
    KrokPotwierdzenia,
    Menu,
    Operacja,
    PoleWejscia,
    Skutek,
    WynikKarta,
    WynikLista,
)
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.kontekst import Kontekst

# Osoby, które mogą mieć okres wspólnika: właściciel spółki z o.o. i wspólnik spółki cywilnej.
_ROLE_WSPOLNIKA = (Rola.WLASCICIEL, Rola.WSPOLNIK)

_NAZWY_RODZAJU = (
    (RodzajWspolnika.JEDNOOSOBOWA_ZOO, "Jednoosobowa spółka z o.o."),
    (RodzajWspolnika.SPOLKA_OSOBOWA, "Spółka osobowa"),
)
_NAZWY_TYTULU = (
    (TytulSkladek.JDG, "Działalność"),
    (TytulSkladek.WSPOLNIK, "Wspólnik"),
)
_NAZWY_ZMIANY_PODSTAWY = (
    (ZmianaPodstawy.BEZ_ZMIAN, "Bez zmian"),
    (ZmianaPodstawy.NAJNIZSZA, "Najniższa"),
    (ZmianaPodstawy.KWOTA, "Kwota"),
)
_NAZWY_TABELI_OKNA = (
    (TabelaOkna.OKRES, "Okres ubezpieczenia"),
    (TabelaOkna.ULGA, "Ulga"),
    (TabelaOkna.OKRES_WSPOLNIKA, "Okres wspólnika"),
    (TabelaOkna.ETAT, "Podstawa z etatu"),
)
_NAZWY_DECYZJI = (
    (DecyzjaWspolnika.CHOROBOWA, "Chorobowe"),
    (DecyzjaWspolnika.TYTUL, "Tytuł składek"),
)
_DANE_POTWIERDZENIA = (
    KolumnaWyniku(nazwa="przed", naglowek="Było"),
    KolumnaWyniku(nazwa="po", naglowek="Będzie"),
    KolumnaWyniku(nazwa="do_korekty", naglowek="Do korekty"),
    KolumnaWyniku(nazwa="uwagi", naglowek="Uwagi"),
)


def ma_spolke(k: Kontekst) -> bool:
    # Okresy wspólników są tylko w spółce cywilnej i w spółce z o.o.
    return k.firma.na_dzien(k.zegar.dzis()).forma in (Forma.SPOLKA_CYWILNA, Forma.SPOLKA_ZOO)


def _wybory_wspolnikow(k: Kontekst, dzien: date) -> tuple[tuple[str, str], ...]:
    return tuple(
        (str(o.id), f"{o.imie} {o.nazwisko}") for o in usluga_osoby.osoby(k, None) if o.rola in _ROLE_WSPOLNIKA
    )


def zdanie_tytulu(w: WynikTytulu) -> str:
    return f"Składki z tytułu {nazwa_tytulu(w.tytul)} od {w.od:%m.%Y}."


def _zdanie_zapisu(w: WynikZapisu) -> str:
    return f"Zapisano okres wspólnika (numer {w.id})."


def _zdanie_decyzji(w: WynikZapisu) -> str:
    return f"Zapisano decyzję wspólnika (numer {w.id})."


def _zdanie_wycofania(w: WynikZapisu) -> str:
    return f"Wycofano wpis (numer {w.id})."


def _zdanie_cofniecia(w: WynikZapisu) -> str:
    return f"Cofnięto decyzję (numer {w.id})."


def _pytanie(p: SkutekZapisu) -> str:
    return f"Zapisać? Było: {p.przed}. Będzie: {p.po}."


def _pytanie_wycofania(p: SkutekZapisu) -> str:
    return f"Wycofać? Było: {p.przed}. Będzie: {p.po}."


def _pytanie_cofniecia(p: SkutekZapisu) -> str:
    return f"Cofnąć decyzję? Było: {p.przed}. Będzie: {p.po}."


def _bez_blokady(_: WierszOkresuWspolnika) -> str:
    return ""


type OperacjaWspolnika = (
    Operacja[ZapiszOkresWspolnika, WynikZapisu, Never, SkutekZapisu]
    | Operacja[ZmienChorobowa, WynikZapisu, Never, SkutekZapisu]
    | Operacja[WybierzTytul, WynikTytulu, Never, SkutekZapisu]
    | Operacja[CofnijDecyzjeWspolnika, WynikZapisu, Never, SkutekZapisu]
    | Operacja[WycofajOkno, WynikZapisu, Never, SkutekZapisu]
    | Operacja[PokazOkresyWspolnika, ListaOkresowWspolnika, WierszOkresuWspolnika, Never]
)

OPERACJE: tuple[OperacjaWspolnika, ...] = (
    Operacja(
        klucz="zus.wspolnik_zapisz",
        nazwa="Okres wspólnika",
        opis="Zapisuje okres wspólnika albo poprawia zapisany okres. Zmiany dotyczą już rozliczonych miesięcy.",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszOkresWspolnika,
        wykonaj=usluga_kartoteka.zapisz_okres_wspolnika,
        pola=(
            PoleWejscia(
                nazwa="id",
                etykieta="Numer okresu do poprawy",
                nieobowiazkowe=True,
                podpowiedz="Puste przy nowym okresie, numer istniejącego przy poprawce.",
            ),
            PoleWejscia(nazwa="osoba_id", etykieta="Wspólnik", wybory=_wybory_wspolnikow),
            PoleWejscia(nazwa="rodzaj", etykieta="Rodzaj spółki", nazwy=_NAZWY_RODZAJU),
            PoleWejscia(nazwa="kod_tytulu", etykieta="Kod tytułu", nieobowiazkowe=True),
            PoleWejscia(nazwa="od", etykieta="Od", podpowiedz="Pierwszy dzień okresu."),
            PoleWejscia(
                nazwa="do",
                etykieta="Dzień wykreślenia albo zbycia",
                nieobowiazkowe=True,
                podpowiedz="Wpisz, gdy okres się kończy. Przy trwającym okresie zostaw puste.",
            ),
            PoleWejscia(nazwa="trwa", etykieta="Okres nadal trwa"),
            PoleWejscia(nazwa="zgloszono", etykieta="Zgłoszono", nieobowiazkowe=True),
            PoleWejscia(nazwa="chorobowa", etykieta="Chorobowe", nieobowiazkowe=True),
            PoleWejscia(nazwa="wniosek_er", etykieta="Dobrowolne E i R", nieobowiazkowe=True),
            PoleWejscia(nazwa="zmiana_podstawy", etykieta="Podstawa składek", nazwy=_NAZWY_ZMIANY_PODSTAWY),
            PoleWejscia(nazwa="podstawa_deklarowana", etykieta="Podstawa zadeklarowana", nieobowiazkowe=True),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
        cofniecie="Popraw wpis albo go wycofaj z podaniem powodu.",
        potwierdzenie=KrokPotwierdzenia(
            podglad=usluga_kartoteka.podglad_zapisz_okres_wspolnika,
            pytanie=_pytanie,
            dane=_DANE_POTWIERDZENIA,
            przycisk="Zapisz okres wspólnika",
        ),
    ),
    Operacja(
        klucz="zus.wspolnik_chorobowa",
        nazwa="Chorobowe wspólnika",
        opis="Od wskazanego miesiąca zapisuje, czy wspólnik podlega chorobowemu.",
        skutek=Skutek.ZAPIS,
        polecenie=ZmienChorobowa,
        wykonaj=usluga_kartoteka.zmien_chorobowa,
        pola=(
            PoleWejscia(nazwa="okres_wspolnika_id", etykieta="Numer okresu wspólnika"),
            PoleWejscia(nazwa="od", etykieta="Od", podpowiedz="Pierwszy dzień miesiąca."),
            PoleWejscia(nazwa="chorobowa", etykieta="Podlega chorobowemu"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_decyzji),
        cofniecie="Cofnij decyzję z podaniem powodu.",
        potwierdzenie=KrokPotwierdzenia(
            podglad=usluga_kartoteka.podglad_zmien_chorobowa,
            pytanie=_pytanie,
            dane=_DANE_POTWIERDZENIA,
            przycisk="Zapisz chorobowe",
        ),
    ),
    Operacja(
        klucz="zus.wspolnik_tytul",
        nazwa="Tytuł składek wspólnika",
        opis="Od wskazanego miesiąca w okresie wspólnika wybiera tytuł, z którego płaci składki.",
        skutek=Skutek.ZAPIS,
        polecenie=WybierzTytul,
        wykonaj=usluga_wycofanie.wybierz_tytul_wspolnika,
        pola=(
            PoleWejscia(nazwa="okres_wspolnika_id", etykieta="Numer okresu wspólnika"),
            PoleWejscia(nazwa="od", etykieta="Od", podpowiedz="Pierwszy dzień miesiąca w okresie."),
            PoleWejscia(nazwa="tytul", etykieta="Tytuł składek", nazwy=_NAZWY_TYTULU),
        ),
        wynik=WynikKarta(zdanie=zdanie_tytulu),
        cofniecie="Cofnij decyzję z podaniem powodu.",
        potwierdzenie=KrokPotwierdzenia(
            podglad=usluga_wycofanie.podglad_wybierz_tytul_wspolnika,
            pytanie=_pytanie,
            dane=_DANE_POTWIERDZENIA,
            przycisk="Zapisz tytuł",
        ),
    ),
    Operacja(
        klucz="zus.wspolnik_decyzja_cofnij",
        nazwa="Cofnij decyzję wspólnika",
        opis="Cofa czynną decyzję o chorobowej albo o tytule z podaniem powodu. Wpis zostaje w historii.",
        skutek=Skutek.ZAPIS,
        polecenie=CofnijDecyzjeWspolnika,
        wykonaj=usluga_wycofanie.cofnij_decyzje,
        pola=(
            PoleWejscia(nazwa="tabela", etykieta="Rodzaj decyzji", nazwy=_NAZWY_DECYZJI),
            PoleWejscia(nazwa="wiersz_id", etykieta="Numer decyzji"),
            PoleWejscia(nazwa="powod", etykieta="Powód cofnięcia"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_cofniecia),
        cofniecie="Zapisz decyzję jeszcze raz.",
        potwierdzenie=KrokPotwierdzenia(
            podglad=usluga_wycofanie.podglad_cofnij_decyzje,
            pytanie=_pytanie_cofniecia,
            dane=_DANE_POTWIERDZENIA,
            przycisk="Cofnij decyzję",
        ),
    ),
    Operacja(
        klucz="zus.okno_wycofaj",
        nazwa="Wycofaj wpis",
        opis="Wycofuje wpis okresu, ulgi, okresu wspólnika albo podstawy z etatu z podaniem powodu. Wpis zostaje w historii.",
        skutek=Skutek.ZAPIS,
        polecenie=WycofajOkno,
        wykonaj=usluga_wycofanie.wycofaj_okno,
        pola=(
            PoleWejscia(nazwa="tabela", etykieta="Rodzaj wpisu", nazwy=_NAZWY_TABELI_OKNA),
            PoleWejscia(nazwa="wiersz_id", etykieta="Numer wpisu"),
            PoleWejscia(nazwa="powod", etykieta="Powód wycofania"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_wycofania),
        cofniecie="Wpisz okres jeszcze raz.",
        potwierdzenie=KrokPotwierdzenia(
            podglad=usluga_wycofanie.podglad_wycofaj_okno,
            pytanie=_pytanie_wycofania,
            dane=_DANE_POTWIERDZENIA,
            przycisk="Wycofaj wpis",
        ),
    ),
    Operacja(
        klucz="zus.wspolnik_okresy",
        nazwa="Okresy wspólnika",
        opis="Okresy wspólnika z tytułem i chorobowym. Niczego nie zapisuje.",
        skutek=Skutek.ODCZYT,
        polecenie=PokazOkresyWspolnika,
        wykonaj=usluga_wspolnik_odczyt.lista_okresow_wspolnika,
        pola=(PoleWejscia(nazwa="osoba_id", etykieta="Wspólnik", wybory=_wybory_wspolnikow),),
        wynik=WynikLista(
            kolumny=(
                KolumnaWyniku(nazwa="rodzaj", naglowek="Rodzaj"),
                KolumnaWyniku(nazwa="od", naglowek="Od"),
                KolumnaWyniku(nazwa="do", naglowek="Do"),
                KolumnaWyniku(nazwa="tytul", naglowek="Tytuł"),
                KolumnaWyniku(nazwa="tytul_od", naglowek="Tytuł od"),
                KolumnaWyniku(nazwa="chorobowa", naglowek="Chorobowe"),
            ),
            panel=(KolumnaWyniku(nazwa="kod_tytulu", naglowek="Kod tytułu"),),
            pusto="Nie ma zapisanych okresów wspólnika.",
            dodaj="zus.wspolnik_zapisz",
            czynnosci=(
                CzynnoscWiersza(operacja="zus.wspolnik_zapisz", z_wiersza=(("id", "id"),), blokada=_bez_blokady),
            ),
        ),
        menu=Menu("ZUS", 25, widoczne=ma_spolke),
    ),
)
