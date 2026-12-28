"""Ewidencja przychodów ryczałtowca (`uslugi.ryczalt`) na prawdziwej bazie
(migracja 0066): stawka z dnia uzyskania, odmowy przed zapisem, ewidencja roku,
JPK_EWP(4) (plik zgodny z dziennikiem, regeneracja, odmowa bez wpisów) i wybór
punktów na formularzu."""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from lxml import etree

from eliczydlo.bledy import NieprawidloweDaneError, PodatkiError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.plik_wyniku import ponow_oczekujace
from eliczydlo.podatki import pit28_xml
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import skladki_spoleczne
from eliczydlo.podatki import wplaty
from eliczydlo.podatki import rejestr_regul as rr
from eliczydlo.kpir import model as kpir_model
from eliczydlo.rejestr_vat import model as rejestr_vat_model
from eliczydlo.uslugi import jpk as uslugi_jpk
from eliczydlo.uslugi import podatki as uslugi_podatki
from eliczydlo.uslugi import ryczalt as uslugi_ryczalt
from tests.conftest import kontekst_testowy, oznacz_podmiot, zasiej_zus_wlasciciela
from tests.test_rejestr_vat_model import _dodaj_fakture_sprzedazy

_NS = {"jpk": "http://jpk.mf.gov.pl/wzor/2024/10/30/10301/"}
_WYTWORZONO = datetime(2027, 1, 10, 9, 0, 0, tzinfo=UTC)
#: Dzień wykonania testów. Rok podatkowy 2026 jest zamknięty, a wpisy datowane są wcześniej.
DZISIAJ = date(2027, 1, 10)


def _cfg(tmp_path, data_rozpoczecia: date = date(2026, 7, 14)) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "cron"},
            "firma": {"nazwa": "Testowa Firma", "nip": "1122003017", "forma_prawna": "jdg"},
            "podatnik": {
                "imie": "Jan",
                "nazwisko": "Testowy",
                "data_urodzenia": date(1990, 1, 1),
                "email": "eliczydlo@example.test",
            },
            "dzialalnosc": {"data_rozpoczecia": data_rozpoczecia},
            "sciezki": {"eksport": "eksport", "baza_danych": "dane/test.db", "biezace": "biezace"},
            "ksef": {"srodowisko_domyslne": "test"},
            "podatki": {},
            "jpk": {"kod_urzedu_skarbowego": "0202"},
        },
    )


def _zbuduj_baze(
    tmp_path,
    *,
    forma: str = "ryczalt",
    status_vat: str = "czynny",
    czestotliwosc: str = "miesieczna",
    obowiazuje_od: date = date(2025, 1, 1),
    wplaty_ryczaltu: str = "miesieczna",
    data_rozpoczecia: date = date(2026, 7, 14),
):
    """Baza z podmiotem i profilem podatkowym od 1.01.2025. Domyślny profil to ryczałt
    płatnika JPK_V7M, więc obowiązek JPK_EWP za 2026 r. jest spełniony."""
    cfg = _cfg(tmp_path, data_rozpoczecia)
    conn = db.polacz(tmp_path / "test.db")
    db.migruj(conn)
    oznacz_podmiot(conn)
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=obowiazuje_od,
        forma_opodatkowania=forma,
        status_vat=status_vat,
        czestotliwosc_jpk=czestotliwosc,
        metoda_kasowa=False,
        kod_urzedu_skarbowego="0202",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1",
        wplaty_ryczaltu=wplaty_ryczaltu,
    )
    return cfg, conn


@pytest.fixture
def baza(tmp_path):
    cfg, conn = _zbuduj_baze(tmp_path)
    yield cfg, conn
    conn.close()


def _dodaj(
    cfg,
    conn,
    *,
    kwota: str = "1000",
    punkt: str = "1",
    dowod: str = "FV/1",
    data_uzyskania=date(2026, 3, 1),
    data_wpisu=None,
    dzisiaj=DZISIAJ,
    najem_prywatny: bool | None = None,
    kontrahent: bool = True,
):
    # Domyślnie wpis tego samego dnia co uzyskanie: data wpisu nie może być
    # wcześniejsza niż data uzyskania (`ryczalt.data_uzyskania_po_wpisie`).
    wpis = uslugi_ryczalt.dodaj_przychod(
        cfg,
        conn,
        kontekst=kontekst_testowy(),
        data_uzyskania=data_uzyskania,
        kwota=Decimal(kwota),
        punkt=punkt,
        numer_dowodu=dowod,
        data_wpisu=data_uzyskania if data_wpisu is None else data_wpisu,
        dzisiaj=dzisiaj,
        najem_prywatny=najem_prywatny,
    )
    # Wzór ewidencji od 1.01.2026 wymaga kolumn 5-7 (kontrahent PL z NIP-em testowym), chyba że test bada brak.
    if kontrahent:
        uslugi_ryczalt.ustaw_dane_kontrahenta(
            conn, kontekst=kontekst_testowy(), id_wpisu=wpis.id, kraj="PL", identyfikator="5260000000",
        )
    return wpis


def _zapisz(
    cfg,
    conn,
    *,
    od: date = date(2026, 1, 1),
    do: date = date(2026, 12, 31),
    pierwsze_zlozenie: bool = False,
    korekta: bool = False,
    dzisiaj: date = DZISIAJ,
):
    return uslugi_ryczalt.zapisz_jpk_ewp(
        cfg,
        conn,
        kontekst=kontekst_testowy(),
        od=od,
        do=do,
        data_wytworzenia=_WYTWORZONO,
        dzisiaj=dzisiaj,
        pierwsze_zlozenie=pierwsze_zlozenie,
        korekta=korekta,
    )


def _skoryguj(
    cfg,
    conn,
    id_wpisu: int,
    *,
    kwota: str,
    dowod: str = "KFV/1",
    data_uzyskania=date(2026, 3, 5),
    data_wpisu=date(2026, 3, 5),
    dzisiaj=DZISIAJ,
):
    # Te testy korygują wpis bez podziału punktu 4, więc korekta to dokładnie jeden wiersz.
    (wiersz,) = uslugi_ryczalt.skoryguj_przychod(
        cfg,
        conn,
        kontekst=kontekst_testowy(),
        id_wpisu=id_wpisu,
        kwota=Decimal(kwota),
        numer_dowodu=dowod,
        data_uzyskania=data_uzyskania,
        data_wpisu=data_wpisu,
        dzisiaj=dzisiaj,
    )
    return wiersz


def _cel_w_pliku(sciezka) -> str:
    return etree.fromstring(sciezka.read_bytes()).findtext("jpk:Naglowek/jpk:CelZlozenia", namespaces=_NS)


def _liczba(conn, sql: str) -> int:
    return int(conn.execute(sql).fetchone()[0])


def test_jpk_ewp_odmawia_wpisu_2026_bez_danych_kontrahenta(baza):
    # Wpis z 1.03.2026 bez deklaracji kolumn 5-7 nie wchodzi do JPK_EWP: odmowa z numerem wpisu, bez pliku.
    cfg, conn = baza
    wpis = _dodaj(cfg, conn, kwota="1000", punkt="1", dowod="FV/1", kontrahent=False)

    with pytest.raises(NieprawidloweDaneError) as blad:
        _zapisz(cfg, conn)

    assert blad.value.kod == "ryczalt.jpk_ewp_brak_kontrahenta"
    assert f"wpisy nr {wpis.id}" in str(blad.value)


def test_ustaw_dane_kontrahenta_wpisuje_kolumny_i_zamyka_odmowe_jpk(baza):
    # Faktura w KSeF za 1 000 zł: numer KSeF, kraj PL i NIP nabywcy trafiają do wpisu, JPK przechodzi,
    # a zmiana zostaje w dzienniku.
    cfg, conn = baza
    wpis = _dodaj(cfg, conn, kwota="1000", punkt="1", dowod="FV/1", kontrahent=False)

    uslugi_ryczalt.ustaw_dane_kontrahenta(
        conn,
        kontekst=kontekst_testowy(),
        id_wpisu=wpis.id,
        nr_ksef="5260000000-20260115-0123AB-456CDE-7F",
        kraj="pl",
        identyfikator="5260000000",
    )

    assert tuple(conn.execute(
        "SELECT nr_ksef, kontrahent_kraj, kontrahent_id, bez_kontrahenta FROM ryczalt_przychod WHERE id = ?",
        (wpis.id,),
    ).fetchone()) == ("5260000000-20260115-0123AB-456CDE-7F", "PL", "5260000000", 0)
    assert _liczba(
        conn, "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'ryczalt_przychod_kontrahent'"
    ) == 1
    _zapisz(cfg, conn)


def test_ustaw_dane_kontrahenta_odmawia_zlego_kraju_i_braku_danych(baza):
    cfg, conn = baza
    wpis = _dodaj(cfg, conn, kwota="1000", punkt="1", dowod="FV/1", kontrahent=False)

    with pytest.raises(NieprawidloweDaneError) as zly_kraj:
        uslugi_ryczalt.ustaw_dane_kontrahenta(
            conn, kontekst=kontekst_testowy(), id_wpisu=wpis.id, kraj="P", identyfikator="5260000000",
        )
    assert zly_kraj.value.kod == "ryczalt.kontrahent_kraj"

    with pytest.raises(NieprawidloweDaneError) as brak:
        uslugi_ryczalt.ustaw_dane_kontrahenta(conn, kontekst=kontekst_testowy(), id_wpisu=wpis.id)
    assert brak.value.kod == "ryczalt.kontrahent_brak"
    assert _liczba(
        conn, "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'ryczalt_przychod_kontrahent'"
    ) == 0


