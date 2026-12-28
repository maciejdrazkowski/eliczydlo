"""Testy `uslugi.ile_odlozyc`: rezerwa przy wpłatach klienta i zestawienie
należne a wpłacone na dziś.

LICZBY POLICZONE RĘCZNIE (stawki 2026 z `rejestr_regul`: PIT liniowy
19%, skala 12% z kwotą zmniejszającą 3600 zł roczną, składka zdrowotna
4,9% liniowy / 9% skala z minimum 314,96 zł do stycznia 2026 włącznie i
432,54 zł od lutego 2026):

* wpłata 1230 zł rozlicza fakturę netto 1000 zł + VAT 230 zł;
  działalność od 2026-01-01, bez wpłat podatkowych, więc odliczenie
  zaliczki = 0.
* PIT liniowy za marzec: 1000 × 19% = 190,00 zł (zaokrąglenie do pełnych
  złotych nie rusza kwoty). Warunek: w ewidencji wpłat nie ma składki
  zdrowotnej zapłaconej do marca — odliczeniu podlega wyłącznie składka
  faktycznie zapłacona (art. 30c ust. 2 ustawy o PIT); zaliczka spada o 19%
  kwoty odliczenia.
* ten sam miesiąc ze składką zdrowotną 432,54 zł zapłaconą 15.03.2026
  (za luty): podstawa 1000 − 432,54 = 567,46 zł zaokrąglona do 567 zł (art. 63 § 1 OP),
  567 × 19% = 107,73 zł, zaokrąglone do pełnych złotych = 108,00 zł; razem 230,00 + 108,00 + 432,54 = 770,54 zł.
* PIT skala za marzec: max(0, 1000 × 12% − 3600) = 0,00 zł — kwota
  zmniejszająca odejmowana w pełnej wysokości od pierwszego miesiąca
  z podstawą (patrz docstring `obliczenia.zaliczka_narastajaco_calkowita_skala`).
* składka za marzec: podstawa = dochód LUTEGO = 0, więc minimum
  składkowe na 2026-03-01 = 432,54 zł (obie formy).
* rezerwa miesiąca liniowy: 230,00 + 190,00 + 432,54 = 852,54 zł;
  skala: 230,00 + 0,00 + 432,54 = 662,54 zł.
* zestawienie 2026 na 2026-03-25 (należne styczeń–marzec): VAT 230,00 zł;
  PIT 0 + 0 + 190,00 = 190,00 zł; składka 314,96 (styczeń, minimum na
  2026-01-01, podstawa grudnia 2025 = 0) + 432,54 + 432,54 = 1180,04 zł.
* przypadek nieznany: brak profilu podatkowego — PIT i składka „—"
  z powodem, VAT nadal policzony z faktury.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import NieprawidloweDaneError, PodatkiError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.jpk import dane as jpk_dane
from eliczydlo.kpir import model as kpir_model
from eliczydlo.podatki import maly_podatnik as podatki_maly
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import wplaty
from eliczydlo.rejestr_vat import model as rv
from eliczydlo.uslugi import cit as uslugi_cit
from eliczydlo.uslugi import ile_odlozyc as uslugi_ile_odlozyc
from eliczydlo.uslugi import jpk as uslugi_jpk
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from eliczydlo.podatki import cit8_odpowiedzi
from eliczydlo.uslugi import okres_dzialalnosci as uslugi_okres
from eliczydlo.uslugi import podatki as uslugi_podatki
from eliczydlo.uslugi import prognoza_gotowki as uslugi_prognoza
from eliczydlo.uslugi import rozliczenie as uslugi_rozliczenie
from eliczydlo.uslugi import zaleglosci as uslugi_zaleglosci
from eliczydlo.uslugi.ksiegi import PozycjaDekretu
from tests.conftest import (
    NIP_TESTOWY,
    PESEL_ZBIEGU_TYTULOW,
    kontekst_testowy,
    oznacz_podmiot,
    zasiej_zbieg_tytulow,
    zasiej_zus_wlasciciela,
)
from tests.test_rejestr_vat_model import _dodaj_fakture_sprzedazy, _dodaj_fakture_zakupu, plik_xml_zakupu
from tests.test_cit_samochod_limit import _cfg_spolki_samochodu, _samochod_po_podwyzszeniu_na_28
from tests.test_ryczalt_kwartalne import _wpis as _wpis_ryczaltu
from tests.test_vat_utrata_cd import _sprzedaz, cfg_conn  # noqa: F401 (fixture)
from tests.pomocnicze_ile_odlozyc import (
    RACHUNEK_EUR,
    START_SPOLKI,
    faktura_z_vatem,
    ustal_kartoteke_cit,
    wplata_klienta,
    zapisz_profil,
    zaksieguj_marzec,
    zbuduj_spolke,
)

_DZISIAJ = date(2026, 3, 25)


def _cfg(tmp_path, *, od: date = date(2026, 1, 1), koniec: date | None = None) -> Konfiguracja:
    dzialalnosc = {"data_rozpoczecia": od}
    if koniec is not None:
        dzialalnosc["data_zakonczenia"] = koniec
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": "1122003017", "forma_prawna": "jdg"},
            "dzialalnosc": dzialalnosc,
            "sciezki": {"eksport": "eksport", "biezace": "biezace"},
            "jpk": {},
        },
    )


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    zasiej_zbieg_tytulow(polaczenie)
    yield polaczenie
    polaczenie.close()


# --- rezerwa miesiąca -----------------------------------------------------


def test_rezerwa_miesiaca_z_wplata_vat_pit_liniowy_i_zdrowotna(tmp_path, conn):
    """Miesiąc z wpłatą brutto 1230 zł (VAT 23%, PIT liniowy, zdrowotna):
    230,00 + 190,00 + 432,54 = 852,54 zł — liczby policzone w docstringu
    modułu."""
    cfg = _cfg(tmp_path)
    zapisz_profil(conn)
    zaksieguj_marzec(conn, cfg)
    wplata_klienta(conn, faktura_id=1)

    dane = uslugi_ile_odlozyc.ile_odlozyc(cfg, conn, "2026-03", dzisiaj=_DZISIAJ)

    assert len(dane.wplaty) == 1
    w = dane.wplaty[0]
    assert w.kwota_tekst == "1230,00 zł"
    assert w.faktura == "FV/2026/1"
    assert w.vat_tekst == "230,00 zł"
    assert dane.vat.status == "kwota" and dane.vat.kwota == Decimal("230.00")
    assert dane.pit.status == "kwota" and dane.pit.kwota == Decimal("190.00")
    assert dane.zdrowotna.status == "kwota"
    assert dane.zdrowotna.kwota == Decimal("432.54")
    assert dane.razem.status == "kwota" and dane.razem.kwota == Decimal("852.54")


def test_rezerwa_miesiaca_skala_zaliczka_zero_z_kwota_zmniejszajaca(tmp_path, conn):
    """Skala: podstawa 1000 zł daje 120 zł podatku, kwota zmniejszająca
    3600 zł odjmowana w całości → zaliczka 0,00; razem 662,54 zł."""
    cfg = _cfg(tmp_path)
    zapisz_profil(conn, forma="skala")
    zaksieguj_marzec(conn, cfg)
    wplata_klienta(conn, faktura_id=1)

    dane = uslugi_ile_odlozyc.ile_odlozyc(cfg, conn, "2026-03", dzisiaj=_DZISIAJ)

    assert dane.pit.status == "kwota" and dane.pit.kwota == Decimal("0")
    assert dane.zdrowotna.kwota == Decimal("432.54")
    assert dane.razem.kwota == Decimal("662.54")


def test_rezerwa_wplata_bez_faktury_ma_vat_nieznana_i_zatiera_razem(tmp_path, conn):
    """Wpłata bez dopasowanej faktury: VAT „nieznana" z powodem, a razem
    NIE jest sumą z zerem w miejscu niewiadomej."""
    cfg = _cfg(tmp_path)
    zapisz_profil(conn)
    zaksieguj_marzec(conn, cfg)
    wplata_klienta(conn, faktura_id=None, kwota="500.00", data="2026-03-21")

    dane = uslugi_ile_odlozyc.ile_odlozyc(cfg, conn, "2026-03", dzisiaj=_DZISIAJ)

    assert dane.vat.status == "nieznana"
    assert "nie jest dopasowana" in dane.vat.powod
    assert dane.razem.status == "nieznana"
    assert dane.razem.napis() == "—"


def test_rezerwa_brak_profilu_to_nieznana_nie_gadanie_liniowego(tmp_path, conn):
    """Brak profilu: silnik nie liczy zaliczki żadną formą zastępczą (`deklaracja.wylicz_narastajaco`
    podnosi `podatki.brak_profilu`), więc rezerwa ma odpowiadać „nieznana" z powodem.
    VAT z faktury nadal jest policzony."""
    cfg = _cfg(tmp_path)
    zaksieguj_marzec(conn, cfg)
    wplata_klienta(conn, faktura_id=1)

    dane = uslugi_ile_odlozyc.ile_odlozyc(cfg, conn, "2026-03", dzisiaj=_DZISIAJ)

    assert dane.vat.kwota == Decimal("230.00")
    assert dane.pit.status == "nieznana"
    assert "profil podatkowy" in dane.pit.powod
    assert dane.zdrowotna.status == "nieznana"
    assert dane.razem.status == "nieznana"


def test_rezerwa_pit_liniowy_odlicza_zaplacona_skladke(tmp_path, conn):
    """Składka zdrowotna ZAPŁACONA 15.03.2026 za luty (432,54 zł) wchodzi do
    odliczenia od podstawy zaliczki marca (art. 30c ust. 2 ustawy o PIT):
    podstawa 1000,00 − 432,54 = 567,46 zł, zaokrąglona do 567 zł, 567 × 19%
    = 107,73 zł, zaokrąglone do pełnych złotych = 108,00 zł. Składka należna za marzec zostaje 432,54 zł, więc razem
    230,00 + 108,00 + 432,54 = 770,54 zł."""
    cfg = _cfg(tmp_path)
    zapisz_profil(conn)
    zaksieguj_marzec(conn, cfg)
    wplata_klienta(conn, faktura_id=1)
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
        data_wplaty=date(2026, 3, 15),
        okres="2026-02",
        kwota=Decimal("432.54"),
    )

    dane = uslugi_ile_odlozyc.ile_odlozyc(cfg, conn, "2026-03", dzisiaj=_DZISIAJ)

    assert dane.pit.status == "kwota" and dane.pit.kwota == Decimal("108")
    assert dane.zdrowotna.kwota == Decimal("432.54")
    assert dane.razem.kwota == Decimal("770.54")


@pytest.mark.parametrize(
    ("wczesniejsza", "przychod_2025", "fragment_powodu"),
    [
        # Brak odpowiedzi o wcześniejszej działalności w roku startu 2026.
        (None, None, "wymagają odpowiedzi na pytanie"),
        # Prowadził wcześniej, a programu nie zna przychodu 2025.
        (True, None, "wymagają przychodu za 2025"),
        # Limit 2 000 000 euro × 4,2500 = 8 500 000 zł, przychód 10 000 000 zł go przekracza.
        (True, Decimal("10000000"), "nie przysługują"),
    ],
)
def test_rezerwa_przy_odmowie_zaliczek_kwartalnych_pokazuje_powod(
    tmp_path, conn, wczesniejsza, przychod_2025, fragment_powodu
):
    """Zaliczki kwartalne, start 01.01.2026. Bramka art. 22k ust. 11 odmawia, więc PIT jest „nieznana” z powodem
    z silnika. Składka zdrowotna liczy się osobno, od własnej podstawy: podstawa to dochód lutego (0 zł), więc
    minimum od lutego 2026, 432,54 zł. VAT z faktury (1000 × 23 % = 230,00 zł) zostaje policzony. Razem nie udaje sumy."""
    cfg = _cfg(tmp_path)
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 1, 1),
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        zaliczki_sposob="kwartalne",
        wczesniejsza_dzialalnosc=wczesniejsza,
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="Pierwszy Urząd Skarbowy Warszawa-Śródmieście",
        adres_urzedu="ul. Jagiellońska 15, 03-719 Warszawa",
    )
    zaksieguj_marzec(conn, cfg)
    wplata_klienta(conn, faktura_id=1)
    if przychod_2025 is not None:
        podatki_maly.zapisz_kurs(
            conn, rok=2026, kurs=Decimal("4.2500"), tabela="193/A/NBP/2025", data_publikacji=date(2025, 10, 1)
        )
        podatki_maly.zapisz_przychod(conn, rok=2025, kwota=przychod_2025)

    dane = uslugi_ile_odlozyc.ile_odlozyc(cfg, conn, "2026-03", dzisiaj=_DZISIAJ)

    assert dane.vat.kwota == Decimal("230.00")
    assert dane.pit.status == "nieznana" and fragment_powodu in dane.pit.powod, dane.pit.powod
    assert dane.zdrowotna.status == "kwota" and dane.zdrowotna.kwota == Decimal("432.54")
    assert dane.razem.status == "nieznana"

    # Zestawienie roku: PIT „nieznana”, a składka to suma tych samych trzech miesięcy co w rezerwie.
    wiersze = {w.nazwa: w for w in uslugi_ile_odlozyc.zestawienie_roczne(cfg, conn, 2026, dzisiaj=_DZISIAJ).wiersze}
    miesieczne = [
        uslugi_ile_odlozyc.ile_odlozyc(cfg, conn, okres, dzisiaj=_DZISIAJ).zdrowotna.kwota
        for okres in ("2026-01", "2026-02", "2026-03")
    ]
    assert wiersze["PIT — zaliczki"].nalezne.status == "nieznana"
    assert None not in miesieczne
    assert wiersze["Składka zdrowotna"].nalezne.kwota == sum(miesieczne)


def test_profil_od_nowego_roku_bez_profilu_za_poprzedni_daje_powod_pit_a_vat_liczy_sie(tmp_path, conn):
    """Profil od 1.01.2027 z zaliczkami kwartalnymi, a KPiR za 2026 bez profilu na 31.12.2026. Limit za 2026 nie da
    się rozstrzygnąć (VAT czy bez VAT), więc PIT za marzec 2027 jest „nieznana” z powodem, a nie wyjątkiem. VAT za
    marzec 2027 zostaje policzony: bez wpłat w tym miesiącu to 0,00 zł znane z wyciągów.

    Ręcznie: przychód 2026 z KPiR to 1000 zł netto, więc gdyby profil był, limit by go nie zmienił. Liczby nie ma,
    bo program nie wie, którą miarę wziąć."""
    cfg = _cfg(tmp_path)
    zapisz_profil(conn, od=date(2027, 1, 1), zaliczki_sposob="kwartalne")
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0"))
    kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac="2026-03",
        data_zdarzenia=date(2026, 3, 10),
        kraj_kontrahenta="PL",
        nip_kontrahenta="9990001122",
        nazwa_kontrahenta="Kontrahent",
        opis="Faktura 1",
        kwota_netto=Decimal("1000"),
        nip_pracodawcow=[],
    )
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2027, data_spisu=date(2027, 1, 1), wartosc=Decimal("0"))

    dane = uslugi_ile_odlozyc.ile_odlozyc(cfg, conn, "2027-03", dzisiaj=date(2027, 3, 25))

    assert dane.pit.status == "nieznana"
    assert "31.12.2026" in dane.pit.powod, dane.pit.powod
    assert dane.vat.status == "kwota" and dane.vat.kwota == Decimal("0")
    assert dane.razem.status == "nieznana"


def test_rezerwa_ryczalt_pokazuje_kwoty_jak_platnosci(tmp_path, conn):
    """Ryczałt miesięczny, bez DRA: przychód 1000 zł (punkt 1) w ewidencji w marcu i wpłata klienta za fakturę z VAT 230 zł.
    Ręcznie: zaliczka ryczałtu 17 % z 1000 zł = 170,00 zł, składka zdrowotna z ewidencji ryczałtu 498,35 zł (9 228,64 zł × 60 % × 9 %, jak w `test_web_ryczalt_zaliczki`), VAT 230,00 zł,
    razem 170,00 + 498,35 + 230,00 = 898,35 zł. Te same kwoty co zakładka Płatności. Przed zmianą PIT i składka były
    „nieznana” z odmową formy ryczalt."""
    cfg = _cfg(tmp_path)
    zapisz_profil(conn, forma="ryczalt")
    zaksieguj_marzec(conn, cfg)
    _wpis_ryczaltu(cfg, conn, date(2026, 3, 10), "1000", "FV/1")
    wplata_klienta(conn, faktura_id=1)

    dane = uslugi_ile_odlozyc.ile_odlozyc(cfg, conn, "2026-03", dzisiaj=_DZISIAJ)

    assert dane.pit.kwota == Decimal("170.00")
    assert dane.zdrowotna.kwota == Decimal("498.35")
    assert dane.vat.kwota == Decimal("230.00")
    assert dane.razem.kwota == Decimal("898.35")


def test_zmiana_formy_w_roku_to_nieznana_z_miesiacem(tmp_path, conn):
    """Liniowy do 28.02, skala od 01.03: silnik liczy narastająco jedną formą,
    więc marzec (przebieg przez obie formy) jest „nieznana”, a zestawienie
    mówi, który miesiąc odmówił."""
    cfg = _cfg(tmp_path)
    zapisz_profil(conn, forma="liniowy", do=date(2026, 2, 28))
    zapisz_profil(conn, forma="skala", od=date(2026, 3, 1))
    zaksieguj_marzec(conn, cfg)

    dane = uslugi_ile_odlozyc.zestawienie_roczne(cfg, conn, 2026, dzisiaj=_DZISIAJ)

    pit = dane.wiersze[1]
    assert pit.nalezne.status == "nieznana"
    assert "2026-03" in pit.nalezne.powod
    rezerwa = uslugi_ile_odlozyc.ile_odlozyc(cfg, conn, "2026-03", dzisiaj=_DZISIAJ)
    assert rezerwa.pit.status == "nieznana"


def test_odmowa_spoza_zbioru_wychodzi_w_gore(tmp_path, conn, monkeypatch):
    """Odmowa, której ekran nie przewidział (kod spoza `_KODY_NIEZNANEJ`), nie
    staje się „nieznana”: wyjątek leci dalej, bo to błąd, nie stan."""
    cfg = _cfg(tmp_path)
    zapisz_profil(conn)
    zaksieguj_marzec(conn, cfg)

    def _odmowa(*_args, **_kwargs):
        raise PodatkiError("odmowa testowa", kod="podatki.nieprzewidziana_testowa")

    monkeypatch.setattr(uslugi_podatki, "dane_zaliczki", _odmowa)

    with pytest.raises(PodatkiError) as blad:
        uslugi_ile_odlozyc.ile_odlozyc(cfg, conn, "2026-03", dzisiaj=_DZISIAJ)
    assert blad.value.kod == "podatki.nieprzewidziana_testowa"


# --- zestawienie należne a wpłacone ----------------------------------------


def test_zestawienie_2026_do_marca_liczby_recznie(tmp_path, conn):
    cfg = _cfg(tmp_path)
    zapisz_profil(conn)
    zaksieguj_marzec(conn, cfg)

    dane = uslugi_ile_odlozyc.zestawienie_roczne(cfg, conn, 2026, dzisiaj=_DZISIAJ)

    assert dane.do_miesiaca == "2026-03"
    vat, pit, zdrowotna, cit = dane.wiersze
    assert vat.nalezne.kwota == Decimal("230.00")
    assert vat.wplacone == Decimal("0")
    assert vat.roznica_tekst == "brakuje 230,00 zł"
    assert pit.nalezne.kwota == Decimal("190.00")
    assert pit.roznica_tekst == "brakuje 190,00 zł"
    assert zdrowotna.nalezne.kwota == Decimal("1180.04")
    assert zdrowotna.roznica_tekst == "brakuje 1180,04 zł"
    assert cit.nalezne.status == "nie_dotyczy"
    assert cit.roznica_tekst == "nie dotyczy"


def _cfg_jdg_od_startu(tmp_path, od: date) -> Konfiguracja:
    """JDG z `data_rozpoczecia` w dowolnym dniu (domyślny `_cfg` zaczyna 1.01.2026)."""
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": "1122003017", "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": od},
            "sciezki": {"eksport": "eksport", "biezace": "biezace"},
            "jpk": {},
        },
    )


def test_zestawienie_bez_profilu_pit_i_skladka_nieznana_z_miesiacem(tmp_path, conn):
    """JDG bez profilu: zestawienie roku nie może przerwać się wyjątkiem `podatki.brak_profilu`
    (ten kod nie należy do `_KODY_NIEZNANEJ`), tylko odpowiedzieć „nieznana" z powodem. Pierwszy
    miesiąc liczenia to 2026-01 (działalność od 1.01.2026), więc powód mówi, który miesiąc odmówił."""
    cfg = _cfg(tmp_path)
    zaksieguj_marzec(conn, cfg)

    dane = uslugi_ile_odlozyc.zestawienie_roczne(cfg, conn, 2026, dzisiaj=_DZISIAJ)

    _vat, pit, zdrowotna, _cit = dane.wiersze
    assert pit.nalezne.status == "nieznana"
    assert "profil podatkowy" in pit.nalezne.powod
    assert "(przy liczeniu miesiąca 2026-01)" in pit.nalezne.powod
    assert zdrowotna.nalezne.status == "nieznana"
    assert "profil podatkowy" in zdrowotna.nalezne.powod
    assert "(przy liczeniu miesiąca 2026-01)" in zdrowotna.nalezne.powod


def test_zestawienie_sumuje_vat_od_stycznia_do_biezacego_miesiaca(tmp_path, conn):
    """Należny VAT zestawienia to suma P_51 miesięcy od stycznia do `do_m`, a nie sam miesiąc `do_m`.
    Ręcznie: faktura lutowa 230,00 zł (netto 1000 zł, VAT 23%) i marcowa 230,00 zł, razem 460,00 zł
    na 25.03. Kwietniowa faktura 230,00 zł jest po dacie zestawienia i nie wchodzi do sumy."""
    cfg = _cfg(tmp_path)
    zapisz_profil(conn)
    zaksieguj_marzec(conn, cfg)  # faktura FV/2026/1 z 10.03, VAT 230,00 zł
    rv.zasilanie_sprzedaz(
        conn, faktura_z_vatem(conn, numer="FV/2026/2", data="2026-02-10", nr_w_roku=2)
    )
    rv.zasilanie_sprzedaz(
        conn, faktura_z_vatem(conn, numer="FV/2026/3", data="2026-04-10", nr_w_roku=3)
    )

    dane = uslugi_ile_odlozyc.zestawienie_roczne(cfg, conn, 2026, dzisiaj=_DZISIAJ)

    assert dane.do_miesiaca == "2026-03"
    assert dane.wiersze[0].nalezne.kwota == Decimal("460.00")


def test_zestawienie_jdg_od_srodka_roku_liczy_vat_od_miesiaca_startu(tmp_path, conn):
    """JDG startuje 1.07.2026. Sprzedaż 10.07 i 10.09, każda z VAT 230,00 zł, razem 460,00 zł na 25.09.
    Ręcznie: 230,00 + 230,00 = 460,00 zł. Miesiąc startu (lipiec) musi wejść do sumy, bo bez niego
    wyszłoby 230,00 zł. Miesiące przed startem nie mają VAT-u i nie są odmową."""
    cfg = _cfg_jdg_od_startu(tmp_path, date(2026, 7, 1))
    zapisz_profil(conn)
    rv.zasilanie_sprzedaz(
        conn, faktura_z_vatem(conn, numer="FV/2026/1", data="2026-07-10", nr_w_roku=1)
    )
    rv.zasilanie_sprzedaz(
        conn, faktura_z_vatem(conn, numer="FV/2026/2", data="2026-09-10", nr_w_roku=2)
    )
    # P_39 sierpnia i września to nadwyżka z deklaracji złożonej poza programem. Program jej nie
    # zgaduje, więc wpisuje ją człowiek; tu zero, bo w lipcu i sierpniu nie było nadwyżki.
    for okres in ("2026-08", "2026-09"):
        uslugi_jpk.ustaw_nadwyzke_otwarcia(cfg, conn, okres, "0", kontekst=kontekst_testowy("nadwyżka P_39"))

    dane = uslugi_ile_odlozyc.zestawienie_roczne(cfg, conn, 2026, dzisiaj=date(2026, 9, 25))

    assert dane.do_miesiaca == "2026-09"
    assert dane.wiersze[0].nalezne.kwota == Decimal("460.00")


def test_zestawienie_roczne_liczy_zaliczke_raz_na_miesiac(tmp_path, conn, monkeypatch):
    """Zestawienie za 2026 na 25.03.2026 (liniowy, styczeń–marzec, liczby z docstringu modułu). Wiersz PIT i wiersz
    składki biorą zaliczkę z tej samej tablicy miesięcznej, więc `dane_zaliczki` idzie raz na miesiąc: 3 wywołania.
    Przed zmianą każdy wiersz liczył miesiące osobno, czyli 6 wywołań. Kwoty bez zmian: PIT 190,00 zł (0 + 0 + 190),
    składka 1180,04 zł (314,96 + 432,54 + 432,54)."""
    cfg = _cfg(tmp_path)
    zapisz_profil(conn)
    zaksieguj_marzec(conn, cfg)
    wywolania: list[str] = []
    oryginal = uslugi_podatki.dane_zaliczki

    def licznik(cfg_, conn_, okres):
        wywolania.append(okres)
        return oryginal(cfg_, conn_, okres)

    monkeypatch.setattr(uslugi_podatki, "dane_zaliczki", licznik)

    dane = uslugi_ile_odlozyc.zestawienie_roczne(cfg, conn, 2026, dzisiaj=date(2026, 3, 25))

    assert wywolania == ["2026-01", "2026-02", "2026-03"]
    assert dane.wiersze[1].nalezne.kwota == Decimal("190.00")
    assert dane.wiersze[2].nalezne.kwota == Decimal("1180.04")


def test_zestawienie_wplacone_odejmuje_od_naleznych(tmp_path, conn):
    """Wpłata VAT 230 zł ZA marzec i PIT 190 zł ZA marzec domykają dwie
    różnice do zera; składka zostaje niedopłacona (1180,04 − 432,54)."""
    cfg = _cfg(tmp_path)
    zapisz_profil(conn)
    zaksieguj_marzec(conn, cfg)
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_VAT,
        data_wplaty=date(2026, 4, 15),
        okres="2026-03",
        kwota=Decimal("230.00"),
    )
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_ZALICZKA_PIT,
        data_wplaty=date(2026, 4, 15),
        okres="2026-03",
        kwota=Decimal("190.00"),
    )
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
        data_wplaty=date(2026, 4, 15),
        okres="2026-02",
        kwota=Decimal("432.54"),
    )

    dane = uslugi_ile_odlozyc.zestawienie_roczne(cfg, conn, 2026, dzisiaj=_DZISIAJ)

    vat, pit, zdrowotna, _cit = dane.wiersze
    assert vat.roznica_tekst == "wyrównane"
    assert pit.roznica_tekst == "wyrównane"
    assert zdrowotna.wplacone == Decimal("432.54")
    assert zdrowotna.roznica_tekst == "brakuje 747,50 zł"
    assert zdrowotna.roznica == Decimal("747.50")


def test_zestawienie_bez_wpisu_p39_za_luty_daje_nieznany_wiersz_vat(tmp_path, conn):
    """Brak wpisu P_39 za luty to jeden nieznany miesiąc: wiersz VAT jest „nieznany” z powodem, a zestawienie
    nie wywraca się w całości. Wiersze pozostałe (PIT, składka, CIT) zostają w odpowiedzi."""
    cfg = _cfg(tmp_path)
    zapisz_profil(conn)
    zaksieguj_marzec(conn, cfg)
    conn.execute("DELETE FROM jpk_nadwyzka_otwarcia WHERE okres = '2026-02'")
    conn.commit()

    dane = uslugi_ile_odlozyc.zestawienie_roczne(cfg, conn, 2026, dzisiaj=_DZISIAJ)

    assert len(dane.wiersze) == 4
    vat = dane.wiersze[0]
    assert vat.nalezne.status == "nieznana"
    assert "za 2026-02" in vat.nalezne.powod
    assert vat.nalezne.napis() == "—"


def test_zestawienie_obnizenie_nieaktualne_daje_nieznany_wiersz_vat_a_reszta_zostaje(tmp_path, conn, monkeypatch):
    """Obniżenie art. 108d liczone z innego P_51 odmawia (`jpk.obnizenie_nieaktualne`). Przy marcu P_51 to 230 zł
    (jak w teście wpłat), więc wpis z Z = 100 zł jest nieaktualny. Odmowa idzie do wiersza VAT jako „nieznana” z powodem,
    a PIT zostaje policzony: zestawienie nie pada w całości."""
    cfg = _cfg(tmp_path)
    zapisz_profil(conn)
    zaksieguj_marzec(conn, cfg)
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_ZALICZKA_PIT,
        data_wplaty=date(2026, 4, 15),
        okres="2026-03",
        kwota=Decimal("190.00"),
    )

    def obnizenie_nieaktualne(*_a, **_k):
        raise NieprawidloweDaneError(
            "Obniżenie za 2026-03 liczy się z Z = 100 zł, a P_51 wynosi 230 zł.",
            kod="jpk.obnizenie_nieaktualne",
        )

    monkeypatch.setattr(jpk_dane, "nalezny_vat_po_obnizeniu", obnizenie_nieaktualne)

    dane = uslugi_ile_odlozyc.zestawienie_roczne(cfg, conn, 2026, dzisiaj=_DZISIAJ)

    vat, pit, _zdrowotna, _cit = dane.wiersze
    assert vat.nalezne.status == "nieznana"
    assert "Z = 100 zł" in vat.nalezne.powod
    assert vat.roznica is None
    assert pit.roznica_tekst == "wyrównane"
def test_zestawienie_po_zakonczeniu_nie_liczy_pit_i_skladki_za_miesiace_po_koncu(tmp_path, conn):
    """Działalność kończy się 28.02.2026, a faktura z marca (wystawiona po zakończeniu) niesie VAT 230,00 zł.
    Zestawienie na 2026-03-25 zostawia VAT do marca. PIT liczy się tylko do lutego, a dochodu w styczniu i lutym nie ma,
    więc 0,00 zł. Składka: styczeń 314,96 zł (minimum) + luty 432,54 zł = 747,50 zł. Składki za marzec (432,54 zł) nie ma.
    Wcześniej odmowa za marzec psuła całe zestawienie."""
    cfg = _cfg(tmp_path, koniec=date(2026, 2, 28))
    zapisz_profil(conn)
    zaksieguj_marzec(conn, cfg)

    dane = uslugi_ile_odlozyc.zestawienie_roczne(cfg, conn, 2026, dzisiaj=_DZISIAJ)

    vat, pit, zdrowotna, _cit = dane.wiersze
    assert vat.nalezne.kwota == Decimal("230.00")
    assert pit.nalezne.kwota == Decimal("0.00")
    assert zdrowotna.nalezne.kwota == Decimal("747.50")


def test_ile_odlozyc_po_zakonczeniu_pit_i_zdrowotna_nie_dotycza(tmp_path, conn):
    """Za marzec 2026 przy zakończeniu 28.02.2026 zaliczka PIT i składka zdrowotna to „nie dotyczy”, czyli prawdziwe
    zero, a nie „—”. Zdanie z powodem jest to samo co na Płatnościach."""
    cfg = _cfg(tmp_path, koniec=date(2026, 2, 28))
    zapisz_profil(conn)
    zaksieguj_marzec(conn, cfg)

    dane = uslugi_ile_odlozyc.ile_odlozyc(cfg, conn, "2026-03", dzisiaj=_DZISIAJ)

    assert dane.pit.status == "nie_dotyczy"
    assert dane.zdrowotna.status == "nie_dotyczy"
    assert dane.pit.powod == uslugi_okres.tekst_po_zakonczeniu(date(2026, 2, 28), "2026-03")


def test_zestawienie_miesiace_przyszle_nie_sa_wliczane(tmp_path, conn):
    """Na 2026-03-25 należne liczone są do marca, choć rejestr VAT ma
    kwoty tylko w marcu; uwaga mówi do kiedy liczono."""
    cfg = _cfg(tmp_path)
    zapisz_profil(conn)
    # Deklaracji za styczeń i luty w programie nie ma, więc P_39 lutego i marca wpisuje człowiek (zero), jak w
    # `zaksieguj_marzec`. Bez tego zestawienie odmawia kwoty należnej.
    uslugi_jpk.ustaw_nadwyzke_otwarcia(cfg, conn, "2026-02", "0", kontekst=kontekst_testowy("nadwyżka lutego"))
    uslugi_jpk.ustaw_nadwyzke_otwarcia(cfg, conn, "2026-03", "0", kontekst=kontekst_testowy("nadwyżka marca"))

    dane = uslugi_ile_odlozyc.zestawienie_roczne(cfg, conn, 2026, dzisiaj=_DZISIAJ)

    assert dane.do_miesiaca == "2026-03"
    vat = dane.wiersze[0]
    assert vat.nalezne.kwota == Decimal("0")
    assert any("2026-03" in u for u in dane.uwagi)


def test_zestawienie_roku_przyszlego_odmawia_kwot(tmp_path, conn):
    cfg = _cfg(tmp_path)
    zapisz_profil(conn)

    dane = uslugi_ile_odlozyc.zestawienie_roczne(
        cfg, conn, 2027, dzisiaj=_DZISIAJ
    )

    assert all(w.nalezne.status == "nieznana" for w in dane.wiersze)


def test_vat_nalezny_zgadza_sie_z_p51_rejestru(tmp_path, conn):
    """Kotwica na źródło VAT: należne zestawienia = suma P_51 miesięcy
    z `jpk.dane.zbierz`, czyli ta sama liczba co na Płatnościach."""
    cfg = _cfg(tmp_path)
    zapisz_profil(conn)
    zaksieguj_marzec(conn, cfg)

    dane = uslugi_ile_odlozyc.zestawienie_roczne(cfg, conn, 2026, dzisiaj=_DZISIAJ)

    p_51_marzec = jpk_dane.zbierz(conn, "2026-03").p_51_do_zaplaty
    assert p_51_marzec == Decimal("230.00")
    assert dane.wiersze[0].nalezne.kwota == p_51_marzec


# --- spółka cywilna i metoda VAT w zestawieniu ---------------------------


def _cfg_spolki_cywilnej(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa spółka", "nip": "1122003017", "forma_prawna": "sp_cywilna"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 1, 1)},
            "sciezki": {"eksport": "eksport", "biezace": "biezace"},
            "jpk": {},
        },
    )


def test_rezerwa_spolki_cywilnej_nie_liczy_pit_wspolnikow(tmp_path, conn):
    """Spółka cywilna nie płaci PIT-u ani składki zdrowotnej (art. 8 ust. 1 ustawy o PIT), więc
    rezerwa ma „nie dotyczy”. Dawniej z profilem w bazie `dane_zaliczki` odmawiało spółce
    (`KonfiguracjaError`) i cały ekran, razem z VAT-em, padł w odmowę.
    Ręcznie: VAT 230,00 zł z wpłaty 1230 zł; PIT i składka nie dotyczą, razem 230,00 zł."""
    cfg = _cfg_spolki_cywilnej(tmp_path)
    zapisz_profil(conn)
    zaksieguj_marzec(conn, cfg)
    wplata_klienta(conn, faktura_id=1)

    dane = uslugi_ile_odlozyc.ile_odlozyc(cfg, conn, "2026-03", dzisiaj=_DZISIAJ)

    assert dane.vat.kwota == Decimal("230.00")
    assert dane.pit.status == "nie_dotyczy"
    assert dane.zdrowotna.status == "nie_dotyczy"
    assert dane.razem.status == "kwota" and dane.razem.kwota == Decimal("230.00")


def test_rezerwa_spolki_cywilnej_bez_profilu_nie_zada_profilu_pit(tmp_path, conn):
    """Bez profilu JDG brakuje PIT-u z profilu, a spółka cywilna PIT-u nie ma wcale: prawda
    to „nie dotyczy”, a nie „nieznana” z prośbą o założenie profilu podatkowego."""
    cfg = _cfg_spolki_cywilnej(tmp_path)
    zaksieguj_marzec(conn, cfg)
    wplata_klienta(conn, faktura_id=1)

    dane = uslugi_ile_odlozyc.ile_odlozyc(cfg, conn, "2026-03", dzisiaj=_DZISIAJ)

    assert dane.pit.status == "nie_dotyczy"
    assert dane.zdrowotna.status == "nie_dotyczy"
    assert dane.razem.kwota == Decimal("230.00")


def test_zestawienie_spolki_cywilnej_nie_liczy_pit_i_zdrowotnej(tmp_path, conn):
    """Zestawienie roku spółki cywilnej: VAT z marca 230,00 zł, a wiersze PIT i składki
    „nie dotyczą” zamiast odmowy silnika zaliczki."""
    cfg = _cfg_spolki_cywilnej(tmp_path)
    zapisz_profil(conn)
    zaksieguj_marzec(conn, cfg)

    dane = uslugi_ile_odlozyc.zestawienie_roczne(cfg, conn, 2026, dzisiaj=_DZISIAJ)

    vat, pit, zdrowotna, _cit = dane.wiersze
    assert vat.nalezne.kwota == Decimal("230.00")
    assert pit.nalezne.status == "nie_dotyczy"
    assert zdrowotna.nalezne.status == "nie_dotyczy"


def _zakup_styczniowy_vat_230(conn) -> None:
    """Zakup z KSeF z 15.01.2026: netto 1000 zł + VAT 230 zł, wpisany do rejestru zakupu."""
    cur = conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml
        ) VALUES ('KSEF-ZAKUP-STY', 'FZ/STY/2026', '1112223344', 'Dostawca Testowy', '1122003017',
                  '2026-01-15', '2026-01-15', '2026-01-15', '2026-01-15', '1000.00', '230.00',
                  '1230.00', 'PLN', '')
        """
    )
    faktura_id = int(cur.lastrowid)
    # Zakup z KSeF ma plik XML: bez niego zasilanie odmawia odliczenia. P_16 = 2, więc zakup nie jest kasowy.
    conn.execute(
        "UPDATE faktura_zakupu SET sciezka_xml = ? WHERE id = ?",
        (plik_xml_zakupu(conn, "zakup-sty"), faktura_id),
    )
    conn.commit()
    rv.zasilanie_zakup(conn, faktura_id)


