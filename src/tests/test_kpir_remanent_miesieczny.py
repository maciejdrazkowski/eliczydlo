"""Remanent na koniec miesiąca (art. 44 ust. 2 i art. 24 ust. 2 ustawy o PIT).

Kwoty liczone ręcznie w docstringach. Firma liniowa 2026, bez składek społecznych (zbieg tytułów
tylko zdrowotny), przychód 100 000 zł w styczniu, zero w pozostałych miesiącach, remanent początkowy 0 zł.
Zaliczka liniowa to 19 % dochodu narastająco; składka zdrowotna za miesiąc to 4,9 % dochodu
poprzedniego miesiąca.
"""

from __future__ import annotations

import sqlite3
from datetime import date, datetime
from decimal import Decimal

import pytest
from lxml import etree

from eliczydlo.bledy import KpirError
from eliczydlo.core import db
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import remanent_miesieczny
from eliczydlo.kpir import zamkniecie, zamkniecie_roku as kpir_zamkniecie_roku
from eliczydlo.podatki import deklaracja, profil as podatki_profil
from eliczydlo.podatki import wspolnicy as podatki_wspolnicy
from tests.stare_fikstury import zasiej_zbieg_tytulow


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
    """Ręcznie: podstawą składki za styczeń 2027 jest dochód grudnia 2026, czyli dochód miesiąca z art. 81 ust. 2c
    pkt 4 ustawy o świadczeniach (narastająco minus dochody poprzednich miesięcy). Cały przychód 100 000 zł jest
    w styczniu, więc grudzień ma dochód 0 i składka za styczeń to minimum 9 % z 4 806 zł = 432,54 zł. Remanent
    na 31.12 o 100 000 zł daje grudniowi dochód 100 000 zł, więc składka to 4,9 % z 100 000 zł = 4 900 zł."""
    _firma_z_przychodem_i_poczatkowym(conn)
    assert deklaracja.dochod_podstawy_skladki(conn, "2026-12") == Decimal("0")
    assert deklaracja.skladka_za_miesiac(conn, "2027-01")[2] == Decimal("432.54")

    _remanent_koncowy(conn, "2026-12-31", "100000")
    assert deklaracja.dochod_podstawy_skladki(conn, "2026-12") == Decimal("100000")
    assert deklaracja.skladka_za_miesiac(conn, "2027-01")[2] == Decimal("4900.00")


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


