"""Testy wyjścia z nierozstrzygniętej próby wysyłki do KSeF.

Migracja 0014 nauczyła program mówić „wyszliśmy do KSeF i nie wiemy, co
się stało", ale nie dała żadnej drogi wyjścia: faktura z otwartą próbą
była zablokowana na zawsze. Te testy pilnują czterech rzeczy, których
brak zamieniał zabezpieczenie w ślepy zaułek albo w duplikat:

1. rozstrzygnięcie „doszła" zamyka próbę i uzupełnia numer KSeF BEZ
   ponownej wysyłki (żadne żądanie wysyłkowe nie pada),
2. rozstrzygnięcie „nie doszła" odblokowuje fakturę,
3. niedostępny KSeF NIE zamyka próby — stan zostaje nieznany,
4. przerwana dosyłka nie wysyła faktury drugi raz.
"""

from __future__ import annotations

import base64
import hashlib
import json
import sqlite3
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import httpx
import pytest

from eliczydlo.core import db
from eliczydlo.bledy import KsefError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.faktury import wystaw as faktury_wystaw
from eliczydlo.faktury.model import DaneFaktury, Podmiot, PozycjaFaktury
from eliczydlo.ksef import dosylka as ksef_dosylka
from eliczydlo.ksef import proba as ksef_proba
from eliczydlo.ksef import rozstrzygnij as ksef_rozstrzygnij
from eliczydlo.ksef import ponawianie
from eliczydlo.ksef import auth as ksef_auth
from eliczydlo.ksef import pull as ksef_pull
from eliczydlo.uslugi import ksef as uslugi_ksef
from tests.atrapy_ksef import atrapa_wysylki
from tests.conftest import oznacz_podmiot, wstaw_rachunek_wlasny_domyslny

_NASZ_NIP = "1122003017"
_KSEF_NUMBER = "1122003017-20260825-ABCDEF000000-A1"

class _SesjaMock:
    """Namiastka `ksef.auth.SesjaKSeF` — testy sprawdzają rozstrzyganie,
    nie łańcuch XAdES (ten ma własne testy w `test_ksef_auth.py`)."""

    naglowek_autoryzacji = {"Authorization": "Bearer MOCK"}
    #: Realna `SesjaKSeF` niesie to pole od — pusta krotka tu,
    #: ostrzeżenie o sekrecie ma własne testy w `test_ksef_auth.py`.
    ostrzezenia_bezpieczenstwa: tuple[str, ...] = ()

def _klient_metadanych(faktury: list[dict]) -> httpx.Client:
    """Mock KSeF, który odpowiada WYŁĄCZNIE na zapytanie o metadane. Każde
    inne żądanie — a więc każda próba wysyłki — wywala test. To jest
    właśnie dowód, że rozstrzyganie niczego nie wysyła."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/invoices/query/metadata"):
            cialo = json.loads(request.read())
            assert cialo["subjectType"] == "Subject1", (
                "Nasze faktury sprzedaży to podmiot 1 (sprzedawca) — Subject2 "
                "znalazłby zakupy."
            )
            return httpx.Response(200, json={"invoices": faktury, "hasMore": False})
        raise AssertionError(
            f"Rozstrzyganie nie miało prawa wysłać {request.method} {request.url.path}"
        )

    return httpx.Client(transport=httpx.MockTransport(handler))

@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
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
            "firma": {"nip": _NASZ_NIP, "nazwa": "kowalski.example Jan Kowalski"},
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
            nip=_NASZ_NIP,
            nazwa="kowalski.example",
            adres_l1="ul. Testowa 1",
            adres_l2="00-001 Warszawa",
        ),
        nabywca=Podmiot(
            nip="1111111111",
            nazwa="Gmina Testowa",
            adres_l1="ul. Urzędowa 5",
            adres_l2="00-002 Testowo",
        ),
        tryb_vat="zwolniony_113",
        pozycje=(
            PozycjaFaktury(
                nazwa="Usługa",
                ilosc=Decimal("1"),
                jm="szt",
                cena_netto=Decimal("500.00"),
                stawka_vat="zw",
            ),
        ),
    )

def _mock_biala_lista_handler(request: httpx.Request) -> httpx.Response:
    """Odpowiada WYŁĄCZNIE na białą listę VAT (status 'Czynny') — do
    użycia tam, gdzie KSeF jest zamockowany osobno (monkeypatch) i jedyny
    prawdziwy HTTP, jaki `faktury.wystaw` wykonuje, to krok 3
    orkiestracji (patrz docstring modułu `faktury/wystaw.py`). Wzorzec z
    `tests/test_uslugi_odswiezenie_wizualizacji.py`."""
    if "/api/search/nip/" in request.url.path:
        return httpx.Response(
            200,
            json={
                "result": {
                    "requestId": "MOCK-BL-REQUEST",
                    "requestDateTime": "2026-08-25T09:00:00",
                    "subject": {
                        "name": "Gmina Testowa",
                        "statusVat": "Czynny",
                        "workingAddress": "ul. Urzędowa 5, 00-002 Testowo",
                        "accountNumbers": [],
                    },
                }
            },
        )
    raise AssertionError(
        f"Nieoczekiwane zapytanie w mocku białej listy: {request.method} {request.url.path}"
    )

def _przerwij_wysylke_online(cfg, conn, monkeypatch) -> int:
    """Wystawia fakturę online i zabija połączenie w trakcie żądania —
    dokładnie ten stan, który zostawia otwartą próbę."""

    def padnij(*a, **k):
        raise httpx.ReadTimeout("połączenie zerwane w trakcie żądania")

    monkeypatch.setattr(
        faktury_wystaw.ksef_auth, "uwierzytelnij", lambda *a, **k: _SesjaMock()
    )
    monkeypatch.setattr(faktury_wystaw.ksef_wyslij, "wyslij_fakture", atrapa_wysylki(padnij))

    with pytest.raises(httpx.ReadTimeout):
        with httpx.Client(transport=httpx.MockTransport(_mock_biala_lista_handler)) as klient_bl:
            faktury_wystaw.wystaw(
                cfg,
                conn,
                zbuduj_dane=_zbuduj_dane,
                rok=2026,
                nabywca_nip="1111111111",
                tryb="online",
                srodowisko="test",
                http=klient_bl,
            )

    conn.row_factory = sqlite3.Row
    proba = conn.execute(
        "SELECT id FROM proba_wysylki_ksef WHERE zakonczono_ts IS NULL"
    ).fetchone()
    assert proba is not None
    return int(proba["id"])

def _skrot_faktury(conn: sqlite3.Connection) -> str:
    """Skrót SHA-256 (base64) bajtów naszego XML faktury FV/2026/1, czyli to, co KSeF podaje jako `invoiceHash`
    w metadanych dla naszego dokumentu. Liczony z pliku na dysku, nie wpisany z głowy."""
    sciezka = conn.execute("SELECT sciezka_xml FROM faktura_sprzedazy WHERE numer = 'FV/2026/1'").fetchone()[0]
    return base64.b64encode(hashlib.sha256(Path(sciezka).read_bytes()).digest()).decode("ascii")


def _cofnij_probe(conn: sqlite3.Connection, proba_id: int, godzin: int) -> None:
    """Cofa `rozpoczeto_ts` o podaną liczbę godzin — próba przestaje być
    świeża i wychodzi z karencji chroniącej przed przedwczesnym werdyktem
    „nie doszła"."""
    # Wpis `faktura_zbudowana` tej faktury cofa się razem z próbą: prawdziwa droga zapisuje treść w tej samej
    # transakcji co XML, przed wierszem próby, więc cofnięcie samej próby odwróciłoby kolejność zapisów.
    cofniety = datetime.now(timezone.utc) - timedelta(hours=godzin)
    conn.execute(
        "UPDATE proba_wysylki_ksef SET rozpoczeto_ts = ? WHERE id = ?",
        (cofniety.strftime("%Y-%m-%dT%H:%M:%S.%fZ"), proba_id),
    )
    conn.execute(
        "UPDATE dziennik_zdarzen SET ts = ? WHERE operacja = 'faktura_zbudowana' AND encja = 'faktura_sprzedazy' "
        "AND json_extract(dane_po, '$.faktura_id') = (SELECT faktura_id FROM proba_wysylki_ksef WHERE id = ?)",
        ((cofniety - timedelta(seconds=1)).strftime("%Y-%m-%dT%H:%M:%S.%fZ"), proba_id),
    )

def test_doszla_zamyka_probe_i_uzupelnia_numer_bez_ponownej_wysylki(
    cfg, conn, monkeypatch
):
    proba_id = _przerwij_wysylke_online(cfg, conn, monkeypatch)

    with _klient_metadanych(
        [
            {
                "invoiceNumber": "FV/2026/1",
                "ksefNumber": _KSEF_NUMBER,
                "seller": {"nip": _NASZ_NIP}, "invoiceHash": _skrot_faktury(conn),
            }
        ]
    ) as klient:
        wynik = ksef_rozstrzygnij.rozstrzygnij(cfg, conn, proba_id, http=klient)

    assert wynik.wynik == "doszla", wynik.powod
    assert wynik.nr_ksef == _KSEF_NUMBER
    assert wynik.reczne is False

    conn.row_factory = sqlite3.Row
    faktura = conn.execute(
        "SELECT status, nr_ksef FROM faktura_sprzedazy WHERE id = ?",
        (wynik.faktura_id,),
    ).fetchone()
    assert faktura["status"] == "przyjeta"
    assert faktura["nr_ksef"] == _KSEF_NUMBER

    proba = conn.execute(
        "SELECT * FROM proba_wysylki_ksef WHERE id = ?", (proba_id,)
    ).fetchone()
    assert proba["zakonczono_ts"] is not None
    assert proba["wynik"] == "przyjeta"
    assert proba["nr_ksef"] == _KSEF_NUMBER

    assert ksef_proba.otwarta_proba(conn, wynik.faktura_id) is None

    wpis = conn.execute(
        "SELECT * FROM dziennik_zdarzen WHERE operacja = 'faktura_proba_rozstrzygnieta'"
    ).fetchone()
    assert wpis is not None
    assert '"sposob": "automatyczny"' in wpis["dane_po"]

def test_rozstrzygnij_niesie_ostrzezenie_bezpieczenstwa_z_sesji(cfg, conn, monkeypatch):
    """: `rozstrzygnij` (bliźniak `dosylka.py`/`pull.py`) niesie
    ostrzeżenie z sesji tego wywołania w `WynikRozstrzygniecia.
    ostrzezenia_bezpieczenstwa`, przez `replace` (patrz komentarz nad
    `ostrzezenia_bezpieczenstwa` w `WynikRozstrzygniecia`). Dowód na
    poziomie MECHANIZMU — że `rozstrzygnij` faktycznie przepisuje
    `sesja.ostrzezenia_bezpieczenstwa` do wyniku; że prawdziwy jawny
    P12 faktycznie produkuje takie ostrzeżenie, dowodzi już
    `test_ksef_auth.py::test_uwierzytelnij_z_jawnym_haslem_p12_niesie_
    ostrzezenie_w_sesji`, więc tu wystarcza sesja-atrapa z ostrzeżeniem."""
    proba_id = _przerwij_wysylke_online(cfg, conn, monkeypatch)

    class _SesjaZOstrzezeniem(_SesjaMock):
        ostrzezenia_bezpieczenstwa = ("hasło do ksef-test.p12 leży jawnym tekstem.",)

    monkeypatch.setattr(
        ksef_rozstrzygnij.auth, "uwierzytelnij", lambda *a, **k: _SesjaZOstrzezeniem()
    )

    with _klient_metadanych(
        [
            {
                "invoiceNumber": "FV/2026/1",
                "ksefNumber": _KSEF_NUMBER,
                "seller": {"nip": _NASZ_NIP}, "invoiceHash": _skrot_faktury(conn),
            }
        ]
    ) as klient:
        wynik = ksef_rozstrzygnij.rozstrzygnij(cfg, conn, proba_id, http=klient)

    assert wynik.wynik == "doszla", wynik.powod
    assert wynik.ostrzezenia_bezpieczenstwa == (
        "hasło do ksef-test.p12 leży jawnym tekstem.",
    )

