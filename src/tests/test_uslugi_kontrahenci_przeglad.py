"""Testy dwóch funkcji przeglądu kontrahentów (`uslugi.
kontrahenci.liczniki_bialej_listy` i `.wiersze_kontrahentow`) — obie
czytają wyłącznie `weryfikacja_rachunku` / `faktura_zakupu` /
`kontrahenci_cache`, nic nie mutują.

Trzy rzeczy, którym te testy dają dowód:
1. `historia_weryfikacji_rachunku` ma własne testy — tu nie jest
   testowana ponownie.
2. `liczniki_bialej_listy` — sygnatura
   (`(conn, *, okres) -> tuple[int, int, int]`), trzy kubełki
   `sprawdzone / ostrzeżenie / niesprawdzone`.
3. `wiersze_kontrahentow` — nowa funkcja zbiorcza, „brak wiedzy" dla
   nigdy niesprawdzonego kontrahenta wyrażone PUSTĄ krotką rachunków,
   nigdy zerem ani zgadniętym stanem."""

from __future__ import annotations

import sqlite3

import pytest

from eliczydlo.core import db
from eliczydlo.kontrahenci import cache as kontrahenci_cache
from eliczydlo.uslugi import kontrahenci as uslugi_kontrahenci
from tests.conftest import NIP_TESTOWY, oznacz_podmiot

_NIP_A = "1111111111"
_NIP_B = "2222222222"
_RACHUNEK_A = "PL61109010140000071219812874"
_RACHUNEK_B = "PL02109010140000071219812999"


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


def _zasiej_fakture_zakupu(
    conn: sqlite3.Connection, brutto: str, *, numer: str, data_wystawienia: str
) -> int:
    cur = conn.execute(
        """
        INSERT INTO faktura_zakupu
            (nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa,
             nabywca_nip, data_wystawienia, data_przyjecia_ksef,
             data_nadania_numeru, data_trwalego_zapisu, waluta,
             netto, vat, brutto,
             sciezka_xml, hash_sha256_ksef, status_walidacji_xsd)
        VALUES (?, ?, ?, 'Dostawca sp. z o.o.', ?, ?,
                '2026-08-20T10:00:00Z', '2026-08-20T10:00:00Z',
                '2026-08-20T10:00:00Z', 'PLN', ?, '0.00', ?,
                'x.xml', 'hash', 'ok')
        """,
        (
            f"KSEF-{numer}",
            numer,
            _NIP_A,
            NIP_TESTOWY,
            data_wystawienia,
            brutto,
            brutto,
        ),
    )
    conn.commit()
    return int(cur.lastrowid)


def _zapisz_weryfikacje(
    conn: sqlite3.Connection,
    *,
    nip: str,
    rachunek: str,
    data_sprawdzenia: str,
    przypisany,
    faktura_zakupu_id: int | None = None,
):
    conn.execute(
        "INSERT INTO weryfikacja_rachunku "
        "(nip, rachunek, rachunek_znormalizowany, data_sprawdzenia, "
        " przypisany, faktura_zakupu_id) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (
            nip,
            rachunek,
            "".join(z for z in rachunek if z.isdigit()),
            data_sprawdzenia,
            przypisany,
            faktura_zakupu_id,
        ),
    )
    conn.commit()


# --- liczniki_bialej_listy -------------------------------------------------


def test_liczniki_pusta_baza_zwraca_zera(conn):
    assert uslugi_kontrahenci.liczniki_bialej_listy(conn, okres="2026-08") == (0, 0, 0)


def test_liczniki_faktura_ponizej_progu_nie_liczy_sie(conn):
    _zasiej_fakture_zakupu(
        conn, "100.00", numer="FZ/1", data_wystawienia="2026-08-05"
    )
    assert uslugi_kontrahenci.liczniki_bialej_listy(conn, okres="2026-08") == (0, 0, 0)


