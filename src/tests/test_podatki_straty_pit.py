"""Skutek odliczenia straty w rozliczeniu rocznym na prawdziwej bazie (ten sam
kod co produkcja). Strata 100 000 zł z 2025 roku, dochód 2026 wynosi 80 000 zł,
więc najwyżej 50 000 zł można odliczyć i podstawa spada do 30 000 zł.

Danina solidarnościowa: za 2026 podstawa jest PRZED odliczeniem straty, od 2027
PO odliczeniu (Dz.U. 2026 poz. 1585, art. 4 ust. 1 pkt 4)."""

from __future__ import annotations

from decimal import Decimal

from eliczydlo.podatki import danina_solidarnosciowa, pit36_roczny, pit36l_roczny, straty
from tests.test_podatki_danina_solidarnosciowa import (  # noqa: F401 — fixtura `conn` i zapisy roku z tamtego modułu
    _profil,
    _remanent_poczatkowy,
    _wplac_zdrowotna,
    _zaksieguj_przychod,
    _zamknij_rok,
    conn,
)

D = Decimal


def _strata_2025(conn) -> int:
    return straty.wstaw_strate(
        conn,
        rok_powstania=2025,
        kwota=D("100000"),
        pochodzenie="reczne",
        odliczono_przed_programem=D("0"),
        uwagi=None,
    )


def _rok_z_dochodem(conn, rok: int, forma: str, dochod: str) -> None:
    _profil(conn, forma_opodatkowania=forma)
    _remanent_poczatkowy(conn, rok)
    _zaksieguj_przychod(conn, f"{rok}-01", dochod, 1)
    _zamknij_rok(conn, rok)


def test_pit36_odliczenie_straty_obniza_podstawe_o_odliczona_kwote(conn):
    rok = 2026
    _rok_z_dochodem(conn, rok, "skala", "80000.00")
    przed = pit36_roczny.wylicz(conn, rok)
    assert przed.podstawa_opodatkowania == D("80000")

    strata = _strata_2025(conn)
    straty.wstaw_odliczenie(conn, strata_id=strata, rok=rok, kwota=D("50000"), jednorazowe=False)

    po = pit36_roczny.wylicz(conn, rok)
    assert po.strata_odliczona == D("50000")
    assert po.podstawa_opodatkowania == D("30000")


def test_pit36l_odliczenie_straty_obniza_podstawe_o_odliczona_kwote(conn):
    rok = 2026
    _rok_z_dochodem(conn, rok, "liniowy", "80000.00")
    _wplac_zdrowotna(conn, rok, "1500.00")
    przed = pit36l_roczny.wylicz(conn, rok)

    strata = _strata_2025(conn)
    straty.wstaw_odliczenie(conn, strata_id=strata, rok=rok, kwota=D("50000"), jednorazowe=False)

    po = pit36l_roczny.wylicz(conn, rok)
    assert po.strata_odliczona == D("50000")
    assert po.podstawa_opodatkowania == przed.podstawa_opodatkowania - D("50000")


def test_danina_2026_nie_odlicza_straty_podstawa_przed_odliczeniem(conn):
    rok = 2026
    _rok_z_dochodem(conn, rok, "skala", "80000.00")
    strata = _strata_2025(conn)
    straty.wstaw_odliczenie(conn, strata_id=strata, rok=rok, kwota=D("50000"), jednorazowe=False)

    dane = danina_solidarnosciowa.wylicz(conn, rok)
    assert pit36_roczny.wylicz(conn, rok).podstawa_opodatkowania == D("30000")
    assert dane.podstawa_zrodlowa == D("80000")


def test_danina_2027_odlicza_straty_podstawa_po_odliczeniu(conn):
    rok = 2027
    _rok_z_dochodem(conn, rok, "skala", "80000.00")
    strata = _strata_2025(conn)
    straty.wstaw_odliczenie(conn, strata_id=strata, rok=rok, kwota=D("50000"), jednorazowe=False)

    dane = danina_solidarnosciowa.wylicz(conn, rok)
    assert dane.podstawa_zrodlowa == D("30000")


def test_wydruk_pit36_przy_odliczeniu_straty_mowi_o_zaliczkach(conn):
    rok = 2026
    _rok_z_dochodem(conn, rok, "skala", "80000.00")
    assert "bez odliczenia straty z lat ubiegłych" not in pit36_roczny.formatuj_wydruk(
        pit36_roczny.wylicz(conn, rok)
    )

    strata = _strata_2025(conn)
    straty.wstaw_odliczenie(conn, strata_id=strata, rok=rok, kwota=D("50000"), jednorazowe=False)

    wydruk = pit36_roczny.formatuj_wydruk(pit36_roczny.wylicz(conn, rok))
    assert "| Strata z lat ubiegłych odliczona (art. 9 ust. 3) | 50000.00 zł |" in wydruk
    assert "bez odliczenia straty z lat ubiegłych" in wydruk


def test_wydruk_pit36l_przy_odliczeniu_straty_mowi_o_zaliczkach(conn):
    rok = 2026
    _rok_z_dochodem(conn, rok, "liniowy", "80000.00")
    _wplac_zdrowotna(conn, rok, "1500.00")

    strata = _strata_2025(conn)
    straty.wstaw_odliczenie(conn, strata_id=strata, rok=rok, kwota=D("50000"), jednorazowe=False)

    wydruk = pit36l_roczny.formatuj_wydruk(pit36l_roczny.wylicz(conn, rok))
    assert "| Strata z lat ubiegłych odliczona (art. 9 ust. 3) | 50000.00 zł |" in wydruk
    assert "bez odliczenia straty z lat ubiegłych" in wydruk
