"""Operacje wpłat na raty i stanu raty: cztery zapisy i jeden odczyt. Żadnych reguł ani SQL."""

from __future__ import annotations

from datetime import date
from typing import Never

from eliczydlo.moduly.ordynacja import usluga_raty
from eliczydlo.moduly.ordynacja.dane_decyzja import WynikZapisuDecyzji
from eliczydlo.moduly.ordynacja.dane_raty_dra import CzescDra
from eliczydlo.moduly.ordynacja.dane_raty import (
    CofnijWplateRaty,
    PokazStanRaty,
    PoprawWplateRaty,
    UzupelnijDecyzje,
    WplataRaty,
    ZaplacRate,
)
from eliczydlo.operacje.deklaracja import CofaOperacja, Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import kwota_tekst
from eliczydlo.silnik.slad import Obliczenie

_NAZWY_STANU = {"ZAPLACONA": "zapłacona", "CZEKA": "czeka na wpłatę", "PO_TERMINIE": "po terminie"}

_NAZWY_CZESCI = (
    (CzescDra.SPOLECZNE, "Składki społeczne"),
    (CzescDra.ZDROWOTNA, "Składka zdrowotna"),
    (CzescDra.FP_FS, "Fundusz Pracy i Fundusz Solidarnościowy"),
    (CzescDra.PLATNIKA, "Składki za pracowników i zleceniobiorców"),
)

# Podział jest tylko dla rat ZUS DRA, więc dla innych rat formularz go nie wymaga.
_POLA_SKLADEK = (
    PoleWejscia(
        nazwa="skladki",
        etykieta="Podział wpłaty na składki ZUS",
        podpowiedz="Tylko dla rat ZUS DRA: przepisz kwoty z konta płatnika w ZUS.",
        nieobowiazkowe=True,
        pozycje=(
            PoleWejscia(nazwa="rodzaj", etykieta="Rodzaj składki", nazwy=_NAZWY_CZESCI),
            PoleWejscia(nazwa="kwota", etykieta="Kwota składki w złotych z groszami"),
            PoleWejscia(nazwa="osoba_id", etykieta="Numer osoby współpracującej", nieobowiazkowe=True),
        ),
    ),
)

_POLA_ZAPLACENIA = (
    PoleWejscia(nazwa="rata_id", etykieta="Numer raty"),
    PoleWejscia(
        nazwa="data",
        etykieta="Dzień wpłaty",
        podpowiedz="Dzień, w którym pieniądze weszły na rachunek urzędu",
    ),
    PoleWejscia(nazwa="kwota", etykieta="Kwota wpłaty w złotych z groszami"),
    PoleWejscia(
        nazwa="mimo_wplaty",
        etykieta="To druga taka wpłata, mimo że jest już w rejestrze wpłat",
        nieobowiazkowe=True,
    ),
    *_POLA_SKLADEK,
)

_POLA_COFNIECIA = (
    PoleWejscia(nazwa="wplata_id", etykieta="Numer wpłaty"),
    PoleWejscia(nazwa="powod", etykieta="Powód cofnięcia"),
)

_POLA_POPRAWY = (
    PoleWejscia(nazwa="wplata_id", etykieta="Numer wpłaty"),
    PoleWejscia(nazwa="data", etykieta="Poprawny dzień wpłaty"),
    PoleWejscia(nazwa="kwota", etykieta="Poprawna kwota wpłaty w złotych z groszami"),
    PoleWejscia(nazwa="powod", etykieta="Powód poprawy"),
    *_POLA_SKLADEK,
)

_POLA_UZUPELNIENIA = (
    PoleWejscia(nazwa="decyzja_id", etykieta="Numer decyzji"),
    PoleWejscia(
        nazwa="termin_pierwotny",
        etykieta="Pierwotny termin płatności",
        podpowiedz="Przepisz z decyzji pierwotny termin płatności.",
        nieobowiazkowe=True,
    ),
    PoleWejscia(
        nazwa="odsetki_rat",
        etykieta="Podział rat",
        pozycje=(
            PoleWejscia(nazwa="nr", etykieta="Numer raty"),
            PoleWejscia(nazwa="w_tym_odsetki", etykieta="W tym odsetki i opłata prolongacyjna"),
        ),
    ),
)

_POLA_STANU = (
    PoleWejscia(nazwa="rata_id", etykieta="Numer raty"),
    PoleWejscia(nazwa="na", etykieta="Dzień stanu"),
)


def _zdanie_zapisu(w: WynikZapisuDecyzji) -> str:
    return w.zdanie


def _zdanie_stanu(o: Obliczenie) -> str:
    stan = str(o.ustalenie("stan").wartosc)
    return f"Rata {_NAZWY_STANU[stan]}, zostało {kwota_tekst(o.kwota('pozostalo').wartosc)} zł."


def _dzien_wplaty(p: ZaplacRate) -> date:
    return p.data


def _dzien_poprawy(p: PoprawWplateRaty) -> date:
    return p.data


def _dzien_stanu(p: PokazStanRaty) -> date:
    return p.na


