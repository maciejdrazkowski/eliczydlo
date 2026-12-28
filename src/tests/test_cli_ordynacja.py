"""CLI `ordynacja pelnomocnictwo|interpretacja|pismo|mdr` (korespondencja z organem).

Skutek sprawdzany w bazie i w dzienniku zdarzeń, a terminy w wyjściu liczone ręcznie z przepisu:
komentarz przy każdym rachunku. Polecenie woła tę samą usługę co okno i strona (`klienci.polecenia`).
"""

from __future__ import annotations

from pathlib import Path

from tests.test_cli_dywidenda import _config_spolka
from tests.test_cli_podatki_profil import _polacz, _uruchom, repo  # noqa: F401  (fixtura profilu JDG)


def _wiersze(repo: Path, zapytanie: str) -> list[tuple]:
    _cfg, conn = _polacz(repo)
    try:
        return conn.execute(zapytanie).fetchall()
    finally:
        conn.close()


def test_pelnomocnictwo_zapis_odwolanie_i_lista(repo, capsys):  # noqa: F811
    assert _uruchom(
        repo, "ordynacja", "pelnomocnictwo", "dodaj", "--rodzaj", "szczegolne",
        "--pelnomocnik", "Jan Testowy", "--zakres", "VAT za 2027", "--od", "2027-01-01", "--do", "2027-12-31",
    ) == 0
    assert "Zapisano pełnomocnictwo nr 1." in capsys.readouterr().out
    assert _wiersze(
        repo, "SELECT rodzaj, pelnomocnik, data_od, data_do, data_odwolania FROM pelnomocnictwo"
    ) == [("szczegolne", "Jan Testowy", "2027-01-01", "2027-12-31", None)]
    assert _wiersze(repo, "SELECT operacja FROM dziennik_zdarzen WHERE encja = 'pelnomocnictwo'") == [
        ("pelnomocnictwo_dodane",)
    ]
    assert _uruchom(repo, "ordynacja", "pelnomocnictwo", "odwolaj", "--id", "1", "--data", "2027-06-30") == 0
    capsys.readouterr()
    assert _uruchom(repo, "ordynacja", "pelnomocnictwo", "lista") == 0
    wyjscie = capsys.readouterr().out
    assert "odwołane 2027-06-30" in wyjscie
    assert _wiersze(repo, "SELECT data_odwolania FROM pelnomocnictwo") == [("2027-06-30",)]


def test_pelnomocnictwo_koniec_przed_poczatkiem_odmawia_bez_wiersza(repo, capsys):  # noqa: F811
    kod = _uruchom(
        repo, "ordynacja", "pelnomocnictwo", "dodaj", "--rodzaj", "ogolne", "--pelnomocnik", "Jan",
        "--zakres", "wszystko", "--od", "2027-05-01", "--do", "2027-04-30",
    )
    assert kod == 1
    assert "BŁĄD" in capsys.readouterr().out
    assert _wiersze(repo, "SELECT COUNT(*) FROM pelnomocnictwo") == [(0,)]


def test_odwolanie_po_koncu_pelnomocnictwa_odmawia(repo, capsys):  # noqa: F811
    _uruchom(
        repo, "ordynacja", "pelnomocnictwo", "dodaj", "--rodzaj", "ogolne", "--pelnomocnik", "Jan",
        "--zakres", "wszystko", "--od", "2027-01-01", "--do", "2027-03-31",
    )
    capsys.readouterr()
    assert _uruchom(repo, "ordynacja", "pelnomocnictwo", "odwolaj", "--id", "1", "--data", "2027-04-01") == 1
    assert "BŁĄD" in capsys.readouterr().out
    assert _wiersze(repo, "SELECT data_odwolania FROM pelnomocnictwo") == [(None,)]


