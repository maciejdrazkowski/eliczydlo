"""Metoda kasowa VAT po stronie sprzedaży (art. 21 ust. 1 ustawy o VAT).

Liczby policzone ręcznie z przepisu:
- faktura netto 10 000,00 zł, VAT 2 300,00 zł, brutto 12 300,00 zł (stawka 23 %);
- zapłata częściowa 4 000,00 zł brutto: VAT = 2 300 × 4 000 / 12 300 = 747,967… → 747,97 zł,
  netto = 10 000 × 4 000 / 12 300 = 3 252,03 zł (sumuje się do 4 000,00 zł; 4 000 / 1,23 = 3 252,03);
- reszta po zapłacie: VAT 2 300,00 − 747,97 = 1 552,03 zł, netto 10 000,00 − 3 252,03 = 6 747,97 zł;
- 180. dzień od 15.03.2027 (art. 21 ust. 1 pkt 2): 15.03 + 180 dni = 11.09.2027.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import NieprawidloweDaneError, PodatkiError
from eliczydlo.core import db
from eliczydlo.podatki import rejestr_regul
from eliczydlo.podatki import vat_kasowy
from tests.stare_fikstury import oznacz_podmiot

NETTO = Decimal("10000.00")
VAT = Decimal("2300.00")
WYKONANIE = date(2027, 3, 15)


def _faktura(netto=NETTO, vat=VAT):
    return {"k_19": netto, "k_20": vat}


def test_dzien_180_od_15_03_2027_to_11_09_2027():
    assert vat_kasowy.dzien_180(WYKONANIE) == date(2027, 9, 11)


def test_regula_180_dni_czytana_z_rejestru():
    assert rejestr_regul.wartosc(rejestr_regul.VAT_DNI_KASOWA_NABYWCA_NIECZYNNY, WYKONANIE) == 180


def test_przypadek_1_zaplata_4000_daje_k19_i_k20_proporcjonalnie():
    # Nabywca czynny (pkt 1): obowiązek z dniem zapłaty, bez limitu 180 dni.
    zdarzenia = vat_kasowy.rozloz(
        _faktura(), [(date(2027, 5, 10), Decimal("4000.00"))],
        data_wykonania=WYKONANIE, czynny_nabywca=True,
    )
    assert len(zdarzenia) == 1
    assert zdarzenia[0].okres == "2027-05"
    assert zdarzenia[0].kwoty == {"k_19": Decimal("3252.03"), "k_20": Decimal("747.97")}


def test_przypadek_1_nabywca_niezarejestrowany_tez_placi_w_maju_bo_zaplata_przed_180():
    zdarzenia = vat_kasowy.rozloz(
        _faktura(), [(date(2027, 5, 10), Decimal("4000.00"))],
        data_wykonania=WYKONANIE, czynny_nabywca=False,
    )
    assert [z.okres for z in zdarzenia] == ["2027-05", "2027-09"]
    assert zdarzenia[0].kwoty == {"k_19": Decimal("3252.03"), "k_20": Decimal("747.97")}
    # Reszta idzie w dniu 180. i sumuje się do faktury co do grosza.
    assert zdarzenia[1].kwoty == {"k_19": Decimal("6747.97"), "k_20": Decimal("1552.03")}
    assert zdarzenia[1].data == date(2027, 9, 11)
    suma = sum((z.brutto for z in zdarzenia), Decimal("0"))
    assert suma == Decimal("12300.00")


def test_przypadek_1_zaplata_w_dwoch_czesciach_po_zaokragleniu_sumuje_sie_do_faktury():
    zdarzenia = vat_kasowy.rozloz(
        _faktura(), [(date(2027, 5, 10), Decimal("4000.00")), (date(2027, 6, 2), Decimal("8300.00"))],
        data_wykonania=WYKONANIE, czynny_nabywca=True,
    )
    assert [z.okres for z in zdarzenia] == ["2027-05", "2027-06"]
    assert zdarzenia[1].kwoty == {"k_19": Decimal("6747.97"), "k_20": Decimal("1552.03")}
    assert sum((z.kwoty["k_20"] for z in zdarzenia), Decimal("0")) == VAT


def test_przypadek_2_nabywca_niezarejestrowany_bez_zaplaty_pelny_vat_w_dniu_180():
    zdarzenia = vat_kasowy.rozloz(
        _faktura(), [], data_wykonania=WYKONANIE, czynny_nabywca=False,
    )
    assert len(zdarzenia) == 1
    assert zdarzenia[0].data == date(2027, 9, 11)
    assert zdarzenia[0].okres == "2027-09"
    assert zdarzenia[0].kwoty == {"k_19": NETTO, "k_20": VAT}


def test_przypadek_2_czynny_nabywca_bez_zaplaty_nie_ma_obowiazku_bo_limitu_nie_ma():
    assert vat_kasowy.rozloz(_faktura(), [], data_wykonania=WYKONANIE, czynny_nabywca=True) == ()


def test_zaplata_po_180_dniu_nie_daje_obowiazku_dla_nabywcy_niezarejestrowanego():
    zdarzenia = vat_kasowy.rozloz(
        _faktura(), [(date(2027, 10, 1), Decimal("12300.00"))],
        data_wykonania=WYKONANIE, czynny_nabywca=False,
    )
    assert [z.data for z in zdarzenia] == [date(2027, 9, 11)]
    assert zdarzenia[0].kwoty == {"k_19": NETTO, "k_20": VAT}


def test_nadplata_to_odmowa_a_nie_zdarzenie():
    with pytest.raises(NieprawidloweDaneError) as blad:
        vat_kasowy.rozloz(
            _faktura(), [(date(2027, 5, 10), Decimal("13000.00"))],
            data_wykonania=WYKONANIE, czynny_nabywca=True,
        )
    assert blad.value.kod == "podatki.vat_kasowy_nadplata"


def test_przypadek_4_sprzedaz_roku_poprzedniego_ponad_limit_odmawia_wyboru_metody(tmp_path, monkeypatch):
    from datetime import date as _data

    from eliczydlo.kursy import nbp
    from tests.stare_fikstury import oznacz_podmiot

    monkeypatch.setattr(nbp, "_dzis", lambda: _data(2027, 6, 1))
    conn = db.polacz(tmp_path / "test.db")
    db.migruj(conn)
    oznacz_podmiot(conn)
    # Kurs 4,30 zł za euro na 2027 r. (potwierdzony wpis z dnia kursu 1.10.2026): limit 8 600 000 zł.
    conn.execute(
        "INSERT INTO maly_podatnik_kurs (rok, dzien_kursu, kurs, tabela, data_publikacji) "
        "VALUES (2027, '2026-10-01', '4.30', '193/A/NBP/2026', '2026-10-01')"
    )
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.execute(
        "INSERT INTO rejestr_vat_sprzedaz (okres, faktura_sprzedazy_id, nr_kontrahenta, "
        "nazwa_kontrahenta, dowod_sprzedazy, data_wystawienia, k_19, k_20) "
        "VALUES ('2026-06', 1, '1234563218', 'Kontrahent', 'FV/2026/1', '2026-06-10', "
        "'7000000.00', '1610000.01')"
    )
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        with pytest.raises(PodatkiError) as blad:
            vat_kasowy.wymagaj_maly_podatnik_kasowa(conn, rok=2027)
        assert blad.value.kod == "podatki.vat_kasowy_nie_maly_podatnik"
        assert "art. 2 pkt 25" in str(blad.value)
    finally:
        conn.close()


def test_przypadek_4_sprzedaz_w_limicie_nie_odmawia(tmp_path, monkeypatch):
    from datetime import date as _data

    from eliczydlo.kursy import nbp
    from tests.stare_fikstury import oznacz_podmiot

    monkeypatch.setattr(nbp, "_dzis", lambda: _data(2027, 6, 1))
    conn = db.polacz(tmp_path / "test.db")
    db.migruj(conn)
    oznacz_podmiot(conn)
    conn.execute(
        "INSERT INTO maly_podatnik_kurs (rok, dzien_kursu, kurs, tabela, data_publikacji) "
        "VALUES (2027, '2026-10-01', '4.30', '193/A/NBP/2026', '2026-10-01')"
    )
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.execute(
        "INSERT INTO rejestr_vat_sprzedaz (okres, faktura_sprzedazy_id, nr_kontrahenta, "
        "nazwa_kontrahenta, dowod_sprzedazy, data_wystawienia, k_19, k_20) "
        "VALUES ('2026-06', 1, '1234563218', 'Kontrahent', 'FV/2026/1', '2026-06-10', "
        "'7000000.00', '1500000.00')"
    )
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        vat_kasowy.wymagaj_maly_podatnik_kasowa(conn, rok=2027)
    finally:
        conn.close()


def test_wiersze_okresu_dziela_fakture_na_czesci_z_zaplat_i_180_dnia(tmp_path):
    # Faktura 7: netto 10 000 zł, VAT 2 300 zł, nabywca niezarejestrowany. Zapłata 4 000 zł
    # 10.05.2027 idzie do maja; reszta 8 300 zł do rozliczenia w dniu 180. (11.09.2027).
    conn = db.polacz(tmp_path / "test.db")
    db.migruj(conn)
    oznacz_podmiot(conn)
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.execute(
        "INSERT INTO rejestr_vat_sprzedaz (okres, faktura_sprzedazy_id, nr_kontrahenta, "
        "nazwa_kontrahenta, dowod_sprzedazy, data_wystawienia, data_sprzedazy, k_19, k_20, "
        "kasowa, nabywca_czynny) VALUES ('2027-03', 7, 'BRAK', 'Osoba prywatna', 'FV/2027/7', "
        "'2027-03-15', '2027-03-15', '10000.00', '2300.00', 1, 0)"
    )
    conn.execute(
        "INSERT INTO vat_kasowy_zaplata (faktura_sprzedazy_id, data_zaplaty, kwota_brutto) "
        "VALUES (7, '2027-05-10', '4000.00')"
    )
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        maj = vat_kasowy.wiersze_okresu(conn, "2027-05")
        assert [kwoty for _, kwoty in maj] == [{"k_19": Decimal("3252.03"), "k_20": Decimal("747.97")}]
        assert maj[0][0]["dowod_sprzedazy"] == "FV/2027/7"
        assert vat_kasowy.wiersze_okresu(conn, "2027-06") == []
        wrzesien = vat_kasowy.wiersze_okresu(conn, "2027-09")
        assert [kwoty for _, kwoty in wrzesien] == [{"k_19": Decimal("6747.97"), "k_20": Decimal("1552.03")}]
    finally:
        conn.close()


def test_nadplata_w_rozkladzie_nazywa_fakture_zeby_mozna_ja_poprawic(tmp_path):
    # Brutto 12 300,00 zł (netto 10 000 + VAT 2 300). Dwie zapłaty po 6 500 zł i 6 500 zł to 13 000 zł: nadpłata
    # 700 zł. Odmowa blokuje JPK za wszystkie okresy, więc komunikat musi podać numer faktury.
    conn = db.polacz(tmp_path / "test.db")
    db.migruj(conn)
    oznacz_podmiot(conn)
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.execute(
        "INSERT INTO rejestr_vat_sprzedaz (okres, faktura_sprzedazy_id, nr_kontrahenta, "
        "nazwa_kontrahenta, dowod_sprzedazy, data_wystawienia, data_sprzedazy, k_19, k_20, "
        "kasowa, nabywca_czynny) VALUES ('2027-03', 7, 'BRAK', 'Osoba prywatna', 'FV/2027/7', "
        "'2027-03-15', '2027-03-15', '10000.00', '2300.00', 1, 1)"
    )
    conn.execute(
        "INSERT INTO vat_kasowy_zaplata (faktura_sprzedazy_id, data_zaplaty, kwota_brutto) "
        "VALUES (7, '2027-05-10', '6500.00'), (7, '2027-06-10', '6500.00')"
    )
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        with pytest.raises(NieprawidloweDaneError) as blad:
            vat_kasowy.wiersze_okresu(conn, "2027-05")
        assert blad.value.kod == "podatki.vat_kasowy_nadplata"
        assert str(blad.value).startswith("Faktura FV/2027/7: ")
    finally:
        conn.close()


def test_wiersz_kasowy_z_np_I_odmawia_zamiast_zgubic_kwoty(tmp_path):
    # Faktura z np I na metodzie kasowej (sprzed odmowy przy wystawianiu): 1 000 zł w K_11, zapłacone 10.05.2027.
    # Metoda kasowa nie rozkłada K_11, więc `calosc` = 0 i zapłata wypadłaby z JPK po cichu. Program odmawia.
    conn = db.polacz(tmp_path / "test.db")
    db.migruj(conn)
    oznacz_podmiot(conn)
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.execute(
        "INSERT INTO rejestr_vat_sprzedaz (okres, faktura_sprzedazy_id, nr_kontrahenta, "
        "nazwa_kontrahenta, dowod_sprzedazy, data_wystawienia, data_sprzedazy, k_11, "
        "kasowa, nabywca_czynny) VALUES ('2027-03', 8, 'BRAK', 'Kontrahent UE', 'FV/2027/8', "
        "'2027-03-15', '2027-03-15', '1000.00', 1, 0)"
    )
    conn.execute(
        "INSERT INTO vat_kasowy_zaplata (faktura_sprzedazy_id, data_zaplaty, kwota_brutto) "
        "VALUES (8, '2027-05-10', '1000.00')"
    )
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        with pytest.raises(NieprawidloweDaneError) as blad:
            vat_kasowy.wiersze_okresu(conn, "2027-05")
        assert blad.value.kod == "podatki.vat_kasowy_stawka"
    finally:
        conn.close()


def test_utrata_metody_kasowej_w_trakcie_roku_od_miesiaca_po_kwartale(tmp_path, monkeypatch):
    """Sprzedaż 2027 r. w maju (II kwartał): 7 000 000,00 zł netto + 1 610 000,01 zł VAT = 8 610 000,01 zł brutto.
    Limit 2 000 000 euro × kurs 4,30 = 8 600 000 zł, więc II kwartał przekracza limit. Art. 21 ust. 4: metody kasowej
    nie stosuje się od rozliczenia za miesiąc po kwartale przekroczenia, czyli od lipca. Dzień w maju przechodzi,
    10.07.2027 odmawia."""
    from datetime import date as _data

    from eliczydlo.kursy import nbp
    from tests.stare_fikstury import oznacz_podmiot

    monkeypatch.setattr(nbp, "_dzis", lambda: _data(2027, 6, 1))
    conn = db.polacz(tmp_path / "test.db")
    db.migruj(conn)
    oznacz_podmiot(conn)
    conn.execute(
        "INSERT INTO maly_podatnik_kurs (rok, dzien_kursu, kurs, tabela, data_publikacji) "
        "VALUES (2027, '2026-10-01', '4.30', '193/A/NBP/2026', '2026-10-01')"
    )
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.execute(
        "INSERT INTO rejestr_vat_sprzedaz (okres, faktura_sprzedazy_id, nr_kontrahenta, "
        "nazwa_kontrahenta, dowod_sprzedazy, data_wystawienia, k_19, k_20) "
        "VALUES ('2027-05', 1, '1234563218', 'Kontrahent', 'FV/2027/1', '2027-05-10', "
        "'7000000.00', '1610000.01')"
    )
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        vat_kasowy.wymagaj_nie_przekroczono_w_roku(conn, dzien=date(2027, 5, 20))
        with pytest.raises(PodatkiError) as blad:
            vat_kasowy.wymagaj_nie_przekroczono_w_roku(conn, dzien=date(2027, 7, 10))
        assert blad.value.kod == "podatki.vat_kasowy_utrata_w_roku"
    finally:
        conn.close()
