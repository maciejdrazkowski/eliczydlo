"""Liczby przepisowe na stronie czytane z rejestru reguł.

Trasa bierze wartość z `podatki/rejestr_regul.py` i podaje szablonowi gotowy napis,
więc zmiana reguły w rejestrze zmienia tekst na stronie. Test podmienia regułę przez
`monkeypatch` i sprawdza HTML: liczba z rejestru jest w odpowiedzi, stara nie.

MUTACJA-DOWOD: wpisanie na stałe `9%` w `web/trasy/cit.py::_brak_profilu` czerwieni
`test_strona_cit_bez_kartoteki_podaje_stawke_z_rejestru` po podmianie reguły.
"""

from __future__ import annotations

import dataclasses
from decimal import Decimal

import pytest

from eliczydlo.podatki import rejestr_regul
from tests.web.pomocnicze import zaloguj
from tests.web.test_web_cit import SPOLKA
from tests.web.test_web_lista_plac import _przygotuj_liste


def _podmien(monkeypatch: pytest.MonkeyPatch, klucz: str, wartosc: Decimal) -> None:
    """Ta sama wartość we wszystkich oknach dat klucza; daty zostają, więc odczyt idzie tą samą drogą."""
    reguly = tuple(dataclasses.replace(r, wartosc=wartosc) if r.klucz == klucz else r for r in rejestr_regul.REGULY)
    monkeypatch.setattr(rejestr_regul, "REGULY", reguly)


@SPOLKA
def test_strona_cit_bez_kartoteki_podaje_stawke_z_rejestru(
    klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna, monkeypatch
):
    _podmien(monkeypatch, rejestr_regul.CIT_STAWKA_OBNIZONA, Decimal("0.12"))
    zaloguj(klient, zegar)
    odp = klient.get("/cit")
    assert odp.status_code == 200
    # Komunikat o braku kartoteki: obie stawki z rejestru, bez stałej „9%”.
    assert "stawką 12% czy 19%" in odp.text
    assert "stawką 9%" not in odp.text


def test_zakup_pokazuje_stawke_5_z_rejestru(klient, konto, zegar, ustawienia, baza_ksiegowa, monkeypatch):
    _podmien(monkeypatch, rejestr_regul.VAT_STAWKA_OBNIZONA_5, Decimal("0.06"))
    zaloguj(klient, zegar)
    odp = klient.get("/faktury-zakup")
    assert odp.status_code == 200
    assert '<option value="5">6%</option>' in odp.text
    assert '<option value="5">5%</option>' not in odp.text


def test_srodki_trwale_pokazuje_limit_kategorii_z_rejestru(
    klient, konto, zegar, ustawienia, baza_ksiegowa, monkeypatch
):
    _podmien(monkeypatch, rejestr_regul.SAMOCHOD_LIMIT_KAT_A, Decimal("300000"))
    zaloguj(klient, zegar)
    odp = klient.get("/srodki-trwale")
    assert odp.status_code == 200
    assert "300 000 zł" in odp.text
    assert "225 000 zł" not in odp.text


def test_srodki_trwale_pokazuje_limit_lit_c_przed_2026_z_rejestru(
    klient, konto, zegar, ustawienia, baza_ksiegowa, monkeypatch
):
    # Samochód wprowadzony przed 1.01.2026 ma w lit. c dotychczasowy limit (art. 30 ustawy z 2.12.2021).
    _podmien(monkeypatch, rejestr_regul.SAMOCHOD_LIMIT_KAT_C_PRZED_2026, Decimal("160000"))
    zaloguj(klient, zegar)
    odp = klient.get("/srodki-trwale")
    assert odp.status_code == 200
    assert "wprowadzony przed 1.01.2026: 160 000 zł" in odp.text


def test_korekty_vat_pokazuja_okresy_i_progi_z_rejestru(klient, konto, zegar, ustawienia, baza_ksiegowa, monkeypatch):
    # Art. 91 ust. 2 i 7c, art. 89a ust. 1a: 11 lat dla nieruchomości, próg 16 000 zł, 100 dni.
    _podmien(monkeypatch, rejestr_regul.VAT_LATA_KOREKTY_NIERUCHOMOSCI, Decimal("11"))
    _podmien(monkeypatch, rejestr_regul.VAT_PROG_KORYGOWANIA_SRODKA, Decimal("16000"))
    _podmien(monkeypatch, rejestr_regul.VAT_DNI_ULGI_ZLE_DLUGI, Decimal("100"))
    zaloguj(klient, zegar)
    odp = klient.get("/vat-jpk")
    assert odp.status_code == 200
    assert "powyżej 16 000 zł idzie do K_44" in odp.text
    assert "a 11 lat dla nieruchomości" in odp.text
    assert '<option value="tak">tak, 11 lat</option>' in odp.text
    assert "Po 100 dniach od terminu płatności" in odp.text
    assert "Po 90 dniach" not in odp.text


