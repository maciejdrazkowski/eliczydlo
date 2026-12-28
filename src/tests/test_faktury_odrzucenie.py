"""Odrzucenie faktury przez KSeF i faktura zastępcza.

Program znał dotąd dwa końce wysyłki: przyjęto (jest numer KSeF) albo
nie wiadomo (próba otwarta). Trzeci koniec — KSeF powiedział WPROST
„nie" — kończył się statusem `wyslana`, nie do odróżnienia od faktury,
która czeka. Faktura odrzucona NIE ISTNIEJE w KSeF, więc zaksięgowanie
jej to przychód z dokumentu, którego nie ma.

Testy trzymają się rozdziału, który jest tu najważniejszy: twarde „nie"
wolno zapisać, a każdą wątpliwość trzeba zostawić otwartą. Błędne „nie
doszło" kończy się ponowną wysyłką faktury, która w KSeF już jest —
czyli duplikatem w rejestrze krajowym."""

from __future__ import annotations

import sqlite3
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from eliczydlo.bledy import FakturyError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.faktury import wystaw as faktury_wystaw
from eliczydlo.faktury.widok import szkic_do_wznowienia
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import zamkniecie as kpir_zamkniecie
from eliczydlo.ksef import dosylka as ksef_dosylka
from eliczydlo.faktury.model import DaneFaktury, Podmiot, PozycjaFaktury
from eliczydlo.ksef import wyslij as ksef_wyslij
from eliczydlo.ksef.auth import SesjaKSeF, TokenSesyjny
from eliczydlo.uslugi import faktury as uslugi_faktury
from tests.atrapy_ksef import atrapa_wysylki
from tests.conftest import kontekst_testowy, oznacz_podmiot, wstaw_rachunek_wlasny_domyslny

REPO_ROOT = Path(__file__).resolve().parents[2]

_NIP_NABYWCY = "1111111111"

@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie, "1122003017")
    wstaw_rachunek_wlasny_domyslny(polaczenie)
    yield polaczenie
    polaczenie.close()

@pytest.fixture
def cfg(tmp_path: Path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": "1122003017", "nazwa": "kowalski.example Jan Kowalski", "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {
                "biezace": "biezace",
                "eksport": "eksport",
                # BEZ "xsd": Konfiguracja.sciezka("xsd") ma domyślną wartość (spakowany katalog schem), a ten test jej nie nadpisuje.
            },
            "sekrety": {"zrodlo": "dpapi", "katalog": str(tmp_path / "sekrety-nieistniejace")},
            "ksef": {
                "srodowisko_domyslne": "test",
                "srodowiska": {"test": {"base_url": "https://mock-ksef.test/api/v2"}},
            },
            "podatki": {"nip_pracodawcow": []},
        },
    )

def _zbuduj_dane(numer: str) -> DaneFaktury:
    return DaneFaktury(
        jst=False, gv=False,
        numer=numer,
        data_wystawienia=date(2026, 8, 25),
        data_sprzedazy=date(2026, 8, 25),
        miejsce_wystawienia="Warszawa",
        sprzedawca=Podmiot(
            nip="1122003017",
            nazwa="kowalski.example Jan Kowalski",
            adres_l1="ul. Testowa 1",
            adres_l2="00-001 Warszawa",
        ),
        nabywca=Podmiot(
            nip=_NIP_NABYWCY,
            nazwa="Gmina Testowa",
            adres_l1="ul. Urzędowa 2",
            adres_l2="00-002 Warszawa",
        ),
        tryb_vat="vat",
        pozycje=[
            PozycjaFaktury(
                nazwa="Usługa testowa",
                ilosc=Decimal("1"),
                jm="usł.",
                cena_netto=Decimal("100.00"),
                stawka_vat="23",
            )
        ],
    )

class _WynikOdrzucony:
    session_ref = "SESJA-1"
    nr_ksef = None
    upo_ref = None
    upo_xml = None
    status_kod = 415
    status_opis = "Niepoprawna struktura dokumentu"
    przyjeta = False
    odrzucona = True
    powod_odrzucenia = "KSeF 415 — Niepoprawna struktura dokumentu — pole P_15"

class _WynikPrzyjety:
    session_ref = "SESJA-2"
    nr_ksef = "KSEF-PO-POPRAWCE-1"
    upo_ref = None
    upo_xml = None
    status_kod = 200
    status_opis = "ok"
    przyjeta = True
    odrzucona = False
    powod_odrzucenia = None

def _sesja_ksef_prawdziwa() -> SesjaKSeF:
    """: `uwierzytelnij` deklaruje `-> SesjaKSeF`, a `wystaw` czyta
    `sesja.ostrzezenia_bezpieczenstwa` na ścieżce sukcesu — goły
    string tutaj przechodził dziś TYLKO dlatego, że nic w tym module nie
    sprawdza typu `sesja` przed użyciem atrybutu; `monkeypatch.setattr` jest
    niewidoczny dla mypy, więc kłamstwo o typie wybucha dopiero na realnym
    biegu, na dodatek dopiero przy KOLEJNYM polu, które ktoś doda do
    `SesjaKSeF`. Zwracamy prawdziwą instancję zamiast łatać miejsce użycia."""
    przyszlosc = datetime.now(timezone.utc) + timedelta(hours=1)
    return SesjaKSeF(
        access_token=TokenSesyjny(token="TEST-ACCESS", wazny_do=przyszlosc),
        refresh_token=TokenSesyjny(token="TEST-REFRESH", wazny_do=przyszlosc),
    )

def _podmien_wysylke(monkeypatch, wyniki: list) -> None:
    kolejka = list(wyniki)

    def wyslij(base, sesja, xml, client=None, conn=None):
        return kolejka.pop(0)

    monkeypatch.setattr(
        faktury_wystaw.ksef_auth, "uwierzytelnij", lambda *a, **k: _sesja_ksef_prawdziwa()
    )
    monkeypatch.setattr(faktury_wystaw.ksef_wyslij, "wyslij_fakture", atrapa_wysylki(wyslij))
    monkeypatch.setattr(
        faktury_wystaw.bialalista,
        "sprawdz",
        lambda *a, **k: type("W", (), {"ostrzezenia": [], "znaleziony": True, "status_vat": "Czynny", "blad": None})(),
    )

