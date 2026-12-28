"""Testy migracji SQLite i dziennika zdarzeń (core.db, core.dziennik)."""

from __future__ import annotations

import json
import re
import shutil
import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

import eliczydlo
from eliczydlo.core import db, dziennik
from eliczydlo.kpir import model as kpir_model
from eliczydlo.podatki import straty
from tests.conftest import NIP_TESTOWY, oznacz_podmiot


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    yield polaczenie
    polaczenie.close()


def test_migruj_tworzy_tabele_dziennika(conn: sqlite3.Connection):
    zastosowane = db.migruj(conn)
    assert "0001_init" in zastosowane

    tabele = {
        row[0]
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
    }
    assert "dziennik_zdarzen" in tabele
    assert "schema_migrations" in tabele


def test_migruj_jest_idempotentny(conn: sqlite3.Connection):
    pierwsza_runda = db.migruj(conn)
    druga_runda = db.migruj(conn)

    assert pierwsza_runda == [
        "0001_init",
        "0002_ksef_faktury_zakupu",
        "0003_kpir",
        "0004_faktury_sprzedazy",
        "0005_rejestr_vat",
        "0006_jpk",
        "0007_bank_wyciagi",
        "0008_zamkniecie_roku",
        "0009_faktura_zakupu_kwoty_decimal",
        "0010_kontrahenci_cache",
        "0011_pozycja_faktury_zalacznik15",
        "0012_kontrahenci_cache_status_vat",
        "0013_wplaty_skladki_i_zaliczki",
        "0014_proba_wysylki_ksef",
        "0015_proba_wysylki_jpk",
        "0016_znacznik_podmiotu",
        "0017_usluga_budowlana",
        "0018_weryfikacja_rachunku",
        "0019_dokument",
        "0020_faktura_odrzucona",
        "0021_wersja_regul",
        "0022_srodek_trwaly_jpk_st",
        "0023_wylaczenie_zbycia_z_podstawy_skladki",
        "0024_zbycie_skladnika_majatku",
        "0025_jedna_otwarta_proba_ksef",
        "0026_kartoteki_i_historie",
        "0027_faktura_rachunek_bankowy",
        "0028_zakres_skladek_okresu_entity_id",
        "0029_wplata_vat",
        "0030_rozstrzygniecie_duplikatu",
        "0031_wyciag_pozycja_bez_dopasowania",
        "0032_pozycje_remanentu",
        "0033_ksiegi_handlowe",
        "0034_rozrachunki",
        "0035_amortyzacja_bilansowa_i_bilans_otwarcia",
        "0036_zamkniecie_okresu_i_polityka_rachunkowosci",
        "0037_cit_profil_i_roznice_podatkowe",
        "0038_rejestr_zlozen",
        "0039_pominiecie_faktury_zakupu",
        "0040_kolejka_zadan",
        "0041_faktura_korygujaca",
        "0042_v_zlozenie_tylko_prod",
        "0043_wyposazenie",
        "0044_umowy_polisy",
        "0045_wplata_plik",
        "0046_informacje_pit",
        "0047_dokument_encja_wplata_umowa",
        "0048_umowa_zamknieta",
        "0049_zlozenie_sha256",
        "0050_zakup_poza_ksef",
        "0051_data_wplywu_dzien",
        "0052_offline_przypadek",
        "0053_offline_przypadek_zakonczono",
        "0054_kartoteka_pozycji_i_szablony_cykliczne",
        "0055_import_historii_faktur",
        "0056_okres_podstawa_deklarowana",
        "0057_jpk_v7k",
        "0059_reguly_bankowe",
        "0060_rozjazd_salda_decyzja",
        "0061_reguly_zakupu",
        "0064_monitoring_potwierdzenia",
        "0065_sprzedaz_zagraniczna",
        "0066_ryczalt_ewidencja",
        "0067_faktury_zaliczkowe",
        "0068_srodek_trwaly_faktura_zakupu",
        "0069_straty_z_lat",
        "0070_skladka_reczna_miesiaca",
        "0073_umowy_placowe",
        "0074_lista_plac",
        "0076_pit11",
        "0078_vat_ue",
        "0080_plik_oczekujacy",
        "0081_zlozenie_kanal_jpk_v7k",
        "0082_zatwierdzenie_listy_dnia",
        "0083_lista_mieszana_dwa_wpisy",
        "0084_wplata_platnika",
        "0086_zarzad_inny_platnik",
        "0087_nkup_powiazanie",
        "0088_zakup_zwiazany_ze_sprzedaza",
        "0089_nieobecnosci_rsa",
        "0090_nieobecnosc_zus_rsa",
        "0091_zasilek_platnika",
        "0092_zaliczki_spolka",
        "0093_profil_vat_spolki",
        "0094_dekret_pomocniczy_faktury",
        "0095_zasilek_platnika_pozycja",
        "0096_zasilek_wynagrodzenie_platnika",
        "0097_wynagrodzenie_platnika_dra",
        "0098_zasilek_macierzynski_opiekunczy",
        "0100_zasilek_art_34_30a",
        "0101_zasilek_2a_2b_data_porodu",
        "0102_zasilek_bezrobotny_art_17c",
        "0103_zasilek_kwota_bezrobotny_art_17c",
        "0104_umowa_wymiar_etatu",
        "0105_zwolnienie_art21_152_154",
        "0110_zawiadomienie_zaw_nr",
        "0111_zaplata_bez_rachunku",
        "0112_wplata_doplata_z_zeznania",
        "0114_wynagrodzenie_natura",
        "0116_okres_podstawa_etatu",
        "0117_ryczalt_podmiot_powiazany",
        "0118_profil_wplaty_ryczaltu",
        "0119_maly_podatnik_kurs",
        "0120_zeznanie_pit36_dane",
        "0121_zakup_ksef_data_wykonania",
        "0124_srodek_trwaly_metody_i_samochod",
        "0125_srodek_trwaly_rodzaj_wnip",
        "0126_srodek_stawka_roku",
        "0127_zlozenie_numer_dra",
        "0128_uzasadnienie_korekty",
        "0129_ppk_wplaty_pozycji",
        "0130_ppk_rezygnacja_umowy",
        "0131_zakup_reprezentacja",
        "0132_wspolnik_spolki_cywilnej",
        "0133_roznica_kursowa",
        "0134_zaliczka_wspolnika",
        "0135_wplata_skladki_wlasciciela",
        "0136_ulga_wakacje_skladkowe",
        "0137_profil_zaliczki_sposob",
        "0138_profil_posrednik_art2pkt25b",
        "0139_zaliczka_uproszczona_podstawa",
        "0140_rejestr_vat_raport_kasy",
        "0141_faktura_sprzedazy_brak_id",
        "0142_zwolnienie_mlodych_pozycja",
        "0143_natura_samochod_autorskie_pozycja",
        "0144_import_uslug_obowiazek",
        "0145_import_uslug_kurs_vat_rejestry",
        "0146_stawka_krajowa_wywozu",
        "0147_pozycja_zbieg_godziny_er",
        "0148_osoba_emeryt_rencista_niepelnosprawnosc",
        "0149_umowa_dzielo_kup_tworca",
        "0150_pit2_platnikow_wniosek_31c",
        "0151_zasilek_przyczyna_art_11_ust_2",
        "0152_ewidencja_czasu_pracy_listy",
        "0153_ekwiwalent_urlopu_listy",
        "0154_pozycja_dni_przepracowane",
        "0155_iwa_ciaglosc_zgloszenia",
        "0156_umowa_placowa_ppk_rezygnacja_po_0149",
        "0157_znacznik_podmiotu_zwolnienie_iwa",
        "0158_profil_wylaczenia_art113",
        "0160_wniosek_pit11",
        "0162_pozyczka_wspolnika",
        "0163_profil_metoda_kasowa",
        "0164_zmiana_przeznaczenia_i_pojazd",
        "0165_ulga_na_zle_dlugi",
        "0166_zwrot_nadwyzki_jpk",
        "0167_nabycie_towarow_ue",
        "0168_dowod_wdt_eksportu",
        "0169_rejestr_vat_wewnetrzny",
        "0170_polityka_bez_rowna_podatkowej",
        "0171_cit8_odpowiedzi",
        "0172_cit_straty",
        "0173_sprawozdanie_zatrudnienie",
        "0174_polityka_konto_emerytalne",
        "0175_sprawozdanie_podpis_badanie",
        "0176_dywidenda",
        "0177_odsetki_wspolnika",
        "0178_dekret_kurs_waluty",
        "0179_profil_cit_forma_ryczalt",
        "0181_czynnosc_cywilnoprawna",
        "0182_osoba_odpowiedzialna_ksiag",
        "0183_typ_dowodu_dekretu",
        "0184_metoda_wyceny_polityki",
        "0185_okres_zawieszenia",
        "0186_sprawozdanie_zarzad",
        "0187_podatki_lokalne",
        "0188_sprawozdanie_teksty",
        "0189_stawka_vat_spisu_zakonczenia",
        "0190_okres_wspolnika",
        "0191_srodek_samochod_co2_naped",
        "0192_estonski_zawiadomienie",
        "0193_estonski_podstawa",
        "0194_dywidenda_estonski",
        "0195_tytul_skladek_wspolnika",
        "0196_zly_dlug_cit",
        "0197_likwidacja",
        "0198_zawieszenie_rejestr",
        "0199_przeksztalcenie_jdg",
        "0200_ulga_byly_pracodawca",
        "0201_przeksztalcenie_entity_id",
        "0202_likwidacja_ogloszenie",
        "0203_zawieszenie_pelny_luty",
        "0204_srodek_korekty_vat",
        "0205_zawieszenie_przychody_kasowe",
        "0206_nabycie_prawo_do_odliczenia",
        "0210_pit8ar_przychody",
        "0211_znacznik_podmiotu_podstawa_i_kurs",
        "0213_zawieszenie_rejestr",
        "0214_srodek_korekty_do_15000",
        "0216_import_uslug_prawo_do_odliczenia",
        "0217_przychod_ppk_w_miesiacu_przekazania",
        "0218_zeznanie_pit36_ulgi",
        "0219_dzielo_oswiadczenie_pracodawcy",
        "0220_kontrahent_powiazany",
        "0221_podstawa_etatu",
        "0222_cit_dzialalnosc_38ae",
        "0227_podstawa_etatu_z_pozycji",
        "0228_postepowanie_podatkowe",
        "0229_status_vat_dostawcy_na_dzien",
        "0230_decyzja_organu",
        "0231_vat_metoda_kasowa",
        "0232_zaplata_mpp_wyciag",
        "0234_identyfikator_zbiorczy",
        "0235_zwolnienie_sme",
        "0236_zasilek_macierzynski_art31_fep",
        "0237_znacznik_niepelnosprawnosci_zfss",
        "0238_vat_rr",
        "0239_vat_kasowy_zakup",
        "0241_rezydencja_odbiorcy",
        "0242_korespondencja_urzedu",
        "0243_przemieszczenia_call_off",
        "0244_vat_rr_koszt_przy_wystawieniu",
        "0245_oss",
        "0246_rachunek_vat",
        "0247_ioss",
        "0248_towar_art17_odwrotne_obciazenie",
        "0249_dane_zgloszenia_osoby",
        "0251_podstawa_mzp_roku",
        "0252_ryczalt_ewidencja_wplaty",
        "0253_pit36_ulgi_zaliczki",
        "0254_estonski_status_roku",
        "0260_zbior_pozycji_spisu",
        "0267_place_ekwiwalent_zasilki",
        "0268_student_bez_tytulu_kup_pomniejszenie",
        "0274_poprawki_core_h01",
        "0275_poprawki_recenzji_h02",
        "0276_zwrot_40_dni_jpk",
        "0277_srodowisko_offline",
        "0278_faktura_import_nabywca_bez_nip",
        "0280_roznica_kursowa_zaplaty_czesciowe",
        "0281_okresy_fep_wspolnik",
        "0282_czynnosc_pozyczka_wspolnika",
        "0284_wplata_zaliczka_pit8ar",
        "0285_stawka_krajowa_pozycji",
        "0287_wplata_okres_obrotowy_cit",
        "0288_sme_informacja_zlozona",
        "0289_kurs_ebc_waluty",
        "0290_call_off_powrot_grupa4",
        "0292_uniewaznienie_korespondencji",
        "0293_dekret_okres_po_podziale",
        "0294_jpk_kwota_zlozonego_pliku",
        "0295_konto_w_sprawozdaniu",
        "0296_korekta_pit11",
        "0302_punkt_zwolnienia_i_status_z_data",
        "0304_pojazd_podstawy_konstrukcja_odprzedaz",
        "0305_korekta_pit36",
        "0308_faktura_sprzedazy_wywoz_i_okres",
        "0309_srodek_wydatki_nabycia",
        "0310_zly_dlug_czesci_wplat",
        "0313_chorobowa_wspolnika",
        "0316_faktura_gtu_tp",
        "0318_srodek_rodzaj_stawki",
        "0319_data_zlecenia_przelewu",
        "0321_jpk_nadwyzka_otwarcia",
        "0323_wyciag_pozycja_przypisanie_zakup",
        "0325_numer_dowodu_dekretu",
        "0326_ryczalt_ewidencja_kontrahent",
        "0329_faktura_import_klucz_z_data",
        "0331_jpk_sha256_proby",
        "0333_naleznosc_umowy_ryczalt",
        "0335_pojazd_numer_rejestracyjny",
        "0336_szkic_naglowek_pola",
        "0338_podstawa_zamkniecia_ksiag",
        "0339_stan_zatwierdzonych_pozycji",
        "0340_faktura_sprzedazy_znaczniki_art19a",
        "0341_nabycie_stawki_i_korekty",
        "0343_pozycja_rodzaj_umowy_152_154",
        "0344_pit36_stan_cywilny_malzonek_osobno",
        "0345_zakup_poza_ksef_adres_dostawcy",
        "0351_srodek_potwierdzenie_placowki",
        "0352_raport_kasy_storno",
        "0353_rozrachunki_update_i_podzial_wplaty",
        "0354_waluta_wyciagu_skladki_wspolnika",
        "0355_konta_odpisy_wplaty_kapital",
        "0356_korekty_strat_i_wpisow_vat",
        "0357_ulga_liczona_od",
        "0358_dokument_zaplaty_rr",
        "0360_wspolnik_tytul_od_miesiaca_i_wynagrodzenie_reczne",
        "0362_wczesniejsza_dzialalnosc",
        "0367_zwolnienie_sme_daty",
        "0368_anulowanie_przemieszczen_call_off",
        "0369_kod_nfz_i_rezydencja_na_wyplacie",
        "0372_znacznik_podmiotu_pit36_sprawozdanie",
        "0373_pit36_malzonek_sposob_zaliczek",
        "0374_pit36_stan_cywilny",
        "0401_proba_skrot_pliku",
        "0402_znacznik_podmiotu_nadwyzka_chorobowa",
        "0403_wyrownanie_macierzynskiego_miesiac",
        "0404_pozycja_ryczalt_zlecenia",
        "0405_rodzaj_zalacznika_15",
        "0406_chorobowa_wspolnika_zmiana",
        "0407_korekty_vat_podstawa_i_zaplata_ulgi",
        "0410_ryczalt_korekta_zdjecie_z_wiersza",
        "0411_pit36_stan_slub_w_trakcie_roku",
        "0413_regula_zakupu_podstawa",
        "0414_uzupelnienie_dowodu_dekretu",
        "0417_call_off_nr_wlasny_nieobowiazkowy",
        "0418_znacznik_podmiotu_chorobowa_wspolnika",
        "0419_podzial_korekty_zakupu",
        "0421_remanent_miesieczny",
        "0422_podzial_przelewu_zus",
        "0424_dowod_wywozu_przemieszczenia",
        "0426_szablon_cykliczny_jst_gv",
        "0427_zerowa_sprzedaz_vat",
        "0428_mdr_data_otrzymania_informacji",
        "0432_zwolnienie_sme_historia",
        "0433_regula_sum_faktury",
        "0434_konta_kredytow_i_kapitalow_rezerwowych",
        "0435_zlozenie_vat26_i_srodek_bez_rejestru",
        "0436_ubezpieczenie_przy_likwidacji_samochodu",
        "0437_roznica_kursowa_zaplaty_dekret",
        "0438_wycena_zobowiazan_walutowych",
        "0439_naleznosc_od_uczestnika_ppk",
        "0452_udzial_pojazdu_nabycia",
        "0462_maly_podatnik_przychod",
        "0468_dowod_wywozu_i_wycofanie_dostawy_art17",
        "0471_status_roku_poprzedniego",
        "0472_srodek_nabycia_korekty",
        "0473_poprawa_kosztu_i_rodzaj_samochodu",
        "0474_srodek_bez_rejestru_z_dziennika",
        "0476_nabycie_wiele_stawek_i_korekty",
        "0480_vat_spolki_czestotliwosc_jpk",
        "0481_nabycie_nota_do_kilku_nabyc",
        "0482_zwolniona_fp_pozycji",
        "0483_zeznanie_zaliczki_platnikow_i_odsetki_wplata",
        "0484_roznica_uzupelnienie_odpowiedzi",
        "0485_samochod_osobowy_odpowiedz",
        "0486_nabycie_data_zaplaty",
        "0487_sytuacje",
        "0488_rodzaj_faktury_zakupu_z_ksef",
        "0489_regula_konta_zakupu",
        "0490_kwota_spoza_faktur_oss",
        "0491_decyzja_paczki",
        "0492_roznica_korekta_srodka",
        "0493_faktura_zakupu_indeks_brutto",
        "0494_raport_kasy_zw_i_zero",
        "0499_import_uslug_anulowanie",
        "0501_kurs_oryginalu_korekty",
        "0506_decyzja_organu_zaliczka_cit",
        "0507_roznica_granica_cit8",
        "0511_nadplata_zwrot",
        "0518_indeks_dekret_dokument",
    ]
    assert druga_runda == []  # nic nowego do zastosowania


