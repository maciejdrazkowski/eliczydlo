"""Usługa estońskiego CIT na bazie: odmowy przed zapisem, kartoteka, podstawa, wpłaty, CIT-8E i dywidenda.

Liczby policzone ręcznie z przepisu:

* ZAW-RD złożone 20.01.2026 za rok od 1.01.2026 (w terminie, do 31.01.2026); termin z weekendem przechodzi na 2.02.2026;
* podział zysku 2026 uchwalony 30.06.2027, kwota 100 000 zł, ryczałt 10 % = 10 000 zł, płatny do 31.03.2028;
* ukryte zyski 5 000 zł z 15.03.2027, ryczałt 500 zł, wpłata do 20.04.2027;
* dywidenda z tego podziału 100 000 zł: PIT 19 % = 19 000 zł, pomniejszenie 90 % × 10 000 zł = 9 000 zł,
  PIT do zapłaty 10 000 zł.

MUTACJA-DOWOD: usunięcie odmowy `zloz_zawiadomienie` po terminie czerwieni
`test_zawiadomienie_po_terminie_nie_zmienia_kartoteki`; usunięcie odjęcia pomniejszenia w
`dywidenda` czerwieni `test_dywidenda_na_ryczalcie_pomniejsza_pit_o_90_procent_ryczaltu`.
"""

from __future__ import annotations

import hashlib
import json
import os
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

from eliczydlo.bledy import NieprawidloweDaneError, PodatkiError
from eliczydlo.core.plik_wyniku import PlikWynikuError, ponow_oczekujace
from eliczydlo.ksiegi import model as ksiegi_model
from eliczydlo.uslugi import cit as uslugi_cit
from eliczydlo.uslugi import dywidenda as uslugi_dywidenda
from eliczydlo.uslugi import estonski as uslugi_estonski
from tests.conftest import NIP_TESTOWY, kontekst_testowy
from tests.estonski_pomocnicze import konfiguracja, otworz_baze, plik_konfiguracji, spolka_pozostala_do_2025
from tests.web.pomocnicze_ekranow import zasiej_ksiegi

_OKRES = date(2026, 1, 1)
_WSZYSTKIE_TAK = {o: True for o in ("przychody_pasywne_ponizej_50", "zatrudnienie_lub_wydatki",
                                   "wspolnicy_osoby_fizyczne", "brak_udzialow_w_innych_podmiotach",
                                   "brak_sprawozdan_msr", "brak_wylaczen_art_28k")}


@pytest.fixture
def cfg(tmp_path: Path):
    return konfiguracja(tmp_path)


@pytest.fixture
def conn(tmp_path: Path):
    plik_konfiguracji(tmp_path)
    polaczenie = otworz_baze(tmp_path)
    spolka_pozostala_do_2025(polaczenie)
    yield polaczenie
    polaczenie.close()


def _zawiadomienie(conn, *, odpowiedzi=None, data_zlozenia=date(2026, 1, 20), stawka="maly",
                   okres=_OKRES, dzisiaj=date(2026, 1, 25)):
    uslugi_estonski.zapisz_oswiadczenia(
        conn,
        kontekst=kontekst_testowy("oświadczenia"),
        okres_od=okres,
        odpowiedzi=dict(_WSZYSTKIE_TAK) if odpowiedzi is None else odpowiedzi,
    )
    return uslugi_estonski.zloz_zawiadomienie(
        conn,
        kontekst=kontekst_testowy("ZAW-RD"),
        okres_od=okres,
        data_zlozenia=data_zlozenia,
        status_stawki=stawka,
        data_rozpoczecia=date(2026, 1, 1),
        dzisiaj=dzisiaj,
    )


def _status_roku(conn, rok, stawka, data_rozpoczecia=date(2026, 1, 1)):
    return uslugi_estonski.zapisz_status_roku(
        conn,
        kontekst=kontekst_testowy(f"status {rok}"),
        rok=rok,
        status_stawki=stawka,
        data_rozpoczecia=data_rozpoczecia,
    )


def _ryczalt(conn):
    """Ryczałt od 1.01.2026 z ZAW-RD złożonym w terminie. Stawka za 2027 potwierdzona osobno (mały podatnik),
    bo ZAW-RD obowiązuje tylko za rok złożenia."""
    zaw = _zawiadomienie(conn)
    _status_roku(conn, 2027, "maly")
    return zaw


def _liczba(conn, sql, *parametry):
    return conn.execute(sql, parametry).fetchone()[0]


def test_status_sprzeczny_z_zapisanym_ryczaltem_odmawia_i_nie_rusza_pozycji(conn):
    # Stan sprzed migracji 0254: pozycja 2026 policzona stawką 10 % z ZAW-RD (100 000 zł -> 10 000 zł),
    # a status za 2026 nie jest zapisany. Potwierdzenie 20 % dawałoby 20 000 zł: odmowa, pozycja zostaje.
    _zawiadomienie(conn)
    uslugi_estonski.dodaj_podstawe(
        conn, kontekst=kontekst_testowy("podstawa"), rodzaj="ukryte_zyski", data=date(2026, 3, 15),
        kwota=Decimal("100000"), rok_zysku=None, opis="Wypłata bez uchwały",
    )
    conn.execute("DELETE FROM estonski_status_roku WHERE rok = 2026")

    with pytest.raises(PodatkiError) as blad:
        _status_roku(conn, 2026, "pozostaly")

    assert blad.value.kod == "podatki.estonski_status_niezgodny_z_pozycjami"
    assert "nr 1 z 2026-03-15" in str(blad.value)
    assert _liczba(conn, "SELECT COUNT(*) FROM estonski_status_roku WHERE rok = 2026") == 0
    assert _liczba(conn, "SELECT ryczalt_grosze FROM estonski_podstawa WHERE id = 1") == 1000000

    _status_roku(conn, 2026, "maly")
    assert uslugi_estonski.status_roku(conn, 2026) == "maly"


def test_zmiana_oswiadczenia_dziala_na_polaczeniu_bez_row_factory(conn):
    # CLI i strona otwierają połączenie bez sqlite3.Row: poprzednia odpowiedź musi się czytać po indeksie.
    conn.row_factory = None
    uslugi_estonski.zapisz_oswiadczenia(
        conn, kontekst=kontekst_testowy("oświadczenia"), okres_od=_OKRES, odpowiedzi=dict(_WSZYSTKIE_TAK)
    )

    uslugi_estonski.zapisz_oswiadczenia(
        conn, kontekst=kontekst_testowy("oświadczenia"), okres_od=_OKRES, odpowiedzi={"brak_sprawozdan_msr": False}
    )

    assert uslugi_estonski.oswiadczenia(conn, okres_od=_OKRES)["brak_sprawozdan_msr"] is False


def test_zawiadomienie_zapisuje_wybor_w_kartotece_i_dziennik(conn):
    zaw = _ryczalt(conn)

    assert uslugi_estonski.status_roku(conn, 2026) == "maly"
    assert uslugi_cit.profil_lub_brak(conn, na_dzien=date(2026, 6, 1)).status_podatnika == "ryczalt"
    assert uslugi_cit.profil_lub_brak(conn, na_dzien=date(2025, 12, 31)).status_podatnika == "pozostaly"
    assert _liczba(conn, "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = ?", "estonski.zawiadomienie") == 1


def test_zawiadomienie_z_pierwszego_dnia_roboczego_po_weekendzie_przechodzi(conn):
    # 31.01.2026 to sobota: art. 12 § 5 OP przenosi termin na poniedziałek 2.02.2026, więc ZAW-RD z 2.02 jest w terminie.
    _zawiadomienie(conn, data_zlozenia=date(2026, 2, 2), dzisiaj=date(2026, 2, 2))

    assert uslugi_estonski.status_roku(conn, 2026) == "maly"
    assert uslugi_cit.profil_lub_brak(conn, na_dzien=date(2026, 6, 1)).status_podatnika == "ryczalt"


def test_zawiadomienie_po_przesunietym_terminie_nie_zmienia_kartoteki(conn):
    # Termin to 2.02.2026 (poniedziałek), więc 3.02.2026 jest po terminie.
    with pytest.raises(PodatkiError) as blad:
        _zawiadomienie(conn, data_zlozenia=date(2026, 2, 3), dzisiaj=date(2026, 2, 3))

    assert blad.value.kod == "podatki.estonski_zaw_po_terminie"
    assert uslugi_cit.profil_lub_brak(conn, na_dzien=date(2026, 6, 1)).status_podatnika == "pozostaly"
    assert _liczba(conn, "SELECT COUNT(*) FROM estonski_zawiadomienie") == 0


def test_niespelniony_warunek_odmawia_i_nic_nie_zapisuje(conn):
    # Rok 2029 jest po roku rozpoczęcia (2026) i dwóch kolejnych latach, więc „nie” w zatrudnieniu odmawia.
    odpowiedzi = dict(_WSZYSTKIE_TAK, zatrudnienie_lub_wydatki=False)

    with pytest.raises(PodatkiError) as blad:
        _zawiadomienie(
            conn, odpowiedzi=odpowiedzi, okres=date(2029, 1, 1), data_zlozenia=date(2029, 1, 20),
            dzisiaj=date(2029, 1, 25),
        )

    assert blad.value.kod == "podatki.estonski_warunek"
    assert "zatrudnienie_lub_wydatki" in str(blad.value)
    assert _liczba(conn, "SELECT COUNT(*) FROM estonski_zawiadomienie") == 0
    assert uslugi_cit.profil_lub_brak(conn, na_dzien=date(2026, 6, 1)).status_podatnika == "pozostaly"


def test_rozpoczynajacy_z_nie_przy_zatrudnieniu_wchodzi_w_ryczalt(conn):
    # Art. 28j ust. 2 pkt 2: warunek zatrudnienia nie dotyczy roku rozpoczęcia. Przed poprawką odpowiedź „nie”
    # odmawiała ZAW-RD.
    odpowiedzi = dict(_WSZYSTKIE_TAK, zatrudnienie_lub_wydatki=False)

    zaw = _zawiadomienie(conn, odpowiedzi=odpowiedzi, stawka="rozpoczynajacy")

    assert zaw.okres_od == _OKRES
    assert uslugi_estonski.status_roku(conn, 2026) == "rozpoczynajacy"
    assert _liczba(conn, "SELECT COUNT(*) FROM estonski_zawiadomienie") == 1
    assert uslugi_estonski.oswiadczenia(conn, okres_od=_OKRES)["zatrudnienie_lub_wydatki"] is False


def test_rozpoczynajacy_nadal_odmawia_przy_innym_niespelnionym_warunku(conn):
    odpowiedzi = dict(_WSZYSTKIE_TAK, zatrudnienie_lub_wydatki=False, brak_sprawozdan_msr=False)

    with pytest.raises(PodatkiError) as blad:
        _zawiadomienie(conn, odpowiedzi=odpowiedzi, stawka="rozpoczynajacy")

    assert blad.value.kod == "podatki.estonski_warunek"
    assert "brak_sprawozdan_msr" in str(blad.value)
    assert "zatrudnienie_lub_wydatki" not in str(blad.value)
    assert _liczba(conn, "SELECT COUNT(*) FROM estonski_zawiadomienie") == 0


def test_maly_w_roku_rozpoczecia_nie_odpowiada_na_zatrudnienie(conn):
    # Art. 28j ust. 2 pkt 2 dotyczy każdego podatnika rozpoczynającego działalność, a nie tylko statusu
    # „rozpoczynający”. Rok startu 2026 nie wymaga odpowiedzi „tak” na warunek zatrudnienia.
    zaw = _zawiadomienie(conn, odpowiedzi=dict(_WSZYSTKIE_TAK, zatrudnienie_lub_wydatki=False), stawka="maly")

    assert zaw.okres_od == _OKRES
    assert _liczba(conn, "SELECT COUNT(*) FROM estonski_zawiadomienie") == 1


def test_brak_oswiadczenia_odmawia_zamiast_zgadywac_warunku(conn):
    odpowiedzi = {k: v for k, v in _WSZYSTKIE_TAK.items() if k != "brak_sprawozdan_msr"}

    with pytest.raises(PodatkiError) as blad:
        _zawiadomienie(conn, odpowiedzi=odpowiedzi)

    assert blad.value.kod == "podatki.estonski_brak_oswiadczenia"
    assert "brak_sprawozdan_msr" in str(blad.value)