def test_odrzucenie_zapisuje_status_i_nie_ksieguje(conn, cfg, monkeypatch):
    """Wyjątek, a nie zwykły wynik — bo inaczej każdy wołający musiałby
    PAMIĘTAĆ o sprawdzeniu statusu przed księgowaniem."""
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"))
    przed = conn.execute("SELECT count(*) FROM kpir_wpis").fetchone()[0]
    _podmien_wysylke(monkeypatch, [_WynikOdrzucony()])

    with pytest.raises(faktury_wystaw.FakturaOdrzuconaError) as blad:
        uslugi_faktury.wystaw_i_zaksieguj(
            cfg, conn, _zbuduj_dane,
            kontekst=kontekst_testowy("wystawienie", nip="1122003017"),
            rok=2026, nabywca_nip=_NIP_NABYWCY, tryb="online", srodowisko="test",
        )

    assert blad.value.numer == "FV/2026/1"
    assert "P_15" in str(blad.value), "powód odmowy ma iść do człowieka dosłownie"

    conn.row_factory = sqlite3.Row
    faktura = conn.execute("SELECT * FROM faktura_sprzedazy WHERE numer = 'FV/2026/1'").fetchone()
    assert faktura["status"] == "odrzucona"
    assert "P_15" in faktura["powod_odrzucenia"]

    assert conn.execute("SELECT count(*) FROM kpir_wpis").fetchone()[0] == przed, (
        "faktura odrzucona nie istnieje w KSeF — jej zaksięgowanie byłoby "
        "przychodem z dokumentu, którego nie ma"
    )
    assert conn.execute("SELECT count(*) FROM rejestr_vat_sprzedaz").fetchone()[0] == 0

def test_odrzucenie_zamyka_probe_i_nie_blokuje_numeracji(conn, cfg, monkeypatch):
    """Otwarta próba blokuje KAŻDE następne wystawienie (`odmow_gdy_otwarta`).
    Gdyby odmowa zostawiała ją otwartą, jedna odrzucona faktura zatrzymałaby
    całą sprzedaż do czasu ręcznej interwencji w bazie."""
    _podmien_wysylke(monkeypatch, [_WynikOdrzucony(), _WynikPrzyjety()])

    with pytest.raises(faktury_wystaw.FakturaOdrzuconaError):
        faktury_wystaw.wystaw(
            cfg, conn, _zbuduj_dane, rok=2026, nabywca_nip=_NIP_NABYWCY,
            tryb="online", srodowisko="test",
        )

    conn.row_factory = sqlite3.Row
    proba = conn.execute("SELECT * FROM proba_wysylki_ksef").fetchone()
    assert proba["zakonczono_ts"] is not None
    assert proba["wynik"] == "odrzucona"

    odrzucona_id = conn.execute(
        "SELECT id FROM faktura_sprzedazy WHERE numer = 'FV/2026/1'"
    ).fetchone()[0]
    nastepna = faktury_wystaw.wystaw(
        cfg, conn, _zbuduj_dane, rok=2026, nabywca_nip=_NIP_NABYWCY,
        tryb="online", srodowisko="test", zastepuje_fakture_id=odrzucona_id,
    )
    assert nastepna.numer == "FV/2026/2", "numer odrzuconej nie wraca do puli"
    assert nastepna.nr_ksef == "KSEF-PO-POPRAWCE-1"

def test_zastepcza_wskazuje_odrzucona_i_wchodzi_w_lancuch_wersji(conn, cfg, monkeypatch):
    _podmien_wysylke(monkeypatch, [_WynikOdrzucony(), _WynikPrzyjety()])

    with pytest.raises(faktury_wystaw.FakturaOdrzuconaError):
        faktury_wystaw.wystaw(
            cfg, conn, _zbuduj_dane, rok=2026, nabywca_nip=_NIP_NABYWCY,
            tryb="online", srodowisko="test",
        )
    odrzucona_id = conn.execute(
        "SELECT id FROM faktura_sprzedazy WHERE numer = 'FV/2026/1'"
    ).fetchone()[0]

    zastepcza = faktury_wystaw.wystaw(
        cfg, conn, _zbuduj_dane, rok=2026, nabywca_nip=_NIP_NABYWCY,
        tryb="online", srodowisko="test", zastepuje_fakture_id=odrzucona_id,
    )

    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT zastepuje_fakture_id FROM faktura_sprzedazy WHERE id = ?",
        (zastepcza.faktura_id,),
    ).fetchone()
    assert wiersz["zastepuje_fakture_id"] == odrzucona_id

    # W rejestrze dokumentów to kolejna WERSJA, nie osobny byt — inaczej
    # leżą tam obok siebie dwa dokumenty na jedną sprzedaż i nic nie mówi,
    # że jeden unieważnia drugi.
    dokumenty = conn.execute(
        "SELECT id, encja_id, wersja, poprzednia_wersja_id FROM dokument "
        "WHERE encja_typ = 'faktura_sprzedazy' ORDER BY id"
    ).fetchall()
    assert [d["wersja"] for d in dokumenty] == [1, 2]
    assert dokumenty[0]["encja_id"] == odrzucona_id
    assert dokumenty[1]["poprzednia_wersja_id"] == dokumenty[0]["id"]

def test_nie_wolno_zastapic_faktury_przyjetej(conn, cfg, monkeypatch):
    """Bez tego warunku dałoby się „zastąpić" fakturę, która w KSeF jest —
    czyli wystawić drugą fakturę na tę samą sprzedaż."""
    _podmien_wysylke(monkeypatch, [_WynikPrzyjety()])
    przyjeta = faktury_wystaw.wystaw(
        cfg, conn, _zbuduj_dane, rok=2026, nabywca_nip=_NIP_NABYWCY,
        tryb="online", srodowisko="test",
    )

    with pytest.raises(faktury_wystaw.FakturyError, match="nie 'odrzucona'"):
        faktury_wystaw.wystaw(
            cfg, conn, _zbuduj_dane, rok=2026, nabywca_nip=_NIP_NABYWCY,
            tryb="online", srodowisko="test", zastepuje_fakture_id=przyjeta.faktura_id,
        )