def test_zestawienie_kwartalnika_liczy_vat_z_deklaracji_kwartalnej(tmp_path, conn):
    """Kwartalnik (art. 99 ust. 2 i 3, art. 103 ust. 2 ustawy o VAT): w styczniu zakup z VAT 230 zł,
    w marcu sprzedaż z VAT 230 zł. Deklaracja za I kwartał: 230 − 230 = 0 zł, należne 0,00 zł
    („wyrównane”). Liczenie miesięczne dawało 0 + 230 = 230,00 zł, bo nadwyżka stycznia przepadała."""
    cfg = _cfg(tmp_path)
    zapisz_profil(conn, czestotliwosc_jpk="kwartalna")
    zaksieguj_marzec(conn, cfg)
    _zakup_styczniowy_vat_230(conn)

    dane = uslugi_ile_odlozyc.zestawienie_roczne(cfg, conn, 2026, dzisiaj=_DZISIAJ)

    assert dane.do_miesiaca == "2026-03"
    vat = dane.wiersze[0]
    assert vat.nalezne.kwota == Decimal("0.00")
    assert vat.roznica_tekst == "wyrównane"


# --- VAT kwartalnika w zestawieniu rocznym ----------------------------------


def _profil_kwartalny(conn, *, od: date) -> None:
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=od,
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="kwartalna",
        metoda_kasowa=False,
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="Pierwszy Urząd Skarbowy Warszawa-Śródmieście",
        adres_urzedu="ul. Jagiellońska 15, 03-719 Warszawa",
    )


