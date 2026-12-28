"""Odmowy w usłudze `uslugi.ordynacja` przed zapisem do bazy (E094 niskie): kwota NaN albo Infinity w korzyści MDR-3,
zmiana interpretacji przed jej wydaniem, doręczenie po zmianie interpretacji. Daty liczone ręcznie w komentarzach."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.uslugi import ordynacja as uslugi_ordynacja
from tests.conftest import kontekst_testowy, oznacz_podmiot


@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


@pytest.mark.parametrize("kwota", ["NaN", "Infinity", "-Infinity", "sNaN", "inf"])
def test_korzysc_nieskonczona_albo_nan_odmowa_bez_wpisu(conn, kwota):
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_ordynacja.zapisz_mdr_stosowanie(
            conn, kontekst_testowy(), koniec_okresu="2026-12-31", nsp="NSP-1", korzysc=kwota,
        )
    assert blad.value.kod == "ordynacja.zla_kwota"
    assert conn.execute("SELECT COUNT(*) FROM mdr_informacja").fetchone()[0] == 0


def _wniosek_i_wydanie(conn, *, wydanie: str) -> int:
    # Wniosek 15.01.2027, termin wydania 15.04.2027 (art. 14d § 1, trzy miesiące). Wydanie wpisane w `wydanie`.
    wpis = uslugi_ordynacja.zapisz_interpretacje(
        conn, kontekst_testowy(), znak="DKIS-1", zakres="x", data_zlozenia="2027-01-15",
    )
    uslugi_ordynacja.zapisz_wydanie_interpretacji(conn, kontekst_testowy(), wpis_id=wpis, data_wydania=wydanie)
    return wpis


def test_zmiana_przed_wydaniem_odmowa(conn):
    # Wydanie 10.04.2027 (w terminie), doręczenie 12.04.2027. Zmiana 09.04.2027 jest przed wydaniem: odmowa
    # kontrolą wydania, która idzie przed kontrolą doręczenia, więc ten przypadek dochodzi do niej.
    wpis = _wniosek_i_wydanie(conn, wydanie="2027-04-10")
    uslugi_ordynacja.zapisz_doreczenie_interpretacji(
        conn, kontekst_testowy(), wpis_id=wpis, data_doreczenia="2027-04-12",
    )
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_ordynacja.zapisz_zmiane_interpretacji(
            conn, kontekst_testowy(), wpis_id=wpis, data_zmiany="2027-04-09", rozliczenie="miesieczne",
            ksiegi_handlowe=False,
        )
    assert blad.value.kod == "ordynacja.zmiana_przed_wydaniem"
    assert conn.execute(
        "SELECT data_zmiany FROM interpretacja_indywidualna WHERE id = ?", (wpis,)
    ).fetchone()[0] is None


def test_daty_interpretacji_doreczenie_przed_wydaniem_odmowa_bez_zapisu_wydania(conn):
    # Wniosek 15.01.2027. Wydanie 10.04.2027 jest poprawne, ale doręczenie 09.04.2027 jest przed nim: odmowa.
    # Obie daty idą w jednej transakcji, więc odmowa cofa także wydanie zapisane tuż przed doręczeniem.
    wpis = uslugi_ordynacja.zapisz_interpretacje(
        conn, kontekst_testowy(), znak="DKIS-1", zakres="x", data_zlozenia="2027-01-15",
    )
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_ordynacja.zapisz_daty_interpretacji(
            conn, kontekst_testowy(), wpis_id=wpis, data_wydania="2027-04-10", data_doreczenia="2027-04-09",
        )
    assert blad.value.kod == "ordynacja.doreczenie_przed_wydaniem"
    assert conn.execute(
        "SELECT data_wydania FROM interpretacja_indywidualna WHERE id = ?", (wpis,)
    ).fetchone()[0] is None


def test_doreczenie_po_zmianie_odmowa_zamiast_bledu_bazy(conn):
    # Wydanie 16.04.2027 jest po terminie 15.04.2027, więc milczenie obowiązuje od 16.04 (art. 14o § 1).
    # Zmiana 20.04.2027 bez doręczenia przechodzi, bo jest po dniu milczenia. Doręczenie 05.05.2027 jest po tej
    # zmianie: CHECK `data_zmiany >= data_doreczenia` nie przepuściłby zapisu, więc odmowa usługi.
    wpis = _wniosek_i_wydanie(conn, wydanie="2027-04-16")
    uslugi_ordynacja.zapisz_zmiane_interpretacji(
        conn, kontekst_testowy(), wpis_id=wpis, data_zmiany="2027-04-20", rozliczenie="miesieczne",
        ksiegi_handlowe=False,
    )
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_ordynacja.zapisz_doreczenie_interpretacji(
            conn, kontekst_testowy(), wpis_id=wpis, data_doreczenia="2027-05-05",
        )
    assert blad.value.kod == "ordynacja.doreczenie_po_zmianie"
    assert conn.execute(
        "SELECT data_doreczenia FROM interpretacja_indywidualna WHERE id = ?", (wpis,)
    ).fetchone()[0] is None


def test_mdr_korzysc_z_kropka_tysiecy_odmawia_bez_wiersza(conn):
    """Korzyść „1.500” nie jest ani 1,5, ani 1500 zł: program odmawia kodem `ordynacja.zla_kwota` i nie zapisuje
    wiersza MDR. Dziś zapisuje 1.50, bo `Decimal` czyta kropkę jako część dziesiętną."""
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_ordynacja.zapisz_mdr_stosowanie(
            conn, kontekst_testowy("mdr korzyść"), koniec_okresu="2026-12-31", nsp="NSP-1", korzysc="1.500"
        )
    assert blad.value.kod == "ordynacja.zla_kwota"
    assert conn.execute("SELECT count(*) FROM mdr_informacja").fetchone()[0] == 0


def test_mdr_korzysc_z_przecinkiem_i_spacja_zapisuje_1500(conn):
    """Korzyść „1 500,00” to 1500 zł. Dziś ten zapis odmawia, bo spacja nie jest separatorem tysięcy."""
    id_nowy = uslugi_ordynacja.zapisz_mdr_stosowanie(
        conn, kontekst_testowy("mdr korzyść"), koniec_okresu="2026-12-31", nsp="NSP-1", korzysc="1 500,00"
    )
    korzysc = conn.execute("SELECT korzysc FROM mdr_informacja WHERE id = ?", (id_nowy,)).fetchone()[0]
    assert Decimal(str(korzysc)) == Decimal("1500")
