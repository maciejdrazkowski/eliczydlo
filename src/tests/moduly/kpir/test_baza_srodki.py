"""Baza środków trwałych KPiR (N03-2-1): enumy, kartoteka, ograniczenia i odczyt po fakturze.

Każde zdanie „Testy” z opisu kroku ma osobną funkcję, a wartości są z opisu. Dane fikcyjne.
"""

from __future__ import annotations

import sqlite3
import tomllib
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.kpir import baza_srodki, usluga_srodki_odczyt
from eliczydlo.moduly.kpir.dane_srodki import (
    KategoriaSamochodu,
    MetodaAmortyzacji,
    OpisSkladnika,
    PodzialSezonu,
    RodzajPodwyzszenia,
    RodzajStawki,
    RodzajWEwidencji,
    RodzajWnip,
    RytmOdpisow,
    SposobNabycia,
    SposobPowstania,
    SrodekTrwaly,
    Ulepszenie,
    WymiarOdpisu,
    ZmianaStawki,
)
from eliczydlo.silnik.baza import zapis
from eliczydlo.silnik.baza.chwila import chwila_utc
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.transakcja import transakcja
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

TERAZ = datetime(2027, 1, 2, 12, 0, tzinfo=UTC)
CHWILA = chwila_utc(TERAZ)


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza_testowa(tmp_path / "srodki.sqlite")
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def k(conn: sqlite3.Connection) -> Kontekst:
    return kontekst_testowy(conn)


def _srodek(**zmiany: object) -> SrodekTrwaly:
    """Drukarka 3D kupiona fakturą z 2026 r., liniowo, 3000 zł. Zmiany podmieniają pola."""
    wzor = SrodekTrwaly(
        id=0,
        nazwa="Drukarka 3D",
        numer_inwentarzowy=None,
        rodzaj=RodzajWEwidencji.SRODEK_TRWALY,
        rodzaj_wnip=None,
        sposob_powstania_firmy=None,
        symbol_kst=None,
        kod_wykazu=None,
        samochod_osobowy=None,
        kategoria_samochodu=None,
        oddawany_w_najem=None,
        wlasny_lub_uprawniony=True,
        kompletny=True,
        zrodlo_kapitalowe=None,
        sposob_nabycia=SposobNabycia.KUPNO,
        data_nabycia=date(2026, 11, 20),
        data_przyjecia=date(2026, 12, 1),
        data_wprowadzenia=date(2026, 12, 1),
        dokument="FV 12/2026",
        rodzaj_dokumentu="faktura",
        wartosc_poczatkowa=Decimal("3000.00"),
        metoda=MetodaAmortyzacji.LINIOWA,
        rodzaj_stawki=RodzajStawki.WYKAZ,
        stawka=Decimal("0.20"),
        wspolczynnik=Decimal("1"),
        rytm=RytmOdpisow.MIESIECZNY,
        sezon_od=None,
        sezon_do=None,
        podzial_sezonu=None,
        uzywany_ulepszony=None,
        odpisy_przed=Decimal("0"),
        odpisy_przed_do=None,
        odpisy_przed_bilansowe=None,
        czesc_sfinansowana=Decimal("0"),
        faktura_zakupu_id=None,
        z_dawnej_ewidencji=False,
        opis_skladnika=OpisSkladnika(
            opis=None,
            lokalizacja=None,
            miejsce_uzytkowania=None,
            osoba_odpowiedzialna=None,
            stan_techniczny=None,
            numer_rejestracyjny=None,
            numer_vin=None,
            emisja_co2=None,
            naped=None,
        ),
    )
    return replace(wzor, **zmiany)


def _odpis(
    conn: sqlite3.Connection,
    srodek_id: int,
    kwota_gr: int,
    *,
    koryguje_id: int | None = None,
    od: str = "2027-01-01",
    do: str = "2027-01-31",
) -> int:
    """Wpis odpisu bez pozycji, jak zapisuje go usługa odpisów. Storno ma `koryguje_id` i kwotę przeciwną."""
    kursor = conn.execute(
        "INSERT INTO odpis_amortyzacyjny (srodek_trwaly_id, wymiar, od, \"do\", kwota_gr, w_tym_nkup_gr, "
        "rodzaj_zapisu, koryguje_id, powod_korekty, utworzono) VALUES (?, 'podatkowy', ?, ?, ?, 0, ?, ?, ?, ?)",
        (
            srodek_id,
            od,
            do,
            kwota_gr,
            "storno" if koryguje_id is not None else "pierwotny",
            koryguje_id,
            None if koryguje_id is None else "Pomyłka w kwocie",
            CHWILA,
        ),
    )
    assert kursor.lastrowid is not None
    return kursor.lastrowid


