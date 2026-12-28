"""Procedura importu IOSS (art. 138a-138h ustawy o VAT): zgłoszenie, próg 150 euro, odmowa przed
numerem, deklaracja miesięczna VIOSS-DO z zestawienia i zestawienie pomocnicze.

Wartości oczekiwane policzono ręcznie z przepisów, nie z kodu:
- próg w euro: 150 euro (faktura w euro bez kursu); faktura w złotych: 150 euro x kurs EBC z 1.10.2026
  (4,20 zł za euro, fikcyjny w teście) = 630 zł;
- przesyłka 120 euro do DE, stawka 19 %: VAT 120,00 x 19 % = 22,80 euro, sprzedaż 10.03.2027,
  deklaracja za marzec 2027, termin 30.04.2027 (piątek);
- przesyłka 160 euro > 150 euro: odmowa przed numerem; 155 euro przy kursie NBP 4,05 (627,75 zł)
  też odmowa, bo próg liczy się w euro, a nie w złotych.
"""

from __future__ import annotations

import sqlite3
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.bledy import NieprawidloweDaneError, OssError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.oss import model as oss_model
from eliczydlo.oss import sprzedaz
from eliczydlo.oss.model import OssPozycja
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.terminarz import model as terminarz_model
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import oss as uslugi_oss
from eliczydlo.uslugi import skrzynka as uslugi_skrzynka
from eliczydlo.uslugi import zlozenia as uslugi_zlozenia
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot
from tests.test_jpk_v7m import _zapisz_config
from tests.test_oss import _dane, _pozycja, _sprzedaz
from tests.test_uslugi_zwolnienie_vat import _profil_zwolniony

NIP_SPRZEDAWCY = "1122003017"


def _kontekst():
    return kontekst_testowy(reason="test ioss")


def _ustaw_status_vat(plik: Path, status: str) -> None:
    """Status VAT zapisany jawnie w configu testu. Program go nie zgaduje, a usługa IOSS czyta go na dzień zdarzenia."""
    tekst = plik.read_text(encoding="utf-8")
    if 'status_vat = ""' in tekst:
        tekst = tekst.replace('status_vat = ""', f'status_vat = "{status}"', 1)
    else:
        tekst = tekst.replace("[dzialalnosc]\n", f'[dzialalnosc]\nstatus_vat = "{status}"\n', 1)
    plik.write_text(tekst, encoding="utf-8")


@pytest.fixture
def cfg_i_baza(tmp_path):
    plik = _zapisz_config(tmp_path)
    _ustaw_status_vat(plik, "czynny")
    cfg = core_config.wczytaj(sciezka_config=plik)
    conn = db.polacz(cfg.sciezka("baza_danych"))
    db.migruj(conn)
    oznacz_podmiot(conn)
    yield cfg, conn
    conn.close()


@pytest.fixture
def plik_config(tmp_path: Path) -> Path:
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "jdg",
        kontekst=kontekst_testowy("założenie JDG"),
        nip=NIP_TESTOWY,
        nazwa="Testowa JDG",
        data_rozpoczecia=date(2026, 1, 1),
        forma_prawna="jdg",
    )
    _ustaw_status_vat(wynik.plik_config, "czynny")
    return wynik.plik_config


def _zgloszenie(cfg, conn, data: date = date(2026, 12, 1)) -> None:
    uslugi_oss.zarejestruj_ioss(
        cfg, conn,
        kontekst=_kontekst(),
        numer_im="IM123456789K",
        data_zgloszenia=data,
        posrednik_numer_im=None,
    )


def _kurs_ebc_dnia(conn, dzien: date, kurs: str) -> None:
    uslugi_oss.ustaw_kurs_ebc(conn, kontekst=_kontekst(), dzien=dzien, kurs_pln=kurs, zrodlo="test: EBC")


def _kurs_pazdziernika(conn, kurs: str = "4,20") -> None:
    uslugi_oss.ustaw_kurs_ebc(
        conn, kontekst=_kontekst(), dzien=date(2026, 10, 1), kurs_pln=kurs, zrodlo="test: EBC"
    )


def _ioss_eur(conn, nr: int, *, data: str, netto: str, kod: str = "DE", stawka: str = "19", status: str = "przyjeta") -> None:
    """Wiersz IOSS z pozycją `np I` i rodzajem `ioss`, jak z wersji sprzed odmowy `faktura_poza_programem`
    (565a773fe). Dziś program takiego wiersza nie wystawia; testy używają go do sprawdzenia bazy i tego,
    że deklaracja go nie czyta."""
    _sprzedaz(
        conn,
        nr,
        data=data,
        netto=netto,
        stawka_vat="np I",
        oss_rodzaj="ioss",
        stawka_panstwa=stawka,
        zrodlo=f"test: {kod} {stawka} %",
        waluta="EUR",
        kurs_nbp="4.2500",
        kod=kod,
        status=status,
    )


def _zestawienie_marca(cfg, conn) -> None:
    """Marzec 2027: DE 19 % 120 EUR i 80 EUR, FR 20 % 50 EUR; luty 300 EUR poza deklaracją za marzec."""
    _zestawienie(cfg, conn, kraj="DE", stawka="19", netto="120.00")
    _zestawienie(cfg, conn, kraj="DE", stawka="19", netto="80.00")
    _zestawienie(cfg, conn, kraj="FR", stawka="20", netto="50.00")
    _zestawienie(cfg, conn, miesiac=2, netto="300.00")


# --- model bez bazy ---------------------------------------------------------------------------


def test_prog_150_euro_po_kursie_ebc_zaokraglony_do_pelnego_zlotego():
    assert oss_model.prog_ioss_pln(Decimal("4.20")) == Decimal("630")  # 150 x 4,20 = 630,00
    assert oss_model.prog_ioss_pln(Decimal("4.25")) == Decimal("638")  # 637,50: 50 gr w górę
    assert oss_model.prog_ioss_pln(Decimal("4.2433")) == Decimal("636")  # 636,495: poniżej 50 gr
    assert oss_model.prog_ioss_pln(Decimal("4.2567")) == Decimal("639")  # 638,505: powyżej 50 gr


def test_dzien_kursu_progu_to_pierwszy_dzien_roboczy_pazdziernika_roku_poprzedniego():
    """Próg na 2029 r. bierze kurs EBC z pierwszego dnia roboczego października 2028. 1.10.2028 to niedziela
    (2028-01-01 to sobota, dzień 275 roku wypada w niedzielę), więc dzień kursu to poniedziałek 2.10.2028.
    Komunikat o braku kursu ma podawać tę samą datę co próg, a nie samo 1 października."""
    from datetime import date

    from eliczydlo.uslugi import oss as uslugi_oss

    assert date(2028, 10, 1).weekday() == 6
    assert uslugi_oss.dzien_kursu_progu_ioss(2029) == date(2028, 10, 2)


def test_numer_im_ma_dwanascie_znakow_wielkie_litery():
    assert oss_model.czy_numer_im("IM123456789K")
    assert not oss_model.czy_numer_im("IM12345678K")  # 11 znaków
    assert not oss_model.czy_numer_im("IM1234567890K")  # 13 znaków
    assert not oss_model.czy_numer_im("im123456789K")
    assert not oss_model.czy_numer_im("XX123456789K")


def test_termin_ioss_koniec_nastepnego_miesiaca_bez_przesuniecia():
    # Marzec 2027: koniec kwietnia 2027 to piątek (art. 138g ust. 2).
    assert terminarz_model.termin_ioss(2027, 3).data == date(2027, 4, 30)
    # Grudzień 2026: 31.01.2027 to niedziela. Art. 138g ust. 3 mówi, że termin upływa również
    # wtedy, więc data nie przesuwa się na poniedziałek 1.02.2027.
    termin = terminarz_model.termin_ioss(2026, 12)
    assert termin.data_ustawowa == date(2027, 1, 31)
    assert termin.data == date(2027, 1, 31)
    # Styczeń 2027: 28.02.2027 to niedziela, więc termin to 28.02, a nie 1.03 (poniedziałek).
    termin = terminarz_model.termin_ioss(2027, 1)
    assert termin.data == date(2027, 2, 28)
    assert oss_model.koniec_miesiaca(2028, 2) == date(2028, 2, 29)


# --- zgłoszenie i baza ------------------------------------------------------------------------


def test_zgloszenie_jedno_na_podmiot_numer_zapisany_wielkimi_literami(cfg_i_baza):
    cfg, conn = cfg_i_baza
    uslugi_oss.zarejestruj_ioss(
        cfg, conn,
        kontekst=_kontekst(),
        numer_im=" im123456789k ",
        data_zgloszenia=date(2026, 12, 1),
        posrednik_numer_im=None,
    )
    assert conn.execute("SELECT numer_im, data_zgloszenia FROM ioss_rejestracja").fetchall() == [
        ("IM123456789K", "2026-12-01")
    ]
    with pytest.raises(OssError) as blad:
        uslugi_oss.zarejestruj_ioss(
            cfg, conn,
            kontekst=_kontekst(),
            numer_im="IM123456789K",
            data_zgloszenia=date(2026, 12, 2),
            posrednik_numer_im=None,
        )
    assert blad.value.kod == "ioss.juz_zgloszony"
    with pytest.raises(OssError) as blad:
        uslugi_oss.zarejestruj_ioss(
            cfg, conn, kontekst=_kontekst(), numer_im="IM1", data_zgloszenia=date(2026, 12, 2), posrednik_numer_im=None
        )
    assert blad.value.kod == "ioss.numer_im"