def test_liczniki_pozytywne_sprawdzenie_to_sprawdzone(conn):
    fid = _zasiej_fakture_zakupu(
        conn, "20000.00", numer="FZ/1", data_wystawienia="2026-08-05"
    )
    _zapisz_weryfikacje(
        conn,
        nip=_NIP_A,
        rachunek=_RACHUNEK_A,
        data_sprawdzenia="2026-08-05",
        przypisany=1,
        faktura_zakupu_id=fid,
    )
    assert uslugi_kontrahenci.liczniki_bialej_listy(conn, okres="2026-08") == (1, 0, 0)


def test_liczniki_negatywne_sprawdzenie_to_ostrzezenie(conn):
    fid = _zasiej_fakture_zakupu(
        conn, "20000.00", numer="FZ/1", data_wystawienia="2026-08-05"
    )
    _zapisz_weryfikacje(
        conn,
        nip=_NIP_A,
        rachunek=_RACHUNEK_A,
        data_sprawdzenia="2026-08-05",
        przypisany=0,
        faktura_zakupu_id=fid,
    )
    assert uslugi_kontrahenci.liczniki_bialej_listy(conn, okres="2026-08") == (0, 1, 0)


def test_liczniki_brak_sprawdzenia_to_niesprawdzone(conn):
    _zasiej_fakture_zakupu(
        conn, "20000.00", numer="FZ/1", data_wystawienia="2026-08-05"
    )
    assert uslugi_kontrahenci.liczniki_bialej_listy(conn, okres="2026-08") == (0, 0, 1)


def test_liczniki_awaria_zapytania_to_niesprawdzone_nie_ostrzezenie(conn):
    """`przypisany IS NULL` (awaria sieci/API, migracja 0018) nie wolno
    mylić z odmową — ten sam trzeci stan co `uslugi.bank.
    wiersze_rachunkow`."""
    fid = _zasiej_fakture_zakupu(
        conn, "20000.00", numer="FZ/1", data_wystawienia="2026-08-05"
    )
    _zapisz_weryfikacje(
        conn,
        nip=_NIP_A,
        rachunek=_RACHUNEK_A,
        data_sprawdzenia="2026-08-05",
        przypisany=None,
        faktura_zakupu_id=fid,
    )
    assert uslugi_kontrahenci.liczniki_bialej_listy(conn, okres="2026-08") == (0, 0, 1)


def test_liczniki_filtruje_do_okresu(conn):
    fid_sierpien = _zasiej_fakture_zakupu(
        conn, "20000.00", numer="FZ/1", data_wystawienia="2026-08-05"
    )
    _zasiej_fakture_zakupu(
        conn, "20000.00", numer="FZ/2", data_wystawienia="2026-07-05"
    )
    _zapisz_weryfikacje(
        conn,
        nip=_NIP_A,
        rachunek=_RACHUNEK_A,
        data_sprawdzenia="2026-08-05",
        przypisany=1,
        faktura_zakupu_id=fid_sierpien,
    )

    assert uslugi_kontrahenci.liczniki_bialej_listy(conn, okres="2026-08") == (1, 0, 0)
    assert uslugi_kontrahenci.liczniki_bialej_listy(conn, okres="2026-07") == (0, 0, 1)


def test_liczniki_pozytywne_i_negatywne_probe_tej_samej_faktury_liczy_jako_sprawdzone(
    conn,
):
    """Historia zmienności: najpierw odmowa, potem (po korekcie danych
    w wykazie MF) pozytywne sprawdzenie tej samej faktury — licznik ma
    liczyć fakturę raz, w kubełku `sprawdzone`, nie w obu naraz."""
    fid = _zasiej_fakture_zakupu(
        conn, "20000.00", numer="FZ/1", data_wystawienia="2026-08-05"
    )
    _zapisz_weryfikacje(
        conn,
        nip=_NIP_A,
        rachunek=_RACHUNEK_A,
        data_sprawdzenia="2026-08-01",
        przypisany=0,
        faktura_zakupu_id=fid,
    )
    _zapisz_weryfikacje(
        conn,
        nip=_NIP_A,
        rachunek=_RACHUNEK_A,
        data_sprawdzenia="2026-08-05",
        przypisany=1,
        faktura_zakupu_id=fid,
    )
    assert uslugi_kontrahenci.liczniki_bialej_listy(conn, okres="2026-08") == (1, 0, 0)