def _zapisz_wplate(k: Kontekst, p: ZaplacRate) -> WynikZapisuDecyzji:
    wplata: WplataRaty = usluga_raty.zaplac_rate(k, p)
    zdanie = f"Zapisano wpłatę {kwota_tekst(wplata.kwota)} zł na ratę."
    if wplata.uwaga is not None:
        zdanie = f"{zdanie} {wplata.uwaga}"
    return WynikZapisuDecyzji(id=wplata.id, zdanie=zdanie)


def _cofnij_wplate(k: Kontekst, p: CofnijWplateRaty) -> WynikZapisuDecyzji:
    storno_id = usluga_raty.cofnij_wplate_raty(k, p)
    return WynikZapisuDecyzji(id=storno_id, zdanie="Cofnięto wpłatę na ratę.")


def _popraw_wplate(k: Kontekst, p: PoprawWplateRaty) -> WynikZapisuDecyzji:
    poprawka_id = usluga_raty.popraw_wplate_raty(k, p)
    return WynikZapisuDecyzji(id=poprawka_id, zdanie="Poprawiono wpłatę na ratę.")


def _uzupelnij(k: Kontekst, p: UzupelnijDecyzje) -> WynikZapisuDecyzji:
    usluga_raty.uzupelnij_decyzje(k, p)
    return WynikZapisuDecyzji(id=p.decyzja_id, zdanie="Uzupełniono decyzję o brakujące dane.")


def _stan_raty(k: Kontekst, p: PokazStanRaty) -> Obliczenie:
    # Raty składek wymagają kwot z `zus`, których program jeszcze nie ma: usługa odmawia, zamiast liczyć bez nich.
    return usluga_raty.stan_raty(k, p.rata_id, p.na)


# Bez jawnego typu mypy nie wnioskuje typu operacji, której R albo P zostaje Never.
type OperacjaRaty = (
    Operacja[ZaplacRate, WynikZapisuDecyzji, Never, Never]
    | Operacja[CofnijWplateRaty, WynikZapisuDecyzji, Never, Never]
    | Operacja[PoprawWplateRaty, WynikZapisuDecyzji, Never, Never]
    | Operacja[UzupelnijDecyzje, WynikZapisuDecyzji, Never, Never]
    | Operacja[PokazStanRaty, Obliczenie, Never, Never]
)

OPERACJE_RATY: tuple[OperacjaRaty, ...] = (
    Operacja(
        klucz="ordynacja.rata_zaplac",
        nazwa="Zapłać ratę",
        opis="Zapisuje wpłatę na ratę decyzji. Suma wpłat może przekraczać ratę, bo obejmuje odsetki za opóźnienie.",
        skutek=Skutek.ZAPIS,
        polecenie=ZaplacRate,
        wykonaj=_zapisz_wplate,
        pola=_POLA_ZAPLACENIA,
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
        cofniecie="Cofnij wpłatę na liście rat.",
        cofa_operacja=CofaOperacja(
            operacja="ordynacja.rata_wplata_cofnij", pole_polecenia="wplata_id", pole_wyniku="id"
        ),
        dzien=_dzien_wplaty,
    ),
    Operacja(
        klucz="ordynacja.rata_wplata_cofnij",
        nazwa="Cofnij wpłatę na ratę",
        opis="Stornuje wpłatę na ratę. Zapis zostaje w dzienniku.",
        skutek=Skutek.ZAPIS,
        polecenie=CofnijWplateRaty,
        wykonaj=_cofnij_wplate,
        pola=_POLA_COFNIECIA,
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
        cofniecie="Zapisz wpłatę na ratę jeszcze raz.",
    ),
    Operacja(
        klucz="ordynacja.rata_wplata_popraw",
        nazwa="Popraw wpłatę na ratę",
        opis="Zastępuje wpłatę na ratę poprawnym dniem i kwotą. Zapis zostaje w dzienniku.",
        skutek=Skutek.ZAPIS,
        polecenie=PoprawWplateRaty,
        wykonaj=_popraw_wplate,
        pola=_POLA_POPRAWY,
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
        cofniecie="Popraw wpłatę z powrotem.",
        dzien=_dzien_poprawy,
    ),
    Operacja(
        klucz="ordynacja.decyzja_uzupelnij",
        nazwa="Uzupełnij decyzję o ratach",
        opis="Wpisuje pierwotny termin płatności i odsetki rat tam, gdzie ich brakuje. Wpisane wartości zostają.",
        skutek=Skutek.ZAPIS,
        polecenie=UzupelnijDecyzje,
        wykonaj=_uzupelnij,
        pola=_POLA_UZUPELNIENIA,
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
    ),
    Operacja(
        klucz="ordynacja.rata_stan",
        nazwa="Stan raty",
        opis="Pokazuje, czy rata jest zapłacona, czeka na wpłatę czy jest po terminie, i ile zostało. Niczego nie zapisuje.",
        skutek=Skutek.ODCZYT,
        polecenie=PokazStanRaty,
        wykonaj=_stan_raty,
        pola=_POLA_STANU,
        wynik=WynikKarta(zdanie=_zdanie_stanu),
        dzien=_dzien_stanu,
    ),
)