def test_zgloszenie_z_posrednikiem_odmowa_bez_zapisu(cfg_i_baza):
    # Art. 138g ust. 1: deklarację składa pośrednik, a program go nie prowadzi. Zgłoszenie nie może
    # zapisać deklaracji dla podatnika, więc odmowa przed zapisem i bez wiersza w rejestracji.
    cfg, conn = cfg_i_baza
    with pytest.raises(OssError) as blad:
        uslugi_oss.zarejestruj_ioss(
            cfg, conn,
            kontekst=_kontekst(),
            numer_im="IM123456789K",
            data_zgloszenia=date(2026, 12, 1),
            posrednik_numer_im="IM987654321K",
        )
    assert blad.value.kod == "ioss.posrednik"
    assert conn.execute("SELECT COUNT(*) FROM ioss_rejestracja").fetchone()[0] == 0


def test_zgloszenie_od_2027_bez_profilu_odmawia_przy_statusie_z_configu(tmp_path: Path):
    """Brak profilu VAT, a config mówi „niezarejestrowany”: zgłoszenie z 4.01.2027 to odmowa przed zapisem.
    Stary kod czytał tylko profil, więc bez profilu zgłoszenie przechodziło (na starym kodzie: DID NOT RAISE)."""
    plik = _zapisz_config(tmp_path)
    _ustaw_status_vat(plik, "niezarejestrowany")
    cfg = core_config.wczytaj(sciezka_config=plik)
    conn = db.polacz(cfg.sciezka("baza_danych"))
    db.migruj(conn)
    oznacz_podmiot(conn)
    try:
        with pytest.raises(OssError) as blad:
            _zgloszenie(cfg, conn, data=date(2027, 1, 4))
        assert blad.value.kod == "ioss.zwolnienie_art_113"
        assert conn.execute("SELECT COUNT(*) FROM ioss_rejestracja").fetchone()[0] == 0
    finally:
        conn.close()


def test_nieustalony_status_odmawia_zgloszenia_z_komunikatem_o_uzupelnieniu(tmp_path):
    """Status VAT nie jest wpisany: w configu pusty `status_vat`, brak profilu. Program nie zgaduje statusu,
    więc zgłoszenie z 4.01.2027 odmawia (`ioss.zwolnienie_art_113`), nic nie zapisuje, a komunikat mówi,
    że status nie jest zapisany i trzeba go uzupełnić. Nie mówi o VAT-R ani o statusie „zwolniony”, bo
    to nie jest przyczyna. Na obecnym kodzie komunikat mówi o „zwolniony” albo „niezarejestrowany”,
    więc asercja na treść pada (`match`)."""
    plik = _zapisz_config(tmp_path)
    _ustaw_status_vat(plik, "")
    cfg = core_config.wczytaj(sciezka_config=plik)
    conn = db.polacz(cfg.sciezka("baza_danych"))
    db.migruj(conn)
    oznacz_podmiot(conn)
    try:
        with pytest.raises(OssError, match="nie jest zapisany") as blad:
            _zgloszenie(cfg, conn, data=date(2027, 1, 4))
        assert blad.value.kod == "ioss.zwolnienie_art_113"
        assert "Uzupełnij profil" in str(blad.value)
        assert "VAT-R" not in str(blad.value)
        assert conn.execute("SELECT COUNT(*) FROM ioss_rejestracja").fetchone()[0] == 0
    finally:
        conn.close()


def test_nieustalony_status_odmawia_wpisu_sprzedazy_z_komunikatem_o_uzupelnieniu(tmp_path):
    """Ten sam przypadek przy wpisie zestawienia za styczeń 2027: odmowa, zero wierszy w `ioss_zestawienie`,
    komunikat o niezapisanym statusie zamiast „zwolniony” albo „niezarejestrowany”. Zgłoszenie za 2026 przechodzi,
    bo przed 1.01.2027 status nie ma znaczenia. Na obecnym kodzie komunikat mówi o „zwolniony”,
    więc asercja `match` pada."""
    plik = _zapisz_config(tmp_path)
    _ustaw_status_vat(plik, "czynny")
    cfg = core_config.wczytaj(sciezka_config=plik)
    conn = db.polacz(cfg.sciezka("baza_danych"))
    db.migruj(conn)
    oznacz_podmiot(conn)
    try:
        _zgloszenie(cfg, conn, data=date(2026, 12, 1))
        tekst = plik.read_text(encoding="utf-8")
        plik.write_text(tekst.replace('status_vat = "czynny"', 'status_vat = ""', 1), encoding="utf-8")
        cfg = core_config.wczytaj(sciezka_config=plik)
        with pytest.raises(OssError, match="nie jest zapisany") as blad:
            _zestawienie(cfg, conn, rok=2027, miesiac=1, netto="100.00")
        assert blad.value.kod == "ioss.zwolnienie_art_113"
        assert "Uzupełnij profil" in str(blad.value)
        assert conn.execute("SELECT COUNT(*) FROM ioss_zestawienie").fetchone()[0] == 0
    finally:
        conn.close()


def test_zgloszenie_od_2027_profil_zwolniony_przed_configiem_czynny(cfg_i_baza):
    """Status na dzień zdarzenia: config mówi „czynny”, ale profil od 2026 r. mówi „zwolniony”.
    Profil wygrywa, więc zgłoszenie z 4.01.2027 jest odmową. Ten test przechodzi też na starym kodzie,
    bo stary kod czyta profil; chroni przed cofnięciem się do samego configu."""
    cfg, conn = cfg_i_baza
    _profil_zwolniony(conn, od=date(2026, 1, 1))
    with pytest.raises(OssError) as blad:
        _zgloszenie(cfg, conn, data=date(2027, 1, 4))
    assert blad.value.kod == "ioss.zwolnienie_art_113"
    assert conn.execute("SELECT COUNT(*) FROM ioss_rejestracja").fetchone()[0] == 0


def test_rodzaj_ioss_przechodzi_w_bazie_a_obcy_rodzaj_odrzuca_baza(cfg_i_baza):
    cfg, conn = cfg_i_baza
    _ioss_eur(conn, 1, data="2027-03-10", netto="120.00")
    assert conn.execute("SELECT oss_rodzaj FROM pozycja_faktury_sprzedazy").fetchall() == [("ioss",)]
    with pytest.raises(sqlite3.IntegrityError):
        _sprzedaz(conn, 2, data="2027-03-11", netto="1.00", oss_rodzaj="towar", waluta="EUR", kurs_nbp="4.25")


# --- odmowa przed numerem (sprawdz_sprzedaz) --------------------------------------------------


def _dane_ioss(
    *,
    cena: str,
    rodzaj: str = "ioss",
    stawka: str | None = "19",
    zrodlo: str | None = "test: DE 19 %",
    waluta: str = "EUR",
    kurs: str | None = "4.25",
    data: date = date(2027, 3, 10),
    kod_nabywcy: str = "DE",
    stawka_vat: str = "np I",
):
    oss = OssPozycja(rodzaj, None if stawka is None else Decimal(stawka), zrodlo)
    return _dane(
        pozycje=(_pozycja(stawka_vat, oss=oss),),
        nabywca_kod=kod_nabywcy,
        data=data,
        waluta=waluta,
        kurs=None if kurs is None else Decimal(kurs),
        cena=Decimal(cena),
    )


def test_przesylka_120_euro_do_de_przechodzi_progi_i_odmawia_wystawienia(cfg_i_baza):
    cfg, conn = cfg_i_baza
    _zgloszenie(cfg, conn)
    _kurs_pazdziernika(conn)
    # 120 euro <= 150 euro: próg w euro, więc kurs EBC nie jest potrzebny. Przejście kontroli progu
    # kończy się odmową wystawienia: program nie ma drogi dla faktury IOSS (np I bez VAT).
    with pytest.raises(OssError) as blad:
        sprzedaz.sprawdz_sprzedaz(conn, _dane_ioss(cena="120"))
    assert blad.value.kod == "ioss.faktura_poza_programem"


def test_ioss_dla_nabywcy_z_polski_odmowa_z_wlasnym_komunikatem(cfg_i_baza):
    cfg, conn = cfg_i_baza
    _zgloszenie(cfg, conn)
    _kurs_pazdziernika(conn)
    # Pozycja ze stawką krajową: `np I` dla nabywcy z Polski model faktury odrzuca wcześniej (osobny test).
    with pytest.raises(OssError) as blad:
        # Faktura w złotych ze stawką 23 %: w euro model odrzuca stawkę krajową wcześniej niż program.
        sprzedaz.sprawdz_sprzedaz(
            conn, _dane_ioss(cena="100", kod_nabywcy="PL", stawka_vat="23", waluta="PLN", kurs=None)
        )
    assert blad.value.kod == "ioss.konsument_pl"
    assert "zestawieniu IOSS" in str(blad.value)


def test_faktura_np_i_dla_nabywcy_z_polski_odrzucona_przez_model(cfg_i_baza):
    with pytest.raises(ValueError, match="nabywcy spoza Polski"):
        _dane_ioss(cena="100", kod_nabywcy="PL")


def test_przesylka_150_euro_przechodzi_prog_nawet_gdy_kurs_nbp_daje_powyzej_630_zl(cfg_i_baza):
    cfg, conn = cfg_i_baza
    _zgloszenie(cfg, conn)
    # 150 euro to dokładnie próg (nie przekracza 150 euro). Kurs NBP 4,40 daje 660 zł, ale próg jest w euro.
    with pytest.raises(OssError) as blad:
        sprzedaz.sprawdz_sprzedaz(conn, _dane_ioss(cena="150", kurs="4.40"))
    assert blad.value.kod == "ioss.faktura_poza_programem"


def test_przesylka_155_euro_faktura_ioss_odmowa_wskazuje_zestawienie(cfg_i_baza):
    cfg, conn = cfg_i_baza
    _zgloszenie(cfg, conn)
    # Faktura IOSS, nawet przy kwocie pod progiem, nie wychodzi z programu: odmowa, a nie próg.
    with pytest.raises(OssError) as blad:
        sprzedaz.sprawdz_sprzedaz(conn, _dane_ioss(cena="155", kurs="4.05"))
    assert blad.value.kod == "ioss.faktura_poza_programem"