def _schemat_decyzji(conn: sqlite3.Connection) -> dict[str, object]:
    """Klucze obce, indeksy i wyzwalacze tabel decyzji organu: to samo musi być przed przebudową i po niej."""
    tabele = ("decyzja_organu", "decyzja_organu_rata", "decyzja_organu_wplata")
    schemat: dict[str, object] = {
        tabela: {
            "klucze_obce": conn.execute(f"PRAGMA foreign_key_list({tabela})").fetchall(),
            "indeksy": conn.execute(f"PRAGMA index_list({tabela})").fetchall(),
        }
        for tabela in tabele
    }
    schemat["wyzwalacze"] = conn.execute(
        "SELECT name, tbl_name, sql FROM sqlite_master WHERE type = 'trigger' "
        "AND tbl_name LIKE 'decyzja_organu%' ORDER BY name"
    ).fetchall()
    return schemat


def test_migracja_0506_przebudowa_decyzji_zachowuje_raty_i_schemat(tmp_path):
    """0506 dodaje `zaliczka-cit` do CHECK w `decyzja_organu`. Przebudowa tabeli nadrzędnej przy włączonych kluczach
    obcych skasowałaby raty przez ON DELETE CASCADE, więc baza z decyzją i dwiema ratami sprzed migracji musi mieć
    je po niej, a klucze obce, indeksy i wyzwalacze mają być takie same. Stary schemat nie przyjmował `zaliczka-cit`."""
    katalog = tmp_path / "przed0506"
    katalog.mkdir()
    for plik in db.MIGRACJE_DIR.glob("*.sql"):
        if int(plik.name[:4]) < 506:
            shutil.copy(plik, katalog / plik.name)
    conn = db.polacz(tmp_path / "k.db")
    db.migruj(conn, katalog)
    conn.execute(
        "INSERT INTO decyzja_organu (zobowiazanie, okres, rodzaj, podstawa, data_decyzji, kwota) "
        "VALUES ('vat', '2027-01', 'podatek', 'art. 67a § 1 pkt 1 OP', '2027-02-10', '1200.00')"
    )
    decyzja_id = conn.execute("SELECT id FROM decyzja_organu").fetchone()[0]
    conn.executemany(
        "INSERT INTO decyzja_organu_rata (decyzja_id, nr, termin_podany, termin, kwota) "
        "VALUES (?, ?, '2027-03-20', '2027-03-20', '600.00')",
        [(decyzja_id, 1), (decyzja_id, 2)],
    )
    przed = _schemat_decyzji(conn)

    shutil.copy(db.MIGRACJE_DIR / "0506_decyzja_organu_zaliczka_cit.sql", katalog / "0506_decyzja_organu_zaliczka_cit.sql")
    db.migruj(conn, katalog)

    assert conn.execute("SELECT zobowiazanie FROM decyzja_organu").fetchall() == [("vat",)]
    assert conn.execute(
        "SELECT COUNT(*) FROM decyzja_organu_rata WHERE decyzja_id = ?", (decyzja_id,)
    ).fetchone() == (2,)
    assert _schemat_decyzji(conn) == przed
    conn.execute(
        "INSERT INTO decyzja_organu (zobowiazanie, okres, rodzaj, podstawa, data_decyzji, kwota) "
        "VALUES ('zaliczka-cit', '2027-01', 'podatek', 'art. 67a § 1 pkt 1 OP', '2027-02-10', '300.00')"
    )


def test_migracja_0426_dodaje_znaczniki_jst_gv_do_istniejacego_szablonu(tmp_path):
    """Szablon zapisany przed 0426 (stan 0326 ze scal-08, bez kolumn JST i GV) dostaje sześć kolumn,
    a jego dane zostają. Odpowiedzi są NULL, czyli brak odpowiedzi: program nie zgaduje ich z zapisu.
    CHECK na NIP Podmiot3 odrzuca numer o złej długości."""
    katalog = tmp_path / "przed0426"
    katalog.mkdir()
    for plik in db.dostepne_migracje():
        if plik.stem != "0426_szablon_cykliczny_jst_gv":
            shutil.copy(plik, katalog / plik.name)
    conn = db.polacz(tmp_path / "przed0426.db")
    db.migruj(conn, katalog=katalog)
    conn.execute(
        "INSERT INTO szablon_cykliczny (nazwa, nabywca_nip, nabywca_nazwa, nabywca_adres_l1, nabywca_adres_l2, "
        "tryb_vat, miejsce_wystawienia, sprzedawca_adres_l1, sprzedawca_adres_l2, termin_platnosci_dni, pozycje, "
        "gtu, tp, usluga_budowlana, usluga_art19a_5pkt4, usluga_okresowa, co_ile_miesiecy, dzien_wystawienia, od) "
        "VALUES ('Najem biura', '1234563218', 'Nabywca Testowy', 'ul. Testowa 1', 'lok. 3', "
        "'vat', 'Testowo', 'ul. Sprzedawcy 2', 'lok. 4', 14, '[]', "
        "'', 0, 0, 0, 0, 1, 5, '2027-01-05')"
    )
    conn.commit()

    db.migruj(conn)

    assert tuple(
        conn.execute(
            "SELECT nazwa, nabywca_nip, co_ile_miesiecy, jst, jst_nip, jst_nazwa, gv, gv_nip, gv_nazwa "
            "FROM szablon_cykliczny WHERE id = 1"
        ).fetchone()
    ) == ("Najem biura", "1234563218", 1, None, None, None, None, None, None)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE szablon_cykliczny SET gv = 1, gv_nip = '123' WHERE id = 1")


def test_baza_z_0203_bez_0198_dostaje_rejestr_zawieszenia_raz(tmp_path):
    """Wydanie z migracjami do 0221 miało 0203, ale nie 0198 ani 0213, bo te doszły później z niższym numerem.
    Aktualizacja takiej bazy ma przejść, a okres wpisany przed nią dostaje rejestr CEIDG. Gdy kolumnę dodają obie
    migracje, aktualizacja staje na „duplicate column name: rejestr”."""
    katalog = tmp_path / "bez0198"
    katalog.mkdir()
    for plik in db.dostepne_migracje():
        if plik.stem not in {"0198_zawieszenie_rejestr", "0213_zawieszenie_rejestr"}:
            shutil.copy(plik, katalog / plik.name)
    conn = db.polacz(tmp_path / "bez0198.db")
    db.migruj(conn, katalog=katalog)
    conn.execute(
        "INSERT INTO okres_zawieszenia (od, do, podstawa) VALUES ('2027-05-01', '2027-06-30', 'wniosek A')"
    )
    conn.commit()

    assert db.migruj(conn) == ["0198_zawieszenie_rejestr", "0213_zawieszenie_rejestr"]

    assert [tuple(w) for w in conn.execute("SELECT podstawa, rejestr FROM okres_zawieszenia")] == [
        ("wniosek A", "ceidg")
    ]
    conn.close()


def test_migracja_0203_przebudowa_zachowuje_okresy_i_licznik_id(tmp_path):
    """0203 przebudowuje `okres_zawieszenia`, żeby CHECK przyjął pełny luty (art. 23 ust. 3
    ustawy Prawo przedsiębiorców). Wiersze przechodzą z tym samym `id`, datami, źródłem i
    czasem wpisu. Numer ostatniego usuniętego okresu nie wraca do nowego, a wyzwalacze
    nakładania działają dalej. Przed 0203 ten sam luty jest odrzucany."""
    katalog = tmp_path / "przed0203"
    katalog.mkdir()
    # Stan przed 0203 nie ma też 0213 (przywraca `rejestr` zgubiony przez 0203), więc go pomijamy.
    for plik in db.dostepne_migracje():
        if plik.stem not in {"0203_zawieszenie_pelny_luty", "0213_zawieszenie_rejestr"}:
            shutil.copy(plik, katalog / plik.name)
    conn = db.polacz(tmp_path / "przed0203.db")
    db.migruj(conn, katalog=katalog)
    conn.execute(
        "INSERT INTO okres_zawieszenia (od, do, podstawa) VALUES ('2027-05-01', '2027-06-30', 'wniosek A')"
    )
    conn.execute(
        "INSERT INTO okres_zawieszenia (od, do, podstawa) VALUES ('2027-09-01', NULL, 'wniosek B')"
    )
    conn.execute(
        "INSERT INTO okres_zawieszenia (od, do, podstawa) VALUES ('2027-07-01', '2027-07-31', 'wniosek C')"
    )
    conn.execute("DELETE FROM okres_zawieszenia WHERE podstawa = 'wniosek C'")
    conn.commit()
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO okres_zawieszenia (od, do, podstawa) VALUES ('2027-02-01', '2027-02-28', 'x')"
        )
    przed = conn.execute(
        "SELECT id, od, do, podstawa, utworzono, entity_id FROM okres_zawieszenia ORDER BY id"
    ).fetchall()
    assert [w[0] for w in przed] == [1, 2]

    db.migruj(conn)

    assert conn.execute(
        "SELECT id, od, do, podstawa, utworzono, entity_id FROM okres_zawieszenia ORDER BY id"
    ).fetchall() == przed
    conn.execute(
        "INSERT INTO okres_zawieszenia (od, do, podstawa) VALUES ('2027-02-01', '2027-02-28', 'wniosek D')"
    )
    assert conn.execute(
        "SELECT id FROM okres_zawieszenia WHERE podstawa = 'wniosek D'"
    ).fetchone()[0] == 4
    with pytest.raises(sqlite3.IntegrityError, match="nakładać"):
        conn.execute(
            "INSERT INTO okres_zawieszenia (od, do, podstawa) VALUES ('2027-02-28', '2027-03-10', 'x')"
        )
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO okres_zawieszenia (od, do, podstawa) VALUES ('2026-12-02', '2026-12-28', 'x')"
        )
    wyzwalacze = {
        w[0]
        for w in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'trigger' AND tbl_name = 'okres_zawieszenia'"
        )
    }
    assert wyzwalacze == {
        "trg_okres_zawieszenia_nakladanie_insert",
        "trg_okres_zawieszenia_nakladanie_update",
        "trg_okres_zawieszenia_entity_id",
    }


