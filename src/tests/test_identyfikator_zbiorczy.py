"""Identyfikator zbiorczy KSeF przy przelewie za kilka faktur (art. 108g ust. 1 ustawy o VAT).

Testy nie dotykają prawdziwego API: `httpx.MockTransport` odgrywa odpowiedzi KSeF
(`GET /collective-identifiers/ksef/{ksefNumber}`, `POST /collective-identifiers/invoices`).
Sprawdzany jest skutek w bazie (członkowie identyfikatora, dzień sprawdzenia, tytuł
przelewu), a nie sam wynik funkcji.

Wartości oczekiwane liczone ręcznie: identyfikator zbiorczy ma 35 znaków, a jego
członkowie to dokładnie te numery KSeF, które API zwróciło w odpowiedzi."""

from __future__ import annotations

import base64
import hashlib
import json
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from eliczydlo.bank import przelew_zbiorczy
from eliczydlo.bledy import KsefError, NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.ksef import pull as ksef_pull
from eliczydlo.ksef import zbiorcze
from eliczydlo.uslugi import kontrahenci as uslugi_kontrahenci
from eliczydlo.uslugi import ksef as uslugi_ksef
from tests.conftest import oznacz_podmiot
from tests.test_ksef_pull import (  # noqa: F401  (fixtury i atrapy pobrania z KSeF, jak w testach pobrania)
    _auth_handlers,
    _fa3_xml,
    _meta,
    _pull,
    _staly_zegar_pull,
    cfg,
)

NIP_DOSTAWCY = "1111111111"
NIP_INNEGO = "2222222222"
#: 10 + 1 + 8 + 1 + 12 + 1 + 2 = 35 znaków, jak wymaga schemat API.
IDENTYFIKATOR = "1111111111-IZ202703-65ED02180000-E7"
INNY_IDENTYFIKATOR = "1111111111-IZ202703-AAAAAAAAAAAA-BB"
DZIS = date(2027, 3, 10)
SESJA = SimpleNamespace(naglowek_autoryzacji={"Authorization": "Bearer test"})


@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


@pytest.fixture(autouse=True)
def bez_odswiezania_tokenu(monkeypatch):
    monkeypatch.setattr(zbiorcze.auth, "zapewnij_swiezy_token", lambda cfg, sesja, **_: sesja)


def _zasiej(conn, nr_ksef: str, nip: str = NIP_DOSTAWCY, brutto: str = "18450.00") -> None:
    conn.execute(
        """
        INSERT INTO faktura_zakupu
            (nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
             data_wystawienia, data_przyjecia_ksef, data_nadania_numeru, data_trwalego_zapisu,
             waluta, netto, vat, brutto, sciezka_xml, hash_sha256_ksef, status_walidacji_xsd)
        VALUES (?, ?, ?, 'Dostawca sp. z o.o.', '5555555555', '2027-03-02',
                '2027-03-02T10:00:00Z', '2027-03-02T10:00:00Z', '2027-03-02T10:00:00Z',
                'PLN', ?, '0.00', ?, 'x.xml', 'hash', 'ok')
        """,
        (nr_ksef, f"FZ/{nr_ksef}", nip, brutto, brutto),
    )
    conn.commit()


def _api(identyfikatory: dict[str, list[str]], czlonkowie: dict[str, list[str]], zapytania: list[str]):
    """Odgrywa KSeF: dla numeru KSeF zwraca jego identyfikatory, dla identyfikatora członków."""

    def handler(request: httpx.Request) -> httpx.Response:
        zapytania.append(f"{request.method} {request.url.path}")
        sciezka = request.url.path
        if request.method == "GET" and "/collective-identifiers/ksef/" in sciezka:
            nr_ksef = sciezka.rsplit("/", 1)[-1]
            return httpx.Response(
                200,
                json={
                    "collectiveIdentifiers": [
                        {
                            "collectiveIdentifierNumber": i,
                            "createdInCurrentContext": False,
                            "dateCreated": "2027-03-08T10:00:00+00:00",
                        }
                        for i in identyfikatory.get(nr_ksef, [])
                    ]
                },
            )
        if request.method == "POST" and sciezka.endswith("/collective-identifiers/invoices"):
            zadane = json.loads(request.content)["collectiveIdentifierNumbers"]
            faktury = [
                {"ksefNumber": nr, "collectiveIdentifierNumber": i, "detailsHidden": False}
                for i in zadane
                for nr in czlonkowie.get(i, [])
            ]
            return httpx.Response(200, json={"invoices": faktury})
        raise AssertionError(f"nieoczekiwane wywołanie: {request.method} {sciezka}")

    return handler


def _bez_auth_do_handlera(handler):
    """Logowanie do KSeF (atrapa tokenu) idzie przed `handler`; identyfikatory zbiorcze zostają przy `handler`."""

    def obsluga(request: httpx.Request) -> httpx.Response:
        if "/collective-identifiers/" not in request.url.path:
            odpowiedz = _auth_handlers(request)
            if odpowiedz is not None:
                return odpowiedz
        return handler(request)

    return obsluga


