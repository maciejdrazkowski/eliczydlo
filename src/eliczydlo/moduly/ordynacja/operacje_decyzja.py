"""Operacje decyzji organu: lista, zapis i wycofanie decyzji. Żadnych reguł, SQL ani sieci."""

from __future__ import annotations

from datetime import date
from typing import Never

from eliczydlo.moduly.ordynacja import usluga_decyzja as usluga
from eliczydlo.moduly.rdzen import usluga_osoby
from eliczydlo.moduly.ordynacja.dane_decyzja import (
    DecyzjaNaLiscie,
    PokazDecyzje,
    WycofajDecyzje,
    WynikDecyzji,
    WynikZapisuDecyzji,
    Zobowiazanie67a,
    ZapiszDecyzje,
)
from eliczydlo.moduly.ordynacja.dane_ulgi import RodzajUlgi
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
from eliczydlo.silnik.wybor import Gdy

_NAZWY_ZOBOWIAZANIA = tuple((zobowiazanie, usluga.etykieta_zobowiazania(zobowiazanie)) for zobowiazanie in Zobowiazanie67a)
_NAZWY_RODZAJU = (
    (RodzajUlgi.PODATEK, "Podatek"),
    (RodzajUlgi.ZALEGLOSC, "Zaległość podatkowa"),
    (RodzajUlgi.SKLADKA, "Składka ZUS"),
)


def _lista(k: Kontekst, p: PokazDecyzje) -> WynikDecyzji:
    return usluga.decyzje(k)


def _dodaj(k: Kontekst, p: ZapiszDecyzje) -> WynikZapisuDecyzji:
    decyzja_id = usluga.zapisz_decyzje(k, p)
    return WynikZapisuDecyzji(id=decyzja_id, zdanie=f"Zapisano decyzję organu z {len(p.raty)} ratami.")


def _wycofaj(k: Kontekst, p: WycofajDecyzje) -> WynikZapisuDecyzji:
    usluga.wycofaj_decyzje(k, p)
    return WynikZapisuDecyzji(id=p.decyzja_id, zdanie="Wycofano decyzję organu.")


def _zdanie(w: WynikZapisuDecyzji) -> str:
    return w.zdanie


def _dzien_dodania(p: ZapiszDecyzje) -> date:
    return p.data_decyzji


def _bez_blokady(_: DecyzjaNaLiscie) -> str:
    return ""


def _wybory_osob(k: Kontekst, _dzien: date) -> tuple[tuple[str, str], ...]:
    # Wybór osoby firmy zamiast numeru z formularza. Pole pokazuje się tylko w spółce z o.o., a usługa sprawdza resztę.
    return tuple(
        (str(osoba.id), f"{osoba.imie} {osoba.nazwisko}") for osoba in usluga_osoby.osoby(k, None) if not osoba.wycofana
    )


# Bez jawnego typu mypy nie wnioskuje typu operacji, której R albo P zostaje Never.
type OperacjaDecyzji = (
    Operacja[PokazDecyzje, WynikDecyzji, DecyzjaNaLiscie, Never]
    | Operacja[ZapiszDecyzje, WynikZapisuDecyzji, Never, Never]
    | Operacja[WycofajDecyzje, WynikZapisuDecyzji, Never, Never]
)