def test_kwartalnik_zestawienie_bierze_p51_kwartalnej_a_nie_sume_miesiecy(tmp_path, conn):
    """Kwartał I 2026: sprzedaż 1000 zł netto + 230 zł VAT w styczniu i w marcu, zakup 5000 zł netto + 1150 zł
    VAT w lutym z pełnym odliczeniem. Deklaracja kwartalna: P_38 = 230 + 230 = 460,00 zł, P_48 = 1150,00 zł,
    P_39 = 0 (firma czynna od 1.01.2026, poprzedniej deklaracji nie ma), więc P_51 = 0,00 zł, a nadwyżka
    690,00 zł idzie do przeniesienia. Suma P_51 miesięcy (230 + 0 + 230 = 460) byłaby błędna: należność
    kwartalnika to P_51 deklaracji kwartalnej w jej ostatnim miesiącu."""
    cfg = _cfg(tmp_path)
    _profil_kwartalny(conn, od=date(2026, 1, 1))
    rv.zasilanie_sprzedaz(
        conn,
        _dodaj_fakture_sprzedazy(
            conn, numer="FV/2026/1", data="2026-01-10", nr_ksef="1234567890-20260110-ABCDEF123456-A1"
        ),
    )
    rv.zasilanie_sprzedaz(
        conn,
        _dodaj_fakture_sprzedazy(
            conn, numer="FV/2026/3", data="2026-03-10", nr_ksef="1234567890-20260310-ABCDEF123456-A2"
        ),
    )
    rv.zasilanie_zakup(
        conn,
        _dodaj_fakture_zakupu(conn, netto="5000.00", vat="1150.00", data="2026-02-10"),
        prawo_do_odliczenia="pelne",
    )

    kwartal = jpk_dane.zbierz_kwartal(conn, "2026-03", cfg=cfg).kwartal_dane
    assert kwartal.p_53_nadwyzka_naliczonego == Decimal("690")

    dane = uslugi_ile_odlozyc.zestawienie_roczne(cfg, conn, 2026, dzisiaj=_DZISIAJ)

    assert dane.do_miesiaca == "2026-03"
    vat = dane.wiersze[0]
    assert vat.nalezne.status == "kwota"
    assert vat.nalezne.kwota == Decimal("0")


def test_kwartalnik_z_nieznana_nadwyzka_ma_wiersz_vat_nieznany_z_powodem(tmp_path, conn):
    """Firma czynna od 1.01.2025: za grudzień 2025 nie ma deklaracji w programie i nikt nie wpisał nadwyżki
    (`jpk nadwyzka-otwarcia`), więc P_39 kwartału I 2026 jest nieznane. Wiersz VAT ma być „nieznana” z
    powodem, a nie zerem."""
    cfg = _cfg(tmp_path, od=date(2025, 1, 1))
    _profil_kwartalny(conn, od=date(2025, 1, 1))

    dane = uslugi_ile_odlozyc.zestawienie_roczne(cfg, conn, 2026, dzisiaj=_DZISIAJ)

    vat = dane.wiersze[0]
    assert vat.nalezne.status == "nieznana"
    assert "2025-12" in vat.nalezne.powod, vat.nalezne.powod