def _uslugowo(cfg, conn, kontekst, handler, monkeypatch, dzisiaj: date = DZIS):
    """Sprawdzenie identyfikatorów przez usługę, którą woła zadanie po pobraniu (nie przez `zbiorcze.uzupelnij`)."""
    monkeypatch.setattr(uslugi_ksef, "_dzisiaj", lambda: dzisiaj)
    oznacz_podmiot(conn)
    with httpx.Client(transport=httpx.MockTransport(_bez_auth_do_handlera(handler))) as http:
        return uslugi_ksef.uzupelnij_zbiorcze(cfg, conn, kontekst=kontekst, srodowisko="test", http=http)


_NUMERY_POBRANIA = ("FV/1/08/2026", "FV/2/08/2026", "FV/3/08/2026")


def _klient_pobrania(zapytania_zbiorcze: list[str]) -> httpx.Client:
    """Trzy faktury zakupu w KSeF bez identyfikatora. Każde zapytanie o identyfikator zbiorczy trafia do listy."""
    metadane = [
        _meta(f"1111111111-20260801-0100806157{41 + i}-A{i + 1}", numer, "1111111111", "2026-08-02T00:00:00+00:00")
        for i, numer in enumerate(_NUMERY_POBRANIA)
    ]
    xmle = {m["ksefNumber"]: _fa3_xml("1111111111", numer) for m, numer in zip(metadane, _NUMERY_POBRANIA)}

    def handler(request: httpx.Request) -> httpx.Response:
        if "/collective-identifiers/" in request.url.path:
            zapytania_zbiorcze.append(request.url.path)
            return httpx.Response(200, json={"collectiveIdentifiers": [], "invoices": []})
        odpowiedz = _auth_handlers(request)
        if odpowiedz is not None:
            return odpowiedz
        if request.url.path.endswith("/invoices/query/metadata"):
            return httpx.Response(
                200,
                json={
                    "hasMore": False,
                    "isTruncated": False,
                    "permanentStorageHwmDate": "2026-08-02T00:00:00+00:00",
                    "invoices": metadane,
                },
            )
        for nr_ksef, xml in xmle.items():
            if request.url.path.endswith(f"/invoices/ksef/{nr_ksef}"):
                skrot = base64.b64encode(hashlib.sha256(xml).digest()).decode()
                return httpx.Response(
                    200, content=xml, headers={"content-type": "application/xml", "x-ms-meta-hash": skrot}
                )
        raise AssertionError(f"nieoczekiwane wywołanie: {request.method} {request.url}")

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_pull_nie_sprawdza_identyfikatorow_zbiorczych(cfg, monkeypatch):
    """Pobranie zapisuje faktury i CSV, a identyfikatory zbiorcze sprawdza osobne zadanie. Pull nie woła
    `uzupelnij` i nie wysyła żadnego GET /collective-identifiers."""

    def nie_wolno(*_args, **_kwargs):
        raise AssertionError("pobranie nie może sprawdzać identyfikatorów zbiorczych")

    monkeypatch.setattr(zbiorcze, "uzupelnij", nie_wolno)
    zapytania: list[str] = []
    wynik = _pull(cfg, srodowisko="test", client=_klient_pobrania(zapytania))

    assert len(wynik.nowe) == len(_NUMERY_POBRANIA)
    assert zapytania == []
    assert ksef_pull.sciezka_csv(cfg).is_file()


def test_uzupelnij_zbiorcze_sprawdza_trzy_faktury_po_pobraniu(cfg, kontekst, monkeypatch):
    """Zadanie po pobraniu pyta o identyfikator dla każdej z trzech niesprawdzonych faktur, a wynik mówi, ile sprawdzono."""
    _pull(cfg, srodowisko="test", client=_klient_pobrania([]))
    zapytania: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        zapytania.append(f"{request.method} {request.url.path}")
        return httpx.Response(200, json={"collectiveIdentifiers": []})

    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        wynik = _uslugowo(cfg, conn, kontekst, handler, monkeypatch, dzisiaj=date(2026, 8, 26))
    finally:
        conn.close()

    assert wynik.sprawdzone == len(_NUMERY_POBRANIA)
    assert wynik.bledy == []
    assert len(zapytania) == len(_NUMERY_POBRANIA)
    assert all(z.startswith("GET /api/v2/collective-identifiers/ksef/") for z in zapytania)


def _uzupelnij(conn, handler, dzisiaj: date = DZIS) -> zbiorcze.WynikZbiorczych:
    with httpx.Client(transport=httpx.MockTransport(handler)) as http:
        _, wynik = zbiorcze.uzupelnij(
            None,  # type: ignore[arg-type]  # konfiguracja nie jest używana przy atrapie tokenu
            conn,
            http=http,
            base_url="https://api.test",
            sesja=SESJA,  # type: ignore[arg-type]
            srodowisko="test",
            dzisiaj=dzisiaj,
        )
    return wynik