def test_faktura_w_zlotych_630_zl_i_630_01_odmowa_bez_progu(cfg_i_baza):
    cfg, conn = cfg_i_baza
    _zgloszenie(cfg, conn)
    _kurs_pazdziernika(conn)
    # Kurs EBC 4,20: 150 euro = 630 zł. Ani 630,00, ani 630,01 nie przechodzi: faktura IOSS odmawia zawsze.
    with pytest.raises(OssError) as blad:
        sprzedaz.sprawdz_sprzedaz(conn, _dane_ioss(cena="630", waluta="PLN", kurs=None))
    assert blad.value.kod == "ioss.faktura_poza_programem"
    with pytest.raises(OssError) as blad:
        sprzedaz.sprawdz_sprzedaz(conn, _dane_ioss(cena="630.01", waluta="PLN", kurs=None))
    assert blad.value.kod == "ioss.faktura_poza_programem"


def test_przesylka_160_euro_faktura_ioss_odmowa_przed_numerem(cfg_i_baza):
    cfg, conn = cfg_i_baza
    _zgloszenie(cfg, conn)
    _kurs_pazdziernika(conn)
    # Faktura IOSS odmawia przed numerem także przy kwocie powyżej progu.
    with pytest.raises(OssError) as blad:
        sprzedaz.sprawdz_sprzedaz(conn, _dane_ioss(cena="160"))
    assert blad.value.kod == "ioss.faktura_poza_programem"


def test_faktura_ioss_odmawia_przed_dniem_zgloszenia_i_w_dniu_zgloszenia(cfg_i_baza):
    cfg, conn = cfg_i_baza
    _zgloszenie(cfg, conn, data=date(2027, 3, 1))
    # 28.02.2027 to dzień przed zgłoszeniem od 1.03.2027: numer IM jeszcze nie obowiązywał.
    with pytest.raises(OssError) as blad:
        sprzedaz.sprawdz_sprzedaz(conn, _dane_ioss(cena="120", data=date(2027, 2, 28)))
    assert blad.value.kod == "ioss.faktura_poza_programem"
    # W dniu zgłoszenia (1.03.2027) faktura też odmawia: sprzedaż IOSS idzie do zestawienia, nie na fakturę.
    with pytest.raises(OssError) as blad:
        sprzedaz.sprawdz_sprzedaz(conn, _dane_ioss(cena="120", data=date(2027, 3, 1)))
    assert blad.value.kod == "ioss.faktura_poza_programem"


def test_wyrob_akcyzowy_odmowa(cfg_i_baza):
    cfg, conn = cfg_i_baza
    _zgloszenie(cfg, conn)
    _kurs_pazdziernika(conn)
    with pytest.raises(OssError) as blad:
        sprzedaz.sprawdz_sprzedaz(conn, _dane_ioss(cena="120", rodzaj="ioss_akcyza"))
    assert blad.value.kod == "ioss.akcyza"


def test_bez_zgloszenia_ioss_odmowa(cfg_i_baza):
    cfg, conn = cfg_i_baza
    _kurs_pazdziernika(conn)
    with pytest.raises(OssError) as blad:
        sprzedaz.sprawdz_sprzedaz(conn, _dane_ioss(cena="120"))
    assert blad.value.kod == "ioss.faktura_poza_programem"


def test_brak_kursu_1_pazdziernika_odmowa_a_nie_zgadywanie(cfg_i_baza):
    # Faktura IOSS w złotych też kończy się odmową; brak kursu EBC nie zmienia wyniku.
    cfg, conn = cfg_i_baza
    _zgloszenie(cfg, conn)
    with pytest.raises(OssError) as blad:
        sprzedaz.sprawdz_sprzedaz(conn, _dane_ioss(cena="120", waluta="PLN", kurs=None))
    assert blad.value.kod == "ioss.faktura_poza_programem"


def test_ioss_bez_stawki_panstwa_odmowa(cfg_i_baza):
    cfg, conn = cfg_i_baza
    _zgloszenie(cfg, conn)
    _kurs_pazdziernika(conn)
    with pytest.raises(OssError) as blad:
        sprzedaz.sprawdz_sprzedaz(conn, _dane_ioss(cena="120", stawka=None, zrodlo=None))
    assert blad.value.kod == "ioss.faktura_poza_programem"


def test_ioss_nie_miesza_sie_z_wsto_na_jednej_fakturze(cfg_i_baza):
    cfg, conn = cfg_i_baza
    _zgloszenie(cfg, conn)
    _kurs_pazdziernika(conn)
    dane = _dane(
        pozycje=(
            _pozycja("np I", oss=OssPozycja("ioss", Decimal("19"), "test: DE 19 %")),
            _pozycja("np I", oss=OssPozycja("wsto", Decimal("19"), "test: DE 19 %")),
        ),
        nabywca_kod="DE",
        data=date(2027, 3, 10),
        waluta="EUR",
        kurs=Decimal("4.25"),
        cena=Decimal("50"),
    )
    with pytest.raises(OssError) as blad:
        sprzedaz.sprawdz_sprzedaz(conn, dane)
    assert blad.value.kod == "ioss.mieszanie"


# --- deklaracja, wydruk, złożenie, ewidencja (baza) -------------------------------------------


def test_deklaracja_ioss_marzec_2027_sumy_w_euro_bez_lutego(cfg_i_baza):
    cfg, conn = cfg_i_baza
    _zgloszenie(cfg, conn)
    _zestawienie_marca(cfg, conn)
    dekl = uslugi_oss.deklaracja_ioss(conn, 2027, 3)
    assert dekl.koniec == date(2027, 3, 31)
    assert dekl.kurs_pln is None  # same EUR: kurs nie jest potrzebny
    # DE 19 %: 120 + 80 = 200,00 EUR netto, VAT 200 x 19 % = 38,00 EUR.
    # FR 20 %: 50,00 EUR netto, VAT 10,00 EUR. Razem VAT 48,00 EUR.
    assert dekl.wiersze == (
        sprzedaz.WierszDeklaracji("DE", Decimal("19"), Decimal("200.00"), Decimal("38.00")),
        sprzedaz.WierszDeklaracji("FR", Decimal("20"), Decimal("50.00"), Decimal("10.00")),
    )
    assert dekl.vat_ogolem == Decimal("48.00")


def test_wydruk_ioss_termin_i_kwoty_do_przepisania(cfg_i_baza):
    cfg, conn = cfg_i_baza
    _zgloszenie(cfg, conn)
    _zestawienie_marca(cfg, conn)
    dekl = uslugi_oss.deklaracja_ioss(conn, 2027, 3)
    tekst = uslugi_oss.wydruk_deklaracji_ioss(dekl, NIP_SPRZEDAWCY, terminarz_model.termin_ioss(2027, 3).data)
    assert "Termin złożenia: 2027-04-30" in tekst
    assert "  DE, stawka 19%: netto 200.00 EUR, VAT 38.00 EUR" in tekst
    assert "  FR, stawka 20%: netto 50.00 EUR, VAT 10.00 EUR" in tekst
    assert "Kwota podatku należnego ogółem: 48.00 EUR." in tekst


def test_zloz_ioss_odmawia_przed_koncem_i_bez_wpisow_a_po_nich_odnotowuje(cfg_i_baza):
    cfg, conn = cfg_i_baza
    _zgloszenie(cfg, conn)
    _zestawienie(cfg, conn)
    # Zegar 5.03.2027: marzec się jeszcze nie skończył, więc deklaracja za marzec to odmowa.
    with pytest.raises(OssError) as blad:
        uslugi_oss.zloz_deklaracje_ioss(
            conn, kontekst=_kontekst(), rok=2027, miesiac=3, zlozono=date(2027, 3, 5), dzisiaj=date(2027, 3, 5)
        )
    assert blad.value.kod == "ioss.za_wczesnie"
    # Data złożenia przed końcem miesiąca (20.03 przy końcu 31.03) albo z przyszłości (3.04 przy zegarze 2.04).
    with pytest.raises(OssError) as blad:
        uslugi_oss.zloz_deklaracje_ioss(
            conn, kontekst=_kontekst(), rok=2027, miesiac=3, zlozono=date(2027, 3, 20), dzisiaj=date(2027, 4, 2)
        )
    assert blad.value.kod == "ioss.data_zlozenia"
    with pytest.raises(OssError) as blad:
        uslugi_oss.zloz_deklaracje_ioss(
            conn, kontekst=_kontekst(), rok=2027, miesiac=3, zlozono=date(2027, 4, 3), dzisiaj=date(2027, 4, 2)
        )
    assert blad.value.kod == "ioss.data_zlozenia"
    # Kwiecień 2027 bez wpisów i bez potwierdzenia braku sprzedaży: deklaracja zerowa bez podstawy.
    with pytest.raises(OssError) as blad:
        uslugi_oss.zloz_deklaracje_ioss(
            conn, kontekst=_kontekst(), rok=2027, miesiac=4, zlozono=date(2027, 5, 2), dzisiaj=date(2027, 5, 2)
        )
    assert blad.value.kod == "ioss.brak_zestawienia"
    assert not uslugi_zlozenia.czy_zlozono(conn, kanal="inny", rodzaj="VIOSS-DO", okres="2027-04")
    assert not uslugi_zlozenia.czy_zlozono(conn, kanal="inny", rodzaj="VIOSS-DO", okres="2027-03")
    # Po końcu marca, z wpisem za marzec: odnotowanie; drugie złożenie za ten sam miesiąc odmawia.
    wpis_id = uslugi_oss.zloz_deklaracje_ioss(
        conn, kontekst=_kontekst(), rok=2027, miesiac=3, zlozono=date(2027, 4, 20), dzisiaj=date(2027, 4, 20)
    )
    assert wpis_id > 0
    assert uslugi_zlozenia.czy_zlozono(conn, kanal="inny", rodzaj="VIOSS-DO", okres="2027-03")
    with pytest.raises(OssError) as blad:
        uslugi_oss.zloz_deklaracje_ioss(
            conn, kontekst=_kontekst(), rok=2027, miesiac=3, zlozono=date(2027, 4, 20), dzisiaj=date(2027, 4, 20)
        )
    assert blad.value.kod == "ioss.okres_zlozony"
    with pytest.raises(OssError) as blad:
        uslugi_oss.zloz_deklaracje_ioss(
            conn, kontekst=_kontekst(), rok=2027, miesiac=13, zlozono=date(2027, 4, 20), dzisiaj=date(2027, 4, 20)
        )
    assert blad.value.kod == "ioss.miesiac"


