"""`ksef.proba.otwarte_proby(conn, *, okres=None)` — filtr po okresie
rozliczeniowym.

`uslugi.rozliczenie.wysylki_miesiaca` budowała pozycję KSeF na ekranie
rozliczenia MIESIĄCA z `otwarte_proby(conn)` bez okresu — czyli właściciel
widział TAM wszystkie otwarte próby w całej bazie, nie tylko te, które
blokują oglądany miesiąc. `uslugi.rozliczenie` nie jest tego zadania: ten
plik sprawdza wyłącznie samą funkcję odczytu w `ksef.proba`/`uslugi.ksef`,
z naciskiem na dwie rzeczy, które są tu całą trudnością: PO KTÓREJ dacie
filtrować (faktury, nie próby) i co się dzieje z fakturą bez daty."""

from __future__ import annotations

import sqlite3

import pytest

from eliczydlo.core import db
from eliczydlo.ksef import proba as ksef_proba
from eliczydlo.uslugi import ksef as uslugi_ksef


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


def _faktura(
    conn: sqlite3.Connection,
    numer: str,
    nr_w_roku: int,
    *,
    data_wystawienia: str | None,
    rok: int = 2026,
) -> int:
    kursor = conn.execute(
        "INSERT INTO faktura_sprzedazy (numer, rok, nr_w_roku, data_wystawienia) "
        "VALUES (?, ?, ?, ?)",
        (numer, rok, nr_w_roku, data_wystawienia),
    )
    return int(kursor.lastrowid or 0)


def _otworz_probe(conn: sqlite3.Connection, faktura_id: int, *, srodowisko: str = "test") -> int:
    kursor = conn.execute(
        "INSERT INTO proba_wysylki_ksef (faktura_id, srodowisko, rozpoczeto_ts) "
        "VALUES (?, ?, '2026-08-20T10:00:00.000Z')",
        (faktura_id, srodowisko),
    )
    conn.commit()
    return int(kursor.lastrowid or 0)


def test_bez_okresu_zachowanie_jak_dotad_wszystkie_otwarte(conn):
    """Wymóg jawny zadania: bez `okres` — dokładnie jak przed
    zmianą. Dotychczasowi wołający nie muszą się zmieniać."""
    f_lipiec = _faktura(conn, "FV/2026/1", 1, data_wystawienia="2026-07-15")
    f_sierpien = _faktura(conn, "FV/2026/2", 2, data_wystawienia="2026-08-10")
    _otworz_probe(conn, f_lipiec)
    _otworz_probe(conn, f_sierpien)

    assert len(ksef_proba.otwarte_proby(conn)) == 2
    assert len(uslugi_ksef.otwarte_proby(conn)) == 2


def test_filtruje_po_dacie_wystawienia_faktury_nie_po_dacie_proby(conn):
    """Sedno zadania: filtr patrzy na `data_wystawienia` FAKTURY, a NIE
    na `rozpoczeto_ts` próby. Faktura wystawiona w lipcu, ale próba
    otwarta (np. spóźniona dosyłka) z datą '2026-08-20' — mimo to
    należy do lipca, nie do sierpnia."""
    f_lipiec = _faktura(conn, "FV/2026/1", 1, data_wystawienia="2026-07-15")
    _otworz_probe(conn, f_lipiec)  # rozpoczeto_ts = sierpień, faktura = lipiec

    assert [w["faktura_id"] for w in ksef_proba.otwarte_proby(conn, okres="2026-07")] == [f_lipiec]
    assert ksef_proba.otwarte_proby(conn, okres="2026-08") == []


def test_dwie_faktury_dwoch_miesiecy_filtr_rozdziela(conn):
    f_lipiec = _faktura(conn, "FV/2026/1", 1, data_wystawienia="2026-07-31")
    f_sierpien = _faktura(conn, "FV/2026/2", 2, data_wystawienia="2026-08-01")
    _otworz_probe(conn, f_lipiec)
    _otworz_probe(conn, f_sierpien)

    lipcowe = ksef_proba.otwarte_proby(conn, okres="2026-07")
    assert [w["faktura_id"] for w in lipcowe] == [f_lipiec]

    sierpniowe = ksef_proba.otwarte_proby(conn, okres="2026-08")
    assert [w["faktura_id"] for w in sierpniowe] == [f_sierpien]


def test_faktura_bez_daty_wystawienia_nalezy_do_kazdego_okresu(conn):
    """Wymóg jawny zadania: faktura bez daty wystawienia (kolumna
    nullable, migracja 0004) NALEŻY DO KAŻDEGO okresu, nigdy do żadnego
    — filtr nie ma prawa jej schować, bo to schowałoby blokadę, nie jej
    brak."""
    f_bez_daty = _faktura(conn, "FV/2026/1", 1, data_wystawienia=None)
    _otworz_probe(conn, f_bez_daty)

    assert [w["faktura_id"] for w in ksef_proba.otwarte_proby(conn, okres="2026-01")] == [
        f_bez_daty
    ]
    assert [w["faktura_id"] for w in ksef_proba.otwarte_proby(conn, okres="2026-12")] == [
        f_bez_daty
    ]


def test_faktura_bez_daty_nie_znika_obok_faktury_z_data_innego_miesiaca(conn):
    """Ten sam przypadek co wyżej, ale w towarzystwie faktury Z datą
    innego miesiąca — filtr ma pokazać OBIE, nie tylko tę bez daty."""
    f_bez_daty = _faktura(conn, "FV/2026/1", 1, data_wystawienia=None)
    f_wrzesien = _faktura(conn, "FV/2026/2", 2, data_wystawienia="2026-09-01")
    _otworz_probe(conn, f_bez_daty)
    _otworz_probe(conn, f_wrzesien)

    lipcowe = {w["faktura_id"] for w in ksef_proba.otwarte_proby(conn, okres="2026-07")}
    assert lipcowe == {f_bez_daty}

    wrzesniowe = {w["faktura_id"] for w in ksef_proba.otwarte_proby(conn, okres="2026-09")}
    assert wrzesniowe == {f_bez_daty, f_wrzesien}


def test_rozstrzygnieta_proba_nie_wchodzi_niezaleznie_od_okresu(conn):
    """`okres` zawęża, nie ROZSZERZA — próba już rozstrzygnięta
    (`zakonczono_ts` ustawione) zostaje poza wynikiem tak samo jak bez
    filtra."""
    f = _faktura(conn, "FV/2026/1", 1, data_wystawienia="2026-07-15")
    proba_id = _otworz_probe(conn, f)
    conn.execute(
        "UPDATE proba_wysylki_ksef SET zakonczono_ts = '2026-07-16T08:00:00.000Z', "
        "wynik = 'przyjeta' WHERE id = ?",
        (proba_id,),
    )
    conn.commit()

    assert ksef_proba.otwarte_proby(conn, okres="2026-07") == []


def test_uslugi_ksef_przekazuje_okres_dalej(conn):
    """`uslugi.ksef.otwarte_proby` to cienka brama nad `ksef.proba` —
    `okres` musi przejść przez nią bez zmiany zachowania."""
    f_lipiec = _faktura(conn, "FV/2026/1", 1, data_wystawienia="2026-07-15")
    f_sierpien = _faktura(conn, "FV/2026/2", 2, data_wystawienia="2026-08-10")
    _otworz_probe(conn, f_lipiec)
    _otworz_probe(conn, f_sierpien)

    assert [w["faktura_id"] for w in uslugi_ksef.otwarte_proby(conn, okres="2026-07")] == [
        f_lipiec
    ]
