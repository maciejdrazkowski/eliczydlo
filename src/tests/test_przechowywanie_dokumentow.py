"""Przechowywanie dokumentów do przedawnienia (art. 86 § 1 i art. 70 § 1 Ordynacji podatkowej).

Faktura z numerem, która weszła do ksiąg albo do złożonego JPK, nie znika z rejestru przed
przedawnieniem zobowiązania. Zgłoszenie robocze usuwa się bez bramki. Liczba lat (5) jest
w rejestrze reguł, więc testy czytają ją stamtąd i liczą datę ręcznie z przepisu.

Testy odmowy (wystawiona faktura, bez ujęcia, przy otwartej próbie) sprawdzają kontrakt bramki dla każdego
wołającego. Dziś `faktury/wystaw.py` woła `zapomnij_o_encji` tylko dla szkicu, więc w programie ta odmowa się nie
wykonuje (R140#4).
"""

from __future__ import annotations

import sqlite3
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.bledy import PodatkiError
from eliczydlo.core import db
from eliczydlo.core.transakcja import transakcja
from eliczydlo.dokumenty import model as dokumenty_model
from eliczydlo.ksef.proba import otworz_probe
from eliczydlo.podatki import przechowywanie, rejestr_regul
from eliczydlo.podatki.rejestr_regul import Podstawa


@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


def _faktura(
    conn: sqlite3.Connection,
    *,
    numer: str,
    status: str,
    data_sprzedazy: str | None,
    data_wystawienia: str | None,
) -> int:
    """Wiersz faktury z dokumentem w rejestrze, tak jak zostawia go wystawienie."""
    rok = int(numer.split("/")[2])
    kursor = conn.execute(
        "INSERT INTO faktura_sprzedazy (numer, rok, nr_w_roku, data_sprzedazy, data_wystawienia, "
        "status) VALUES (?, ?, ?, ?, ?, ?)",
        (numer, rok, 1, data_sprzedazy, data_wystawienia, status),
    )
    faktura_id = int(kursor.lastrowid or 0)
    dokumenty_model.zapisz_dokument(
        conn,
        rodzaj="faktura_sprzedazy",
        sciezka=f"/dane/{numer.replace('/', '_')}.xml",
        zrodlo="wystawienie",
        numer_dokumentu=numer,
        data_dokumentu=data_wystawienia,
        encja_typ="faktura_sprzedazy",
        encja_id=faktura_id,
    )
    return faktura_id


def _dokumenty(conn: sqlite3.Connection) -> int:
    return int(conn.execute("SELECT count(*) FROM dokument").fetchone()[0])


def _kpir(conn: sqlite3.Connection, *, faktura_id: int, rok: int) -> None:
    """Wpis KPiR z dokumentu faktury sprzedaży (`zrodlo_typ = 'faktura_sprzedazy'`)."""
    conn.execute(
        "INSERT INTO kpir_wpis (rok, lp, miesiac, data_zdarzenia, kol8_opis, zrodlo_typ, zrodlo_id) "
        "VALUES (?, 1, ?, ?, 'test', 'faktura_sprzedazy', ?)",
        (rok, f"{rok}-12", f"{rok}-12-10", faktura_id),
    )


def test_przedawnienie_jest_z_rejestru_z_podstawa_art_70_par_1():
    dzien = date(2026, 12, 16)
    assert rejestr_regul.wartosc(rejestr_regul.PRZEDAWNIENIE_ZOBOWIAZANIA_LAT, dzien) == 5
    regula = rejestr_regul.obowiazujaca(rejestr_regul.PRZEDAWNIENIE_ZOBOWIAZANIA_LAT, dzien)
    assert regula.podstawy == (Podstawa("DU/1997/926", "art. 70 § 1"),)
    assert regula.zakres == rejestr_regul.ZAKRES_INFORMACYJNY


def test_wolno_usunac_od_pierwszego_dnia_po_5_latach_od_konca_roku_platnosci():
    # Rok okresu 2026: termin płatności przypada w 2027, koniec roku 31.12.2027, pięć lat
    # przedawnienia kończy się 31.12.2032, więc wolno od 1.01.2033.
    assert przechowywanie.wolno_usunac_od(2026, date(2026, 12, 16)) == date(2033, 1, 1)