def _trzy_faktury(conn) -> list[str]:
    numery = ["KSEF-1", "KSEF-2", "KSEF-3"]
    for nr in numery:
        _zasiej(conn, nr)
    return numery


def test_zapisuje_czlonkow_identyfikatora_i_dzien_sprawdzenia(conn):
    numery = _trzy_faktury(conn)
    zapytania: list[str] = []
    handler = _api(
        identyfikatory={nr: [IDENTYFIKATOR] for nr in numery},
        czlonkowie={IDENTYFIKATOR: numery},
        zapytania=zapytania,
    )

    wynik = _uzupelnij(conn, handler)

    assert wynik.sprawdzone == 3
    assert wynik.z_identyfikatorem == 3
    assert wynik.bledy == []
    czlonkowie = conn.execute(
        "SELECT identyfikator, nr_ksef FROM ksef_identyfikator_zbiorczy ORDER BY nr_ksef"
    ).fetchall()
    assert [tuple(w) for w in czlonkowie] == [(IDENTYFIKATOR, nr) for nr in numery]
    sprawdzone = conn.execute("SELECT DISTINCT zbiorcze_sprawdzono FROM faktura_zakupu").fetchall()
    assert [w[0] for w in sprawdzone] == ["2027-03-10"]
    # Członkowie identyfikatora pobierani raz, nie przy każdej fakturze, która go ma.
    assert zapytania.count("POST /collective-identifiers/invoices") == 1


def test_tytul_z_identyfikatorem_gdy_obejmuje_dokladnie_te_faktury(conn):
    numery = _trzy_faktury(conn)
    _uzupelnij(
        conn,
        _api(
            identyfikatory={nr: [IDENTYFIKATOR] for nr in numery},
            czlonkowie={IDENTYFIKATOR: numery},
            zapytania=[],
        ),
    )

    tytul = przelew_zbiorczy.tytul_za_faktury(conn, numery)

    assert tytul.identyfikator == IDENTYFIKATOR
    assert tytul.tytul == f"Identyfikator zbiorczy KSeF {IDENTYFIKATOR}"


def test_bez_identyfikatora_tytul_niesie_numery_ksef_i_wskazuje_polecenie(conn):
    numery = _trzy_faktury(conn)

    tytul = przelew_zbiorczy.tytul_za_faktury(conn, numery)

    assert tytul.identyfikator is None
    assert tytul.tytul == "Za faktury KSeF: KSEF-1; KSEF-2; KSEF-3"
    assert "ksef pull" in tytul.zdanie


def test_identyfikator_obejmujacy_wiecej_faktur_nie_wchodzi_do_tytulu(conn):
    numery = _trzy_faktury(conn)
    czwarta = ["KSEF-4"]
    _zasiej(conn, czwarta[0])
    _uzupelnij(
        conn,
        _api(
            identyfikatory={nr: [IDENTYFIKATOR] for nr in numery},
            czlonkowie={IDENTYFIKATOR: [*numery, *czwarta]},
            zapytania=[],
        ),
    )

    tytul = przelew_zbiorczy.tytul_za_faktury(conn, numery)

    assert tytul.identyfikator is None
    assert tytul.tytul == "Za faktury KSeF: KSEF-1; KSEF-2; KSEF-3"
    assert IDENTYFIKATOR in tytul.zdanie


def test_identyfikator_obejmujacy_czesc_faktur_nie_wchodzi_do_tytulu(conn):
    numery = _trzy_faktury(conn)
    # Identyfikator obejmuje tylko dwie z trzech płaconych faktur, więc nie pokrywa zestawu.
    conn.executemany(
        "INSERT INTO ksef_identyfikator_zbiorczy (identyfikator, nr_ksef) VALUES (?, ?)",
        [(INNY_IDENTYFIKATOR, "KSEF-1"), (INNY_IDENTYFIKATOR, "KSEF-2")],
    )
    conn.commit()

    tytul = przelew_zbiorczy.tytul_za_faktury(conn, numery)

    assert tytul.identyfikator is None


def test_faktury_od_roznych_dostawcow_daja_odmowe(conn):
    _zasiej(conn, "KSEF-1", NIP_DOSTAWCY)
    _zasiej(conn, "KSEF-2", NIP_INNEGO)

    with pytest.raises(NieprawidloweDaneError) as blad:
        przelew_zbiorczy.tytul_za_faktury(conn, ["KSEF-1", "KSEF-2"])
    assert blad.value.kod == "bank.zbiorczy_rozni_dostawcy"


def test_faktura_spoza_bazy_daje_odmowe(conn):
    _zasiej(conn, "KSEF-1")

    with pytest.raises(NieprawidloweDaneError) as blad:
        przelew_zbiorczy.tytul_za_faktury(conn, ["KSEF-1", "KSEF-BRAK"])
    assert blad.value.kod == "bank.zbiorczy_brak_faktury"


