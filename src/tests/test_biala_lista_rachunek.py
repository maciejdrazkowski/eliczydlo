"""Sprawdzenie rachunku w wykazie MF przy zapłacie powyżej 15 000 zł.

Stawka jest realna: zapłata na rachunek spoza wykazu wyklucza wydatek z
kosztów uzyskania przychodu (art. 22p ust. 1 ustawy o PIT), czyli
zamienia się w podatek do dopłaty liczony od pełnej kwoty faktury.
Ratunkiem jest zawiadomienie ZAW-NR w ciągu 7 dni od zlecenia przelewu.

Testy nie dotykają prawdziwego API — `httpx.MockTransport` odgrywa
odpowiedzi Ministerstwa Finansów, w tym te niewygodne: odmowną,
nieznaną i awarię sieci."""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import httpx
import pytest

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.kontrahenci.bialalista import sprawdz_rachunek
from eliczydlo.podatki import rejestr_regul
from eliczydlo.uslugi import kontrahenci as uslugi_kontrahenci
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot

_NIP_DOSTAWCY = "1111111111"
_RACHUNEK = "PL 61 1090 1014 0000 0712 1981 2874"
_RACHUNEK_CYFRY = "61109010140000071219812874"
_REQUEST_ID = "MF-ZAPYTANIE-0001"


def _mock(odpowiedz: str, zapytania: list[httpx.Request] | None = None):
    def handler(request: httpx.Request) -> httpx.Response:
        if zapytania is not None:
            zapytania.append(request)
        assert _RACHUNEK_CYFRY in request.url.path, (
            "numer rachunku ma iść do API bez spacji i bez przedrostka PL"
        )
        return httpx.Response(
            200,
            json={
                "result": {
                    "accountAssigned": odpowiedz,
                    "requestId": _REQUEST_ID,
                    "requestDateTime": "27-08-2026 09:15:00",
                }
            },
        )

    return httpx.MockTransport(handler)


def _mock_awaria():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("brak łączności z wykazpodatnikowvat.mf.gov.pl", request=request)

    return httpx.MockTransport(handler)


@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def cfg(tmp_path: Path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": NIP_TESTOWY, "nazwa": "Testowa"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {"biezace": "biezace", "eksport": "eksport"},
        },
    )


def test_prog_to_15000_zlotych():
    """Wartość z ustawy, nie z wyczucia — gdyby ktoś ją kiedyś zmienił
    „na okrągło", ten test o tym powie."""
    assert rejestr_regul.wartosc(rejestr_regul.PRAWO_PRZEDS_PROG_TRANSAKCJI, date(2026, 12, 15)) == Decimal("15000")


def test_sprawdzenie_rachunku_idzie_na_dzien_wystawienia_w_parametrze_date():
    # Ręcznie: dzień 27.08.2026. Ścieżka to /api/check/nip/<nip>/bank-account/<26 cyfr rachunku> z parametrem
    # date=2026-08-27. Zgubiony albo podmieniony parametr daje błąd w tym teście, nie tylko w ścieżce.
    zapytania: list[httpx.Request] = []
    with httpx.Client(transport=_mock("TAK", zapytania)) as client:
        sprawdz_rachunek(_NIP_DOSTAWCY, _RACHUNEK, date(2026, 8, 27), client=client)
    assert [r.url.path for r in zapytania] == [
        f"/api/check/nip/{_NIP_DOSTAWCY}/bank-account/{_RACHUNEK_CYFRY}"
    ]
    assert zapytania[0].url.params["date"] == "2026-08-27"


def test_rachunek_w_wykazie_pozwala_zaplacic():
    with httpx.Client(transport=_mock("TAK")) as client:
        wynik = sprawdz_rachunek(
            _NIP_DOSTAWCY, _RACHUNEK, date(2026, 8, 27), client=client
        )

    assert wynik.przypisany is True
    assert wynik.wolno_placic is True
    assert wynik.request_id == _REQUEST_ID
    assert "figuruje w wykazie" in wynik.komunikat


def test_rachunek_spoza_wykazu_prowadzi_przez_zaw_nr():
    """Komunikat musi dawać wykonalny krok. Sama informacja „nie ma go w
    wykazie" zostawia właściciela z fakturą do zapłacenia i bez decyzji."""
    with httpx.Client(transport=_mock("NIE")) as client:
        wynik = sprawdz_rachunek(
            _NIP_DOSTAWCY, _RACHUNEK, date(2026, 8, 27), client=client
        )

    assert wynik.przypisany is False
    assert wynik.wolno_placic is False
    tresc = wynik.komunikat
    assert "ZAW-NR" in tresc
    assert "7 dni" in tresc
    assert "art. 22p" in tresc
    assert _REQUEST_ID in tresc


