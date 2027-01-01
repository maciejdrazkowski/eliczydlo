"""VAT nie dotyczy (profil zwolniony albo niezarejestrowany) odróżnione od braku
profilu; tri-stan metody na dniach mieszanych; kwartalnik i miesięczny w
`dane_platnosci`, kod QR i reguła terminu Skrzynki.

Kwoty liczone ręcznie: jedna faktura wrześniowa 1000,00 netto i 230,00 VAT,
więc P_51 miesiąca wrześniowego i P_51 kwartału III to 230,00 zł."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import PodatkiError
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import wplaty
from eliczydlo.rejestr_vat import model as rejestr_vat_model
from eliczydlo.terminarz import model as terminarz_model
from eliczydlo.uslugi import podatki as uslugi_podatki
from eliczydlo.uslugi import jpk as uslugi_jpk
from eliczydlo.uslugi import przelew_qr
from eliczydlo.uslugi import rozliczenie as uslugi_rozliczenie
from eliczydlo.uslugi import skrzynka as uslugi_skrzynka
from tests.stare_fikstury import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot
from tests.test_rejestr_vat_model import _dodaj_fakture_sprzedazy
from tests.test_uslugi_rozliczenie_procesy import _zasiej_podmiot

OD_DZIALALNOSCI = date(2026, 7, 14)
DZISIAJ = date(2026, 9, 1)


@pytest.fixture
def zwolniony(tmp_path):
    cfg, conn = _zasiej_podmiot(tmp_path, "miesieczna", status_vat="zwolniony")
    yield cfg, conn
    conn.close()


@pytest.fixture
def bez_profilu(tmp_path):
    # Profil dopiero od 2030 r.: rok 2026 nie ma żadnego profilu. Config mówi
    # „czynny", więc za dni bez profilu odpowiada config — i VAT dotyczy.
    cfg, conn = _zasiej_podmiot(
        tmp_path, "miesieczna", od=date(2030, 1, 1), status_vat_w_configu="czynny"
    )
    yield cfg, conn
    conn.close()


@pytest.fixture
def miesieczny(tmp_path):
    cfg, conn = _zasiej_podmiot(tmp_path, "miesieczna")
    yield cfg, conn
    conn.close()


@pytest.fixture
def kwartalnik(tmp_path):
    cfg, conn = _zasiej_podmiot(tmp_path, "kwartalna")
    yield cfg, conn
    conn.close()


def _faktura_wrzesniowa(conn) -> None:
    faktura_id = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/9", data="2026-09-05")
    rejestr_vat_model.zasilanie_sprzedaz(conn, faktura_id)


def _vat(dane):
    return next(z for z in dane.zobowiazania if z.rodzaj == wplaty.RODZAJ_VAT)


def _wpisz_profil_sprzed_reguly(conn, *, od: date, do: date | None, czestotliwosc: str) -> None:
    """Wiersz profilu czynnego wprost do bazy, tak jak trafił do niej przed regułą zmiany metody.
    `zapisz` i `zaplanuj_zmiane` dziś odmawiają zmiany częstotliwości w środku kwartału (art. 99 ust. 3
    ustawy o VAT), a te testy mierzą czytanie takiego stanu, nie jego zapis."""
    conn.execute(
        "INSERT INTO profil_podatkowy (obowiazuje_od, obowiazuje_do, forma_opodatkowania, status_vat, "
        "czestotliwosc_jpk, kod_urzedu_skarbowego, nazwa_urzedu, adres_urzedu, nip_urzedu, "
        "wylaczenia_art113, metoda_kasowa, wplaty_ryczaltu, zaliczki_sposob, posrednik_art2pkt25b) "
        "VALUES (?, ?, 'liniowy', 'czynny', ?, '0202', 'Urząd Skarbowy w Bolesławcu', "
        "'ul. Testowa 1, 00-001 Warszawa', NULL, NULL, 0, 'miesieczna', NULL, NULL)",
        (od.isoformat(), do.isoformat() if do else None, czestotliwosc),
    )


def test_profil_zwolniony_to_nie_dotyczy_a_metody_nie_zgadujemy(zwolniony):
    _cfg, conn = zwolniony
    assert podatki_profil.jpk_dotyczy_okresu(_cfg, conn, "2026-08", OD_DZIALALNOSCI) is False
    assert podatki_profil.jpk_kwartalny(conn, "2026-08", OD_DZIALALNOSCI) is None


def test_brak_profilu_config_czynny_dotyczy_a_metody_nie_zgadujemy(bez_profilu):
    """Cały okres sprzed pierwszego profilu: status bierze się z configu
    („czynny" w fixture), więc VAT dotyczy, ale metody z profilu wybrać się
    nie da (`None`)."""
    _cfg, conn = bez_profilu
    assert podatki_profil.jpk_dotyczy_okresu(_cfg, conn, "2026-08", OD_DZIALALNOSCI) is True
    assert podatki_profil.jpk_kwartalny(conn, "2026-08", OD_DZIALALNOSCI) is None


def test_brak_profilu_config_niezarejestrowany_nie_dotyczy(tmp_path):
    """Ten sam okres sprzed pierwszego profilu przy configu
    „niezarejestrowany" (domyślnym): config odpowiada też tu, więc VAT nie
    dotyczy — bez prośby o profil i bez „nie wiem"."""
    cfg, conn = _zasiej_podmiot(tmp_path, "miesieczna", od=date(2030, 1, 1))
    try:
        assert (
            podatki_profil.jpk_dotyczy_okresu(cfg, conn, "2026-08", OD_DZIALALNOSCI)
            is False
        )
    finally:
        conn.close()


def test_zmiana_metody_w_trakcie_miesiaca_daje_none_a_nie_cicha_metoda(bez_profilu):
    _cfg, conn = bez_profilu
    wspolne = dict(
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        kod_urzedu_skarbowego="0202",
        nazwa_urzedu="Urząd Skarbowy w Bolesławcu",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )
    # Kwartalna do 14.08, miesięczna od 15.08: sierpień ma dwa różne profile. Drugi wiersz wpisany wprost,
    # bo `zapisz` takiej zmiany w środku kwartału odmawia (art. 99 ust. 3 ustawy o VAT).
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 7, 14),
        obowiazuje_do=date(2026, 8, 14),
        czestotliwosc_jpk="kwartalna", metoda_kasowa=False,
        **wspolne,
    )
    _wpisz_profil_sprzed_reguly(conn, od=date(2026, 8, 15), do=date(2026, 12, 31), czestotliwosc="miesieczna")
    assert podatki_profil.jpk_kwartalny(conn, "2026-07", OD_DZIALALNOSCI) is True
    assert podatki_profil.jpk_kwartalny(conn, "2026-08", OD_DZIALALNOSCI) is None
    assert podatki_profil.jpk_dotyczy_okresu(_cfg, conn, "2026-08", OD_DZIALALNOSCI) is True
    assert podatki_profil.jpk_kwartalny(conn, "2026-09", OD_DZIALALNOSCI) is False