def test_jedna_odrzucona_ma_najwyzej_jedna_zastepcza(conn, cfg, monkeypatch):
    """Dwie faktury zastępcze to dwa przychody z jednej sprzedaży."""
    _podmien_wysylke(monkeypatch, [_WynikOdrzucony(), _WynikPrzyjety(), _WynikPrzyjety()])

    with pytest.raises(faktury_wystaw.FakturaOdrzuconaError):
        faktury_wystaw.wystaw(
            cfg, conn, _zbuduj_dane, rok=2026, nabywca_nip=_NIP_NABYWCY,
            tryb="online", srodowisko="test",
        )
    odrzucona_id = conn.execute(
        "SELECT id FROM faktura_sprzedazy WHERE numer = 'FV/2026/1'"
    ).fetchone()[0]

    faktury_wystaw.wystaw(
        cfg, conn, _zbuduj_dane, rok=2026, nabywca_nip=_NIP_NABYWCY,
        tryb="online", srodowisko="test", zastepuje_fakture_id=odrzucona_id,
    )

    with pytest.raises(faktury_wystaw.FakturyError, match="ma już fakturę zastępczą"):
        faktury_wystaw.wystaw(
            cfg, conn, _zbuduj_dane, rok=2026, nabywca_nip=_NIP_NABYWCY,
            tryb="online", srodowisko="test", zastepuje_fakture_id=odrzucona_id,
        )

def test_lista_odrzuconych_pokazuje_stan_zalatwienia(conn, cfg, monkeypatch):
    _podmien_wysylke(monkeypatch, [_WynikOdrzucony(), _WynikPrzyjety()])

    with pytest.raises(faktury_wystaw.FakturaOdrzuconaError):
        faktury_wystaw.wystaw(
            cfg, conn, _zbuduj_dane, rok=2026, nabywca_nip=_NIP_NABYWCY,
            tryb="online", srodowisko="test",
        )

    lista = uslugi_faktury.odrzucone(conn)
    assert [f.numer for f in lista] == ["FV/2026/1"]
    assert lista[0].do_zalatwienia is True
    assert "P_15" in (lista[0].powod or "")

    faktury_wystaw.wystaw(
        cfg, conn, _zbuduj_dane, rok=2026, nabywca_nip=_NIP_NABYWCY,
        tryb="online", srodowisko="test",
        zastepuje_fakture_id=lista[0].faktura_id,
    )

    po = uslugi_faktury.odrzucone(conn)
    assert po[0].zastapiona_przez == "FV/2026/2"
    assert po[0].do_zalatwienia is False, (
        "odrzucona faktura z wystawioną zastępczą jest domknięta — ale "
        "nie znika z listy, bo dziura w numeracji zostaje na zawsze"
    )

def _sesja_stub():
    class S:
        naglowek_autoryzacji = {"Authorization": "Bearer X"}

    return S()

def test_wyslij_uznaje_odrzucenie_tylko_gdy_ksef_mowi_o_TEJ_fakturze():
    """Sesja zakończona niepowodzeniem znaczy dwie różne rzeczy. Gdy KSeF
    podaje odmowny status TEJ faktury — mamy twarde „nie". Gdy nie mówi o
    niej nic, jest „nie wiadomo" i wynikiem musi być wyjątek."""
    def handler_z_odmowa(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"invoices": [{"status": {"code": 415, "description": "Zła struktura", "details": ["pole P_15"]}}]},
        )

    with httpx.Client(transport=httpx.MockTransport(handler_z_odmowa)) as client:
        powod = ksef_wyslij._powod_odrzucenia_faktury(
            client, "https://ksef.test", _sesja_stub(), "SESJA-1"
        )
    assert powod is not None
    assert "415" in powod and "P_15" in powod

    def handler_bez_faktur(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"invoices": []})

    with httpx.Client(transport=httpx.MockTransport(handler_bez_faktur)) as client:
        assert (
            ksef_wyslij._powod_odrzucenia_faktury(
                client, "https://ksef.test", _sesja_stub(), "SESJA-1"
            )
            is None
        ), "brak informacji o fakturze znaczy NIE WIADOMO, a nie ODRZUCONA"

@pytest.mark.parametrize("kod", [410, 415, 430, 450])
def test_faktura_z_numerem_ksef_nie_jest_odrzucona_mimo_kodu_odmowy(kod):
    """Sesja mogła paść po przyjęciu faktury, a KSeF mógł odpowiedzieć kodem odmowy.
    Faktura z numerem KSeF jest w KSeF, więc uznanie jej za odrzuconą prowadziłoby do
    zastępczej, czyli drugiej faktury za tę samą sprzedaż. Każdy kod ze zbioru odmów
    idzie tu razem z numerem: bez strażnika na `ksefNumber` zwrot byłby
    `KSeF <kod>`, a test padłby."""
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"invoices": [{"ksefNumber": "KSEF-1", "status": {"code": kod, "description": "Odmowa"}}]},
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        assert (
            ksef_wyslij._powod_odrzucenia_faktury(
                client, "https://ksef.test", _sesja_stub(), "SESJA-1"
            )
            is None
        )

@pytest.mark.parametrize("kod", [410, 415, 430, 450])
def test_kod_merytoryczny_faktury_to_odmowa(kod):
    """KSeF odmawia wprost: faktury nie ma w rejestrze, wolno ją uznać za odrzuconą."""
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, json={"invoices": [{"status": {"code": kod, "description": "Odmowa"}}]}
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        powod = ksef_wyslij._powod_odrzucenia_faktury(
            client, "https://ksef.test", _sesja_stub(), "SESJA-1"
        )
    assert powod is not None and f"KSeF {kod}" in powod

@pytest.mark.parametrize("kod", [405, 435, 440, 500, 550])
def test_kod_bez_odmowy_faktury_zostawia_probe_otwarta(kod):
    """440 to duplikat, który mógł wejść wcześniej (`originalKsefNumber`), 500 i 550 to
    błąd po stronie KSeF, 405 i 435 to przerwanie albo błąd szyfrowania. Żaden nie mówi
    „nie", więc wynik to „nie wiadomo" (None), a nie odrzucenie."""
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, json={"invoices": [{"status": {"code": kod, "description": "Brak odmowy"}}]}
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        assert (
            ksef_wyslij._powod_odrzucenia_faktury(
                client, "https://ksef.test", _sesja_stub(), "SESJA-1"
            )
            is None
        )

def _offline_odrzucona_w_dosylce(conn, cfg, monkeypatch) -> int:
    """Faktura offline ujęta w KPiR i rejestrze VAT, potem odrzucona przez dosyłkę."""
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"))
    _podmien_wysylke(monkeypatch, [])
    offline = uslugi_faktury.wystaw_i_zaksieguj(
        cfg, conn, _zbuduj_dane,
        kontekst=kontekst_testowy("wystawienie", nip="1122003017"),
        rok=2026, nabywca_nip=_NIP_NABYWCY, tryb="offline", srodowisko="test",
    )
    _podmien_wysylke(monkeypatch, [_WynikOdrzucony()])
    wyniki = ksef_dosylka.dosylka(cfg, conn, srodowisko="test")
    assert [w.status for w in wyniki] == ["odrzucona"]
    return offline.wystawienie.faktura_id

