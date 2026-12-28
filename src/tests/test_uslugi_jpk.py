"""Testy `uslugi.jpk` — kompozycja "wyślij JPK_V7M już
wygenerowany + zapisz wynik/UPO", wydzielona z `eliczydlo.__main__
._polecenie_jpk_wyslij` żeby CLI i GUI wołały JEDNĄ ścieżkę.
Testowane WYŁĄCZNIE na atrapie
transportu (`httpx.MockTransport`) według kontraktu usługi
e-Dokumenty MF (`jpk.bramka`): InitUploadSigned -> Put Blob ->
FinishUpload -> Status. Plik deklaracji w testach to oficjalny
przykład MF (`tests/golden/jpk_v7m3_przyklad-mf.xml`), bo kompozycja
ponownie waliduje plik wobec schemy JPK_V7M(3) przed wierszem próby."""

from __future__ import annotations

import hashlib
import sqlite3
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
from lxml import etree

from eliczydlo.bledy import KonfiguracjaError, NieprawidloweDaneError, VatJpkError
from eliczydlo.core import db
from eliczydlo.core import dziennik
from eliczydlo.core.config import JPK_BRAMKA_ADRESY, Konfiguracja
from eliczydlo.jpk import bramka as jpk_bramka
from eliczydlo.jpk import szyfrowanie as jpk_szyfrowanie
from eliczydlo.jpk import dane as jpk_dane
from eliczydlo.jpk import v7k as jpk_v7k
from eliczydlo.jpk import v7m as jpk_v7m
from eliczydlo.jpk.dane import zapisz_nadwyzke_otwarcia as _zapisz_nadwyzke_otwarcia_testu
from eliczydlo.kpir import model as kpir_model
from eliczydlo.ksef import rozstrzygnij as ksef_rozstrzygnij
from eliczydlo.rejestr_vat import model as rv
from eliczydlo.rejestr_vat import nabycie as rv_nabycie
from tests.test_oss import _sprzedaz
from tests.test_rejestr_vat_model import _dodaj_fakture_sprzedazy, _dodaj_fakture_zakupu
from eliczydlo.uslugi import inicjacja as uslugi_inicjacja
from eliczydlo.uslugi import jpk as uslugi_jpk
from eliczydlo.uslugi import kpir as uslugi_kpir
from eliczydlo.uslugi import oss as uslugi_oss
from eliczydlo.uslugi import rozliczenie as uslugi_rozliczenie
from eliczydlo.zlozenia import model as zlozenia_model
from tests.conftest import oznacz_podmiot, oznacz_profil_vat

_BASE_URL = "https://mock-bramka.test"
_REF = "REF-JPK-0001"
_UPO_BYTES = b"<UPO>tresc-testowa</UPO>"


def _cfg(
    tmp_path: Path,
    *,
    forma_prawna: str | None = "jdg",
    status_vat: str | None = None,
    data_rozpoczecia: date = date(2026, 7, 14),
) -> Konfiguracja:
    """`forma_prawna="jdg"` domyślnie, bo nowy kontrakt bramki pyta o formę
    przy KAŻDEJ wysyłce (`sprawdz_tryb_autoryzacji`); `None` buduje config
    bez klucza — dla testu odmowy podmiotu bez ustalonej formy. `status_vat`
    trafia do `[dzialalnosc]` (źródło zapasowe predykatu VAT dla dni bez
    profilu); bez niego config odpowiada „niezarejestrowany"."""
    firma: dict[str, str] = {"nip": "1122003017", "nazwa": "Testowa Firma"}
    if forma_prawna is not None:
        firma["forma_prawna"] = forma_prawna
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "firma": firma,
            "podatnik": {
                "imie": "Jan",
                "nazwisko": "Testowy",
                "data_urodzenia": "1990-01-01",
                # Wymagany w JPK_V7M/V7K (Podmiot1/OsobaFizyczna/Email); bez niego
                # generator odmawia, zanim dojdzie do wysyłki.
                "email": "test@example.com",
            },
            "sciezki": {"biezace": "biezace"},
            "sekrety": {"zrodlo": "dpapi", "katalog": str(tmp_path / "sekrety")},
            # `waliduj_gotowosc_wysylki` (V-9) czyta `cfg.data_rozpoczecia`
            # przez `stan_miesiaca` — bez tego klucza KAŻDA wysyłka w tym
            # pliku kończyłaby się `KeyError`, nie tylko testy V-9.
            "dzialalnosc": {"data_rozpoczecia": data_rozpoczecia, "status_vat": status_vat or "niezarejestrowany"},
            "jpk": {
                "kwota_przychodu_2024": "50000.00",
                "srodowisko_domyslne": "test",
                # `base_url_demo` obecny ŚWIADOMIE: bez niego odmowę
                # nieznanego środowiska dałby już odczyt adresu, a test
                # ma mierzyć `jpk.bramka.sprawdz_srodowisko`.
                "bramka": {
                    "base_url_test": _BASE_URL,
                    "base_url_prod": _BASE_URL,
                    "base_url_demo": _BASE_URL,
                },
            },
        },
    )


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    # Limit VAT roku 2026 wymaga potwierdzonego kursu (art. 2 pkt 25 ustawy o VAT): 2 000 000 euro × 4,2000 = 8 400 000 zł.
    polaczenie.execute(
        "INSERT INTO maly_podatnik_kurs (rok, dzien_kursu, kurs, tabela, data_publikacji) "
        "VALUES (2026, '2025-10-01', '4.2000', '193/A/NBP/2025', '2025-10-01')"
    )
    polaczenie.commit()
    # Profil VAT miesięczny od 1.01.2026: bramka JPK_V7M odmawia bez metody z okresu
    # (art. 99 ust. 2 i 3). Testy V7K zamykają ten profil `zaplanuj_zmiane`.
    oznacz_profil_vat(polaczenie)
    yield polaczenie
    polaczenie.close()


def _wstaw_deklaracje(conn: sqlite3.Connection, tmp_path: Path, okres: str) -> Path:
    """Deklaracja powstaje tak jak w programie: `jpk.v7m.generuj` na pustych rejestrach.
    Wysyłka porównuje plik z bieżącymi danymi (C119#1), więc podstawiony przykład MF
    odmawiałby zgodności; walidację wobec schemy zapewnia generator."""
    _zapisz_nadwyzke_otwarcia_testu(conn, okres, Decimal("0"))
    jpk_v7m.generuj(conn, _cfg(tmp_path), okres)
    wiersz = conn.execute(
        "SELECT sciezka_xml FROM jpk_v7m_deklaracja WHERE okres = ?", (okres,)
    ).fetchone()
    return Path(wiersz[0])


def _odrzucenie_w_rejestrze(conn: sqlite3.Connection, okres: str, wyslano_ts: str) -> None:
    conn.execute(
        "INSERT INTO jpk_v7m_wysylka (okres, tryb_autoryzacji, srodowisko, status, komunikat_bledu, wyslano_ts) "
        "VALUES (?, 'token_eus', 'prod', 'odrzucone', 'Błąd schemy', ?)",
        (okres, wyslano_ts),
    )
    conn.commit()


def test_panel_po_odrzuceniu_pozwala_wyslac_gdy_xml_nowszy(tmp_path, conn):
    """C187#6: bramka odrzuciła JPK_V7M, właściciel poprawił dane i wygenerował plik od nowa. Odrzucenie jest z
    2000-01-01, XML z dzisiaj (późniejszy), próby otwartej nie ma. Serwis wysyłkę przepuszcza, więc panel ma
    dać `mozna_wyslac=True`. Przed poprawką gałąź „odrzucone” blokowała na stałe: wynik False."""
    from eliczydlo.uslugi import rozliczenie

    _wstaw_deklaracje(conn, tmp_path, "2026-08")
    _odrzucenie_w_rejestrze(conn, "2026-08", "2000-01-01T00:00:00.000Z")

    pozycja = rozliczenie._pozycja_jpk_vat(conn, "2026-08", kwartalna=False)

    assert pozycja.mozna_wyslac is True
    assert pozycja.powod_odmowy == ""


def test_otwarta_proba_po_odrzuceniu_blokuje_panel_mimo_nowego_xml(tmp_path, conn):
    """C187#6: po odrzuceniu (2000-01-01) nowy XML, ale ponowna wysyłka zawisła na timeoucie: wiersz próby bez
    `zakonczono_ts`. Panel ma pokazać nierozstrzygniętą próbę, a nie „popraw i wygeneruj ponownie”, i zablokować
    wysyłkę. Przed poprawką gałąź „odrzucone” nie sprawdzała próby: powód zaczynał się od „Poprzednia wysyłka”."""
    from eliczydlo.uslugi import rozliczenie

    _wstaw_deklaracje(conn, tmp_path, "2026-08")
    _odrzucenie_w_rejestrze(conn, "2026-08", "2000-01-01T00:00:00.000Z")
    conn.execute(
        "INSERT INTO proba_wysylki_jpk (okres, srodowisko, tryb_autoryzacji) VALUES ('2026-08', 'prod', 'token_eus')"
    )
    conn.commit()

    pozycja = rozliczenie._pozycja_jpk_vat(conn, "2026-08", kwartalna=False)

    assert pozycja.mozna_wyslac is False
    assert pozycja.powod_odmowy.startswith("Nierozstrzygnięta poprzednia próba wysyłki na bramkę 'prod'")


def test_odrzucenie_nowsze_niz_xml_nadal_blokuje_panel(tmp_path, conn):
    """C187#6, granica: odrzucenie z 2999-01-01 jest PÓŹNIEJSZE niż XML, więc XML nie powstał po odrzuceniu.
    Panel ma dalej zablokować wysyłkę i kazać poprawić dane (`mozna_wyslac=False`)."""
    from eliczydlo.uslugi import rozliczenie

    _wstaw_deklaracje(conn, tmp_path, "2026-08")
    _odrzucenie_w_rejestrze(conn, "2026-08", "2999-01-01T00:00:00.000Z")

    pozycja = rozliczenie._pozycja_jpk_vat(conn, "2026-08", kwartalna=False)

    assert pozycja.mozna_wyslac is False
    assert pozycja.powod_odmowy == "Poprzednia wysyłka odrzucona — popraw dane i wygeneruj JPK ponownie."


def _odpowiedz_init() -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "ReferenceNumber": _REF,
            "RequestToUploadFileList": [
                {
                    "BlobName": f"blob-{_REF}",
                    "FileName": "czesc1.zip",
                    "Url": f"https://magazyn.test/{_REF}/czesc1.zip",
                    "Method": "PUT",
                    "HeaderList": [{"Key": "x-ms-blob-type", "Value": "BlockBlob"}],
                }
            ],
        },
    )


def _mock_handler_sukces(request: httpx.Request) -> httpx.Response:
    sciezka = request.url.path
    if sciezka == "/api/Storage/InitUploadSigned":
        return _odpowiedz_init()
    if sciezka.endswith(".zip"):
        return httpx.Response(201)
    if sciezka == "/api/Storage/FinishUpload":
        return httpx.Response(200, json={})
    if sciezka.startswith("/api/Storage/Status/"):
        return httpx.Response(
            200,
            json={"Code": 200, "Description": "Przyjęto", "Details": "", "Upo": _UPO_BYTES.decode()},
        )
    raise AssertionError(f"nieoczekiwane żądanie: {request.method} {request.url}")


def _mock_handler_odrzucenie(request: httpx.Request) -> httpx.Response:
    if request.url.path == "/api/Storage/InitUploadSigned":
        return httpx.Response(400, json={"Code": 20001, "Message": "Metadane odrzucone"})
    raise AssertionError(f"nieoczekiwane żądanie: {request.method} {request.url}")


def _mock_handler_nie_wolno(request: httpx.Request) -> httpx.Response:
    """Każde żądanie to błąd: test używa go tam, gdzie straż ma odmówić przed siecią."""
    raise AssertionError(f"żądanie nie powinno dojść do bramki: {request.method} {request.url}")


def _mock_handler_zerwane_polaczenie(request: httpx.Request) -> httpx.Response:
    """Zerwanie na FinishUpload: wcześniej deklaracja na pewno nie jest zgłoszona i próba zamyka się sama."""
    if request.url.path == "/api/Storage/FinishUpload":
        raise httpx.ConnectTimeout("połączenie zerwane w trakcie żądania", request=request)
    return _mock_handler_sukces(request)


