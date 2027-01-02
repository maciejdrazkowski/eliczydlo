"""Usługa utraty zwolnienia inwestycji: zapis i cofnięcie utraty, wpłaty na podatek po utracie i zobowiązania."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import assert_never

from eliczydlo.moduly.ordynacja.dane_podzial import DlugWplat, StanWplat
from eliczydlo.moduly.ordynacja.dane_zaliczenie import WplataNaDlug
from eliczydlo.moduly.ordynacja.usluga_podzial import podziel_wplaty
from eliczydlo.moduly.pit import baza, baza_utrata
from eliczydlo.moduly.pit.dane_inwestycje_utrata import (
    CofnijUtrate,
    DaneUtratyInwestycji,
    PodatekPoUtracie,
    PodgladUtraty,
    WpiszWplateUtraty,
    ZapiszUtrate,
    ZapisanaUtrata,
    ZapisanaWplataUtraty,
)
from eliczydlo.moduly.pit.podstawy import ULGA_NIE_DLA_SPOLKI, ULGA_WYMAGA_WSPOLNIKA
from eliczydlo.moduly.pit.reguly_inwestycje_utrata import KLUCZ_TERMINU, WYBOR_UTRATY
from eliczydlo.moduly.rdzen import usluga_osoby, usluga_zapisy
from eliczydlo.moduly.rdzen.dane_zapisy import NowaWplata, RodzajWplaty, TabelaWpisu
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.baza.bledy import jako_odmowa
from eliczydlo.silnik.firma import Cechy, Opodatkowanie
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import Jednostka, kwota_tekst, wartosc_tekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa, OpisOdmowy
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.podstawa import Termin
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.wybor import Dostepnosc, Stan
from eliczydlo.silnik.zobowiazanie import Zobowiazanie

_TABELA = "inwestycja_utrata"
_KOD_KWOTY_UJEMNEJ = "pit.ulga_kwota_ujemna"

KODY_ODMOW: tuple[str, ...] = (
    "pit.inwestycja_utrata_przed_wydaniem",
    "pit.inwestycja_utrata_brak",
    "pit.utrata_w_zeznaniu",
    "pit.utrata_wspolnik_poza_oknem",
)


@dataclass(frozen=True, slots=True)
class _Pozycja:
    utrata: baza_utrata.Utrata
    do_zaplaty: Decimal
    termin: Termin
    # None dla utraty grudniowej: jej kwota stoi w zeznaniu, a nie w podziale wpłat.
    stan: StanWplat | None


def podglad_utraty(k: Kontekst, z: ZapiszUtrate) -> PodgladUtraty:
    inwestycja, osoba_id = _przygotuj(k, z)
    dane, cechy = _dane(
        k,
        inwestycja,
        z.dzien_utraty,
        osoba_id,
        z.wplaty_kwartalne,
        z.jedna_decyzja_albo_osobne_ksiegi,
        z.podatek_niezaplacony,
    )
    do_zaplaty, termin = _rozlicz(k, dane, cechy)
    return PodgladUtraty(do_zaplaty=do_zaplaty, termin=termin.dzien, zdanie=_zdanie(z.dzien_utraty, do_zaplaty, termin.dzien))


def zapisz_utrate(k: Kontekst, z: ZapiszUtrate) -> ZapisanaUtrata:
    inwestycja, osoba_id = _przygotuj(k, z)
    dane, cechy = _dane(
        k,
        inwestycja,
        z.dzien_utraty,
        osoba_id,
        z.wplaty_kwartalne,
        z.jedna_decyzja_albo_osobne_ksiegi,
        z.podatek_niezaplacony,
    )
    do_zaplaty, termin = _rozlicz(k, dane, cechy)
    with transakcja(k.conn):
        try:
            utrata_id = baza_utrata.dodaj_utrate(
                k.conn,
                inwestycja_id=z.inwestycja_id,
                osoba_id=osoba_id,
                dzien_utraty=z.dzien_utraty,
                wplaty_kwartalne=z.wplaty_kwartalne,
                jedna_decyzja_albo_osobne_ksiegi=z.jedna_decyzja_albo_osobne_ksiegi,
                podatek_niezaplacony=z.podatek_niezaplacony,
                teraz=k.zegar.teraz(),
            )
        except sqlite3.IntegrityError as blad:
            # Wyzwalacz czynnej utraty tej osoby zwraca odmowę, a inny błąd bazy zostaje błędem programu.
            odmowa = jako_odmowa(blad)
            if odmowa is None:
                raise
            raise odmowa from blad
        dziennik.zapisz(k, "pit.inwestycja_utrata_zapisz", _TABELA, utrata_id, None, z)
    return ZapisanaUtrata(
        id=utrata_id,
        do_zaplaty=do_zaplaty,
        termin=termin.dzien,
        zdanie=_zdanie(z.dzien_utraty, do_zaplaty, termin.dzien),
    )


def cofnij_utrate(k: Kontekst, c: CofnijUtrate) -> int:
    _wymagaj_utraty(k, c.id, "id")
    with transakcja(k.conn):
        cofniecie_id = baza_utrata.cofnij_utrate(k.conn, c.id, c.powod, k.zegar.teraz())
        dziennik.zapisz(k, "pit.inwestycja_utrata_cofnij", _TABELA, cofniecie_id, None, None, powod=c.powod)
    return cofniecie_id


def zapisz_wplate_utraty(k: Kontekst, w: WpiszWplateUtraty) -> ZapisanaWplataUtraty:
    utrata = _wymagaj_utraty(k, w.utrata_id, "utrata_id")
    if utrata.dzien_utraty.month == 12:
        raise Odmowa(
            "pit.utrata_w_zeznaniu",
            "Ten podatek płaci się w zeznaniu rocznym.",
            "Wpłatę zapisz jako dopłatę z zeznania.",
            pole="utrata_id",
        )
    okres = f"{utrata.dzien_utraty.year:04d}-{utrata.dzien_utraty.month:02d}"
    with transakcja(k.conn):
        wplata_id = usluga_zapisy.zapisz_wplate(
            k,
            NowaWplata(
                rodzaj=RodzajWplaty.PIT_UTRATA,
                data=w.data,
                okres=okres,
                kwota=w.kwota,
                osoba_id=utrata.osoba_id,
            ),
        )
    return ZapisanaWplataUtraty(
        id=wplata_id,
        tabela=TabelaWpisu.WPLATA,
        zdanie="Zapisano wpłatę podatku po utracie zwolnienia.",
    )


def podatek_po_utracie(k: Kontekst, rok: int, wspolnik_id: str | None) -> PodatekPoUtracie:
    osoba_id = usluga_osoby.osoba_wspolnika(k, wspolnik_id)
    utraty = tuple(
        u for u in baza_utrata.utraty_czynne(k.conn) if u.osoba_id == osoba_id and u.dzien_utraty.year == rok
    )
    pozycje = _pozycje(k, utraty)
    grudzien = sum((p.do_zaplaty for p in pozycje if p.stan is None), Decimal(0))
    z_terminem = sum((p.stan.pozostalo for p in pozycje if p.stan is not None), Decimal(0))
    return PodatekPoUtracie(grudzien=grudzien, z_wlasnym_terminem=z_terminem)


def teksty_utrat_roku(k: Kontekst, rok: int) -> dict[int, str]:
    """Podatek po utracie każdej inwestycji za rok utraty, z terminem. Utrata grudniowa ma dopisek o zeznaniu."""
    grupy: dict[int, list[str]] = {}
    for u in baza_utrata.utraty_czynne(k.conn):
        if u.dzien_utraty.year != rok:
            continue
        do_zaplaty, termin = _rozlicz_zapisana(k, u)
        tekst = f"{wartosc_tekst(do_zaplaty, Jednostka.ZL)} do {_data(termin.dzien)}"
        if u.dzien_utraty.month == 12:
            tekst += ", w zeznaniu"
        grupy.setdefault(u.inwestycja_id, []).append(tekst)
    return {inwestycja_id: "; ".join(teksty) for inwestycja_id, teksty in grupy.items()}


def zobowiazania_inwestycji(k: Kontekst, okres: Okres) -> tuple[Zobowiazanie, ...]:
    # Pozycja wchodzi do okresu według terminu zaliczki. Utrata grudniowa ma pozycję w zeznaniu.
    wynik: list[Zobowiazanie] = []
    for p in _pozycje(k, baza_utrata.utraty_czynne(k.conn)):
        if p.stan is None or not okres.od <= p.termin.dzien <= okres.do:
            continue
        wynik.append(
            Zobowiazanie(
                klucz="pit.inwestycja_utrata",
                nazwa="Podatek po utracie zwolnienia",
                kwota=p.do_zaplaty,
                termin=p.termin,
                encja="inwestycja_utrata",
                encja_id=str(p.utrata.id),
                zostalo=p.stan.pozostalo,
                zalatwiono=p.stan.zalatwiono,
            )
        )
    return tuple(wynik)


def dostepnosc_inwestycji(k: Kontekst, dzien: date) -> Dostepnosc:
    opodatkowanie = k.firma.na_dzien(dzien).opodatkowanie
    match opodatkowanie:
        case Opodatkowanie.SKALA | Opodatkowanie.LINIOWY | Opodatkowanie.U_WSPOLNIKOW:
            return Dostepnosc(Stan.LICZY, None)
        case Opodatkowanie.RYCZALT:
            return Dostepnosc(
                Stan.NIE_DOTYCZY,
                OpisOdmowy(
                    kod="pit.zwolnienie_nie_na_ryczalcie",
                    komunikat="Zwolnienie dotyczy dochodu, a na ryczałcie nie ma dochodu.",
                    co_dalej="Zapytaj doradcę o formę opodatkowania.",
                    pole=None,
                    przepisy=(),
                ),
            )
        case Opodatkowanie.CIT | Opodatkowanie.CIT_ESTONSKI:
            return Dostepnosc(Stan.NIE_DOTYCZY, Odmowa(*ULGA_NIE_DLA_SPOLKI).opis())
        case _:
            assert_never(opodatkowanie)


def _przygotuj(k: Kontekst, z: ZapiszUtrate) -> tuple[baza.Inwestycja, int | None]:
    inwestycja = _wymagaj_inwestycji(k, z.inwestycja_id)
    if z.dzien_utraty < inwestycja.dzien_wydania:
        raise Odmowa(
            "pit.inwestycja_utrata_przed_wydaniem",
            "Utrata nie może być wcześniejsza niż decyzja.",
            "Popraw dzień.",
            pole="dzien_utraty",
        )
    if z.podatek_niezaplacony < 0:
        raise Odmowa(
            _KOD_KWOTY_UJEMNEJ,
            "Kwota nie może być ujemna.",
            "Wpisz kwotę bez znaku minus.",
            pole="podatek_niezaplacony",
        )
    if z.wspolnik_id is None and k.firma.na_dzien(z.dzien_utraty).opodatkowanie is Opodatkowanie.U_WSPOLNIKOW:
        raise Odmowa(*ULGA_WYMAGA_WSPOLNIKA, pole="wspolnik_id")
    return inwestycja, usluga_osoby.osoba_wspolnika(k, z.wspolnik_id)


def _wymagaj_inwestycji(k: Kontekst, inwestycja_id: int) -> baza.Inwestycja:
    for inwestycja in baza.czynne_inwestycje(k.conn):
        if inwestycja.id == inwestycja_id:
            return inwestycja
    raise Odmowa(
        "pit.inwestycja_brak",
        "Nie ma takiej czynnej inwestycji.",
        "Wybierz inwestycję z listy albo dodaj ją ponownie.",
        pole="inwestycja_id",
    )


def _wymagaj_utraty(k: Kontekst, utrata_id: int, pole: str) -> baza_utrata.Utrata:
    utrata = baza_utrata.utrata_czynna(k.conn, utrata_id)
    if utrata is None:
        raise Odmowa(
            "pit.inwestycja_utrata_brak",
            "Tej utraty nie ma albo już ją cofnięto.",
            "Wybierz utratę z listy.",
            pole=pole,
        )
    return utrata


def _dane(
    k: Kontekst,
    inwestycja: baza.Inwestycja,
    dzien: date,
    osoba_id: int | None,
    wplaty_kwartalne: bool,
    jedna_decyzja_albo_osobne_ksiegi: bool,
    podatek_niezaplacony: Decimal,
) -> tuple[DaneUtratyInwestycji, Cechy]:
    licznik, mianownik, cechy = _udzial_i_cechy(k, osoba_id, dzien)
    dane = DaneUtratyInwestycji(
        podstawa=inwestycja.podstawa,
        dzien_utraty=dzien,
        wplaty_kwartalne=wplaty_kwartalne,
        jedna_decyzja_albo_osobne_ksiegi=jedna_decyzja_albo_osobne_ksiegi,
        podatek_niezaplacony=podatek_niezaplacony,
        max_pomoc=inwestycja.max_pomoc,
        udzial_licznik=licznik,
        udzial_mianownik=mianownik,
    )
    return dane, cechy


def _udzial_i_cechy(k: Kontekst, osoba_id: int | None, dzien: date) -> tuple[int, int, Cechy]:
    # Jednoosobowa firma ma cały przychód, a wspólnik ma udział i cechy z okna obejmującego dzień utraty.
    if osoba_id is None:
        return 1, 1, k.firma.na_dzien(dzien)
    for okno in usluga_osoby.okna_osoby(k, osoba_id, dzien.year):
        if okno.od <= dzien and (okno.do is None or dzien <= okno.do):
            return okno.licznik, okno.mianownik, k.firma.cechy_wspolnika(okno.id, dzien)
    raise Odmowa(
        "pit.utrata_wspolnik_poza_oknem",
        "Ten wspólnik nie był wspólnikiem w dniu utraty.",
        "Wybierz wspólnika z okresu, w którym utracono zwolnienie.",
        pole="wspolnik_id",
    )


def _rozlicz(k: Kontekst, dane: DaneUtratyInwestycji, cechy: Cechy) -> tuple[Decimal, Termin]:
    # Stan na 31 grudnia roku utraty, bo od niego zależy, które przepisy o zaliczkach i zeznaniu obowiązują.
    obliczenie = policz(
        WYBOR_UTRATY,
        dane,
        cechy=cechy,
        na_dzien=date(dane.dzien_utraty.year, 12, 31),
        przepisy=k.przepisy,
    )
    termin = obliczenie.termin(KLUCZ_TERMINU)
    if termin is None:
        raise ValueError("Reguła utraty bez terminu to błąd programu.")
    return obliczenie.kwota("do_zaplaty").wartosc, termin


def _rozlicz_zapisana(k: Kontekst, u: baza_utrata.Utrata) -> tuple[Decimal, Termin]:
    inwestycja = baza.wczytaj_inwestycje(k.conn, u.inwestycja_id)
    if inwestycja is None:
        raise ValueError(f"Utrata {u.id} wskazuje inwestycję, której nie ma.")
    dane, cechy = _dane(
        k,
        inwestycja,
        u.dzien_utraty,
        u.osoba_id,
        u.wplaty_kwartalne,
        u.jedna_decyzja_albo_osobne_ksiegi,
        u.podatek_niezaplacony,
    )
    return _rozlicz(k, dane, cechy)


def _pozycje(k: Kontekst, utraty: tuple[baza_utrata.Utrata, ...]) -> tuple[_Pozycja, ...]:
    # Wpłaty dzielą się osobno dla każdego roku i osoby, bo tak wpłaca się podatek po utracie.
    grupy: dict[tuple[int, int | None], list[tuple[baza_utrata.Utrata, Decimal, Termin]]] = {}
    for u in utraty:
        do_zaplaty, termin = _rozlicz_zapisana(k, u)
        grupy.setdefault((u.dzien_utraty.year, u.osoba_id), []).append((u, do_zaplaty, termin))
    wynik: list[_Pozycja] = []
    for (rok, osoba_id), grupa in grupy.items():
        bez_grudnia = sorted(
            (p for p in grupa if p[0].dzien_utraty.month != 12),
            key=lambda p: p[2].dzien,
        )
        stany = _podziel(k, rok, osoba_id, bez_grudnia)
        wynik.extend(
            _Pozycja(u, kwota, termin, stan)
            for (u, kwota, termin), stan in zip(bez_grudnia, stany, strict=True)
        )
        wynik.extend(
            _Pozycja(u, kwota, termin, None) for u, kwota, termin in grupa if u.dzien_utraty.month == 12
        )
    return tuple(wynik)


def _podziel(
    k: Kontekst,
    rok: int,
    osoba_id: int | None,
    pozycje: list[tuple[baza_utrata.Utrata, Decimal, Termin]],
) -> tuple[StanWplat, ...]:
    if not pozycje:
        return ()
    wplaty = tuple(
        WplataNaDlug(dzien=w.data, kwota=w.kwota)
        for w in usluga_zapisy.wplaty(k, RodzajWplaty.PIT_UTRATA, rok, osoba_id=osoba_id)
    )
    dlugi = tuple(DlugWplat(kwota=kwota, termin=termin.dzien) for _, kwota, termin in pozycje)
    return podziel_wplaty(k, dlugi, wplaty, na=k.zegar.dzis())


def _zdanie(dzien_utraty: date, do_zaplaty: Decimal, termin: date) -> str:
    if dzien_utraty.month == 12:
        return (
            f"Podatek za grudzień płaci się w zeznaniu za {dzien_utraty.year}, do {_data(termin)}. "
            "Zaliczki od miesiąca utraty policz ponownie."
        )
    return (
        f"Podatek po utracie do zapłaty {kwota_tekst(do_zaplaty)} zł do {_data(termin)}. "
        "Zaliczki od miesiąca utraty policz ponownie."
    )


def _data(dzien: date) -> str:
    return f"{dzien.day}.{dzien.month:02d}.{dzien.year}"