def test_interpretacja_wniosek_15_01_termin_15_04_bez_daty_nie_zaklada_milczenia(repo, capsys):  # noqa: F811
    # Art. 14d § 1: 15.01.2027 + 3 miesiące = 15.04.2027 (czw). Bez wydania i doręczenia program nie zakłada milczenia.
    # Opłata 40 zł (art. 14f § 1): 15.01 + 7 dni = 22.01.2027 (pt).
    assert _uruchom(
        repo, "ordynacja", "interpretacja", "dodaj", "--znak", "DKIS-1", "--zakres", "VAT na usługi",
        "--zlozenie", "2027-01-15",
    ) == 0
    capsys.readouterr()
    assert _uruchom(repo, "ordynacja", "interpretacja", "lista") == 0
    wyjscie = capsys.readouterr().out
    assert "termin wydania 2027-04-15" in wyjscie
    assert "stan: brak daty wydania i doręczenia, nie wiadomo, czy wydano" in wyjscie
    assert "milczenie nie ustalono" in wyjscie
    assert "milcząca od" not in wyjscie
    assert "opłata 40 zł do 2027-01-22" in wyjscie


def test_interpretacja_zmiana_przed_milczeniem_odmawia(repo, capsys):  # noqa: F811
    # Bez doręczenia milczenie działa dopiero po przyjęciu go w rejestrze (zamknięcie od 16.04.2027, art. 14o § 1).
    # Wtedy zmiana 15.04.2027 jest przed dniem milczenia: program odmawia i nie zapisuje daty zmiany (art. 14o § 2).
    _uruchom(
        repo, "ordynacja", "interpretacja", "dodaj", "--znak", "DKIS-2", "--zakres", "x", "--zlozenie", "2027-01-15",
    )
    assert _uruchom(
        repo, "ordynacja", "interpretacja", "zamknij", "--id", "1", "--zamkniecie", "przyjeta_milczaca",
        "--data", "2027-04-16",
    ) == 0
    capsys.readouterr()
    kod = _uruchom(
        repo, "ordynacja", "interpretacja", "zmiana", "--id", "1", "--data", "2027-04-15", "--rozliczenie", "kwartalne",
    )
    assert kod == 1
    wyjscie = capsys.readouterr().out
    assert "BŁĄD" in wyjscie
    assert "2027-04-16" in wyjscie
    assert _wiersze(repo, "SELECT data_zmiany FROM interpretacja_indywidualna") == [(None,)]


def test_interpretacja_doreczona_w_terminie_nie_ma_milczenia(repo, capsys):  # noqa: F811
    # Wniosek 15.01.2027, termin 15.04.2027. Doręczenie 01.03.2027 jest w terminie, więc art. 14o § 1 nie działa.
    _uruchom(
        repo, "ordynacja", "interpretacja", "dodaj", "--znak", "DKIS-5", "--zakres", "x", "--zlozenie", "2027-01-15",
    )
    _uruchom(repo, "ordynacja", "interpretacja", "doreczenie", "--id", "1", "--data", "2027-03-01")
    capsys.readouterr()
    _uruchom(repo, "ordynacja", "interpretacja", "lista")
    wyjscie = capsys.readouterr().out
    assert "bez milczenia" in wyjscie
    assert "milcząca" not in wyjscie


def test_interpretacja_zmiana_milczacej_bez_doreczenia_zapisuje_ochrone(repo, capsys):  # noqa: F811
    # Art. 14o § 2 w zw. z art. 14e: zmiana milczącej 10.05.2027 (II kwartał): ochrona do 30.09.2027 (art. 14m § 2 pkt 2).
    # Milczenie trzeba najpierw przyjąć w rejestrze (zamknięcie od 16.04.2027), zanim zmiana bez doręczenia je wykorzysta.
    _uruchom(
        repo, "ordynacja", "interpretacja", "dodaj", "--znak", "DKIS-6", "--zakres", "x", "--zlozenie", "2027-01-15",
    )
    assert _uruchom(
        repo, "ordynacja", "interpretacja", "zamknij", "--id", "1", "--zamkniecie", "przyjeta_milczaca",
        "--data", "2027-04-16",
    ) == 0
    assert _uruchom(
        repo, "ordynacja", "interpretacja", "zmiana", "--id", "1", "--data", "2027-05-10", "--rozliczenie", "kwartalne",
    ) == 0
    capsys.readouterr()
    _uruchom(repo, "ordynacja", "interpretacja", "lista")
    assert "ochrona do 2027-09-30" in capsys.readouterr().out