# --- wiele wpłat, wpływy, odmowy i spółka z kartoteką CIT -------------------


def test_dwie_wplaty_jednej_faktury_daja_vat_raz(tmp_path, conn):
    """Faktura brutto 1230 zł (VAT 230 zł) rozliczona dwiema wpłatami
    w tym samym miesiącu (600 zł i 630 zł). VAT liczy się raz: 230,00 zł, nie
    460,00 zł. Wiersz to faktura z sumą wpłat, nie dwie pozycje z tym samym VAT-em."""
    cfg = _cfg(tmp_path)
    zapisz_profil(conn)
    zaksieguj_marzec(conn, cfg)
    wplata_klienta(conn, faktura_id=1, kwota="600.00", data="2026-03-20")
    wplata_klienta(conn, faktura_id=1, kwota="630.00", data="2026-03-21")

    dane = uslugi_ile_odlozyc.ile_odlozyc(cfg, conn, "2026-03", dzisiaj=_DZISIAJ)

    assert dane.vat.status == "kwota" and dane.vat.kwota == Decimal("230.00")
    assert len(dane.wplaty) == 1
    assert dane.wplaty[0].kwota_tekst == "1230,00 zł"
    assert dane.wplaty[0].faktura == "FV/2026/1, wpłat: 2"
    assert dane.razem.kwota == Decimal("852.54")


def test_wplata_rozdzielona_na_fakture_wchodzi_jako_jej_przydzial(tmp_path, conn):
    """Wpłata 1230,00 zł z wyciągu rozdzielona przydziałem 1230,00 zł na fakturę brutto 1230,00 zł (VAT 230,00 zł).
    FK na pozycji jest NULL, więc bez przydziałów wpłata wyglądałaby na bez faktury i VAT byłby nieznany.
    Przydział to wpłata tej faktury: VAT 230,00 zł, a razem 230,00 + 190,00 + 432,54 = 852,54 zł, jak przy
    wpłacie bezpośrednio za tę samą kwotę (`test_rezerwa_miesiaca_z_wplata_vat_pit_liniowy_i_zdrowotna`)."""
    cfg = _cfg(tmp_path)
    zapisz_profil(conn)
    zaksieguj_marzec(conn, cfg)
    pozycja = wplata_klienta(conn, faktura_id=None, kwota="1230.00", data="2026-03-20")
    conn.execute(
        "INSERT INTO wyciag_pozycja_przypisanie (pozycja_id, faktura_sprzedazy_id, kwota_grosze) VALUES (?, 1, 123000)",
        (pozycja,),
    )
    conn.commit()

    dane = uslugi_ile_odlozyc.ile_odlozyc(cfg, conn, "2026-03", dzisiaj=_DZISIAJ)

    assert dane.vat.status == "kwota" and dane.vat.kwota == Decimal("230.00")
    assert len(dane.wplaty) == 1
    assert dane.wplaty[0].kwota_tekst == "1230,00 zł"
    assert dane.wplaty[0].faktura == "FV/2026/1"
    assert dane.razem.kwota == Decimal("852.54")


def test_wplata_czesciowa_faktury_to_vat_nieznana_z_kwota_brutto(tmp_path, conn):
    """Wpłata 600 zł za fakturę brutto 1230 zł: VAT nie jest pewny, bo faktura nie
    została opłacona w całości. Powód podaje obie kwoty; razem nie udaje sumy
    z niewiadomą."""
    cfg = _cfg(tmp_path)
    zapisz_profil(conn)
    zaksieguj_marzec(conn, cfg)
    wplata_klienta(conn, faktura_id=1, kwota="600.00")

    dane = uslugi_ile_odlozyc.ile_odlozyc(cfg, conn, "2026-03", dzisiaj=_DZISIAJ)

    assert dane.vat.status == "nieznana"
    assert "600,00" in dane.vat.powod and "1230,00" in dane.vat.powod
    assert dane.wplaty[0].vat_tekst == "—"
    assert dane.razem.status == "nieznana"


def test_wyplyw_oznaczony_brak_dopasowania_nie_wchodzi_do_rezerwy(tmp_path, conn):
    """Wpływ oznaczony w wyciągu jako „brak dopasowania” (np. zwrot z urzędu) nie
    jest wpłatą klienta: nie robi wiersza, nie psuje VAT-u z faktury i jest
    wymieniony w uwagach."""
    cfg = _cfg(tmp_path)
    zapisz_profil(conn)
    zaksieguj_marzec(conn, cfg)
    wplata_klienta(conn, faktura_id=1)
    zwrot = wplata_klienta(conn, faktura_id=None, kwota="500.00", data="2026-03-21")
    conn.execute("INSERT INTO wyciag_pozycja_bez_dopasowania (pozycja_id) VALUES (?)", (zwrot,))
    conn.commit()

    dane = uslugi_ile_odlozyc.ile_odlozyc(cfg, conn, "2026-03", dzisiaj=_DZISIAJ)

    assert len(dane.wplaty) == 1
    assert dane.vat.status == "kwota" and dane.vat.kwota == Decimal("230.00")
    assert dane.razem.kwota == Decimal("852.54")
    # Uwaga podaje liczbę i KWOTĘ wyłączoną z rezerwy, nie samo zdanie.
    assert any("brak dopasowania" in uwaga and "1 na kwotę 500,00 zł" in uwaga for uwaga in dane.uwagi)


def test_faktura_w_walucie_obcej_nie_daje_pewnego_vat(tmp_path, conn):
    """Faktura w EUR z wpłatą liczbowo równą brutto: kwota VAT jest w walucie faktury,
    wpłata z wyciągu w złotych, więc zrównanie liczb nic nie dowodzi. VAT ma być
    „nieznana” z powodem, a nie 230,00 zł."""
    cfg = _cfg(tmp_path)
    zapisz_profil(conn)
    zaksieguj_marzec(conn, cfg)
    conn.execute("UPDATE faktura_sprzedazy SET waluta = 'EUR' WHERE id = 1")
    wplata_klienta(conn, faktura_id=1)
    conn.commit()

    dane = uslugi_ile_odlozyc.ile_odlozyc(cfg, conn, "2026-03", dzisiaj=_DZISIAJ)

    assert dane.vat.status == "nieznana"
    assert "walucie EUR" in dane.vat.powod
    assert dane.razem.status == "nieznana"


def test_miesiac_bez_wplat_klientow_ma_uwage_o_imporcie_wyciagu(tmp_path, conn):
    """Brak wpłat w miesiącu może znaczyć, że wyciąg nie został zaimportowany. Zero VAT-u
    z wyciągów nie jest wtedy faktem, więc uwaga każe sprawdzić import."""
    cfg = _cfg(tmp_path)
    zapisz_profil(conn)
    zaksieguj_marzec(conn, cfg)
    conn.commit()

    dane = uslugi_ile_odlozyc.ile_odlozyc(cfg, conn, "2026-03", dzisiaj=_DZISIAJ)

    assert any(u.startswith("Brak wpłat klientów w tym miesiącu") for u in dane.uwagi)


def test_wplyw_dopasowany_do_faktury_zakupu_nie_zgasza_razem(tmp_path, conn):
    """Zwrot od dostawcy dopasowany do FAKTURY ZAKUPU (`faktura_zakupu_id`) nie jest
    wpłatą klienta. Bez wyłączenia dałby wiersz bez faktury sprzedaży i
    VAT „nieznana” z fałszywym powodem, a „razem” zgasłoby. Ma być 230,00 zł
    i 852,54 zł, a uwaga podaje liczbę wpływów zakupowych."""
    cfg = _cfg(tmp_path)
    zapisz_profil(conn)
    zaksieguj_marzec(conn, cfg)
    wplata_klienta(conn, faktura_id=1)
    conn.execute(
        """
        INSERT INTO faktura_zakupu (
            id, nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml,
            status_walidacji_xsd, status_ksiegowania
        ) VALUES (1, 'KSEF-ZAKUP-1', 'FV/Z/1/2026', '1112223344', 'Dostawca Testowy', '1122003017',
                  '2026-03-05', '2026-03-05', '2026-03-05', '2026-03-05', '1000.00', '230.00',
                  '1230.00', 'PLN', 'x.xml', 'ok', 'niezaksiegowana')
        """
    )
    zwrot = wplata_klienta(conn, faktura_id=None, kwota="1230.00", data="2026-03-22")
    conn.execute("UPDATE wyciag_pozycja SET faktura_zakupu_id = 1 WHERE id = ?", (zwrot,))
    conn.commit()

    dane = uslugi_ile_odlozyc.ile_odlozyc(cfg, conn, "2026-03", dzisiaj=_DZISIAJ)

    assert len(dane.wplaty) == 1
    assert dane.vat.status == "kwota" and dane.vat.kwota == Decimal("230.00")
    assert dane.razem.kwota == Decimal("852.54")
    assert any("do faktury zakupu: 1" in uwaga for uwaga in dane.uwagi)


def test_wydatek_z_wyciagu_nie_wchodzi_do_wplat_ani_do_vat(tmp_path, conn):
    """Wydatek to ujemna pozycja bez faktury. Bez filtra wpływów zrobiłby z niej
    wiersz bez VAT-u i zmieniłby rezerwę miesiąca w „nieznana”, choć klient
    zapłacił 1230 zł."""
    cfg = _cfg(tmp_path)
    zapisz_profil(conn)
    zaksieguj_marzec(conn, cfg)
    wplata_klienta(conn, faktura_id=1)
    wplata_klienta(conn, faktura_id=None, kwota="-250.00", data="2026-03-22")

    dane = uslugi_ile_odlozyc.ile_odlozyc(cfg, conn, "2026-03", dzisiaj=_DZISIAJ)

    assert len(dane.wplaty) == 1
    assert dane.vat.status == "kwota" and dane.vat.kwota == Decimal("230.00")
    assert dane.razem.kwota == Decimal("852.54")


def test_okres_bez_formatu_rrrr_mm_to_odmowa_domenowa(tmp_path, conn):
    """„2026-3” porównane jako tekst dawałoby puste wpłaty i zero VAT-u tam, gdzie
    wpłaty są. Usługa odmawia kodem, nie zgaduje."""
    cfg = _cfg(tmp_path)
    zapisz_profil(conn)

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_ile_odlozyc.ile_odlozyc(cfg, conn, "2026-3", dzisiaj=_DZISIAJ)

    assert blad.value.kod == "ile_odlozyc.okres_niepoprawny"


def test_brak_stawek_na_rok_to_nieznana_pit_i_zdrowotna(tmp_path, conn):
    """Miesiąc 2028-01 bez modułu stawek na rok: `podatki.brak_stawek_dla_roku`
    daje „nieznana” dla PIT i składki, nie zero."""
    cfg = _cfg(tmp_path)
    zapisz_profil(conn)

    dane = uslugi_ile_odlozyc.ile_odlozyc(cfg, conn, "2028-01", dzisiaj=date(2028, 1, 15))

    assert dane.pit.status == "nieznana"
    assert dane.zdrowotna.status == "nieznana"
    assert dane.razem.status == "nieznana"


def test_brak_okresu_ubezpieczenia_to_nieznana_pit_i_zdrowotna(tmp_path, conn):
    """Bez okresu ubezpieczenia program nie zna kodu tytułu ani podstawy zdrowotnej
    (`podatki.brak_okresu_ubezpieczenia`): PIT i składka są „nieznana”."""
    cfg = _cfg(tmp_path)
    zapisz_profil(conn)
    zaksieguj_marzec(conn, cfg)
    # Zakres składek i ulgi wiszą na okresie kluczem obcym: najpierw one.
    conn.execute("DELETE FROM zakres_skladek_okresu")
    conn.execute("DELETE FROM ulga_skladkowa")
    conn.execute("DELETE FROM okres_ubezpieczenia")
    conn.commit()

    dane = uslugi_ile_odlozyc.ile_odlozyc(cfg, conn, "2026-03", dzisiaj=_DZISIAJ)

    assert dane.pit.status == "nieznana"
    assert dane.zdrowotna.status == "nieznana"


def test_zakres_skladek_inny_kod_tytulu_to_nieznana(tmp_path, conn):
    """Okres ubezpieczenia z kodem tytułu innym niż 05 10 xx
    (`podatki.zakres_skladek_nieobslugiwany`): program nie policzy tych składek."""
    cfg = _cfg(tmp_path)
    zapisz_profil(conn)
    zaksieguj_marzec(conn, cfg)
    conn.execute("UPDATE okres_ubezpieczenia SET kod_tytulu = '011000'")
    conn.commit()

    dane = uslugi_ile_odlozyc.ile_odlozyc(cfg, conn, "2026-03", dzisiaj=_DZISIAJ)

    assert dane.pit.status == "nieznana"
    assert dane.zdrowotna.status == "nieznana"


@pytest.mark.parametrize(
    "kod",
    [
        "podatki.brak_stawek_dla_roku",
        "podatki.brak_reguly",
        "podatki.forma_opodatkowania_nieobslugiwana",
        "podatki.brak_okresu_ubezpieczenia",
        "podatki.zakres_skladek_nieobslugiwany",
        "podatki.podstawa_mzp_brak",
    ],
)
def test_kazdy_kod_odmowy_silnika_jest_nieznana_nie_wyjatkiem(tmp_path, conn, monkeypatch, kod):
    """Każdy kod z `_KODY_NIEZNANEJ` zamienia PIT i składkę w „nieznana” z powodem.
    Usunięcie kodu z listy przepuści wyjątek i ten test czerwienieje."""
    cfg = _cfg(tmp_path)
    zapisz_profil(conn)
    zaksieguj_marzec(conn, cfg)

    def _odmowa(*_args, **_kwargs):
        raise PodatkiError("odmowa testowa", kod=kod)

    monkeypatch.setattr(uslugi_podatki, "dane_zaliczki", _odmowa)

    dane = uslugi_ile_odlozyc.ile_odlozyc(cfg, conn, "2026-03", dzisiaj=_DZISIAJ)

    assert dane.pit.status == "nieznana" and dane.pit.powod
    assert dane.zdrowotna.status == "nieznana"
    assert dane.razem.status == "nieznana"


