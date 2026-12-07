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
from eliczydlo.podatki import rejestr_regul as rr
from eliczydlo.uslugi import ryczalt as uslugi_ryczalt
from tests.conftest import kontekst_testowy, oznacz_podmiot

_NS = {"jpk": "http://jpk.mf.gov.pl/wzor/2024/10/30/10301/"}
_WYTWORZONO = datetime(2027, 1, 10, 9, 0, 0, tzinfo=UTC)


def _cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "cron"},
            "firma": {"nazwa": "Testowa Firma", "nip": "1122003017"},
            "podatnik": {
                "imie": "Jan",
                "nazwisko": "Testowy",
                "data_urodzenia": date(1990, 1, 1),
                "email": "eliczydlo@example.test",
            },
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {"eksport": "eksport", "baza_danych": "dane/test.db", "biezace": "biezace"},
            "ksef": {"srodowisko_domyslne": "test"},
            "podatki": {},
            "jpk": {"kod_urzedu_skarbowego": "0202"},
        },
    )


@pytest.fixture
def baza(tmp_path):
    cfg = _cfg(tmp_path)
    conn = db.polacz(tmp_path / "test.db")
    db.migruj(conn)
    oznacz_podmiot(conn)
    yield cfg, conn
    conn.close()


def _dodaj(conn, *, kwota: str = "1000", punkt: str = "1", dowod: str = "FV/1", data_uzyskania=date(2026, 3, 1)):
    return uslugi_ryczalt.dodaj_przychod(
        conn,
        kontekst=kontekst_testowy(),
        data_uzyskania=data_uzyskania,
        kwota=Decimal(kwota),
        punkt=punkt,
        numer_dowodu=dowod,
        data_wpisu=date(2026, 3, 2),
    )


def _zapisz(cfg, conn, *, od: date = date(2026, 1, 1), do: date = date(2026, 12, 31)):
    return uslugi_ryczalt.zapisz_jpk_ewp(
        cfg,
        conn,
        kontekst=kontekst_testowy(),
        od=od,
        do=do,
        data_wytworzenia=_WYTWORZONO,
    )


def _liczba(conn, sql: str) -> int:
    return int(conn.execute(sql).fetchone()[0])