def test_dni_wylaczone_poprawione_po_dodaniu_przesuwaja_termin(repo, capsys):  # noqa: F811
    # Wniosek 15.01.2027 bez dni (termin 15.04.2027). Po wezwaniu o uzupełnienie dopisano 21 dni z art. 139 § 4:
    # 15.04.2027 + 21 dni = 06.05.2027 (czw), a milcząca od 07.05.2027.
    _uruchom(
        repo, "ordynacja", "interpretacja", "dodaj", "--znak", "DKIS-7", "--zakres", "x", "--zlozenie", "2027-01-15",
    )
    assert _uruchom(repo, "ordynacja", "interpretacja", "dni", "--id", "1", "--dni", "21") == 0
    # Milczenie przyjmuje człowiek, a program liczy od niego datę po przesunięciu terminu.
    assert _uruchom(
        repo, "ordynacja", "interpretacja", "zamknij", "--id", "1", "--zamkniecie", "przyjeta_milczaca",
        "--data", "2027-05-07",
    ) == 0
    capsys.readouterr()
    _uruchom(repo, "ordynacja", "interpretacja", "lista")
    wyjscie = capsys.readouterr().out
    assert "termin wydania 2027-05-06" in wyjscie
    assert "milcząca od 2027-05-07" in wyjscie
    assert _wiersze(repo, "SELECT dni_wylaczone FROM interpretacja_indywidualna") == [(21,)]


def test_zamkniety_wniosek_w_liscie_pokazuje_zamkniecie_a_nie_milczenie(repo, capsys):  # noqa: F811
    # Wniosek 15.01.2027 zamknięty 01.02.2027 jako bez rozpatrzenia (art. 14g § 1): lista ma pokazać zamknięcie,
    # a nie milczącą datę 16.04.2027, która by po zamknięciu nic nie znaczyła.
    _uruchom(
        repo, "ordynacja", "interpretacja", "dodaj", "--znak", "DKIS-8", "--zakres", "x", "--zlozenie", "2027-01-15",
    )
    assert _uruchom(
        repo, "ordynacja", "interpretacja", "zamknij", "--id", "1", "--zamkniecie", "bez_rozpatrzenia",
        "--data", "2027-02-01",
    ) == 0
    capsys.readouterr()
    _uruchom(repo, "ordynacja", "interpretacja", "lista")
    wyjscie = capsys.readouterr().out
    assert "stan: zamknięty: bez rozpatrzenia (art. 14g § 1) z dnia 2027-02-01" in wyjscie
    assert "bez milczenia" in wyjscie
    assert "milcząca od" not in wyjscie


def test_interpretacja_zmiana_kwartalna_ochrona_do_30_09_2027(repo, capsys):  # noqa: F811
    # Art. 14m § 2 pkt 2: zmiana 10.05.2027 (II kwartał), koniec kwartału 30.06.2027 i kwartał następny: 30.09.2027.
    _uruchom(
        repo, "ordynacja", "interpretacja", "dodaj", "--znak", "DKIS-3", "--zakres", "x", "--zlozenie", "2027-01-15",
    )
    _uruchom(repo, "ordynacja", "interpretacja", "doreczenie", "--id", "1", "--data", "2027-02-01")
    _uruchom(
        repo, "ordynacja", "interpretacja", "zmiana", "--id", "1", "--data", "2027-05-10", "--rozliczenie", "kwartalne",
    )
    capsys.readouterr()
    _uruchom(repo, "ordynacja", "interpretacja", "lista")
    assert "ochrona do 2027-09-30" in capsys.readouterr().out


def test_pismo_doreczone_10_03_z_terminem_7_dni_konczy_sie_17_03(repo, capsys):  # noqa: F811
    # art. 12 § 1: dzień 10.03.2027 się nie wlicza; 10.03 + 7 dni = 17.03.2027 (śr).
    assert _uruchom(
        repo, "ordynacja", "pismo", "dodaj", "--organ", "Urząd testowy", "--znak", "WSO.1",
        "--sposob", "bezposrednio", "--zdarzenie", "2027-03-10", "--termin-dni", "7",
    ) == 0
    capsys.readouterr()
    _uruchom(repo, "ordynacja", "pismo", "lista")
    assert "doręczone 2027-03-10, termin 2027-03-17" in capsys.readouterr().out


