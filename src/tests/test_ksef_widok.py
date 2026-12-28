"""Testy `ksef.widok.faktury_zakupu_roku` — widok listy faktur zakupu dla
ekranu Faktury zakupu GUI."""

from __future__ import annotations

import csv
import io
import sqlite3
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.ksef import pull as ksef_pull
from eliczydlo.ksef import widok as ksef_widok
from eliczydlo.ksiegi import dziennik, model, osoba, plan_kont
from eliczydlo.ksiegi.dziennik import PozycjaDekretu


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


def _wstaw_fakture_zakupu(
    conn: sqlite3.Connection,
    *,
    nr_ksef: str,
    data_wystawienia: str,
    data_trwalego_zapisu: str,
    status_walidacji_xsd: str = "ok",
    status_ksiegowania: str = "niezaksiegowana",
) -> None:
    conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml,
            status_walidacji_xsd, status_ksiegowania
        ) VALUES (?, ?, '1112223344', 'Dostawca Testowy', '1122003017',
                  ?, ?, ?, ?, '1000.00', '230.00', '1230.00', 'PLN', 'x.xml', ?, ?)
        """,
        (
            nr_ksef,
            f"FV/{nr_ksef}",
            data_wystawienia,
            data_wystawienia,
            data_wystawienia,
            data_trwalego_zapisu,
            status_walidacji_xsd,
            status_ksiegowania,
        ),
    )
    conn.commit()


def _cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": "1122003017", "nazwa": "Firma Testowa sp. z o.o."},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {"biezace": "biezace"},
            "sekrety": {"zrodlo": "dpapi", "katalog": str(tmp_path / "sekrety")},
            "podatki": {"nip_pracodawcow": []},
        },
    )


def _status_w_csv(cfg: Konfiguracja, conn: sqlite3.Connection, nr_ksef: str) -> str:
    """Status księgowania faktury tak, jak trafia do pliku indeksu zakupów."""
    wiersze = csv.DictReader(io.StringIO(ksef_pull.csv_faktur_zakupu(cfg, conn).decode("utf-8")))
    return next(w["status_ksiegowania"] for w in wiersze if w["nr_ksef"] == nr_ksef)


def test_csv_zakupu_idzie_za_dekretem_i_storno(conn: sqlite3.Connection, tmp_path):
    """Spółka zadekretowała zakup, więc plik indeksu pokazuje `zaksiegowana`, jak lista zakupów. Po storno
    dekretu wraca `niezaksiegowana`. Przed poprawką plik czyta surową kolumnę `status_ksiegowania`, która
    po dekrecie nie zmienia się, więc pokazuje `niezaksiegowana`."""
    cfg = _cfg(tmp_path)
    model.otworz_okres(conn, nazwa="2026", data_od=date(2026, 1, 1), data_do=date(2026, 12, 31))
    osoba.ustal(conn, nazwa="Anna Testowa", od=date(2026, 1, 1))
    plan_kont.zasiej_plan_kont(conn, obowiazuje_od=date(2026, 1, 1))
    _wstaw_fakture_zakupu(
        conn, nr_ksef="KSEF-CSV", data_wystawienia="2026-08-01", data_trwalego_zapisu="2026-08-02"
    )
    faktura_id = conn.execute("SELECT id FROM faktura_zakupu WHERE nr_ksef = 'KSEF-CSV'").fetchone()[0]
    dokument_id = conn.execute(
        "INSERT INTO dokument (rodzaj, sciezka, zrodlo, encja_typ, encja_id) "
        "VALUES ('faktura_zakupu', 'x.xml', 'ksef', 'faktura_zakupu', ?)",
        (faktura_id,),
    ).lastrowid
    conn.commit()

    dekret_id = dziennik.zaksieguj(
        conn,
        data_operacji=date(2026, 8, 1),
        data_zaksiegowania=date(2026, 8, 1),
        opis="Faktura zakupu KSEF-CSV",
        pozycje=[
            PozycjaDekretu("402", "Wn", Decimal("1000.00")),
            PozycjaDekretu("222", "Wn", Decimal("230.00")),
            PozycjaDekretu("210", "Ma", Decimal("1230.00")),
        ],
        dokument_id=dokument_id,
    )
    assert _status_w_csv(cfg, conn, "KSEF-CSV") == "zaksiegowana"

    dziennik.stornuj_czerwonym(
        conn, dekret_id=dekret_id, data_zaksiegowania=date(2026, 8, 2), opis="Storno zakupu KSEF-CSV"
    )
    assert _status_w_csv(cfg, conn, "KSEF-CSV") == "niezaksiegowana"


def test_pusta_baza_zwraca_pusta_krotke(conn: sqlite3.Connection):
    assert ksef_widok.faktury_zakupu_roku(conn, 2026) == ()


def test_filtruje_po_roku_z_daty_wystawienia(conn: sqlite3.Connection):
    _wstaw_fakture_zakupu(
        conn, nr_ksef="KSEF-2026-1", data_wystawienia="2026-08-01", data_trwalego_zapisu="2026-08-02"
    )
    _wstaw_fakture_zakupu(
        conn, nr_ksef="KSEF-2025-1", data_wystawienia="2025-12-15", data_trwalego_zapisu="2025-12-16"
    )

    wiersze_2026 = ksef_widok.faktury_zakupu_roku(conn, 2026)
    assert len(wiersze_2026) == 1
    assert wiersze_2026[0].nr_ksef == "KSEF-2026-1"


def test_najnowsza_data_trwalego_zapisu_pierwsza(conn: sqlite3.Connection):
    _wstaw_fakture_zakupu(
        conn, nr_ksef="KSEF-A", data_wystawienia="2026-08-01", data_trwalego_zapisu="2026-08-01"
    )
    _wstaw_fakture_zakupu(
        conn, nr_ksef="KSEF-B", data_wystawienia="2026-08-05", data_trwalego_zapisu="2026-08-10"
    )

    wiersze = ksef_widok.faktury_zakupu_roku(conn, 2026)
    assert [w.nr_ksef for w in wiersze] == ["KSEF-B", "KSEF-A"]


def test_status_opis_kwarantanna_ma_pierwszenstwo(conn: sqlite3.Connection):
    _wstaw_fakture_zakupu(
        conn,
        nr_ksef="KSEF-BLAD",
        data_wystawienia="2026-08-01",
        data_trwalego_zapisu="2026-08-01",
        status_walidacji_xsd="blad",
        status_ksiegowania="niezaksiegowana",
    )
    wiersz = ksef_widok.faktury_zakupu_roku(conn, 2026)[0]
    assert "kwarantanna" in wiersz.status_opis
    assert wiersz.mozna_zaksiegowac is False


def test_status_opis_niezaksiegowana_i_zaksiegowana(conn: sqlite3.Connection):
    _wstaw_fakture_zakupu(
        conn,
        nr_ksef="KSEF-NOWA",
        data_wystawienia="2026-08-01",
        data_trwalego_zapisu="2026-08-01",
        status_walidacji_xsd="ok",
        status_ksiegowania="niezaksiegowana",
    )
    _wstaw_fakture_zakupu(
        conn,
        nr_ksef="KSEF-GOTOWA",
        data_wystawienia="2026-08-02",
        data_trwalego_zapisu="2026-08-02",
        status_walidacji_xsd="ok",
        status_ksiegowania="zaksiegowana",
    )

    wiersze = {w.nr_ksef: w for w in ksef_widok.faktury_zakupu_roku(conn, 2026)}
    # Plik `x.xml` nie istnieje, więc zakup nie ma dnia wykonania i lista to mówi zamiast zwykłego opisu.
    assert wiersze["KSEF-NOWA"].status_opis == "niezaksięgowana, bez daty wykonania: plik XML nie daje się odczytać"
    assert wiersze["KSEF-NOWA"].mozna_zaksiegowac is True
    assert wiersze["KSEF-GOTOWA"].status_opis == "zaksięgowana"
    assert wiersze["KSEF-GOTOWA"].mozna_zaksiegowac is False


def _pomin(conn: sqlite3.Connection, nr_ksef: str, powod: str) -> None:
    """Wprost do tabeli (migracja 0039), z pominięciem warstwy usług —
    ten plik mierzy WIDOK, nie drogę zapisu. Regułami zapisu (odmowa dla
    zaksięgowanej, zamknięty miesiąc, pusty powód) zajmuje się
    `test_uslugi_ksef_pominiecie.py`."""
    conn.execute(
        "INSERT INTO pominiecie_faktury_zakupu (faktura_zakupu_id, powod) "
        "SELECT id, ? FROM faktura_zakupu WHERE nr_ksef = ?",
        (powod, nr_ksef),
    )
    conn.commit()


def test_pominieta_nie_moze_byc_zaksiegowana_ale_zostaje_na_liscie(
    conn: sqlite3.Connection,
):
    """Dwie rzeczy naraz, bo obie są regułą. Faktura pominięta traci
    `mozna_zaksiegowac` — to zdejmuje blokadę w `uslugi.rozliczenie`.
    I ZOSTAJE na liście, z widocznym powodem — zniknięcie jej z ekranu
    byłoby ukryciem dowodu, który w KSeF istnieje dalej."""
    _wstaw_fakture_zakupu(
        conn,
        nr_ksef="KSEF-POMINIETA",
        data_wystawienia="2026-08-01",
        data_trwalego_zapisu="2026-08-01",
    )
    _pomin(conn, "KSEF-POMINIETA", "wydatek prywatny")

    wiersze = ksef_widok.faktury_zakupu_roku(conn, 2026)
    assert len(wiersze) == 1
    wiersz = wiersze[0]
    assert wiersz.mozna_zaksiegowac is False
    assert wiersz.pominieta is True
    assert wiersz.powod_pominiecia == "wydatek prywatny"
    assert wiersz.status_opis == "pominięta — wydatek prywatny"


def test_kwarantanna_xsd_wygrywa_z_pominieciem_w_opisie(conn: sqlite3.Connection):
    """Kolejność gałęzi `_opis_statusu` jest regułą: wada DOWODU bije
    decyzję o dowodzie. Pokazanie „pominięta" zamiast „kwarantanna"
    ukryłoby błąd walidacji XSD za zdaniem właściciela."""
    _wstaw_fakture_zakupu(
        conn,
        nr_ksef="KSEF-BLAD-I-POMINIETA",
        data_wystawienia="2026-08-01",
        data_trwalego_zapisu="2026-08-01",
        status_walidacji_xsd="blad",
    )
    _pomin(conn, "KSEF-BLAD-I-POMINIETA", "wydatek prywatny")

    wiersz = ksef_widok.faktury_zakupu_roku(conn, 2026)[0]
    assert wiersz.status_opis == "kwarantanna — błąd walidacji XSD"
    assert wiersz.pominieta is True
    assert wiersz.mozna_zaksiegowac is False


def test_zlaczenie_nie_myli_id_faktury_z_id_pominiecia(conn: sqlite3.Connection):
    """`SELECT *` z `LEFT JOIN` dałby DWIE kolumny `id` (obie tabele je
    mają) i `sqlite3.Row` po nazwie nie rozróżniłby ich. Dowód, że
    `wiersz.id` to identyfikator FAKTURY: druga faktura ma id 2, a jej
    wiersz pominięcia — id 1, bo pominięta jako pierwsza."""
    _wstaw_fakture_zakupu(
        conn, nr_ksef="KSEF-A", data_wystawienia="2026-08-01", data_trwalego_zapisu="2026-08-01"
    )
    _wstaw_fakture_zakupu(
        conn, nr_ksef="KSEF-B", data_wystawienia="2026-08-02", data_trwalego_zapisu="2026-08-02"
    )
    _pomin(conn, "KSEF-B", "wydatek prywatny")

    id_faktury_b = conn.execute(
        "SELECT id FROM faktura_zakupu WHERE nr_ksef = 'KSEF-B'"
    ).fetchone()[0]
    id_pominiecia = conn.execute(
        "SELECT id FROM pominiecie_faktury_zakupu"
    ).fetchone()[0]
    assert id_faktury_b != id_pominiecia

    wiersze = {w.nr_ksef: w for w in ksef_widok.faktury_zakupu_roku(conn, 2026)}
    assert wiersze["KSEF-B"].id == id_faktury_b