def test_wpis_zapisuje_stawke_z_dnia_uzyskania_i_dziennik(baza):
    _cfg_, conn = baza
    wpis = _dodaj(conn, kwota="1000.5", punkt=" 1 ", dowod=" FV/1 ")
    assert wpis.stawka_procent == "17"
    assert wpis.kwota == Decimal("1000.50")
    assert wpis.numer_dowodu == "FV/1"
    wiersz = conn.execute("SELECT punkt, stawka_procent, kwota, numer_dowodu FROM ryczalt_przychod").fetchone()
    assert tuple(wiersz) == ("1", "17", "1000.50", "FV/1")
    assert _liczba(conn, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'ryczalt_przychod_dodaj'") == 1


@pytest.mark.parametrize("punkt", ["4", "8", "1b", "9"])
def test_odmowa_punktu_nie_zostawia_wiersza(baza, punkt):
    _cfg_, conn = baza
    with pytest.raises(PodatkiError):
        _dodaj(conn, punkt=punkt)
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
    _cfg_, conn = baza
    with pytest.raises(NieprawidloweDaneError) as blad:
        _dodaj(conn, kwota=kwota)
    assert blad.value.kod == kod
    assert _liczba(conn, "SELECT count(*) FROM ryczalt_przychod") == 0


def test_suma_okresu_powyzej_18_cyfr_odmawia_bez_pliku(baza, tmp_path):
    cfg, conn = baza
    _dodaj(conn, kwota="9999999999999999.99", dowod="FV/1", data_uzyskania=date(2026, 3, 1))
    _dodaj(conn, kwota="9999999999999999.99", dowod="FV/2", data_uzyskania=date(2026, 3, 2))
    with pytest.raises(NieprawidloweDaneError) as blad:
        _zapisz(cfg, conn)
    assert blad.value.kod == "ryczalt.suma_za_duza"
    assert not list((tmp_path / "biezace").rglob("JPK_EWP_*"))


def test_pusty_numer_dowodu_odmawia(baza):
    _cfg_, conn = baza
    with pytest.raises(NieprawidloweDaneError) as blad:
        _dodaj(conn, dowod="   ")
    assert blad.value.kod == "ryczalt.numer_dowodu_pusty"


def test_stawka_z_dnia_uzyskania_a_nie_z_dnia_wpisu(baza, monkeypatch):
    """Granica 31.12.2026/1.01.2027. Wartości obu reguł podmieniono na inne tylko
    w tym teście, żeby było widać, która działa. Przychód z 31.12 bierze stawkę
    starej reguły, nawet wpisany dopiero 2.01.2027."""
    _cfg_, conn = baza
    przed = rr.obowiazujaca(rr.RYCZALT_STAWKA_PKT_1, date(2026, 12, 31))
    po = rr.obowiazujaca(rr.RYCZALT_STAWKA_PKT_1, date(2027, 1, 1))
    inne = tuple(r for r in rr.REGULY if r.klucz != rr.RYCZALT_STAWKA_PKT_1)
    monkeypatch.setattr(
        rr,
        "REGULY",
        inne + (replace(przed, wartosc=Decimal("0.17")), replace(po, wartosc=Decimal("0.18"))),
    )
    z_granicy = uslugi_ryczalt.dodaj_przychod(
        conn,
        kontekst=kontekst_testowy(),
        data_uzyskania=date(2026, 12, 31),
        kwota=Decimal("100"),
        punkt="1",
        numer_dowodu="FV/G1",
        data_wpisu=date(2027, 1, 2),
    )
    od_granicy = uslugi_ryczalt.dodaj_przychod(
        conn,
        kontekst=kontekst_testowy(),
        data_uzyskania=date(2027, 1, 1),
        kwota=Decimal("100"),
        punkt="1",
        numer_dowodu="FV/G2",
        data_wpisu=date(2027, 1, 2),
    )
    assert z_granicy.stawka_procent == "17"
    assert od_granicy.stawka_procent == "18"


def test_ewidencja_roku_od_najstarszego_i_suma(baza):
    _cfg_, conn = baza
    _dodaj(conn, kwota="200", dowod="FV/2", data_uzyskania=date(2026, 5, 1))
    _dodaj(conn, kwota="100", dowod="FV/1", data_uzyskania=date(2026, 3, 1))
    _dodaj(conn, kwota="50", dowod="FV/3", data_uzyskania=date(2025, 12, 31))
    ewidencja = uslugi_ryczalt.ewidencja(conn, 2026)
    assert [w.numer_dowodu for w in ewidencja.wiersze] == ["FV/1", "FV/2"]
    assert ewidencja.suma == Decimal("300")


def test_jpk_ewp_zapisuje_plik_zgodny_z_dziennikiem(baza):
    cfg, conn = baza
    _dodaj(conn, kwota="1000", punkt="1", dowod="FV/1", data_uzyskania=date(2026, 3, 1))
    _dodaj(conn, kwota="250.50", punkt="2", dowod="FV/2", data_uzyskania=date(2026, 3, 4))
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
    _dodaj(conn, kwota="100", dowod="FV/1", data_uzyskania=date(2026, 3, 1))
    pierwszy = _zapisz(cfg, conn)
    _dodaj(conn, kwota="200", dowod="FV/2", data_uzyskania=date(2026, 3, 4))
    drugi = _zapisz(cfg, conn)
    assert drugi.sciezka == pierwszy.sciezka
    assert (pierwszy.liczba_wierszy, drugi.liczba_wierszy) == (1, 2)
    assert drugi.sha256 != pierwszy.sha256
    assert hashlib.sha256(drugi.sciezka.read_bytes()).hexdigest() == drugi.sha256
    assert len(list(cfg.sciezka("biezace").rglob("JPK_EWP_*"))) == 1
    assert _liczba(conn, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'ryczalt_jpk_ewp_zapisz'") == 2


def test_jpk_ewp_okres_bez_wpisow_odmawia_bez_pliku(baza, tmp_path):
    cfg, conn = baza
    _dodaj(conn, data_uzyskania=date(2026, 3, 1))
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
    assert etykiety["4"] == "pkt 4 (program tego punktu nie przyjmuje)"