def test_zastepcza_zdejmuje_ujecie_odrzuconej_offline(conn, cfg, monkeypatch):
    """Faktura offline jest w KPiR i rejestrze VAT od wystawienia. Dosyłka ją odrzuca,
    więc w KSeF jej nie ma, a zastępcza ma księgować tę samą sprzedaż raz: 100,00 zł netto,
    nie dwa razy. Sprawdzane: saldo KPiR i jeden wiersz rejestru VAT, już pod zastępczą."""
    odrzucona_id = _offline_odrzucona_w_dosylce(conn, cfg, monkeypatch)

    _podmien_wysylke(monkeypatch, [_WynikPrzyjety()])
    zastepcza = uslugi_faktury.wystaw_i_zaksieguj(
        cfg, conn, _zbuduj_dane,
        kontekst=kontekst_testowy("wystawienie", nip="1122003017"),
        rok=2026, nabywca_nip=_NIP_NABYWCY, tryb="online", srodowisko="test",
        zastepuje_fakture_id=odrzucona_id,
    )

    kol9 = [Decimal(str(r[0])) for r in conn.execute(
        "SELECT kol9_wartosc_sprzedanych_towarow FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy'"
    ).fetchall()]
    assert sum(kol9) == Decimal("100.00")
    rejestr = [r[0] for r in conn.execute("SELECT faktura_sprzedazy_id FROM rejestr_vat_sprzedaz").fetchall()]
    assert rejestr == [zastepcza.wystawienie.faktura_id]

def test_zastepcza_zdejmuje_ujecie_calego_lancucha_odrzuconych(conn, cfg, monkeypatch):
    """F1 offline odrzucona przez dosyłkę: 100,00 zł netto i 23,00 zł VAT w KPiR i rejestrze.
    F2 zastępuje F1 online i też dostaje odmowę (450), więc nie jest księgowana i nie ma
    czego zdjąć. F3 zastępuje F2 i zostaje przyjęta. Ujęcie F1 musi zniknąć, bo inaczej sprzedaż
    wejdzie dwa razy. Ręcznie: KPiR 100,00 zł netto (bez zdjęcia F1 wyszłoby 200,00 zł) i jeden
    wiersz rejestru VAT z F3."""
    odrzucona_id = _offline_odrzucona_w_dosylce(conn, cfg, monkeypatch)

    _podmien_wysylke(monkeypatch, [_WynikOdrzucony()])
    with pytest.raises(faktury_wystaw.FakturaOdrzuconaError):
        uslugi_faktury.wystaw_i_zaksieguj(
            cfg, conn, _zbuduj_dane,
            kontekst=kontekst_testowy("wystawienie", nip="1122003017"),
            rok=2026, nabywca_nip=_NIP_NABYWCY, tryb="online", srodowisko="test",
            zastepuje_fakture_id=odrzucona_id,
        )
    druga_id = conn.execute("SELECT id FROM faktura_sprzedazy WHERE numer = 'FV/2026/2'").fetchone()[0]

    _podmien_wysylke(monkeypatch, [_WynikPrzyjety()])
    trzecia = uslugi_faktury.wystaw_i_zaksieguj(
        cfg, conn, _zbuduj_dane,
        kontekst=kontekst_testowy("wystawienie", nip="1122003017"),
        rok=2026, nabywca_nip=_NIP_NABYWCY, tryb="online", srodowisko="test",
        zastepuje_fakture_id=druga_id,
    )

    kol9 = [Decimal(str(r[0])) for r in conn.execute(
        "SELECT kol9_wartosc_sprzedanych_towarow FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy'"
    ).fetchall()]
    assert sum(kol9) == Decimal("100.00")
    rejestr = [r[0] for r in conn.execute("SELECT faktura_sprzedazy_id FROM rejestr_vat_sprzedaz").fetchall()]
    assert rejestr == [trzecia.wystawienie.faktura_id]

def _przerwana_zastepcza_jdg(conn, cfg, monkeypatch) -> tuple[int, int]:
    """F1 offline ujęta w KPiR i odrzucona. F2 zastępuje F1, wysyłka przerwana, rozstrzygnięcie „nie doszła”:
    F2 zostaje szkicem (status 'robocza') z zapisanym wskazaniem na F1. Zwraca (id F1, id F2)."""
    odrzucona_id = _offline_odrzucona_w_dosylce(conn, cfg, monkeypatch)
    druga_id = faktury_wystaw.wystaw(
        cfg, conn, _zbuduj_dane,
        rok=2026, nabywca_nip=_NIP_NABYWCY, tryb="offline", srodowisko="test",
        zastepuje_fakture_id=odrzucona_id,
    ).faktura_id
    conn.execute("UPDATE faktura_sprzedazy SET status = 'robocza' WHERE id = ?", (druga_id,))
    conn.commit()
    return odrzucona_id, druga_id


def _sprawdz_jedna_sprzedaz_jdg(conn, odrzucona_id: int, druga_id: int) -> None:
    """100,00 zł netto w KPiR (storno F1 zdejmuje jej 100, zastępcza dodaje 100), jeden wiersz rejestru,
    zapisane wskazanie zastępczej na F1."""
    kol9 = [Decimal(str(r[0])) for r in conn.execute(
        "SELECT kol9_wartosc_sprzedanych_towarow FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy'"
    ).fetchall()]
    assert sum(kol9) == Decimal("100.00")
    rejestr = [r[0] for r in conn.execute("SELECT faktura_sprzedazy_id FROM rejestr_vat_sprzedaz").fetchall()]
    assert rejestr == [druga_id]
    assert conn.execute(
        "SELECT zastepuje_fakture_id FROM faktura_sprzedazy WHERE id = ?", (druga_id,)
    ).fetchone()[0] == odrzucona_id


