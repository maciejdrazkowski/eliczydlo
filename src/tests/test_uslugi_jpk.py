"""Testy `uslugi.jpk` — kompozycja "wyślij JPK_V7M już
wygenerowany + zapisz wynik/UPO", wydzielona z `eliczydlo.__main__
._polecenie_jpk_wyslij` żeby CLI i GUI wołały JEDNĄ ścieżkę.
Testowane WYŁĄCZNIE na atrapie
transportu (`httpx.MockTransport`):
bramka nie ma dziś tokenu, więc ścieżkę testujesz na atrapie
transportu."""

from __future__ import annotations

import sqlite3
from datetime import date
from pathlib import Path

import httpx
import pytest

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja, KonfiguracjaError
from eliczydlo.jpk import bramka as jpk_bramka
from eliczydlo.uslugi import jpk as uslugi_jpk
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from tests.conftest import oznacz_podmiot

_BASE_URL = "https://mock-bramka.test/api"
_REF = "REF-JPK-0001"
_UPO_BYTES = b"<UPO>tresc-testowa</UPO>"


def _cfg(tmp_path: Path, *, forma_prawna: str | None = None) -> Konfiguracja:
    """`forma_prawna` domyślnie NIEOBECNA — i to jest treść, nie
    przeoczenie: ta kompozycja ma dalej działać na configu sprzed decyzji
     dopóki idzie trybem domyślnym (token e-US). Formę prawną podaje
    tylko test, który jej dotyczy."""
    firma: dict[str, str] = {"nip": "1122003017", "nazwa": "Testowa Firma"}
    if forma_prawna is not None:
        firma["forma_prawna"] = forma_prawna
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "firma": firma,
            "sciezki": {"biezace": "biezace"},
            "sekrety": {"zrodlo": "dpapi", "katalog": str(tmp_path / "sekrety")},
            # `waliduj_gotowosc_wysylki` (V-9) czyta `cfg.data_rozpoczecia`
            # przez `stan_miesiaca` — bez tego klucza KAŻDA wysyłka w tym
            # pliku kończyłaby się `KeyError`, nie tylko testy V-9.
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "jpk": {
                "kwota_przychodu_2024": "50000.00",
                "bramka": {"base_url_test": _BASE_URL},
            },
        },
    )


def _zapisz_secrets_toml(tmp_path: Path) -> None:
    katalog = tmp_path / "sekrety"
    katalog.mkdir(parents=True, exist_ok=True)
    (katalog / "secrets.toml").write_text(
        '[jpk]\ntoken_eus = "TOKEN-ABC"\ntoken_eus_wygenerowano = "2026-08-01"\n',
        encoding="utf-8",
    )


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


def _wstaw_deklaracje(conn: sqlite3.Connection, tmp_path: Path, okres: str) -> Path:
    sciezka_xml = tmp_path / f"JPK_V7M_{okres}.xml"
    sciezka_xml.write_bytes(b"<JPK/>")
    conn.execute(
        "INSERT INTO jpk_v7m_deklaracja (okres, sciezka_xml, p_37_suma_podstaw, "
        "p_38_podatek_nalezny, p_48_podatek_naliczony, p_51_do_zaplaty, "
        "p_53_nadwyzka_naliczonego, p_62_do_przeniesienia) VALUES (?, ?, '0', '0', '0', '0', '0', '0')",
        (okres, str(sciezka_xml)),
    )
    conn.commit()
    return sciezka_xml


def _mock_handler_sukces(request: httpx.Request) -> httpx.Response:
    if request.url.path == "/api/deklaracje" and request.method == "POST":
        return httpx.Response(200, json={"referenceNumber": _REF})
    if request.url.path == f"/api/deklaracje/{_REF}/status":
        return httpx.Response(200, json={"status": {"code": 200, "description": "OK"}})
    if request.url.path == f"/api/deklaracje/{_REF}/upo":
        return httpx.Response(200, content=_UPO_BYTES, headers={"X-UPO-Reference": "UPO-REF-1"})
    raise AssertionError(f"nieoczekiwane wywołanie: {request.method} {request.url}")


def _mock_handler_odrzucenie(request: httpx.Request) -> httpx.Response:
    if request.url.path == "/api/deklaracje":
        return httpx.Response(400, text="błędna deklaracja")
    raise AssertionError(f"nieoczekiwane wywołanie: {request.method} {request.url}")


