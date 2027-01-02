"""Operacje umorzeń zaległości: lista, zapis i wycofanie. Żadnych reguł, SQL ani sieci."""

from __future__ import annotations

from datetime import date
from typing import Never

from eliczydlo.moduly.ordynacja import usluga_decyzja
from eliczydlo.moduly.ordynacja import usluga_umorzenie as usluga
from eliczydlo.moduly.ordynacja.dane_decyzja import Zobowiazanie67a
from eliczydlo.moduly.ordynacja.dane_umorzenie import (
    PokazUmorzenia,
    Umorzenie,
    WycofajUmorzenie,
    WynikUmorzen,
    WynikZapisuUmorzenia,
    ZapiszUmorzenie,
    ZrodloUmorzenia,
)
from eliczydlo.moduly.rdzen import usluga_osoby
from eliczydlo.operacje.deklaracja import (
    CofaOperacja,
    CzynnoscWiersza,
    KolumnaWyniku,
    Menu,
    Operacja,
    PoleWejscia,
    Skutek,
    WynikKarta,
    WynikLista,
)
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import kwota_tekst
from eliczydlo.silnik.wybor import Gdy

_NAZWY_ZOBOWIAZANIA = tuple(
    (zobowiazanie, usluga_decyzja.etykieta_zobowiazania(zobowiazanie)) for zobowiazanie in Zobowiazanie67a
)
_NAZWY_ZRODLA = (
    (ZrodloUmorzenia.DECYZJA, "Decyzja organu"),
    (ZrodloUmorzenia.MILCZACO, "Milczące załatwienie wniosku"),
)


def _lista(k: Kontekst, p: PokazUmorzenia) -> WynikUmorzen:
    okres = usluga.okres_z_tekstu(p.zobowiazanie, p.okres)
    return WynikUmorzen(wiersze=usluga.umorzenia(k, p.zobowiazanie, okres, p.wspolnik_id, p.osoba_id))


def _dodaj(k: Kontekst, p: ZapiszUmorzenie) -> WynikZapisuUmorzenia:
    umorzenie_id = usluga.zapisz_umorzenie(k, p)
    zdanie = f"Zapisano umorzenie: należność {kwota_tekst(p.naleznosc)} zł, odsetki {kwota_tekst(p.odsetki)} zł."
    return WynikZapisuUmorzenia(id=umorzenie_id, zdanie=zdanie)


def _wycofaj(k: Kontekst, p: WycofajUmorzenie) -> WynikZapisuUmorzenia:
    usluga.wycofaj_umorzenie(k, p)
    return WynikZapisuUmorzenia(id=p.umorzenie_id, zdanie="Wycofano umorzenie.")


def _zdanie(w: WynikZapisuUmorzenia) -> str:
    return w.zdanie


def _dzien_umorzenia(p: ZapiszUmorzenie) -> date:
    return p.skutek


def _bez_blokady(_: Umorzenie) -> str:
    return ""


def _wybory_osob(k: Kontekst, _dzien: date) -> tuple[tuple[str, str], ...]:
    # Wybór osoby firmy zamiast numeru z formularza. Pole pokazuje się tylko w spółce z o.o., a usługa sprawdza resztę.
    return tuple(
        (str(osoba.id), f"{osoba.imie} {osoba.nazwisko}") for osoba in usluga_osoby.osoby(k, None) if not osoba.wycofana
    )


# Bez jawnego typu mypy nie wnioskuje typu operacji, której R albo P zostaje Never.
type OperacjaUmorzenia = (
    Operacja[PokazUmorzenia, WynikUmorzen, Umorzenie, Never]
    | Operacja[ZapiszUmorzenie, WynikZapisuUmorzenia, Never, Never]
    | Operacja[WycofajUmorzenie, WynikZapisuUmorzenia, Never, Never]
)