def test_zloz_ioss_bez_zgloszenia_odmowa_bez_wiersza(cfg_i_baza):
    cfg, conn = cfg_i_baza
    with pytest.raises(OssError) as blad:
        uslugi_oss.zloz_deklaracje_ioss(
            conn, kontekst=_kontekst(), rok=2027, miesiac=3, zlozono=date(2027, 4, 20), dzisiaj=date(2027, 4, 20)
        )
    assert blad.value.kod == "ioss.brak_zgloszenia"
    assert not uslugi_zlozenia.czy_zlozono(conn, kanal="inny", rodzaj="VIOSS-DO", okres="2027-03")


def _pozycje_ioss_w_skrzynce(cfg, conn, dzisiaj: date) -> list:
    skrzynka = uslugi_skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=dzisiaj)
    assert not [blad for blad in skrzynka.bledy_zrodel if blad[0] == "IOSS"]
    return [p for p in skrzynka.pozycje if p.identyfikator.startswith("ioss:")]


def test_skrzynka_ioss_bez_zgloszenia_nie_ma_pozycji(cfg_i_baza):
    cfg, conn = cfg_i_baza
    assert _pozycje_ioss_w_skrzynce(cfg, conn, date(2027, 2, 10)) == []


def test_skrzynka_ioss_przez_przelom_roku_i_zdjecie_po_zlozeniu(cfg_i_baza):
    cfg, conn = cfg_i_baza
    # Zgłoszenie w połowie grudnia. Zakończone miesiące do 10.02.2027: grudzień 2026 i styczeń 2027.
    # Luty kończy się 28.02, więc jeszcze nie jest zaległy.
    _zgloszenie(cfg, conn, data=date(2026, 12, 15))
    dzisiaj = date(2027, 2, 10)
    pozycje = _pozycje_ioss_w_skrzynce(cfg, conn, dzisiaj)
    assert [p.identyfikator for p in pozycje] == ["ioss:2026-12", "ioss:2027-01"]
    # Terminy liczone ręcznie: 31.01.2027 (niedziela) i 28.02.2027 (niedziela), bez przesunięcia (art. 138g ust. 3).
    assert [p.termin for p in pozycje] == [date(2027, 1, 31), date(2027, 2, 28)]
    uslugi_oss.potwierdz_brak_sprzedazy_ioss(
        conn, kontekst=_kontekst(), rok=2026, miesiac=12, potwierdzono=date(2027, 1, 2), dzisiaj=date(2027, 1, 2)
    )
    uslugi_oss.zloz_deklaracje_ioss(
        conn, kontekst=_kontekst(), rok=2026, miesiac=12, zlozono=date(2027, 1, 20), dzisiaj=dzisiaj
    )
    assert [p.identyfikator for p in _pozycje_ioss_w_skrzynce(cfg, conn, dzisiaj)] == ["ioss:2027-01"]


def test_skrzynka_ioss_zero_sprzedazy_nie_zdejmuje_pozycji(cfg_i_baza):
    cfg, conn = cfg_i_baza
    # Brak jakiejkolwiek sprzedaży IOSS: deklaracja zerowa też się składa (art. 138g ust. 1).
    _zgloszenie(cfg, conn, data=date(2027, 1, 15))
    assert conn.execute("SELECT COUNT(*) FROM pozycja_faktury_sprzedazy").fetchone()[0] == 0
    assert [p.identyfikator for p in _pozycje_ioss_w_skrzynce(cfg, conn, date(2027, 2, 10))] == ["ioss:2027-01"]


def test_zestawienie_ioss_nie_udaje_ewidencji_z_art_138h(cfg_i_baza):
    cfg, conn = cfg_i_baza
    _zgloszenie(cfg, conn)
    _zestawienie_marca(cfg, conn)
    tekst = uslugi_oss.wydruk_ewidencji_ioss(uslugi_oss.zestawienia_ioss(conn, 2027), 2027)
    assert tekst.startswith("Zestawienie IOSS za 2027 (pomocnicze, nie ewidencja z art. 138h")
    assert "zestawienie 03.2027, FR, stawka 20%: netto 50.00 EUR" in tekst
    # Brakujące pola z art. 63c ust. 2 rozporządzenia 282/2011 mają być wymienione wprost.
    assert "numeru zamówienia (art. 63c ust. 2 rozporządzenia 282/2011)" in tekst


def test_ioss_nie_wchodzi_do_progu_oss(cfg_i_baza):
    """Sprzedaż IOSS nie liczy się do progu 10 000 euro procedury OSS (rodzaje wsto i tbe)."""
    cfg, conn = cfg_i_baza
    _zgloszenie(cfg, conn)
    _zestawienie_marca(cfg, conn)
    stan = uslugi_oss.stan(conn, date(2027, 3, 31))
    assert stan.suma_biezacy_rok == Decimal("0")


# --- wiersz poleceń (CLI) ----------------------------------------------------------------------


def _oss(plik: Path, *argv: str) -> int:
    return main(["--config", str(plik), "oss", *argv])


def test_cli_ioss_zgloszenie_stan_deklaracja_zloz_ewidencja(plik_config: Path, capsys, monkeypatch):
    monkeypatch.setattr("eliczydlo.core.zegar.teraz", lambda: datetime(2027, 4, 20, 10, 0, tzinfo=timezone.utc))
    assert _oss(plik_config, "ioss-zgloszenie", "--numer-im", "IM123456789K", "--data", "2026-12-01") == 0
    assert "zgłoszenie z numerem IM IM123456789K od 2026-12-01 zapisane" in capsys.readouterr().out

    assert _oss(plik_config, "kurs-ebc", "--dzien", "2026-10-01", "--kurs", "4,20", "--zrodlo", "test: EBC") == 0
    capsys.readouterr()

    assert _oss(plik_config, "ioss-stan", "--na-dzien", "2027-03-31") == 0
    stan = capsys.readouterr().out
    assert "Zgłoszenie IOSS: numer IM IM123456789K, od 2026-12-01" in stan
    assert "Próg IOSS na 2027: 630 zł" in stan

    assert _oss(
        plik_config, "ioss-zestawienie-dodaj", "--rok", "2027", "--miesiac", "3",
        "--kraj", "DE", "--stawka", "19", "--netto", "120,00", "--waluta", "EUR",
    ) == 0
    capsys.readouterr()

    assert _oss(plik_config, "ioss-deklaracja", "--rok", "2027", "--miesiac", "3") == 0
    dekl = capsys.readouterr().out
    assert "Termin złożenia: 2027-04-30" in dekl
    assert "  DE, stawka 19%: netto 120.00 EUR, VAT 22.80 EUR" in dekl
    assert "Kwota podatku należnego ogółem: 22.80 EUR." in dekl

    assert _oss(plik_config, "ioss-zloz", "--rok", "2027", "--miesiac", "3", "--zlozono", "2027-04-20") == 0
    assert "Złożenie VIOSS-DO odnotowane" in capsys.readouterr().out

    assert _oss(plik_config, "ioss-ewidencja", "--rok", "2027") == 0
    assert "zestawienie 03.2027, DE, stawka 19%: netto 120.00 EUR" in capsys.readouterr().out


def test_cli_ioss_zla_data_i_miesiac_odmowa_bez_zapisu(plik_config: Path, capsys):
    assert _oss(plik_config, "ioss-zgloszenie", "--numer-im", "IM123456789K", "--data", "01.12.2026") == 1
    assert "RRRR-MM-DD" in capsys.readouterr().out
    with pytest.raises(SystemExit):  # argparse odrzuca miesiąc spoza 1-12 przed handlerem
        _oss(plik_config, "ioss-deklaracja", "--rok", "2027", "--miesiac", "13")


# --- zestawienie miesięczne: sprzedaż wpisywana z miesiąca ----------------------------------


def _zestawienie(
    cfg,
    conn,
    *,
    rok: int = 2027,
    miesiac: int = 3,
    kraj: str = "DE",
    stawka: str = "19",
    netto: str = "300.00",
    waluta: str = "EUR",
    kurs: str | None = None,
) -> int:
    return uslugi_oss.zapisz_zestawienie_ioss(
        cfg, conn,
        kontekst=_kontekst(),
        rok=rok,
        miesiac=miesiac,
        kraj=kraj,
        stawka_panstwa=stawka,
        netto=netto,
        waluta=waluta,
        kurs_pln=kurs,
    )


def test_deklaracja_ioss_pusty_miesiac_to_odmowa_bez_potwierdzenia(cfg_i_baza):
    cfg, conn = cfg_i_baza
    _zgloszenie(cfg, conn)
    with pytest.raises(OssError) as blad:
        uslugi_oss.deklaracja_ioss(conn, 2027, 3)
    assert blad.value.kod == "ioss.brak_zestawienia"
    assert "nie składa deklaracji zerowej" in str(blad.value)