def test_brak_wygenerowanego_jpk_rzuca_czytelny_wyjatek(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    with pytest.raises(uslugi_jpk.BrakWygenerowanegoJPKError, match="2026-08"):
        uslugi_jpk.wyslij_v7m_i_zapisz(cfg, conn, "2026-08", srodowisko="test", kontekst=kontekst)


def test_wysylka_sukces_zapisuje_upo_i_wiersz_wysylki(tmp_path, conn, kontekst):
    _zapisz_secrets_toml(tmp_path)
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

    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT * FROM jpk_v7m_wysylka WHERE okres = ?", ("2026-08",)
    ).fetchone()
    assert wiersz is not None
    assert wiersz["status"] == "przetworzone"
    assert wiersz["numer_referencyjny"] == _REF
    assert wiersz["srodowisko"] == "test"


def test_wysylka_odrzucona_zapisuje_wiersz_odrzucone_i_propaguje_wyjatek(tmp_path, conn, kontekst):
    _zapisz_secrets_toml(tmp_path)
    cfg = _cfg(tmp_path)
    _wstaw_deklaracje(conn, tmp_path, "2026-08")

    with httpx.Client(transport=httpx.MockTransport(_mock_handler_odrzucenie)) as client:
        with pytest.raises(jpk_bramka.BramkaJPKError):
            uslugi_jpk.wyslij_v7m_i_zapisz(cfg, conn, "2026-08", srodowisko="test", client=client, kontekst=kontekst)

    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT * FROM jpk_v7m_wysylka WHERE okres = ?", ("2026-08",)
    ).fetchone()
    assert wiersz is not None
    assert wiersz["status"] == "odrzucone"
    assert wiersz["komunikat_bledu"] is not None