def test_zwolniony_platnosci_bez_wiersza_vat_i_ze_zdaniem_nie_dotyczy(zwolniony):
    cfg, conn = zwolniony
    wynik = uslugi_rozliczenie.platnosci_miesiaca(cfg, conn, "2026-08", dzisiaj=DZISIAJ)
    assert [p.nazwa for p in wynik.pozycje] == ["PIT-36L", "Składka zdrowotna"]
    assert wynik.informacje == (podatki_profil.TEKST_VAT_NIE_DOTYCZY,)
    assert wynik.razem_tekst != "—"


def test_zwolniony_zobowiazanie_vat_nie_istnieje(zwolniony):
    cfg, conn = zwolniony
    zobowiazanie = uslugi_rozliczenie._zobowiazanie_vat(
        conn,
        cfg,
        "2026-08",
        nip=NIP_TESTOWY,
        termin="2026-09-25",
        odbiorca="",
        rachunek="",
        wplacono=Decimal("0"),
    )
    assert zobowiazanie is None


def test_zwolniony_karta_kroku_4_to_zero_z_zdaniem_nie_dotyczy(zwolniony):
    cfg, conn = zwolniony
    wynik = uslugi_rozliczenie.wyliczenia_miesiaca(cfg, conn, "2026-08")
    vat = next(p for p in wynik.pozycje if p.nazwa == "VAT")
    assert vat.kwota == Decimal("0")
    assert vat.zastrzezenie == podatki_profil.TEKST_VAT_NIE_DOTYCZY