def test_nie_doszla_odblokowuje_fakture(cfg, conn, monkeypatch):
    proba_id = _przerwij_wysylke_online(cfg, conn, monkeypatch)
    _cofnij_probe(conn, proba_id, godzin=2)

    with _klient_metadanych([]) as klient:
        wynik = ksef_rozstrzygnij.rozstrzygnij(cfg, conn, proba_id, http=klient)

    assert wynik.wynik == "nie_doszla"
    assert wynik.nr_ksef is None

    conn.row_factory = sqlite3.Row
    proba = conn.execute(
        "SELECT * FROM proba_wysylki_ksef WHERE id = ?", (proba_id,)
    ).fetchone()
    assert proba["zakonczono_ts"] is not None
    assert proba["wynik"] == "blad"

    faktura = conn.execute(
        "SELECT status, nr_ksef FROM faktura_sprzedazy WHERE id = ?",
        (wynik.faktura_id,),
    ).fetchone()
    assert faktura["status"] == "robocza"
    assert faktura["nr_ksef"] is None

    # Odblokowanie ma być realne: `wystaw` wznawia szkic i wychodzi do
    # sieci zamiast odmawiać.
    wyslano: list[bytes] = []

    class _Wynik:
        session_ref = "S"
        nr_ksef = "PO-ODBLOKOWANIU-1"
        upo_ref = None
        upo_xml = None
        status_kod = 200
        status_opis = "ok"
        przyjeta = True
        # Odpowiednik pola z `WynikWysylki`: ta podmianka udaje
        # przyjęcie, więc odrzucenia tu nie ma. Bez tego pola podmianka
        # rozjeżdża się z prawdziwym typem i test wywraca się na czymś,
        # czego nie sprawdza.
        odrzucona = False
        powod_odrzucenia = None

    monkeypatch.setattr(
        faktury_wystaw.ksef_wyslij,
        "wyslij_fakture",
        atrapa_wysylki(lambda base, sesja, xml, client=None, conn=None: (wyslano.append(xml), _Wynik())[1]),
    )
    with httpx.Client(transport=httpx.MockTransport(_mock_biala_lista_handler)) as klient_bl:
        ponowne = faktury_wystaw.wystaw(
            cfg,
            conn,
            zbuduj_dane=_zbuduj_dane,
            rok=2026,
            nabywca_nip="1111111111",
            tryb="online",
            srodowisko="test",
            http=klient_bl,
        )
    assert len(wyslano) == 1
    assert ponowne.numer == "FV/2026/1"
    assert ponowne.nr_ksef == "PO-ODBLOKOWANIU-1"

def test_proba_z_duplikatem_440_zostaje_otwarta_po_karencji(cfg, conn, monkeypatch):
    """Próba, na którą KSeF odpowiedział duplikatem (440), nie zamyka się jako „nie doszła”, nawet gdy karencja
    minęła i metadane są puste: numer jest zajęty przez inny dokument, więc werdykt zostaje dla człowieka."""
    proba_id = _przerwij_wysylke_online(cfg, conn, monkeypatch)
    _cofnij_probe(conn, proba_id, godzin=2)
    szczegoly = "ksef.duplikat_w_ksef: KSeF uznał fakturę za duplikat"
    conn.execute("UPDATE proba_wysylki_ksef SET szczegoly = ? WHERE id = ?", (szczegoly, proba_id))

    with _klient_metadanych([]) as klient:
        wynik = ksef_rozstrzygnij.rozstrzygnij(cfg, conn, proba_id, http=klient)

    assert wynik.wynik == "nierozstrzygniete"
    assert wynik.zamknieta is False
    assert "ksef rozstrzygnij-recznie" in wynik.powod
    assert "ksef odrzuc-numer-zajety" in wynik.powod
    conn.row_factory = sqlite3.Row
    proba = conn.execute(
        "SELECT zakonczono_ts, wynik, szczegoly FROM proba_wysylki_ksef WHERE id = ?", (proba_id,)
    ).fetchone()
    assert proba["zakonczono_ts"] is None
    assert proba["wynik"] is None
    assert proba["szczegoly"] == szczegoly