# --- zestawienie CIT (spółka z kartoteką) -----------------------------------


def _cfg_spolki(katalog, *, start: date = START_SPOLKI) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=katalog,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa sp. z o.o.", "nip": NIP_TESTOWY, "forma_prawna": "sp_zoo"},
            "dzialalnosc": {"data_rozpoczecia": start},
            "sciezki": {"eksport": "eksport", "biezace": "biezace"},
            "jpk": {},
        },
    )


@pytest.fixture
def spolka(tmp_path):
    conn = zbuduj_spolke(tmp_path / "spolka")
    yield conn
    conn.close()


def test_zestawienie_spolki_cit_nalezne_to_podatek_a_zaliczka_odejmuje_sie_raz(tmp_path, spolka):
    """Należne CIT to podatek narastająco do marca: dochód 10 000 zł
    × 9% = 900,00 zł. Zaliczka zapłacona 300,00 zł odejmuje się RAZ, w różnicy
    600,00 zł. Ta różnica mieści się w progu art. 25 ust. 18 (1000 zł), więc zaliczka
    do wpłaty to 0, tak jak na zakładce CIT. Dawniej wiersz pokazywał "brakuje 600,00 zł"."""
    cfg = _cfg_spolki(tmp_path / "spolka")
    ustal_kartoteke_cit(spolka)
    wplaty.zapisz(
        spolka,
        rodzaj=wplaty.RODZAJ_ZALICZKA_CIT,
        data_wplaty=date(2027, 3, 20),
        okres="2027-03",
        kwota=Decimal("300.00"),
    )

    dane = uslugi_ile_odlozyc.zestawienie_roczne(cfg, spolka, 2027, dzisiaj=date(2027, 3, 25))

    assert dane.do_miesiaca == "2027-03"
    cit = dane.wiersze[3]
    assert cit.nalezne.status == "kwota" and cit.nalezne.kwota == Decimal("900.00")
    assert cit.wplacone == Decimal("300.00")
    assert cit.roznica_tekst == "nie wpłaca się: różnica 600,00 zł mieści się w progu art. 25 ust. 18"
    assert cit.roznica == Decimal("0")
    assert any("art. 25 ust. 18" in uwaga for uwaga in dane.uwagi)


def test_zestawienie_spolki_zwolnionej_z_zaliczek_nie_liczy_nalezego_jako_brakujacego(
    tmp_path, spolka, monkeypatch
):
    """Spółka ze zwolnieniem z zaliczek na starcie (art. 25 ust. 11–16 ustawy o CIT).
    Dochód 10 000 zł × 9% = 900,00 zł to podatek narastająco, a zaliczka wynosi zero,
    więc zakładka CIT pokazuje 0 do wpłaty. Wiersz zestawienia ma "nie dotyczy" z
    powodem, a nie "brakuje 900,00 zł" (dawniej `_cit_wiersz` oddawał podatek jako należne zaliczki)."""
    monkeypatch.setattr(cit8_odpowiedzi, "zwolnienie_z_zaliczek", lambda *_a, **_k: True)
    cfg = _cfg_spolki(tmp_path / "spolka")
    ustal_kartoteke_cit(spolka)

    dane = uslugi_ile_odlozyc.zestawienie_roczne(cfg, spolka, 2027, dzisiaj=date(2027, 3, 25))

    cit = dane.wiersze[3]
    assert cit.nalezne.status == "nie_dotyczy"
    assert cit.roznica is None
    assert "brakuje" not in cit.roznica_tekst


def test_zalegla_zaliczka_cit_jest_w_zaleglosciach_i_w_prognozie(tmp_path, spolka):
    """Marzec: 10 000 × 9% = 900 zł, nie więcej niż próg 1000 zł, więc wpłaty nie ma. Kwiecień: narastająco
    20 000 × 9% = 1800 zł, termin 20.05.2027. Jedna pozycja 1800 zł, a po wpłacie 1800 zł żadnej."""
    cfg = _cfg_spolki(tmp_path / "spolka")
    ustal_kartoteke_cit(spolka)
    uslugi_ksiegi.zaksieguj_dekret(
        spolka,
        kontekst=kontekst_testowy("sprzedaż kwietnia"),
        data_operacji=date(2027, 4, 12),
        data_zaksiegowania=date(2027, 4, 12),
        opis="Faktura sprzedaży 2/2027",
        pozycje=[
            PozycjaDekretu(konto_numer="200", strona="Wn", kwota=Decimal("10000.00")),
            PozycjaDekretu(konto_numer="700", strona="Ma", kwota=Decimal("10000.00")),
        ],
    )
    dzien = date(2027, 6, 1)

    def zalegle() -> list[tuple[str, date, Decimal | None]]:
        wynik = uslugi_zaleglosci.zaleglosci(cfg, spolka, dzisiaj=dzien)
        return [(z.okres, z.termin, z.brakuje) for z in wynik.pozycje if z.obowiazek == "Zaliczka CIT"]

    assert zalegle() == [("2027-04", date(2027, 5, 20), Decimal("1800"))]
    prognoza = uslugi_prognoza.prognoza_gotowki(cfg, spolka, dzisiaj=dzien)
    assert ("Zaliczka CIT (po terminie)", Decimal("1800")) in [(w.nazwa, w.pozostalo) for w in prognoza.wplaty]

    wplaty.zapisz(
        spolka,
        rodzaj=wplaty.RODZAJ_ZALICZKA_CIT,
        data_wplaty=date(2027, 5, 25),
        okres="2027-04",
        kwota=Decimal("1800.00"),
    )
    assert zalegle() == []


def test_spolka_na_ryczalcie_nie_ma_zaliczek_cit(tmp_path, spolka):
    """Ryczałt od dochodów spółek nie zna zaliczek z art. 25 ustawy o CIT: brak miesięcy i brak zaległości."""
    cfg = _cfg_spolki(tmp_path / "spolka")
    uslugi_cit.ustal_profil(
        spolka,
        kontekst=kontekst_testowy("kartoteka CIT"),
        obowiazuje_od=START_SPOLKI,
        status_podatnika="ryczalt",
        czestotliwosc_zaliczek="miesieczna",
        podstawa="ZAW-RD, art. 28j ust. 1 pkt 7 ustawy o CIT",
    )
    (okres_id,) = [int(w[0]) for w in spolka.execute("SELECT id FROM okres_obrotowy")]

    assert uslugi_cit.miesiace_zaliczek(cfg, spolka, okres_id=okres_id) == ()
    wynik = uslugi_zaleglosci.zaleglosci(cfg, spolka, dzisiaj=date(2027, 6, 1))
    assert not [z for z in wynik.pozycje if z.obowiazek == "Zaliczka CIT"]
    assert not [n for n in wynik.nie_sprawdzono if n.obowiazek == "zaliczka CIT"]


@pytest.mark.parametrize(
    ("start", "oczekiwane"),
    [
        # Rok rozpoczęcia to 2027 (okres 1.01-31.12.2027): kwartały kalendarzowe, granice w marcu, czerwcu,
        # wrześniu i grudniu (art. 25 ust. 1b).
        (date(2027, 1, 1), ("2027-03", "2027-06", "2027-09", "2027-12")),
        # Spółka zaczęła w 2026, więc 2027 to rok poza rozpoczęciem: kwartały nie przysługują, zaliczki
        # miesięczne, czyli 12 miesięcy (art. 25 ust. 1a).
        (date(2026, 6, 1), tuple(f"2027-{m:02d}" for m in range(1, 13))),
    ],
)
def test_rozpoczynajacy_kwartalne_zaliczki_tylko_w_roku_rozpoczecia(tmp_path, spolka, start, oczekiwane):
    """C062#6: kartoteka „rozpoczynający” z zaliczkami kwartalnymi dawała kwartały także w drugim roku. Lista
    miesięcy (`uslugi.cit.miesiace_zaliczek`) teraz zależy od daty rozpoczęcia z configu. Dla 2027 ręcznie:
    kwartały kalendarzowe kończą się w marcu, czerwcu, wrześniu i grudniu, czyli 4 miesiące. Dla roku poza
    rozpoczęciem 12 miesięcy. Bez poprawki drugi przypadek dostawał 4 miesiące i test jest czerwony."""
    cfg = _cfg_spolki(tmp_path / "spolka", start=start)
    uslugi_cit.ustal_profil(
        spolka,
        kontekst=kontekst_testowy("kartoteka CIT"),
        obowiazuje_od=START_SPOLKI,
        status_podatnika="rozpoczynajacy",
        czestotliwosc_zaliczek="kwartalna",
        podstawa="Rozpoczęcie działalności, art. 25 ust. 1b ustawy o CIT",
    )
    (okres_id,) = [int(w[0]) for w in spolka.execute("SELECT id FROM okres_obrotowy")]

    assert uslugi_cit.miesiace_zaliczek(cfg, spolka, okres_id=okres_id) == oczekiwane


def test_cit_okres_dluzszy_niz_rok_wplaty_z_tego_samego_okresu_odejmuja_sie(tmp_path):
    """Pierwszy okres spółki 2026-10..2027-12 (15 miesięcy, niekalendarzowy). Za
    2026-10..2026-12 zapłacono po 100 zł (300 zł). Zestawienie roku 2027 musi
    odjąć te wpłaty: należne 900,00 zł (dochod 10 000 zł × 9%), różnica 600,00 zł w progu art. 25 ust. 18.
    Gdyby wpłacone liczyły się tylko z roku kalendarzowego 2027, brakowałoby 900,00 zł,
    czyli zapłacona zaliczka wypadłaby z rozliczenia."""
    cfg = _cfg_spolki(tmp_path / "spolka", start=date(2026, 10, 1))
    conn = zbuduj_spolke(
        tmp_path / "spolka",
        od=date(2026, 10, 1),
        do=date(2027, 12, 31),
        nazwa_okresu="2026/2027",
        podstawa="pierwszy okres spółki od 1.10.2026",
    )
    try:
        ustal_kartoteke_cit(conn, od=date(2026, 10, 1))
        for miesiac, dzien in (("2026-10", date(2026, 11, 20)), ("2026-11", date(2026, 12, 20)), ("2026-12", date(2027, 1, 20))):
            wplaty.zapisz(
                conn,
                rodzaj=wplaty.RODZAJ_ZALICZKA_CIT,
                data_wplaty=dzien,
                okres=miesiac,
                kwota=Decimal("100.00"),
            )

        dane = uslugi_ile_odlozyc.zestawienie_roczne(cfg, conn, 2027, dzisiaj=date(2027, 3, 25))

        cit = dane.wiersze[3]
        assert cit.nalezne.kwota == Decimal("900.00")
        assert cit.wplacone == Decimal("300.00")
        assert cit.roznica_tekst == "nie wpłaca się: różnica 600,00 zł mieści się w progu art. 25 ust. 18"
    finally:
        conn.close()


def test_rezerwa_spolki_razem_to_vat_bo_pit_i_skladka_nie_dotycza(tmp_path, spolka):
    """Rezerwa miesiąca spółki (ekran `ile_odlozyc`, nie zestawienie): PIT i składka
    „nie dotyczą”, więc „Odłóż razem” to sam VAT z wpłaty klienta, 230,00 zł. „nie dotyczy”
    to prawdziwe zero, a nie „nieznana”, więc razem nie gaśnie."""
    cfg = _cfg_spolki(tmp_path / "spolka")
    faktura_id = faktura_z_vatem(spolka, numer="FV/2027/1", data="2027-03-10", rok=2027)
    wplata_klienta(spolka, faktura_id=faktura_id, data="2027-03-20")

    dane = uslugi_ile_odlozyc.ile_odlozyc(cfg, spolka, "2027-03", dzisiaj=date(2027, 3, 25))

    assert dane.vat.kwota == Decimal("230.00")
    assert dane.pit.status == "nie_dotyczy" and dane.zdrowotna.status == "nie_dotyczy"
    assert dane.razem.status == "kwota" and dane.razem.kwota == Decimal("230.00")


def test_cit_spolki_bez_kartoteki_to_nieznana_nie_zero(tmp_path, spolka):
    """Spółka bez kartoteki CIT (`podatki.profil_cit_nieustalony`): należne CIT są
    „nieznana”, nie zerem i nie wyjątkiem ekranu."""
    cfg = _cfg_spolki(tmp_path / "spolka")

    dane = uslugi_ile_odlozyc.zestawienie_roczne(cfg, spolka, 2027, dzisiaj=date(2027, 3, 25))

    assert dane.wiersze[3].nalezne.status == "nieznana"


def test_cit_odmowa_dnia_poza_okresem_to_nieznana(tmp_path, spolka, monkeypatch):
    """`podatki.cit_dzien_poza_okresem` z silnika zaliczki CIT to „nieznana” z
    powodem, tak jak brak kartoteki. Odmowa wstrzyknięta przez monkeypatch: domena
    nie daje prostego wejścia, które wywoła ją od strony miesiąca."""
    cfg = _cfg_spolki(tmp_path / "spolka")
    ustal_kartoteke_cit(spolka)

    def _odmowa(*_args, **_kwargs):
        raise PodatkiError("dzień poza okresem", kod="podatki.cit_dzien_poza_okresem")

    monkeypatch.setattr(uslugi_cit, "zaliczka", _odmowa)

    dane = uslugi_ile_odlozyc.zestawienie_roczne(cfg, spolka, 2027, dzisiaj=date(2027, 3, 25))

    assert dane.wiersze[3].nalezne.status == "nieznana"


def test_cit_miesiac_bez_okresu_obrotowego_to_nieznana_z_powodem(tmp_path, spolka):
    """Rok 2028 (dziś 15.01.2028) nie ma okresu obrotowego: okres spółki kończy się
    31.12.2027, więc zaliczka CIT nie ma w czym się liczyć. Należne są „nieznana”
    z powodem, a nie zerem."""
    cfg = _cfg_spolki(tmp_path / "spolka")
    ustal_kartoteke_cit(spolka)

    dane = uslugi_ile_odlozyc.zestawienie_roczne(cfg, spolka, 2028, dzisiaj=date(2028, 1, 15))

    cit = dane.wiersze[3]
    assert cit.nalezne.status == "nieznana"
    assert "okresu obrotowego" in cit.nalezne.powod