def test_brak_sprzedazy_potwierdzony_po_koncu_miesiaca_daje_deklaracje_zerowa(cfg_i_baza):
    cfg, conn = cfg_i_baza
    _zgloszenie(cfg, conn)
    with pytest.raises(OssError) as blad:
        uslugi_oss.potwierdz_brak_sprzedazy_ioss(
            conn, kontekst=_kontekst(), rok=2027, miesiac=3, potwierdzono=date(2027, 3, 30),
            dzisiaj=date(2027, 3, 30),
        )
    assert blad.value.kod == "ioss.za_wczesnie"
    uslugi_oss.potwierdz_brak_sprzedazy_ioss(
        conn, kontekst=_kontekst(), rok=2027, miesiac=3, potwierdzono=date(2027, 4, 2),
        dzisiaj=date(2027, 4, 2),
    )
    dekl = uslugi_oss.deklaracja_ioss(conn, 2027, 3)
    assert dekl.wiersze == ()
    assert dekl.vat_ogolem == Decimal("0")
    tekst = uslugi_oss.wydruk_deklaracji_ioss(
        dekl, NIP_SPRZEDAWCY, terminarz_model.termin_ioss(2027, 3).data
    )
    assert "potwierdzony przez podatnika: deklaracja zerowa." in tekst


def test_brak_sprzedazy_liczy_dzisiaj_z_zegaru_a_nie_z_formularza(cfg_i_baza):
    cfg, conn = cfg_i_baza
    _zgloszenie(cfg, conn)
    # Zegar w połowie marca: wpisane 31.03 nie wystarcza, bo sprzedaż z ostatniego dnia należy do marca.
    with pytest.raises(OssError) as blad:
        uslugi_oss.potwierdz_brak_sprzedazy_ioss(
            conn, kontekst=_kontekst(), rok=2027, miesiac=3, potwierdzono=date(2027, 3, 31),
            dzisiaj=date(2027, 3, 5),
        )
    assert blad.value.kod == "ioss.za_wczesnie"
    # Dzień potwierdzenia nie może być z przyszłości ani być ostatnim dniem miesiąca.
    with pytest.raises(OssError) as blad:
        uslugi_oss.potwierdz_brak_sprzedazy_ioss(
            conn, kontekst=_kontekst(), rok=2027, miesiac=3, potwierdzono=date(2027, 4, 3),
            dzisiaj=date(2027, 4, 2),
        )
    assert blad.value.kod == "ioss.data_potwierdzenia"
    with pytest.raises(OssError) as blad:
        uslugi_oss.potwierdz_brak_sprzedazy_ioss(
            conn, kontekst=_kontekst(), rok=2027, miesiac=3, potwierdzono=date(2027, 3, 31),
            dzisiaj=date(2027, 4, 2),
        )
    assert blad.value.kod == "ioss.data_potwierdzenia"
    assert uslugi_oss.brak_sprzedazy_ioss(conn, 2027, 3) is None


def test_deklaracja_ioss_sumuje_wpisy_zestawienia_per_kraj_i_stawke(cfg_i_baza):
    cfg, conn = cfg_i_baza
    _zgloszenie(cfg, conn)
    _zestawienie(cfg, conn, kraj="DE", stawka="19", netto="120.00")
    _zestawienie(cfg, conn, kraj="DE", stawka="19", netto="80.00")
    _zestawienie(cfg, conn, kraj="FR", stawka="20", netto="50.50")
    dekl = uslugi_oss.deklaracja_ioss(conn, 2027, 3)
    # DE 19 %: 120,00 i 80,00 to 200,00 EUR, VAT 38,00. FR 20 %: 50,50 EUR, VAT 10,10.
    assert dekl.wiersze == (
        sprzedaz.WierszDeklaracji("DE", Decimal("19"), Decimal("200.00"), Decimal("38.00")),
        sprzedaz.WierszDeklaracji("FR", Decimal("20"), Decimal("50.50"), Decimal("10.10")),
    )
    assert dekl.kurs_pln is None


def test_zestawienie_w_zlotych_przelicza_kursem_z_ebc_i_wpisu(cfg_i_baza):
    cfg, conn = cfg_i_baza
    _zgloszenie(cfg, conn)
    _kurs_ebc_dnia(conn, date(2027, 3, 31), "4,25")
    _zestawienie(cfg, conn, netto="1000.00", waluta="PLN", kurs="4,25")
    dekl = uslugi_oss.deklaracja_ioss(conn, 2027, 3)
    # 1000 zł / 4,25 = 235,294117… euro, VAT 19 % = 44,705882… euro; zaokrąglenie raz na grupę.
    assert dekl.wiersze == (sprzedaz.WierszDeklaracji("DE", Decimal("19"), Decimal("235.29"), Decimal("44.71")),)
    assert dekl.kurs_pln == Decimal("4.25")


def test_zestawienie_w_zlotych_bez_kursu_ebc_w_tabeli_to_odmowa(cfg_i_baza):
    # Brak kursu EBC nie wolno pominąć po cichu: wpis w złotych bez porownania z EBC to widoczna odmowa.
    cfg, conn = cfg_i_baza
    _zgloszenie(cfg, conn)
    _zestawienie(cfg, conn, netto="1000.00", waluta="PLN", kurs="4,25")
    with pytest.raises(OssError) as blad:
        uslugi_oss.deklaracja_ioss(conn, 2027, 3)
    assert blad.value.kod == "oss.brak_kursu_ebc"
    assert "2027-03-31" in str(blad.value)
    # 31.03.2027 to środa, dzień publikacji EBC: kurs z 1.04 (art. 138g ust. 7) go nie zastępuje.
    _kurs_ebc_dnia(conn, date(2027, 4, 1), "4,25")
    with pytest.raises(OssError) as blad:
        uslugi_oss.deklaracja_ioss(conn, 2027, 3)
    assert blad.value.kod == "oss.brak_kursu_ebc"
    _kurs_ebc_dnia(conn, date(2027, 3, 31), "4,25")
    dekl = uslugi_oss.deklaracja_ioss(conn, 2027, 3)
    assert dekl.kurs_ebc_dzien == date(2027, 3, 31)
    assert dekl.kurs_pln == Decimal("4.25")


@pytest.mark.parametrize(
    ("po", "oczekiwany"),
    [
        # 31.07.2027 to sobota, 1.08 niedziela: EBC publikuje 2.08 (poniedziałek).
        (date(2027, 7, 31), date(2027, 8, 2)),
        # 30.04.2028 to niedziela, 1.05 to dzień wolny TARGET: pierwszy dzień publikacji to 2.05.
        (date(2028, 4, 30), date(2028, 5, 2)),
        # Wielkanoc 28.03.2027: Wielki Piątek 26.03 i Poniedziałek Wielkanocny 29.03 nie są dniami publikacji.
        (date(2027, 3, 25), date(2027, 3, 30)),
        # 25 i 26.12 to dni wolne TARGET, 25.12.2027 sobota, 26.12 niedziela.
        (date(2027, 12, 24), date(2027, 12, 27)),
        # 1.01.2028 to sobota, 2.01 niedziela: przez zmianę roku do 3.01.
        (date(2027, 12, 31), date(2028, 1, 3)),
        (date(2027, 3, 31), date(2027, 4, 1)),
    ],
)
def test_pierwszy_dzien_publikacji_ebc_po_weekendzie_i_swiecie_target(po, oczekiwany):
    assert oss_model.pierwszy_dzien_publikacji_ebc_po(po) == oczekiwany


def test_deklaracja_ioss_w_zlotych_z_kursu_po_weekendzie_konca_miesiaca(cfg_i_baza):
    # Lipiec 2027: 31.07 to sobota, 1.08 niedziela. Kurs wpisany w niedzielę nie zastępuje kursu z 2.08.
    cfg, conn = cfg_i_baza
    _zgloszenie(cfg, conn)
    _zestawienie(cfg, conn, rok=2027, miesiac=7, netto="1000.00", waluta="PLN", kurs="4,25")
    _kurs_ebc_dnia(conn, date(2027, 8, 1), "9,99")
    with pytest.raises(OssError) as blad:
        uslugi_oss.deklaracja_ioss(conn, 2027, 7)
    assert blad.value.kod == "oss.brak_kursu_ebc"
    assert "2027-08-02" in str(blad.value)
    _kurs_ebc_dnia(conn, date(2027, 8, 2), "4,25")
    dekl = uslugi_oss.deklaracja_ioss(conn, 2027, 7)
    # 1000 zł / 4,25 = 235,29 EUR netto, VAT 19 % = 44,71 EUR; kurs z 2.08, nie z 31.07.
    assert dekl.kurs_ebc_dzien == date(2027, 8, 2)
    assert dekl.kurs_pln == Decimal("4.25")
    assert dekl.wiersze == (sprzedaz.WierszDeklaracji("DE", Decimal("19"), Decimal("235.29"), Decimal("44.71")),)


def test_kurs_wpisow_zgodny_z_ebc_z_konca_miesiaca(cfg_i_baza):
    cfg, conn = cfg_i_baza
    _zgloszenie(cfg, conn)
    _zestawienie(cfg, conn, netto="1000.00", waluta="PLN", kurs="4,25")
    _kurs_ebc_dnia(conn, date(2027, 3, 31), "4,30")
    with pytest.raises(OssError) as blad:
        uslugi_oss.deklaracja_ioss(conn, 2027, 3)
    assert blad.value.kod == "ioss.kurs_nie_zgadza_sie_z_ebc"


def test_zwolniony_z_vat_nie_zglosi_ioss_od_1_stycznia_2027(cfg_i_baza):
    # Art. 138b ust. 1a ustawy o VAT: od 1.01.2027 zwolniony z art. 113 nie korzysta z procedury importu.
    # Zgłoszenie datowane na 2026 rok to nadal zgłoszenie za 2026 i przechodzi.
    cfg, conn = cfg_i_baza
    _profil_zwolniony(conn, od=date(2026, 1, 1))
    with pytest.raises(OssError) as blad:
        _zgloszenie(cfg, conn, data=date(2027, 1, 4))
    assert blad.value.kod == "ioss.zwolnienie_art_113"
    assert conn.execute("SELECT COUNT(*) FROM ioss_rejestracja").fetchone()[0] == 0
    _zgloszenie(cfg, conn, data=date(2026, 12, 1))
    assert sprzedaz.zgloszenie_ioss(conn) is not None