def test_zmiana_oswiadczenia_nadpisuje_wiersz_i_zostawia_slad_w_dzienniku(conn):
    uslugi_estonski.zapisz_oswiadczenia(conn, kontekst=kontekst_testowy("a"), okres_od=_OKRES,
                                        odpowiedzi={"brak_sprawozdan_msr": False})
    uslugi_estonski.zapisz_oswiadczenia(conn, kontekst=kontekst_testowy("b"), okres_od=_OKRES,
                                        odpowiedzi={"brak_sprawozdan_msr": True})

    assert uslugi_estonski.oswiadczenia(conn, okres_od=_OKRES) == {"brak_sprawozdan_msr": True}
    assert _liczba(conn, "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = ?",
                   "estonski.oswiadczenie") == 2


def test_nieznany_kod_oswiadczenia_odmawia(conn):
    with pytest.raises(PodatkiError) as blad:
        uslugi_estonski.zapisz_oswiadczenia(conn, kontekst=kontekst_testowy("x"), okres_od=_OKRES,
                                            odpowiedzi={"zgadniety": True})
    assert blad.value.kod == "podatki.estonski_nieznany_warunek"


def test_drugie_zawiadomienie_za_ten_sam_okres_odmawia(conn):
    _ryczalt(conn)
    with pytest.raises(PodatkiError) as blad:
        _zawiadomienie(conn)
    assert blad.value.kod == "podatki.estonski_zaw_istnieje"


def test_wybor_w_trakcie_roku_odmawia(conn):
    with pytest.raises(PodatkiError) as blad:
        _zawiadomienie(conn, okres=date(2026, 6, 1), data_zlozenia=date(2026, 6, 10), dzisiaj=date(2026, 6, 11))
    assert blad.value.kod == "podatki.estonski_wybor_w_roku"


def test_podzial_liczy_ryczalt_i_termin_do_konca_trzeciego_miesiaca(conn):
    _ryczalt(conn)

    wynik = uslugi_estonski.dodaj_podstawe(
        conn, kontekst=kontekst_testowy("podział"), rodzaj="podzielony_zysk", data=date(2027, 6, 30),
        kwota=Decimal("100000"), rok_zysku=2026, opis="Uchwała nr 1/2027",
    )

    assert wynik.podstawa.ryczalt_grosze == 1000000
    assert wynik.podstawa.termin_wplaty == date(2028, 3, 31)
    assert any("Brak ksiąg za rok 2026" in o for o in wynik.ostrzezenia)


def test_podzial_bez_roku_zysku_odmawia(conn):
    _ryczalt(conn)
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_estonski.dodaj_podstawe(
            conn, kontekst=kontekst_testowy("podział"), rodzaj="podzielony_zysk", data=date(2027, 6, 30),
            kwota=Decimal("100000"), rok_zysku=None, opis="Uchwała",
        )
    assert blad.value.kod == "podatki.estonski_brak_roku_zysku"


def test_zysk_roku_przed_ryczaltem_nie_jest_podstawa(conn):
    _ryczalt(conn)
    with pytest.raises(PodatkiError) as blad:
        uslugi_estonski.dodaj_podstawe(
            conn, kontekst=kontekst_testowy("podział"), rodzaj="podzielony_zysk", data=date(2027, 6, 30),
            kwota=Decimal("100000"), rok_zysku=2025, opis="Uchwała",
        )
    assert blad.value.kod == "podatki.estonski_zysk_przed_ryczaltem"


def test_ukryte_zyski_bez_roku_zysku_termin_20_dnia_nastepnego_miesiaca(conn):
    _ryczalt(conn)

    wynik = uslugi_estonski.dodaj_podstawe(
        conn, kontekst=kontekst_testowy("ukryte"), rodzaj="ukryte_zyski", data=date(2027, 3, 15),
        kwota=Decimal("5000"), rok_zysku=None, opis="Wypłata dla wspólnika bez uchwały",
    )

    assert wynik.podstawa.ryczalt_grosze == 50000
    assert wynik.podstawa.termin_wplaty == date(2027, 4, 20)


def test_ukryte_zyski_z_rokiem_zysku_odmawia(conn):
    _ryczalt(conn)
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_estonski.dodaj_podstawe(
            conn, kontekst=kontekst_testowy("ukryte"), rodzaj="ukryte_zyski", data=date(2027, 3, 15),
            kwota=Decimal("5000"), rok_zysku=2026, opis="x",
        )
    assert blad.value.kod == "podatki.estonski_rok_zysku_zbedny"


def test_podstawa_bez_opisu_odmawia(conn):
    _ryczalt(conn)
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_estonski.dodaj_podstawe(
            conn, kontekst=kontekst_testowy("ukryte"), rodzaj="ukryte_zyski", data=date(2027, 3, 15),
            kwota=Decimal("5000"), rok_zysku=None, opis="   ",
        )
    assert blad.value.kod == "podatki.estonski_opis"


def test_podstawa_poza_ryczaltem_odmawia(conn):
    _ryczalt(conn)
    with pytest.raises(PodatkiError) as blad:
        uslugi_estonski.dodaj_podstawe(
            conn, kontekst=kontekst_testowy("ukryte"), rodzaj="ukryte_zyski", data=date(2025, 3, 15),
            kwota=Decimal("5000"), rok_zysku=None, opis="x",
        )
    assert blad.value.kod == "podatki.estonski_poza_ryczaltem"
    assert _liczba(conn, "SELECT COUNT(*) FROM estonski_podstawa") == 0


def test_wplata_nadplaty_pozycji_odmawia_i_zapisuje_czesciowa(conn):
    _ryczalt(conn)
    poz = uslugi_estonski.dodaj_podstawe(
        conn, kontekst=kontekst_testowy("ukryte"), rodzaj="ukryte_zyski", data=date(2027, 3, 15),
        kwota=Decimal("5000"), rok_zysku=None, opis="x",
    ).podstawa

    with pytest.raises(PodatkiError) as blad:
        uslugi_estonski.zaplac(conn, kontekst=kontekst_testowy("wpłata"), podstawa_id=poz.id, kwota_zl=501)
    assert blad.value.kod == "podatki.estonski_nadplata_pozycji"

    pozycja = uslugi_estonski.zaplac(conn, kontekst=kontekst_testowy("wpłata"), podstawa_id=poz.id, kwota_zl=300)
    assert pozycja.podstawa.zaplacono_grosze == 30000


def test_cit8e_za_rok_przed_wzorem_odmawia(conn, cfg):
    _ryczalt(conn)
    with pytest.raises(PodatkiError) as blad:
        uslugi_estonski.cit8e(cfg, conn, kontekst=kontekst_testowy("cit8e"), rok=2026, imie="Jan",
                              nazwisko="Kowalski", data_wypelnienia=date(2027, 1, 10))
    assert blad.value.kod == "podatki.cit8e_rok_wzoru"


def test_cit8e_bez_imienia_odmawia(conn, cfg):
    _ryczalt(conn)
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_estonski.cit8e(cfg, conn, kontekst=kontekst_testowy("cit8e"), rok=2027, imie=" ",
                              nazwisko="Kowalski", data_wypelnienia=date(2028, 1, 10))
    assert blad.value.kod == "podatki.cit8e_kontakt"


def test_cit8e_zapisuje_plik_zwalidowany_schematem_i_dziennik(conn, cfg, tmp_path):
    _ryczalt(conn)
    uslugi_estonski.dodaj_podstawe(
        conn, kontekst=kontekst_testowy("ukryte"), rodzaj="ukryte_zyski", data=date(2027, 3, 15),
        kwota=Decimal("5000"), rok_zysku=None, opis="x",
    )

    wynik = uslugi_estonski.cit8e(cfg, conn, kontekst=kontekst_testowy("cit8e"), rok=2027, imie="Jan",
                                  nazwisko="Kowalski", data_wypelnienia=date(2028, 1, 10))

    assert wynik.sciezka == tmp_path / "biezace" / "2027" / "cit" / "CIT-8E_2027.xml"
    assert wynik.sciezka.read_bytes() == wynik.xml_bytes
    assert b"<P_50>5000.00</P_50>" in wynik.xml_bytes
    assert b"<P_53>500</P_53>" in wynik.xml_bytes
    assert _liczba(conn, "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = ?",
                   "estonski.cit8e.generuj") == 1


def test_cit8e_nie_nadpisuje_pliku_bez_zgody(conn, cfg):
    _ryczalt(conn)
    uslugi_estonski.cit8e(cfg, conn, kontekst=kontekst_testowy("cit8e"), rok=2027, imie="Jan",
                          nazwisko="Kowalski", data_wypelnienia=date(2028, 1, 10))
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_estonski.cit8e(cfg, conn, kontekst=kontekst_testowy("cit8e"), rok=2027, imie="Jan",
                              nazwisko="Kowalski", data_wypelnienia=date(2028, 1, 10))
    assert blad.value.kod == "podatki.cit8e_plik_istnieje"


def test_dywidenda_na_ryczalcie_pomniejsza_pit_o_90_procent_ryczaltu(conn, cfg):
    _ryczalt(conn)
    podzial = uslugi_estonski.dodaj_podstawe(
        conn, kontekst=kontekst_testowy("podział"), rodzaj="podzielony_zysk", data=date(2027, 6, 30),
        kwota=Decimal("100000"), rok_zysku=2026, opis="Uchwała nr 1/2027",
    ).podstawa

    wynik = uslugi_dywidenda.zapisz_dywidende(
        cfg, conn,
        kontekst=kontekst_testowy("dywidenda"),
        rodzaj="dywidenda",
        wspolnik="Wspólnik Pierwszy",
        rok_obrotowy=2026,
        uchwala=date(2027, 6, 30),
        dzien_dywidendy=date(2027, 7, 1),
        kwota=Decimal("100000"),
        data_wyplaty=date(2027, 7, 15),
        podzial_id=podzial.id,
        udzial=Decimal("100"),
    )

    assert wynik.pomniejszenie == Decimal("9000")
    assert wynik.pit == Decimal("10000")
    assert _liczba(conn, "SELECT pomniejszenie_grosze FROM dywidenda") == 900000


def _okres_roku(_conn, dzien: date) -> SimpleNamespace:
    """Atrapa okresu ksiąg kalendarzowego roku dnia. `_wymagaj_roku_uchwaly_kalendarzowego` czyta `data_do`,
    więc okres bez niego nie przechodzi, a 31 grudnia to koniec roku, jak w scenie z ryczałtem od 1 stycznia."""
    return SimpleNamespace(id=1, nazwa=str(dzien.year), data_do=date(dzien.year, 12, 31))


def _podzial(conn, *, data=date(2027, 6, 30), kwota=Decimal("100000"), opis="Uchwała nr 1/2027"):
    return uslugi_estonski.dodaj_podstawe(
        conn, kontekst=kontekst_testowy("podział"), rodzaj="podzielony_zysk", data=data,
        kwota=kwota, rok_zysku=2026, opis=opis,
    ).podstawa


def test_ta_sama_uchwala_drugi_raz_odmawia_bez_drugiego_wiersza(conn):
    _ryczalt(conn)
    _podzial(conn)

    with pytest.raises(PodatkiError) as blad:
        _podzial(conn)

    assert blad.value.kod == "podatki.estonski_duplikat"
    assert _liczba(conn, "SELECT COUNT(*) FROM estonski_podstawa") == 1


def test_dwa_ukryte_zyski_tego_samego_dnia_z_innym_opisem_to_dwie_pozycje(conn):
    # Dwóch wspólników, 1 000 zł każdy, tego samego dnia (5.03.2026), stawka 10 %. Pierwszy ryczałt 100 zł; drugi to
    # przyrost od sumy 2 000 zł: 200 zł - 100 zł = 100 zł. Razem 200 zł (20 000 gr). Ten sam opis to już duplikat.
    _ryczalt(conn)
    for opis in ("Wypłata dla wspólnika A", "Wypłata dla wspólnika B"):
        uslugi_estonski.dodaj_podstawe(
            conn, kontekst=kontekst_testowy("ukryte"), rodzaj="ukryte_zyski", data=date(2026, 3, 5),
            kwota=Decimal("1000"), rok_zysku=None, opis=opis,
        )
    assert _liczba(conn, "SELECT COUNT(*) FROM estonski_podstawa") == 2
    assert _liczba(conn, "SELECT SUM(ryczalt_grosze) FROM estonski_podstawa") == 20000

    with pytest.raises(PodatkiError) as blad:
        uslugi_estonski.dodaj_podstawe(
            conn, kontekst=kontekst_testowy("ukryte"), rodzaj="ukryte_zyski", data=date(2026, 3, 5),
            kwota=Decimal("1000"), rok_zysku=None, opis="Wypłata dla wspólnika A",
        )

    assert blad.value.kod == "podatki.estonski_duplikat"
    assert _liczba(conn, "SELECT COUNT(*) FROM estonski_podstawa") == 2