def _migracje_przed_0275(tmp_path):
    """Katalog z migracjami przed 0275: baza w stanie sprzed poprawki, z danymi, na których 0275 działa."""
    katalog = tmp_path / "przed0275"
    katalog.mkdir()
    for plik in db.dostepne_migracje():
        if plik.stem[:4] < "0275":
            shutil.copy(plik, katalog / plik.name)
    return katalog


def test_migracja_0275_scala_identyczne_powtorki_dziecka_i_zostawia_rozne(tmp_path):
    """Baza z powtórkami dziecka w PIT-36 otwiera się po 0275 (bez indeksu unikalnego, który by
    wywracał start). Wpisy identyczne co do danych scalają się do najniższego id, a ślad idzie do
    dziennika. Wpis różniący się liczbą miesięcy zostaje, bo o nim decyduje zeznanie."""
    conn = db.polacz(tmp_path / "przed0275.db")
    db.migruj(conn, katalog=_migracje_przed_0275(tmp_path))
    for miesiace, odlicza in ((12, "podatnik"), (12, "podatnik"), (6, "malzonek")):
        conn.execute(
            "INSERT INTO zeznanie_pit36_dziecko (rok, imie, nazwisko, data_urodzenia, pesel, miesiace, odlicza) "
            "VALUES (2026, 'Jan', 'Testowy', '2015-05-01', NULL, ?, ?)",
            (miesiace, odlicza),
        )
    conn.execute(
        "INSERT INTO zeznanie_pit36_dziecko (rok, imie, nazwisko, data_urodzenia, pesel, miesiace, odlicza) "
        "VALUES (2026, 'Anna', 'Testowa', '2017-02-03', NULL, 12, 'podatnik')"
    )
    conn.commit()

    db.migruj(conn)

    assert conn.execute(
        "SELECT id, imie, miesiace, odlicza FROM zeznanie_pit36_dziecko ORDER BY id"
    ).fetchall() == [(1, "Jan", 12, "podatnik"), (3, "Jan", 6, "malzonek"), (4, "Anna", 12, "podatnik")]
    slad = conn.execute(
        "SELECT encja, encja_id, dane_przed, dane_po FROM dziennik_zdarzen "
        "WHERE operacja = 'zeznanie_pit36.dziecko.scalenie_powtorki'"
    ).fetchall()
    assert len(slad) == 1
    assert slad[0][:2] == ("zeznanie_pit36_dziecko", 1)
    assert json.loads(slad[0][2]) == {"usuniete_id": [2]}
    assert json.loads(slad[0][3]) == {"zachowany_id": 1}


def test_migracja_0275_rodzaj_malzonka_wedlug_dlugosci_numeru(tmp_path):
    """Stary wiersz z PESEL-em w polu NIP dostaje rodzaj 'pesel', nie 'nip' (XML odrzucałby 11 cyfr
    jako NIP). Numer o innej długości zostaje bez rodzaju, bo program nie zgaduje."""
    conn = db.polacz(tmp_path / "przed0275.db")
    db.migruj(conn, katalog=_migracje_przed_0275(tmp_path))
    for rok, identyfikator in ((2024, "1234567890"), (2025, "12345678901"), (2026, "123")):
        conn.execute(
            "INSERT INTO zeznanie_pit36_dane (rok, wojewodztwo, powiat, gmina, miejscowosc, kod_pocztowy, "
            "nr_domu, malzonek_nip, malzonek_imie, malzonek_nazwisko, malzonek_data_urodzenia, "
            "malzonek_przychod_grosze, malzonek_koszty_grosze, malzonek_zaliczka_zl) "
            "VALUES (?, 'mazowieckie', 'Testowy', 'Testowa', 'Testowo', '00-001', '1', ?, "
            "'Adam', 'Testowy', '1980-01-02', 100000, 0, 1000)",
            (rok, identyfikator),
        )
    conn.commit()

    db.migruj(conn)

    assert conn.execute(
        "SELECT rok, malzonek_identyfikator, malzonek_rodzaj_identyfikatora FROM zeznanie_pit36_dane ORDER BY rok"
    ).fetchall() == [
        (2024, "1234567890", "nip"),
        (2025, "12345678901", "pesel"),
        (2026, "123", None),
    ]


def test_swieza_baza_ma_ppk_rezygnacje_po_przebudowie_0149(conn: sqlite3.Connection):
    """0130 dodaje `umowa_placowa.ppk_rezygnacja`, a 0149 przebudowuje tabelę bez tej kolumny.
    0156 ją przywraca: na świeżej bazie INSERT umowy z rezygnacją z PPK przechodzi, a CHECK
    odrzuca rezygnację przy `ppk = 'uczestniczy'`. Lista zastosowanych migracji musi być listą plików."""
    zastosowane = db.migruj(conn)
    assert zastosowane == [plik.stem for plik in db.dostepne_migracje()]

    kursor = conn.execute(
        "INSERT INTO ubezpieczony (imie, nazwisko, pesel, rola) VALUES ('Anna', 'Testowa', '90010112332', 'pracownik')"
    )
    ubezpieczony_id = kursor.lastrowid
    conn.execute(
        "INSERT INTO umowa_placowa (ubezpieczony_id, rodzaj, obowiazuje_od, wynagradzany, kod_tytulu, kup, "
        "pit2, ppk, wymiar_etatu, ppk_rezygnacja) "
        "VALUES (?, 'umowa_o_prace', '2027-01-01', 1, '011000', 'podstawowe', 0, 'nie_uczestniczy', '1/1', "
        "'2027-01-05')",
        (ubezpieczony_id,),
    )
    assert conn.execute("SELECT ppk_rezygnacja FROM umowa_placowa").fetchone()[0] == "2027-01-05"

    drugi_id = conn.execute(
        "INSERT INTO ubezpieczony (imie, nazwisko, pesel, rola) VALUES ('Beata', 'Testowa', '01231512333', 'pracownik')"
    ).lastrowid
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO umowa_placowa (ubezpieczony_id, rodzaj, obowiazuje_od, wynagradzany, kod_tytulu, kup, "
            "pit2, ppk, wymiar_etatu, ppk_rezygnacja) "
            "VALUES (?, 'umowa_o_prace', '2027-02-01', 1, '011000', 'podstawowe', 0, 'uczestniczy', '1/1', "
            "'2027-02-05')",
            (drugi_id,),
        )


def test_migracja_0067_przenosi_kolumny_sprzedazy_zagranicznej_z_0065(tmp_path):
    """0067 przebudowuje `faktura_sprzedazy`, a main już ma w tej tabeli dziewięć
    kolumn z migracji 0065 (sprzedaż zagraniczna). Baza dochodzi do stanu po
    0065, wiersz z kursami NBP i nabywcą z UE przechodzi przez przebudowę
    z danymi, a tabela po 0067 przyjmuje pola, którymi `faktury.wystaw`
    (ścieżka sprzedaży zagranicznej z main) zapisuje fakturę z kursem."""
    katalog = tmp_path / "do_0065"
    katalog.mkdir()
    for plik in db.dostepne_migracje():
        # 0141 przebudowuje `faktura_sprzedazy` z kolumnami z 0067, więc bez 0067 nie ma co przebudować.
        if plik.stem not in ("0067_faktury_zaliczkowe", "0141_faktura_sprzedazy_brak_id"):
            shutil.copy(plik, katalog / plik.name)
    conn = db.polacz(tmp_path / "przed0067.db")
    db.migruj(conn, katalog=katalog)
    conn.execute(
        """
        INSERT INTO faktura_sprzedazy (
            numer, rok, nr_w_roku, tryb_vat, netto, vat, brutto,
            netto_pln_kpir, kurs_nbp, tabela_nbp, data_publikacji_kursu,
            kurs_pit_nbp, tabela_pit_nbp, data_publikacji_pit_kursu,
            nabywca_kod_kraju, nabywca_rodzaj_id
        ) VALUES (
            'FV/2026/1', 2026, 1, 'vat', '4250.00', '0.00', '4250.00',
            '4260.00', '4.2500', '171/A/NBP/2026', '2026-08-24',
            '4.2600', '172/A/NBP/2026', '2026-08-24',
            'DE', 'vat_ue'
        )
        """
    )
    conn.commit()

    # Tu 0067 wykonuje się po 0078, więc jego przebudowa gubi `vat_ue_posrednik`, którego
    # 0141 potrzebuje. W produkcji 0067 idzie przed 0078, więc ta ścieżka sprawdza tylko 0067 bez 0141.
    bez_0141 = tmp_path / "bez_0141"
    bez_0141.mkdir()
    for plik in db.dostepne_migracje():
        if plik.stem != "0141_faktura_sprzedazy_brak_id":
            shutil.copy(plik, bez_0141 / plik.name)
    db.migruj(conn, katalog=bez_0141)

    wiersz = conn.execute(
        "SELECT netto_pln_kpir, kurs_nbp, tabela_nbp, data_publikacji_kursu,"
        "       kurs_pit_nbp, tabela_pit_nbp, data_publikacji_pit_kursu,"
        "       nabywca_kod_kraju, nabywca_rodzaj_id, netto_przychodu"
        "  FROM faktura_sprzedazy"
        " WHERE numer = 'FV/2026/1'"
    ).fetchone()
    # Wartości z 0065 przechodzą bez zmian; `netto_przychodu` z 0067 dostaje
    # `netto` wiersza sprzed przebudowy (faktura krajowa: kursy NULL, więc
    # KPiR czyta `netto`).
    assert wiersz == (
        "4260.00", "4.2500", "171/A/NBP/2026", "2026-08-24",
        "4.2600", "172/A/NBP/2026", "2026-08-24",
        "DE", "vat_ue", "4250.00",
    )
    kolumny = {info[1] for info in conn.execute("PRAGMA table_info(faktura_sprzedazy)")}
    assert {
        "netto_pln_kpir", "kurs_nbp", "tabela_nbp", "data_publikacji_kursu",
        "kurs_pit_nbp", "tabela_pit_nbp", "data_publikacji_pit_kursu",
        "nabywca_kod_kraju", "nabywca_rodzaj_id", "netto_przychodu",
    } <= kolumny

    # Wystawienie faktury z kursem po 0067: INSERT z polami kursów i nabywcy
    # zagranicznym przechodzi przez przebudowaną tabelę (ten sam zestaw pól,
    # którym `faktury.wystaw` zapisuje wiersz).
    conn.execute(
        """
        INSERT INTO faktura_sprzedazy (
            numer, rok, nr_w_roku, tryb_vat, netto, vat, brutto, waluta,
            netto_pln_kpir, kurs_nbp, tabela_nbp, data_publikacji_kursu,
            kurs_pit_nbp, tabela_pit_nbp, data_publikacji_pit_kursu,
            nabywca_kod_kraju, nabywca_rodzaj_id
        ) VALUES (
            'FV/2026/2', 2026, 2, 'vat', '4250.00', '0.00', '4250.00', 'EUR',
            '4260.00', '4.2500', '171/A/NBP/2026', '2026-08-24',
            '4.2600', '172/A/NBP/2026', '2026-08-24',
            'DE', 'vat_ue'
        )
        """
    )
    assert conn.execute(
        "SELECT kurs_nbp, nabywca_kod_kraju, nabywca_rodzaj_id, netto_przychodu"
        "  FROM faktura_sprzedazy WHERE numer = 'FV/2026/2'"
    ).fetchone() == ("4.2500", "DE", "vat_ue", None)
    conn.close()