def test_zwolniony_z_vat_nie_wpisze_sprzedazy_ioss_od_stycznia_2027(cfg_i_baza):
    cfg, conn = cfg_i_baza
    _zgloszenie(cfg, conn)
    _profil_zwolniony(conn, od=date(2026, 1, 1))
    with pytest.raises(OssError) as blad:
        _zestawienie(cfg, conn, rok=2027, miesiac=1, netto="100.00")
    assert blad.value.kod == "ioss.zwolnienie_art_113"
    assert conn.execute("SELECT COUNT(*) FROM ioss_zestawienie").fetchone()[0] == 0
    _zestawienie(cfg, conn, rok=2026, miesiac=12, netto="100.00")


def _profil_niezarejestrowany(conn: sqlite3.Connection, od: date) -> None:
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=od,
        forma_opodatkowania="skala",
        status_vat="niezarejestrowany",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="2213",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Testowo",
    )


def test_niezarejestrowany_nie_zglosi_ioss_z_data_1_lutego_2027(cfg_i_baza):
    # Status „niezarejestrowany” to brak VAT-R przy zwolnieniu z art. 113 (program czyta go jak „zwolniony”,
    # por. limit zwolnienia). Od 1.01.2027 art. 138b ust. 1a nie daje procedury importu, więc zgłoszenie
    # datowane 1.02.2027 jest odmową i nie zapisuje rejestracji. Zgłoszenie za 2026 nadal przechodzi.
    cfg, conn = cfg_i_baza
    _profil_niezarejestrowany(conn, od=date(2026, 1, 1))
    with pytest.raises(OssError) as blad:
        _zgloszenie(cfg, conn, data=date(2027, 2, 1))
    assert blad.value.kod == "ioss.zwolnienie_art_113"
    assert conn.execute("SELECT COUNT(*) FROM ioss_rejestracja").fetchone()[0] == 0
    _zgloszenie(cfg, conn, data=date(2026, 12, 1))
    assert sprzedaz.zgloszenie_ioss(conn) is not None


def test_niezarejestrowany_nie_wpisze_sprzedazy_ioss_od_stycznia_2027(cfg_i_baza):
    cfg, conn = cfg_i_baza
    _zgloszenie(cfg, conn)
    _profil_niezarejestrowany(conn, od=date(2026, 1, 1))
    with pytest.raises(OssError) as blad:
        _zestawienie(cfg, conn, rok=2027, miesiac=1, netto="100.00")
    assert blad.value.kod == "ioss.zwolnienie_art_113"
    assert conn.execute("SELECT COUNT(*) FROM ioss_zestawienie").fetchone()[0] == 0
    _zestawienie(cfg, conn, rok=2026, miesiac=12, netto="100.00")


def test_od_2027_czynny_po_zwolnieniu_wpis_sprzedazy_dozwolony(cfg_i_baza):
    cfg, conn = cfg_i_baza
    _zgloszenie(cfg, conn)
    _profil_zwolniony(conn, od=date(2026, 1, 1), do=date(2026, 12, 31))
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2027, 1, 1),
        forma_opodatkowania="skala",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="2213",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Testowo",
        wylaczenia_art113=(),
    )
    _zestawienie(cfg, conn, rok=2027, miesiac=1, netto="100.00")
    assert conn.execute("SELECT COUNT(*) FROM ioss_zestawienie").fetchone()[0] == 1


def test_rozne_kursy_w_jednym_miesiacu_to_odmowa(cfg_i_baza):
    cfg, conn = cfg_i_baza
    _zgloszenie(cfg, conn)
    _zestawienie(cfg, conn, netto="100.00", waluta="PLN", kurs="4,25")
    _zestawienie(cfg, conn, kraj="FR", netto="100.00", waluta="PLN", kurs="4,20")
    with pytest.raises(OssError) as blad:
        uslugi_oss.deklaracja_ioss(conn, 2027, 3)
    assert blad.value.kod == "ioss.kurs_niespojny"


@pytest.mark.parametrize(
    ("wpis", "kod"),
    [
        ({"kraj": "US"}, "ioss.kraj"),
        ({"stawka": "0"}, "ioss.stawka"),
        ({"netto": "0"}, "ioss.netto"),
        ({"netto": "10.555"}, "ioss.netto"),
        ({"waluta": "USD"}, "ioss.waluta"),
        ({"waluta": "PLN"}, "ioss.kurs"),
        ({"waluta": "EUR", "kurs": "4,25"}, "ioss.kurs_zbedny"),
    ],
)
def test_wpis_zestawienia_odmowa_przed_zapisem(cfg_i_baza, wpis, kod):
    cfg, conn = cfg_i_baza
    _zgloszenie(cfg, conn)
    with pytest.raises(OssError) as blad:
        _zestawienie(cfg, conn, **wpis)
    assert blad.value.kod == kod
    assert conn.execute("SELECT COUNT(*) FROM ioss_zestawienie").fetchone()[0] == 0


def test_zestawienie_importu_do_polski_wchodzi_do_deklaracji(cfg_i_baza):
    # Procedura importu obejmuje konsumenta w Polsce (art. 138b ust. 2): wpis PL idzie w VIOSS-DO, nie na fakturze krajowej.
    cfg, conn = cfg_i_baza
    _zgloszenie(cfg, conn)
    _zestawienie(cfg, conn, kraj="DE", stawka="19", netto="3000.00")
    _zestawienie(cfg, conn, kraj="PL", stawka="23", netto="5000.00")
    dekl = uslugi_oss.deklaracja_ioss(conn, 2027, 3)
    # DE: 3000 EUR x 19 % = 570,00 EUR VAT. PL: 5000 EUR x 23 % = 1150,00 EUR VAT. Liczone ręcznie.
    assert dekl.wiersze == (
        sprzedaz.WierszDeklaracji("DE", Decimal("19"), Decimal("3000.00"), Decimal("570.00")),
        sprzedaz.WierszDeklaracji("PL", Decimal("23"), Decimal("5000.00"), Decimal("1150.00")),
    )
    assert dekl.vat_ogolem == Decimal("1720.00")


def test_wpis_zestawienia_zla_liczba_to_nieprawidlowe_dane(cfg_i_baza):
    cfg, conn = cfg_i_baza
    _zgloszenie(cfg, conn)
    with pytest.raises(NieprawidloweDaneError, match="stawka_panstwa"):
        _zestawienie(cfg, conn, stawka="abc")


def test_zestawienie_bez_zgloszenia_i_przed_jego_dniem_odmowa(cfg_i_baza):
    cfg, conn = cfg_i_baza
    with pytest.raises(OssError) as blad:
        _zestawienie(cfg, conn)
    assert blad.value.kod == "ioss.brak_zgloszenia"
    _zgloszenie(cfg, conn, data=date(2027, 3, 1))
    with pytest.raises(OssError) as blad:
        _zestawienie(cfg, conn, miesiac=2)
    assert blad.value.kod == "ioss.przed_zgloszeniem"
    # Marzec zawiera 1.03.2027, więc wpis za marzec mieści się w numerze IM.
    _zestawienie(cfg, conn, miesiac=3)
    assert len(uslugi_oss.zestawienia_ioss(conn, 2027, 3)) == 1


def test_usun_wpis_i_blokada_po_zlozeniu_viosdo(cfg_i_baza):
    cfg, conn = cfg_i_baza
    _zgloszenie(cfg, conn)
    wpis_id = _zestawienie(cfg, conn)
    uslugi_oss.usun_zestawienie_ioss(
            conn,
            kontekst=_kontekst(),
            id_wpisu=wpis_id,
            pokazany_opis=uslugi_oss.opis_wpisu_zestawienia_ioss(conn, id_wpisu=wpis_id),
        )
    assert uslugi_oss.zestawienia_ioss(conn, 2027, 3) == ()
    with pytest.raises(OssError) as blad:
        uslugi_oss.usun_zestawienie_ioss(
            conn,
            kontekst=_kontekst(),
            id_wpisu=wpis_id,
            pokazany_opis=uslugi_oss.opis_wpisu_zestawienia_ioss(conn, id_wpisu=wpis_id),
        )
    assert blad.value.kod == "ioss.brak_wpisu"
    wpis_id = _zestawienie(cfg, conn)
    uslugi_oss.zloz_deklaracje_ioss(
        conn, kontekst=_kontekst(), rok=2027, miesiac=3, zlozono=date(2027, 4, 20), dzisiaj=date(2027, 4, 20)
    )
    with pytest.raises(OssError) as blad:
        _zestawienie(cfg, conn, netto="5.00")
    assert blad.value.kod == "ioss.okres_zlozony"
    with pytest.raises(OssError) as blad:
        uslugi_oss.usun_zestawienie_ioss(
            conn,
            kontekst=_kontekst(),
            id_wpisu=wpis_id,
            pokazany_opis=uslugi_oss.opis_wpisu_zestawienia_ioss(conn, id_wpisu=wpis_id),
        )
    assert blad.value.kod == "ioss.okres_zlozony"
    assert len(uslugi_oss.zestawienia_ioss(conn, 2027, 3)) == 1


def test_usuniety_wpis_zestawienia_zostawia_slad_z_pelnymi_danymi(cfg_i_baza):
    # Wpis znika z zestawienia, więc dziennik musi zapamiętać kraj, stawkę, netto i walutę (ślad po sprzedaży).
    cfg, conn = cfg_i_baza
    _zgloszenie(cfg, conn)
    wpis_id = _zestawienie(cfg, conn, kraj="DE", stawka="19", netto="3000.00")
    uslugi_oss.usun_zestawienie_ioss(
        conn,
        kontekst=kontekst_testowy(),
        id_wpisu=wpis_id,
        pokazany_opis=uslugi_oss.opis_wpisu_zestawienia_ioss(conn, id_wpisu=wpis_id),
    )
    assert conn.execute("SELECT COUNT(*) FROM ioss_zestawienie").fetchone()[0] == 0
    slady = conn.execute(
        "SELECT dane_przed FROM dziennik_zdarzen WHERE operacja = 'ioss_zestawienie_usuniete' AND encja_id = ?",
        (wpis_id,),
    ).fetchall()
    assert len(slady) == 1
    assert "DE" in slady[0][0] and "3000.00" in slady[0][0] and "19" in slady[0][0]