def test_blad_api_zostaje_w_wyniku_i_nie_przerywa(conn, cfg, kontekst, monkeypatch):
    numery = _trzy_faktury(conn)

    def odmowa(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"status": 403, "title": "Brak uprawnień"})

    wynik = _uslugowo(cfg, conn, kontekst, odmowa, monkeypatch)

    assert wynik.sprawdzone == 0
    assert len(wynik.bledy) == 1
    assert wynik.bledy[0].startswith("KSEF-1:")
    # Pierwsza odmowa przerywa pętlę, a niesprawdzone faktury zostają do ponownego sprawdzenia.
    nieopisane = conn.execute(
        "SELECT COUNT(*) FROM faktura_zakupu WHERE zbiorcze_sprawdzono IS NULL"
    ).fetchone()[0]
    assert nieopisane == len(numery)


def test_zerwanie_polaczenia_zostaje_w_wyniku_i_nie_wychodzi_z_wyjatkiem(conn, cfg, kontekst, monkeypatch):
    numery = _trzy_faktury(conn)

    def zerwanie(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("zerwane", request=request)

    wynik = _uslugowo(cfg, conn, kontekst, zerwanie, monkeypatch)

    assert wynik.sprawdzone == 0
    assert len(wynik.bledy) == 1
    assert wynik.bledy[0].startswith("KSEF-1:")
    nieopisane = conn.execute(
        "SELECT COUNT(*) FROM faktura_zakupu WHERE zbiorcze_sprawdzono IS NULL"
    ).fetchone()[0]
    assert nieopisane == len(numery)


def test_404_jednej_faktury_nie_zatrzymuje_sprawdzania_pozostalych(conn, cfg, kontekst, monkeypatch):
    _zasiej(conn, "KSEF-1")
    _zasiej(conn, "KSEF-2")
    zdrowe = _api(identyfikatory={}, czlonkowie={}, zapytania=[])

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path.endswith("/KSEF-1"):
            return httpx.Response(404, json={"status": 404, "title": "Nie znaleziono"})
        return zdrowe(request)

    wynik = _uslugowo(cfg, conn, kontekst, handler, monkeypatch)

    assert wynik.sprawdzone == 1
    assert len(wynik.bledy) == 1
    assert wynik.bledy[0].startswith("KSEF-1:")
    sprawdzono = conn.execute(
        "SELECT zbiorcze_sprawdzono FROM faktura_zakupu WHERE nr_ksef = 'KSEF-2'"
    ).fetchone()[0]
    assert sprawdzono == DZIS.isoformat()


def test_lista_do_zaplaty_dokleja_tytul_zbiorczy_tylko_do_wspolnego_dostawcy(conn):
    numery = _trzy_faktury(conn)
    _zasiej(conn, "KSEF-INNY", NIP_INNEGO)
    _uzupelnij(
        conn,
        _api(
            identyfikatory={nr: [IDENTYFIKATOR] for nr in numery},
            czlonkowie={IDENTYFIKATOR: numery},
            zapytania=[],
        ),
    )

    pozycje = uslugi_kontrahenci.do_zaplaty(conn, DZIS)

    zbiorcze = {p.faktura.nr_ksef: p.przelew_zbiorczy for p in pozycje}
    assert zbiorcze["KSEF-INNY"] is None
    for nr in numery:
        assert zbiorcze[nr] is not None
        assert zbiorcze[nr].identyfikator == IDENTYFIKATOR


# --- Generowanie identyfikatora (`POST /collective-identifiers`) ---

#: Konfiguracja atrapa: `generuj` czyta tylko środowisko domyślne i adres API.
CFG = SimpleNamespace(ksef_srodowisko_domyslne="test", ksef_base_url=lambda srodowisko: "https://api.test")


@pytest.fixture
def bez_logowania(monkeypatch):
    monkeypatch.setattr(zbiorcze.auth, "uwierzytelnij", lambda *_, **__: SESJA)


def _id_faktur(conn) -> list[int]:
    return [w[0] for w in conn.execute("SELECT id FROM faktura_zakupu ORDER BY id").fetchall()]


def _generuj(conn, ids: list[int], handler):
    with httpx.Client(transport=httpx.MockTransport(handler)) as http:
        return zbiorcze.generuj(CFG, conn, faktury_zakupu_ids=ids, http=http)


def _api_generowania(
    zadane: list[dict],
    zapytania: list[str],
    *,
    odpowiedz: httpx.Response | None = None,
    odczyt: httpx.Response | None = None,
):
    """Odgrywa KSeF przy generowaniu. `GET /collective-identifiers/ksef/{nr}` zwraca pustą listę (KSeF jeszcze nic
    nie zna), a `POST /collective-identifiers` zapisuje ciało żądania i zwraca nowy identyfikator. `odpowiedz`
    zastępuje tylko odpowiedź na POST, `odczyt` tylko odpowiedź na GET."""

    def handler(request: httpx.Request) -> httpx.Response:
        zapytania.append(f"{request.method} {request.url.path}")
        if request.method == "GET":
            if odczyt is not None:
                return odczyt
            return httpx.Response(200, json={"collectiveIdentifiers": []})
        if odpowiedz is not None:
            return odpowiedz
        zadane.extend(json.loads(request.content)["invoices"])
        return httpx.Response(201, json={"collectiveIdentifierNumber": INNY_IDENTYFIKATOR})

    return handler


def test_generuje_identyfikator_dla_trzech_faktur_i_zapisuje_czlonkow(conn, bez_logowania):
    numery = _trzy_faktury(conn)
    zadane: list[dict] = []
    zapytania: list[str] = []

    wynik = _generuj(conn, _id_faktur(conn), _api_generowania(zadane, zapytania))

    assert wynik.identyfikator == INNY_IDENTYFIKATOR
    assert wynik.nr_ksef == tuple(numery)
    assert [f["ksefNumber"] for f in zadane] == numery
    # Przed POST-em jeden odczyt, czy KSeF nie zna już identyfikatora; potem jedno POST na cały zestaw.
    # `payment` nie idzie, bo kwoty nie są wiążące dla tego kroku.
    assert zapytania == ["GET /collective-identifiers/ksef/KSEF-1", "POST /collective-identifiers"]
    assert all("payment" not in f for f in zadane)
    czlonkowie = conn.execute(
        "SELECT identyfikator, nr_ksef FROM ksef_identyfikator_zbiorczy ORDER BY nr_ksef"
    ).fetchall()
    assert [tuple(w) for w in czlonkowie] == [(INNY_IDENTYFIKATOR, nr) for nr in numery]
    wpisy = conn.execute(
        "SELECT operacja FROM dziennik_zdarzen WHERE operacja = 'ksef_identyfikator_zbiorczy_wygenerowany'"
    ).fetchall()
    assert len(wpisy) == 1


def test_wygenerowany_identyfikator_wchodzi_do_tytulu_przelewu(conn, bez_logowania):
    numery = _trzy_faktury(conn)

    _generuj(conn, _id_faktur(conn), _api_generowania([], []))

    tytul = przelew_zbiorczy.tytul_za_faktury(conn, numery)
    assert tytul.identyfikator == INNY_IDENTYFIKATOR


def test_faktury_od_dwoch_dostawcow_odmawiaja_przed_wywolaniem_api(conn, bez_logowania):
    _zasiej(conn, "KSEF-1", NIP_DOSTAWCY)
    _zasiej(conn, "KSEF-2", NIP_INNEGO)
    zapytania: list[str] = []

    with pytest.raises(NieprawidloweDaneError) as blad:
        _generuj(conn, _id_faktur(conn), _api_generowania([], zapytania))

    assert blad.value.kod == "ksef.zbiorcze_rozni_dostawcy"
    assert zapytania == []
    assert conn.execute("SELECT COUNT(*) FROM ksef_identyfikator_zbiorczy").fetchone()[0] == 0


def test_jedna_faktura_odmawia_przed_wywolaniem_api(conn, bez_logowania):
    _zasiej(conn, "KSEF-1")
    zapytania: list[str] = []

    with pytest.raises(NieprawidloweDaneError) as blad:
        _generuj(conn, _id_faktur(conn), _api_generowania([], zapytania))

    assert blad.value.kod == "ksef.zbiorcze_za_malo_faktur"
    assert zapytania == []


def test_zestaw_juz_objety_identyfikatorem_odmawia_drugiego_wyslania(conn, bez_logowania):
    numery = _trzy_faktury(conn)
    _uzupelnij(
        conn,
        _api(
            identyfikatory={nr: [IDENTYFIKATOR] for nr in numery},
            czlonkowie={IDENTYFIKATOR: numery},
            zapytania=[],
        ),
    )
    zapytania: list[str] = []

    with pytest.raises(NieprawidloweDaneError) as blad:
        _generuj(conn, _id_faktur(conn), _api_generowania([], zapytania))

    assert blad.value.kod == "ksef.zbiorcze_istnieje"
    assert IDENTYFIKATOR in str(blad.value)
    assert zapytania == []


def test_blad_api_nie_zostawia_wiersza_ani_wpisu_w_dzienniku(conn, bez_logowania):
    _trzy_faktury(conn)
    odmowa = httpx.Response(
        400, json={"exception": {"exceptionDetailList": [{"exceptionCode": 71004}]}}
    )

    with pytest.raises(KsefError) as blad:
        _generuj(conn, _id_faktur(conn), _api_generowania([], [], odpowiedz=odmowa))

    assert "400" in str(blad.value)
    assert conn.execute("SELECT COUNT(*) FROM ksef_identyfikator_zbiorczy").fetchone()[0] == 0
    wpisy = conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'ksef_identyfikator_zbiorczy_wygenerowany'"
    ).fetchone()[0]
    assert wpisy == 0