def test_migracja_0087_wiaze_stare_nkup_i_odwrocenie_z_dra_po_opisie(tmp_path):
    """0087 wiąże wiersze sprzed migracji tym samym wzorcem opisu, który program pisał.
    Nkup z ręcznym opisem zostaje bez wiązania: DRA nie da się z niego odczytać bez zgadywania.
    Drugi nkup i drugie odwrócenie z tym samym DRA w opisie zostają różnicami bez wiązania i nie zatrzymują
    aktualizacji: wiąże się wcześniejszy z każdej pary (1769,70 zł, a nie 12,00 ani 13,00 zł)."""
    katalog = tmp_path / "do_0086"
    katalog.mkdir()
    for plik in db.dostepne_migracje():
        if plik.stem != "0087_nkup_powiazanie":
            shutil.copy(plik, katalog / plik.name)
    conn = db.polacz(tmp_path / "przed0087.db")
    db.migruj(conn, katalog=katalog)
    conn.execute(
        "INSERT INTO okres_obrotowy (nazwa, data_od, data_do) VALUES "
        "('2026', '2026-01-01', '2026-12-31'), ('2027', '2027-01-01', '2027-12-31')"
    )
    okres_2026, okres_2027 = [
        w[0] for w in conn.execute("SELECT id FROM okres_obrotowy ORDER BY id").fetchall()
    ]
    podstawa = "art. 15 ust. 4h ustawy o CIT"
    conn.executemany(
        "INSERT INTO roznica_podatkowa (okres_id, data_ujecia, rodzaj, kwota_grosze, opis, "
        "podstawa_prawna) VALUES (?, ?, ?, ?, ?, ?)",
        [
            (
                okres_2026, "2026-11-30", "nkup", 176970,
                "nkup: składki płatnika za 2026-11 (DRA 2026-12) nieopłacone w terminie 15.01.2027",
                podstawa,
            ),
            (okres_2026, "2026-11-30", "nkup", 5000, "nkup dopisany ręcznie", podstawa),
            (
                okres_2027, "2027-01-20", "koszt_podatkowy_spoza_ksiag", 176970,
                "odwrócenie nkup: składki płatnika za 2026-11 (DRA 2026-12) zapłacone 20.01.2027",
                podstawa,
            ),
            (
                okres_2026, "2026-11-30", "nkup", 1200,
                "nkup: składki płatnika za 2026-11 (DRA 2026-12) nieopłacone w terminie 15.01.2027, dopisane",
                podstawa,
            ),
            (
                okres_2027, "2027-01-21", "koszt_podatkowy_spoza_ksiag", 1300,
                "odwrócenie nkup: składki płatnika za 2026-11 (DRA 2026-12) zapłacone 21.01.2027",
                podstawa,
            ),
        ],
    )
    conn.commit()

    db.migruj(conn)

    assert conn.execute("SELECT COUNT(*) FROM roznica_podatkowa").fetchone()[0] == 5
    wiazania = conn.execute(
        "SELECT n.dra_okres, r.kwota_grosze FROM nkup_dra AS n "
        "JOIN roznica_podatkowa AS r ON r.id = n.roznica_id"
    ).fetchall()
    assert [tuple(w) for w in wiazania] == [("2026-12", 176970)]
    odwrocenia = conn.execute(
        "SELECT n.dra_okres, r.kwota_grosze FROM odwrocenie_nkup AS o "
        "JOIN nkup_dra AS n ON n.roznica_id = o.nkup_roznica_id "
        "JOIN roznica_podatkowa AS r ON r.id = o.roznica_id"
    ).fetchall()
    assert [tuple(w) for w in odwrocenia] == [("2026-12", 176970)]
    conn.close()


def test_dziennik_zapisz_i_odczytaj(conn: sqlite3.Connection):
    db.migruj(conn)

    id_wpisu = dziennik.zapisz(
        conn,
        operacja="utworzenie",
        encja="test_encja",
        dane_przed=None,
        dane_po={"pole": "wartosc"},
    )
    assert id_wpisu == 1

    wpisy = dziennik.wpisy(conn, encja="test_encja")
    assert len(wpisy) == 1
    assert wpisy[0]["operacja"] == "utworzenie"
    assert wpisy[0]["dane_po"] == '{"pole": "wartosc"}'