def test_suma_podzialow_roku_ogranicza_limit_zysku(conn, monkeypatch):
    # Zysk netto roku 2026 z księg (podmieniony w teście): 150 000 zł. Pierwszy podział 100 000 zł,
    # drugi 60 000 zł: razem 160 000 zł > 150 000 zł, więc odmowa. Sam drugi podział (60 000 zł)
    # byłby w limicie, ale limit dotyczy sumy podziałów roku zysku.
    _ryczalt(conn)
    monkeypatch.setattr(
        uslugi_estonski.ksiegi_model, "okres_dla_daty", _okres_roku
    )
    monkeypatch.setattr(
        uslugi_estonski.ksiegi_sprawozdanie, "sporzadz",
        lambda _conn, *, okres: SimpleNamespace(wynik_netto=Decimal("150000")),
    )
    _podzial(conn, kwota=Decimal("100000"))

    with pytest.raises(PodatkiError) as blad:
        _podzial(conn, data=date(2027, 7, 30), kwota=Decimal("60000"), opis="Uchwała nr 2/2027")

    assert blad.value.kod == "podatki.estonski_ponad_zysk"
    assert _liczba(conn, "SELECT COUNT(*) FROM estonski_podstawa") == 1


def _ksiegi_z_wynikiem(monkeypatch, wynik: str) -> None:
    monkeypatch.setattr(
        uslugi_estonski.ksiegi_model, "okres_dla_daty", _okres_roku
    )
    monkeypatch.setattr(
        uslugi_estonski.ksiegi_sprawozdanie, "sporzadz",
        lambda _conn, *, okres: SimpleNamespace(wynik_netto=Decimal(wynik)),
    )


def test_pokrycie_straty_wlicza_sie_do_limitu_zysku(conn, monkeypatch):
    # Zysk netto roku 2026 z ksiąg (podmieniony): 150 000 zł. Najpierw pokrycie straty 100 000 zł, potem
    # podział 60 000 zł: razem 160 000 zł > 150 000 zł, więc odmowa (art. 28m ust. 1 pkt 1 lit. a i b CIT).
    _ryczalt(conn)
    _ksiegi_z_wynikiem(monkeypatch, "150000")
    uslugi_estonski.dodaj_podstawe(
        conn, kontekst=kontekst_testowy("pokrycie"), rodzaj="pokrycie_strat", data=date(2027, 6, 30),
        kwota=Decimal("100000"), rok_zysku=2026, opis="Uchwała nr 1/2027 o pokryciu straty",
    )

    with pytest.raises(PodatkiError) as blad:
        _podzial(conn, data=date(2027, 7, 30), kwota=Decimal("60000"), opis="Uchwała nr 2/2027")

    assert blad.value.kod == "podatki.estonski_ponad_zysk"
    assert _liczba(conn, "SELECT COUNT(*) FROM estonski_podstawa") == 1


def test_pokrycie_i_podzial_do_wysokosci_zysku_przechodza(conn, monkeypatch):
    # 100 000 zł pokrycia i 50 000 zł podziału to 150 000 zł: dokładnie zysk, więc w limicie.
    _ryczalt(conn)
    _ksiegi_z_wynikiem(monkeypatch, "150000")
    uslugi_estonski.dodaj_podstawe(
        conn, kontekst=kontekst_testowy("pokrycie"), rodzaj="pokrycie_strat", data=date(2027, 6, 30),
        kwota=Decimal("100000"), rok_zysku=2026, opis="Uchwała nr 1/2027 o pokryciu straty",
    )
    _podzial(conn, data=date(2027, 7, 30), kwota=Decimal("50000"), opis="Uchwała nr 2/2027")

    assert _liczba(conn, "SELECT COUNT(*) FROM estonski_podstawa") == 2


def test_usuniecie_pozycji_bez_wplaty_zostawia_slad_w_dzienniku(conn):
    _ryczalt(conn)
    poz = uslugi_estonski.dodaj_podstawe(
        conn, kontekst=kontekst_testowy("ukryte"), rodzaj="ukryte_zyski", data=date(2027, 3, 15),
        kwota=Decimal("5000"), rok_zysku=None, opis="Pomyłka w kwocie",
    ).podstawa

    uslugi_estonski.usun_podstawe(conn, kontekst=kontekst_testowy("usunięcie"), podstawa_id=poz.id)

    assert _liczba(conn, "SELECT COUNT(*) FROM estonski_podstawa") == 0
    assert _liczba(
        conn, "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = ?", "estonski.podstawa_usunieta"
    ) == 1


def test_usuniecie_pozycji_z_wplata_odmawia(conn):
    # Ukryte zyski 5 000 zł dają ryczałt 500 zł (stawka 10 %); wpłata 10 zł blokuje usunięcie.
    _ryczalt(conn)
    poz = uslugi_estonski.dodaj_podstawe(
        conn, kontekst=kontekst_testowy("ukryte"), rodzaj="ukryte_zyski", data=date(2027, 3, 15),
        kwota=Decimal("5000"), rok_zysku=None, opis="x",
    ).podstawa
    uslugi_estonski.zaplac(conn, kontekst=kontekst_testowy("wpłata"), podstawa_id=poz.id, kwota_zl=10)

    with pytest.raises(PodatkiError) as blad:
        uslugi_estonski.usun_podstawe(conn, kontekst=kontekst_testowy("usunięcie"), podstawa_id=poz.id)

    assert blad.value.kod == "podatki.estonski_podstawa_zaplacona"
    assert _liczba(conn, "SELECT COUNT(*) FROM estonski_podstawa") == 1


def test_cofniecie_wplaty_przywraca_stan_i_usuniecie_przechodzi(conn):
    # Ukryte zyski 5 000 zł dają ryczałt 500 zł. Wpłata 10 zł trafiła na złą pozycję: cofnięcie 10 zł
    # zeruje zapłacone (1 000 gr do 0), a potem usunięcie pozycji już przechodzi.
    _ryczalt(conn)
    poz = uslugi_estonski.dodaj_podstawe(
        conn, kontekst=kontekst_testowy("ukryte"), rodzaj="ukryte_zyski", data=date(2027, 3, 15),
        kwota=Decimal("5000"), rok_zysku=None, opis="Pomyłka w pozycji",
    ).podstawa
    uslugi_estonski.zaplac(conn, kontekst=kontekst_testowy("wpłata"), podstawa_id=poz.id, kwota_zl=10)

    cofnieta = uslugi_estonski.cofnij_wplate(
        conn, kontekst=kontekst_testowy("cofnięcie"), podstawa_id=poz.id, kwota_zl=10,
    )

    assert cofnieta.podstawa.zaplacono_grosze == 0
    assert _liczba(
        conn, "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = ?", "estonski.wplata_cofnieta"
    ) == 1
    uslugi_estonski.usun_podstawe(conn, kontekst=kontekst_testowy("usunięcie"), podstawa_id=poz.id)
    assert _liczba(conn, "SELECT COUNT(*) FROM estonski_podstawa") == 0


def test_cofniecie_wiekszej_kwoty_niz_wplacono_odmawia(conn):
    # Wpłacono 10 zł (1 000 gr), cofnięcie 11 zł: odmowa, zapłacone zostaje 1 000 gr.
    _ryczalt(conn)
    poz = uslugi_estonski.dodaj_podstawe(
        conn, kontekst=kontekst_testowy("ukryte"), rodzaj="ukryte_zyski", data=date(2027, 3, 15),
        kwota=Decimal("5000"), rok_zysku=None, opis="x",
    ).podstawa
    uslugi_estonski.zaplac(conn, kontekst=kontekst_testowy("wpłata"), podstawa_id=poz.id, kwota_zl=10)

    with pytest.raises(PodatkiError) as blad:
        uslugi_estonski.cofnij_wplate(conn, kontekst=kontekst_testowy("cofnięcie"), podstawa_id=poz.id, kwota_zl=11)

    assert blad.value.kod == "podatki.estonski_cofniecie_ponad_wplate"
    assert _liczba(conn, "SELECT zaplacono_grosze FROM estonski_podstawa") == 1000


def test_cofniecie_wplaty_podzialu_z_dywidenda_przechodzi_bez_zmiany_dywidendy(conn, cfg):
    # Podział 100 000 zł daje ryczałt 10 000 zł (1 000 000 gr), wpłacony w całości; dywidenda wskazuje podział.
    # Dywidenda liczy pomniejszenie z `ryczalt_grosze`, więc cofnięcie wpłaty nie odmawia i nie rusza wiersza dywidendy.
    _ryczalt(conn)
    podzial = _podzial(conn)
    uslugi_estonski.zaplac(conn, kontekst=kontekst_testowy("wpłata"), podstawa_id=podzial.id, kwota_zl=10000)
    wynik = uslugi_dywidenda.zapisz_dywidende(
        cfg, conn,
        kontekst=kontekst_testowy("dywidenda"),
        rodzaj="dywidenda",
        wspolnik="Wspólnik Pierwszy",
        rok_obrotowy=2026,
        uchwala=date(2027, 6, 30),
        dzien_dywidendy=date(2027, 7, 1),
        kwota=Decimal("100000"),
        data_wyplaty=date(2027, 7, 15),
        podzial_id=podzial.id,
        udzial=Decimal("100"),
    )

    uslugi_estonski.cofnij_wplate(conn, kontekst=kontekst_testowy("cofnięcie"), podstawa_id=podzial.id, kwota_zl=10000)

    assert _liczba(conn, "SELECT zaplacono_grosze FROM estonski_podstawa") == 0
    assert _liczba(conn, "SELECT pomniejszenie_grosze FROM dywidenda") == 900000


def test_usuniecie_podzialu_z_dywidenda_odmawia(conn, cfg):
    _ryczalt(conn)
    podzial = _podzial(conn)
    wynik = uslugi_dywidenda.zapisz_dywidende(
        cfg, conn,
        kontekst=kontekst_testowy("dywidenda"),
        rodzaj="dywidenda",
        wspolnik="Wspólnik Pierwszy",
        rok_obrotowy=2026,
        uchwala=date(2027, 6, 30),
        dzien_dywidendy=date(2027, 7, 1),
        kwota=Decimal("100000"),
        data_wyplaty=date(2027, 7, 15),
        podzial_id=podzial.id,
        udzial=Decimal("100"),
    )

    with pytest.raises(PodatkiError) as blad:
        uslugi_estonski.usun_podstawe(conn, kontekst=kontekst_testowy("usunięcie"), podstawa_id=podzial.id)

    assert blad.value.kod == "podatki.estonski_podstawa_dywidenda"
    assert f"(nr {wynik.id})" in str(blad.value)
    assert "`place cofnij-dywidende --nr N`" in str(blad.value)
    assert "PIT-8AR albo IFT-1R" in str(blad.value)
    assert _liczba(conn, "SELECT COUNT(*) FROM estonski_podstawa") == 1


def test_przyklad_z_planu_b9_mały_podatnik_wyplata_90_tys_pit_8_100(conn, cfg):
    """Przykład z wiersza B9 planu: zysk 100 000 zł, CIT 10 000 zł, wypłata 90 000 zł.
    PIT 19 % = 17 100 zł, pomniejszony o 90 % CIT (9 000 zł) = 8 100 zł."""
    _ryczalt(conn)
    podzial = uslugi_estonski.dodaj_podstawe(
        conn, kontekst=kontekst_testowy("podział"), rodzaj="podzielony_zysk", data=date(2027, 6, 30),
        kwota=Decimal("100000"), rok_zysku=2026, opis="Uchwała nr 1/2027",
    ).podstawa
    assert podzial.ryczalt_grosze == 1000000

    wynik = uslugi_dywidenda.zapisz_dywidende(
        cfg, conn, kontekst=kontekst_testowy("dywidenda"), rodzaj="dywidenda", wspolnik="Wspólnik Pierwszy",
        rok_obrotowy=2026, uchwala=date(2027, 6, 30), dzien_dywidendy=date(2027, 7, 1),
        kwota=Decimal("90000"), data_wyplaty=date(2027, 7, 15), podzial_id=podzial.id, udzial=Decimal("100"),
    )

    assert wynik.pit == Decimal("8100")
    assert wynik.pomniejszenie == Decimal("9000")


def test_dywidenda_na_ryczalcie_bez_podzialu_odmawia(conn, cfg):
    _ryczalt(conn)
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_dywidenda.zapisz_dywidende(
            cfg, conn, kontekst=kontekst_testowy("dywidenda"), rodzaj="dywidenda", wspolnik="Wspólnik",
            rok_obrotowy=2026, uchwala=date(2027, 6, 30), dzien_dywidendy=date(2027, 7, 1),
            kwota=Decimal("100000"), data_wyplaty=date(2027, 7, 15),
        )
    assert blad.value.kod == "dywidenda.ryczalt_brak_podzialu"
    assert _liczba(conn, "SELECT COUNT(*) FROM dywidenda") == 0