def _faktura_zakupu(conn: sqlite3.Connection, numer: str) -> int:
    """Faktura zakupu jako wiersz roboczy. Środek wskazuje ją numerem, a zatwierdzenie dokumentu nie jest tu przedmiotem."""
    kursor = conn.execute(
        "INSERT INTO faktura_zakupu (zrodlo, numer, sprzedawca_kraj, data_wystawienia, waluta, netto_gr, vat_gr, "
        "brutto_gr, srodek_trwaly_bez_rejestru, utworzono) VALUES ('poza_ksef', ?, 'PL', '2027-01-15', 'PLN', "
        "10000, 2300, 12300, 0, ?)",
        (numer, CHWILA),
    )
    assert kursor.lastrowid is not None
    return kursor.lastrowid


def _srodek_po_roku(conn: sqlite3.Connection, srodek_id: int, roznica_gr: int) -> int:
    kursor = conn.execute(
        "INSERT INTO srodek_po_roku (srodek_trwaly_id, roznica_gr, termin_odsetek, utworzono) "
        "VALUES (?, ?, '2028-01-31', ?)",
        (srodek_id, roznica_gr, CHWILA),
    )
    assert kursor.lastrowid is not None
    return kursor.lastrowid


# Wartości wszystkich enumów z kartoteki. Każdy przypadek dopina pola, których wymaga CHECK.
PRZYPADKI_ENUMOW = [
    *[
        pytest.param(
            {
                "rodzaj": RodzajWEwidencji.WNIP,
                "rodzaj_wnip": wnip,
                "sposob_powstania_firmy": (
                    SposobPowstania.KUPNO if wnip is RodzajWnip.WARTOSC_FIRMY else None
                ),
            },
            id=f"rodzaj_wnip-{wnip}",
        )
        for wnip in RodzajWnip
    ],
    *[
        pytest.param(
            {
                "rodzaj": RodzajWEwidencji.WNIP,
                "rodzaj_wnip": RodzajWnip.WARTOSC_FIRMY,
                "sposob_powstania_firmy": sposob,
            },
            id=f"sposob_powstania-{sposob}",
        )
        for sposob in SposobPowstania
    ],
    pytest.param({}, id="rodzaj-srodek_trwaly"),
    *[pytest.param({"metoda": metoda}, id=f"metoda-{metoda}") for metoda in MetodaAmortyzacji],
    *[pytest.param({"rodzaj_stawki": rodzaj}, id=f"rodzaj_stawki-{rodzaj}") for rodzaj in RodzajStawki],
    *[pytest.param({"rytm": rytm}, id=f"rytm-{rytm}") for rytm in RytmOdpisow],
    *[
        pytest.param({"sezon_od": 3, "sezon_do": 8, "podzial_sezonu": podzial}, id=f"podzial-{podzial}")
        for podzial in PodzialSezonu
    ],
    *[
        pytest.param({"samochod_osobowy": True, "kategoria_samochodu": kategoria}, id=f"kategoria-{kategoria}")
        for kategoria in KategoriaSamochodu
    ],
    *[pytest.param({"sposob_nabycia": nabycie}, id=f"sposob_nabycia-{nabycie}") for nabycie in SposobNabycia],
]


@pytest.mark.parametrize("zmiany", PRZYPADKI_ENUMOW)
def test_kazda_wartosc_enuma_zapisuje_sie_i_wraca(conn: sqlite3.Connection, zmiany: dict[str, object]) -> None:
    srodek = _srodek(**zmiany)
    numer = baza_srodki.wstaw_srodek(conn, srodek, TERAZ)
    assert baza_srodki.wczytaj_srodek(conn, numer) == replace(srodek, id=numer)