OPERACJE_UMORZENIA: tuple[OperacjaUmorzenia, ...] = (
    Operacja(
        klucz="ordynacja.umorzenia",
        nazwa="Umorzenia zaległości",
        opis="Lista czynnych umorzeń zaległości za okres, z należnością i odsetkami. Niczego nie zapisuje.",
        skutek=Skutek.ODCZYT,
        polecenie=PokazUmorzenia,
        wykonaj=_lista,
        pola=(
            PoleWejscia(nazwa="zobowiazanie", etykieta="Zobowiązanie", nazwy=_NAZWY_ZOBOWIAZANIA),
            PoleWejscia(
                nazwa="okres",
                etykieta="Okres",
                podpowiedz="Rok dla rozliczeń rocznych, RRRR-MM dla reszty",
            ),
            PoleWejscia(
                nazwa="wspolnik_id",
                etykieta="Wspólnik",
                podpowiedz="Tylko w spółce cywilnej, gdy należność płaci wspólnik",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="osoba_id",
                etykieta="Osoba jedynego wspólnika spółki z o.o.",
                podpowiedz="Tylko przy składkach spółki z o.o.",
                nieobowiazkowe=True,
                wybory=_wybory_osob,
            ),
        ),
        wynik=WynikLista(
            kolumny=(
                KolumnaWyniku(nazwa="id", naglowek="Numer"),
                KolumnaWyniku(nazwa="zobowiazanie", naglowek="Zobowiązanie", nazwy=_NAZWY_ZOBOWIAZANIA),
                KolumnaWyniku(nazwa="okres", naglowek="Okres"),
                KolumnaWyniku(nazwa="naleznosc", naglowek="Umorzona należność"),
                KolumnaWyniku(nazwa="odsetki", naglowek="Umorzone odsetki"),
            ),
            panel=(
                KolumnaWyniku(nazwa="zrodlo", naglowek="Źródło", nazwy=_NAZWY_ZRODLA),
                KolumnaWyniku(nazwa="skutek", naglowek="Dzień skutku"),
                KolumnaWyniku(nazwa="osoba_id", naglowek="Numer wspólnika", brak="firma"),
            ),
            pusto="Nie ma umorzeń za ten okres.",
            dodaj="ordynacja.umorzenie_dodaj",
            czynnosci=(
                CzynnoscWiersza(
                    operacja="ordynacja.umorzenie_wycofaj",
                    z_wiersza=(("umorzenie_id", "id"),),
                    blokada=_bez_blokady,
                ),
            ),
        ),
        menu=Menu("Urząd", 46),
    ),
    Operacja(
        klucz="ordynacja.umorzenie_dodaj",
        nazwa="Zapisz umorzenie zaległości",
        opis="Zapisuje umorzenie należności albo odsetek. Dzień skutku nie może być późniejszy niż dzisiaj.",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszUmorzenie,
        wykonaj=_dodaj,
        pola=(
            PoleWejscia(nazwa="zobowiazanie", etykieta="Zobowiązanie", nazwy=_NAZWY_ZOBOWIAZANIA),
            PoleWejscia(
                nazwa="okres",
                etykieta="Okres",
                podpowiedz="Rok dla rozliczeń rocznych, RRRR-MM dla reszty",
            ),
            PoleWejscia(
                nazwa="wspolnik_id",
                etykieta="Wspólnik",
                podpowiedz="Tylko w spółce cywilnej, gdy należność płaci wspólnik",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="osoba_id",
                etykieta="Osoba jedynego wspólnika spółki z o.o.",
                podpowiedz="Tylko przy składkach spółki z o.o.",
                gdy=Gdy(forma=(Forma.SPOLKA_ZOO,)),
                nieobowiazkowe=True,
                wybory=_wybory_osob,
            ),
            PoleWejscia(nazwa="zrodlo", etykieta="Źródło umorzenia", nazwy=_NAZWY_ZRODLA),
            PoleWejscia(nazwa="skutek", etykieta="Dzień decyzji albo dzień załatwienia milcząco"),
            PoleWejscia(nazwa="naleznosc", etykieta="Umorzona należność w złotych z groszami"),
            PoleWejscia(nazwa="odsetki", etykieta="Umorzone odsetki w złotych z groszami"),
            PoleWejscia(nazwa="uwagi", etykieta="Uwagi", nieobowiazkowe=True),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie="Wycofaj umorzenie na liście umorzeń.",
        cofa_operacja=CofaOperacja(
            operacja="ordynacja.umorzenie_wycofaj",
            pole_polecenia="umorzenie_id",
            pole_wyniku="id",
        ),
        dzien=_dzien_umorzenia,
    ),
    Operacja(
        klucz="ordynacja.umorzenie_wycofaj",
        nazwa="Wycofaj umorzenie zaległości",
        opis="Zdejmuje umorzenie z listy. Zapis zostaje w kartotece.",
        skutek=Skutek.ZAPIS,
        polecenie=WycofajUmorzenie,
        wykonaj=_wycofaj,
        pola=(
            PoleWejscia(nazwa="umorzenie_id", etykieta="Numer umorzenia"),
            PoleWejscia(nazwa="powod", etykieta="Powód wycofania"),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie="Zapisz umorzenie jeszcze raz.",
    ),
)