def test_dywidenda_ponad_kwote_podzialu_odmawia(conn, cfg):
    _ryczalt(conn)
    podzial = uslugi_estonski.dodaj_podstawe(
        conn, kontekst=kontekst_testowy("podział"), rodzaj="podzielony_zysk", data=date(2027, 6, 30),
        kwota=Decimal("100000"), rok_zysku=2026, opis="Uchwała",
    ).podstawa
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_dywidenda.zapisz_dywidende(
            cfg, conn, kontekst=kontekst_testowy("dywidenda"), rodzaj="dywidenda", wspolnik="Wspólnik",
            rok_obrotowy=2026, uchwala=date(2027, 6, 30), dzien_dywidendy=date(2027, 7, 1),
            kwota=Decimal("100000.01"), data_wyplaty=date(2027, 7, 15),
            podzial_id=podzial.id, udzial=Decimal("100"),
        )
    assert blad.value.kod == "dywidenda.podzial_przekroczony"


def test_dywidenda_z_udzialem_poza_setnymi_odmawia(conn, cfg):
    _ryczalt(conn)
    podzial = uslugi_estonski.dodaj_podstawe(
        conn, kontekst=kontekst_testowy("podział"), rodzaj="podzielony_zysk", data=date(2027, 6, 30),
        kwota=Decimal("100000"), rok_zysku=2026, opis="Uchwała",
    ).podstawa
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_dywidenda.zapisz_dywidende(
            cfg, conn, kontekst=kontekst_testowy("dywidenda"), rodzaj="dywidenda", wspolnik="Wspólnik",
            rok_obrotowy=2026, uchwala=date(2027, 6, 30), dzien_dywidendy=date(2027, 7, 1),
            kwota=Decimal("50000"), data_wyplaty=date(2027, 7, 15),
            podzial_id=podzial.id, udzial=Decimal("33.333"),
        )
    assert blad.value.kod == "dywidenda.udzial"


def _wyjscie_z_ryczaltu(conn, *, od=date(2027, 8, 1)):
    uslugi_cit.ustal_profil(
        conn,
        kontekst=kontekst_testowy("wyjście z ryczałtu"),
        obowiazuje_od=od,
        status_podatnika="pozostaly",
        czestotliwosc_zaliczek="miesieczna",
        podstawa="Testowa podstawa: spółka wyszła z ryczałtu",
    )


def test_wyplata_z_podzialu_ryczaltu_dostaje_pomniejszenie_po_wyjsciu_z_ryczaltu(conn, cfg):
    """Spółka wyszła z ryczałtu 1.08.2027, a podział 100 000 zł pochodzi z roku, w którym była na ryczałcie.
    Ryczałt 10 % = 10 000 zł, pomniejszenie 90 % = 9 000 zł. Wypłata 15.09.2027 z 90 000 zł: PIT 19 % = 17 100 zł,
    minus 9 000 zł = 8 100 zł. Pomniejszenie zależy od pochodzenia zysku (art. 30a ust. 19 PIT), nie od formy w dniu wypłaty."""
    _ryczalt(conn)
    podzial = _podzial(conn)
    _wyjscie_z_ryczaltu(conn)

    wynik = uslugi_dywidenda.zapisz_dywidende(
        cfg, conn, kontekst=kontekst_testowy("dywidenda"), rodzaj="dywidenda", wspolnik="Wspólnik Pierwszy",
        rok_obrotowy=2026, uchwala=date(2027, 6, 30), dzien_dywidendy=date(2027, 7, 1),
        kwota=Decimal("90000"), data_wyplaty=date(2027, 9, 15), podzial_id=podzial.id, udzial=Decimal("100"),
    )

    assert wynik.pit == Decimal("8100")
    assert wynik.pomniejszenie == Decimal("9000")


def test_wyplata_bez_podzialu_po_podzialach_ryczaltu_odmawia_bez_oznaczenia(conn, cfg):
    """Spółka jest już poza ryczałtem, ale ma podział z ryczałtu. Wypłata bez podziału i bez oznaczenia zysku:
    program nie zgaduje, skąd jest zysk, więc odmawia i nie zapisuje wiersza."""
    _ryczalt(conn)
    _podzial(conn)
    _wyjscie_z_ryczaltu(conn)

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_dywidenda.zapisz_dywidende(
            cfg, conn, kontekst=kontekst_testowy("dywidenda"), rodzaj="dywidenda", wspolnik="Wspólnik",
            rok_obrotowy=2026, uchwala=date(2027, 6, 30), dzien_dywidendy=date(2027, 7, 1),
            kwota=Decimal("90000"), data_wyplaty=date(2027, 9, 15),
        )

    assert blad.value.kod == "dywidenda.zysk_bez_wskazania"
    assert _liczba(conn, "SELECT COUNT(*) FROM dywidenda") == 0


def test_zysk_spoza_ryczaltu_na_ryczalcie_idzie_bez_pomniejszenia_i_podzialu(conn, cfg):
    """Ryczałt od 1.01.2026, wypłata 15.07.2027 z zysku sprzed ryczałtu: 100 000 zł × 19 % = 19 000 zł,
    bez pomniejszenia i bez podziału (zysk spoza ryczałtu)."""
    _ryczalt(conn)

    wynik = uslugi_dywidenda.zapisz_dywidende(
        cfg, conn, kontekst=kontekst_testowy("dywidenda"), rodzaj="dywidenda", wspolnik="Wspólnik",
        rok_obrotowy=2026, uchwala=date(2027, 6, 30), dzien_dywidendy=date(2027, 7, 1),
        kwota=Decimal("100000"), data_wyplaty=date(2027, 7, 15), zysk_spoza_ryczaltu=True,
    )

    assert wynik.pit == Decimal("19000")
    assert wynik.pomniejszenie == Decimal("0")
    assert _liczba(conn, "SELECT pomniejszenie_grosze FROM dywidenda") == 0


def test_zysk_spoza_ryczaltu_razem_z_podzialem_odmawia(conn, cfg):
    _ryczalt(conn)
    podzial = _podzial(conn)

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_dywidenda.zapisz_dywidende(
            cfg, conn, kontekst=kontekst_testowy("dywidenda"), rodzaj="dywidenda", wspolnik="Wspólnik",
            rok_obrotowy=2026, uchwala=date(2027, 6, 30), dzien_dywidendy=date(2027, 7, 1),
            kwota=Decimal("90000"), data_wyplaty=date(2027, 7, 15), podzial_id=podzial.id, udzial=Decimal("100"),
            zysk_spoza_ryczaltu=True,
        )

    assert blad.value.kod == "dywidenda.zysk_i_podzial"
    assert _liczba(conn, "SELECT COUNT(*) FROM dywidenda") == 0


def test_zaliczka_z_oznaczeniem_zysku_odmawia_przed_zapisem(conn, cfg):
    _ryczalt(conn)

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_dywidenda.zapisz_dywidende(
            cfg, conn, kontekst=kontekst_testowy("zaliczka"), rodzaj="zaliczka", wspolnik="Wspólnik",
            rok_obrotowy=2026, uchwala=date(2027, 6, 30), dzien_dywidendy=None,
            kwota=Decimal("10000"), data_wyplaty=date(2027, 7, 15), podstawa_zaliczki=Decimal("20000"),
            zysk_spoza_ryczaltu=True,
        )

    assert blad.value.kod == "dywidenda.zaliczka_podzial"
    assert _liczba(conn, "SELECT COUNT(*) FROM dywidenda") == 0


def test_podzial_ktorego_nie_ma_odmawia_bez_zapisu(conn, cfg):
    """Przed ryczałtem, bez żadnego podziału w bazie: numer 1 nie istnieje, więc odmowa bez wiersza."""
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_dywidenda.zapisz_dywidende(
            cfg, conn, kontekst=kontekst_testowy("dywidenda"), rodzaj="dywidenda", wspolnik="Wspólnik",
            rok_obrotowy=2024, uchwala=date(2025, 6, 30), dzien_dywidendy=date(2025, 7, 1),
            kwota=Decimal("100"), data_wyplaty=date(2025, 7, 15), podzial_id=1, udzial=Decimal("100"),
        )
    assert blad.value.kod == "dywidenda.podzial"
    assert _liczba(conn, "SELECT COUNT(*) FROM dywidenda") == 0


def test_zestawienie_pokazuje_zawiadomienie_i_pozycje(conn):
    _ryczalt(conn)
    uslugi_estonski.dodaj_podstawe(
        conn, kontekst=kontekst_testowy("ukryte"), rodzaj="ukryte_zyski", data=date(2027, 3, 15),
        kwota=Decimal("5000"), rok_zysku=None, opis="x",
    )
    zestawienie = uslugi_estonski.zestawienie(conn, rok=2027)
    # ZAW-RD od 1.01.2026 obowiązuje w 2027 (art. 28f ust. 1 CIT): to zawiadomienie, a nie brak.
    assert [z.okres_od for z in zestawienie.zawiadomienia] == [_OKRES]
    assert len(zestawienie.podstawy) == 1
    assert zestawienie.podstawy[0].ryczalt_grosze == 50000
    zestawienie_2026 = uslugi_estonski.zestawienie(conn, rok=2026)
    assert [z.okres_od for z in zestawienie_2026.zawiadomienia] == [_OKRES]
    assert zestawienie_2026.oswiadczenia[_OKRES.isoformat()] == _WSZYSTKIE_TAK


def test_zawiadomienie_obowiazuje_w_latach_ryczałtu_i_przedluzeniu(conn):
    _ryczalt(conn)
    # Ryczałt od 2026 trwa 4 lata i przedłuża się (art. 28f ust. 1–2 CIT): 2027 i 2030 mają to samo zawiadomienie.
    for rok in (2026, 2027, 2030):
        assert [z.okres_od for z in uslugi_estonski.zestawienie(conn, rok=rok).zawiadomienia] == [_OKRES]
    # Przed pierwszym rokiem ryczałtu zawiadomienia nie ma.
    assert uslugi_estonski.zestawienie(conn, rok=2025).zawiadomienia == ()


def _podzial_2027(conn):
    """Podział 100 000 zł uchwalony 30.06.2027 za zysk 2026, w ryczałcie od 1.01.2026."""
    return uslugi_estonski.dodaj_podstawe(
        conn, kontekst=kontekst_testowy("podział"), rodzaj="podzielony_zysk", data=date(2027, 6, 30),
        kwota=Decimal("100000"), rok_zysku=2026, opis="Uchwała nr 1/2027",
    ).podstawa


def _dywidenda_z_podzialu(cfg, conn, podzial_id, *, kwota, wspolnik="Wspólnik Pierwszy", udzial="100",
                          data_wyplaty=date(2027, 7, 15)):
    return uslugi_dywidenda.zapisz_dywidende(
        cfg, conn, kontekst=kontekst_testowy("dywidenda"), rodzaj="dywidenda", wspolnik=wspolnik,
        rok_obrotowy=2026, uchwala=date(2027, 6, 30), dzien_dywidendy=date(2027, 7, 1),
        kwota=Decimal(kwota), data_wyplaty=data_wyplaty, podzial_id=podzial_id, udzial=Decimal(udzial),
    )


def test_dwie_raty_z_jednego_podzialu_nie_daja_pomniejszenia_dwa_razy(conn, cfg):
    """Podział 100 000 zł, ryczałt 10 000 zł, udział 100 %: pomniejszenie 9 000 zł od całego podziału.
    Dwie raty po 50 000 zł: PIT 19 % to 2 × 9 500 zł, minus 9 000 zł, czyli 10 000 zł, a nie 1 000 zł."""
    _ryczalt(conn)
    podzial = _podzial_2027(conn)

    pierwsza = _dywidenda_z_podzialu(cfg, conn, podzial.id, kwota="50000")
    druga = _dywidenda_z_podzialu(cfg, conn, podzial.id, kwota="50000", data_wyplaty=date(2027, 8, 15))

    assert pierwsza.pomniejszenie == Decimal("9000")
    assert pierwsza.pit == Decimal("500")
    assert druga.pomniejszenie == Decimal("0")
    assert druga.pit == Decimal("9500")
    assert pierwsza.pit + druga.pit == Decimal("10000")
    assert _liczba(conn, "SELECT SUM(pomniejszenie_grosze) FROM dywidenda") == 900000


