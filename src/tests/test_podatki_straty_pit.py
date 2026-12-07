"""Skutek odliczenia straty w rozliczeniu rocznym na prawdziwej bazie (ten sam
kod co produkcja). Strata 100 000 zł z 2025 roku, dochód 2026 wynosi 80 000 zł,
więc najwyżej 50 000 zł można odliczyć i podstawa spada do 30 000 zł.

Danina solidarnościowa: za 2026 podstawa jest PRZED odliczeniem straty, od 2027
PO odliczeniu (Dz.U. 2026 poz. 1585, art. 4 ust. 1 pkt 4)."""

from __future__ import annotations

from decimal import Decimal

import pytest

from eliczydlo.bledy import PodatkiError
from eliczydlo.kpir import model as kpir_model
from eliczydlo.podatki import danina_solidarnosciowa, deklaracja, pit36_roczny, pit36l_roczny, straty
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
    assert "bez odliczenia straty" not in wydruk
    assert "narastająco od dochodu pomniejszonego o odliczoną stratę" in wydruk


def test_wydruk_pit36l_przy_odliczeniu_straty_mowi_o_zaliczkach(conn):
    rok = 2026
    _rok_z_dochodem(conn, rok, "liniowy", "80000.00")
    _wplac_zdrowotna(conn, rok, "1500.00")

    strata = _strata_2025(conn)
    straty.wstaw_odliczenie(conn, strata_id=strata, rok=rok, kwota=D("50000"), jednorazowe=False)

    wydruk = pit36l_roczny.formatuj_wydruk(pit36l_roczny.wylicz(conn, rok))
    assert "| Strata z lat ubiegłych odliczona (art. 9 ust. 3) | 50000.00 zł |" in wydruk
    assert "bez odliczenia straty" not in wydruk
    assert "narastająco od dochodu pomniejszonego o odliczoną stratę" in wydruk


def test_zaliczka_narastajaco_po_odliczeniu_straty_liniowy(conn):
    # Dochód 2026 = 80 000 zł (księgi zamknięte), strata 100 000 zł z 2025 — odliczenie
    # 50 000 zł. Podstawa zaliczkowa 30 000 zł, podatek 19 %: 5 700 zł narastająco
    # na grudzień. Bez straty ten sam dochód daje 15 200 zł (80 000 zł × 19 %).
    rok = 2026
    _rok_z_dochodem(conn, rok, "liniowy", "80000.00")
    przed = deklaracja.wylicz_narastajaco(conn, f"{rok}-01", f"{rok}-12")
    assert przed.zaliczka_narastajaco == D("15200")

    strata = _strata_2025(conn)
    straty.wstaw_odliczenie(conn, strata_id=strata, rok=rok, kwota=D("50000"), jednorazowe=False)

    po = deklaracja.wylicz_narastajaco(conn, f"{rok}-01", f"{rok}-12")
    assert po.zaliczka_narastajaco == D("5700")
    # Roczny PIT-36L i grudniowa zaliczka narastająco liczą ten sam podatek.
    roczny = pit36l_roczny.wylicz(conn, rok)
    assert roczny.podatek_nalezny_roczny == po.zaliczka_narastajaco
    assert roczny.podstawa_opodatkowania == D("30000")


def test_zaliczka_narastajaco_po_odliczeniu_straty_skala(conn):
    # Skala 2026: 12 % i kwota zmniejszająca 3 600 zł. Dochód 80 000 zł daje
    # 12 % × 80 000 − 3 600 = 6 000 zł; po odliczeniu 50 000 zł podstawa to 30 000 zł,
    # czyli 12 % × 30 000 − 3 600 = 0 zł. Oczekiwane kwoty liczone ręcznie.
    rok = 2026
    _rok_z_dochodem(conn, rok, "skala", "80000.00")
    przed = deklaracja.wylicz_narastajaco(conn, f"{rok}-01", f"{rok}-12")
    assert przed.zaliczka_narastajaco == D("6000")
    strata = _strata_2025(conn)
    straty.wstaw_odliczenie(conn, strata_id=strata, rok=rok, kwota=D("50000"), jednorazowe=False)
    po = deklaracja.wylicz_narastajaco(conn, f"{rok}-01", f"{rok}-12")
    assert po.zaliczka_narastajaco == D("0")
    assert po.zaliczka_narastajaco == pit36_roczny.wylicz(conn, rok).podatek_nalezny_roczny