def _proby(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    conn.row_factory = sqlite3.Row
    return conn.execute("SELECT * FROM proba_wysylki_jpk ORDER BY id").fetchall()


def _proby_rodzaju(conn: sqlite3.Connection, rodzaj: str) -> list[sqlite3.Row]:
    """Próby wysyłki danego rodzaju: `v7m` z `proba_wysylki_jpk`, `v7k` z `proba_wysylki_jpk_v7k`."""
    conn.row_factory = sqlite3.Row
    return conn.execute(f"SELECT * FROM {_DROGI_DOPYTANIA[rodzaj][1]} ORDER BY id").fetchall()


def _wyslij_drogi(rodzaj: str, cfg, conn, kontekst, client, srodowisko: str):
    """Wysyłka JPK_V7M albo JPK_V7K za okres tego rodzaju, ta sama usługa co w CLI i oknie."""
    okres = _DROGI_DOPYTANIA[rodzaj][0]
    if rodzaj == "v7m":
        return uslugi_jpk.wyslij_v7m_i_zapisz(
            cfg, conn, okres, srodowisko=srodowisko, client=client, kontekst=kontekst
        )
    return uslugi_jpk.wyslij_v7k_i_zapisz(
        cfg, conn, okres, srodowisko=srodowisko, client=client, kontekst=kontekst
    )


# --- odmowy przed wierszem próby ---------------------------------------------


def test_brak_wygenerowanego_jpk_rzuca_czytelny_wyjatek(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    with pytest.raises(VatJpkError, match="2026-08"):
        uslugi_jpk.wyslij_v7m_i_zapisz(cfg, conn, "2026-08", srodowisko="test", kontekst=kontekst)


def test_nieznane_srodowisko_odmawia_bez_wiersza_proby(tmp_path, conn, kontekst):
    """Odmowa nie jest nierozstrzygniętą wysyłką — nic nie wyszło, więc nie
    wolno jej zostawiać śladu blokującego kolejne podejście."""
    cfg = _cfg(tmp_path)
    _wstaw_deklaracje(conn, tmp_path, "2026-08")

    with pytest.raises(KonfiguracjaError, match="demo"):
        uslugi_jpk.wyslij_v7m_i_zapisz(cfg, conn, "2026-08", srodowisko="demo", kontekst=kontekst)

    assert _proby(conn) == []
    assert conn.execute("SELECT COUNT(*) FROM jpk_v7m_wysylka").fetchone()[0] == 0


def test_prod_bez_certyfikatu_mf_odmawia_przed_wierszem_proby(
    tmp_path, conn, kontekst, monkeypatch
):
    """Produkcja bez źródła MF (certyfikat klucza publicznego MF nie leży w
    pakiecie) odmawia z komunikatem, czego brakuje, i nie zostawia wiersza
    próby: odmowa konfiguracji nie jest nierozstrzygniętą wysyłką, a ślad
    bez `zakonczono_ts` blokowałby kolejne podejście już po uzupełnieniu
    pliku. Adres bramki broni się sam — odczyt `base_url_prod` z configu
    odmawia jego braku w tym samym miejscu."""
    monkeypatch.setattr(jpk_szyfrowanie, "_KATALOG_CERTYFIKATOW", tmp_path)
    cfg = _cfg(tmp_path)
    _wstaw_deklaracje(conn, tmp_path, "2026-08")

    with pytest.raises(VatJpkError, match="mf-prod.pem"):
        uslugi_jpk.wyslij_v7m_i_zapisz(cfg, conn, "2026-08", srodowisko="prod", kontekst=kontekst)

    assert _proby(conn) == []
    assert conn.execute("SELECT COUNT(*) FROM jpk_v7m_wysylka").fetchone()[0] == 0

def test_plik_poza_schematem_odmawia_przed_wierszem_proby(tmp_path, conn, kontekst):
    """Plik deklaracji zmieniony po generowaniu nie idzie do urzędu:
    walidacja XSD stoi w krótkiej transakcji PRZED `proba_wysylki_jpk`,
    więc odmowa nie zostawia otwartego wiersza próby."""
    cfg = _cfg(tmp_path)
    sciezka_xml = _wstaw_deklaracje(conn, tmp_path, "2026-08")
    sciezka_xml.write_bytes(b"<JPK/>")  # zmiana po generowaniu

    with pytest.raises(VatJpkError, match=r"JPK_V7M\(3\)"):
        uslugi_jpk.wyslij_v7m_i_zapisz(cfg, conn, "2026-08", srodowisko="test", kontekst=kontekst)

    assert _proby(conn) == []
    assert conn.execute("SELECT COUNT(*) FROM jpk_v7m_wysylka").fetchone()[0] == 0


@pytest.mark.parametrize(
    ("srodowisko", "stary_adres"),
    [
        ("test", "https://bramka-test.jpk.mf.gov.pl/api"),
        ("prod", "https://bramka.jpk.mf.gov.pl/api"),
    ],
)
def test_stary_adres_bramki_z_wydania_010_odmawia_bez_wysylki(
    tmp_path, conn, kontekst, srodowisko, stary_adres
):
    """Config z 0.1.0 wskazuje stary host bramki. Odmowa stoi przed wierszem
    próby i przed żadaniem do sieci, a adres nie jest podmieniany po cichu."""
    cfg = _cfg(tmp_path)
    cfg.dane_surowe["jpk"]["bramka"][f"base_url_{srodowisko}"] = stary_adres
    _wstaw_deklaracje(conn, tmp_path, "2026-08")
    zapytania: list[httpx.Request] = []

    def obsluz(request: httpx.Request) -> httpx.Response:
        zapytania.append(request)
        return httpx.Response(500)

    with pytest.raises(KonfiguracjaError, match="stary adres bramki") as info:
        uslugi_jpk.wyslij_v7m_i_zapisz(
            cfg,
            conn,
            "2026-08",
            srodowisko=srodowisko,
            kontekst=kontekst,
            client=httpx.Client(transport=httpx.MockTransport(obsluz)),
        )

    assert info.value.kod == "konfiguracja.jpk_bramka_stary_adres"
    assert f'base_url_{srodowisko} = "{stary_adres}"' in str(info.value)
    assert 'base_url_test = "https://test-e-dokumenty.mf.gov.pl"' in str(info.value)
    assert 'base_url_prod = "https://e-dokumenty.mf.gov.pl"' in str(info.value)
    assert zapytania == []
    assert _proby(conn) == []
    assert conn.execute("SELECT COUNT(*) FROM jpk_v7m_wysylka").fetchone()[0] == 0


def test_adres_bramki_z_szablonu_przechodzi_i_zgadza_sie_z_szablonem(tmp_path):
    """Nowe adresy z `JPK_BRAMKA_ADRESY` przechodzą bez zmian i są tymi samymi,
    które wpisuje szablon nowego configu, więc komunikat odmowy nie podaje innych."""
    cfg = _cfg(tmp_path)
    for srodowisko, adres in JPK_BRAMKA_ADRESY.items():
        cfg.dane_surowe["jpk"]["bramka"][f"base_url_{srodowisko}"] = adres
        assert cfg.jpk_bramka_base_url(srodowisko) == adres
        assert f'base_url_{srodowisko} = "{adres}"' in uslugi_inicjacja.SZABLON_CONFIG


# --- JPK_V7K (kwartalny): ta sama kompozycja co V7M, inne tabele --------------


def _profil_v7k(conn: sqlite3.Connection, *, czestotliwosc: str) -> None:
    """Zmiana profilu od 14.07 domyka profil miesięczny z fixture `conn`."""
    from eliczydlo.podatki import profil as podatki_profil

    podatki_profil.zaplanuj_zmiane(
        conn,
        obowiazuje_od=date(2026, 7, 1),
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk=czestotliwosc,
        metoda_kasowa=False,
        kod_urzedu_skarbowego="0202",
        nazwa_urzedu="Urząd Skarbowy w Bolesławcu",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )


def _wstaw_deklaracje_v7k(
    conn: sqlite3.Connection, tmp_path: Path, okres: str, xml: bytes
) -> Path:
    sciezka_xml = tmp_path / f"JPK_V7K_{okres}.xml"
    sciezka_xml.write_bytes(xml)
    conn.execute(
        "INSERT INTO jpk_v7k_deklaracja (okres, z_deklaracja, sciezka_xml, p_62_do_przeniesienia) "
        "VALUES (?, 1, ?, '0')",
        (okres, str(sciezka_xml)),
    )
    conn.commit()
    return sciezka_xml


def test_v7k_plik_poza_schematem_odmawia_przed_wierszem_proby(tmp_path, conn, kontekst):
    """Plik JPK_V7K zmieniony po generowaniu nie idzie do urzędu. Odmowa stoi
    po bramce metody, środowiska i trybu autoryzacji, a przed wierszem próby.
    Test przechodzi te bramki, więc też dowodzi, że ich nazwy w `jpk.bramka`
    i `jpk.szyfrowanie` istnieją: w tej gałęzi wołano nieistniejące nazwy i każda
    wysyłka V7K kończyła się AttributeError, zanim doszła do XSD."""
    cfg = _cfg(tmp_path)
    _profil_v7k(conn, czestotliwosc="kwartalna")
    _wstaw_deklaracje_v7k(conn, tmp_path, "2026-10", b"<JPK/>")

    with pytest.raises(VatJpkError) as info:
        uslugi_jpk.wyslij_v7k_i_zapisz(cfg, conn, "2026-10", srodowisko="test", kontekst=kontekst)

    assert info.value.kod == "jpk.wysylka_plik_poza_schematem"
    assert "JPK_V7K(3)" in str(info.value)
    assert conn.execute("SELECT COUNT(*) FROM proba_wysylki_jpk_v7k").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM jpk_v7k_wysylka").fetchone()[0] == 0


def _profil_v7m_od(conn: sqlite3.Connection, *, status_vat: str, czestotliwosc: str, od: date) -> None:
    """Zmiana profilu od `od` domyka profil z fixture `conn` (miesięczny, czynny od 1.01.2026)."""
    from eliczydlo.podatki import profil as podatki_profil

    podatki_profil.zaplanuj_zmiane(
        conn,
        obowiazuje_od=od,
        forma_opodatkowania="liniowy",
        status_vat=status_vat,
        czestotliwosc_jpk=czestotliwosc,
        metoda_kasowa=False,
        kod_urzedu_skarbowego="0202",
        nazwa_urzedu="Urząd Skarbowy w Bolesławcu",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
        # Zwolniony musi odpowiedzieć, czy działalność jest wyłączona z art. 113 ust. 13 (`wymagaj_odpowiedzi_art113`);
        # pusta krotka to „brak wyłączeń”. Czynny nie ma tego pytania.
        wylaczenia_art113=() if status_vat == "zwolniony" else None,
    )


@pytest.mark.parametrize(
    ("status_vat", "czestotliwosc", "kod"),
    [
        ("czynny", "kwartalna", "jpk.v7m_metoda_kwartalna"),
        ("zwolniony", "miesieczna", "jpk.v7m_vat_nie_dotyczy"),
        ("niezarejestrowany", "miesieczna", "jpk.v7m_vat_nie_dotyczy"),
    ],
)
def test_v7m_odmawia_przy_metodzie_z_okresu_bez_wiersza_proby(
    tmp_path, conn, kontekst, status_vat, czestotliwosc, kod
):
    """Brama JPK_V7M patrzy na stan z OKRESU, nie na dzisiejszy status VAT. Okres
    sierpnia 2026 trafia w profil kwartalny albo zwolniony (od 1.07), więc generacja i
    wysyłka V7M odmawiają przed wierszem próby, a plik nie idzie do urzędu."""
    cfg = _cfg(tmp_path)
    _profil_v7m_od(conn, status_vat=status_vat, czestotliwosc=czestotliwosc, od=date(2026, 7, 1))
    # Bez wiersza deklaracji: generator V7M za ten okres nie powstaje (kwartalnik nie ma P_39 miesięcznego), a brama
    # `_wymagaj_metody_miesiecznej` odmawia przed odczytem wiersza, więc odmowa nie zależy od jego istnienia.

    with pytest.raises(VatJpkError) as info:
        uslugi_jpk.wyslij_v7m_i_zapisz(cfg, conn, "2026-08", srodowisko="test", kontekst=kontekst)

    assert info.value.kod == kod
    assert _proby(conn) == []
    assert conn.execute("SELECT COUNT(*) FROM jpk_v7m_wysylka").fetchone()[0] == 0


def test_v7m_generacja_odmawia_bez_metody_z_okresu(tmp_path, conn, kontekst):
    """Okres częściowo objęty profilem i bez dnia czynnego (`None`) to odmowa
    generacji, nie zgadnięta metoda miesięczna. Config mówi „czynny", profil
    zaczyna się dopiero 1.09, a okres to sierpień — dni bez profilu nie wolno
    domykać configiem, bo obok nich są dni, które profil już opisuje."""
    cfg = _cfg(tmp_path, status_vat="czynny")
    conn.execute("DELETE FROM profil_podatkowy")
    conn.commit()
    _profil_v7m_od(conn, status_vat="czynny", czestotliwosc="miesieczna", od=date(2026, 9, 1))

    with pytest.raises(VatJpkError) as info:
        uslugi_jpk.generuj_v7m(cfg, conn, "2026-08", kontekst=kontekst)

    assert info.value.kod == "jpk.v7m_brak_profilu"
    assert conn.execute("SELECT COUNT(*) FROM jpk_v7m_deklaracja").fetchone()[0] == 0


def _wstaw_fakture(
    conn: sqlite3.Connection,
    *,
    numer: str,
    nr_w_roku: int,
    status: str,
    tryb: str,
    offline_przypadek: str | None = None,
    data_sprzedazy: str = "2026-08-20",
    data_wystawienia: str = "2026-08-20",
    usluga_budowlana: int = 0,
    zastepuje: int | None = None,
) -> int:
    """Faktura sprzedaży FV bez numeru KSeF, z podanym statusem i trybem wystawienia (`online` albo `offline`)."""
    cur = conn.execute(
        """
        INSERT INTO faktura_sprzedazy (
            numer, rok, nr_w_roku, data_wystawienia, data_sprzedazy,
            sprzedawca_nip, nabywca_nip, nabywca_nazwa, nabywca_adres,
            tryb_vat, netto, vat, brutto, status, nr_ksef, seria,
            tryb_wystawienia, offline_przypadek, usluga_budowlana, zastepuje_fakture_id
        ) VALUES (
            ?, 2026, ?, ?, ?,
            '1122003017', '1111111111', 'Nabywca', 'ul. Testowa 2, Kraków',
            'vat', '1000.00', '230.00', '1230.00', ?, NULL, 'FV',
            ?, ?, ?, ?
        )
        """,
        (
            numer, nr_w_roku, data_wystawienia, data_sprzedazy,
            status, tryb, offline_przypadek, usluga_budowlana, zastepuje,
        ),
    )
    conn.commit()
    return cur.lastrowid


def _faktura_odrzucona(
    conn: sqlite3.Connection, *, numer: str, nr_w_roku: int, tryb: str, offline_przypadek: str | None
) -> int:
    """Faktura sprzedaży sierpnia 2026 odrzucona przez KSeF, bez numeru KSeF. `tryb` to `online` albo `offline`."""
    return _wstaw_fakture(
        conn, numer=numer, nr_w_roku=nr_w_roku, status="odrzucona", tryb=tryb, offline_przypadek=offline_przypadek
    )


def test_v7m_przechodzi_przy_odrzuconej_online_bez_zastapienia(tmp_path, conn, kontekst):
    """Online odrzucona faktura sierpnia nie weszła do obrotu: nie ma wiersza rejestru VAT i nie ma czego zdjąć,
    więc JPK za sierpień powstaje bez zastąpienia. Przed poprawką bramka odmawiała i każała wystawiać zastępstwo
    faktury, której sprzedaż nigdy nie była w księgach."""
    cfg = _cfg(tmp_path)
    _przygotuj_kpir(conn)
    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-08", Decimal("0"))
    _faktura_odrzucona(conn, numer="FV/2026/21", nr_w_roku=21, tryb="online", offline_przypadek=None)

    uslugi_jpk.generuj_v7m(cfg, conn, "2026-08", kontekst=kontekst)

    assert conn.execute("SELECT COUNT(*) FROM jpk_v7m_deklaracja").fetchone()[0] == 1


def test_v7m_odmawia_gdy_faktura_wyslana_nie_ma_numeru_ksef(tmp_path, conn, kontekst):
    """Faktura sierpnia wysłana do KSeF, której KSeF jeszcze nie podał numeru, ma wiersz rejestru VAT w sierpniu.
    Bez numeru JPK zapisałby ją jako BFK bez żadnego ostrzeżenia, więc brama odmawia, podaje numer faktury
    i polecenie `ksef pull`. Przed poprawką JPK za sierpień powstawał z tą fakturą bez odmowy."""
    cfg = _cfg(tmp_path)
    _przygotuj_kpir(conn)
    # Faktura musi być `wyslana` bez numeru KSeF. Domyślny numer z fixtury sprawiłby, że bramka jej nie widzi, a test
    # sprawdzałby coś innego. Zasilanie rejestru VAT przyjmuje `wyslana`, tak jak przy wysyłce online w `uslugi/faktury.py`.
    faktura = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/51", status="wyslana", nr_ksef=None, data="2026-08-05",
        pozycje=(("23", "1000.00", "230.00"),),
    )
    _ksieguj_sprzedaz(conn, faktura, data=date(2026, 8, 5), netto="1000.00")
    rv.zasilanie_sprzedaz(conn, faktura)
    conn.execute("UPDATE faktura_sprzedazy SET ksef_session_ref = 'SESJA-JPK-1' WHERE id = ?", (faktura,))
    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-08", Decimal("0"))

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_jpk.generuj_v7m(cfg, conn, "2026-08", kontekst=kontekst)

    assert blad.value.kod == "jpk.brak_numeru_ksef"
    assert "FV/2026/51" in str(blad.value)
    assert "ksef pull" in str(blad.value)
    assert conn.execute("SELECT COUNT(*) FROM jpk_v7m_deklaracja").fetchone()[0] == 0


def test_v7m_odmawia_gdy_zastepcza_tez_odrzucona_w_innym_miesiacu(tmp_path, conn, kontekst):
    """Offline odrzucona FV/2026/31 z sierpnia ma zastępczą FV/2026/32 odrzuconą we wrześniu. Zastępcza nie
    zastępuje, więc sierpniowy JPK odmawia. Przed poprawką sama obecność zastępczej zdejmowała FV/2026/31 z bramki."""
    cfg = _cfg(tmp_path)
    odrzucona = _faktura_odrzucona(conn, numer="FV/2026/31", nr_w_roku=31, tryb="offline", offline_przypadek="awaria")
    _wstaw_fakture(
        conn, numer="FV/2026/32", nr_w_roku=32, status="odrzucona", tryb="online",
        data_sprzedazy="2026-09-02", data_wystawienia="2026-09-02", zastepuje=odrzucona,
    )

    with pytest.raises(VatJpkError) as info:
        uslugi_jpk.generuj_v7m(cfg, conn, "2026-08", kontekst=kontekst)

    assert info.value.kod == "jpk.odrzucona_bez_zastepstwa"
    assert "FV/2026/31" in str(info.value)
    assert conn.execute("SELECT COUNT(*) FROM jpk_v7m_deklaracja").fetchone()[0] == 0


def test_v7m_odmawia_gdy_lancuch_dwoch_odrzuconych_bez_przyjetej(tmp_path, conn, kontekst):
    """Offline odrzucona FV/2026/31 i jej zastępcza FV/2026/32, też odrzucona (online), w tym samym miesiącu.
    Koniec łańcucha nie jest przyjęty, więc sprzedaż nie ma zastąpienia i bramka odmawia z numerem FV/2026/31.
    Zastępcza odrzucona online nie wchodzi do obrotu, więc nie jest na liście do zastąpienia."""
    odrzucona = _faktura_odrzucona(conn, numer="FV/2026/31", nr_w_roku=31, tryb="offline", offline_przypadek="awaria")
    _wstaw_fakture(
        conn, numer="FV/2026/32", nr_w_roku=32, status="odrzucona", tryb="online", zastepuje=odrzucona,
    )

    with pytest.raises(VatJpkError) as info:
        uslugi_jpk._wymagaj_zastapienia_odrzuconych(conn, "2026-08", "2026-08")

    assert info.value.kod == "jpk.odrzucona_bez_zastepstwa"
    assert "FV/2026/31" in str(info.value)
    assert "FV/2026/32" not in str(info.value)


def test_v7m_przechodzi_gdy_lancuch_konczy_sie_przyjeta(tmp_path, conn, kontekst):
    """Offline FV/2026/31 odrzucona, FV/2026/32 odrzucona zastępuje ją, FV/2026/33 przyjęta zastępuje FV/2026/32.
    Koniec łańcucha przyjęty zastępuje oba ogniwa, więc bramka nie odmawia i JPK za sierpień powstaje."""
    cfg = _cfg(tmp_path)
    _przygotuj_kpir(conn)
    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-08", Decimal("0"))
    odrzucona = _faktura_odrzucona(conn, numer="FV/2026/31", nr_w_roku=31, tryb="offline", offline_przypadek="awaria")
    posrednia = _wstaw_fakture(
        conn, numer="FV/2026/32", nr_w_roku=32, status="odrzucona", tryb="online", zastepuje=odrzucona,
    )
    _wstaw_fakture(
        conn, numer="FV/2026/33", nr_w_roku=33, status="przyjeta", tryb="online", zastepuje=posrednia,
    )

    uslugi_jpk.generuj_v7m(cfg, conn, "2026-08", kontekst=kontekst)

    assert conn.execute("SELECT COUNT(*) FROM jpk_v7m_deklaracja").fetchone()[0] == 1


def test_v7m_odmawia_gdy_zastepstwo_tylko_wyslane_nie_przyjete(tmp_path, conn, kontekst):
    """Offline odrzucona FV/2026/31 ma zastępczą FV/2026/32 wysłaną do KSeF, bez odpowiedzi. Zastępstwo
    zalicza się dopiero po przyjęciu, więc bramka odmawia z numerem FV/2026/31. Przed poprawką każdy status
    spoza odrzuconej i roboczej (także `wyslana`) zdejmował ją z bramki."""
    cfg = _cfg(tmp_path)
    odrzucona = _faktura_odrzucona(conn, numer="FV/2026/31", nr_w_roku=31, tryb="offline", offline_przypadek="awaria")
    _wstaw_fakture(
        conn, numer="FV/2026/32", nr_w_roku=32, status="wyslana", tryb="online", zastepuje=odrzucona,
    )

    with pytest.raises(VatJpkError) as info:
        uslugi_jpk.generuj_v7m(cfg, conn, "2026-08", kontekst=kontekst)

    assert info.value.kod == "jpk.odrzucona_bez_zastepstwa"
    assert "FV/2026/31" in str(info.value)
    assert conn.execute("SELECT COUNT(*) FROM jpk_v7m_deklaracja").fetchone()[0] == 0


def test_v7m_okres_bramki_z_obowiazku_vat_a_nie_z_daty_sprzedazy(tmp_path, conn, kontekst):
    """Budowlana offline odrzucona FV/2026/41: sprzedaż 31.07, wystawienie 3.08. Okres VAT to sierpień
    (art. 19a ust. 5 pkt 3 lit. a z wystawienia, reguła jak w `zasilanie_sprzedaz`), więc lipcowy JPK nie jest
    blokowany, a sierpniowy odmawia. Przed poprawką bramka liczyła okres z 31.07 i blokowała lipiec."""
    cfg = _cfg(tmp_path)
    _wstaw_fakture(
        conn, numer="FV/2026/41", nr_w_roku=41, status="odrzucona", tryb="offline", offline_przypadek="awaria",
        data_sprzedazy="2026-07-31", data_wystawienia="2026-08-03", usluga_budowlana=1,
    )

    uslugi_jpk._wymagaj_zastapienia_odrzuconych(conn, "2026-07", "2026-07")

    with pytest.raises(VatJpkError) as info:
        uslugi_jpk.generuj_v7m(cfg, conn, "2026-08", kontekst=kontekst)

    assert info.value.kod == "jpk.odrzucona_bez_zastepstwa"
    assert "FV/2026/41" in str(info.value)


def test_v7k_odmawia_gdy_odrzucona_w_pierwszym_miesiacu_kwartalu(tmp_path, conn, kontekst):
    """Offline odrzucona FV/2026/42 z lipca (pierwszy miesiąc III kwartału) blokuje JPK_V7K za wrzesień: kwartalny
    plik obejmuje lipiec, sierpień i wrzesień. Przed poprawką brama sprawdzała tylko wrzesień i przepuszczała plik."""
    cfg = _cfg(tmp_path)
    _profil_v7k(conn, czestotliwosc="kwartalna")
    _wstaw_fakture(
        conn, numer="FV/2026/42", nr_w_roku=42, status="odrzucona", tryb="offline", offline_przypadek="awaria",
        data_sprzedazy="2026-07-10", data_wystawienia="2026-07-10",
    )

    with pytest.raises(VatJpkError) as info:
        uslugi_jpk.generuj_v7k(cfg, conn, "2026-09", kontekst=kontekst)

    assert info.value.kod == "jpk.odrzucona_bez_zastepstwa"
    assert "FV/2026/42" in str(info.value)
    assert conn.execute("SELECT COUNT(*) FROM jpk_v7k_deklaracja").fetchone()[0] == 0


def test_v7m_odmawia_przy_odrzuconej_offline_w_obiegu_i_nazywa_ja(tmp_path, conn, kontekst):
    """Faktura offline (`awaria`) była w obiegu: w KPiR i rejestrze VAT od wystawienia, a dosyłka ją odrzuciła.
    Zdjęcie ujęcia wymaga zastąpienia, więc odmowa nazywa ją osobno jako "w obiegu". Bez tego rozróżnienia
    komunikat nie mówił, że ujęcie już jest w księgach."""
    cfg = _cfg(tmp_path)
    _faktura_odrzucona(conn, numer="FV/2026/22", nr_w_roku=22, tryb="offline", offline_przypadek="awaria")

    with pytest.raises(VatJpkError) as info:
        uslugi_jpk.generuj_v7m(cfg, conn, "2026-08", kontekst=kontekst)

    assert info.value.kod == "jpk.odrzucona_bez_zastepstwa"
    assert "FV/2026/22" in str(info.value)
    assert "offline, odrzucone przy dosyłce" in str(info.value)


def test_v7m_przechodzi_po_zamknieciu_szkicu_offline_bez_proby(tmp_path, conn, kontekst):
    """Szkic `robocza` offline, który nigdy nie wyszedł do KSeF, zamknięty bez próby wysyłki trafia na listę odrzuconych,
    ale nie był w obiegu: nie ma ujęcia do zdjęcia, więc bramka nie odmawia i JPK za sierpień powstaje."""
    cfg = _cfg(tmp_path)
    _przygotuj_kpir(conn)
    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-08", Decimal("0"))
    szkic_id = _wstaw_fakture(
        conn, numer="FV/2026/23", nr_w_roku=23, status="robocza", tryb="offline", offline_przypadek="awaria",
    )
    ksef_rozstrzygnij.zamknij_szkic_nie_do_ponowienia(
        cfg, conn, szkic_id, uzasadnienie="nabywca się pomylił", potwierdzono=True,
    )
    assert conn.execute("SELECT status FROM faktura_sprzedazy WHERE id = ?", (szkic_id,)).fetchone()[0] == "odrzucona"

    uslugi_jpk.generuj_v7m(cfg, conn, "2026-08", kontekst=kontekst)

    assert conn.execute("SELECT COUNT(*) FROM jpk_v7m_deklaracja").fetchone()[0] == 1


def test_v7m_odmawia_przy_offline_odrzuconej_po_probie_zamknietej_w_dzienniku(tmp_path, conn, kontekst):
    """Offline odrzucona faktura, której zamknięcie ma wpis `faktura_szkic_zamkniety` z próbą (`proba_id`), była w obiegu:
    bramka nadal odmawia. Wyjątek dotyczy tylko zamknięcia bez próby."""
    cfg = _cfg(tmp_path)
    _przygotuj_kpir(conn)
    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-08", Decimal("0"))
    faktura_id = _faktura_odrzucona(conn, numer="FV/2026/24", nr_w_roku=24, tryb="offline", offline_przypadek="awaria")
    dziennik.zapisz(
        conn, "faktura_szkic_zamkniety", "faktura_sprzedazy",
        dane_przed={"status": "robocza", "proby": [7]},
        dane_po={"status": "odrzucona", "faktura_id": faktura_id, "numer": "FV/2026/24", "proba_id": 7,
                 "proby": [7], "srodowisko": "test", "sposob": "reczny", "powod": "test", "uzasadnienie": "test"},
        encja_id=faktura_id,
    )

    with pytest.raises(VatJpkError) as info:
        uslugi_jpk.generuj_v7m(cfg, conn, "2026-08", kontekst=kontekst)

    assert info.value.kod == "jpk.odrzucona_bez_zastepstwa"
    assert "FV/2026/24" in str(info.value)


def test_v7m_przechodzi_gdy_odrzucona_ma_zastepstwo(tmp_path, conn, kontekst):
    """Faktura zastępcza wskazuje odrzuconą przez `zastepuje_fakture_id`. Ta odrzucona nie blokuje JPK, bo jej
    sprzedaż przeszła do zastępczej. Bez poprawki zastępcza nie była brana pod uwagę przy bramce."""
    cfg = _cfg(tmp_path)
    _przygotuj_kpir(conn)
    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-08", Decimal("0"))
    odrzucona = _faktura_odrzucona(conn, numer="FV/2026/23", nr_w_roku=23, tryb="online", offline_przypadek=None)
    conn.execute(
        """INSERT INTO faktura_sprzedazy (
            numer, rok, nr_w_roku, data_wystawienia, data_sprzedazy,
            sprzedawca_nip, nabywca_nip, nabywca_nazwa, nabywca_adres,
            tryb_vat, netto, vat, brutto, status, nr_ksef, seria, zastepuje_fakture_id
        ) VALUES (
            'FV/2026/24', 2026, 24, '2026-08-21', '2026-08-20',
            '1122003017', '1111111111', 'Nabywca', 'ul. Testowa 2, Kraków',
            'vat', '1000.00', '230.00', '1230.00', 'przyjeta', 'KSEF-ZASTEPCZA', 'FV', ?
        )""",
        (odrzucona,),
    )
    conn.commit()
    _ksieguj_sprzedaz(conn, odrzucona, data=date(2026, 8, 20), netto="1000.00")

    uslugi_jpk.generuj_v7m(cfg, conn, "2026-08", kontekst=kontekst)

    assert conn.execute("SELECT COUNT(*) FROM jpk_v7m_deklaracja").fetchone()[0] == 1


def test_v7m_generacja_przy_zmianie_czestotliwosci_w_miesiacu_nazywa_przyczyne(tmp_path, conn, kontekst):
    """Kwartalna do 14.08, miesięczna od 15.08 (obie czynne): sierpień ma dni
    obu metod, więc `jpk_kwartalny` daje `None` i generacja V7M odmawia. Komunikat
    ma nazywać zmianę częstotliwości, nie tylko kaść „dodaj profil” — profil
    czynny obejmuje cały okres, instrukcja „uzupełnij profil” byłaby fałszywa
    (art. 99 ust. 3 ustawy o VAT: metoda zmienia się od pierwszego dnia kwartału).
    Wiersze zakładam wprost: `zaplanuj_zmiane` odmawia zmiany metody poza
    początkiem kwartału, a ten niespójny stan danych to właśnie przypadek,
    który komunikat ma opisać."""
    from eliczydlo.podatki import profil as podatki_profil

    cfg = _cfg(tmp_path)
    conn.execute("DELETE FROM profil_podatkowy")
    conn.commit()
    wspolne = dict(
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        kod_urzedu_skarbowego="0202",
        nazwa_urzedu="Urząd Skarbowy w Bolesławcu",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )
    podatki_profil.zapisz(
        conn, obowiazuje_od=date(2026, 1, 1), obowiazuje_do=date(2026, 8, 14),
        czestotliwosc_jpk="kwartalna", metoda_kasowa=False, **wspolne,
    )
    # Stan ma być niespójny, więc zmiany metody od 15.08 `zapisz` nie przyjmuje (art. 99 ust. 3). Wiersz wchodzi
    # wprost do bazy, a reguła odmowy zostaje po stronie generatora, który ten test bada.
    conn.execute(
        "INSERT INTO profil_podatkowy (obowiazuje_od, obowiazuje_do, forma_opodatkowania, status_vat, "
        "czestotliwosc_jpk, kod_urzedu_skarbowego, nazwa_urzedu, adres_urzedu, wplaty_ryczaltu) "
        "VALUES ('2026-08-15', NULL, ?, ?, 'miesieczna', ?, ?, ?, 'miesieczna')",
        (
            wspolne["forma_opodatkowania"],
            wspolne["status_vat"],
            wspolne["kod_urzedu_skarbowego"],
            wspolne["nazwa_urzedu"],
            wspolne["adres_urzedu"],
        ),
    )
    conn.commit()

    with pytest.raises(VatJpkError) as info:
        uslugi_jpk.generuj_v7m(cfg, conn, "2026-08", kontekst=kontekst)

    assert info.value.kod == "jpk.v7m_brak_profilu"
    assert "zmieniła się częstotliwość JPK" in str(info.value)
    assert conn.execute("SELECT COUNT(*) FROM jpk_v7m_deklaracja").fetchone()[0] == 0


def test_v7k_metoda_miesieczna_odmawia_bez_wiersza_proby(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _profil_v7k(conn, czestotliwosc="miesieczna")
    _wstaw_deklaracje_v7k(conn, tmp_path, "2026-10", b"<JPK/>")

    with pytest.raises(VatJpkError) as info:
        uslugi_jpk.wyslij_v7k_i_zapisz(cfg, conn, "2026-10", srodowisko="test", kontekst=kontekst)

    assert info.value.kod == "jpk.v7k_metoda_miesieczna"
    assert conn.execute("SELECT COUNT(*) FROM proba_wysylki_jpk_v7k").fetchone()[0] == 0


def test_v7k_pelny_przeplyw_wygenerowany_plik_idzie_i_zapisuje_wynik(tmp_path, conn, kontekst):
    """Generacja JPK_V7K i wysyłka tego samego pliku przez atrapę bramki: wynik
    trafia do `jpk_v7k_wysylka`, a próba zamyka się w `proba_wysylki_jpk_v7k`."""
    cfg = _cfg(tmp_path)
    _profil_v7k(conn, czestotliwosc="kwartalna")
    uslugi_jpk.generuj_v7k(cfg, conn, "2026-10", kontekst=kontekst)

    with httpx.Client(transport=httpx.MockTransport(_mock_handler_sukces)) as client:
        wynik = uslugi_jpk.wyslij_v7k_i_zapisz(
            cfg, conn, "2026-10", srodowisko="test", client=client, kontekst=kontekst
        )

    assert wynik.okres == "2026-10"
    assert wynik.status == "przetworzone"
    assert wynik.wynik.numer_referencyjny == _REF
    # UPO V7K niesie znacznik środowiska jak V7M: testowe nie może wyglądać na złożenie (C315#3).
    assert wynik.sciezka_upo is not None
    assert wynik.sciezka_upo.name == "JPK_V7K_2026-10-TEST-UPO.xml"
    assert wynik.sciezka_upo.read_bytes() == _UPO_BYTES
    conn.row_factory = sqlite3.Row
    wysylka = conn.execute(
        "SELECT * FROM jpk_v7k_wysylka WHERE okres = ?", ("2026-10",)
    ).fetchone()
    assert wysylka["status"] == "przetworzone"
    assert wysylka["numer_referencyjny"] == _REF
    proba = conn.execute(
        "SELECT * FROM proba_wysylki_jpk_v7k WHERE okres = ?", ("2026-10",)
    ).fetchone()
    assert proba["zakonczono_ts"] is not None


# --- pełny przepływ ----------------------------------------------------------


def test_wysylka_sukces_zapisuje_upo_i_wiersz_wysylki(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _wstaw_deklaracje(conn, tmp_path, "2026-08")

    with httpx.Client(transport=httpx.MockTransport(_mock_handler_sukces)) as client:
        wynik = uslugi_jpk.wyslij_v7m_i_zapisz(
            cfg, conn, "2026-08", srodowisko="test", client=client, kontekst=kontekst
        )

    assert wynik.status == "przetworzone"
    assert wynik.wynik.numer_referencyjny == _REF
    assert wynik.sciezka_upo is not None
    assert wynik.sciezka_upo.read_bytes() == _UPO_BYTES
    assert wynik.sciezka_upo.name == "JPK_V7M_2026-08-TEST-UPO.xml"
    assert wynik.srodowisko == "test"

    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT * FROM jpk_v7m_wysylka WHERE okres = ?", ("2026-08",)
    ).fetchone()
    assert wiersz is not None
    assert wiersz["status"] == "przetworzone"
    assert wiersz["numer_referencyjny"] == _REF
    assert wiersz["srodowisko"] == "test"


def test_udana_wysylka_zamyka_probe(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _wstaw_deklaracje(conn, tmp_path, "2026-08")

    with httpx.Client(transport=httpx.MockTransport(_mock_handler_sukces)) as client:
        uslugi_jpk.wyslij_v7m_i_zapisz(cfg, conn, "2026-08", srodowisko="test", client=client, kontekst=kontekst)

    proby = _proby(conn)
    assert len(proby) == 1
    assert proby[0]["zakonczono_ts"] is not None
    assert proby[0]["wynik"] == "przetworzone"
    assert proby[0]["numer_referencyjny"] == _REF
    assert uslugi_jpk.nierozstrzygnieta_proba(conn, "2026-08", "test") is None


def test_ponowna_wysylka_tego_samego_pliku_na_prod_odmawia_przed_bramka(tmp_path, conn, kontekst):
    """Plik przyjęty przez bramkę produkcyjną nie idzie na nią drugi raz: druga wysyłka to druga deklaracja za
    ten sam okres w urzędzie (C098#8). Odmowa stoi przed wierszem próby i przed siecią, więc próby ani wiersza
    złożenia nie przybywa. Na prod odmawia straż UPO (`jpk.upo_istnieje`), bo wiersz pierwszej wysyłki ma ścieżkę UPO.
    Bramka testowa tego nie odmawia: nie składa deklaracji i numeruje UPO (test_druga_i_trzecia_wysylka_testowa...)."""
    cfg = _cfg(tmp_path)
    _wstaw_deklaracje(conn, tmp_path, "2026-08")
    with httpx.Client(transport=httpx.MockTransport(_upo_z_bramki(b"<UPO>PIERWSZE</UPO>"))) as client:
        uslugi_jpk.wyslij_v7m_i_zapisz(cfg, conn, "2026-08", srodowisko="prod", client=client, kontekst=kontekst)

    with httpx.Client(transport=httpx.MockTransport(_mock_handler_nie_wolno)) as client:
        with pytest.raises(VatJpkError) as blad:
            uslugi_jpk.wyslij_v7m_i_zapisz(
                cfg, conn, "2026-08", srodowisko="prod", client=client, kontekst=kontekst
            )

    assert blad.value.kod == "jpk.upo_istnieje"
    assert len(_proby(conn)) == 1
    assert conn.execute("SELECT COUNT(*) FROM jpk_v7m_wysylka").fetchone()[0] == 1


def test_wysylka_odrzucona_zapisuje_wiersz_odrzucone_i_propaguje_wyjatek(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _wstaw_deklaracje(conn, tmp_path, "2026-08")

    with httpx.Client(transport=httpx.MockTransport(_mock_handler_odrzucenie)) as client:
        with pytest.raises(VatJpkError):
            uslugi_jpk.wyslij_v7m_i_zapisz(cfg, conn, "2026-08", srodowisko="test", client=client, kontekst=kontekst)

    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT * FROM jpk_v7m_wysylka WHERE okres = ?", ("2026-08",)
    ).fetchone()
    assert wiersz is not None
    assert wiersz["status"] == "odrzucone"
    assert wiersz["komunikat_bledu"] is not None


def test_awaria_http_zostawia_probe_otwarta_ze_szczegolami_bledu(tmp_path, conn, kontekst):
    """Timeout nie rozstrzyga, czy urząd przyjął deklarację — próba MUSI
    zostać otwarta, a nie zamknięta jako nieudana."""
    cfg = _cfg(tmp_path)
    _wstaw_deklaracje(conn, tmp_path, "2026-08")

    with httpx.Client(transport=httpx.MockTransport(_mock_handler_zerwane_polaczenie)) as client:
        with pytest.raises(VatJpkError) as blad:
            uslugi_jpk.wyslij_v7m_i_zapisz(cfg, conn, "2026-08", srodowisko="test", client=client, kontekst=kontekst)

    assert blad.value.kod == uslugi_jpk.KOD_WYNIK_NIEZNANY
    assert isinstance(blad.value.__cause__, httpx.ConnectTimeout)
    proby = _proby(conn)
    assert len(proby) == 1
    assert proby[0]["zakonczono_ts"] is None
    assert proby[0]["wynik"] is None
    assert "ConnectTimeout" in proby[0]["szczegoly"]
    assert uslugi_jpk.nierozstrzygnieta_proba(conn, "2026-08", "test") is not None


# --- nierozstrzygnięte próby -------------------------------------------------


def test_nierozstrzygnieta_proba_blokuje_ponowna_wysylke(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _wstaw_deklaracje(conn, tmp_path, "2026-08")
    conn.execute(
        "INSERT INTO proba_wysylki_jpk (okres, srodowisko, tryb_autoryzacji) "
        "VALUES ('2026-08', 'test', 'dane_autoryzujace')"
    )
    conn.commit()

    with httpx.Client(transport=httpx.MockTransport(_mock_handler_sukces)) as client:
        with pytest.raises(VatJpkError, match="2026-08"):
            uslugi_jpk.wyslij_v7m_i_zapisz(cfg, conn, "2026-08", srodowisko="test", client=client, kontekst=kontekst)

    # Odmowa nie dokłada kolejnej próby ani wiersza w rejestrze złożeń.
    assert len(_proby(conn)) == 1
    assert conn.execute("SELECT COUNT(*) FROM jpk_v7m_wysylka").fetchone()[0] == 0


@pytest.mark.parametrize("rodzaj", ["v7m", "v7k"])
def test_druga_wysylka_przy_otwartej_probie_podaje_polecenia_dopytania(
    tmp_path, conn, kontekst, monkeypatch, rodzaj
):
    """Otwarta próba blokuje kolejną wysyłkę za ten okres. Odmowa podaje gotowe polecenia `jpk dopytaj-status`
    i `jpk zamknij-probe` z okresem i środowiskiem próby, a nie opis tabeli i przerwanego procesu. Na starym
    kodzie odmowa nie ma tych poleceń, więc asercje na ich treść padają. Kwota nie wchodzi do tego komunikatu."""
    cfg = _przygotuj_droge(rodzaj, tmp_path, conn, kontekst)
    _wyslij_przerwana(rodzaj, cfg, conn, kontekst, monkeypatch)
    okres = _DROGI_DOPYTANIA[rodzaj][0]

    with httpx.Client(transport=httpx.MockTransport(_mock_handler_nie_wolno)) as client:
        with pytest.raises(VatJpkError) as blad:
            if rodzaj == "v7m":
                uslugi_jpk.wyslij_v7m_i_zapisz(
                    cfg, conn, okres, srodowisko="test", client=client, kontekst=kontekst
                )
            else:
                uslugi_jpk.wyslij_v7k_i_zapisz(
                    cfg, conn, okres, srodowisko="test", client=client, kontekst=kontekst
                )

    assert blad.value.kod == "jpk.nierozstrzygnieta_wysylka"
    assert f"jpk dopytaj-status --okres {okres} --srodowisko test" in str(blad.value)
    assert f"jpk zamknij-probe --okres {okres} --srodowisko test --przyjeta NUMER" in str(blad.value)
    assert f"jpk zamknij-probe --okres {okres} --srodowisko test --potwierdzam-odrzucenie" in str(blad.value)
    assert "przerwał" not in str(blad.value)
    assert "zakonczono_ts" not in str(blad.value)
    # Okno i strona nie wpisują poleceń, tylko mają przyciski o tych samych funkcjach. Odmowa ma je nazwać.
    assert "Dopytaj bramkę o status wysyłki" in str(blad.value)
    assert "Zamknij próbę wysyłki" in str(blad.value)


def test_nierozstrzygnieta_proba_jest_osobna_dla_kazdego_srodowiska(tmp_path, conn):
    _wstaw_deklaracje(conn, tmp_path, "2026-08")
    conn.execute(
        "INSERT INTO proba_wysylki_jpk (okres, srodowisko, tryb_autoryzacji) "
        "VALUES ('2026-08', 'test', 'dane_autoryzujace')"
    )
    conn.commit()

    assert uslugi_jpk.nierozstrzygnieta_proba(conn, "2026-08", "test") is not None
    assert uslugi_jpk.nierozstrzygnieta_proba(conn, "2026-08", "prod") is None


def test_zamknieta_proba_nie_blokuje_kolejnej_wysylki(tmp_path, conn, kontekst):
    """Kontrapunkt do testu wyżej: blokuje wyłącznie brak `zakonczono_ts`,
    nie sam fakt wcześniejszej próby."""
    cfg = _cfg(tmp_path)
    _wstaw_deklaracje(conn, tmp_path, "2026-08")
    conn.execute(
        "INSERT INTO proba_wysylki_jpk (okres, srodowisko, tryb_autoryzacji, "
        "zakonczono_ts, wynik) VALUES ('2026-08', 'test', 'dane_autoryzujace', "
        "'2026-08-01T10:00:00.000Z', 'odrzucone')"
    )
    conn.commit()

    with httpx.Client(transport=httpx.MockTransport(_mock_handler_sukces)) as client:
        wynik = uslugi_jpk.wyslij_v7m_i_zapisz(
            cfg, conn, "2026-08", srodowisko="test", client=client, kontekst=kontekst
        )

    assert wynik.status == "przetworzone"
    assert len(_proby(conn)) == 2


# --- odmowa proxy wyjścia (CONNECT) --------------------------------------


def _mock_handler_proxy_odmawia(warunek):
    """Proxy wyjścia odrzuca CONNECT dla żądań spełniających `warunek(sciezka)`;
    reszta przebiega jak udana wysyłka."""

    def obsluz(request: httpx.Request) -> httpx.Response:
        if warunek(request.url.path):
            raise httpx.ProxyError("CONNECT odrzucony przez proxy (403)", request=request)
        return _mock_handler_sukces(request)

    return obsluz


@pytest.mark.parametrize(
    ("warunek", "host", "kod", "zamknieta"),
    [
        (lambda p: p == "/api/Storage/InitUploadSigned", "mock-bramka.test", "jpk.proxy_odmowa", True),
        (lambda p: p.endswith(".zip"), "magazyn.test", "jpk.proxy_odmowa", True),
        (lambda p: p == "/api/Storage/FinishUpload", "mock-bramka.test", "jpk.proxy_odmowa", True),
        (
            lambda p: p.startswith("/api/Storage/Status/"),
            "mock-bramka.test",
            "jpk.proxy_nierozstrzygniete",
            False,
        ),
    ],
    ids=["init", "put-blob", "finish-upload", "status"],
)
@pytest.mark.parametrize("rodzaj", ["v7m", "v7k"])
def test_odmowa_proxy_rozstrzyga_probe_wedlug_kroku(
    tmp_path, conn, kontekst, warunek, host, kod, zamknieta, rodzaj
):
    """Odmowa CONNECT przed FinishUpload: treść nie wyszła, próba zamyka się
    jako odrzucona z kodem i hostem. Odmowa przy Status: bramka mogła już
    przyjąć deklarację, więc próba zostaje otwarta i blokuje ponowną wysyłkę.
    Ta sama reguła dla JPK_V7M i JPK_V7K (C205#11)."""
    okres, tabela_proby, tabela_wysylki, _ = _DROGI_DOPYTANIA[rodzaj]
    cfg = _przygotuj_droge(rodzaj, tmp_path, conn, kontekst)

    with httpx.Client(transport=httpx.MockTransport(_mock_handler_proxy_odmawia(warunek))) as client:
        with pytest.raises(VatJpkError) as blad:
            _wyslij_drogi(rodzaj, cfg, conn, kontekst, client, "test")

    assert blad.value.kod == kod
    assert host in str(blad.value)
    if zamknieta:
        assert "/etc/eliczydlo/proxy-domeny.txt" in str(blad.value)
    else:
        assert "nie wysyłaj deklaracji ponownie" in str(blad.value)

    proby = _proby_rodzaju(conn, rodzaj)
    assert len(proby) == 1
    assert kod in proby[0]["szczegoly"]
    assert host in proby[0]["szczegoly"]
    # Żadnego wiersza złożenia: sesja bramki nie dała wyniku.
    assert conn.execute(f"SELECT COUNT(*) FROM {tabela_wysylki}").fetchone()[0] == 0
    if zamknieta:
        assert proby[0]["zakonczono_ts"] is not None
        assert proby[0]["wynik"] == "odrzucone"
        assert uslugi_jpk.nierozstrzygnieta_proba(conn, okres, "test", tabela=tabela_proby) is None
    else:
        assert proby[0]["zakonczono_ts"] is None
        assert uslugi_jpk.nierozstrzygnieta_proba(conn, okres, "test", tabela=tabela_proby) is not None


# --- nazwa UPO i ostrzeżenie środowiska JPK ----------------------------------


def test_nazwa_upo_testowego_niesie_znacznik_srodowiska():
    assert uslugi_jpk.nazwa_upo("2026-11", "prod") == "JPK_V7M_2026-11-UPO.xml"
    assert uslugi_jpk.nazwa_upo("2026-11", "test") == "JPK_V7M_2026-11-TEST-UPO.xml"


def test_ostrzezenie_zmiany_jpk_mowi_o_bramce_mf_nie_o_ksef():
    ostrzezenie = uslugi_jpk.ostrzezenie_zmiany_srodowiska_jpk("prod", "test")
    assert ostrzezenie is not None
    assert "bramk" in ostrzezenie
    assert "bez mocy złożenia" in ostrzezenie
    assert "KSeF" not in ostrzezenie


def test_ostrzezenie_zmiany_jpk_na_prod_mowi_o_nieodwracalnosci():
    ostrzezenie = uslugi_jpk.ostrzezenie_zmiany_srodowiska_jpk("test", "prod")
    assert ostrzezenie is not None
    assert "nieodwracaln" in ostrzezenie
    assert "KSeF" not in ostrzezenie


@pytest.mark.parametrize("srodowisko", ["test", "prod"])
def test_ostrzezenie_zmiany_jpk_brak_gdy_bez_zmiany(srodowisko):
    assert uslugi_jpk.ostrzezenie_zmiany_srodowiska_jpk(srodowisko, srodowisko) is None


# --- bramka V-9 na treść księgi ----------------------------------------------


def test_miesiac_z_niezaksiegowanym_dowodem_blokuje_wysylke(tmp_path, conn, kontekst):
    """V-9: `wyslij_v7m_i_zapisz` musi wołać `uslugi.rozliczenie
    .waliduj_gotowosc_wysylki` — dokument leżący bez księgowania w
    rozliczanym miesiącu ma zablokować wysyłkę JPK_V7M, zanim cokolwiek
    poleci do urzędu."""
    from eliczydlo.uslugi import dokumenty as uslugi_dokumenty
    from eliczydlo.uslugi import rozliczenie as uslugi_rozliczenie

    cfg = _cfg(tmp_path)
    _wstaw_deklaracje(conn, tmp_path, "2026-08")

    plik = tmp_path / "kwarantanna" / "dowod.pdf"
    plik.parent.mkdir(parents=True, exist_ok=True)
    plik.write_bytes(b"dowod-kosztowy")
    uslugi_dokumenty.zarejestruj_plik(
        conn,
        plik,
        rodzaj="faktura_zakupu",
        kontekst=kontekst,
        data_dokumentu="2026-08-15",
    )
    conn.commit()

    with httpx.Client(transport=httpx.MockTransport(_mock_handler_sukces)) as client:
        with pytest.raises(uslugi_rozliczenie.RozliczenieError, match="2026-08"):
            uslugi_jpk.wyslij_v7m_i_zapisz(
                cfg, conn, "2026-08", srodowisko="test", client=client, kontekst=kontekst
            )

    # Odmowa jest sprzed wiersza próby — nic nie wyszło, więc nie wolno
    # zostawić śladu blokującego kolejne podejście (ten sam wzorzec co przy
    # odmowie nieznanego środowiska wyżej).
    assert _proby(conn) == []
    assert conn.execute("SELECT COUNT(*) FROM jpk_v7m_wysylka").fetchone()[0] == 0


def test_miesiac_bez_problemow_wysyla_normalnie(tmp_path, conn, kontekst):
    """Kontrapunkt do testu wyżej: bramka V-9 nie blokuje miesiąca, w
    którym program nie widzi żadnego nierozliczonego dowodu — regres na
    wszystkie testy powyżej, spisany osobno, żeby nazwać wprost, CZEGO
    dowodzi (a nie tylko że coś tam przeszło)."""
    cfg = _cfg(tmp_path)
    _wstaw_deklaracje(conn, tmp_path, "2026-08")

    with httpx.Client(transport=httpx.MockTransport(_mock_handler_sukces)) as client:
        wynik = uslugi_jpk.wyslij_v7m_i_zapisz(
            cfg, conn, "2026-08", srodowisko="test", client=client, kontekst=kontekst
        )

    assert wynik.status == "przetworzone"


# --- tryb autoryzacji a forma prawna ----------------------------------------


def test_spolka_na_danych_autoryzujacych_odmowiona_bez_wiersza_proby(
    tmp_path, conn, kontekst
):
    """Trzecia bramka stojąca PRZED wierszem próby — obok odmowy
    nieznanego środowiska i bramki V-9 na treść księgi.

    Gdyby odmowa padła dopiero w `jpk.bramka.wyslij` (a tam też stoi,
    świadomie), zdążyłby powstać wiersz `proba_wysylki_jpk` bez
    `zakonczono_ts` — czyli ślad „wyszliśmy i nie wiemy". Ten ślad
    zablokowałby kolejne, POPRAWNE podejście po uzupełnieniu konfiguracji
    i kazał właścicielowi sprawdzać w e-Urzędzie Skarbowym deklarację,
    która nigdy nie opuściła jego komputera."""
    cfg = _cfg(tmp_path, forma_prawna="sp_zoo")
    _wstaw_deklaracje(conn, tmp_path, "2026-08")

    with pytest.raises(KonfiguracjaError, match="dane_autoryzujace"):
        uslugi_jpk.wyslij_v7m_i_zapisz(
            cfg,
            conn,
            "2026-08",
            srodowisko="test",
            tryb_autoryzacji="dane_autoryzujace",
            kontekst=kontekst,
        )

    assert _proby(conn) == []
    assert conn.execute("SELECT COUNT(*) FROM jpk_v7m_wysylka").fetchone()[0] == 0


def test_config_bez_formy_prawnej_te_odmawia_na_danych_autoryzujacych(
    tmp_path, conn, kontekst
):
    """Forma prawna jest czytana BEZ wartości domyślnej: konfiguracja
    sprzed decyzji (bez `[firma] forma_prawna`) nie ma rozpoznawalnej
    drogi autoryzacji i dostaje odmowę konfiguracji, nie przypisanie."""
    cfg = _cfg(tmp_path, forma_prawna=None)
    _wstaw_deklaracje(conn, tmp_path, "2026-08")

    with pytest.raises(KonfiguracjaError, match="forma_prawna"):
        uslugi_jpk.wyslij_v7m_i_zapisz(
            cfg, conn, "2026-08", srodowisko="test", kontekst=kontekst
        )

    assert _proby(conn) == []


# --- poprawki z kontroli: środowisko JPK, odrzucenie, znacznik, UPO ---------


def test_srodowisko_wysylki_jpk_czyta_sekcje_jpk_nie_ksef(tmp_path):
    """JPK ma własne środowisko w `[jpk] srodowisko_domyslne`: zmiana `[ksef]` nie
    może go przestawić, bo bramka e-Dokumenty MF to nie KSeF."""
    cfg = _cfg(tmp_path)
    cfg.dane_surowe["jpk"]["srodowisko_domyslne"] = "prod"
    cfg.dane_surowe["ksef"] = {"srodowisko_domyslne": "test"}
    assert uslugi_jpk.srodowisko_wysylki_jpk(cfg) == "prod"


def test_brak_jpk_srodowisko_domyslne_odmawia_z_nazwa_klucza(tmp_path):
    """Brak klucza to odmowa z jego nazwą; program nie dziedziczy `[ksef]`."""
    cfg = _cfg(tmp_path)
    cfg.dane_surowe["jpk"].pop("srodowisko_domyslne")
    cfg.dane_surowe["ksef"] = {"srodowisko_domyslne": "prod"}
    with pytest.raises(KonfiguracjaError, match="srodowisko_domyslne"):
        uslugi_jpk.srodowisko_wysylki_jpk(cfg)


def test_nazwa_xml_wysylki_testowej_niesie_znacznik_i_miesci_sie_w_wzorcu(tmp_path):
    """Plik wysyłany na bramkę testową ma `-TEST-` w nazwie; mieści się w wzorcu
    schemy InitUpload (5-55 znaków, [a-zA-Z0-9_.-])."""
    assert uslugi_jpk.nazwa_xml_wysylki("2026-11", "prod") == "JPK_V7M_2026-11.xml"
    assert uslugi_jpk.nazwa_xml_wysylki("2026-11", "test") == "JPK_V7M_2026-11-TEST.xml"
    from eliczydlo.jpk import szyfrowanie as jpk_sz

    assert jpk_sz.czysta_nazwa_pliku(uslugi_jpk.nazwa_xml_wysylki("2026-11", "test")) == (
        "JPK_V7M_2026-11-TEST.xml"
    )


def _mock_handler_init_status(kod_http: int, cialo: dict | None, tekst: str | None = None):
    """InitUpload zwraca zadaną odmowę; reszta nie powinna dojść do bramki."""

    def obsluz(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/Storage/InitUploadSigned":
            if cialo is not None:
                return httpx.Response(kod_http, json=cialo)
            return httpx.Response(kod_http, text=tekst or "")
        raise AssertionError(f"nieoczekiwane żądanie: {request.method} {request.url}")

    return obsluz


@pytest.mark.parametrize(
    ("kod_http", "cialo", "tekst", "kod_bledu", "wiersz_odrzucenia", "fragment"),
    [
        # Jawna odmowa z kodem bramki (4xx, JSON z Code): decyzja, próba zamknięta z wierszem 'odrzucone'.
        (400, {"Code": 20001, "Message": "Metadane odrzucone"}, None, "jpk.bramka.odrzucenie", True, "Metadane odrzucone"),
        # 5xx z JSON-em i kodem przed FinishUpload: deklaracja nie doszła do domknięcia, próba zamknięta bez wiersza.
        (503, {"Code": 50301, "Message": "Przeci\u0105\u017cenie"}, None, "jpk.bramka.nie_zgloszono", False, "InitUpload"),
        # 5xx bez JSON-a przed FinishUpload: jak wyżej, bez wiersza rejestru.
        (500, None, "Internal error", "jpk.bramka.nie_zgloszono", False, "InitUpload"),
    ],
    ids=["4xx-z-kodem-odrzuca", "5xx-z-kodem-nie-zgloszono", "5xx-bez-json-nie-zgloszono"],
)
@pytest.mark.parametrize("rodzaj", ["v7m", "v7k"])
def test_odpowiedz_bramki_rozstrzyga_probe_wedlug_decyzji(
    tmp_path, conn, kontekst, kod_http, cialo, tekst, kod_bledu, wiersz_odrzucenia, fragment, rodzaj
):
    """Jawna odmowa bramki (4xx z kodem) zamyka próbę jako odrzuconą i dokłada wiersz rejestru.
    Błąd InitUpload przed FinishUpload (5xx, odpowiedź bez JSON-a) też zamyka próbę, bo deklaracja
    nie została zgłoszona, ale bez wiersza 'odrzucone': to nie była decyzja urzędu. Ta sama reguła
    dla V7M i V7K."""
    okres, tabela_proby, tabela_wysylki, _ = _DROGI_DOPYTANIA[rodzaj]
    cfg = _przygotuj_droge(rodzaj, tmp_path, conn, kontekst)

    with httpx.Client(transport=httpx.MockTransport(_mock_handler_init_status(kod_http, cialo, tekst))) as client:
        with pytest.raises(VatJpkError) as blad:
            _wyslij_drogi(rodzaj, cfg, conn, kontekst, client, "test")

    assert blad.value.kod == kod_bledu
    proby = _proby_rodzaju(conn, rodzaj)
    assert len(proby) == 1
    assert conn.execute(f"SELECT COUNT(*) FROM {tabela_wysylki}").fetchone()[0] == (1 if wiersz_odrzucenia else 0)
    assert proby[0]["zakonczono_ts"] is not None
    assert proby[0]["wynik"] == "odrzucone"
    assert fragment in proby[0]["szczegoly"]
    assert uslugi_jpk.nierozstrzygnieta_proba(conn, okres, "test", tabela=tabela_proby) is None


@pytest.mark.parametrize(
    ("kod_proxy", "wskazowka"),
    [
        ("407 Proxy Authentication Required", "uwierzytelnienia (407)"),
        ("403 Forbidden", "odrzuci\u0142o host (403)"),
    ],
    ids=["407", "403"],
)
@pytest.mark.parametrize("rodzaj", ["v7m", "v7k"])
def test_odmowa_proxy_nazywa_kod_i_wskazowke_innej_tresci(tmp_path, conn, kontekst, kod_proxy, wskazowka, rodzaj):
    """407 to hasło do proxy, 403 to lista domen: operator dostaje wskazówkę zależną
    od kodu, a treść wyjątku z httpcore trafia do komunikatu."""

    def obsluz(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/Storage/InitUploadSigned":
            raise httpx.ProxyError(kod_proxy, request=request)
        raise AssertionError(f"nieoczekiwane żądanie: {request.method} {request.url}")

    cfg = _przygotuj_droge(rodzaj, tmp_path, conn, kontekst)
    with httpx.Client(transport=httpx.MockTransport(obsluz)) as client:
        with pytest.raises(VatJpkError) as blad:
            _wyslij_drogi(rodzaj, cfg, conn, kontekst, client, "test")

    assert kod_proxy in str(blad.value)
    assert wskazowka in str(blad.value)


@pytest.mark.parametrize("rodzaj", ["v7m", "v7k"])
def test_straz_upo_odmawia_gdy_plik_wskazany_przez_inne_srodowisko(tmp_path, conn, kontekst, rodzaj):
    """Stary wiersz testowy wskazuje plik o nazwie produkcyjnej (`<rodzaj>_<okres>-UPO.xml`).
    Wysyłka produkcyjna nie może go nadpisać: straż odmawia przed siecią, bez wiersza próby.
    To samo dla V7M i V7K (C205#11)."""
    okres, tabela_proby, tabela_wysylki, rodzaj_pliku = _DROGI_DOPYTANIA[rodzaj]
    cfg = _przygotuj_droge(rodzaj, tmp_path, conn, kontekst)
    # Deklarację generator zapisał już w tym katalogu, więc mkdir ma tolerować jego istnienie.
    katalog = cfg.sciezka("biezace") / okres[:4] / "jpk"
    katalog.mkdir(parents=True, exist_ok=True)
    plik_stary = katalog / f"{rodzaj_pliku}_{okres}-UPO.xml"
    plik_stary.write_bytes(b"<UPO>testowe</UPO>")
    conn.execute(
        f"INSERT INTO {tabela_wysylki} (okres, tryb_autoryzacji, srodowisko, status, sciezka_upo) "
        "VALUES (?, 'dane_autoryzujace', 'test', 'przetworzone', ?)",
        (okres, str(plik_stary)),
    )
    conn.commit()

    with httpx.Client(transport=httpx.MockTransport(_mock_handler_nie_wolno)) as client:
        with pytest.raises(VatJpkError, match="jpk.upo_kolizja_srodowisk|nadpisa") as blad:
            _wyslij_drogi(rodzaj, cfg, conn, kontekst, client, "prod")

    assert blad.value.kod == "jpk.upo_kolizja_srodowisk"
    assert plik_stary.read_bytes() == b"<UPO>testowe</UPO>"
    assert _proby_rodzaju(conn, rodzaj) == []


def test_przenies_stare_upo_przenosi_plik_i_jest_idempotentne(tmp_path, conn, kontekst):
    """Stare UPO testowe (bez `-TEST-`) przenoszone na nazwę z znacznikiem, wiersz
    dostaje nową ścieżkę, dziennik notuje zmianę; drugie uruchomienie nic nie robi."""
    cfg = _cfg(tmp_path)
    katalog = cfg.sciezka("biezace") / "2026" / "jpk"
    katalog.mkdir(parents=True)
    stary = katalog / "JPK_V7M_2026-08-UPO.xml"
    stary.write_bytes(b"<UPO>testowe</UPO>")
    _wstaw_deklaracje(conn, tmp_path, "2026-08")
    conn.execute(
        "INSERT INTO jpk_v7m_wysylka (okres, tryb_autoryzacji, srodowisko, status, sciezka_upo) "
        "VALUES ('2026-08', 'dane_autoryzujace', 'test', 'przetworzone', ?)",
        (str(stary),),
    )
    conn.commit()

    pierwszy = uslugi_jpk.przenies_stare_upo_testowe(cfg, conn, kontekst=kontekst)
    assert len(pierwszy.przeniesione) == 1
    assert not stary.exists()
    nowy = katalog / "JPK_V7M_2026-08-TEST-UPO.xml"
    assert nowy.read_bytes() == b"<UPO>testowe</UPO>"
    wiersz = conn.execute("SELECT sciezka_upo FROM jpk_v7m_wysylka").fetchone()
    assert wiersz[0] == str(nowy)
    wpisy = conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'jpk_upo_przeniesione'"
    ).fetchone()[0]
    assert wpisy == 1

    drugi = uslugi_jpk.przenies_stare_upo_testowe(cfg, conn, kontekst=kontekst)
    assert drugi.przeniesione == ()
    assert drugi.juz_przeniesione == 1
    assert nowy.read_bytes() == b"<UPO>testowe</UPO>"


def test_przenies_stare_upo_odmawia_gdy_cel_istnieje(tmp_path, conn, kontekst):
    """Nic nie nadpisuje: gdy plik z `-TEST-` już leży, przeniesienie odmawia."""
    cfg = _cfg(tmp_path)
    katalog = cfg.sciezka("biezace") / "2026" / "jpk"
    katalog.mkdir(parents=True)
    stary = katalog / "JPK_V7M_2026-08-UPO.xml"
    stary.write_bytes(b"<UPO>stare</UPO>")
    cel = katalog / "JPK_V7M_2026-08-TEST-UPO.xml"
    cel.write_bytes(b"<UPO>inne</UPO>")
    _wstaw_deklaracje(conn, tmp_path, "2026-08")
    conn.execute(
        "INSERT INTO jpk_v7m_wysylka (okres, tryb_autoryzacji, srodowisko, status, sciezka_upo) "
        "VALUES ('2026-08', 'dane_autoryzujace', 'test', 'przetworzone', ?)",
        (str(stary),),
    )
    conn.commit()

    with pytest.raises(VatJpkError, match="już istnieje"):
        uslugi_jpk.przenies_stare_upo_testowe(cfg, conn, kontekst=kontekst)
    assert stary.read_bytes() == b"<UPO>stare</UPO>"
    assert cel.read_bytes() == b"<UPO>inne</UPO>"


def test_zamknij_probe_wymaga_nierozstrzygnietej_proby_i_zapisuje_dziennik(tmp_path, conn, kontekst):
    """Zamknięcie ręczne zamyka tylko otwartą próbę jako odrzuconą i zostawia ślad
    w dzienniku z treścią pierwotnego błędu; bez próby odmawia."""
    cfg = _cfg(tmp_path)
    _wstaw_deklaracje(conn, tmp_path, "2026-08")
    with pytest.raises(VatJpkError, match="jpk.brak_nierozstrzygnietej_proby|Nie ma"):
        uslugi_jpk.zamknij_probe(conn, "2026-08", "test", numer_referencyjny="", kontekst=kontekst)

    conn.execute(
        "INSERT INTO proba_wysylki_jpk (okres, srodowisko, tryb_autoryzacji, szczegoly) "
        "VALUES ('2026-08', 'test', 'dane_autoryzujace', 'jpk.bramka: 503')"
    )
    conn.commit()
    proba_id = uslugi_jpk.zamknij_probe(conn, "2026-08", "test", numer_referencyjny="", kontekst=kontekst)

    proby = _proby(conn)
    assert proby[0]["id"] == proba_id
    assert proby[0]["zakonczono_ts"] is not None
    assert proby[0]["wynik"] == "odrzucone"
    assert proby[0]["numer_referencyjny"] is None
    assert uslugi_jpk.nierozstrzygnieta_proba(conn, "2026-08", "test") is None
    wpis = conn.execute(
        "SELECT dane_przed, dane_po FROM dziennik_zdarzen WHERE operacja = 'jpk_proba_zamknieta_recznie'"
    ).fetchone()
    assert wpis is not None
    assert "jpk.bramka: 503" in wpis[0]


def test_zamknij_probe_v7m_przyjeta_zapisuje_numer_referencyjny(tmp_path, conn, kontekst):
    """V7M: urząd przyjął deklarację za sierpień pod numerem `NR-2026-0812`. Próba zamyka się jako
    `wyslane` z tym numerem, a nie jako fałszywe `odrzucone`, które otwierałoby drugą wysyłkę."""
    _wstaw_deklaracje(conn, tmp_path, "2026-08")
    conn.execute(
        "INSERT INTO proba_wysylki_jpk (okres, srodowisko, tryb_autoryzacji, szczegoly) "
        "VALUES ('2026-08', 'test', 'dane_autoryzujace', 'jpk.bramka: 503')"
    )
    conn.commit()

    proba_id = uslugi_jpk.zamknij_probe(
        conn, "2026-08", "test", numer_referencyjny="NR-2026-0812", kontekst=kontekst
    )

    proby = _proby(conn)
    assert proby[0]["id"] == proba_id
    assert (proby[0]["wynik"], proby[0]["numer_referencyjny"]) == ("wyslane", "NR-2026-0812")
    assert proby[0]["zakonczono_ts"] is not None
    assert uslugi_jpk.nierozstrzygnieta_proba(conn, "2026-08", "test") is None


# --- C119#1: plik na dysku ma odpowiadać obecnym danym ------------------------


def test_plik_zgodny_z_danymi_przechodzi_kontrole_zgodnosci(tmp_path, conn):
    """Plik świeżo wygenerowany z tych samych danych daje bajt w bajt ten sam XML po odtworzeniu."""
    cfg = _cfg(tmp_path)
    sciezka = _wstaw_deklaracje(conn, tmp_path, "2026-08")

    uslugi_jpk._wymagaj_zgodnosci_pliku_v7m(cfg, conn, "2026-08", sciezka.read_bytes())


def _przygotuj_kpir(conn: sqlite3.Connection) -> None:
    """Remanent początkowy roku 2026: bez niego KPiR nie przyjmuje przychodu."""
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )


def _ksieguj_sprzedaz(conn: sqlite3.Connection, faktura_id: int, *, data: date, netto: str) -> None:
    """Wpis KPiR dla faktury sprzedaży. Bramka kompletności księgi odmawia wysyłki, dopóki faktura
    nie ma wpisu, więc test kontroli pliku musi go założyć, zanim dojdzie do kontroli zgodności."""
    kpir_model.zaksieguj_przychod(
        conn,
        rok=data.year,
        miesiac=f"{data.year}-{data.month:02d}",
        data_zdarzenia=data,
        kraj_kontrahenta="PL",
        nip_kontrahenta="1111111111",
        nazwa_kontrahenta="Gmina Testowa",
        opis="Usługa programistyczna",
        kwota_netto=Decimal(netto),
        nip_pracodawcow=[],
        zrodlo_id=faktura_id,
    )


def test_sprzedaz_dopisana_po_generowaniu_odmawia_przed_proba(tmp_path, conn, kontekst):
    """Faktura dopisana po wygenerowaniu JPK nie może wyjść w starej deklaracji. Odmowa stoi
    przed wierszem próby i przed bramką, a komunikat każe wygenerować JPK od nowa."""
    cfg = _cfg(tmp_path)
    _przygotuj_kpir(conn)
    f1 = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/1", data="2026-08-05", pozycje=(("23", "1000.00", "230.00"),)
    )
    _ksieguj_sprzedaz(conn, f1, data=date(2026, 8, 5), netto="1000.00")
    rv.zasilanie_sprzedaz(conn, f1)
    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-08", Decimal("0"))
    jpk_v7m.generuj(conn, cfg, "2026-08")
    f2 = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/2", data="2026-08-06", pozycje=(("23", "2000.00", "460.00"),)
    )
    _ksieguj_sprzedaz(conn, f2, data=date(2026, 8, 6), netto="2000.00")
    rv.zasilanie_sprzedaz(conn, f2)

    with httpx.Client(transport=httpx.MockTransport(_mock_handler_nie_wolno)) as client:
        with pytest.raises(VatJpkError) as blad:
            uslugi_jpk.wyslij_v7m_i_zapisz(
                cfg, conn, "2026-08", srodowisko="test", client=client, kontekst=kontekst
            )

    assert blad.value.kod == "jpk.plik_nieaktualny"
    assert "Wygeneruj JPK_V7M za 2026-08" in str(blad.value)
    assert _proby(conn) == []


def test_potwierdzenie_v7k_niesie_zwrot_z_zapisanej_deklaracji(tmp_path, conn, kontekst):
    """Potwierdzenie JPK_V7K (`polecenia.pobierz_dane_kwartalu_v7k`) czyta zwrot zapisany przy generowaniu,
    więc P_54 = 920 i brak P_62, jak w pliku (C119#1). Sprzedaż 230 VAT, zakup 1150 VAT: P_53 = 920."""
    from eliczydlo.klienci import polecenia

    cfg = _cfg(tmp_path)
    _profil_v7k(conn, czestotliwosc="kwartalna")
    rv.zasilanie_sprzedaz(
        conn,
        _dodaj_fakture_sprzedazy(
            conn, numer="FV/2026/1", data="2026-10-05", pozycje=(("23", "1000.00", "230.00"),)
        ),
    )
    rv.zasilanie_zakup(
        conn,
        _dodaj_fakture_zakupu(conn, netto="5000.00", vat="1150.00", data="2026-12-10"),
        prawo_do_odliczenia="pelne",
    )
    uslugi_jpk.ustaw_nadwyzke_otwarcia(cfg, conn, "2026-12", "0", kontekst=kontekst)
    uslugi_jpk.generuj_v7k(cfg, conn, "2026-12", kontekst=kontekst, zwrot_termin="rozliczeniowy-25")

    dane = polecenia.pobierz_dane_kwartalu_v7k(cfg, conn, "2026-12", kontekst=kontekst)

    assert dane.kwartal_dane.zwrot_termin == "rozliczeniowy-25"
    assert dane.kwartal_dane.p_54_zwrot == Decimal("920")
    assert dane.kwartal_dane.p_62_do_przeniesienia == Decimal("0")


def test_v7k_sprzedaz_dopisana_po_generowaniu_odmawia_przed_proba(tmp_path, conn, kontekst):
    """JPK_V7K wygenerowany przed dopisaniem sprzedaży nie idzie do urzędu. Kontrola zgodności odmawia
    przed wierszem próby i bez żądania do bramki, tak jak przy V7M (C119#1)."""
    cfg = _cfg(tmp_path)
    _profil_v7k(conn, czestotliwosc="kwartalna")
    _przygotuj_kpir(conn)
    f1 = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/1", data="2026-12-05", pozycje=(("23", "1000.00", "230.00"),)
    )
    _ksieguj_sprzedaz(conn, f1, data=date(2026, 12, 5), netto="1000.00")
    rv.zasilanie_sprzedaz(conn, f1)
    uslugi_jpk.ustaw_nadwyzke_otwarcia(cfg, conn, "2026-12", "0", kontekst=kontekst)
    uslugi_jpk.generuj_v7k(cfg, conn, "2026-12", kontekst=kontekst)
    f2 = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/2", data="2026-12-06", pozycje=(("23", "2000.00", "460.00"),)
    )
    _ksieguj_sprzedaz(conn, f2, data=date(2026, 12, 6), netto="2000.00")
    rv.zasilanie_sprzedaz(conn, f2)

    with httpx.Client(transport=httpx.MockTransport(_mock_handler_nie_wolno)) as client:
        with pytest.raises(VatJpkError) as blad:
            uslugi_jpk.wyslij_v7k_i_zapisz(
                cfg, conn, "2026-12", srodowisko="test", client=client, kontekst=kontekst
            )

    assert blad.value.kod == "jpk.plik_nieaktualny"
    assert "Wygeneruj JPK_V7K za 2026-12" in str(blad.value)
    assert conn.execute("SELECT COUNT(*) FROM proba_wysylki_jpk_v7k").fetchone()[0] == 0