def test_wpis_zapisuje_stawke_z_dnia_uzyskania_i_dziennik(baza):
    cfg, conn = baza
    wpis = _dodaj(cfg, conn, kwota="1000.5", punkt=" 1 ", dowod=" FV/1 ")
    assert wpis.stawka_procent == "17"
    assert wpis.kwota == Decimal("1000.50")
    assert wpis.numer_dowodu == "FV/1"
    wiersz = conn.execute("SELECT punkt, stawka_procent, kwota, numer_dowodu FROM ryczalt_przychod").fetchone()
    assert tuple(wiersz) == ("1", "17", "1000.50", "FV/1")
    assert _liczba(conn, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'ryczalt_przychod_dodaj'") == 1


@pytest.mark.parametrize("punkt", ["8", "9"])
def test_odmowa_punktu_nie_zostawia_wiersza(baza, punkt):
    cfg, conn = baza
    with pytest.raises(PodatkiError):
        _dodaj(cfg, conn, punkt=punkt)
    assert _liczba(conn, "SELECT count(*) FROM ryczalt_przychod") == 0


@pytest.mark.parametrize(
    ("kwota", "kod"),
    [
        ("0", "ryczalt.kwota_niedodatnia"),
        ("-5", "ryczalt.kwota_niedodatnia"),
        ("10.001", "ryczalt.kwota_za_dokladna"),
        ("NaN", "ryczalt.kwota_nieskonczona"),
        ("Infinity", "ryczalt.kwota_nieskonczona"),
        ("1e30", "ryczalt.kwota_za_duza"),
        ("10000000000000000", "ryczalt.kwota_za_duza"),
    ],
)
def test_zla_kwota_odmawia_przed_zapisem(baza, kwota, kod):
    cfg, conn = baza
    with pytest.raises(NieprawidloweDaneError) as blad:
        _dodaj(cfg, conn, kwota=kwota)
    assert blad.value.kod == kod
    assert _liczba(conn, "SELECT count(*) FROM ryczalt_przychod") == 0


def test_suma_okresu_powyzej_18_cyfr_odmawia_bez_pliku(baza, tmp_path):
    cfg, conn = baza
    _dodaj(cfg, conn, kwota="9999999999999999.99", dowod="FV/1", data_uzyskania=date(2026, 3, 1))
    _dodaj(cfg, conn, kwota="9999999999999999.99", dowod="FV/2", data_uzyskania=date(2026, 3, 2))
    with pytest.raises(NieprawidloweDaneError) as blad:
        _zapisz(cfg, conn)
    assert blad.value.kod == "ryczalt.suma_za_duza"
    assert not list((tmp_path / "biezace").rglob("JPK_EWP_*"))


def test_pusty_numer_dowodu_odmawia(baza):
    cfg, conn = baza
    with pytest.raises(NieprawidloweDaneError) as blad:
        _dodaj(cfg, conn, dowod="   ")
    assert blad.value.kod == "ryczalt.numer_dowodu_pusty"


def test_stawka_z_dnia_uzyskania_a_nie_z_dnia_wpisu(baza, monkeypatch):
    """Granica 31.12.2026/1.01.2027. Wartości obu reguł podmieniono na inne tylko
    w tym teście, żeby było widać, która działa. Przychód z 31.12 bierze stawkę
    starej reguły, nawet wpisany dopiero 2.01.2027."""
    cfg, conn = baza
    przed = rr.obowiazujaca(rr.RYCZALT_STAWKA_PKT_1, date(2026, 12, 31))
    po = rr.obowiazujaca(rr.RYCZALT_STAWKA_PKT_1, date(2027, 1, 1))
    inne = tuple(r for r in rr.REGULY if r.klucz != rr.RYCZALT_STAWKA_PKT_1)
    monkeypatch.setattr(
        rr,
        "REGULY",
        inne + (replace(przed, wartosc=Decimal("0.17")), replace(po, wartosc=Decimal("0.18"))),
    )
    z_granicy = uslugi_ryczalt.dodaj_przychod(
        cfg,
        conn,
        kontekst=kontekst_testowy(),
        data_uzyskania=date(2026, 12, 31),
        kwota=Decimal("100"),
        punkt="1",
        numer_dowodu="FV/granica-przed",
        data_wpisu=date(2027, 1, 2),
        dzisiaj=date(2027, 1, 2),
    )
    od_granicy = uslugi_ryczalt.dodaj_przychod(
        cfg,
        conn,
        kontekst=kontekst_testowy(),
        data_uzyskania=date(2027, 1, 1),
        kwota=Decimal("100"),
        punkt="1",
        numer_dowodu="FV/granica-od",
        data_wpisu=date(2027, 1, 2),
        dzisiaj=date(2027, 1, 2),
    )
    assert z_granicy.stawka_procent == "17"
    assert od_granicy.stawka_procent == "18"


def test_ewidencja_roku_od_najstarszego_i_suma(baza):
    cfg, conn = baza
    _dodaj(cfg, conn, kwota="200", dowod="FV/2", data_uzyskania=date(2026, 5, 1))
    _dodaj(cfg, conn, kwota="100", dowod="FV/1", data_uzyskania=date(2026, 3, 1))
    _dodaj(cfg, conn, kwota="50", dowod="FV/3", data_uzyskania=date(2025, 12, 31))
    ewidencja = uslugi_ryczalt.ewidencja(conn, 2026)
    assert [w.numer_dowodu for w in ewidencja.wiersze] == ["FV/1", "FV/2"]
    assert ewidencja.suma == Decimal("300")


def test_jpk_ewp_zapisuje_plik_zgodny_z_dziennikiem(baza):
    cfg, conn = baza
    _dodaj(cfg, conn, kwota="1000", punkt="1", dowod="FV/1", data_uzyskania=date(2026, 3, 1))
    _dodaj(cfg, conn, kwota="250.50", punkt="2", dowod="FV/2", data_uzyskania=date(2026, 3, 4))
    wynik = _zapisz(cfg, conn)
    assert wynik.liczba_wierszy == 2
    assert wynik.suma == Decimal("1250.50")
    bajty = wynik.sciezka.read_bytes()
    assert hashlib.sha256(bajty).hexdigest() == wynik.sha256
    korzen = etree.fromstring(bajty)
    assert korzen.findtext("jpk:EWPCtrl/jpk:LiczbaWierszy", namespaces=_NS) == "2"
    assert korzen.findtext("jpk:EWPCtrl/jpk:SumaPrzychodow", namespaces=_NS) == "1250.50"
    assert [w.findtext("jpk:K_9", namespaces=_NS) for w in korzen.findall("jpk:EWPWiersz", namespaces=_NS)] == [
        "17",
        "15",
    ]
    wpisy = conn.execute("SELECT dane_po FROM dziennik_zdarzen WHERE operacja = 'ryczalt_jpk_ewp_zapisz'").fetchall()
    assert len(wpisy) == 1
    assert json.loads(wpisy[0][0])["sha256"] == wynik.sha256


def test_regeneracja_nadpisuje_plik_i_dziennik_ma_dwa_wpisy(baza):
    cfg, conn = baza
    _dodaj(cfg, conn, kwota="100", dowod="FV/1", data_uzyskania=date(2026, 3, 1))
    pierwszy = _zapisz(cfg, conn)
    _dodaj(cfg, conn, kwota="200", dowod="FV/2", data_uzyskania=date(2026, 3, 4))
    drugi = _zapisz(cfg, conn)
    assert drugi.sciezka == pierwszy.sciezka
    assert (pierwszy.liczba_wierszy, drugi.liczba_wierszy) == (1, 2)
    assert drugi.sha256 != pierwszy.sha256
    assert hashlib.sha256(drugi.sciezka.read_bytes()).hexdigest() == drugi.sha256
    assert len(list(cfg.sciezka("biezace").rglob("JPK_EWP_*"))) == 1
    assert _liczba(conn, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'ryczalt_jpk_ewp_zapisz'") == 2


def test_jpk_ewp_okres_bez_wpisow_odmawia_bez_pliku(baza, tmp_path):
    cfg, conn = baza
    _dodaj(cfg, conn, data_uzyskania=date(2026, 3, 1))
    with pytest.raises(PodatkiError) as blad:
        _zapisz(cfg, conn, od=date(2025, 1, 1), do=date(2025, 12, 31))
    assert blad.value.kod == "ryczalt.jpk_ewp_brak_wpisow"
    assert not any(tmp_path.rglob("JPK_EWP_*"))


def test_jpk_ewp_okres_odwrocony_odmawia(baza):
    cfg, conn = baza
    with pytest.raises(NieprawidloweDaneError) as blad:
        _zapisz(cfg, conn, od=date(2026, 2, 1), do=date(2026, 1, 1))
    assert blad.value.kod == "ryczalt.okres_odwrocony"


def test_punkty_do_wyboru_w_kolejnosci_artykulu_z_odmowami_widocznymi():
    punkty = uslugi_ryczalt.punkty_do_wyboru()
    assert [p for p, _ in punkty] == ["1", "1b", "2", "2a", "2b", "3", "4", "5", "6", "7", "8"]
    etykiety = dict(punkty)
    assert etykiety["1"] == "pkt 1"
    assert etykiety["4"] == "pkt 4"
    assert etykiety["8"] == "pkt 8 (program tego punktu nie przyjmuje)"


# --- profil podatkowy (MEDIUM 5) ---


def test_wpis_odmawia_gdy_profil_nie_ma_formy_ryczalt(tmp_path):
    cfg, conn = _zbuduj_baze(tmp_path, forma="liniowy")
    with pytest.raises(PodatkiError) as blad:
        _dodaj(cfg, conn)
    assert blad.value.kod == "ryczalt.forma_nie_ryczalt"
    assert _liczba(conn, "SELECT count(*) FROM ryczalt_przychod") == 0


def test_wpis_bez_profilu_odmawia_zamiast_zgadywac_formy(tmp_path):
    cfg = _cfg(tmp_path)
    conn = db.polacz(tmp_path / "test.db")
    db.migruj(conn)
    oznacz_podmiot(conn)
    with pytest.raises(PodatkiError) as blad:
        _dodaj(cfg, conn)
    assert blad.value.kod == "podatki.brak_profilu"
    assert _liczba(conn, "SELECT count(*) FROM ryczalt_przychod") == 0
    conn.close()


# --- daty wpisu (MEDIUM 6) ---


def test_data_wpisu_z_przyszlosci_odmawia(baza):
    cfg, conn = baza
    with pytest.raises(NieprawidloweDaneError) as blad:
        _dodaj(cfg, conn, data_wpisu=date(2027, 1, 11))
    assert blad.value.kod == "ryczalt.data_wpisu_z_przyszlosci"
    assert _liczba(conn, "SELECT count(*) FROM ryczalt_przychod") == 0


def test_data_uzyskania_po_dacie_wpisu_odmawia(baza):
    cfg, conn = baza
    with pytest.raises(NieprawidloweDaneError) as blad:
        _dodaj(cfg, conn, data_uzyskania=date(2026, 3, 5), data_wpisu=date(2026, 3, 2))
    assert blad.value.kod == "ryczalt.data_uzyskania_po_wpisie"
    assert _liczba(conn, "SELECT count(*) FROM ryczalt_przychod") == 0


def test_plik_roku_wybiera_wpisy_po_dacie_uzyskania_nie_wpisu(baza):
    """MEDIUM 3: przychód z 31.12.2026 wpisany 15.01.2027 jest w pliku 2026, a z 31.12.2025
    wpisany 2.01.2026 nie jest w pliku 2026. Zamiana filtra na datę wpisu łamie oba."""
    cfg, conn = baza
    _dodaj(cfg, conn, kwota="100", dowod="FV/XII", data_uzyskania=date(2026, 12, 31), data_wpisu=date(2027, 1, 15), dzisiaj=date(2027, 1, 20))
    _dodaj(cfg, conn, kwota="200", dowod="FV/I", data_uzyskania=date(2027, 1, 4), data_wpisu=date(2027, 1, 15), dzisiaj=date(2027, 1, 20))
    _dodaj(cfg, conn, kwota="50", dowod="FV/2025", data_uzyskania=date(2025, 12, 31), data_wpisu=date(2026, 1, 2), dzisiaj=date(2027, 1, 20))
    rok_2026 = _zapisz(cfg, conn, od=date(2026, 1, 1), do=date(2026, 12, 31), dzisiaj=date(2027, 1, 20))
    assert (rok_2026.liczba_wierszy, rok_2026.suma) == (1, Decimal("100"))
    rok_2027 = _zapisz(cfg, conn, od=date(2027, 1, 1), do=date(2027, 12, 31), dzisiaj=date(2027, 1, 20))
    assert (rok_2027.liczba_wierszy, rok_2027.suma) == (1, Decimal("200"))


def test_lp_numeruje_w_kolejnosci_wpisu_a_nie_daty_uzyskania(baza):
    """LOW 3: wpis wsteczny (uzyskanie 1.03 po 10.03) dostaje kolejny numer wpisu, a wiersze
    plik niesie w kolejności `id`."""
    cfg, conn = baza
    _dodaj(cfg, conn, kwota="100", dowod="FV/B", data_uzyskania=date(2026, 3, 10), data_wpisu=date(2026, 3, 10))
    _dodaj(cfg, conn, kwota="50", dowod="FV/A", data_uzyskania=date(2026, 3, 1), data_wpisu=date(2026, 3, 11))
    wynik = _zapisz(cfg, conn)
    wiersze = etree.fromstring(wynik.sciezka.read_bytes()).findall("jpk:EWPWiersz", namespaces=_NS)
    assert [w.findtext("jpk:K_1", namespaces=_NS) for w in wiersze] == ["1", "2"]
    assert [w.findtext("jpk:K_3", namespaces=_NS) for w in wiersze] == ["2026-03-10", "2026-03-01"]


# --- CelZlozenia i pierwsze złożenie (HIGH 1) ---


def test_zwykle_zlozenie_ma_cel_zero(baza):
    cfg, conn = baza
    _dodaj(cfg, conn)
    wynik = _zapisz(cfg, conn)
    assert wynik.cel_zlozenia == 0
    assert _cel_w_pliku(wynik.sciezka) == "0"


def test_pierwsze_zlozenie_pelnego_zakonczonego_roku_z_obowiazkiem_ma_cel_jeden(baza):
    cfg, conn = baza
    _dodaj(cfg, conn)
    wynik = _zapisz(cfg, conn, pierwsze_zlozenie=True)
    assert wynik.cel_zlozenia == 1
    assert _cel_w_pliku(wynik.sciezka) == "1"


def test_pierwsze_zlozenie_odmawia_okres_czesciowy_bez_pliku(baza, tmp_path):
    cfg, conn = baza
    _dodaj(cfg, conn)
    with pytest.raises(NieprawidloweDaneError) as blad:
        _zapisz(cfg, conn, od=date(2026, 1, 1), do=date(2026, 3, 31), pierwsze_zlozenie=True)
    assert blad.value.kod == "ryczalt.pierwsze_zlozenie_niepelny_rok"
    assert not any(tmp_path.rglob("JPK_EWP_*"))
    assert _liczba(conn, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'ryczalt_jpk_ewp_zapisz'") == 0


def test_pierwsze_zlozenie_odmawia_rok_jeszcze_niezakonczony(baza, tmp_path):
    cfg, conn = baza
    _dodaj(cfg, conn)
    with pytest.raises(NieprawidloweDaneError) as blad:
        _zapisz(cfg, conn, pierwsze_zlozenie=True, dzisiaj=date(2026, 12, 31))
    assert blad.value.kod == "ryczalt.pierwsze_zlozenie_rok_niezakonczony"
    assert not any(tmp_path.rglob("JPK_EWP_*"))


def test_pierwsze_zlozenie_odmawia_za_2026_bez_obowiazku_jpk_v7m(tmp_path):
    """Za 2026 r. obowiązek mają tylko płatnicy JPK_V7M (VAT czynny, rozliczenie miesięczne)."""
    cfg, conn = _zbuduj_baze(tmp_path, status_vat="zwolniony", czestotliwosc="kwartalna")
    _dodaj(cfg, conn)
    with pytest.raises(NieprawidloweDaneError) as blad:
        _zapisz(cfg, conn, pierwsze_zlozenie=True)
    assert blad.value.kod == "ryczalt.pierwsze_zlozenie_bez_obowiazku"
    assert not any(tmp_path.rglob("JPK_EWP_*"))


def test_od_2027_obowiazek_dotyczy_kazdego_podatnika_ryczaltu(tmp_path):
    cfg, conn = _zbuduj_baze(tmp_path, status_vat="zwolniony", czestotliwosc="kwartalna")
    _dodaj(cfg, conn, data_uzyskania=date(2027, 3, 1), data_wpisu=date(2027, 3, 2), dzisiaj=date(2028, 1, 10))
    wynik = _zapisz(cfg, conn, od=date(2027, 1, 1), do=date(2027, 12, 31), pierwsze_zlozenie=True, dzisiaj=date(2028, 1, 10))
    assert _cel_w_pliku(wynik.sciezka) == "1"


# --- korekta wpisu (HIGH 2) ---


def test_korekta_zapisuje_ujemna_kwote_wskazuje_wpis_i_kopiuje_punkt(baza):
    cfg, conn = baza
    pierwotny = _dodaj(cfg, conn, kwota="1000", punkt="2", dowod="FV/1", data_uzyskania=date(2026, 3, 1))
    korekta = _skoryguj(cfg, conn, pierwotny.id, kwota="250")
    assert korekta.kwota == Decimal("-250.00")
    assert korekta.korygowany_id == pierwotny.id
    assert (korekta.punkt, korekta.stawka_procent) == (pierwotny.punkt, pierwotny.stawka_procent)
    wiersz = conn.execute(
        "SELECT kwota, korygowany_id FROM ryczalt_przychod WHERE id = ?", (korekta.id,)
    ).fetchone()
    assert tuple(wiersz) == ("-250.00", pierwotny.id)
    assert _liczba(conn, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'ryczalt_przychod_skoryguj'") == 1


def test_korekta_obniza_sume_roku_i_plik_niesie_ujemne_k_8(baza):
    cfg, conn = baza
    pierwotny = _dodaj(cfg, conn, kwota="1000", dowod="FV/1", data_uzyskania=date(2026, 3, 1))
    _skoryguj(cfg, conn, pierwotny.id, kwota="250", data_uzyskania=date(2026, 3, 5))
    assert uslugi_ryczalt.ewidencja(conn, 2026).suma == Decimal("750")
    wynik = _zapisz(cfg, conn)
    assert wynik.suma == Decimal("750")
    korzen = etree.fromstring(wynik.sciezka.read_bytes())
    assert korzen.findtext("jpk:EWPCtrl/jpk:SumaPrzychodow", namespaces=_NS) == "750.00"
    assert [w.findtext("jpk:K_8", namespaces=_NS) for w in korzen.findall("jpk:EWPWiersz", namespaces=_NS)] == [
        "1000.00",
        "-250.00",
    ]


def test_korekta_ponad_pozostala_kwote_odmawia_a_rowna_pozostalej_przechodzi(baza):
    cfg, conn = baza
    pierwotny = _dodaj(cfg, conn, kwota="1000")
    _skoryguj(cfg, conn, pierwotny.id, kwota="800")
    with pytest.raises(NieprawidloweDaneError) as blad:
        _skoryguj(cfg, conn, pierwotny.id, kwota="201", dowod="KFV/2")
    assert blad.value.kod == "ryczalt.korekta_ponad_wpis"
    assert _liczba(conn, "SELECT count(*) FROM ryczalt_przychod") == 2
    _skoryguj(cfg, conn, pierwotny.id, kwota="200", dowod="KFV/3")
    assert uslugi_ryczalt.ewidencja(conn, 2026).suma == Decimal("0")


def test_korekty_korekty_odmawia(baza):
    cfg, conn = baza
    pierwotny = _dodaj(cfg, conn, kwota="1000")
    korekta = _skoryguj(cfg, conn, pierwotny.id, kwota="100")
    with pytest.raises(NieprawidloweDaneError) as blad:
        _skoryguj(cfg, conn, korekta.id, kwota="10", dowod="KFV/2")
    assert blad.value.kod == "ryczalt.korekta_korekty"


def test_korekta_z_data_w_nastepnym_roku_trafia_do_pliku_tego_roku(tmp_path):
    """Korekta przychodu 2026 wykryta w 2027 ma datę uzyskania z 2027 (K_3 zgodne ze
    zdarzeniem). Wiersz trafia do pliku 2027, a plik 2026 go nie zawiera."""
    cfg, conn = _zbuduj_baze(tmp_path)
    pierwotny = _dodaj(cfg, conn, kwota="1000", dowod="FV/1", data_uzyskania=date(2026, 3, 1))
    korekta = _skoryguj(cfg, conn, pierwotny.id, kwota="100", data_uzyskania=date(2027, 1, 4), data_wpisu=date(2027, 1, 4))
    assert korekta.data_uzyskania == date(2027, 1, 4)
    assert korekta.stawka_procent == pierwotny.stawka_procent
    assert uslugi_ryczalt.ewidencja(conn, 2026).suma == Decimal("1000")
    plik_2026 = _zapisz(cfg, conn, od=date(2026, 1, 1), do=date(2026, 12, 31))
    assert plik_2026.suma == Decimal("1000")
    assert plik_2026.liczba_wierszy == 1
    plik_2027 = _zapisz(cfg, conn, od=date(2027, 1, 1), do=date(2027, 12, 31), dzisiaj=date(2028, 1, 10))
    assert plik_2027.liczba_wierszy == 1
    assert plik_2027.suma == Decimal("-100")
    korzen = etree.fromstring(plik_2027.sciezka.read_bytes())
    assert korzen.findtext("jpk:EWPWiersz/jpk:K_8", namespaces=_NS) == "-100.00"


def test_korekta_przed_wpisem_odmawia_a_rowna_dacie_wpisu_przechodzi(baza):
    cfg, conn = baza
    pierwotny = _dodaj(cfg, conn, kwota="1000", data_uzyskania=date(2026, 3, 10))
    with pytest.raises(NieprawidloweDaneError) as blad:
        _skoryguj(cfg, conn, pierwotny.id, kwota="10", data_uzyskania=date(2026, 3, 9), data_wpisu=date(2026, 3, 9))
    assert blad.value.kod == "ryczalt.korekta_przed_wpisem"
    assert _liczba(conn, "SELECT count(*) FROM ryczalt_przychod") == 1
    korekta = _skoryguj(cfg, conn, pierwotny.id, kwota="10", data_uzyskania=date(2026, 3, 10), data_wpisu=date(2026, 3, 10))
    assert korekta.data_uzyskania == date(2026, 3, 10)


def test_pierwsze_zlozenie_liczy_obowiazek_wg_profilu_na_koniec_roku(tmp_path):
    """Podatnik, który zaczął ryczałt 14.07.2026, nie ma profilu 1 stycznia. Obowiązek za
    2026 r. ocenia się na koniec roku, więc plik CelZlozenia 1 przechodzi, o ile profil
    z 31.12 to VAT czynny z miesięcznym rozliczeniem. Przed zmianą tu było brak_profilu."""
    cfg, conn = _zbuduj_baze(tmp_path, obowiazuje_od=date(2026, 7, 14))
    _dodaj(cfg, conn, data_uzyskania=date(2026, 7, 20), dowod="FV/1")
    wynik = _zapisz(cfg, conn, pierwsze_zlozenie=True)
    assert wynik.cel_zlozenia == 1
    assert wynik.sciezka.name == "JPK_EWP_2026-01-01_2026-12-31_cel1.xml"


def test_profil_zamkniety_przed_koncem_roku_nie_blokuje_pliku(tmp_path):
    """Profil ryczałtowy zamknięty 30.09, a od 1.10 liniowy. Wpisy są tylko z czasu ryczałtu,
    więc plik za rok (CelZlozenia 0) nie jest blokowany brakiem profilu na 1 stycznia
    ani 31 grudnia: forma jest sprawdzana na dacie każdego wiersza."""
    cfg, conn = _zbuduj_baze(tmp_path, obowiazuje_od=date(2026, 1, 1))
    podatki_profil.zaplanuj_zmiane(
        conn,
        obowiazuje_od=date(2026, 10, 1),
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="0202",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1",
    )
    _dodaj(cfg, conn, data_uzyskania=date(2026, 3, 1), dowod="FV/1")
    wynik = _zapisz(cfg, conn)
    assert wynik.liczba_wierszy == 1
    assert wynik.cel_zlozenia == 0


def test_wiersz_z_czasu_bez_ryczaltu_odmawia_pliku_przed_zapisem(tmp_path):
    """Wpis z 10 marca 2026 zostaje w bazie, a profil zmieniono na liniowy od 1.03.2026
    (retroaktywnie). Plik za rok ma wtedy odmówić `forma_nie_ryczalt`, bez pliku i wpisu."""
    cfg, conn = _zbuduj_baze(tmp_path, obowiazuje_od=date(2026, 1, 1))
    _dodaj(cfg, conn, data_uzyskania=date(2026, 3, 10), dowod="FV/1")
    podatki_profil.zaplanuj_zmiane(
        conn,
        obowiazuje_od=date(2026, 3, 1),
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="0202",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1",
    )
    with pytest.raises(PodatkiError) as blad:
        _zapisz(cfg, conn)
    assert blad.value.kod == "ryczalt.forma_nie_ryczalt"
    assert not any(cfg.sciezka("biezace").rglob("JPK_EWP_*"))
    assert _liczba(conn, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'ryczalt_jpk_ewp_zapisz'") == 0


def test_korekta_nieistniejacego_wpisu_odmawia(baza):
    cfg, conn = baza
    with pytest.raises(NieprawidloweDaneError) as blad:
        _skoryguj(cfg, conn, 999, kwota="10")
    assert blad.value.kod == "ryczalt.korekta_brak_wpisu"


# --- znaki w numerze dowodu (LOW 4) i zapis pliku (LOW 5) ---


def test_numer_dowodu_ze_znakiem_sterujacym_odmawia_przed_zapisem(baza):
    cfg, conn = baza
    with pytest.raises(NieprawidloweDaneError) as blad:
        _dodaj(cfg, conn, dowod="FV\x0b1")
    assert blad.value.kod == "ryczalt.numer_dowodu_znak_niedozwolony"
    assert _liczba(conn, "SELECT count(*) FROM ryczalt_przychod") == 0


def test_blad_zapisu_pliku_zostawia_wpis_i_bajty_do_ponowienia(baza):
    """Na miejscu katalogu roku leży zwykły plik, więc zapis na dysk nie wychodzi. Wpis
    i bajty JPK są już w bazie (jedna transakcja), więc usługa odpowiada `PodatkiError`
    z kodem, a wpis czeka na ponowienie. Po usunięciu przeszkody ponowienie zapisuje plik
    z bazy i nie dopisuje drugiego wpisu."""
    cfg, conn = baza
    _dodaj(cfg, conn)
    cfg.sciezka("biezace").mkdir(parents=True, exist_ok=True)
    przeszkoda = cfg.sciezka("biezace") / "2026"
    przeszkoda.write_text("nie katalog", encoding="utf-8")
    with pytest.raises(PodatkiError) as blad:
        _zapisz(cfg, conn)
    assert blad.value.kod == "ryczalt.jpk_ewp_zapis"
    assert _liczba(conn, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'ryczalt_jpk_ewp_zapisz'") == 1
    assert _liczba(conn, "SELECT count(*) FROM plik_oczekujacy") == 1

    przeszkoda.unlink()
    zapisane, bledy = ponow_oczekujace(conn)

    assert bledy == []
    assert len(zapisane) == 1
    assert zapisane[0].is_file()
    assert _liczba(conn, "SELECT count(*) FROM plik_oczekujacy") == 0
    assert _liczba(conn, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'ryczalt_jpk_ewp_zapisz'") == 1


def test_lista_roku_wybiera_po_dacie_uzyskania_nie_wpisu(baza):
    """Lista roku (`ewidencja`, CLI, okno, strona) filtruje po dacie uzyskania tak jak plik JPK.
    Wpis z 31.12.2026 zapisany 15.01.2027 jest w roku 2026, a wpis z 4.01.2027 nie."""
    cfg, conn = baza
    _dodaj(
        cfg, conn, kwota="100", dowod="FV/1", data_uzyskania=date(2026, 12, 31), data_wpisu=date(2027, 1, 15),
        dzisiaj=date(2027, 1, 15),
    )
    _dodaj(
        cfg, conn, kwota="200", dowod="FV/2", data_uzyskania=date(2027, 1, 4), data_wpisu=date(2027, 1, 15),
        dzisiaj=date(2027, 1, 15),
    )
    lista_2026 = uslugi_ryczalt.ewidencja(conn, 2026)
    lista_2027 = uslugi_ryczalt.ewidencja(conn, 2027)
    assert [w.numer_dowodu for w in lista_2026.wiersze] == ["FV/1"]
    assert lista_2026.suma == Decimal("100")
    assert [w.numer_dowodu for w in lista_2027.wiersze] == ["FV/2"]


def test_korekta_po_pierwszym_zlozeniu_ma_cel_dwa_i_wpis_w_dzienniku(baza):
    cfg, conn = baza
    _dodaj(cfg, conn)
    _zapisz(cfg, conn, pierwsze_zlozenie=True)
    wynik = _zapisz(cfg, conn, korekta=True)
    assert wynik.cel_zlozenia == 2
    assert _cel_w_pliku(wynik.sciezka) == "2"
    assert _liczba(conn, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'ryczalt_jpk_ewp_zapisz'") == 2


def test_korekta_bez_pierwszego_pliku_odmawia_bez_pliku(baza, tmp_path):
    cfg, conn = baza
    _dodaj(cfg, conn)
    with pytest.raises(NieprawidloweDaneError) as blad:
        _zapisz(cfg, conn, korekta=True)
    assert blad.value.kod == "ryczalt.korekta_bez_pierwotnego"
    assert not any(tmp_path.rglob("JPK_EWP_*"))
    assert _liczba(conn, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'ryczalt_jpk_ewp_zapisz'") == 0


def test_korekta_nie_uznaje_pliku_na_zadanie_za_pierwotny(baza, tmp_path):
    """Plik CelZlozenia 0 za ten rok to nie pierwsze złożenie: korekta bez CelZlozenia 1 odmawia."""
    cfg, conn = baza
    _dodaj(cfg, conn)
    _zapisz(cfg, conn)
    with pytest.raises(NieprawidloweDaneError) as blad:
        _zapisz(cfg, conn, korekta=True)
    assert blad.value.kod == "ryczalt.korekta_bez_pierwotnego"


def test_korekta_odmawia_okres_czesciowy(baza, tmp_path):
    cfg, conn = baza
    _dodaj(cfg, conn)
    with pytest.raises(NieprawidloweDaneError) as blad:
        _zapisz(cfg, conn, od=date(2026, 1, 1), do=date(2026, 3, 31), korekta=True)
    assert blad.value.kod == "ryczalt.korekta_niepelny_rok"
    assert not any(tmp_path.rglob("JPK_EWP_*"))


def test_korekta_odmawia_rok_jeszcze_niezakonczony(baza, tmp_path):
    cfg, conn = baza
    _dodaj(cfg, conn)
    _zapisz(cfg, conn, pierwsze_zlozenie=True)
    with pytest.raises(NieprawidloweDaneError) as blad:
        _zapisz(cfg, conn, korekta=True, dzisiaj=date(2026, 12, 31))
    assert blad.value.kod == "ryczalt.korekta_rok_niezakonczony"


def test_korekta_odmawia_za_2026_bez_obowiazku_jpk_v7m(tmp_path):
    cfg, conn = _zbuduj_baze(tmp_path, status_vat="zwolniony", czestotliwosc="kwartalna")
    _dodaj(cfg, conn)
    with pytest.raises(NieprawidloweDaneError) as blad:
        _zapisz(cfg, conn, korekta=True)
    assert blad.value.kod == "ryczalt.korekta_bez_obowiazku"
    assert not any(tmp_path.rglob("JPK_EWP_*"))


def test_pierwsze_zlozenie_razem_z_korekta_odmawia(baza, tmp_path):
    cfg, conn = baza
    _dodaj(cfg, conn)
    with pytest.raises(NieprawidloweDaneError) as blad:
        _zapisz(cfg, conn, pierwsze_zlozenie=True, korekta=True)
    assert blad.value.kod == "ryczalt.cel_sprzeczny"
    assert not any(tmp_path.rglob("JPK_EWP_*"))


def test_lista_roku_odcina_wpis_z_pierwszego_dnia_nastepnego_roku(baza):
    """LOW 5: `ewidencja` (lista roku w oknie, CLI i na stronie) filtruje po dacie uzyskania.
    Wpis z 31.12 należy do roku, wpis z 1.01 następnego roku już nie."""
    cfg, conn = baza
    _dodaj(cfg, conn, data_uzyskania=date(2026, 12, 31), dowod="FV/26")
    _dodaj(cfg, conn, data_uzyskania=date(2027, 1, 1), dowod="FV/27")
    assert [w.numer_dowodu for w in uslugi_ryczalt.ewidencja(conn, 2026).wiersze] == ["FV/26"]
    assert [w.numer_dowodu for w in uslugi_ryczalt.ewidencja(conn, 2027).wiersze] == ["FV/27"]


def test_zaliczka_miesiaca_odlicza_polowe_zaplaconej_zdrowotnej(baza):
    # 10 000 zł w marcu, pkt 2b (12 %). Składka za luty zapłacona 20.03 (498,35 zł): odliczenie
    # 249,18 zł, podatek (10 000 minus 249,18) × 12 % = 1 170,10 zł (art. 11 ust. 1a, art. 21 ust. 1).
    cfg, conn = baza
    _dodaj(cfg, conn, kwota="10000", punkt="2b", data_uzyskania=date(2026, 3, 1))
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
        data_wplaty=date(2026, 3, 20),
        okres="2026-02",
        kwota=Decimal("498.35"),
    )
    wynik = uslugi_ryczalt.zaliczka_miesiaca(conn, miesiac="2026-03")
    assert wynik.przychod == Decimal("10000")
    assert wynik.odliczenie_zdrowotnej == Decimal("249.18")
    # 1170,10 zł zaokrąglone do pełnych złotych (art. 63 § 1 Ordynacji podatkowej).
    assert wynik.zaliczka == Decimal("1170")


def test_zaliczka_miesiaca_bez_wplaty_nie_odlicza(baza):
    cfg, conn = baza
    _dodaj(cfg, conn, kwota="10000", punkt="2b", data_uzyskania=date(2026, 3, 1))
    wynik = uslugi_ryczalt.zaliczka_miesiaca(conn, miesiac="2026-03")
    assert wynik.odliczenie_zdrowotnej == Decimal("0")
    assert wynik.zaliczka == Decimal("1200.00")


def test_skladka_zdrowotna_miesiaca_liczy_od_przychodu_narastajaco(baza):
    cfg, conn = baza
    for m in range(1, 8):
        _dodaj(cfg, conn, kwota="5000" if m <= 6 else "50000", punkt="2b", data_uzyskania=date(2026, m, 1), dowod=f"FV/{m}")
    wynik = uslugi_ryczalt.skladka_zdrowotna_miesiaca(conn, miesiac="2026-07")
    assert wynik.przychod_narastajaco == Decimal("80000")
    assert wynik.skladka == Decimal("830.58")


def test_rozliczenie_zdrowotnej_roku_z_przychodem_330000(baza):
    # 8 638,04 zł należnych w miesiącach, roczna 17 940,48 zł, wpłacone 8 638,04 zł: dopłata 9 302,44 zł.
    cfg, conn = baza
    for m in range(1, 13):
        _dodaj(cfg, conn, kwota="5000" if m <= 6 else "50000", punkt="2b", data_uzyskania=date(2026, m, 1), dowod=f"FV/{m}")
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
        data_wplaty=date(2026, 12, 20),
        okres="2026-12",
        kwota=Decimal("8638.04"),
    )
    wynik = uslugi_ryczalt.rozliczenie_zdrowotnej_roku(conn, rok=2026, miesiace=12)
    assert wynik.przychod_roku == Decimal("330000")
    assert wynik.skladka_roczna == Decimal("17940.48")
    assert wynik.doplata == Decimal("9302.44")


def test_rozliczenie_zdrowotnej_2027_odmawia_bez_przecietnego_wynagrodzenia(baza):
    cfg, conn = baza
    with pytest.raises(PodatkiError) as blad:
        uslugi_ryczalt.rozliczenie_zdrowotnej_roku(conn, rok=2027, miesiace=12)
    assert blad.value.kod == "podatki.brak_reguly"


def test_pit28_roczny_sumuje_zaliczki_miesieczne_i_polowe_skladki(baza):
    # Ten sam przykład co dla dopłaty: 330 000 zł, zapłacone 8 638,04 zł. Połowa składki
    # odliczona od przychodu roku to 4 319,02 zł; zaliczki to suma dwunastu miesięcy z ewidencji.
    cfg, conn = baza
    zasiej_zus_wlasciciela(conn, rok=2026)
    for m in range(1, 13):
        _dodaj(cfg, conn, kwota="5000" if m <= 6 else "50000", punkt="2b", data_uzyskania=date(2026, m, 1), dowod=f"FV/{m}")
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
        data_wplaty=date(2026, 12, 20),
        okres="2026-12",
        kwota=Decimal("8638.04"),
    )
    wynik = uslugi_ryczalt.pit28_roczny(conn, rok=2026)
    assert wynik.przychod_roku == Decimal("330000")
    assert wynik.odliczenie_zdrowotnej_roku == Decimal("4319.02")
    # Zeznanie liczy grosze, a kwota do wpłaty za miesiąc idzie w pełnych złotych.
    assert wynik.zaliczki_roku == sum(wynik.zaliczki_miesieczne, Decimal("0"))
    for m, dokladna in enumerate(wynik.zaliczki_miesieczne, start=1):
        do_wplaty = uslugi_ryczalt.zaliczka_miesiaca(conn, miesiac=f"2026-{m:02d}").zaliczka
        assert do_wplaty == do_wplaty.to_integral_value() and abs(do_wplaty - dokladna) <= Decimal("0.5")


def test_tekst_pit28_nie_zaokragla_i_podaje_symbol_ppe():
    wynik = uslugi_ryczalt.Pit28Ryczaltu(
        rok=2026,
        skladki_spoleczne_roku=Decimal("0"),
        przychod_roku=Decimal("10000"),
        zaliczki_roku=Decimal("1170.10"),
        odliczenie_zdrowotnej_roku=Decimal("249.18"),
        przychod_wg_stawki={Decimal("12"): Decimal("10000")},
        przychod_pkt_4=Decimal("0"),
        zaliczki_miesieczne=(Decimal("1170.10"),) + (Decimal("0"),) * 11,
        wplacone_zaliczki_miesieczne=(Decimal("0"),) * 12,
    )
    tekst = uslugi_ryczalt.tekst_pit28(wynik)
    assert "suma 12 miesięcy: 1170,10 zł" in tekst
    assert "Odliczona połowa składki zdrowotnej (art. 11 ust. 1a): 249,18 zł" in tekst
    assert "Symbol wpłaty zaliczki ryczałtu w mikrorachunku: PPE." in tekst


def _zdrowotna(conn, *, data_wplaty: date, okres: str, kwota: str) -> None:
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
        data_wplaty=data_wplaty,
        okres=okres,
        kwota=Decimal(kwota),
    )


def _przychod_2026(cfg, conn, *, grudzien: str | None) -> None:
    """Przychód 10 000 zł w każdym miesiącu 2026 r. (pkt 2b, 12 %), a grudzień tylko gdy podany."""
    for m in range(1, 12):
        _dodaj(cfg, conn, kwota="10000", punkt="2b", dowod=f"FV/{m}", data_uzyskania=date(2026, m, 1))
    if grudzien is not None:
        _dodaj(cfg, conn, kwota=grudzien, punkt="2b", dowod="FV/12", data_uzyskania=date(2026, 12, 1))


def _skladki_2026(conn) -> None:
    """Składka za grudzień 2025 zapłacona 20.01.2026 (600 zł), potem 11 × 400 zł od 20.02 do 20.12.2026."""
    _zdrowotna(conn, data_wplaty=date(2026, 1, 20), okres="2025-12", kwota="600")
    for m in range(2, 13):
        _zdrowotna(conn, data_wplaty=date(2026, m, 20), okres=f"2026-{m - 1:02d}", kwota="400")


def _obliczenie_xml(wynik: uslugi_ryczalt.Pit28Ryczaltu) -> pit28_xml.Obliczenie:
    return pit28_xml.wylicz(
        pit28_xml.DanePit28(
            rok=wynik.rok,
            przychody=wynik.przychod_wg_stawki,
            odliczenie_zdrowotnej=wynik.odliczenie_zdrowotnej_roku,
            skladki_spoleczne=wynik.skladki_spoleczne_roku,
            zaliczki=wynik.wplacone_zaliczki_miesieczne,
            kwartalnie=False,
        )
    )


def test_poz_105_liczy_sie_z_roku_a_nie_z_miesiecy(baza):
    # Wpłacone w 2026 r.: 600 + 11 × 400 = 5 000 zł, połowa 2 500 zł. Przychód roku 120 000 zł, więc
    # poz. 105 = 2 500 zł. Składki społeczne 12 × 1 788,29 zł (poz. 98) też schodzą z podstawy:
    # 120 000 − 21 459,48 − 2 500 = 96 040,52 zł, zaokrąglone do złotego 96 041 zł, × 12 % = 11 524,92 zł,
    # czyli 11 525 zł. Miesięczne zaliczki (14 100 zł) są bez składek społecznych, bo wchodzą tylko do zeznania.
    cfg, conn = baza
    zasiej_zus_wlasciciela(conn, rok=2026)
    _przychod_2026(cfg, conn, grudzien="10000")
    _skladki_2026(conn)
    wynik = uslugi_ryczalt.pit28_roczny(conn, rok=2026)
    assert wynik.odliczenie_zdrowotnej_roku == Decimal("2500.00")
    assert wynik.zaliczki_roku == Decimal("14100.00")
    assert _obliczenie_xml(wynik).ryczalt_nalezny == Decimal("11525")


def test_grudzien_bez_przychodu_nie_traci_odliczenia_rocznego(baza):
    # Poz. 105 = min(2 500, 110 000) = 2 500 zł: grudzień bez przychodu nie traci odliczenia rocznego.
    # Podstawa po składkach społecznych (poz. 98, 21 459,48 zł) i zdrowotnej: 110 000 − 21 459,48 − 2 500 =
    # 86 040,52 zł, zaokrąglone do złotego 86 041 zł, ryczałt 10 325 zł. Miesięczne zaliczki sumują się
    # do 12 924 zł, więc nadpłata to 2 599 zł.
    cfg, conn = baza
    zasiej_zus_wlasciciela(conn, rok=2026)
    _przychod_2026(cfg, conn, grudzien=None)
    _skladki_2026(conn)
    wynik = uslugi_ryczalt.pit28_roczny(conn, rok=2026)
    assert wynik.odliczenie_zdrowotnej_roku == Decimal("2500.00")
    assert wynik.zaliczki_roku == Decimal("12924.00")
    obl = _obliczenie_xml(wynik)
    assert obl.poz["P_105"] == Decimal("2500.00")
    assert obl.poz["P_202"] == Decimal("86041")
    assert obl.ryczalt_nalezny == Decimal("10325")
    # Wpłaty ryczałtu (P_236) i do zapłaty z nadpłatą sprawdza zeznanie XML w test_uslugi_ryczalt_pit28_xml.py,
    # bo tam kwoty idą z zapisu pliku, a nie z pomocnika.


def test_rok_na_ryczalcie_ma_pozycje_pit28_a_nie_pit36l(tmp_path):
    """Lista kontrolna dla roku w całości na ryczałcie nazywała pozycję PIT-36L, którego silnik odmawia dla formy
    innej niż liniowa, więc pozycja nigdy nie była gotowa. Ten sam rok co test niżej (przychód grudnia 10 000 zł,
    składki 2026, ryczałt 11 561 zł liczony ręcznie w tamtym teście) ma pozycję PIT-28 i Gotowe."""
    from eliczydlo.uslugi import podatki as uslugi_podatki

    cfg, conn = _zbuduj_baze(tmp_path, forma="liniowy", obowiazuje_od=date(2025, 1, 1))
    try:
        podatki_profil.zaplanuj_zmiane(
            conn,
            obowiazuje_od=date(2026, 1, 1),
            forma_opodatkowania="ryczalt",
            status_vat="czynny",
            czestotliwosc_jpk="miesieczna",
            kod_urzedu_skarbowego="0202",
            nazwa_urzedu="Urząd Skarbowy Testowy",
            adres_urzedu="ul. Testowa 1",
        )
        zasiej_zus_wlasciciela(conn, rok=2026)
        _przychod_2026(cfg, conn, grudzien="10000")
        _skladki_2026(conn)
        pozycja = uslugi_podatki._pozycja_pit36l(
            conn, 2026, stawki_dostepne=True, od_dzialalnosci=cfg.data_rozpoczecia
        )
        assert pozycja.nazwa == "PIT-28"
        assert pozycja.status == uslugi_podatki.STATUS_GOTOWE, pozycja.powod
    finally:
        conn.close()


def test_formy_roku_liczy_miesiace_od_startu_dzialalnosci_a_nie_z_kpir(tmp_path):
    # Liniowy do 30.06.2026, ryczałt od 1.07.2026, działalność od 14.07.2026. Rok 2026 nie ma wpisów KPiR (ewidencja
    # ryczałtu go nie prowadzi), więc liczą się miesiące od startu: sam ryczałt. Start od 1.01.2026 dorzuca liniowy
    # z pierwszego półrocza. Forma roku nie jest odmową, mimo braku KPiR.
    from eliczydlo.podatki import pit36_roczny

    cfg, conn = _zbuduj_baze(tmp_path, forma="liniowy", obowiazuje_od=date(2025, 1, 1))
    try:
        # `zaplanuj_zmiane` odmawia ryczałtu w środku roku (art. 9 ust. 1 ustawy o zryczałtowanym podatku). Baza może mieć
        # taki rok z wcześniejszej wersji programu, więc scena zakłada go wprost: domknięty liniowy i nowy wiersz.
        conn.execute("UPDATE profil_podatkowy SET obowiazuje_do = '2026-06-30' WHERE obowiazuje_do IS NULL")
        podatki_profil.zapisz(
            conn,
            obowiazuje_od=date(2026, 7, 1),
            forma_opodatkowania="ryczalt",
            metoda_kasowa=False,
            status_vat="czynny",
            czestotliwosc_jpk="miesieczna",
            kod_urzedu_skarbowego="0202",
            nazwa_urzedu="Urząd Skarbowy Testowy",
            adres_urzedu="ul. Testowa 1",
        )
        assert pit36_roczny.formy_wystepujace_w_roku(conn, 2026, od_dzialalnosci=cfg.data_rozpoczecia) == {"ryczalt"}
        assert pit36_roczny.formy_wystepujace_w_roku(conn, 2026, od_dzialalnosci=date(2026, 1, 1)) == {
            "liniowy",
            "ryczalt",
        }
    finally:
        conn.close()


def test_skladka_za_okres_na_liniowym_nie_wchodzi_do_ryczaltu(tmp_path):
    # Grudzień 2025 był na liniowym, więc 600 zł zapłacone 20.01.2026 nie wchodzi do ryczałtu 2026.
    # Z = 4 400 zł, połowa 2 200 zł. Składki społeczne 12 × 1 788,29 zł za 2026 r. (wszystkie miesiące na ryczałcie):
    # 120 000 − 21 459,48 − 2 200 = 96 340,52 zł, zaokrąglone do 96 341 zł, × 12 % = 11 560,92 zł, czyli 11 561 zł.
    cfg, conn = _zbuduj_baze(tmp_path, forma="liniowy", obowiazuje_od=date(2025, 1, 1))
    try:
        podatki_profil.zaplanuj_zmiane(
            conn,
            obowiazuje_od=date(2026, 1, 1),
            forma_opodatkowania="ryczalt",
            status_vat="czynny",
            czestotliwosc_jpk="miesieczna",
            kod_urzedu_skarbowego="0202",
            nazwa_urzedu="Urząd Skarbowy Testowy",
            adres_urzedu="ul. Testowa 1",
        )
        zasiej_zus_wlasciciela(conn, rok=2026)
        _przychod_2026(cfg, conn, grudzien="10000")
        _skladki_2026(conn)
        wynik = uslugi_ryczalt.pit28_roczny(conn, rok=2026)
        assert wynik.odliczenie_zdrowotnej_roku == Decimal("2200.00")
        assert _obliczenie_xml(wynik).ryczalt_nalezny == Decimal("11561")
    finally:
        conn.close()


def test_krok_6_miesiaca_na_ryczalcie_chce_zaliczki_ryczaltu_a_nie_pit(baza):
    # Przychód 10 000 zł z pkt 2b (12 %): zaliczka 10 000 × 12 % = 1 200 zł (art. 21 ust. 1 ustawy o
    # zryczałtowanym podatku). Krok 6 ma pokazać tę zaliczkę jako `zaliczka_ryczaltu` (PPE), a nie PIT-36L.
    # Zaliczka PIT wpisana za miesiąc na ryczałcie nie zamyka kroku.
    # Miesiąc to sierpień: fikstura zaczyna działalność 14.07.2026, a krok 6 miesiąca sprzed startu zostaje
    # „Oczekuje” (`stan_miesiaca`, `poza_zakresem`). Składka zdrowotna za sierpień: 9 228,64 zł × 60 % = 5 537,18 zł,
    # × 9 % = 498,35 zł (przychód narastająco 10 000 zł poniżej progu 60 000 zł, art. 81 ust. 2e-2f).
    # Składki społeczne właściciela za sierpień, poza DRA: 1 788,29 zł (IV.37) + FP 2,45 % z 5 652 zł = 138,47 zł,
    # razem 1 926,76 zł. Bez kartoteki ZUS właściciela ta pozycja nie ma kwoty, więc krok zostaje „Oczekuje”.
    from eliczydlo.uslugi import rozliczenie

    cfg, conn = baza
    zasiej_zus_wlasciciela(conn, rok=2026, pominiete_miesiace=(8,))
    _dodaj(cfg, conn, kwota="10000", punkt="2b", dowod="FV/8", data_uzyskania=date(2026, 8, 1))
    # Brak deklaracji za lipiec w programie: P_39 sierpnia wpisuje człowiek, tu zero (program nie zgaduje).
    uslugi_jpk.ustaw_nadwyzke_otwarcia(cfg, conn, "2026-08", "0", kontekst=kontekst_testowy("nadwyżka P_39 sierpnia"))
    platnosci = rozliczenie.platnosci_miesiaca(cfg, conn, "2026-08", dzisiaj=date(2026, 9, 10))
    pozycja = next(p for p in platnosci.pozycje if p.rodzaj == wplaty.RODZAJ_ZALICZKA_RYCZALTU)
    assert pozycja.kwota == Decimal("1200")
    assert not any(p.rodzaj == wplaty.RODZAJ_ZALICZKA_PIT for p in platnosci.pozycje)

    def krok_6() -> str:
        stan = rozliczenie.stan_miesiaca(cfg, conn, "2026-08")
        return next(k.status for k in stan.kroki if k.numer == 6)

    _zdrowotna(conn, data_wplaty=date(2026, 9, 20), okres="2026-08", kwota="498.35")
    wplaty.zapisz(
        conn, rodzaj=wplaty.RODZAJ_VAT, data_wplaty=date(2026, 9, 25), okres="2026-08", kwota=Decimal("50")
    )
    wplaty.zapisz(
        conn, rodzaj=wplaty.RODZAJ_ZALICZKA_PIT, data_wplaty=date(2026, 9, 20), okres="2026-08", kwota=Decimal("1200")
    )
    assert krok_6() == "Oczekuje"
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_ZALICZKA_RYCZALTU,
        data_wplaty=date(2026, 9, 20),
        okres="2026-08",
        kwota=Decimal("1200"),
    )
    assert krok_6() == "Oczekuje"
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA,
        data_wplaty=date(2026, 9, 10),
        okres="2026-08",
        kwota=Decimal("1926.76"),
    )
    assert krok_6() == "Zakończone"


def test_zarejestrowano_liczy_wplate_zaliczki_ryczaltu(baza):
    # Ryczałt miesięczny, przychód 10 000 zł pkt 2b (12 %) w marcu 2026: zaliczka 1 200 zł (art. 21 ust. 1).
    # Wpłata 1 200 zł jako zaliczka ryczałtu (PPE) ma być w „Zarejestrowano” i w zapłaconym pozycji.
    # Dawniej suma czytała wpłaty PIT-36L, więc zostawało 0,00 zł.
    from eliczydlo.uslugi import rozliczenie

    cfg, conn = baza
    _dodaj(cfg, conn, kwota="10000", punkt="2b", dowod="FV/1", data_uzyskania=date(2026, 3, 1))
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_ZALICZKA_RYCZALTU,
        data_wplaty=date(2026, 4, 20),
        okres="2026-03",
        kwota=Decimal("1200"),
    )
    platnosci = rozliczenie.platnosci_miesiaca(cfg, conn, "2026-03", dzisiaj=date(2026, 4, 21))
    pozycja = next(p for p in platnosci.pozycje if p.rodzaj == wplaty.RODZAJ_ZALICZKA_RYCZALTU)
    assert pozycja.zaplacono == Decimal("1200")
    assert platnosci.zarejestrowano == Decimal("1200")


def test_krok_6_kwartalnika_pokazuje_kwote_kwartalu_tylko_w_miesiacu_3(tmp_path):
    # Ryczałt z wpłatami kwartalnymi (art. 21 ust. 1a), 2026 r. (działalność z 2026 r., więc bez kursu NBP).
    # Pkt 1 = 17 %, po 1 000 zł przychodu w każdym miesiącu I kwartału: 3 × 170,00 zł = 510,00 zł.
    # Miesiące 1 i 2 nie mają zobowiązania, zdanie informacyjne to mówi. W marcu: kwota kwartału, termin
    # 20.04.2026 i tytuł PPE 26K01. Wpłata 200 zł zostawia 310 zł, a kod QR niesie ten tytuł kwartalny.
    from eliczydlo.uslugi import przelew_qr as uslugi_przelew_qr
    from eliczydlo.uslugi import rozliczenie

    cfg, conn = _zbuduj_baze(tmp_path, wplaty_ryczaltu="kwartalna")
    try:
        for m in (1, 2, 3):
            _dodaj(cfg, conn, kwota="1000", punkt="1", dowod=f"FV/{m}", data_uzyskania=date(2026, m, 10))
        styczen = rozliczenie.platnosci_miesiaca(cfg, conn, "2026-01", dzisiaj=date(2026, 2, 1))
        assert not any(p.rodzaj == wplaty.RODZAJ_ZALICZKA_RYCZALTU for p in styczen.pozycje)
        assert any("miesiąca 3" in zdanie for zdanie in styczen.informacje)

        marzec = rozliczenie.platnosci_miesiaca(cfg, conn, "2026-03", dzisiaj=date(2026, 4, 10))
        pozycja = next(p for p in marzec.pozycje if p.rodzaj == wplaty.RODZAJ_ZALICZKA_RYCZALTU)
        assert pozycja.kwota == Decimal("510")
        assert pozycja.termin == "2026-04-20"
        assert pozycja.tytul_przelewu.startswith("PPE 26K01")

        wplaty.zapisz(
            conn,
            rodzaj=wplaty.RODZAJ_ZALICZKA_RYCZALTU,
            data_wplaty=date(2026, 4, 15),
            okres="2026-03",
            kwota=Decimal("200"),
        )
        kod = uslugi_przelew_qr.generuj(
            cfg,
            conn,
            "2026-03",
            wplaty.RODZAJ_ZALICZKA_RYCZALTU,
            kontekst=kontekst_testowy("kod QR ryczaltu kwartalnego"),
            dzisiaj=date(2026, 4, 10),
        )
        assert kod.kwota == Decimal("310")
        assert "PPE 26K01" in kod.lancuch
    finally:
        conn.close()


def test_krok_6_kwartalnika_wplata_na_styczen_liczy_sie_w_marcu(tmp_path):
    # Ryczałt kwartalny, 2026 r. (działalność z 2026 r., bez kursu NBP). Pkt 1 = 17 %, po 1 000 zł w każdym miesiącu
    # I kwartału: 3 × 170,00 zł = 510,00 zł. Wpłata 300 zł zapisana na styczeń (jeden wpis na dowolny miesiąc kwartału).
    # W marcu pozycja ma zapłacone 300 zł, a kod QR niesie resztkę 510 - 300 = 210 zł.
    from eliczydlo.uslugi import przelew_qr as uslugi_przelew_qr
    from eliczydlo.uslugi import rozliczenie

    cfg, conn = _zbuduj_baze(tmp_path, wplaty_ryczaltu="kwartalna")
    try:
        for m in (1, 2, 3):
            _dodaj(cfg, conn, kwota="1000", punkt="1", dowod=f"FV/{m}", data_uzyskania=date(2026, m, 10))
        wplaty.zapisz(
            conn,
            rodzaj=wplaty.RODZAJ_ZALICZKA_RYCZALTU,
            data_wplaty=date(2026, 2, 15),
            okres="2026-01",
            kwota=Decimal("300"),
        )
        marzec = rozliczenie.platnosci_miesiaca(cfg, conn, "2026-03", dzisiaj=date(2026, 4, 10))
        pozycja = next(p for p in marzec.pozycje if p.rodzaj == wplaty.RODZAJ_ZALICZKA_RYCZALTU)
        assert pozycja.kwota == Decimal("510")
        assert pozycja.zaplacono == Decimal("300")
        kod = uslugi_przelew_qr.generuj(
            cfg,
            conn,
            "2026-03",
            wplaty.RODZAJ_ZALICZKA_RYCZALTU,
            kontekst=kontekst_testowy("kod QR ryczaltu kwartalnego, wplata na styczen"),
            dzisiaj=date(2026, 4, 10),
        )
        assert kod.kwota == Decimal("210")
    finally:
        conn.close()


def test_kod_qr_zaliczki_ryczaltu_miesiecznej_niesie_symbol_ppe_i_kwote_kroku_6(baza):
    # Ta sama baza co krok 6: 10 000 zł z pkt 2b (12 %) w sierpniu 2026 r. daje zaliczkę 1 200 zł. Symbol
    # zaliczki ryczałtu w mikrorachunku to PPE (wykaz MF), więc tytuł kodu to „PPE 26M08 / NIP nip”, a kwota ta
    # sama co w kroku 6, bo kod bierze kwotę z tej samej pozycji.
    from eliczydlo.uslugi import przelew_qr as uslugi_przelew_qr

    cfg, conn = baza
    zasiej_zus_wlasciciela(conn, rok=2026, pominiete_miesiace=(8,))
    _dodaj(cfg, conn, kwota="10000", punkt="2b", dowod="FV/8", data_uzyskania=date(2026, 8, 1))
    kod = uslugi_przelew_qr.generuj(
        cfg,
        conn,
        "2026-08",
        wplaty.RODZAJ_ZALICZKA_RYCZALTU,
        kontekst=kontekst_testowy("kod QR ryczaltu miesiecznego"),
        dzisiaj=date(2026, 9, 10),
    )
    assert kod.kwota == Decimal("1200")
    assert kod.tytul == f"PPE 26M08 / NIP {cfg.firma_nip}"


def test_platnosci_ryczalt_z_czynnym_vat_odmowa_pit_nie_wywraca_vat(baza):
    # Ryczałt, VAT miesięczny czynny. Jedna faktura sierpniowa 1000,00 zł netto i 230,00 zł VAT, więc
    # P_51 za 2026-08 to 230,00 zł. Zaliczka PIT i składka nie mają wyliczenia dla ryczałtu: zostają
    # z kwotą „—” i powodem, a VAT dostaje swoją kwotę zamiast zastąpienia całej zakładki komunikatem.
    cfg, conn = baza
    faktura_id = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/8", data="2026-08-05")
    rejestr_vat_model.zasilanie_sprzedaz(conn, faktura_id)
    # Brak deklaracji za lipiec w programie: P_39 sierpnia wpisuje człowiek, tu zero (program nie zgaduje).
    uslugi_jpk.ustaw_nadwyzke_otwarcia(cfg, conn, "2026-08", "0", kontekst=kontekst_testowy("nadwyżka P_39 sierpnia"))

    dane = uslugi_podatki.dane_platnosci(cfg, conn, "2026-08", dzisiaj=date(2026, 9, 1))

    pit, skladka, vat = dane.zobowiazania
    assert pit.kwota == "—"
    assert skladka.kwota == "—"
    assert "'ryczalt'" in pit.instrukcja_rachunku
    assert "'ryczalt'" in skladka.instrukcja_rachunku
    assert vat.kwota_dec == Decimal("230.00")
    # Suma bez PIT i składki nie jest pełna: program nazywa brakujące kwoty zamiast pokazać sam VAT.
    assert dane.do_zaplaty_razem_dec is None
    assert "suma niepełna" in dane.do_zaplaty_razem
    assert "PIT, składka zdrowotna" in dane.do_zaplaty_razem


def _zaplacona_skladka_lipca(conn) -> None:
    # Składka zdrowotna za lipiec zapłacona 20.08.2026, więc wchodzi do odliczenia narastająco za sierpień.
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
        data_wplaty=date(2026, 8, 20),
        okres="2026-07",
        kwota=Decimal("300"),
    )


def test_zaliczka_na_skali_nie_odlicza_skladki_zdrowotnej(tmp_path):
    # Skala: zaliczka za sierpień 2026 nie odlicza składki z ewidencji (art. 30c ust. 2 dotyczy liniowca),
    # więc odliczenie to 0,00 zł, a zastrzeżenie o odliczaniu nie wchodzi.
    cfg, conn = _zbuduj_baze(tmp_path, forma="skala", obowiazuje_od=date(2026, 1, 1))
    zasiej_zus_wlasciciela(conn, rok=2026)
    try:
        kpir_model.zapisz_remanent_poczatkowy(
            conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
        )
        _zaplacona_skladka_lipca(conn)

        dane = uslugi_podatki.dane_zaliczki(cfg, conn, "2026-08")
    finally:
        conn.close()

    assert dane.odliczenie_skladki_zdrowotnej == Decimal("0")
    assert dane.zastrzezenie_skladka_zdrowotna == ""


def test_zaliczka_na_liniowym_odlicza_zaplacona_skladke_zdrowotna(tmp_path):
    # Ten sam przypadek na liniowym: zapłacone 300,00 zł mieści się w rocznym limicie, więc odlicza się w całości.
    cfg, conn = _zbuduj_baze(tmp_path, forma="liniowy", obowiazuje_od=date(2026, 1, 1))
    zasiej_zus_wlasciciela(conn, rok=2026)
    try:
        kpir_model.zapisz_remanent_poczatkowy(
            conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
        )
        _zaplacona_skladka_lipca(conn)

        dane = uslugi_podatki.dane_zaliczki(cfg, conn, "2026-08")
    finally:
        conn.close()

    assert dane.odliczenie_skladki_zdrowotnej == Decimal("300")
    assert dane.zastrzezenie_skladka_zdrowotna != ""


@pytest.mark.parametrize(("forma", "oferowana"), [("ryczalt", True), ("skala", False)])
def test_wybor_rodzaju_oferuje_zaliczke_ryczaltu_tylko_w_roku_na_ryczalcie(tmp_path, forma, oferowana):
    # Okno i strona biorą listę rodzajów wpłat z `uslugi.podatki.dane_ewidencji_wplat`. W roku na ryczałcie
    # wpłatę zaliczki ryczałtu trzeba móc wpisać (PIT-28 poz. 236 bierze tylko ją), a na skali nie.
    from eliczydlo.uslugi import podatki as uslugi_podatki

    cfg, conn = _zbuduj_baze(tmp_path, forma=forma)
    try:
        kody = {kod for kod, _nazwa in uslugi_podatki.dane_ewidencji_wplat(cfg, conn, 2026).rodzaje}
    finally:
        conn.close()
    assert (wplaty.RODZAJ_ZALICZKA_RYCZALTU in kody) is oferowana


def test_najem_prywatny_nie_dostaje_odliczenia_ani_nie_podnosi_limitu(baza):
    # Składka 498,35 zł za luty zapłacona 20.03 daje połowę 249,18 zł. Odliczenie to najwyżej przychód
    # z art. 6 ust. 1, czyli 100 zł; najem 5 000 zł go nie podnosi. Zaliczka: (100 − 100) × 12 % = 0 zł
    # i 5 000 × 8,5 % = 425 zł od najmu bez odliczenia.
    cfg, conn = baza
    _dodaj(cfg, conn, kwota="100", punkt="2b", dowod="FV/1", data_uzyskania=date(2026, 3, 1))
    _dodaj(
        cfg, conn, kwota="5000", punkt="4", dowod="FV/N", data_uzyskania=date(2026, 3, 2), najem_prywatny=True
    )
    _zdrowotna(conn, data_wplaty=date(2026, 3, 20), okres="2026-02", kwota="498.35")
    wynik = uslugi_ryczalt.zaliczka_miesiaca(conn, miesiac="2026-03")
    assert wynik.odliczenie_zdrowotnej == Decimal("100.00")
    assert wynik.zaliczka == Decimal("425.00")


def test_prog_skladki_zdrowotnej_pomniejsza_przychod_o_skladki_spoleczne(baza):
    # Art. 81 ust. 2g: przychody pomniejsza się o zapłacone składki społeczne. Przychód 65 000 zł, zapłacone
    # składki społeczne 10 000 zł: podstawa progu 55 000 zł, a to poniżej 60 000 zł, więc 60 % przeciętnego
    # wynagrodzenia i składka 9 % z 5 537,20 zł = 498,35 zł (przed zmianą 830,58 zł, z pełnego przychodu).
    cfg, conn = baza
    _dodaj(cfg, conn, kwota="65000", punkt="1", dowod="FV/1", data_uzyskania=date(2026, 1, 15))
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA,
        data_wplaty=date(2026, 6, 20),
        okres="2026-01",
        kwota=Decimal("10000"),
    )
    wynik = uslugi_ryczalt.skladka_zdrowotna_miesiaca(conn, miesiac="2026-06")
    assert wynik.przychod_narastajaco == Decimal("65000")
    assert wynik.przychod_do_progu == Decimal("55000")
    assert wynik.skladka == Decimal("498.35")