def test_szkic_zastepczej_nie_domyka_odrzuconej(conn, cfg, monkeypatch):
    """F1 odrzucona, F2 zastępuje ją, ale wysyłka została przerwana i F2 zostaje szkicem (`robocza`). Szkic nie poszedł do
    KSeF, więc nie zastępuje F1: F1 nie ma wskazanej zastępczej i zostaje do załatwienia."""
    odrzucona_id, druga_id = _przerwana_zastepcza_jdg(conn, cfg, monkeypatch)
    numer_szkicu = conn.execute("SELECT numer FROM faktura_sprzedazy WHERE id = ?", (druga_id,)).fetchone()[0]

    f1 = next(f for f in uslugi_faktury.odrzucone(conn) if f.faktura_id == odrzucona_id)

    assert f1.zastapiona_przez is None
    assert f1.do_zalatwienia is True
    assert f1.szkic == numer_szkicu


def test_lancuch_z_odrzucona_zastepcza_domyka_obie_odrzucone(conn, cfg, monkeypatch):
    """F1 offline odrzucona. Z1 zastępuje F1 online i dostaje odmowę, więc Z1 jest odrzucona. Z2 zastępuje Z1 i zostaje
    przyjęta. Odrzucona zastępcza nadal liczy się jako zastępująca: F1 i Z1 są domknięte, nic nie zostaje do załatwienia."""
    odrzucona_id = _offline_odrzucona_w_dosylce(conn, cfg, monkeypatch)
    _podmien_wysylke(monkeypatch, [_WynikOdrzucony()])
    with pytest.raises(faktury_wystaw.FakturaOdrzuconaError):
        uslugi_faktury.wystaw_i_zaksieguj(
            cfg, conn, _zbuduj_dane,
            kontekst=kontekst_testowy("wystawienie", nip="1122003017"),
            rok=2026, nabywca_nip=_NIP_NABYWCY, tryb="online", srodowisko="test",
            zastepuje_fakture_id=odrzucona_id,
        )
    z1_id = conn.execute("SELECT id FROM faktura_sprzedazy WHERE numer = 'FV/2026/2'").fetchone()[0]

    _podmien_wysylke(monkeypatch, [_WynikPrzyjety()])
    uslugi_faktury.wystaw_i_zaksieguj(
        cfg, conn, _zbuduj_dane,
        kontekst=kontekst_testowy("wystawienie", nip="1122003017"),
        rok=2026, nabywca_nip=_NIP_NABYWCY, tryb="online", srodowisko="test",
        zastepuje_fakture_id=z1_id,
    )

    stan = {f.numer: f for f in uslugi_faktury.odrzucone(conn)}
    assert set(stan) == {"FV/2026/1", "FV/2026/2"}
    assert stan["FV/2026/1"].do_zalatwienia is False
    assert stan["FV/2026/2"].do_zalatwienia is False


def test_wznowienie_przerwanej_zastepczej_z_flaga_przechodzi(conn, cfg, monkeypatch):
    """Szkic zastępczej wznawiany z `--zastepuje` przechodzi. Wcześniej szkic liczył się jako druga zastępcza
    i odmowa brzmiała „ma już fakturę zastępczą”. Wznowiony szkic dostaje to samo id.

    MUTACJA-DOWOD: bez `id IS NOT ?` w `_sprawdz_zastepowana` wznowienie odmawia „ma już fakturę zastępczą”."""
    odrzucona_id, druga_id = _przerwana_zastepcza_jdg(conn, cfg, monkeypatch)
    _podmien_wysylke(monkeypatch, [_WynikPrzyjety()])

    wznowiona = uslugi_faktury.wystaw_i_zaksieguj(
        cfg, conn, _zbuduj_dane,
        kontekst=kontekst_testowy("wznowienie", nip="1122003017"),
        rok=2026, nabywca_nip=_NIP_NABYWCY, tryb="online", srodowisko="test",
        zastepuje_fakture_id=odrzucona_id,
    )

    assert wznowiona.wystawienie.faktura_id == druga_id
    _sprawdz_jedna_sprzedaz_jdg(conn, odrzucona_id, druga_id)


def test_wznowienie_bez_flagi_zachowuje_wskazanie_i_zdejmuje_ujecie(conn, cfg, monkeypatch):
    """Wznowienie bez `--zastepuje` nie kasuje zapisanego wskazania, więc ujęcie F1 zdejmuje się tak samo
    jak przy fladze: 100,00 zł netto, a nie 200,00 zł.

    MUTACJA-DOWOD: bez `zastepowana_wystawienia` wskazanie zapisze się jako NULL, F1 zostaje w KPiR (200,00 zł)."""
    odrzucona_id, druga_id = _przerwana_zastepcza_jdg(conn, cfg, monkeypatch)
    _podmien_wysylke(monkeypatch, [_WynikPrzyjety()])

    wznowiona = uslugi_faktury.wystaw_i_zaksieguj(
        cfg, conn, _zbuduj_dane,
        kontekst=kontekst_testowy("wznowienie", nip="1122003017"),
        rok=2026, nabywca_nip=_NIP_NABYWCY, tryb="online", srodowisko="test",
    )

    assert wznowiona.wystawienie.faktura_id == druga_id
    _sprawdz_jedna_sprzedaz_jdg(conn, odrzucona_id, druga_id)


def test_zastepcza_z_inna_data_sprzedazy_odmawia_przed_numerem(conn, cfg, monkeypatch):
    """Sprzedaż 25.08.2026, odrzucona offline. Zastępcza wystawiona 2.09.2026 z samą datą wystawienia
    (domyślna w CLI) przeniosłaby sprzedaż do września: odmowa przed numerem, bez nowej faktury i bez KSeF."""
    from dataclasses import replace

    odrzucona_id = _offline_odrzucona_w_dosylce(conn, cfg, monkeypatch)
    przed = conn.execute("SELECT COUNT(*) FROM faktura_sprzedazy").fetchone()[0]

    def _zbuduj_dane_wrzesniowe(numer: str) -> DaneFaktury:
        return replace(_zbuduj_dane(numer), data_wystawienia=date(2026, 9, 2), data_sprzedazy=date(2026, 9, 2))

    _podmien_wysylke(monkeypatch, [])
    with pytest.raises(FakturyError, match="różni się od daty sprzedaży") as blad:
        uslugi_faktury.wystaw_i_zaksieguj(
            cfg, conn, _zbuduj_dane_wrzesniowe,
            kontekst=kontekst_testowy("wystawienie", nip="1122003017"),
            rok=2026, nabywca_nip=_NIP_NABYWCY, tryb="online", srodowisko="test",
            zastepuje_fakture_id=odrzucona_id,
        )
    assert "2026-08-25" in str(blad.value), "odmowa ma podać datę, którą trzeba wpisać"
    assert conn.execute("SELECT COUNT(*) FROM faktura_sprzedazy").fetchone()[0] == przed