def test_pismo_termin_14_dni_z_sobota_przechodzi_na_poniedzialek(repo, capsys):  # noqa: F811
    # Doręczenie 27.02.2027 (sob), 14 dni: koniec 13.03.2027 to sobota, więc 15.03.2027 (pon). Art. 12 § 5.
    _uruchom(
        repo, "ordynacja", "pismo", "dodaj", "--organ", "Urząd testowy", "--znak", "WSO.2",
        "--sposob", "bezposrednio", "--zdarzenie", "2027-02-27", "--termin-dni", "14",
    )
    capsys.readouterr()
    _uruchom(repo, "ordynacja", "pismo", "lista")
    assert "termin 2027-03-15" in capsys.readouterr().out


def test_awizo_pierwsze_1_02_doreczone_15_02(repo, capsys):  # noqa: F811
    # art. 150 § 4 Ordynacji: 1.02.2027 + 14 dni = 15.02.2027 (pon).
    _uruchom(
        repo, "ordynacja", "pismo", "dodaj", "--organ", "Urząd testowy", "--znak", "WSO.3",
        "--sposob", "awizo", "--zdarzenie", "2027-02-01",
    )
    capsys.readouterr()
    _uruchom(repo, "ordynacja", "pismo", "lista")
    assert "doręczone 2027-02-15, zastępcze, brak daty odbioru" in capsys.readouterr().out


def test_awizo_podjete_przed_koncem_doreczone_w_dniu_podjecia(repo, capsys):  # noqa: F811
    _uruchom(
        repo, "ordynacja", "pismo", "dodaj", "--organ", "Urząd testowy", "--znak", "WSO.4",
        "--sposob", "awizo", "--zdarzenie", "2027-02-01", "--odebranie", "2027-02-09",
    )
    capsys.readouterr()
    _uruchom(repo, "ordynacja", "pismo", "lista")
    assert "doręczone 2027-02-09" in capsys.readouterr().out


def test_odebranie_pisma_bezposredniego_odmawia(repo, capsys):  # noqa: F811
    kod = _uruchom(
        repo, "ordynacja", "pismo", "dodaj", "--organ", "Urząd testowy", "--znak", "WSO.5",
        "--sposob", "bezposrednio", "--zdarzenie", "2027-03-10", "--odebranie", "2027-03-11",
    )
    assert kod == 1
    assert "BŁĄD" in capsys.readouterr().out


def test_odpowiedz_placowka_w_dniu_konca_zachowuje_termin_a_dzien_pozniej_nie(repo, capsys):  # noqa: F811
    # Art. 12 § 6 pkt 2: nadanie przed upływem terminu (17.03.2027) zachowuje termin, 18.03 już nie.
    _uruchom(
        repo, "ordynacja", "pismo", "dodaj", "--organ", "Urząd testowy", "--znak", "WSO.6",
        "--sposob", "bezposrednio", "--zdarzenie", "2027-03-10", "--termin-dni", "7",
    )
    assert _uruchom(
        repo, "ordynacja", "pismo", "odpowiedz", "--na", "1", "--organ", "Urząd testowy", "--znak", "nasz 1",
        "--sposob", "placowka", "--nadanie", "2027-03-17",
    ) == 0
    assert _uruchom(
        repo, "ordynacja", "pismo", "odpowiedz", "--na", "1", "--organ", "Urząd testowy", "--znak", "nasz 2",
        "--sposob", "placowka", "--nadanie", "2027-03-18",
    ) == 0
    capsys.readouterr()
    _uruchom(repo, "ordynacja", "pismo", "lista")
    wyjscie = capsys.readouterr().out
    assert "na wezwanie 1, zachowany" in wyjscie
    assert "na wezwanie 1, nie zachowany" in wyjscie


def test_odpowiedz_elektroniczna_bez_dowodu_nie_zachowuje_terminu(repo, capsys):  # noqa: F811
    _uruchom(
        repo, "ordynacja", "pismo", "dodaj", "--organ", "Urząd testowy", "--znak", "WSO.7",
        "--sposob", "bezposrednio", "--zdarzenie", "2027-03-10", "--termin-dni", "7",
    )
    capsys.readouterr()
    assert _uruchom(
        repo, "ordynacja", "pismo", "odpowiedz", "--na", "1", "--organ", "Urząd testowy", "--znak", "nasz",
        "--sposob", "e_doreczenie", "--nadanie", "2027-03-16",
    ) == 0
    _uruchom(repo, "ordynacja", "pismo", "lista")
    assert "na wezwanie 1, nie zachowany" in capsys.readouterr().out