def test_najem_prywatny_nie_wchodzi_do_progu_skladki_zdrowotnej(baza):
    # Działalność 50 000 zł i najem prywatny 20 000 zł: próg liczy się z 50 000 zł (60 %), składka 498,35 zł,
    # a nie z 70 000 zł (830,58 zł).
    cfg, conn = baza
    _dodaj(cfg, conn, kwota="50000", punkt="1", dowod="FV/1", data_uzyskania=date(2026, 1, 15))
    _dodaj(
        cfg, conn, kwota="20000", punkt="4", dowod="FV/N", data_uzyskania=date(2026, 1, 16), najem_prywatny=True
    )
    wynik = uslugi_ryczalt.skladka_zdrowotna_miesiaca(conn, miesiac="2026-06")
    assert wynik.przychod_do_progu == Decimal("50000")
    assert wynik.skladka == Decimal("498.35")


def test_dzialalnosc_punktu_4_dostaje_odliczenie_a_najem_nie(baza):
    # Noclegi (pkt 4 lit. c) to działalność, nie najem prywatny (art. 6 ust. 1a), więc wchodzą w odliczenie
    # połowy składki (art. 11 ust. 1a). Ręcznie: składka 498,35 zł, odliczenie 249,18 zł, zaliczka
    # (10 000 − 249,18) × 8,5 % = 828,82 zł. Przed poprawką odliczenia nie było, a zaliczka wynosiła 850,00 zł.
    cfg, conn = baza
    _dodaj(
        cfg, conn, kwota="10000", punkt="4", dowod="FV/noclegi", data_uzyskania=date(2026, 3, 2), najem_prywatny=False
    )
    _zdrowotna(conn, data_wplaty=date(2026, 3, 20), okres="2026-02", kwota="498.35")
    wynik = uslugi_ryczalt.zaliczka_miesiaca(conn, miesiac="2026-03")
    assert wynik.odliczenie_zdrowotnej == Decimal("249.18")
    # 828,82 zł do wpłaty to 829 zł (art. 63 § 1 Ordynacji podatkowej).
    assert wynik.zaliczka == Decimal("829")