def test_po_przerwaniu_generowania_drugie_przejmuje_identyfikator_z_ksef(conn, bez_logowania, monkeypatch):
    """Pierwszy bieg: KSeF przyjmuje POST, ale zapis do bazy pada. Drugi bieg widzi w KSeF identyfikator obejmujący
    dokładnie te faktury i zapisuje go bez kolejnego POST. Liczy się jeden POST na `/collective-identifiers`
    na cały ciąg obu biegów i członkowie w bazie. Przed poprawką drugi bieg wysyła POST i tworzy nowy
    identyfikator, więc asercja o braku POST pada."""
    numery = _trzy_faktury(conn)
    ids = _id_faktur(conn)
    zapytania: list[str] = []
    wyslany: list[bool] = [False]
    zapis_oryginalny = zbiorcze.dziennik.zapisz

    def zapis_pada(*_args, **_kwargs):
        raise RuntimeError("przerwanie po wysłaniu do KSeF")

    def ksef(request: httpx.Request) -> httpx.Response:
        zapytania.append(f"{request.method} {request.url.path}")
        if request.method == "POST" and request.url.path == "/collective-identifiers":
            wyslany[0] = True
            return httpx.Response(201, json={"collectiveIdentifierNumber": INNY_IDENTYFIKATOR})
        if request.method == "GET":
            # KSeF zna identyfikator dopiero po udanym POST-cie.
            ids_ksef = [INNY_IDENTYFIKATOR] if wyslany[0] else []
            return httpx.Response(
                200, json={"collectiveIdentifiers": [{"collectiveIdentifierNumber": i} for i in ids_ksef]}
            )
        return httpx.Response(
            200,
            json={
                "invoices": [
                    {"collectiveIdentifierNumber": INNY_IDENTYFIKATOR, "ksefNumber": nr} for nr in numery
                ]
            },
        )

    monkeypatch.setattr(zbiorcze.dziennik, "zapisz", zapis_pada)
    with pytest.raises(RuntimeError):
        _generuj(conn, ids, ksef)
    monkeypatch.setattr(zbiorcze.dziennik, "zapisz", zapis_oryginalny)
    assert zapytania.count("POST /collective-identifiers") == 1
    assert conn.execute("SELECT COUNT(*) FROM ksef_identyfikator_zbiorczy").fetchone()[0] == 0

    zapytania.clear()
    wynik = _generuj(conn, ids, ksef)

    assert wynik.identyfikator == INNY_IDENTYFIKATOR
    assert wynik.nr_ksef == tuple(numery)
    assert "POST /collective-identifiers" not in zapytania
    czlonkowie = conn.execute(
        "SELECT nr_ksef FROM ksef_identyfikator_zbiorczy WHERE identyfikator = ? ORDER BY nr_ksef",
        (INNY_IDENTYFIKATOR,),
    ).fetchall()
    assert [w[0] for w in czlonkowie] == sorted(numery)