def test_ksef_niedostepny_nie_zamyka_proby(cfg, conn, monkeypatch):
    proba_id = _przerwij_wysylke_online(cfg, conn, monkeypatch)
    _cofnij_probe(conn, proba_id, godzin=2)

    def padnij(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("KSeF nieosiągalny")

    with httpx.Client(transport=httpx.MockTransport(padnij)) as klient:
        wynik = ksef_rozstrzygnij.rozstrzygnij(cfg, conn, proba_id, http=klient)

    assert wynik.wynik == "nierozstrzygniete"
    assert wynik.zamknieta is False
    assert "nie odpowiedział rozstrzygająco" in wynik.powod

    conn.row_factory = sqlite3.Row
    proba = conn.execute(
        "SELECT * FROM proba_wysylki_ksef WHERE id = ?", (proba_id,)
    ).fetchone()
    assert proba["zakonczono_ts"] is None
    assert proba["wynik"] is None

    # Nic nie zostało zapisane — także w dzienniku.
    assert (
        conn.execute(
            "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja LIKE "
            "'faktura_proba_rozstrzygnieta%'"
        ).fetchone()[0]
        == 0
    )

    # A faktura nadal jest zablokowana.
    with pytest.raises(KsefError):
        faktury_wystaw.wystaw(
            cfg,
            conn,
            zbuduj_dane=_zbuduj_dane,
            rok=2026,
            nabywca_nip="1111111111",
            tryb="online",
            srodowisko="test",
        )

@pytest.mark.parametrize("kod", [401, 500])
def test_odpowiedz_4xx_5xx_na_metadane_zostawia_probe_otwarta(cfg, conn, monkeypatch, kod):
    """C322#1. HTTP 4xx albo 5xx na zapytanie o metadane to KSeF, który odpowiedział nierozstrzygająco.
    Strażnik `status_code >= 400` musi zostawić próbę otwartą. Bez niego lista wychodzi pusta, a po 30 minutach
    próba stałaby się `nie_doszla` i faktura poszłaby do KSeF drugi raz. Liczby: próba cofnięta o 2 godziny,
    jedno zapytanie (401 i 500 nie są ponawiane), zero wpisów rozstrzygnięcia."""
    proba_id = _przerwij_wysylke_online(cfg, conn, monkeypatch)
    _cofnij_probe(conn, proba_id, godzin=2)
    monkeypatch.setattr(ksef_rozstrzygnij.auth, "uwierzytelnij", lambda *a, **k: _SesjaMock())
    zapytania: list[str] = []

    def odpowiada_bledem(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/invoices/query/metadata")
        zapytania.append(request.url.path)
        return httpx.Response(kod, json={"status": {"code": kod, "description": "blad"}})

    with httpx.Client(transport=httpx.MockTransport(odpowiada_bledem)) as klient:
        wynik = ksef_rozstrzygnij.rozstrzygnij(cfg, conn, proba_id, http=klient)

    assert wynik.wynik == "nierozstrzygniete"
    assert wynik.zamknieta is False
    assert str(kod) in wynik.powod
    assert len(zapytania) == 1
    proba = conn.execute("SELECT zakonczono_ts FROM proba_wysylki_ksef WHERE id = ?", (proba_id,)).fetchone()
    assert proba[0] is None
    assert (
        conn.execute(
            "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja LIKE 'faktura_proba_rozstrzygnieta%'"
        ).fetchone()[0]
        == 0
    )
    with pytest.raises(KsefError):
        faktury_wystaw.wystaw(
            cfg,
            conn,
            zbuduj_dane=_zbuduj_dane,
            rok=2026,
            nabywca_nip="1111111111",
            tryb="online",
            srodowisko="test",
        )


def test_swieza_proba_nie_zostaje_uznana_za_niedoszla(cfg, conn, monkeypatch):
    """Karencja: brak faktury w metadanych minutę po wysyłce znaczy
    „jeszcze nie widać", nie „nie ma"."""
    proba_id = _przerwij_wysylke_online(cfg, conn, monkeypatch)

    with _klient_metadanych([]) as klient:
        wynik = ksef_rozstrzygnij.rozstrzygnij(cfg, conn, proba_id, http=klient)

    assert wynik.wynik == "nierozstrzygniete"
    conn.row_factory = sqlite3.Row
    proba = conn.execute(
        "SELECT zakonczono_ts FROM proba_wysylki_ksef WHERE id = ?", (proba_id,)
    ).fetchone()
    assert proba["zakonczono_ts"] is None
    # Powód musi być o karencji. Wyjątek z atrapy zapytania też dawałby „nierozstrzygniete”, więc
    # sprawdzamy, że zapytanie przeszło i że nie wpadło w gałąź „nie odpowiedział”.
    assert "nie minęło 30 minut" in wynik.powod
    assert "nie odpowiedział" not in wynik.powod


@pytest.mark.parametrize(
    "przesuniecie, wynik_oczekiwany, fragment_powodu",
    [
        (timedelta(minutes=29, seconds=59), "nierozstrzygniete", "nie minęło 30 minut"),
        (timedelta(minutes=30), "nie_doszla", "wysyłka nie doszła"),
    ],
)
def test_karencja_rozstrzygania_ma_granice_30_minut(
    cfg, conn, monkeypatch, przesuniecie, wynik_oczekiwany, fragment_powodu
):
    """C322#2. Karencja trwa 30 minut: 29 min 59 s to jeszcze „nie wiadomo” z powodem o karencji, 30 min to już
    „nie doszła”. Czas idzie parametrem `teraz`, bo próba ma `rozpoczeto_ts` z zegara przy wysyłce. Zapytanie
    o metadane idzie przed karencją, więc musi zostać wysłane (licznik) i nie może wpaść w „nie odpowiedział”."""
    proba_id = _przerwij_wysylke_online(cfg, conn, monkeypatch)
    conn.row_factory = sqlite3.Row
    rozpoczeto = datetime.fromisoformat(
        conn.execute("SELECT rozpoczeto_ts FROM proba_wysylki_ksef WHERE id = ?", (proba_id,)).fetchone()[
            "rozpoczeto_ts"
        ].replace("Z", "+00:00")
    )
    if rozpoczeto.tzinfo is None:
        rozpoczeto = rozpoczeto.replace(tzinfo=timezone.utc)
    zapytania: list[str] = []

    def bez_faktur(request: httpx.Request) -> httpx.Response:
        zapytania.append(request.url.path)
        return httpx.Response(200, json={"invoices": [], "hasMore": False})

    with httpx.Client(transport=httpx.MockTransport(bez_faktur)) as klient:
        wynik = ksef_rozstrzygnij.rozstrzygnij(
            cfg, conn, proba_id, http=klient, teraz=rozpoczeto + przesuniecie
        )

    assert len(zapytania) == 1 and zapytania[0].endswith("/invoices/query/metadata")
    assert wynik.wynik == wynik_oczekiwany
    assert fragment_powodu in wynik.powod
    assert "nie odpowiedział" not in wynik.powod


def test_cudza_faktura_o_tym_samym_numerze_nie_jest_naszym_dowodem(
    cfg, conn, monkeypatch
):
    """Środowisko testowe KSeF nie jest odizolowane między integratorami —
    sam numer własny faktury nie wystarczy, jeżeli NIP sprzedawcy jest
    cudzy."""
    proba_id = _przerwij_wysylke_online(cfg, conn, monkeypatch)
    _cofnij_probe(conn, proba_id, godzin=2)

    with _klient_metadanych(
        [
            {
                "invoiceNumber": "FV/2026/1",
                "ksefNumber": "CUDZY-0001",
                "seller": {"nip": "9999999999"},
            }
        ]
    ) as klient:
        wynik = ksef_rozstrzygnij.rozstrzygnij(cfg, conn, proba_id, http=klient)

    assert wynik.wynik == "nie_doszla"
    conn.row_factory = sqlite3.Row
    faktura = conn.execute(
        "SELECT nr_ksef FROM faktura_sprzedazy WHERE id = ?", (wynik.faktura_id,)
    ).fetchone()
    assert faktura["nr_ksef"] is None

def test_reczne_rozstrzygniecie_wymaga_potwierdzenia_i_uzasadnienia(
    cfg, conn, monkeypatch
):
    proba_id = _przerwij_wysylke_online(cfg, conn, monkeypatch)

    with pytest.raises(ksef_rozstrzygnij.KsefError, match="potwierdzenia"):
        ksef_rozstrzygnij.rozstrzygnij_recznie(
            conn, proba_id, doszla=True, nr_ksef="X", uzasadnienie="sprawdziłem"
        )
    with pytest.raises(ksef_rozstrzygnij.KsefError, match="uzasadnienia"):
        ksef_rozstrzygnij.rozstrzygnij_recznie(
            conn,
            proba_id,
            doszla=True,
            nr_ksef="X",
            uzasadnienie="   ",
            potwierdzono=True,
        )
    with pytest.raises(ksef_rozstrzygnij.KsefError, match="numeru KSeF"):
        ksef_rozstrzygnij.rozstrzygnij_recznie(
            conn,
            proba_id,
            doszla=True,
            uzasadnienie="widziałem w aplikacji KSeF",
            potwierdzono=True,
        )

    conn.row_factory = sqlite3.Row
    proba = conn.execute(
        "SELECT zakonczono_ts FROM proba_wysylki_ksef WHERE id = ?", (proba_id,)
    ).fetchone()
    assert proba["zakonczono_ts"] is None

def test_reczne_rozstrzygniecie_jest_w_dzienniku_odrozniane_od_automatycznego(
    cfg, conn, monkeypatch
):
    proba_id = _przerwij_wysylke_online(cfg, conn, monkeypatch)

    wynik = ksef_rozstrzygnij.rozstrzygnij_recznie(
        conn,
        proba_id,
        doszla=True,
        nr_ksef=_KSEF_NUMBER,
        uzasadnienie="Sprawdziłem w aplikacji KSeF 27.08.2026, faktura widoczna.",
        potwierdzono=True,
    )
    assert wynik.wynik == "doszla"
    assert wynik.reczne is True

    conn.row_factory = sqlite3.Row
    faktura = conn.execute(
        "SELECT status, nr_ksef FROM faktura_sprzedazy WHERE id = ?",
        (wynik.faktura_id,),
    ).fetchone()
    assert faktura["status"] == "przyjeta"
    assert faktura["nr_ksef"] == _KSEF_NUMBER

    wpisy = conn.execute(
        "SELECT operacja, dane_po FROM dziennik_zdarzen WHERE operacja LIKE "
        "'faktura_proba_rozstrzygnieta%'"
    ).fetchall()
    assert len(wpisy) == 1
    assert wpisy[0]["operacja"] == "faktura_proba_rozstrzygnieta_recznie"
    assert '"sposob": "reczny"' in wpisy[0]["dane_po"]
    assert "aplikacji KSeF 27.08.2026" in wpisy[0]["dane_po"]

def test_zamknietej_proby_nie_da_sie_rozstrzygnac_drugi_raz(cfg, conn, monkeypatch):
    proba_id = _przerwij_wysylke_online(cfg, conn, monkeypatch)
    ksef_rozstrzygnij.rozstrzygnij_recznie(
        conn,
        proba_id,
        doszla=False,
        uzasadnienie="Nie ma jej w KSeF.",
        potwierdzono=True,
    )
    with pytest.raises(ksef_rozstrzygnij.KsefError, match="już"):
        ksef_rozstrzygnij.rozstrzygnij_recznie(
            conn,
            proba_id,
            doszla=False,
            uzasadnienie="jeszcze raz",
            potwierdzono=True,
        )

def test_recznie_nie_doszla_z_numerem_ksef_jest_odmowa(cfg, conn, monkeypatch):
    """C159#6: `--nie-doszla --nr-ksef X` to sprzeczne dane. Przed poprawką numer był cicho pomijany, próba
    zamykała się jako „nie doszła” i ponowna wysyłka dawała drugą fakturę w KSeF. Teraz odmowa i próba
    zostaje otwarta. Kwota nie dotyczy."""
    proba_id = _przerwij_wysylke_online(cfg, conn, monkeypatch)

    with pytest.raises(ksef_rozstrzygnij.KsefError, match="NIE doszła"):
        ksef_rozstrzygnij.rozstrzygnij_recznie(
            conn,
            proba_id,
            doszla=False,
            nr_ksef=_KSEF_NUMBER,
            uzasadnienie="Sprawdziłem w aplikacji KSeF.",
            potwierdzono=True,
        )

    conn.row_factory = sqlite3.Row
    proba = conn.execute(
        "SELECT zakonczono_ts FROM proba_wysylki_ksef WHERE id = ?", (proba_id,)
    ).fetchone()
    assert proba["zakonczono_ts"] is None


def test_przerwana_dosylka_nie_wysyla_faktury_drugi_raz(cfg, conn, monkeypatch):
    """Usterka, przez którą zabezpieczenie z migracji 0014 nie działało na
    ścieżce offline24: dosyłka wstawiała nowy wiersz próby i wysyłała, nie
    patrząc na poprzednią."""
    with httpx.Client(transport=httpx.MockTransport(_mock_biala_lista_handler)) as klient_bl:
        wynik = faktury_wystaw.wystaw(
            cfg,
            conn,
            zbuduj_dane=_zbuduj_dane,
            rok=2026,
            nabywca_nip="1111111111",
            tryb="offline",
            http=klient_bl,
        )
    assert wynik.status == "offline"

    def padnij(*a, **k):
        raise httpx.ReadTimeout("połączenie zerwane w trakcie dosyłki")

    monkeypatch.setattr(
        ksef_dosylka.ksef_auth, "uwierzytelnij", lambda *a, **k: _SesjaMock()
    )
    monkeypatch.setattr(ksef_dosylka.ksef_wyslij, "wyslij_fakture", atrapa_wysylki(padnij))
    with pytest.raises(httpx.ReadTimeout):
        ksef_dosylka.dosylka(cfg, conn, srodowisko="test")

    conn.row_factory = sqlite3.Row
    proby = conn.execute("SELECT * FROM proba_wysylki_ksef").fetchall()
    assert len(proby) == 1
    assert proby[0]["zakonczono_ts"] is None

    # Druga dosyłka nie ma prawa ruszyć do sieci ANI dołożyć drugiej próby.
    monkeypatch.setattr(
        ksef_dosylka.ksef_auth,
        "uwierzytelnij",
        lambda *a, **k: pytest.fail("dosyłka nie miała prawa się uwierzytelnić"),
    )
    monkeypatch.setattr(
        ksef_dosylka.ksef_wyslij,
        "wyslij_fakture",
        atrapa_wysylki(lambda *a, **k: pytest.fail("dosyłka nie miała prawa wysłać faktury drugi raz")),
    )
    with pytest.raises(ksef_proba.KsefError) as e:
        ksef_dosylka.dosylka(cfg, conn, srodowisko="test")
    assert "FV/2026/1" in str(e.value)
    assert "duplikat" in str(e.value)
    assert "ksef rozstrzygnij" in str(e.value)

    assert len(conn.execute("SELECT * FROM proba_wysylki_ksef").fetchall()) == 1

def test_rozstrzygnieta_dosylka_offline_wraca_do_kolejki(cfg, conn, monkeypatch):
    """Po rozstrzygnięciu „nie doszła" faktura offline znów jest widoczna
    dla dosyłki — status 'offline' zostaje nietknięty."""
    with httpx.Client(transport=httpx.MockTransport(_mock_biala_lista_handler)) as klient_bl:
        faktury_wystaw.wystaw(
            cfg,
            conn,
            zbuduj_dane=_zbuduj_dane,
            rok=2026,
            nabywca_nip="1111111111",
            tryb="offline",
            http=klient_bl,
        )
    monkeypatch.setattr(
        ksef_dosylka.ksef_auth, "uwierzytelnij", lambda *a, **k: _SesjaMock()
    )
    monkeypatch.setattr(
        ksef_dosylka.ksef_wyslij,
        "wyslij_fakture",
        atrapa_wysylki(lambda *a, **k: (_ for _ in ()).throw(httpx.ReadTimeout("zerwane"))),
    )
    with pytest.raises(httpx.ReadTimeout):
        ksef_dosylka.dosylka(cfg, conn, srodowisko="test")

    conn.row_factory = sqlite3.Row
    proba_id = int(
        conn.execute(
            "SELECT id FROM proba_wysylki_ksef WHERE zakonczono_ts IS NULL"
        ).fetchone()["id"]
    )
    _cofnij_probe(conn, proba_id, godzin=2)

    with _klient_metadanych([]) as klient:
        wynik = ksef_rozstrzygnij.rozstrzygnij(cfg, conn, proba_id, http=klient)
    assert wynik.wynik == "nie_doszla"

    status = conn.execute(
        "SELECT status FROM faktura_sprzedazy WHERE id = ?", (wynik.faktura_id,)
    ).fetchone()["status"]
    assert status == "offline"
    assert ksef_dosylka._faktury_offline(conn)

def test_wiele_dopasowan_w_ksef_daje_nierozstrzygniete(cfg, conn, monkeypatch):
    """Dwa wpisy w metadanych KSeF o tym samym numerze własnym i naszym
    NIP-ie sprzedawcy wyglądają na duplikat w rejestrze krajowym.
    `_dopasuj` kiedyś po cichu brał pierwszy z brzegu — to ukrywałoby
    dokładnie ten duplikat, przed którym broni migracja 0014. Teraz
    więcej niż jedno dopasowanie musi dać `nierozstrzygniete`, nigdy
    ciche wybranie jednego z nich."""
    proba_id = _przerwij_wysylke_online(cfg, conn, monkeypatch)

    with _klient_metadanych(
        [
            {
                "invoiceNumber": "FV/2026/1",
                "ksefNumber": "KSEF-DUP-1",
                "seller": {"nip": _NASZ_NIP}, "invoiceHash": _skrot_faktury(conn),
            },
            {
                "invoiceNumber": "FV/2026/1",
                "ksefNumber": "KSEF-DUP-2",
                "seller": {"nip": _NASZ_NIP}, "invoiceHash": _skrot_faktury(conn),
            },
        ]
    ) as klient:
        wynik = ksef_rozstrzygnij.rozstrzygnij(cfg, conn, proba_id, http=klient)

    assert wynik.wynik == "nierozstrzygniete"
    assert "KSEF-DUP-1" in wynik.powod
    assert "KSEF-DUP-2" in wynik.powod
    assert "duplikat" in wynik.powod

    conn.row_factory = sqlite3.Row
    proba = conn.execute(
        "SELECT zakonczono_ts, nr_ksef FROM proba_wysylki_ksef WHERE id = ?", (proba_id,)
    ).fetchone()
    assert proba["zakonczono_ts"] is None
    assert proba["nr_ksef"] is None
    faktura = conn.execute(
        "SELECT nr_ksef FROM faktura_sprzedazy WHERE id = ?", (wynik.faktura_id,)
    ).fetchone()
    assert faktura["nr_ksef"] is None

def test_zapytaj_o_nasze_faktury_scala_wyniki_z_wielu_stron(cfg, conn, monkeypatch):
    """`_zapytaj_o_nasze_faktury` musi przejść WSZYSTKIE strony
    (`hasMore`), nie tylko pierwszą — inaczej faktura widoczna dopiero na
    drugiej stronie odpowiedzi KSeF zostałaby uznana za nieznaną, co przy
    rozstrzyganiu (po upływie karencji) kończyłoby się fałszywym „nie
    doszła" — a to duplikat w rejestrze krajowym przy ponownej wysyłce."""
    proba_id = _przerwij_wysylke_online(cfg, conn, monkeypatch)

    offsety: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/invoices/query/metadata"):
            offset = int(request.url.params["pageOffset"])
            offsety.append(offset)
            if offset == 0:
                # Strona 1: sama obca faktura, `hasMore=True` — nasza jest
                # dopiero na drugiej stronie.
                return httpx.Response(
                    200,
                    json={
                        "invoices": [
                            {
                                "invoiceNumber": "FV/INNA/1",
                                "ksefNumber": "KSEF-INNA",
                                "seller": {"nip": _NASZ_NIP}, "invoiceHash": _skrot_faktury(conn),
                            }
                        ],
                        "hasMore": True,
                    },
                )
            return httpx.Response(
                200,
                json={
                    "invoices": [
                        {
                            "invoiceNumber": "FV/2026/1",
                            "ksefNumber": _KSEF_NUMBER,
                            "seller": {"nip": _NASZ_NIP}, "invoiceHash": _skrot_faktury(conn),
                        }
                    ],
                    "hasMore": False,
                },
            )
        raise AssertionError(
            f"Rozstrzyganie nie miało prawa wysłać {request.method} {request.url.path}"
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as klient:
        wynik = ksef_rozstrzygnij.rozstrzygnij(cfg, conn, proba_id, http=klient)

    assert offsety == [0, 1], "Druga strona odpowiedzi nie została w ogóle poproszona"
    assert wynik.wynik == "doszla"
    assert wynik.nr_ksef == _KSEF_NUMBER

def test_druga_otwarta_proba_z_innym_numerem_ksef_jest_odrzucana(cfg, conn, monkeypatch):
    """Dwie otwarte próby na JEDNĄ fakturę nie powinny się zdarzyć przy
    normalnej pracy (`odmow_gdy_otwarta` blokuje drugą wysyłkę, dopóki
    pierwsza próba nie jest zamknięta) — ale ta baza już raz widziała
    samodzielny SQL i ręczne stany, więc nie jest to czysto teoretyczne.
    Rozstrzygnięcie pierwszej próby zapisuje numer KSeF; rozstrzygnięcie
    DRUGIEJ, gdyby chciało zapisać INNY numer, musi zostać odrzucone —
    cichy nadpis jednego numeru KSeF drugim jest dokładnie ryzykiem,
    przed którym broni migracja 0014 (dwie „prawdziwe" wysyłki tej samej
    faktury nie mogą się złożyć w jeden cichy zapis)."""
    proba_a = _przerwij_wysylke_online(cfg, conn, monkeypatch)
    conn.row_factory = sqlite3.Row
    faktura_id = conn.execute(
        "SELECT faktura_id FROM proba_wysylki_ksef WHERE id = ?", (proba_a,)
    ).fetchone()["faktura_id"]

    wynik_a = ksef_rozstrzygnij.rozstrzygnij_recznie(
        conn,
        proba_a,
        doszla=True,
        nr_ksef="1122003017-20260701-0A1B2C3D4E5F-BD",
        uzasadnienie="Sprawdziłem w aplikacji KSeF, zakładka Wystawione.",
        potwierdzono=True,
    )
    assert wynik_a.wynik == "doszla"

    # Druga, ANOMALNA otwarta próba na TĘ SAMĄ fakturę — wstawiona wprost
    # SQL-em, bo `odmow_gdy_otwarta` nie dopuściłaby do tego przy zwykłym
    # wywołaniu `faktury.wystaw`/`ksef.dosylka`.
    kursor = conn.execute(
        "INSERT INTO proba_wysylki_ksef (faktura_id, srodowisko) VALUES (?, 'test')",
        (faktura_id,),
    )
    conn.commit()
    proba_b = int(kursor.lastrowid)

    with pytest.raises(
        ksef_rozstrzygnij.KsefError, match="już zapisany numer KSeF"
    ):
        ksef_rozstrzygnij.rozstrzygnij_recznie(
            conn,
            proba_b,
            doszla=True,
            nr_ksef="1122003017-20260701-0A1B2C3D4E60-C7",
            uzasadnienie="Sprawdziłem w aplikacji KSeF, inny numer widoczny.",
            potwierdzono=True,
        )

    # Odmowa nie mogła nic zmienić: próba B nadal otwarta, faktura nadal
    # z numerem z próby A.
    proba_b_wiersz = conn.execute(
        "SELECT zakonczono_ts FROM proba_wysylki_ksef WHERE id = ?", (proba_b,)
    ).fetchone()
    assert proba_b_wiersz["zakonczono_ts"] is None
    faktura = conn.execute(
        "SELECT nr_ksef FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)
    ).fetchone()
    assert faktura["nr_ksef"] == "1122003017-20260701-0A1B2C3D4E5F-BD"

def test_druga_otwarta_proba_z_tym_samym_numerem_ksef_jest_idempotentna(
    cfg, conn, monkeypatch
):
    """Kontrast z testem wyżej: gdy druga próba potwierdza TEN SAM numer
    KSeF (bo to naprawdę ta sama faktura, tylko dwie próby ją opisują —
    np. rozstrzygana ręcznie dwa razy przez pomyłkę), zapis jest
    dozwolony. To nie jest konflikt, tylko powtórzenie tej samej
    prawdy — straż ma łapać ROZBIEŻNOŚĆ, nie każdy drugi zapis."""
    proba_a = _przerwij_wysylke_online(cfg, conn, monkeypatch)
    conn.row_factory = sqlite3.Row
    faktura_id = conn.execute(
        "SELECT faktura_id FROM proba_wysylki_ksef WHERE id = ?", (proba_a,)
    ).fetchone()["faktura_id"]

    ksef_rozstrzygnij.rozstrzygnij_recznie(
        conn,
        proba_a,
        doszla=True,
        nr_ksef="1122003017-20260701-0A1B2C3D4E5F-BD",
        uzasadnienie="Sprawdziłem w aplikacji KSeF.",
        potwierdzono=True,
    )

    kursor = conn.execute(
        "INSERT INTO proba_wysylki_ksef (faktura_id, srodowisko) VALUES (?, 'test')",
        (faktura_id,),
    )
    conn.commit()
    proba_b = int(kursor.lastrowid)

    wynik_b = ksef_rozstrzygnij.rozstrzygnij_recznie(
        conn,
        proba_b,
        doszla=True,
        nr_ksef="1122003017-20260701-0A1B2C3D4E5F-BD",
        uzasadnienie="Sprawdziłem jeszcze raz, ten sam numer.",
        potwierdzono=True,
    )
    assert wynik_b.wynik == "doszla"
    proba_b_wiersz = conn.execute(
        "SELECT zakonczono_ts FROM proba_wysylki_ksef WHERE id = ?", (proba_b,)
    ).fetchone()
    assert proba_b_wiersz["zakonczono_ts"] is not None

def test_zapytanie_o_status_uzywa_datetype_invoicing_i_okna_48h(
    cfg, conn, monkeypatch
):
    """Treść zapytania `/invoices/query/metadata`, nie tylko `subjectType`
    (to jedyne, co sprawdza `_klient_metadanych` w testach wyżej).
    Złamanie KTÓREJKOLWIEK z tych dwóch własności grozi fałszywym
    `nie_doszla` — czyli duplikatem w rejestrze krajowym (patrz docstring
    modułu i komentarz nad `_OKNO_MARGINES`):

    1. `dateType` musi być `"Invoicing"` (data przyjęcia dokumentu), nie
       inna data z metadanych — świeżo przyjęta faktura mogłaby inaczej
       nie wystąpić wcale w wynikach.
    2. Okno `dateRange.from`/`dateRange.to` musi być dokładnie ±48 h
       wokół `rozpoczeto_ts` TEJ próby — węższe okno grozi „nie znalazłem"
       przy zwykłym rozjeździe zegarów albo opóźnieniu KSeF.
    """
    proba_id = _przerwij_wysylke_online(cfg, conn, monkeypatch)

    conn.row_factory = sqlite3.Row
    rozpoczeto_ts = conn.execute(
        "SELECT rozpoczeto_ts FROM proba_wysylki_ksef WHERE id = ?", (proba_id,)
    ).fetchone()["rozpoczeto_ts"]
    rozpoczeto = datetime.fromisoformat(rozpoczeto_ts.replace("Z", "+00:00"))
    if rozpoczeto.tzinfo is None:
        rozpoczeto = rozpoczeto.replace(tzinfo=timezone.utc)

    ciala: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/invoices/query/metadata"), (
            f"Rozstrzyganie nie miało prawa wysłać {request.method} "
            f"{request.url.path}"
        )
        ciala.append(json.loads(request.read()))
        return httpx.Response(200, json={"invoices": [], "hasMore": False})

    with httpx.Client(transport=httpx.MockTransport(handler)) as klient:
        ksef_rozstrzygnij.rozstrzygnij(cfg, conn, proba_id, http=klient)

    assert len(ciala) == 1, "Oczekiwano dokładnie jednego zapytania o metadane"
    cialo = ciala[0]

    assert cialo["dateRange"]["dateType"] == "Invoicing", (
        "Zapytanie o status musi filtrować po dacie przyjęcia dokumentu "
        "(dateType='Invoicing'), nie po innej dacie z metadanych — "
        f"było: {cialo['dateRange'].get('dateType')!r}."
    )

    okno_od = datetime.fromisoformat(cialo["dateRange"]["from"])
    if okno_od.tzinfo is None:
        okno_od = okno_od.replace(tzinfo=timezone.utc)
    okno_do = datetime.fromisoformat(cialo["dateRange"]["to"])
    if okno_do.tzinfo is None:
        okno_do = okno_do.replace(tzinfo=timezone.utc)

    assert okno_od == rozpoczeto - timedelta(hours=48), (
        f"Dolna granica okna to {okno_od}, a powinna być dokładnie 48 h "
        f"PRZED rozpoczęciem próby ({rozpoczeto})."
    )
    assert okno_do == rozpoczeto + timedelta(hours=48), (
        f"Górna granica okna to {okno_do}, a powinna być dokładnie 48 h "
        f"PO rozpoczęciu próby ({rozpoczeto})."
    )

def test_zapytanie_o_status_idzie_na_srodowisko_z_proby_nie_z_konfiguracji(
    tmp_path, conn, monkeypatch
):
    """Środowisko zapytania ma iść z WIERSZA PRÓBY, nie z bieżącej
    konfiguracji (`docstring rozstrzygnij`: „Środowisko bierze się z
    WIERSZA PRÓBY, nie z konfiguracji ani z parametru"). Próba tu jest
    zapisana z `srodowisko='prod'`, a `cfg.ksef.srodowisko_domyslne` w tym
    teście wskazuje `'test'` — gdyby rozstrzyganie pytało środowisko
    domyślne zamiast środowiska próby, poszłoby na ZŁY host: fałszywe
    „nie doszła" na fakturze, która naprawdę czeka w 'prod', to duplikat
    w rejestrze krajowym po ponownej wysyłce."""
    cfg = Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": _NASZ_NIP, "nazwa": "kowalski.example Jan Kowalski"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {"biezace": "biezace"},
            "sekrety": {"zrodlo": "dpapi", "katalog": str(tmp_path / "sekrety-nieistniejace")},
            "ksef": {
                "srodowisko_domyslne": "test",
                "srodowiska": {
                    "test": {"base_url": "https://mock-ksef.test/api/v2"},
                    "prod": {"base_url": "https://mock-ksef.prod/api/v2"},
                },
            },
            "podatki": {"nip_pracodawcow": []},
        },
    )
    proba_id = _przerwij_wysylke_online(cfg, conn, monkeypatch)
    _cofnij_probe(conn, proba_id, godzin=2)

    # Próba wyszła na 'test' (tak wysyła `_przerwij_wysylke_online`);
    # podmieniamy ją wprost w bazie na 'prod' — dokładnie sytuacja, którą
    # opisuje docstring `rozstrzygnij`: środowisko z wiersza próby może
    # różnić się od `srodowisko_domyslne` bieżącej konfiguracji.
    conn.execute(
        "UPDATE proba_wysylki_ksef SET srodowisko = 'prod' WHERE id = ?",
        (proba_id,),
    )
    conn.commit()

    # Uwierzytelnienie ma własne testy (`test_ksef_auth.py`) i własną
    # ścieżkę błędu dla środowisk bez skonfigurowanego certyfikatu — tu
    # obchodzimy je sesją-atrapą, żeby jedynym żądaniem HTTP zostało
    # zapytanie o metadane, którego host sprawdzamy.
    monkeypatch.setattr(
        ksef_rozstrzygnij.auth, "uwierzytelnij", lambda *a, **k: _SesjaMock()
    )

    zapytane_url: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        zapytane_url.append(str(request.url))
        assert request.url.path.endswith("/invoices/query/metadata"), (
            f"Rozstrzyganie nie miało prawa wysłać {request.method} "
            f"{request.url.path}"
        )
        return httpx.Response(200, json={"invoices": [], "hasMore": False})

    with httpx.Client(transport=httpx.MockTransport(handler)) as klient:
        wynik = ksef_rozstrzygnij.rozstrzygnij(cfg, conn, proba_id, http=klient)

    assert zapytane_url, "Zapytanie o metadane w ogóle nie zostało wysłane"
    assert all(
        url.startswith("https://mock-ksef.prod/api/v2") for url in zapytane_url
    ), (
        f"Zapytanie(a) poszły na {zapytane_url}, a powinny pójść na host "
        "środowiska 'prod' zapisany w wierszu próby — NIE na 'test' z "
        "cfg.ksef.srodowisko_domyslne."
    )
    assert "prod" in wynik.powod