def test_punkt_4_bez_cechy_najmu_odmawia_przed_zapisem(baza):
    cfg, conn = baza
    with pytest.raises(NieprawidloweDaneError) as blad:
        _dodaj(cfg, conn, kwota="1000", punkt="4", dowod="FV/x", data_uzyskania=date(2026, 3, 1))
    assert blad.value.kod == "ryczalt.najem_brak_cechy"
    with pytest.raises(NieprawidloweDaneError) as blad_innego:
        _dodaj(cfg, conn, kwota="1000", punkt="2b", dowod="FV/y", data_uzyskania=date(2026, 3, 1), najem_prywatny=True)
    assert blad_innego.value.kod == "ryczalt.najem_nie_dotyczy"


def test_wpis_punktu_4_sprzed_migracji_blokuje_liczenie_do_ustalenia_cechy(baza):
    # Wpis punktu 4 bez cechy (sprzed migracji 0252) nie dostaje cichej wartości: zaliczka odmawia z nazwą
    # polecenia, a po `ustaw_najem_prywatny` liczy się jak wpis z cechą.
    cfg, conn = baza
    wpis = uslugi_ryczalt._wstaw_wiersz(
        conn,
        data_wpisu=date(2026, 3, 2),
        data_uzyskania=date(2026, 3, 2),
        numer_dowodu="FV/stary",
        kwota=Decimal("10000"),
        punkt="4",
        stawka_procent="8.5",
        korygowany_id=None,
        zdjeto_z_id=None,
        podmiot_powiazany=False,
        najem_prywatny=None,
        dane_kontrahenta=uslugi_ryczalt.DaneKontrahenta(None, None, None, None),
    )
    with pytest.raises(PodatkiError) as blad:
        uslugi_ryczalt.zaliczka_miesiaca(conn, miesiac="2026-03")
    assert blad.value.kod == "ryczalt.najem_nieustalony"
    assert f"najem-ustaw --id {wpis} " in str(blad.value)
    uslugi_ryczalt.ustaw_najem_prywatny(
        conn, kontekst=kontekst_testowy(), id_wpisu=wpis, najem_prywatny=False
    )
    _zdrowotna(conn, data_wplaty=date(2026, 3, 20), okres="2026-02", kwota="498.35")
    assert uslugi_ryczalt.zaliczka_miesiaca(conn, miesiac="2026-03").odliczenie_zdrowotnej == Decimal("249.18")
    with pytest.raises(NieprawidloweDaneError) as ponownie:
        uslugi_ryczalt.ustaw_najem_prywatny(
            conn, kontekst=kontekst_testowy(), id_wpisu=wpis, najem_prywatny=True
        )
    assert ponownie.value.kod == "ryczalt.najem_ustalony"