def test_odpowiedz_bez_wezwania_z_terminem_odmawia(repo, capsys):  # noqa: F811
    _uruchom(
        repo, "ordynacja", "pismo", "dodaj", "--organ", "Urząd testowy", "--znak", "WSO.8",
        "--sposob", "bezposrednio", "--zdarzenie", "2027-03-10",
    )
    capsys.readouterr()
    kod = _uruchom(
        repo, "ordynacja", "pismo", "odpowiedz", "--na", "1", "--organ", "Urząd testowy", "--znak", "nasz",
        "--sposob", "placowka", "--nadanie", "2027-03-17",
    )
    assert kod == 1
    assert "BŁĄD" in capsys.readouterr().out


def test_mdr_schemat_promotor_30_dni_z_sobota_na_poniedzialek(repo, capsys):  # noqa: F811
    # art. 86b § 1: 30 dni od 1.10.2026 to 31.10.2026 (sob), więc 2.11.2026 (pon; 1.11 to święto).
    assert _uruchom(
        repo, "ordynacja", "mdr", "schemat", "--rola", "promotor", "--zdarzenie", "2026-10-01",
    ) == 0
    capsys.readouterr()
    _uruchom(repo, "ordynacja", "mdr", "lista")
    assert "termin 2026-11-02" in capsys.readouterr().out
    assert _wiersze(repo, "SELECT rodzaj, rola, podstawa FROM mdr_informacja") == [("schemat", "promotor", None)]


def test_mdr_korzystajacy_bez_podstawy_odmawia(repo, capsys):  # noqa: F811
    kod = _uruchom(repo, "ordynacja", "mdr", "schemat", "--rola", "korzystajacy", "--zdarzenie", "2026-10-01")
    assert kod == 1
    assert "BŁĄD" in capsys.readouterr().out
    assert _wiersze(repo, "SELECT COUNT(*) FROM mdr_informacja") == [(0,)]


def test_mdr_stosowanie_2026_termin_30_04_2027_i_przekazanie(repo, capsys):  # noqa: F811
    # art. 86j § 1: do końca czwartego miesiąca po roku 2026, czyli 30.04.2027 (pt).
    assert _uruchom(
        repo, "ordynacja", "mdr", "stosowanie", "--koniec-okresu", "2026-12-31", "--nsp", "NSP-123",
        "--korzysc", "1500,5",
    ) == 0
    capsys.readouterr()
    _uruchom(repo, "ordynacja", "mdr", "lista")
    assert "termin 2027-04-30" in capsys.readouterr().out
    assert _uruchom(repo, "ordynacja", "mdr", "przekaz", "--id", "1", "--data", "2027-04-20") == 0
    assert _wiersze(repo, "SELECT rok, nsp, korzysc, przekazano FROM mdr_informacja") == [
        (2026, "NSP-123", "1500.50", "2027-04-20")
    ]


def test_mdr_stosowanie_roku_podatkowego_do_30_06_2027_termin_2_11_2027(repo, capsys):  # noqa: F811
    # art. 86j § 1 pkt 1: cztery miesiące po 30.06.2027 to koniec października 2027, czyli 31.10.2027 (niedziela).
    # 1.11.2027 to święto (pon), więc termin przechodzi na 2.11.2027 (wt), art. 12 § 5.
    assert _uruchom(
        repo, "ordynacja", "mdr", "stosowanie", "--koniec-okresu", "2027-06-30", "--nsp", "NSP-9",
    ) == 0
    capsys.readouterr()
    _uruchom(repo, "ordynacja", "mdr", "lista")
    assert "termin 2027-11-02" in capsys.readouterr().out


def test_odpowiedz_przez_e_us_i_w_urzedzie_zachowuje_termin_datą_zlozenia(repo, capsys):  # noqa: F811
    # Wezwanie doręczone 10.03.2027, 7 dni: termin 17.03.2027 (śr). Złożenie 16.03 na konto e-US zachowuje termin,
    # złożenie 18.03 w urzędzie już nie (art. 168 § 1 i art. 12 § 1).
    _uruchom(
        repo, "ordynacja", "pismo", "dodaj", "--organ", "Urząd testowy", "--znak", "WSO.10",
        "--sposob", "bezposrednio", "--zdarzenie", "2027-03-10", "--termin-dni", "7",
    )
    assert _uruchom(
        repo, "ordynacja", "pismo", "odpowiedz", "--na", "1", "--organ", "Urząd testowy", "--znak", "nasz 5",
        "--sposob", "e_us", "--nadanie", "2027-03-16",
    ) == 0
    assert _uruchom(
        repo, "ordynacja", "pismo", "odpowiedz", "--na", "1", "--organ", "Urząd testowy", "--znak", "nasz 6",
        "--sposob", "urzad", "--nadanie", "2027-03-18",
    ) == 0
    capsys.readouterr()
    _uruchom(repo, "ordynacja", "pismo", "lista")
    wyjscie = capsys.readouterr().out
    assert "na wezwanie 1, zachowany" in wyjscie
    assert "na wezwanie 1, nie zachowany" in wyjscie