_NR_Z_SESJI = "1122003017-20260825-967E7C800000-E0"
_SESJA_WYSLANEJ = "SESJA-WYSLANA-1"


def _wyslana_bez_numeru(cfg, conn, monkeypatch) -> None:
    """Faktura FV/2026/1 po wysyłce, której KSeF nie potwierdził numerem: status `wyslana` i zapisana sesja.
    Stan ustawiony wprost po przerwanej wysyłce (próba zostaje otwarta), bo sprawdzamy tylko uzupełnienie z sesji."""
    proba_id = _przerwij_wysylke_online(cfg, conn, monkeypatch)
    conn.execute(
        "UPDATE faktura_sprzedazy SET status = 'wyslana', ksef_session_ref = ? "
        "WHERE id = (SELECT faktura_id FROM proba_wysylki_ksef WHERE id = ?)",
        (_SESJA_WYSLANEJ, proba_id),
    )


def _klient_sesji(faktury_w_sesji: list[dict]) -> httpx.Client:
    """Mock KSeF tylko dla listy faktur sesji wysyłkowej; każde inne żądanie wywala test."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith(f"/sessions/{_SESJA_WYSLANEJ}/invoices"):
            return httpx.Response(200, json={"invoices": faktury_w_sesji})
        raise AssertionError(f"Uzupełnienie z sesji nie miało prawa wysłać {request.method} {request.url.path}")

    return httpx.Client(transport=httpx.MockTransport(handler))


def _pull_bez_nowych_faktur(monkeypatch) -> None:
    """Pobieranie zakupów zastąpione pustym wynikiem: tu testujemy tylko uzupełnienie numerów sprzedaży."""
    monkeypatch.setattr(
        ksef_pull,
        "pull",
        lambda *a, **k: ksef_pull.WynikPull(
            srodowisko="test",
            okno_od=datetime(2026, 8, 1, tzinfo=timezone.utc),
            okno_do=datetime(2026, 8, 26, tzinfo=timezone.utc),
        ),
    )


def test_pobranie_uzupelnia_numer_ksef_faktury_wyslanej_z_sesji(cfg, conn, monkeypatch, kontekst):
    """Pobranie z KSeF domyka fakturę `wyslana`: sesja ma jedną fakturę o skrócie naszego XML, więc KSeF potwierdził
    numer `_NR_Z_SESJI`. Wynik: status `przyjeta`, numer w fakturze i w wyniku pobrania. Przed poprawką pobranie nie
    dotykało faktur sprzedaży, więc status zostawał `wyslana`."""
    _wyslana_bez_numeru(cfg, conn, monkeypatch)
    monkeypatch.setattr(ksef_auth, "uwierzytelnij", lambda *a, **k: _SesjaMock())
    _pull_bez_nowych_faktur(monkeypatch)

    with _klient_sesji([{"ksefNumber": _NR_Z_SESJI, "invoiceHash": _skrot_faktury(conn)}]) as klient:
        wynik = uslugi_ksef.pull_i_zapisz(cfg, conn, kontekst=kontekst, http=klient)

    # Numer z sesji jest zapisany, ale faktura nie ma wpisu w KPiR (fixture nie księguje przychodu, tak jak stan po
    # przerwanej wysyłce). Program to zgłasza zdaniem z `opis_ksiegi_po_doszlej`, a nie cichym pominięciem.
    assert wynik.numery_uzupelnione == [f"FV/2026/1: {_NR_Z_SESJI}"]
    assert len(wynik.numery_bledy) == 1
    assert wynik.numery_bledy[0].startswith("FV/2026/1: numer KSeF wpisany. ")
    assert "NIE MA w KPiR" in wynik.numery_bledy[0]
    assert wynik.numery_bledy[0].endswith("Dopiero wtedy sprawa jest załatwiona.")
    status, nr_ksef = conn.execute(
        "SELECT status, nr_ksef FROM faktura_sprzedazy WHERE numer = 'FV/2026/1'"
    ).fetchone()
    assert (status, nr_ksef) == ("przyjeta", _NR_Z_SESJI)


def test_pobranie_nie_wybiera_numeru_gdy_sesja_ma_dwa_dopasowania(cfg, conn, monkeypatch, kontekst):
    """Dwie pozycje sesji o skrócie naszego XML i dwóch różnych numerach: dopasowanie nie jest jednoznaczne, więc
    program nie wybiera żadnego. Faktura zostaje `wyslana` bez numeru, a wynik pokazuje, czego nie rozstrzygnął."""
    _wyslana_bez_numeru(cfg, conn, monkeypatch)
    monkeypatch.setattr(ksef_auth, "uwierzytelnij", lambda *a, **k: _SesjaMock())
    _pull_bez_nowych_faktur(monkeypatch)
    skrot = _skrot_faktury(conn)

    with _klient_sesji(
        [
            {"ksefNumber": "1122003017-20260825-967E7C800000-E0", "invoiceHash": skrot},
            {"ksefNumber": "1122003017-20260825-967E7C800000-F1", "invoiceHash": skrot},
        ]
    ) as klient:
        wynik = uslugi_ksef.pull_i_zapisz(cfg, conn, kontekst=kontekst, http=klient)

    assert wynik.numery_uzupelnione == []
    assert len(wynik.numery_bledy) == 1
    assert "FV/2026/1" in wynik.numery_bledy[0]
    assert "jednoznacznie" in wynik.numery_bledy[0]
    status, nr_ksef = conn.execute(
        "SELECT status, nr_ksef FROM faktura_sprzedazy WHERE numer = 'FV/2026/1'"
    ).fetchone()
    assert (status, nr_ksef) == ("wyslana", None)


def test_pobranie_nie_zgaduje_numeru_z_cudzej_pozycji_sesji(cfg, conn, monkeypatch, kontekst):
    """Sesja ma jedną pozycję, ale o innym skrócie (cudza faktura). Dawny wybór pierwszej pozycji wpisałby jej numer
    naszej faktury. Teraz numer nie pasuje do skrótu XML, więc faktura zostaje `wyslana` bez numeru."""
    _wyslana_bez_numeru(cfg, conn, monkeypatch)
    monkeypatch.setattr(ksef_auth, "uwierzytelnij", lambda *a, **k: _SesjaMock())
    _pull_bez_nowych_faktur(monkeypatch)

    with _klient_sesji(
        [{"ksefNumber": "1111111111-20260825-000000000000-C3", "invoiceHash": "SKROT-CUDZEJ-FAKTURY"}]
    ) as klient:
        wynik = uslugi_ksef.pull_i_zapisz(cfg, conn, kontekst=kontekst, http=klient)

    assert wynik.numery_uzupelnione == []
    assert len(wynik.numery_bledy) == 1
    status, nr_ksef = conn.execute(
        "SELECT status, nr_ksef FROM faktura_sprzedazy WHERE numer = 'FV/2026/1'"
    ).fetchone()
    assert (status, nr_ksef) == ("wyslana", None)


def test_blad_uwierzytelnienia_przy_uzupelnieniu_nie_przerywa_pobrania(cfg, conn, monkeypatch, kontekst):
    """Logowanie do KSeF pada przy uzupełnianiu numeru: błąd trafia do `numery_bledy` z numerem faktury, a pobranie
    nie rzuca wyjątkiem. Faktura zostaje `wyslana` i da się ją uzupełnić przy następnym pobraniu."""
    _wyslana_bez_numeru(cfg, conn, monkeypatch)

    def logowanie_pada(*a, **k):
        raise KsefError("KSeF nie odpowiada na logowanie", kod="ksef.auth")

    monkeypatch.setattr(ksef_auth, "uwierzytelnij", logowanie_pada)
    _pull_bez_nowych_faktur(monkeypatch)

    with _klient_sesji([]) as klient:
        wynik = uslugi_ksef.pull_i_zapisz(cfg, conn, kontekst=kontekst, http=klient)

    assert wynik.numery_uzupelnione == []
    assert len(wynik.numery_bledy) == 1
    assert wynik.numery_bledy[0].startswith("FV/2026/1: ")
    status, nr_ksef = conn.execute(
        "SELECT status, nr_ksef FROM faktura_sprzedazy WHERE numer = 'FV/2026/1'"
    ).fetchone()
    assert (status, nr_ksef) == ("wyslana", None)


def test_brama_uslug_domyka_ksiege_tak_samo_jak_dosylka(cfg, conn, monkeypatch, kontekst):
    """Rozstrzygnięcie „doszła" ma dla księgi ten sam skutek co udana
    dosyłka: numer KSeF idzie do kolumny 3 KPIR. Tutaj wpisu KPIR nie ma
    (faktura nie została jeszcze zaksięgowana), więc brama musi to
    POWIEDZIEĆ, a nie przemilczeć."""
    from eliczydlo.uslugi import ksef as uslugi_ksef

    proba_id = _przerwij_wysylke_online(cfg, conn, monkeypatch)
    assert len(uslugi_ksef.otwarte_proby(conn)) == 1

    with _klient_metadanych(
        [
            {
                "invoiceNumber": "FV/2026/1",
                "ksefNumber": _KSEF_NUMBER,
                "seller": {"nip": _NASZ_NIP}, "invoiceHash": _skrot_faktury(conn),
            }
        ]
    ) as klient:
        wynik = uslugi_ksef.rozstrzygnij_probe(cfg, conn, proba_id, http=klient, kontekst=kontekst)

    assert wynik.rozstrzygniecie.wynik == "doszla"
    assert wynik.kpir.brak_wpisu_kpir is True
    assert wynik.kpir.uzupelniono_teraz is False
    assert uslugi_ksef.otwarte_proby(conn) == []

def test_rozstrzygniecie_doszlej_faktury_ryczaltowca_nie_alarmuje_brakiem_kpir(cfg, conn, monkeypatch, kontekst):
    """Faktura podatnika na ryczałcie, która doszła po przerwanej wysyłce, nie ma wpisu KPiR z założenia: ryczałt KPiR
    nie prowadzi, a przychód idzie do ewidencji. Ta sama faktura na skali dostaje `brak_wpisu_kpir=True`, bo
    `niezaksiegowane` ja zgłasza. Przed poprawką ryczałtowiec dostawał zdanie „NIE MA w KPiR”, a
    `dokoncz-ksiegowanie` i tak odmawiałoby, bo nie ma czego dokończyć."""
    from eliczydlo.podatki import profil as podatki_profil
    from eliczydlo.uslugi import ksef as uslugi_ksef
    from eliczydlo.uslugi.ksef import opis_ksiegi_po_doszlej

    proba_id = _przerwij_wysylke_online(cfg, conn, monkeypatch)
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2025, 1, 1),
        forma_opodatkowania="ryczalt",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1471",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )

    with _klient_metadanych(
        [
            {
                "invoiceNumber": "FV/2026/1",
                "ksefNumber": _KSEF_NUMBER,
                "seller": {"nip": _NASZ_NIP}, "invoiceHash": _skrot_faktury(conn),
            }
        ]
    ) as klient:
        wynik = uslugi_ksef.rozstrzygnij_probe(cfg, conn, proba_id, http=klient, kontekst=kontekst)

    assert wynik.rozstrzygniecie.wynik == "doszla"
    assert wynik.kpir.brak_wpisu_kpir is False
    assert wynik.kpir.brak_dekretu is False
    assert opis_ksiegi_po_doszlej(wynik.kpir) == ""


def test_opis_ksiegi_po_doszlej_mowi_co_zostalo_w_ksiedze():
    """Okno i strona dostają ten sam opis stanu księgi po „doszła”.

    Ręcznie: wpis KPiR bez kolumny 3 daje „NIE MA w KPiR”; brak dekretu daje „NIE MA w księgach”;
    wpis z uzupełnioną kolumną 3 daje zdanie o uzupełnieniu bez „NIE MA”; stan pusty to napis pusty.
    Bez tej funkcji nie ma wspólnego tekstu dla okna i strony (test czerwony)."""
    from eliczydlo.uslugi.ksef import UzupelnienieKolumny3, opis_ksiegi_po_doszlej

    assert "NIE MA w KPiR" in opis_ksiegi_po_doszlej(UzupelnienieKolumny3(brak_wpisu_kpir=True))
    assert "NIE MA w księgach" in opis_ksiegi_po_doszlej(UzupelnienieKolumny3(brak_dekretu=True))
    uzupelniona = opis_ksiegi_po_doszlej(
        UzupelnienieKolumny3(kpir_wpis_id=7, uzupelniono_teraz=True)
    )
    assert "uzupełniona numerem KSeF" in uzupelniona
    assert "NIE MA" not in uzupelniona
    assert opis_ksiegi_po_doszlej(UzupelnienieKolumny3()) == ""


def test_rozstrzygniecie_doszlej_faktury_w_spolce_wskazuje_brak_dekretu(cfg, conn, monkeypatch, kontekst):
    """Spółka nie prowadzi KPiR, więc brak wpisu KPiR nie jest jej brakiem: brakuje dekretu.

    Ten sam przypadek co wyżej (faktura doszła, księgowanie nie dobiegło końca), ale wynik
    niesie `brak_dekretu`, a `brak_wpisu_kpir` zostaje `False`. Przed poprawką spółka dostawała
    `brak_wpisu_kpir=True`, czyli komunikat o KPiR, którego spółka nie ma.

    Ręcznie: jedna faktura z numerem KSeF i zero dekretów w księdze, więc
    `niezaksiegowane_w_ksiegach` zwraca tę fakturę."""
    from eliczydlo.uslugi import ksef as uslugi_ksef
    from eliczydlo.uslugi import ksiegi_dokumenty

    proba_id = _przerwij_wysylke_online(cfg, conn, monkeypatch)
    monkeypatch.setattr(ksiegi_dokumenty, "prowadzi_ksiegi_handlowe", lambda _cfg: True)

    with _klient_metadanych(
        [
            {
                "invoiceNumber": "FV/2026/1",
                "ksefNumber": _KSEF_NUMBER,
                "seller": {"nip": _NASZ_NIP}, "invoiceHash": _skrot_faktury(conn),
            }
        ]
    ) as klient:
        wynik = uslugi_ksef.rozstrzygnij_probe(cfg, conn, proba_id, http=klient, kontekst=kontekst)

    assert wynik.rozstrzygniecie.wynik == "doszla"
    assert wynik.kpir.brak_wpisu_kpir is False
    assert wynik.kpir.brak_dekretu is True
    assert wynik.kpir.uzupelniono_teraz is False


def test_rozstrzygnij_po_wyczerpaniu_prob_na_429_zostaje_nierozstrzygniete(cfg, conn, monkeypatch):
    """KSeF przeciążony ponad limit: zapytanie o metadane czeka wg
    `Retry-After` (zegar i sen podstawione), a po wyczerpaniu limitu
    rozstrzygnięcie zostaje „nierozstrzygniete" z komunikatem o limicie;
    próba i faktura nie są dotykane."""
    proba_id = _przerwij_wysylke_online(cfg, conn, monkeypatch)
    monkeypatch.setattr(ksef_rozstrzygnij.auth, "uwierzytelnij", lambda *a, **k: _SesjaMock())
    sny: list[float] = []
    monkeypatch.setattr(ponawianie, "_spij", sny.append)

    def zawsze_429(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/invoices/query/metadata")
        return httpx.Response(
            429,
            headers={"Retry-After": "60"},
            json={"status": {"code": 429, "description": "Too Many Requests"}},
        )

    with httpx.Client(transport=httpx.MockTransport(zawsze_429)) as klient:
        wynik = ksef_rozstrzygnij.rozstrzygnij(cfg, conn, proba_id, http=klient)

    assert wynik.wynik == "nierozstrzygniete"
    assert "HTTP 429 po 2 ponowieniach (120 s" in wynik.powod
    assert wynik.usluga_nieosiagalna is False
    assert sny == [60.0, 60.0]
    proba = conn.execute(
        "SELECT zakonczono_ts FROM proba_wysylki_ksef WHERE id = ?", (proba_id,)
    ).fetchone()
    assert proba[0] is None
    assert conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'faktura_proba_rozstrzygnieta'"
    ).fetchone()[0] == 0
    assert conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'ksef_ponowienie'"
    ).fetchone()[0] == 2


def test_reczne_rozstrzygniecie_odmawia_napisu_ktory_nie_jest_numerem_ksef():
    from eliczydlo.ksef.numer import WZOR_NUMERU_KSEF

    assert WZOR_NUMERU_KSEF.fullmatch("1111111111-20260701-0A1B2C-3D4E5F-01")
    assert not WZOR_NUMERU_KSEF.fullmatch("FV/2026/7")
    assert not WZOR_NUMERU_KSEF.fullmatch("1111111111-20261301-0A1B2C-3D4E5F-01")


def test_automatyczny_wynik_nie_nadpisuje_recznie_zamknietej_proby(cfg, conn, monkeypatch):
    """C322#4. Zapytanie automatyczne czeka na KSeF poza transakcją; w tym czasie człowiek zamyka
    próbę ręcznie z numerem _KSEF_NUMBER. Wynik automatyczny (inny numer) nie może nadpisać ani
    zamkniętej próby, ani numeru faktury: rozstrzygnięcie odmawia, a stan zostaje z zapisu ręcznego.
    Liczby: próba cofnięta o 2 godziny, jeden wpis ręczny w dzienniku, zero automatycznych."""
    proba_id = _przerwij_wysylke_online(cfg, conn, monkeypatch)
    _cofnij_probe(conn, proba_id, godzin=2)
    monkeypatch.setattr(ksef_rozstrzygnij.auth, "uwierzytelnij", lambda *a, **k: _SesjaMock())
    numer_automatyczny = "1122003017-20260825-BBBBBB000000-22"

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/invoices/query/metadata")
        # Człowiek zamyka próbę w aplikacji, zanim KSeF odpowie na zapytanie automatyczne.
        ksef_rozstrzygnij.rozstrzygnij_recznie(
            conn,
            proba_id,
            doszla=True,
            nr_ksef=_KSEF_NUMBER,
            uzasadnienie="Sprawdziłem w aplikacji KSeF, faktura widoczna.",
            potwierdzono=True,
        )
        return httpx.Response(
            200,
            json={
                "invoices": [
                    {
                        "invoiceNumber": "FV/2026/1",
                        "ksefNumber": numer_automatyczny,
                        "seller": {"nip": _NASZ_NIP}, "invoiceHash": _skrot_faktury(conn),
                    }
                ],
                "hasMore": False,
            },
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as klient:
        with pytest.raises(KsefError, match="została zamknięta"):
            ksef_rozstrzygnij.rozstrzygnij(cfg, conn, proba_id, http=klient)

    conn.row_factory = sqlite3.Row
    faktura = conn.execute(
        "SELECT status, nr_ksef FROM faktura_sprzedazy WHERE numer = 'FV/2026/1'"
    ).fetchone()
    assert faktura["status"] == "przyjeta"
    assert faktura["nr_ksef"] == _KSEF_NUMBER
    proba = conn.execute(
        "SELECT wynik, nr_ksef FROM proba_wysylki_ksef WHERE id = ?", (proba_id,)
    ).fetchone()
    assert proba["wynik"] == "przyjeta"
    assert proba["nr_ksef"] == _KSEF_NUMBER
    wpisy = conn.execute(
        "SELECT operacja FROM dziennik_zdarzen WHERE operacja LIKE 'faktura_proba_rozstrzygnieta%'"
    ).fetchall()
    assert [w["operacja"] for w in wpisy] == ["faktura_proba_rozstrzygnieta_recznie"]


def test_trafienie_bez_numeru_ksef_zostaje_nierozstrzygniete(cfg, conn, monkeypatch):
    """C322#5. KSeF zna fakturę o naszym numerze i NIP-ie sprzedawcy, ale w metadanych nie ma numeru KSeF.
    Strażnik `if not nr_ksef` musi zostawić próbę otwartą. Bez niego `str(None)` trafiłby do faktury jako
    numer KSeF 'None' i status 'przyjeta'. Liczby: jedno zapytanie, zero zapisów w próbie i fakturze."""
    proba_id = _przerwij_wysylke_online(cfg, conn, monkeypatch)

    with _klient_metadanych(
        [
            {
                "invoiceNumber": "FV/2026/1",
                "seller": {"nip": _NASZ_NIP}, "invoiceHash": _skrot_faktury(conn),
            }
        ]
    ) as klient:
        wynik = ksef_rozstrzygnij.rozstrzygnij(cfg, conn, proba_id, http=klient)

    assert wynik.wynik == "nierozstrzygniete"
    assert "nie podał jej numeru KSeF" in wynik.powod
    conn.row_factory = sqlite3.Row
    proba = conn.execute(
        "SELECT zakonczono_ts, nr_ksef FROM proba_wysylki_ksef WHERE id = ?", (proba_id,)
    ).fetchone()
    assert proba["zakonczono_ts"] is None
    assert proba["nr_ksef"] is None
    faktura = conn.execute(
        "SELECT status, nr_ksef FROM faktura_sprzedazy WHERE id = ?", (wynik.faktura_id,)
    ).fetchone()
    assert faktura["nr_ksef"] is None
    assert faktura["status"] != "przyjeta"


def test_ten_sam_numer_z_innym_skrotem_zostaje_nierozstrzygniety(cfg, conn, monkeypatch):
    """Ten sam numer FV/2026/1 w KSeF, ale skrót dokumentu z metadanych nie zgadza się ze skrótem naszego XML:
    to cudza faktura o tym samym numerze. Program jej nie uznaje, próba zostaje otwarta, a numer KSeF trafia
    do ręcznego sprawdzenia. Liczby: skrót obcych bajtów, numer KSeF CUDZY-0001, bez zapisów w próbie i fakturze."""
    proba_id = _przerwij_wysylke_online(cfg, conn, monkeypatch)
    obcy_skrot = base64.b64encode(hashlib.sha256(b"inny XML, nie nasza faktura").digest()).decode("ascii")

    with _klient_metadanych(
        [
            {
                "invoiceNumber": "FV/2026/1",
                "ksefNumber": "CUDZY-0001",
                "seller": {"nip": _NASZ_NIP},
                "invoiceHash": obcy_skrot,
            }
        ]
    ) as klient:
        wynik = ksef_rozstrzygnij.rozstrzygnij(cfg, conn, proba_id, http=klient)

    assert wynik.wynik == "nierozstrzygniete"
    assert "CUDZY-0001" in wynik.powod
    assert "nie zgadza się" in wynik.powod
    conn.row_factory = sqlite3.Row
    proba = conn.execute(
        "SELECT zakonczono_ts, nr_ksef FROM proba_wysylki_ksef WHERE id = ?", (proba_id,)
    ).fetchone()
    assert proba["zakonczono_ts"] is None
    assert proba["nr_ksef"] is None
    faktura = conn.execute(
        "SELECT status, nr_ksef FROM faktura_sprzedazy WHERE id = ?", (wynik.faktura_id,)
    ).fetchone()
    assert faktura["status"] != "przyjeta"
    assert faktura["nr_ksef"] is None


def test_brak_skrotu_w_metadanych_zostaje_nierozstrzygniety(cfg, conn, monkeypatch):
    """Metadane bez pola `invoiceHash` (odpowiedź spoza schematu KSeF): program nie uznaje
    faktury za naszą. Wynik nierozstrzygnięty niesie numer KSeF do ręcznego sprawdzenia."""
    proba_id = _przerwij_wysylke_online(cfg, conn, monkeypatch)

    with _klient_metadanych(
        [{"invoiceNumber": "FV/2026/1", "ksefNumber": _KSEF_NUMBER, "seller": {"nip": _NASZ_NIP}}]
    ) as klient:
        wynik = ksef_rozstrzygnij.rozstrzygnij(cfg, conn, proba_id, http=klient)

    assert wynik.wynik == "nierozstrzygniete"
    assert _KSEF_NUMBER in wynik.powod
    assert "invoiceHash" in wynik.powod
    conn.row_factory = sqlite3.Row
    proba = conn.execute(
        "SELECT zakonczono_ts, nr_ksef FROM proba_wysylki_ksef WHERE id = ?", (proba_id,)
    ).fetchone()
    assert proba["zakonczono_ts"] is None
    assert proba["nr_ksef"] is None


@pytest.mark.parametrize("sposob", ["automatycznie", "recznie"])
def test_wpis_kpir_bez_kolumny_3_dostaje_numer_ksef(cfg, conn, monkeypatch, kontekst, sposob):
    """C322#3. Faktura ma już wpis KPiR, a kolumna 3 jest pusta (księgowanie przed numerem KSeF). Rozstrzygnięcie
    „doszla” ma wpisać numer do kolumny 3 i zgłosić to (`uzupelniono_teraz`). Test wcześniej sprawdzał tylko
    brak wpisu, więc stały wynik `brak_wpisu_kpir=True` w bramie przechodził. Liczby: netto 500,00 zł, kolumna 11
    wpisu = 500.00, przed rozstrzygnięciem kolumna 3 pusta, po nim numer KSeF."""
    from eliczydlo.kpir import model as kpir_model
    from eliczydlo.uslugi import ksef as uslugi_ksef

    proba_id = _przerwij_wysylke_online(cfg, conn, monkeypatch)
    faktura_id = int(conn.execute("SELECT id FROM faktura_sprzedazy").fetchone()[0])
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0")
    )
    kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac="2026-08",
        data_zdarzenia=date(2026, 8, 25),
        kraj_kontrahenta="PL",
        nip_kontrahenta="1111111111",
        nazwa_kontrahenta="Gmina Testowa",
        opis="Usługa testowa",
        kwota_netto=Decimal("500.00"),
        nip_pracodawcow=[],
        zrodlo_id=faktura_id,
    )
    kolumna_3 = (
        "SELECT kol3_nr_ksef FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy' AND zrodlo_id = ?"
    )
    assert conn.execute(kolumna_3, (faktura_id,)).fetchone()[0] is None

    if sposob == "automatycznie":
        with _klient_metadanych(
            [
                {
                    "invoiceNumber": "FV/2026/1",
                    "ksefNumber": _KSEF_NUMBER,
                    "seller": {"nip": _NASZ_NIP}, "invoiceHash": _skrot_faktury(conn),
                }
            ]
        ) as klient:
            wynik = uslugi_ksef.rozstrzygnij_probe(
                cfg, conn, proba_id, http=klient, kontekst=kontekst
            )
    else:
        wynik = uslugi_ksef.rozstrzygnij_probe_recznie(
            cfg,
            conn,
            proba_id,
            kontekst=kontekst,
            doszla=True,
            uzasadnienie="Sprawdziłem w aplikacji KSeF.",
            nr_ksef=_KSEF_NUMBER,
            potwierdzono=True,
        )

    assert wynik.rozstrzygniecie.wynik == "doszla"
    assert wynik.kpir.brak_wpisu_kpir is False
    assert wynik.kpir.uzupelniono_teraz is True
    assert conn.execute(kolumna_3, (faktura_id,)).fetchone()[0] == _KSEF_NUMBER


def test_suma_kontrolna_zgadza_sie_z_przykladem_z_dokumentacji_mf():
    """Przykład z dokumentacji MF (faktury/numer-ksef.md): CRC-8 części danych to AF i numer jest poprawny dla NIP-u
    sprzedawcy. Test sprawdza algorytm na cudzym, niezależnym przykładzie, nie na wartościach z tej funkcji."""
    from eliczydlo.ksef.numer import blad_numeru_ksef, suma_kontrolna_ksef

    assert suma_kontrolna_ksef("5265877635-20250826-0100001AF629") == "AF"
    assert blad_numeru_ksef("5265877635-20250826-0100001AF629-AF", "5265877635") is None


def test_numer_ksef_ze_zla_suma_obcym_nipem_albo_skrocony_jest_odmowa():
    """Suma `BE` to ostatnia cyfra po `BD` (suma dla 1122003017-20260701-0A1B2C3D4E5F). Numer z NIP-em 1111111111 ma
    poprawną sumę `D2`, więc odmawia wyłącznie przez NIP. Wersja z myślnikiem w środku ma 36 znaków."""
    from eliczydlo.ksef.numer import blad_numeru_ksef

    assert blad_numeru_ksef("1122003017-20260701-0A1B2C3D4E5F-BD", _NASZ_NIP) is None
    assert "suma kontrolna" in blad_numeru_ksef("1122003017-20260701-0A1B2C3D4E5F-BE", _NASZ_NIP)
    assert "NIP 1111111111" in blad_numeru_ksef("1111111111-20260701-0A1B2C3D4E5F-D2", _NASZ_NIP)
    assert "35 znaków" in blad_numeru_ksef("1122003017-20260701-0A1B2C-3D4E5F-BD", _NASZ_NIP)


def test_rozstrzygnij_recznie_odmawia_numeru_ze_zla_suma_i_nic_nie_zapisuje(cfg, conn, monkeypatch):
    proba = _przerwij_wysylke_online(cfg, conn, monkeypatch)
    conn.row_factory = sqlite3.Row
    faktura_id = conn.execute(
        "SELECT faktura_id FROM proba_wysylki_ksef WHERE id = ?", (proba,)
    ).fetchone()["faktura_id"]

    with pytest.raises(ksef_rozstrzygnij.KsefError, match="suma kontrolna"):
        ksef_rozstrzygnij.rozstrzygnij_recznie(
            conn,
            proba,
            doszla=True,
            nr_ksef="1122003017-20260701-0A1B2C3D4E5F-BE",
            uzasadnienie="Sprawdziłem w aplikacji KSeF.",
            potwierdzono=True,
        )

    faktura = conn.execute(
        "SELECT nr_ksef FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)
    ).fetchone()
    assert faktura["nr_ksef"] != "1122003017-20260701-0A1B2C3D4E5F-BE"
    assert conn.execute(
        "SELECT zakonczono_ts FROM proba_wysylki_ksef WHERE id = ?", (proba,)
    ).fetchone()["zakonczono_ts"] is None


def test_blad_ksiegi_po_wpisanym_numerze_nie_mowi_ze_numer_nie_zostal_wpisany(cfg, conn, monkeypatch, kontekst):
    """Numer z sesji jest jednoznaczny i zapisany (status `przyjeta`). Potem domknięcie księgi pada. Komunikat błędu
    ma nazwać ten błąd, a nie zdanie „numer nie został wpisany, faktura zostaje wysłana bez numeru”, które jest
    nieprawdziwe. Przed poprawką zdanie o braku numeru stało przy każdym wpisie `numery_bledy`."""
    from eliczydlo.uslugi import ksef as uslugi_ksef
    from eliczydlo.uslugi.ksef import UzupelnienieKolumny3

    _wyslana_bez_numeru(cfg, conn, monkeypatch)
    monkeypatch.setattr(ksef_auth, "uwierzytelnij", lambda *a, **k: _SesjaMock())
    _pull_bez_nowych_faktur(monkeypatch)
    monkeypatch.setattr(
        uslugi_ksef, "domknij_ksiegi_po_numerze",
        lambda *a, **k: UzupelnienieKolumny3(blad_eksportu="eksport KPiR nie wyszedł"),
    )

    with _klient_sesji([{"ksefNumber": _NR_Z_SESJI, "invoiceHash": _skrot_faktury(conn)}]) as klient:
        wynik = uslugi_ksef.pull_i_zapisz(cfg, conn, kontekst=kontekst, http=klient)

    assert wynik.numery_uzupelnione == [f"FV/2026/1: {_NR_Z_SESJI}"]
    assert len(wynik.numery_bledy) == 1
    assert wynik.numery_bledy[0].startswith("FV/2026/1: ")
    assert "eksport KPiR nie wyszedł" in wynik.numery_bledy[0]
    assert "nie został wpisany" not in wynik.numery_bledy[0]
    assert "zostaje wysłana bez numeru" not in wynik.numery_bledy[0]
    status, nr_ksef = conn.execute(
        "SELECT status, nr_ksef FROM faktura_sprzedazy WHERE numer = 'FV/2026/1'"
    ).fetchone()
    assert (status, nr_ksef) == ("przyjeta", _NR_Z_SESJI)


def test_brak_numeru_w_sesji_mowi_ze_faktura_zostaje_bez_numeru(cfg, conn, monkeypatch, kontekst):
    """Sesja nie ma pozycji o skrócie tej faktury, więc numeru nie ma. Numer nie został wpisany, faktura zostaje
    `wysłana` bez numeru i komunikat to mówi. Zdanie o braku numeru jest tu prawdziwe, bo numeru naprawdę nie ma."""
    _wyslana_bez_numeru(cfg, conn, monkeypatch)
    monkeypatch.setattr(ksef_auth, "uwierzytelnij", lambda *a, **k: _SesjaMock())
    _pull_bez_nowych_faktur(monkeypatch)

    with _klient_sesji([{"ksefNumber": _NR_Z_SESJI, "invoiceHash": "SKROT-CUDZEJ"}]) as klient:
        wynik = uslugi_ksef.pull_i_zapisz(cfg, conn, kontekst=kontekst, http=klient)

    assert wynik.numery_uzupelnione == []
    assert len(wynik.numery_bledy) == 1
    assert "nie został wpisany" in wynik.numery_bledy[0]
    assert "zostaje wysłana bez numeru" in wynik.numery_bledy[0]
    status, nr_ksef = conn.execute(
        "SELECT status, nr_ksef FROM faktura_sprzedazy WHERE numer = 'FV/2026/1'"
    ).fetchone()
    assert (status, nr_ksef) == ("wyslana", None)


def test_pobranie_pokazuje_brak_wpisu_kpir_po_wpisanym_numerze(cfg, conn, monkeypatch, kontekst):
    """Numer z sesji zapisany, ale faktury nie ma w KPiR: księga niedomknięta. Pobranie ma to pokazać, z drogą
    dokończenia, tak jak okno i strona. Przed poprawką flaga `brak_wpisu_kpir` ginęła w wyniku pobrania."""
    from eliczydlo.uslugi import ksef as uslugi_ksef
    from eliczydlo.uslugi.ksef import UzupelnienieKolumny3

    _wyslana_bez_numeru(cfg, conn, monkeypatch)
    monkeypatch.setattr(ksef_auth, "uwierzytelnij", lambda *a, **k: _SesjaMock())
    _pull_bez_nowych_faktur(monkeypatch)
    monkeypatch.setattr(
        uslugi_ksef, "domknij_ksiegi_po_numerze",
        lambda *a, **k: UzupelnienieKolumny3(brak_wpisu_kpir=True),
    )

    with _klient_sesji([{"ksefNumber": _NR_Z_SESJI, "invoiceHash": _skrot_faktury(conn)}]) as klient:
        wynik = uslugi_ksef.pull_i_zapisz(cfg, conn, kontekst=kontekst, http=klient)

    assert wynik.numery_uzupelnione == [f"FV/2026/1: {_NR_Z_SESJI}"]
    assert len(wynik.numery_bledy) == 1
    assert wynik.numery_bledy[0].startswith("FV/2026/1: ")
    assert "NIE MA w KPiR" in wynik.numery_bledy[0]
    assert "faktury dokoncz-ksiegowanie" in wynik.numery_bledy[0]


def test_pobranie_pokazuje_brak_dekretu_po_wpisanym_numerze(cfg, conn, monkeypatch, kontekst):
    """Spółka: numer zapisany, faktury nie ma w księgach (brak dekretu). Ten sam komunikat co przy brak_wpisu_kpir."""
    from eliczydlo.uslugi import ksef as uslugi_ksef
    from eliczydlo.uslugi.ksef import UzupelnienieKolumny3

    _wyslana_bez_numeru(cfg, conn, monkeypatch)
    monkeypatch.setattr(ksef_auth, "uwierzytelnij", lambda *a, **k: _SesjaMock())
    _pull_bez_nowych_faktur(monkeypatch)
    monkeypatch.setattr(
        uslugi_ksef, "domknij_ksiegi_po_numerze",
        lambda *a, **k: UzupelnienieKolumny3(brak_dekretu=True),
    )

    with _klient_sesji([{"ksefNumber": _NR_Z_SESJI, "invoiceHash": _skrot_faktury(conn)}]) as klient:
        wynik = uslugi_ksef.pull_i_zapisz(cfg, conn, kontekst=kontekst, http=klient)

    assert len(wynik.numery_bledy) == 1
    assert "NIE MA w księgach" in wynik.numery_bledy[0]
    assert "faktury dokoncz-ksiegowanie" in wynik.numery_bledy[0]


def test_blad_listy_sesji_nie_udaje_braku_dopasowania(cfg, conn, monkeypatch, kontekst):
    """Lista faktur sesji odpowiada 500. To awaria KSeF, nie brak numeru. Program nie wpisuje numeru, a wynik
    pobrania mówi o kodzie HTTP, a nie o „braku numeru albo więcej dopasowań”, bo ta przyczyna jest inna.
    Przed poprawką każda odpowiedź ≥ 400 zwracała `None` i komunikat zgadywał przyczynę."""
    _wyslana_bez_numeru(cfg, conn, monkeypatch)
    monkeypatch.setattr(ksef_auth, "uwierzytelnij", lambda *a, **k: _SesjaMock())
    _pull_bez_nowych_faktur(monkeypatch)

    def awaria(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith(f"/sessions/{_SESJA_WYSLANEJ}/invoices"):
            return httpx.Response(500, json={"message": "awaria"})
        raise AssertionError(f"nieoczekiwane żądanie {request.method} {request.url.path}")

    with httpx.Client(transport=httpx.MockTransport(awaria)) as klient:
        wynik = uslugi_ksef.pull_i_zapisz(cfg, conn, kontekst=kontekst, http=klient)

    assert wynik.numery_uzupelnione == []
    assert len(wynik.numery_bledy) == 1
    assert "500" in wynik.numery_bledy[0]
    assert "więcej dopasowań" not in wynik.numery_bledy[0]
    status, nr_ksef = conn.execute(
        "SELECT status, nr_ksef FROM faktura_sprzedazy WHERE numer = 'FV/2026/1'"
    ).fetchone()
    assert (status, nr_ksef) == ("wyslana", None)


def test_blad_sekretow_jednej_faktury_nie_przerywa_uzupelnienia_reszty(cfg, conn, monkeypatch, kontekst):
    """Dwie faktury wysłane bez numeru. Przy pierwszej czytanie sekretu (certyfikat) pada `SekretyError`; druga ma
    numer w sesji. Pobranie zapisuje błąd przy pierwszej, a drugą uzupełnia. Przed poprawką `SekretyError` nie był
    łapany i całe pobranie się przerywało, także po udanym uzupełnieniu drugiej."""
    from eliczydlo.bledy import SekretyError

    _wyslana_bez_numeru(cfg, conn, monkeypatch)
    conn.execute(
        "INSERT INTO faktura_sprzedazy (numer, rok, nr_w_roku, sprzedawca_nip, nabywca_nip, nabywca_nazwa, "
        "nabywca_adres, tryb_vat, netto, vat, brutto, status, nr_ksef, seria, data_wystawienia, data_sprzedazy, "
        "ksef_session_ref, typ_korekty, tryb_wystawienia) "
        "SELECT 'FV/2026/2', 2026, 2, sprzedawca_nip, nabywca_nip, nabywca_nazwa, nabywca_adres, tryb_vat, netto, vat, "
        "brutto, 'wyslana', NULL, seria, data_wystawienia, data_sprzedazy, 'SESJA-DRUGA', typ_korekty, tryb_wystawienia "
        "FROM faktura_sprzedazy WHERE numer = 'FV/2026/1'"
    )
    conn.commit()
    monkeypatch.setattr(ksef_auth, "uwierzytelnij", lambda *a, **k: _SesjaMock())
    _pull_bez_nowych_faktur(monkeypatch)

    pierwsza_id = conn.execute("SELECT id FROM faktura_sprzedazy WHERE numer = 'FV/2026/1'").fetchone()[0]

    def uzupelnij(cfg_, conn_, faktura_id, *, kontekst, http):
        if faktura_id == pierwsza_id:
            raise SekretyError("certyfikat w starym układzie płaskim")
        return _NR_Z_SESJI

    monkeypatch.setattr(uslugi_ksef, "uzupelnij_nr_ksef_z_sesji", uzupelnij)
    from eliczydlo.uslugi.ksef import UzupelnienieKolumny3
    monkeypatch.setattr(uslugi_ksef, "domknij_ksiegi_po_numerze", lambda *a, **k: UzupelnienieKolumny3())

    with httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={}))) as klient:
        wynik = uslugi_ksef.pull_i_zapisz(cfg, conn, kontekst=kontekst, http=klient)

    assert wynik.numery_uzupelnione == [f"FV/2026/2: {_NR_Z_SESJI}"]
    assert len(wynik.numery_bledy) == 1
    assert wynik.numery_bledy[0] == "FV/2026/1: numer nie został wpisany: certyfikat w starym układzie płaskim"


@pytest.mark.parametrize("pozycja", [
    {"ksefNumber": _NR_Z_SESJI},
    {"ksefNumber": _NR_Z_SESJI, "invoiceHash": "SKROT-OBCEJ-FAKTURY"},
], ids=["bez_invoiceHash", "obcy_invoiceHash"])
def test_pozycja_bez_dopasowanego_skrotu_zostawia_fakture_z_droga_dalej(cfg, conn, monkeypatch, kontekst, pozycja):
    """Pozycja sesji bez skrótu albo z obcym skrótem nie potwierdza numeru naszej faktury. Program nie wpisuje numeru
    i nie zgaduje go z listy. Faktura zostaje `wyslana` bez numeru, a komunikat mówi, co zrobić dalej: ponowić
    pobranie, a gdy KSeF nadal nie zwraca skrótu, wpisać numer ręcznie poleceniem `ksef wpisz-numer`. Przed poprawką
    komunikat nie mówił, co dalej."""
    _wyslana_bez_numeru(cfg, conn, monkeypatch)
    monkeypatch.setattr(ksef_auth, "uwierzytelnij", lambda *a, **k: _SesjaMock())
    _pull_bez_nowych_faktur(monkeypatch)

    with _klient_sesji([pozycja]) as klient:
        wynik = uslugi_ksef.pull_i_zapisz(cfg, conn, kontekst=kontekst, http=klient)

    assert wynik.numery_uzupelnione == []
    assert len(wynik.numery_bledy) == 1
    komunikat = wynik.numery_bledy[0]
    assert komunikat.startswith("FV/2026/1: ")
    assert "Numer nie został wpisany" in komunikat
    assert "ksef pull" in komunikat
    assert "ksef wpisz-numer" in komunikat
    assert "ksef rozstrzygnij-recznie" not in komunikat
    status, nr_ksef = conn.execute(
        "SELECT status, nr_ksef FROM faktura_sprzedazy WHERE numer = 'FV/2026/1'"
    ).fetchone()
    assert (status, nr_ksef) == ("wyslana", None)


def _id_fv1(conn: sqlite3.Connection) -> int:
    return conn.execute("SELECT id FROM faktura_sprzedazy WHERE numer = 'FV/2026/1'").fetchone()[0]


_NR_RECZNY = "1122003017-20260826-0A1B2C3D4E5F-7B"


def test_wpisz_nr_reczny_zapisuje_numer_wyslanej_bez_numeru(cfg, conn, monkeypatch, kontekst):
    """Faktura `wyslana` bez numeru po odmowie pobrania dostaje numer wpisany ręcznie: status `przyjeta`, numer w
    fakturze i w dzienniku jako `faktura_nr_ksef_reczny`. Przed dodaniem polecenia taka faktura nie miała drogi
    do zapisu numeru, a JPK i pobranie odsyłały do poleceń odmawiających dla `wyslana`."""
    _wyslana_bez_numeru(cfg, conn, monkeypatch)

    wynik = uslugi_ksef.wpisz_nr_ksef_reczny(cfg, conn, _id_fv1(conn), _NR_RECZNY, kontekst=kontekst)

    assert wynik.numer == "FV/2026/1"
    assert wynik.nr_ksef == _NR_RECZNY
    status, nr_ksef = conn.execute("SELECT status, nr_ksef FROM faktura_sprzedazy WHERE numer = 'FV/2026/1'").fetchone()
    assert (status, nr_ksef) == ("przyjeta", _NR_RECZNY)
    assert conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'faktura_nr_ksef_reczny'"
    ).fetchone()[0] == 1


def test_wpisz_nr_reczny_odmawia_faktury_bez_stanu_wyslana(cfg, conn, monkeypatch, kontekst):
    from eliczydlo.bledy import KsefError

    _wyslana_bez_numeru(cfg, conn, monkeypatch)
    conn.execute("UPDATE faktura_sprzedazy SET status = 'przyjeta' WHERE numer = 'FV/2026/1'")
    conn.commit()

    with pytest.raises(KsefError) as blad:
        uslugi_ksef.wpisz_nr_ksef_reczny(cfg, conn, _id_fv1(conn), _NR_RECZNY, kontekst=kontekst)
    assert blad.value.kod == "ksef.wpisz_nr_stan"
    assert conn.execute("SELECT nr_ksef FROM faktura_sprzedazy WHERE numer = 'FV/2026/1'").fetchone()[0] is None


def test_wpisz_nr_reczny_odmawia_faktury_ktora_ma_juz_numer(cfg, conn, monkeypatch, kontekst):
    from eliczydlo.bledy import KsefError

    _wyslana_bez_numeru(cfg, conn, monkeypatch)
    conn.execute("UPDATE faktura_sprzedazy SET nr_ksef = ? WHERE numer = 'FV/2026/1'", (_NR_Z_SESJI,))
    conn.commit()

    with pytest.raises(KsefError) as blad:
        uslugi_ksef.wpisz_nr_ksef_reczny(cfg, conn, _id_fv1(conn), _NR_RECZNY, kontekst=kontekst)
    assert blad.value.kod == "ksef.wpisz_nr_juz_jest"
    assert conn.execute("SELECT nr_ksef FROM faktura_sprzedazy WHERE numer = 'FV/2026/1'").fetchone()[0] == _NR_Z_SESJI


def test_wpisz_nr_reczny_odmawia_numeru_z_bledna_suma_kontrolna(cfg, conn, monkeypatch, kontekst):
    from eliczydlo.bledy import KsefError

    _wyslana_bez_numeru(cfg, conn, monkeypatch)
    przepisany = _NR_RECZNY[:-1] + "C"  # CRC inny niż w numerze: przepisany znak

    with pytest.raises(KsefError) as blad:
        uslugi_ksef.wpisz_nr_ksef_reczny(cfg, conn, _id_fv1(conn), przepisany, kontekst=kontekst)
    assert blad.value.kod == "ksef.wpisz_nr_bledny"
    status, nr_ksef = conn.execute("SELECT status, nr_ksef FROM faktura_sprzedazy WHERE numer = 'FV/2026/1'").fetchone()
    assert (status, nr_ksef) == ("wyslana", None)


def test_wpisz_nr_reczny_odmawia_numeru_innej_faktury(cfg, conn, monkeypatch, kontekst):
    from eliczydlo.bledy import KsefError

    _wyslana_bez_numeru(cfg, conn, monkeypatch)
    conn.execute(
        "INSERT INTO faktura_sprzedazy (numer, rok, nr_w_roku, sprzedawca_nip, nabywca_nip, nabywca_nazwa, "
        "nabywca_adres, tryb_vat, netto, vat, brutto, status, nr_ksef, seria, data_wystawienia, data_sprzedazy, "
        "ksef_session_ref, typ_korekty, tryb_wystawienia) "
        "SELECT 'FV/2026/2', 2026, 2, sprzedawca_nip, nabywca_nip, nabywca_nazwa, nabywca_adres, tryb_vat, netto, vat, "
        "brutto, 'przyjeta', ?, seria, data_wystawienia, data_sprzedazy, NULL, typ_korekty, tryb_wystawienia "
        "FROM faktura_sprzedazy WHERE numer = 'FV/2026/1'",
        (_NR_RECZNY,),
    )
    conn.commit()

    with pytest.raises(KsefError) as blad:
        uslugi_ksef.wpisz_nr_ksef_reczny(cfg, conn, _id_fv1(conn), _NR_RECZNY, kontekst=kontekst)
    assert blad.value.kod == "ksef.wpisz_nr_zajety"
    assert "FV/2026/2" in str(blad.value)
    assert conn.execute("SELECT nr_ksef FROM faktura_sprzedazy WHERE numer = 'FV/2026/1'").fetchone()[0] is None


def test_pobranie_blad_eksportu_kpir_nie_mowi_o_nie_domknietych_ksiegach(cfg, conn, monkeypatch, kontekst):
    """Numer z sesji zapisany, a nie wyszedł tylko eksport KPiR. Komunikat ma to nazwać wprost, a nie mówić o księgach
    nie domkniętych, bo kolumna 3 jest wypełniona."""
    from eliczydlo.uslugi.ksef import UzupelnienieKolumny3

    _wyslana_bez_numeru(cfg, conn, monkeypatch)
    monkeypatch.setattr(ksef_auth, "uwierzytelnij", lambda *a, **k: _SesjaMock())
    _pull_bez_nowych_faktur(monkeypatch)
    monkeypatch.setattr(
        uslugi_ksef, "domknij_ksiegi_po_numerze",
        lambda *a, **k: UzupelnienieKolumny3(blad_eksportu="brak uprawnień do pliku eksportu"),
    )

    with _klient_sesji([{"ksefNumber": _NR_Z_SESJI, "invoiceHash": _skrot_faktury(conn)}]) as klient:
        wynik = uslugi_ksef.pull_i_zapisz(cfg, conn, kontekst=kontekst, http=klient)

    assert wynik.numery_uzupelnione == [f"FV/2026/1: {_NR_Z_SESJI}"]
    assert wynik.numery_bledy == [
        "FV/2026/1: numer KSeF wpisany, eksport KPiR nie wyszedł: brak uprawnień do pliku eksportu"
    ]


def test_wpis_reczny_zamyka_otwarta_probe_z_zapisem_ze_numer_wpisal_czlowiek(cfg, conn, monkeypatch, kontekst):
    """Po ręcznym wpisie numeru przerwana próba wysyłki zostaje otwarta i pokazuje się jako „przerwana wysyłka”, a worker
    może ją ponowić. Numer już jest, więc próba ma się zamknąć tym samym numerem, z zapisem w szczegółach, że numer
    wpisał człowiek. Przed poprawką próba zostawała otwarta (`zakonczono_ts IS NULL`)."""
    _wyslana_bez_numeru(cfg, conn, monkeypatch)
    proba_id = conn.execute("SELECT id FROM proba_wysylki_ksef ORDER BY id DESC LIMIT 1").fetchone()[0]

    uslugi_ksef.wpisz_nr_ksef_reczny(cfg, conn, _id_fv1(conn), _NR_RECZNY, kontekst=kontekst)

    wynik, zakonczono, nr, szczegoly = conn.execute(
        "SELECT wynik, zakonczono_ts, nr_ksef, szczegoly FROM proba_wysylki_ksef WHERE id = ?", (proba_id,)
    ).fetchone()
    assert zakonczono is not None
    assert (wynik, nr) == ("przyjeta", _NR_RECZNY)
    assert "wpisany ręcznie" in szczegoly


def test_wpis_reczny_nie_zostawia_probe_do_ponowienia_przez_worker(cfg, conn, monkeypatch, kontekst):
    """Worker i lista przerwanych wysyłek biorą próby z `zakonczono_ts IS NULL`. Po ręcznym wpisie żadna próba faktury
    nie może zostać na tej liście, bo ponowienie wysyłki odmawia dla faktury z numerem."""
    _wyslana_bez_numeru(cfg, conn, monkeypatch)

    uslugi_ksef.wpisz_nr_ksef_reczny(cfg, conn, _id_fv1(conn), _NR_RECZNY, kontekst=kontekst)

    otwarte = conn.execute(
        "SELECT COUNT(*) FROM proba_wysylki_ksef WHERE faktura_id = ? AND zakonczono_ts IS NULL", (_id_fv1(conn),)
    ).fetchone()[0]
    assert otwarte == 0
