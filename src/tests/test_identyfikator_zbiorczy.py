"""Identyfikator zbiorczy KSeF przy przelewie za kilka faktur (art. 108g ust. 1 ustawy o VAT).

Testy nie dotykają prawdziwego API: `httpx.MockTransport` odgrywa odpowiedzi KSeF
(`GET /collective-identifiers/ksef/{ksefNumber}`, `POST /collective-identifiers/invoices`).
Sprawdzany jest skutek w bazie (członkowie identyfikatora, dzień sprawdzenia, tytuł
przelewu), a nie sam wynik funkcji.

Wartości oczekiwane liczone ręcznie: identyfikator zbiorczy ma 35 znaków, a jego
członkowie to dokładnie te numery KSeF, które API zwróciło w odpowiedzi."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from eliczydlo.bank import przelew_zbiorczy
from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.ksef import zbiorcze
from eliczydlo.uslugi import kontrahenci as uslugi_kontrahenci
from tests.conftest import oznacz_podmiot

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


def _uzupelnij(conn, handler) -> zbiorcze.WynikZbiorczych:
    with httpx.Client(transport=httpx.MockTransport(handler)) as http:
        _, wynik = zbiorcze.uzupelnij(
            None,  # type: ignore[arg-type]  # konfiguracja nie jest używana przy atrapie tokenu
            conn,
            http=http,
            base_url="https://api.test",
            sesja=SESJA,  # type: ignore[arg-type]
            srodowisko="test",
            dzisiaj=DZIS,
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


def test_blad_api_zostaje_w_wyniku_i_nie_przerywa(conn):
    numery = _trzy_faktury(conn)

    def odmowa(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"status": 403, "title": "Brak uprawnień"})

    wynik = _uzupelnij(conn, odmowa)

    assert wynik.sprawdzone == 0
    assert len(wynik.bledy) == 1
    assert wynik.bledy[0].startswith("KSEF-1:")
    # Pierwsza odmowa przerywa pętlę, a niesprawdzone faktury zostają do ponownego sprawdzenia.
    nieopisane = conn.execute(
        "SELECT COUNT(*) FROM faktura_zakupu WHERE zbiorcze_sprawdzono IS NULL"
    ).fetchone()[0]
    assert nieopisane == len(numery)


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