def _zbuduj_dane_wrzesniowe_jdg(numer: str) -> DaneFaktury:
    from dataclasses import replace

    return replace(_zbuduj_dane(numer), data_wystawienia=date(2026, 9, 2), data_sprzedazy=date(2026, 9, 2))


def test_zastepcza_z_inna_data_po_potwierdzeniu_przenosi_sprzedaz_miedzy_miesiacami(conn, cfg, monkeypatch):
    """Sprzedaż 25.08.2026, odrzucona offline i ujęta w sierpniu (100,00 zł netto). Zastępcza z datą 2.09.2026
    po jawnym potwierdzeniu: storno zdejmuje 100,00 zł w sierpniu, zastępcza dodaje 100,00 zł we wrześniu.

    MUTACJA-DOWOD: bez `potwierdzono_zmiane_daty` wywołanie kończy się odmową (jak w teście wyżej)."""
    odrzucona_id = _offline_odrzucona_w_dosylce(conn, cfg, monkeypatch)
    _podmien_wysylke(monkeypatch, [_WynikPrzyjety()])

    zastepcza = uslugi_faktury.wystaw_i_zaksieguj(
        cfg, conn, _zbuduj_dane_wrzesniowe_jdg,
        kontekst=kontekst_testowy("wystawienie", nip="1122003017"),
        rok=2026, nabywca_nip=_NIP_NABYWCY, tryb="online", srodowisko="test",
        zastepuje_fakture_id=odrzucona_id, potwierdzono_zmiane_daty=True,
    )

    miesiace: dict[str, Decimal] = {}
    for miesiac, kol9 in conn.execute(
        "SELECT miesiac, kol9_wartosc_sprzedanych_towarow FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy'"
    ).fetchall():
        miesiace[miesiac] = miesiace.get(miesiac, Decimal("0")) + Decimal(str(kol9))
    assert miesiace == {"2026-08": Decimal("0"), "2026-09": Decimal("100.00")}
    rejestr = [r[0] for r in conn.execute("SELECT faktura_sprzedazy_id FROM rejestr_vat_sprzedaz").fetchall()]
    assert rejestr == [zastepcza.wystawienie.faktura_id]


def test_zastepcza_z_inna_data_bez_ujecia_nie_wymaga_potwierdzenia(conn, cfg, monkeypatch):
    """Odrzucona online nie była ujmowana (ani KPiR, ani rejestr, ani dekret), więc zmiana daty nie przenosi
    żadnej sprzedaży między okresami i zastępcza przechodzi bez potwierdzenia.

    MUTACJA-DOWOD: z warunkiem „bez ujęcia” wymaganym zawsze odmowa wróci i test padnie."""
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"))
    odrzucona_id = faktury_wystaw.wystaw(
        cfg, conn, _zbuduj_dane,
        rok=2026, nabywca_nip=_NIP_NABYWCY, tryb="offline", srodowisko="test",
    ).faktura_id
    conn.execute("UPDATE faktura_sprzedazy SET status = 'odrzucona' WHERE id = ?", (odrzucona_id,))
    conn.commit()
    _podmien_wysylke(monkeypatch, [_WynikPrzyjety()])

    zastepcza = uslugi_faktury.wystaw_i_zaksieguj(
        cfg, conn, _zbuduj_dane_wrzesniowe_jdg,
        kontekst=kontekst_testowy("wystawienie", nip="1122003017"),
        rok=2026, nabywca_nip=_NIP_NABYWCY, tryb="online", srodowisko="test",
        zastepuje_fakture_id=odrzucona_id,
    )

    assert zastepcza.wystawienie.faktura_id != odrzucona_id
    rejestr = [r[0] for r in conn.execute("SELECT faktura_sprzedazy_id FROM rejestr_vat_sprzedaz").fetchall()]
    assert rejestr == [zastepcza.wystawienie.faktura_id]


def test_zastepcza_odmawia_przed_numerem_gdy_miesiac_ujecia_zamkniety(conn, cfg, monkeypatch):
    """Sprzedaż 25.08.2026 ujęta w sierpniu, sierpień zamknięty. Zastępcza z datą 2.09.2026 po
    potwierdzeniu zmiany daty: kontrola KPiR września przechodzi, a zdjęcia ujęcia z zamkniętego sierpnia
    nie wolno zrobić. Odmowa idzie PRZED rezerwacją numeru: kod `faktury.zastepcza_w_zamknietym_miesiacu`,
    bez nowego wiersza i bez wysyłki do KSeF."""
    odrzucona_id = _offline_odrzucona_w_dosylce(conn, cfg, monkeypatch)
    kpir_zamkniecie.zamknij_miesiac(conn, "2026-08")
    przed = conn.execute("SELECT COUNT(*) FROM faktura_sprzedazy").fetchone()[0]

    _podmien_wysylke(monkeypatch, [])
    with pytest.raises(FakturyError, match="zamkniętym") as blad:
        uslugi_faktury.wystaw_i_zaksieguj(
            cfg, conn, _zbuduj_dane_wrzesniowe_jdg,
            kontekst=kontekst_testowy("wystawienie", nip="1122003017"),
            rok=2026, nabywca_nip=_NIP_NABYWCY, tryb="online", srodowisko="test",
            zastepuje_fakture_id=odrzucona_id, potwierdzono_zmiane_daty=True,
        )
    assert blad.value.kod == "faktury.zastepcza_w_zamknietym_miesiacu"
    assert conn.execute("SELECT COUNT(*) FROM faktura_sprzedazy").fetchone()[0] == przed


def _zasiej_wyslany_jpk(conn, okres: str) -> None:
    """JPK_V7M za `okres` wysłany do produkcji (status 'wyslane'): to, co urząd już ma."""
    conn.execute(
        "INSERT INTO jpk_v7m_deklaracja (okres, sciezka_xml, p_37_suma_podstaw, p_38_podatek_nalezny, "
        "p_48_podatek_naliczony, p_51_do_zaplaty, p_53_nadwyzka_naliczonego, p_62_do_przeniesienia) "
        "VALUES (?, 'v7m.xml', '0', '0', '0', '0', '0', '0')",
        (okres,),
    )
    conn.execute(
        "INSERT INTO jpk_v7m_wysylka (okres, tryb_autoryzacji, srodowisko, status) "
        "VALUES (?, 'dane_autoryzujace', 'prod', 'wyslane')",
        (okres,),
    )
    conn.commit()


