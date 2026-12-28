"""Zapis informacji MDR-1 w usłudze `uslugi.ordynacja`: data otrzymania informacji o obowiązku (art. 86c § 5
Ordynacji od 1.10.2026) i jej walidacja. Daty liczone ręcznie w komentarzach."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.podatki import ordynacja as podatki_ordynacja
from eliczydlo.uslugi import ordynacja as uslugi_ordynacja
from tests.conftest import kontekst_testowy, oznacz_podmiot


@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


def test_poinformowany_bez_daty_otrzymania_odmowa_bez_wpisu(conn):
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_ordynacja.zapisz_mdr_schemat(
            conn, kontekst_testowy(), rola="korzystajacy", data_zdarzenia="2026-10-01",
            podstawa="poinformowany_o_obowiazku",
        )
    assert blad.value.kod == "ordynacja.brak_daty_otrzymania"
    assert conn.execute("SELECT COUNT(*) FROM mdr_informacja").fetchone()[0] == 0


def test_data_otrzymania_przed_zdarzeniem_odmowa(conn):
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_ordynacja.zapisz_mdr_schemat(
            conn, kontekst_testowy(), rola="korzystajacy", data_zdarzenia="2026-10-01",
            podstawa="poinformowany_o_obowiazku", data_otrzymania="2026-09-30",
        )
    assert blad.value.kod == "ordynacja.otrzymanie_przed_zdarzeniem"


@pytest.mark.parametrize(
    ("rola", "podstawa"),
    [
        ("promotor", None),
        ("korzystajacy", "promotor_nie_wystepuje"),
        ("korzystajacy", "nie_poinformowany"),
    ],
)
def test_data_otrzymania_tylko_dla_poinformowanego_o_obowiazku(conn, rola, podstawa):
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_ordynacja.zapisz_mdr_schemat(
            conn, kontekst_testowy(), rola=rola, data_zdarzenia="2026-10-01",
            podstawa=podstawa, data_otrzymania="2027-05-10",
        )
    assert blad.value.kod == "ordynacja.otrzymanie_tylko_poinformowanego"
    assert conn.execute("SELECT COUNT(*) FROM mdr_informacja").fetchone()[0] == 0


def test_zapis_z_data_otrzymania_w_bazie_i_w_dzienniku(conn):
    wpis = uslugi_ordynacja.zapisz_mdr_schemat(
        conn, kontekst_testowy(), rola="korzystajacy", data_zdarzenia="2026-10-01",
        podstawa="poinformowany_o_obowiazku", data_otrzymania="2027-05-10",
    )
    assert conn.execute("SELECT otrzymano FROM mdr_informacja WHERE id = ?", (wpis,)).fetchone()[0] == "2027-05-10"
    dane = conn.execute(
        "SELECT dane_po FROM dziennik_zdarzen WHERE encja_id = ? AND operacja = 'mdr_schemat_dodany'", (wpis,)
    ).fetchone()[0]
    assert "2027-05-10" in dane
    # Termin z daty otrzymania: 10.05.2027 + 14 dni = 24.05.2027 (art. 86c § 5), późniejszy niż 2.11.2026 z § 1.
    assert [m.termin for m in podatki_ordynacja.lista_mdr(conn) if m.id == wpis] == [date(2027, 5, 24)]


def test_otrzymano_uzupelnia_wpis_sprzed_migracji_raz(conn):
    # Wpis sprzed migracji: poinformowany bez daty (kolumna NULL), zapisany wprost w bazie.
    conn.execute(
        "INSERT INTO mdr_informacja (rodzaj, rola, podstawa, data_zdarzenia) "
        "VALUES ('schemat', 'korzystajacy', 'poinformowany_o_obowiazku', '2026-10-01')"
    )
    uslugi_ordynacja.zapisz_mdr_otrzymano(conn, kontekst_testowy(), wpis_id=1, data_otrzymania="2027-05-10")
    assert conn.execute("SELECT otrzymano FROM mdr_informacja WHERE id = 1").fetchone()[0] == "2027-05-10"
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_ordynacja.zapisz_mdr_otrzymano(conn, kontekst_testowy(), wpis_id=1, data_otrzymania="2027-05-11")
    assert blad.value.kod == "ordynacja.otrzymanie_juz_wpisane"


def test_otrzymano_nie_dla_promotora(conn):
    wpis = uslugi_ordynacja.zapisz_mdr_schemat(
        conn, kontekst_testowy(), rola="promotor", data_zdarzenia="2026-10-01",
    )
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_ordynacja.zapisz_mdr_otrzymano(conn, kontekst_testowy(), wpis_id=wpis, data_otrzymania="2027-05-10")
    assert blad.value.kod == "ordynacja.otrzymanie_tylko_poinformowanego"


@pytest.fixture
def dzisiaj_10_03_2027(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(uslugi_ordynacja, "dzisiaj", lambda: date(2027, 3, 10))


def test_przekazanie_mdr_z_przyszlosci_odmowa_bez_zapisu(conn, dzisiaj_10_03_2027):
    # Dzisiaj 10.03.2027, przekazanie 11.03.2027 jest z przyszłości: odmowa przed UPDATE.
    kontekst = kontekst_testowy()
    wpis = uslugi_ordynacja.zapisz_mdr_schemat(conn, kontekst, rola="promotor", data_zdarzenia="2027-03-01")
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_ordynacja.zapisz_przekazanie_mdr(conn, kontekst, wpis_id=wpis, data_przekazania="2027-03-11")
    assert blad.value.kod == "ordynacja.data_z_przyszlosci"
    assert conn.execute("SELECT przekazano FROM mdr_informacja WHERE id = ?", (wpis,)).fetchone()[0] is None


def test_pismo_od_organu_z_przyszlosci_odmowa_bez_wpisu(conn, dzisiaj_10_03_2027):
    # Pismo od organu z datą zdarzenia 11.03.2027 przy dzisiejszej dacie 10.03.2027: odmowa przed zapisem.
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_ordynacja.zapisz_pismo_organu(
            conn, kontekst_testowy(), kierunek="od_organu", organ="Urząd", znak="WSO.1",
            sposob="bezposrednio", data_zdarzenia="2027-03-11",
        )
    assert blad.value.kod == "ordynacja.data_z_przyszlosci"
    assert conn.execute("SELECT COUNT(*) FROM pismo_organu").fetchone()[0] == 0


def test_odbior_pisma_z_przyszlosci_odmowa_bez_zapisu(conn, dzisiaj_10_03_2027):
    # Awizo z 01.03.2027, odebrane 11.03.2027 (z przyszłości przy dzisiejszej dacie 10.03.2027): odmowa przed UPDATE.
    wpis = uslugi_ordynacja.zapisz_pismo_organu(
        conn, kontekst_testowy(), kierunek="od_organu", organ="Urząd", znak="WSO.1",
        sposob="awizo", data_zdarzenia="2027-03-01",
    )
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_ordynacja.zapisz_odbior_pisma(conn, kontekst_testowy(), wpis_id=wpis, data_odebrania="2027-03-11")
    assert blad.value.kod == "ordynacja.data_z_przyszlosci"
    assert conn.execute("SELECT data_odebrania FROM pismo_organu WHERE id = ?", (wpis,)).fetchone()[0] is None