def test_cofniecie_wczesniejszej_raty_odmawia_bo_pozniejsza_liczy_sie_z_niej(conn, cfg):
    """Podział 100 000 zł, ryczałt 10 000 zł, udział 100 %: pomniejszenie 9 000 zł od całego podziału.
    Pierwsza rata 50 000 zł: PIT 9 500 zł minus 9 000 zł = 500 zł. Druga: 9 500 zł, bo pomniejszenie wyczerpane.
    Cofnięcie pierwszej zostawiłoby drugą na 9 500 zł, a po nim należałoby 500 zł: odmowa. W odwrotnej kolejności przechodzi."""
    _ryczalt(conn)
    podzial = _podzial_2027(conn)
    pierwsza = _dywidenda_z_podzialu(cfg, conn, podzial.id, kwota="50000")
    druga = _dywidenda_z_podzialu(cfg, conn, podzial.id, kwota="50000", data_wyplaty=date(2027, 8, 15))
    assert pierwsza.pit == Decimal("500")
    assert druga.pit == Decimal("9500")

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_dywidenda.usun_wpis(cfg, conn, kontekst=kontekst_testowy("cofnięcie"), tabela="dywidenda", wpis_id=pierwsza.id)

    assert blad.value.kod == "dywidenda.podzial_uzyty"
    assert f"Najpierw cofnij wpisy nr {druga.id}, od ostatniego, a potem nr {pierwsza.id}." in str(blad.value)
    assert _liczba(conn, "SELECT COUNT(*) FROM dywidenda") == 2
    assert _liczba(conn, "SELECT pit_grosze FROM dywidenda WHERE id = ?", druga.id) == 950000

    uslugi_dywidenda.usun_wpis(cfg, conn, kontekst=kontekst_testowy("cofnięcie"), tabela="dywidenda", wpis_id=druga.id)
    uslugi_dywidenda.usun_wpis(cfg, conn, kontekst=kontekst_testowy("cofnięcie"), tabela="dywidenda", wpis_id=pierwsza.id)
    assert _liczba(conn, "SELECT COUNT(*) FROM dywidenda") == 0


def test_cofniecie_odmawia_takze_dla_pozniejszej_raty_innego_wspolnika_z_tego_podzialu(conn, cfg):
    """Limit od całego podziału sumuje wszystkich wspólników, więc późniejszy wpis drugiego wspólnika też liczy
    się z pomniejszenia pierwszego. Dwaj wspólnicy po 50 %, po 50 000 zł: po 4 500 zł pomniejszenia. Cofnięcie
    pierwszego odmawia, a wpis drugiego zostaje."""
    _ryczalt(conn)
    podzial = _podzial_2027(conn)
    pierwszy = _dywidenda_z_podzialu(cfg, conn, podzial.id, kwota="50000", wspolnik="Wspólnik Pierwszy", udzial="50")
    drugi = _dywidenda_z_podzialu(cfg, conn, podzial.id, kwota="50000", wspolnik="Wspólnik Drugi", udzial="50")
    assert pierwszy.pomniejszenie == Decimal("4500")
    assert drugi.pomniejszenie == Decimal("4500")

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_dywidenda.usun_wpis(cfg, conn, kontekst=kontekst_testowy("cofnięcie"), tabela="dywidenda", wpis_id=pierwszy.id)

    assert blad.value.kod == "dywidenda.podzial_uzyty"
    assert _liczba(conn, "SELECT COUNT(*) FROM dywidenda") == 2


def test_pomniejszenie_wspolnika_z_podzialu_nie_przekracza_naleznego_przy_dwoch_wspolnikach(conn, cfg):
    """Dwóch wspólników po 50 % tego samego podziału: każdy z nich ma należne 4 500 zł pomniejszenia,
    a łącznie 9 000 zł, czyli tyle, ile od całego podziału 100 %."""
    _ryczalt(conn)
    podzial = _podzial_2027(conn)

    pierwszy = _dywidenda_z_podzialu(cfg, conn, podzial.id, kwota="50000", wspolnik="Wspólnik Pierwszy", udzial="50")
    drugi = _dywidenda_z_podzialu(cfg, conn, podzial.id, kwota="50000", wspolnik="Wspólnik Drugi", udzial="50")

    assert pierwszy.pomniejszenie == Decimal("4500")
    assert drugi.pomniejszenie == Decimal("4500")
    assert _liczba(conn, "SELECT SUM(pomniejszenie_grosze) FROM dywidenda") == 900000


def test_udzialy_wspolnikow_w_podziale_nie_przekrocza_stu_procent(conn, cfg):
    _ryczalt(conn)
    podzial = _podzial_2027(conn)
    _dywidenda_z_podzialu(cfg, conn, podzial.id, kwota="50000", wspolnik="Wspólnik Pierwszy", udzial="60")

    with pytest.raises(NieprawidloweDaneError) as blad:
        _dywidenda_z_podzialu(cfg, conn, podzial.id, kwota="50000", wspolnik="Wspólnik Drugi", udzial="60")

    assert blad.value.kod == "dywidenda.udzial_suma"
    assert _liczba(conn, "SELECT COUNT(*) FROM dywidenda") == 1


def test_wspolnik_ma_jeden_udzial_w_podziale(conn, cfg):
    _ryczalt(conn)
    podzial = _podzial_2027(conn)
    _dywidenda_z_podzialu(cfg, conn, podzial.id, kwota="20000", udzial="50")

    with pytest.raises(NieprawidloweDaneError) as blad:
        _dywidenda_z_podzialu(cfg, conn, podzial.id, kwota="30000", udzial="60")

    assert blad.value.kod == "dywidenda.udzial_wspolnika"


def test_status_stawki_za_kazdy_rok_rozpoczynajacy_tylko_w_roku_rozpoczecia(conn, cfg):
    """Spółka rozpoczyna działalność 1.01.2027 ze statusem „rozpoczynający”: 100 000 zł daje 10 000 zł ryczałtu.
    W 2029 bez potwierdzenia statusu odmowa. Po wpisaniu „pozostały” 100 000 zł daje 20 000 zł,
    a CIT-8E za 2029 ma P_23 = 2."""
    uslugi_estonski.zapisz_oswiadczenia(
        conn, kontekst=kontekst_testowy("oświadczenia"), okres_od=date(2027, 1, 1), odpowiedzi=dict(_WSZYSTKIE_TAK),
    )
    uslugi_estonski.zloz_zawiadomienie(
        conn,
        kontekst=kontekst_testowy("ZAW-RD"),
        okres_od=date(2027, 1, 1),
        data_zlozenia=date(2027, 1, 20),
        status_stawki="rozpoczynajacy",
        data_rozpoczecia=date(2027, 1, 1),
        dzisiaj=date(2027, 1, 25),
    )
    # Zysk 2026 powstał przed startem ryczałtu (1.01.2027), więc podział go w ryczałcie odmawia (art. 28m ust. 1
    # pkt 1). W roku startu pozycja to wypłata bez uchwały: stawka 10 % wynika ze statusu 2027 „rozpoczynający”.
    rozpoczynajacy = uslugi_estonski.dodaj_podstawe(
        conn, kontekst=kontekst_testowy("podział"), rodzaj="ukryte_zyski", data=date(2027, 6, 30),
        kwota=Decimal("100000"), rok_zysku=None, opis="Wypłata bez uchwały 2027",
    ).podstawa
    assert rozpoczynajacy.ryczalt_grosze == 1000000

    with pytest.raises(PodatkiError) as blad:
        uslugi_estonski.dodaj_podstawe(
            conn, kontekst=kontekst_testowy("podział"), rodzaj="podzielony_zysk", data=date(2029, 6, 30),
            kwota=Decimal("100000"), rok_zysku=2028, opis="Uchwała nr 1/2029",
        )
    assert blad.value.kod == "podatki.estonski_brak_statusu_roku"

    _status_roku(conn, 2029, "pozostaly", data_rozpoczecia=date(2027, 1, 1))
    pozostaly = uslugi_estonski.dodaj_podstawe(
        conn, kontekst=kontekst_testowy("podział"), rodzaj="podzielony_zysk", data=date(2029, 6, 30),
        kwota=Decimal("100000"), rok_zysku=2028, opis="Uchwała nr 1/2029",
    ).podstawa
    assert pozostaly.ryczalt_grosze == 2000000

    wynik = uslugi_estonski.cit8e(
        cfg, conn, kontekst=kontekst_testowy("cit8e"), rok=2029, imie="Jan", nazwisko="Kowalski",
        data_wypelnienia=date(2030, 1, 10),
    )
    assert b"<P_23>2</P_23>" in wynik.xml_bytes


def _zloz_od_startu(conn, *, czestotliwosc_zaliczek=None):
    """ZAW-RD spółki rozpoczynającej 1.03.2027, bez kartoteki CIT przed tą datą."""
    conn.execute("DELETE FROM profil_cit")
    okres = date(2027, 3, 1)
    uslugi_estonski.zapisz_oswiadczenia(
        conn, kontekst=kontekst_testowy("oświadczenia"), okres_od=okres, odpowiedzi=dict(_WSZYSTKIE_TAK),
    )
    return uslugi_estonski.zloz_zawiadomienie(
        conn,
        kontekst=kontekst_testowy("ZAW-RD"),
        okres_od=okres,
        data_zlozenia=date(2027, 3, 20),
        status_stawki="rozpoczynajacy",
        data_rozpoczecia=okres,
        dzisiaj=date(2027, 3, 20),
        czestotliwosc_zaliczek=czestotliwosc_zaliczek,
    )


def test_spolka_rozpoczynajaca_wybiera_ryczalt_bez_kartoteki_przed_nim(conn):
    # Spółka zaczyna 1.03.2027 i wybiera ryczałt od początku. Kartoteki na 28.02.2027 nie ma, bo spółki jeszcze nie było.
    # Przed poprawką odmowa `podatki.estonski_brak_kartoteki`, a zaliczki bierze się z wyboru człowieka.
    zaw = _zloz_od_startu(conn, czestotliwosc_zaliczek="kwartalna")

    profil = uslugi_cit.profil_lub_brak(conn, na_dzien=date(2027, 3, 1))
    assert zaw.okres_od == date(2027, 3, 1)
    assert profil is not None
    assert profil.status_podatnika == "ryczalt"
    assert profil.czestotliwosc_zaliczek == "kwartalna"
    assert uslugi_cit.profil_lub_brak(conn, na_dzien=date(2027, 2, 28)) is None
    assert _liczba(conn, "SELECT COUNT(*) FROM estonski_zawiadomienie") == 1


def test_spolka_rozpoczynajaca_bez_zaliczek_odmawia_i_nic_nie_zapisuje(conn):
    with pytest.raises(NieprawidloweDaneError) as blad:
        _zloz_od_startu(conn)

    assert blad.value.kod == "estonski.zaliczki_brak"
    assert _liczba(conn, "SELECT COUNT(*) FROM estonski_zawiadomienie") == 0
    assert uslugi_cit.profil_lub_brak(conn, na_dzien=date(2027, 3, 1)) is None


def test_zaliczki_inne_niz_w_kartotece_przed_ryczaltem_odmawiaja(conn):
    # Kartoteka przed ryczałtem: zaliczki miesięczne. Podane kwartalne to sprzeczność, nie cicha zamiana.
    uslugi_estonski.zapisz_oswiadczenia(
        conn, kontekst=kontekst_testowy("oswiadczenia"), okres_od=_OKRES, odpowiedzi=dict(_WSZYSTKIE_TAK),
    )
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_estonski.zloz_zawiadomienie(
            conn,
            kontekst=kontekst_testowy("ZAW-RD"),
            okres_od=_OKRES,
            data_zlozenia=date(2026, 1, 20),
            status_stawki="maly",
            data_rozpoczecia=date(2026, 1, 1),
            dzisiaj=date(2026, 1, 25),
            czestotliwosc_zaliczek="kwartalna",
        )

    assert blad.value.kod == "estonski.zaliczki_niezgodne"
    assert _liczba(conn, "SELECT COUNT(*) FROM estonski_zawiadomienie") == 0


def test_rozpoczynajacy_za_inny_rok_odmawia(conn):
    _ryczalt(conn)
    with pytest.raises(PodatkiError) as blad:
        _status_roku(conn, 2028, "rozpoczynajacy")
    assert blad.value.kod == "podatki.estonski_rozpoczynajacy"


