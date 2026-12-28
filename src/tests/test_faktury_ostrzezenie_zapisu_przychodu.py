"""Ostrzeżenie o zapisie przychodu po terminie z KPiR (§ 11 ust. 2 rozporządzenia o KPiR), które
liczy `uslugi.faktury` przy wystawieniu, a CLI, okno i strona pokazują z tego samego pola.

Termin za 11.2026 to 20.12.2026, niedziela, więc przesuwa się na poniedziałek 21.12.2026."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from types import SimpleNamespace

import httpx
import pytest

from eliczydlo.core import db, zegar
from eliczydlo.core.config import Konfiguracja
from eliczydlo.faktury.model import DaneFaktury, Podmiot, PozycjaFaktury
from eliczydlo.kpir import model as kpir_model
from eliczydlo.uslugi import faktury as uslugi_faktury
from eliczydlo.web import podsumowania_zadan
from tests.conftest import kontekst_testowy, oznacz_podmiot, wstaw_rachunek_wlasny_domyslny


def _dane(data: str):
    return SimpleNamespace(
        data_sprzedazy=date.fromisoformat(data),
        data_wystawienia=date.fromisoformat(data),
        usluga_okresowa=False,
    )


def _ustaw_dzien(monkeypatch, dzien: str) -> None:
    monkeypatch.setattr(zegar, "teraz", lambda: datetime.fromisoformat(dzien + "T12:00:00").replace(tzinfo=UTC))


def test_w_dniu_terminu_brak_ostrzezenia(monkeypatch):
    _ustaw_dzien(monkeypatch, "2026-12-21")
    assert uslugi_faktury._ostrzezenie_zapisu_przychodu(_dane("2026-11-05"), kpir_wpis_id=7) is None


def test_po_terminie_ostrzezenie_z_przesunietym_terminem(monkeypatch):
    _ustaw_dzien(monkeypatch, "2026-12-22")
    tekst = uslugi_faktury._ostrzezenie_zapisu_przychodu(_dane("2026-11-05"), kpir_wpis_id=7)
    assert tekst is not None
    assert "za 2026-11 zapisano po terminie: do 21.12.2026" in tekst


def test_bez_wpisu_kpir_nie_ma_czego_pilnowac(monkeypatch):
    _ustaw_dzien(monkeypatch, "2026-12-22")
    assert uslugi_faktury._ostrzezenie_zapisu_przychodu(_dane("2026-11-05"), kpir_wpis_id=None) is None


def test_web_wypisuje_ostrzezenie_z_wyniku_wystawienia():
    wynik = {
        "wystawienie": {"numer": "FV/1/2026", "status": "wysłana", "nr_ksef": None},
        "kpir_wpis_id": 7,
        "ostrzezenie_zapisu": "Przychód za 2026-11 zapisano po terminie: do 21.12.2026.",
    }
    linie = podsumowania_zadan._faktura_wystaw(wynik)
    assert "OSTRZEŻENIE (termin zapisu KPiR): Przychód za 2026-11 zapisano po terminie: do 21.12.2026." in linie


# Wystawienie przez usługę (tryb offline, bez KSeF): wiąże `_ostrzezenie_zapisu_przychodu` z wynikiem
# `wystaw_i_zaksieguj`, bo same testy funkcji pomocniczej nie pilnują, że pole trafia do wyniku.

_NABYWCA_NIP = "1111111111"


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    kpir_model.zapisz_remanent_poczatkowy(
        polaczenie, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    wstaw_rachunek_wlasny_domyslny(polaczenie)
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": "1122003017", "nazwa": "kowalski.example Jan Kowalski", "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {"biezace": "biezace", "eksport": "eksport"},
            "sekrety": {"zrodlo": "dpapi", "katalog": str(tmp_path / "sekrety-nieistniejace")},
            "ksef": {
                "srodowisko_domyslne": "test",
                "srodowiska": {"test": {"base_url": "https://mock-ksef.test/api/v2"}},
            },
            "podatki": {"nip_pracodawcow": []},
        },
    )


def _biala_lista(request: httpx.Request) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "result": {
                "requestId": "OSTRZEZENIE-BL-1",
                "requestDateTime": "2026-11-05T09:00:00",
                "subject": {
                    "name": "Gmina Testowa",
                    "statusVat": "Czynny",
                    "workingAddress": "ul. Urzędowa 5, 00-002 Testowo",
                    "accountNumbers": [],
                },
            }
        },
    )


def _faktura(numer: str, *, sprzedaz: date, wystawienie: date) -> DaneFaktury:
    return DaneFaktury(
        jst=False,
        gv=False,
        numer=numer,
        data_wystawienia=wystawienie,
        data_sprzedazy=sprzedaz,
        miejsce_wystawienia="Warszawa",
        sprzedawca=Podmiot(nip="1122003017", nazwa="kowalski.example Jan Kowalski", adres_l1="ul. Testowa 1", adres_l2="00-001 Warszawa"),
        nabywca=Podmiot(nip=_NABYWCA_NIP, nazwa="Gmina Testowa", adres_l1="ul. Urzędowa 5", adres_l2="00-002 Testowo"),
        tryb_vat="zwolniony_113",
        pozycje=(
            PozycjaFaktury(nazwa="Usługa po terminie", ilosc=Decimal("1"), jm="szt", cena_netto=Decimal("500.00"), stawka_vat="zw"),
        ),
    )


def _wystaw_offline(cfg, conn, *, sprzedaz: date, wystawienie: date):
    """Wystawienie 22.12.2026 (zegar podmieniony w teście) w trybie offline.
    Przychód PIT to wcześniejsza z dat sprzedaży i wystawienia (art. 14 ust. 1c PIT)."""
    with httpx.Client(transport=httpx.MockTransport(_biala_lista)) as klient_bl:
        return uslugi_faktury.wystaw_i_zaksieguj(
            cfg,
            conn,
            lambda numer: _faktura(numer, sprzedaz=sprzedaz, wystawienie=wystawienie),
            kontekst=kontekst_testowy(),
            rok=2026,
            nabywca_nip=_NABYWCA_NIP,
            tryb="offline",
            http=klient_bl,
        )


def test_wystawienie_po_terminie_niesie_ostrzezenie_w_wyniku(monkeypatch, cfg, conn):
    """Sprzedaż i wystawienie 5.11.2026, zapis 22.12.2026. Przychód w KPiR to 5.11, termin za listopad
    to 20.12.2026 (niedziela), przesunięty na poniedziałek 21.12.2026. Zapis 22.12 jest po terminie,
    więc wynik wystawienia niesie ostrzeżenie. Gdyby `uslugi.faktury` nie przypisał pola, wynik miałby None."""
    _ustaw_dzien(monkeypatch, "2026-12-22")

    wynik = _wystaw_offline(cfg, conn, sprzedaz=date(2026, 11, 5), wystawienie=date(2026, 11, 5))

    assert wynik.ostrzezenie_zapisu is not None
    assert "za 2026-11 zapisano po terminie: do 21.12.2026" in wynik.ostrzezenie_zapisu


def test_ostrzezenie_liczy_miesiac_sprzedazy_a_nie_wystawienia(monkeypatch, cfg, conn):
    """Sprzedaż 5.11.2026, wystawienie 2.12.2026. Przychód PIT to wcześniejsza data, czyli 5.11, więc
    ostrzeżenie mówi o listopadzie (termin 21.12.2026). Gdyby liczyła się data wystawienia, byłby to
    grudzień z terminem 20.01.2027, jeszcze nie minionym 22.12, i ostrzeżenia nie byłoby wcale."""
    _ustaw_dzien(monkeypatch, "2026-12-22")

    wynik = _wystaw_offline(cfg, conn, sprzedaz=date(2026, 11, 5), wystawienie=date(2026, 12, 2))

    assert wynik.ostrzezenie_zapisu is not None
    assert "za 2026-11 zapisano po terminie: do 21.12.2026" in wynik.ostrzezenie_zapisu


def test_web_online_wyslana_bez_numeru_ksef_nie_mowi_o_trybie_offline():
    """Online w statusie wyslana czeka na numer z sesji KSeF. Przed poprawką strona pisała „tryb offline”
    i zachęcała do ponownego wysłania faktury."""
    wynik = {
        "wystawienie": {"numer": "FV/2026/2", "status": "wyslana", "tryb_wystawienia": "online", "nr_ksef": None}
    }
    assert podsumowania_zadan._faktura_wystaw(wynik)[0] == (
        "Faktura FV/2026/2: status wyslana, numer KSeF: (brak — wysłana, numeru jeszcze brak, nie wysyłaj ponownie)."
    )


def test_web_offline_bez_numeru_ksef_zostaje_trybem_offline():
    wynik = {
        "wystawienie": {"numer": "FV/2026/3", "status": "offline", "tryb_wystawienia": "offline", "nr_ksef": None}
    }
    assert podsumowania_zadan._faktura_wystaw(wynik)[0] == (
        "Faktura FV/2026/3: status offline, numer KSeF: (brak — tryb offline)."
    )


def test_web_rozstrzygniecie_doszlej_bez_wpisu_kpir_mowi_co_dokonczyc():
    wynik = {
        "rozstrzygniecie": {"wynik": "doszla", "numer": "FV/2026/4", "nr_ksef": "KSEF-4", "powod": "w sesji"},
        "kpir": {"brak_wpisu_kpir": True},
    }
    assert podsumowania_zadan.podsumuj("ksef_rozstrzygnij_probe", {"wynik": wynik}) == [
        "Faktura FV/2026/4 JEST w KSeF — numer KSEF-4. w sesji",
        "Próba zamknięta, faktura oznaczona jako przyjęta.",
        podsumowania_zadan._DOKONCZ_KSIEGOWANIE,
    ]


def test_web_rozstrzygniecie_doszlej_z_wpisem_kpir_bez_uwagi():
    wynik = {
        "rozstrzygniecie": {"wynik": "doszla", "numer": "FV/2026/4", "nr_ksef": "KSEF-4", "powod": "w sesji"},
        "kpir": {"brak_wpisu_kpir": False, "kpir_wpis_id": 9},
    }
    assert podsumowania_zadan.podsumuj("ksef_rozstrzygnij_probe", {"wynik": wynik}) == [
        "Faktura FV/2026/4 JEST w KSeF — numer KSEF-4. w sesji",
        "Próba zamknięta, faktura oznaczona jako przyjęta.",
    ]


def test_web_dosylka_pokazuje_brak_wpisu_kpir_i_nieudane_domkniecie():
    wynik = [
        {
            "dosylka": {"faktura_id": 1, "numer": "FV/2026/5", "status": "przyjeta", "nr_ksef": "KSEF-5"},
            "brak_wpisu_kpir": True,
            "blad_domkniecia": None,
        },
        {
            "dosylka": {"faktura_id": 2, "numer": "FV/2026/6", "status": "przyjeta", "nr_ksef": "KSEF-6"},
            "brak_wpisu_kpir": False,
            "blad_domkniecia": "ksef.zapis: zapis kolumny 3",
        },
    ]
    assert podsumowania_zadan.podsumuj("ksef_dosylka", {"wynik": wynik}) == [
        "Faktura FV/2026/5: status przyjeta, numer KSeF: KSEF-5.",
        podsumowania_zadan._DOKONCZ_KSIEGOWANIE,
        "Faktura FV/2026/6: status przyjeta, numer KSeF: KSEF-6.",
        "NIE DOMKNIĘTO księgowania faktury FV/2026/6: ksef.zapis: zapis kolumny 3. "
        "Ponowi się przy następnym biegu dosyłki.",
    ]


def test_web_rozstrzygniecie_doszlej_bez_dekretu_spolki_mowi_co_dokonczyc():
    # Spółka nie prowadzi KPiR, więc ostrzeżenie idzie z `brak_dekretu` (jak w CLI `_wypisz_kolumne3`).
    wynik = {
        "rozstrzygniecie": {"wynik": "doszla", "numer": "FV/2026/4", "nr_ksef": "KSEF-4", "powod": "w sesji"},
        "kpir": {"brak_wpisu_kpir": False, "brak_dekretu": True},
    }
    assert podsumowania_zadan.podsumuj("ksef_rozstrzygnij_probe", {"wynik": wynik}) == [
        "Faktura FV/2026/4 JEST w KSeF — numer KSEF-4. w sesji",
        "Próba zamknięta, faktura oznaczona jako przyjęta.",
        podsumowania_zadan._DOKONCZ_KSIEGOWANIE,
    ]


def test_web_rozstrzygniecie_doszlej_z_bledem_kolumny3_mowi_ponow_dosylke():
    """Błąd zapisu kolumny 3 przy rozstrzygnięciu idzie na stronę jak w CLI, nie znika po cichu. Ręcznie: `blad`
    niepusty, więc jedna linia o kolumnie 3 NIE uzupełnionej, a nie uwaga o braku wpisu."""
    wynik = {
        "rozstrzygniecie": {"wynik": "doszla", "numer": "FV/2026/4", "nr_ksef": "KSEF-4", "powod": "w sesji"},
        "kpir": {"brak_wpisu_kpir": False, "brak_dekretu": False, "blad": "ksef.zapis: zapis kolumny 3"},
    }
    assert podsumowania_zadan.podsumuj("ksef_rozstrzygnij_probe", {"wynik": wynik}) == [
        "Faktura FV/2026/4 JEST w KSeF — numer KSEF-4. w sesji",
        "Próba zamknięta, faktura oznaczona jako przyjęta.",
        "NIE DOMKNIĘTO księgowania faktury FV/2026/4: kolumna 3 KPiR NIE uzupełniona: ksef.zapis: zapis kolumny 3. "
        "Ponowi się przy następnym biegu dosyłki.",
    ]


def test_web_rozstrzygniecie_doszlej_z_bledem_eksportu_mowi_co_dokonczyc():
    wynik = {
        "rozstrzygniecie": {"wynik": "doszla", "numer": "FV/2026/4", "nr_ksef": "KSEF-4", "powod": "w sesji"},
        "kpir": {
            "brak_wpisu_kpir": False,
            "brak_dekretu": False,
            "blad_eksportu": "kolumna 3 KPiR zapisana, eksport KPiR NIE wykonany.",
        },
    }
    assert podsumowania_zadan.podsumuj("ksef_rozstrzygnij_probe", {"wynik": wynik}) == [
        "Faktura FV/2026/4 JEST w KSeF — numer KSEF-4. w sesji",
        "Próba zamknięta, faktura oznaczona jako przyjęta.",
        "NIE DOMKNIĘTO eksportu KPiR faktury FV/2026/4: kolumna 3 KPiR zapisana, eksport KPiR NIE wykonany.",
    ]


def test_web_dosylka_spolki_bez_dekretu_mowi_co_dokonczyc():
    wynik = [
        {
            "dosylka": {"faktura_id": 3, "numer": "FV/2026/7", "status": "przyjeta", "nr_ksef": "KSEF-7"},
            "brak_wpisu_kpir": False,
            "brak_dekretu": True,
            "blad_domkniecia": None,
        },
    ]
    assert podsumowania_zadan.podsumuj("ksef_dosylka", {"wynik": wynik}) == [
        "Faktura FV/2026/7: status przyjeta, numer KSeF: KSEF-7.",
        podsumowania_zadan._DOKONCZ_KSIEGOWANIE,
    ]


def test_web_dosylka_nazywa_eksport_i_pdf_osobno_bez_obietnicy_ponowienia():
    """E088. Eksport KPiR po zapisanej kolumnie 3 i odmowa PDF-u to inne stany. Dosyłka nie ponowi ani jednego z nich,
    więc strona nie może obiecywać ponowienia dosyłki, a PDF ma być nazwany jako PDF."""
    wynik = [
        {
            "dosylka": {"faktura_id": 5, "numer": "FV/2026/5", "status": "przyjeta", "nr_ksef": "KSEF-5"},
            "brak_wpisu_kpir": False,
            "brak_dekretu": False,
            "blad_domkniecia": None,
            "blad_eksportu": "kolumna 3 KPiR zapisana, eksport KPiR NIE wykonany.",
            "wizualizacja": {"zapisano": False, "powod_odmowy": "Faktura FV/2026/5 JEST w KSeF, ale PDF nie powstal"},
        },
    ]
    linie = podsumowania_zadan.podsumuj("ksef_dosylka", {"wynik": wynik})
    assert any("NIE DOMKNIĘTO eksportu KPiR faktury FV/2026/5" in linia for linia in linie)
    assert not any("Ponowi się przy następnym biegu" in linia for linia in linie)
    assert any("PDF faktury FV/2026/5 NIE ZOSTAŁ ODŚWIEŻONY" in linia for linia in linie)