def test_cit_skladnik_bez_stawki_bilansowej_z_kosztem_to_nieznana_z_powodem(tmp_path, spolka):
    """Jednorazowy składnik z lutego 2027 bez stawki bilansowej ma koszt podatkowy przed marcem,
    więc należne CIT są „nieznana” z komunikatem o stawce, a nie zerem ani wyjątkiem ekranu."""
    cfg = _cfg_spolki(tmp_path / "spolka")
    ustal_kartoteke_cit(spolka)
    spolka.execute(
        """
        INSERT INTO srodek_trwaly (
            nazwa, kst, data_przyjecia, wartosc_poczatkowa,
            stawka_amortyzacji_roczna, rodzaj_skladnika, metoda_amortyzacji
        ) VALUES ('Serwer', '491', '2027-02-10', '50000', '0.20', 'srodek_trwaly', 'jednorazowa')
        """
    )
    spolka.commit()

    dane = uslugi_ile_odlozyc.zestawienie_roczne(cfg, spolka, 2027, dzisiaj=date(2027, 3, 25))

    cit = dane.wiersze[3]
    assert cit.nalezne.status == "nieznana"
    assert "stawki amortyzacji bilansowej" in cit.nalezne.powod


def test_cit_konto_dwustronne_z_obrotem_to_nieznana_nie_wyjatek(tmp_path, spolka):
    """Konto 705 z typem „dwustronne” i obrotem Ma 500 zł odmawia przychodu CIT
    (`ksiegi.przychod_konto_dwustronne`). Odmowa ma wyjść jako „nieznana” z numerem konta w
    wierszu CIT, a nie jako wyjątek, bo ten wyjątek zablokowałby całe zestawienie roku.
    Liczby policzone ręcznie: 500 zł na koncie 705 to zapis, którego program nie wie, czy jest
    przychodem."""
    cfg = _cfg_spolki(tmp_path / "spolka")
    ustal_kartoteke_cit(spolka)
    uslugi_ksiegi.dodaj_konto(
        spolka,
        kontekst=kontekst_testowy("konto przychodowe dwustronne"),
        numer="705",
        nazwa="Inne przychody testowe",
        rodzaj="wynikowe",
        typ_salda="dwustronne",
        obowiazuje_od=START_SPOLKI,
    )
    uslugi_ksiegi.zaksieguj_dekret(
        spolka,
        kontekst=kontekst_testowy("przychód na koncie 705"),
        data_operacji=date(2027, 3, 1),
        data_zaksiegowania=date(2027, 3, 1),
        opis="Przychód na koncie 705",
        pozycje=[
            PozycjaDekretu(konto_numer="200", strona="Wn", kwota=Decimal("500")),
            PozycjaDekretu(konto_numer="705", strona="Ma", kwota=Decimal("500")),
        ],
    )

    dane = uslugi_ile_odlozyc.zestawienie_roczne(cfg, spolka, 2027, dzisiaj=date(2027, 3, 25))

    cit = dane.wiersze[3]
    assert cit.nalezne.status == "nieznana"
    assert "705" in cit.nalezne.powod


def _sprzedaz_netto(conn, data: date, kwota: str) -> None:
    """Sprzedaż bez VAT: należność 200 (Wn) i przychód 700 (Ma)."""
    uslugi_ksiegi.zaksieguj_dekret(
        conn,
        kontekst=kontekst_testowy("sprzedaż testowa"),
        data_operacji=data,
        data_zaksiegowania=data,
        opis="Sprzedaż testowa",
        pozycje=[
            PozycjaDekretu(konto_numer="200", strona="Wn", kwota=Decimal(kwota)),
            PozycjaDekretu(konto_numer="700", strona="Ma", kwota=Decimal(kwota)),
        ],
    )


def test_cit_roku_obrotowego_spolki_nie_wlicza_zaliczki_z_poprzedniego_okresu(tmp_path):
    """Okres spółki 01.07.2026–30.06.2027, zestawienie roku 2026 na 21.12.2026.

    Liczby policzone ręcznie: sprzedaż 10 000 zł netto 10.08.2026 w okresie; dochód
    narastająco do 31.12.2026 = 10 000 zł, podatek 9 % = 900,00 zł (należne). Sprzedaż
    z `zbuduj_spolke` z 10.03.2027 leży po 31.12.2026 i nie wchodzi. Zaliczka 500 zł za
    maj 2026 należy do okresu 2025/2026, więc nie wlicza się. Zaliczka 300 zł za lipiec
    2026 się wlicza: wpłacone 300,00 zł, różnica 600,00 zł w progu art. 25 ust. 18. Gdyby rok kalendarzowy
    sumował wpłaty od stycznia, wpłacone wyniosłyby 800,00 zł, a brakowałoby 100,00 zł.
    Uwaga podaje daty okresu obrotowego, a nie roku kalendarzowego."""
    cfg = _cfg_spolki(tmp_path / "spolka", start=date(2026, 7, 1))
    conn = zbuduj_spolke(
        tmp_path / "spolka",
        od=date(2026, 7, 1),
        do=date(2027, 6, 30),
        nazwa_okresu="2026/2027",
    )
    try:
        ustal_kartoteke_cit(conn, od=date(2026, 7, 1))
        _sprzedaz_netto(conn, date(2026, 8, 10), "10000.00")
        wplaty.zapisz(
            conn,
            rodzaj=wplaty.RODZAJ_ZALICZKA_CIT,
            data_wplaty=date(2026, 6, 20),
            okres="2026-05",
            kwota=Decimal("500.00"),
        )
        wplaty.zapisz(
            conn,
            rodzaj=wplaty.RODZAJ_ZALICZKA_CIT,
            data_wplaty=date(2026, 8, 20),
            okres="2026-07",
            kwota=Decimal("300.00"),
        )

        dane = uslugi_ile_odlozyc.zestawienie_roczne(cfg, conn, 2026, dzisiaj=date(2026, 12, 21))

        assert dane.do_miesiaca == "2026-12"
        cit = dane.wiersze[3]
        assert cit.nalezne.status == "kwota" and cit.nalezne.kwota == Decimal("900.00")
        assert cit.wplacone == Decimal("300.00")
        assert cit.roznica_tekst == "nie wpłaca się: różnica 600,00 zł mieści się w progu art. 25 ust. 18"
        assert any("01.07.2026–30.06.2027" in uwaga for uwaga in dane.uwagi)
    finally:
        conn.close()


def test_cit_roku_kalendarzowego_spolki_bez_zmiany_wyniku(tmp_path):
    """Okres spółki = rok kalendarzowy 2027 (domyślny `zbuduj_spolke`), zestawienie
    na 25.03.2027. Sprzedaż 10 000 zł z 10.03.2027: podatek 900,00 zł. Zaliczki 100 zł
    za styczeń i 200 zł za marzec 2027: wpłacone 300,00 zł, różnica 600,00 zł w progu, ten sam
    wynik co przed poprawką roku obrotowego. Uwaga podaje daty roku kalendarzowego."""
    cfg = _cfg_spolki(tmp_path / "spolka")
    conn = zbuduj_spolke(tmp_path / "spolka")
    try:
        ustal_kartoteke_cit(conn)
        wplaty.zapisz(
            conn,
            rodzaj=wplaty.RODZAJ_ZALICZKA_CIT,
            data_wplaty=date(2027, 2, 20),
            okres="2027-01",
            kwota=Decimal("100.00"),
        )
        wplaty.zapisz(
            conn,
            rodzaj=wplaty.RODZAJ_ZALICZKA_CIT,
            data_wplaty=date(2027, 3, 20),
            okres="2027-03",
            kwota=Decimal("200.00"),
        )

        dane = uslugi_ile_odlozyc.zestawienie_roczne(cfg, conn, 2027, dzisiaj=date(2027, 3, 25))

        assert dane.do_miesiaca == "2027-03"
        cit = dane.wiersze[3]
        assert cit.nalezne.kwota == Decimal("900.00")
        assert cit.wplacone == Decimal("300.00")
        assert cit.roznica_tekst == "nie wpłaca się: różnica 600,00 zł mieści się w progu art. 25 ust. 18"
        assert any("01.01.2027–31.12.2027" in uwaga for uwaga in dane.uwagi)
    finally:
        conn.close()


def test_kwartalna_zaliczka_pit_nie_pokazuje_zera_w_miesiacu_bez_platnosci(tmp_path, conn):
    """Profil z zaliczkami kwartalnymi (art. 44 ustawy o PIT). Zaliczka jest płatna dopiero w marcu za
    cały kwartał, więc silnik daje w styczniu 0 zł. Przed poprawką rezerwa pokazywała PIT
    „0,00 zł” i liczyła „razem” bez PIT. Teraz PIT w styczniu i lutym to „nieznana” z nazwą
    miesiąca płatności, a razem też nie jest sumą. Marzec (koniec kwartału) zostaje kwotą."""
    cfg = _cfg(tmp_path)
    zapisz_profil(conn, zaliczki_sposob="kwartalne")

    styczen = uslugi_ile_odlozyc.ile_odlozyc(cfg, conn, "2026-01", dzisiaj=_DZISIAJ)

    assert styczen.pit.status == "nieznana"
    assert "płatna w marcu" in styczen.pit.powod
    assert styczen.razem.status == "nieznana"
    marzec = uslugi_ile_odlozyc.ile_odlozyc(cfg, conn, "2026-03", dzisiaj=_DZISIAJ)
    assert marzec.pit.status == "kwota"


def test_wplyw_z_rachunku_w_euro_ma_kod_waluty_a_nie_zl(tmp_path, conn):
    """Wpływ 1000 EUR z rachunku w euro bez dopasowanej faktury ma być „1000,00 EUR”, a nie „1000,00 zł”.
    Wpływ 1230 zł z rachunku w złotych zostaje „1230,00 zł”. Wpływ 500 EUR oznaczony jako „brak dopasowania”
    nie wchodzi do „kwoty w złotych”: uwaga liczy go jako wpływ w walucie obcej, bez sumy. Przed poprawką
    wszystkie kwoty miały „zł” i uwaga podawała „500,00 zł”."""
    cfg = _cfg(tmp_path)
    zapisz_profil(conn)
    zaksieguj_marzec(conn, cfg)
    wplata_klienta(conn, faktura_id=1)
    wplata_klienta(
        conn, faktura_id=None, kwota="1000.00", data="2026-03-21", rachunek=RACHUNEK_EUR, waluta_rachunku="EUR"
    )
    zwrot = wplata_klienta(
        conn, faktura_id=None, kwota="500.00", data="2026-03-22", rachunek=RACHUNEK_EUR, waluta_rachunku="EUR"
    )
    conn.execute("INSERT INTO wyciag_pozycja_bez_dopasowania (pozycja_id) VALUES (?)", (zwrot,))
    conn.commit()

    dane = uslugi_ile_odlozyc.ile_odlozyc(cfg, conn, "2026-03", dzisiaj=_DZISIAJ)

    assert {w.kwota_tekst for w in dane.wplaty} == {"1230,00 zł", "1000,00 EUR"}
    assert dane.vat.status == "nieznana"
    assert any("brak dopasowania" in u and "walucie obcej" in u and ": 1." in u for u in dane.uwagi)
    assert not any("500,00 zł" in u for u in dane.uwagi)


def _cfg_jdg_zakonczona(tmp_path) -> Konfiguracja:
    """JDG od 1.01.2026, zakończona 31.03.2026 (`[dzialalnosc] data_zakonczenia`)."""
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": "1122003017", "forma_prawna": "jdg"},
            "dzialalnosc": {
                "data_rozpoczecia": date(2026, 1, 1),
                "data_zakonczenia": date(2026, 3, 31),
            },
            "sciezki": {"eksport": "eksport", "biezace": "biezace"},
            "jpk": {},
        },
    )


def test_zestawienie_po_zakonczeniu_nie_liczy_miesiecy_po_nim(tmp_path, conn):
    """JDG zakończona 31.03.2026, zestawienie na 21.12.2026: kwiecień–grudzień nie są należne.
    Należne są te same co bez zakończenia: VAT 230,00 zł (faktura marca, jak w teście do marca),
    PIT 190,00 zł (podstawa 1000,00 zł × 19%, liczone ręcznie) i składka z tego samego silnika
    za Jan–Mar. Przed poprawką wiersz składki dolicza sumy za kwiecień–grudzień."""
    cfg = _cfg_jdg_zakonczona(tmp_path)
    zapisz_profil(conn)
    zaksieguj_marzec(conn, cfg)
    cfg_bez_konca = _cfg(tmp_path)

    na_koniec = uslugi_ile_odlozyc.zestawienie_roczne(cfg, conn, 2026, dzisiaj=date(2026, 12, 21))
    do_marca = uslugi_ile_odlozyc.zestawienie_roczne(cfg_bez_konca, conn, 2026, dzisiaj=_DZISIAJ)

    vat, pit, zdrowotna, _cit = na_koniec.wiersze
    assert vat.nalezne.kwota == Decimal("230.00")
    assert pit.nalezne.kwota == Decimal("190.00")
    assert zdrowotna.nalezne == do_marca.wiersze[2].nalezne
    assert zdrowotna.roznica_tekst == do_marca.wiersze[2].roznica_tekst
    assert any("31.03.2026" in u for u in na_koniec.uwagi)


def test_zestawienie_roku_po_zakonczeniu_to_zero_nie_brakuje(tmp_path, conn):
    """Rok 2027 po zakończeniu 31.03.2026: brak miesięcy działalności, więc VAT, PIT i składka
    są zerem (fakt z zakresu), a nie „nieznana” ani „brakuje”. Ręcznie: 0 miesięcy × kwota = 0,00 zł."""
    cfg = _cfg_jdg_zakonczona(tmp_path)
    zapisz_profil(conn)
    zaksieguj_marzec(conn, cfg)

    dane = uslugi_ile_odlozyc.zestawienie_roczne(cfg, conn, 2027, dzisiaj=date(2027, 3, 25))

    vat, pit, zdrowotna, _cit = dane.wiersze
    assert vat.nalezne.kwota == Decimal("0")
    assert pit.nalezne.kwota == Decimal("0")
    assert zdrowotna.nalezne.kwota == Decimal("0")


# --- kwartalny VAT i kwartalna zaliczka PIT po zakończeniu działalności ----


def _cfg_z_koncem(tmp_path, koniec: date, *, od: date = date(2026, 1, 1)) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": "1122003017", "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": od, "data_zakonczenia": koniec},
            "sciezki": {"eksport": "eksport", "biezace": "biezace"},
            "jpk": {},
        },
    )