@pytest.mark.parametrize(
    ("kolumna", "wartosc"),
    [("metoda", "degresywna"), ("rytm", "dzienny"), ("rodzaj_stawki", "rynkowa")],
)
def test_wartosc_spoza_enuma_odrzucona_przez_check(
    conn: sqlite3.Connection, kolumna: str, wartosc: str
) -> None:
    numer = baza_srodki.wstaw_srodek(conn, _srodek(), TERAZ)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(f"UPDATE srodek_trwaly SET {kolumna} = ? WHERE id = ?", (wartosc, numer))


def test_dwa_srodki_bez_numeru_przechodza(conn: sqlite3.Connection) -> None:
    baza_srodki.wstaw_srodek(conn, _srodek(numer_inwentarzowy=None), TERAZ)
    baza_srodki.wstaw_srodek(conn, _srodek(numer_inwentarzowy=None), TERAZ)
    assert len(baza_srodki.wczytaj_srodki(conn)) == 2


def test_dwa_srodki_z_tym_samym_numerem_odrzucone(conn: sqlite3.Connection) -> None:
    baza_srodki.wstaw_srodek(conn, _srodek(numer_inwentarzowy="INW-001"), TERAZ)
    with pytest.raises(sqlite3.IntegrityError):
        baza_srodki.wstaw_srodek(conn, _srodek(numer_inwentarzowy="INW-001"), TERAZ)


def test_odpisy_przed_bez_odpisy_przed_do_odrzucone(conn: sqlite3.Connection) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        baza_srodki.wstaw_srodek(
            conn, _srodek(odpisy_przed=Decimal("100.00"), odpisy_przed_do=None), TERAZ
        )


def test_wartosc_firmy_bez_sposobu_powstania_odrzucona(conn: sqlite3.Connection) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        baza_srodki.wstaw_srodek(
            conn,
            _srodek(rodzaj=RodzajWEwidencji.WNIP, rodzaj_wnip=RodzajWnip.WARTOSC_FIRMY, sposob_powstania_firmy=None),
            TERAZ,
        )


def test_storno_odpisu_daje_sume_zero(conn: sqlite3.Connection) -> None:
    srodek_id = baza_srodki.wstaw_srodek(conn, _srodek(), TERAZ)
    odpis_id = _odpis(conn, srodek_id, 25000)
    _odpis(conn, srodek_id, -25000, koryguje_id=odpis_id)
    suma = baza_srodki.suma_odpisow(conn, srodek_id, WymiarOdpisu.PODATKOWY, date(2027, 12, 31))
    assert suma == Decimal("0")


def test_none_w_odpisy_przed_bilansowe_wraca_jako_none(conn: sqlite3.Connection) -> None:
    numer = baza_srodki.wstaw_srodek(conn, _srodek(odpisy_przed_bilansowe=None), TERAZ)
    srodek = baza_srodki.wczytaj_srodek(conn, numer)
    assert srodek is not None
    assert srodek.odpisy_przed_bilansowe is None


def test_po_cofnieciu_srodek_po_roku_mozna_zapisac_nowy(conn: sqlite3.Connection) -> None:
    srodek_id = baza_srodki.wstaw_srodek(conn, _srodek(), TERAZ)
    pierwszy = _srodek_po_roku(conn, srodek_id, 150000)
    with pytest.raises(sqlite3.IntegrityError):
        _srodek_po_roku(conn, srodek_id, 160000)
    with transakcja(conn):
        zapis.cofnij(conn, "srodek_po_roku", pierwszy, powod="Pomyłka w terminie", teraz=TERAZ)
    assert _srodek_po_roku(conn, srodek_id, 160000) > pierwszy


def test_srodek_z_faktury_prawda_a_po_wycofaniu_falsz(conn: sqlite3.Connection, k: Kontekst) -> None:
    faktura_id = _faktura_zakupu(conn, "FZ 1/2027")
    srodek_id = baza_srodki.wstaw_srodek(conn, _srodek(faktura_zakupu_id=faktura_id), TERAZ)
    assert usluga_srodki_odczyt.srodek_z_faktury(k, faktura_id) is True
    conn.execute("UPDATE srodek_trwaly SET wycofano = ? WHERE id = ?", (CHWILA, srodek_id))
    assert usluga_srodki_odczyt.srodek_z_faktury(k, faktura_id) is False