def test_zapas_z_czerwca_nie_zostaje_w_dochodzie_grudnia(conn: sqlite3.Connection):
    """Ręcznie: zapas 50 000 zł na koniec czerwca, 20 000 zł na 31.12 (remanent roczny). Dochód narastający grudnia:
    100 000 + (20 000 − 0) = 120 000 zł, czerwcowy spis nie zostaje na koniec roku. Dochód grudnia = 120 000 − 100 000 =
    20 000 zł. Zaliczka narastająco 22 800 zł. Zaliczka grudnia 22 800 − 28 500 = −5 700 zł, więc 0 zł: nadpłata zostaje
    w sumie zaliczek."""
    _firma_z_przychodem_i_poczatkowym(conn)
    remanent_miesieczny.zapisz_remanent_miesieczny(conn, miesiac="2026-06", wartosc=Decimal("50000"))
    _remanent_koncowy(conn, "2026-12-31", "20000")

    wynik = deklaracja.wylicz_narastajaco(conn, "2026-01", "2026-12")
    assert wynik.dochod == Decimal("20000")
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
    a suma przyrostów miesięcznych też równa się 80 000 zł: czerwiec +50 000, lipiec −50 000, grudzień +80 000."""
    _firma_z_przychodem_i_poczatkowym(conn)
    remanent_miesieczny.zapisz_remanent_miesieczny(conn, miesiac="2026-06", wartosc=Decimal("50000"))
    _remanent_koncowy(conn, "2026-12-31", "80000")

    assert kpir_zamkniecie_roku.dochod_roczny(conn, 2026) == Decimal("180000")
    assert remanent_miesieczny.roznica_narastajaco(conn, "2026-12") == Decimal("80000")
    korekty = {
        miesiac: remanent_miesieczny.korekta_remanentowa_miesiaca(conn, miesiac)
        for miesiac in (f"2026-{numer:02d}" for numer in range(1, 13))
    }
    assert korekty["2026-06"] == Decimal("50000")
    assert korekty["2026-07"] == Decimal("-50000")
    assert korekty["2026-12"] == Decimal("80000")
    assert sum(korekty.values(), Decimal("0")) == Decimal("80000")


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


def _profil_kwartalny(conn: sqlite3.Connection, forma: str) -> None:
    """Jak `_profil_liniowy`, ale zaliczki kwartalne (art. 44 ust. 6 PIT); start w 2026, więc limit małego podatnika
    nie dotyczy."""
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        forma_opodatkowania=forma,
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="Urząd Skarbowy Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102",
        zaliczki_sposob="kwartalne",
        wczesniejsza_dzialalnosc=False,
    )


def test_wycofanie_usuwa_stan_i_zapisuje_wartosc_sprzed_w_dzienniku(conn: sqlite3.Connection):
    """Ręcznie: zapas 50 000 zł na koniec czerwca zapisany omyłkowo. Wycofanie zwraca 50 000 zł, wiersz znika,
    a dziennik ma wartość i miesiąc sprzed usunięcia w `dane_przed`."""
    _firma_z_przychodem_i_poczatkowym(conn)
    remanent_miesieczny.zapisz_remanent_miesieczny(conn, miesiac="2026-06", wartosc=Decimal("50000"))

    assert remanent_miesieczny.wycofaj_remanent_miesieczny(conn, miesiac="2026-06") == Decimal("50000")
    assert remanent_miesieczny.zapisane_miesiace(conn, 2026) == []
    wpisy = conn.execute(
        "SELECT dane_przed FROM dziennik_zdarzen WHERE operacja = 'remanent_miesieczny_wycofanie'"
    ).fetchall()
    assert len(wpisy) == 1
    assert '"wartosc": "50000"' in wpisy[0][0]
    assert '"miesiac": "2026-06"' in wpisy[0][0]


def test_po_wycofaniu_zapis_przyjmuje_poprawna_kwote(conn: sqlite3.Connection):
    """Ręcznie: 50 000 zł omyłkowo, wycofanie, potem 70 000 zł. Różnica czerwca to 70 000 zł, nie 120 000 zł."""
    _firma_z_przychodem_i_poczatkowym(conn)
    remanent_miesieczny.zapisz_remanent_miesieczny(conn, miesiac="2026-06", wartosc=Decimal("50000"))
    remanent_miesieczny.wycofaj_remanent_miesieczny(conn, miesiac="2026-06")
    remanent_miesieczny.zapisz_remanent_miesieczny(conn, miesiac="2026-06", wartosc=Decimal("70000"))

    assert remanent_miesieczny.roznica_narastajaco(conn, "2026-06") == Decimal("70000")


def test_wycofanie_bez_wpisu_odmawia(conn: sqlite3.Connection):
    _firma_z_przychodem_i_poczatkowym(conn)
    with pytest.raises(KpirError) as blad:
        remanent_miesieczny.wycofaj_remanent_miesieczny(conn, miesiac="2026-06")
    assert blad.value.kod == "kpir.remanent_miesieczny_brak"


def test_wycofanie_w_zamknietym_miesiacu_odmawia_i_zostawia_wpis(conn: sqlite3.Connection):
    _firma_z_przychodem_i_poczatkowym(conn)
    remanent_miesieczny.zapisz_remanent_miesieczny(conn, miesiac="2026-06", wartosc=Decimal("50000"))
    zamkniecie.zamknij_miesiac(conn, "2026-06")
    with pytest.raises(KpirError) as blad:
        remanent_miesieczny.wycofaj_remanent_miesieczny(conn, miesiac="2026-06")
    assert blad.value.kod == "kpir.miesiac_zamkniety"
    assert remanent_miesieczny.zapisane_miesiace(conn, 2026) == [("2026-06", "50000")]


def test_wycofanie_w_zamknietym_roku_odmawia(conn: sqlite3.Connection):
    _firma_z_przychodem_i_poczatkowym(conn)
    remanent_miesieczny.zapisz_remanent_miesieczny(conn, miesiac="2026-06", wartosc=Decimal("50000"))
    conn.execute(
        "INSERT INTO zamkniecie_roku (rok, suma_kontrolna, dochod_roczny, remanent_poczatkowy, remanent_koncowy) "
        "VALUES (2026, 'test', '0', '0', '0')"
    )
    with pytest.raises(KpirError) as blad:
        remanent_miesieczny.wycofaj_remanent_miesieczny(conn, miesiac="2026-06")
    assert blad.value.kod == "kpir.rok_zamkniety"


def test_zapis_odmawia_gdy_pozniejszy_miesiac_jest_zamkniety(conn: sqlite3.Connection):
    """Zamknięty sierpień: remanent na czerwiec zmieniłby jego dochód przez różnicę przesuniętą w łańcuchu."""
    _firma_z_przychodem_i_poczatkowym(conn)
    zamkniecie.zamknij_miesiac(conn, "2026-08")
    with pytest.raises(KpirError) as blad:
        remanent_miesieczny.zapisz_remanent_miesieczny(conn, miesiac="2026-06", wartosc=Decimal("50000"))
    assert blad.value.kod == "kpir.miesiac_zamkniety"


def test_wycofanie_gdy_pozniejszy_miesiac_jest_zamkniety_odmawia(conn: sqlite3.Connection):
    _firma_z_przychodem_i_poczatkowym(conn)
    remanent_miesieczny.zapisz_remanent_miesieczny(conn, miesiac="2026-06", wartosc=Decimal("50000"))
    zamkniecie.zamknij_miesiac(conn, "2026-08")
    with pytest.raises(KpirError) as blad:
        remanent_miesieczny.wycofaj_remanent_miesieczny(conn, miesiac="2026-06")
    assert blad.value.kod == "kpir.miesiac_zamkniety"


def test_remanent_po_koncowym_podaje_droge_wycofania(conn: sqlite3.Connection):
    """Ręcznie: wpis sierpnia 40 000 zł, potem remanent końcowy 15.07 (50 000 zł). Stany odmawiają z drogą wycofania
    wpisu sierpniowego. Po wycofaniu zostaje tylko remanent końcowy: różnica lipca 50 000 zł − 0 zł."""
    _firma_z_przychodem_i_poczatkowym(conn)
    remanent_miesieczny.zapisz_remanent_miesieczny(conn, miesiac="2026-08", wartosc=Decimal("40000"))
    _remanent_koncowy(conn, "2026-07-15", "50000")

    with pytest.raises(KpirError) as blad:
        remanent_miesieczny.roznica_narastajaco(conn, "2026-07")
    assert blad.value.kod == "kpir.remanent_po_koncowym"
    assert "kpir remanent-miesieczny-wycofaj --miesiac 2026-08 --potwierdzam" in str(blad.value)

    remanent_miesieczny.wycofaj_remanent_miesieczny(conn, miesiac="2026-08")
    assert remanent_miesieczny.roznica_narastajaco(conn, "2026-07") == Decimal("50000")


def test_remanent_miesieczny_w_kwartale_wchodzi_do_zaliczki_kwartalnej_raz(conn: sqlite3.Connection):
    """Ręcznie: liniowy, zaliczki kwartalne, start 2026. Przychód 100 000 zł w styczniu. Stany: koniec stycznia
    30 000 zł, lutego 50 000 zł, marca 60 000 zł (remanent początkowy 0 zł). Różnice: sty +30 000, lut +20 000,
    mar +10 000, suma 60 000 zł. Dochód miesięczny: sty 130 000, lut 20 000, mar 10 000; narastająco do marca
    160 000 zł, czyli 100 000 + 60 000: każda różnica weszła raz. Zaliczka narastająco do marca 19 % × 160 000 =
    30 400 zł, płatna w marcu (koniec kwartału). W styczniu i lutym zaliczka bieżąca 0 zł (19 % × 130 000 = 24 700 zł
    i 19 % × 150 000 = 28 500 zł narastająco, nieopłacane)."""
    _profil_kwartalny(conn, "liniowy")
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2025, 12, 31), wartosc=Decimal("0"))
    _przychod(conn, "2026-01", "100000")
    for miesiac, wartosc in (("2026-01", "30000"), ("2026-02", "50000"), ("2026-03", "60000")):
        remanent_miesieczny.zapisz_remanent_miesieczny(conn, miesiac=miesiac, wartosc=Decimal(wartosc))
    korekty = [remanent_miesieczny.korekta_remanentowa_miesiaca(conn, m) for m in ("2026-01", "2026-02", "2026-03")]
    assert korekty == [Decimal("30000"), Decimal("20000"), Decimal("10000")]

    od = date(2026, 1, 1)
    sty = deklaracja.wylicz_narastajaco(conn, "2026-01", "2026-01", od_dzialalnosci=od)
    assert sty.dochod_narastajaco == Decimal("130000")
    assert sty.zaliczka_biezaca == Decimal("0")
    lut = deklaracja.wylicz_narastajaco(conn, "2026-01", "2026-02", od_dzialalnosci=od)
    assert lut.dochod_narastajaco == Decimal("150000")
    assert lut.zaliczka_biezaca == Decimal("0")
    mar = deklaracja.wylicz_narastajaco(conn, "2026-01", "2026-03", od_dzialalnosci=od)
    assert mar.dochod_narastajaco == Decimal("160000")
    assert mar.zaliczka_narastajaco == Decimal("30400")
    assert mar.zaliczka_biezaca == Decimal("30400")


def test_remanent_miesieczny_w_kwartale_wchodzi_do_zaliczki_skali_raz(conn: sqlite3.Connection):
    """Ręcznie, skala: 12 % do 120 000 zł, 32 % powyżej, kwota zmniejszająca podatek 3 600 zł rocznie. Ten sam
    przebieg co test liniowy, dochody narastająco 130 000, 150 000, 160 000 zł. Podatek narastająco: 130 000 zł to
    14 400 + 3 200 − 3 600 = 14 000 zł; 150 000 zł to 14 400 + 9 600 − 3 600 = 20 400 zł; 160 000 zł to
    14 400 + 12 800 − 3 600 = 23 600 zł. Zaliczka kwartalna płatna w marcu: 23 600 zł, w lutym 0 zł."""
    _profil_kwartalny(conn, "skala")
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2025, 12, 31), wartosc=Decimal("0"))
    _przychod(conn, "2026-01", "100000")
    for miesiac, wartosc in (("2026-01", "30000"), ("2026-02", "50000"), ("2026-03", "60000")):
        remanent_miesieczny.zapisz_remanent_miesieczny(conn, miesiac=miesiac, wartosc=Decimal(wartosc))

    od = date(2026, 1, 1)
    sty = deklaracja.wylicz_narastajaco(conn, "2026-01", "2026-01", od_dzialalnosci=od)
    assert sty.dochod_narastajaco == Decimal("130000")
    assert sty.zaliczka_narastajaco == Decimal("14000")
    assert sty.zaliczka_biezaca == Decimal("0")
    lut = deklaracja.wylicz_narastajaco(conn, "2026-01", "2026-02", od_dzialalnosci=od)
    assert lut.dochod_narastajaco == Decimal("150000")
    assert lut.zaliczka_biezaca == Decimal("0")
    mar = deklaracja.wylicz_narastajaco(conn, "2026-01", "2026-03", od_dzialalnosci=od)
    assert mar.dochod_narastajaco == Decimal("160000")
    assert mar.zaliczka_narastajaco == Decimal("23600")
    assert mar.zaliczka_biezaca == Decimal("23600")


def test_zapas_bez_spisu_na_koniec_miesiaca_nie_wchodzi_do_dochodu_narastajacego(conn: sqlite3.Connection):
    """Uwaga 1.3, przykład z uwagi. Ręcznie: remanent początkowy 0 zł, przychód 100 000 zł w styczniu, spis 50 000 zł
    na koniec czerwca, przychód 50 000 zł w sierpniu bez spisu. Dochód narastający: czerwiec 100 000 + 50 000 =
    150 000 zł; lipiec 100 000 zł, bo na koniec lipca nie ma spisu i różnica czerwca nie zostaje; sierpień
    100 000 + 50 000 = 150 000 zł. Zaliczka sierpnia: 19 % × 150 000 zł = 28 500 zł minus 28 500 zł zapłaconych
    (19 000 zł styczeń + 9 500 zł czerwiec) = 0 zł."""
    _firma_z_przychodem_i_poczatkowym(conn)
    _przychod(conn, "2026-08", "50000")
    remanent_miesieczny.zapisz_remanent_miesieczny(conn, miesiac="2026-06", wartosc=Decimal("50000"))

    assert deklaracja.wylicz_narastajaco(conn, "2026-01", "2026-06").dochod_narastajaco == Decimal("150000")
    assert deklaracja.wylicz_narastajaco(conn, "2026-01", "2026-07").dochod_narastajaco == Decimal("100000")
    sierpien = deklaracja.wylicz_narastajaco(conn, "2026-01", "2026-08")
    assert sierpien.dochod_narastajaco == Decimal("150000")
    assert sierpien.zaliczka_biezaca == Decimal("0")


def test_dochod_spolki_wlicza_remanent_raz_i_dzieli_go_wedlug_udzialow(conn: sqlite3.Connection):
    """Uwaga 2.4. Ręcznie: spółka cywilna, remanent początkowy 0 zł, spis 50 000 zł na 30.06, bez przychodów w KPiR.
    Dochód spółki na 30.06 = 50 000 zł, dwóch wspólników po 50 % dostaje po 25 000 zł. Na 31.07 bez spisu różnica to 0 zł.
    Z remanentem rocznym 80 000 zł na 31.12 dochód spółki = 80 000 zł (czerwiec nie dublowany), udział 40 000 zł."""
    _profil_liniowy(conn)
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2025, 12, 31), wartosc=Decimal("0"))
    remanent_miesieczny.zapisz_remanent_miesieczny(conn, miesiac="2026-06", wartosc=Decimal("50000"))

    dochod_czerwiec = podatki_wspolnicy.dochod_spolki_narastajaco(conn, "2026-06")
    assert dochod_czerwiec == Decimal("50000")
    assert dochod_czerwiec * Decimal("0.5") == Decimal("25000")
    assert podatki_wspolnicy.dochod_spolki_narastajaco(conn, "2026-07") == Decimal("0")

    _remanent_koncowy(conn, "2026-12-31", "80000")
    dochod_grudzien = podatki_wspolnicy.dochod_spolki_narastajaco(conn, "2026-12")
    assert dochod_grudzien == Decimal("80000")
    assert dochod_grudzien * Decimal("0.5") == Decimal("40000")


def test_eksport_remanentow_zawiera_spis_miesieczny(conn: sqlite3.Connection, tmp_path):
    """Uwaga 1.4 (eksport). Ręcznie: spis miesięczny 50 000 zł za czerwiec. W `remanenty.csv` jest wiersz `miesieczny`
    z datą spisu 30.06 i kwotą 50000, tak jak wiersze roczne z tabeli `remanent`."""
    _firma_z_przychodem_i_poczatkowym(conn)
    remanent_miesieczny.zapisz_remanent_miesieczny(conn, miesiac="2026-06", wartosc=Decimal("50000"))
    from eliczydlo.kpir import eksport as kpir_eksport

    plik = kpir_eksport.eksportuj_remanenty(conn, tmp_path / "remanenty.csv")
    assert "2026,miesieczny,2026-06-30,50000," in plik.read_text(encoding="utf-8")


def test_jpk_pkpir_wpisuje_spis_miesieczny_do_pkpirspis_bez_zmiany_p2(conn: sqlite3.Connection):
    """Uwaga 1.4 (JPK_PKPiR). Ręcznie: spis miesięczny 50 000 zł na 30.06 idzie do elementu PKPIRSpis (P_5A data,
    P_5B 50000). P_2 nadal czyta tylko spis roczny: 80 000 zł, a nie 130 000 zł."""
    from eliczydlo.jpk import pkpir as jpk_pkpir

    dane = jpk_pkpir.DaneRokuPKPIR(
        rok=2026,
        wiersze=(),
        remanent_poczatkowy=Decimal("0"),
        remanent_koncowy=Decimal("80000"),
        koszty_razem=Decimal("0"),
        dochod=Decimal("180000"),
        spisy_miesieczne=((date(2026, 6, 30), Decimal("50000")),),
    )
    xml = jpk_pkpir.buduj_xml(
        dane, nip="1122003017", kod_urzedu="1435", data_wytworzenia=datetime(2027, 1, 10, 12, 0, 0)
    )
    korzen = etree.fromstring(xml)
    spisy = [e for e in korzen.iter() if etree.QName(e).localname == "PKPIRSpis"]
    assert len(spisy) == 1
    assert spisy[0].findtext("{*}P_5A") == "2026-06-30"
    assert spisy[0].findtext("{*}P_5B") == "50000"
    p2 = [e for e in korzen.iter() if etree.QName(e).localname == "P_2"]
    assert [e.text for e in p2] == ["80000"]


def test_spis_likwidacyjny_w_miesiacu_stanu_zastepuje_stan_miesieczny(conn: sqlite3.Connection):
    """Uwaga 2.6. Ręcznie: remanent początkowy 0 zł, przychód 100 000 zł w styczniu, stan miesięczny za czerwiec
    50 000 zł, potem spis likwidacyjny na 30.06 na 70 000 zł. Spis zastępuje stan czerwca: różnica narastająca
    czerwca to 70 000 zł − 0 zł, nie 50 000 zł ani 120 000 zł. Odczyt roku nie odrzuca wiersza czerwca."""
    _firma_z_przychodem_i_poczatkowym(conn)
    remanent_miesieczny.zapisz_remanent_miesieczny(conn, miesiac="2026-06", wartosc=Decimal("50000"))
    kpir_zamkniecie_roku.zapisz_remanent_koncowy(
        conn,
        2026,
        date(2026, 6, 30),
        Decimal("70000"),
        pozycje=[kpir_model.PozycjaRemanentu("Towar", Decimal("1"), "szt", Decimal("70000"), "remanent")],
        dni_spisu_zakonczenia=frozenset({date(2026, 6, 30)}),
        ze_spisu_zakonczenia=True,
    )

    assert remanent_miesieczny.roznica_narastajaco(conn, "2026-06") == Decimal("70000")
    assert remanent_miesieczny.korekta_remanentowa_miesiaca(conn, "2026-06") == Decimal("70000")


def test_spis_likwidacyjny_przed_pozniejszym_stanem_odmawia_przed_zapisem(conn: sqlite3.Connection):
    """Uwaga 2.6, druga połowa. Ręcznie: stan miesięczny za sierpień 40 000 zł, potem spis na 30.06. Program odmawia
    przed zapisem: wiersza remanentu końcowego nie ma, a odmowa podaje drogę wycofania sierpnia."""
    _firma_z_przychodem_i_poczatkowym(conn)
    remanent_miesieczny.zapisz_remanent_miesieczny(conn, miesiac="2026-08", wartosc=Decimal("40000"))
    with pytest.raises(KpirError) as blad:
        kpir_zamkniecie_roku.zapisz_remanent_koncowy(
            conn,
            2026,
            date(2026, 6, 30),
            Decimal("70000"),
            pozycje=[kpir_model.PozycjaRemanentu("Towar", Decimal("1"), "szt", Decimal("70000"), "remanent")],
            dni_spisu_zakonczenia=frozenset({date(2026, 6, 30)}),
            ze_spisu_zakonczenia=True,
        )
    assert blad.value.kod == "kpir.remanent_miesieczny_pozniejszy"
    assert "kpir remanent-miesieczny-wycofaj --miesiac 2026-08 --potwierdzam" in str(blad.value)
    assert conn.execute("SELECT COUNT(*) FROM remanent WHERE typ = 'koncowy'").fetchone()[0] == 0


def test_spis_koncowy_w_czerwcu_niesie_roznice_do_konca_roku(conn: sqlite3.Connection):
    """Uwaga N1. Ręcznie: remanent początkowy 50 000 zł, przychód 100 000 zł w czerwcu, spis końcowy (likwidacja)
    0 zł na 30.06. Różnica 0 − 50 000 = −50 000 zł od czerwca zostaje w dochodzie narastającym do końca roku.
    Czerwiec: dochód 100 000 − 50 000 = 50 000 zł, zaliczka narastająco 19 % × 50 000 = 9 500 zł, bieżąca 9 500 zł.
    Lipiec bez przychodu: dochód narastający nadal 50 000 zł, zaliczka 0 zł. Grudzień: 50 000 zł, zaliczka 0 zł."""
    _profil_liniowy(conn)
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2025, 12, 31), wartosc=Decimal("50000"))
    _przychod(conn, "2026-06", "100000")
    _remanent_koncowy(conn, "2026-06-30", "0")

    czerwiec = deklaracja.wylicz_narastajaco(conn, "2026-01", "2026-06")
    assert czerwiec.dochod == Decimal("50000")
    assert czerwiec.dochod_narastajaco == Decimal("50000")
    assert czerwiec.zaliczka_narastajaco == Decimal("9500")
    assert czerwiec.zaliczka_biezaca == Decimal("9500")

    lipiec = deklaracja.wylicz_narastajaco(conn, "2026-01", "2026-07")
    assert lipiec.dochod == Decimal("0")
    assert lipiec.dochod_narastajaco == Decimal("50000")
    assert lipiec.zaliczka_biezaca == Decimal("0")

    grudzien = deklaracja.wylicz_narastajaco(conn, "2026-01", "2026-12")
    assert grudzien.dochod_narastajaco == Decimal("50000")
    assert grudzien.zaliczka_biezaca == Decimal("0")


def test_spis_koncowy_w_czerwcu_niesie_roznice_w_dochodzie_spolki(conn: sqlite3.Connection):
    """Uwaga N1, spółka cywilna. Ręcznie: te same liczby co wyżej. Dochód spółki = przychód 100 000 zł − różnica
    50 000 zł = 50 000 zł w czerwcu, w lipcu i w grudniu (spis końcowy niesie różnicę do końca roku)."""
    _profil_liniowy(conn)
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2025, 12, 31), wartosc=Decimal("50000"))
    _przychod(conn, "2026-06", "100000")
    _remanent_koncowy(conn, "2026-06-30", "0")

    assert podatki_wspolnicy.dochod_spolki_narastajaco(conn, "2026-06") == Decimal("50000")
    assert podatki_wspolnicy.dochod_spolki_narastajaco(conn, "2026-07") == Decimal("50000")
    assert podatki_wspolnicy.dochod_spolki_narastajaco(conn, "2026-12") == Decimal("50000")


def test_spisy_roku_pomijaja_miesiac_remanentu_koncowego(conn: sqlite3.Connection):
    """Uwaga N3. Ręcznie: remanent początkowy 0 zł, przychód 100 000 zł w styczniu, spisy miesięczne 50 000 zł na 31.03
    i na 30.06. Spis likwidacyjny na 30.06 na 70 000 zł zastępuje stan czerwca. Do JPK (`PKPIRSpis`) idzie tylko spis
    z 31.03 na 50 000 zł; spis z 30.06 stoi w P_2 (70 000 zł) i nie może być drugi raz obok niego. Przed poprawką
    lista miała 30.06 = 50 000 zł obok P_2 = 70 000 zł."""
    _firma_z_przychodem_i_poczatkowym(conn)
    remanent_miesieczny.zapisz_remanent_miesieczny(conn, miesiac="2026-03", wartosc=Decimal("50000"))
    remanent_miesieczny.zapisz_remanent_miesieczny(conn, miesiac="2026-06", wartosc=Decimal("50000"))
    kpir_zamkniecie_roku.zapisz_remanent_koncowy(
        conn,
        2026,
        date(2026, 6, 30),
        Decimal("70000"),
        pozycje=[kpir_model.PozycjaRemanentu("Towar", Decimal("1"), "szt", Decimal("70000"), "remanent")],
        dni_spisu_zakonczenia=frozenset({date(2026, 6, 30)}),
        ze_spisu_zakonczenia=True,
    )

    assert kpir_zamkniecie_roku.wartosc_remanentu(conn, 2026, "koncowy") == Decimal("70000")
    assert remanent_miesieczny.spisy_roku(conn, 2026) == ((date(2026, 3, 31), Decimal("50000")),)


def test_zapis_kwoty_z_wiecej_niz_dwoma_miejscami_po_przecinku_odmawia(conn: sqlite3.Connection):
    """Uwaga N5. Ręcznie: 50 000,005 zł nie jest kwotą w groszach. Kwota idzie do P_5B w JPK_PKPiR, więc trzecie miejsce
    po przecinku zablokowałoby plik na stałe. Odmowa przed zapisem: brak wiersza i brak wpisu w dzienniku. 50 000,50 zł jest
    dopuszczalne i zapisuje się jako 50000.50."""
    _firma_z_przychodem_i_poczatkowym(conn)
    with pytest.raises(KpirError) as blad:
        remanent_miesieczny.zapisz_remanent_miesieczny(conn, miesiac="2026-06", wartosc=Decimal("50000.005"))
    assert blad.value.kod == "kpir.remanent_wiecej_niz_grosze"
    assert remanent_miesieczny.zapisane_miesiace(conn, 2026) == []
    assert conn.execute("SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'remanent_miesieczny'").fetchone()[0] == 0

    remanent_miesieczny.zapisz_remanent_miesieczny(conn, miesiac="2026-06", wartosc=Decimal("50000.50"))
    assert remanent_miesieczny.zapisane_miesiace(conn, 2026) == [("2026-06", "50000.50")]


def test_remanent_roczny_z_wiecej_niz_dwoma_miejscami_po_przecinku_odmawia(conn: sqlite3.Connection):
    """Remanent początkowy i końcowy idą do P_1 i P_2 w JPK_PKPiR, więc 100,005 zł odmawia przed zapisem wiersza."""
    _firma_z_przychodem_i_poczatkowym(conn)
    przed = conn.execute("SELECT COUNT(*) FROM remanent").fetchone()[0]
    with pytest.raises(ValueError, match="dwa miejsca po przecinku"):
        kpir_model.zapisz_remanent_poczatkowy(
            conn, rok=2027, data_spisu=date(2026, 12, 31), wartosc=Decimal("100.005")
        )
    with pytest.raises(ValueError, match="dwa miejsca po przecinku"):
        kpir_zamkniecie_roku.zapisz_remanent_koncowy(conn, 2026, date(2026, 12, 31), Decimal("100.005"))
    assert conn.execute("SELECT COUNT(*) FROM remanent").fetchone()[0] == przed