def _punkt_4(conn, *, najem: bool | None, korygowany_id: int | None = None, kwota: str = "10000") -> int:
    return uslugi_ryczalt._wstaw_wiersz(
        conn,
        data_wpisu=date(2026, 3, 2),
        data_uzyskania=date(2026, 3, 2),
        numer_dowodu="FV/stary",
        kwota=Decimal(kwota),
        punkt="4",
        stawka_procent="8.5",
        korygowany_id=korygowany_id,
        zdjeto_z_id=None,
        podmiot_powiazany=False,
        najem_prywatny=najem,
        dane_kontrahenta=uslugi_ryczalt.DaneKontrahenta(None, None, None, None),
    )


def _cecha(conn, id_wiersza: int) -> int | None:
    return conn.execute("SELECT najem_prywatny FROM ryczalt_przychod WHERE id = ?", (id_wiersza,)).fetchone()[0]


def test_cecha_ustalona_na_wpisie_idzie_takze_na_korekte_bez_cechy(baza):
    cfg, conn = baza
    pierwotny = _punkt_4(conn, najem=None)
    korekta = _punkt_4(conn, najem=None, korygowany_id=pierwotny, kwota="-2500")
    uslugi_ryczalt.ustaw_najem_prywatny(
        conn, kontekst=kontekst_testowy(), id_wpisu=pierwotny, najem_prywatny=False
    )
    assert _cecha(conn, pierwotny) == 0
    assert _cecha(conn, korekta) == 0


