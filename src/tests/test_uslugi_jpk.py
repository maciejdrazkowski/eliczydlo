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
from pathlib import Path

import httpx
import pytest

from eliczydlo.bledy import KonfiguracjaError, VatJpkError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.jpk import bramka as jpk_bramka
from eliczydlo.jpk import szyfrowanie as jpk_szyfrowanie
from eliczydlo.uslugi import jpk as uslugi_jpk
from tests.conftest import oznacz_podmiot

_BASE_URL = "https://mock-bramka.test"
_REF = "REF-JPK-0001"
_UPO_BYTES = b"<UPO>tresc-testowa</UPO>"
_PRZYKLAD_MF = Path(__file__).resolve().parent / "golden" / "jpk_v7m3_przyklad-mf.xml"


def _cfg(tmp_path: Path, *, forma_prawna: str | None = "jdg") -> Konfiguracja:
    """`forma_prawna="jdg"` domyślnie, bo nowy kontrakt bramki pyta o formę
    przy KAŻDEJ wysyłce (`sprawdz_tryb_autoryzacji`); `None` buduje config
    bez klucza — dla testu odmowy podmiotu bez ustalonej formy."""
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
            },
            "sciezki": {"biezace": "biezace"},
            "sekrety": {"zrodlo": "dpapi", "katalog": str(tmp_path / "sekrety")},
            # `waliduj_gotowosc_wysylki` (V-9) czyta `cfg.data_rozpoczecia`
            # przez `stan_miesiaca` — bez tego klucza KAŻDA wysyłka w tym
            # pliku kończyłaby się `KeyError`, nie tylko testy V-9.
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "jpk": {
                "kwota_przychodu_2024": "50000.00",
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
    yield polaczenie
    polaczenie.close()


def _wstaw_deklaracje(conn: sqlite3.Connection, tmp_path: Path, okres: str) -> Path:
    """Wiersz deklaracji wskazuje PRZYKŁAD MF — kompozycja waliduje plik
    wobec schemy JPK_V7M(3) przed wysyłką, więc `b"<JPK/>"` nie doszłoby
    do bramki (i nie ma prawa dojść)."""
    sciezka_xml = tmp_path / f"JPK_V7M_{okres}.xml"
    sciezka_xml.write_bytes(_PRZYKLAD_MF.read_bytes())
    conn.execute(
        "INSERT INTO jpk_v7m_deklaracja (okres, sciezka_xml, p_37_suma_podstaw, "
        "p_38_podatek_nalezny, p_48_podatek_naliczony, p_51_do_zaplaty, "
        "p_53_nadwyzka_naliczonego, p_62_do_przeniesienia) VALUES (?, ?, '0', '0', '0', '0', '0', '0')",
        (okres, str(sciezka_xml)),
    )
    conn.commit()
    return sciezka_xml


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