def test_nieuzyty_status_roku_zmienia_sie_a_uzyty_nie(conn):
    """Zapisany status za rok zmienia się, dopóki nic z niego nie policzono (wpis w dzienniku ma oba statusy).
    Po pozycji ryczałtu za ten rok zmiana odmawia i zostawia status bez zmian."""
    _ryczalt(conn)
    _status_roku(conn, 2027, "pozostaly")
    assert uslugi_estonski.status_roku(conn, 2027) == "pozostaly"
    assert _liczba(
        conn, "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'estonski.status_roku_zmiana'"
    ) == 1

    uslugi_estonski.dodaj_podstawe(
        conn, kontekst=kontekst_testowy("podział"), rodzaj="podzielony_zysk", data=date(2027, 6, 30),
        kwota=Decimal("100000"), rok_zysku=2026, opis="Uchwała nr 1/2027",
    )
    with pytest.raises(PodatkiError) as blad:
        _status_roku(conn, 2027, "maly")
    assert blad.value.kod == "podatki.estonski_status_uzyty"
    assert uslugi_estonski.status_roku(conn, 2027) == "pozostaly"


def test_brak_wyboru_stawki_odmawia_z_nazwa_pola(conn):
    _ryczalt(conn)
    with pytest.raises(NieprawidloweDaneError) as blad:
        _status_roku(conn, 2028, None)
    assert blad.value.kod == "estonski.status_brak_stawki"
    assert "Status stawki za rok" in str(blad.value)
    assert uslugi_estonski.status_roku(conn, 2028) is None


def test_status_roku_poza_ryczaltem_odmawia(conn):
    with pytest.raises(PodatkiError) as blad:
        _status_roku(conn, 2027, "maly")
    assert blad.value.kod == "podatki.estonski_poza_ryczaltem"


def test_zaokraglenia_udzialow_nie_przekrocza_pomniejszenia_od_calego_podzialu(conn, cfg):
    """Podział 100 zł, ryczałt 10 zł, dwóch wspólników po 50 %. Każdy udział to 4,50 zł pomniejszenia,
    zaokrąglone do 5 zł, ale od całego podziału jest 9 zł. Drugi wspólnik dostaje 4 zł, a nie 5 zł."""
    _ryczalt(conn)
    podzial = uslugi_estonski.dodaj_podstawe(
        conn, kontekst=kontekst_testowy("podział"), rodzaj="podzielony_zysk", data=date(2027, 6, 30),
        kwota=Decimal("100"), rok_zysku=2026, opis="Uchwała nr 2/2027",
    ).podstawa
    assert podzial.ryczalt_grosze == 1000

    pierwszy = _dywidenda_z_podzialu(cfg, conn, podzial.id, kwota="50", wspolnik="Wspólnik Pierwszy", udzial="50")
    drugi = _dywidenda_z_podzialu(cfg, conn, podzial.id, kwota="50", wspolnik="Wspólnik Drugi", udzial="50")

    assert pierwszy.pomniejszenie == Decimal("5")
    assert drugi.pomniejszenie == Decimal("4")
    assert _liczba(conn, "SELECT SUM(pomniejszenie_grosze) FROM dywidenda") == 900


def test_usuniecie_wczesniejszego_wpisu_z_podzialu_odmawia_gdy_sa_pozniejsze(conn, cfg):
    """Podział 100 000 zł, ryczałt 10 000 zł (stawka 10 %). Dwóch wspólników po 50 % wypłaca po 50 000 zł.
    Pomniejszenie każdego: 90 % × 50 % × 10 000 zł = 4 500 zł, a PIT 9 500 zł - 4 500 zł = 5 000 zł. Późniejszy wpis
    liczy limit od wcześniejszego, więc wcześniejszego nie wolno usunąć, dopóki późniejszy istnieje."""
    _ryczalt(conn)
    podzial = _podzial(conn)
    wspolnicy = []
    for wspolnik in ("Wspólnik Pierwszy", "Wspólnik Drugi"):
        wspolnicy.append(
            uslugi_dywidenda.zapisz_dywidende(
                cfg, conn, kontekst=kontekst_testowy("dywidenda"), rodzaj="dywidenda", wspolnik=wspolnik,
                rok_obrotowy=2026, uchwala=date(2027, 6, 30), dzien_dywidendy=date(2027, 7, 1),
                kwota=Decimal("50000"), data_wyplaty=date(2027, 7, 15), podzial_id=podzial.id, udzial=Decimal("50"),
            )
        )
    wczesniejszy, pozniejszy = wspolnicy
    assert wczesniejszy.pit == Decimal("5000")
    assert pozniejszy.pit == Decimal("5000")

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_dywidenda.usun_wpis(
            cfg, conn, kontekst=kontekst_testowy("usunięcie"), tabela="dywidenda", wpis_id=wczesniejszy.id,
        )
    assert blad.value.kod == "dywidenda.podzial_uzyty"
    assert _liczba(conn, "SELECT COUNT(*) FROM dywidenda") == 2

    uslugi_dywidenda.usun_wpis(
        cfg, conn, kontekst=kontekst_testowy("usunięcie"), tabela="dywidenda", wpis_id=pozniejszy.id,
    )
    assert _liczba(conn, "SELECT COUNT(*) FROM dywidenda") == 1


def test_p31_liczy_ryczalt_z_sumy_dochodu_nie_z_zaokraglonych_pozycji(conn, cfg):
    """Dwa ukryte zyski po 1 004 zł w marcu 2027, stawka 10 %. Pozycje liczone osobno dałyby po 100 zł (100,40 zł
    w dół), razem 200 zł. Wzór stosuje stawkę do dochodu 2 008 zł (poz. 30 XSD): 200,80 zł,
    zaokrąglone do 201 zł. Blok marca (P_50 dochodu, P_51 należny) ma więc 201 zł w P_51, a nie 200."""
    _ryczalt(conn)
    for dzien in (date(2027, 3, 15), date(2027, 3, 16)):
        uslugi_estonski.dodaj_podstawe(
            conn, kontekst=kontekst_testowy("ukryte"), rodzaj="ukryte_zyski", data=dzien,
            kwota=Decimal("1004"), rok_zysku=None, opis="Wydatek nieuznany, marzec 2027",
        )

    wynik = uslugi_estonski.cit8e(
        cfg, conn, kontekst=kontekst_testowy("cit8e"), rok=2027, imie="Jan", nazwisko="Kowalski",
        data_wypelnienia=date(2028, 1, 10),
    )
    assert b"<P_50>2008.00</P_50>" in wynik.xml_bytes
    assert b"<P_51>201</P_51>" in wynik.xml_bytes


def test_ryczalt_od_lipca_numeruje_bloki_od_lipca(conn, cfg):
    """Ryczałt od 1.07.2027 (ZAW-RD z tym okresem, data rozpoczęcia tego samego dnia). Ukryty zysk 10 000 zł
    z 10.07.2027 to pierwszy miesiąc roku podatkowego: P_40 = 10000.00, należny ryczałt 1 000 zł w P_41.
    VII miesiąc kalendarzowy (P_70) zostaje pusty."""
    uslugi_estonski.zapisz_oswiadczenia(
        conn, kontekst=kontekst_testowy("oświadczenia"), okres_od=date(2027, 7, 1), odpowiedzi=dict(_WSZYSTKIE_TAK),
    )
    uslugi_estonski.zloz_zawiadomienie(
        conn,
        kontekst=kontekst_testowy("ZAW-RD"),
        okres_od=date(2027, 7, 1),
        data_zlozenia=date(2027, 7, 20),
        status_stawki="maly",
        data_rozpoczecia=date(2027, 7, 1),
        dzisiaj=date(2027, 7, 25),
    )
    _status_roku(conn, 2027, "maly", data_rozpoczecia=date(2027, 7, 1))
    # Rok od lipca nie jest kalendarzowy: okres ksiąg do 31.12 jest wymagany, bo bez niego CIT-8E odmawia.
    ksiegi_model.otworz_okres(conn, nazwa="2027", data_od=date(2027, 7, 1), data_do=date(2027, 12, 31))
    uslugi_estonski.dodaj_podstawe(
        conn, kontekst=kontekst_testowy("ukryte"), rodzaj="ukryte_zyski", data=date(2027, 7, 10),
        kwota=Decimal("10000"), rok_zysku=None, opis="Wydatek nieuznany, lipiec 2027",
    )

    wynik = uslugi_estonski.cit8e(
        cfg, conn, kontekst=kontekst_testowy("cit8e"), rok=2027, imie="Jan", nazwisko="Kowalski",
        data_wypelnienia=date(2028, 1, 10),
    )
    assert b"<P_40>10000.00</P_40>" in wynik.xml_bytes
    assert b"<P_41>1000</P_41>" in wynik.xml_bytes
    assert b"<P_70>" not in wynik.xml_bytes


def _ryczalt_od_kwietnia_2027(conn):
    """Ryczałt od 1.04.2027 (ZAW-RD z tym dniem). Pierwszy rok ryczałtu to 1.04.2027–31.12.2027."""
    uslugi_estonski.zapisz_oswiadczenia(
        conn, kontekst=kontekst_testowy("oświadczenia"), okres_od=date(2027, 4, 1), odpowiedzi=dict(_WSZYSTKIE_TAK),
    )
    uslugi_estonski.zloz_zawiadomienie(
        conn,
        kontekst=kontekst_testowy("ZAW-RD"),
        okres_od=date(2027, 4, 1),
        data_zlozenia=date(2027, 4, 20),
        status_stawki="maly",
        data_rozpoczecia=date(2027, 4, 1),
        dzisiaj=date(2027, 4, 25),
    )
    _status_roku(conn, 2027, "maly", data_rozpoczecia=date(2027, 4, 1))


def test_cit8e_rok_niekalendarzowy_z_okresem_ksiag_odmawia_bez_pliku(conn, cfg):
    # Ryczałt od 1.04.2027 i okres ksiąg 1.04.2027–31.03.2028: rok podatkowy nie kończy się 31.12, więc CIT-8E
    # za 2027 i za 2028 odmawia (art. 8 ust. 1 CIT). Pliki nie powstają.
    _ryczalt_od_kwietnia_2027(conn)
    _status_roku(conn, 2028, "maly")
    ksiegi_model.otworz_okres(conn, nazwa="2027/2028", data_od=date(2027, 4, 1), data_do=date(2028, 3, 31))

    for rok in (2027, 2028):
        with pytest.raises(PodatkiError) as blad:
            uslugi_estonski.cit8e(
                cfg, conn, kontekst=kontekst_testowy("cit8e"), rok=rok, imie="Jan", nazwisko="Kowalski",
                data_wypelnienia=date(2029, 1, 10),
            )
        assert blad.value.kod == "podatki.estonski_rok_niekalendarzowy"
        assert not (cfg.sciezka("biezace") / str(rok) / "cit" / f"CIT-8E_{rok}.xml").exists()


def test_cit8e_pierwszy_rok_od_kwietnia_przechodzi_przy_okresie_kalendarzowym(conn, cfg, tmp_path):
    # Okres 1.04.2026–31.03.2027 kończy się przed startem ryczałtu, więc go nie dotyczy. Okres 1.04.2027–31.12.2027
    # to pierwszy rok ryczałtu, kończący się 31.12: CIT-8E za 2027 powstaje. Ukryte zyski 100 000 zł z 10.04.2027,
    # czyli w pierwszym miesiącu roku ryczałtu, przy stawce 10 % dają ryczałt 10 000 zł (podstawa 100 000 zł × 10 %).
    _ryczalt_od_kwietnia_2027(conn)
    ksiegi_model.otworz_okres(conn, nazwa="2026/2027", data_od=date(2026, 4, 1), data_do=date(2027, 3, 31))
    ksiegi_model.otworz_okres(conn, nazwa="2027", data_od=date(2027, 4, 1), data_do=date(2027, 12, 31))
    uslugi_estonski.dodaj_podstawe(
        conn, kontekst=kontekst_testowy("ukryte"), rodzaj="ukryte_zyski", data=date(2027, 4, 10),
        kwota=Decimal("100000"), rok_zysku=None, opis="Wydatek nieuznany, kwiecień 2027",
    )

    wynik = uslugi_estonski.cit8e(
        cfg, conn, kontekst=kontekst_testowy("cit8e"), rok=2027, imie="Jan", nazwisko="Kowalski",
        data_wypelnienia=date(2028, 1, 10),
    )

    assert wynik.sciezka == tmp_path / "biezace" / "2027" / "cit" / "CIT-8E_2027.xml"
    assert b"<P_40>100000.00</P_40>" in wynik.xml_bytes
    assert b"<P_41>10000</P_41>" in wynik.xml_bytes