# --- wiersze_kontrahentow ---------------------------------------------------


def test_wiersze_kontrahentow_pusta_kartoteka_zwraca_puste(conn):
    assert uslugi_kontrahenci.wiersze_kontrahentow(conn) == ()


def test_wiersze_kontrahentow_nigdy_niesprawdzany_ma_puste_rachunki(conn):
    """Kontrahent w kartotece (`kontrahenci_cache`), ale bez ani
    jednego sprawdzenia rachunku — to BRAK WIEDZY, nie stan
    negatywny ani zero. Wyraża się to pustą krotką `rachunki`."""
    kontrahenci_cache.zapisz(
        conn, nip=_NIP_A, nazwa="Dostawca sp. z o.o.", adres="ul. Testowa 1"
    )

    (wiersz,) = uslugi_kontrahenci.wiersze_kontrahentow(conn)
    assert wiersz.nip == _NIP_A
    assert wiersz.nazwa == "Dostawca sp. z o.o."
    assert wiersz.rachunki == ()


def test_wiersze_kontrahentow_pokazuje_najswiezszy_stan_rachunku(conn):
    kontrahenci_cache.zapisz(
        conn, nip=_NIP_A, nazwa="Dostawca sp. z o.o.", adres="ul. Testowa 1"
    )
    _zapisz_weryfikacje(
        conn, nip=_NIP_A, rachunek=_RACHUNEK_A,
        data_sprawdzenia="2026-08-01", przypisany=0,
    )
    _zapisz_weryfikacje(
        conn, nip=_NIP_A, rachunek=_RACHUNEK_A,
        data_sprawdzenia="2026-08-20", przypisany=1,
    )

    (wiersz,) = uslugi_kontrahenci.wiersze_kontrahentow(conn)
    (rachunek,) = wiersz.rachunki
    assert rachunek.rachunek == _RACHUNEK_A
    assert rachunek.stan == "zweryfikowany"
    assert rachunek.data_sprawdzenia == "2026-08-20"


def test_wiersze_kontrahentow_awaria_ma_date_ale_stan_niesprawdzony(conn):
    """Nieudana próba (`przypisany IS NULL`) NADAL ustawia
    `data_sprawdzenia` — próba się odbyła, tylko wynik jest nieznany.
    To inny przypadek niż zero sprawdzeń w ogóle (data=`None` nie
    występuje tu wcale — brak wiersza to jedyny sposób wyrażenia
    „nigdy nie próbowano")."""
    kontrahenci_cache.zapisz(
        conn, nip=_NIP_A, nazwa="Dostawca sp. z o.o.", adres="ul. Testowa 1"
    )
    _zapisz_weryfikacje(
        conn, nip=_NIP_A, rachunek=_RACHUNEK_A,
        data_sprawdzenia="2026-08-20", przypisany=None,
    )

    (wiersz,) = uslugi_kontrahenci.wiersze_kontrahentow(conn)
    (rachunek,) = wiersz.rachunki
    assert rachunek.stan == "niesprawdzony"
    assert rachunek.data_sprawdzenia == "2026-08-20"