def test_pismo_termin_zapisany_jako_data_odmawia_bez_wiersza(repo, capsys):  # noqa: F811
    # 20270324 wpisane w pole liczby dni: zapis musi odmówić, zanim trafi do bazy (inaczej odczyt rejestru pada).
    kod = _uruchom(
        repo, "ordynacja", "pismo", "dodaj", "--organ", "Urząd testowy", "--znak", "WSO.9",
        "--sposob", "bezposrednio", "--zdarzenie", "2027-03-10", "--termin-dni", "20270324",
    )
    assert kod == 1
    assert "BŁĄD" in capsys.readouterr().out
    assert _wiersze(repo, "SELECT COUNT(*) FROM pismo_organu") == [(0,)]


def test_dowod_dopisany_do_odpowiedzi_e_doreczenie_zachowuje_termin(repo, capsys):  # noqa: F811
    _uruchom(
        repo, "ordynacja", "pismo", "dodaj", "--organ", "Urząd testowy", "--znak", "WSO.11",
        "--sposob", "bezposrednio", "--zdarzenie", "2027-03-10", "--termin-dni", "7",
    )
    _uruchom(
        repo, "ordynacja", "pismo", "odpowiedz", "--na", "1", "--organ", "Urząd testowy", "--znak", "nasz 7",
        "--sposob", "e_doreczenie", "--nadanie", "2027-03-16",
    )
    capsys.readouterr()
    _uruchom(repo, "ordynacja", "pismo", "lista")
    assert "na wezwanie 1, nie zachowany" in capsys.readouterr().out
    assert _uruchom(repo, "ordynacja", "pismo", "dowod", "--id", "2", "--data", "2027-03-16") == 0
    capsys.readouterr()
    _uruchom(repo, "ordynacja", "pismo", "lista")
    assert "na wezwanie 1, zachowany" in capsys.readouterr().out


def test_uniewaznienie_pelnomocnictwa_zostaje_na_liscie_i_blokuje_odwolanie(repo, capsys):  # noqa: F811
    _uruchom(
        repo, "ordynacja", "pelnomocnictwo", "dodaj", "--rodzaj", "ogolne", "--pelnomocnik", "Jan",
        "--zakres", "wszystko", "--od", "2027-01-01",
    )
    capsys.readouterr()
    assert _uruchom(
        repo, "ordynacja", "pelnomocnictwo", "uniewaznij", "--id", "1", "--data", "2027-02-10",
        "--powod", "literówka w zakresie",
    ) == 0
    assert "Unieważniono pełnomocnictwo nr 1 z dnia 2027-02-10: literówka w zakresie." in capsys.readouterr().out
    assert _wiersze(repo, "SELECT uniewazniono, powod_uniewazniania FROM pelnomocnictwo") == [
        ("2027-02-10", "literówka w zakresie")
    ]
    assert _wiersze(
        repo, "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'pelnomocnictwo_uniewazniono'"
    ) == [(1,)]
    _uruchom(repo, "ordynacja", "pelnomocnictwo", "lista")
    assert "unieważnienie: unieważniono 2027-02-10: literówka w zakresie" in capsys.readouterr().out
    # Wpis unieważniony zostaje w bazie bez zmian: odwołanie po unieważnieniu odmawia.
    assert _uruchom(repo, "ordynacja", "pelnomocnictwo", "odwolaj", "--id", "1", "--data", "2027-03-01") == 1
    assert "BŁĄD" in capsys.readouterr().out
    assert _wiersze(repo, "SELECT data_odwolania FROM pelnomocnictwo") == [(None,)]