def test_v7m_ze_zwrotem_przechodzi_kontrole_zgodnosci_i_idzie(tmp_path, conn, kontekst):
    """Plik V7M ze zwrotem zapisanym przy generowaniu zgadza się z danymi, więc kontrola zgodności
    przepuszcza go do bramki (C119#1). Należny 230, naliczony 500: P_54 = 270, P_62 = 0."""
    cfg = _cfg(tmp_path)
    cfg.dane_surowe["sciezki"]["eksport"] = "eksport"  # księgowanie zakupu zapisuje pliki KPiR
    _przygotuj_kpir(conn)
    f1 = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/1", data="2026-08-05", pozycje=(("23", "1000.00", "230.00"),)
    )
    _ksieguj_sprzedaz(conn, f1, data=date(2026, 8, 5), netto="1000.00")
    rv.zasilanie_sprzedaz(conn, f1)
    # Faktura zakupu pobrana z KSeF blokuje wysyłkę, dopóki nie wejdzie do KPiR (`zakup_niezaksiegowany`). Zaksięgowanie
    # zasila też rejestr VAT, więc ręczne `zasilanie_zakup` tu nie jest potrzebne.
    uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg,
        conn,
        _dodaj_fakture_zakupu(conn, netto="2500.00", vat="500.00", data="2026-08-10"),
        kontekst=kontekst,
        miesiac="2026-08",
        kolumna_kosztu="15",
        odliczenie="pelne",
    )
    uslugi_jpk.ustaw_nadwyzke_otwarcia(cfg, conn, "2026-08", "0", kontekst=kontekst)
    uslugi_jpk.generuj_v7m(
        cfg, conn, "2026-08", kontekst=kontekst, zwrot_termin="rozliczeniowy-25"
    )

    with httpx.Client(transport=httpx.MockTransport(_mock_handler_sukces)) as client:
        wynik = uslugi_jpk.wyslij_v7m_i_zapisz(
            cfg, conn, "2026-08", srodowisko="test", client=client, kontekst=kontekst
        )

    assert wynik.status == "przetworzone"
    p_54 = conn.execute(
        "SELECT p_54_zwrot FROM jpk_v7m_deklaracja WHERE okres = ?", ("2026-08",)
    ).fetchone()[0]
    assert Decimal(p_54) == Decimal("270")


# --- UPO i błędy bramki: JPK_V7K jak JPK_V7M (C205#1, C205#2, C205#4) ---


def _upo_z_bramki(upo: bytes | None):
    """Transport: wysyłka przechodzi, a UPO z odpowiedzi statusu to `upo`. `None` to przyjęcie bez UPO:
    status 200 bez pola `Upo`, więc wiersz rejestru dostaje status `wyslane`, a nie `przetworzone`."""

    def obsluz(request: httpx.Request) -> httpx.Response:
        if request.url.path.startswith("/api/Storage/Status/"):
            odpowiedz: dict[str, object] = {"Code": 200, "Description": "Przyjęto", "Details": ""}
            if upo is not None:
                odpowiedz["Upo"] = upo.decode()
            return httpx.Response(200, json=odpowiedz)
        return _mock_handler_sukces(request)

    return obsluz


def test_nazwy_upo_korekty_i_v7k_niosa_wlasny_znacznik():
    assert uslugi_jpk.nazwa_upo("2026-08", "prod", sufiks_korekty="_korekta") == "JPK_V7M_2026-08_korekta-UPO.xml"
    assert uslugi_jpk.nazwa_upo("2026-08", "test", sufiks_korekty="_korekta") == "JPK_V7M_2026-08_korekta-TEST-UPO.xml"
    assert uslugi_jpk.nazwa_upo("2026-08", "prod", sufiks_korekty="_korekta2") == "JPK_V7M_2026-08_korekta2-UPO.xml"
    assert uslugi_jpk.nazwa_upo("2026-10", "test", rodzaj="JPK_V7K") == "JPK_V7K_2026-10-TEST-UPO.xml"
    assert uslugi_jpk.nazwa_upo("2026-10", "prod", rodzaj="JPK_V7K") == "JPK_V7K_2026-10-UPO.xml"
    assert uslugi_jpk.nazwa_xml_wysylki("2026-10", "test", rodzaj="JPK_V7K") == "JPK_V7K_2026-10-TEST.xml"


def test_v7k_upo_produkcyjne_i_testowe_leza_obok_siebie(tmp_path, conn, kontekst):
    """C205#1: wysyłka V7K na test nie nadpisuje UPO z prod za ten sam okres. Nazwa
    niesie okres i środowisko, a zapis idzie przez `zapisz_wpis_z_plikiem`."""
    cfg = _cfg(tmp_path)
    _profil_v7k(conn, czestotliwosc="kwartalna")
    uslugi_jpk.generuj_v7k(cfg, conn, "2026-10", kontekst=kontekst)

    # Test przed produkcją: po złożeniu na prod ten plik nie jest już pierwotną deklaracją.
    with httpx.Client(transport=httpx.MockTransport(_upo_z_bramki(b"<UPO>TEST</UPO>"))) as client:
        testowa = uslugi_jpk.wyslij_v7k_i_zapisz(
            cfg, conn, "2026-10", srodowisko="test", client=client, kontekst=kontekst
        )
    with httpx.Client(transport=httpx.MockTransport(_upo_z_bramki(b"<UPO>PROD</UPO>"))) as client:
        prod = uslugi_jpk.wyslij_v7k_i_zapisz(
            cfg, conn, "2026-10", srodowisko="prod", client=client, kontekst=kontekst
        )

    assert prod.sciezka_upo.name == "JPK_V7K_2026-10-UPO.xml"
    assert testowa.sciezka_upo.name == "JPK_V7K_2026-10-TEST-UPO.xml"
    assert prod.sciezka_upo.read_bytes() == b"<UPO>PROD</UPO>"
    assert testowa.sciezka_upo.read_bytes() == b"<UPO>TEST</UPO>"
    wiersze = {
        w[0]: w[1]
        for w in conn.execute("SELECT srodowisko, sciezka_upo FROM jpk_v7k_wysylka").fetchall()
    }
    assert wiersze["prod"].endswith("JPK_V7K_2026-10-UPO.xml")
    assert wiersze["test"].endswith("JPK_V7K_2026-10-TEST-UPO.xml")