def test_nieznana_odpowiedz_api_nie_jest_zgoda_na_zaplate():
    """Domyślne „tak" przy nierozpoznanej odpowiedzi kosztowałoby
    podatek. Każda wartość inna niż TAK znaczy: nie płać bez ZAW-NR."""
    with httpx.Client(transport=_mock("NIEZNANE")) as client:
        wynik = sprawdz_rachunek(
            _NIP_DOSTAWCY, _RACHUNEK, date(2026, 8, 27), client=client
        )
    assert wynik.wolno_placic is False


def test_awaria_sieci_to_nie_to_samo_co_odmowa():
    """Trzeci stan istnieje po to, żeby dało się je rozróżnić: awaria
    wymaga ponowienia, odmowa — decyzji o ZAW-NR."""
    with httpx.Client(transport=_mock_awaria()) as client:
        wynik = sprawdz_rachunek(
            _NIP_DOSTAWCY, _RACHUNEK, date(2026, 8, 27), client=client
        )

    assert wynik.przypisany is None
    assert wynik.wolno_placic is False
    assert "NIE UDAŁO SIĘ" in wynik.komunikat
    assert "ZAW-NR" not in wynik.komunikat, (
        "przy awarii sieci ZAW-NR jest przedwczesne — najpierw trzeba "
        "wiedzieć, czy rachunek jest w wykazie"
    )


def test_dowod_sprawdzenia_zostaje_w_bazie(conn, cfg):
    """Za rok jedynym dowodem należytej staranności będzie `request_id`
    z zapisaną datą — nie pamięć właściciela."""
    with httpx.Client(transport=_mock("TAK")) as client:
        uslugi_kontrahenci.sprawdz_rachunek_i_zapisz(
            cfg,
            conn,
            _NIP_DOSTAWCY,
            _RACHUNEK,
            na_dzien=date(2026, 8, 27),
            kwota=Decimal("18450.00"),
            client=client,
            kontekst=kontekst_testowy("kontrahenci sprawdź rachunek"),
        )

    conn.row_factory = sqlite3.Row
    wiersz = conn.execute("SELECT * FROM weryfikacja_rachunku").fetchone()
    assert wiersz["request_id"] == _REQUEST_ID
    assert wiersz["rachunek_znormalizowany"] == _RACHUNEK_CYFRY
    assert wiersz["rachunek"] == _RACHUNEK, "zapisany też numer tak, jak podał człowiek"
    assert wiersz["przypisany"] == 1
    assert wiersz["data_sprawdzenia"] == "2026-08-27"
    assert wiersz["kwota_transakcji"] == "18450.00"


def test_odmowa_i_awaria_tez_zostawiaja_slad(conn, cfg):
    """Historia sprawdzeń ma pokazywać, co program naprawdę wiedział w
    dniu przelewu — także wtedy, gdy wiedział źle albo nic."""
    with httpx.Client(transport=_mock("NIE")) as client:
        uslugi_kontrahenci.sprawdz_rachunek_i_zapisz(
            cfg, conn, _NIP_DOSTAWCY, _RACHUNEK,
            na_dzien=date(2026, 8, 27), client=client,
            kontekst=kontekst_testowy("odmowa"),
        )
    with httpx.Client(transport=_mock_awaria()) as client:
        uslugi_kontrahenci.sprawdz_rachunek_i_zapisz(
            cfg, conn, _NIP_DOSTAWCY, _RACHUNEK,
            na_dzien=date(2026, 8, 28), client=client,
            kontekst=kontekst_testowy("awaria"),
        )

    conn.row_factory = sqlite3.Row
    wiersze = conn.execute(
        "SELECT przypisany, blad FROM weryfikacja_rachunku ORDER BY id"
    ).fetchall()
    assert [w["przypisany"] for w in wiersze] == [0, None]
    assert wiersze[1]["blad"]


def _zasiej_fakture_zakupu(conn, brutto: str, numer: str = "FZ/1") -> int:
    cur = conn.execute(
        """
        INSERT INTO faktura_zakupu
            (nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa,
             nabywca_nip, data_wystawienia, data_przyjecia_ksef,
             data_nadania_numeru, data_trwalego_zapisu, waluta,
             netto, vat, brutto,
             sciezka_xml, hash_sha256_ksef, status_walidacji_xsd)
        VALUES (?, ?, ?, 'Dostawca sp. z o.o.', ?, '2026-08-20',
                '2026-08-20T10:00:00Z', '2026-08-20T10:00:00Z',
                '2026-08-20T10:00:00Z', 'PLN', ?, '0.00', ?,
                'x.xml', 'hash', 'ok')
        """,
        (
            f"KSEF-{numer}",
            numer,
            _NIP_DOSTAWCY,
            NIP_TESTOWY,
            brutto,
            brutto,
        ),
    )
    conn.commit()
    return int(cur.lastrowid)