def _ksiegi_sprzedaz_styczen(conn) -> None:
    """Remanent 2026 i sprzedaż 10.01 netto 1000 zł (VAT 230 zł) zaksięgowana w KPiR, jak
    `zaksieguj_marzec`, tylko z datą stycznia. Ręcznie: PIT liniowy 19% z 1000 zł = 190,00 zł."""
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0")
    )
    rv.zasilanie_sprzedaz(
        conn, faktura_z_vatem(conn, numer="FV/2026/1", data="2026-01-10", nr_w_roku=1)
    )
    kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac="2026-01",
        data_zdarzenia=date(2026, 1, 10),
        kraj_kontrahenta="PL",
        nip_kontrahenta="1111111111",
        nazwa_kontrahenta="Gmina Testowa",
        opis="Usługa",
        kwota_netto=Decimal("1000"),
        nip_pracodawcow=[],
    )


def test_vat_kwartalny_z_koncem_28_02_liczy_caly_kwartal(tmp_path, conn):
    """Kwartalnik kończy działalność 28.02.2026; sprzedaż 10.01 netto 1000 zł, VAT 230,00 zł.
    Ręcznie: należny VAT za I kwartał = 230,00 zł, płatny w marcu (3. miesiąc kwartału). Bez poprawki
    zestawienie dawało 0,00 zł, bo miesiące po końcu działalności nie były liczone."""
    cfg = _cfg_z_koncem(tmp_path, date(2026, 2, 28))
    zapisz_profil(conn, czestotliwosc_jpk="kwartalna")
    # Deklaracji za poprzedni kwartał w programie nie ma, więc P_39 kwartału (okres `2026-03`)
    # wpisuje człowiek jako zero, jak w `test_vat_kwartalny_z_koncem_31_05_liczy_kwartal_kwietniowy`.
    uslugi_jpk.ustaw_nadwyzke_otwarcia(cfg, conn, "2026-03", "0", kontekst=kontekst_testowy("nadwyżka P_39"))
    rv.zasilanie_sprzedaz(
        conn, faktura_z_vatem(conn, numer="FV/2026/1", data="2026-01-10", nr_w_roku=1)
    )

    dane = uslugi_ile_odlozyc.zestawienie_roczne(cfg, conn, 2026, dzisiaj=_DZISIAJ)

    assert dane.wiersze[0].nalezne.kwota == Decimal("230.00")


def test_vat_kwartalny_z_koncem_31_05_liczy_kwartal_kwietniowy(tmp_path, conn):
    """Kwartalnik kończy działalność 31.05.2026; sprzedaż 10.04 netto 1000 zł, VAT 230,00 zł.
    Ręcznie: VAT za II kwartał = 230,00 zł, płatny w czerwcu, czyli już po końcu działalności.
    P_39 czerwca to nadwyżka z deklaracji za I kwartał, której program nie ma: I kwartał nie ma
    sprzedaży, więc jest zero i wpisuje je człowiek."""
    cfg = _cfg_z_koncem(tmp_path, date(2026, 5, 31))
    zapisz_profil(conn, czestotliwosc_jpk="kwartalna")
    rv.zasilanie_sprzedaz(
        conn, faktura_z_vatem(conn, numer="FV/2026/1", data="2026-04-10", nr_w_roku=1)
    )
    uslugi_jpk.ustaw_nadwyzke_otwarcia(
        cfg, conn, "2026-06", "0", kontekst=kontekst_testowy("nadwyżka P_39")
    )

    dane = uslugi_ile_odlozyc.zestawienie_roczne(cfg, conn, 2026, dzisiaj=date(2026, 6, 25))

    assert dane.do_miesiaca == "2026-06"
    assert dane.wiersze[0].nalezne.kwota == Decimal("230.00")


def test_zestawienie_pit_kwartalny_z_koncem_28_02_liczy_zaliczke_za_marzec(tmp_path, conn):
    """Zaliczki kwartalne, koniec 28.02.2026. Zaliczka PIT za I kwartał jest płatna w marcu.
    Ręcznie: 1000 zł × 19% = 190,00 zł (składka nie była zapłacona, więc nic nie odlicza się).
    Składka za marzec nie jest należna, więc do składki w zestawieniu nie wchodzi."""
    cfg = _cfg_z_koncem(tmp_path, date(2026, 2, 28))
    zapisz_profil(conn, czestotliwosc_jpk="kwartalna", zaliczki_sposob="kwartalne")
    _ksiegi_sprzedaz_styczen(conn)

    dane = uslugi_ile_odlozyc.zestawienie_roczne(cfg, conn, 2026, dzisiaj=_DZISIAJ)

    assert dane.wiersze[1].nalezne.kwota == Decimal("190.00")


def test_rezerwa_3_miesiaca_kwartalu_po_koncu_liczy_pit_bez_skladki(tmp_path, conn):
    """Rezerwa za marzec przy końcu 28.02.2026 i kwartalnej zaliczce: PIT 190,00 zł (ręcznie, jak wyżej),
    składka zdrowotna nie dotyczy, bo po zakończeniu nie należy się już za żaden miesiąc."""
    cfg = _cfg_z_koncem(tmp_path, date(2026, 2, 28))
    zapisz_profil(conn, czestotliwosc_jpk="kwartalna", zaliczki_sposob="kwartalne")
    _ksiegi_sprzedaz_styczen(conn)

    marzec = uslugi_ile_odlozyc.ile_odlozyc(cfg, conn, "2026-03", dzisiaj=_DZISIAJ)

    assert marzec.pit.kwota == Decimal("190.00")
    assert marzec.zdrowotna.status == "nie_dotyczy"


def test_rezerwa_kwartalnika_od_polowy_miesiaca_nie_pokazuje_zera_pit(tmp_path, conn):
    """Start 15.02.2026, zaliczki kwartalne od tego dnia: rezerwa za luty nie ma zaliczki (to nie
    jest miesiąc płatności), więc PIT jest „nieznana” z powodem, a nie 0,00 zł z miesięcznej stawki."""
    cfg = _cfg(tmp_path, od=date(2026, 2, 15))
    zapisz_profil(conn, od=date(2026, 2, 15), czestotliwosc_jpk="kwartalna", zaliczki_sposob="kwartalne")
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 2, 15), wartosc=Decimal("0")
    )

    luty = uslugi_ile_odlozyc.ile_odlozyc(cfg, conn, "2026-02", dzisiaj=_DZISIAJ)

    assert luty.pit.status == "nieznana"
    assert "kwartalna" in luty.pit.powod


def test_powod_spolki_cywilnej_ma_poprawna_odmiane(tmp_path, conn):
    """Powód dla spółki cywilnej: „płacą je wspólnicy” (liczba mnoga, rodzaj męski), nie „płaczy”."""
    cfg = _cfg_spolki_cywilnej(tmp_path)
    zapisz_profil(conn)

    dane = uslugi_ile_odlozyc.ile_odlozyc(cfg, conn, "2026-03", dzisiaj=_DZISIAJ)

    assert "płacą je wspólnicy" in dane.pit.powod
    assert "płaczy" not in dane.pit.powod


# --- Płatności: kwartalna zaliczka PIT za kwartał zakończenia (uwaga 17) ---


def test_platnosci_kwartalna_zaliczka_po_koncu_jak_w_zestawieniu(tmp_path, conn):
    """Zaliczki kwartalne, działalność zakończona 28.02.2026. Płatności za marzec mają zaliczkę PIT za I kwartał:
    1000 zł × 19% = 190,00 zł (ręcznie), termin 20.04.2026. Ta sama kwota co zestawienie roku. Składki zdrowotnej
    za marzec nie ma, bo po zakończeniu nie należy się za żaden miesiąc."""
    cfg = _cfg_z_koncem(tmp_path, date(2026, 2, 28))
    zapisz_profil(conn, czestotliwosc_jpk="kwartalna", zaliczki_sposob="kwartalne")
    _ksiegi_sprzedaz_styczen(conn)

    marzec = uslugi_rozliczenie.platnosci_miesiaca(cfg, conn, "2026-03", dzisiaj=_DZISIAJ)
    zestawienie = uslugi_ile_odlozyc.zestawienie_roczne(cfg, conn, 2026, dzisiaj=_DZISIAJ)

    (pit,) = [p for p in marzec.pozycje if p.rodzaj == wplaty.RODZAJ_ZALICZKA_PIT]
    assert pit.kwota == Decimal("190.00")
    assert pit.kwota == zestawienie.wiersze[1].nalezne.kwota
    assert pit.termin == "2026-04-20"
    assert [p for p in marzec.pozycje if p.rodzaj == wplaty.RODZAJ_SKLADKA_ZDROWOTNA] == []


# --- VAT po utracie zwolnienia i status nieustalony (uwaga 8) ---


def test_utrata_zwolnienia_liczy_vat_miesiaca_utraty_miesiecznie(cfg_conn):
    """Liczby ręcznie. Scenariusz `test_vat_utrata_cd`: zwolniony podatnik, 01.08 zw 200 000,00 zł netto,
    05.08 23% netto 50 000,00 zł (suma 250 000 > 240 000, utrata od 05.08). Sierpień ma status `utrata`,
    więc VAT idzie torem miesięcznym: 50 000 × 23% = 11 500,00 zł. Styczeń–lipiec są zwolnione i nie
    wnoszą VAT. Przed poprawką sierpień szedł przez profil zwolniony, był pomijany, więc należny VAT wynosił 0,00 zł."""
    cfg, conn = cfg_conn
    _sprzedaz(
        conn, numer="FV/2026/1", data="2026-08-01", stawka="zw", netto="200000.00", vat="0.00", tryb_zwolniony=True
    )
    _sprzedaz(conn, numer="FV/2026/2", data="2026-08-05", stawka="23", netto="50000.00", vat="11500.00")
    uslugi_jpk.ustaw_nadwyzke_otwarcia(cfg, conn, "2026-08", "0", kontekst=kontekst_testowy("nadwyżka P_39"))

    # Sam należny VAT (`_vat_nalezny`, wiersz zestawienia): scenariusz nie ma KPiR, więc PIT bym nie policzył.
    vat = uslugi_ile_odlozyc._vat_nalezny(cfg, conn, 2026, 8)

    assert vat.status == "kwota"
    assert vat.kwota == Decimal("11500.00")


def test_zestawienie_status_vat_nieustalony_daje_odmowe_a_nie_zera(tmp_path, conn):
    """Profil zaczyna się 1.03.2026, a config nie ma statusu VAT. Za styczeń status VAT jest nieustalony,
    więc zestawienie pokazuje VAT „nieznana” z powodem, a nie 0,00 zł ani miesięczną liczbę."""
    cfg = _cfg(tmp_path)
    # Brak klucza `status_vat` w configu to domyślne „niezarejestrowany” (core/config.py), a nie brak wiedzy.
    # Pusty napis to właściwe „nie podano”, więc status za miesiąc bez profilu jest nieustalony.
    cfg.dane_surowe["dzialalnosc"]["status_vat"] = ""
    zapisz_profil(conn, od=date(2026, 3, 1))

    dane = uslugi_ile_odlozyc.zestawienie_roczne(cfg, conn, 2026, dzisiaj=date(2026, 3, 25))

    vat = dane.wiersze[0].nalezne
    assert vat.status == "nieznana"
    assert vat.kwota is None
    assert "Nie wiadomo, czy podatnik był czynny w 2026-01" in vat.powod


@pytest.mark.parametrize("status_w_configu", ["", "czynny"])
def test_zestawienie_spolki_bez_kartoteki_vat_wskazuje_kartoteke_a_nie_profil(tmp_path, status_w_configu):
    """Nowa spółka bez wpisu kartoteki statusu VAT: status w configu (pusty albo „czynny”) nie zastępuje kartoteki,
    więc VAT za styczeń jest „nieznana”. Powód wskazuje kartotekę statusu VAT spółki i niesie radę z
    `uslugi.vat_spolki`, bez słowa „profil”, bo spółka nie ma ekranu profilu."""
    katalog = tmp_path / "spolka"
    conn = zbuduj_spolke(katalog)
    try:
        ustal_kartoteke_cit(conn)
        cfg = _cfg_spolki(katalog)
        cfg.dane_surowe["dzialalnosc"]["status_vat"] = status_w_configu

        dane = uslugi_ile_odlozyc.zestawienie_roczne(cfg, conn, 2027, dzisiaj=date(2027, 3, 25))

        vat = dane.wiersze[0].nalezne
        assert vat.status == "nieznana"
        assert vat.kwota is None
        assert "profil" not in vat.powod.lower()
        assert "kartotek" in vat.powod
        assert "`vat-spolki ustal" in vat.powod
    finally:
        conn.close()


def test_zestawienie_jdg_bez_profilu_zostaje_przy_swoim_tekscie(tmp_path, conn):
    """Ta sama sytuacja co w spółce (brak wpisu, status w configu pusty) dla JDG: tekst o profilu zostaje bez zmian,
    bo JDG ma profil i ekran „Profile podatkowe”."""
    cfg = _cfg(tmp_path)
    cfg.dane_surowe["dzialalnosc"]["status_vat"] = ""
    zapisz_profil(conn, od=date(2026, 3, 1))

    dane = uslugi_ile_odlozyc.zestawienie_roczne(cfg, conn, 2026, dzisiaj=date(2026, 3, 25))

    assert dane.wiersze[0].nalezne.powod == (
        "Nie wiadomo, czy podatnik był czynny w 2026-01: brak profilu obejmującego ten dzień. "
        "Uzupełnij profil w kartotece („Profile podatkowe”)."
    )