def test_v7k_blad_zapisu_upo_zostawia_bajty_w_kolejce(tmp_path, conn, kontekst, monkeypatch):
    """C205#1: nieudany zapis pliku UPO nie gubi bajtów. Wpis jest w dzienniku,
    a bajty czekają w `plik_oczekujacy` na `plik ponow`."""
    from eliczydlo.core import plik_wyniku

    cfg = _cfg(tmp_path)
    _profil_v7k(conn, czestotliwosc="kwartalna")
    uslugi_jpk.generuj_v7k(cfg, conn, "2026-10", kontekst=kontekst)

    def _zepsuty_zapis(sciezka, bajty):
        raise OSError("dysk pełny")

    monkeypatch.setattr(plik_wyniku, "zapisz_atomowo", _zepsuty_zapis)
    with httpx.Client(transport=httpx.MockTransport(_upo_z_bramki(b"<UPO>PROD</UPO>"))) as client:
        with pytest.raises(plik_wyniku.PlikWynikuError):
            uslugi_jpk.wyslij_v7k_i_zapisz(
                cfg, conn, "2026-10", srodowisko="prod", client=client, kontekst=kontekst
            )

    bajty = conn.execute("SELECT bajty FROM plik_oczekujacy").fetchone()[0]
    assert bytes(bajty) == b"<UPO>PROD</UPO>"


def test_upo_korekty_ma_osobna_nazwe_i_nie_zajmuje_upo_zlozenia(tmp_path, conn, kontekst):
    """C205#2: korekta za ten sam okres (plik `_korekta`) dostaje UPO o własnej nazwie.
    Wiersz złożenia pierwotnego dalej wskazuje swój plik, wiersz korekty swój."""
    cfg = _cfg(tmp_path)
    _wstaw_deklaracje(conn, tmp_path, "2026-08")
    with httpx.Client(transport=httpx.MockTransport(_upo_z_bramki(b"<UPO>PIERWOTNE</UPO>"))) as client:
        pierwotne = uslugi_jpk.wyslij_v7m_i_zapisz(
            cfg, conn, "2026-08", srodowisko="prod", client=client, kontekst=kontekst
        )

    # Korekta z uzasadnieniem ma inne bajty niż złożenie: to inny plik, nie ponowna wysyłka (C098#8).
    uslugi_jpk.generuj_v7m(cfg, conn, "2026-08", kontekst=kontekst, uzasadnienie="Korekta po pierwszym złożeniu")
    with httpx.Client(transport=httpx.MockTransport(_upo_z_bramki(b"<UPO>KOREKTA</UPO>"))) as client:
        korekta = uslugi_jpk.wyslij_v7m_i_zapisz(
            cfg, conn, "2026-08", srodowisko="prod", client=client, kontekst=kontekst
        )

    assert pierwotne.sciezka_upo.name == "JPK_V7M_2026-08-UPO.xml"
    assert korekta.sciezka_upo.name == "JPK_V7M_2026-08_korekta-UPO.xml"
    assert pierwotne.sciezka_upo.read_bytes() == b"<UPO>PIERWOTNE</UPO>"
    assert korekta.sciezka_upo.read_bytes() == b"<UPO>KOREKTA</UPO>"
    wiersze = conn.execute(
        "SELECT sciezka_upo FROM jpk_v7m_wysylka ORDER BY id"
    ).fetchall()
    assert [w[0] for w in wiersze] == [str(pierwotne.sciezka_upo), str(korekta.sciezka_upo)]


def test_druga_korekta_tego_samego_okresu_idzie_z_wlasnym_plikiem_i_upo(tmp_path, conn, kontekst):
    """Druga korekta tego samego okresu to osobna wysyłka. Dostaje plik `_korekta2`
    i UPO z tym numerem. Pliki i UPO wcześniejszych wysyłek nie są nadpisywane."""
    cfg = _cfg(tmp_path)
    _wstaw_deklaracje(conn, tmp_path, "2026-08")
    wysylki = (
        (None, b"<UPO>PIERWOTNE</UPO>"),
        ("_korekta", b"<UPO>KOREKTA</UPO>"),
        ("_korekta2", b"<UPO>KOREKTA2</UPO>"),
    )
    wyniki = []
    for sufiks, upo in wysylki:
        if sufiks is not None:
            uslugi_jpk.generuj_v7m(cfg, conn, "2026-08", kontekst=kontekst, uzasadnienie=f"Korekta {sufiks}")
        with httpx.Client(transport=httpx.MockTransport(_upo_z_bramki(upo))) as client:
            wyniki.append(
                uslugi_jpk.wyslij_v7m_i_zapisz(
                    cfg, conn, "2026-08", srodowisko="prod", client=client, kontekst=kontekst
                )
            )

    assert [w.sciezka_upo.name for w in wyniki] == [
        "JPK_V7M_2026-08-UPO.xml",
        "JPK_V7M_2026-08_korekta-UPO.xml",
        "JPK_V7M_2026-08_korekta2-UPO.xml",
    ]
    assert [w.sciezka_upo.read_bytes() for w in wyniki] == [
        b"<UPO>PIERWOTNE</UPO>",
        b"<UPO>KOREKTA</UPO>",
        b"<UPO>KOREKTA2</UPO>",
    ]


def test_sciezka_korekty_bierze_pierwszy_wolny_numer_i_nie_nadpisuje(tmp_path, conn):
    (tmp_path / "JPK_V7M_2026-08_korekta.xml").write_bytes(b"<stara/>")
    assert jpk_v7m.sciezka_korekty(conn, tmp_path, "JPK_V7M", "2026-08") == tmp_path / "JPK_V7M_2026-08_korekta2.xml"
    (tmp_path / "JPK_V7M_2026-08_korekta2.xml").write_bytes(b"<druga/>")
    assert jpk_v7m.sciezka_korekty(conn, tmp_path, "JPK_V7M", "2026-08") == tmp_path / "JPK_V7M_2026-08_korekta3.xml"
    assert (tmp_path / "JPK_V7M_2026-08_korekta.xml").read_bytes() == b"<stara/>"
    assert (tmp_path / "JPK_V7M_2026-08_korekta2.xml").read_bytes() == b"<druga/>"


@pytest.mark.parametrize("rodzaj", ["v7m", "v7k"])
def test_wysylka_nie_nadpisuje_istniejacego_upo(tmp_path, conn, kontekst, rodzaj):
    """Plik UPO leżący na miejscu nowego zapisu blokuje wysyłkę przed siecią i bez wiersza
    próby. Istniejący plik zostaje bajt w bajt."""
    cfg = _cfg(tmp_path)
    katalog = cfg.sciezka("biezace") / "2026" / "jpk"
    katalog.mkdir(parents=True)
    if rodzaj == "v7m":
        _wstaw_deklaracje(conn, tmp_path, "2026-08")
        plik = katalog / "JPK_V7M_2026-08-TEST-UPO.xml"
        wyslij = lambda client: uslugi_jpk.wyslij_v7m_i_zapisz(  # noqa: E731
            cfg, conn, "2026-08", srodowisko="test", client=client, kontekst=kontekst
        )
    else:
        _profil_v7k(conn, czestotliwosc="kwartalna")
        uslugi_jpk.generuj_v7k(cfg, conn, "2026-10", kontekst=kontekst)
        plik = katalog / "JPK_V7K_2026-10-TEST-UPO.xml"
        wyslij = lambda client: uslugi_jpk.wyslij_v7k_i_zapisz(  # noqa: E731
            cfg, conn, "2026-10", srodowisko="test", client=client, kontekst=kontekst
        )
    plik.write_bytes(b"<UPO>STARE</UPO>")

    with httpx.Client(transport=httpx.MockTransport(_mock_handler_nie_wolno)) as client:
        with pytest.raises(VatJpkError) as info:
            wyslij(client)

    assert info.value.kod == "jpk.upo_istnieje"
    assert _proby(conn) == []
    assert plik.read_bytes() == b"<UPO>STARE</UPO>"


@pytest.mark.parametrize("rodzaj", ["v7m", "v7k"])
def test_brak_kwoty_przychodu_odmawia_przed_wierszem_proby(tmp_path, conn, kontekst, rodzaj):
    """C205#6: brak `[jpk] kwota_przychodu_<rok-2>` to odmowa przed InitUpload. Wiersz próby
    nie może powstać: nic nie wyszło, a zostawiony wiersz po uzupełnieniu configu dawał
    `jpk.nierozstrzygnieta_wysylka` i blokował miesiąc. Atrapa bramki zgłasza każde żądanie
    jako błąd, więc żądania do bramki też nie ma."""
    cfg = _cfg(tmp_path)
    # Konfiguracja bez kwoty z roku N-2 (2024 w `_cfg`): program ma odmówić, nie zgadywać.
    cfg_bez_kwoty = _cfg(tmp_path)
    del cfg_bez_kwoty.dane_surowe["jpk"]["kwota_przychodu_2024"]
    if rodzaj == "v7m":
        _wstaw_deklaracje(conn, tmp_path, "2026-08")

        def wyslij(client):
            return uslugi_jpk.wyslij_v7m_i_zapisz(
                cfg_bez_kwoty, conn, "2026-08", srodowisko="test", client=client, kontekst=kontekst
            )
    else:
        _profil_v7k(conn, czestotliwosc="kwartalna")
        uslugi_jpk.generuj_v7k(cfg, conn, "2026-10", kontekst=kontekst)

        def wyslij(client):
            return uslugi_jpk.wyslij_v7k_i_zapisz(
                cfg_bez_kwoty, conn, "2026-10", srodowisko="test", client=client, kontekst=kontekst
            )

    with httpx.Client(transport=httpx.MockTransport(_mock_handler_nie_wolno)) as client:
        with pytest.raises(KonfiguracjaError) as info:
            wyslij(client)

    assert info.value.kod == "konfiguracja.kwota_przychodu_brak"
    for tabela in ("proba_wysylki_jpk", "proba_wysylki_jpk_v7k"):
        assert conn.execute(f"SELECT COUNT(*) FROM {tabela}").fetchone()[0] == 0


@pytest.mark.parametrize("rodzaj", ["v7m", "v7k"])
def test_numer_referencyjny_zostaje_w_probie_gdy_wysylka_przerwie_sie(tmp_path, conn, kontekst, rodzaj):
    """C205#7: bramka przyjmuje otwarcie sesji (InitUpload z numerem) i część, a FinishUpload
    odpowiada 500. Próba zostaje otwarta, a numer referencyjny jest w jej wierszu, nie tylko w
    treści błędu: po nim da się dopytać bramkę. Odpowiedź 500 to `jpk.bramka`, nie odrzucenie."""
    cfg = _cfg(tmp_path)
    if rodzaj == "v7m":
        _wstaw_deklaracje(conn, tmp_path, "2026-08")
        tabela = "proba_wysylki_jpk"

        def wyslij(client):
            return uslugi_jpk.wyslij_v7m_i_zapisz(
                cfg, conn, "2026-08", srodowisko="test", client=client, kontekst=kontekst
            )
    else:
        _profil_v7k(conn, czestotliwosc="kwartalna")
        uslugi_jpk.generuj_v7k(cfg, conn, "2026-10", kontekst=kontekst)
        tabela = "proba_wysylki_jpk_v7k"

        def wyslij(client):
            return uslugi_jpk.wyslij_v7k_i_zapisz(
                cfg, conn, "2026-10", srodowisko="test", client=client, kontekst=kontekst
            )

    def _domkniecie_pada(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/Storage/InitUploadSigned":
            return _odpowiedz_init()
        if request.url.path.endswith(".zip"):
            return httpx.Response(201)
        if request.url.path == "/api/Storage/FinishUpload":
            return httpx.Response(500, text="bramka niedostępna")
        raise AssertionError(f"nieoczekiwane żądanie: {request.method} {request.url}")

    with httpx.Client(transport=httpx.MockTransport(_domkniecie_pada)) as client:
        with pytest.raises(VatJpkError) as info:
            wyslij(client)

    assert info.value.kod == jpk_bramka.KOD_BRAMKA
    wiersz = conn.execute(f"SELECT numer_referencyjny, zakonczono_ts FROM {tabela}").fetchone()
    assert (wiersz[0], wiersz[1]) == (_REF, None)


@pytest.mark.parametrize(
    ("kod", "zamknieta", "wiersz_odrzucenia"),
    [
        (jpk_bramka.KOD_BRAMKA, False, False),
        (jpk_bramka.KOD_NIE_ZGLOSZONO, True, False),
        (jpk_bramka.KOD_PROXY_ODMOWA, True, False),
        (jpk_bramka.KOD_ODRZUCENIE, True, True),
    ],
)
def test_v7k_bledy_bramki_rozstrzygaja_probe_jak_w_v7m(
    tmp_path, conn, kontekst, monkeypatch, kod, zamknieta, wiersz_odrzucenia
):
    """C205#4: wynik nieznany (`jpk.bramka`) zostawia próbę otwartą bez wiersza 'odrzucone'.
    Odmowa proxy zamyka próbę bez wiersza. Jawne odrzucenie zamyka próbę i dokłada
    jeden wiersz 'odrzucone' w rejestrze złożeń."""
    cfg = _cfg(tmp_path)
    _profil_v7k(conn, czestotliwosc="kwartalna")
    uslugi_jpk.generuj_v7k(cfg, conn, "2026-10", kontekst=kontekst)

    def _atrapa_bramki(*args, **kwargs):
        raise VatJpkError("odpowiedź bramki", kod=kod)

    monkeypatch.setattr(jpk_bramka, "wyslij", _atrapa_bramki)
    with pytest.raises(VatJpkError):
        uslugi_jpk.wyslij_v7k_i_zapisz(cfg, conn, "2026-10", srodowisko="test", kontekst=kontekst)

    zakonczono = conn.execute("SELECT zakonczono_ts FROM proba_wysylki_jpk_v7k").fetchone()[0]
    assert (zakonczono is not None) == zamknieta
    odrzucone = conn.execute(
        "SELECT COUNT(*) FROM jpk_v7k_wysylka WHERE status = 'odrzucone'"
    ).fetchone()[0]
    assert odrzucone == (1 if wiersz_odrzucenia else 0)


@pytest.mark.parametrize("rodzaj", ["v7m", "v7k"])
def test_druga_i_trzecia_wysylka_testowa_dostaja_kolejny_numer_upo(tmp_path, conn, kontekst, rodzaj):
    """Złożenie pierwotne wysłane na test kilka razy za ten sam okres. Pierwsze UPO zostaje bajt
    w bajt, kolejne idą do `-TEST-2-UPO.xml` i `-TEST-3-UPO.xml`, a każdy wiersz wskazuje swój plik.
    Wcześniej druga wysyłka testowa odmawiała, bo jej nazwa UPO była ta sama co pierwsza."""
    cfg = _cfg(tmp_path)
    if rodzaj == "v7m":
        okres, prefiks, tabela = "2026-08", "JPK_V7M", "jpk_v7m_wysylka"
        _wstaw_deklaracje(conn, tmp_path, okres)
        wyslij = uslugi_jpk.wyslij_v7m_i_zapisz
    else:
        okres, prefiks, tabela = "2026-10", "JPK_V7K", "jpk_v7k_wysylka"
        _profil_v7k(conn, czestotliwosc="kwartalna")
        uslugi_jpk.generuj_v7k(cfg, conn, okres, kontekst=kontekst)
        wyslij = uslugi_jpk.wyslij_v7k_i_zapisz

    upo_wysylek = [b"<UPO>PIERWSZE</UPO>", b"<UPO>DRUGIE</UPO>", b"<UPO>TRZECIE</UPO>"]
    wyniki = []
    for upo in upo_wysylek:
        with httpx.Client(transport=httpx.MockTransport(_upo_z_bramki(upo))) as client:
            wyniki.append(wyslij(cfg, conn, okres, srodowisko="test", client=client, kontekst=kontekst))

    nazwy = [f"{prefiks}_{okres}{znacznik}-UPO.xml" for znacznik in ("-TEST", "-TEST-2", "-TEST-3")]
    assert [w.sciezka_upo.name for w in wyniki] == nazwy
    assert [w.sciezka_upo.read_bytes() for w in wyniki] == upo_wysylek
    wiersze = conn.execute(f"SELECT sciezka_upo FROM {tabela} ORDER BY id").fetchall()
    assert [Path(w[0]).name for w in wiersze] == nazwy


def test_druga_wysylka_produkcyjna_nadal_odmawia_bez_nadpisania(tmp_path, conn, kontekst):
    """UPO złożenia na prod jest jedno za okres. Ponowna wysyłka na prod odmawia przed siecią
    i nie rusza pierwszego UPO: numerowanie dotyczy tylko bramki testowej."""
    cfg = _cfg(tmp_path)
    _wstaw_deklaracje(conn, tmp_path, "2026-08")
    with httpx.Client(transport=httpx.MockTransport(_upo_z_bramki(b"<UPO>PIERWSZE</UPO>"))) as client:
        pierwsza = uslugi_jpk.wyslij_v7m_i_zapisz(
            cfg, conn, "2026-08", srodowisko="prod", client=client, kontekst=kontekst
        )

    with httpx.Client(transport=httpx.MockTransport(_mock_handler_nie_wolno)) as client:
        with pytest.raises(VatJpkError) as blad:
            uslugi_jpk.wyslij_v7m_i_zapisz(
                cfg, conn, "2026-08", srodowisko="prod", client=client, kontekst=kontekst
            )

    assert blad.value.kod == "jpk.upo_istnieje"
    assert pierwsza.sciezka_upo.read_bytes() == b"<UPO>PIERWSZE</UPO>"
    assert conn.execute("SELECT COUNT(*) FROM jpk_v7m_wysylka").fetchone()[0] == 1


@pytest.mark.parametrize("rodzaj", ["v7m", "v7k"])
def test_generator_korekty_po_zlozeniu_bierze_wolny_numer(tmp_path, conn, kontekst, rodzaj):
    """Po przyjętym złożeniu na prod generator zapisuje korektę do pierwszego wolnego pliku:
    `_korekta`, a przy kolejnym generowaniu niewysłanej korekty `_korekta2`. Bajty pierwszej
    korekty zostają bez zmian, bo generator (`sciezka_korekty`) nigdy jej nie nadpisuje."""
    cfg = _cfg(tmp_path)
    if rodzaj == "v7m":
        okres, prefiks, tabela = "2026-08", "JPK_V7M", "jpk_v7m_deklaracja"
        generuj, wyslij = uslugi_jpk.generuj_v7m, uslugi_jpk.wyslij_v7m_i_zapisz
        _wstaw_deklaracje(conn, tmp_path, okres)
    else:
        okres, prefiks, tabela = "2026-10", "JPK_V7K", "jpk_v7k_deklaracja"
        generuj, wyslij = uslugi_jpk.generuj_v7k, uslugi_jpk.wyslij_v7k_i_zapisz
        _profil_v7k(conn, czestotliwosc="kwartalna")
        generuj(cfg, conn, okres, kontekst=kontekst)

    with httpx.Client(transport=httpx.MockTransport(_upo_z_bramki(b"<UPO>ZLOZENIE</UPO>"))) as client:
        wyslij(cfg, conn, okres, srodowisko="prod", client=client, kontekst=kontekst)

    def sciezka_xml() -> Path:
        wiersz = conn.execute(f"SELECT sciezka_xml FROM {tabela} WHERE okres = ?", (okres,)).fetchone()
        return Path(wiersz[0])

    generuj(cfg, conn, okres, kontekst=kontekst)
    pierwsza = sciezka_xml()
    bajty_pierwszej = pierwsza.read_bytes()
    generuj(cfg, conn, okres, kontekst=kontekst)
    druga = sciezka_xml()

    assert pierwsza.name == f"{prefiks}_{okres}_korekta.xml"
    assert druga.name == f"{prefiks}_{okres}_korekta2.xml"
    assert druga.exists()
    assert pierwsza.read_bytes() == bajty_pierwszej


@pytest.mark.parametrize("rodzaj", ["v7m", "v7k"])
def test_pierwotny_wyslany_na_prod_nie_jest_nadpisywany_przy_nowej_generacji(tmp_path, conn, kontekst, rodzaj):
    """Pierwotne złożenie, które poszło na bramkę produkcyjną bez przyjętego UPO (próba nierozstrzygnięta),
    jest dowodem: kolejna generacja dostaje nowy plik `_ponownie`, a bajty pierwszego zostają (C031#6)."""
    cfg = _cfg(tmp_path)
    if rodzaj == "v7m":
        okres, prefiks, tabela, proba = "2026-08", "JPK_V7M", "jpk_v7m_deklaracja", "proba_wysylki_jpk"
        generuj = uslugi_jpk.generuj_v7m
        _wstaw_deklaracje(conn, tmp_path, okres)
    else:
        okres, prefiks, tabela, proba = "2026-10", "JPK_V7K", "jpk_v7k_deklaracja", "proba_wysylki_jpk_v7k"
        generuj = uslugi_jpk.generuj_v7k
        _profil_v7k(conn, czestotliwosc="kwartalna")

    generuj(cfg, conn, okres, kontekst=kontekst)
    pierwsza = Path(conn.execute(f"SELECT sciezka_xml FROM {tabela} WHERE okres = ?", (okres,)).fetchone()[0])
    bajty_pierwszej = pierwsza.read_bytes()
    # Wysyłka na bramkę produkcyjną zapisana w dzienniku prób, bez zamknięcia (nierozstrzygnięta).
    conn.execute(
        f"INSERT INTO {proba} (okres, srodowisko, tryb_autoryzacji) VALUES (?, 'prod', 'dane_autoryzujace')",
        (okres,),
    )
    conn.commit()

    generuj(cfg, conn, okres, kontekst=kontekst)
    druga = Path(conn.execute(f"SELECT sciezka_xml FROM {tabela} WHERE okres = ?", (okres,)).fetchone()[0])

    assert druga.name == f"{prefiks}_{okres}_ponownie.xml"
    assert druga.exists()
    assert pierwsza.read_bytes() == bajty_pierwszej


def test_korekta_z_uzasadnieniem_przechodzi_kontrole_zgodnosci(tmp_path, conn, kontekst):
    """Uzasadnienie korekty jest w pliku (P_ORDZU), a rejestry go nie znają. Kontrola zgodności bierze je
    z pliku, więc korekta z nadpłatą nie jest „nieaktualna”. Zmiana kwot nadal odmawia."""
    cfg = _cfg(tmp_path)
    rv.zasilanie_zakup(
        conn,
        _dodaj_fakture_zakupu(conn, netto="50000.00", vat="11500.00", data="2026-10-10"),
        prawo_do_odliczenia="pelne",
    )
    uslugi_jpk.ustaw_nadwyzke_otwarcia(cfg, conn, "2026-10", "0", kontekst=kontekst)
    uslugi_jpk.generuj_v7m(cfg, conn, "2026-10", kontekst=kontekst)
    conn.execute(
        "INSERT INTO jpk_v7m_wysylka (okres, tryb_autoryzacji, srodowisko, status) "
        "VALUES ('2026-10', 'dane_autoryzujace', 'prod', 'przetworzone')"
    )
    conn.commit()
    uslugi_jpk.generuj_v7m(
        cfg, conn, "2026-10", kontekst=kontekst, uzasadnienie="Zawyżony podatek naliczony"
    )
    sciezka = Path(
        conn.execute("SELECT sciezka_xml FROM jpk_v7m_deklaracja WHERE okres = '2026-10'").fetchone()[0]
    )
    xml = sciezka.read_bytes()
    assert "<P_ORDZU>Zawyżony podatek naliczony</P_ORDZU>".encode() in xml

    uslugi_jpk._wymagaj_zgodnosci_pliku_v7m(cfg, conn, "2026-10", xml)

    f1 = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/1", data="2026-10-12", pozycje=(("23", "1000.00", "230.00"),)
    )
    rv.zasilanie_sprzedaz(conn, f1)
    with pytest.raises(VatJpkError) as blad:
        uslugi_jpk._wymagaj_zgodnosci_pliku_v7m(cfg, conn, "2026-10", xml)
    assert blad.value.kod == "jpk.plik_nieaktualny"


def test_zamknij_probe_przyjeta_zapisuje_numer_referencyjny_w_obu_tabelach(tmp_path, conn, kontekst):
    """Urząd przyjął deklarację V7K za wrześnie pod numerem `NR-2026-0917`: próba zamyka się jako
    `wyslane` z tym numerem, a krok 5 przestaje blokować zamknięcie. Dawniej jedyną drogą było `odrzucone`,
    więc przyjęta deklaracja dałaby fałszywe „odrzucone”, które otwierało drugą wysyłkę."""
    conn.execute(
        "INSERT INTO jpk_v7k_deklaracja (okres, z_deklaracja, sciezka_xml) VALUES ('2026-09', 1, 'v7k.xml')"
    )
    conn.execute(
        "INSERT INTO proba_wysylki_jpk_v7k (okres, srodowisko, tryb_autoryzacji, szczegoly) "
        "VALUES ('2026-09', 'test', 'dane_autoryzujace', 'ConnectError')"
    )
    conn.commit()

    proba_id = uslugi_jpk.zamknij_probe(
        conn, "2026-09", "test", numer_referencyjny=" NR-2026-0917 ", kontekst=kontekst
    )

    wiersz = conn.execute(
        "SELECT id, wynik, numer_referencyjny, zakonczono_ts IS NOT NULL FROM proba_wysylki_jpk_v7k"
    ).fetchone()
    assert tuple(wiersz) == (proba_id, "wyslane", "NR-2026-0917", 1)
    assert uslugi_jpk.nierozstrzygnieta_proba(conn, "2026-09", "test", tabela="proba_wysylki_jpk_v7k") is None


def test_zamkniecie_przyjetej_proby_zapisuje_wysylke_i_blokuje_ponowna_wysylke(tmp_path, conn, kontekst):
    """Wysyłka na prod urwała się przy odpytywaniu o status: próba zostaje otwarta, a skrót pliku jest już w niej.
    Operator sprawdził w e-US, że deklaracja jest przyjęta, i zamyka próbę numerem. Ta sama transakcja zapisuje
    przyjętą wysyłkę w `jpk_v7m_wysylka`, więc `v_zlozenie` widzi złożenie. Ponowna wysyłka tego pliku
    odmawia przed bramką, a nowy plik za ten okres idzie jako korekta (CelZlozenia 2), nie jako drugie złożenie pierwotne."""
    cfg = _cfg(tmp_path)
    sciezka = _wstaw_deklaracje(conn, tmp_path, "2026-08")
    xml_pierwotny = sciezka.read_bytes()
    skrot = hashlib.sha256(xml_pierwotny).hexdigest()
    with httpx.Client(transport=httpx.MockTransport(_mock_handler_zerwane_polaczenie)) as client:
        with pytest.raises(VatJpkError, match="ConnectTimeout"):
            uslugi_jpk.wyslij_v7m_i_zapisz(
                cfg, conn, "2026-08", srodowisko="prod", client=client, kontekst=kontekst
            )
    assert _proby(conn)[0]["skrot_pliku"] == skrot
    assert _proby(conn)[0]["zakonczono_ts"] is None

    uslugi_jpk.zamknij_probe(conn, "2026-08", "prod", numer_referencyjny="NR-2026-0812", kontekst=kontekst)

    p_51 = conn.execute("SELECT p_51_do_zaplaty FROM jpk_v7m_deklaracja WHERE okres = '2026-08'").fetchone()[0]
    wysylki = conn.execute(
        "SELECT status, srodowisko, numer_referencyjny, skrot_pliku, p_51_do_zaplaty FROM jpk_v7m_wysylka"
    ).fetchall()
    assert [tuple(w) for w in wysylki] == [("przetworzone", "prod", "NR-2026-0812", skrot, p_51)]
    zlozenie = conn.execute(
        "SELECT status FROM v_zlozenie WHERE rodzaj = 'JPK_V7M' AND okres = '2026-08'"
    ).fetchall()
    assert [tuple(z) for z in zlozenie] == [("przyjete",)]

    # Ponowna wysyłka tego samego, już nieaktualnego pliku (CelZlozenia 1 zamiast 2) odmawia przed bramką.
    with httpx.Client(transport=httpx.MockTransport(_mock_handler_nie_wolno)) as client:
        with pytest.raises(VatJpkError):
            uslugi_jpk.wyslij_v7m_i_zapisz(
                cfg, conn, "2026-08", srodowisko="prod", client=client, kontekst=kontekst
            )
    assert len(_proby(conn)) == 1
    assert conn.execute("SELECT COUNT(*) FROM jpk_v7m_wysylka").fetchone()[0] == 1
    # Sam skrót zapisany w wierszu złożenia odmawia drugiej wysyłki tego pliku.
    with pytest.raises(VatJpkError) as blad_skrotu:
        uslugi_jpk._wymagaj_nowego_pliku(
            conn, "2026-08", "prod", wysylka="jpk_v7m_wysylka", skrot=skrot, rodzaj="JPK_V7M"
        )
    assert blad_skrotu.value.kod == "jpk.plik_juz_wyslany"

    # Nowy plik za ten okres: CelZlozenia 2 i osobny plik korekty, pierwotny zostaje bajt w bajt.
    nowy = jpk_v7m.generuj(conn, cfg, "2026-08")
    assert nowy.sciezka_xml.name == "JPK_V7M_2026-08_korekta.xml"
    assert etree.fromstring(nowy.xml_bytes).find(".//{*}CelZlozenia").text == "2"
    assert sciezka.read_bytes() == xml_pierwotny


def test_zamkniecie_starej_proby_bez_skrotu_zapisuje_wysylke_bez_skrotu(tmp_path, conn, kontekst):
    """Próba sprzed migracji 0401 nie ma skrótu. Program go nie zgaduje: wiersz złożenia dostaje NULL,
    a okres i tak jest złożony, bo `v_zlozenie` nie czyta skrótu."""
    _wstaw_deklaracje(conn, tmp_path, "2026-08")
    conn.execute(
        "INSERT INTO proba_wysylki_jpk (okres, srodowisko, tryb_autoryzacji, szczegoly) "
        "VALUES ('2026-08', 'prod', 'dane_autoryzujace', 'TimeoutError')"
    )
    conn.commit()

    uslugi_jpk.zamknij_probe(conn, "2026-08", "prod", numer_referencyjny="NR-STARA", kontekst=kontekst)

    assert conn.execute("SELECT skrot_pliku FROM jpk_v7m_wysylka").fetchone()[0] is None
    assert conn.execute(
        "SELECT COUNT(*) FROM v_zlozenie WHERE rodzaj = 'JPK_V7M' AND okres = '2026-08' AND status = 'przyjete'"
    ).fetchone()[0] == 1


def test_zamkniecie_probe_v7k_przyjetej_zapisuje_wysylke_w_tabeli_kwartalnej(conn, kontekst):
    conn.execute(
        "INSERT INTO jpk_v7k_deklaracja (okres, z_deklaracja, sciezka_xml) VALUES ('2026-09', 1, 'v7k.xml')"
    )
    conn.execute(
        "INSERT INTO proba_wysylki_jpk_v7k (okres, srodowisko, tryb_autoryzacji, skrot_pliku) "
        "VALUES ('2026-09', 'prod', 'dane_autoryzujace', 'skrot-v7k')"
    )
    conn.commit()

    uslugi_jpk.zamknij_probe(conn, "2026-09", "prod", numer_referencyjny="NR-2026-0917", kontekst=kontekst)

    wysylki = conn.execute(
        "SELECT status, numer_referencyjny, skrot_pliku FROM jpk_v7k_wysylka"
    ).fetchall()
    assert [tuple(w) for w in wysylki] == [("przetworzone", "NR-2026-0917", "skrot-v7k")]
    assert conn.execute("SELECT COUNT(*) FROM jpk_v7m_wysylka").fetchone()[0] == 0