def test_wiersze_kontrahentow_awaria_nie_zaslania_wczesniejszej_odmowy(conn):
    """Odmowa z 10.01.2027 (`przypisany` 0), potem nieudane sprawdzenie z 11.01.2027 (`przypisany` NULL) dla tej samej
    pary. Awaria nie jest odpowiedzią wykazu, więc najnowsza odpowiedź to odmowa: stan `poza_weryfikacja`, data
    2027-01-10. Przed poprawką najnowszy wiersz (awaria) dawał stan `niesprawdzony` z datą 2027-01-11."""
    kontrahenci_cache.zapisz(conn, nip=_NIP_A, nazwa="Dostawca sp. z o.o.", adres="ul. Testowa 1")
    _zapisz_weryfikacje(
        conn, nip=_NIP_A, rachunek=_RACHUNEK_A,
        data_sprawdzenia="2027-01-10", przypisany=0,
    )
    _zapisz_weryfikacje(
        conn, nip=_NIP_A, rachunek=_RACHUNEK_A,
        data_sprawdzenia="2027-01-11", przypisany=None,
    )

    (wiersz,) = uslugi_kontrahenci.wiersze_kontrahentow(conn)
    (rachunek,) = wiersz.rachunki
    assert (rachunek.stan, rachunek.data_sprawdzenia) == ("poza_weryfikacja", "2027-01-10")


def test_wiersze_kontrahentow_grupuje_wiele_rachunkow_jednego_kontrahenta(conn):
    kontrahenci_cache.zapisz(
        conn, nip=_NIP_A, nazwa="Dostawca sp. z o.o.", adres="ul. Testowa 1"
    )
    _zapisz_weryfikacje(
        conn, nip=_NIP_A, rachunek=_RACHUNEK_A,
        data_sprawdzenia="2026-08-01", przypisany=1,
    )
    _zapisz_weryfikacje(
        conn, nip=_NIP_A, rachunek=_RACHUNEK_B,
        data_sprawdzenia="2026-08-02", przypisany=0,
    )

    (wiersz,) = uslugi_kontrahenci.wiersze_kontrahentow(conn)
    stany = {r.rachunek: r.stan for r in wiersz.rachunki}
    assert stany == {_RACHUNEK_A: "zweryfikowany", _RACHUNEK_B: "poza_weryfikacja"}


def test_wiersze_kontrahentow_nie_miesza_rachunkow_roznych_kontrahentow(conn):
    kontrahenci_cache.zapisz(
        conn, nip=_NIP_A, nazwa="Dostawca A", adres="ul. Testowa 1"
    )
    kontrahenci_cache.zapisz(
        conn, nip=_NIP_B, nazwa="Dostawca B", adres="ul. Testowa 2"
    )
    _zapisz_weryfikacje(
        conn, nip=_NIP_A, rachunek=_RACHUNEK_A,
        data_sprawdzenia="2026-08-01", przypisany=1,
    )

    wiersze = {w.nip: w for w in uslugi_kontrahenci.wiersze_kontrahentow(conn)}
    assert len(wiersze[_NIP_A].rachunki) == 1
    assert wiersze[_NIP_B].rachunki == ()


def test_wiersze_kontrahentow_pokazuja_rachunek_sprawdzony_spoza_kartoteki(conn):
    """Rachunek sprawdzony przy fakturze, której NIP nie ma w kartotece, dostaje wiersz bez nazwy. Bez tego
    potwierdzony rachunek znika z ekranu, a w tej samej sekcji nie ma wiersza, z którego da się otworzyć historię."""
    conn.execute(
        "INSERT INTO weryfikacja_rachunku (nip, rachunek, rachunek_znormalizowany, data_sprawdzenia, przypisany, "
        "request_id) VALUES ('1111111111', '61 1090 1014 0000 0712 1981 2874', '61109010140000071219812874', "
        "'2026-08-20', 1, 'MF-SPOZA-KARTOTEKI')"
    )
    conn.commit()

    (wiersz,) = uslugi_kontrahenci.wiersze_kontrahentow(conn)
    (rachunek,) = wiersz.rachunki

    assert (wiersz.nip, wiersz.nazwa) == ("1111111111", None)
    assert (rachunek.rachunek, rachunek.stan, rachunek.data_sprawdzenia) == (
        "61 1090 1014 0000 0712 1981 2874",
        "zweryfikowany",
        "2026-08-20",
    )
