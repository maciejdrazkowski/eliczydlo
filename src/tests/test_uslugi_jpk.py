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

import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import httpx
import pytest

from eliczydlo.bledy import KonfiguracjaError, VatJpkError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.jpk import bramka as jpk_bramka
from eliczydlo.jpk import szyfrowanie as jpk_szyfrowanie
from eliczydlo.jpk import v7m as jpk_v7m
from eliczydlo.jpk.dane import zapisz_nadwyzke_otwarcia as _zapisz_nadwyzke_otwarcia_testu
from eliczydlo.kpir import model as kpir_model
from eliczydlo.rejestr_vat import model as rv
from tests.test_rejestr_vat_model import _dodaj_fakture_sprzedazy, _dodaj_fakture_zakupu
from eliczydlo.uslugi import jpk as uslugi_jpk
from tests.conftest import oznacz_podmiot, oznacz_profil_vat

_BASE_URL = "https://mock-bramka.test"
_REF = "REF-JPK-0001"
_UPO_BYTES = b"<UPO>tresc-testowa</UPO>"


def _cfg(
    tmp_path: Path,
    *,
    forma_prawna: str | None = "jdg",
    status_vat: str | None = None,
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
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14), "status_vat": status_vat or "niezarejestrowany"},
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
    raise httpx.ConnectTimeout("połączenie zerwane w trakcie żądania", request=request)


def _proby(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    conn.row_factory = sqlite3.Row
    return conn.execute("SELECT * FROM proba_wysylki_jpk ORDER BY id").fetchall()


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
    _wstaw_deklaracje(conn, tmp_path, "2026-08")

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


def test_v7m_generacja_przy_zmianie_czestotliwosci_w_miesiacu_nazywa_przyczyne(
    tmp_path, conn, kontekst
):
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
    podatki_profil.zapisz(
        conn, obowiazuje_od=date(2026, 8, 15),
        czestotliwosc_jpk="miesieczna", **wspolne,
    )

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
        with pytest.raises(httpx.ConnectTimeout):
            uslugi_jpk.wyslij_v7m_i_zapisz(cfg, conn, "2026-08", srodowisko="test", client=client, kontekst=kontekst)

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
def test_odmowa_proxy_rozstrzyga_probe_wedlug_kroku(
    tmp_path, conn, kontekst, warunek, host, kod, zamknieta
):
    """Odmowa CONNECT przed FinishUpload: treść nie wyszła, próba zamyka się
    jako odrzucona z kodem i hostem. Odmowa przy Status: bramka mogła już
    przyjąć deklarację, więc próba zostaje otwarta i blokuje ponowną wysyłkę."""
    cfg = _cfg(tmp_path)
    _wstaw_deklaracje(conn, tmp_path, "2026-08")

    with httpx.Client(transport=httpx.MockTransport(_mock_handler_proxy_odmawia(warunek))) as client:
        with pytest.raises(VatJpkError) as blad:
            uslugi_jpk.wyslij_v7m_i_zapisz(
                cfg, conn, "2026-08", srodowisko="test", client=client, kontekst=kontekst
            )

    assert blad.value.kod == kod
    assert host in str(blad.value)
    if zamknieta:
        assert "/etc/eliczydlo/proxy-domeny.txt" in str(blad.value)
    else:
        assert "nie wysyłaj deklaracji ponownie" in str(blad.value)

    proby = _proby(conn)
    assert len(proby) == 1
    assert kod in proby[0]["szczegoly"]
    assert host in proby[0]["szczegoly"]
    # Żadnego wiersza złożenia: sesja bramki nie dała wyniku.
    assert conn.execute("SELECT COUNT(*) FROM jpk_v7m_wysylka").fetchone()[0] == 0
    if zamknieta:
        assert proby[0]["zakonczono_ts"] is not None
        assert proby[0]["wynik"] == "odrzucone"
        assert uslugi_jpk.nierozstrzygnieta_proba(conn, "2026-08", "test") is None
    else:
        assert proby[0]["zakonczono_ts"] is None
        assert uslugi_jpk.nierozstrzygnieta_proba(conn, "2026-08", "test") is not None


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
    ("kod_http", "cialo", "tekst", "zamknieta", "kod_bledu"),
    [
        # Jawna odmowa z kodem bramki (4xx, JSON z Code): decyzja, próba zamknięta.
        (400, {"Code": 20001, "Message": "Metadane odrzucone"}, None, True, "jpk.bramka.odrzucenie"),
        # 5xx z JSON-em i kodem: awaria serwera, nie decyzja o dokumencie, próba otwarta.
        (503, {"Code": 50301, "Message": "Przeci\u0105\u017cenie"}, None, False, "jpk.bramka"),
        # 5xx bez JSON-a: nie decyzja, próba otwarta.
        (500, None, "Internal error", False, "jpk.bramka"),
    ],
    ids=["4xx-z-kodem-zamyka", "5xx-z-kodem-otwiera", "5xx-bez-json-otwiera"],
)
def test_odpowiedz_bramki_rozstrzyga_probe_wedlug_decyzji(
    tmp_path, conn, kontekst, kod_http, cialo, tekst, zamknieta, kod_bledu
):
    """Tylko jawna odmowa bramki (4xx z kodem) zamyka próbę jako odrzuconą i
    zapisuje treść odpowiedzi. 5xx i odpowiedź bez JSON-a zostawiają próbę otwartą,
    bo deklaracja mogła dojść."""
    cfg = _cfg(tmp_path)
    _wstaw_deklaracje(conn, tmp_path, "2026-08")

    with httpx.Client(transport=httpx.MockTransport(_mock_handler_init_status(kod_http, cialo, tekst))) as client:
        with pytest.raises(VatJpkError) as blad:
            uslugi_jpk.wyslij_v7m_i_zapisz(cfg, conn, "2026-08", srodowisko="test", client=client, kontekst=kontekst)

    assert blad.value.kod == kod_bledu
    proby = _proby(conn)
    assert len(proby) == 1
    assert conn.execute("SELECT COUNT(*) FROM jpk_v7m_wysylka").fetchone()[0] == (1 if zamknieta else 0)
    if zamknieta:
        assert proby[0]["zakonczono_ts"] is not None
        assert proby[0]["wynik"] == "odrzucone"
        assert "Metadane odrzucone" in proby[0]["szczegoly"]
        assert uslugi_jpk.nierozstrzygnieta_proba(conn, "2026-08", "test") is None
    else:
        assert proby[0]["zakonczono_ts"] is None
        assert uslugi_jpk.nierozstrzygnieta_proba(conn, "2026-08", "test") is not None