def test_opis_wpisu_zestawienia_podaje_miesiac_kraj_stawke_i_netto(cfg_i_baza):
    """Opis pokazywany przed usunięciem: numer, miesiąc MM.RRRR, kraj, stawka i netto z walutą.
    Rachunek: wpis za marzec 2027, DE, stawka 19, netto 3000,00 EUR (dane fikcyjne); napis ma te same liczby.
    MUTACJA: zamień `wpis.miesiac` na `wpis.rok` w opisie — test czerwienieje."""
    cfg, conn = cfg_i_baza
    _zgloszenie(cfg, conn)
    wpis_id = _zestawienie(cfg, conn, miesiac=3, kraj="DE", stawka="19", netto="3000.00", waluta="EUR")
    assert uslugi_oss.opis_wpisu_zestawienia_ioss(conn, id_wpisu=wpis_id) == (
        f"wpis nr {wpis_id}: 03.2027, DE, stawka 19, netto 3000.00 EUR"
    )
    # Opis nie zmienia wpisu: odczyt przed potwierdzeniem zostawia zestawienie bez zmian.
    assert len(uslugi_oss.zestawienia_ioss(conn, 2027, 3)) == 1


def test_opis_brakujacego_wpisu_zestawienia_to_odmowa(cfg_i_baza):
    """Brak wpisu o numerze to odmowa z kodem, a nie pusty opis, który okno zatwierdziłoby."""
    cfg, conn = cfg_i_baza
    _zgloszenie(cfg, conn)
    with pytest.raises(OssError) as blad:
        uslugi_oss.opis_wpisu_zestawienia_ioss(conn, id_wpisu=999)
    assert blad.value.kod == "ioss.brak_wpisu"


def test_usuniecie_z_innym_opisem_odmawia_przed_usunieciem(cfg_i_baza):
    """Usługa porównuje pokazany opis z bieżącym wpisem: gdy opis się nie zgadza, wpis zostaje.
    Ręcznie: wpis 3.2027 DE, stawka 19, netto 3000,00 EUR; pokazany opis mówi PL, więc nie pasuje.
    MUTACJA: usuń porównanie opisów z `usun_zestawienie_ioss` — test czerwienieje."""
    cfg, conn = cfg_i_baza
    _zgloszenie(cfg, conn)
    wpis_id = _zestawienie(cfg, conn, miesiac=3, kraj="DE", stawka="19", netto="3000.00", waluta="EUR")
    with pytest.raises(OssError) as blad:
        uslugi_oss.usun_zestawienie_ioss(
            conn,
            kontekst=_kontekst(),
            id_wpisu=wpis_id,
            pokazany_opis=f"wpis nr {wpis_id}: 03.2027, PL, stawka 19, netto 3000.00 EUR",
        )
    assert blad.value.kod == "ioss.opis_sie_zmienil"
    assert len(uslugi_oss.zestawienia_ioss(conn, 2027, 3)) == 1


def test_wpis_i_potwierdzenie_braku_sprzedazy_wykluczaja_sie(cfg_i_baza):
    cfg, conn = cfg_i_baza
    _zgloszenie(cfg, conn)
    _zestawienie(cfg, conn)
    with pytest.raises(OssError) as blad:
        uslugi_oss.potwierdz_brak_sprzedazy_ioss(
            conn, kontekst=_kontekst(), rok=2027, miesiac=3, potwierdzono=date(2027, 4, 2),
            dzisiaj=date(2027, 4, 2),
        )
    assert blad.value.kod == "ioss.sa_wpisy"
    uslugi_oss.potwierdz_brak_sprzedazy_ioss(
        conn, kontekst=_kontekst(), rok=2027, miesiac=4, potwierdzono=date(2027, 5, 2),
        dzisiaj=date(2027, 5, 2),
    )
    with pytest.raises(OssError) as blad:
        _zestawienie(cfg, conn, miesiac=4)
    assert blad.value.kod == "ioss.potwierdzony_brak"


def test_faktura_ioss_z_dawnej_wersji_nie_wchodzi_do_deklaracji(cfg_i_baza):
    # Wiersz z wersji sprzed odmowy zostaje w bazie, ale deklaracja czyta tylko zestawienie: bez wpisu to odmowa,
    # a nie zero z faktury. Potwierdzenie braku sprzedaży też nie widzi takiego wiersza.
    cfg, conn = cfg_i_baza
    _zgloszenie(cfg, conn)
    _ioss_eur(conn, 1, data="2027-03-10", netto="120.00")
    with pytest.raises(OssError) as blad:
        uslugi_oss.deklaracja_ioss(conn, 2027, 3)
    assert blad.value.kod == "ioss.brak_zestawienia"
    assert uslugi_oss.zestawienia_ioss(conn, 2027, 3) == ()
    uslugi_oss.potwierdz_brak_sprzedazy_ioss(
        conn, kontekst=_kontekst(), rok=2027, miesiac=3, potwierdzono=date(2027, 4, 2), dzisiaj=date(2027, 4, 2),
    )
    assert uslugi_oss.brak_sprzedazy_ioss(conn, 2027, 3) == date(2027, 4, 2)


def test_cofnij_brak_sprzedazy_otwiera_wpis_i_deklaracja_liczy_kwote(cfg_i_baza):
    cfg, conn = cfg_i_baza
    _zgloszenie(cfg, conn)
    uslugi_oss.potwierdz_brak_sprzedazy_ioss(
        conn, kontekst=_kontekst(), rok=2027, miesiac=3, potwierdzono=date(2027, 4, 2), dzisiaj=date(2027, 4, 2)
    )
    uslugi_oss.cofnij_brak_sprzedazy_ioss(conn, kontekst=_kontekst(), rok=2027, miesiac=3)
    assert uslugi_oss.brak_sprzedazy_ioss(conn, 2027, 3) is None
    _zestawienie(cfg, conn, netto="1000.00")
    dekl = uslugi_oss.deklaracja_ioss(conn, 2027, 3)
    # 1000 EUR netto x 19 % = 190,00 EUR VAT, liczone ręcznie.
    assert dekl.wiersze == (sprzedaz.WierszDeklaracji("DE", Decimal("19"), Decimal("1000.00"), Decimal("190.00")),)


def test_cofniecie_zostawia_slad_w_dzienniku(cfg_i_baza):
    cfg, conn = cfg_i_baza
    _zgloszenie(cfg, conn)
    uslugi_oss.potwierdz_brak_sprzedazy_ioss(
        conn, kontekst=_kontekst(), rok=2027, miesiac=3, potwierdzono=date(2027, 4, 2), dzisiaj=date(2027, 4, 2)
    )
    uslugi_oss.cofnij_brak_sprzedazy_ioss(conn, kontekst=_kontekst(), rok=2027, miesiac=3)
    wiersze = conn.execute(
        "SELECT operacja, dane_przed FROM dziennik_zdarzen WHERE encja = 'ioss_brak_sprzedazy'"
    ).fetchall()
    assert len(wiersze) == 1
    assert wiersze[0][0] == "ioss_brak_sprzedazy_cofnij"
    assert "2027-04-02" in wiersze[0][1]


def test_cofniecie_odmawia_bez_potwierdzenia_i_po_zlozeniu_viosdo(cfg_i_baza):
    cfg, conn = cfg_i_baza
    _zgloszenie(cfg, conn)
    with pytest.raises(OssError) as blad:
        uslugi_oss.cofnij_brak_sprzedazy_ioss(conn, kontekst=_kontekst(), rok=2027, miesiac=3)
    assert blad.value.kod == "ioss.brak_potwierdzenia"
    uslugi_oss.potwierdz_brak_sprzedazy_ioss(
        conn, kontekst=_kontekst(), rok=2027, miesiac=3, potwierdzono=date(2027, 4, 2), dzisiaj=date(2027, 4, 2)
    )
    uslugi_oss.zloz_deklaracje_ioss(
        conn, kontekst=_kontekst(), rok=2027, miesiac=3, zlozono=date(2027, 4, 20), dzisiaj=date(2027, 4, 20)
    )
    with pytest.raises(OssError) as blad:
        uslugi_oss.cofnij_brak_sprzedazy_ioss(conn, kontekst=_kontekst(), rok=2027, miesiac=3)
    assert blad.value.kod == "ioss.okres_zlozony"
    assert uslugi_oss.brak_sprzedazy_ioss(conn, 2027, 3) == date(2027, 4, 2)


def test_skrzynka_ioss_mowi_czego_brakuje_w_miesiacu(cfg_i_baza):
    cfg, conn = cfg_i_baza
    _zgloszenie(cfg, conn, data=date(2026, 12, 15))
    _zestawienie(cfg, conn, rok=2026, miesiac=12)
    pozycje = {p.identyfikator: p for p in _pozycje_ioss_w_skrzynce(cfg, conn, date(2027, 2, 10))}
    assert set(pozycje) == {"ioss:2026-12", "ioss:2027-01"}
    assert "nie jest odnotowana jako złożona" in pozycje["ioss:2026-12"].zdanie
    assert "nie ma zestawienia sprzedaży IOSS" in pozycje["ioss:2027-01"].zdanie
    assert "ioss-brak-sprzedazy" in pozycje["ioss:2027-01"].naprawa


