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
    _umowa_pit11,
    _wplac_zdrowotna,
    _zaksieguj_przychod,
    _zamknij_rok,
    conn,
)

D = Decimal


@pytest.fixture(autouse=True)
def _pit11_zerowe_2026(conn):
    """PIT-11 z umowy o pracę za 2026 z zerami (zbieg 05 10 sieje fixtura
    `conn` z modułu daniny): scalony PIT-36 skali wymaga wpisu przy zbiegu,
    a testy straty liczą wyłącznie działalność. Testy daniny za 2027 wpisują
    PIT-11 za swój rok osobno (`_umowa_pit11(conn, rok)`)."""
    from tests.stare_fikstury import zasiej_pit11_bez_wyplat

    zasiej_pit11_bez_wyplat(conn, rok=2026)

def _strata_2025(conn) -> int:
    return straty.wstaw_strate(
        conn,
        rok_powstania=2025,
        kwota=D("100000"),
        pochodzenie="reczne",
        odliczono_przed_programem=D("0"),
        jednorazowe_przed_programem=False,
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
    _umowa_pit11(conn, rok)  # PIT-11: dochód 90 000 po składkach (zbieg wymaga wpisu)
    strata = _strata_2025(conn)
    straty.wstaw_odliczenie(conn, strata_id=strata, rok=rok, kwota=D("50000"), jednorazowe=False)

    dane = danina_solidarnosciowa.wylicz(conn, rok)
    # (80 000 − 50 000) + 90 000 z PIT-11 = 120 000, zaokrąglone raz.
    assert dane.podstawa_zrodlowa == D("120000")


def test_wydruk_pit36_przy_odliczeniu_straty_mowi_o_zaliczkach(conn):
    rok = 2026
    _rok_z_dochodem(conn, rok, "skala", "80000.00")
    # Przed odliczeniem wydruk nie ma zastrzeżenia o zaliczkach liczonych od dochodu po stracie.
    assert straty.ZASTRZEZENIE_ZALICZKI_PRZY_STRACIE not in pit36_roczny.formatuj_wydruk(
        pit36_roczny.wylicz(conn, rok)
    )

    strata = _strata_2025(conn)
    straty.wstaw_odliczenie(conn, strata_id=strata, rok=rok, kwota=D("50000"), jednorazowe=False)

    wydruk = pit36_roczny.formatuj_wydruk(pit36_roczny.wylicz(conn, rok))
    assert "| Strata z lat ubiegłych odliczona (art. 9 ust. 3) | 50000.00 zł |" in wydruk
    assert straty.ZASTRZEZENIE_ZALICZKI_PRZY_STRACIE in wydruk
    assert "narastająco od dochodu pomniejszonego o odliczoną stratę" in wydruk


def test_wydruk_pit36l_przy_odliczeniu_straty_mowi_o_zaliczkach(conn):
    rok = 2026
    _rok_z_dochodem(conn, rok, "liniowy", "80000.00")
    _wplac_zdrowotna(conn, rok, "1500.00")
    # Przed odliczeniem wydruk nie ma zastrzeżenia o zaliczkach liczonych od dochodu po stracie.
    assert straty.ZASTRZEZENIE_ZALICZKI_PRZY_STRACIE not in pit36l_roczny.formatuj_wydruk(
        pit36l_roczny.wylicz(conn, rok)
    )

    strata = _strata_2025(conn)
    straty.wstaw_odliczenie(conn, strata_id=strata, rok=rok, kwota=D("50000"), jednorazowe=False)

    wydruk = pit36l_roczny.formatuj_wydruk(pit36l_roczny.wylicz(conn, rok))
    assert "| Strata z lat ubiegłych odliczona (art. 9 ust. 3) | 50000.00 zł |" in wydruk
    assert straty.ZASTRZEZENIE_ZALICZKI_PRZY_STRACIE in wydruk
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


def _rok_ze_strata(conn, rok: int, koszt: str, *, forma: str = "liniowy") -> None:
    """Rok z dochodem ujemnym: wpis kosztowy w kol. 12 (kol. 16 = kol. 14 + kol. 15 = 0),
    remanenty zerowe, miesiące zamknięte. Dochód = 0 − koszt."""
    _profil(conn, forma_opodatkowania=forma)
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


def test_rok_powstania_bez_odliczenia_bez_zmian(conn):
    # Rok powstania straty nie dostaje odliczenia z ewidencji: okres odliczenia zaczyna się od roku po roku
    # powstania, więc suma odliczeń roku 2026 dla straty z 2026 jest zerem, a PIT-36L 2026 nie ma odliczonej straty.
    # Test liczy to w roku 2026, bo tylko dla niego są w bazie reguły PIT_STRATA_* (dla 2025 ich nie ma).
    rok = 2026
    _rok_z_dochodem(conn, rok, "liniowy", "80000.00")
    strata_id = straty.wstaw_strate(
        conn,
        rok_powstania=rok,
        kwota=D("100000"),
        pochodzenie="reczne",
        odliczono_przed_programem=D("0"),
        jednorazowe_przed_programem=False,
        uwagi=None,
    )
    assert straty.suma_odliczen_roku(conn, rok) == D("0")
    assert straty.odliczone_w_roku(conn, rok) == D("0")
    # Dolna granica okna (art. 9 ust. 3 ustawy o PIT: rok_powstania < rok <= rok_powstania + lata): rok powstania
    # 2026 nie przyjmuje odliczenia. Maksimum dla tego roku to 0 (dochod 80 000 zł nie ma tu znaczenia), a zestaw
    # z jednym odliczeniem odmawia kodem strata_poza_okresem. Bez dolnej granicy (`rok_powstania <= rok`) test pada.
    strata = straty.wczytaj_strate(conn, strata_id)
    assert strata is not None
    assert straty.maks_odliczenie(strata, [], rok, jednorazowe=False, dochod_roku=D("80000")) == D("0")
    odliczenie = straty.Odliczenie(id=1, strata_id=strata_id, rok=rok, kwota=D("1"), jednorazowe=False)
    with pytest.raises(PodatkiError) as blad:
        straty.sprawdz_odliczenia(strata, [odliczenie])
    assert blad.value.kod == "podatki.strata_poza_okresem"

def test_odliczenie_ponad_dochod_roku_odmowa_w_zaliczce_nie_blokuje_a_w_zeznaniu_tak(conn):
    # Odliczenie 90 000 zł za 2026 przy dochodzie roku 80 000 zł, dochód rozłożony na miesiące:
    # 30 000 zł (styczeń), 30 000 zł (luty), 20 000 zł (marzec). W pierwszych miesiącach dochód
    # narastająco jest mniejszy od odliczenia, więc zaliczka odlicza tylko tyle, ile go jest, i nie rzuca.
    # Ręcznie: podstawa w każdym miesiącu to dochód − min(90 000; dochód) = 0 zł, zaliczka 19 % × 0 = 0 zł.
    # Zeznanie roczne odmawia, bo suma odliczeń przekracza dochód roku (art. 9 ust. 3).
    rok = 2026
    _profil(conn, forma_opodatkowania="liniowy")
    _remanent_poczatkowy(conn, rok)
    _zaksieguj_przychod(conn, f"{rok}-01", "30000.00", 1)
    _zaksieguj_przychod(conn, f"{rok}-02", "30000.00", 2)
    _zaksieguj_przychod(conn, f"{rok}-03", "20000.00", 3)
    _zamknij_rok(conn, rok)
    strata = _strata_2025(conn)
    straty.wstaw_odliczenie(conn, strata_id=strata, rok=rok, kwota=D("90000"), jednorazowe=True)

    narastajaco = {m: deklaracja.wylicz_narastajaco(conn, f"{rok}-01", f"{rok}-{m:02d}") for m in range(1, 13)}
    assert [narastajaco[m].dochod_narastajaco for m in (1, 2, 3, 12)] == [
        D("30000"),
        D("60000"),
        D("80000"),
        D("80000"),
    ]
    assert all(wynik.zaliczka_narastajaco == D("0") for wynik in narastajaco.values())

    with pytest.raises(PodatkiError, match="przekraczają dochód") as blad:
        pit36l_roczny.wylicz(conn, rok)
    assert blad.value.kod == "podatki.strata_przekracza_dochod"


def test_zmiana_ksiag_po_wyliczeniu_straty_odmowa_nie_cicha_roznica(conn):
    # Strata 100 000 zł wyliczona z ksiąg roku 2025, odliczenie 50 000 zł za 2026. Potem
    # zmieniony wpis kosztowy 2025: dochód roku powstania to −60 000 zł, a strata zapisana
    # 100 000 zł. Zgodność z księgami jest sprawdzana przed limitem, więc odmowa dotyczy
    # rozjazdu, nie kwoty odliczenia (50 000 zł nadal mieści się w 50% zapisanej straty).
    rok_powstania = 2025
    _rok_ze_strata(conn, rok_powstania, "100000.00")
    strata_id = straty.wstaw_strate(
        conn,
        rok_powstania=rok_powstania,
        kwota=D("100000"),
        pochodzenie="ksiegi",
        odliczono_przed_programem=D("0"),
        jednorazowe_przed_programem=False,
        uwagi=None,
    )
    straty.wstaw_odliczenie(conn, strata_id=strata_id, rok=2026, kwota=D("50000"), jednorazowe=False)
    conn.execute("UPDATE kpir_wpis SET kol12_zakup_towarow = '60000.00' WHERE rok = ?", (rok_powstania,))
    conn.commit()
    with pytest.raises(PodatkiError, match="nie zgadza się z księgami") as blad:
        deklaracja.wylicz_narastajaco(conn, "2026-01", "2026-12")
    assert blad.value.kod == "podatki.strata_niezgodna_z_ksiegami"


def test_wyliczenie_z_ksiag_roku_z_dodatnim_dochodem_odmowa(conn):
    # Księgi 2025 zamknięte z dochodem +80 000 zł: straty nie ma, więc "z ksiąg"
    # odmawia (art. 9 ust. 3: strata to nadwyżka kosztów nad dochodem). Program
    # nie zapisuje straty zerowej ani nie zgaduje, że rok stratny.
    rok = 2025
    _rok_z_dochodem(conn, rok, "skala", "80000.00")
    with pytest.raises(PodatkiError, match="nie ma straty") as blad:
        straty.strata_z_ksiag(conn, rok)
    assert blad.value.kod == "podatki.strata_brak_w_roku"


def test_usuniecie_straty_z_odliczeniem_odmowa(conn):
    # Strata z odliczeniem nie znika cicho: najpierw trzeba usunąć odliczenia,
    # bo inaczej zostałyby odliczenia wskazujące na nieistniejącą stratę.
    strata = _strata_2025(conn)
    straty.wstaw_odliczenie(conn, strata_id=strata, rok=2026, kwota=D("50000"), jednorazowe=False)
    with pytest.raises(PodatkiError, match="ma odliczenia") as blad:
        straty.usun_strate(conn, strata)
    assert blad.value.kod == "podatki.strata_ma_odliczenia"
    assert straty.wczytaj_strate(conn, strata) is not None


def test_zmiana_ksiag_na_dochod_nieujemny_odmowa_niezgodnoscia_nie_brakiem_straty(conn):
    # Strata 100 000 zł z ksiąg roku 2025, potem wpis z dodatnim przychodem:
    # dochód roku powstania staje się nieujemny, więc "strata roku" nie istnieje.
    # Odmowa musi NAZYWAĆ rozjazd zapisu z księgami (niezgodność), nie brak
    # straty: wiersz w ewidencji stał się nieprawdziwy względem ksiąg, a rok
    # bez straty to inne zdanie, które sugerowałoby, że straty nigdy nie było.
    rok_powstania = 2025
    _rok_ze_strata(conn, rok_powstania, "100000.00")
    strata_id = straty.wstaw_strate(
        conn,
        rok_powstania=rok_powstania,
        kwota=D("100000"),
        pochodzenie="ksiegi",
        odliczono_przed_programem=D("0"),
        jednorazowe_przed_programem=False,
        uwagi=None,
    )
    conn.execute("UPDATE kpir_wpis SET kol11_razem_przychod = '200000.00' WHERE rok = ?", (rok_powstania,))
    conn.commit()
    strata = straty.wczytaj_strate(conn, strata_id)
    assert strata is not None
    with pytest.raises(PodatkiError, match="nie zgadza się z") as blad:
        straty.sprawdz_zgodnosc_z_ksiegami(conn, strata)
    assert blad.value.kod == "podatki.strata_niezgodna_z_ksiegami"


def test_danina_2026_kwota_liczona_z_podstawy_przed_odliczeniem(conn):
    # Dochód 1 600 000 zł, prog 1 000 000 zł, stawka 4%. PIT-36 liczy odliczenie
    # (podstawa 1 550 000 zł), ale danina za 2026 liczy podstawa PRZED odliczeniem
    # (art. 30h ust. 2 t.j. 592 nie wymienia straty): (1 600 000 − 1 000 000) × 4%
    # = 24 000,00 zł. Liczby oczekiwane policzone ręcznie.
    rok = 2026
    _rok_z_dochodem(conn, rok, "skala", "1600000.00")
    strata = _strata_2025(conn)
    straty.wstaw_odliczenie(conn, strata_id=strata, rok=rok, kwota=D("50000"), jednorazowe=False)

    assert pit36_roczny.wylicz(conn, rok).podstawa_opodatkowania == D("1550000")
    dane = danina_solidarnosciowa.wylicz(conn, rok)
    assert dane.podstawa_zrodlowa == D("1600000")
    assert dane.nadwyzka == D("600000")
    assert dane.danina_nalezna == D("24000")


def test_danina_2027_kwota_liczona_z_podstawy_po_odliczeniu(conn):
    # Ten sam układ za 2027: podstawa daniny PO odliczeniu straty (Dz.U. 2026
    # poz. 1585, art. 1 pkt 14 lit. a w zw. z art. 4 ust. 1 pkt 4 — stosowane
    # po raz pierwszy do daniny z terminem zapłaty 2.05.2028).
    rok = 2027
    _rok_z_dochodem(conn, rok, "skala", "1600000.00")
    _umowa_pit11(conn, rok)  # PIT-11: dochód 90 000 po składkach (zbieg wymaga wpisu)
    strata = _strata_2025(conn)
    straty.wstaw_odliczenie(conn, strata_id=strata, rok=rok, kwota=D("50000"), jednorazowe=False)

    dane = danina_solidarnosciowa.wylicz(conn, rok)
    # Podstawa PO odliczeniu straty, z dochodem z PIT-11: (1 600 000 − 50 000)
    # + 90 000 = 1 640 000; nadwyżka 640 000 × 4% = 25 600 zł.
    assert dane.podstawa_zrodlowa == D("1640000")
    assert dane.nadwyzka == D("640000")
    assert dane.danina_nalezna == D("25600")


def test_wydruk_pit36l_przy_stracie_pokazuje_kwote_i_wpis_do_ewidencji(conn):
    rok = 2026
    _rok_ze_strata(conn, rok, "10000.00")

    wydruk = pit36l_roczny.formatuj_wydruk(pit36l_roczny.wylicz(conn, rok))
    assert "| Strata roku z działalności (PIT-36L poz. 31, PIT/B poz. 10, 25 i 33) | 10000.00 zł |" in wydruk
    assert "`straty z-ksiag --rok-powstania 2026`" in wydruk


def test_wydruk_pit36_przy_stracie_pokazuje_kwote_i_wpis_do_ewidencji(conn):
    rok = 2026
    _rok_ze_strata(conn, rok, "10000.00", forma="skala")

    wydruk = pit36_roczny.formatuj_wydruk(pit36_roczny.wylicz(conn, rok))
    assert "| Strata roku z działalności (numeru pozycji wzoru PIT-36 program nie zna) | 10000.00 zł |" in wydruk
    assert "`straty z-ksiag --rok-powstania 2026`" in wydruk


def test_strata_roku_z_ksiag_to_wpis_ewidencji_z_ktorego_idzie_odliczenie_w_2027(conn):
    # Strata 10 000 zł z 2026 wpisana z zamkniętych ksiąg, potem odliczenie za 2027.
    # Limit 50 % z rejestru: 5 000 zł, a 6 000 zł przekracza go i jest odmawiane.
    rok = 2026
    _rok_ze_strata(conn, rok, "10000.00")
    strata_id = straty.wstaw_strate(
        conn,
        rok_powstania=rok,
        kwota=D("10000.00"),
        pochodzenie="ksiegi",
        odliczono_przed_programem=D("0"),
        jednorazowe_przed_programem=False,
        uwagi=None,
    )
    strata = straty.wczytaj_strate(conn, strata_id)
    assert strata is not None
    assert straty.maks_odliczenie(strata, [], 2027, jednorazowe=False, dochod_roku=D("20000")) == D("5000")
    with pytest.raises(PodatkiError) as blad:
        straty.sprawdz_odliczenia(strata, [straty.Odliczenie(id=1, strata_id=strata_id, rok=2027, kwota=D("6000"), jednorazowe=False)])
    assert blad.value.kod == "podatki.strata_limit_udzialu"
