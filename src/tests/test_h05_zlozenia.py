"""Poprawki z recenzji H05 w rejestrze złożeń (`zlozenia/model.py`).

Wartości oczekiwane wpisane ręcznie: DRA za 2026-11 jest złożona wtedy i tylko wtedy,
gdy istnieje wpis w kanale `zus_dra` z rodzajem DRA i stanem innym niż `odrzucone`.
"""

from __future__ import annotations

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.uslugi import zlozenia as uslugi_zlozenia
from eliczydlo.zlozenia import model as zlozenia_model
from tests.stare_fikstury import kontekst_testowy, oznacz_podmiot


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


def _dra(conn, *, status: str = "wyslane", rodzaj: str = "ZUS DRA", okres: str = "2026-11") -> int:
    return zlozenia_model.zapisz(
        conn,
        kanal="zus_dra",
        rodzaj=rodzaj,
        zlozono="2026-12-10",
        status=status,
        zrodlo="recznie",
        okres=okres,
    )


def _zlozono_dra(conn, okres: str = "2026-11") -> bool:
    return zlozenia_model.zlozono_warunkiem(conn, zlozenia_model.WARUNEK_DRA, okres)


def test_wpis_w_kanale_zus_dra_z_innym_rodzajem_nie_zamyka_dra(conn):
    # Wpis sprzed poprawki (zapis bez kontroli rodzaju) zostaje w bazie; predykat go pomija.
    conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) "
        "VALUES ('zus_dra', 'VAT-R', '2026-11', '2026-12-10', 'wyslane', 'recznie')"
    )
    assert _zlozono_dra(conn) is False


def test_zapis_w_kanale_zus_dra_z_innym_rodzajem_odmawia(conn):
    with pytest.raises(NieprawidloweDaneError, match="ZUS DRA"):
        zlozenia_model.zapisz(
            conn,
            kanal="zus_dra",
            rodzaj="VAT-R",
            zlozono="2026-12-10",
            zrodlo="recznie",
            okres="2026-11",
        )
    assert conn.execute("SELECT count(*) FROM zlozenie").fetchone()[0] == 0


@pytest.mark.parametrize("rodzaj", ["ZUS DRA", "zus dra", "ZUS-DRA", "zus_dra"])
def test_rodzaj_dra_w_roznym_zapisie_jest_ta_sama_dra(conn, rodzaj):
    _dra(conn, rodzaj=rodzaj)
    assert _zlozono_dra(conn) is True
    assert zlozenia_model.czy_zlozono(conn, kanal="zus_dra", rodzaj="ZUS DRA", okres="2026-11") is True


def test_jpk_v7m_z_odstepem_w_innym_kanale_zamyka_obowiazek(conn):
    zlozenia_model.zapisz(
        conn,
        kanal="inny",
        rodzaj="JPK V7M",
        zlozono="2026-10-25",
        zrodlo="recznie",
        okres="2026-09",
    )
    assert zlozenia_model.zlozono_warunkiem(conn, zlozenia_model.WARUNEK_JPK, "2026-09") is True


@pytest.mark.parametrize("zlozono", ["2026-09-31", "2099-99-99", "2026-02-29", "2026-09-01 25:00"])
def test_nieistniejaca_data_zlozenia_odmawia(conn, zlozono):
    with pytest.raises(NieprawidloweDaneError):
        zlozenia_model.zapisz(
            conn,
            kanal="inny",
            rodzaj="JPK_V7M",
            zlozono=zlozono,
            zrodlo="recznie",
            okres="2026-09",
        )
    assert conn.execute("SELECT count(*) FROM zlozenie").fetchone()[0] == 0


@pytest.mark.parametrize("zlozono", ["2026-09-01", "2026-09-01 11:03"])
def test_data_zlozenia_z_godzina_albo_bez_przechodzi(conn, zlozono):
    zlozenia_model.zapisz(
        conn, kanal="inny", rodzaj="JPK_V7M", zlozono=zlozono, zrodlo="recznie", okres="2026-09"
    )
    assert conn.execute("SELECT zlozono FROM zlozenie").fetchone()[0] == zlozono


def test_zmiana_statusu_na_odrzucone_zdejmuje_zamkniecie_dra(conn):
    pierwsza = _dra(conn, status="wyslane")
    assert _zlozono_dra(conn) is True
    uslugi_zlozenia.zmien_status(
        conn, kontekst=kontekst_testowy("odrzucenie DRA"), id_wpisu=pierwsza, status="odrzucone"
    )
    assert _zlozono_dra(conn) is False
    assert zlozenia_model.czy_zlozono(conn, kanal="zus_dra", rodzaj="ZUS DRA", okres="2026-11") is False


def test_zmiana_statusu_zapisuje_slad_w_dzienniku(conn):
    pierwsza = _dra(conn, status="wyslane")
    przed = conn.execute("SELECT count(*) FROM dziennik_zdarzen").fetchone()[0]
    uslugi_zlozenia.zmien_status(
        conn, kontekst=kontekst_testowy("odrzucenie DRA"), id_wpisu=pierwsza, status="odrzucone"
    )
    assert conn.execute("SELECT count(*) FROM dziennik_zdarzen").fetchone()[0] == przed + 1


def test_zmiana_statusu_nieistniejacego_wpisu_odmawia(conn):
    with pytest.raises(NieprawidloweDaneError, match="numerze 999"):
        uslugi_zlozenia.zmien_status(
            conn, kontekst=kontekst_testowy("zly numer"), id_wpisu=999, status="odrzucone"
        )