@pytest.mark.parametrize(
    ("kod_proxy", "wskazowka"),
    [
        ("407 Proxy Authentication Required", "uwierzytelnienia (407)"),
        ("403 Forbidden", "odrzuci\u0142o host (403)"),
    ],
    ids=["407", "403"],
)
def test_odmowa_proxy_nazywa_kod_i_wskazowke_innej_tresci(tmp_path, conn, kontekst, kod_proxy, wskazowka):
    """407 to hasło do proxy, 403 to lista domen: operator dostaje wskazówkę zależną
    od kodu, a treść wyjątku z httpcore trafia do komunikatu."""

    def obsluz(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/Storage/InitUploadSigned":
            raise httpx.ProxyError(kod_proxy, request=request)
        raise AssertionError(f"nieoczekiwane żądanie: {request.method} {request.url}")

    cfg = _cfg(tmp_path)
    _wstaw_deklaracje(conn, tmp_path, "2026-08")
    with httpx.Client(transport=httpx.MockTransport(obsluz)) as client:
        with pytest.raises(VatJpkError) as blad:
            uslugi_jpk.wyslij_v7m_i_zapisz(cfg, conn, "2026-08", srodowisko="test", client=client, kontekst=kontekst)

    assert kod_proxy in str(blad.value)
    assert wskazowka in str(blad.value)


def test_straz_upo_odmawia_gdy_plik_wskazany_przez_inne_srodowisko(tmp_path, conn, kontekst):
    """Stary wiersz testowy wskazuje plik o nazwie produkcyjnej (`JPK_V7M_<okres>-UPO.xml`).
    Wysyłka produkcyjna nie może go nadpisać: straż odmawia przed siecią, bez wiersza próby."""
    cfg = _cfg(tmp_path)
    _wstaw_deklaracje(conn, tmp_path, "2026-08")
    # Deklarację generator zapisał już w tym katalogu, więc mkdir ma tolerować jego istnienie.
    katalog = cfg.sciezka("biezace") / "2026" / "jpk"
    katalog.mkdir(parents=True, exist_ok=True)
    plik_stary = katalog / "JPK_V7M_2026-08-UPO.xml"
    plik_stary.write_bytes(b"<UPO>testowe</UPO>")
    conn.execute(
        "INSERT INTO jpk_v7m_wysylka (okres, tryb_autoryzacji, srodowisko, status, sciezka_upo) "
        "VALUES ('2026-08', 'dane_autoryzujace', 'test', 'przetworzone', ?)",
        (str(plik_stary),),
    )
    conn.commit()

    with httpx.Client(transport=httpx.MockTransport(_mock_handler_nie_wolno)) as client:
        with pytest.raises(VatJpkError, match="jpk.upo_kolizja_srodowisk|nadpisa") as blad:
            uslugi_jpk.wyslij_v7m_i_zapisz(
                cfg, conn, "2026-08", srodowisko="prod", client=client, kontekst=kontekst
            )

    assert blad.value.kod == "jpk.upo_kolizja_srodowisk"
    assert plik_stary.read_bytes() == b"<UPO>testowe</UPO>"
    assert _proby(conn) == []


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
    _przygotuj_kpir(conn)
    f1 = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/1", data="2026-08-05", pozycje=(("23", "1000.00", "230.00"),)
    )
    _ksieguj_sprzedaz(conn, f1, data=date(2026, 8, 5), netto="1000.00")
    rv.zasilanie_sprzedaz(conn, f1)
    rv.zasilanie_zakup(
        conn,
        _dodaj_fakture_zakupu(conn, netto="2500.00", vat="500.00", data="2026-08-10"),
        prawo_do_odliczenia="pelne",
    )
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