def test_zastepcza_odmawia_przed_numerem_gdy_jpk_za_miesiac_ujecia_wyslany(conn, cfg, monkeypatch):
    """Sprzedaż 25.08.2026 ujęta w sierpniu, JPK_V7M za sierpień już wysłany. Zastępcza z datą 2.09.2026
    po potwierdzeniu: zdjęcie ujęcia zmieniłoby okres, który urząd ma, więc odmowa PRZED numerem: kod
    `faktury.zastepcza_po_wyslanym_jpk`, bez nowego wiersza i bez wysyłki do KSeF."""
    odrzucona_id = _offline_odrzucona_w_dosylce(conn, cfg, monkeypatch)
    _zasiej_wyslany_jpk(conn, "2026-08")
    przed = conn.execute("SELECT COUNT(*) FROM faktura_sprzedazy").fetchone()[0]

    _podmien_wysylke(monkeypatch, [])
    with pytest.raises(FakturyError, match="JPK obejmujący 2026-08") as blad:
        uslugi_faktury.wystaw_i_zaksieguj(
            cfg, conn, _zbuduj_dane_wrzesniowe_jdg,
            kontekst=kontekst_testowy("wystawienie", nip="1122003017"),
            rok=2026, nabywca_nip=_NIP_NABYWCY, tryb="online", srodowisko="test",
            zastepuje_fakture_id=odrzucona_id, potwierdzono_zmiane_daty=True,
        )
    assert blad.value.kod == "faktury.zastepcza_po_wyslanym_jpk"
    assert conn.execute("SELECT COUNT(*) FROM faktura_sprzedazy").fetchone()[0] == przed

def _repo_z_odrzucona(tmp_path: Path) -> Path:
    """Odrzucona faktura wprost w bazie — ten test sprawdza powłokę, nie
    drogę, którą faktura doszła do tego stanu."""
    (tmp_path / "dane").mkdir()
    (tmp_path / "config.toml").write_text(
        '[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = "schtasks"\n\n[firma]\nnip = "1122003017"\nnazwa = "Testowa"\nforma_prawna = "jdg"\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-07-14\n"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        'biezace = "biezace"\n',
        encoding="utf-8",
    )
    polaczenie = db.polacz(tmp_path / "dane" / "k.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie, "1122003017")
    polaczenie.execute(
        """
        INSERT INTO faktura_sprzedazy
            (numer, rok, nr_w_roku, status, data_wystawienia, nabywca_nip,
             nabywca_nazwa, brutto, powod_odrzucenia)
        VALUES ('FV/2026/1', 2026, 1, 'odrzucona', '2026-08-25', ?,
                'Gmina Testowa', '123.00', 'KSeF 415 — Zła struktura — pole P_15')
        """,
        (_NIP_NABYWCY,),
    )
    polaczenie.commit()
    polaczenie.close()
    return tmp_path

_NIP_INNEGO = "3333333333"


def _zbuduj_dane_innego_nabywcy(numer: str) -> DaneFaktury:
    from dataclasses import replace

    return replace(
        _zbuduj_dane(numer),
        nabywca=Podmiot(nip=_NIP_INNEGO, nazwa="Miasto Inne", adres_l1="ul. Ratuszowa 1", adres_l2="00-003 Warszawa"),
    )


def _stan_ksiag(conn) -> tuple:
    """Liczba faktur, suma kol. 9 w KPiR, id faktur w rejestrze VAT i status F1: to, co zdjęcie ujęcia mogłoby ruszyć."""
    return (
        conn.execute("SELECT COUNT(*) FROM faktura_sprzedazy").fetchone()[0],
        sum(Decimal(str(r[0])) for r in conn.execute(
            "SELECT kol9_wartosc_sprzedanych_towarow FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy'"
        ).fetchall()),
        [r[0] for r in conn.execute(
            "SELECT faktura_sprzedazy_id FROM rejestr_vat_sprzedaz ORDER BY faktura_sprzedazy_id"
        ).fetchall()],
        conn.execute("SELECT status FROM faktura_sprzedazy WHERE numer = 'FV/2026/1'").fetchone()[0],
    )


def test_szkic_zastepczej_nie_przenosi_wskazania_na_innego_nabywcy(conn, cfg, monkeypatch):
    """F1 (100,00 zł netto, ujęta w KPiR i VAT) odrzucona dosyłką. Szkic FV/2026/2 zastępuje F1 dla Gminy Testowej.
    Nowa faktura dla Miasta Innego bez `--zastepuje` ma dostać odmowę PRZED numerem: bez zużycia FV/2026/3 i bez
    zdjęcia ujęcia F1 (KPiR dalej 100,00 zł, rejestr dalej jeden wiersz, F1 dalej odrzucona).

    MUTACJA-DOWOD: bez porównania nabywcy w `zastepowana_wystawienia` szkic przenosi F1 na Miasto, a storno F1 zdejmuje KPiR."""
    _przerwana_zastepcza_jdg(conn, cfg, monkeypatch)
    przed = _stan_ksiag(conn)
    _podmien_wysylke(monkeypatch, [])

    with pytest.raises(FakturyError, match="zastępuje fakturę FV/2026/1") as blad:
        uslugi_faktury.wystaw_i_zaksieguj(
            cfg, conn, _zbuduj_dane_innego_nabywcy,
            kontekst=kontekst_testowy("wystawienie", nip="1122003017"),
            rok=2026, nabywca_nip=_NIP_INNEGO, tryb="offline", srodowisko="test",
        )

    assert blad.value.kod == "faktury.zastepowana_inny_nabywca"
    assert "faktury odepnij-zastepowana --rok 2026 --seria FV" in str(blad.value)
    assert _stan_ksiag(conn) == przed
    assert szkic_do_wznowienia(conn, 2026).numer == "FV/2026/2"


def test_odpiecie_wypuszcza_fakture_innego_nabywcy_a_f1_dalej_mozna_zastapic(conn, cfg, monkeypatch):
    """Po odpięciu szkic FV/2026/2 (ten sam numer) przyjmuje fakturę dla Miasta Innego, a F1 zostaje odrzucona
    i do zastąpienia: zastępcza dostaje FV/2026/3 i zdejmuje ujęcie F1. Ręcznie: KPiR 200,00 zł netto (F1 100 i Miasto 100),
    po zastępczej też 200,00 zł (Miasto 100 i zastępcza 100), rejestr VAT: Miasto i zastępcza, bez F1.

    MUTACJA-DOWOD: bez `zastepuje_fakture_id = NULL` w odpięciu Miasto dostaje wskazanie F1 i odmowa wraca."""
    odrzucona_id, druga_id = _przerwana_zastepcza_jdg(conn, cfg, monkeypatch)

    odpiecie = uslugi_faktury.odepnij_zastepowana_od_szkicu(
        conn, rok=2026, seria="FV", kontekst=kontekst_testowy("odpiecie", nip="1122003017"),
    )
    assert (odpiecie.szkic_numer, odpiecie.odpieta_od_numeru) == ("FV/2026/2", "FV/2026/1")
    assert conn.execute(
        "SELECT zastepuje_fakture_id FROM faktura_sprzedazy WHERE id = ?", (druga_id,)
    ).fetchone()[0] is None
    assert szkic_do_wznowienia(conn, 2026).zastepuje_numer is None
    assert conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'faktura_odpieto_zastepowana'"
    ).fetchone()[0] == 1

    _podmien_wysylke(monkeypatch, [])
    miasto = uslugi_faktury.wystaw_i_zaksieguj(
        cfg, conn, _zbuduj_dane_innego_nabywcy,
        kontekst=kontekst_testowy("wystawienie", nip="1122003017"),
        rok=2026, nabywca_nip=_NIP_INNEGO, tryb="offline", srodowisko="test",
    )
    assert (miasto.wystawienie.faktura_id, miasto.wystawienie.numer) == (druga_id, "FV/2026/2")
    assert _stan_ksiag(conn)[1] == Decimal("200.00")

    zastepcza = uslugi_faktury.wystaw_i_zaksieguj(
        cfg, conn, _zbuduj_dane,
        kontekst=kontekst_testowy("wystawienie", nip="1122003017"),
        rok=2026, nabywca_nip=_NIP_NABYWCY, tryb="offline", srodowisko="test",
        zastepuje_fakture_id=odrzucona_id,
    )
    assert zastepcza.wystawienie.numer == "FV/2026/3"
    assert _stan_ksiag(conn)[1] == Decimal("200.00")
    assert _stan_ksiag(conn)[2] == [druga_id, zastepcza.wystawienie.faktura_id]