def test_brak_reguly_przed_oknem_odmawia_zamiast_zgadywac():
    with pytest.raises(PodatkiError):
        przechowywanie.wolno_usunac_od(2019, date(2025, 6, 1))


def test_odmowa_podaje_termin_jako_najwczesniejszy_i_nazywa_pominiete_przypadki(
    conn: sqlite3.Connection,
):
    """Data w komunikacie to najwcześniejszy termin, a pominięte przypadki są nazwane (C078#3).
    Ręcznie: rok okresu 2026, płatność w 2027, koniec roku 31.12.2027, pięć lat do 31.12.2032, wolno od 1.01.2033."""
    faktura_id = _faktura(
        conn,
        numer="FV/13/2026",
        status="offline",
        data_sprzedazy="2026-12-10",
        data_wystawienia="2026-12-10",
    )
    _kpir(conn, faktura_id=faktura_id, rok=2026)
    with pytest.raises(PodatkiError) as blad:
        dokumenty_model.zapomnij_o_encji(
            conn,
            encja_typ="faktura_sprzedazy",
            encja_id=faktura_id,
            na_dzien=date(2032, 12, 31),
        )
    tekst = str(blad.value)
    assert "najwcześniej od 01.01.2033" in tekst
    assert "art. 70 § 3-6" in tekst
    assert "art. 74" in tekst


def test_faktura_w_jpk_za_12_2026_przed_1_stycznia_2033_odmowa_a_od_tej_daty_przechodzi(
    conn: sqlite3.Connection,
):
    faktura_id = _faktura(
        conn,
        numer="FV/12/2026",
        status="offline",
        data_sprzedazy="2026-12-10",
        data_wystawienia="2026-12-10",
    )
    _kpir(conn, faktura_id=faktura_id, rok=2026)
    with pytest.raises(PodatkiError, match="01.01.2033") as blad:
        dokumenty_model.zapomnij_o_encji(
            conn,
            encja_typ="faktura_sprzedazy",
            encja_id=faktura_id,
            na_dzien=date(2032, 12, 31),
        )
    assert blad.value.kod == "podatki.dokument_nieprzedawniony"
    assert "art. 70 § 1" in str(blad.value)
    assert _dokumenty(conn) == 1

    dokumenty_model.zapomnij_o_encji(
        conn,
        encja_typ="faktura_sprzedazy",
        encja_id=faktura_id,
        na_dzien=date(2033, 1, 1),
    )
    assert _dokumenty(conn) == 0


def test_rok_ujecia_z_kpir_a_nie_rok_wystawienia(conn: sqlite3.Connection):
    # Sprzedaż 30.12.2026, wystawienie 4.01.2027: wpis KPiR za 2026, więc przechowywanie
    # liczy się od 2026, nie od roku wystawienia.
    faktura_id = _faktura(
        conn,
        numer="FV/1/2027",
        status="wyslana",
        data_sprzedazy="2026-12-30",
        data_wystawienia="2027-01-04",
    )
    _kpir(conn, faktura_id=faktura_id, rok=2026)
    with pytest.raises(PodatkiError, match="01.01.2033"):
        dokumenty_model.zapomnij_o_encji(
            conn,
            encja_typ="faktura_sprzedazy",
            encja_id=faktura_id,
            na_dzien=date(2032, 12, 31),
        )


def test_faktura_z_2019_roku_wolno_usunac_w_2026(conn: sqlite3.Connection):
    # Rok okresu 2019: płatność w 2020, przedawnienie kończy się 31.12.2025, wolno od 1.01.2026.
    faktura_id = _faktura(
        conn,
        numer="FV/3/2019",
        status="przyjeta",
        data_sprzedazy="2019-03-10",
        data_wystawienia="2019-03-10",
    )
    _kpir(conn, faktura_id=faktura_id, rok=2019)
    dokumenty_model.zapomnij_o_encji(
        conn,
        encja_typ="faktura_sprzedazy",
        encja_id=faktura_id,
        na_dzien=date(2026, 12, 16),
    )
    assert _dokumenty(conn) == 0