def test_cit8e_od_lipca_bez_okresu_ksiag_odmawia_z_podpowiedzia(conn, cfg, tmp_path):
    # Ryczałt od 1.07.2027 bez okresu ksiąg za 2027: program nie zna końca roku podatkowego, więc nie zgaduje.
    uslugi_estonski.zapisz_oswiadczenia(
        conn, kontekst=kontekst_testowy("oświadczenia"), okres_od=date(2027, 7, 1), odpowiedzi=dict(_WSZYSTKIE_TAK),
    )
    uslugi_estonski.zloz_zawiadomienie(
        conn,
        kontekst=kontekst_testowy("ZAW-RD"),
        okres_od=date(2027, 7, 1),
        data_zlozenia=date(2027, 7, 20),
        status_stawki="maly",
        data_rozpoczecia=date(2027, 7, 1),
        dzisiaj=date(2027, 7, 25),
    )
    _status_roku(conn, 2027, "maly", data_rozpoczecia=date(2027, 7, 1))

    with pytest.raises(PodatkiError) as blad:
        uslugi_estonski.cit8e(
            cfg, conn, kontekst=kontekst_testowy("cit8e"), rok=2027, imie="Jan", nazwisko="Kowalski",
            data_wypelnienia=date(2028, 1, 10),
        )

    assert blad.value.kod == "podatki.estonski_rok_niekalendarzowy"
    assert "ksiegi okres" in str(blad.value)
    assert not (tmp_path / "biezace" / "2027" / "cit" / "CIT-8E_2027.xml").exists()


def test_ryczalt_miesiaca_liczony_od_sumy_zaokraglonej_do_zlotych(conn):
    # Trzy ukryte zyski po 12,40 zł w marcu 2026, stawka 10 %. Od sumy 37,20 zł (podstawa do 37 zł) należy się
    # 3,70 zł, czyli 4 zł. Pozycje liczone osobno dawałyby 1 + 1 + 1 = 3 zł.
    _zawiadomienie(conn)
    for dzien in (date(2026, 3, 5), date(2026, 3, 15), date(2026, 3, 25)):
        uslugi_estonski.dodaj_podstawe(
            conn, kontekst=kontekst_testowy("podstawa"), rodzaj="ukryte_zyski", data=dzien,
            kwota=Decimal("12.40"), rok_zysku=None, opis="Wypłata bez uchwały",
        )
    assert _liczba(conn, "SELECT SUM(ryczalt_grosze) FROM estonski_podstawa") == 400

    # Usunięcie pierwszej pozycji: od sumy 24,80 zł (podstawa 25 zł, podatek 2,50 zł w górę do 3 zł) zostaje 3 zł.
    uslugi_estonski.usun_podstawe(conn, kontekst=kontekst_testowy("usunięcie"), podstawa_id=1)
    assert _liczba(conn, "SELECT SUM(ryczalt_grosze) FROM estonski_podstawa") == 300


def test_podzial_z_roku_niekalendarzowego_odmawia_przed_zapisem(conn):
    # Ryczałt od 1.07.2027 bez okresu ksiąg: koniec roku podatkowego uchwały nie jest znany, więc program
    # odmawia przed zapisem (nie zgaduje terminu 31.03.2028). Ukryte zyski zostają dostępne.
    uslugi_estonski.zapisz_oswiadczenia(
        conn, kontekst=kontekst_testowy("owiadczenia"), okres_od=date(2027, 7, 1), odpowiedzi=dict(_WSZYSTKIE_TAK),
    )
    uslugi_estonski.zloz_zawiadomienie(
        conn,
        kontekst=kontekst_testowy("ZAW-RD"),
        okres_od=date(2027, 7, 1),
        data_zlozenia=date(2027, 7, 20),
        status_stawki="rozpoczynajacy",
        data_rozpoczecia=date(2027, 7, 1),
        dzisiaj=date(2027, 7, 25),
    )

    with pytest.raises(PodatkiError) as blad:
        uslugi_estonski.dodaj_podstawe(
            conn, kontekst=kontekst_testowy("podział"), rodzaj="podzielony_zysk", data=date(2027, 10, 10),
            kwota=Decimal("100000"), rok_zysku=2026, opis="Uchwała nr 1/2027",
        )
    assert blad.value.kod == "podatki.estonski_rok_niekalendarzowy"
    assert _liczba(conn, "SELECT COUNT(*) FROM estonski_podstawa") == 0


def test_cit8e_podzial_i_czesciowa_wplata_ida_do_pol_p27_p31_p37_p38(conn, cfg):
    # Podział 100 000 zł za 2027 (uchwała 30.06.2027), ryczałt 10 % = 10 000 zł, wpłacone 4 000 zł.
    # Pola podziału: P_27 podstawa 100000.00, P_31 ryczałt 10000, P_37 wpłacono 4000, P_38 do zapłaty 6000.
    _ryczalt(conn)
    podzial = _podzial_2027(conn)
    uslugi_estonski.zaplac(conn, kontekst=kontekst_testowy("wpłata"), podstawa_id=podzial.id, kwota_zl=4000)

    wynik = uslugi_estonski.cit8e(
        cfg, conn, kontekst=kontekst_testowy("cit8e"), rok=2027, imie="Jan", nazwisko="Kowalski",
        data_wypelnienia=date(2028, 1, 10),
    )

    assert b"<P_27>100000.00</P_27>" in wynik.xml_bytes
    assert b"<P_31>10000</P_31>" in wynik.xml_bytes
    assert b"<P_37>4000</P_37>" in wynik.xml_bytes
    assert b"<P_38>6000</P_38>" in wynik.xml_bytes
    assert b"<P_39>" not in wynik.xml_bytes


def test_cit8e_z_zaliczka_na_dywidende_w_roku_odmawia(conn, cfg):
    # Zaliczki na dywidendę ze spółki na ryczałcie usługa nie zapisuje (`dywidenda.zaliczka_ryczalt`), więc
    # wiersz zaliczki powstaje tu przez zmianę rodzaju wpisu dywidendy z 15.07.2027. CIT-8E za 2027 odmawia.
    _ryczalt(conn)
    podzial = _podzial_2027(conn)
    _dywidenda_z_podzialu(cfg, conn, podzial.id, kwota="50000")
    conn.execute(
        "UPDATE dywidenda SET rodzaj = 'zaliczka', dzien_dywidendy = NULL, podstawa_zaliczki_grosze = 5000000"
    )

    with pytest.raises(PodatkiError) as blad:
        uslugi_estonski.cit8e(
            cfg, conn, kontekst=kontekst_testowy("cit8e"), rok=2027, imie="Jan", nazwisko="Kowalski",
            data_wypelnienia=date(2028, 1, 10),
        )

    assert blad.value.kod == "podatki.cit8e_zaliczka"
    assert not (cfg.sciezka("biezace") / "2027" / "cit" / "CIT-8E_2027.xml").exists()


def test_cit8e_data_wypelnienia_przed_koncem_roku_odmawia(conn, cfg):
    _ryczalt(conn)
    with pytest.raises(PodatkiError) as blad:
        uslugi_estonski.cit8e(
            cfg, conn, kontekst=kontekst_testowy("cit8e"), rok=2027, imie="Jan", nazwisko="Kowalski",
            data_wypelnienia=date(2027, 12, 31),
        )
    assert blad.value.kod == "podatki.cit8e_data_wypelnienia"


def test_cit8e_z_nadpisz_zastepuje_plik_i_zapisuje_slad(conn, cfg):
    _ryczalt(conn)
    uslugi_estonski.cit8e(
        cfg, conn, kontekst=kontekst_testowy("cit8e"), rok=2027, imie="Jan", nazwisko="Kowalski",
        data_wypelnienia=date(2028, 1, 10),
    )

    poprawny = uslugi_estonski.cit8e(
        cfg, conn, kontekst=kontekst_testowy("cit8e"), rok=2027, imie="Jan", nazwisko="Kowalski",
        data_wypelnienia=date(2028, 1, 11), nadpisz=True,
    )

    assert poprawny.nadpisano is True
    assert poprawny.sciezka.read_bytes() == poprawny.xml_bytes
    assert b"<P_226>2028-01-11</P_226>" in poprawny.xml_bytes
    assert _liczba(
        conn, "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = ?", "estonski.cit8e.nadpisanie"
    ) == 1


def test_zawiadomienie_z_data_zlozenia_z_przyszlosci_odmawia(conn):
    with pytest.raises(NieprawidloweDaneError) as blad:
        _zawiadomienie(conn, data_zlozenia=date(2026, 1, 26), dzisiaj=date(2026, 1, 25))
    assert blad.value.kod == "podatki.estonski_zaw_przyszlosc"
    assert _liczba(conn, "SELECT COUNT(*) FROM estonski_zawiadomienie") == 0


def _uchwala(conn, rodzaj, kwota, data=date(2027, 6, 30)):
    return uslugi_estonski.dodaj_podstawe(
        conn, kontekst=kontekst_testowy(f"uchwała {rodzaj}"), rodzaj=rodzaj, data=data,
        kwota=Decimal(kwota), rok_zysku=2026, opis=f"Uchwała {rodzaj} za 2026",
    )


_KOLEJNOSCI = [
    ("pokrycie_strat", "podzielony_zysk"),
    ("podzielony_zysk", "pokrycie_strat"),
]


@pytest.mark.parametrize(("pierwsza", "druga"), _KOLEJNOSCI)
def test_limit_z_prawdziwych_ksiag_sumuje_pokrycie_i_podzial_w_obu_kolejnosciach(conn, pierwsza, druga):
    """Zysk netto 2026 z ksiąg `zasiej_ksiegi`, policzony ręcznie z dekretów: przychód 1000 zł (konto 700) minus
    koszt 400 zł (konto 402) to 600 zł. Pokrycie 400 zł i podział 300 zł to razem 700 zł > 600 zł, więc drugi wpis
    odmawia, bez względu na to, który był pierwszy. Odmowa przed zapisem: pozycja nie powstaje."""
    _ryczalt(conn)
    zasiej_ksiegi(conn, NIP_TESTOWY, rok=2026)
    _uchwala(conn, pierwsza, "400")

    with pytest.raises(PodatkiError) as blad:
        _uchwala(conn, druga, "300")

    assert blad.value.kod == "podatki.estonski_ponad_zysk"
    assert _liczba(conn, "SELECT COUNT(*) FROM estonski_podstawa WHERE rodzaj = ?", druga) == 0


@pytest.mark.parametrize(("pierwsza", "druga"), _KOLEJNOSCI)
def test_pokrycie_i_podzial_rowne_zyskowi_z_ksiag_przechodza(conn, pierwsza, druga):
    """400 zł i 200 zł to 600 zł, czyli dokładnie zysk z ksiąg 2026 (600 zł): w limicie w obu kolejnościach."""
    _ryczalt(conn)
    zasiej_ksiegi(conn, NIP_TESTOWY, rok=2026)
    _uchwala(conn, pierwsza, "400")
    _uchwala(conn, druga, "200")

    assert _liczba(conn, "SELECT SUM(kwota_grosze) FROM estonski_podstawa WHERE rok_zysku = 2026") == 60000


def _ksiegi_konczace_sie_31_03_2026(monkeypatch, wynik: str) -> None:
    monkeypatch.setattr(
        uslugi_estonski.ksiegi_model, "okresy",
        lambda _conn: [SimpleNamespace(id=1, data_do=date(2026, 3, 31))],
    )
    monkeypatch.setattr(
        uslugi_estonski.ksiegi_sprawozdanie, "sporzadz",
        lambda _conn, *, okres: SimpleNamespace(wynik_netto=Decimal(wynik)),
    )


def test_rok_obrotowy_konczacy_sie_31_03_uchwala_w_czerwcu_tego_roku_przechodzi(conn, monkeypatch):
    """Rok obrotowy 1.04.2025-31.03.2026, zysk 150 000 zł z ksiąg (podmienionych w teście). Uchwała z 30.06.2026
    jest po końcu tego roku, więc przechodzi. Stary warunek „rok zysku wcześniejszy niż rok uchwały” odmawiałby,
    bo 2026 = 2026, a art. 28m tego nie wymaga."""
    _ryczalt(conn)
    _ksiegi_konczace_sie_31_03_2026(monkeypatch, "150000")

    wynik = _uchwala(conn, "podzielony_zysk", "100000", data=date(2026, 6, 30))

    assert wynik.podstawa.kwota_grosze == 10000000


def test_uchwala_przed_koncem_roku_obrotowego_z_ksiag_odmawia(conn, monkeypatch):
    """Ten sam rok obrotowy do 31.03.2026, uchwała z 30.03.2026 jest przed jego końcem: odmowa przed zapisem."""
    _ryczalt(conn)
    _ksiegi_konczace_sie_31_03_2026(monkeypatch, "150000")

    with pytest.raises(NieprawidloweDaneError) as blad:
        _uchwala(conn, "podzielony_zysk", "100000", data=date(2026, 3, 30))

    assert blad.value.kod == "podatki.estonski_rok_zysku_nie_wczesniejszy"
    assert _liczba(conn, "SELECT COUNT(*) FROM estonski_podstawa") == 0