def test_zwolniony_wysylka_jpk_mowi_nie_dotyczy_a_nie_metoda_nieznana(zwolniony):
    cfg, conn = zwolniony
    pozycja = uslugi_rozliczenie._pozycja_jpk(conn, cfg, "2026-08")
    assert pozycja.podpis == "VAT nie dotyczy"
    assert pozycja.mozna_wyslac is False
    assert pozycja.powod_odmowy == podatki_profil.TEKST_VAT_NIE_DOTYCZY


def test_zwolniony_dane_platnosci_vat_zero_z_zdaniem_nie_dotyczy(zwolniony):
    cfg, conn = zwolniony
    vat = _vat(uslugi_podatki.dane_platnosci(cfg, conn, "2026-08", dzisiaj=DZISIAJ))
    assert vat.kwota_dec == Decimal("0")
    assert vat.symbol_formularza == "—"
    assert vat.instrukcja_rachunku == podatki_profil.TEKST_VAT_NIE_DOTYCZY


def test_brak_profilu_karta_kroku_4_i_wysylka_mowia_co_uzupelnic(bez_profilu):
    cfg, conn = bez_profilu
    kwota, _podstawa, _nalezny, zastrzezenie = uslugi_rozliczenie._kwoty_vat_wg_metody(
        conn, cfg, "2026-08"
    )
    assert kwota is None
    assert "Brak profilu podatkowego" in zastrzezenie
    pozycja = uslugi_rozliczenie._pozycja_jpk(conn, cfg, "2026-08")
    assert pozycja.podpis == "Metoda rozliczenia VAT nieznana"


def test_zwolniony_kod_qr_vat_nie_powstaje(zwolniony):
    cfg, conn = zwolniony
    with pytest.raises(PodatkiError) as wyjatek:
        przelew_qr.generuj(
            cfg,
            conn,
            "2026-08",
            wplaty.RODZAJ_VAT,
            kontekst=kontekst_testowy(),
            dzisiaj=DZISIAJ,
        )
    assert wyjatek.value.kod == "przelew_qr.vat_nie_dotyczy"


def test_miesieczny_dane_platnosci_symbol_z_lacznikiem(miesieczny):
    cfg, conn = miesieczny
    oznacz_podmiot(conn)
    _faktura_wrzesniowa(conn)
    # Firma czynna od 14.07: deklaracji za sierpień w programie nie ma, więc P_39 września to wpis
    # z deklaracji złożonej poza programem (tu zero), a nie zgadnięta nadwyżka.
    uslugi_jpk.ustaw_nadwyzke_otwarcia(conn, "2026-09", "0", kontekst=kontekst_testowy("nadwyżka otwarcia"))
    vat = _vat(uslugi_podatki.dane_platnosci(cfg, conn, "2026-09", dzisiaj=DZISIAJ))
    assert vat.kwota_dec == Decimal("230.00")
    assert vat.symbol_formularza == "JPK-V7M"


def test_kwartalnik_dane_platnosci_trzy_stany(kwartalnik):
    cfg, conn = kwartalnik
    _faktura_wrzesniowa(conn)
    sierpien = _vat(uslugi_podatki.dane_platnosci(cfg, conn, "2026-08", dzisiaj=DZISIAJ))
    assert sierpien.kwota_dec == Decimal("0")
    assert sierpien.symbol_formularza == "JPK-V7K"
    wrzesien = _vat(uslugi_podatki.dane_platnosci(cfg, conn, "2026-09", dzisiaj=DZISIAJ))
    assert wrzesien.kwota_dec == Decimal("230.00")
    assert wrzesien.symbol_formularza == "JPK-V7K"


def test_brak_profilu_dane_platnosci_odmawia_zanim_vat(bez_profilu):
    # Bez profilu zaliczka PIT odmawia (`podatki.brak_profilu`) i odmowa zatrzymuje całe
    # `dane_platnosci`, więc wiersz VAT bez kwoty nie powstaje w tym wywołaniu.
    cfg, conn = bez_profilu
    with pytest.raises(PodatkiError, match="Żaden profil podatkowy"):
        uslugi_podatki.dane_platnosci(cfg, conn, "2026-09", dzisiaj=DZISIAJ)


