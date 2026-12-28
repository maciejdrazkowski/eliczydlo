"""ZUS-IWA: potwierdzenie ciągłości zgłoszenia w ZUS (art. 31 ust. 7 ustawy o ubezpieczeniach wypadkowych).

Płatnik z co najmniej 10 ubezpieczonymi do wypadkowego przekazuje informację za rok do 31 stycznia
następnego roku, jeśli był zgłoszony w ZUS nieprzerwanie od 1 stycznia do 31 grudnia i przez co
najmniej 1 dzień w styczniu. Program tego nie sprawdza. Bez potwierdzenia człowieka termin zostaje
w skrzynce z zaleceniem „sprawdź”, bez odmowy. Po potwierdzeniu zalecenia nie ma, termin ten sam.
"""

from __future__ import annotations

from datetime import date

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.uslugi import place as uslugi_place
from eliczydlo.uslugi import skrzynka as uslugi_skrzynka
from tests.conftest import oznacz_podmiot
from tests.test_place_zbieg_godziny_limit import _cfg, _umowy_wypadkowe

DZIS = date(2028, 1, 10)


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


def _termin_iwa_za_2027(cfg, conn):
    terminy = uslugi_skrzynka.terminy_podmiotu(cfg, conn, DZIS)
    return [t for t in terminy if "ZUS-IWA za 2027" in t.opis]


def test_bez_potwierdzenia_termin_iwa_zostaje_ze_sprawdz(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _umowy_wypadkowe(cfg, conn, kontekst, 10)

    iwa = _termin_iwa_za_2027(cfg, conn)

    assert [t.data for t in iwa] == [date(2028, 1, 31)]
    assert "Sprawdź, czy płatnik był zgłoszony w ZUS nieprzerwanie" in iwa[0].opis
    assert "potwierdź to po 31.12.2027" in iwa[0].opis


def test_potwierdzenie_zdejmuje_sprawdz_i_nie_rusza_terminu(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _umowy_wypadkowe(cfg, conn, kontekst, 10)

    uslugi_place.potwierdz_ciaglosc_zgloszenia_iwa(
        cfg, conn, kontekst=kontekst, rok_tekst="2027", dzisiaj=DZIS
    )

    iwa = _termin_iwa_za_2027(cfg, conn)
    assert [t.data for t in iwa] == [date(2028, 1, 31)]
    assert "Sprawdź" not in iwa[0].opis


def test_potwierdzenie_zapisuje_wiersz_i_dziennik(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    uslugi_place.potwierdz_ciaglosc_zgloszenia_iwa(
        cfg, conn, kontekst=kontekst, rok_tekst=" 2027 ", dzisiaj=DZIS
    )
    assert conn.execute("SELECT rok FROM iwa_ciaglosc_zgloszenia").fetchall() == [(2027,)]
    wpisy = conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'ciaglosc_zgloszenia_iwa_potwierdzona'"
    ).fetchone()[0]
    assert wpisy == 1


def test_rok_trwajacy_odmawia_bez_wiersza(tmp_path, conn, kontekst):
    """1 czerwca 2027 r. rok 2027 jeszcze trwa, więc jego ciągłości nie da się potwierdzić.
    Oczekiwane: odmowa z kodem place.iwa i zero wierszy."""
    cfg = _cfg(tmp_path)
    with pytest.raises(NieprawidloweDaneError, match="się jeszcze nie skończył") as blad:
        uslugi_place.potwierdz_ciaglosc_zgloszenia_iwa(
            cfg, conn, kontekst=kontekst, rok_tekst="2027", dzisiaj=date(2027, 6, 1)
        )
    assert blad.value.kod == "place.iwa"
    assert "po 31.12.2027" in str(blad.value)
    assert conn.execute("SELECT COUNT(*) FROM iwa_ciaglosc_zgloszenia").fetchone()[0] == 0


@pytest.mark.parametrize("rok", ["27", "20277", "1999", "rok"])
def test_zly_rok_odmawia_bez_wiersza(tmp_path, conn, kontekst, rok):
    cfg = _cfg(tmp_path)
    with pytest.raises(NieprawidloweDaneError, match="cztery cyfry") as blad:
        uslugi_place.potwierdz_ciaglosc_zgloszenia_iwa(cfg, conn, kontekst=kontekst, rok_tekst=rok)
    assert blad.value.kod == "place.rok"
    assert conn.execute("SELECT COUNT(*) FROM iwa_ciaglosc_zgloszenia").fetchone()[0] == 0


def test_powtorne_potwierdzenie_odmawia(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    uslugi_place.potwierdz_ciaglosc_zgloszenia_iwa(
        cfg, conn, kontekst=kontekst, rok_tekst="2027", dzisiaj=DZIS
    )
    with pytest.raises(NieprawidloweDaneError, match="już potwierdzona") as blad:
        uslugi_place.potwierdz_ciaglosc_zgloszenia_iwa(
            cfg, conn, kontekst=kontekst, rok_tekst="2027", dzisiaj=DZIS
        )
    assert blad.value.kod == "place.iwa"
    assert conn.execute("SELECT COUNT(*) FROM iwa_ciaglosc_zgloszenia").fetchone()[0] == 1
