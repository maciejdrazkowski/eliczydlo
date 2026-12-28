"""Testy `bank.csv_import`.

Bank nieznany (brak realnego wyciągu CSV) — format
kolumn jest więc parametryzowalny (`ProfilCSV`); testy sprawdzają zarówno
profil domyślny, jak i błędy jawne przy nierozpoznanym nagłówku/wierszu."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bank import csv_import as bcsv
from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.uslugi import bank as uslugi_bank
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot

CSV_DOMYSLNY = (
    "Data operacji;Data księgowania;Opis operacji;Kwota;Saldo po operacji;"
    "Nazwa kontrahenta;Rachunek kontrahenta;Nr referencyjny\n"
    "2026-09-01;2026-09-01;Zaplata FV/2026/1;1230,00;11230,00;"
    "Kontrahent Sp. z o.o.;PL61109010140000071219812874;REF001\n"
    "2026-09-03;2026-09-03;Czynsz za biuro;-500,00;10730,00;"
    "Wynajmujacy;PL00000000000000000000000000;REF002\n"
)


def test_parsuje_profil_domyslny_dwa_wiersze():
    pozycje = bcsv.parsuj(CSV_DOMYSLNY, "wyciag.csv", rachunek_wlasny_domyslny="PL0")
    assert len(pozycje) == 2
    assert pozycje[0].kwota == Decimal("1230.00")
    assert pozycje[0].saldo_po == Decimal("11230.00")
    assert pozycje[0].kontrahent_nazwa == "Kontrahent Sp. z o.o."
    assert pozycje[0].nr_referencyjny_banku == "REF001"
    assert pozycje[1].kwota == Decimal("-500.00")


def test_typ_zrodla_ustawiony_na_csv():
    pozycje = bcsv.parsuj(CSV_DOMYSLNY, "wyciag.csv", rachunek_wlasny_domyslny="PL0")
    assert all(p.typ_zrodla == "csv" for p in pozycje)


def test_rachunek_wlasny_domyslny_gdy_brak_kolumny_w_pliku():
    pozycje = bcsv.parsuj(CSV_DOMYSLNY, "wyciag.csv", rachunek_wlasny_domyslny="PL99999999999999999999999999")
    assert all(p.rachunek_wlasny == "PL99999999999999999999999999" for p in pozycje)


def test_brak_rachunku_wlasnego_rzuca_blad_jawny():
    with pytest.raises(NieprawidloweDaneError, match="rachunku własnego") as exc_info:
        bcsv.parsuj(CSV_DOMYSLNY, "wyciag.csv")
    # Osobny kod, żeby okno i strona mogły wskazać brak rachunku bez czytania treści komunikatu.
    assert exc_info.value.kod == "bank.csv_brak_rachunku"


def test_nieznany_naglowek_rzuca_wyjatek_z_lista_brakujacych_kolumn():
    zly_naglowek = "Kolumna A;Kolumna B\nx;y\n"
    with pytest.raises(NieprawidloweDaneError) as exc_info:
        bcsv.parsuj(zly_naglowek, "wyciag.csv")
    assert exc_info.value.kod == "bank.csv_nieznany_naglowek"
    komunikat = str(exc_info.value)
    assert "Data operacji" in komunikat
    assert "Kolumna A" in komunikat  # kolumny faktycznie znalezione wymienione też


def test_blad_kwoty_w_wierszu_ma_numer_wiersza_i_tresc():
    zly_wiersz = CSV_DOMYSLNY.replace("1230,00", "NIE-LICZBA")
    with pytest.raises(NieprawidloweDaneError) as exc_info:
        bcsv.parsuj(zly_wiersz, "wyciag.csv", rachunek_wlasny_domyslny="PL00000000000000000000000000")
    assert exc_info.value.kod == "bank.csv_zly_wiersz"
    komunikat = str(exc_info.value)
    assert "Wiersz 2" in komunikat
    assert "NIE-LICZBA" in komunikat


def test_blad_daty_w_wierszu_jest_jawny():
    zly_wiersz = CSV_DOMYSLNY.replace("2026-09-01;2026-09-01", "31-13-2026;31-13-2026")
    with pytest.raises(NieprawidloweDaneError, match="Wiersz 2"):
        bcsv.parsuj(zly_wiersz, "wyciag.csv", rachunek_wlasny_domyslny="PL00000000000000000000000000")


def test_wariant_dwukolumnowy_wplyw_wyplyw():
    profil = bcsv.ProfilCSV(
        nazwa="dwukolumnowy",
        kolumna_data_waluty="Data",
        kolumna_opis="Opis",
        kolumna_kwota_wplyw="Uznanie",
        kolumna_kwota_wyplyw="Obciazenie",
        separator=";",
    )
    tresc = "Data;Opis;Uznanie;Obciazenie\n2026-09-01;Wplata;1000,00;\n2026-09-02;Wyplata;;250,00\n"
    pozycje = bcsv.parsuj(tresc, "wyciag.csv", profil=profil, rachunek_wlasny_domyslny="PL0")
    assert pozycje[0].kwota == Decimal("1000.00")
    assert pozycje[1].kwota == Decimal("-250.00")


def test_profil_z_obiema_kwotami_i_jedna_kwota_rzuca_blad_konfiguracji():
    with pytest.raises(ValueError, match="ALBO"):
        bcsv.ProfilCSV(
            nazwa="zle",
            kolumna_data_waluty="Data",
            kolumna_opis="Opis",
            kolumna_kwota="Kwota",
            kolumna_kwota_wplyw="Uznanie",
        )


def test_profil_bez_zadnej_kwoty_rzuca_blad_konfiguracji():
    with pytest.raises(ValueError, match="ALBO"):
        bcsv.ProfilCSV(nazwa="zle", kolumna_data_waluty="Data", kolumna_opis="Opis")


def test_wiersz_z_obiema_kwotami_naraz_jest_niejednoznaczny():
    profil = bcsv.ProfilCSV(
        nazwa="dwukolumnowy",
        kolumna_data_waluty="Data",
        kolumna_opis="Opis",
        kolumna_kwota_wplyw="Uznanie",
        kolumna_kwota_wyplyw="Obciazenie",
    )
    tresc = "Data;Opis;Uznanie;Obciazenie\n2026-09-01;Cos;100,00;50,00\n"
    with pytest.raises(NieprawidloweDaneError, match="niejednoznaczne"):
        bcsv.parsuj(tresc, "wyciag.csv", profil=profil, rachunek_wlasny_domyslny="PL0")


def test_kodowanie_utf8_bom():
    tresc_bom = CSV_DOMYSLNY.encode("utf-8-sig")
    pozycje = bcsv.parsuj(tresc_bom, "wyciag.csv", rachunek_wlasny_domyslny="PL0")
    assert len(pozycje) == 2


def test_kwota_anglosaska_przy_formacie_przecinkowym_jest_odmowa():
    # "1,234.56" (przecinek jako separator tysięcy, kropka jako dziesiętny —
    # konwencja anglosaska) przy zadeklarowanym `format_kwoty_przecinek=True`
    # (PL: przecinek dziesiętny) kiedyś dawało CICHO błędny wynik
    # (Decimal("1.23456") — mniej o trzy rzędy wielkości). Ma być odmowa
    # jawna, wskazująca wiersz i wartość.
    zly_wiersz = CSV_DOMYSLNY.replace("1230,00", "1,234.56")
    with pytest.raises(NieprawidloweDaneError) as exc_info:
        bcsv.parsuj(zly_wiersz, "wyciag.csv", rachunek_wlasny_domyslny="PL00000000000000000000000000")
    komunikat = str(exc_info.value)
    assert "Wiersz 2" in komunikat
    assert "1,234.56" in komunikat


def test_kwota_z_kropka_bez_przecinka_przy_formacie_przecinkowym_jest_odmowa():
    # Sama kropka bez żadnego przecinka, przy zadeklarowanym formacie
    # przecinkowym, jest niejednoznaczna (separator tysięcy czy dziesiętny?)
    # — odmowa, nie zgadywanie.
    zly_wiersz = CSV_DOMYSLNY.replace("1230,00", "1234.56")
    with pytest.raises(NieprawidloweDaneError) as exc_info:
        bcsv.parsuj(zly_wiersz, "wyciag.csv", rachunek_wlasny_domyslny="PL00000000000000000000000000")
    komunikat = str(exc_info.value)
    assert "Wiersz 2" in komunikat
    assert "1234.56" in komunikat


def test_kwota_z_wieloma_przecinkami_przy_formacie_przecinkowym_jest_odmowa():
    zly_wiersz = CSV_DOMYSLNY.replace("1230,00", "1,23,456")
    with pytest.raises(NieprawidloweDaneError) as exc_info:
        bcsv.parsuj(zly_wiersz, "wyciag.csv", rachunek_wlasny_domyslny="PL00000000000000000000000000")
    assert "Wiersz 2" in str(exc_info.value)


def test_kwota_z_separatorem_tysiecy_kropka_i_przecinkiem_dziesietnym_nadal_dziala():
    # Regresja: legalna wartość formatu przecinkowego z separatorem tysięcy
    # (kropka PRZED przecinkiem) ma przechodzić bez zmian.
    z_separatorem_tysiecy = CSV_DOMYSLNY.replace("1230,00", "1.234,56")
    pozycje = bcsv.parsuj(z_separatorem_tysiecy, "wyciag.csv", rachunek_wlasny_domyslny="PL0")
    assert pozycje[0].kwota == Decimal("1234.56")


def test_kwota_prostego_formatu_przecinkowego_bez_separatora_tysiecy_nadal_dziala():
    # Regresja podstawowa: "1230,00" (bez separatora tysięcy) — dokładnie
    # to, co już sprawdza `test_parsuje_profil_domyslny_dwa_wiersze`, ale
    # wprost obok nowych testów odmowy, żeby posiadanie ich razem było
    # oczywiste na pierwszy rzut oka.
    pozycje = bcsv.parsuj(CSV_DOMYSLNY, "wyciag.csv", rachunek_wlasny_domyslny="PL0")
    assert pozycje[0].kwota == Decimal("1230.00")
    assert pozycje[1].kwota == Decimal("-500.00")


def test_wiersz_podsumowania_krotszy_niz_naglowek_jest_odmowa_z_numerem_wiersza():
    # Wiersz "Saldo końcowe;1000,00" to 2 pola przy 8 kolumnach nagłówka, czyli wiersz 4
    # (nagłówek = 1, dwa wiersze danych = 2 i 3). Dawniej kończyło się AttributeError.
    tresc = CSV_DOMYSLNY + "Saldo końcowe;1000,00\n"
    with pytest.raises(NieprawidloweDaneError) as exc_info:
        bcsv.parsuj(tresc, "wyciag.csv", rachunek_wlasny_domyslny="PL0")
    assert exc_info.value.kod == "bank.csv_zly_wiersz"
    assert "Wiersz 4" in str(exc_info.value)


def test_wiersz_z_nadmiarowym_polem_jest_odmowa_a_nie_cicho_ignorowany():
    # Niezacytowany średnik w opisie daje 9 pól przy 8 kolumnach: program ma odmówić,
    # a nie zgubić pole pod kluczem None.
    tresc = CSV_DOMYSLNY.replace("REF001\n", "REF001;NADMIAR\n")
    with pytest.raises(NieprawidloweDaneError) as exc_info:
        bcsv.parsuj(tresc, "wyciag.csv", rachunek_wlasny_domyslny="PL0")
    assert exc_info.value.kod == "bank.csv_zly_wiersz"
    assert "Wiersz 2" in str(exc_info.value)


def test_wariant_dwukolumnowy_ujemna_kwota_w_kolumnie_wyplywu_jest_odmowa():
    # Obciążenie -250,00 w kolumnie wypływu: bez odmowy wyszłoby wpływ 0 - (-250) = +250,00.
    profil = bcsv.ProfilCSV(
        nazwa="dwukolumnowy",
        kolumna_data_waluty="Data",
        kolumna_opis="Opis",
        kolumna_kwota_wplyw="Uznanie",
        kolumna_kwota_wyplyw="Obciazenie",
    )
    tresc = "Data;Opis;Uznanie;Obciazenie\n2026-09-02;Wyplata;;-250,00\n"
    with pytest.raises(NieprawidloweDaneError, match="ujemna") as exc_info:
        bcsv.parsuj(tresc, "wyciag.csv", profil=profil, rachunek_wlasny_domyslny="PL0")
    assert "Wiersz 2" in str(exc_info.value)


def test_profil_bez_sekcji_to_profil_domyslny():
    assert bcsv.profil_z_sekcji(None) is bcsv.PROFIL_DOMYSLNY


def test_profil_z_sekcji_zamienia_nazwy_kolumn_na_profil():
    profil = bcsv.profil_z_sekcji(
        {
            "kolumna_data_waluty": "Data",
            "kolumna_opis": "Opis",
            "kolumna_kwota_wplyw": "Uznanie",
            "kolumna_kwota_wyplyw": "Obciazenie",
            "format_kwoty_przecinek": False,
        }
    )
    assert profil.kolumna_kwota is None
    assert profil.kolumna_kwota_wyplyw == "Obciazenie"
    assert profil.format_kwoty_przecinek is False
    tresc = "Data;Opis;Uznanie;Obciazenie\n2026-09-01;Wplata;1000.50;\n2026-09-02;Wyplata;;250.25\n"
    pozycje = bcsv.parsuj(tresc, "wyciag.csv", profil=profil, rachunek_wlasny_domyslny="PL0")
    assert [p.kwota for p in pozycje] == [Decimal("1000.50"), Decimal("-250.25")]


def test_profil_z_sekcji_nieznany_klucz_jest_odmowa_z_nazwa_klucza():
    with pytest.raises(NieprawidloweDaneError, match="kolumna_kwotaa") as exc_info:
        bcsv.profil_z_sekcji(
            {"kolumna_data_waluty": "Data", "kolumna_opis": "Opis", "kolumna_kwota": "Kwota", "kolumna_kwotaa": "X"}
        )
    assert exc_info.value.kod == "bank.csv_profil"


def test_profil_z_sekcji_bez_kolumny_opisu_jest_odmowa():
    with pytest.raises(NieprawidloweDaneError, match="kolumna_opis") as exc_info:
        bcsv.profil_z_sekcji({"kolumna_data_waluty": "Data", "kolumna_kwota": "Kwota"})
    assert exc_info.value.kod == "bank.csv_profil"


def test_profil_z_sekcji_zly_typ_przecinka_jest_odmowa():
    with pytest.raises(NieprawidloweDaneError, match="format_kwoty_przecinek") as exc_info:
        bcsv.profil_z_sekcji(
            {"kolumna_data_waluty": "Data", "kolumna_opis": "Opis", "kolumna_kwota": "Kwota", "format_kwoty_przecinek": "tak"}
        )
    assert exc_info.value.kod == "bank.csv_profil"


def test_profil_z_sekcji_jedna_kwota_i_dwie_kwoty_naraz_jest_odmowa():
    with pytest.raises(NieprawidloweDaneError, match="ALBO") as exc_info:
        bcsv.profil_z_sekcji(
            {
                "kolumna_data_waluty": "Data",
                "kolumna_opis": "Opis",
                "kolumna_kwota": "Kwota",
                "kolumna_kwota_wplyw": "Uznanie",
            }
        )
    assert exc_info.value.kod == "bank.csv_profil"


def test_profil_domyslny_czyta_daty_opis_i_rachunek_kontrahenta_z_wlasciwych_kolumn():
    # Daty celowo różne: operacja z 31.12.2026 zaksięgowana 2.01.2027. Od daty księgowania zależą miesiąc
    # i art. 108g, więc zamiana "Data operacji" z "Data księgowania" w PROFIL_DOMYSLNY musi być widoczna.
    tresc = (
        "Data operacji;Data księgowania;Opis operacji;Kwota;Saldo po operacji;"
        "Nazwa kontrahenta;Rachunek kontrahenta;Nr referencyjny\n"
        "2026-12-31;2027-01-02;Zaplata FV/2026/9;1230,00;11230,00;"
        "Kontrahent Sp. z o.o.;PL61109010140000071219812874;REF009\n"
    )
    pozycja = bcsv.parsuj(tresc, "wyciag.csv", rachunek_wlasny_domyslny="PL0")[0]
    assert pozycja.data_waluty == "2026-12-31"
    assert pozycja.data_ksiegowania == "2027-01-02"
    assert pozycja.opis == "Zaplata FV/2026/9"
    assert pozycja.kontrahent_rachunek == "PL61109010140000071219812874"


def test_wyciag_z_profilem_z_konfiguracji_importuje_sie_przez_usluge(tmp_path):
    # Bez [bank_csv] ten plik nie ma kolumny "Kwota" i import odmawia nagłówkiem. Z sekcją
    # importuje oba wiersze, więc klient (CLI, okno, strona) dostaje profil z configu.
    conn = db.polacz(tmp_path / "test.db")
    db.migruj(conn)
    oznacz_podmiot(conn)  # import odmawia bazie bez zapisanego właściciela (jak w programie po pierwszym otwarciu)
    cfg = Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": NIP_TESTOWY, "nazwa": "Testowa"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {"biezace": "biezace", "eksport": "eksport"},
            "bank_csv": {
                "kolumna_data_waluty": "Data",
                "kolumna_opis": "Opis",
                "kolumna_kwota_wplyw": "Uznanie",
                "kolumna_kwota_wyplyw": "Obciazenie",
            },
        },
    )
    plik = tmp_path / "wyciag.csv"
    plik.write_text("Data;Opis;Uznanie;Obciazenie\n2026-09-01;Wplata;1000,00;\n2026-09-02;Wyplata;;250,00\n", encoding="utf-8")
    try:
        wynik = uslugi_bank.importuj_csv_i_eksportuj(
            cfg,
            conn,
            plik,
            kontekst=kontekst_testowy("import wyciągu z profilem z configu"),
            rachunek_wlasny="PL61109010140000071219812874",
        )
    finally:
        conn.close()
    assert len(wynik.zaimportowane) == 2


def test_wynik_importu_niesie_rachunek_i_okresy_mimo_bledu_eksportu(tmp_path, monkeypatch):
    # Wyciąg z dwoma wierszami za wrzesień. Eksport pada, więc zapis jest w bazie, a wynik ma rachunek i miesiące
    # z pliku mimo ostrzeżenia. Bez tych pól panel przelewów nie wie, który miesiąc pokazać po imporcie.
    conn = db.polacz(tmp_path / "test.db")
    db.migruj(conn)
    oznacz_podmiot(conn)
    cfg = Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": NIP_TESTOWY, "nazwa": "Testowa"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {"biezace": "biezace", "eksport": "eksport"},
        },
    )

    def _brak_miejsca(cfg, conn, lata=None):
        raise OSError("brak miejsca na dysku")

    monkeypatch.setattr(uslugi_bank, "eksportuj_wyciagi", _brak_miejsca)
    plik = tmp_path / "wyciag.csv"
    plik.write_text(CSV_DOMYSLNY, encoding="utf-8")
    try:
        wynik = uslugi_bank.importuj_csv_i_eksportuj(
            cfg,
            conn,
            plik,
            kontekst=kontekst_testowy("import wyciągu z rachunkiem i okresami"),
            rachunek_wlasny="PL61109010140000071219812874",
        )
    finally:
        conn.close()
    assert wynik.eksport == []
    assert "brak miejsca na dysku" in wynik.ostrzezenie_eksportu
    assert wynik.rachunek == "PL61109010140000071219812874"
    assert wynik.okresy == ("2026-09",)