def test_bez_ksiag_rok_kalendarzowy_konczy_sie_31_12(conn):
    """Bez ksiąg koniec roku zysku 2026 to 31.12.2026 (rok kalendarzowy). Uchwała z 30.06.2026 jest przed nim: odmowa."""
    _ryczalt(conn)

    with pytest.raises(NieprawidloweDaneError) as blad:
        _uchwala(conn, "podzielony_zysk", "100000", data=date(2026, 6, 30))

    assert blad.value.kod == "podatki.estonski_rok_zysku_nie_wczesniejszy"


def test_podzial_przed_pokryciem_straty_wlicza_sie_do_limitu_zysku(conn, monkeypatch):
    # Kolejność odwrotna niż w `test_pokrycie_straty_wlicza_sie_do_limitu_zysku`: najpierw podział 100 000 zł,
    # potem pokrycie straty 60 000 zł. Zysk netto 150 000 zł, razem 160 000 zł > 150 000 zł, więc odmowa.
    _ryczalt(conn)
    _ksiegi_z_wynikiem(monkeypatch, "150000")
    _podzial(conn, kwota=Decimal("100000"))

    with pytest.raises(PodatkiError) as blad:
        uslugi_estonski.dodaj_podstawe(
            conn, kontekst=kontekst_testowy("pokrycie"), rodzaj="pokrycie_strat", data=date(2027, 7, 30),
            kwota=Decimal("60000"), rok_zysku=2026, opis="Uchwała nr 2/2027 o pokryciu straty",
        )

    assert blad.value.kod == "podatki.estonski_ponad_zysk"
    assert _liczba(conn, "SELECT COUNT(*) FROM estonski_podstawa") == 1


@pytest.mark.parametrize("rok_zysku", [2027, 2030])
def test_podzial_zysku_z_roku_uchwaly_albo_pozniejszego_odmawia(conn, rok_zysku):
    """Uchwała z 30.06.2027 dzieli zysk roku 2026. Zysk 2027 nie jest jeszcze w bilansie w dniu uchwały,
    a zysk 2030 leży w przyszłości, więc limitu z ksiąg nie da się sprawdzić. Odmowa przed zapisem."""
    _ryczalt(conn)

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_estonski.dodaj_podstawe(
            conn, kontekst=kontekst_testowy("podział"), rodzaj="podzielony_zysk", data=date(2027, 6, 30),
            kwota=Decimal("100000"), rok_zysku=rok_zysku, opis="Uchwała nr 1/2027",
        )

    assert blad.value.kod == "podatki.estonski_rok_zysku_nie_wczesniejszy"
    assert _liczba(conn, "SELECT COUNT(*) FROM estonski_podstawa") == 0


def test_dywidenda_z_innego_roku_obrotowego_niz_zysk_podzialu_odmawia(conn, cfg):
    """Podział 100 000 zł dzieli zysk 2026. Dywidenda za rok obrotowy 2025 nie może z niego wypłacać.
    Odmowa przed zapisem, więc PIT-8AR i limit pomniejszenia zostają bez zmian."""
    _ryczalt(conn)
    podzial = _podzial_2027(conn)

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_dywidenda.zapisz_dywidende(
            cfg, conn, kontekst=kontekst_testowy("dywidenda"), rodzaj="dywidenda", wspolnik="Wspólnik Pierwszy",
            rok_obrotowy=2025, uchwala=date(2027, 6, 30), dzien_dywidendy=date(2027, 7, 1),
            kwota=Decimal("50000"), data_wyplaty=date(2027, 7, 15), podzial_id=podzial.id, udzial=Decimal("100"),
        )

    assert blad.value.kod == "dywidenda.podzial_rok"
    assert _liczba(conn, "SELECT COUNT(*) FROM dywidenda") == 0


def _ryczalt_od_startu_w_marcu_2027(conn):
    # Start 15.03.2027: ryczałt od dnia rozpoczęcia, status rozpoczynający (art. 28o ust. 1 pkt 1 CIT).
    uslugi_estonski.zapisz_oswiadczenia(
        conn, kontekst=kontekst_testowy("oświadczenia"), okres_od=date(2027, 3, 15), odpowiedzi=dict(_WSZYSTKIE_TAK),
    )
    uslugi_estonski.zloz_zawiadomienie(
        conn,
        kontekst=kontekst_testowy("ZAW-RD"),
        okres_od=date(2027, 3, 15),
        data_zlozenia=date(2027, 3, 20),
        status_stawki="rozpoczynajacy",
        data_rozpoczecia=date(2027, 3, 15),
        dzisiaj=date(2027, 3, 25),
    )


def test_podzial_spolki_od_startu_w_polowie_roku_ma_termin_z_roku_kalendarzowego(conn):
    # Pierwszy rok od 15.03.2027 do 31.12.2027 (art. 8 ust. 2 CIT), późniejsze lata kalendarzowe. Uchwała 10.06.2029
    # w okresie ksiąg 1.01–31.12.2029: rok kalendarzowy, więc termin do 31.03.2030. To niedziela, więc 1.04.2030
    # (art. 12 § 5 OP). Ryczałt 20 % z 100 000 zł = 20 000 zł (stawka za 2029: pozostały).
    _ryczalt_od_startu_w_marcu_2027(conn)
    ksiegi_model.otworz_okres(conn, nazwa="2029", data_od=date(2029, 1, 1), data_do=date(2029, 12, 31))
    uslugi_estonski.zapisz_status_roku(
        conn,
        kontekst=kontekst_testowy("status 2029"),
        rok=2029,
        status_stawki="pozostaly",
        data_rozpoczecia=date(2027, 3, 15),
    )

    wynik = uslugi_estonski.dodaj_podstawe(
        conn, kontekst=kontekst_testowy("podział"), rodzaj="podzielony_zysk", data=date(2029, 6, 10),
        kwota=Decimal("100000"), rok_zysku=2028, opis="Uchwała nr 1/2029",
    )

    assert wynik.podstawa.termin_wplaty == date(2030, 4, 1)
    assert wynik.podstawa.ryczalt_grosze == 2_000_000


def test_podzial_w_niekalendarzowym_roku_ksiag_odmawia_przed_zapisem(conn):
    # Okres ksiąg 1.03.2029–28.02.2030 obejmuje uchwałę 10.06.2029 i kończy się 28.02, więc rok nie jest kalendarzowy:
    # termin 31.03.2030 byłby błędny, a program go nie liczy.
    _ryczalt_od_startu_w_marcu_2027(conn)
    ksiegi_model.otworz_okres(conn, nazwa="2029/2030", data_od=date(2029, 3, 1), data_do=date(2030, 2, 28))

    with pytest.raises(PodatkiError) as blad:
        uslugi_estonski.dodaj_podstawe(
            conn, kontekst=kontekst_testowy("podział"), rodzaj="podzielony_zysk", data=date(2029, 6, 10),
            kwota=Decimal("100000"), rok_zysku=2028, opis="Uchwała nr 1/2029",
        )

    assert blad.value.kod == "podatki.estonski_rok_niekalendarzowy"
    assert _liczba(conn, "SELECT COUNT(*) FROM estonski_podstawa") == 0


_OSTRZEZENIE_CIT8E = "CIT-8E za 2027 powstał przed tą zmianą, wygeneruj go ponownie z --nadpisz."


def _cit8e_2027(cfg, conn):
    return uslugi_estonski.cit8e(cfg, conn, kontekst=kontekst_testowy("cit8e"), rok=2027, imie="Jan",
                                 nazwisko="Kowalski", data_wypelnienia=date(2028, 1, 10))


def test_usuniecie_pozycji_po_cit8e_daje_ostrzezenie(conn, cfg):
    # Po CIT-8E za rok usunięcie pozycji zmienia dane, z których plik powstał: program ma to powiedzieć wprost.
    _ryczalt(conn)
    poz = uslugi_estonski.dodaj_podstawe(
        conn, kontekst=kontekst_testowy("ukryte"), rodzaj="ukryte_zyski", data=date(2027, 3, 15),
        kwota=Decimal("5000"), rok_zysku=None, opis="x",
    ).podstawa
    _cit8e_2027(cfg, conn)

    wynik = uslugi_estonski.usun_podstawe(conn, kontekst=kontekst_testowy("usunięcie"), podstawa_id=poz.id)

    assert wynik.podstawa.id == poz.id
    assert wynik.ostrzezenia == (_OSTRZEZENIE_CIT8E,)


def test_dodanie_pozycji_po_cit8e_daje_ostrzezenie(conn, cfg):
    _ryczalt(conn)
    uslugi_estonski.dodaj_podstawe(
        conn, kontekst=kontekst_testowy("ukryte"), rodzaj="ukryte_zyski", data=date(2027, 3, 15),
        kwota=Decimal("5000"), rok_zysku=None, opis="x",
    )
    _cit8e_2027(cfg, conn)

    wynik = uslugi_estonski.dodaj_podstawe(
        conn, kontekst=kontekst_testowy("ukryte"), rodzaj="ukryte_zyski", data=date(2027, 6, 15),
        kwota=Decimal("5000"), rok_zysku=None, opis="y",
    )

    assert wynik.ostrzezenia == (_OSTRZEZENIE_CIT8E,)


def test_wplata_po_cit8e_daje_ostrzezenie_i_zwraca_pozycje(conn, cfg):
    _ryczalt(conn)
    poz = uslugi_estonski.dodaj_podstawe(
        conn, kontekst=kontekst_testowy("ukryte"), rodzaj="ukryte_zyski", data=date(2027, 3, 15),
        kwota=Decimal("5000"), rok_zysku=None, opis="x",
    ).podstawa
    _cit8e_2027(cfg, conn)

    wynik = uslugi_estonski.zaplac(conn, kontekst=kontekst_testowy("wpłata"), podstawa_id=poz.id, kwota_zl=100)

    assert wynik.podstawa.zaplacono_grosze == 10000
    assert wynik.ostrzezenia == (_OSTRZEZENIE_CIT8E,)


def test_bez_cit8e_zapis_pozycji_nie_daje_ostrzezenia(conn, cfg):
    _ryczalt(conn)
    dodana = uslugi_estonski.dodaj_podstawe(
        conn, kontekst=kontekst_testowy("ukryte"), rodzaj="ukryte_zyski", data=date(2027, 3, 15),
        kwota=Decimal("5000"), rok_zysku=None, opis="x",
    )
    usuniecie = uslugi_estonski.usun_podstawe(
        conn, kontekst=kontekst_testowy("usunięcie"), podstawa_id=dodana.podstawa.id
    )

    assert dodana.ostrzezenia == ()
    assert usuniecie.ostrzezenia == ()


def test_cit8e_odmowa_dysku_zostaje_do_ponowienia(conn, cfg, monkeypatch):
    """Plik CIT-8E zapisany po commicie: gdy dysk odmówi, wpis dziennika i bajty zostają w `plik_oczekujacy`,
    a odmowa to `PlikWynikuError`, nie surowy `OSError`. Ponowienie zapisuje ten sam plik.

    Na starym kodzie zapis idzie przez `po_zatwierdzeniu` bez wiersza oczekującego: odmowa to `OSError`, a plik nie wraca."""
    _ryczalt(conn)
    for dzien in (date(2027, 3, 15), date(2027, 3, 16)):
        uslugi_estonski.dodaj_podstawe(
            conn, kontekst=kontekst_testowy("ukryte"), rodzaj="ukryte_zyski", data=dzien,
            kwota=Decimal("1004"), rok_zysku=None, opis="Wydatek nieuznany, marzec 2027",
        )
    cel = cfg.sciezka("biezace") / "2027" / "cit" / "CIT-8E_2027.xml"

    def odmowa(*_argumenty, **_slowa):
        raise PermissionError("cel otwarty w innym programie")

    monkeypatch.setattr(os, "replace", odmowa)
    with pytest.raises(PlikWynikuError):
        uslugi_estonski.cit8e(
            cfg, conn, kontekst=kontekst_testowy("cit8e"), rok=2027, imie="Jan", nazwisko="Kowalski",
            data_wypelnienia=date(2028, 1, 10),
        )
    monkeypatch.undo()

    assert not cel.exists()
    (bajty,) = conn.execute("SELECT bajty FROM plik_oczekujacy").fetchone()
    (dane_po,) = conn.execute(
        "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = 'estonski.cit8e.generuj'"
    ).fetchone()
    assert json.loads(dane_po)["plik_wynikowy"]["sha256"] == hashlib.sha256(bytes(bajty)).hexdigest()
    ponow_oczekujace(conn)
    assert cel.read_bytes() == bytes(bajty)
