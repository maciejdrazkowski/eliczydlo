"""Remanent na koniec miesiąca (art. 44 ust. 2 i art. 24 ust. 2 ustawy o PIT).

Kwoty liczone ręcznie w docstringach. Firma liniowa 2026, bez składek społecznych (zbieg tytułów
tylko zdrowotny), przychód 100 000 zł w styczniu, zero w pozostałych miesiącach, remanent początkowy 0 zł.
Zaliczka liniowa to 19 % dochodu narastająco; składka zdrowotna za miesiąc to 4,9 % dochodu
poprzedniego miesiąca.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import KpirError
from eliczydlo.core import db
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import remanent_miesieczny
from eliczydlo.kpir import zamkniecie_roku as kpir_zamkniecie_roku
from eliczydlo.podatki import deklaracja, profil as podatki_profil
from tests.conftest import zasiej_zbieg_tytulow


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    zasiej_zbieg_tytulow(polaczenie)
    yield polaczenie
    polaczenie.close()


def _profil_liniowy(conn: sqlite3.Connection) -> None:
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="Urząd Skarbowy Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102",
    )


def _przychod(conn: sqlite3.Connection, miesiac: str, kwota: str) -> None:
    kpir_model.zaksieguj_przychod(
        conn,
        rok=int(miesiac[:4]),
        miesiac=miesiac,
        data_zdarzenia=date(int(miesiac[:4]), int(miesiac[5:7]), 15),
        kraj_kontrahenta="PL",
        nip_kontrahenta="1111111111",
        nazwa_kontrahenta="Kontrahent Testowy",
        opis="Sprzedaż towaru",
        kwota_netto=Decimal(kwota),
        nip_pracodawcow=[],
    )


def _firma_z_przychodem_i_poczatkowym(conn: sqlite3.Connection) -> None:
    """Profil liniowy, remanent początkowy roku 0 zł (wpis nr 1 w styczniu) i przychód 100 000 zł w styczniu."""
    _profil_liniowy(conn)
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2025, 12, 31), wartosc=Decimal("0")
    )
    _przychod(conn, "2026-01", "100000")


def _remanent_koncowy(conn: sqlite3.Connection, data: str, wartosc: str) -> None:
    """Remanent końcowy roku wprost w tabeli `remanent` (bez pozycji spisu, które nie są tu przedmiotem)."""
    conn.execute(
        "INSERT INTO remanent (rok, typ, data, wartosc, sciezka_dokumentu, kpir_wpis_id) "
        "VALUES (2026, 'koncowy', ?, ?, NULL, NULL)",
        (data, wartosc),
    )


def test_grudzien_zapas_wyzszy_o_100_000_podnosi_zaliczke_o_19_000(conn: sqlite3.Connection):
    """Ręcznie: bez remanentu zaliczka grudnia wynosi 0 (19 % × 100 000 już zapłacone w styczniu).
    Zapas na 31.12 wyższy o 100 000 zł: dochód grudnia 100 000 zł, narastająco 200 000 zł, zaliczka
    narastająco 38 000 zł, zaliczka grudnia 38 000 − 19 000 = 19 000 zł."""
    _firma_z_przychodem_i_poczatkowym(conn)
    bez_remanentu = deklaracja.wylicz_narastajaco(conn, "2026-01", "2026-12")
    assert bez_remanentu.zaliczka_biezaca == Decimal("0")

    _remanent_koncowy(conn, "2026-12-31", "100000")
    z_remanentem = deklaracja.wylicz_narastajaco(conn, "2026-01", "2026-12")
    assert z_remanentem.dochod == Decimal("100000")
    assert z_remanentem.dochod_narastajaco == Decimal("200000")
    assert z_remanentem.zaliczka_narastajaco == Decimal("38000")
    assert z_remanentem.zaliczka_biezaca == Decimal("19000")


def test_podstawa_skladki_za_styczen_rosnie_o_100_000_zl_razy_4_9_proc(conn: sqlite3.Connection):
    """Ręcznie: podstawą składki za styczeń następnego roku jest dochód grudnia narastająco.
    Bez remanentu 100 000 zł, z zapasem wyższym o 100 000 zł: 200 000 zł. Różnica 100 000 zł
    × 4,9 % = 4 900 zł więcej składki zdrowotnej za styczeń."""
    _firma_z_przychodem_i_poczatkowym(conn)
    bez = deklaracja.dochod_podstawy_skladki(conn, "2026-12")
    assert bez == Decimal("100000")

    _remanent_koncowy(conn, "2026-12-31", "100000")
    z = deklaracja.dochod_podstawy_skladki(conn, "2026-12")
    assert z == Decimal("200000")
    assert (z - bez) * Decimal("0.049") == Decimal("4900")


def test_remanent_miesieczny_w_czerwcu_wchodzi_do_dochodu_czerwca_i_zaliczki(conn: sqlite3.Connection):
    """Ręcznie: zapas 50 000 zł na koniec czerwca. Dochód czerwca 50 000 zł, narastająco 150 000 zł,
    zaliczka narastająco 28 500 zł, zaliczka czerwca 28 500 − 19 000 = 9 500 zł = 19 % × 50 000 zł."""
    _firma_z_przychodem_i_poczatkowym(conn)
    remanent_miesieczny.zapisz_remanent_miesieczny(conn, miesiac="2026-06", wartosc=Decimal("50000"))

    wynik = deklaracja.wylicz_narastajaco(conn, "2026-01", "2026-06")
    assert wynik.dochod == Decimal("50000")
    assert wynik.dochod_narastajaco == Decimal("150000")
    assert wynik.zaliczka_narastajaco == Decimal("28500")
    assert wynik.zaliczka_biezaca == Decimal("9500")


def test_spadek_zapasu_obniza_dochod_miesiaca_a_zaliczka_nie_bywa_ujemna(conn: sqlite3.Connection):
    """Ręcznie: zapas 50 000 zł w czerwcu, 20 000 zł na 31.12, czyli spadek o 30 000 zł w grudniu.
    Dochód grudnia −30 000 zł, narastająco 120 000 zł, zaliczka narastająco 22 800 zł. Zaliczka
    grudnia 22 800 − 28 500 = −5 700 zł, więc 0 zł: nadpłata zostaje w sumie zaliczek."""
    _firma_z_przychodem_i_poczatkowym(conn)
    remanent_miesieczny.zapisz_remanent_miesieczny(conn, miesiac="2026-06", wartosc=Decimal("50000"))
    _remanent_koncowy(conn, "2026-12-31", "20000")

    wynik = deklaracja.wylicz_narastajaco(conn, "2026-01", "2026-12")
    assert wynik.dochod == Decimal("-30000")
    assert wynik.dochod_narastajaco == Decimal("120000")
    assert wynik.zaliczka_narastajaco == Decimal("22800")
    assert wynik.zaliczka_biezaca == Decimal("0")


def test_brak_remanentu_nie_zmienia_wyniku(conn: sqlite3.Connection):
    """Ręcznie: bez zapisanego stanu różnica zero. Zaliczka stycznia 19 % × 100 000 zł = 19 000 zł,
    a składka za styczeń po dochodzie grudnia 0 zł (minimum)."""
    _firma_z_przychodem_i_poczatkowym(conn)
    assert remanent_miesieczny.korekta_remanentowa_miesiaca(conn, "2026-03") == Decimal("0")
    wynik = deklaracja.wylicz_narastajaco(conn, "2026-01", "2026-01")
    assert wynik.zaliczka_biezaca == Decimal("19000")


def test_zeznanie_roczne_liczy_remanent_roczny_raz(conn: sqlite3.Connection):
    """Decyzja 4: zeznanie roczne czyta `dochod_roczny` (przychód − koszty + koncowy − poczatkowy).
    Stany miesięczne nie wchodzą do niego osobno. Ręcznie: 100 000 + (80 000 − 0) = 180 000 zł,
    a suma różnic miesięcznych w zaliczkach też równa się 80 000 zł: czerwiec 50 000 + grudzień 30 000."""
    _firma_z_przychodem_i_poczatkowym(conn)
    remanent_miesieczny.zapisz_remanent_miesieczny(conn, miesiac="2026-06", wartosc=Decimal("50000"))
    _remanent_koncowy(conn, "2026-12-31", "80000")

    assert kpir_zamkniecie_roku.dochod_roczny(conn, 2026) == Decimal("180000")
    roznice = remanent_miesieczny.roznice_remanentowe_roku(conn, 2026)
    assert roznice == {"2026-06": Decimal("50000"), "2026-12": Decimal("30000")}
    assert sum(roznice.values(), Decimal("0")) == Decimal("80000")


def test_zapis_grudnia_odmawia_remanentem_rocznym(conn: sqlite3.Connection):
    _firma_z_przychodem_i_poczatkowym(conn)
    with pytest.raises(KpirError) as blad:
        remanent_miesieczny.zapisz_remanent_miesieczny(conn, miesiac="2026-12", wartosc=Decimal("1"))
    assert blad.value.kod == "kpir.remanent_miesieczny_grudzien"


def test_zapis_bez_remanentu_poczatkowego_odmawia(conn: sqlite3.Connection):
    _profil_liniowy(conn)
    with pytest.raises(KpirError) as blad:
        remanent_miesieczny.zapisz_remanent_miesieczny(conn, miesiac="2026-06", wartosc=Decimal("50000"))
    assert blad.value.kod == "kpir.remanent_wymagany"


def test_zapis_drugi_raz_na_ten_sam_miesiac_odmawia(conn: sqlite3.Connection):
    _firma_z_przychodem_i_poczatkowym(conn)
    remanent_miesieczny.zapisz_remanent_miesieczny(conn, miesiac="2026-06", wartosc=Decimal("50000"))
    with pytest.raises(KpirError) as blad:
        remanent_miesieczny.zapisz_remanent_miesieczny(conn, miesiac="2026-06", wartosc=Decimal("70000"))
    assert blad.value.kod == "kpir.remanent_miesieczny_zapisany"


def test_zapis_po_remanencie_koncowym_odmawia(conn: sqlite3.Connection):
    _firma_z_przychodem_i_poczatkowym(conn)
    _remanent_koncowy(conn, "2026-06-30", "50000")
    with pytest.raises(KpirError) as blad:
        remanent_miesieczny.zapisz_remanent_miesieczny(conn, miesiac="2026-07", wartosc=Decimal("60000"))
    assert blad.value.kod == "kpir.remanent_po_koncowym"


def test_zapis_ujemnej_wartosci_odmawia(conn: sqlite3.Connection):
    _firma_z_przychodem_i_poczatkowym(conn)
    with pytest.raises(KpirError) as blad:
        remanent_miesieczny.zapisz_remanent_miesieczny(conn, miesiac="2026-06", wartosc=Decimal("-1"))
    assert blad.value.kod == "kpir.remanent_ujemny"


def test_zapis_zostaje_w_dzienniku(conn: sqlite3.Connection):
    _firma_z_przychodem_i_poczatkowym(conn)
    remanent_miesieczny.zapisz_remanent_miesieczny(conn, miesiac="2026-06", wartosc=Decimal("50000"))
    liczba = conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'remanent_miesieczny'"
    ).fetchone()[0]
    assert liczba == 1
