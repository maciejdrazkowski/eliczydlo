"""Baza faktur i komunikatów KSeF: szkice, zatwierdzenie, dopinanie, wysyłki, pozycje i historia.

Dane są fikcyjne. Każdy punkt „Testy bazy” z planu N05-1-5 ma osobny test, a wartości są z opisu kroku.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.faktury import baza
from eliczydlo.moduly.faktury import usluga_komunikaty as usluga
from eliczydlo.moduly.faktury.baza import RodzajKomunikatu
from eliczydlo.moduly.faktury.dane import StanKsef
from eliczydlo.moduly.faktury.usluga_komunikaty import (
    CofnijKomunikat,
    DodajKomunikat,
    ZakonczKomunikat,
)
from eliczydlo.silnik.baza.odczyt import sql_czynne
from eliczydlo.silnik.odmowa import Odmowa
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

CHWILA = "2026-12-31T21:30:00.000Z"

# Pola potrzebne każdemu szkicowi: NOT NULL bez wartości domyślnej i zerowe flagi.
_PODSTAWA: dict[str, int | str | None] = {
    "sprzedawca_nip": "1234563218",
    "nabywca_rodzaj_id": "nip",
    "nabywca_kraj": "PL",
    "waluta": "PLN",
    "tryb_vat": "vat",
    "usluga_budowlana": 0,
    "usluga_okresowa": 0,
    "faktura_do_paragonu": 0,
    "posrednik": 0,
    "potwierdzenie_wywozu": 0,
    "potwierdzono_9a": 0,
    "sumy_z_pozycji": 0,
    "utworzono": CHWILA,
}


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza_testowa(tmp_path / "faktury.sqlite")
    yield polaczenie
    polaczenie.close()


def _wstaw(conn: sqlite3.Connection, tabela: str, pola: dict[str, int | str | None]) -> int:
    kolumny = ", ".join(pola)
    znaki = ", ".join("?" for _ in pola)
    kursor = conn.execute(f"INSERT INTO {tabela} ({kolumny}) VALUES ({znaki})", tuple(pola.values()))
    return int(kursor.lastrowid or 0)


def _szkic(conn: sqlite3.Connection, **pola: int | str | None) -> int:
    return _wstaw(conn, "faktura_sprzedazy", {"seria": "FV", "rodzaj": "VAT", **_PODSTAWA, **pola})


def _pozycja(conn: sqlite3.Connection, faktura_id: int) -> None:
    # Zatwierdzenie bez pozycji odpada (trigger `baza.zapis_pusty`), więc zapis roboczy dostaje pozycję przed zatwierdzeniem.
    _wstaw(
        conn,
        "faktura_sprzedazy_pozycja",
        {"faktura_id": faktura_id, "czesc": "pozycja", "lp": 1, "stawka": "23", "zalacznik_15": 0, "utworzono": CHWILA},
    )


def _zatwierdz(
    conn: sqlite3.Connection,
    faktura_id: int,
    *,
    numer: str | None = "FV/1/2026",
    nr: int = 1,
    sposob: str | None = "KSEF",
) -> None:
    _pozycja(conn, faktura_id)
    conn.execute(
        "UPDATE faktura_sprzedazy SET rok = 2026, nr_w_roku = ?, numer = ?, data_wystawienia = '2026-03-01', "
        "sposob = ?, wylaczenie = 'BRAK', dokument_kasowy = 'NIE', zatwierdzono = ? WHERE id = ?",
        (nr, numer, sposob, CHWILA, faktura_id),
    )


def test_szkic_bez_numeru_sposobu_i_wylaczenia_przechodzi(conn: sqlite3.Connection) -> None:
    faktura_id = _szkic(conn)

    wiersz = baza.faktura(conn, faktura_id)

    assert wiersz is not None
    assert wiersz.numer is None
    assert wiersz.sposob is None
    assert wiersz.wylaczenie is None
    assert wiersz.zatwierdzono is None


@pytest.mark.parametrize(
    ("seria", "rodzaj", "korekta"),
    [
        ("FV", "VAT", False),
        ("ZAL", "ZAL", False),
        ("ROZ", "ROZ", False),
        ("FK", "KOR", True),
        ("FK", "KOR_ZAL", True),
        ("FK", "KOR_ROZ", True),
    ],
)
def test_szkic_kazdego_z_szesciu_rodzajow_przechodzi(
    conn: sqlite3.Connection, seria: str, rodzaj: str, korekta: bool
) -> None:
    pola: dict[str, int | str | None] = {"seria": seria, "rodzaj": rodzaj}
    if korekta:
        pola.update(koryguje_id=_szkic(conn), powod_korekty="Błędna cena", typ_korekty=1)

    faktura_id = _szkic(conn, **pola)

    wiersz = baza.faktura(conn, faktura_id)
    assert wiersz is not None
    assert wiersz.rodzaj == rodzaj


@pytest.mark.parametrize(("numer", "sposob"), [(None, "KSEF"), ("FV/1/2026", None)])
def test_zatwierdzenie_bez_numeru_albo_bez_sposobu_odpada(
    conn: sqlite3.Connection, numer: str | None, sposob: str | None
) -> None:
    faktura_id = _szkic(conn)

    with pytest.raises(sqlite3.IntegrityError):
        _zatwierdz(conn, faktura_id, numer=numer, sposob=sposob)


def test_dwa_szkice_tej_samej_serii_przechodza(conn: sqlite3.Connection) -> None:
    pierwsza = _szkic(conn, seria="FV")
    druga = _szkic(conn, seria="FV")

    assert pierwsza != druga


def test_druga_para_seria_rok_numer_odpada(conn: sqlite3.Connection) -> None:
    pierwsza = _szkic(conn)
    druga = _szkic(conn)
    _zatwierdz(conn, pierwsza, numer="FV/1/2026", nr=1)

    with pytest.raises(sqlite3.IntegrityError):
        _zatwierdz(conn, druga, numer="FV/1-bis/2026", nr=1)


def test_zmiana_kwoty_po_zatwierdzeniu_odpada(conn: sqlite3.Connection) -> None:
    faktura_id = _szkic(conn, netto_gr=81301, vat_gr=18699, brutto_gr=100000)
    _zatwierdz(conn, faktura_id)

    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE faktura_sprzedazy SET brutto_gr = 90000 WHERE id = ?", (faktura_id,))


def test_nr_ksef_i_gtu_z_null_na_wartosc_przechodza_a_na_inna_nie(conn: sqlite3.Connection) -> None:
    faktura_id = _szkic(conn)
    _zatwierdz(conn, faktura_id)

    conn.execute("UPDATE faktura_sprzedazy SET nr_ksef = 'KSEF-1', gtu = 'GTU_01' WHERE id = ?", (faktura_id,))

    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE faktura_sprzedazy SET nr_ksef = 'KSEF-2' WHERE id = ?", (faktura_id,))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE faktura_sprzedazy SET gtu = 'GTU_02' WHERE id = ?", (faktura_id,))


def test_numer_ksef_przy_poza_ksef_odpada(conn: sqlite3.Connection) -> None:
    faktura_id = _szkic(conn)
    _zatwierdz(conn, faktura_id, sposob="POZA_KSEF")

    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE faktura_sprzedazy SET nr_ksef = 'KSEF-9' WHERE id = ?", (faktura_id,))


def test_druga_otwarta_wysylka_tej_samej_faktury_odpada(conn: sqlite3.Connection) -> None:
    faktura_id = _szkic(conn)
    wysylka = {"kanal": "KSEF", "srodowisko": "test", "rozpoczeto": CHWILA, "utworzono": CHWILA,
               "faktura_sprzedazy_id": faktura_id}
    pierwsza = _wstaw(conn, "wysylka", {"id_polecenia": "a" * 32, **wysylka})

    with pytest.raises(sqlite3.IntegrityError):
        _wstaw(conn, "wysylka", {"id_polecenia": "b" * 32, **wysylka})

    conn.execute("UPDATE wysylka SET zakonczono = ? WHERE id = ?", (CHWILA, pierwsza))
    _wstaw(conn, "wysylka", {"id_polecenia": "c" * 32, **wysylka})


def test_dwa_wiersze_suma_tej_samej_stawki_odpadaja(conn: sqlite3.Connection) -> None:
    faktura_id = _szkic(conn)

    def suma(lp: int, stawka: str) -> int:
        return _wstaw(
            conn,
            "faktura_sprzedazy_pozycja",
            {"faktura_id": faktura_id, "czesc": "suma", "lp": lp, "stawka": stawka,
             "zalacznik_15": 0, "utworzono": CHWILA},
        )

    suma(1, "23")
    suma(2, "8")
    with pytest.raises(sqlite3.IntegrityError):
        suma(3, "23")


def test_zakup_poza_ksef_dostaje_numer_pozniej_a_zakup_ksef_bez_numeru_odpada(conn: sqlite3.Connection) -> None:
    zakup = _wstaw(
        conn,
        "faktura_zakupu",
        {"zrodlo": "poza_ksef", "numer": "ZAK/1/2026", "sprzedawca_kraj": "PL", "data_wystawienia": "2026-03-01",
         "waluta": "PLN", "srodek_trwaly_bez_rejestru": 0, "utworzono": CHWILA},
    )
    conn.execute("UPDATE faktura_zakupu SET nr_ksef = 'KSEF-Z-1' WHERE id = ?", (zakup,))

    with pytest.raises(sqlite3.IntegrityError):
        _wstaw(
            conn,
            "faktura_zakupu",
            {"zrodlo": "ksef", "numer": "ZAK/2/2026", "sprzedawca_kraj": "PL", "data_wystawienia": "2026-03-01",
             "waluta": "PLN", "srodek_trwaly_bez_rejestru": 0, "utworzono": CHWILA},
        )


def test_faktura_100000_i_korekta_minus_20000_daje_80000_w_sql_czynne(conn: sqlite3.Connection) -> None:
    faktura_id = _szkic(conn, netto_gr=81301, vat_gr=18699, brutto_gr=100000)
    _zatwierdz(conn, faktura_id, numer="FV/1/2026", nr=1)
    korekta = _szkic(
        conn,
        seria="FK",
        rodzaj="KOR",
        koryguje_id=faktura_id,
        powod_korekty="Obniżka ceny",
        typ_korekty=1,
        netto_gr=-16260,
        vat_gr=-3740,
        brutto_gr=-20000,
    )
    _pozycja(conn, korekta)
    conn.execute(
        "UPDATE faktura_sprzedazy SET rok = 2026, nr_w_roku = 1, numer = 'FK/1/2026', data_wystawienia = '2026-03-02', "
        "sposob = 'KSEF', wylaczenie = 'BRAK', dokument_kasowy = 'NIE', zatwierdzono = ? WHERE id = ?",
        (CHWILA, korekta),
    )

    wiersz = baza.faktura(conn, faktura_id)
    assert wiersz is not None
    assert wiersz.brutto_gr == Decimal("1000.00")
    suma = conn.execute(f"SELECT SUM(brutto_gr) FROM {sql_czynne('faktura_sprzedazy')}").fetchone()[0]
    assert suma == 80000


def test_ostatni_dzien_jest_prawda_tylko_w_dniu_zakonczenia(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    usluga.dodaj(k, DodajKomunikat(RodzajKomunikatu.AWARIA, date(2026, 3, 1), date(2026, 3, 5), "BIP"))

    assert usluga.stan_ksef(k, date(2026, 3, 5)) is StanKsef.AWARIA
    assert usluga.ostatni_dzien(k, date(2026, 3, 4)) is False
    assert usluga.ostatni_dzien(k, date(2026, 3, 5)) is True
    assert usluga.ostatni_dzien(k, date(2026, 3, 6)) is False


def test_komunikat_z_przyszlosci_odpada(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)

    with pytest.raises(Odmowa) as wyjatek:
        usluga.dodaj(k, DodajKomunikat(RodzajKomunikatu.AWARIA, date(2026, 12, 20), date(2027, 1, 2), "BIP"))

    assert wyjatek.value.kod == "faktury.komunikat_z_przyszlosci"
    assert wyjatek.value.pole == "zakonczono"


def test_koniec_przed_poczatkiem_odpada(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)

    with pytest.raises(Odmowa) as wyjatek:
        usluga.dodaj(k, DodajKomunikat(RodzajKomunikatu.AWARIA, date(2026, 3, 10), date(2026, 3, 9), "BIP"))

    assert wyjatek.value.kod == "faktury.koniec_przed_poczatkiem"


def test_zakonczenie_brakujacego_komunikatu_odpada(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)

    with pytest.raises(Odmowa) as wyjatek:
        usluga.zakoncz(k, ZakonczKomunikat(999, date(2026, 3, 5)))

    assert wyjatek.value.kod == "faktury.komunikat_brak"


def test_koniec_komunikatu_wpisuje_sie_raz(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    wynik = usluga.dodaj(k, DodajKomunikat(RodzajKomunikatu.AWARIA, date(2026, 3, 1), None, "BIP"))
    usluga.zakoncz(k, ZakonczKomunikat(wynik.id, date(2026, 3, 5)))

    with pytest.raises(Odmowa) as wyjatek:
        usluga.zakoncz(k, ZakonczKomunikat(wynik.id, date(2026, 3, 6)))

    assert wyjatek.value.kod == "baza.zapis_niezmienny"


def test_cofniecie_komunikatu_oddaje_stan_dzialania(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    wynik = usluga.dodaj(k, DodajKomunikat(RodzajKomunikatu.AWARIA, date(2026, 3, 1), None, "BIP"))
    assert usluga.stan_ksef(k, date(2026, 3, 2)) is StanKsef.AWARIA

    usluga.cofnij(k, CofnijKomunikat(wynik.id, "Pomyłka w dacie"))

    assert usluga.stan_ksef(k, date(2026, 3, 2)) is StanKsef.DZIALA
    assert usluga.pokaz(k, usluga.PokazKomunikaty()).wiersze == ()


def test_dwa_czynne_komunikaty_tego_samego_rodzaju_i_dnia_odpadaja(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    usluga.dodaj(k, DodajKomunikat(RodzajKomunikatu.AWARIA, date(2026, 3, 1), None, "BIP"))

    with pytest.raises(Odmowa) as wyjatek:
        usluga.dodaj(k, DodajKomunikat(RodzajKomunikatu.AWARIA, date(2026, 3, 1), None, "BIP"))

    assert wyjatek.value.kod == "baza.jest_czynny"


def test_awaria_calkowita_przebija_awarie(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    usluga.dodaj(k, DodajKomunikat(RodzajKomunikatu.AWARIA, date(2026, 3, 1), date(2026, 3, 10), "BIP"))
    usluga.dodaj(k, DodajKomunikat(RodzajKomunikatu.AWARIA_CALKOWITA, date(2026, 3, 2), date(2026, 3, 3), "TV"))

    assert usluga.stan_ksef(k, date(2026, 3, 2)) is StanKsef.AWARIA_CALKOWITA
    assert usluga.stan_ksef(k, date(2026, 3, 5)) is StanKsef.AWARIA


_HISTORYCZNA = (
    "{polecenie} INTO faktura_historyczna (numer, rok, data_wystawienia, sprzedawca_nip, nabywca_nip, "
    "nabywca_identyfikator, nabywca_nazwa, waluta, netto_gr, vat_gr, brutto_gr, sha256, utworzono) "
    "VALUES (?, 2026, '2026-03-01', '1111111111', ?, ?, ?, 'PLN', 10000, 2300, 12300, ?, ?)"
)


def _historyczna(
    conn: sqlite3.Connection,
    polecenie: str,
    *,
    numer: str,
    nip: str | None,
    identyfikator: str | None,
    nazwa: str,
    sha256: str,
) -> None:
    conn.execute(
        _HISTORYCZNA.format(polecenie=polecenie),
        (numer, nip, identyfikator, nazwa, sha256, CHWILA),
    )


@pytest.mark.parametrize(
    ("nip", "identyfikator"),
    [("2222222222", None), (None, "ID-99")],
    ids=["nabywca_z_nip", "nabywca_bez_nip"],
)
def test_podmiana_tego_samego_klucza_nabywcy_odpada_takze_przy_insert_or_replace(
    conn: sqlite3.Connection, nip: str | None, identyfikator: str | None
) -> None:
    _historyczna(conn, "INSERT", numer="F/1", nip=nip, identyfikator=identyfikator, nazwa="Firma A", sha256="a1")

    with pytest.raises(sqlite3.IntegrityError):
        _historyczna(conn, "INSERT", numer="F/1", nip=nip, identyfikator=identyfikator, nazwa="Firma A", sha256="a2")
    with pytest.raises(sqlite3.IntegrityError):
        _historyczna(
            conn, "INSERT OR REPLACE", numer="F/1", nip=nip, identyfikator=identyfikator, nazwa="Firma A", sha256="a3"
        )

    wiersze = conn.execute("SELECT sha256 FROM faktura_historyczna WHERE numer = 'F/1'").fetchall()
    assert wiersze == [("a1",)]


def test_nabywca_bez_nip_i_identyfikatora_odpada_a_z_identyfikatorem_ma_klucz(conn: sqlite3.Connection) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        _historyczna(conn, "INSERT", numer="F/2", nip=None, identyfikator=None, nazwa="Nikt", sha256="b1")

    _historyczna(conn, "INSERT", numer="F/3", nip=None, identyfikator="ID-99", nazwa="Odbiorca B", sha256="c1")

    klucz = conn.execute("SELECT klucz_nabywcy FROM faktura_historyczna WHERE numer = 'F/3'").fetchone()
    assert klucz == ("ID-99|Odbiorca B",)