def test_przenies_stare_upo_obejmuje_wysylke_v7k(tmp_path, conn, kontekst):
    """Testowe UPO V7K zapisane przed poprawką nazwy (bez `-TEST-`) dostaje nazwę z znacznikiem jak V7M."""
    cfg = _cfg(tmp_path)
    katalog = cfg.sciezka("biezace") / "2026" / "jpk"
    katalog.mkdir(parents=True)
    stary = katalog / "JPK_V7K_2026-09-UPO.xml"
    stary.write_bytes(b"<UPO>v7k</UPO>")
    conn.execute(
        "INSERT INTO jpk_v7k_deklaracja (okres, z_deklaracja, sciezka_xml) VALUES ('2026-09', 1, 'v7k.xml')"
    )
    conn.execute(
        "INSERT INTO jpk_v7k_wysylka (okres, tryb_autoryzacji, srodowisko, status, sciezka_upo) "
        "VALUES ('2026-09', 'dane_autoryzujace', 'test', 'przetworzone', ?)",
        (str(stary),),
    )
    conn.commit()

    wynik = uslugi_jpk.przenies_stare_upo_testowe(cfg, conn, kontekst=kontekst)

    nowy = katalog / "JPK_V7K_2026-09-TEST-UPO.xml"
    assert [(t, s, n) for t, _, s, n in wynik.przeniesione] == [("jpk_v7k_wysylka", str(stary), str(nowy))]
    assert not stary.exists()
    assert nowy.read_bytes() == b"<UPO>v7k</UPO>"
    assert conn.execute("SELECT sciezka_upo FROM jpk_v7k_wysylka").fetchone()[0] == str(nowy)


def test_zamknij_probe_odrzucona_w_v7k_nie_ma_numeru(tmp_path, conn, kontekst):
    # Plik kwartalny ma własną tabelę prób. Bez tego otwarta próba V7K blokowałaby wysyłkę na stałe.
    conn.execute(
        "INSERT INTO jpk_v7k_deklaracja (okres, z_deklaracja, sciezka_xml) VALUES ('2026-09', 1, 'v7k.xml')"
    )
    conn.execute(
        "INSERT INTO proba_wysylki_jpk_v7k (okres, srodowisko, tryb_autoryzacji, szczegoly) "
        "VALUES ('2026-09', 'test', 'dane_autoryzujace', 'ConnectError')"
    )
    conn.commit()

    proba_id = uslugi_jpk.zamknij_probe(conn, "2026-09", "test", numer_referencyjny="", kontekst=kontekst)

    wiersz = conn.execute(
        "SELECT id, wynik, zakonczono_ts IS NOT NULL FROM proba_wysylki_jpk_v7k"
    ).fetchone()
    assert tuple(wiersz) == (proba_id, "odrzucone", 1)
    encja = conn.execute(
        "SELECT encja FROM dziennik_zdarzen WHERE operacja = 'jpk_proba_zamknieta_recznie'"
    ).fetchone()
    assert encja[0] == "proba_wysylki_jpk_v7k"
# --- dopytanie o status po numerze referencyjnym (uwaga C033#3) ---

_UPO_DOPYTANIE = "<UPO>dopytanie</UPO>"


def _klient_statusu(odpowiedz: httpx.Response | None = None, wyjatek: Exception | None = None) -> httpx.Client:
    """Atrapa bramki dla dopytania: odpowiada na Status zadaną odpowiedzią albo rzuca zadany wyjątek.
    Każde inne żądanie to błąd testu: dopytanie nie składa deklaracji ponownie."""

    def obsluz(request: httpx.Request) -> httpx.Response:
        if request.url.path.startswith("/api/Storage/Status/"):
            if wyjatek is not None:
                raise wyjatek
            assert odpowiedz is not None
            return odpowiedz
        raise AssertionError(f"dopytanie wysłało niedozwolone żądanie: {request.method} {request.url}")

    return httpx.Client(transport=httpx.MockTransport(obsluz))


def _wstaw_probe_v7m(conn: sqlite3.Connection, numer: str | None, *, skrot: str | None = None) -> None:
    """Otwarta próba złożenia pierwotnego, z danymi pliku zapisanymi jak przy wysyłce."""
    conn.execute(
        "INSERT INTO proba_wysylki_jpk (okres, srodowisko, tryb_autoryzacji, numer_referencyjny, sufiks_korekty, "
        "skrot_pliku) VALUES ('2026-08', 'test', 'dane_autoryzujace', ?, '', ?)",
        (numer, skrot),
    )
    conn.commit()