def test_migracja_0009_konwertuje_kwoty_faktury_zakupu_real_na_text_bezstratnie(tmp_path):
    """Do migracji
    0009 `faktura_zakupu.netto/vat/brutto` były REAL. Ten test odtwarza
    stan sprzed naprawy (migracje 0001-0008 na starym schemacie, wiersz
    wstawiony jako float — dokładnie to, co produkowałby stary kod), a
    potem sprawdza, że migracja 0009 przepisuje kolumny na TEXT z
    reprezentacją do grosza — bezstratnie: "1000.0" (i binarne artefakty
    REAL w rodzaju "19.99" zapisanego jako 19.989999999999998...) stają
    się "1000.00"/"19.99", nigdy z artefaktem w rodzaju "...0000001"."""
    migracje_do_0008 = tmp_path / "migracje_0001_0008"
    migracje_do_0008.mkdir()
    for plik in sorted(db.MIGRACJE_DIR.glob("*.sql")):
        if plik.stem <= "0008_zamkniecie_roku":
            shutil.copy(plik, migracje_do_0008 / plik.name)

    baza = tmp_path / "legacy.db"
    conn = db.polacz(baza)
    zastosowane = db.migruj(conn, katalog=migracje_do_0008)
    assert "0009_faktura_zakupu_kwoty_decimal" not in zastosowane

    # Wstawione jak stary kod (ksef.pull sprzed naprawy) wstawiał
    # bezpośrednio wartości float z JSON API KSeF do kolumny REAL.
    conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml
        ) VALUES ('KSEF-1', 'F/1', '1112223344', 'Dostawca', '1122003017',
                  '2026-01-01', '2026-01-01', '2026-01-01', '2026-01-01',
                  1000.0, 0.19, 1000.19, 'PLN', 'x.xml')
        """
    )
    conn.commit()
    typ_przed = conn.execute(
        "SELECT typeof(netto), typeof(vat), typeof(brutto) FROM faktura_zakupu"
    ).fetchone()
    assert typ_przed == ("real", "real", "real")

    # Teraz zastosuj PEŁNY katalog migracji (0009 włącznie, na tym samym
    # połączeniu/tej samej bazie — dokładnie ścieżka produkcyjna).
    nowo_zastosowane = db.migruj(conn)
    assert "0009_faktura_zakupu_kwoty_decimal" in nowo_zastosowane

    wiersz = conn.execute(
        "SELECT netto, vat, brutto, typeof(netto), typeof(vat), typeof(brutto) "
        "FROM faktura_zakupu WHERE nr_ksef = 'KSEF-1'"
    ).fetchone()
    assert wiersz[:3] == ("1000.00", "0.19", "1000.19")
    assert wiersz[3:] == ("text", "text", "text")

    # Idempotencja migracji i integralność FK (id niezmienione, więc
    # rejestr_vat_zakup/wyciag_pozycja dalej wskazują poprawne wiersze)
    # sprawdzone niżej pośrednio: druga migracja nie ma nic do zrobienia.
    assert db.migruj(conn) == []
    conn.close()


def test_dziennik_jest_append_only_brak_update_delete_w_api():
    """core.dziennik nie eksportuje żadnej funkcji update/delete —
    zasada audytu wymuszona na poziomie API modułu."""
    publiczne_nazwy = {n for n in dir(dziennik) if not n.startswith("_")}
    zakazane = {"aktualizuj", "usun", "update", "delete"}
    assert publiczne_nazwy.isdisjoint(zakazane)

    # Nazwa funkcji nie pilnuje SQL: `usun_wpisy` z `DELETE FROM dziennik_zdarzen` przeszłaby po cichu.
    # Dlatego źródło pakietu jest skanowane. Migracje to pliki .sql, więc tu nie wchodzą.
    zmienia = re.compile(r"\b(?:DELETE\s+FROM|UPDATE(?:\s+OR\s+\w+)?)\s+dziennik_zdarzen\b", re.IGNORECASE)
    assert zmienia.search("DELETE FROM dziennik_zdarzen WHERE id = 1")
    assert zmienia.search("UPDATE OR REPLACE dziennik_zdarzen SET reason = 'x'")
    pakiet = Path(eliczydlo.__file__).parent
    trafienia = [
        str(plik.relative_to(pakiet))
        for plik in sorted(pakiet.rglob("*.py"))
        if zmienia.search(plik.read_text(encoding="utf-8"))
    ]
    assert trafienia == []


def test_wpis_migracji_owija_skrypt_z_pragma_tylko_w_komentarzu():
    """Fraza `PRAGMA foreign_keys` w komentarzu (jak w 0026, 0033, 0035, 0039)
    nie wyłącza owinięcia w `BEGIN IMMEDIATE ... COMMIT;`."""
    sql = "-- BEZ `PRAGMA foreign_keys = OFF`, choć tak radzi podręcznik\nCREATE TABLE t (a);\n"

    wynik = db._z_wpisem_migracji(sql, "0100_test")

    assert wynik.startswith("BEGIN IMMEDIATE;\n")
    assert wynik.endswith("COMMIT;\n")
    assert "INSERT INTO schema_migrations (wersja) VALUES ('0100_test');" in wynik


@pytest.mark.parametrize("pragma", ["PRAGMA foreign_keys = OFF;", "  pragma foreign_keys=OFF;"])
def test_wpis_migracji_owija_skrypt_z_prawdziwym_pragma_poza_transakcja(pragma):
    """Prawdziwe przełączenie `PRAGMA foreign_keys` jest poza transakcją (przed `BEGIN IMMEDIATE`
    i po `COMMIT`), a sam skrypt z wpisem idzie w transakcji: awaria nie zostawia zmian bez wpisu."""
    sql = f"{pragma}\nCREATE TABLE t (a);\n"

    wynik = db._z_wpisem_migracji(sql, "0100_test")

    assert wynik.startswith("PRAGMA foreign_keys = OFF;\nBEGIN IMMEDIATE;\n")
    assert wynik.endswith("COMMIT;\nPRAGMA foreign_keys = ON;\n")
    assert "VALUES ('0100_test');\nCOMMIT;\n" in wynik
    assert wynik.count("BEGIN IMMEDIATE;") == 1


def test_wpis_migracji_w_skrypcie_z_wlasna_transakcja_zaczyna_sie_od_begin_immediate():
    sql = "BEGIN;\nCREATE TABLE t (a);\nCOMMIT;\n"

    wynik = db._z_wpisem_migracji(sql, "0100_test")

    assert wynik.startswith("BEGIN IMMEDIATE;\n")
    assert wynik.endswith("COMMIT;\n")
    assert "VALUES ('0100_test');\nCOMMIT;\n" in wynik


def test_migracja_z_pragma_bez_transakcji_nie_zostawia_tabeli_po_bledzie(tmp_path):
    """Skrypt z `PRAGMA foreign_keys` bez `COMMIT` idzie w transakcji: po błędzie w środku nie zostaje
    tabela utworzona przed nim, a wpis migracji też nie. Przed zmianą `PRAGMA` w skrypcie szedł w autocommit.

    MUTACJA-DOWOD: powrót do dopisywania wpisu na końcu bez `BEGIN` — tabela `a` zostaje po błędzie.
    """
    katalog = tmp_path / "pragma_bez_commit"
    katalog.mkdir()
    (katalog / "0001_pragma_bez_commit.sql").write_text(
        "PRAGMA foreign_keys = OFF;\nCREATE TABLE a(x);\nDROP TABLE nie_ma;\nPRAGMA foreign_keys = ON;\n",
        encoding="utf-8",
    )
    conn = db.polacz(tmp_path / "pragma.db")

    with pytest.raises(sqlite3.OperationalError):
        db.migruj(conn, katalog=katalog)

    assert conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'a'").fetchone() is None
    assert "0001_pragma_bez_commit" not in db.zastosowane_migracje(conn)
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    conn.close()


def test_migruj_pomija_migracje_zastosowana_przez_inny_proces_zamiast_padac(tmp_path, monkeypatch):
    """Drugi proces zastosował migrację, zanim ten zdołał jej zacząć: lista zastosowanych czytana przed pętlą
    jest stara, więc `ALTER TABLE` pada na `duplicate column`. Po błędzie migracja jest już w bazie, więc nie
    ma czego powtarzać: `migruj` zwraca pustą listę bez wyjątku.

    MUTACJA-DOWOD: usunięcie gałęzi `continue` przed `raise` w `migruj` — wyjątek `OperationalError`.
    """
    katalog = tmp_path / "dogonienie"
    katalog.mkdir()
    (katalog / "0001_dodaj_y.sql").write_text(
        "CREATE TABLE t (x);\nALTER TABLE t ADD COLUMN y;\n", encoding="utf-8"
    )
    conn = db.polacz(tmp_path / "dogonienie.db")
    assert db.migruj(conn, katalog=katalog) == ["0001_dodaj_y"]

    prawdziwe = db.zastosowane_migracje
    wywolania: list[int] = []

    def _pierwsze_wywolanie_puste(polaczenie):
        wywolania.append(1)
        return set() if len(wywolania) == 1 else prawdziwe(polaczenie)

    monkeypatch.setattr(db, "zastosowane_migracje", _pierwsze_wywolanie_puste)

    assert db.migruj(conn, katalog=katalog) == []
    conn.close()


def test_kazda_migracja_z_pragma_ma_wlasna_transakcje():
    """`PRAGMA foreign_keys` nie działa w transakcji, więc migracja z nim wyłącza klucze przed `BEGIN`.
    To nie wystarcza: przebudowa tabeli bez własnego `BEGIN;` zostawia po awarii między `DROP` a `RENAME`
    bazę bez tabeli, bo każda instrukcja zatwierdza się sama. Każda migracja z `PRAGMA foreign_keys` ma więc
    `BEGIN;` i `COMMIT;`. Trzy migracje z 0009-0037 bez nich są wymienione jawnie."""
    bez_transakcji = set()
    for plik in db.dostepne_migracje():
        sql = plik.read_text(encoding="utf-8")
        if not db._PRAGMA_KLUCZE_OBCE.search(sql):
            continue
        ma_begin = re.search(r"^[ \t]*BEGIN;[ \t]*$", sql, re.MULTILINE)
        ma_commit = re.search(r"^[ \t]*COMMIT;[ \t]*$", sql, re.MULTILINE)
        if not (ma_begin and ma_commit):
            bez_transakcji.add(plik.stem)
    assert bez_transakcji == {
        "0009_faktura_zakupu_kwoty_decimal",
        "0029_wplata_vat",
        "0037_cit_profil_i_roznice_podatkowe",
    }


@pytest.mark.parametrize("wersja", ["0100_test", "0047_dokument_encja_wplata_umowa"])
def test_wpis_migracji_przyjmuje_poprawna_nazwe(wersja):
    assert f"('{wersja}')" in db._z_wpisem_migracji("SELECT 1;\n", wersja)


@pytest.mark.parametrize(
    "wersja", ["0100_x'); DROP TABLE t; --", "100_test", "0100_Test", "0100_", ""]
)
def test_wpis_migracji_odmawia_nazwy_spoza_wzorca(wersja):
    """Wersja trafia do literału SQL, więc nazwa pliku spoza `NNNN_nazwa` to
    błąd, nie wstawka."""
    with pytest.raises(ValueError, match="NNNN_nazwa"):
        db._z_wpisem_migracji("SELECT 1;\n", wersja)


def test_wszystkie_pliki_migracji_maja_poprawna_nazwe():
    """Asercja nie może odrzucić każdej migracji z repo."""
    for plik in db.dostepne_migracje():
        assert db._WERSJA_MIGRACJI.fullmatch(plik.stem), plik.name


def test_migracja_0214_przebudowa_zachowuje_wiersze_i_dopuszcza_brak_nieruchomosci(tmp_path):
    """0214 przebudowuje `rejestr_vat_srodek_korekty`. Wiersz z rokiem i rodzajem zostaje bez zmian,
    a nowy wiersz środka do 15 000 zł może mieć rodzaj NULL i miesiąc oddania. Miesiąc spoza 1-12
    odrzuca CHECK."""
    katalog = tmp_path / "przed0214"
    katalog.mkdir()
    for plik in db.dostepne_migracje():
        if plik.stem != "0214_srodek_korekty_do_15000":
            shutil.copy(plik, katalog / plik.name)
    conn = db.polacz(tmp_path / "przed0214.db")
    db.migruj(conn, katalog=katalog)
    # Wiersze bez faktury zakupu: klucz obcy nie ma tu znaczenia, a test dotyczy samej tabeli.
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.execute(
        "INSERT INTO rejestr_vat_srodek_korekty (faktura_zakupu_id, rok_oddania, nieruchomosc) "
        "VALUES (7, 2024, 1)"
    )
    conn.commit()

    db.migruj(conn)

    assert conn.execute(
        "SELECT faktura_zakupu_id, rok_oddania, miesiac_oddania, nieruchomosc "
        "FROM rejestr_vat_srodek_korekty"
    ).fetchall() == [(7, 2024, None, 1)]
    # Migracja 0214 zapala klucze obce z powrotem, a ten wiersz też nie ma faktury zakupu.
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.execute(
        "INSERT INTO rejestr_vat_srodek_korekty (faktura_zakupu_id, rok_oddania, miesiac_oddania, nieruchomosc) "
        "VALUES (8, 2026, 3, NULL)"
    )
    assert conn.execute(
        "SELECT miesiac_oddania, nieruchomosc FROM rejestr_vat_srodek_korekty WHERE faktura_zakupu_id = 8"
    ).fetchone() == (3, None)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO rejestr_vat_srodek_korekty (faktura_zakupu_id, miesiac_oddania) VALUES (9, 13)"
        )


def test_migracja_0280_zachowuje_zaplaty_i_daje_brutto_jako_kwote_waluty(tmp_path):
    """0280 zdejmuje UNIQUE z faktury w `roznica_kursowa` i dodaje `kwota_waluty`. Wiersz sprzed
    migracji zachowuje pozycję i wpis KPiR, a kwotę w walucie dostaje brutto faktury (zakładając zapłatę
    całej faktury, co migracja zostawia do sprawdzenia). Po migracji druga zapłata tej samej faktury ma gdzie się zapisać."""
    from tests.test_bank_roznice_kursowe import (
        _faktura_sprzedazy_zagraniczna,
        _faktura_zakupu_zagraniczna,
        _pozycja,
        _rachunek,
    )

    katalog = tmp_path / "przed0280"
    katalog.mkdir()
    for plik in db.dostepne_migracje():
        if plik.stem != "0280_roznica_kursowa_zaplaty_czesciowe":
            shutil.copy(plik, katalog / plik.name)
    conn = db.polacz(tmp_path / "przed0280.db")
    db.migruj(conn, katalog=katalog)
    oznacz_podmiot(conn)
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"))
    _rachunek(conn, "PL0", "PLN")
    faktura_id = _faktura_zakupu_zagraniczna(conn)
    pozycja_id = _pozycja(conn, kwota="-783.00", data="2026-10-12")
    wpis_id = kpir_model.zaksieguj_roznice_kursowa(
        conn,
        rok=2026,
        miesiac="2026-10",
        data_zdarzenia=date(2026, 10, 12),
        numer_dowodu="DA-0001",
        opis="Różnica kursowa art. 24c do faktury DA-0001",
        kol10=Decimal("0"),
        kol15=Decimal("7.20"),
    )
    conn.execute(
        "INSERT INTO roznica_kursowa (pozycja_id, faktura_zakupu_id, faktura_sprzedazy_id, data_platnosci, "
        "wartosc_nbp_pln, wartosc_platnosci_pln, kurs_platnosci, kpir_wpis_id) "
        "VALUES (?, ?, NULL, '2026-10-12', '775.80', '783.00', NULL, ?)",
        (pozycja_id, faktura_id, wpis_id),
    )
    sprzedaz_faktura_id = _faktura_sprzedazy_zagraniczna(conn, numer="FV/2026/1")
    sprzedaz_pozycja_id = _pozycja(conn, kwota="4250.00", data="2026-10-14", opis="FV/2026/1")
    sprzedaz_wpis_id = kpir_model.zaksieguj_roznice_kursowa(
        conn,
        rok=2026,
        miesiac="2026-10",
        data_zdarzenia=date(2026, 10, 14),
        numer_dowodu="DB-0001",
        opis="Różnica kursowa art. 24c do faktury FV/2026/1",
        kol10=Decimal("0"),
        kol15=Decimal("60.00"),
    )
    conn.execute(
        "INSERT INTO roznica_kursowa (pozycja_id, faktura_zakupu_id, faktura_sprzedazy_id, data_platnosci, "
        "wartosc_nbp_pln, wartosc_platnosci_pln, kurs_platnosci, kpir_wpis_id) "
        "VALUES (?, NULL, ?, '2026-10-14', '4310.00', '4250.00', NULL, ?)",
        (sprzedaz_pozycja_id, sprzedaz_faktura_id, sprzedaz_wpis_id),
    )
    # Trzeci wiersz wstawiony i usunięty przed migracją: licznik AUTOINCREMENT ma zachować jego numer.
    # Schemat sprzed 0280 ma UNIQUE na `faktura_zakupu_id`, więc trzeci wiersz wiąże własną fakturę,
    # a nie fakturę pierwszego wiersza.
    trzecia_faktura_id = _faktura_zakupu_zagraniczna(conn, numer="DA-0002")
    trzecia_pozycja_id = _pozycja(conn, kwota="-10.00", data="2026-10-15", opis="DA-0002")
    trzeci_wpis_id = kpir_model.zaksieguj_roznice_kursowa(
        conn,
        rok=2026,
        miesiac="2026-10",
        data_zdarzenia=date(2026, 10, 15),
        numer_dowodu="DA-0002",
        opis="Różnica kursowa art. 24c do faktury DA-0002",
        kol10=Decimal("0"),
        kol15=Decimal("1.00"),
    )
    conn.execute(
        "INSERT INTO roznica_kursowa (id, pozycja_id, faktura_zakupu_id, faktura_sprzedazy_id, data_platnosci, "
        "wartosc_nbp_pln, wartosc_platnosci_pln, kurs_platnosci, kpir_wpis_id) "
        "VALUES (3, ?, ?, NULL, '2026-10-15', '1.00', '1.00', NULL, ?)",
        (trzecia_pozycja_id, trzecia_faktura_id, trzeci_wpis_id),
    )
    conn.execute("DELETE FROM roznica_kursowa WHERE id = 3")
    conn.commit()

    kolumny_bez_kwoty = (
        "SELECT id, pozycja_id, faktura_zakupu_id, faktura_sprzedazy_id, data_platnosci, wartosc_nbp_pln, "
        "wartosc_platnosci_pln, kurs_platnosci, kpir_wpis_id, utworzono_ts, entity_id "
        "FROM roznica_kursowa ORDER BY id"
    )
    # Zapis KPiR ustawia `sqlite3.Row`, a `Row` nie równa się krotce: dalej czytamy zwykłe krotki.
    conn.row_factory = None
    przed = conn.execute(kolumny_bez_kwoty).fetchall()
    assert [w[0] for w in przed] == [1, 2]

    assert db.migruj(conn) == ["0280_roznica_kursowa_zaplaty_czesciowe"]

    # Każda kolumna sprzed migracji bez zmian. Kwota w walucie: brutto zakupu 180,00 i sprzedaży
    # 1 000,00 (VAT 0,00, więc brutto równe netto).
    assert conn.execute(kolumny_bez_kwoty).fetchall() == przed
    assert conn.execute("SELECT id, kwota_waluty FROM roznica_kursowa ORDER BY id").fetchall() == [
        (1, "180.00"),
        (2, "1000.00"),
    ]
    druga_pozycja = _pozycja(conn, kwota="-391.50", data="2026-10-13")
    conn.execute(
        "INSERT INTO roznica_kursowa (pozycja_id, faktura_zakupu_id, faktura_sprzedazy_id, data_platnosci, "
        "kwota_waluty, wartosc_nbp_pln, wartosc_platnosci_pln, kurs_platnosci, kpir_wpis_id) "
        "VALUES (?, ?, NULL, '2026-10-13', '90.00', '387.90', '391.50', NULL, NULL)",
        (druga_pozycja, faktura_id),
    )
    assert conn.execute("SELECT COUNT(*) FROM roznica_kursowa WHERE faktura_zakupu_id = ?", (faktura_id,)).fetchone()[0] == 2
    # Licznik przeszedł na nową tabelę: usunięty numer 3 nie wraca, nowa zapłata dostaje 4. Znacznik
    # podmiotu dopisuje wyzwalacz, bo kod go nie podaje.
    # `_pozycja` importuje wyciąg i ustawia `sqlite3.Row`, a `Row` nie równa się krotce.
    assert tuple(
        conn.execute("SELECT id, entity_id FROM roznica_kursowa WHERE pozycja_id = ?", (druga_pozycja,)).fetchone()
    ) == (4, NIP_TESTOWY)
    wyzwalacze = {
        wiersz[0]
        for wiersz in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'trigger' AND tbl_name = 'roznica_kursowa'"
        )
    }
    assert wyzwalacze == {"trg_roznica_kursowa_entity_id"}
    conn.close()


def test_migracja_0282_przebudowa_zachowuje_wiersze_i_licznik_i_przyjmuje_wspolnika(tmp_path):
    """0282 przebudowuje `czynnosc_cywilnoprawna`, żeby `pozyczkodawca` przyjął `wspolnik`. Wiersze
    z `id`, kwotami, czasem wpisu i `entity_id` przechodzą bez zmian. Licznik AUTOINCREMENT nie cofa
    się po usuniętym ostatnim wierszu, więc numer 7 nie wraca do nowej czynności. Przed 0282
    `wspolnik` jest odrzucany, a `i_grupa` odrzucany jest zawsze."""
    katalog = tmp_path / "przed0282"
    katalog.mkdir()
    for plik in db.dostepne_migracje():
        if plik.stem != "0282_czynnosc_pozyczka_wspolnika":
            shutil.copy(plik, katalog / plik.name)
    conn = db.polacz(tmp_path / "przed0282.db")
    db.migruj(conn, katalog=katalog)
    conn.executemany(
        "INSERT INTO czynnosc_cywilnoprawna (id, rodzaj, data, wartosc_grosze, pozyczkodawca, wpisano_ts, entity_id) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        [
            (1, "zakup_od_osoby_prywatnej", "2027-03-10", 350000, None, "2026-12-01T10:00:00.000Z", "PODMIOT-A"),
            (2, "pozyczka_zaciagnieta", "2027-03-11", 100000, "inny", "2026-12-02T10:00:00.000Z", "PODMIOT-A"),
            (7, "pozyczka_zaciagnieta", "2027-03-12", 100000, "inny", "2026-12-03T10:00:00.000Z", "PODMIOT-A"),
        ],
    )
    conn.execute("DELETE FROM czynnosc_cywilnoprawna WHERE id = 7")
    conn.commit()
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO czynnosc_cywilnoprawna (rodzaj, data, wartosc_grosze, pozyczkodawca) "
            "VALUES ('pozyczka_zaciagnieta', '2027-03-13', 100000, 'wspolnik')"
        )

    db.migruj(conn)

    assert conn.execute(
        "SELECT id, rodzaj, data, wartosc_grosze, pozyczkodawca, wpisano_ts, entity_id "
        "FROM czynnosc_cywilnoprawna ORDER BY id"
    ).fetchall() == [
        (1, "zakup_od_osoby_prywatnej", "2027-03-10", 350000, None, "2026-12-01T10:00:00.000Z", "PODMIOT-A"),
        (2, "pozyczka_zaciagnieta", "2027-03-11", 100000, "inny", "2026-12-02T10:00:00.000Z", "PODMIOT-A"),
    ]
    kursor = conn.execute(
        "INSERT INTO czynnosc_cywilnoprawna (rodzaj, data, wartosc_grosze, pozyczkodawca) "
        "VALUES ('pozyczka_zaciagnieta', '2027-03-13', 100000, 'wspolnik')"
    )
    assert kursor.lastrowid == 8
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO czynnosc_cywilnoprawna (rodzaj, data, wartosc_grosze, pozyczkodawca) "
            "VALUES ('pozyczka_zaciagnieta', '2027-03-14', 100000, 'i_grupa')"
        )
    wyzwalacze = {
        wiersz[0]
        for wiersz in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'trigger' AND tbl_name = 'czynnosc_cywilnoprawna'"
        )
    }
    assert wyzwalacze == {"trg_czynnosc_cywilnoprawna_entity_id"}


def test_migracja_0413_zrodlo_proporcji_w_regule_i_w_odrzuceniu(tmp_path):
    """0413 dodaje `regula_zakupu.podstawa_czesciowego` i przebudowuje `odrzucona_propozycja_reguly`, bo
    źródło wchodzi do klucza. Reguła sprzed migracji zostaje z NULL (program nie zgaduje źródła), a odrzucenie
    sprzed migracji dostaje pusty napis. Wyzwalacz `entity_id` odrzuceń działa po przebudowie."""
    katalog = tmp_path / "przed0413"
    katalog.mkdir()
    for plik in db.dostepne_migracje():
        if plik.stem != "0413_regula_zakupu_podstawa":
            shutil.copy(plik, katalog / plik.name)
    conn = db.polacz(tmp_path / "przed0413.db")
    db.migruj(conn, katalog=katalog)
    oznacz_podmiot(conn)
    conn.execute(
        "INSERT INTO regula_zakupu (sprzedawca_nip, kolumna_kosztu, prawo_do_odliczenia, "
        "proporcja_odliczenia, srodek_trwaly) VALUES (?, '15', 'czesciowe', '0.5', 0)",
        (NIP_TESTOWY,),
    )
    conn.execute(
        "INSERT INTO odrzucona_propozycja_reguly (sprzedawca_nip, kolumna_kosztu, prawo_do_odliczenia, "
        "proporcja_odliczenia, srodek_trwaly) VALUES (?, '12', 'brak', '', 1)",
        (NIP_TESTOWY,),
    )
    conn.commit()

    assert db.migruj(conn) == ["0413_regula_zakupu_podstawa"]

    assert conn.execute("SELECT sprzedawca_nip, podstawa_czesciowego FROM regula_zakupu").fetchall() == [
        (NIP_TESTOWY, None)
    ]
    assert conn.execute(
        "SELECT kolumna_kosztu, prawo_do_odliczenia, podstawa_czesciowego, srodek_trwaly, entity_id "
        "FROM odrzucona_propozycja_reguly"
    ).fetchall() == [("12", "brak", "", 1, NIP_TESTOWY)]
    # Nowe odrzucenie o tym samym kształcie już z tym samym źródłem (pustym) trafia w ON CONFLICT, a z innym
    # źródłem to osobny wiersz: źródło jest częścią klucza.
    conn.execute(
        "INSERT INTO odrzucona_propozycja_reguly (sprzedawca_nip, kolumna_kosztu, prawo_do_odliczenia, "
        "proporcja_odliczenia, podstawa_czesciowego, srodek_trwaly) VALUES (?, '12', 'czesciowe', '0.5', 'art90', 1)",
        (NIP_TESTOWY,),
    )
    conn.commit()
    assert conn.execute("SELECT COUNT(*) FROM odrzucona_propozycja_reguly").fetchone()[0] == 2


def test_migracja_0254_przenosi_status_z_zawiadomienia_do_roku_i_usuwa_kolumne(tmp_path):
    """0254 przenosi `status_stawki` z ZAW-RD do `estonski_status_roku` za rok z `okres_od`. Ręcznie:
    ZAW-RD od 2026-01-01 ze statusem `rozpoczynajacy` daje wiersz (2026, 'rozpoczynajacy'). Kolumna znika."""
    katalog = tmp_path / "przed0254"
    katalog.mkdir()
    for plik in db.dostepne_migracje():
        if plik.stem != "0254_estonski_status_roku":
            shutil.copy(plik, katalog / plik.name)
    conn = db.polacz(tmp_path / "przed0254.db")
    db.migruj(conn, katalog=katalog)
    conn.execute(
        "INSERT INTO estonski_zawiadomienie (okres_od, data_zlozenia, status_stawki) "
        "VALUES ('2026-01-01', '2026-01-20', 'rozpoczynajacy')"
    )
    conn.commit()

    db.migruj(conn)

    assert conn.execute("SELECT rok, status_stawki FROM estonski_status_roku").fetchall() == [
        (2026, "rozpoczynajacy")
    ]
    kolumny = {wiersz[1] for wiersz in conn.execute("PRAGMA table_info(estonski_zawiadomienie)")}
    assert "status_stawki" not in kolumny


def test_migracja_0435_dodaje_kolumny_bazie_z_0335_scal08(tmp_path):
    """0335 jest już na scal-08, więc dwie kolumny z gałęzi (data złożenia VAT-26 i flaga środka bez wiersza
    rejestru) idą do 0435. Baza z migracjami przed 0435 i z danymi nie ma ich wcale, a po 0435 dostaje je
    z wartościami domyślnymi: NULL przy zmianie przeznaczenia i 0 przy fakturze zakupu."""
    katalog = tmp_path / "przed0435"
    katalog.mkdir()
    # 0474 uzupełnia kolumnę z 0435, więc baza sprzed 0435 nie może jej jeszcze mieć.
    for plik in db.dostepne_migracje():
        if plik.stem not in ("0435_zlozenie_vat26_i_srodek_bez_rejestru", "0474_srodek_bez_rejestru_z_dziennika"):
            shutil.copy(plik, katalog / plik.name)
    conn = db.polacz(tmp_path / "przed0435.db")
    db.migruj(conn, katalog=katalog)
    conn.execute(
        "INSERT INTO faktura_zakupu ("
        "    nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,"
        "    data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,"
        "    data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml, rodzaj_faktury, status_walidacji_xsd"
        ") VALUES ('KSEF-0435', 'FV/0435', '1112223344', 'Dostawca Testowy', '1122003017',"
        "          '2026-06-15', '2026-06-15', '2026-06-15', '2026-06-15',"
        "          '1000.00', '230.00', '1230.00', 'PLN', 'x.xml', NULL, 'ok')"
    )
    conn.execute(
        "INSERT INTO rejestr_vat_zmiana_przeznaczenia (faktura_zakupu_id, data_zmiany, prawo_do_odliczenia) "
        "VALUES (1, '2026-06-15', 'brak')"
    )
    conn.commit()
    kolumny_przed = {wiersz[1] for wiersz in conn.execute("PRAGMA table_info(faktura_zakupu)")}
    assert "srodek_trwaly_bez_rejestru" not in kolumny_przed

    db.migruj(conn)

    assert conn.execute("SELECT srodek_trwaly_bez_rejestru FROM faktura_zakupu").fetchall() == [(0,)]
    assert conn.execute("SELECT data_zlozenia_vat26 FROM rejestr_vat_zmiana_przeznaczenia").fetchall() == [
        (None,)
    ]


def test_migracja_0474_uzupelnia_flage_srodka_z_dziennika_tylko_bez_wiersza_rejestru(tmp_path):
    """0474 ustawia `srodek_trwaly_bez_rejestru` = 1 dla faktury bez wiersza rejestru VAT, której wpis dziennika
    `ksiegowanie_faktury_zakupu` ma `srodek_trwaly` prawdziwe. Ręcznie: trzy faktury przed migracją, flagi 0.
    Trafiona (środek w dzienniku, bez rejestru) dostaje 1. Faktura bez środka w dzienniku zostaje 0, a faktura bez
    wpisu w dzienniku też 0. Wpis dziennika dotyczący innej faktury nie wpływa na żadną."""
    katalog = tmp_path / "przed0474"
    katalog.mkdir()
    for plik in db.dostepne_migracje():
        if plik.stem != "0474_srodek_bez_rejestru_z_dziennika":
            shutil.copy(plik, katalog / plik.name)
    conn = db.polacz(tmp_path / "przed0474.db")
    db.migruj(conn, katalog=katalog)

    def wstaw(nr_ksef: str) -> int:
        cur = conn.execute(
            "INSERT INTO faktura_zakupu ("
            "    nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,"
            "    data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,"
            "    data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml, rodzaj_faktury, status_walidacji_xsd"
            ") VALUES (?, ?, '1112223344', 'Dostawca Testowy', '1122003017',"
            "          '2026-06-15', '2026-06-15', '2026-06-15', '2026-06-15',"
            "          '1000.00', '230.00', '1230.00', 'PLN', 'x.xml', NULL, 'ok')",
            (nr_ksef, f"FV/{nr_ksef}"),
        )
        return cur.lastrowid

    trafiona = wstaw("KSEF-0474-A")
    bez_srodka = wstaw("KSEF-0474-B")
    bez_wpisu = wstaw("KSEF-0474-C")
    dziennik.zapisz(
        conn,
        operacja="ksiegowanie_faktury_zakupu",
        encja="kpir_wpis",
        dane_po={"kpir_wpis_id": 1, "faktura_zakupu_id": trafiona, "srodek_trwaly": True},
    )
    dziennik.zapisz(
        conn,
        operacja="ksiegowanie_faktury_zakupu",
        encja="kpir_wpis",
        dane_po={"kpir_wpis_id": 2, "faktura_zakupu_id": bez_srodka, "srodek_trwaly": False},
    )
    conn.commit()
    assert conn.execute("SELECT id, srodek_trwaly_bez_rejestru FROM faktura_zakupu ORDER BY id").fetchall() == [
        (trafiona, 0),
        (bez_srodka, 0),
        (bez_wpisu, 0),
    ]

    db.migruj(conn)

    assert dict(conn.execute("SELECT id, srodek_trwaly_bez_rejestru FROM faktura_zakupu").fetchall()) == {
        trafiona: 1,
        bez_srodka: 0,
        bez_wpisu: 0,
    }


def test_migracja_0485_odpowiedz_samochodu_z_dziennika_przyjecia(tmp_path):
    """0485 wypełnia `samochod_osobowy` tylko z tego, co wynika na pewno. Ręcznie: KŚT 741 z kategorią „b” daje 1;
    KŚT 741 bez kategorii daje 1 z samego symbolu; KŚT 745 z kategorią „a” daje 1. KŚT 745 bez kategorii zostaje NULL,
    także gdy w dzienniku przyjęcia jest klucz `kategoria_samochodu` o wartości null: ten klucz istniał przed pytaniem
    o samochód osobowy, więc null w nim znaczy „nie zapytano”, a nie „nieosobowy”."""
    katalog = tmp_path / "przed0485"
    katalog.mkdir()
    for plik in db.dostepne_migracje():
        if plik.stem != "0485_samochod_osobowy_odpowiedz":
            shutil.copy(plik, katalog / plik.name)
    conn = db.polacz(tmp_path / "przed0485.db")
    db.migruj(conn, katalog=katalog)

    def wstaw(nazwa: str, kst: str, kategoria: str | None) -> int:
        cur = conn.execute(
            "INSERT INTO srodek_trwaly (nazwa, kst, data_przyjecia, wartosc_poczatkowa, stawka_amortyzacji_roczna, "
            "kategoria_samochodu) VALUES (?, ?, '2026-07-15', '300000', '0.18', ?)",
            (nazwa, kst, kategoria),
        )
        return cur.lastrowid

    osobowy_741 = wstaw("Osobowy", "741", "b")
    osobowy_741_bez_kat = wstaw("Osobowy bez kategorii", "741", None)
    elektryk_a = wstaw("Elektryk osobowy", "745", "a")
    z_kluczem_null = wstaw("Ciężarówka elektryczna", "745", None)
    bez_klucza = wstaw("Stary elektryk", "745", None)
    dziennik.zapisz(
        conn,
        operacja="przyjecie_srodka_trwalego",
        encja="srodek_trwaly",
        encja_id=z_kluczem_null,
        dane_po={"id": z_kluczem_null, "kategoria_samochodu": None},
    )
    dziennik.zapisz(
        conn,
        operacja="przyjecie_srodka_trwalego",
        encja="srodek_trwaly",
        encja_id=bez_klucza,
        dane_po={"id": bez_klucza, "nazwa": "Stary elektryk"},
    )
    conn.commit()

    db.migruj(conn)

    assert dict(conn.execute("SELECT id, samochod_osobowy FROM srodek_trwaly").fetchall()) == {
        osobowy_741: 1,
        osobowy_741_bez_kat: 1,
        elektryk_a: 1,
        z_kluczem_null: None,
        bez_klucza: None,
    }


def test_migracja_0486_data_zaplaty_nabycia_zostaje_pusta_i_przyjmuje_tylko_date(tmp_path):
    """0486 dodaje `data_zaplaty` do nabycia z UE. Wiersz zapisany przed nią dostaje NULL: jego zapłaty program nie zna
    i nie zgaduje jej z dat dokumentu. CHECK odrzuca datę, której nie ma w kalendarzu (13. miesiąc), a RRRR-MM-DD przechodzi.
    Ręcznie: WNT 1 000,00 zł netto, 23 % = 230,00 zł VAT, prawo pełne."""
    katalog = tmp_path / "przed0486"
    katalog.mkdir()
    for plik in db.dostepne_migracje():
        if plik.stem < "0486":
            shutil.copy(plik, katalog / plik.name)
    conn = db.polacz(tmp_path / "przed0486.db")
    db.migruj(conn, katalog=katalog)
    conn.execute(
        "INSERT INTO rejestr_vat_nabycie_towarow (okres, rodzaj, kod_kraju_tin, nr_kontrahenta, nazwa_kontrahenta, "
        "dowod, data_wystawienia, data_obowiazku, waluta, kwota_waluty, netto_pln, stawka_vat, podatek_pln, "
        "prawo_do_odliczenia, vat_do_odliczenia_pln) VALUES ('2027-02', 'WNT', 'DE', '123456789', 'Muster GmbH', "
        "'DE-FV/2027/1', '2027-02-15', '2027-02-15', 'PLN', '1000.00', '1000.00', '23', '230.00', 'pelne', '230.00')"
    )
    conn.commit()

    db.migruj(conn)

    assert conn.execute("SELECT dowod, data_zaplaty FROM rejestr_vat_nabycie_towarow").fetchall() == [
        ("DE-FV/2027/1", None)
    ]
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE rejestr_vat_nabycie_towarow SET data_zaplaty = '2027-13-01'")
    conn.execute("UPDATE rejestr_vat_nabycie_towarow SET data_zaplaty = '2027-03-20'")
    assert conn.execute("SELECT data_zaplaty FROM rejestr_vat_nabycie_towarow").fetchone()[0] == "2027-03-20"
    conn.close()


def test_migracja_0487_sytuacje_tabele_puste_i_wpis_kpir_bez_zmian(tmp_path):
    """0487 dodaje trzy puste tabele spraw sytuacji podatkowych. Baza z wpisem KPiR sprzed tej migracji dostaje je,
    a wpis zostaje taki sam: migracja niczego nie przenosi ani nie przelicza."""
    katalog = tmp_path / "przed0487"
    katalog.mkdir()
    for plik in db.dostepne_migracje():
        if plik.stem < "0487":
            shutil.copy(plik, katalog / plik.name)
    conn = db.polacz(tmp_path / "przed0487.db")
    db.migruj(conn, katalog=katalog)
    conn.execute(
        "INSERT INTO kpir_wpis (rok, lp, miesiac, data_zdarzenia, kol8_opis, kol11_razem_przychod, zrodlo_typ) "
        "VALUES (2026, 1, '2026-10', '2026-10-05', 'Usługa testowa', '1000.00', 'faktura_sprzedazy')"
    )
    conn.commit()
    wpis_przed = conn.execute("SELECT * FROM kpir_wpis").fetchall()

    db.migruj(conn)

    assert conn.execute("SELECT * FROM kpir_wpis").fetchall() == wpis_przed
    for tabela in ("sytuacja_odpowiedz", "sytuacja_decyzja", "sytuacja_dowod"):
        assert conn.execute(f"SELECT COUNT(*) FROM {tabela}").fetchone()[0] == 0
    conn.close()


def test_migracja_0491_decyzja_paczki_tabela_pusta_i_wpis_kpir_bez_zmian(tmp_path):
    """0491 dodaje pustą tabelę decyzji paczki. Baza z wpisem KPiR sprzed tej migracji dostaje ją, a wpis zostaje taki
    sam: migracja niczego nie przenosi ani nie przelicza."""
    katalog = tmp_path / "przed0491"
    katalog.mkdir()
    for plik in db.dostepne_migracje():
        if plik.stem < "0491":
            shutil.copy(plik, katalog / plik.name)
    conn = db.polacz(tmp_path / "przed0491.db")
    db.migruj(conn, katalog=katalog)
    conn.execute(
        "INSERT INTO kpir_wpis (rok, lp, miesiac, data_zdarzenia, kol8_opis, kol11_razem_przychod, zrodlo_typ) "
        "VALUES (2026, 1, '2026-10', '2026-10-05', 'Usługa testowa', '1000.00', 'faktura_sprzedazy')"
    )
    conn.commit()
    wpis_przed = conn.execute("SELECT * FROM kpir_wpis").fetchall()

    db.migruj(conn)

    assert conn.execute("SELECT * FROM kpir_wpis").fetchall() == wpis_przed
    assert conn.execute("SELECT COUNT(*) FROM decyzja_paczki").fetchone()[0] == 0
    conn.close()


def test_decyzja_paczki_jedna_czynna_na_klucz_i_nip_podmiotu(conn):
    """Druga czynna decyzja dla tego samego klucza odpada na indeksie `decyzja_paczki_czynna_klucz`. Decyzja zastąpiona
    przechodzi, a jej `entity_id` dostaje NIP podmiotu z wyzwalacza, tak jak w tabelach z migracji 0061."""
    db.migruj(conn)
    oznacz_podmiot(conn)
    wstaw = (
        "INSERT INTO decyzja_paczki (klucz, odcisk_danych, powod, stan) VALUES ('zakup:41', 'abc123', 'pytanie', ?)"
    )
    conn.execute(wstaw, ("czynna",))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(wstaw, ("czynna",))
    conn.execute(wstaw, ("zastapiona",))

    nip = conn.execute("SELECT entity_id FROM podmiot").fetchone()[0]
    assert conn.execute("SELECT entity_id FROM decyzja_paczki WHERE stan = 'zastapiona'").fetchone()[0] == nip
    assert conn.execute("SELECT COUNT(*) FROM decyzja_paczki").fetchone()[0] == 2


def test_sytuacja_decyzja_jedna_pierwsza_decyzja_na_karte_i_klucz(conn):
    """Dwie decyzje bez poprzedniej dla tej samej karty i klucza: pierwsza przechodzi, druga odpada na indeksie
    `sytuacja_decyzja_pierwsza`. Nowa decyzja wskazuje poprzednią przez `poprzednia_id`, nie zastępuje jej."""
    db.migruj(conn)
    wstaw = (
        "INSERT INTO sytuacja_decyzja (karta, klucz, rodzaj, kod_stanu, obraz) "
        "VALUES ('B01', 'JPK_V7M:2026-10', 'nie_dotyczy', '1a2b3c4d5e6f', '{}')"
    )
    conn.execute(wstaw)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(wstaw)
    assert conn.execute("SELECT COUNT(*) FROM sytuacja_decyzja").fetchone()[0] == 1


def test_sytuacja_odpowiedz_nie_zmienia_sie_i_dostaje_nip_podmiotu(conn):
    """Odpowiedzi nie zmienia się i nie usuwa się, bo zostaje jako ślad; nowa odpowiedź to nowy wiersz. Wiersz zapisany
    bez `entity_id` dostaje NIP podmiotu z wyzwalacza, tak jak tabele z migracji 0016."""
    db.migruj(conn)
    oznacz_podmiot(conn)
    conn.execute(
        "INSERT INTO sytuacja_odpowiedz (karta, klucz, fakt, wartosc) "
        "VALUES ('B01', 'JPK_V7M:2026-10', 'zlozono_jpk', 'tak')"
    )
    with pytest.raises(sqlite3.IntegrityError, match="nie zmienia się"):
        conn.execute("UPDATE sytuacja_odpowiedz SET wartosc = 'nie'")
    with pytest.raises(sqlite3.IntegrityError, match="nie usuwa się"):
        conn.execute("DELETE FROM sytuacja_odpowiedz")
    conn.execute(
        "INSERT INTO sytuacja_odpowiedz (karta, klucz, fakt, wartosc) "
        "VALUES ('B01', 'JPK_V7M:2026-10', 'zlozono_jpk', 'nie')"
    )
    assert conn.execute("SELECT wartosc, entity_id FROM sytuacja_odpowiedz ORDER BY id").fetchall() == [
        ("tak", NIP_TESTOWY),
        ("nie", NIP_TESTOWY),
    ]


def test_migracja_0488_zapisuje_rodzaj_zakupu_z_ksef_w_pisowni_programu(tmp_path):
    """0488 zamienia rodzaj faktury zakupu z KSeF (`Kor`, `KorZal`) na pisownię programu (`KOR`, `KOR_ZAL`). Każdy
    zmieniony wiersz dostaje wpis `ksef_rodzaj_poprawiony` z poprzednią wartością. VAT, PEF, NULL i wiersz już poprawny
    zostają bez zmian i bez wpisu, bo były księgowane poprawnie albo program nie zna ich rodzaju."""
    katalog = tmp_path / "przed0488"
    katalog.mkdir()
    for plik in db.dostepne_migracje():
        if plik.stem < "0488":
            shutil.copy(plik, katalog / plik.name)
    conn = db.polacz(tmp_path / "przed0488.db")
    db.migruj(conn, katalog=katalog)
    for nr, rodzaj in enumerate(["Vat", "Kor", "Zal", "KorZal", "KorRoz", "VatPef", None, "KOR"], start=1):
        conn.execute(
            "INSERT INTO faktura_zakupu (nr_ksef, numer_faktury, sprzedawca_nip, nabywca_nip, data_wystawienia, "
            "data_przyjecia_ksef, data_nadania_numeru, data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml, "
            "rodzaj_faktury, status_walidacji_xsd, zrodlo) "
            "VALUES (?, ?, '1112223344', '1122003017', '2026-10-12', '2026-10-12T09:00:00+00:00', '2026-10-12', "
            "'2026-10-12T09:00:00+00:00', '100.00', '23.00', '123.00', 'PLN', 'x.xml', ?, 'ok', 'ksef')",
            (f"KSEF-{nr}", f"FV/{nr}/2026", rodzaj),
        )
    conn.commit()

    db.migruj(conn)

    assert conn.execute("SELECT rodzaj_faktury FROM faktura_zakupu ORDER BY id").fetchall() == [
        ("VAT",), ("KOR",), ("ZAL",), ("KOR_ZAL",), ("KOR_ROZ",), ("VatPef",), (None,), ("KOR",),
    ]
    slad = conn.execute(
        "SELECT encja, encja_id, dane_przed, dane_po FROM dziennik_zdarzen "
        "WHERE operacja = 'ksef_rodzaj_poprawiony' ORDER BY id"
    ).fetchall()
    assert [(w[0], w[1]) for w in slad] == [("faktura_zakupu", 2), ("faktura_zakupu", 3), ("faktura_zakupu", 4), ("faktura_zakupu", 5)]
    assert [json.loads(w[2])["rodzaj_faktury"] for w in slad] == ["Kor", "Zal", "KorZal", "KorRoz"]
    assert [json.loads(w[3])["rodzaj_faktury"] for w in slad] == ["KOR", "ZAL", "KOR_ZAL", "KOR_ROZ"]
    assert [json.loads(w[3])["nr_ksef"] for w in slad] == ["KSEF-2", "KSEF-3", "KSEF-4", "KSEF-5"]


def test_migracja_0499_import_uslug_bez_znacznika_zostaje_aktywny(tmp_path):
    """0499 dodaje do `rejestr_vat_import_uslug` znacznik anulowania. Import zapisany przed migracją dostaje NULL,
    czyli nadal wchodzi do JPK; wiersz i jego kwoty zostają takie same. Znacznik przyjmuje tylko niepusty powód."""
    katalog = tmp_path / "przed0499"
    katalog.mkdir()
    for plik in db.dostepne_migracje():
        if plik.stem < "0499":
            shutil.copy(plik, katalog / plik.name)
    conn = db.polacz(tmp_path / "przed0499.db")
    db.migruj(conn, katalog=katalog)
    conn.execute(
        "INSERT INTO faktura_zakupu (nr_ksef, numer_faktury, sprzedawca_nip, nabywca_nip, data_wystawienia, "
        "data_przyjecia_ksef, data_nadania_numeru, data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml, "
        "rodzaj_faktury, status_walidacji_xsd, zrodlo) "
        "VALUES ('KSEF-DE-1', 'DE-1', 'BRAK', '1122003017', '2026-09-08', '2026-09-08', '2026-09-08', "
        "'2026-09-08', '1000.00', '230.00', '1230.00', 'PLN', '', 'Vat', 'ok', 'ksef')"
    )
    conn.execute(
        "INSERT INTO rejestr_vat_import_uslug (okres, faktura_zakupu_id, nr_kontrahenta, nazwa_kontrahenta, "
        "dowod_sprzedazy, data_wystawienia, k_27, k_28) "
        "VALUES ('2026-09', 1, 'BRAK', 'Muster GmbH', 'DE-1', '2026-09-08', '1000.00', '230.00')"
    )
    conn.commit()
    wiersz_przed = conn.execute("SELECT * FROM rejestr_vat_import_uslug").fetchall()

    db.migruj(conn)

    assert conn.execute("SELECT * FROM rejestr_vat_import_uslug").fetchall() == [wiersz_przed[0] + (None, None)]
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE rejestr_vat_import_uslug SET anulowany_powod = '   ' WHERE id = 1")
    conn.close()


def test_migracja_0344_nie_oddaje_id_usunietej_informacji_pit(tmp_path):
    """Przebudowa `informacja_pit` w 0344 gubiła licznik AUTOINCREMENT, bo `DROP TABLE`
    kasuje wiersz `sqlite_sequence`. Id usuniętej informacji wracało do obiegu, a jak w 0047 licznik ma przejść
    na nową tabelę przed `DROP`. Test: migracje do 0343, dwie informacje (id 1 i 2), usunięcie id 2, potem 0344.
    Następne id musi być 3, nie 2."""
    katalog = tmp_path / "migracje_do_0343"
    katalog.mkdir()
    for plik in db.MIGRACJE_DIR.glob("*.sql"):
        if plik.name < "0344":
            shutil.copy(plik, katalog / plik.name)
    conn = db.polacz(tmp_path / "informacje.db")
    try:
        db.migruj(conn, katalog)
        for _ in range(2):
            conn.execute(
                "INSERT INTO informacja_pit (rok, rodzaj_informacji, platnik_nazwa, platnik_nip, zrodlo, "
                "przychod, koszty_uzyskania, dochod, zaliczka, skladki_spoleczne) "
                "VALUES (2026, 'PIT-11', 'Pracodawca testowy', '5252248481', 'stosunek_pracy', "
                "'1000.00', '0.00', '1000.00', '0.00', '0.00')"
            )
        conn.execute("DELETE FROM informacja_pit WHERE id = 2")
        conn.commit()

        plik_0344 = db.MIGRACJE_DIR / "0344_pit36_stan_cywilny_malzonek_osobno.sql"
        shutil.copy(plik_0344, katalog / plik_0344.name)
        db.migruj(conn, katalog)
        conn.execute(
            "INSERT INTO informacja_pit (rok, rodzaj_informacji, platnik_nazwa, platnik_nip, zrodlo, "
            "przychod, koszty_uzyskania, dochod, zaliczka, skladki_spoleczne) "
            "VALUES (2026, 'PIT-11', 'Pracodawca testowy', '5252248481', 'stosunek_pracy', "
            "'1000.00', '0.00', '1000.00', '0.00', '0.00')"
        )
        nowe_id = conn.execute("SELECT MAX(id) FROM informacja_pit").fetchone()[0]
    finally:
        conn.close()

    assert nowe_id == 3


def test_remanent_miesieczny_i_nadwyzka_otwarcia_maja_znacznik_podmiotu(conn: sqlite3.Connection):
    """0321 wraca do treści ze scal-08, więc tabelę remanentu miesięcznego dokłada 0421, a znacznik podmiotu
    nadwyżki z 0321 dokłada 0402 (jak w 0016). Wiersz wstawiony bez `entity_id` dostaje NIP podmiotu z wyzwalacza:
    sama tabela w bazie bez tej migracji nie istnieje (`no such table`)."""
    db.migruj(conn)
    conn.execute("INSERT INTO podmiot (id, entity_id, nazwa) VALUES (1, '1122003017', 'Firma testowa')")

    conn.execute(
        "INSERT INTO remanent_miesieczny (miesiac, wartosc, data) VALUES ('2026-06', '50000', '2026-06-30')"
    )
    conn.execute("INSERT INTO jpk_nadwyzka_otwarcia (okres, kwota) VALUES ('2026-06', '0')")

    assert conn.execute("SELECT entity_id FROM remanent_miesieczny").fetchall() == [("1122003017",)]
    assert conn.execute("SELECT entity_id FROM jpk_nadwyzka_otwarcia").fetchall() == [("1122003017",)]


def test_migracja_0402_dokleja_znacznik_do_nadwyzki_sprzed_migracji(tmp_path):
    """Uwaga N4. Wiersz `jpk_nadwyzka_otwarcia` wstawiony przed 0402 nie ma znacznika, a wyzwalacz działa tylko przy
    wstawieniu. Ta migracja dokleja go jednorazowo z podmiotu, więc po migracji wiersz ma NIP podmiotu, a nie pusty tekst.
    Ta sama trójka co w teście 0254: katalog bez 0402, wiersz, dokończenie migracji."""
    katalog = tmp_path / "przed0402"
    katalog.mkdir()
    for plik in db.dostepne_migracje():
        if plik.stem != "0402_znacznik_podmiotu_nadwyzka_chorobowa":
            shutil.copy(plik, katalog / plik.name)
    conn = db.polacz(tmp_path / "przed0402.db")
    db.migruj(conn, katalog=katalog)
    conn.execute("INSERT INTO podmiot (id, entity_id, nazwa) VALUES (1, '1122003017', 'Firma testowa')")
    conn.execute("INSERT INTO jpk_nadwyzka_otwarcia (okres, kwota) VALUES ('2026-06', '0')")
    conn.commit()

    db.migruj(conn)

    assert conn.execute("SELECT entity_id FROM jpk_nadwyzka_otwarcia").fetchall() == [("1122003017",)]


def test_migracja_0424_oznacza_przemieszczenie_sprzed_migracji_i_przyjmuje_jeden_dowod(tmp_path):
    """0424 dokłada dowód wywozu i stawkę krajową przemieszczenia. Przemieszczenie zapisane przed nią dostaje
    `zapisany_przed_0424 = 1`, żeby JPK nie zmienił jego stawki bez decyzji człowieka; nowe przemieszczenie ma 0.
    Dowód jest jeden na przemieszczenie (UNIQUE), a pusty opis odrzuca CHECK."""
    katalog = tmp_path / "przed0424"
    katalog.mkdir()
    for plik in db.dostepne_migracje():
        if plik.stem[:4] < "0424":
            shutil.copy(plik, katalog / plik.name)
    conn = db.polacz(tmp_path / "przed0424.db")
    db.migruj(conn, katalog=katalog)
    conn.execute("INSERT INTO podmiot (id, entity_id, nazwa) VALUES (1, '1122003017', 'Firma testowa')")
    conn.execute(
        "INSERT INTO rejestr_vat_przemieszczenie (okres, dowod_sprzedazy, data_przemieszczenia, rodzaj, podstawa, "
        "kraj, nr_vat_ue, wartosc, k_21) VALUES ('2027-04', 'WEW/2027/0001', '2027-03-15', 'wdt', 'art. 13 ust. 3', "
        "'DE', 'DE123456789', '10000.00', '10000.00')"
    )
    conn.commit()

    db.migruj(conn)

    assert conn.execute("SELECT zapisany_przed_0424, stawka_krajowa FROM rejestr_vat_przemieszczenie").fetchall() == [
        (1, None)
    ]
    conn.execute(
        "INSERT INTO dowod_wywozu_przemieszczenia (przemieszczenie_id, data_otrzymania, dokument) "
        "VALUES (1, '2027-05-10', 'CMR 1')"
    )
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO dowod_wywozu_przemieszczenia (przemieszczenie_id, data_otrzymania, dokument) "
            "VALUES (1, '2027-05-11', 'CMR 2')"
        )
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "UPDATE rejestr_vat_przemieszczenie SET stawka_krajowa = '7' WHERE id = 1"
        )
    assert conn.execute("SELECT entity_id FROM dowod_wywozu_przemieszczenia").fetchall() == [("1122003017",)]


def _baza_przed_0356(tmp_path) -> sqlite3.Connection:
    """Baza z migracjami sprzed 0356 (w tym 0321), na której 0356 zastaje dane."""
    katalog = tmp_path / "przed0356"
    katalog.mkdir()
    for plik in db.dostepne_migracje():
        if plik.stem[:4] < "0356":
            shutil.copy(plik, katalog / plik.name)
    conn = db.polacz(tmp_path / "przed0356.db")
    db.migruj(conn, katalog=katalog)
    return conn


def test_migracja_0356_zachowuje_srodek_trwaly_z_0321(tmp_path):
    """0356 przebudowuje `rejestr_vat_nabycie_towarow` i bez kopiowania kolumny `srodek_trwaly` (0321)
    gubi wybór K_41 albo K_43. Wiersz z wyborem 1 przed 0356 ma go zachować po migracji."""
    conn = _baza_przed_0356(tmp_path)
    conn.execute(
        "INSERT INTO rejestr_vat_nabycie_towarow (okres, rodzaj, nr_kontrahenta, nazwa_kontrahenta, dowod, "
        "data_wystawienia, data_obowiazku, waluta, kwota_waluty, netto_pln, stawka_vat, podatek_pln, srodek_trwaly) "
        "VALUES ('2026-03', 'IMP', 'DE111', 'Testowy', 'IMP/1', '2026-03-02', '2026-03-02', 'PLN', "
        "'1000.00', '1000.00', '23', '230.00', 1)"
    )
    conn.commit()

    db.migruj(conn)

    assert conn.execute("SELECT okres, srodek_trwaly FROM rejestr_vat_nabycie_towarow").fetchall() == [
        ("2026-03", 1)
    ]


def test_udzial_pojazdu_nabycia_zostaje_po_przebudowie_tabeli_w_0356(tmp_path):
    """0356 przebudowuje `rejestr_vat_nabycie_towarow` ze stałą listą kolumn, więc `udzial_pojazdu` musi powstać po niej.
    Stary wiersz z częściowym prawem dostaje 'nieznany', wiersz z pełnym prawem zostaje bez udziału."""
    conn = _baza_przed_0356(tmp_path)
    for dowod, prawo, proporcja in (("IMP/1", "czesciowe", "0.5"), ("IMP/2", "pelne", None)):
        conn.execute(
            "INSERT INTO rejestr_vat_nabycie_towarow (okres, rodzaj, nr_kontrahenta, nazwa_kontrahenta, dowod, "
            "data_wystawienia, data_obowiazku, waluta, kwota_waluty, netto_pln, stawka_vat, podatek_pln, "
            "prawo_do_odliczenia, proporcja_odliczenia) "
            "VALUES ('2026-03', 'IMP', 'DE111', 'Testowy', ?, '2026-03-02', '2026-03-02', 'PLN', "
            "'1000.00', '1000.00', '23', '230.00', ?, ?)",
            (dowod, prawo, proporcja),
        )
    conn.commit()

    db.migruj(conn)

    assert conn.execute("SELECT dowod, udzial_pojazdu FROM rejestr_vat_nabycie_towarow ORDER BY id").fetchall() == [
        ("IMP/1", "nieznany"),
        ("IMP/2", None),
    ]


def test_migracja_0356_strata_bez_odliczenia_przed_programem_dostaje_zero(tmp_path):
    """Strata z `odliczono_przed_programem` 0.00 nic wcześniej nie odliczyła, więc odpowiedź o jednorazowe
    odliczenie jest znana (0) i zaliczki nie odmawiają. Strata z kwotą wcześniej odliczoną zostaje bez
    odpowiedzi (NULL), bo program nie zgaduje."""
    conn = _baza_przed_0356(tmp_path)
    conn.execute(
        "INSERT INTO strata_z_lat (rok_powstania, kwota, pochodzenie, odliczono_przed_programem) "
        "VALUES (2024, '50000.00', 'reczne', '0.00'), (2023, '20000.00', 'reczne', '00.00'), "
        "(2022, '90000.00', 'reczne', '1000.00')"
    )
    conn.commit()

    db.migruj(conn)

    wynik = dict(conn.execute("SELECT rok_powstania, jednorazowe_przed_programem FROM strata_z_lat").fetchall())
    assert wynik == {2024: 0, 2023: 0, 2022: None}
    assert straty.wczytaj_strate(conn, 1).jednorazowe_przed_programem is False


def test_migracja_0518_indeks_dekret_dokument_zawaza_wyszukiwanie_po_dokumencie(conn: sqlite3.Connection):
    """Wyszukiwanie dekretów po `dokument_id` idzie po indeksie `idx_dekret_dokument`, a nie skanuje tabeli.

    Na starym kodzie indeksu nie ma, więc plan zapytania to `SCAN dekret` i asercja na nazwę indeksu pada."""
    db.migruj(conn)
    plan = " | ".join(
        w[3] for w in conn.execute("EXPLAIN QUERY PLAN SELECT id FROM dekret WHERE dokument_id = 1").fetchall()
    )

    assert "idx_dekret_dokument" in plan
    assert "SCAN dekret" not in plan