def _upo_z_bramki(upo: bytes):
    """Transport: wysyłka przechodzi, a UPO z odpowiedzi statusu to `upo`."""

    def obsluz(request: httpx.Request) -> httpx.Response:
        if request.url.path.startswith("/api/Storage/Status/"):
            return httpx.Response(
                200,
                json={
                    "Code": 200,
                    "Description": "Przyjęto",
                    "Details": "",
                    "Upo": upo.decode(),
                },
            )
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
    """Druga korekta tego samego okresu to osobna wysyłka (zlecenie F18). Dostaje plik `_korekta2`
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


def test_sciezka_korekty_bierze_pierwszy_wolny_numer_i_nie_nadpisuje(tmp_path):
    (tmp_path / "JPK_V7M_2026-08_korekta.xml").write_bytes(b"<stara/>")
    assert jpk_v7m.sciezka_korekty(tmp_path, "JPK_V7M", "2026-08") == tmp_path / "JPK_V7M_2026-08_korekta2.xml"
    (tmp_path / "JPK_V7M_2026-08_korekta2.xml").write_bytes(b"<druga/>")
    assert jpk_v7m.sciezka_korekty(tmp_path, "JPK_V7M", "2026-08") == tmp_path / "JPK_V7M_2026-08_korekta3.xml"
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
    """C205#7: bramka przyjmuje otwarcie sesji (InitUpload z numerem), a magazyn odrzuca część
    (Put Blob 500). Próba zostaje otwarta, a numer referencyjny jest w jej wierszu, nie tylko w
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

    def _magazyn_pada(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/Storage/InitUploadSigned":
            return _odpowiedz_init()
        if request.url.path.endswith(".zip"):
            return httpx.Response(500, text="magazyn niedostępny")
        raise AssertionError(f"nieoczekiwane żądanie: {request.method} {request.url}")

    with httpx.Client(transport=httpx.MockTransport(_magazyn_pada)) as client:
        with pytest.raises(VatJpkError) as info:
            wyslij(client)

    assert info.value.kod == jpk_bramka.KOD_BRAMKA
    wiersz = conn.execute(f"SELECT numer_referencyjny, zakonczono_ts FROM {tabela}").fetchone()
    assert (wiersz[0], wiersz[1]) == (_REF, None)


@pytest.mark.parametrize(
    ("kod", "zamknieta", "wiersz_odrzucenia"),
    [
        (jpk_bramka.KOD_BRAMKA, False, False),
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