def test_dopytanie_przyjecia_zapisuje_wysylke_i_zamyka_probe(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    plik = _wstaw_deklaracje(conn, tmp_path, "2026-08")
    skrot = hashlib.sha256(plik.read_bytes()).hexdigest()
    _wstaw_probe_v7m(conn, "REF-DOPYTANIE", skrot=skrot)
    klient = _klient_statusu(httpx.Response(200, json={"Code": 200, "Description": "", "Details": "", "Upo": _UPO_DOPYTANIE}))

    wynik = uslugi_jpk.dopytaj_status_wysylki(cfg, conn, "2026-08", kontekst=kontekst, srodowisko="test", client=klient)

    assert wynik.status == "przetworzone"
    assert wynik.sciezka_upo is not None
    assert wynik.sciezka_upo.read_bytes() == _UPO_DOPYTANIE.encode()
    assert [tuple(r) for r in conn.execute("SELECT wynik, zakonczono_ts IS NOT NULL FROM proba_wysylki_jpk").fetchall()] == [
        ("przetworzone", 1)
    ]
    assert [tuple(r) for r in conn.execute("SELECT status, numer_referencyjny FROM jpk_v7m_wysylka").fetchall()] == [
        ("przetworzone", "REF-DOPYTANIE")
    ]
    # Skrót wysłanego pliku przechodzi z próby do rejestru: nie pozwoli wysłać go drugi raz.
    assert conn.execute("SELECT skrot_pliku FROM jpk_v7m_wysylka").fetchone()[0] == skrot


def test_dopytanie_odmowy_zamyka_probe_jako_odrzucona(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _wstaw_deklaracje(conn, tmp_path, "2026-08")
    _wstaw_probe_v7m(conn, "REF-DOPYTANIE")
    klient = _klient_statusu(httpx.Response(200, json={"Code": 400, "Description": "Błąd walidacji", "Details": "P_14", "Upo": ""}))

    with pytest.raises(VatJpkError) as blad:
        uslugi_jpk.dopytaj_status_wysylki(cfg, conn, "2026-08", kontekst=kontekst, srodowisko="test", client=klient)

    assert blad.value.kod == "jpk.bramka.odrzucenie"
    assert [tuple(r) for r in conn.execute("SELECT wynik, zakonczono_ts IS NOT NULL FROM proba_wysylki_jpk").fetchall()] == [
        ("odrzucone", 1)
    ]
    assert [tuple(r) for r in conn.execute("SELECT status FROM jpk_v7m_wysylka").fetchall()] == [("odrzucone",)]


def test_dopytanie_w_toku_zostawia_probe_otwarta(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _wstaw_deklaracje(conn, tmp_path, "2026-08")
    _wstaw_probe_v7m(conn, "REF-DOPYTANIE")
    klient = _klient_statusu(httpx.Response(200, json={"Code": 120, "Description": "Weryfikacja", "Details": "", "Upo": ""}))

    with pytest.raises(TimeoutError, match="wciąż przetwarza"):
        uslugi_jpk.dopytaj_status_wysylki(cfg, conn, "2026-08", kontekst=kontekst, srodowisko="test", client=klient)

    assert [tuple(r) for r in conn.execute("SELECT wynik, zakonczono_ts IS NOT NULL FROM proba_wysylki_jpk").fetchall()] == [
        (None, 0)
    ]
    assert conn.execute("SELECT COUNT(*) FROM jpk_v7m_wysylka").fetchone()[0] == 0


def test_dopytanie_300_zostawia_probe_otwarta_bez_wiersza_odrzucone(tmp_path, conn, kontekst):
    """Status 300 (nieprawidłowy numer referencyjny) nie jest odmową deklaracji (uwaga C033#5):
    próba zostaje nierozstrzygnięta, bez `wynik` i bez wiersza 'odrzucone' w rejestrze złożeń."""
    cfg = _cfg(tmp_path)
    _wstaw_deklaracje(conn, tmp_path, "2026-08")
    _wstaw_probe_v7m(conn, "REF-DOPYTANIE")
    klient = _klient_statusu(
        httpx.Response(400, json={"Code": 300, "Description": "Nieprawidłowy numer referencyjny", "Details": "", "Upo": ""})
    )

    with pytest.raises(TimeoutError, match="Status 300"):
        uslugi_jpk.dopytaj_status_wysylki(cfg, conn, "2026-08", kontekst=kontekst, srodowisko="test", client=klient)

    assert [tuple(r) for r in conn.execute("SELECT wynik, zakonczono_ts IS NOT NULL FROM proba_wysylki_jpk").fetchall()] == [
        (None, 0)
    ]
    assert conn.execute("SELECT COUNT(*) FROM jpk_v7m_wysylka").fetchone()[0] == 0


def test_dopytanie_bez_numeru_odmawia_bez_pytania_bramki(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _wstaw_deklaracje(conn, tmp_path, "2026-08")
    _wstaw_probe_v7m(conn, None)
    klient = _klient_statusu(wyjatek=AssertionError("bramka nie powinna być pytana bez numeru"))

    with pytest.raises(VatJpkError) as blad:
        uslugi_jpk.dopytaj_status_wysylki(cfg, conn, "2026-08", kontekst=kontekst, srodowisko="test", client=klient)

    assert blad.value.kod == "jpk.dopytanie_bez_numeru"
    assert [tuple(r) for r in conn.execute("SELECT zakonczono_ts IS NOT NULL FROM proba_wysylki_jpk").fetchall()] == [(0,)]


def test_dopytanie_bez_otwartej_proby_to_odmowa(tmp_path, conn, kontekst):
    klient = _klient_statusu(wyjatek=AssertionError("bez próby bramka nie jest pytana"))

    with pytest.raises(VatJpkError, match="Nie ma nierozstrzygniętej próby") as blad:
        uslugi_jpk.dopytaj_status_wysylki(_cfg(tmp_path), conn, "2026-08", kontekst=kontekst, srodowisko="test", client=klient)

    assert blad.value.kod == "jpk.brak_nierozstrzygnietej_proby"


def test_dopytanie_v7k_zapisuje_przyjecie_w_rejestrze_kwartalnym(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    conn.execute(
        "INSERT INTO jpk_v7k_deklaracja (okres, z_deklaracja, sciezka_xml) VALUES ('2026-09', 1, 'JPK_V7K_2026-09.xml')"
    )
    conn.execute(
        "INSERT INTO proba_wysylki_jpk_v7k (okres, srodowisko, tryb_autoryzacji, numer_referencyjny, sufiks_korekty) "
        "VALUES ('2026-09', 'test', 'dane_autoryzujace', 'REF-KWARTALNY', '')"
    )
    conn.commit()
    klient = _klient_statusu(httpx.Response(200, json={"Code": 200, "Description": "", "Details": "", "Upo": _UPO_DOPYTANIE}))

    wynik = uslugi_jpk.dopytaj_status_wysylki(cfg, conn, "2026-09", kontekst=kontekst, srodowisko="test", client=klient)

    assert wynik.status == "przetworzone"
    assert [tuple(r) for r in conn.execute("SELECT wynik, zakonczono_ts IS NOT NULL FROM proba_wysylki_jpk_v7k").fetchall()] == [
        ("przetworzone", 1)
    ]
    assert [tuple(r) for r in conn.execute("SELECT okres, status FROM jpk_v7k_wysylka").fetchall()] == [
        ("2026-09", "przetworzone")
    ]


# --- dopytanie o status po przerwanej wysyłce (C205#7) ---

_DROGI_DOPYTANIA = {
    "v7m": ("2026-08", "proba_wysylki_jpk", "jpk_v7m_wysylka", "JPK_V7M"),
    "v7k": ("2026-10", "proba_wysylki_jpk_v7k", "jpk_v7k_wysylka", "JPK_V7K"),
}


def _bez_czekania_na_bramke(monkeypatch) -> None:
    """Polling bramki czeka 3 s między odpytaniami. Sen przechodzi bez skutku, żeby test nie
    czekał dwóch minut na budżet odpytywania."""
    monkeypatch.setattr(jpk_bramka.time, "sleep", lambda _sekundy: None)


def _magazyn_bez_wyniku(request: httpx.Request) -> httpx.Response:
    """Sesja otwarta i wysłana, ale bramka wciąż przetwarza: Status zawsze 100."""
    sciezka = request.url.path
    if sciezka == "/api/Storage/InitUploadSigned":
        return _odpowiedz_init()
    if sciezka.endswith(".zip"):
        return httpx.Response(201)
    if sciezka == "/api/Storage/FinishUpload":
        return httpx.Response(200, json={})
    if sciezka.startswith("/api/Storage/Status/"):
        return httpx.Response(200, json={"Code": 100, "Description": "W toku", "Details": ""})
    raise AssertionError(f"nieoczekiwane żądanie: {request.method} {request.url}")


def _magazyn_odrzuca_przy_statusie(request: httpx.Request) -> httpx.Response:
    """Bramka odpowiada decyzją odmowną na Status po przerwanej wysyłce (kod 401 w JSON)."""
    if request.url.path.startswith("/api/Storage/Status/"):
        return httpx.Response(
            400, json={"Code": 401, "Description": "Weryfikacja negatywna", "Details": "brak podpisu"}
        )
    raise AssertionError(f"nieoczekiwane żądanie: {request.method} {request.url}")


def _przygotuj_droge(rodzaj: str, tmp_path, conn, kontekst) -> Konfiguracja:
    cfg = _cfg(tmp_path)
    if rodzaj == "v7m":
        _wstaw_deklaracje(conn, tmp_path, "2026-08")
    else:
        _profil_v7k(conn, czestotliwosc="kwartalna")
        uslugi_jpk.generuj_v7k(cfg, conn, "2026-10", kontekst=kontekst)
    return cfg


def _wyslij_przerwana(rodzaj: str, cfg, conn, kontekst, monkeypatch) -> None:
    """Wysyłka, po której bramka nie zdążyła z wynikiem: próba zostaje otwarta z numerem."""
    _bez_czekania_na_bramke(monkeypatch)
    okres = _DROGI_DOPYTANIA[rodzaj][0]
    with httpx.Client(transport=httpx.MockTransport(_magazyn_bez_wyniku)) as client:
        with pytest.raises(VatJpkError, match="TimeoutError"):
            if rodzaj == "v7m":
                uslugi_jpk.wyslij_v7m_i_zapisz(
                    cfg, conn, okres, srodowisko="test", client=client, kontekst=kontekst
                )
            else:
                uslugi_jpk.wyslij_v7k_i_zapisz(
                    cfg, conn, okres, srodowisko="test", client=client, kontekst=kontekst
                )


def test_podglad_v7k_odmawia_gdy_nowsza_wersja_czeka_na_zapis(tmp_path, conn, kontekst):
    """Na dysku jest JPK_V7K z pierwszej generacji, a nowsza treść czeka w `plik_oczekujacy`. Podgląd ma
    odmówić kodem `jpk.plik_zalegly_zapis`. Przed poprawką funkcja czytała stary plik bez odmowy."""
    cfg = _przygotuj_droge("v7k", tmp_path, conn, kontekst)
    sciezka = conn.execute("SELECT sciezka_xml FROM jpk_v7k_deklaracja WHERE okres = '2026-10'").fetchone()[0]
    wpis_id = conn.execute("SELECT MAX(id) FROM dziennik_zdarzen").fetchone()[0]
    conn.execute(
        "INSERT INTO plik_oczekujacy (wpis_id, sciezka, bajty) VALUES (?, ?, ?)",
        (wpis_id, sciezka, sqlite3.Binary(b"<JPK>nowsza</JPK>")),
    )
    conn.commit()

    with pytest.raises(VatJpkError) as odmowa:
        uslugi_jpk.podglad_v7k_wygenerowanego(cfg, conn, "2026-10")
    assert odmowa.value.kod == "jpk.plik_zalegly_zapis"


@pytest.mark.parametrize("rodzaj", ["v7m", "v7k"])
def test_dopytanie_po_przerwanej_wysylce_zapisuje_przyjecie_i_upo(
    tmp_path, conn, kontekst, monkeypatch, rodzaj
):
    """C205#7: po przekroczeniu budżetu odpytywania próba zostaje otwarta z numerem referencyjnym.
    Dopytanie tym numerem zapisuje przyjęcie: wiersz rejestru złożeń 'przetworzone', próba zamknięta
    z tym samym numerem i UPO na dysku pod nazwą testową (`-TEST-`), bajt w bajt z odpowiedzią."""
    okres, tabela_proby, tabela_wysylki, rodzaj_pliku = _DROGI_DOPYTANIA[rodzaj]
    cfg = _przygotuj_droge(rodzaj, tmp_path, conn, kontekst)
    _wyslij_przerwana(rodzaj, cfg, conn, kontekst, monkeypatch)
    otwarta = conn.execute(f"SELECT numer_referencyjny, zakonczono_ts FROM {tabela_proby}").fetchone()
    assert (otwarta[0], otwarta[1]) == (_REF, None)
    assert conn.execute(f"SELECT COUNT(*) FROM {tabela_wysylki}").fetchone()[0] == 0

    with httpx.Client(transport=httpx.MockTransport(_mock_handler_sukces)) as client:
        wynik = uslugi_jpk.dopytaj_status_wysylki(
            cfg, conn, okres, kontekst=kontekst, srodowisko="test", client=client
        )

    assert wynik.status == "przetworzone"
    assert wynik.sciezka_upo is not None
    assert wynik.sciezka_upo.name == f"{rodzaj_pliku}_{okres}-TEST-UPO.xml"
    assert wynik.sciezka_upo.read_bytes() == _UPO_BYTES
    zamknieta = conn.execute(
        f"SELECT wynik, numer_referencyjny, zakonczono_ts IS NOT NULL FROM {tabela_proby}"
    ).fetchone()
    assert tuple(zamknieta) == ("przetworzone", _REF, 1)
    wysylki = conn.execute(f"SELECT status, numer_referencyjny, sciezka_upo FROM {tabela_wysylki}").fetchall()
    assert [tuple(w) for w in wysylki] == [("przetworzone", _REF, str(wynik.sciezka_upo))]
    operacje = conn.execute(
        "SELECT operacja FROM dziennik_zdarzen WHERE operacja LIKE 'wysylka_jpk_%.dopytanie'"
    ).fetchall()
    assert [tuple(o) for o in operacje] == [(f"wysylka_jpk_{rodzaj}.dopytanie",)]
    assert uslugi_jpk.nierozstrzygnieta_proba(conn, okres, "test", tabela="proba_wysylki_jpk" if rodzaj == "v7m" else "proba_wysylki_jpk_v7k") is None


@pytest.mark.parametrize("rodzaj", ["v7m", "v7k"])
def test_dopytanie_odrzucenia_zamyka_probe_i_zapisuje_wiersz_odrzucone(
    tmp_path, conn, kontekst, monkeypatch, rodzaj
):
    """Bramka odrzuca deklarację (Status 401 w JSON) przy dopytaniu: próba zamyka się jako odrzucona,
    rejestr złożeń dostaje wiersz 'odrzucone' z treścią odmowy, a UPO nie powstaje. Kod to decyzja
    bramki (`jpk.bramka.odrzucenie`), więc kolejna wysyłka za ten okres jest możliwa."""
    okres, tabela_proby, tabela_wysylki, _ = _DROGI_DOPYTANIA[rodzaj]
    cfg = _przygotuj_droge(rodzaj, tmp_path, conn, kontekst)
    _wyslij_przerwana(rodzaj, cfg, conn, kontekst, monkeypatch)

    with httpx.Client(transport=httpx.MockTransport(_magazyn_odrzuca_przy_statusie)) as client:
        with pytest.raises(VatJpkError) as blad:
            uslugi_jpk.dopytaj_status_wysylki(
                cfg, conn, okres, kontekst=kontekst, srodowisko="test", client=client
            )

    assert blad.value.kod == jpk_bramka.KOD_ODRZUCENIE
    zamknieta = conn.execute(f"SELECT wynik, zakonczono_ts IS NOT NULL FROM {tabela_proby}").fetchone()
    assert tuple(zamknieta) == ("odrzucone", 1)
    wysylka = conn.execute(f"SELECT status, komunikat_bledu FROM {tabela_wysylki}").fetchall()
    assert len(wysylka) == 1
    assert wysylka[0][0] == "odrzucone"
    assert "Status 401" in wysylka[0][1] and "brak podpisu" in wysylka[0][1]
    assert conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = ?",
        (f"wysylka_jpk_{rodzaj}.odrzucona",),
    ).fetchone()[0] == 1


@pytest.mark.parametrize("rodzaj", ["v7m", "v7k"])
def test_dopytanie_gdy_bramka_wciaz_przetwarza_zostawia_probe_otwarta(
    tmp_path, conn, kontekst, monkeypatch, rodzaj
):
    """Bramka dalej przetwarza po budżecie dopytania: `TimeoutError`, próba nadal otwarta z numerem,
    nic nie zapisane w rejestrze złożeń. Ponowne dopytanie jest możliwe i nie wysyła deklaracji."""
    okres, tabela_proby, tabela_wysylki, _ = _DROGI_DOPYTANIA[rodzaj]
    cfg = _przygotuj_droge(rodzaj, tmp_path, conn, kontekst)
    _wyslij_przerwana(rodzaj, cfg, conn, kontekst, monkeypatch)

    with httpx.Client(transport=httpx.MockTransport(_magazyn_bez_wyniku)) as client:
        with pytest.raises(TimeoutError):
            uslugi_jpk.dopytaj_status_wysylki(
                cfg, conn, okres, kontekst=kontekst, srodowisko="test", client=client
            )

    otwarta = conn.execute(f"SELECT numer_referencyjny, zakonczono_ts FROM {tabela_proby}").fetchone()
    assert (otwarta[0], otwarta[1]) == (_REF, None)
    assert conn.execute(f"SELECT COUNT(*) FROM {tabela_wysylki}").fetchone()[0] == 0


def test_dopytanie_bez_proby_albo_bez_numeru_odmawia_bez_sieci(tmp_path, conn, kontekst):
    """Brak nierozstrzygniętej próby i próba bez numeru referencyjnego (przerwanie przed InitUpload)
    to odmowa z kodem, zanim cokolwiek pójdzie do bramki. Program nie zgaduje numeru."""
    cfg = _cfg(tmp_path)
    _wstaw_deklaracje(conn, tmp_path, "2026-08")
    bez_sieci = httpx.Client(transport=httpx.MockTransport(_mock_handler_nie_wolno))

    with pytest.raises(VatJpkError) as brak:
        uslugi_jpk.dopytaj_status_wysylki(
            cfg, conn, "2026-08", kontekst=kontekst, srodowisko="test", client=bez_sieci
        )
    assert brak.value.kod == "jpk.brak_nierozstrzygnietej_proby"

    conn.execute(
        "INSERT INTO proba_wysylki_jpk (okres, srodowisko, tryb_autoryzacji) "
        "VALUES ('2026-08', 'test', 'dane_autoryzujace')"
    )
    conn.commit()
    with pytest.raises(VatJpkError) as bez_numeru:
        uslugi_jpk.dopytaj_status_wysylki(
            cfg, conn, "2026-08", kontekst=kontekst, srodowisko="test", client=bez_sieci
        )
    assert bez_numeru.value.kod == "jpk.dopytanie_bez_numeru"
    assert conn.execute("SELECT zakonczono_ts FROM proba_wysylki_jpk").fetchone()[0] is None


def test_otwarte_proby_wysylki_wskazuja_rodzaj_i_znikaja_po_zamknieciu(conn, kontekst):
    """Okno czyta z bazy, która próba wisi za okres i środowisko: V7M, V7K, a po zamknięciu nic.
    Próba na innej bramce albo za inny okres nie wchodzi w wynik."""
    conn.execute(
        "INSERT INTO jpk_v7k_deklaracja (okres, z_deklaracja, sciezka_xml) VALUES ('2026-09', 1, 'v7k.xml')"
    )
    conn.execute(
        "INSERT INTO proba_wysylki_jpk_v7k (okres, srodowisko, tryb_autoryzacji, szczegoly) "
        "VALUES ('2026-09', 'test', 'dane_autoryzujace', 'TimeoutError')"
    )
    conn.execute(
        "INSERT INTO jpk_v7m_deklaracja (okres, sciezka_xml, p_37_suma_podstaw, p_38_podatek_nalezny, "
        "p_48_podatek_naliczony, p_51_do_zaplaty, p_53_nadwyzka_naliczonego, p_62_do_przeniesienia) "
        "VALUES ('2026-08', 'v7m.xml', '0', '0', '0', '0', '0', '0')"
    )
    conn.execute(
        "INSERT INTO proba_wysylki_jpk (okres, srodowisko, tryb_autoryzacji, szczegoly) "
        "VALUES ('2026-08', 'test', 'dane_autoryzujace', 'TimeoutError')"
    )
    conn.commit()

    assert uslugi_jpk.otwarte_proby_wysylki(conn, "2026-08", "test") == ("JPK_V7M",)
    assert uslugi_jpk.otwarte_proby_wysylki(conn, "2026-09", "test") == ("JPK_V7K",)
    assert uslugi_jpk.otwarte_proby_wysylki(conn, "2026-08", "prod") == ()

    uslugi_jpk.zamknij_probe(conn, "2026-08", "test", numer_referencyjny="", kontekst=kontekst)
    assert uslugi_jpk.otwarte_proby_wysylki(conn, "2026-08", "test") == ()


# Kwartał III 2026: okno progu to od 2025-07 (III kwartał 2026 minus 12 miesięcy) do 2026-08, czyli 2. miesiąc kwartału.
_OKRES_ZAL15 = "2026-09"


def _faktura_zal15(conn, *, numer: str, data: str, netto: str, towar: int | None) -> None:
    """Faktura z jedną pozycją z załącznika nr 15: `towar` 1 to towar, 0 to usługa, None to nie podano.
    Pozycja netto `netto`, VAT 23%, kwota VAT liczona ręcznie w wywołaniach."""
    vat = str(Decimal(netto) * Decimal("0.23"))
    fid = _dodaj_fakture_sprzedazy(conn, numer=numer, data=data, pozycje=(("23", netto, vat),))
    conn.execute(
        "UPDATE pozycja_faktury_sprzedazy SET zalacznik_15 = 1, towar_zal15 = ? WHERE faktura_id = ?",
        (towar, fid),
    )
    conn.commit()


def test_v7k_odmawia_gdy_towary_zal15_przekrocza_50000_w_miesiacu(tmp_path, conn):
    """Art. 99 ust. 3a pkt 2: towary z zał. 15 za 60 000,00 zł netto w sierpniu 2026 przekraczają 50 000 zł
    w jednym miesiącu, więc kwartalna metoda nie przysługuje. Bramka odmawia, zanim powstanie plik."""
    cfg = _cfg(tmp_path)
    _profil_v7k(conn, czestotliwosc="kwartalna")
    _faktura_zal15(conn, numer="FV/2026/8", data="2026-08-10", netto="60000.00", towar=1)
    with pytest.raises(VatJpkError) as info:
        uslugi_jpk._wymagaj_metody_kwartalnej(conn, cfg, _OKRES_ZAL15)
    assert info.value.kod == "jpk.v7k_zal15_towary"


def test_v7k_przepuszcza_towary_zal15_rowno_50000(tmp_path, conn):
    """Próg jest „nie przekroczyła”: 50 000,00 zł netto towarów w miesiącu zostaje w kwartalnej metodzie."""
    cfg = _cfg(tmp_path)
    _profil_v7k(conn, czestotliwosc="kwartalna")
    _faktura_zal15(conn, numer="FV/2026/8", data="2026-08-10", netto="50000.00", towar=1)
    uslugi_jpk._wymagaj_metody_kwartalnej(conn, cfg, _OKRES_ZAL15)


def test_v7k_nie_sumuje_miesiecy_tylko_liczy_w_kazdym_osobno(tmp_path, conn):
    """„w żadnym miesiącu”: 30 000,00 zł w lipcu i 30 000,00 zł w sierpniu to 60 000,00 zł w kwartale,
    ale żaden miesiąc nie przekracza 50 000 zł, więc metoda kwartalna zostaje."""
    cfg = _cfg(tmp_path)
    _profil_v7k(conn, czestotliwosc="kwartalna")
    _faktura_zal15(conn, numer="FV/2026/7", data="2026-07-10", netto="30000.00", towar=1)
    _faktura_zal15(conn, numer="FV/2026/8", data="2026-08-10", netto="30000.00", towar=1)
    uslugi_jpk._wymagaj_metody_kwartalnej(conn, cfg, _OKRES_ZAL15)


def test_v7k_nie_liczy_uslug_z_zal15(tmp_path, conn):
    """Załącznik nr 15 obejmuje też usługi, a próg art. 99 ust. 3a pkt 2 dotyczy tylko towarów:
    60 000,00 zł netto usług oznaczonych jako usługi nie odbiera kwartalnej metody."""
    cfg = _cfg(tmp_path)
    _profil_v7k(conn, czestotliwosc="kwartalna")
    _faktura_zal15(conn, numer="FV/2026/8", data="2026-08-10", netto="60000.00", towar=0)
    uslugi_jpk._wymagaj_metody_kwartalnej(conn, cfg, _OKRES_ZAL15)


def test_v7k_odmawia_gdy_rodzaj_nieznany_a_suma_moze_przekroczyc_prog(tmp_path, conn):
    """Pozycja z zał. 15 bez oznaczenia rodzaju (sprzed oznaczania) za 60 000,00 zł netto: program nie
    zgaduje, czy to towar, więc odmawia z kodem o nieznanym rodzaju."""
    cfg = _cfg(tmp_path)
    _profil_v7k(conn, czestotliwosc="kwartalna")
    _faktura_zal15(conn, numer="FV/2026/8", data="2026-08-10", netto="60000.00", towar=None)
    with pytest.raises(VatJpkError) as info:
        uslugi_jpk._wymagaj_metody_kwartalnej(conn, cfg, _OKRES_ZAL15)
    assert info.value.kod == "jpk.v7k_zal15_nieznany_rodzaj"
    # Komunikat wymienia fakturę z pozycją bez rodzaju i podaje polecenie, którym ją oznaczyć.
    assert "FV/2026/8, pozycja 1:" in str(info.value)
    assert "faktury rodzaj-zal15 --faktura " in str(info.value)
    assert "--lp 1 --rodzaj <towar|usluga>" in str(info.value)


def test_v7k_trzeci_miesiac_kwartalu_nie_blokuje_jego_deklaracji(tmp_path, conn):
    """Art. 99 ust. 3c pkt 2: 60 000,00 zł netto towarów z zał. 15 we wrześniu 2026 (3. miesiąc III kwartału)
    nie blokuje kwartalnej deklaracji za III kwartał 2026, którą bramka sprawdza za `_OKRES_ZAL15`."""
    cfg = _cfg(tmp_path)
    _profil_v7k(conn, czestotliwosc="kwartalna")
    _faktura_zal15(conn, numer="FV/2026/9", data="2026-09-10", netto="60000.00", towar=1)
    uslugi_jpk._wymagaj_metody_kwartalnej(conn, cfg, _OKRES_ZAL15)


def test_v7k_trzeci_miesiac_zamyka_metode_od_nastepnego_kwartalu(tmp_path, conn):
    """Ten sam wrzesień 2026 zamyka kwartalną metodę od IV kwartału 2026: za grudzień 2026 odmowa,
    a komunikat podaje, od którego kwartału zaczynają się rozliczenia miesięczne."""
    cfg = _cfg(tmp_path)
    _profil_v7k(conn, czestotliwosc="kwartalna")
    _faktura_zal15(conn, numer="FV/2026/9", data="2026-09-10", netto="60000.00", towar=1)
    with pytest.raises(VatJpkError) as info:
        uslugi_jpk._wymagaj_metody_kwartalnej(conn, cfg, "2026-12")
    assert info.value.kod == "jpk.v7k_zal15_towary"
    assert "od 4. kwartału 2026 r." in str(info.value)


def test_v7k_przekroczenie_w_sierpniu_odmawia_za_sierpien(tmp_path, conn):
    """Art. 99 ust. 3c pkt 1: 60 000,00 zł netto towarów z zał. 15 w sierpniu 2026 (2. miesiąc III kwartału) zamyka
    kwartalne rozliczenia od III kwartału. Plik za sierpień nie może więc przejść jako kwartalny; wcześniej
    okno pomijało miesiąc równy `okres` i przepuszczało go."""
    cfg = _cfg(tmp_path)
    _profil_v7k(conn, czestotliwosc="kwartalna")
    _faktura_zal15(conn, numer="FV/2026/8", data="2026-08-10", netto="60000.00", towar=1)
    with pytest.raises(VatJpkError) as info:
        uslugi_jpk._wymagaj_metody_kwartalnej(conn, cfg, "2026-08")
    assert info.value.kod == "jpk.v7k_zal15_towary"
    assert "od 3. kwartału 2026 r." in str(info.value)


def test_v7k_przekroczenie_w_sierpniu_odmawia_za_lipiec(tmp_path, conn):
    """Sierpień 2026 (2. miesiąc III kwartału) z 60 000,00 zł netto towarów zamyka kwartalną metodę także dla pliku
    za lipiec: okno kończy się na 2. miesiącu kwartału, a nie na miesiącu pliku. Plik za lipiec to ten sam kwartał,
    więc odmowa ma ten sam komunikat co za sierpień."""
    cfg = _cfg(tmp_path)
    _profil_v7k(conn, czestotliwosc="kwartalna")
    _faktura_zal15(conn, numer="FV/2026/8", data="2026-08-10", netto="60000.00", towar=1)
    with pytest.raises(VatJpkError) as info:
        uslugi_jpk._wymagaj_metody_kwartalnej(conn, cfg, "2026-07")
    assert info.value.kod == "jpk.v7k_zal15_towary"
    assert "od 3. kwartału 2026 r." in str(info.value)


def test_v7k_przekroczenie_we_wrzesniu_nie_blokuje_lipca(tmp_path, conn):
    """Art. 99 ust. 3c pkt 2: 60 000,00 zł netto towarów z zał. 15 we wrześniu 2026 (3. miesiąc III kwartału) nie
    blokuje kwartalnej metody za lipiec tego kwartału. Wrzesień zamyka metodę dopiero od IV kwartału."""
    cfg = _cfg(tmp_path)
    _profil_v7k(conn, czestotliwosc="kwartalna")
    _faktura_zal15(conn, numer="FV/2026/9", data="2026-09-10", netto="60000.00", towar=1)
    uslugi_jpk._wymagaj_metody_kwartalnej(conn, cfg, "2026-07")


def test_v7k_drugi_miesiac_zamyka_metode_od_swojego_kwartalu(tmp_path, conn):
    """Przekroczenie w 2. miesiącu I kwartału 2026 (luty, 60 000,00 zł netto) zamyka kwartalną metodę od tego
    kwartału, więc odmawia też za III kwartał 2026; komunikat wskazuje „od 1. kwartału 2026 r.”.
    Profil jest kwartalny od stycznia: przy serii od lipca komunikat podałby jej początek, 3. kwartał."""
    cfg = _cfg(tmp_path)
    conn.execute("UPDATE profil_podatkowy SET czestotliwosc_jpk = 'kwartalna', metoda_kasowa = 0")
    conn.commit()
    _faktura_zal15(conn, numer="FV/2026/2", data="2026-02-10", netto="60000.00", towar=1)
    with pytest.raises(VatJpkError) as info:
        uslugi_jpk._wymagaj_metody_kwartalnej(conn, cfg, _OKRES_ZAL15)
    assert info.value.kod == "jpk.v7k_zal15_towary"
    assert "od 1. kwartału 2026 r." in str(info.value)


@pytest.mark.parametrize(
    ("miesiac", "od"),
    [("2026-01", "2026-01"), ("2026-02", "2026-01"), ("2026-03", "2026-04"), ("2026-12", "2027-01")],
)
def test_pierwszy_miesiac_rozliczen_miesiecznych_wedlug_ust_3c(miesiac, od):
    """Art. 99 ust. 3c: 1. i 2. miesiąc kwartału zaczyna rozliczenia miesięczne od swojego kwartału,
    3. miesiąc od następnego, także przez przełom roku."""
    from eliczydlo.jpk import v7k as jpk_v7k

    assert jpk_v7k.pierwszy_miesiac_rozliczen_miesiecznych(miesiac) == od


def _ustaw_walute(conn, numer: str, waluta: str, kurs: str | None) -> None:
    conn.execute(
        "UPDATE faktura_sprzedazy SET waluta = ?, kurs_nbp = ? WHERE numer = ?",
        (waluta, kurs, numer),
    )
    conn.commit()


def test_v7k_prog_zal15_liczy_towary_w_zlotych_po_kursie_faktury(tmp_path, conn):
    """Próg 50 000 zł jest w złotych: 12 000,00 EUR towarów z zał. 15 po kursie VAT 4,2500 to 51 000,00 zł i odmawia;
    11 000,00 EUR to 46 750,00 zł i przechodzi. Kwota netto na fakturze w EUR nie może porównać się z progiem wprost."""
    cfg = _cfg(tmp_path)
    _profil_v7k(conn, czestotliwosc="kwartalna")
    _faktura_zal15(conn, numer="FV/2026/8", data="2026-08-10", netto="12000.00", towar=1)
    _ustaw_walute(conn, "FV/2026/8", "EUR", "4.2500")
    with pytest.raises(VatJpkError) as info:
        uslugi_jpk._wymagaj_metody_kwartalnej(conn, cfg, _OKRES_ZAL15)
    assert info.value.kod == "jpk.v7k_zal15_towary"


def test_v7k_prog_zal15_w_zlotych_przepuszcza_ponizej_progu(tmp_path, conn):
    """11 000,00 EUR towarów z zał. 15 po kursie 4,2500 to 46 750,00 zł, poniżej 50 000 zł: metoda kwartalna zostaje."""
    cfg = _cfg(tmp_path)
    _profil_v7k(conn, czestotliwosc="kwartalna")
    _faktura_zal15(conn, numer="FV/2026/8", data="2026-08-10", netto="11000.00", towar=1)
    _ustaw_walute(conn, "FV/2026/8", "EUR", "4.2500")
    uslugi_jpk._wymagaj_metody_kwartalnej(conn, cfg, _OKRES_ZAL15)


def test_v7k_faktura_w_walucie_bez_kursu_jest_odmowa(tmp_path, conn):
    """Faktura w EUR bez kursu VAT nie ma z czego policzyć złotych, więc program odmawia zamiast zgadywać kurs."""
    cfg = _cfg(tmp_path)
    _profil_v7k(conn, czestotliwosc="kwartalna")
    _faktura_zal15(conn, numer="FV/2026/8", data="2026-08-10", netto="11000.00", towar=1)
    _ustaw_walute(conn, "FV/2026/8", "EUR", None)
    with pytest.raises(VatJpkError) as info:
        uslugi_jpk._wymagaj_metody_kwartalnej(conn, cfg, _OKRES_ZAL15)
    assert info.value.kod == "jpk.v7k_zal15_brak_kursu"


@pytest.mark.parametrize(
    ("data", "kod"),
    [
        ("2025-06-15", None),  # przed oknem: III 2025 jest poza czterema kwartałami przed III 2026
        ("2025-07-15", "jpk.v7k_zal15_towary"),  # pierwszy miesiąc okna: lipiec 2025
    ],
)
def test_v7k_okno_progu_to_piec_kwartalow_z_biezacym(tmp_path, conn, data, kod):
    """Okno to bieżący kwartał i 4 poprzedzające, czyli 15 miesięcy od lipca 2025 do września 2026."""
    cfg = _cfg(tmp_path)
    _profil_v7k(conn, czestotliwosc="kwartalna")
    _faktura_zal15(conn, numer="FV/2025/7", data=data, netto="60000.00", towar=1)
    if kod is None:
        uslugi_jpk._wymagaj_metody_kwartalnej(conn, cfg, _OKRES_ZAL15)
    else:
        with pytest.raises(VatJpkError) as info:
            uslugi_jpk._wymagaj_metody_kwartalnej(conn, cfg, _OKRES_ZAL15)
        assert info.value.kod == kod


def _podglad_upo_bez_parsowania(monkeypatch):
    """Atrapa czytania pliku UPO: zwraca nazwę pliku, żeby test widział, który plik wybrano."""
    from eliczydlo.jpk import podglad as jpk_podglad

    monkeypatch.setattr(
        uslugi_jpk,
        "podglad_upo_z_pliku",
        lambda sciezka: jpk_podglad.PodgladUPO(pola=(("Plik", sciezka.name),)),
    )


def test_podglad_v7m_bez_pliku_na_dysku_odmawia_z_instrukcja(conn, tmp_path):
    """Wiersz deklaracji jest, pliku nie ma (baza odtworzona bez katalogu z JPK). Ma być odmowa z instrukcją
    ponownej generacji, a nie `OSError`, który na stronie był błędem 500."""
    sciezka = _wstaw_deklaracje(conn, tmp_path, "2026-10")
    sciezka.unlink()
    with pytest.raises(VatJpkError) as blad:
        uslugi_jpk.podglad_v7m_wygenerowanego(_cfg(tmp_path), conn, "2026-10")
    assert blad.value.kod == "jpk.brak_wygenerowanego"
    assert "nie jest na dysku" in str(blad.value)
    assert "Wygeneruj JPK_V7M za 2026-10 ponownie" in str(blad.value)
    assert "jpk v7m --okres 2026-10" in str(blad.value)


def test_podglad_v7k_bez_pliku_na_dysku_odmawia_z_instrukcja(conn, tmp_path):
    sciezka = _wstaw_deklaracje_v7k(conn, tmp_path, "2026-09", b"<JPK/>")
    sciezka.unlink()
    with pytest.raises(VatJpkError) as blad:
        uslugi_jpk.podglad_v7k_wygenerowanego(_cfg(tmp_path), conn, "2026-09")
    assert blad.value.kod == "jpk.brak_wygenerowanego"
    assert "nie jest na dysku" in str(blad.value)
    assert "Wygeneruj JPK_V7K za 2026-09 ponownie" in str(blad.value)
    assert "jpk v7k --okres 2026-09" in str(blad.value)


def test_podglad_upo_nazywa_status_najnowszej_wysylki_bez_upo(conn, tmp_path, monkeypatch):
    """C206#12: JPK przyjęty (wiersz z UPO), potem korekta odrzucona (wiersz bez UPO). Podgląd za
    okres pokazuje UPO wcześniejszej wysyłki, ale z uwagą o statusie najnowszej. Bez uwagi
    użytkownik uznałby odrzuconą korektę za przyjętą."""
    _podglad_upo_bez_parsowania(monkeypatch)
    conn.execute(
        "INSERT INTO jpk_v7m_deklaracja (okres, sciezka_xml, p_37_suma_podstaw, p_38_podatek_nalezny, "
        "p_48_podatek_naliczony, p_51_do_zaplaty, p_53_nadwyzka_naliczonego, p_62_do_przeniesienia) "
        "VALUES ('2026-08', 'v7m.xml', '0', '0', '0', '0', '0', '0')"
    )
    conn.execute(
        "INSERT INTO jpk_v7m_wysylka (okres, tryb_autoryzacji, srodowisko, status, sciezka_upo) "
        "VALUES ('2026-08', 'dane_autoryzujace', 'prod', 'przetworzone', ?)",
        (str(tmp_path / "JPK_V7M_2026-08-UPO.xml"),),
    )
    conn.execute(
        "INSERT INTO jpk_v7m_wysylka (okres, tryb_autoryzacji, srodowisko, status, komunikat_bledu) "
        "VALUES ('2026-08', 'dane_autoryzujace', 'prod', 'odrzucone', 'Status 300')"
    )
    conn.commit()

    upo = uslugi_jpk.podglad_upo_wysylki(conn, "2026-08", "prod")

    assert upo is not None
    assert upo.pola == (("Plik", "JPK_V7M_2026-08-UPO.xml"),)
    assert upo.uwaga is not None
    assert "status „odrzucone”" in upo.uwaga
    assert "nie ma UPO" in upo.uwaga


def test_podglad_upo_bez_nowszej_wysylki_nie_dodaje_uwagi(conn, tmp_path, monkeypatch):
    """Uwaga o nowszej wysyłce pojawia się tylko wtedy, gdy nowsza istnieje. Przyjęta wysyłka
    bez następców pokazuje swoje UPO bez uwagi."""
    _podglad_upo_bez_parsowania(monkeypatch)
    conn.execute(
        "INSERT INTO jpk_v7m_deklaracja (okres, sciezka_xml, p_37_suma_podstaw, p_38_podatek_nalezny, "
        "p_48_podatek_naliczony, p_51_do_zaplaty, p_53_nadwyzka_naliczonego, p_62_do_przeniesienia) "
        "VALUES ('2026-08', 'v7m.xml', '0', '0', '0', '0', '0', '0')"
    )
    conn.execute(
        "INSERT INTO jpk_v7m_wysylka (okres, tryb_autoryzacji, srodowisko, status, sciezka_upo) "
        "VALUES ('2026-08', 'dane_autoryzujace', 'prod', 'przetworzone', ?)",
        (str(tmp_path / "JPK_V7M_2026-08-UPO.xml"),),
    )
    conn.commit()

    upo = uslugi_jpk.podglad_upo_wysylki(conn, "2026-08", "prod")

    assert upo is not None
    assert upo.pola == (("Plik", "JPK_V7M_2026-08-UPO.xml"),)
    assert upo.uwaga is None


def test_przenies_stare_upo_odmawia_gdy_plik_wskazuje_tez_wiersz_prod(tmp_path, conn, kontekst):
    """C205#10: stare UPO testowe ma nazwę produkcyjną, a wiersz prod za ten sam okres też na nie
    wskazuje. Przeniesienie zostawiłoby wiersz prod bez pliku, więc odmawia przed `replace`."""
    cfg = _cfg(tmp_path)
    katalog = cfg.sciezka("biezace") / "2026" / "jpk"
    katalog.mkdir(parents=True)
    wspolny = katalog / "JPK_V7M_2026-08-UPO.xml"
    wspolny.write_bytes(b"<UPO>prod</UPO>")
    _wstaw_deklaracje(conn, tmp_path, "2026-08")
    conn.execute(
        "INSERT INTO jpk_v7m_wysylka (okres, tryb_autoryzacji, srodowisko, status, sciezka_upo) "
        "VALUES ('2026-08', 'dane_autoryzujace', 'test', 'przetworzone', ?)",
        (str(wspolny),),
    )
    conn.execute(
        "INSERT INTO jpk_v7m_wysylka (okres, tryb_autoryzacji, srodowisko, status, sciezka_upo) "
        "VALUES ('2026-08', 'dane_autoryzujace', 'prod', 'przetworzone', ?)",
        (str(wspolny),),
    )
    conn.commit()

    with pytest.raises(VatJpkError) as blad:
        uslugi_jpk.przenies_stare_upo_testowe(cfg, conn, kontekst=kontekst)

    assert blad.value.kod == "jpk.upo_kolizja_srodowisk"
    assert wspolny.read_bytes() == b"<UPO>prod</UPO>"
    assert not (katalog / "JPK_V7M_2026-08-TEST-UPO.xml").exists()
    wiersze = conn.execute("SELECT srodowisko, sciezka_upo FROM jpk_v7m_wysylka ORDER BY id").fetchall()
    assert [(w[0], w[1]) for w in wiersze] == [("test", str(wspolny)), ("prod", str(wspolny))]


def test_przenies_stare_upo_naprawia_wiersz_po_awarii_miedzy_replace_a_update(tmp_path, conn, kontekst):
    """C205#10: awaria po `replace`, przed UPDATE. Plik jest już pod nazwą z `-TEST-`, wiersz nadal
    wskazuje stary. Ponowne uruchomienie dopisuje ścieżkę do wiersza i nie odmawia."""
    cfg = _cfg(tmp_path)
    katalog = cfg.sciezka("biezace") / "2026" / "jpk"
    katalog.mkdir(parents=True)
    stary = katalog / "JPK_V7M_2026-08-UPO.xml"
    nowy = katalog / "JPK_V7M_2026-08-TEST-UPO.xml"
    nowy.write_bytes(b"<UPO>testowe</UPO>")
    _wstaw_deklaracje(conn, tmp_path, "2026-08")
    conn.execute(
        "INSERT INTO jpk_v7m_wysylka (okres, tryb_autoryzacji, srodowisko, status, sciezka_upo) "
        "VALUES ('2026-08', 'dane_autoryzujace', 'test', 'przetworzone', ?)",
        (str(stary),),
    )
    conn.commit()

    wynik = uslugi_jpk.przenies_stare_upo_testowe(cfg, conn, kontekst=kontekst)

    assert len(wynik.przeniesione) == 1
    assert conn.execute("SELECT sciezka_upo FROM jpk_v7m_wysylka").fetchone()[0] == str(nowy)
    assert nowy.read_bytes() == b"<UPO>testowe</UPO>"
    assert uslugi_jpk.przenies_stare_upo_testowe(cfg, conn, kontekst=kontekst).juz_przeniesione == 1


def _wyslij_na_prod(rodzaj: str, cfg, conn, kontekst, client):
    okres = _DROGI_DOPYTANIA[rodzaj][0]
    if rodzaj == "v7m":
        return uslugi_jpk.wyslij_v7m_i_zapisz(
            cfg, conn, okres, srodowisko="prod", client=client, kontekst=kontekst
        )
    return uslugi_jpk.wyslij_v7k_i_zapisz(
        cfg, conn, okres, srodowisko="prod", client=client, kontekst=kontekst
    )


@pytest.mark.parametrize("rodzaj", ["v7m", "v7k"])
def test_prod_nie_wysyla_drugi_raz_przyjetego_zlozenia_bez_upo(tmp_path, conn, kontekst, rodzaj):
    """Złożenie przyjęte przez bramkę prod bez UPO (wiersz `wyslane`) nie idzie drugi raz. Odmawia
    reguła przyjęcia przed wierszem próby i bez żądania do bramki. Bez niej druga wysyłka przeszłaby
    i w rejestrze złożeń powstałby drugi wiersz za ten sam okres."""
    okres, tabela_proby, tabela_wysylki, _ = _DROGI_DOPYTANIA[rodzaj]
    cfg = _przygotuj_droge(rodzaj, tmp_path, conn, kontekst)
    with httpx.Client(transport=httpx.MockTransport(_upo_z_bramki(None))) as client:
        _wyslij_na_prod(rodzaj, cfg, conn, kontekst, client)
    assert conn.execute(f"SELECT wynik FROM {tabela_proby}").fetchone()[0] == "wyslane"
    assert conn.execute(f"SELECT status FROM {tabela_wysylki}").fetchone()[0] == "wyslane"

    with httpx.Client(transport=httpx.MockTransport(_mock_handler_nie_wolno)) as client:
        with pytest.raises(VatJpkError) as blad:
            _wyslij_na_prod(rodzaj, cfg, conn, kontekst, client)

    assert blad.value.kod == "jpk.juz_przyjeta"
    assert conn.execute(f"SELECT COUNT(*) FROM {tabela_proby}").fetchone()[0] == 1
    assert conn.execute(f"SELECT COUNT(*) FROM {tabela_wysylki}").fetchone()[0] == 1


def test_prod_nie_wysyla_ponownie_tej_samej_korekty(tmp_path, conn, kontekst):
    """Korekta przyjęta przez prod, której wiersz rejestru zginął, nie idzie drugi raz tym samym plikiem.
    Przyjęcie zna tylko próba (`wynik='wyslane'` i `skrot_pliku`), bo wiersza `jpk_v7m_wysylka` nie ma. Odmawia
    skrót z próby, zanim cokolwiek wyjdzie. Rejestr złożeń nie może być jedynym źródłem skrótów."""
    cfg = _cfg(tmp_path)
    _wstaw_deklaracje(conn, tmp_path, "2026-08")
    with httpx.Client(transport=httpx.MockTransport(_upo_z_bramki(b"<UPO>ZLOZENIE</UPO>"))) as client:
        _wyslij_na_prod("v7m", cfg, conn, kontekst, client)
    uslugi_jpk.generuj_v7m(cfg, conn, "2026-08", kontekst=kontekst)
    with httpx.Client(transport=httpx.MockTransport(_upo_z_bramki(None))) as client:
        _wyslij_na_prod("v7m", cfg, conn, kontekst, client)
    conn.execute("DELETE FROM jpk_v7m_wysylka WHERE id = (SELECT MAX(id) FROM jpk_v7m_wysylka)")
    conn.commit()

    with httpx.Client(transport=httpx.MockTransport(_mock_handler_nie_wolno)) as client:
        with pytest.raises(VatJpkError) as blad:
            _wyslij_na_prod("v7m", cfg, conn, kontekst, client)

    assert blad.value.kod == "jpk.plik_juz_wyslany"
    assert conn.execute("SELECT COUNT(*) FROM proba_wysylki_jpk").fetchone()[0] == 2
    assert conn.execute("SELECT COUNT(*) FROM jpk_v7m_wysylka").fetchone()[0] == 1


# --- dane próby, przyjęcie bez UPO, zamknięcie z rodzajem, dopytanie z próby ---


def _ksieguj_i_zasil_sprzedaz(conn, numer: str, data: date, netto: str, vat: str, nr_ksef: str | None) -> None:
    faktura = _dodaj_fakture_sprzedazy(
        conn, numer=numer, data=data.isoformat(), pozycje=(("23", netto, vat),), nr_ksef=nr_ksef
    )
    _ksieguj_sprzedaz(conn, faktura, data=data, netto=netto)
    rv.zasilanie_sprzedaz(conn, faktura)


def test_po_przyjeciu_bez_upo_generator_daje_korekte_i_wysylka_ja_przepuszcza(tmp_path, conn, kontekst):
    """Przyjęcie bez UPO (status 200, wiersz `wyslane`) jest przyjęciem. Następne generowanie daje plik
    `_korekta` z CelZlozenia 2, a wysyłka go przepuszcza. Generator musi czytać przyjęcie z próby, bo rejestr
    złożeń pokazuje je jako `wyslane`, a bez tego wybierałby złożenie pierwotne i odmowa `juz_przyjeta`
    kazałaby wysłać korektę, której generator nie tworzy."""
    from lxml import etree

    cfg = _cfg(tmp_path)
    _wstaw_deklaracje(conn, tmp_path, "2026-08")
    with httpx.Client(transport=httpx.MockTransport(_upo_z_bramki(None))) as client:
        _wyslij_na_prod("v7m", cfg, conn, kontekst, client)

    uslugi_jpk.generuj_v7m(cfg, conn, "2026-08", kontekst=kontekst)

    sciezka = Path(conn.execute("SELECT sciezka_xml FROM jpk_v7m_deklaracja").fetchone()[0])
    assert sciezka.name == "JPK_V7M_2026-08_korekta.xml"
    cel = etree.fromstring(sciezka.read_bytes()).xpath("//*[local-name()='CelZlozenia']/text()")
    assert cel == ["2"]
    with httpx.Client(transport=httpx.MockTransport(_upo_z_bramki(b"<UPO>KOREKTA</UPO>"))) as client:
        wysylka = _wyslij_na_prod("v7m", cfg, conn, kontekst, client)
    assert wysylka.status == "przetworzone"
    assert conn.execute("SELECT COUNT(*) FROM jpk_v7m_wysylka").fetchone()[0] == 2


def test_po_zamknieciu_probe_z_numerem_generator_daje_korekte_i_wysylka_ja_przepuszcza(
    tmp_path, conn, kontekst, monkeypatch
):
    """Próba przerwana po otwarciu sesji zamknięta `zamknij_probe` z numerem jest przyjęciem. Następne
    generowanie daje `_korekta` z CelZlozenia 2, a wysyłka ją przyjmuje. Bez tego generator wybierał złożenie
    pierwotne i odmowa `juz_przyjeta` nie miała pliku, który by ją spełnił."""
    _bez_czekania_na_bramke(monkeypatch)
    cfg = _cfg(tmp_path)
    _wstaw_deklaracje(conn, tmp_path, "2026-08")
    with httpx.Client(transport=httpx.MockTransport(_magazyn_bez_wyniku)) as client:
        with pytest.raises(VatJpkError, match="TimeoutError"):
            uslugi_jpk.wyslij_v7m_i_zapisz(cfg, conn, "2026-08", srodowisko="prod", client=client, kontekst=kontekst)
    uslugi_jpk.zamknij_probe(conn, "2026-08", "prod", numer_referencyjny="NR-PROD-1", kontekst=kontekst)

    uslugi_jpk.generuj_v7m(cfg, conn, "2026-08", kontekst=kontekst)

    sciezka = Path(conn.execute("SELECT sciezka_xml FROM jpk_v7m_deklaracja").fetchone()[0])
    assert sciezka.name == "JPK_V7M_2026-08_korekta.xml"
    with httpx.Client(transport=httpx.MockTransport(_upo_z_bramki(b"<UPO>KOREKTA</UPO>"))) as client:
        wysylka = _wyslij_na_prod("v7m", cfg, conn, kontekst, client)
    assert wysylka.status == "przetworzone"


def test_zamkniecie_dwoch_otwartych_prob_wymaga_rodzaju(tmp_path, conn, kontekst):
    """Za okres i bramkę są dwie nierozstrzygnięte próby (V7M i V7K). Zamknięcie bez rodzaju odmawia
    i nic nie zamyka. Z rodzajem zamyka tylko wskazaną próbę, druga zostaje otwarta."""
    conn.execute(
        "INSERT INTO jpk_v7k_deklaracja (okres, z_deklaracja, sciezka_xml) VALUES ('2026-08', 1, 'v7k.xml')"
    )
    conn.execute(
        "INSERT INTO jpk_v7m_deklaracja (okres, sciezka_xml, p_37_suma_podstaw, p_38_podatek_nalezny, "
        "p_48_podatek_naliczony, p_51_do_zaplaty, p_53_nadwyzka_naliczonego, p_62_do_przeniesienia) "
        "VALUES ('2026-08', 'v7m.xml', '0', '0', '0', '0', '0', '0')"
    )
    conn.execute(
        "INSERT INTO proba_wysylki_jpk (okres, srodowisko, tryb_autoryzacji) VALUES ('2026-08', 'test', 'dane_autoryzujace')"
    )
    conn.execute(
        "INSERT INTO proba_wysylki_jpk_v7k (okres, srodowisko, tryb_autoryzacji) "
        "VALUES ('2026-08', 'test', 'dane_autoryzujace')"
    )
    conn.commit()

    with pytest.raises(VatJpkError) as blad:
        uslugi_jpk.zamknij_probe(conn, "2026-08", "test", numer_referencyjny="", kontekst=kontekst)
    assert blad.value.kod == "jpk.dwie_nierozstrzygniete_proby"
    assert uslugi_jpk.otwarte_proby_wysylki(conn, "2026-08", "test") == ("JPK_V7M", "JPK_V7K")

    uslugi_jpk.zamknij_probe(
        conn, "2026-08", "test", numer_referencyjny="", kontekst=kontekst, rodzaj="JPK_V7K"
    )
    assert uslugi_jpk.otwarte_proby_wysylki(conn, "2026-08", "test") == ("JPK_V7M",)
    assert conn.execute("SELECT wynik FROM proba_wysylki_jpk_v7k").fetchone()[0] == "odrzucone"


def test_rownolegle_zamkniecia_daja_jeden_wiersz_rejestru(tmp_path, conn, kontekst, monkeypatch):
    """Dwa zamknięcia tej samej próby z numerem nie dają dwóch wierszy rejestru złożeń. Drugie czyta próbę
    sprzed zamknięcia pierwszego (stan z drugiego procesu), więc jego UPDATE z warunkiem `zakonczono_ts IS NULL`
    nie trafia i odmawia, zanim doda wiersz. Bez warunku drugi wiersz powstałby za ten sam plik."""
    _wstaw_deklaracje(conn, tmp_path, "2026-08")
    conn.execute(
        "INSERT INTO proba_wysylki_jpk (okres, srodowisko, tryb_autoryzacji, skrot_pliku, p_51_do_zaplaty, "
        "sufiks_korekty, numer_referencyjny) VALUES ('2026-08', 'prod', 'dane_autoryzujace', 'skrot', '0', '', 'NR-1')"
    )
    conn.commit()
    odczyt_przed_zamknieciem = uslugi_jpk.nierozstrzygnieta_proba(conn, "2026-08", "prod")

    uslugi_jpk.zamknij_probe(conn, "2026-08", "prod", numer_referencyjny="NR-1", kontekst=kontekst)

    def odczyt_stary(conn_, okres, srodowisko, *, tabela="proba_wysylki_jpk"):
        return odczyt_przed_zamknieciem if tabela == "proba_wysylki_jpk" else None

    monkeypatch.setattr(uslugi_jpk, "nierozstrzygnieta_proba", odczyt_stary)
    with pytest.raises(VatJpkError) as blad:
        uslugi_jpk.zamknij_probe(conn, "2026-08", "prod", numer_referencyjny="NR-1", kontekst=kontekst)

    assert blad.value.kod == "jpk.proba_juz_zamknieta"
    assert conn.execute("SELECT COUNT(*) FROM jpk_v7m_wysylka").fetchone()[0] == 1


def test_zamkniecie_z_numerem_bierze_moment_wysylki_i_p51_z_proby(tmp_path, conn, kontekst):
    """Próba wysłana 20.08 o 08:00 zamknięta numerem później: wiersz rejestru niesie moment wysyłki (start
    próby), skrót i P_51 z pliku, który poszedł do urzędu, a nie z bieżącej deklaracji. Ręcznie: wysłane P_51 to 230,00 zł,
    a bieżąca deklaracja po późniejszej sprzedaży ma 253,00 zł. Wiersz ma więc 230,00 zł."""
    _wstaw_deklaracje(conn, tmp_path, "2026-08")
    conn.execute("UPDATE jpk_v7m_deklaracja SET p_51_do_zaplaty = '253.00' WHERE okres = '2026-08'")
    conn.execute(
        "INSERT INTO proba_wysylki_jpk (okres, srodowisko, tryb_autoryzacji, skrot_pliku, p_51_do_zaplaty, "
        "sufiks_korekty, rozpoczeto_ts) VALUES ('2026-08', 'prod', 'dane_autoryzujace', 'skrot', '230.00', '', "
        "'2026-08-20T08:00:00.000Z')"
    )
    conn.commit()

    uslugi_jpk.zamknij_probe(conn, "2026-08", "prod", numer_referencyjny="NR-1", kontekst=kontekst)

    wiersz = conn.execute("SELECT wyslano_ts, skrot_pliku, p_51_do_zaplaty FROM jpk_v7m_wysylka").fetchone()
    assert tuple(wiersz) == ("2026-08-20T08:00:00.000Z", "skrot", "230.00")


def test_dopytanie_po_zmianie_kwoty_zostawia_kwote_i_upo_wyslanego_pliku(tmp_path, conn, kontekst, monkeypatch):
    """Między przerwaną wysyłką a dopytaniem deklaracja została wygenerowana od nowa z większą kwotą.
    Sprzedaż 1000,00 zł netto i 230,00 zł VAT daje P_51 = 230,00 (bez zakupów, P_48 = 0). Po dopisaniu sprzedaży
    100,00 zł netto i 23,00 zł VAT bieżące P_51 to 253,00. Dopytanie zapisuje 230,00 z wysłanego pliku i nazwę UPO
    wysłanego pliku, a nie 253,00 z bieżącego wiersza."""
    _przygotuj_kpir(conn)
    _ksieguj_i_zasil_sprzedaz(
        conn, "FV/2026/1", date(2026, 8, 5), "1000.00", "230.00", "1122003017-20260805-A1B2C3-D4E5F6-A7"
    )
    _wstaw_deklaracje(conn, tmp_path, "2026-08")
    _wyslij_przerwana("v7m", _cfg(tmp_path), conn, kontekst, monkeypatch)

    _ksieguj_i_zasil_sprzedaz(
        conn, "FV/2026/2", date(2026, 8, 20), "100.00", "23.00", "1122003017-20260820-B1C2D3-E4F5A6-B7"
    )
    cfg = _cfg(tmp_path)
    uslugi_jpk.generuj_v7m(cfg, conn, "2026-08", kontekst=kontekst)
    biezace = conn.execute("SELECT p_51_do_zaplaty FROM jpk_v7m_deklaracja").fetchone()[0]
    assert Decimal(biezace) == Decimal("253.00")

    with httpx.Client(transport=httpx.MockTransport(_mock_handler_sukces)) as client:
        wynik = uslugi_jpk.dopytaj_status_wysylki(
            cfg, conn, "2026-08", kontekst=kontekst, srodowisko="test", client=client
        )

    assert wynik.sciezka_upo.name == "JPK_V7M_2026-08-TEST-UPO.xml"
    wysylka_p51 = conn.execute("SELECT p_51_do_zaplaty FROM jpk_v7m_wysylka").fetchone()[0]
    assert Decimal(wysylka_p51) == Decimal("230.00")


def test_dopytanie_kilka_dni_po_wysylce_daje_date_wysylki(tmp_path, conn, kontekst, monkeypatch):
    """Wiersz rejestru złożeń dostaje moment wysyłki (rozpoczęcie próby), a nie chwilę dopytania.
    Od tej daty liczy się termin złożenia i korekty. Dopytanie kilka dni po wysyłce zapisuje datę wysyłki."""
    cfg = _przygotuj_droge("v7m", tmp_path, conn, kontekst)
    _wyslij_przerwana("v7m", cfg, conn, kontekst, monkeypatch)
    conn.execute("UPDATE proba_wysylki_jpk SET rozpoczeto_ts = '2026-08-20T08:00:00.000Z'")
    conn.commit()

    with httpx.Client(transport=httpx.MockTransport(_mock_handler_sukces)) as client:
        uslugi_jpk.dopytaj_status_wysylki(cfg, conn, "2026-08", kontekst=kontekst, srodowisko="test", client=client)

    assert conn.execute("SELECT wyslano_ts FROM jpk_v7m_wysylka").fetchone()[0] == "2026-08-20T08:00:00.000Z"


def test_dopytanie_odrzucenia_zapisuje_dziennik_z_kontekstem_polecenia(tmp_path, conn, kontekst, monkeypatch):
    """Odrzucenie przy dopytaniu zapisuje się w dzienniku w tym samym bloku operacji co wynik, więc
    wpis niesie `command_id` i `source` polecenia. Bez bloku wpis miał puste pola."""
    cfg = _przygotuj_droge("v7m", tmp_path, conn, kontekst)
    _wyslij_przerwana("v7m", cfg, conn, kontekst, monkeypatch)

    with httpx.Client(transport=httpx.MockTransport(_magazyn_odrzuca_przy_statusie)) as client:
        with pytest.raises(VatJpkError):
            uslugi_jpk.dopytaj_status_wysylki(cfg, conn, "2026-08", kontekst=kontekst, srodowisko="test", client=client)

    command_id, source = conn.execute(
        "SELECT command_id, source FROM dziennik_zdarzen WHERE operacja = 'wysylka_jpk_v7m.odrzucona'"
    ).fetchone()
    assert command_id == kontekst.command_id
    assert source == "test"


def test_dopytanie_proby_bez_zapisanego_sufiksu_odmawia_bez_zgadywania(tmp_path, conn, kontekst):
    """Próba sprzed migracji 0331 nie ma zapisanego sufiksu pliku, więc nazwa UPO nie jest znana. Dopytanie
    odmawia przed siecią i nie zgaduje nazwy z bieżącej deklaracji. Wiersz próby zostaje otwarty."""
    _wstaw_deklaracje(conn, tmp_path, "2026-08")
    conn.execute(
        "INSERT INTO proba_wysylki_jpk (okres, srodowisko, tryb_autoryzacji, numer_referencyjny) "
        "VALUES ('2026-08', 'test', 'dane_autoryzujace', 'REF-STARA')"
    )
    conn.commit()

    with httpx.Client(transport=httpx.MockTransport(_mock_handler_nie_wolno)) as client:
        with pytest.raises(VatJpkError) as blad:
            uslugi_jpk.dopytaj_status_wysylki(
                _cfg(tmp_path), conn, "2026-08", kontekst=kontekst, srodowisko="test", client=client
            )

    assert blad.value.kod == "jpk.proba_bez_danych_pliku"
    assert conn.execute("SELECT zakonczono_ts FROM proba_wysylki_jpk").fetchone()[0] is None


def _bramka_z_recznym_zamknieciem(conn, kontekst, numer_recznie: str, *, upo: bytes | None = None, odrzuca=False):
    """Bramka, która przed pierwszą odpowiedzią na Status zamyka próbę ręcznie tym samym połączeniem
    (`zamknij_probe`). Odpowiedź bramki przychodzi więc już po zamknięciu próby. `odrzuca=True` to decyzja
    odmowna (kod 401), `upo` to przyjęcie z UPO."""
    zamknieto: list[int] = []
    przyjecie = _upo_z_bramki(upo)

    def obsluz(request: httpx.Request) -> httpx.Response:
        if not request.url.path.startswith("/api/Storage/Status/"):
            return _mock_handler_sukces(request)
        if not zamknieto:
            zamknieto.append(
                uslugi_jpk.zamknij_probe(
                    conn, "2026-08", "prod", numer_referencyjny=numer_recznie, kontekst=kontekst
                )
            )
        if odrzuca:
            return httpx.Response(
                400, json={"Code": 401, "Description": "Weryfikacja negatywna", "Details": "brak podpisu"}
            )
        return przyjecie(request)

    return obsluz


@pytest.mark.parametrize(
    ("numer_recznie", "wynik_proby"),
    [("NR-RECZNY", "wyslane"), ("", "przetworzone")],
    ids=["zamknieta_z_numerem", "zamknieta_bez_numeru"],
)
def test_przyjecie_bramki_po_recznym_zamknieciu_probe_nie_przepada(
    tmp_path, conn, kontekst, numer_recznie, wynik_proby
):
    """Operator zamknął próbę ręcznie w trakcie wysyłki: z numerem (przyjęta) albo bez (odrzucona). Przyjęcie bramki,
    które przychodzi potem, nie przepada: wysyłka zwraca przyjęcie, UPO zostaje zapisane, a rejestr ma dokładnie jeden
    wiersz za ten plik. Bez poprawki `_zapisz_wynik_wysylki` rzucał `jpk.proba_juz_zamknieta` i nie zapisywał ani wiersza,
    ani UPO. Przy zamknięciu z numerem wiersz z ręcznego zamknięcia zostaje uzupełniony, a przy zamknięciu bez numeru
    wiersza brakuje, więc przyjęcie go zakłada."""
    cfg = _przygotuj_droge("v7m", tmp_path, conn, kontekst)
    upo = b"<UPO>PO-RECZNYM-ZAMKNIECIU</UPO>"
    bramka = _bramka_z_recznym_zamknieciem(conn, kontekst, numer_recznie, upo=upo)
    with httpx.Client(transport=httpx.MockTransport(bramka)) as client:
        wynik = _wyslij_na_prod("v7m", cfg, conn, kontekst, client)

    assert wynik.status == "przetworzone"
    assert wynik.sciezka_upo is not None
    assert wynik.sciezka_upo.read_bytes() == upo
    rejestr = conn.execute("SELECT status, sciezka_upo FROM jpk_v7m_wysylka").fetchall()
    assert len(rejestr) == 1
    assert rejestr[0][0] == "przetworzone"
    assert rejestr[0][1] == str(wynik.sciezka_upo)
    assert conn.execute("SELECT wynik FROM proba_wysylki_jpk").fetchone()[0] == wynik_proby


def test_odrzucenie_bramki_nie_nadpisuje_recznego_zamkniecia_z_numerem(tmp_path, conn, kontekst):
    """Operator zamknął próbę z numerem (`wyslane`), a bramka potem odmawia decyzją. Odrzucenie nie nadpisuje ręcznego
    zamknięcia: próba zostaje `wyslane`, rejestr ma jeden wiersz z zamknięcia, a UPO nie powstaje. Test przechodzi
    też przed poprawką, bo to zachowanie jest zamierzone i poprawka go nie zmienia."""
    cfg = _przygotuj_droge("v7m", tmp_path, conn, kontekst)
    bramka = _bramka_z_recznym_zamknieciem(conn, kontekst, "NR-RECZNY", odrzuca=True)
    with httpx.Client(transport=httpx.MockTransport(bramka)) as client:
        with pytest.raises(VatJpkError) as blad:
            _wyslij_na_prod("v7m", cfg, conn, kontekst, client)

    assert blad.value.kod == "jpk.bramka.odrzucenie"
    assert conn.execute("SELECT wynik FROM proba_wysylki_jpk").fetchone()[0] == "wyslane"
    assert [w[0] for w in conn.execute("SELECT status FROM jpk_v7m_wysylka").fetchall()] == ["przetworzone"]
    assert not (cfg.sciezka("biezace") / "2026" / "jpk" / "JPK_V7M_2026-08-UPO.xml").exists()


@pytest.mark.parametrize("rodzaj", ["v7m", "v7k"])
def test_wysylka_zapisuje_w_probie_dane_wysylanego_pliku(tmp_path, conn, kontekst, rodzaj):
    """Skrót, P_51, sufiks i ścieżka wysyłanego pliku idą do wiersza próby przy INSERT, przed żądaniem
    do bramki. Skrót, P_51 i sufiks czytają zamknięcie numerem i dopytanie, ścieżka zostaje jako ślad pliku."""
    okres, tabela_proby, _, _ = _DROGI_DOPYTANIA[rodzaj]
    cfg = _przygotuj_droge(rodzaj, tmp_path, conn, kontekst)
    deklaracja = "jpk_v7m_deklaracja" if rodzaj == "v7m" else "jpk_v7k_deklaracja"
    plik, p51 = conn.execute(
        f"SELECT sciezka_xml, p_51_do_zaplaty FROM {deklaracja} WHERE okres = ?", (okres,)
    ).fetchone()
    skrot = hashlib.sha256(Path(plik).read_bytes()).hexdigest()

    with httpx.Client(transport=httpx.MockTransport(_upo_z_bramki(b"<UPO>ZLOZENIE</UPO>"))) as client:
        _wyslij_na_prod(rodzaj, cfg, conn, kontekst, client)

    wiersz = conn.execute(
        "SELECT skrot_pliku, p_51_do_zaplaty, sufiks_korekty, sciezka_xml_wysylki, p51_wysylki "
        f"FROM {tabela_proby}"
    ).fetchone()
    assert tuple(wiersz) == (skrot, p51, "", plik, p51)


def test_dopytanie_bierze_upo_i_p51_z_pliku_wyslanego_nie_z_biezacej_deklaracji(tmp_path, conn, kontekst):
    """Korekta 1 poszła na bramkę bez wyniku, a deklaracja została wygenerowana ponownie jako `_korekta2`
    z P_51 = 1500,00 zł. Wysłany plik miał P_51 = 1200,00 zł. Dopytanie nazywa UPO po korekcie 1 (plik wysłany,
    nie bieżący) i zapisuje w rejestrze P_51 wysłanego pliku, więc wysyłka korekty 2 nie trafia w `upo_istnieje`."""
    cfg = _cfg(tmp_path)
    wyslany = tmp_path / "JPK_V7M_2026-08_korekta.xml"
    wyslany.write_bytes(b"<JPK>KOREKTA1</JPK>")
    biezacy = tmp_path / "JPK_V7M_2026-08_korekta2.xml"
    biezacy.write_bytes(b"<JPK>KOREKTA2</JPK>")
    conn.execute(
        "INSERT INTO jpk_v7m_deklaracja (okres, sciezka_xml, p_37_suma_podstaw, p_38_podatek_nalezny, "
        "p_48_podatek_naliczony, p_51_do_zaplaty, p_53_nadwyzka_naliczonego, p_62_do_przeniesienia) "
        "VALUES ('2026-08', ?, '0', '0', '0', '1500.00', '0', '0')",
        (str(biezacy),),
    )
    conn.execute(
        "INSERT INTO proba_wysylki_jpk (okres, srodowisko, tryb_autoryzacji, numer_referencyjny, "
        "p_51_do_zaplaty, sufiks_korekty, sciezka_xml_wysylki, p51_wysylki) "
        "VALUES ('2026-08', 'test', 'dane_autoryzujace', 'REF-KOR1', '1200.00', '_korekta', ?, '1200.00')",
        (str(wyslany),),
    )
    conn.commit()
    klient = _klient_statusu(httpx.Response(200, json={"Code": 200, "Description": "", "Details": "", "Upo": _UPO_DOPYTANIE}))

    wynik = uslugi_jpk.dopytaj_status_wysylki(cfg, conn, "2026-08", kontekst=kontekst, srodowisko="test", client=klient)

    assert wynik.sciezka_upo is not None
    assert wynik.sciezka_upo.name == "JPK_V7M_2026-08_korekta-TEST-UPO.xml"
    assert tuple(conn.execute("SELECT sciezka_upo, p_51_do_zaplaty FROM jpk_v7m_wysylka").fetchone()) == (
        str(wynik.sciezka_upo),
        "1200.00",
    )


@pytest.mark.parametrize(
    "blad",
    [httpx.ReadTimeout("brak odpowiedzi bramki"), TimeoutError("bramka nie zwróciła statusu")],
)
def test_v7k_wynik_nieznany_zostawia_probe_otwarta_z_komunikatem(tmp_path, conn, kontekst, monkeypatch, blad):
    """C157#7: zerwane połączenie albo brak statusu po wysyłce nie wychodzi jako ślad stosu. Wynik jest
    nieznany, więc próba zostaje otwarta (bez wiersza 'odrzucone') i błąd dostaje kod `jpk.wynik_nieznany`
    z instrukcją: sprawdzić w urzędzie i nie wysyłać ponownie. Kwota nie dotyczy."""
    cfg = _cfg(tmp_path)
    _profil_v7k(conn, czestotliwosc="kwartalna")
    uslugi_jpk.generuj_v7k(cfg, conn, "2026-10", kontekst=kontekst)

    def _atrapa_bramki(*args, **kwargs):
        raise blad

    monkeypatch.setattr(jpk_bramka, "wyslij", _atrapa_bramki)
    with pytest.raises(VatJpkError) as info:
        uslugi_jpk.wyslij_v7k_i_zapisz(cfg, conn, "2026-10", srodowisko="test", kontekst=kontekst)

    assert info.value.kod == "jpk.wynik_nieznany"
    assert info.value.__cause__ is blad
    assert "NIE wysyłaj" in str(info.value)
    #: Komenda z komunikatu musi przejść przez CLI: `--okres` i `--srodowisko` są wymagane przez parser.
    assert "jpk zamknij-probe --okres 2026-10 --srodowisko test --przyjeta NUMER" in str(info.value)
    assert "jpk zamknij-probe --okres 2026-10 --srodowisko test --potwierdzam-odrzucenie" in str(info.value)
    assert conn.execute("SELECT zakonczono_ts FROM proba_wysylki_jpk_v7k").fetchone()[0] is None
    assert conn.execute("SELECT COUNT(*) FROM jpk_v7k_wysylka WHERE status = 'odrzucone'").fetchone()[0] == 0


def test_jpk_odmawia_gdy_wiersz_oss_czeka_na_przeliczenie(tmp_path, conn, kontekst):
    """Stary wiersz OSS sprzed migracji 0343 w otwartym okresie: K_11 = 1000,00 zł i flaga OSS 0, choć sprzedaż 10.10.2026
    idzie w procedurze (rejestracja OSS od 1.01.2026). Okres nie jest złożony, więc `oss przelicz-wiersze` go zasili.
    Budowa JPK za październik odmawia, zanim plik powstanie, a po przeliczeniu K_11 jest zerem (1000,00 zł nie wraca)."""
    cfg = _cfg(tmp_path)
    uslugi_oss.zarejestruj(conn, kontekst=kontekst, data_rejestracji=date(2026, 1, 1))
    faktura_id = _sprzedaz(conn, 1, data="2026-10-10", netto="1000.00", kod="DE", stawka_panstwa="19", zrodlo="DE: 19 %")
    conn.execute("UPDATE faktura_sprzedazy SET gtu = '', tp = 0 WHERE id = ?", (faktura_id,))
    rv.zasilanie_sprzedaz(conn, faktura_id)
    conn.execute(
        "UPDATE rejestr_vat_sprzedaz SET oss_procedura = 0, k_11 = '1000.00' WHERE faktura_sprzedazy_id = ?",
        (faktura_id,),
    )
    conn.commit()
    # Brak deklaracji za wrzesień w programie: P_39 za październik to wpis z deklaracji złożonej poza programem.
    uslugi_jpk.ustaw_nadwyzke_otwarcia(cfg, conn, "2026-10", "0", kontekst=kontekst)

    with pytest.raises(VatJpkError) as blad:
        uslugi_jpk.generuj_v7m(cfg, conn, "2026-10", kontekst=kontekst)
    assert blad.value.kod == "jpk.wiersze_oss_do_przeliczenia"
    assert "FV/2026/1" in str(blad.value)
    assert "oss przelicz-wiersze" in str(blad.value)
    assert conn.execute("SELECT COUNT(*) FROM jpk_v7m_deklaracja").fetchone()[0] == 0

    przeliczone, pominiete = uslugi_oss.przelicz_wiersze(conn, kontekst=kontekst)
    assert [zmiana.numer for zmiana in przeliczone] == ["FV/2026/1"]
    assert pominiete == ()
    assert jpk_dane.zbierz(conn, "2026-10", cfg=cfg).k_11 == Decimal("0")
    uslugi_jpk.generuj_v7m(cfg, conn, "2026-10", kontekst=kontekst)
    assert conn.execute("SELECT COUNT(*) FROM jpk_v7m_deklaracja").fetchone()[0] == 1


def test_wiersz_vat_miesiaca_po_przekroczeniu_progu_zal15_nie_pisze_bez_wplaty(tmp_path, conn):
    """Art. 99 ust. 3c pkt 1 ustawy o VAT: 60 000,00 zł netto towarów z zał. 15 w styczniu 2027 zamyka kwartalną metodę
    od I kwartału 2027, więc za styczeń VAT płaci się miesięcznie. Wiersz VAT nie może pisać „Bez wpłaty VAT w tym miesiącu”
    (tak pisał, bo próg sprawdzała tylko bramka JPK_V7K). Zdanie podaje próg, miesiąc przekroczenia i kwartał zmiany."""
    cfg = _cfg(tmp_path)
    _profil_v7k(conn, czestotliwosc="kwartalna")
    _faktura_zal15(conn, numer="FV/2027/1", data="2027-01-10", netto="60000.00", towar=1)

    zastrzezenie = uslugi_rozliczenie._kwoty_vat_wg_metody(conn, cfg, "2027-01")[3]

    assert "Bez wpłaty VAT" not in zastrzezenie
    assert "Próg 50 000 zł" in zastrzezenie
    assert "Od 1. kwartału 2027 r. rozliczenie jest miesięczne" in zastrzezenie


def test_prog_zal15_od_poczatku_serii_kwartalnej_a_nie_od_starego_przekroczenia(tmp_path, conn):
    """Miesięczny profil w 2026, przekroczenie 60 000,00 zł netto towarów w kwietniu 2026 (II kwartał). Kwartalna seria
    zaczyna się 1 stycznia 2027, więc rozliczenia miesięczne wrócą od jej pierwszego kwartału, a nie od 2. kwartału 2026.
    Komunikat odmowy za styczeń 2027 podaje ten sam początek, który zobaczy wiersz VAT."""
    from eliczydlo.podatki import profil as podatki_profil

    cfg = _cfg(tmp_path)
    podatki_profil.zaplanuj_zmiane(
        conn, obowiazuje_od=date(2026, 1, 1), forma_opodatkowania="liniowy", status_vat="czynny",
        czestotliwosc_jpk="miesieczna", metoda_kasowa=False, kod_urzedu_skarbowego="0202",
        nazwa_urzedu="Urząd Skarbowy w Bolesławcu", adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )
    podatki_profil.zaplanuj_zmiane(
        conn, obowiazuje_od=date(2027, 1, 1), forma_opodatkowania="liniowy", status_vat="czynny",
        czestotliwosc_jpk="kwartalna", metoda_kasowa=False, kod_urzedu_skarbowego="0202",
        nazwa_urzedu="Urząd Skarbowy w Bolesławcu", adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )
    _faktura_zal15(conn, numer="FV/2026/4", data="2026-04-10", netto="60000.00", towar=1)

    with pytest.raises(VatJpkError) as info:
        uslugi_jpk._wymagaj_metody_kwartalnej(conn, cfg, "2027-01")
    assert info.value.kod == "jpk.v7k_zal15_towary"
    assert "od 1. kwartału 2027 r." in str(info.value)
    assert "od 2. kwartału 2026 r." not in str(info.value)


def test_zdanie_o_wykluczeniach_mowi_o_paliwach_z_poz_92():
    """Art. 99 ust. 3b: dostawy z poz. 92 załącznika nr 15 na stacjach paliw nie są dostawami z załącznika. Program ich
    z progu nie wyłącza, więc zdanie na ekranie ma to powiedzieć. Bez tego stacja LPG oznaczy tankowania i dostanie odmowę
    bez wyjaśnienia. Test sprawdza treść zdania, nie zachowanie progu."""
    from eliczydlo.jpk import v7k as jpk_v7k

    assert "poz. 92" in jpk_v7k.WYKLUCZENIA_KWARTALNE
    assert "ust. 3b" in jpk_v7k.WYKLUCZENIA_KWARTALNE


def _nieprzeliczony_wiersz_oss(conn: sqlite3.Connection, kontekst, *, data: str, nr: int) -> int:
    """Sprzedaż DE 19 % w procedurze OSS zasilona przed migracją 0343: flaga OSS 0 i cała kwota w K_11. Wiersz
    czeka na `oss przelicz-wiersze`, więc jego okres nie może wyjść w JPK bez przeliczenia."""
    uslugi_oss.zarejestruj(conn, kontekst=kontekst, data_rejestracji=date(2026, 1, 1))
    faktura_id = _sprzedaz(conn, nr, data=data, netto="1000.00", kod="DE", stawka_panstwa="19", zrodlo="DE: 19 %")
    # `_sprzedaz` z test_oss nadaje numer KSeF `KSEF-RRRR-N`, który nie pasuje do wzorca XSD; plik niesie go w wierszu.
    conn.execute(
        "UPDATE faktura_sprzedazy SET nr_ksef = ? WHERE id = ?",
        (f"1122003017-{data.replace('-', '')}-A1B2C3-D4E5F6-A7", faktura_id),
    )
    conn.execute("UPDATE faktura_sprzedazy SET gtu = '', tp = 0 WHERE id = ?", (faktura_id,))
    rv.zasilanie_sprzedaz(conn, faktura_id)
    conn.execute(
        "UPDATE rejestr_vat_sprzedaz SET oss_procedura = 0, k_11 = '1000.00' WHERE faktura_sprzedazy_id = ?",
        (faktura_id,),
    )
    conn.commit()
    return faktura_id


def test_wysylka_v7m_odmawia_przy_nieprzeliczonym_wierszu_oss_bez_proby(tmp_path, conn, kontekst):
    """Plik JPK_V7M z K_11 = 1000,00 zł wygenerowany przed przeliczeniem wiersza OSS. Odbudowa XML z tych samych
    wierszy da te same bajty, więc sama kontrola zgodności go przepuści. Wysyłka odmawia przed wierszem próby
    i przed bramką.
    Ręcznie: 1000,00 zł netto w K_11 za październik 2026, wiersz do przeliczenia."""
    cfg = _cfg(tmp_path)
    _przygotuj_kpir(conn)
    faktura_id = _nieprzeliczony_wiersz_oss(conn, kontekst, data="2026-10-10", nr=1)
    _ksieguj_sprzedaz(conn, faktura_id, data=date(2026, 10, 10), netto="1000.00")
    _wstaw_deklaracje(conn, tmp_path, "2026-10")

    with httpx.Client(transport=httpx.MockTransport(_mock_handler_nie_wolno)) as client:
        with pytest.raises(VatJpkError) as blad:
            uslugi_jpk.wyslij_v7m_i_zapisz(
                cfg, conn, "2026-10", srodowisko="test", client=client, kontekst=kontekst
            )

    assert blad.value.kod == "jpk.wiersze_oss_do_przeliczenia"
    assert _proby(conn) == []
    assert conn.execute("SELECT COUNT(*) FROM jpk_v7m_wysylka").fetchone()[0] == 0


def test_wysylka_v7k_odmawia_przy_nieprzeliczonym_wierszu_oss_z_pierwszego_miesiaca_kwartalu(
    tmp_path, conn, kontekst
):
    """JPK_V7K za grudzień niesie cały kwartał, więc wiersz OSS z października (K_11 1000,00 zł, flaga 0) zatrzymuje
    także jego wysyłkę. Plik wygenerowany przed przeliczeniem odbudowałby te same bajty, więc odmowa stoi przed
    wierszem próby i przed bramką."""
    cfg = _cfg(tmp_path)
    _profil_v7k(conn, czestotliwosc="kwartalna")
    _przygotuj_kpir(conn)
    faktura_id = _nieprzeliczony_wiersz_oss(conn, kontekst, data="2026-10-10", nr=1)
    _ksieguj_sprzedaz(conn, faktura_id, data=date(2026, 10, 10), netto="1000.00")
    uslugi_jpk.ustaw_nadwyzke_otwarcia(cfg, conn, "2026-12", "0", kontekst=kontekst)
    jpk_v7k.generuj(conn, cfg, "2026-12")

    with httpx.Client(transport=httpx.MockTransport(_mock_handler_nie_wolno)) as client:
        with pytest.raises(VatJpkError) as blad:
            uslugi_jpk.wyslij_v7k_i_zapisz(
                cfg, conn, "2026-12", srodowisko="test", client=client, kontekst=kontekst
            )

    assert blad.value.kod == "jpk.wiersze_oss_do_przeliczenia"
    assert conn.execute("SELECT COUNT(*) FROM proba_wysylki_jpk_v7k").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM jpk_v7k_wysylka").fetchone()[0] == 0


def test_v7k_za_pierwszy_miesiac_kwartalu_nie_odmawia_przez_wiersz_oss_z_pozniejszego_miesiaca(
    tmp_path, conn, kontekst
):
    """JPK_V7K za październik niesie tylko ewidencję października, więc nieprzeliczony wiersz OSS z grudnia
    (K_11 1000,00 zł) go nie blokuje. Plik za grudzień niesie cały kwartał i nadal odmawia."""
    cfg = _cfg(tmp_path)
    _profil_v7k(conn, czestotliwosc="kwartalna")
    _nieprzeliczony_wiersz_oss(conn, kontekst, data="2026-12-10", nr=1)

    uslugi_jpk.generuj_v7k(cfg, conn, "2026-10", kontekst=kontekst)
    assert conn.execute("SELECT COUNT(*) FROM jpk_v7k_deklaracja WHERE okres = ?", ("2026-10",)).fetchone()[0] == 1

    with pytest.raises(VatJpkError) as blad:
        uslugi_jpk.generuj_v7k(cfg, conn, "2026-12", kontekst=kontekst)
    assert blad.value.kod == "jpk.wiersze_oss_do_przeliczenia"
    assert conn.execute("SELECT COUNT(*) FROM jpk_v7k_deklaracja WHERE okres = ?", ("2026-12",)).fetchone()[0] == 0


# --- podgląd przed zapisem (B01) ---

_WYTWORZENIE_PODGLADU = datetime(2026, 9, 5, 10, 0, 0)


def _sprzedaz_w_rejestrze(conn: sqlite3.Connection, numer: str, data: str, netto: str, vat: str) -> None:
    faktura_id = _dodaj_fakture_sprzedazy(conn, numer=numer, data=data, pozycje=(("23", netto, vat),))
    rv.zasilanie_sprzedaz(conn, faktura_id)


def test_podglad_v7m_nic_nie_zapisuje(tmp_path, conn, kontekst):
    """Podgląd JPK_V7M pokazuje kwoty z rejestru i nie zapisuje nic: ani wiersza deklaracji, ani pliku, ani zmiany w bazie.
    Ręcznie: sprzedaż 1000,00 zł netto i 230,00 zł VAT, bez zakupów, nadwyżka 0: P_38 = 230, P_48 = 0, P_51 = 230, P_53 = 0."""
    cfg = _cfg(tmp_path)
    _sprzedaz_w_rejestrze(conn, "FV/2026/1", "2026-08-05", "1000.00", "230.00")
    uslugi_jpk.ustaw_nadwyzke_otwarcia(cfg, conn, "2026-08", "0", kontekst=kontekst)
    przed = list(conn.iterdump())

    podglad = uslugi_jpk.przygotuj_v7m(cfg, conn, "2026-08", data_wytworzenia=_WYTWORZENIE_PODGLADU)

    assert (podglad.p_38, podglad.p_48, podglad.p_51, podglad.p_53) == (
        Decimal("230"),
        Decimal("0"),
        Decimal("230"),
        Decimal("0"),
    )
    assert conn.execute("SELECT COUNT(*) FROM jpk_v7m_deklaracja").fetchone()[0] == 0
    assert list(conn.iterdump()) == przed
    assert list(tmp_path.rglob("*.xml")) == []


def test_zapis_z_podgladu_daje_te_same_bajty(tmp_path, conn, kontekst):
    """Zapis z podglądu (ta sama data wytworzenia i skrót) zapisuje plik o tym samym SHA-256, co pokazany podgląd."""
    cfg = _cfg(tmp_path)
    _sprzedaz_w_rejestrze(conn, "FV/2026/1", "2026-08-05", "1000.00", "230.00")
    uslugi_jpk.ustaw_nadwyzke_otwarcia(cfg, conn, "2026-08", "0", kontekst=kontekst)
    podglad = uslugi_jpk.przygotuj_v7m(cfg, conn, "2026-08", data_wytworzenia=_WYTWORZENIE_PODGLADU)

    uslugi_jpk.generuj_v7m(
        cfg,
        conn,
        "2026-08",
        kontekst=kontekst,
        data_wytworzenia=datetime.fromisoformat(podglad.data_wytworzenia),
        oczekiwany_sha256=podglad.sha256,
    )

    sciezka = Path(
        conn.execute("SELECT sciezka_xml FROM jpk_v7m_deklaracja WHERE okres = ?", ("2026-08",)).fetchone()[0]
    )
    assert hashlib.sha256(sciezka.read_bytes()).hexdigest() == podglad.sha256


def test_zapis_odmawia_po_zmianie_danych(tmp_path, conn, kontekst):
    """Po podglądzie dopisana druga sprzedaż (100,00 zł netto, 23,00 zł VAT, P_38 byłoby 253). Zapis ze starym skrótem
    odmawia, nic nie zapisuje i nie tworzy pliku."""
    cfg = _cfg(tmp_path)
    _sprzedaz_w_rejestrze(conn, "FV/2026/1", "2026-08-05", "1000.00", "230.00")
    uslugi_jpk.ustaw_nadwyzke_otwarcia(cfg, conn, "2026-08", "0", kontekst=kontekst)
    podglad = uslugi_jpk.przygotuj_v7m(cfg, conn, "2026-08", data_wytworzenia=_WYTWORZENIE_PODGLADU)
    _sprzedaz_w_rejestrze(conn, "FV/2026/2", "2026-08-06", "100.00", "23.00")

    with pytest.raises(VatJpkError) as blad:
        uslugi_jpk.generuj_v7m(
            cfg,
            conn,
            "2026-08",
            kontekst=kontekst,
            data_wytworzenia=datetime.fromisoformat(podglad.data_wytworzenia),
            oczekiwany_sha256=podglad.sha256,
        )

    assert blad.value.kod == "jpk.podglad_nieaktualny"
    assert conn.execute("SELECT COUNT(*) FROM jpk_v7m_deklaracja").fetchone()[0] == 0
    assert list(tmp_path.rglob("*.xml")) == []


_WYTWORZENIE_V7K = datetime(2027, 1, 10, 10, 0, 0)


def _p_38_z_pliku(sciezka: Path) -> Decimal:
    from lxml import etree

    return Decimal(etree.fromstring(sciezka.read_bytes()).find(".//{*}P_38").text)


def _profil_v7k_z_rejestrem(tmp_path, conn, kontekst):
    """Kwartalnik z jedną sprzedażą w grudniu (za ostatni miesiąc kwartału, więc plik niesie deklarację)."""
    cfg = _cfg(tmp_path)
    _profil_v7k(conn, czestotliwosc="kwartalna")
    _przygotuj_kpir(conn)
    _sprzedaz_w_rejestrze(conn, "FV/2026/1", "2026-12-05", "1000.00", "230.00")
    uslugi_jpk.ustaw_nadwyzke_otwarcia(cfg, conn, "2026-12", "0", kontekst=kontekst)
    return cfg


def test_podglad_v7k_za_miesiac_1_kwartalu_czyta_przeniesiony_plik_poprzedniego(tmp_path, conn, kontekst):
    """Podgląd JPK_V7K za kwiecień (miesiąc 1 kwartału) przy przyjętym pliku za marzec, który po przeniesieniu leży
    w 20_BIEZACE. Ostrzeżenie o złożonym czerwcu liczy P_39 z tego pliku: podgląd nie rzuca wyjątku i nie zgłasza
    braku nadwyżki."""
    # Działalność od 2027, więc nie trzeba ewidencji sprzedaży za 2026 (status VAT ustala poprzedni rok).
    cfg = _cfg(tmp_path, data_rozpoczecia=date(2027, 1, 1))
    _profil_v7k(conn, czestotliwosc="kwartalna")
    katalog = cfg.sciezka("biezace") / "2027" / "jpk"
    katalog.mkdir(parents=True)
    bajty = (
        b'<?xml version="1.0" encoding="UTF-8"?>\n'
        b'<JPK xmlns="http://jpk.mf.gov.pl/wzor/2022/02/17/02171/"><Deklaracja><PozycjeSzczegolowe>'
        b"<P_62>230</P_62></PozycjeSzczegolowe></Deklaracja></JPK>"
    )
    (katalog / "JPK_V7K_2027-03.xml").write_bytes(bajty)
    conn.execute(
        "INSERT INTO jpk_v7k_deklaracja (okres, z_deklaracja, sciezka_xml, p_62_do_przeniesienia) "
        "VALUES ('2027-03', 1, 'x.xml', '230')"
    )
    conn.execute(
        "INSERT INTO proba_wysylki_jpk_v7k (okres, srodowisko, tryb_autoryzacji, rozpoczeto_ts, zakonczono_ts, wynik, "
        "skrot_pliku, sciezka_xml_wysylki) VALUES ('2027-03', 'prod', 'dane_autoryzujace', "
        "'2027-04-10T09:00:00.000Z', '2027-04-10T09:00:00.000Z', 'przetworzone', ?, ?)",
        (hashlib.sha256(bajty).hexdigest(), r"C:\dane\20_BIEZACE\2027\jpk\JPK_V7K_2027-03.xml"),
    )
    conn.execute(
        "INSERT INTO jpk_v7k_deklaracja (okres, z_deklaracja, sciezka_xml, p_37_suma_podstaw, p_38_podatek_nalezny, "
        "p_48_podatek_naliczony, p_51_do_zaplaty, p_53_nadwyzka_naliczonego, p_62_do_przeniesienia) "
        "VALUES ('2027-06', 1, 'y.xml', '0', '0', '0', '0', '0', '0')"
    )
    zlozenia_model.zapisz(
        conn, kanal="inny", rodzaj="JPK_V7K", zlozono="2027-07-25", status="przyjete", zrodlo="recznie", okres="2027-06"
    )

    podglad = uslugi_jpk.przygotuj_v7k(cfg, conn, "2027-04", data_wytworzenia=datetime(2027, 7, 26, 10, 0, 0))

    assert not any("nie da się teraz przeliczyć" in uwaga for uwaga in podglad.uwagi)


def test_podglad_v7k_nic_nie_zapisuje(tmp_path, conn, kontekst):
    """Podgląd JPK_V7K za grudzień pokazuje kwoty deklaracji kwartalnej i nie zapisuje nic: ani wiersza, ani pliku."""
    cfg = _profil_v7k_z_rejestrem(tmp_path, conn, kontekst)
    przed = list(conn.iterdump())

    podglad = uslugi_jpk.przygotuj_v7k(cfg, conn, "2026-12", data_wytworzenia=_WYTWORZENIE_V7K)

    assert podglad.rodzaj == "JPK_V7K"
    assert (podglad.p_38, podglad.p_51) == (Decimal("230"), Decimal("230"))
    assert conn.execute("SELECT COUNT(*) FROM jpk_v7k_deklaracja").fetchone()[0] == 0
    assert list(conn.iterdump()) == przed
    assert list(tmp_path.rglob("*.xml")) == []


def test_zapis_z_podgladu_v7k_daje_te_same_bajty_i_kwoty(tmp_path, conn, kontekst):
    """Zapis JPK_V7K z podglądu (ta sama data wytworzenia i skrót) daje plik o skrócie z podglądu, a kwota P_38 w pliku
    to kwota, którą podgląd pokazał."""
    cfg = _profil_v7k_z_rejestrem(tmp_path, conn, kontekst)
    podglad = uslugi_jpk.przygotuj_v7k(cfg, conn, "2026-12", data_wytworzenia=_WYTWORZENIE_V7K)

    uslugi_jpk.generuj_v7k(
        cfg,
        conn,
        "2026-12",
        kontekst=kontekst,
        data_wytworzenia=datetime.fromisoformat(podglad.data_wytworzenia),
        oczekiwany_sha256=podglad.sha256,
    )

    sciezka = Path(
        conn.execute("SELECT sciezka_xml FROM jpk_v7k_deklaracja WHERE okres = ?", ("2026-12",)).fetchone()[0]
    )
    assert hashlib.sha256(sciezka.read_bytes()).hexdigest() == podglad.sha256
    assert _p_38_z_pliku(sciezka) == podglad.p_38


def test_zapis_v7k_odmawia_po_zmianie_danych(tmp_path, conn, kontekst):
    """Po podglądzie JPK_V7K dopisana sprzedaż w listopadzie zmienia kwartał. Zapis ze starym skrótem odmawia
    przed plikiem i wierszem."""
    cfg = _profil_v7k_z_rejestrem(tmp_path, conn, kontekst)
    podglad = uslugi_jpk.przygotuj_v7k(cfg, conn, "2026-12", data_wytworzenia=_WYTWORZENIE_V7K)
    _sprzedaz_w_rejestrze(conn, "FV/2026/2", "2026-11-06", "100.00", "23.00")

    with pytest.raises(VatJpkError) as blad:
        uslugi_jpk.generuj_v7k(
            cfg,
            conn,
            "2026-12",
            kontekst=kontekst,
            data_wytworzenia=datetime.fromisoformat(podglad.data_wytworzenia),
            oczekiwany_sha256=podglad.sha256,
        )

    assert blad.value.kod == "jpk.podglad_nieaktualny"
    assert conn.execute("SELECT COUNT(*) FROM jpk_v7k_deklaracja").fetchone()[0] == 0
    assert list(tmp_path.rglob("*.xml")) == []


def test_podglad_v7k_pokazuje_ostrzezenia_jak_zapis(tmp_path, conn, kontekst, monkeypatch):
    """Ostrzeżenie kasowe, które składa `generuj_v7k`, pokazuje też podgląd: człowiek widzi je przed zapisem."""
    cfg = _profil_v7k_z_rejestrem(tmp_path, conn, kontekst)
    monkeypatch.setattr(jpk_v7k, "ostrzezenie_kasowe_bez_zaplaty", lambda conn, okres: "UWAGA: test kasowa")

    podglad = uslugi_jpk.przygotuj_v7k(cfg, conn, "2026-12", data_wytworzenia=_WYTWORZENIE_V7K)

    assert "UWAGA: test kasowa" in podglad.uwagi


def test_podglad_v7k_za_pierwszy_miesiac_nie_ma_kwot_deklaracji(tmp_path, conn, kontekst):
    """Plik za październik nie niesie deklaracji kwartalnej, więc podgląd nie pokazuje kwot, nie zapisuje nic
    i nie ma zwrotu do pokazania."""
    cfg = _profil_v7k_z_rejestrem(tmp_path, conn, kontekst)
    przed = list(conn.iterdump())

    podglad = uslugi_jpk.przygotuj_v7k(cfg, conn, "2026-10", data_wytworzenia=_WYTWORZENIE_V7K)

    assert (podglad.p_38, podglad.p_48, podglad.p_51, podglad.p_53) == (None, None, None, None)
    assert podglad.zwrot_termin is None
    assert list(conn.iterdump()) == przed
    assert list(tmp_path.rglob("*.xml")) == []


def test_komunikat_metody_kwartalnej_nazywa_przyciski_z_ekranu(tmp_path, conn, kontekst):
    """Odmowa JPK_V7M dla kwartalnika odsyła do przycisków, które są na ekranie i na stronie (uwaga 12 recenzji B01)."""
    cfg = _cfg(tmp_path)
    _profil_v7m_od(conn, status_vat="czynny", czestotliwosc="kwartalna", od=date(2026, 7, 1))

    with pytest.raises(VatJpkError) as info:
        uslugi_jpk.generuj_v7m(cfg, conn, "2026-08", kontekst=kontekst)

    assert info.value.kod == "jpk.v7m_metoda_kwartalna"
    assert "„Generuj JPK_V7K”" in str(info.value)
    assert "„Podgląd JPK_V7K i zapis”" in str(info.value)
    assert "Wygeneruj" not in str(info.value)


def test_zapis_z_podgladu_bez_daty_odmawia_przed_plikiem(tmp_path, conn, kontekst):
    """Skrót bez daty wytworzenia nie odtworzy bajtów, więc usługa odmawia przed zapisem."""
    cfg = _cfg(tmp_path)
    _sprzedaz_w_rejestrze(conn, "FV/2026/1", "2026-08-05", "1000.00", "230.00")
    uslugi_jpk.ustaw_nadwyzke_otwarcia(cfg, conn, "2026-08", "0", kontekst=kontekst)

    with pytest.raises(VatJpkError) as blad:
        uslugi_jpk.generuj_v7m(cfg, conn, "2026-08", kontekst=kontekst, oczekiwany_sha256="0" * 64)

    assert blad.value.kod == "jpk.podglad_bez_daty"
    assert conn.execute("SELECT COUNT(*) FROM jpk_v7m_deklaracja").fetchone()[0] == 0
    assert list(tmp_path.rglob("*.xml")) == []


def test_zapis_z_podgladu_przyjmuje_skrot_wielkimi_literami(tmp_path, conn, kontekst):
    """Skrót wklejony wielkimi literami to ten sam skrót: zapis go przyjmuje, a nie odmawia jako zmiany danych."""
    cfg = _cfg(tmp_path)
    _sprzedaz_w_rejestrze(conn, "FV/2026/1", "2026-08-05", "1000.00", "230.00")
    uslugi_jpk.ustaw_nadwyzke_otwarcia(cfg, conn, "2026-08", "0", kontekst=kontekst)
    podglad = uslugi_jpk.przygotuj_v7m(cfg, conn, "2026-08", data_wytworzenia=_WYTWORZENIE_PODGLADU)

    uslugi_jpk.generuj_v7m(
        cfg,
        conn,
        "2026-08",
        kontekst=kontekst,
        data_wytworzenia=datetime.fromisoformat(podglad.data_wytworzenia),
        oczekiwany_sha256=podglad.sha256.upper(),
    )

    assert conn.execute("SELECT COUNT(*) FROM jpk_v7m_deklaracja").fetchone()[0] == 1


def test_kwoty_podgladu_v7m_sa_z_pliku_ktory_zapis_zapisze(tmp_path, conn, kontekst):
    """Kwota P_38 pokazana w podglądzie jest kwotą w pliku, który zapis zapisze (ta sama data i ten sam obiekt danych)."""
    cfg = _cfg(tmp_path)
    _sprzedaz_w_rejestrze(conn, "FV/2026/1", "2026-08-05", "1000.00", "230.00")
    uslugi_jpk.ustaw_nadwyzke_otwarcia(cfg, conn, "2026-08", "0", kontekst=kontekst)
    podglad = uslugi_jpk.przygotuj_v7m(cfg, conn, "2026-08", data_wytworzenia=_WYTWORZENIE_PODGLADU)

    wynik = uslugi_jpk.generuj_v7m(
        cfg,
        conn,
        "2026-08",
        kontekst=kontekst,
        data_wytworzenia=datetime.fromisoformat(podglad.data_wytworzenia),
        oczekiwany_sha256=podglad.sha256,
    )

    assert _p_38_z_pliku(wynik.sciezka_xml) == podglad.p_38


def test_zapis_z_podgladu_parsuje_date_i_skrot_w_jednym_miejscu():
    """Adaptery i CLI biorą datę i skrót z podglądu przez jedną funkcję. Zła data to odmowa z kodem, nie ślad stosu."""
    assert uslugi_jpk.zapis_z_podgladu(None, None) == (None, None)
    data, skrot = uslugi_jpk.zapis_z_podgladu("2026-09-05T10:00:00+02:00", " ABCDEF ")
    assert data == datetime(2026, 9, 5, 10, 0, 0, tzinfo=timezone(timedelta(hours=2)))
    assert skrot == "abcdef"
    with pytest.raises(VatJpkError) as zla:
        uslugi_jpk.zapis_z_podgladu("2026-13-45T99:00", "a" * 64)
    assert zla.value.kod == "jpk.data_wytworzenia_zla"
    with pytest.raises(VatJpkError) as bez_skrotu:
        uslugi_jpk.zapis_z_podgladu("2026-09-05T10:00:00", None)
    assert bez_skrotu.value.kod == "jpk.data_bez_podgladu"
    with pytest.raises(VatJpkError) as bez_daty:
        uslugi_jpk.zapis_z_podgladu(None, "a" * 64)
    assert bez_daty.value.kod == "jpk.podglad_bez_daty"
def test_wysylka_odmawia_innego_pliku_bez_proby(tmp_path, conn, kontekst):
    """Plik za 2026-08 jest wygenerowany, ale wysyłka dostaje skrót 64 zer, czyli skrót pliku, którego człowiek nie
    potwierdził. Odmowa stoi przed wierszem próby i przed bramką: nie ma wiersza w `proba_wysylki_jpk` ani żądania.
    Ręcznie: skrót prawdziwego pliku nie jest zerowym skrótem SHA-256, więc porównanie musi odmówić."""
    cfg = _cfg(tmp_path)
    _przygotuj_kpir(conn)
    _wstaw_deklaracje(conn, tmp_path, "2026-08")
    zadania: list[httpx.Request] = []

    def _liczy_zadania(request: httpx.Request) -> httpx.Response:
        zadania.append(request)
        raise AssertionError(f"żądanie nie powinno dojść do bramki: {request.url}")

    with httpx.Client(transport=httpx.MockTransport(_liczy_zadania)) as client:
        with pytest.raises(VatJpkError) as blad:
            uslugi_jpk.wyslij_v7m_i_zapisz(
                cfg, conn, "2026-08", srodowisko="test", client=client, kontekst=kontekst,
                oczekiwany_sha256="0" * 64,
            )

    assert blad.value.kod == "jpk.inny_plik_niz_potwierdzony"
    assert _proby(conn) == []
    assert zadania == []


def test_wysylka_v7k_odmawia_innego_pliku_bez_proby(tmp_path, conn, kontekst):
    """Ta sama odmowa co dla V7M: skrót zer nie jest skrótem wygenerowanego pliku za 2026-10, więc wysyłka
    kwartalna stoi przed wierszem `proba_wysylki_jpk_v7k` i przed bramką. Ręcznie: SHA-256 nie daje zer dla żadnego
    pliku, który program zapisuje."""
    cfg = _przygotuj_droge("v7k", tmp_path, conn, kontekst)
    zadania: list[httpx.Request] = []

    def _liczy_zadania(request: httpx.Request) -> httpx.Response:
        zadania.append(request)
        raise AssertionError(f"żądanie nie powinno dojść do bramki: {request.url}")

    with httpx.Client(transport=httpx.MockTransport(_liczy_zadania)) as client:
        with pytest.raises(VatJpkError) as blad:
            uslugi_jpk.wyslij_v7k_i_zapisz(
                cfg, conn, "2026-10", srodowisko="test", client=client, kontekst=kontekst,
                oczekiwany_sha256="0" * 64,
            )

    assert blad.value.kod == "jpk.inny_plik_niz_potwierdzony"
    assert conn.execute("SELECT COUNT(*) FROM proba_wysylki_jpk_v7k").fetchone()[0] == 0
    assert zadania == []


# --- Brama numeru KSeF według faktur, które naprawdę wchodzą do pliku ---------
#
# Okres rejestru to nie zawsze okres pliku: metoda kasowa wpuszcza fakturę w miesiącu zapłaty, a eksport w okresie
# wykazania. Brama czyta więc wiersze tego samego zbierania, z którego powstaje plik.
# Kasowy podatnik składa JPK_V7K (art. 99 ust. 2), więc scenariusze kasowe idą przez kwartalny plik.


def _sprzedaz_wyslana_bez_numeru(conn, *, numer: str, data: str, netto: str = "1000.00", vat: str = "230.00") -> int:
    """Faktura `wyslana` bez numeru KSeF z wierszem rejestru VAT w okresie `data`. Zasilanie przyjmuje `wyslana`
    tak jak przy wysyłce online w `uslugi/faktury.py`."""
    faktura = _dodaj_fakture_sprzedazy(
        conn, numer=numer, status="wyslana", nr_ksef=None, data=data,
        pozycje=(("23", netto, vat),),
    )
    _ksieguj_sprzedaz(conn, faktura, data=date.fromisoformat(data), netto=netto)
    rv.zasilanie_sprzedaz(conn, faktura)
    conn.execute("UPDATE faktura_sprzedazy SET ksef_session_ref = 'SESJA-JPK-2' WHERE id = ?", (faktura,))
    return faktura


def _metoda_kasowa_sprzedazy(conn, faktura: int, *, zaplata: str, kwota_brutto: str = "1230.00") -> None:
    """Sprzedaż na metodzie kasowej: wiersz rejestru z `kasowa = 1` i zapłata w dniu `zaplata`. Tak zapisuje ją
    `podatki/vat_kasowy.py`, a odczyt `wiersze_okresu` bierze ją do pliku za miesiąc zapłaty."""
    conn.execute("UPDATE rejestr_vat_sprzedaz SET kasowa = 1 WHERE faktura_sprzedazy_id = ?", (faktura,))
    conn.execute(
        "INSERT INTO vat_kasowy_zaplata (faktura_sprzedazy_id, data_zaplaty, kwota_brutto) VALUES (?, ?, ?)",
        (faktura, zaplata, kwota_brutto),
    )


def test_brama_kasowa_przepuszcza_plik_sierpnia_i_odmawia_pliku_pazdziernika(tmp_path, conn, kontekst):
    """Metoda kasowa, plik kwartalny: sprzedaż 05.08.2026 (netto 1000, VAT 230, brutto 1230), zapłata 10.10.2026
    w całości. Wiersz rejestru jest w sierpniu, ale do pliku wchodzi z zapłatą: K_19 = 1000, K_20 = 230 w październiku.
    Plik za sierpień, który nie jest deklaracją, zbiera tylko swój miesiąc i tej faktury nie niesie, więc przechodzi,
    choć numeru nie ma. Deklaracja za październik niesie ją bez numeru, więc odmawia.
    Przed poprawką brama patrzyła na okres rejestru i odmawiała za sierpień, którego plik tej faktury nie zawiera."""
    cfg = _cfg(tmp_path)
    _przygotuj_kpir(conn)
    _profil_v7k(conn, czestotliwosc="kwartalna")
    faktura = _sprzedaz_wyslana_bez_numeru(conn, numer="FV/2026/61", data="2026-08-05")
    _metoda_kasowa_sprzedazy(conn, faktura, zaplata="2026-10-10")
    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-08", Decimal("0"))

    sierpien = uslugi_jpk.generuj_v7k(cfg, conn, "2026-08", kontekst=kontekst)
    assert sierpien is not None

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_jpk.generuj_v7k(cfg, conn, "2026-10", kontekst=kontekst)
    assert blad.value.kod == "jpk.brak_numeru_ksef"
    assert "FV/2026/61" in str(blad.value)


def test_brama_eksportu_z_przesunietym_okresem_odmawia_w_okresie_wykazania(tmp_path, conn, kontekst):
    """Eksport 15.09.2026 (netto 1000, stawka 0 % EX), dowód 20.11.2026 wykazuje go za październik (art. 41 ust. 7).
    Wiersz rejestru jest we wrześniu, a K_22 niesie plik października. Wrześniowy plik nie ma K_22, więc przechodzi.
    Październikowy plik ma K_22 = 1000 bez numeru KSeF, więc odmawia.
    Ręcznie: 1000 zł K_22, bez VAT, bo eksport idzie stawką 0 %."""
    cfg = _cfg(tmp_path)
    _przygotuj_kpir(conn)
    _profil_v7m_od(conn, status_vat="czynny", czestotliwosc="miesieczna", od=date(2026, 1, 1))
    faktura = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/62", status="wyslana", nr_ksef=None, data="2026-09-15",
        pozycje=(("0 EX", "1000.00", "0"),),
    )
    rv.zasilanie_sprzedaz(conn, faktura)
    conn.execute("UPDATE faktura_sprzedazy SET ksef_session_ref = 'SESJA-JPK-3' WHERE id = ?", (faktura,))
    rv_nabycie.zapisz_dowod(
        conn, faktura_sprzedazy_id=faktura, rodzaj="EKS", data_otrzymania=date(2026, 11, 20), dokument="MRN 62/2026",
    )
    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-09", Decimal("0"))
    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-10", Decimal("0"))

    wrzesien = uslugi_jpk.generuj_v7m(cfg, conn, "2026-09", kontekst=kontekst)
    assert wrzesien is not None

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_jpk.generuj_v7m(cfg, conn, "2026-10", kontekst=kontekst)
    assert blad.value.kod == "jpk.brak_numeru_ksef"
    assert "FV/2026/62" in str(blad.value)


def test_brama_v7k_odmawia_za_miesiac_zaplaty_w_trzecim_miesiacu_kwartalu(tmp_path, conn, kontekst):
    """V7K za październik (ewidencja pierwszego miesiąca IV kwartału, nie deklaracja). Sprzedaż kasowa 05.08.2026,
    zapłata 10.10.2026: wchodzi do pliku za październik. Brama dla V7K patrzy na miesiące pliku, więc odmawia,
    a plik nie powstaje. Ścieżkę deklaracji pokrywa `test_brama_v7k_deklaracji_odmawia_przez_kwartal`."""
    cfg = _cfg(tmp_path)
    _przygotuj_kpir(conn)
    _profil_v7k(conn, czestotliwosc="kwartalna")
    faktura = _sprzedaz_wyslana_bez_numeru(conn, numer="FV/2026/63", data="2026-08-05")
    _metoda_kasowa_sprzedazy(conn, faktura, zaplata="2026-10-10")
    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-08", Decimal("0"))
    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-10", Decimal("0"))

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_jpk.generuj_v7k(cfg, conn, "2026-10", kontekst=kontekst)
    assert blad.value.kod == "jpk.brak_numeru_ksef"
    assert "FV/2026/63" in str(blad.value)
    assert conn.execute("SELECT COUNT(*) FROM jpk_v7k_deklaracja").fetchone()[0] == 0


def test_wysylka_v7k_odmawia_przed_wierszem_proby_gdy_plik_niesie_fakture_bez_numeru(tmp_path, conn, kontekst):
    """Droga wysyłki: sprzedaż kasowa z zapłatą w październiku wchodzi do deklaracji za październik. Wysyłka V7K za
    październik odmawia kodem bramy przed wierszem `proba_wysylki_jpk_v7k` i przed żądaniem do bramki."""
    cfg = _cfg(tmp_path)
    _przygotuj_kpir(conn)
    _profil_v7k(conn, czestotliwosc="kwartalna")
    faktura = _sprzedaz_wyslana_bez_numeru(conn, numer="FV/2026/64", data="2026-08-05")
    _metoda_kasowa_sprzedazy(conn, faktura, zaplata="2026-10-10")
    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-08", Decimal("0"))
    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-10", Decimal("0"))
    zadania: list[httpx.Request] = []

    def _liczy_zadania(request: httpx.Request) -> httpx.Response:
        zadania.append(request)
        raise AssertionError(f"żądanie nie powinno dojść do bramki: {request.url}")

    with httpx.Client(transport=httpx.MockTransport(_liczy_zadania)) as client:
        with pytest.raises(NieprawidloweDaneError) as blad:
            uslugi_jpk.wyslij_v7k_i_zapisz(cfg, conn, "2026-10", srodowisko="test", client=client, kontekst=kontekst)

    assert blad.value.kod == "jpk.brak_numeru_ksef"
    assert "FV/2026/64" in str(blad.value)
    assert conn.execute("SELECT COUNT(*) FROM proba_wysylki_jpk_v7k").fetchone()[0] == 0
    assert zadania == []


def test_brama_nie_blokuje_sprzedazy_z_numerem_ksef(tmp_path, conn, kontekst):
    """Kontrola w drugą stronę: faktura przyjęta z numerem KSeF i wierszem rejestru nie blokuje pliku za jej miesiąc."""
    cfg = _cfg(tmp_path)
    _przygotuj_kpir(conn)
    faktura = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/65", status="przyjeta", data="2026-08-05")
    _ksieguj_sprzedaz(conn, faktura, data=date(2026, 8, 5), netto="1000.00")
    rv.zasilanie_sprzedaz(conn, faktura)
    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-08", Decimal("0"))

    assert uslugi_jpk.generuj_v7m(cfg, conn, "2026-08", kontekst=kontekst) is not None


def test_brama_offline_nie_obiecuje_znacznika_bfk_i_podaje_droge_wyjscia(tmp_path, conn, kontekst):
    """Faktura offline wysłana bez numeru KSeF, z wierszem w okresie pliku. Dla offline znacznik to OFF, BFK albo DI
    zależnie od przypadku, więc komunikat bramy nie może obiecywać BFK. Komunikat ma nazwać drogę, gdy samo `ksef pull`
    nie wystarczy: ręczne rozstrzygnięcie próby. Przed poprawką zdanie mówiło „zapisałby ją jako BFK” dla każdej faktury."""
    cfg = _cfg(tmp_path)
    _przygotuj_kpir(conn)
    faktura = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/66", status="wyslana", nr_ksef=None, data="2026-08-05",
        pozycje=(("23", "1000.00", "230.00"),),
    )
    conn.execute("UPDATE faktura_sprzedazy SET tryb_wystawienia = 'offline' WHERE id = ?", (faktura,))
    _ksieguj_sprzedaz(conn, faktura, data=date(2026, 8, 5), netto="1000.00")
    rv.zasilanie_sprzedaz(conn, faktura)
    conn.execute("UPDATE faktura_sprzedazy SET ksef_session_ref = 'SESJA-JPK-4' WHERE id = ?", (faktura,))
    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-08", Decimal("0"))

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_jpk.generuj_v7m(cfg, conn, "2026-08", kontekst=kontekst)

    assert blad.value.kod == "jpk.brak_numeru_ksef"
    assert "FV/2026/66" in str(blad.value)
    assert "BFK" not in str(blad.value)
    assert "ksef wpisz-numer" in str(blad.value)
    assert "ksef rozstrzygnij-recznie" not in str(blad.value)
    assert "ksef odrzuc-numer-zajety" not in str(blad.value)


@pytest.mark.parametrize("rodzaj", ["v7m", "v7k"])
def test_droga_wysylki_udana_zapisuje_probe_i_wysylke(tmp_path, conn, kontekst, rodzaj):
    """Wysyłka V7M i V7K do końca na bramce testowej: wynik przetworzony, wiersz próby zamknięty z numerem referencyjnym
    i wiersz wysyłki. Przed poprawką funkcja wysyłki wołała bramkę z `zwrot_termin`, którego w niej nie było, więc
    kończyła się NameError, zanim doszła do żądania."""
    cfg = _przygotuj_droge(rodzaj, tmp_path, conn, kontekst)
    _okres, tabela_proby, tabela_wysylki, _rodzaj_pliku = _DROGI_DOPYTANIA[rodzaj]

    with httpx.Client(transport=httpx.MockTransport(_mock_handler_sukces)) as client:
        wynik = _wyslij_drogi(rodzaj, cfg, conn, kontekst, client, "test")

    assert wynik.status == "przetworzone"
    proby = _proby_rodzaju(conn, rodzaj)
    assert len(proby) == 1
    assert (proby[0]["numer_referencyjny"], proby[0]["zakonczono_ts"] is not None) == (_REF, True)
    wysylki = conn.execute(f"SELECT status, numer_referencyjny FROM {tabela_wysylki}").fetchall()
    assert [tuple(w) for w in wysylki] == [("przetworzone", _REF)]



def test_brama_v7k_deklaracji_odmawia_przez_kwartal(tmp_path, conn, kontekst):
    """Deklaracja V7K za grudzień niesie cały IV kwartał. Faktura kasowa 05.08.2026 z zapłatą 10.10.2026 nie jest
    w miesiącach pliku za grudzień, więc wchodzi do niego tylko przez `kwartal_dane`. Odmowa musi dojść także tą
    ścieżką, a nie tylko przez miesiąc."""
    cfg = _cfg(tmp_path)
    _przygotuj_kpir(conn)
    _profil_v7k(conn, czestotliwosc="kwartalna")
    faktura = _sprzedaz_wyslana_bez_numeru(conn, numer="FV/2026/67", data="2026-08-05")
    _metoda_kasowa_sprzedazy(conn, faktura, zaplata="2026-10-10")
    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-09", Decimal("0"))

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_jpk.generuj_v7k(cfg, conn, "2026-12", kontekst=kontekst)
    assert blad.value.kod == "jpk.brak_numeru_ksef"
    assert "FV/2026/67" in str(blad.value)
    assert conn.execute("SELECT COUNT(*) FROM jpk_v7k_deklaracja").fetchone()[0] == 0


def test_wiersz_ulgi_niesie_id_faktury_zeby_brama_ja_widziala(tmp_path, conn, kontekst):
    """Wiersz ulgi na złe długi (art. 89a) ma `faktura_sprzedazy_id`, więc brama numeru KSeF widzi fakturę, której
    dotyczy. Przed poprawką wiersz ulgi nie miał id i brama go pomijała, a faktura bez numeru wchodziła do pliku."""
    from eliczydlo.uslugi import korekty_vat as uslugi_korekty_vat

    _przygotuj_kpir(conn)
    faktura = _sprzedaz_wyslana_bez_numeru(conn, numer="FV/2026/68", data="2026-08-05")

    wiersz = uslugi_korekty_vat._wiersz_sprzedazy(
        conn, faktura, {"K_19": Decimal("-230.00")}, termin_platnosci="2026-10-20"
    )

    assert wiersz.faktura_sprzedazy_id == faktura
    assert wiersz.termin_platnosci == "2026-10-20"
