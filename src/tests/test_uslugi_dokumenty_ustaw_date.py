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
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.bledy import DokumentyError, KsiegiError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.transakcja import transakcja
from eliczydlo.kpir import zamkniecie as kpir_zamkniecie
from eliczydlo.ksiegi import dziennik as ksiegi_dziennik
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
             waluta, sciezka_xml, status_walidacji_xsd)
        VALUES (1, 'NR-KSEF-USTAW-DATE-1', 'FZ/USTAW-DATE/1', '2026-08-01',
                '2026-08-01', '2026-08-01', '2026-08-01', 100.0, 23.0, 123.0,
                'PLN', 'zakup.xml', 'ok')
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


def test_pusty_numer_dostaje_numer_i_slad_w_dzienniku(conn, tmp_path, kontekst):
    """Dokument bez numeru dostaje numer z zachowaniem spacji wokół wartości obciętych, a dziennik ma wpis.
    Ręcznie: numer „ FV 1/2026 ” po obcięciu to „FV 1/2026”, wpis `dokument_numer_uzupelniony` jeden.
    Na kodzie sprzed poprawki `uzupelnij_numer` nie istnieje, więc test pada już na wywołaniu."""
    dokument_id = _zarejestruj(conn, tmp_path, kontekst, nazwa_pliku="bez-numeru.pdf", data_dokumentu="2026-03-10")
    conn.execute("UPDATE dokument SET numer_dokumentu = NULL WHERE id = ?", (dokument_id,))
    uslugi_dokumenty.uzupelnij_numer(_CFG_JDG, conn, dokument_id, " FV 1/2026 ", kontekst=kontekst)
    assert conn.execute("SELECT numer_dokumentu FROM dokument WHERE id = ?", (dokument_id,)).fetchone() == ("FV 1/2026",)
    assert conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'dokument_numer_uzupelniony'"
    ).fetchone()[0] == 1


def test_wpisany_numer_nie_jest_nadpisywany(conn, tmp_path, kontekst):
    """Polecenie uzupełnia pusty numer i nie zmienia wpisanego.
    Ręcznie: numer „FV 1/2026” zostaje, a odmowa kodem `dokumenty.numer_juz_jest`.
    Na kodzie sprzed poprawki funkcji nie ma, więc asercja na kod odmowy nie przechodzi."""
    dokument_id = _zarejestruj(conn, tmp_path, kontekst, nazwa_pliku="z-numerem.pdf", data_dokumentu="2026-03-10")
    conn.execute("UPDATE dokument SET numer_dokumentu = 'FV 1/2026' WHERE id = ?", (dokument_id,))
    with pytest.raises(DokumentyError) as blad:
        uslugi_dokumenty.uzupelnij_numer(_CFG_JDG, conn, dokument_id, "FV 9/2026", kontekst=kontekst)
    assert blad.value.kod == "dokumenty.numer_juz_jest"
    assert conn.execute("SELECT numer_dokumentu FROM dokument WHERE id = ?", (dokument_id,)).fetchone() == ("FV 1/2026",)


def test_pusty_numer_w_polu_odmawia(conn, tmp_path, kontekst):
    """Same spacje to nie numer: odmowa przed zapisem, bez wpisu w dzienniku.
    Ręcznie: „   ” po obcięciu to pusty napis. Na kodzie sprzed poprawki funkcji nie ma, więc test pada."""
    dokument_id = _zarejestruj(conn, tmp_path, kontekst, nazwa_pliku="puste.pdf", data_dokumentu="2026-03-10")
    conn.execute("UPDATE dokument SET numer_dokumentu = NULL WHERE id = ?", (dokument_id,))
    with pytest.raises(DokumentyError) as blad:
        uslugi_dokumenty.uzupelnij_numer(_CFG_JDG, conn, dokument_id, "   ", kontekst=kontekst)
    assert blad.value.kod == "dokumenty.numer_pusty"
    assert conn.execute("SELECT numer_dokumentu FROM dokument WHERE id = ?", (dokument_id,)).fetchone() == (None,)


def test_dekret_z_dokumentem_bez_numeru_odmawia_przed_zapisem(conn, tmp_path, kontekst):
    """Dekret z dokumentem bez numeru odmawia, zanim powstanie wiersz. Storno jest poza tą regułą.
    Ręcznie: pusty numer dokumentu, pozycji zero; oczekiwany kod `ksiegi.dokument_bez_numeru`.
    Na kodzie sprzed poprawki kod jest inny (brak okresu albo pusta pozycja), więc asercja pada."""
    dokument_id = _zarejestruj(conn, tmp_path, kontekst, nazwa_pliku="dekret-bez-numeru.pdf", data_dokumentu="2026-03-10")
    conn.execute("UPDATE dokument SET numer_dokumentu = NULL WHERE id = ?", (dokument_id,))
    with pytest.raises(KsiegiError) as blad:
        ksiegi_dziennik.utworz_dekret_roboczy(
            conn,
            data_operacji=date(2026, 3, 10),
            data_zaksiegowania=date(2026, 3, 10),
            opis="Zakup bez numeru",
            pozycje=[],
            dokument_id=dokument_id,
        )
    assert blad.value.kod == "ksiegi.dokument_bez_numeru"
    assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == 0