def test_lista_faktur_do_sprawdzenia_pilnuje_progu(conn):
    duza = _zasiej_fakture_zakupu(conn, "18450.00", "FZ/1")
    _zasiej_fakture_zakupu(conn, "14999.99", "FZ/2")

    do_sprawdzenia = uslugi_kontrahenci.faktury_wymagajace_sprawdzenia(conn)
    assert [f.faktura_zakupu_id for f in do_sprawdzenia] == [duza]
    assert do_sprawdzenia[0].brutto == Decimal("18450.00")


def test_rowno_prog_nie_wymaga_sprawdzenia(conn):
    """Ustawa mówi o transakcji „przekraczającej 15 000 zł" (art. 22p
    ust. 1 ustawy o PIT, art. 19 Prawa przedsiębiorców): faktura równo na
    15 000 zł progu nie przekracza, więc na listę do sprawdzenia nie
    trafia."""
    _zasiej_fakture_zakupu(conn, "15000.00", "FZ/3")
    assert uslugi_kontrahenci.faktury_wymagajace_sprawdzenia(conn) == []


def test_pozytywne_sprawdzenie_zdejmuje_fakture_z_listy(conn, cfg):
    faktura_id = _zasiej_fakture_zakupu(conn, "18450.00", "FZ/1")

    with httpx.Client(transport=_mock("TAK")) as client:
        uslugi_kontrahenci.sprawdz_rachunek_i_zapisz(
            cfg, conn, _NIP_DOSTAWCY, _RACHUNEK,
            na_dzien=date(2026, 8, 27), faktura_zakupu_id=faktura_id,
            client=client, kontekst=kontekst_testowy("sprawdzenie"),
        )

    assert uslugi_kontrahenci.faktury_wymagajace_sprawdzenia(conn) == []


def test_odmowa_nie_zdejmuje_faktury_z_listy(conn, cfg):
    """Sprawdzenie zakończone „nie ma go w wykazie" jest powodem, żeby o
    fakturze pamiętać — nie żeby ją odhaczyć."""
    faktura_id = _zasiej_fakture_zakupu(conn, "18450.00", "FZ/1")

    with httpx.Client(transport=_mock("NIE")) as client:
        uslugi_kontrahenci.sprawdz_rachunek_i_zapisz(
            cfg, conn, _NIP_DOSTAWCY, _RACHUNEK,
            na_dzien=date(2026, 8, 27), faktura_zakupu_id=faktura_id,
            client=client, kontekst=kontekst_testowy("odmowa"),
        )

    assert [
        f.faktura_zakupu_id
        for f in uslugi_kontrahenci.faktury_wymagajace_sprawdzenia(conn)
    ] == [faktura_id]


def _zasiej_zakup_walutowy(conn, *, nip: str | None, brutto: str, numer: str) -> None:
    # `nr_ksef` jest NOT NULL i UNIQUE (migracja 0002), więc zakup bez KSeF dostaje własny identyfikator importu.
    conn.execute(
        """
        INSERT INTO faktura_zakupu
            (nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa,
             nabywca_nip, data_wystawienia, data_przyjecia_ksef,
             data_nadania_numeru, data_trwalego_zapisu, waluta,
             netto, vat, brutto,
             sciezka_xml, hash_sha256_ksef, status_walidacji_xsd)
        VALUES (?, ?, ?, 'Dostawca zagraniczny', ?, '2026-08-20',
                '2026-08-20T10:00:00Z', '2026-08-20T10:00:00Z',
                '2026-08-20T10:00:00Z', 'EUR', ?, '0.00', ?,
                'x.xml', 'hash', 'ok')
        """,
        (f"IMPORT-{numer}", numer, nip, NIP_TESTOWY, brutto, brutto),
    )
    conn.commit()


def test_zagraniczny_dostawca_bez_nip_nie_wchodzi_na_liste(conn):
    """Faktura z UE na 20 000 EUR bez polskiego NIP. Wykaz MF nie ma jej rachunku, a naprawa
    `sprawdz-rachunek --nip None` nie da się wykonać, więc pozycja wisiałaby na stałe."""
    _zasiej_zakup_walutowy(conn, nip=None, brutto="20000.00", numer="FZ/UE")

    assert uslugi_kontrahenci.faktury_wymagajace_sprawdzenia(conn) == []


def test_pozycja_bialej_listy_podaje_walute_faktury_nie_zlote(conn):
    """Polski dostawca, 10 000 EUR, bez kursu w bazie: lista nie wie, czy próg przekracza, więc faktura
    zostaje (program nie zgaduje). Tekst pozycji ma kwotę w euro, nie w złotych."""
    from eliczydlo.uslugi import skrzynka

    _zasiej_zakup_walutowy(conn, nip=_NIP_DOSTAWCY, brutto="10000.00", numer="FZ/EUR")

    (faktura,) = uslugi_kontrahenci.faktury_wymagajace_sprawdzenia(conn)
    assert faktura.waluta == "EUR"
    (pozycja,) = skrzynka._pozycje_bialej_listy(conn)
    assert pozycja.tytul == "Zapłata 10000,00 EUR — rachunek dostawcy niesprawdzony na białej liście"
