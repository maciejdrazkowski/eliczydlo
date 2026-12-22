"""Status osoby: prawo do emerytury lub renty i stopień niepełnosprawności w kodzie tytułu.

Zał. nr 24 cz. I pkt 2 i 3 rozporządzenia o dokumentach rozliczeniowych (DU 2026 poz. 518):
kod tytułu ma sześć znaków; piąty to ustalone prawo do emerytury (0 nie, 1 emerytura, 2 renta),
szósty to stopień niepełnosprawności (0 brak orzeczenia, 1-4 stopnie). Pracownik z umową
011000 i emeryturą z orzeczeniem znacznym (3) ma w DRA kod 011013.

Zakres składek się nie zmienia: u.s.u.s. (t.j. Dz.U. 2026 poz. 1474) w art. 6 ust. 1 i art. 9 nie
wyłącza emerytów ani rencistów z ubezpieczeń, więc status idzie tylko do kodu.
"""

from __future__ import annotations

import pytest
from lxml import etree

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.uslugi import place as uslugi_place
from eliczydlo.uslugi import zus as uslugi_zus
from tests.test_zus_kedu_platnika import (
    DZIS,
    PESEL_PRACOWNIK,
    _anna_zatwierdzona,
    _blok_rca,
    _cfg,
    _pole,
    _profil_liniowy,
    _wlasciciel_jdg,
)


@pytest.fixture
def conn(tmp_path):
    from tests.conftest import oznacz_podmiot

    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


def _ustaw(cfg, conn, kontekst, *, prawo="emerytura", stopien="3", pesel=PESEL_PRACOWNIK, od="2026-01") -> None:
    uslugi_place.zapisz_status_osoby(
        cfg,
        conn,
        kontekst=kontekst,
        pesel_tekst=pesel,
        prawo_emerytury_renty=prawo,
        stopien_tekst=stopien,
        od_miesiaca=od,
    )


#: Wpisy statusu osoby (prawo, stopień) z datą obowiązywania, od najnowszego.
_SQL_STATUSY = (
    "SELECT s.obowiazuje_od, s.prawo_emerytury_renty, s.stopien_niepelnosprawnosci "
    "FROM status_osoby AS s JOIN ubezpieczony AS u ON u.id = s.ubezpieczony_id "
    "WHERE u.pesel = ? ORDER BY s.obowiazuje_od DESC"
)


def test_status_emeryta_trafia_do_kodu_w_dra(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path, forma="jdg")
    _profil_liniowy(conn)
    _wlasciciel_jdg(conn)
    _anna_zatwierdzona(cfg, conn, kontekst)
    _ustaw(cfg, conn, kontekst, prawo="emerytura", stopien="3")

    wynik = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)

    xml = etree.fromstring(wynik.xml)
    anna = _blok_rca(xml, PESEL_PRACOWNIK)
    assert _pole(anna, "k:B/k:p1/k:p1") == "0110"
    assert _pole(anna, "k:B/k:p1/k:p2") == "1"
    assert _pole(anna, "k:B/k:p1/k:p3") == "3"


def test_renta_bez_orzeczenia_daje_dwojke_i_zero(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path, forma="jdg")
    _profil_liniowy(conn)
    _wlasciciel_jdg(conn)
    _anna_zatwierdzona(cfg, conn, kontekst)
    _ustaw(cfg, conn, kontekst, prawo="renta", stopien="0")

    wynik = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)

    anna = _blok_rca(etree.fromstring(wynik.xml), PESEL_PRACOWNIK)
    assert _pole(anna, "k:B/k:p1/k:p2") == "2"
    assert _pole(anna, "k:B/k:p1/k:p3") == "0"


def test_bez_statusu_kod_jak_dotad(tmp_path, conn, kontekst):
    # Osoba bez wpisu statusu ma w DRA 011000: brak wpisu daje 0 0.
    cfg = _cfg(tmp_path, forma="jdg")
    _profil_liniowy(conn)
    _wlasciciel_jdg(conn)
    _anna_zatwierdzona(cfg, conn, kontekst)

    wynik = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)

    anna = _blok_rca(etree.fromstring(wynik.xml), PESEL_PRACOWNIK)
    assert _pole(anna, "k:B/k:p1/k:p2") == "0"
    assert _pole(anna, "k:B/k:p1/k:p3") == "0"