def test_404_odczytu_przed_generowaniem_nie_blokuje_wyslania(conn, bez_logowania):
    """KSeF odpowiada 404 na odczyt identyfikatorów dla faktury, której jeszcze żaden identyfikator nie obejmuje.
    To nie jest błąd generowania: program idzie dalej i wysyła zestaw, a identyfikator zapisuje się z członkami.
    Przed poprawką 404 z odczytu rzucał `KsefError` i nie dochodziło do POST, więc asercja o zapisanym identyfikatorze padała."""
    numery = _trzy_faktury(conn)
    zadane: list[dict] = []
    zapytania: list[str] = []
    nieznana = httpx.Response(404, json={"status": 404, "title": "Nie znaleziono"})

    wynik = _generuj(conn, _id_faktur(conn), _api_generowania(zadane, zapytania, odczyt=nieznana))

    assert wynik.identyfikator == INNY_IDENTYFIKATOR
    assert zapytania == ["GET /collective-identifiers/ksef/KSEF-1", "POST /collective-identifiers"]
    assert [f["ksefNumber"] for f in zadane] == numery


def test_odczyt_bez_jsonu_odmawia_zdaniem_przed_wyslaniem(conn, bez_logowania):
    """Odpowiedź 200 bez treści JSON oznacza, że nie wiadomo, czy zestaw ma już identyfikator. Drugi POST mógłby
    dać drugi identyfikator dla tych samych faktur, więc program odmawia po polsku, bez śladu stosu i bez POST.
    Przed poprawką `json.JSONDecodeError` wylatywał z `generuj` i nie było kodu odmowy, więc asercja pada."""
    _trzy_faktury(conn)
    zapytania: list[str] = []
    pusta = httpx.Response(200, content=b"")

    with pytest.raises(KsefError) as blad:
        _generuj(conn, _id_faktur(conn), _api_generowania([], zapytania, odczyt=pusta))

    assert blad.value.kod == "ksef.zbiorcze_sprawdzenie"
    assert "nic nie wysłano" in str(blad.value)
    assert "POST /collective-identifiers" not in zapytania
    assert conn.execute("SELECT COUNT(*) FROM ksef_identyfikator_zbiorczy").fetchone()[0] == 0