def test_cecha_wpisu_idzie_na_korekte_bez_cechy_gdy_wywolano_z_numerem_wpisu(baza):
    cfg, conn = baza
    pierwotny = _punkt_4(conn, najem=True)
    korekta = _punkt_4(conn, najem=None, korygowany_id=pierwotny, kwota="-2500")
    uslugi_ryczalt.ustaw_najem_prywatny(
        conn, kontekst=kontekst_testowy(), id_wpisu=pierwotny, najem_prywatny=True
    )
    assert _cecha(conn, korekta) == 1


def test_cecha_wpisu_idzie_na_korekte_bez_cechy_gdy_wywolano_z_numerem_korekty(baza):
    """Wywołanie z numerem pierwszej korekty ustala cechę całej grupy: wpisu i drugiej korekty bez cechy.
    Przed zmianą ustawiany był tylko wiersz podany w wywołaniu, więc druga korekta zostawała NULL."""
    cfg, conn = baza
    pierwotny = _punkt_4(conn, najem=True)
    korekta = _punkt_4(conn, najem=None, korygowany_id=pierwotny, kwota="-2500")
    korekta_2 = _punkt_4(conn, najem=None, korygowany_id=pierwotny, kwota="-1500")
    uslugi_ryczalt.ustaw_najem_prywatny(
        conn, kontekst=kontekst_testowy(), id_wpisu=korekta, najem_prywatny=True
    )
    assert _cecha(conn, korekta) == 1
    assert _cecha(conn, pierwotny) == 1
    assert _cecha(conn, korekta_2) == 1