def test_cli_ioss_brak_sprzedazy_cofnij_przywraca_wpis(plik_config: Path, capsys, monkeypatch):
    monkeypatch.setattr("eliczydlo.core.zegar.teraz", lambda: datetime(2027, 4, 2, 10, 0, tzinfo=timezone.utc))
    assert _oss(plik_config, "ioss-zgloszenie", "--numer-im", "IM123456789K", "--data", "2026-12-01") == 0
    assert _oss(
        plik_config, "ioss-brak-sprzedazy", "--rok", "2027", "--miesiac", "3", "--potwierdzono", "2027-04-02",
    ) == 0
    capsys.readouterr()
    assert _oss(plik_config, "ioss-brak-sprzedazy-cofnij", "--rok", "2027", "--miesiac", "3") == 0
    assert "Potwierdzenie braku sprzedaży IOSS za 03.2027 cofnięte." in capsys.readouterr().out
    assert _oss(plik_config, "ioss-deklaracja", "--rok", "2027", "--miesiac", "3") == 1
    assert "Brak wpisów IOSS za 03.2027" in capsys.readouterr().out


def test_cli_ioss_brak_sprzedazy_pyta_zegar_programu(plik_config: Path, capsys, monkeypatch):
    monkeypatch.setattr("eliczydlo.core.zegar.teraz", lambda: datetime(2027, 3, 5, 10, 0, tzinfo=timezone.utc))
    assert _oss(plik_config, "ioss-zgloszenie", "--numer-im", "IM123456789K", "--data", "2026-12-01") == 0
    capsys.readouterr()
    assert _oss(
        plik_config, "ioss-brak-sprzedazy", "--rok", "2027", "--miesiac", "3", "--potwierdzono", "2027-03-31",
    ) == 1
    assert "dopiero po końcu miesiąca" in capsys.readouterr().out


def test_cli_ioss_zestawienie_lista_usun_i_brak_sprzedazy(plik_config: Path, capsys, monkeypatch):
    # Zegar programu w dniu po końcu marca: potwierdzenie 02.04.2027 jest z przeszłości dopiero w kwietniu.
    monkeypatch.setattr("eliczydlo.core.zegar.teraz", lambda: datetime(2027, 4, 2, 10, 0, tzinfo=timezone.utc))
    assert _oss(plik_config, "ioss-zgloszenie", "--numer-im", "IM123456789K", "--data", "2026-12-01") == 0
    capsys.readouterr()
    assert _oss(plik_config, "ioss-deklaracja", "--rok", "2027", "--miesiac", "3") == 1
    assert "Brak wpisów IOSS za 03.2027" in capsys.readouterr().out
    assert _oss(
        plik_config, "ioss-zestawienie-dodaj", "--rok", "2027", "--miesiac", "3",
        "--kraj", "DE", "--stawka", "19", "--netto", "120,00", "--waluta", "EUR",
    ) == 0
    assert "wpis nr 1 za 03.2027 zapisany" in capsys.readouterr().out
    assert _oss(plik_config, "ioss-zestawienie-lista", "--rok", "2027", "--miesiac", "3") == 0
    assert "  nr 1: DE, stawka 19%: netto 120.00 EUR" in capsys.readouterr().out
    assert _oss(plik_config, "ioss-ewidencja", "--rok", "2027") == 0
    assert "zestawienie 03.2027, DE, stawka 19%: netto 120.00 EUR" in capsys.readouterr().out
    assert _oss(plik_config, "ioss-zestawienie-usun", "--id", "1") == 0
    assert "wpis nr 1 usunięty" in capsys.readouterr().out
    assert _oss(
        plik_config, "ioss-brak-sprzedazy", "--rok", "2027", "--miesiac", "3",
        "--potwierdzono", "2027-04-02",
    ) == 0
    assert "Brak sprzedaży IOSS za 03.2027 potwierdzony 2027-04-02." in capsys.readouterr().out
    assert _oss(plik_config, "ioss-deklaracja", "--rok", "2027", "--miesiac", "3") == 0
    dekl = capsys.readouterr().out
    assert "deklaracja zerowa" in dekl
    assert "Kwota podatku należnego ogółem: 0.00 EUR." in dekl


def test_po_zakonczeniu_ioss_karty_przestaja_dochodzic(cfg_i_baza):
    """Zgłoszenie IOSS od 1.03.2027, zakończenie 31.05.2027, dzisiaj 1.08.2027. Karty deklaracji za marzec, kwiecień i maj
    (zakończone, bez złożenia), a za czerwiec i lipiec już nie, bo identyfikacja się skończyła. Liczby: 3 miesiące
    z zakończonych od 03.2027 do 07.2027 minus 2 po zakończeniu (06 i 07). Przed zmianą nie ma daty końca w rejestracji,
    więc karty za 06 i 07 też są, a zapis daty kończy się błędem braku funkcji."""
    cfg, conn = cfg_i_baza
    _zgloszenie(cfg, conn, data=date(2027, 3, 1))
    uslugi_oss.zapisz_date_zakonczenia_ioss(
        conn, kontekst=_kontekst(), data_zakonczenia=date(2027, 5, 31)
    )

    identyfikatory = [p.identyfikator for p in _pozycje_ioss_w_skrzynce(cfg, conn, date(2027, 8, 1))]

    assert identyfikatory == ["ioss:2027-03", "ioss:2027-04", "ioss:2027-05"]

def test_koniec_w_polowie_miesiaca_zostawia_jego_karte_i_wpis(cfg_i_baza):
    """Zgłoszenie IOSS 1.03.2027, koniec identyfikacji 15.05.2027 (nie ostatni dzień miesiąca), dzisiaj 1.08.2027.
    Maj jest miesiącem zakończenia, więc identyfikacja w nim trwała: karta za 05.2027 zostaje i wpis sprzedaży za
    maj przechodzi. Odpada dopiero czerwiec. Ręcznie: zakończone miesiące od 03.2027 do 07.2027 to 03, 04, 05, 06, 07;
    po miesiącu zakończenia (maj) zostają 06 i 07, więc wynik to 03, 04, 05 (bez 06 i 07).
    Na starym kodzie 15.05 < 31.05 i ostatni dzień maja jest później niż koniec, więc maj wypada: karta za 05 znika,
    a wpis za maj pada na `ioss.miesiac_po_zakonczeniu`."""
    cfg, conn = cfg_i_baza
    _zgloszenie(cfg, conn, data=date(2027, 3, 1))
    uslugi_oss.zapisz_date_zakonczenia_ioss(conn, kontekst=_kontekst(), data_zakonczenia=date(2027, 5, 15))
    _zestawienie(cfg, conn, rok=2027, miesiac=5, netto="120.00")

    identyfikatory = [p.identyfikator for p in _pozycje_ioss_w_skrzynce(cfg, conn, date(2027, 8, 1))]

    assert identyfikatory == ["ioss:2027-03", "ioss:2027-04", "ioss:2027-05"]
    with pytest.raises(OssError) as blad:
        _zestawienie(cfg, conn, rok=2027, miesiac=6, netto="10.00")
    assert blad.value.kod == "ioss.miesiac_po_zakonczeniu"


def test_zestawienie_po_zlozonym_viosdo_podaje_droge_przez_odrzucone(cfg_i_baza):
    """Po odnotowaniu VIOSS-DO wpis zestawienia za ten miesiąc to odmowa, a komunikat mówi, jak wycofać pomyłkowe
    odnotowanie: status „odrzucone”. Na starym kodzie komunikat tego słowa nie zawiera (pada na `match`)."""
    cfg, conn = cfg_i_baza
    _zgloszenie(cfg, conn)
    _zestawienie(cfg, conn)
    uslugi_oss.zloz_deklaracje_ioss(
        conn, kontekst=_kontekst(), rok=2027, miesiac=3, zlozono=date(2027, 4, 20), dzisiaj=date(2027, 4, 20)
    )
    with pytest.raises(OssError, match="odrzucone") as blad:
        _zestawienie(cfg, conn, netto="10.00")
    assert blad.value.kod == "ioss.okres_zlozony"


def test_zloz_ioss_bez_kursu_ebc_odmawia_bez_wpisu_w_zlozeniach(cfg_i_baza):
    """Wpis w złotych (kurs wpisu 4,20) za marzec 2027, a w tabeli nie ma kursu EBC z 31.03.2027. Złożenie
    VIOSS-DO liczy deklarację przed zapisem, więc brak kursu odmawia i w rejestrze złożeń nie powstaje wiersz.
    Na starym kodzie złożenie przechodzi (DID NOT RAISE) i wiersz powstaje."""
    cfg, conn = cfg_i_baza
    _zgloszenie(cfg, conn)
    _zestawienie(cfg, conn, netto="1000.00", waluta="PLN", kurs="4,20")
    with pytest.raises(OssError) as blad:
        uslugi_oss.zloz_deklaracje_ioss(
            conn, kontekst=_kontekst(), rok=2027, miesiac=3, zlozono=date(2027, 4, 20), dzisiaj=date(2027, 4, 20)
        )
    assert blad.value.kod == "oss.brak_kursu_ebc"
    assert conn.execute("SELECT COUNT(*) FROM zlozenie").fetchone()[0] == 0


def test_cli_ioss_stan_pokazuje_date_konca_identyfikacji(plik_config: Path, capsys, monkeypatch):
    """Stan IOSS po zapisie końca drukuje „zakończona RRRR-MM-DD”, żeby było widać, co cofnie „Cofnij koniec”. Bez tego
    zdania stan wygląda jak trwająca identyfikacja, a zapis sprzedaży za późniejszy miesiąc odmawia bez wyjaśnienia.
    Na starym kodzie linia zgłoszenia nie ma słowa „zakończona”, więc asercja pada."""
    monkeypatch.setattr("eliczydlo.core.zegar.teraz", lambda: datetime(2027, 4, 20, 10, 0, tzinfo=timezone.utc))
    assert _oss(plik_config, "ioss-zgloszenie", "--numer-im", "IM123456789K", "--data", "2026-12-01") == 0
    assert _oss(plik_config, "ioss-koniec", "--data", "2027-05-31") == 0
    capsys.readouterr()

    assert _oss(plik_config, "ioss-stan", "--na-dzien", "2027-08-01") == 0

    assert "zakończona 2027-05-31" in capsys.readouterr().out
