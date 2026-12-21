"""Usługa estońskiego CIT na bazie: odmowy przed zapisem, kartoteka, podstawa, wpłaty, CIT-8E i dywidenda.

Liczby policzone ręcznie z przepisu:

* ZAW-RD złożone 20.01.2026 za rok od 1.01.2026 (w terminie, do 31.01.2026);
* podział zysku 2026 uchwalony 30.06.2027, kwota 100 000 zł, ryczałt 10 % = 10 000 zł, płatny do 31.03.2028;
* ukryte zyski 5 000 zł z 15.03.2027, ryczałt 500 zł, wpłata do 20.04.2027;
* dywidenda z tego podziału 100 000 zł: PIT 19 % = 19 000 zł, pomniejszenie 90 % × 10 000 zł = 9 000 zł,
  PIT do zapłaty 10 000 zł.

MUTACJA-DOWOD: usunięcie odmowy `zloz_zawiadomienie` po terminie czerwieni
`test_zawiadomienie_po_terminie_nie_zmienia_kartoteki`; usunięcie odjęcia pomniejszenia w
`dywidenda` czerwieni `test_dywidenda_na_ryczalcie_pomniejsza_pit_o_90_procent_ryczaltu`.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

from eliczydlo.bledy import NieprawidloweDaneError, PodatkiError
from eliczydlo.uslugi import cit as uslugi_cit
from eliczydlo.uslugi import dywidenda as uslugi_dywidenda
from eliczydlo.uslugi import estonski as uslugi_estonski
from tests.conftest import kontekst_testowy
from tests.estonski_pomocnicze import konfiguracja, otworz_baze, plik_konfiguracji, spolka_pozostala_do_2025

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


def _ryczalt(conn):
    """Ryczałt od 1.01.2026 z ZAW-RD złożonym w terminie."""
    return _zawiadomienie(conn)


def _liczba(conn, sql, *parametry):
    return conn.execute(sql, parametry).fetchone()[0]


def test_zawiadomienie_zapisuje_wybor_w_kartotece_i_dziennik(conn):
    zaw = _ryczalt(conn)

    assert zaw.status_stawki == "maly"
    assert uslugi_cit.profil_lub_brak(conn, na_dzien=date(2026, 6, 1)).status_podatnika == "ryczalt"
    assert uslugi_cit.profil_lub_brak(conn, na_dzien=date(2025, 12, 31)).status_podatnika == "pozostaly"
    assert _liczba(conn, "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = ?", "estonski.zawiadomienie") == 1


def test_zawiadomienie_po_terminie_nie_zmienia_kartoteki(conn):
    with pytest.raises(PodatkiError) as blad:
        _zawiadomienie(conn, data_zlozenia=date(2026, 2, 1), dzisiaj=date(2026, 2, 2))

    assert blad.value.kod == "podatki.estonski_zaw_po_terminie"
    assert uslugi_cit.profil_lub_brak(conn, na_dzien=date(2026, 6, 1)).status_podatnika == "pozostaly"
    assert _liczba(conn, "SELECT COUNT(*) FROM estonski_zawiadomienie") == 0


def test_niespelniony_warunek_odmawia_i_nic_nie_zapisuje(conn):
    odpowiedzi = dict(_WSZYSTKIE_TAK, zatrudnienie_lub_wydatki=False)

    with pytest.raises(PodatkiError) as blad:
        _zawiadomienie(conn, odpowiedzi=odpowiedzi)

    assert blad.value.kod == "podatki.estonski_warunek"
    assert "zatrudnienie_lub_wydatki" in str(blad.value)
    assert _liczba(conn, "SELECT COUNT(*) FROM estonski_zawiadomienie") == 0
    assert uslugi_cit.profil_lub_brak(conn, na_dzien=date(2026, 6, 1)).status_podatnika == "pozostaly"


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
    assert pozycja.zaplacono_grosze == 30000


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


def test_suma_podzialow_roku_ogranicza_limit_zysku(conn, monkeypatch):
    # Zysk netto roku 2026 z księg (podmieniony w teście): 150 000 zł. Pierwszy podział 100 000 zł,
    # drugi 60 000 zł: razem 160 000 zł > 150 000 zł, więc odmowa. Sam drugi podział (60 000 zł)
    # byłby w limicie, ale limit dotyczy sumy podziałów roku zysku.
    _ryczalt(conn)
    monkeypatch.setattr(
        uslugi_estonski.ksiegi_model, "okres_dla_daty", lambda _conn, _dzien: SimpleNamespace(id=1)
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


def test_usuniecie_podzialu_z_dywidenda_odmawia(conn, cfg):
    _ryczalt(conn)
    podzial = _podzial(conn)
    uslugi_dywidenda.zapisz_dywidende(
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


def test_podzial_bez_ryczaltu_w_dywidendzie_odmawia(conn, cfg):
    """Przed ryczałtem (kartoteka: spółka pozostała) podział nie ma sensu: odmowa, zamiast cichego zignorowania."""
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_dywidenda.zapisz_dywidende(
            cfg, conn, kontekst=kontekst_testowy("dywidenda"), rodzaj="dywidenda", wspolnik="Wspólnik",
            rok_obrotowy=2024, uchwala=date(2025, 6, 30), dzien_dywidendy=date(2025, 7, 1),
            kwota=Decimal("100"), data_wyplaty=date(2025, 7, 15), podzial_id=1, udzial=Decimal("100"),
        )
    assert blad.value.kod == "dywidenda.podzial_bez_ryczaltu"


def test_zestawienie_pokazuje_zawiadomienie_i_pozycje(conn):
    _ryczalt(conn)
    uslugi_estonski.dodaj_podstawe(
        conn, kontekst=kontekst_testowy("ukryte"), rodzaj="ukryte_zyski", data=date(2027, 3, 15),
        kwota=Decimal("5000"), rok_zysku=None, opis="x",
    )
    zestawienie = uslugi_estonski.zestawienie(conn, rok=2027)
    assert zestawienie.zawiadomienia == ()
    assert len(zestawienie.podstawy) == 1
    assert zestawienie.podstawy[0].ryczalt_grosze == 50000
    zestawienie_2026 = uslugi_estonski.zestawienie(conn, rok=2026)
    assert [z.okres_od for z in zestawienie_2026.zawiadomienia] == [_OKRES]
    assert zestawienie_2026.oswiadczenia[_OKRES.isoformat()] == _WSZYSTKIE_TAK