def test_cecha_zgodna_z_wpisem_uzupelnia_null_mimo_korekty_z_inna_wartoscia(baza):
    """Wpis ma cechę, pierwsza korekta ma inną (zapisaną wcześniej), druga nie ma cechy. Podana cecha zgodna z wpisem
    uzupełnia tylko NULL-e i nie odmawia przez korektę z inną wartością. Przed zmianą odmowa padała tu z
    `ryczalt.najem_ustalony`, więc nie dało się ustalić cechy drugiej korekty żadnym poleceniem."""
    cfg, conn = baza
    pierwotny = _punkt_4(conn, najem=True)
    korekta_1 = _punkt_4(conn, najem=False, korygowany_id=pierwotny, kwota="-1000")
    korekta_2 = _punkt_4(conn, najem=None, korygowany_id=pierwotny, kwota="-1500")
    uslugi_ryczalt.ustaw_najem_prywatny(
        conn, kontekst=kontekst_testowy(), id_wpisu=pierwotny, najem_prywatny=True
    )
    assert _cecha(conn, korekta_1) == 0
    assert _cecha(conn, korekta_2) == 1


def test_cecha_inna_niz_wpisu_pierwotnego_odmawia_mimo_nieustalonej_korekty(baza):
    """Wpis ma cechę, podano inną. Odmowa nie zależy od tego, czy któraś korekta ma NULL: zmiana cechy idzie przez księgę."""
    cfg, conn = baza
    pierwotny = _punkt_4(conn, najem=True)
    korekta = _punkt_4(conn, najem=None, korygowany_id=pierwotny, kwota="-2500")
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_ryczalt.ustaw_najem_prywatny(
            conn, kontekst=kontekst_testowy(), id_wpisu=pierwotny, najem_prywatny=False
        )
    assert blad.value.kod == "ryczalt.najem_ustalony"
    assert _cecha(conn, korekta) is None


def test_cecha_z_numerem_korekty_odmawia_gdy_wpis_pierwotny_nie_ma_cechy(baza):
    cfg, conn = baza
    pierwotny = _punkt_4(conn, najem=None)
    korekta = _punkt_4(conn, najem=None, korygowany_id=pierwotny, kwota="-2500")
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_ryczalt.ustaw_najem_prywatny(
            conn, kontekst=kontekst_testowy(), id_wpisu=korekta, najem_prywatny=True
        )
    assert blad.value.kod == "ryczalt.korekta_korekty"
    assert f"nr {pierwotny}" in str(blad.value)
    assert _cecha(conn, korekta) is None
    assert _cecha(conn, pierwotny) is None


def test_cecha_inna_niz_korekty_przy_nieustalonym_wpisie_odmawia(baza):
    # Korekta ma już cechę, wpis pierwotny nie: podana wartość musi się zgadzać z tą cechą.
    cfg, conn = baza
    pierwotny = _punkt_4(conn, najem=None)
    korekta = _punkt_4(conn, najem=True, korygowany_id=pierwotny, kwota="-2500")
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_ryczalt.ustaw_najem_prywatny(
            conn, kontekst=kontekst_testowy(), id_wpisu=pierwotny, najem_prywatny=False
        )
    assert blad.value.kod == "ryczalt.najem_ustalony"
    assert _cecha(conn, pierwotny) is None
    assert _cecha(conn, korekta) == 1


