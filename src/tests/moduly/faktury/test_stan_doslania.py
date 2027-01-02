"""Stan faktury i termin dosłania: po jednej fakturze na każdy z dziewięciu stanów i przypadki z planu N05-1-20.

Dane są fikcyjne. Daty i stany są wpisane z opisu kroku, nie wyliczone przez kod.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.moduly.faktury import usluga_komunikaty
from eliczydlo.moduly.faktury.baza import RodzajKomunikatu
from eliczydlo.moduly.faktury.usluga_komunikaty import CofnijKomunikat, DodajKomunikat, ZakonczKomunikat
from eliczydlo.moduly.faktury.usluga_stan import StanFaktury, daty, stan_doslania
from eliczydlo.silnik.kontekst import Kontekst
from tests.moduly.faktury import fabryka_faktur as fab

WYSTAWIONA = date(2026, 2, 6)
TERMIN_OFFLINE24 = date(2026, 2, 9)


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = fab.nowa_baza(tmp_path)
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def k(conn: sqlite3.Connection) -> Kontekst:
    return fab.kontekst(conn)


def test_szkic_ma_stan_szkic_bez_terminu(conn: sqlite3.Connection, k: Kontekst) -> None:
    faktura_id = fab.szkic(conn)

    wynik = stan_doslania(k, faktura_id, WYSTAWIONA)

    assert (wynik.stan, wynik.termin, wynik.po_terminie_dni) == (StanFaktury.SZKIC, None, None)


def test_poza_ksef_ma_stan_poza_ksef(conn: sqlite3.Connection, k: Kontekst) -> None:
    faktura_id = fab.faktura(conn, numer="FV/1/2026", data_wystawienia=WYSTAWIONA, sposob="POZA_KSEF")

    assert stan_doslania(k, faktura_id, WYSTAWIONA).stan is StanFaktury.POZA_KSEF


def test_awaria_calkowita_ma_stan_poza_ksef(conn: sqlite3.Connection, k: Kontekst) -> None:
    faktura_id = fab.faktura(conn, numer="FV/2/2026", data_wystawienia=WYSTAWIONA, sposob="AWARIA_CALKOWITA")

    assert stan_doslania(k, faktura_id, WYSTAWIONA).stan is StanFaktury.POZA_KSEF


def test_ksef_bez_proby_ma_stan_do_wyslania(conn: sqlite3.Connection, k: Kontekst) -> None:
    faktura_id = fab.faktura(conn, numer="FV/3/2026", data_wystawienia=WYSTAWIONA, sposob="KSEF")

    assert stan_doslania(k, faktura_id, WYSTAWIONA).stan is StanFaktury.DO_WYSLANIA


def test_offline24_bez_wysylki_ma_termin_i_stan_do_doslania(conn: sqlite3.Connection, k: Kontekst) -> None:
    faktura_id = fab.faktura(conn, numer="FV/4/2026", data_wystawienia=WYSTAWIONA, sposob="OFFLINE24")

    wynik = stan_doslania(k, faktura_id, WYSTAWIONA)

    assert (wynik.stan, wynik.termin, wynik.po_terminie_dni) == (StanFaktury.DO_DOSLANIA, TERMIN_OFFLINE24, 0)


def test_termin_dzis_daje_zero_dni_po_terminie_a_wczoraj_jeden(conn: sqlite3.Connection, k: Kontekst) -> None:
    faktura_id = fab.faktura(conn, numer="FV/5/2026", data_wystawienia=WYSTAWIONA, sposob="OFFLINE24")

    dzis = stan_doslania(k, faktura_id, date(2026, 2, 9))
    po_terminie = stan_doslania(k, faktura_id, date(2026, 2, 10))

    assert (dzis.po_terminie_dni, po_terminie.po_terminie_dni) == (0, 1)


def test_otwarta_proba_z_numerem_ma_stan_w_toku(conn: sqlite3.Connection, k: Kontekst) -> None:
    faktura_id = fab.faktura(conn, numer="FV/6/2026", data_wystawienia=WYSTAWIONA, sposob="KSEF")
    fab.proba(conn, faktura_id, nr=1, numer_referencyjny="REF-6")

    assert stan_doslania(k, faktura_id, WYSTAWIONA).stan is StanFaktury.W_TOKU


def test_otwarta_proba_bez_numeru_ma_stan_nierozstrzygniety(conn: sqlite3.Connection, k: Kontekst) -> None:
    faktura_id = fab.faktura(conn, numer="FV/7/2026", data_wystawienia=WYSTAWIONA, sposob="KSEF")
    fab.proba(conn, faktura_id, nr=1)

    assert stan_doslania(k, faktura_id, WYSTAWIONA).stan is StanFaktury.NIEROZSTRZYGNIETA


def test_przyjeta_faktura_z_numerem_ksef_ma_stan_przyjeta(conn: sqlite3.Connection, k: Kontekst) -> None:
    faktura_id = fab.faktura(
        conn,
        numer="FV/8/2026",
        data_wystawienia=WYSTAWIONA,
        sposob="KSEF",
        nr_ksef="KSEF-8",
        nr_ksef_nadano="2026-02-06T10:00:00.000Z",
    )

    assert stan_doslania(k, faktura_id, WYSTAWIONA).stan is StanFaktury.PRZYJETA


def test_odrzucona_proba_ma_stan_odrzucona(conn: sqlite3.Connection, k: Kontekst) -> None:
    faktura_id = fab.faktura(conn, numer="FV/9/2026", data_wystawienia=WYSTAWIONA, sposob="KSEF")
    fab.proba(conn, faktura_id, nr=1, wynik="odrzucone", wyslano="2026-02-06T09:00:00.000Z")

    assert stan_doslania(k, faktura_id, WYSTAWIONA).stan is StanFaktury.ODRZUCONA


def test_komunikat_w_srodkach_przekazu_w_terminie_daje_bez_dosylki(conn: sqlite3.Connection, k: Kontekst) -> None:
    # Komunikat w środkach przekazu 9.02.2026 przyszedł w dniu terminu, więc dosyłki nie ma.
    fab.komunikat(conn, "AWARIA_CALKOWITA", date(2026, 2, 9))
    faktura_id = fab.faktura(conn, numer="FV/10/2026", data_wystawienia=WYSTAWIONA, sposob="OFFLINE24")

    wynik = stan_doslania(k, faktura_id, date(2026, 2, 9))

    assert (wynik.stan, wynik.termin, wynik.po_terminie_dni) == (StanFaktury.BEZ_DOSYLKI, None, None)


def test_niedostepnosc_bez_konca_przyczyny_daje_stan_do_doslania_bez_terminu(
    conn: sqlite3.Connection, k: Kontekst
) -> None:
    # Niedostępność jeszcze trwa, więc termin się nie liczy i odmowa reguły nie wychodzi do użytkownika.
    komunikat_id = fab.komunikat(conn, "NIEDOSTEPNOSC", date(2026, 2, 5))
    faktura_id = fab.faktura(
        conn,
        numer="FV/11/2026",
        data_wystawienia=WYSTAWIONA,
        sposob="NIEDOSTEPNOSC",
        komunikat_id=komunikat_id,
    )

    wynik = stan_doslania(k, faktura_id, WYSTAWIONA)

    assert (wynik.stan, wynik.termin, wynik.po_terminie_dni) == (StanFaktury.DO_DOSLANIA, None, None)


def test_daty_offline24_bez_awarii_podaje_numer_jako_otrzymanie(conn: sqlite3.Connection, k: Kontekst) -> None:
    # Bez awarii po wystawieniu data wystawienia to dzień na fakturze, a pusty `nabywca_ust4` liczy się jak fałsz.
    faktura_id = fab.faktura(
        conn,
        numer="FV/12/2026",
        data_wystawienia=WYSTAWIONA,
        sposob="OFFLINE24",
        nabywca_ust4=None,
    )

    wynik = daty(k, faktura_id)

    assert wynik.ustalenie("data_wystawienia").wartosc == WYSTAWIONA


def test_cofniety_komunikat_z_blednym_koncem_nie_wyznacza_terminu(conn: sqlite3.Connection, k: Kontekst) -> None:
    # Pierwszy wpis kończy się 15.03 przez pomyłkę, więc go cofnięto i dopisano czynny z końcem 5.03.
    bledny = fab.komunikat(conn, "AWARIA", date(2026, 3, 2), date(2026, 3, 15))
    usluga_komunikaty.cofnij(k, CofnijKomunikat(bledny, "Pomyłka w dacie"))
    usluga_komunikaty.dodaj(k, DodajKomunikat(RodzajKomunikatu.AWARIA, date(2026, 3, 2), date(2026, 3, 5), "BIP"))
    faktura_id = fab.faktura(
        conn,
        numer="FV/13/2026",
        data_wystawienia=date(2026, 3, 3),
        sposob="AWARIA",
        komunikat_id=bledny,
    )

    wynik = stan_doslania(k, faktura_id, date(2026, 3, 20))

    # Siedem dni roboczych od 5.03.2026 to 16.03.2026, a 20.03 jest czwartym dniem po terminie.
    assert (wynik.stan, wynik.termin, wynik.po_terminie_dni) == (StanFaktury.DO_DOSLANIA, date(2026, 3, 16), 4)


def test_cofniety_komunikat_bez_konca_czeka_na_koniec_czynnego_zastepcy(conn: sqlite3.Connection, k: Kontekst) -> None:
    # Pierwszy wpis cofnięto, zanim dostał koniec. Termin nie jest znany, dopóki czynny zastępca też nie ma końca.
    bledny = fab.komunikat(conn, "AWARIA", date(2026, 3, 2))
    usluga_komunikaty.cofnij(k, CofnijKomunikat(bledny, "Pomyłka w dacie"))
    poprawny = usluga_komunikaty.dodaj(k, DodajKomunikat(RodzajKomunikatu.AWARIA, date(2026, 3, 2), None, "BIP"))
    faktura_id = fab.faktura(
        conn,
        numer="FV/14/2026",
        data_wystawienia=date(2026, 3, 3),
        sposob="AWARIA",
        komunikat_id=bledny,
    )

    trwa = stan_doslania(k, faktura_id, date(2026, 3, 20))
    usluga_komunikaty.zakoncz(k, ZakonczKomunikat(poprawny.id, date(2026, 3, 5)))
    zakonczony = stan_doslania(k, faktura_id, date(2026, 3, 20))

    assert (trwa.stan, trwa.termin, trwa.po_terminie_dni) == (StanFaktury.DO_DOSLANIA, None, None)
    assert (zakonczony.termin, zakonczony.po_terminie_dni) == (date(2026, 3, 16), 4)