def _mock_handler_zerwane_polaczenie(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectTimeout("połączenie zerwane w trakcie żądania", request=request)


def _proby(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    conn.row_factory = sqlite3.Row
    return conn.execute("SELECT * FROM proba_wysylki_jpk ORDER BY id").fetchall()


def test_udana_wysylka_zamyka_probe(tmp_path, conn, kontekst):
    _zapisz_secrets_toml(tmp_path)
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


def test_awaria_http_zostawia_probe_otwarta_ze_szczegolami_bledu(tmp_path, conn, kontekst):
    """Timeout nie rozstrzyga, czy urząd przyjął deklarację — próba MUSI
    zostać otwarta, a nie zamknięta jako nieudana."""
    _zapisz_secrets_toml(tmp_path)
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


def test_nierozstrzygnieta_proba_blokuje_ponowna_wysylke(tmp_path, conn, kontekst):
    _zapisz_secrets_toml(tmp_path)
    cfg = _cfg(tmp_path)
    _wstaw_deklaracje(conn, tmp_path, "2026-08")
    conn.execute(
        "INSERT INTO proba_wysylki_jpk (okres, srodowisko, tryb_autoryzacji) "
        "VALUES ('2026-08', 'test', 'token_eus')"
    )
    conn.commit()

    with httpx.Client(transport=httpx.MockTransport(_mock_handler_sukces)) as client:
        with pytest.raises(uslugi_jpk.NierozstrzygnietaWysylkaJPKError, match="2026-08"):
            uslugi_jpk.wyslij_v7m_i_zapisz(cfg, conn, "2026-08", srodowisko="test", client=client, kontekst=kontekst)

    # Odmowa nie dokłada kolejnej próby ani wiersza w rejestrze złożeń.
    assert len(_proby(conn)) == 1
    assert conn.execute("SELECT COUNT(*) FROM jpk_v7m_wysylka").fetchone()[0] == 0


def test_nierozstrzygnieta_proba_jest_osobna_dla_kazdego_srodowiska(tmp_path, conn):
    _wstaw_deklaracje(conn, tmp_path, "2026-08")
    conn.execute(
        "INSERT INTO proba_wysylki_jpk (okres, srodowisko, tryb_autoryzacji) "
        "VALUES ('2026-08', 'test', 'token_eus')"
    )
    conn.commit()

    assert uslugi_jpk.nierozstrzygnieta_proba(conn, "2026-08", "test") is not None
    assert uslugi_jpk.nierozstrzygnieta_proba(conn, "2026-08", "prod") is None


def test_zamknieta_proba_nie_blokuje_kolejnej_wysylki(tmp_path, conn, kontekst):
    """Kontrapunkt do testu wyżej: blokuje wyłącznie brak `zakonczono_ts`,
    nie sam fakt wcześniejszej próby."""
    _zapisz_secrets_toml(tmp_path)
    cfg = _cfg(tmp_path)
    _wstaw_deklaracje(conn, tmp_path, "2026-08")
    conn.execute(
        "INSERT INTO proba_wysylki_jpk (okres, srodowisko, tryb_autoryzacji, "
        "zakonczono_ts, wynik) VALUES ('2026-08', 'test', 'token_eus', "
        "'2026-08-01T10:00:00.000Z', 'odrzucone')"
    )
    conn.commit()

    with httpx.Client(transport=httpx.MockTransport(_mock_handler_sukces)) as client:
        wynik = uslugi_jpk.wyslij_v7m_i_zapisz(
            cfg, conn, "2026-08", srodowisko="test", client=client, kontekst=kontekst
        )

    assert wynik.status == "przetworzone"
    assert len(_proby(conn)) == 2


def test_wysylka_produkcyjna_odmowiona_bez_wiersza_proby(tmp_path, conn, kontekst):
    """Odmowa nie jest nierozstrzygniętą wysyłką — nic nie wyszło, więc nie
    wolno jej zostawiać śladu blokującego kolejne podejście."""
    _zapisz_secrets_toml(tmp_path)
    cfg = _cfg(tmp_path)
    sciezka_xml = _wstaw_deklaracje(conn, tmp_path, "2026-08")

    with pytest.raises(jpk_bramka.WysylkaProdukcyjnaNiedostepnaError) as info:
        uslugi_jpk.wyslij_v7m_i_zapisz(cfg, conn, "2026-08", srodowisko="prod", kontekst=kontekst)

    assert str(sciezka_xml) in str(info.value)
    assert _proby(conn) == []
    assert conn.execute("SELECT COUNT(*) FROM jpk_v7m_wysylka").fetchone()[0] == 0


def test_miesiac_z_niezaksiegowanym_dowodem_blokuje_wysylke(tmp_path, conn, kontekst):
    """V-9: `wyslij_v7m_i_zapisz` musi wołać `uslugi.rozliczenie
    .waliduj_gotowosc_wysylki` — dokument leżący bez księgowania w
    rozliczanym miesiącu ma zablokować wysyłkę JPK_V7M, zanim cokolwiek
    poleci do urzędu."""
    from eliczydlo.uslugi import dokumenty as uslugi_dokumenty
    from eliczydlo.uslugi import rozliczenie as uslugi_rozliczenie

    _zapisz_secrets_toml(tmp_path)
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
        with pytest.raises(uslugi_rozliczenie.WysylkaZablokowanaError, match="2026-08"):
            uslugi_jpk.wyslij_v7m_i_zapisz(
                cfg, conn, "2026-08", srodowisko="test", client=client, kontekst=kontekst
            )

    # Odmowa jest sprzed wiersza próby — nic nie wyszło, więc nie wolno
    # zostawić śladu blokującego kolejne podejście (ten sam wzorzec co przy
    # `WysylkaProdukcyjnaNiedostepnaError` wyżej).
    assert _proby(conn) == []
    assert conn.execute("SELECT COUNT(*) FROM jpk_v7m_wysylka").fetchone()[0] == 0


def test_miesiac_bez_problemow_wysyla_normalnie(tmp_path, conn, kontekst):
    """Kontrapunkt do testu wyżej: bramka V-9 nie blokuje miesiąca, w
    którym program nie widzi żadnego nierozliczonego dowodu — regres na
    wszystkie testy powyżej, spisany osobno, żeby nazwać wprost, CZEGO
    dowodzi (a nie tylko że coś tam przeszło)."""
    _zapisz_secrets_toml(tmp_path)
    cfg = _cfg(tmp_path)
    _wstaw_deklaracje(conn, tmp_path, "2026-08")

    with httpx.Client(transport=httpx.MockTransport(_mock_handler_sukces)) as client:
        wynik = uslugi_jpk.wyslij_v7m_i_zapisz(
            cfg, conn, "2026-08", srodowisko="test", client=client, kontekst=kontekst
        )

    assert wynik.status == "przetworzone"


# --- tryb autoryzacji niedostępny dla formy prawnej podmiotu ---


def test_spolka_na_danych_autoryzujacych_odmowiona_bez_wiersza_proby(
    tmp_path, conn, kontekst
):
    """Trzecia bramka stojąca PRZED wierszem próby — obok odmowy
    środowiska produkcyjnego i bramki V-9 na treść księgi.

    Gdyby odmowa padła dopiero w `jpk.bramka.wyslij` (a tam też stoi,
    świadomie), zdążyłby powstać wiersz `proba_wysylki_jpk` bez
    `zakonczono_ts` — czyli ślad „wyszliśmy i nie wiemy". Ten ślad
    zablokowałby kolejne, POPRAWNE podejście tokenem e-US i kazał
    właścicielowi sprawdzać w e-Urzędzie Skarbowym deklarację, która
    nigdy nie opuściła jego komputera.

    MUTACJA-DOWOD (zastosowana i zmierzona): celem jest wywołanie
    `jpk_bramka.sprawdz_tryb_autoryzacji(cfg, tryb_autoryzacji)` w
    `uslugi.jpk.wyslij_v7m_i_zapisz`. Jego usunięcie — przy odmowie dalej
    stojącej w `jpk.bramka` — czerwieni WYŁĄCZNIE ten test (1 failed / 40
    passed), i to na assercji `_proby(conn) == []`: odmowa pada, ale po
    zatwierdzonym już wierszu próby. Sam wyjątek jest wtedy nadal
    podnoszony, więc test na treść komunikatu tej mutacji NIE wykrywa —
    dlatego assercja o wierszu próby jest tu osobną assercją, a nie
    ozdobą."""
    _zapisz_secrets_toml(tmp_path)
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


def test_spolka_wysyla_tokenem_eus_ta_sama_sciezka_co_jdg(tmp_path, conn, kontekst):
    """Odmowa dotyczy JEDNEGO trybu, nie spółki.

    Bez tego testu poprzedni dowodziłby tylko tego, że coś spółce
    odmawiamy — a nie tego, że odmawiamy dokładnie tego, co trzeba.

    Okres obrotowy obejmujący sierpień 2026 jest tu WARUNKIEM POMIARU, a
    nie ozdobą fixture'a: dołożyła bramę `uslugi.rozliczenie
    .waliduj_gotowosc_wysylki`, która odmawia wysyłki JPK_V7M za miesiąc
    nienależący do żadnego okresu obrotowego (reguła twarda 5 — nie ma
    okresu, nie ma czego wysyłać). Brama jest poprawna; to ta baza była
    niekompletna i dlatego test czerwieniał na bramce nr 5
    (`WysylkaZablokowanaError`, `:358`). Bez okresu ten test mierzyłby
    zderzenie z bramą, a nie tryb autoryzacji, o który pyta."""
    _zapisz_secrets_toml(tmp_path)
    cfg = _cfg(tmp_path, forma_prawna="sp_zoo")
    uslugi_ksiegi.otworz_okres_obrotowy(
        conn,
        kontekst=kontekst,
        nazwa="2026",
        data_od=date(2026, 7, 14),
        data_do=date(2026, 12, 31),
    )
    _wstaw_deklaracje(conn, tmp_path, "2026-08")

    with httpx.Client(transport=httpx.MockTransport(_mock_handler_sukces)) as client:
        wynik = uslugi_jpk.wyslij_v7m_i_zapisz(
            cfg, conn, "2026-08", srodowisko="test", client=client, kontekst=kontekst
        )

    assert wynik.status == "przetworzone"


# `vat_do_zaplaty` (i cztery fiksatury zbudowane wyłącznie pod jej
# trzy testy: `_wstaw_fakture_sprzedazy`, `_wstaw_wiersz_rejestru_sprzedazy`,
# `_wstaw_fakture_zakupu`, `_wstaw_wiersz_rejestru_zakupu`) zostały usunięte
# z `uslugi/jpk.py` — patrz komentarz w tamtym pliku w miejscu, gdzie
# funkcja stała. Realni wołający `p_51_do_zaplaty`, gdy w końcu powstali
# (`uslugi/rozliczenie.py`, `uslugi/podatki.py`), potrzebowali surowego
# `Decimal`, nie gotowego napisu.
