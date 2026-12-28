"""`uslugi.dokumenty.ustaw_date` — poprawa/uzupełnienie daty
dokumentu leżącego bez księgowania.

Do tej zmiany `uslugi.rozliczenie._problemy_dokumenty` podpowiadał
„uzupełnij datę" jako sposób zdjęcia blokady `dokument_niezaksiegowany`,
ale w CLI nie było żadnego polecenia, które by to robiło — jedyne
prawdziwe wyjścia właściciela były: zaksięgować dokument (nie zawsze
trafne, bo błąd bywa w samej dacie) albo ręczny `UPDATE` w SQLite.

Dwie bramki tego testu pilnują to samo pytanie z dwóch stron: czy
zaksięgowanego dokumentu NIE da się przedatować (data jest już częścią
zapisu w księdze) i czy zamkniętego miesiąca NIE da się obejść
przestawieniem daty dokumentu w żadną stronę — ani wyprowadzeniem z
niego (obecna data), ani wprowadzeniem do niego (nowa data). Zamknięcie
miesiąca jest nieodwracalne (`uslugi.kpir.zamknij_miesiac_i_eksportuj`,
`kpir.zamkniecie.zamknij_miesiac`) i to musi zostać prawdą także tędy."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.transakcja import transakcja
from eliczydlo.kpir import zamkniecie as kpir_zamkniecie
from eliczydlo.uslugi import dokumenty as uslugi_dokumenty
from tests.conftest import oznacz_podmiot

# Forma jdg: predykat zamknięcia idzie wtedy po KPiR, czyli po tej samej
# pieczęci, którą testy niżej zakładają przez `kpir_zamkniecie.zamknij_miesiac`.
_CFG_JDG = Konfiguracja(
    katalog_glowny=Path("."), dane_surowe={"firma": {"forma_prawna": "jdg"}}
)

@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()

def _zarejestruj(
    conn: sqlite3.Connection,
    tmp_path: Path,
    kontekst,
    *,
    nazwa_pliku: str,
    data_dokumentu: str | None,
) -> int:
    plik = tmp_path / nazwa_pliku
    plik.write_bytes(f"tresc-{nazwa_pliku}".encode())
    wynik = uslugi_dokumenty.zarejestruj_plik(
        conn,
        plik,
        rodzaj="faktura_zakupu",
        kontekst=kontekst,
        data_dokumentu=data_dokumentu,
    )
    return wynik.dokument_id

def _data_w_bazie(conn: sqlite3.Connection, dokument_id: int) -> str | None:
    return conn.execute(
        "SELECT data_dokumentu FROM dokument WHERE id = ?", (dokument_id,)
    ).fetchone()[0]

def _zamknij(conn: sqlite3.Connection, okres: str) -> None:
    with transakcja(conn):
        kpir_zamkniecie.zamknij_miesiac(conn, okres)

def test_dokument_bez_daty_dostaje_date(conn, tmp_path, kontekst):
    dokument_id = _zarejestruj(
        conn, tmp_path, kontekst, nazwa_pliku="bez-daty.pdf", data_dokumentu=None
    )

    uslugi_dokumenty.ustaw_date(
        _CFG_JDG, conn, dokument_id, data_dokumentu="2026-08-15", kontekst=kontekst
    )

    assert _data_w_bazie(conn, dokument_id) == "2026-08-15"

def test_dokument_z_bledna_data_dostaje_poprawke(conn, tmp_path, kontekst):
    dokument_id = _zarejestruj(
        conn, tmp_path, kontekst, nazwa_pliku="zla-data.pdf", data_dokumentu="2026-08-01"
    )

    uslugi_dokumenty.ustaw_date(
        _CFG_JDG, conn, dokument_id, data_dokumentu="2026-08-31", kontekst=kontekst
    )

    assert _data_w_bazie(conn, dokument_id) == "2026-08-31"

def test_udana_zmiana_zostawia_slad_w_dzienniku(conn, tmp_path, kontekst):
    dokument_id = _zarejestruj(
        conn, tmp_path, kontekst, nazwa_pliku="ze-sladem.pdf", data_dokumentu="2026-08-01"
    )

    uslugi_dokumenty.ustaw_date(
        _CFG_JDG, conn, dokument_id, data_dokumentu="2026-08-09", kontekst=kontekst
    )

    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT * FROM dziennik_zdarzen WHERE operacja = 'dokument_data_zmieniona' "
        "ORDER BY id DESC LIMIT 1"
    ).fetchone()
    assert wiersz is not None
    import json

    dane_po = json.loads(wiersz["dane_po"])
    assert dane_po["dokument_id"] == dokument_id
    assert dane_po["data_przed"] == "2026-08-01"
    assert dane_po["data_po"] == "2026-08-09"

def test_nieistniejacy_dokument_rzuca_value_error(conn, kontekst):
    with pytest.raises(ValueError, match="999"):
        uslugi_dokumenty.ustaw_date(
            _CFG_JDG, conn, 999, data_dokumentu="2026-08-15", kontekst=kontekst
        )

def test_dokument_zaksiegowany_odmawia_zmiany_daty(conn, tmp_path, kontekst):
    dokument_id = _zarejestruj(
        conn, tmp_path, kontekst, nazwa_pliku="zaksiegowany.pdf", data_dokumentu="2026-08-01"
    )
    #: encja_id musi wskazywac na PRAWDZIWY wiersz faktura_zakupu —
    # powiaz_z_encja odmawia wiazania z encja, ktorej nie ma.
    conn.execute(
        """
        INSERT INTO faktura_zakupu
            (id, nr_ksef, numer_faktury, data_wystawienia, data_przyjecia_ksef,
             data_nadania_numeru, data_trwalego_zapisu, netto, vat, brutto,
             waluta, sciezka_xml, status_walidacji_xsd, status_ksiegowania)
        VALUES (1, 'NR-KSEF-USTAW-DATE-1', 'FZ/USTAW-DATE/1', '2026-08-01',
                '2026-08-01', '2026-08-01', '2026-08-01', 100.0, 23.0, 123.0,
                'PLN', 'zakup.xml', 'ok', 'zaksiegowana')
        """
    )
    conn.commit()
    uslugi_dokumenty.powiaz_z_encja(
        conn, dokument_id, encja_typ="faktura_zakupu", encja_id=1, kontekst=kontekst
    )

    with pytest.raises(
        uslugi_dokumenty.DokumentyError, match=f"#{dokument_id}"
    ):
        uslugi_dokumenty.ustaw_date(
            _CFG_JDG, conn, dokument_id, data_dokumentu="2026-09-01", kontekst=kontekst
        )

    assert _data_w_bazie(conn, dokument_id) == "2026-08-01"

def test_dokument_powiazany_bez_zapisu_w_ksiegach_jest_niezaksiegowany(conn, tmp_path, kontekst):
    """Faktura zakupu bez wpisu w KPiR nie jest kosztem, więc dokument z nią powiązany nadal leży: duplikat
    mówi NIEZAKSIĘGOWANY, a data przechodzi."""
    dokument_id = _zarejestruj(
        conn, tmp_path, kontekst, nazwa_pliku="bez-zapisu.pdf", data_dokumentu="2026-08-01"
    )
    conn.execute(
        """
        INSERT INTO faktura_zakupu
            (id, nr_ksef, numer_faktury, data_wystawienia, data_przyjecia_ksef,
             data_nadania_numeru, data_trwalego_zapisu, netto, vat, brutto,
             waluta, sciezka_xml, status_walidacji_xsd, status_ksiegowania)
        VALUES (1, 'NR-KSEF-USTAW-DATE-2', 'FZ/USTAW-DATE/2', '2026-08-01',
                '2026-08-01', '2026-08-01', '2026-08-01', 100.0, 23.0, 123.0,
                'PLN', 'zakup.xml', 'ok', 'niezaksiegowana')
        """
    )
    conn.commit()
    uslugi_dokumenty.powiaz_z_encja(
        conn, dokument_id, encja_typ="faktura_zakupu", encja_id=1, kontekst=kontekst
    )

    with pytest.raises(uslugi_dokumenty.DuplikatDokumentuError, match="NIEZAKSIĘGOWANY"):
        uslugi_dokumenty.zarejestruj_plik(
            conn,
            tmp_path / "bez-zapisu.pdf",
            rodzaj="faktura_zakupu",
            kontekst=kontekst,
            data_dokumentu="2026-08-01",
        )

    uslugi_dokumenty.ustaw_date(
        _CFG_JDG, conn, dokument_id, data_dokumentu="2026-09-01", kontekst=kontekst
    )
    assert _data_w_bazie(conn, dokument_id) == "2026-09-01"


def test_obecna_data_w_zamknietym_miesiacu_odmawia_wyprowadzenia(conn, tmp_path, kontekst):
    """Dokument dostał datę zamkniętego miesiąca PO tym, jak ten miesiąc
    się zamknął (spóźniony dowód) — nie wolno tej daty przestawić na
    inny miesiąc, bo to zatarłoby ślad, że blokada dla tego miesiąca
    kiedyś była prawdziwa."""
    _zamknij(conn, "2026-07")
    dokument_id = _zarejestruj(
        conn, tmp_path, kontekst, nazwa_pliku="w-zamknietym.pdf", data_dokumentu="2026-07-20"
    )

    with pytest.raises(uslugi_dokumenty.DokumentyError, match="2026-07"):
        uslugi_dokumenty.ustaw_date(
            _CFG_JDG, conn, dokument_id, data_dokumentu="2026-08-01", kontekst=kontekst
        )

    assert _data_w_bazie(conn, dokument_id) == "2026-07-20"

def test_nowa_data_w_zamknietym_miesiacu_odmawia_wprowadzenia(conn, tmp_path, kontekst):
    """Kontrapunkt: dokument z otwartego miesiąca nie może dostać daty
    miesiąca już zamkniętego — inaczej właściciel mógłby ukryć dokument
    przed KAŻDĄ przyszłą bramką, przypisując go do przeszłości, której
    już nikt nie sprawdza."""
    _zamknij(conn, "2026-07")
    dokument_id = _zarejestruj(
        conn, tmp_path, kontekst, nazwa_pliku="w-otwartym.pdf", data_dokumentu="2026-08-01"
    )

    with pytest.raises(uslugi_dokumenty.DokumentyError, match="2026-07"):
        uslugi_dokumenty.ustaw_date(
            _CFG_JDG, conn, dokument_id, data_dokumentu="2026-07-15", kontekst=kontekst
        )

    assert _data_w_bazie(conn, dokument_id) == "2026-08-01"

def test_zmiana_miedzy_dwoma_otwartymi_miesiacami_dziala(conn, tmp_path, kontekst):
    """Kontrapunkt do obu testów wyżej: gdy ANI stara, ANI nowa data nie
    trafiają w miesiąc zamknięty, poprawka przechodzi normalnie."""
    _zamknij(conn, "2026-07")
    dokument_id = _zarejestruj(
        conn, tmp_path, kontekst, nazwa_pliku="miedzy-otwartymi.pdf", data_dokumentu="2026-08-01"
    )

    uslugi_dokumenty.ustaw_date(
        _CFG_JDG, conn, dokument_id, data_dokumentu="2026-09-01", kontekst=kontekst
    )

    assert _data_w_bazie(conn, dokument_id) == "2026-09-01"

@pytest.mark.parametrize(
    "zla_data",
    ["to-nie-data", "20260815", "2026-8-15", "2026-02-30", "2026-13-01", "", " 2026-08-15", "2026-W33-6"],
)
def test_zly_zapis_daty_to_odmowa_a_data_w_bazie_bez_zmian(conn, tmp_path, kontekst, zla_data):
    """Reguła 5 u źródła: usługa nie zapisuje dowolnego napisu jako daty
    (okno daje poprawną datę z `QDateEdit`, strona i CLI przekazują tekst,
    a `date.fromisoformat` przyjmuje też zapisy skrócone).

    MUTACJA-DOWOD: zamiana `if not _ZAPIS_DATY.fullmatch`
    na `if False` i wywołania `date.fromisoformat` na `pass` w
    `uslugi/dokumenty.ustaw_date` → 8 z 8 przypadków czerwonych; po
    cofnięciu zielono."""
    dokument_id = _zarejestruj(
        conn, tmp_path, kontekst, nazwa_pliku="zla-data.pdf", data_dokumentu="2026-08-01"
    )
    zdarzen_przed = conn.execute("SELECT count(*) FROM dziennik_zdarzen").fetchone()[0]

    with pytest.raises(ValueError, match="Data dokumentu"):
        uslugi_dokumenty.ustaw_date(
            _CFG_JDG, conn, dokument_id, data_dokumentu=zla_data, kontekst=kontekst
        )

    assert _data_w_bazie(conn, dokument_id) == "2026-08-01"
    assert conn.execute("SELECT count(*) FROM dziennik_zdarzen").fetchone()[0] == zdarzen_przed