OPERACJE_DECYZJI: tuple[OperacjaDecyzji, ...] = (
    Operacja(
        klucz="ordynacja.decyzje",
        nazwa="Decyzje organu",
        opis="Lista decyzji o ratach albo rozłożeniu, z kwotą, wpłatami i następną ratą. Niczego nie zapisuje.",
        skutek=Skutek.ODCZYT,
        polecenie=PokazDecyzje,
        wykonaj=_lista,
        pola=(),
        wynik=WynikLista(
            kolumny=(
                KolumnaWyniku(nazwa="id", naglowek="Numer"),
                KolumnaWyniku(nazwa="zobowiazanie", naglowek="Zobowiązanie", nazwy=_NAZWY_ZOBOWIAZANIA),
                KolumnaWyniku(nazwa="okres", naglowek="Okres"),
                KolumnaWyniku(nazwa="osoba", naglowek="Wspólnik", brak="firma"),
                KolumnaWyniku(nazwa="kwota", naglowek="Kwota decyzji"),
                KolumnaWyniku(nazwa="zaplacono", naglowek="Zapłacono"),
            ),
            panel=(
                KolumnaWyniku(nazwa="rodzaj", naglowek="Rodzaj", nazwy=_NAZWY_RODZAJU),
                KolumnaWyniku(nazwa="data_decyzji", naglowek="Data decyzji"),
                KolumnaWyniku(nazwa="nastepna_rata", naglowek="Następna rata", brak="brak"),
                KolumnaWyniku(nazwa="do_uzupelnienia", naglowek="Do uzupełnienia"),
            ),
            pusto="Nie ma zapisanych decyzji organu.",
            dodaj="ordynacja.decyzja_dodaj",
            czynnosci=(
                CzynnoscWiersza(
                    operacja="ordynacja.decyzja_wycofaj",
                    z_wiersza=(("decyzja_id", "id"),),
                    blokada=_bez_blokady,
                ),
            ),
        ),
        menu=Menu("Urząd", 45),
    ),
    Operacja(
        klucz="ordynacja.decyzja_dodaj",
        nazwa="Zapisz decyzję organu",
        opis="Zapisuje decyzję o ratach albo rozłożeniu z jej ratami. Kwota decyzji musi być sumą rat.",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszDecyzje,
        wykonaj=_dodaj,
        pola=(
            PoleWejscia(nazwa="zobowiazanie", etykieta="Zobowiązanie", nazwy=_NAZWY_ZOBOWIAZANIA),
            PoleWejscia(nazwa="okres", etykieta="Okres", podpowiedz="Rok dla rozliczeń rocznych, RRRR-MM dla reszty"),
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
            PoleWejscia(nazwa="rodzaj", etykieta="Rodzaj ulgi", nazwy=_NAZWY_RODZAJU),
            PoleWejscia(nazwa="wniosek", etykieta="Dzień wniosku", nieobowiazkowe=True),
            PoleWejscia(nazwa="data_decyzji", etykieta="Dzień decyzji"),
            PoleWejscia(nazwa="doreczono", etykieta="Dzień doręczenia decyzji", nieobowiazkowe=True),
            PoleWejscia(nazwa="kwota", etykieta="Kwota z decyzji w złotych z groszami"),
            PoleWejscia(
                nazwa="oplata_prolongacyjna",
                etykieta="Opłata prolongacyjna z decyzji",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="termin_pierwotny",
                etykieta="Pierwotny termin płatności",
                podpowiedz="Przepisz z decyzji pierwotny termin płatności.",
            ),
            PoleWejscia(
                nazwa="raty",
                etykieta="Raty",
                pozycje=(
                    PoleWejscia(nazwa="nr", etykieta="Numer raty"),
                    PoleWejscia(nazwa="termin_podany", etykieta="Termin płatności raty"),
                    PoleWejscia(nazwa="kwota", etykieta="Kwota raty w złotych z groszami"),
                    PoleWejscia(
                        nazwa="w_tym_odsetki",
                        etykieta="W tym odsetki i opłata prolongacyjna",
                        nieobowiazkowe=True,
                    ),
                ),
            ),
            PoleWejscia(nazwa="uwagi", etykieta="Uwagi", nieobowiazkowe=True),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie="Wycofaj decyzję na liście decyzji.",
        cofa_operacja=CofaOperacja(
            operacja="ordynacja.decyzja_wycofaj", pole_polecenia="decyzja_id", pole_wyniku="id"
        ),
        dzien=_dzien_dodania,
    ),
    Operacja(
        klucz="ordynacja.decyzja_wycofaj",
        nazwa="Wycofaj decyzję organu",
        opis="Zdejmuje decyzję z listy wraz z jej ratami. Zapis zostaje w dzienniku.",
        skutek=Skutek.ZAPIS,
        polecenie=WycofajDecyzje,
        wykonaj=_wycofaj,
        pola=(
            PoleWejscia(nazwa="decyzja_id", etykieta="Numer decyzji"),
            PoleWejscia(nazwa="powod", etykieta="Powód wycofania"),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie="Zapisz decyzję jeszcze raz.",
    ),
)