def test_stawki_i_ulepszenia_wracaja_czynne(conn: sqlite3.Connection) -> None:
    srodek_id = baza_srodki.wstaw_srodek(conn, _srodek(), TERAZ)
    zmiana = ZmianaStawki(
        od=date(2027, 2, 1),
        stawka=Decimal("0.25"),
        wspolczynnik=Decimal("1.5"),
        podwyzszenie=RodzajPodwyzszenia.ZLE,
    )
    stawka_id = baza_srodki.wstaw_stawke(
        conn, srodek_id, zmiana, dzien_decyzji=date(2027, 1, 10), powod="Nowa stawka", teraz=TERAZ
    )
    assert baza_srodki.stawki(conn, srodek_id) == (zmiana,)
    with transakcja(conn):
        zapis.cofnij(conn, "srodek_trwaly_stawka", stawka_id, powod="Pomyłka", teraz=TERAZ)
    assert baza_srodki.stawki(conn, srodek_id) == ()

    ulepszenie = Ulepszenie(data=date(2027, 3, 1), kwota=Decimal("400.00"), w_tym_czesci=Decimal("100.00"))
    baza_srodki.wstaw_ulepszenie(conn, srodek_id, ulepszenie, opis="Pamięć RAM", teraz=TERAZ)
    assert baza_srodki.ulepszenia(conn, srodek_id) == (ulepszenie,)


def test_suma_odpisow_liczy_okresy_do_dnia(conn: sqlite3.Connection) -> None:
    srodek_id = baza_srodki.wstaw_srodek(conn, _srodek(), TERAZ)
    _odpis(conn, srodek_id, 10000, od="2027-01-01", do="2027-01-31")
    _odpis(conn, srodek_id, 10000, od="2027-02-01", do="2027-02-28")
    assert baza_srodki.suma_odpisow(conn, srodek_id, WymiarOdpisu.PODATKOWY, date(2027, 1, 31)) == Decimal("100.00")
    assert baza_srodki.suma_odpisow(conn, srodek_id, WymiarOdpisu.PODATKOWY, date(2027, 2, 28)) == Decimal("200.00")


def test_roznice_faktury_pomijaja_stornowane(conn: sqlite3.Connection) -> None:
    faktura_id = _faktura_zakupu(conn, "FZ 2/2027")

    def roznica(kwota_gr: int, *, do_srodka: int, koryguje_id: int | None = None) -> int:
        kursor = conn.execute(
            "INSERT INTO roznica_kursowa (rodzaj, faktura_zakupu_id, data_zaplaty, waluta, kwota_wal, "
            "kurs_poczatkowy, data_kursu_poczatkowego, kurs_zaplaty, data_kursu_zaplaty, kwota_gr, "
            "do_wartosci_srodka, rodzaj_zapisu, koryguje_id, powod_korekty, utworzono) "
            "VALUES ('koszt', ?, '2027-02-10', 'EUR', '100', '4.20', '2027-01-15', '4.30', '2027-02-10', ?, ?, "
            "?, ?, ?, ?)",
            (
                faktura_id,
                kwota_gr,
                do_srodka,
                "storno" if koryguje_id is not None else "pierwotny",
                koryguje_id,
                None if koryguje_id is None else "Pomyłka w kwocie",
                CHWILA,
            ),
        )
        assert kursor.lastrowid is not None
        return kursor.lastrowid

    wzrost_id = roznica(5000, do_srodka=1)
    roznica(2000, do_srodka=0)
    assert baza_srodki.roznice_faktury(conn, faktura_id) == ((wzrost_id, Decimal("50.00")),)
    roznica(-5000, do_srodka=1, koryguje_id=wzrost_id)
    assert baza_srodki.roznice_faktury(conn, faktura_id) == ()


def test_akty_zawieraja_ksiege_i_send() -> None:
    akty = tomllib.loads(
        (Path(__file__).resolve().parents[3] / "eliczydlo" / "przepisy" / "akty.toml").read_text(encoding="utf-8")
    )
    eli = {akt["eli"] for akt in akty["akt"]}
    assert "DU/2025/1299" in eli
    assert "DU/2016/932" in eli
