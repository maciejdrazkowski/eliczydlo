"""Wersje propozycji miesiąca w bazie: ograniczenia i wyzwalacze odrzucają to, co kod ma odrzucać.

Dane są fikcyjne. Przypadki B01 do B14 pochodzą z przykładów kroku N13-1-2.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from eliczydlo.moduly.doradca import baza_wersja
from eliczydlo.moduly.doradca.dane_wersja import (
    KwotaWersji,
    PozycjaWersji,
    PowodWersji,
    ZapisanaWersja,
)
from eliczydlo.silnik.odmowa import OpisOdmowy
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.propozycja import (
    GrupaPozycji,
    ParaPozycji,
    PozycjaMiesiaca,
    SkutekPozycji,
)
from tests.atrapy.kontekst import baza_testowa

WARSZAWA = ZoneInfo("Europe/Warsaw")
TERAZ = datetime(2026, 11, 10, 12, 0, tzinfo=WARSZAWA)
LISTOPAD = Okres.miesiac(2026, 11)
SKROT = "0" * 64
POWOD = OpisOdmowy(
    kod="doradca.test",
    komunikat="Brak danych do ujęcia.",
    co_dalej="Uzupełnij dane i wróć do miesiąca.",
    pole=None,
    przepisy=(),
)


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza_testowa(tmp_path / "doradca.sqlite")
    yield polaczenie
    polaczenie.close()


def _pozycja(
    id: str,
    grupa: GrupaPozycji,
    kod: str | None,
    *,
    powod: OpisOdmowy | None = None,
    skutek: SkutekPozycji | None = None,
    zgoda: bool = False,
    odlozona: bool = False,
) -> PozycjaWersji:
    pozycja = PozycjaMiesiaca(
        zrodlo="faktury.zakup",
        id=id,
        rodzaj="zakup",
        nazwa=f"Pozycja {id}",
        dzien=date(2026, 11, 5),
        kwota=Decimal("1000.00"),
        waluta="PLN",
        grupa=grupa,
        kod=kod,
        warianty=(),
        pytanie="",
        uwaga="",
        powod=powod,
        zalezy_od=(),
        wplyw_na_vat=False,
        adres="",
        skrot_danych=SKROT,
        operacja_reguly="",
    )
    return PozycjaWersji(
        pozycja=pozycja,
        kod=kod,
        wybral_czlowiek=False,
        odlozona=odlozona,
        zgoda=zgoda,
        podpowiedz="",
        notatka="",
        skutek=skutek,
    )


def _zapisz(
    conn: sqlite3.Connection,
    numer: int = 1,
    *,
    pozycje: tuple[PozycjaWersji, ...] = (),
    kwoty: tuple[KwotaWersji, ...] = (),
    powod: PowodWersji = PowodWersji.POLICZONA,
    powrot_do_id: int | None = None,
) -> int:
    return baza_wersja.zapisz_wersje(
        conn,
        LISTOPAD,
        numer,
        SKROT,
        powod,
        powrot_do_id,
        pozycje,
        kwoty,
        teraz=TERAZ,
    )


def _ostatnia(conn: sqlite3.Connection) -> ZapisanaWersja:
    wersja = baza_wersja.ostatnia(conn, LISTOPAD)
    assert wersja is not None
    return wersja


def test_b01_pierwsza_wersja_listopada_odczyt_rowny_zapisowi(conn: sqlite3.Connection) -> None:
    wersja_id = _zapisz(conn)
    oczekiwana = ZapisanaWersja(
        id=wersja_id,
        miesiac=LISTOPAD,
        numer=1,
        skrot=SKROT,
        powod=PowodWersji.POLICZONA,
        pozycje=(),
        kwoty=(),
        przyjeta=False,
    )
    assert _ostatnia(conn) == oczekiwana
    assert baza_wersja.wersja(conn, LISTOPAD, 1) == oczekiwana


def test_b02_drugi_raz_ten_sam_numer_odrzucany(conn: sqlite3.Connection) -> None:
    _zapisz(conn, numer=1)
    with pytest.raises(sqlite3.IntegrityError):
        _zapisz(conn, numer=1)


def test_b03_powrot_bez_powrot_do_id_odrzucany(conn: sqlite3.Connection) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        _zapisz(conn, powod=PowodWersji.POWROT, powrot_do_id=None)


def test_b04_kwota_nieznana_bez_powodu_odrzucana(conn: sqlite3.Connection) -> None:
    kwota = KwotaWersji(klucz="cit:2026-11", nazwa="Podatek", kwota=None, powod="")
    with pytest.raises(sqlite3.IntegrityError):
        _zapisz(conn, kwoty=(kwota,))


def test_b05_miesiac_2026_13_odrzucany_przez_baze(conn: sqlite3.Connection) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO doradca_wersja (miesiac, numer, skrot, powod, powrot_do_id, utworzono) "
            "VALUES ('2026-13', 1, ?, 'policzona', NULL, '2026-11-10T11:00:00.000Z')",
            (SKROT,),
        )


def test_b06_dwa_przyjecia_tej_samej_wersji_odrzucane(conn: sqlite3.Connection) -> None:
    wersja_id = _zapisz(conn)
    baza_wersja.zapisz_przyjecie(conn, wersja_id, 1, teraz=TERAZ)
    with pytest.raises(sqlite3.IntegrityError):
        baza_wersja.zapisz_przyjecie(conn, wersja_id, 1, teraz=TERAZ)


def test_b07_kazdy_powod_i_kazda_grupa_sie_zapisuja(conn: sqlite3.Connection) -> None:
    pierwsza = _zapisz(conn, numer=1)
    for numer, powod in enumerate(PowodWersji, start=2):
        powrot = pierwsza if powod is PowodWersji.POWROT else None
        _zapisz(conn, numer=numer, powod=powod, powrot_do_id=powrot)
    for numer, powod in enumerate(PowodWersji, start=2):
        wersja = baza_wersja.wersja(conn, LISTOPAD, numer)
        assert wersja is not None
        assert wersja.powod is powod

    pozycje = (
        _pozycja("1", GrupaPozycji.ODPOWIEDZ, None),
        _pozycja("2", GrupaPozycji.SPRAWDZ, "zg"),
        _pozycja("3", GrupaPozycji.ZABLOKOWANE, None, powod=POWOD),
        _pozycja("4", GrupaPozycji.GOTOWE, "ok"),
    )
    _zapisz(conn, numer=7, pozycje=pozycje)
    wersja = baza_wersja.wersja(conn, LISTOPAD, 7)
    assert wersja is not None
    assert tuple(p.grupa for p in wersja.pozycje) == (
        GrupaPozycji.ODPOWIEDZ,
        GrupaPozycji.SPRAWDZ,
        GrupaPozycji.ZABLOKOWANE,
        GrupaPozycji.GOTOWE,
    )


def test_b08_zmiana_zapisanej_wersji_odrzucana_przez_dziennik(conn: sqlite3.Connection) -> None:
    wersja_id = _zapisz(conn)
    with pytest.raises(sqlite3.IntegrityError, match="baza.zapis_niezmienny"):
        conn.execute("UPDATE doradca_wersja SET skrot = ? WHERE id = ?", ("1" * 64, wersja_id))


def test_b11_przyjete_oddaje_gotowe_i_zgode_bez_odlozonych_i_odpowiedzi(
    conn: sqlite3.Connection,
) -> None:
    wersja_id = _zapisz(
        conn,
        pozycje=(
            _pozycja("1", GrupaPozycji.GOTOWE, "ok"),
            _pozycja("2", GrupaPozycji.SPRAWDZ, "zg", zgoda=True),
            _pozycja("3", GrupaPozycji.SPRAWDZ, "od", zgoda=True, odlozona=True),
            _pozycja("4", GrupaPozycji.ODPOWIEDZ, None),
        ),
    )
    baza_wersja.zapisz_przyjecie(conn, wersja_id, 4, teraz=TERAZ)
    przyjete = baza_wersja.przyjete(conn, LISTOPAD)
    assert [(p.para, p.kod) for p in przyjete] == [
        (ParaPozycji(zrodlo="faktury.zakup", id="1"), "ok"),
        (ParaPozycji(zrodlo="faktury.zakup", id="2"), "zg"),
    ]
    assert all(p.numer == 1 and p.przyjeto == TERAZ for p in przyjete)


def test_b12_ta_sama_para_przyjeta_w_dwoch_wersjach_daje_jeden_wiersz(
    conn: sqlite3.Connection,
) -> None:
    druga = _zapisz(conn, numer=2, pozycje=(_pozycja("1", GrupaPozycji.GOTOWE, "a"),))
    baza_wersja.zapisz_przyjecie(conn, druga, 1, teraz=TERAZ)
    piata = _zapisz(conn, numer=5, pozycje=(_pozycja("1", GrupaPozycji.GOTOWE, "b"),))
    baza_wersja.zapisz_przyjecie(conn, piata, 1, teraz=TERAZ)
    przyjete = baza_wersja.przyjete(conn, LISTOPAD)
    assert len(przyjete) == 1
    assert przyjete[0].numer == 5
    assert przyjete[0].kod == "b"


def test_b14_pozycja_bez_skutku_ma_trzy_pola_pusta(conn: sqlite3.Connection) -> None:
    _zapisz(conn, pozycje=(_pozycja("1", GrupaPozycji.GOTOWE, "ok"),))
    (pozycja,) = _ostatnia(conn).pozycje
    assert pozycja.koszt is None
    assert pozycja.vat is None
    assert pozycja.opis_skutku == ""
    wiersz = conn.execute(
        "SELECT koszt_gr IS NULL AND vat_gr IS NULL AND opis_skutku IS NULL FROM doradca_wersja_pozycja"
    ).fetchone()
    assert wiersz == (1,)


def test_skutek_i_kwota_wracaja_w_groszach_bez_zmiany_wartosci(conn: sqlite3.Connection) -> None:
    skutek = SkutekPozycji(
        zrodlo="faktury.zakup",
        id="1",
        koszt=Decimal("1600.00"),
        vat_odliczony=Decimal("368.00"),
        do_przelewu=True,
        opis="Kolumna 15, listopad 2026",
    )
    kwota = KwotaWersji(klucz="cit:2026-11", nazwa="Kwota", kwota=Decimal("12.50"), powod="")
    _zapisz(
        conn,
        pozycje=(_pozycja("1", GrupaPozycji.GOTOWE, "ok", skutek=skutek),),
        kwoty=(kwota,),
    )
    wersja = _ostatnia(conn)
    (pozycja,) = wersja.pozycje
    assert pozycja.koszt == Decimal("1600.00")
    assert pozycja.vat == Decimal("368.00")
    assert pozycja.opis_skutku == "Kolumna 15, listopad 2026"
    assert wersja.kwoty == (
        KwotaWersji(klucz="cit:2026-11", nazwa="Kwota", kwota=Decimal("12.50"), powod=""),
    )