def test_lista_interpretacji_podaje_date_wydania_i_nie_pisze_o_braku_doreczenia(repo, capsys):  # noqa: F811
    # Wniosek 15.01.2027, termin 15.04.2027. Doręczony 20.04.2027 po terminie, bez daty wydania: stan nieznany.
    # Data doręczenia już jest, więc komunikat mówi tylko, że milczenia nie ustalono.
    _uruchom(
        repo, "ordynacja", "interpretacja", "dodaj", "--znak", "DKIS-3", "--zakres", "x", "--zlozenie", "2027-01-15",
    )
    _uruchom(repo, "ordynacja", "interpretacja", "doreczenie", "--id", "1", "--data", "2027-04-20")
    # Wniosek 15.01.2027 z wydaniem 10.04.2027 w terminie: data wydania ma być w liście.
    _uruchom(
        repo, "ordynacja", "interpretacja", "dodaj", "--znak", "DKIS-4", "--zakres", "x", "--zlozenie", "2027-01-15",
    )
    _uruchom(repo, "ordynacja", "interpretacja", "wydanie", "--id", "2", "--data", "2027-04-10")
    capsys.readouterr()
    assert _uruchom(repo, "ordynacja", "interpretacja", "lista") == 0
    wyjscie = capsys.readouterr().out
    assert "wydana: brak, doręczona: 2027-04-20, milczenie nie ustalono," in wyjscie
    assert "brak daty wydania i doręczenia" not in wyjscie
    assert "wydana: 2027-04-10, doręczona: brak, bez milczenia," in wyjscie


def test_ochrona_spolki_konczy_sie_z_jej_rokiem_podatkowym_art_14m(tmp_path, capsys):  # noqa: F811
    # Spółka, okres obrotowy 01.07.2026 do 30.06.2027. Wniosek złożony 15.01.2027, doręczenie 01.03.2027 (w terminie 15.04.2027),
    # zmiana doręczona 10.05.2027. Art. 14m § 2 pkt 1: ochrona do końca roku podatkowego, czyli do 30.06.2027, nie do 31.12.2027.
    _config_spolka(tmp_path)
    assert _uruchom(
        tmp_path, "ksiegi", "okres", "otworz", "--nazwa", "2026-2027", "--od", "2026-07-01", "--do", "2027-06-30",
    ) == 0
    assert _uruchom(
        tmp_path, "ordynacja", "interpretacja", "dodaj", "--znak", "DKIS-S1", "--zakres", "x", "--zlozenie", "2027-01-15",
    ) == 0
    assert _uruchom(tmp_path, "ordynacja", "interpretacja", "doreczenie", "--id", "1", "--data", "2027-03-01") == 0
    assert _uruchom(
        tmp_path, "ordynacja", "interpretacja", "zmiana", "--id", "1", "--data", "2027-05-10", "--rozliczenie", "roczne",
    ) == 0
    capsys.readouterr()
    assert _uruchom(tmp_path, "ordynacja", "interpretacja", "lista") == 0
    assert "ochrona do 2027-06-30" in capsys.readouterr().out


def test_zmiana_spolki_bez_okresu_obrotowego_odmawia_bez_zapisu(tmp_path, capsys):  # noqa: F811
    # Spółka bez okresu obejmującego 10.05.2027: nie wiadomo, do końca którego roku trwa ochrona. Program odmawia i nie
    # zapisuje daty zmiany, bo nie zgaduje końca roku podatkowego.
    _config_spolka(tmp_path)
    assert _uruchom(
        tmp_path, "ordynacja", "interpretacja", "dodaj", "--znak", "DKIS-S2", "--zakres", "x", "--zlozenie", "2027-01-15",
    ) == 0
    assert _uruchom(tmp_path, "ordynacja", "interpretacja", "doreczenie", "--id", "1", "--data", "2027-03-01") == 0
    capsys.readouterr()
    kod = _uruchom(
        tmp_path, "ordynacja", "interpretacja", "zmiana", "--id", "1", "--data", "2027-05-10", "--rozliczenie", "roczne",
    )
    assert kod == 1
    wyjscie = capsys.readouterr().out
    assert "BŁĄD" in wyjscie
    assert "Nie ma okresu obrotowego obejmującego 2027-05-10" in wyjscie
    assert _wiersze(tmp_path, "SELECT data_zmiany FROM interpretacja_indywidualna") == [(None,)]
