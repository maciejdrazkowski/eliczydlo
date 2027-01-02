"""Usługa podziału wpłat raty ZUS_DRA na składki: sprawdzenie, zapis i storno podziału, część należności,
składki z rat. Nie importuje `zus`, `pit` ani `ryczalt`."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date
from decimal import Decimal

from eliczydlo.moduly.ordynacja import baza_decyzja, baza_raty, baza_raty_dra, usluga_decyzja
from eliczydlo.moduly.ordynacja.dane_decyzja import (
    DanePodzialuRaty,
    DecyzjaOrganu,
    NosicielRat,
    Rata,
    RataDecyzji,
    Zobowiazanie67a,
)
from eliczydlo.moduly.ordynacja.dane_raty import WplataRaty
from eliczydlo.moduly.ordynacja.dane_raty_dra import CzescDra, CzescWplatyDra, SkladkaZRaty, SkladkiZRat
from eliczydlo.moduly.ordynacja.reguly_decyzja import PODZIAL_RATY
from eliczydlo.moduly.ordynacja.reguly_odsetki import OD
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import kwota_tekst
from eliczydlo.silnik.licz import policz as policz_regule
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres

KODY_ODMOW: tuple[str, ...] = (
    "ordynacja.podzial_skladek_wymagany",
    "ordynacja.podzial_skladek_pozycja",
    "ordynacja.podzial_skladek_suma",
    "ordynacja.podzial_skladek_nie_dra",
)


def naleznosc_wplaty(k: Kontekst, rata_id: int, kwota: Decimal) -> Decimal:
    """Część należności następnej wpłaty na ratę: różnica części zapłaconej przed wpłatą i po niej."""
    rata = usluga_decyzja.rata(k, rata_id)
    decyzja = _decyzja(k, rata.rata.nosiciel_id)
    wplaty = baza_raty.wplaty_czynne(k.conn, rata_id)
    dzien = _dzien(decyzja, [wplata.data for wplata in wplaty])
    return _czesc(k, rata.rata, dzien, _suma(wplaty), kwota)


def sprawdz_podzial(
    k: Kontekst,
    rata: RataDecyzji,
    inne: tuple[WplataRaty, ...],
    kwota: Decimal,
    data: date,
    skladki: tuple[CzescWplatyDra, ...],
) -> str | None:
    """Sprawdza podział wpłaty przed zapisem. `inne` to czynne wpłaty raty bez tej, której dotyczy podział.

    Zwraca uwagę, gdy suma podziału różni się od części należności, inaczej `None`.
    """
    if rata.zobowiazanie is not Zobowiazanie67a.ZUS_DRA:
        if skladki:
            raise Odmowa(
                "ordynacja.podzial_skladek_nie_dra",
                "Podział na składki dotyczy tylko rat z decyzji ZUS o wielu składkach.",
                "Usuń podział.",
                pole="skladki",
            )
        return None
    decyzja = _decyzja(k, rata.rata.nosiciel_id)
    dzien = _dzien(decyzja, [*(wplata.data for wplata in inne), data])
    czesc = _czesc(k, rata.rata, dzien, _suma(inne), kwota)
    if czesc > 0 and not skladki:
        raise Odmowa(
            "ordynacja.podzial_skladek_wymagany",
            "Trzeba podać, ile z tej wpłaty poszło na każdą składkę.",
            "Przepisz kwoty z konta płatnika w ZUS.",
            pole="skladki",
        )
    if czesc == 0 and skladki:
        raise _odmowa_sumy()
    _sprawdz_pozycje(skladki)
    suma_podzialu = sum((czesc_wplaty.kwota for czesc_wplaty in skladki), Decimal(0))
    if suma_podzialu > kwota:
        raise _odmowa_sumy()
    # Wszystkie czynne wpłaty raty razem nie mogą przekroczyć należności raty bez odsetek.
    naleznosc_raty = rata.rata.kwota - _znane_odsetki(rata.rata)
    juz_podzielone = sum((baza_raty_dra.suma_skladek(k.conn, wplata.id) for wplata in inne), Decimal(0))
    if juz_podzielone + suma_podzialu > naleznosc_raty:
        raise _odmowa_sumy()
    if suma_podzialu == czesc:
        return None
    return (
        f"Z decyzji wynika {kwota_tekst(czesc)} zł należności w tej wpłacie. "
        "Sprawdź podział na koncie w ZUS."
    )


def zapisz_podzial(k: Kontekst, wplata_id: int, skladki: tuple[CzescWplatyDra, ...]) -> None:
    # Wołający trzyma transakcję, bo wiersze podziału bez wpłaty to dane bez sensu.
    baza_raty_dra.dodaj_skladki(k.conn, wplata_id, skladki, k.zegar.teraz())


def storno_podzialu(k: Kontekst, wplata_id: int, storno_wplaty_id: int, powod: str) -> None:
    # Wołający trzyma transakcję i podaje storno wpłaty, do którego należą wiersze storna.
    baza_raty_dra.storno_skladek(k.conn, wplata_id, storno_wplaty_id, powod, k.zegar.teraz())


def skladki_z_rat(
    k: Kontekst,
    zaplacone: Okres | None,
    naleznosc: Okres | None,
    wspolnik_id: str | None = None,
    osoba_id: int | None = None,
) -> SkladkiZRat:
    """Składki z czynnych wpłat rat czynnych decyzji ZUS_DRA tej osoby.

    `zaplacone` zawęża wpłaty do dni wpłaty, a `naleznosc` do decyzji, których miesiąc nachodzi na ten okres.
    """
    osoba_decyzji = usluga_decyzja._osoba_odczytu(k, wspolnik_id, osoba_id)
    skladki: list[SkladkaZRaty] = []
    bez_podzialu: list[WplataRaty] = []
    for decyzja_id in baza_raty_dra.decyzje_zus_dra(k.conn, osoba_decyzji):
        decyzja = _decyzja(k, decyzja_id)
        miesiac = _miesiac(decyzja.okres)
        if naleznosc is not None and not _nachodzi(miesiac, naleznosc):
            continue
        for rata in baza_decyzja.raty_czynne(k.conn, NosicielRat.DECYZJA_ORGANU, decyzja.id):
            wplaty = baza_raty.wplaty_czynne(k.conn, rata.id)
            dzien = _dzien(decyzja, [wplata.data for wplata in wplaty])
            suma = _suma(wplaty)
            for wplata in wplaty:
                if zaplacone is not None and not zaplacone.od <= wplata.data <= zaplacone.do:
                    continue
                czesci = baza_raty_dra.skladki_czynne(k.conn, wplata.id)
                if czesci:
                    skladki.extend(
                        SkladkaZRaty(
                            wplata_id=wplata.id,
                            data=wplata.data,
                            okres_naleznosci=miesiac,
                            rodzaj=czesc.rodzaj,
                            kwota=czesc.kwota,
                            osoba_id=czesc.osoba_id,
                        )
                        for czesc in czesci
                    )
                # Bez znanych odsetek nie wiadomo, ile wpłaty idzie na należność, więc wpłata trafia do listy.
                elif rata.w_tym_odsetki is None or _czesc(k, rata, dzien, suma - wplata.kwota, wplata.kwota) > 0:
                    bez_podzialu.append(wplata)
    return SkladkiZRat(skladki=tuple(skladki), bez_podzialu=tuple(bez_podzialu))


def _odmowa_sumy() -> Odmowa:
    return Odmowa(
        "ordynacja.podzial_skladek_suma",
        "Podział jest większy niż wpłacona należność.",
        "Popraw kwoty; odsetek i opłaty nie wpisuj.",
        pole="skladki",
    )


def _sprawdz_pozycje(skladki: tuple[CzescWplatyDra, ...]) -> None:
    widziane: set[tuple[CzescDra, int | None]] = set()
    for numer, czesc in enumerate(skladki):
        klucz = (czesc.rodzaj, czesc.osoba_id)
        if czesc.kwota <= 0 or klucz in widziane:
            raise Odmowa(
                "ordynacja.podzial_skladek_pozycja",
                "Ta pozycja podziału jest pusta albo się powtarza.",
                "Zostaw jedną kwotę większą od zera dla każdej składki.",
                pole=f"skladki.{numer}.kwota",
            )
        widziane.add(klucz)


def _czesc(k: Kontekst, rata: Rata, dzien: date, zaplacone_przed: Decimal, kwota: Decimal) -> Decimal:
    # Zaokrąglenie liczy się od sumy wpłat, a nie od jednej wpłaty, więc część wpłaty to różnica dwóch sum.
    return _zaplacona(k, rata, dzien, zaplacone_przed + kwota) - _zaplacona(k, rata, dzien, zaplacone_przed)


def _zaplacona(k: Kontekst, rata: Rata, dzien: date, zaplacono: Decimal) -> Decimal:
    dane = DanePodzialuRaty(kwota=rata.kwota, w_tym_odsetki=_znane_odsetki(rata), zaplacono=zaplacono)
    wynik = policz_regule(PODZIAL_RATY, dane, cechy=k.firma.na_dzien(dzien), na_dzien=dzien, przepisy=k.przepisy)
    return wynik.kwota("naleznosc_zaplacona").wartosc


def _znane_odsetki(rata: Rata) -> Decimal:
    if rata.w_tym_odsetki is None:
        raise Odmowa(
            "ordynacja.podzial_raty_nieznany",
            "Nie wiadomo, ile w racie jest podatku, a ile odsetek.",
            "Uzupełnij decyzję na liście decyzji.",
            pole="raty",
        )
    return rata.w_tym_odsetki


def _dzien(decyzja: DecyzjaOrganu, daty: list[date]) -> date:
    # Jak w `usluga_decyzja`: dzień liczenia to ostatnia wpłata, a bez wpłat dzień decyzji, nie wcześniej niż OD.
    return max(max(daty, default=decyzja.data_decyzji), OD)


def _suma(wplaty: Iterable[WplataRaty]) -> Decimal:
    return sum((wplata.kwota for wplata in wplaty), Decimal(0))


def _decyzja(k: Kontekst, decyzja_id: int) -> DecyzjaOrganu:
    decyzja = baza_decyzja.wczytaj_decyzje(k.conn, decyzja_id)
    if decyzja is None:
        raise Odmowa(
            "ordynacja.decyzja_nieznana",
            "Nie ma takiej decyzji.",
            "Odśwież listę i wybierz decyzję jeszcze raz.",
            pole="decyzja_id",
        )
    return decyzja


def _miesiac(okres: str) -> Okres:
    rok, miesiac = okres.split("-")
    return Okres.miesiac(int(rok), int(miesiac))


def _nachodzi(miesiac: Okres, okres: Okres) -> bool:
    return okres.od <= miesiac.do and miesiac.od <= okres.do