def test_zgloszenie_robocze_usuwa_sie_bez_bramki(conn: sqlite3.Connection):
    faktura_id = _faktura(
        conn,
        numer="FV/2/2026",
        status="robocza",
        data_sprzedazy="2026-12-16",
        data_wystawienia="2026-12-16",
    )
    dokumenty_model.zapomnij_o_encji(
        conn,
        encja_typ="faktura_sprzedazy",
        encja_id=faktura_id,
        na_dzien=date(2026, 12, 16),
    )
    assert _dokumenty(conn) == 0


def test_faktura_bez_ujecia_odmowa_bez_podawania_daty(conn: sqlite3.Connection):
    """Brak KPiR, rejestru VAT, zapłaty i ROZ: nie wiadomo, za który rok przechowywać, więc odmowa bez daty."""
    faktura_id = _faktura(
        conn,
        numer="FV/4/2026",
        status="offline",
        data_sprzedazy=None,
        data_wystawienia=None,
    )
    with pytest.raises(PodatkiError) as blad:
        dokumenty_model.zapomnij_o_encji(
            conn,
            encja_typ="faktura_sprzedazy",
            encja_id=faktura_id,
            na_dzien=date(2040, 1, 1),
        )
    assert blad.value.kod == "podatki.dokument_bez_ujecia"
    assert "najwcześniej" not in str(blad.value)
    assert _dokumenty(conn) == 1


def test_zapomnij_obsluguje_tylko_fakture_sprzedazy(conn: sqlite3.Connection):
    with pytest.raises(ValueError):
        dokumenty_model.zapomnij_o_encji(
            conn, encja_typ="wplata", encja_id=1, na_dzien=date(2040, 1, 1)
        )


def test_korekta_typu_2_w_roku_wystawienia_przesuwa_przechowywanie(conn: sqlite3.Connection):
    """Sprzedaż 12.2026 (KPiR 2026), korekta typu 2 wystawiona 03.2027 (KPiR 2027, data sprzedaży
    kopiowana z pierwotnej). Ręcznie: najpóźniejszy rok ujęcia 2027, płatność w 2028, przedawnienie
    kończy się 31.12.2033, wolno od 1.01.2034. Bez poprawki bramka liczyła rok 2026 i pozwalała od 1.01.2033."""
    faktura_id = _faktura(
        conn, numer="FV/20/2026", status="przyjeta", data_sprzedazy="2026-12-10", data_wystawienia="2026-12-10"
    )
    _kpir(conn, faktura_id=faktura_id, rok=2026)
    korekta_id = _faktura(
        conn, numer="FK/21/2027", status="przyjeta", data_sprzedazy="2026-12-10", data_wystawienia="2027-03-05"
    )
    # Korekta to seria FK: CHECK wymaga jej razem z `koryguje_fakture_id` i `typ_korekty` (typ 2).
    conn.execute(
        "UPDATE faktura_sprzedazy SET seria = 'FK', koryguje_fakture_id = ?, typ_korekty = 2 WHERE id = ?",
        (faktura_id, korekta_id),
    )
    _kpir(conn, faktura_id=korekta_id, rok=2027)

    with pytest.raises(PodatkiError, match="01.01.2034") as blad:
        dokumenty_model.zapomnij_o_encji(
            conn, encja_typ="faktura_sprzedazy", encja_id=faktura_id, na_dzien=date(2033, 1, 1)
        )
    assert blad.value.kod == "podatki.dokument_nieprzedawniony"
    assert _dokumenty(conn) == 2


def test_zaliczka_rozliczona_w_nastepnym_roku_przesuwa_przechowywanie(conn: sqlite3.Connection):
    """Zaliczka 12.2026 rozliczona fakturą ROZ w 2028 (KPiR 2028). Ręcznie: rok ujęcia 2028, płatność w 2029,
    przedawnienie kończy się 31.12.2034, wolno od 1.01.2035. Bez poprawki bramka liczyła rok 2026."""
    zaliczka_id = _faktura(
        conn, numer="ZAL/30/2026", status="przyjeta", data_sprzedazy="2026-12-10", data_wystawienia="2026-12-10"
    )
    rozliczenie_id = _faktura(
        conn, numer="FV/31/2028", status="przyjeta", data_sprzedazy="2028-02-10", data_wystawienia="2028-02-10"
    )
    _kpir(conn, faktura_id=rozliczenie_id, rok=2028)
    conn.execute(
        "INSERT INTO rozliczenie_zaliczki (rozliczenie_id, zaliczka_id) VALUES (?, ?)", (rozliczenie_id, zaliczka_id)
    )

    with pytest.raises(PodatkiError, match="01.01.2035"):
        dokumenty_model.zapomnij_o_encji(
            conn, encja_typ="faktura_sprzedazy", encja_id=zaliczka_id, na_dzien=date(2034, 1, 1)
        )