def _zasiej_spoza_ksef(conn, numer: str, data: str = "2027-03-01") -> str:
    """Faktura spoza KSeF (migracja 0050): sztuczny numer w `nr_ksef`, bez NIP, bez XML."""
    nr = f"POZA-KSEF/IE1234567FA/{numer}"
    _zasiej(conn, nr)
    conn.execute(
        "UPDATE faktura_zakupu SET zrodlo = 'poza_ksef', sprzedawca_nip = NULL, "
        "data_wystawienia = ?, sciezka_xml = '' WHERE nr_ksef = ?",
        (data, nr),
    )
    conn.commit()
    return nr


def test_faktura_spoza_ksef_nie_jest_pytana_o_identyfikator(conn):
    # Faktura spoza KSeF jest wcześniejsza od faktur z KSeF, więc bez filtra szłaby pierwsza.
    nr_poza = _zasiej_spoza_ksef(conn, "FV 1")
    numery = _trzy_faktury(conn)
    zapytania: list[str] = []
    handler = _api(
        identyfikatory={nr: [IDENTYFIKATOR] for nr in numery},
        czlonkowie={IDENTYFIKATOR: numery},
        zapytania=zapytania,
    )

    wynik = _uzupelnij(conn, handler)

    assert wynik.bledy == []
    assert wynik.sprawdzone == 3
    assert not [z for z in zapytania if "POZA-KSEF" in z]
    zbiorcze = conn.execute(
        "SELECT zbiorcze_sprawdzono FROM faktura_zakupu WHERE nr_ksef = ?", (nr_poza,)
    ).fetchone()[0]
    assert zbiorcze is None


def test_faktura_spoza_ksef_odmawia_przed_wywolaniem_api(conn, bez_logowania):
    _zasiej(conn, "KSEF-1", NIP_DOSTAWCY)
    _zasiej_spoza_ksef(conn, "FV 2")
    zapytania: list[str] = []

    with pytest.raises(NieprawidloweDaneError) as blad:
        _generuj(conn, _id_faktur(conn), _api_generowania([], zapytania))

    assert blad.value.kod == "ksef.zbiorcze_spoza_ksef"
    assert zapytania == []


def test_cztery_numery_ksef_nie_mieszcza_sie_w_tytule(conn):
    # „Za faktury KSeF: ” to 17 znaków, cztery numery po 35 i trzy separatory po 2 to 146, razem 163 ponad 140.
    numery = [f"1111111111-20260901-ABCDEF12345{n}-0{n}" for n in range(1, 5)]
    for numer in numery:
        assert len(numer) == 35
        _zasiej(conn, numer)
    za_dlugi = przelew_zbiorczy.tytul_za_faktury(conn, numery)
    assert za_dlugi.tytul == "" and "140 znaków" in za_dlugi.zdanie
    # Trzy faktury: 17 + 105 + 4 = 126 znaków.
    assert len(przelew_zbiorczy.tytul_za_faktury(conn, numery[:3]).tytul) == 126


def test_sprawdzona_dzis_nie_wraca_tego_samego_dnia(conn):
    numery = _trzy_faktury(conn)
    zapytania: list[str] = []

    wynik = _uzupelnij(conn, _api(identyfikatory={}, czlonkowie={}, zapytania=zapytania))

    # Bez identyfikatorów: jedno GET na fakturę, bez pobierania członków.
    assert wynik.sprawdzone == 3
    assert zapytania == [f"GET /collective-identifiers/ksef/{nr}" for nr in numery]
    assert zbiorcze.do_sprawdzenia(conn, DZIS) == []

    zapytania_drugi_raz: list[str] = []
    wynik = _uzupelnij(conn, _api(identyfikatory={}, czlonkowie={}, zapytania=zapytania_drugi_raz))
    assert wynik.sprawdzone == 0
    assert zapytania_drugi_raz == []


def test_faktura_bez_identyfikatora_wraca_nastepnego_dnia_i_znika_po_jego_znalezieniu(conn):
    numery = _trzy_faktury(conn)
    _uzupelnij(conn, _api(identyfikatory={}, czlonkowie={}, zapytania=[]))
    nastepny = date(2027, 3, 11)
    assert zbiorcze.do_sprawdzenia(conn, nastepny) == numery

    wynik = _uzupelnij(
        conn,
        _api(
            identyfikatory={nr: [IDENTYFIKATOR] for nr in numery},
            czlonkowie={IDENTYFIKATOR: numery},
            zapytania=[],
        ),
        dzisiaj=nastepny,
    )
    assert wynik.sprawdzone == 3
    assert wynik.z_identyfikatorem == 3
    assert zbiorcze.do_sprawdzenia(conn, date(2027, 3, 12)) == []