def test_zawieszenie_krs_pokazuje_maksimum_miesiecy_z_rejestru(
    klient, konto, zegar, ustawienia, baza_ksiegowa, monkeypatch
):
    # Art. 23 ust. 2 Prawa przedsiębiorców: spółka z KRS zawiesza od 30 dni do 24 miesięcy.
    _podmien(monkeypatch, rejestr_regul.ZAWIESZENIE_KRS_MAKS_MIESIECY, Decimal("18"))
    zaloguj(klient, zegar)
    odp = klient.get("/skrzynka")
    assert odp.status_code == 200
    assert "od 30 dni do 18 miesięcy od początku" in odp.text
    assert "do 24 miesięcy" not in odp.text


def test_ryczalt_pkt_4_powiazany_pokazuje_stawke_od_poczatku_obowiazywania(
    klient, konto, zegar, ustawienia, baza_ksiegowa, monkeypatch
):
    # Art. 12 ust. 1 pkt 4 ustawy o ryczałcie: 15 % od 1.01.2027 r. Stawka czytana od dnia, od którego obowiązuje.
    _podmien(monkeypatch, rejestr_regul.RYCZALT_STAWKA_PKT_4_POWIAZANY, Decimal("0.18"))
    zaloguj(klient, zegar)
    odp = klient.get("/ryczalt")
    assert odp.status_code == 200
    assert "dla punktu 4 od 01.01.2027 stawka 18 % od nadwyżki progu" in odp.text
    assert "stawka 15 %" not in odp.text


def test_kontrahenci_prog_listy_pochodzi_z_prawa_przedsiebiorcow(
    klient, konto, zegar, ustawienia, baza_ksiegowa, monkeypatch
):
    # Nagłówek „Do zapłaty” podaje próg z rejestru, z którego liczy się lista (art. 19 pkt 2 Prawa przedsiębiorców),
    # a nie próg MPP z art. 108a ust. 1a ustawy o VAT, który zostaje na 15 000 zł.
    _podmien(monkeypatch, rejestr_regul.PRAWO_PRZEDS_PROG_TRANSAKCJI, Decimal("12000"))
    zaloguj(klient, zegar)
    odp = klient.get("/kontrahenci")
    assert odp.status_code == 200
    assert "każda z oznaczeniem progu 12 000 zł" in odp.text
    assert "oznaczeniem progu 15 000 zł" not in odp.text


def test_czynnosci_pcc_pokazuje_termin_z_rejestru(klient, konto, zegar, ustawienia, baza_ksiegowa, monkeypatch):
    # Art. 10 ust. 1 ustawy o PCC: 14 dni od powstania obowiązku podatkowego.
    _podmien(monkeypatch, rejestr_regul.PCC_ZGLOSZENIE_TERMIN_DNI, Decimal("21"))
    zaloguj(klient, zegar)
    odp = klient.get("/czynnosci-cywilnoprawne")
    assert odp.status_code == 200
    assert "Termin 21 dni przesuwa się" in odp.text
    assert "Termin 14 dni" not in odp.text


def test_kartoteka_pokazuje_kup_zwolnienia_i_wiek_studenta_z_rejestru(
    klient, konto, zegar, ustawienia, baza_ksiegowa, monkeypatch
):
    # Art. 22 ust. 9 pkt 4 (KUP 20 % dla zlecenia), art. 21 ust. 1 pkt 152 i 153, art. 6 ust. 4 ustawy systemowej.
    _podmien(monkeypatch, rejestr_regul.KUP_PROCENT_ZLECENIA, Decimal("0.25"))
    _podmien(monkeypatch, rejestr_regul.ZWOLNIENIE_POWROT_LAT, Decimal("5"))
    _podmien(monkeypatch, rejestr_regul.ZWOLNIENIE_RODZINA_DZIECI, Decimal("3"))
    _podmien(monkeypatch, rejestr_regul.ZUS_STUDENT_WIEK_DO_LAT, Decimal("27"))
    zaloguj(klient, zegar)
    odp = klient.get("/kartoteka-placowa")
    assert odp.status_code == 200
    assert "25% (zlecenie, dzieło)" in odp.text
    assert "Pkt 152 liczy 5 lata od podanego roku" in odp.text
    assert "co najmniej 3 dzieci" in odp.text
    assert "Student do 27 lat" in odp.text