def test_baner_wznowienia_nazywa_zastepowana_fakture(conn, cfg, monkeypatch):
    _przerwana_zastepcza_jdg(conn, cfg, monkeypatch)
    szkic = szkic_do_wznowienia(conn, 2026)
    assert (szkic.numer, szkic.zastepuje_numer, szkic.zastepuje_nabywca_nazwa) == (
        "FV/2026/2", "FV/2026/1", "Gmina Testowa",
    )


def test_cli_odrzucone_konczy_sie_jedynka_i_podaje_wyjscie(tmp_path, capsys):
    """Kod wyjścia ma nadawać się na przypomnienie, a komunikat — na
    działanie. „Faktura odrzucona" bez wskazania, co zrobić, zostawia
    właściciela z numerem, którego nie ma w KSeF, i bez pomysłu."""
    from eliczydlo.__main__ import main

    repo = _repo_z_odrzucona(tmp_path)
    kod = main(["--config", str(repo / "config.toml"), "faktury", "odrzucone"])
    wyjscie = capsys.readouterr().out

    assert kod == 1
    assert "FV/2026/1" in wyjscie
    assert "P_15" in wyjscie
    assert "--zastepuje FV/2026/1" in wyjscie


def test_cli_odrzucone_nazywa_szkic_zastepczej_zamiast_braku(tmp_path, capsys, monkeypatch):
    """Odrzucona F1 ma szkic zastępczej (`robocza`). Lista nie może pisać „BEZ FAKTURY ZASTĘPCZEJ”: szkic czeka,
    więc wskazuje go wprost. Przed poprawką lista nie znała numeru szkicu."""
    from eliczydlo.__main__ import main
    from eliczydlo.uslugi import faktury as uslugi_faktury

    repo = _repo_z_odrzucona(tmp_path)
    odrzucona = uslugi_faktury.FakturaOdrzucona(
        faktura_id=1,
        numer="FV/2026/1",
        rok=2026,
        data_wystawienia="2026-01-05",
        nabywca_nip="1111111111",
        nabywca_nazwa="Nabywca testowy",
        brutto="123.00",
        powod="P_15",
        zastapiona_przez=None,
        seria="FV",
        szkic="FV/2026/2",
    )
    monkeypatch.setattr(uslugi_faktury, "odrzucone", lambda conn: [odrzucona])

    kod = main(["--config", str(repo / "config.toml"), "faktury", "odrzucone"])
    wyjscie = capsys.readouterr().out

    assert kod == 1
    assert "szkic FV/2026/2 czeka: dokończ go albo odepnij" in wyjscie
    assert "BEZ FAKTURY ZASTĘPCZEJ" not in wyjscie


def test_cli_zamknij_szkic_wypisuje_zastepstwo_z_uslugi(tmp_path, capsys, monkeypatch):
    """`faktury zamknij-szkic` pokazuje zdanie o zastępstwie z usługi, a nie składa własnego `--zastepuje` za numer
    szkicu. Usługa ma swój test (`test_faktury_wystaw`); tu sprawdzamy tylko, co drukuje polecenie."""
    from eliczydlo.__main__ import main
    from eliczydlo.klienci import polecenia as klienci_polecenia

    repo = _repo_z_odrzucona(tmp_path)
    monkeypatch.setattr(
        klienci_polecenia, "podsumowanie_ponowienia",
        lambda cfg, conn, faktura_id, kontekst: SimpleNamespace(numer="FV/2026/1", srodowisko=None),
    )
    zastepstwo = "Szkic nie był wysłany do KSeF: wystaw nową fakturę poleceniem `faktury wystaw ...`, nic nie zastępuje."
    monkeypatch.setattr(
        klienci_polecenia, "zamknij_szkic_nie_do_ponowienia",
        lambda cfg, conn, faktura_id, **k: SimpleNamespace(
            rozstrzygniecie=SimpleNamespace(numer="FV/2026/1", faktura_id=faktura_id), zamiast=zastepstwo,
        ),
    )

    kod = main([
        "--config", str(repo / "config.toml"), "faktury", "zamknij-szkic", "--id", "1",
        "--uzasadnienie", "nabywca się pomylił", "--potwierdzam",
    ])
    wyjscie = capsys.readouterr().out

    assert kod == 0
    assert zastepstwo in wyjscie
    assert "--zastepuje FV/2026/1" not in wyjscie