def test_zaplata_kasowa_przesuwa_przechowywanie(conn: sqlite3.Connection):
    """Sprzedaż 12.2026 (KPiR 2026) na metodzie kasowej, zapłata 10.03.2029. Ręcznie: rok ujęcia 2029,
    płatność w 2030, przedawnienie kończy się 31.12.2035, wolno od 1.01.2036. Bez poprawki wolno było od 1.01.2033."""
    faktura_id = _faktura(
        conn, numer="FV/40/2026", status="przyjeta", data_sprzedazy="2026-12-10", data_wystawienia="2026-12-10"
    )
    _kpir(conn, faktura_id=faktura_id, rok=2026)
    conn.execute(
        "INSERT INTO vat_kasowy_zaplata (faktura_sprzedazy_id, data_zaplaty, kwota_brutto) VALUES (?, ?, '1230.00')",
        (faktura_id, "2029-03-10"),
    )

    with pytest.raises(PodatkiError, match="01.01.2036"):
        dokumenty_model.zapomnij_o_encji(
            conn, encja_typ="faktura_sprzedazy", encja_id=faktura_id, na_dzien=date(2035, 12, 31)
        )


def test_wiersz_rejestru_vat_w_nastepnym_roku_przesuwa_przechowywanie(conn: sqlite3.Connection):
    """Wiersz rejestru VAT za 01.2027 przy fakturze z KPiR 2026 (rozjazd okresu, np. przeniesiony wiersz).
    Ręcznie: rok ujęcia 2027, płatność w 2028, przedawnienie kończy się 31.12.2033, wolno od 1.01.2034."""
    faktura_id = _faktura(
        conn, numer="FV/41/2026", status="przyjeta", data_sprzedazy="2026-12-10", data_wystawienia="2026-12-10"
    )
    _kpir(conn, faktura_id=faktura_id, rok=2026)
    conn.execute(
        "INSERT INTO rejestr_vat_sprzedaz (okres, faktura_sprzedazy_id, nr_kontrahenta, nazwa_kontrahenta, "
        "dowod_sprzedazy, data_wystawienia) VALUES ('2027-01', ?, '1234563218', 'Nabywca', 'FV/41/2026', '2026-12-10')",
        (faktura_id,),
    )

    with pytest.raises(PodatkiError, match="01.01.2034"):
        dokumenty_model.zapomnij_o_encji(
            conn, encja_typ="faktura_sprzedazy", encja_id=faktura_id, na_dzien=date(2033, 1, 1)
        )


def test_szkic_z_otwarta_proba_wysylki_jest_jak_wyslany(conn: sqlite3.Connection):
    """Szkic (`robocza`) z otwartą próbą wysyłki mógł już dojść do KSeF, więc bramka go pilnuje.
    Ręcznie: KPiR 2026, przedawnienie kończy się 31.12.2032, wolno od 1.01.2033. Bez poprawki szkic przechodził."""
    faktura_id = _faktura(
        conn, numer="FV/50/2026", status="robocza", data_sprzedazy="2026-12-16", data_wystawienia="2026-12-16"
    )
    _kpir(conn, faktura_id=faktura_id, rok=2026)
    with transakcja(conn):
        otworz_probe(conn, faktura_id, "FV/50/2026", "test")

    with pytest.raises(PodatkiError, match="01.01.2033"):
        dokumenty_model.zapomnij_o_encji(
            conn, encja_typ="faktura_sprzedazy", encja_id=faktura_id, na_dzien=date(2032, 12, 31)
        )
    assert _dokumenty(conn) == 1