def test_status_zapisuje_karte_i_dziennik(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path, forma="jdg")
    _wlasciciel_jdg(conn)
    _anna_zatwierdzona(cfg, conn, kontekst)
    _ustaw(cfg, conn, kontekst, prawo="emerytura", stopien="2")

    karta = conn.execute(_SQL_STATUSY, (PESEL_PRACOWNIK,)).fetchall()
    assert [tuple(w) for w in karta] == [("2026-01", "1", "2")]
    wpisy = conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'status_osoby_zapisany'"
    ).fetchone()[0]
    assert wpisy == 1


@pytest.mark.parametrize(
    ("prawo", "stopien", "komunikat"),
    [
        ("mieszane", "0", "Prawo do emerytury lub renty"),
        ("renta", "5", "Stopień niepełnosprawności"),
    ],
)
def test_zle_dane_statusu_odmawiaja_bez_zmiany_karty(tmp_path, conn, kontekst, prawo, stopien, komunikat):
    cfg = _cfg(tmp_path, forma="jdg")
    _wlasciciel_jdg(conn)
    _anna_zatwierdzona(cfg, conn, kontekst)
    with pytest.raises(NieprawidloweDaneError, match=komunikat) as blad:
        _ustaw(cfg, conn, kontekst, prawo=prawo, stopien=stopien)
    assert blad.value.kod == "place.status"
    assert conn.execute(_SQL_STATUSY, (PESEL_PRACOWNIK,)).fetchall() == []


def test_osoba_bez_umowy_odmawia(tmp_path, conn, kontekst):
    # PESEL z poprawną cyfrą kontrolną, którego nie ma w kartotece (1985-12-20, jak w innych testach).
    cfg = _cfg(tmp_path, forma="jdg")
    _wlasciciel_jdg(conn)
    with pytest.raises(NieprawidloweDaneError, match="Nie ma takiej osoby") as blad:
        _ustaw(cfg, conn, kontekst, pesel="85122000017")
    assert blad.value.kod == "place.osoba"


def test_korekta_za_miesiac_przed_statusem_dostaje_kod_bez_emerytury(tmp_path, conn, kontekst):
    # Emerytura od 2027-03 nie zmienia DRA za 2026-12 (korekta): kod 011000 jak przed statusem, a nie 011010.
    cfg = _cfg(tmp_path, forma="jdg")
    _profil_liniowy(conn)
    _wlasciciel_jdg(conn)
    _anna_zatwierdzona(cfg, conn, kontekst)
    _ustaw(cfg, conn, kontekst, prawo="emerytura", stopien="0", od="2027-03")

    wynik = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)

    anna = _blok_rca(etree.fromstring(wynik.xml), PESEL_PRACOWNIK)
    assert _pole(anna, "k:B/k:p1/k:p1") == "0110"
    assert _pole(anna, "k:B/k:p1/k:p2") == "0"
    assert _pole(anna, "k:B/k:p1/k:p3") == "0"


def test_status_obowiazuje_od_swojego_miesiaca_i_pozniejszych(tmp_path, conn, kontekst):
    from eliczydlo.place import kartoteka as place_kartoteka

    cfg = _cfg(tmp_path, forma="jdg")
    _wlasciciel_jdg(conn)
    _anna_zatwierdzona(cfg, conn, kontekst)
    uid = place_kartoteka.znajdz_osobe(conn, PESEL_PRACOWNIK)[0]
    place_kartoteka.ustaw_status_osoby(conn, uid, prawo="1", stopien="3", od="2027-03")
    place_kartoteka.ustaw_status_osoby(conn, uid, prawo="0", stopien="0", od="2028-01")

    # Kod umowy 011000: piąty znak to prawo, szósty to stopień. Przed 2027-03 brak statusu: 0 0.
    assert place_kartoteka.kod_tytulu_dla_osoby(conn, uid, "011000", "2027-02") == "011000"
    assert place_kartoteka.kod_tytulu_dla_osoby(conn, uid, "011000", "2027-03") == "011013"
    assert place_kartoteka.kod_tytulu_dla_osoby(conn, uid, "011000", "2027-12") == "011013"
    assert place_kartoteka.kod_tytulu_dla_osoby(conn, uid, "011000", "2028-01") == "011000"
