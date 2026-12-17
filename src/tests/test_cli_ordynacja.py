"""CLI `ordynacja pelnomocnictwo|interpretacja|pismo|mdr` (korespondencja z organem).

Skutek sprawdzany w bazie i w dzienniku zdarzeń, a terminy w wyjściu liczone ręcznie z przepisu:
komentarz przy każdym rachunku. Polecenie woła tę samą usługę co okno i strona (`klienci.polecenia`).
"""

from __future__ import annotations

from pathlib import Path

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


def test_interpretacja_wniosek_15_01_termin_15_04_i_milczaca_16_04(repo, capsys):  # noqa: F811
    # Art. 14d § 1: 15.01.2027 + 3 miesiące = 15.04.2027 (czw). Art. 14o § 1: milcząca od 16.04.2027.
    # Opłata 40 zł (art. 14f § 1): 15.01 + 7 dni = 22.01.2027 (pt).
    assert _uruchom(
        repo, "ordynacja", "interpretacja", "dodaj", "--znak", "DKIS-1", "--zakres", "VAT na usługi",
        "--zlozenie", "2027-01-15",
    ) == 0
    capsys.readouterr()
    assert _uruchom(repo, "ordynacja", "interpretacja", "lista") == 0
    wyjscie = capsys.readouterr().out
    assert "termin wydania 2027-04-15" in wyjscie
    assert "milcząca od 2027-04-16" in wyjscie
    assert "opłata 40 zł do 2027-01-22" in wyjscie


def test_interpretacja_zmiana_bez_doreczenia_odmawia(repo, capsys):  # noqa: F811
    _uruchom(
        repo, "ordynacja", "interpretacja", "dodaj", "--znak", "DKIS-2", "--zakres", "x", "--zlozenie", "2027-01-15",
    )
    capsys.readouterr()
    kod = _uruchom(
        repo, "ordynacja", "interpretacja", "zmiana", "--id", "1", "--data", "2027-05-10", "--rozliczenie", "kwartalne",
    )
    assert kod == 1
    assert "BŁĄD" in capsys.readouterr().out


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
    assert "doręczone 2027-02-15" in capsys.readouterr().out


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
        repo, "ordynacja", "mdr", "stosowanie", "--rok", "2026", "--nsp", "NSP-123", "--korzysc", "1500,5",
    ) == 0
    capsys.readouterr()
    _uruchom(repo, "ordynacja", "mdr", "lista")
    assert "termin 2027-04-30" in capsys.readouterr().out
    assert _uruchom(repo, "ordynacja", "mdr", "przekaz", "--id", "1", "--data", "2027-04-20") == 0
    assert _wiersze(repo, "SELECT rok, nsp, korzysc, przekazano FROM mdr_informacja") == [
        (2026, "NSP-123", "1500.50", "2027-04-20")
    ]