def test_zmiana_czestotliwosci_w_srodku_miesiaca_nie_zgaduje_metody(tmp_path):
    # Kwartalny do 14.08, miesięczny od 15.08: lipiec i wrzesień mają jedną metodę,
    # sierpień ma dni z dwiema, więc `jpk_kwartalny` zwraca None, a nie wybiera.
    cfg, conn = _zasiej_podmiot(tmp_path, "kwartalna", od=date(2026, 7, 14))
    try:
        # Dwa wiersze jak z danych sprzed reguły zmiany metody (`zapisz` odmawia zmiany w środku kwartału):
        # zamknięty kwartalny i otwarty miesięczny od 15.08.
        conn.execute("UPDATE profil_podatkowy SET obowiazuje_do = '2026-08-14' WHERE obowiazuje_do IS NULL")
        conn.commit()
        _wpisz_profil_sprzed_reguly(conn, od=date(2026, 8, 15), do=None, czestotliwosc="miesieczna")
        assert podatki_profil.jpk_kwartalny(conn, "2026-07", OD_DZIALALNOSCI) is True
        assert podatki_profil.jpk_kwartalny(conn, "2026-08", OD_DZIALALNOSCI) is None
        assert podatki_profil.jpk_kwartalny(conn, "2026-09", OD_DZIALALNOSCI) is False
    finally:
        conn.close()


def test_brak_profilu_zobowiazanie_vat_bez_kwoty_i_z_powodem(bez_profilu):
    cfg, conn = bez_profilu
    # Metoda nieznana: kwota to None („—”), nie zero i nie tytuł kwartalny.
    zobowiazanie = uslugi_rozliczenie._zobowiazanie_vat(
        conn,
        cfg,
        "2026-09",
        nip=NIP_TESTOWY,
        termin="2026-10-26",
        odbiorca="",
        rachunek="",
        wplacono=Decimal("0"),
    )
    assert zobowiazanie.kwota is None
    assert zobowiazanie.kwota_tekst == "—"
    assert "uzupełnij profil" in zobowiazanie.tytul_przelewu


def test_reguly_skrzynki_kwartalnika_w_kazdym_miesiacu_i_na_granicy_26_10(kwartalnik):
    cfg, conn = kwartalnik
    # Najbliższy termin JPK na 10.08 to 25.08 (okres lipca): miesiąc 1 kwartału.
    assert uslugi_skrzynka._reguly_jpk(cfg, conn, date(2026, 8, 10)) == (
        terminarz_model.REGULA_JPK_V7K_EWIDENCJA,
    )
    # 10.10: termin 25.10 (okres września): miesiąc 3 kwartału, deklaracja.
    assert uslugi_skrzynka._reguly_jpk(cfg, conn, date(2026, 10, 10)) == (
        terminarz_model.REGULA_JPK_V7K_KWARTAL,
    )
    # 26.10 (25.10 to niedziela): termin nadal przypada na okres września.
    assert uslugi_skrzynka._reguly_jpk(cfg, conn, date(2026, 10, 26)) == (
        terminarz_model.REGULA_JPK_V7K_KWARTAL,
    )
    # 27.10: po terminie, następny to 25.11 (okres października): ewidencja.
    assert uslugi_skrzynka._reguly_jpk(cfg, conn, date(2026, 10, 27)) == (
        terminarz_model.REGULA_JPK_V7K_EWIDENCJA,
    )


def test_swiezy_kwartalnik_ma_ostrzezenie_o_12_miesiacach_w_platnosciach(kwartalnik):
    """Kartoteka czynna od 01.07.2026 (fixture, działalność od 14.07.2026) to mniej niż 12 miesięcy:
    ostrzeżenie art. 99 ust. 3a pkt 1 ustawy o VAT dochodzi do Płatności w miesiącu 2 i 3 kwartału,
    bo tam metoda kwartalna ma znaczenie dla wpłaty."""
    cfg, conn = kwartalnik
    for okres in ("2026-08", "2026-09"):
        wynik = uslugi_rozliczenie.platnosci_miesiaca(cfg, conn, okres, dzisiaj=DZISIAJ)
        assert any(
            zdanie.startswith("UWAGA: wiersz kartoteki czynnego podatnika") for zdanie in wynik.informacje
        ), okres


def test_kwartalnik_po_12_miesiacach_od_rejestracji_bez_ostrzezenia(tmp_path):
    cfg, conn = _zasiej_podmiot(tmp_path, "kwartalna", od=date(2025, 1, 1))
    try:
        wynik = uslugi_rozliczenie.platnosci_miesiaca(cfg, conn, "2026-08", dzisiaj=DZISIAJ)
    finally:
        conn.close()
    assert len(wynik.informacje) == 1
    assert not wynik.informacje[0].startswith("UWAGA")