def test_do_sprawdzenia_pomija_fakture_starsza_niz_90_dni_i_objeta_identyfikatorem(conn):
    # 90 dni przed 10.03.2027 to 10.12.2026 (granica wlicza się), 91 dni to 09.12.2026.
    faktury = [("GRANICA-90", "2026-12-10"), ("STARA-91", "2026-12-09"), ("Z-IDENTYFIKATOREM", "2027-03-02")]
    for nr, data in faktury:
        _zasiej(conn, nr)
        conn.execute(
            "UPDATE faktura_zakupu SET data_wystawienia = ?, zbiorcze_sprawdzono = '2027-03-09' WHERE nr_ksef = ?",
            (data, nr),
        )
    conn.execute(
        "INSERT INTO ksef_identyfikator_zbiorczy (identyfikator, nr_ksef) VALUES (?, ?)",
        (IDENTYFIKATOR, "Z-IDENTYFIKATOREM"),
    )
    conn.commit()

    assert zbiorcze.do_sprawdzenia(conn, DZIS) == ["GRANICA-90"]


def test_bez_faktur_do_sprawdzenia_nie_loguje_sie_w_ksef(cfg, kontekst, monkeypatch, conn):
    """Pusta lista do sprawdzenia kończy się przed uwierzytelnieniem: pobranie bez nowych faktur nie loguje się
    drugi raz i nie ma czego raportować."""
    monkeypatch.setattr(uslugi_ksef, "_dzisiaj", lambda: DZIS)

    def nie_loguj(*_args, **_kwargs):
        raise AssertionError("bez faktur do sprawdzenia nie ma logowania do KSeF")

    monkeypatch.setattr(uslugi_ksef.ksef_auth, "uwierzytelnij", nie_loguj)
    with httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(500))) as http:
        wynik = uslugi_ksef.uzupelnij_zbiorcze(cfg, conn, kontekst=kontekst, srodowisko="test", http=http)
    assert wynik.bledy == []
    assert wynik.sprawdzone == 0


@pytest.mark.parametrize(
    ("blad", "fragment"),
    [
        (KsefError("KSeF odrzucił logowanie: HTTP 401", kod="ksef.auth"), "HTTP 401"),
        (httpx.ConnectError("brak połączenia z KSeF"), "brak połączenia z KSeF"),
    ],
    ids=["ksef", "httpx"],
)
def test_odmowa_uwierzytelnienia_wraca_w_bledach_a_nie_wyjatkiem(conn, cfg, kontekst, monkeypatch, blad, fragment):
    """Nieudane uwierzytelnienie przy sprawdzaniu identyfikatorów dopisuje błąd do wyniku. Pobranie już się
    udało, więc wyjątek z zadania po pobraniu nie może zrobić z tego błędu pobrania."""
    monkeypatch.setattr(uslugi_ksef, "_dzisiaj", lambda: DZIS)
    _zasiej(conn, "KSEF-1")

    def odmowa(*_args, **_kwargs):
        raise blad

    monkeypatch.setattr(uslugi_ksef.ksef_auth, "uwierzytelnij", odmowa)
    with httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(500))) as http:
        wynik = uslugi_ksef.uzupelnij_zbiorcze(cfg, conn, kontekst=kontekst, srodowisko="test", http=http)
    assert len(wynik.bledy) == 1
    assert fragment in wynik.bledy[0]
    assert wynik.sprawdzone == 0



@pytest.mark.parametrize("wariant", ["nadzbior", "podzbior"])
def test_identyfikator_o_innym_zestawie_nie_zostaje_przejety(conn, bez_logowania, wariant):
    """KSeF zna identyfikator dla pierwszej z naszych faktur, ale obejmuje on inny zestaw: z obcą fakturą albo bez
    jednej z naszych. Przejęcie go zapisałoby cudze faktury pod tym identyfikatorem, więc program wysyła POST i zapisuje
    nowy identyfikator. Przed poprawką (porównanie zestawu pominięte) drugi bieg przejmuje stary, bez POST-u, i asercja
    o nowym identyfikatorze oraz o POST-cie pada."""
    numery = _trzy_faktury(conn)
    czlonkowie_w_ksef = [*numery, "KSEF-OBCA"] if wariant == "nadzbior" else numery[:2]
    zapytania: list[str] = []

    def ksef(request: httpx.Request) -> httpx.Response:
        zapytania.append(f"{request.method} {request.url.path}")
        if request.method == "GET":
            return httpx.Response(
                200, json={"collectiveIdentifiers": [{"collectiveIdentifierNumber": IDENTYFIKATOR}]}
            )
        if request.url.path == "/collective-identifiers/invoices":
            return httpx.Response(
                200,
                json={
                    "invoices": [
                        {"collectiveIdentifierNumber": IDENTYFIKATOR, "ksefNumber": nr} for nr in czlonkowie_w_ksef
                    ]
                },
            )
        return httpx.Response(201, json={"collectiveIdentifierNumber": INNY_IDENTYFIKATOR})

    wynik = _generuj(conn, _id_faktur(conn), ksef)

    assert wynik.identyfikator == INNY_IDENTYFIKATOR
    assert zapytania.count("POST /collective-identifiers") == 1
    czlonkowie = conn.execute(
        "SELECT identyfikator FROM ksef_identyfikator_zbiorczy WHERE nr_ksef = ?", (numery[0],)
    ).fetchall()
    assert [w[0] for w in czlonkowie] == [INNY_IDENTYFIKATOR]