def _rok_ze_strata(conn, rok: int, koszt: str) -> None:
    """Rok z dochodem ujemnym: wpis kosztowy w kol. 12 (kol. 16 = kol. 14 + kol. 15 = 0),
    remanenty zerowe, miesiące zamknięte. Dochód = 0 − koszt."""
    _profil(conn, forma_opodatkowania="liniowy")
    _remanent_poczatkowy(conn, rok)
    conn.execute(
        """
        INSERT INTO kpir_wpis (
            rok, lp, miesiac, data_zdarzenia, kol4_nr_dowodu, kol6_nazwa, kol7_adres, kol8_opis,
            kol9_wartosc_sprzedanych_towarow, kol10_pozostale_przychody, kol11_razem_przychod,
            kol12_zakup_towarow, kol13_koszty_uboczne_zakupu, kol14_wynagrodzenia, kol15_pozostale_wydatki,
            kol16_razem_wydatki, kol17_wolna, kol18_koszty_br, kol19_uwagi, zrodlo_typ, miesiac_zamkniety
        ) VALUES (?, ?, ?, ?, 'RECZNY/1', 'Dostawca', 'ul. Testowa 1', 'koszt', 0, 0, 0, ?, 0, 0, 0, 0,
                  0, 0, '', 'dowod_wewnetrzny', 0)
        """,
        (rok, kpir_model._nastepny_lp(conn, rok), f"{rok}-01", f"{rok}-01-15", koszt),
    )
    conn.commit()
    _zamknij_rok(conn, rok)


def test_rok_2025_bez_odliczenia_bez_zmian(conn):
    # Rok 2025: brak odliczenia straty w ewidencji, zaliczka i podatek jak dotąd.
    # Strata z 2025 nie jest odliczana za 2025 (okres zaczyna się od roku 2026).
    rok = 2025
    _rok_z_dochodem(conn, rok, "liniowy", "80000.00")
    przed = deklaracja.wylicz_narastajaco(conn, f"{rok}-01", f"{rok}-12")
    _strata_2025(conn)
    po = deklaracja.wylicz_narastajaco(conn, f"{rok}-01", f"{rok}-12")
    assert po.zaliczka_narastajaco == przed.zaliczka_narastajaco == D("15200")
    assert pit36l_roczny.wylicz(conn, rok).strata_odliczona == D("0")


def test_odliczenie_ponad_dochod_roku_odmowa_w_zaliczce_nie_blokuje_a_w_zeznaniu_tak(conn):
    # Odliczenie za rok 2026 większe niż dochód roku 2026 (80 000 zł): zaliczka miesięczna
    # ogranicza je do dochodu narastająco i nie rzuca. Zeznanie roczne odmawia, bo suma
    # odliczeń przekracza dochód roku (art. 9 ust. 3).
    rok = 2026
    _rok_z_dochodem(conn, rok, "liniowy", "80000.00")
    strata = _strata_2025(conn)
    straty.wstaw_odliczenie(conn, strata_id=strata, rok=rok, kwota=D("90000"), jednorazowe=True)
    with pytest.raises(PodatkiError, match="przekraczają dochód"):
        pit36l_roczny.wylicz(conn, rok)


def test_zmiana_ksiag_po_wyliczeniu_straty_odmowa_nie_cicha_roznica(conn):
    # Strata wyliczona z ksiąg (-dochód), potem zmieniony wpis: zaliczka i zeznanie
    # muszą odmówić, a nie policzyć z nieaktualnej straty.
    rok_powstania = 2025
    _rok_ze_strata(conn, rok_powstania, "100000.00")
    strata_id = straty.wstaw_strate(
        conn,
        rok_powstania=rok_powstania,
        kwota=D("100000"),
        pochodzenie="ksiegi",
        odliczono_przed_programem=D("0"),
        uwagi=None,
    )
    straty.wstaw_odliczenie(conn, strata_id=strata_id, rok=2026, kwota=D("50000"), jednorazowe=False)
    # Zmiana księgi roku powstania: dochód 2025 zmieniony na -60 000 zł. Ta sama
    # ścieżka co `wylicz`: księgi roku są już zamknięte, więc porównanie kwoty ze stratą
    # odmawia (program nie cicho przelicza straty).
    conn.execute("UPDATE strata_z_lat SET kwota = '60000.00' WHERE id = ?", (strata_id,))
    with pytest.raises(PodatkiError, match="nie zgadza się z księgami"):
        deklaracja.wylicz_narastajaco(conn, "2026-01", "2026-12")