def test_roczna_zdrowotna_liczy_wplaty_za_okresy_a_nie_dzien_przelewu(tmp_path):
    # Grudzień 2025 był na liniowym, cały 2026 na ryczałcie, przychód 50 000 zł (poniżej 60 000 zł, 60 %).
    # Dwanaście wpłat po 498,35 zł za miesiące 2026, ostatnia za grudzień zapłacona 20.01.2027. Grudniowa wpłata
    # z 2025 r. (zapłacona w 2026) nie należy do roku 2026, bo jej okres jest na liniowym.
    # Wpłaty za okresy: 12 × 498,35 = 5 980,20 zł. Roczna składka: 9 228,64 × 60 % × 12 = 66 446,21 zł po zaokrągleniu,
    # × 9 % = 5 980,16 zł. Różnica −0,04 zł to nadpłata, którą zwraca ZUS na wniosek (art. 81 ust. 2i), a nie dopłata 0 zł.
    # Przed poprawką liczono wpłaty z dnia przelewu: w 2026 r. weszło 11 × 498,35 zł, a grudzień wypadał w 2027 r.
    cfg, conn = _zbuduj_baze(tmp_path, forma="liniowy", obowiazuje_od=date(2025, 1, 1))
    try:
        podatki_profil.zaplanuj_zmiane(
            conn,
            obowiazuje_od=date(2026, 1, 1),
            forma_opodatkowania="ryczalt",
            status_vat="czynny",
            czestotliwosc_jpk="miesieczna",
            kod_urzedu_skarbowego="0202",
            nazwa_urzedu="Urząd Skarbowy Testowy",
            adres_urzedu="ul. Testowa 1",
        )
        _dodaj(cfg, conn, kwota="50000", punkt="1", dowod="FV/1", data_uzyskania=date(2026, 3, 1))
        _zdrowotna(conn, data_wplaty=date(2026, 1, 20), okres="2025-12", kwota="498.35")
        for m in range(1, 13):
            data_wplaty = date(2026, m + 1, 20) if m < 12 else date(2027, 1, 20)
            _zdrowotna(conn, data_wplaty=data_wplaty, okres=f"2026-{m:02d}", kwota="498.35")
        wynik = uslugi_ryczalt.rozliczenie_zdrowotnej_roku(conn, rok=2026, miesiace=12)
        assert wynik.zaplacona == Decimal("5980.20")
        assert wynik.skladka_roczna == Decimal("5980.16")
        assert wynik.doplata == Decimal("-0.04")
    finally:
        conn.close()


def test_skladki_spoleczne_ida_do_zeznania_a_nie_do_zaliczek(baza):
    # Pełne składki społeczne właściciela za 2026 r., 12 × 1 788,29 zł (poz. 98), wchodzą do zeznania,
    # a nie do miesięcznej zaliczki: za marzec to nadal 10 000 × 12 % = 1 200 zł.
    cfg, conn = baza
    _dodaj(cfg, conn, kwota="10000", punkt="2b", dowod="FV/1", data_uzyskania=date(2026, 3, 1))
    zasiej_zus_wlasciciela(conn, rok=2026)
    wynik = uslugi_ryczalt.pit28_roczny(conn, rok=2026)
    assert wynik.skladki_spoleczne_roku == Decimal("21459.48")
    assert uslugi_ryczalt.zaliczka_miesiaca(conn, miesiac="2026-03").zaliczka == Decimal("1200.00")


def test_pit28_bez_wplaty_skladki_odmawia_tym_samym_kodem_co_pit36l(baza):
    # Kartoteka każe płacić składkę za każdy miesiąc 2026 r., a za marzec nie ma wpłaty. PIT-36L liczy
    # odliczenie funkcją `odliczenie_zaplacone_w_roku` i tą funkcją odmawia (pit36l_roczny), więc PIT-28
    # musi odmawiać tym samym kodem i tym samym tekstem.
    cfg, conn = baza
    zasiej_zus_wlasciciela(conn, rok=2026, pominiete_miesiace=(3,))
    with pytest.raises(PodatkiError) as blad_pit28:
        uslugi_ryczalt.pit28_roczny(conn, rok=2026)
    with pytest.raises(PodatkiError) as blad_pit36l:
        skladki_spoleczne.odliczenie_zaplacone_w_roku(conn, rok=2026, miesiac_startowy="2026-01")
    assert blad_pit28.value.kod == skladki_spoleczne.KOD_SKLADKA_NIEOPLACONA
    assert "2026-03" in str(blad_pit28.value)
    assert str(blad_pit28.value) == str(blad_pit36l.value)


def test_pit28_bez_kartoteki_ubezpieczen_odmawia(baza):
    # Bez kartoteki program nie wie, czy za miesiące ryczałtu jest składka do zapłacenia, więc nie liczy zeznania.
    cfg, conn = baza
    with pytest.raises(PodatkiError):
        uslugi_ryczalt.pit28_roczny(conn, rok=2026)


def test_pit28_nie_kontroluje_skladki_za_miesiac_na_innej_formie(baza):
    # Ryczałt do 30.06.2026, potem liniowy. Składki za miesiące od lipca do grudnia są na liniowym, więc ich odliczenie
    # należy do PIT-36L i brak wpłat za te miesiące nie blokuje PIT-28. Za pierwsze sześć miesięcy wpłaty są
    # pełne: poz. 98 = 6 × 1 788,29 zł = 10 729,74 zł.
    cfg, conn = baza
    podatki_profil.zaplanuj_zmiane(
        conn,
        obowiazuje_od=date(2026, 7, 1),
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="0202",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1",
    )
    zasiej_zus_wlasciciela(conn, rok=2026, pominiete_miesiace=tuple(range(7, 13)))
    wynik = uslugi_ryczalt.pit28_roczny(conn, rok=2026)
    assert wynik.skladki_spoleczne_roku == Decimal("10729.74")


def test_miesiac_startu_dzialalnosci_liczy_sie_od_dnia_startu(tmp_path):
    # Profil ryczałtu od 15.03.2026 (start działalności). Na 1.03 profilu nie ma, więc marzec rozstrzyga się
    # dniem startu (profil.dzien_profilu_w_okresie), a styczeń i luty są przed startem i nie mają formy.
    cfg, conn = _zbuduj_baze(tmp_path, obowiazuje_od=date(2026, 3, 15))
    _dodaj(cfg, conn, kwota="10000", punkt="2b", data_uzyskania=date(2026, 3, 20))
    # 10 000 zł × 12 % = 1 200,00 zł, bez odliczenia składki (brak wpłat).
    assert uslugi_ryczalt.zaliczka_miesiaca(conn, miesiac="2026-03").zaliczka == Decimal("1200.00")
    assert uslugi_ryczalt.skladka_zdrowotna_miesiaca(conn, miesiac="2026-03").przychod_narastajaco == Decimal("10000")
    assert uslugi_ryczalt.rozliczenie_zdrowotnej_roku(conn, rok=2026, miesiace=10).przychod_roku == Decimal("10000")
    assert uslugi_ryczalt._miesiace_ryczaltu(conn, 2026) == [f"2026-{m:02d}" for m in range(3, 13)]


def _wiersze_dowodu(conn, dowod: str) -> int:
    return conn.execute("SELECT COUNT(*) FROM ryczalt_przychod WHERE numer_dowodu = ?", (dowod,)).fetchone()[0]


def test_ta_sama_faktura_drugi_raz_odmawia_bez_flagi(tmp_path):
    # Ręcznie: FV/12/2026 to jeden wiersz 1000 zł. Drugi wpis tej samej faktury (ten sam punkt i data uzyskania)
    # zdubluje przychód, więc bez świadomego potwierdzenia odmawia i w ewidencji zostaje jeden wiersz.
    cfg, conn = _zbuduj_baze(tmp_path)
    try:
        _dodaj(cfg, conn, kwota="1000", punkt="1", dowod="FV/12/2026")
        with pytest.raises(NieprawidloweDaneError) as blad:
            _dodaj(cfg, conn, kwota="1000", punkt="1", dowod="FV/12/2026")
        assert blad.value.kod == "ryczalt.przychod_powtorzony"
        assert _wiersze_dowodu(conn, "FV/12/2026") == 1
    finally:
        conn.close()


def test_ta_sama_faktura_z_inna_kwota_tez_odmawia(tmp_path):
    # Kwota jest poza kluczem: faktura przepisana z błędną kwotą dublowałaby przychód tak samo.
    cfg, conn = _zbuduj_baze(tmp_path)
    try:
        _dodaj(cfg, conn, kwota="1000", punkt="1", dowod="FV/12/2026")
        with pytest.raises(NieprawidloweDaneError) as blad:
            _dodaj(cfg, conn, kwota="1200", punkt="1", dowod="FV/12/2026")
        assert blad.value.kod == "ryczalt.przychod_powtorzony"
        assert _wiersze_dowodu(conn, "FV/12/2026") == 1
    finally:
        conn.close()


def test_ta_sama_faktura_z_flaga_zapisuje_drugi_wiersz(tmp_path):
    cfg, conn = _zbuduj_baze(tmp_path)
    try:
        _dodaj(cfg, conn, kwota="1000", punkt="1", dowod="FV/12/2026")
        uslugi_ryczalt.dodaj_przychod(
            cfg,
            conn,
            kontekst=kontekst_testowy(),
            data_uzyskania=date(2026, 3, 1),
            kwota=Decimal("1000"),
            punkt="1",
            numer_dowodu="FV/12/2026",
            data_wpisu=date(2026, 3, 1),
            dzisiaj=DZISIAJ,
            mimo_powtorzenia=True,
        )
        assert _wiersze_dowodu(conn, "FV/12/2026") == 2
    finally:
        conn.close()


def test_ta_sama_faktura_w_dwoch_punktach_to_dwa_wpisy(tmp_path):
    # Faktura z dwiema stawkami (punkt 1 i punkt 2b) to dwa wpisy, więc punkt jest częścią klucza.
    cfg, conn = _zbuduj_baze(tmp_path)
    try:
        _dodaj(cfg, conn, kwota="1000", punkt="1", dowod="FV/12/2026")
        _dodaj(cfg, conn, kwota="500", punkt="2b", dowod="FV/12/2026")
        assert _wiersze_dowodu(conn, "FV/12/2026") == 2
    finally:
        conn.close()


def _zawieszenie_ceidg(conn, od: date, do: date) -> None:
    conn.execute(
        "INSERT INTO okres_zawieszenia (od, do, podstawa, rejestr) VALUES (?, ?, ?, 'ceidg')",
        (od.isoformat(), do.isoformat(), "test"),
    )


def test_zawieszenie_calego_miesiaca_zeruje_skladke_zdrowotna(tmp_path):
    # Przychód 10 000 zł w marcu daje składkę za maj powyżej zera. Zawieszenie od 1 do 31 maja zeruje ją, bo za taki
    # miesiąc nie ma składki do zapłaty. Powód widać w oknie, w CLI i na stronie.
    cfg, conn = _zbuduj_baze(tmp_path)
    try:
        _dodaj(cfg, conn, kwota="10000", punkt="1", dowod="FV/1", data_uzyskania=date(2026, 3, 1))
        bez_zawieszenia = uslugi_ryczalt.skladka_zdrowotna_miesiaca(conn, miesiac="2026-05")
        assert bez_zawieszenia.skladka > 0
        _zawieszenie_ceidg(conn, date(2026, 5, 1), date(2026, 5, 31))
        wynik = uslugi_ryczalt.skladka_zdrowotna_miesiaca(conn, miesiac="2026-05")
    finally:
        conn.close()
    assert wynik.skladka == Decimal("0")
    assert wynik.powod == "działalność zawieszona cały miesiąc"


def test_zawieszenie_od_15_maja_zostawia_skladke_pelna(tmp_path):
    # Zawieszenie od 15 maja do 13 czerwca (30 dni, najmniej jak wymaga schemat `okres_zawieszenia`) nie obejmuje całego
    # maja, więc składka za maj jest taka sama jak bez niego.
    cfg, conn = _zbuduj_baze(tmp_path)
    try:
        _dodaj(cfg, conn, kwota="10000", punkt="1", dowod="FV/1", data_uzyskania=date(2026, 3, 1))
        bez_zawieszenia = uslugi_ryczalt.skladka_zdrowotna_miesiaca(conn, miesiac="2026-05")
        assert bez_zawieszenia.skladka > 0
        _zawieszenie_ceidg(conn, date(2026, 5, 15), date(2026, 6, 13))
        wynik = uslugi_ryczalt.skladka_zdrowotna_miesiaca(conn, miesiac="2026-05")
    finally:
        conn.close()
    assert wynik.skladka == bez_zawieszenia.skladka
    assert wynik.powod is None