def test_panel_dra_czyta_stopy_zasilku_z_rejestru(klient, konto, csrf_sesji, ustawienia, monkeypatch):
    # Art. 31 ust. 3 (81,5 % przy wniosku z art. 30a), art. 30a ust. 1 (21 dni po porodzie), art. 36 ust. 1 (12 miesięcy).
    # Formularz zasiłku pokazuje się przy umowie, więc `_przygotuj_liste` zakłada pracownicę. Stopa, termin
    # i liczba miesięcy są podmienione w rejestrze na 75 %, 14 dni i 6 miesięcy; strona ma je pokazać, a 81,5 % nie.
    _podmien(monkeypatch, rejestr_regul.ZASILEK_MACIERZYNSKI_STOPA_ART_30A, Decimal("0.75"))
    _podmien(monkeypatch, rejestr_regul.ZASILEK_TERMIN_WNIOSKU_30A_DNI, Decimal("14"))
    _podmien(monkeypatch, rejestr_regul.ZASILEK_MIESIECY_PODSTAWY, Decimal("6"))
    # Stawki 100 % w panelu (ciąża, dawca, wyrównanie do 100 %) też idą z rejestru, a nie ze stałej w szablonie.
    _podmien(monkeypatch, rejestr_regul.ZASILEK_CHOROBOWY_STOPA_100, Decimal("0.90"))
    _podmien(monkeypatch, rejestr_regul.ZASILEK_MACIERZYNSKI_STOPA_100, Decimal("0.95"))
    _przygotuj_liste(klient, csrf_sesji, ustawienia)

    odp = klient.get("/dra-rca-platnika?okres=2026-12")
    assert odp.status_code == 200
    assert "wniosek z art. 30a: 75 %" in odp.text
    assert "termin wniosku to 14 dni po porodzie" in odp.text
    assert "Czas pracy za 6 miesięcy przed miesiącem należności" in odp.text
    assert "bez wniosku 75 %" in odp.text
    assert "81,5" not in odp.text
    assert "niezdolność w ciąży: 90 %" in odp.text
    assert "badania albo pobranie dla dawcy: 90 %" in odp.text
    assert "wyrównanie do 95 %" in odp.text


@SPOLKA
def test_deklaracje_place_pokazuje_dzien_zaliczki_pit4_z_rejestru(
    klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna, monkeypatch
):
    # Dzień wpłaty zaliczki płatnika z rejestru reguł (PIT4_DZIEN_ZALICZKI), nie stała w szablonie.
    _podmien(monkeypatch, rejestr_regul.PIT4_DZIEN_ZALICZKI, Decimal("25"))
    zaloguj(klient, zegar)
    odp = klient.get("/deklaracje-place?rok=2026")
    assert odp.status_code == 200
    assert "wpłata do 25. dnia miesiąca następującego" in odp.text


def test_lista_plac_pokazuje_limity_samochodu_i_choroby_z_rejestru(
    klient, konto, csrf_sesji, ustawienia, monkeypatch
):
    # Art. 12 ust. 2a pkt 1 (250 zł do 60 kW) i art. 92 § 1 pkt 1 KP (33 dni, 14 dni po 50. roku życia).
    _podmien(monkeypatch, rejestr_regul.SAMOCHOD_PRYWATNY_DO_60KW, Decimal("300"))
    _podmien(monkeypatch, rejestr_regul.CHOROBOWE_LIMIT_DNI, Decimal("30"))
    lista_id = _przygotuj_liste(klient, csrf_sesji, ustawienia)
    odp = klient.get(f"/lista-plac?lista={lista_id}")
    assert odp.status_code == 200
    assert "do 60 kW (300 zł miesięcznie)" in odp.text
    assert "(30 dni, a 14 dni po 50. roku życia)" in odp.text
    assert "(33 dni, a 14" not in odp.text


def test_lista_plac_pokazuje_miesiace_podstawy_z_rejestru(klient, konto, csrf_sesji, ustawienia, monkeypatch):
    # Art. 38 ust. 2 ustawy zasiłkowej: odpowiedzi za liczbę miesięcy podstawy z rejestru, nie wpisaną na sztywno 12.
    _podmien(monkeypatch, rejestr_regul.ZASILEK_MIESIECY_PODSTAWY, Decimal("6"))
    lista_id = _przygotuj_liste(klient, csrf_sesji, ustawienia)
    odp = klient.get(f"/lista-plac?lista={lista_id}")
    assert odp.status_code == 200
    assert "RRRR-MM:tak:KWOTA;RRRR-MM:nie, 6 miesięcy przed należnością" in odp.text
    assert "12 miesięcy przed należnością" not in odp.text


def test_postepowania_pokazuje_termin_korekty_119g_z_rejestru(klient, konto, zegar, ustawienia, monkeypatch):
    # Art. 81b § 1a Ordynacji: korektę po zawiadomieniu z art. 200 § 3 przyjmuje się przez liczbę dni z rejestru.
    # Termin pokazuje ekran postępowań podatkowych (efa7b0162 przeniósł go z profilu), więc test czyta jego stronę.
    _podmien(monkeypatch, rejestr_regul.KOREKTA_119G_TERMIN_DNI, Decimal("7"))
    zaloguj(klient, zegar)
    odp = klient.get("/postepowania-podatkowe")
    assert odp.status_code == 200
    assert "korektę przyjmuje się przez 7 dni od doręczenia zawiadomienia z art. 200 § 3" in odp.text
    assert "przez 14 dni od doręczenia" not in odp.text