@pytest.fixture
def baza_bez_zbiegu(tmp_path):
    """Baza z właścicielem bez okresu 05 10 z `zasiej_zbieg_tytulow`: test zakłada kartotekę ubezpieczeń sam."""
    polaczenie = db.polacz(tmp_path / "bez_zbiegu.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


def _zbieg_zamkniety(conn, koniec: date) -> None:
    """Okres 05 10 00 jak w `zasiej_zbieg_tytulow`, tyle że kończy się `koniec`, w dniu zakończenia działalności."""
    from eliczydlo.podatki import ubezpieczenie

    uid = ubezpieczenie.zapisz_ubezpieczonego(
        conn, imie="Jan", nazwisko="Testowy", pesel=PESEL_ZBIEGU_TYTULOW, rola="wlasciciel"
    )
    ubezpieczenie.zapisz_okres(
        conn,
        ubezpieczony_id=uid,
        kod_tytulu="05 10 00",
        obowiazuje_od=date(2020, 1, 1),
        obowiazuje_do=koniec,
        podstawa_zdrowotnej="dochod",
        zakres_skladek=("zdrowotne",),
        podstawa_deklarowana=None,
    )
    ubezpieczenie.zapisz_podstawe_etatu(
        conn, ubezpieczony_id=uid, miesiac_od="2020-01", miesiac_do=None, kwota=Decimal("5000.00")
    )


def _pozycje_marca(cfg, conn):
    return uslugi_rozliczenie.platnosci_miesiaca(cfg, conn, "2026-03", dzisiaj=_DZISIAJ).pozycje


def test_platnosci_po_koncu_marzec_bez_skladek_spolecznych_przy_pelnym_zus(tmp_path, baza_bez_zbiegu):
    """Koniec 28.02.2026, pełny ZUS właściciela (podstawa 5 652,00 zł, okres 05 10 00 otwarty). Za marzec składki
    społeczne nie są należne, bo po zakończeniu nie ma tytułu do ubezpieczenia. Zaliczka PIT jest miesięczna, więc za
    marzec nie ma jej wcale, a VAT kwartalny za marzec (art. 103 ust. 2 ustawy o VAT) jest jedynym zobowiązaniem."""
    conn = baza_bez_zbiegu
    cfg = _cfg_z_koncem(tmp_path, date(2026, 2, 28))
    zasiej_zus_wlasciciela(conn, rok=2026)
    zapisz_profil(conn, czestotliwosc_jpk="kwartalna")
    _ksiegi_sprzedaz_styczen(conn)

    pozycje = _pozycje_marca(cfg, conn)

    assert [p.rodzaj for p in pozycje] == [wplaty.RODZAJ_VAT]


def test_platnosci_za_miesiac_zakonczenia_licza_skladki_spoleczne_za_dni_podlegania(tmp_path, baza_bez_zbiegu):
    """Koniec 15.02.2026 i okres 05 10 00 zamknięty tego dnia. Najniższa podstawa za 15 z 28 dni (art. 18 ust. 9 i 10
    u.s.u.s.): 5 652,00 × 15 / 28 = 3 027,86 zł. Ręcznie: emerytalne 19,52 % = 591,04, rentowe 8 % = 242,23,
    chorobowe 2,45 % = 74,18, wypadkowe 1,67 % = 50,57, FP i FS 2,45 % = 74,18, razem 1 032,20 zł."""
    from eliczydlo.podatki import ubezpieczenie

    conn = baza_bez_zbiegu
    koniec = date(2026, 2, 15)
    cfg = _cfg_z_koncem(tmp_path, koniec)
    uid = ubezpieczenie.zapisz_ubezpieczonego(
        conn, imie="Jan", nazwisko="Testowy", pesel=PESEL_ZBIEGU_TYTULOW, rola="wlasciciel"
    )
    ubezpieczenie.zapisz_okres(
        conn,
        ubezpieczony_id=uid,
        kod_tytulu="05 10 00",
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=koniec,
        podstawa_zdrowotnej="dochod",
        zakres_skladek=("emerytalne", "rentowe", "chorobowe", "wypadkowe"),
        podstawa_deklarowana="5652.00",
    )
    zapisz_profil(conn)
    _ksiegi_sprzedaz_styczen(conn)

    pozycje = uslugi_rozliczenie.platnosci_miesiaca(cfg, conn, "2026-02", dzisiaj=_DZISIAJ).pozycje

    (spoleczne,) = [p for p in pozycje if p.rodzaj == wplaty.RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA]
    assert spoleczne.kwota == Decimal("1032.20")


@pytest.mark.parametrize("koniec", [date(2026, 2, 28), date(2026, 2, 15)], ids=["koniec_miesiaca", "srodek_miesiaca"])
def test_zaliczka_kwartalna_po_koncu_gdy_okres_ubezpieczenia_zamkniety_w_dniu_zakonczenia(
    tmp_path, baza_bez_zbiegu, koniec
):
    """Okres 05 10 00 kończy się w dniu zakończenia, ostatniego dnia lutego 2026 albo 15.02. Zaliczka kwartalna
    za I kwartał to 1000 zł × 19 % = 190,00 zł
    (ręcznie). Ta kwota jest w rezerwie „Ile odłoży”, w zestawieniu rocznym i w Płatnościach za marzec, nie „nieznana”."""
    conn = baza_bez_zbiegu
    cfg = _cfg_z_koncem(tmp_path, koniec)
    _zbieg_zamkniety(conn, koniec)
    zapisz_profil(conn, czestotliwosc_jpk="kwartalna", zaliczki_sposob="kwartalne")
    _ksiegi_sprzedaz_styczen(conn)

    dane = uslugi_podatki.dane_zaliczki(cfg, conn, "2026-02")
    (pit,) = [p for p in _pozycje_marca(cfg, conn) if p.rodzaj == wplaty.RODZAJ_ZALICZKA_PIT]
    rezerwa = uslugi_ile_odlozyc.ile_odlozyc(cfg, conn, "2026-03", dzisiaj=_DZISIAJ)
    zestawienie = uslugi_ile_odlozyc.zestawienie_roczne(cfg, conn, 2026, dzisiaj=_DZISIAJ)

    assert uslugi_podatki.zaliczka_kwartalu_po_zakonczeniu(dane.wynik) == Decimal("190.00")
    assert pit.kwota == Decimal("190.00")
    assert rezerwa.pit.status == "kwota"
    assert rezerwa.pit.kwota == Decimal("190.00")
    assert zestawienie.wiersze[1].nalezne.kwota == Decimal("190.00")


def test_platnosci_po_koncu_marzec_pit_kwartalny_z_vat_kwartalnym(tmp_path, conn):
    """Zaliczki i VAT kwartalne, koniec 28.02.2026. Za marzec są obie należności: PIT 190,00 zł (1000 zł × 19 %) i VAT
    230,00 zł (sprzedaż 1000 zł netto × 23 %, ręcznie). Składki zdrowotnej i społecznej nie ma."""
    cfg = _cfg_z_koncem(tmp_path, date(2026, 2, 28))
    zapisz_profil(conn, czestotliwosc_jpk="kwartalna", zaliczki_sposob="kwartalne")
    _ksiegi_sprzedaz_styczen(conn)

    pozycje = _pozycje_marca(cfg, conn)

    assert [p.rodzaj for p in pozycje] == [wplaty.RODZAJ_ZALICZKA_PIT, wplaty.RODZAJ_VAT]
    assert [p.kwota for p in pozycje] == [Decimal("190.00"), Decimal("230.00")]


def test_platnosci_po_koncu_marzec_pit_miesieczny_z_vat_kwartalnym(tmp_path, conn):
    """Zaliczki PIT miesięczne, VAT kwartalny, koniec 28.02.2026. Miesięczna zaliczka za marzec nie jest należna, więc
    pozycji PIT-36L nie ma. VAT kwartalny za marzec, 230,00 zł (ręcznie), zostaje."""
    cfg = _cfg_z_koncem(tmp_path, date(2026, 2, 28))
    zapisz_profil(conn, czestotliwosc_jpk="kwartalna")
    _ksiegi_sprzedaz_styczen(conn)

    pozycje = _pozycje_marca(cfg, conn)

    assert [p.rodzaj for p in pozycje] == [wplaty.RODZAJ_VAT]
    assert pozycje[0].kwota == Decimal("230.00")


def test_platnosci_po_koncu_marzec_ryczalt_kwartalny_bez_pit_i_skladek(tmp_path, conn):
    """Ryczałt z wpłatami kwartalnymi, koniec 28.02.2026. Zaliczka za I kwartał przypada na marzec: sprzedaż 1000 zł
    w styczniu i 2000 zł w lutym po 17 % (ręcznie, jak w `test_ryczalt_kwartalne`): 170,00 zł + 340,00 zł = 510,00 zł,
    termin 20.04.2026. Nie ma PIT-36L ani składki zdrowotnej."""
    cfg = _cfg_z_koncem(tmp_path, date(2026, 2, 28))
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 1, 1),
        forma_opodatkowania="ryczalt",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        metoda_kasowa=False,
        kod_urzedu_skarbowego="0202",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1",
        wplaty_ryczaltu="kwartalna",
    )
    _wpis_ryczaltu(cfg, conn, date(2026, 1, 10), "1000", "FV/1")
    _wpis_ryczaltu(cfg, conn, date(2026, 2, 10), "2000", "FV/2")

    pozycje = _pozycje_marca(cfg, conn)

    (ryczalt,) = [p for p in pozycje if p.rodzaj == wplaty.RODZAJ_ZALICZKA_RYCZALTU]
    assert ryczalt.kwota == Decimal("510.00")
    assert ryczalt.termin == "2026-04-20"
    assert not {wplaty.RODZAJ_ZALICZKA_PIT, wplaty.RODZAJ_SKLADKA_ZDROWOTNA} & {p.rodzaj for p in pozycje}

    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_ZALICZKA_RYCZALTU,
        data_wplaty=date(2026, 4, 10),
        okres="2026-03",
        kwota=Decimal("500"),
    )
    zakladka = uslugi_podatki.dane_platnosci(cfg, conn, "2026-03", dzisiaj=date(2026, 4, 15))
    zestawienie = uslugi_ile_odlozyc.zestawienie_roczne(cfg, conn, 2026, dzisiaj=date(2026, 4, 15))

    (wiersz,) = [z for z in zakladka.zobowiazania if z.rodzaj == wplaty.RODZAJ_ZALICZKA_RYCZALTU]
    assert (wiersz.kwota_dec, wiersz.wplacono_dec) == (Decimal("510"), Decimal("500"))
    assert [z.rodzaj for z in zakladka.zobowiazania if z.rodzaj == wplaty.RODZAJ_ZALICZKA_PIT] == []
    assert zestawienie.wiersze[1].nalezne.kwota == Decimal("510")
    assert zestawienie.wiersze[1].wplacone == Decimal("500")

    rezerwa = uslugi_ile_odlozyc.ile_odlozyc(cfg, conn, "2026-03", dzisiaj=date(2026, 4, 15))
    assert rezerwa.pit.kwota == Decimal("510")
    assert rezerwa.zdrowotna.status == "nie_dotyczy"


def test_zakladka_platnosci_po_koncu_pokazuje_pit_i_vat_kwartalny_bez_zdrowotnej(tmp_path, conn):
    """Zakładka Płatności ekranu Podatki za marzec po zakończeniu: PIT kwartalny 190,00 zł i VAT kwartalny 230,00 zł
    (ręcznie), a składka zdrowotna „nie dotyczy”."""
    cfg = _cfg_z_koncem(tmp_path, date(2026, 2, 28))
    zapisz_profil(conn, czestotliwosc_jpk="kwartalna", zaliczki_sposob="kwartalne")
    _ksiegi_sprzedaz_styczen(conn)

    dane = uslugi_podatki.dane_platnosci(cfg, conn, "2026-03", dzisiaj=_DZISIAJ)

    assert [z.rodzaj for z in dane.zobowiazania] == [
        wplaty.RODZAJ_ZALICZKA_PIT,
        wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
        wplaty.RODZAJ_VAT,
    ]
    assert dane.zobowiazania[0].kwota_dec == Decimal("190.00")
    assert dane.zobowiazania[1].status == "Nie dotyczy"
    assert dane.zobowiazania[2].kwota_dec == Decimal("230.00")


def test_zestawienie_spolki_z_nieaktualnym_nkup_limitu_pokazuje_powod_zamiast_wyjatku(tmp_path, spolka):
    """Spółka z samochodem po podwyższeniu stawki do 28 % bez naprawy nkup z limitu (dwa odpisy z nkup policzonym od
    20 %). Zestawienie roku nie wywraca się: CIT jest „nieznana” z poleceniem naprawy, a VAT zostaje z kwotą."""
    katalog = tmp_path / "spolka"
    cfg = _cfg_spolki(katalog)
    _samochod_po_podwyzszeniu_na_28(spolka, _cfg_spolki_samochodu(katalog))
    ustal_kartoteke_cit(spolka)

    dane = uslugi_ile_odlozyc.zestawienie_roczne(cfg, spolka, 2027, dzisiaj=date(2027, 3, 25))

    cit = dane.wiersze[3]
    assert cit.nalezne.status == "nieznana"
    assert "ksiegi amortyzacja limit-samochodu" in cit.nalezne.powod
    assert dane.wiersze[0].nalezne.kwota is not None


def _zbieg_do(conn, do: date) -> None:
    """Okres 05 10 00 obejmujący 2026, jak w `_zbieg_zamkniety`, ale z datą końca `do` innej niż dzień zakończenia."""
    from eliczydlo.podatki import ubezpieczenie

    uid = ubezpieczenie.zapisz_ubezpieczonego(
        conn, imie="Jan", nazwisko="Testowy", pesel=PESEL_ZBIEGU_TYTULOW, rola="wlasciciel"
    )
    ubezpieczenie.zapisz_okres(
        conn,
        ubezpieczony_id=uid,
        kod_tytulu="05 10 00",
        obowiazuje_od=date(2020, 1, 1),
        obowiazuje_do=do,
        podstawa_zdrowotnej="dochod",
        zakres_skladek=("zdrowotne",),
        podstawa_deklarowana=None,
    )
    ubezpieczenie.zapisz_podstawe_etatu(
        conn, ubezpieczony_id=uid, miesiac_od="2020-01", miesiac_do=None, kwota=Decimal("5000.00")
    )


def test_koniec_w_listopadzie_przy_okresie_do_konca_roku_to_nieznana_z_powodem(tmp_path, baza_bez_zbiegu):
    """Okres ubezpieczenia do 31.12.2026, koniec działalności 15.11.2026 w configu. Składki i PIT za listopad mają
    status „nieznana” z powodem (program nie wybiera między datami końca), a VAT zostaje z kwotą."""
    conn = baza_bez_zbiegu
    cfg = _cfg_z_koncem(tmp_path, date(2026, 11, 15))
    zapisz_profil(conn)
    _zbieg_do(conn, date(2026, 12, 31))

    dane = uslugi_ile_odlozyc.ile_odlozyc(cfg, conn, "2026-11", dzisiaj=_DZISIAJ)

    assert dane.pit.status == "nieznana"
    assert dane.pit.powod
    assert dane.zdrowotna.status == "nieznana"
    assert dane.zdrowotna.powod
    assert dane.vat.kwota is not None
