"""Wymiar etatu w umowie o pracę (migracja 0104) i jego skutki: minimum z art. 45 ust. 1 tylko przy
pełnym etacie, odmowy zasiłku i DRA przy braku wymiaru, III.B p3 w DRA oraz korekta umowy z DRA.

Przepisy: ustawa zasiłkowa, t.j. Dz.U. 2026 poz. 854, art. 45 ust. 1 (minimum z art. 45 dotyczy pracy
w pełnym wymiarze czasu pracy), art. 31 ust. 2 (70 % za urlop rodzicielski, 319), art. 31 ust. 3a i 3c
(podwyższenie do świadczenia rodzicielskiego 1000,00 zł, art. 17c ust. 5 ustawy o świadczeniach
rodzinnych). Wartości oczekiwane policzono ręcznie w komentarzach, nie odczytano z programu.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from lxml import etree

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import db, dziennik
from eliczydlo.place import kartoteka as place_kartoteka
from eliczydlo.place import lista as place_lista
from eliczydlo.uslugi import place as uslugi_place
from eliczydlo.uslugi import zlozenia as uslugi_zlozenia
from eliczydlo.uslugi import zus as uslugi_zus
from tests.conftest import oznacz_podmiot
from tests.test_zus_kedu_platnika import (
    DZIS,
    _cfg,
    _dziennik_zasilku,
    _lista_z_pozycjami,
    _lista_zatwierdzona,
    _osoba,
    _pesel_nr,
    _pole,
    _stopa_od_2025,
    _zasilek,
    PESEL_PRACOWNIK,
    PESEL_ZARZAD,
)

MIESIACE_PODSTAWY = ["2025-11", "2025-12"] + [f"2026-{m:02d}" for m in range(1, 11)]


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


def _platnik_21_osob(cfg, conn, kontekst, *, wymiar_osoby_1: str, brutto_osoby_1: str) -> list[int]:
    """21 pracowników od 1.01.2025 (powyżej 20, więc płatnik wypłaca zasiłki). Osoba nr 1 ma wymiar
    `wymiar_osoby_1` i `brutto_osoby_1` na każdej z 12 list przed listopadem 2026; pozostali mają 1/1 i bez list."""
    _stopa_od_2025(cfg, conn, kontekst)
    umowy = [
        _osoba(
            cfg,
            conn,
            kontekst,
            nr,
            obowiazuje_od_tekst="2025-01-01",
            wymiar_etatu=wymiar_osoby_1 if nr == 1 else "1/1",
        )
        for nr in range(1, 22)
    ]
    for miesiac in MIESIACE_PODSTAWY:
        _lista_zatwierdzona(cfg, conn, kontekst, miesiac, [(umowy[0], brutto_osoby_1)])
    return umowy


def _zasilek_319_listopad(
    cfg, conn, kontekst, umowa_id: int, *, okres_od_tekst: str, okres_do_tekst: str
) -> None:
    uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg,
        conn,
        kontekst=kontekst,
        **_zasilek(
            umowa_id,
            kod_swiadczenia="319",
            okres_od_tekst=okres_od_tekst,
            okres_do_tekst=okres_do_tekst,
            wariant_wniosku="standard",
            pobiera_zasilek_dla_bezrobotnych=False,
        ),
    )


# --- wymiar: normalizacja i odmowy wpisu -------------------------------------------------------------


@pytest.mark.parametrize(
    ("wpis", "oczekiwany"),
    [("1/1", "1/1"), ("1/2", "1/2"), (" 2/4 ", "1/2"), ("3/3", "1/1"), ("10/20", "1/2")],
)
def test_wymiar_redukuje_ulamek_do_postaci_licznik_mianownik(wpis, oczekiwany):
    # 2/4 = 1/2, 10/20 = 1/2 (NWD 2 i 10); spacje wokół ułamka są bez znaczenia.
    assert place_kartoteka.normalizuj_wymiar(wpis) == oczekiwany


@pytest.mark.parametrize("wpis", ["0/1", "3/2", "1/0", "1,5", "pół", "", "1000/1000", "1/2/3"])
def test_wymiar_spoza_zakresu_0_1_albo_nieulamek_odmawia(wpis):
    # Zero etatu nie ma wynagrodzenia, etat ponad pełny nie jest obsługiwany, `1,5` nie jest ułamkiem.
    with pytest.raises(NieprawidloweDaneError) as blad:
        place_kartoteka.normalizuj_wymiar(wpis)
    assert blad.value.kod == "place.wymiar"


def test_umowa_o_prace_bez_wymiaru_odmawia_bez_wiersza(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    with pytest.raises(NieprawidloweDaneError, match="Podaj wymiar etatu") as blad:
        uslugi_place.zapisz_umowe_placowa(
            cfg,
            conn,
            kontekst=kontekst,
            imie="Anna",
            nazwisko="Testowa",
            pesel=_pesel_nr(1),
            rodzaj="umowa_o_prace",
            obowiazuje_od_tekst="2026-01-01",
            obowiazuje_do_tekst=None,
            wynagradzany=True,
            kod_tytulu="011000",
            kup="podstawowe",
            pit2=False,
            ppk="nie_uczestniczy",
            dobrowolne_chorobowe=False,
        )
    assert blad.value.kod == "place.wymiar"
    assert conn.execute("SELECT COUNT(*) FROM umowa_placowa").fetchone()[0] == 0


def test_wymiar_przy_umowie_zlecenia_odmawia_bez_wiersza(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    with pytest.raises(NieprawidloweDaneError, match="dotyczy wyłącznie umowy o pracę") as blad:
        uslugi_place.zapisz_umowe_placowa(
            cfg,
            conn,
            kontekst=kontekst,
            imie="Anna",
            nazwisko="Testowa",
            pesel=_pesel_nr(1),
            rodzaj="umowa_zlecenia",
            obowiazuje_od_tekst="2026-01-01",
            obowiazuje_do_tekst=None,
            wynagradzany=True,
            kod_tytulu="041100",
            kup="procent20",
            pit2=False,
            ppk="nie_uczestniczy",
            dobrowolne_chorobowe=False,
            wymiar_etatu="1/2",
        )
    assert blad.value.kod == "place.wymiar"
    assert conn.execute("SELECT COUNT(*) FROM umowa_placowa").fetchone()[0] == 0


# --- zasiłek 319: art. 45 ust. 1 tylko przy pełnym etacie, art. 31 ust. 3a przy 1/2 ----------------


def test_zasilek_319_na_pol_etatu_bez_minimum_i_z_dodatnim_podwyzszeniem(tmp_path, conn, kontekst):
    # Osoba nr 1: 1200,00 brutto miesięcznie. Składki 9,76 % + 1,5 % + 2,45 % = 13,71 % (117,12 + 18,00 + 29,40
    # = 164,52), więc wynagrodzenie po składkach 1035,48 w każdym z 12 miesięcy (art. 3 pkt 3, art. 36 ust. 1).
    # Przy 1/2 minimum z art. 45 ust. 1 nie działa: podstawa to 1035,48, nie 4806,00 × 0,8629 = 4147,10.
    # Zasiłek 319 za cały listopad: 1035,48 × 30 × 0,70 / 30 = 724,836 → 724,84 (art. 31 ust. 2).
    # Art. 31 ust. 3a i 3c: świadczenie 1000,00 zł, brak 1000,00 − 724,84 = 275,16 za 30 dni, czyli podwyższenie
    # 275,16 × 30 / 30 = 275,16. Kwota zasiłku 724,84 + 275,16 = 1000,00.
    cfg = _cfg(tmp_path)
    umowy = _platnik_21_osob(cfg, conn, kontekst, wymiar_osoby_1="1/2", brutto_osoby_1="1200.00")

    _zasilek_319_listopad(
        cfg, conn, kontekst, umowy[0], okres_od_tekst="2026-11-01", okres_do_tekst="2026-11-30"
    )

    assert conn.execute("SELECT liczba_dni, kwota FROM nieobecnosc_zus_rsa").fetchone() == (30, "1000.00")
    assert _dziennik_zasilku(conn)["podwyzszenie_art_31_3a"] == "275.16"


def test_zasilek_319_na_pelny_etat_stosuje_minimum_z_art_45(tmp_path, conn, kontekst):
    # Ten sam człowiek przy 1/1: średnia 1035,48 jest niższa niż minimum, więc podstawa to
    # 4806,00 × (1 − 0,1371) = 4147,10 (art. 45 ust. 1). Zasiłek 319 za cały listopad: 4147,10 × 0,70 = 2902,97,
    # ponad 1000,00 zł, więc podwyższenia nie ma: 0,00.
    cfg = _cfg(tmp_path)
    umowy = _platnik_21_osob(cfg, conn, kontekst, wymiar_osoby_1="1/1", brutto_osoby_1="1200.00")

    _zasilek_319_listopad(
        cfg, conn, kontekst, umowy[0], okres_od_tekst="2026-11-01", okres_do_tekst="2026-11-30"
    )

    assert conn.execute("SELECT kwota FROM nieobecnosc_zus_rsa").fetchone() == ("2902.97",)
    assert _dziennik_zasilku(conn)["podwyzszenie_art_31_3a"] == "0.00"


def test_zasilek_bez_wymiaru_odmawia_przed_zapisem(tmp_path, conn, kontekst):
    # Wiersz sprzed migracji 0104 ma NULL. Program nie zakłada pełnego etatu: zasiłek z kwotą się nie zapisuje.
    cfg = _cfg(tmp_path)
    umowy = _platnik_21_osob(cfg, conn, kontekst, wymiar_osoby_1="1/1", brutto_osoby_1="5000.00")
    conn.execute("UPDATE umowa_placowa SET wymiar_etatu = NULL WHERE id = ?", (umowy[0],))
    conn.commit()

    with pytest.raises(NieprawidloweDaneError, match="wymiaru etatu") as blad:
        uslugi_place.dodaj_nieobecnosc_zus_rsa(
            cfg,
            conn,
            kontekst=kontekst,
            **_zasilek(umowy[0], kod_swiadczenia="313"),
        )
    assert blad.value.kod == "place.wymiar"
    assert conn.execute("SELECT COUNT(*) FROM nieobecnosc_zus_rsa").fetchone()[0] == 0


# --- DRA: III.B p3 z wymiaru umowy, V z zasiłku z podwyższeniem, odmowa przy braku wymiaru ----------


def test_dra_wpisuje_wymiar_1_2_do_iii_b_p3_i_zasilek_319_z_podwyzszeniem(tmp_path, conn, kontekst):
    # Zasiłek 319 za 3 dni (2–4.11.2026) przy podstawie 1035,48:
    # kwota 1035,48 × 3 × 0,70 / 30 = 72,4836 → 72,48; podwyższenie (1000,00 − 724,84) × 3 / 30 = 27,516 → 27,52;
    # razem 100,00. V.02 = 0,1 % × 100,00 = 0,10 (§ 1 rozporządzenia MPiPS z 14.12.1998). V.05 = 100,10.
    # III.B p3 osoby nr 1 to 1/2 (licznik 001, mianownik 002). Osoby nr 2–21 mają 1/1 (001 i 001).
    cfg = _cfg(tmp_path)
    umowy = _platnik_21_osob(cfg, conn, kontekst, wymiar_osoby_1="1/2", brutto_osoby_1="1200.00")
    _zasilek_319_listopad(
        cfg, conn, kontekst, umowy[0], okres_od_tekst="2026-11-02", okres_do_tekst="2026-11-04"
    )
    _lista_zatwierdzona(
        cfg,
        conn,
        kontekst,
        "2026-11",
        [(umowy[0], "1200.00")] + [(umowa, "5000.00") for umowa in umowy[1:]],
    )

    wynik = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)

    xml = etree.fromstring(wynik.xml)  # buduj_xml waliduje XSD kedu_5_7 przed zwrotem
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:V/k:p1") == "100.00"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:V/k:p2") == "0.10"
    assert _pole(xml, "/k:KEDU/k:ZUSDRA/k:V/k:p5") == "100.10"
    assert _pole(xml, "/k:KEDU/k:ZUSRCA/k:III[k:A/k:p1='NR1']/k:B/k:p3/k:p1") == "001"
    assert _pole(xml, "/k:KEDU/k:ZUSRCA/k:III[k:A/k:p1='NR1']/k:B/k:p3/k:p2") == "002"
    assert _pole(xml, "/k:KEDU/k:ZUSRCA/k:III[k:A/k:p1='NR2']/k:B/k:p3/k:p1") == "001"
    assert _pole(xml, "/k:KEDU/k:ZUSRCA/k:III[k:A/k:p1='NR2']/k:B/k:p3/k:p2") == "001"


def test_dra_bez_wymiaru_w_umowie_odmawia_z_nazwa_osoby(tmp_path, conn, kontekst):
    # Osoba nr 1 ma pozycję na liście listopada bez wymiaru, zarówno w pozycji, jak w karcie (wiersze sprzed migracji
    # 0104 i 0517): DRA nie wpisuje pełnego etatu z góry. Przed poprawką wystarczało wyzerować kartę.
    cfg = _cfg(tmp_path)
    umowy = _platnik_21_osob(cfg, conn, kontekst, wymiar_osoby_1="1/1", brutto_osoby_1="5000.00")
    _lista_zatwierdzona(cfg, conn, kontekst, "2026-11", [(umowa, "5000.00") for umowa in umowy])
    conn.execute("UPDATE pozycja_listy_plac SET wymiar_etatu = NULL WHERE umowa_placowa_id = ?", (umowy[0],))
    conn.execute("UPDATE umowa_placowa SET wymiar_etatu = NULL WHERE id = ?", (umowy[0],))
    conn.commit()

    with pytest.raises(NieprawidloweDaneError, match="nie ma wymiaru etatu") as blad:
        uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)
    assert blad.value.kod == "zus.dra_wymiar"


def test_dra_bierze_wymiar_z_listy_gdy_karta_potem_traci_wymiar(tmp_path, conn, kontekst):
    """Osoba nr 1 ma na liście za listopad wymiar 1/1 (karta go miała przy liczeniu), a potem karta traci wymiar, jak
    wiersz sprzed migracji 0104. DRA za tę listę nadal wpisuje III.B p3 1/1, bo pozycja niesie wymiar z chwili liczenia
    (migracja 0517). Przed poprawką DRA czytała wymiar z karty, zobaczyła NULL i odmawiała z kodem `zus.dra_wymiar`."""
    cfg = _cfg(tmp_path)
    umowy = _platnik_21_osob(cfg, conn, kontekst, wymiar_osoby_1="1/1", brutto_osoby_1="5000.00")
    _lista_zatwierdzona(cfg, conn, kontekst, "2026-11", [(umowa, "5000.00") for umowa in umowy])
    conn.execute("UPDATE umowa_placowa SET wymiar_etatu = NULL WHERE id = ?", (umowy[0],))
    conn.commit()

    wynik = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)

    xml = etree.fromstring(wynik.xml)
    assert _pole(xml, "/k:KEDU/k:ZUSRCA/k:III[k:A/k:p1='NR1']/k:B/k:p3/k:p1") == "001"
    assert _pole(xml, "/k:KEDU/k:ZUSRCA/k:III[k:A/k:p1='NR1']/k:B/k:p3/k:p2") == "001"


# --- korekta umowy sprzed migracji 0104 (NULL) przy złożonej DRA ------------------------------------


def _umowa_bez_wymiaru_z_zlozona_dra(cfg, conn, kontekst, *, wymiar_w_dra: str) -> int:
    """Umowa o pracy z wymiarem `wymiar_w_dra`, której lista za 2026-11 weszła do DRA płatnika za 2026-12.
    Plik DRA jest zapisany na dysku, a jego SHA-256 złożony w rejestrze. Potem wymiar NULL, jak wiersz sprzed
    migracji 0104: korekta do 1/1 przechodzi tylko wtedy, gdy III.B p3 tego pliku wykazuje 1/1."""
    _stopa_od_2025(cfg, conn, kontekst)
    umowa_id = _osoba(cfg, conn, kontekst, 1, obowiazuje_od_tekst="2025-01-01", wymiar_etatu=wymiar_w_dra)
    brutto = "5000.00" if wymiar_w_dra == "1/1" else "2000.00"
    _lista_zatwierdzona(cfg, conn, kontekst, "2026-11", [(umowa_id, brutto)])
    wynik = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)
    uslugi_zlozenia.odnotuj(
        conn,
        kontekst=kontekst,
        kanal="zus_dra",
        rodzaj="ZUS DRA",
        okres="2026-12",
        zlozono="2026-12-15",
        plik_zlozony=wynik.sciezka,
    )
    conn.execute("UPDATE umowa_placowa SET wymiar_etatu = NULL WHERE id = ?", (umowa_id,))
    conn.commit()
    return umowa_id


def _skoryguj(cfg, conn, kontekst, umowa_id: int, **zmiany) -> uslugi_place.WynikKorektyUmowy:
    dane = {
        "rodzaj": "umowa_o_prace",
        "obowiazuje_od_tekst": "2025-01-01",
        "obowiazuje_do_tekst": None,
        "wynagradzany": True,
        "kod_tytulu": "011000",
        "kup": "podstawowe",
        "pit2": False,
        "ppk": "nie_uczestniczy",
        "dobrowolne_chorobowe": False,
        "pit2_platnikow": 1,
        "wniosek_31c": False,
        "wymiar_etatu": "1/1",
    }
    dane.update(zmiany)
    return uslugi_place.skoryguj_umowe_placowa(cfg, conn, kontekst=kontekst, umowa_id=umowa_id, **dane)


def test_koniec_umowy_w_styczniu_przy_dra_za_luty_odmawia(tmp_path, conn, kontekst):
    """Umowa 1.01-31.01.2026, wypłacona 10.02 w liście za styczeń; DRA za 2026-02 złożona. Zmiana końca umowy na
    15.01 dotyka należności stycznia, które DRA za luty niesie, więc odmowa. Przed poprawką przedział 1.01-31.01 nie
    nachodzi na 2026-02 i zmiana przechodziła."""
    cfg = _cfg(tmp_path)
    _stopa_od_2025(cfg, conn, kontekst)
    umowa_id = _osoba(
        cfg, conn, kontekst, 1, obowiazuje_od_tekst="2026-01-01", obowiazuje_do_tekst="2026-01-31"
    )
    _lista_zatwierdzona(cfg, conn, kontekst, "2026-01", [(umowa_id, "5000.00")])
    uslugi_zlozenia.odnotuj(
        conn, kontekst=kontekst, kanal="zus_dra", rodzaj="ZUS DRA", okres="2026-02", zlozono="2026-02-20"
    )
    with pytest.raises(NieprawidloweDaneError, match="rozliczony w DRA") as blad:
        _skoryguj(
            cfg, conn, kontekst, umowa_id, obowiazuje_od_tekst="2026-01-01", obowiazuje_do_tekst="2026-01-15"
        )
    assert blad.value.kod == "place.dra"
    assert conn.execute("SELECT obowiazuje_do FROM umowa_placowa").fetchone() == ("2026-01-31",)


def test_korekta_bez_wymiaru_na_pol_etatu_przy_zlozonej_dra_odmawia(tmp_path, conn, kontekst):
    # 1/2 nie zgadza się z DRA złożoną jako 1/1: zmiana wraca pod regułę DRA i jest odmową.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa_bez_wymiaru_z_zlozona_dra(cfg, conn, kontekst, wymiar_w_dra="1/1")
    with pytest.raises(NieprawidloweDaneError, match="rozliczony w DRA") as blad:
        _skoryguj(cfg, conn, kontekst, umowa_id, wymiar_etatu="1/2")
    assert blad.value.kod == "place.dra"
    assert conn.execute("SELECT wymiar_etatu FROM umowa_placowa").fetchone() == (None,)


def test_korekta_bez_wymiaru_na_pelny_etat_przy_dra_z_1_1_przechodzi(tmp_path, conn, kontekst):
    # III.B p3 pliku DRA wykazuje 1/1 dla tej osoby (licznik 001, mianownik 001), a korekta NULL -> 1/1 przy
    # niezmienionej reszcie nie zmienia tej deklaracji: przechodzi.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa_bez_wymiaru_z_zlozona_dra(cfg, conn, kontekst, wymiar_w_dra="1/1")
    _skoryguj(cfg, conn, kontekst, umowa_id)
    assert conn.execute("SELECT wymiar_etatu FROM umowa_placowa").fetchone() == ("1/1",)
    assert conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'umowa_placowa_skorygowana'"
    ).fetchone() == (1,)


def test_korekta_bez_wymiaru_na_pelny_etat_przy_dra_z_1_2_odmawia_z_odeslaniem_do_eplatnika(tmp_path, conn, kontekst):
    # III.B p3 pliku DRA wykazuje 1/2, a korekta wpisuje 1/1: to zmiana złożonej deklaracji, więc odmowa,
    # a korekta idzie w ePłatniku. Kartoteka zostaje bez wymiaru.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa_bez_wymiaru_z_zlozona_dra(cfg, conn, kontekst, wymiar_w_dra="1/2")
    with pytest.raises(NieprawidloweDaneError, match="ePłatnik") as blad:
        _skoryguj(cfg, conn, kontekst, umowa_id)
    assert blad.value.kod == "place.dra_wymiar"
    assert "wymiar 1/2" in str(blad.value)
    assert conn.execute("SELECT wymiar_etatu FROM umowa_placowa").fetchone() == (None,)


def _dwie_osoby_z_zlozona_dra_bez_p3_pierwszej(cfg, conn, kontekst) -> int:
    """Osoba nr 1 z umową od 1.12.2026 i wymiarem NULL (wiersz sprzed migracji 0104), a osoba nr 2 z umową od
    1.01.2025 i listą za 2026-11. DRA płatnika za 2026-12 niesie listy za należność 2026-11, więc osoba nr 1
    nie ma na nich pozycji, a generator nie wymaga dla niej listy (umowa nie obejmuje 2026-11). Plik DRA
    ma więc blok ZUSRCA tylko dla osoby nr 2, a osoba nr 1 nie ma w nim III.B p3. Zwraca id umowy osoby nr 1."""
    _stopa_od_2025(cfg, conn, kontekst)
    umowa_id = _osoba(cfg, conn, kontekst, 1, obowiazuje_od_tekst="2026-12-01", wymiar_etatu="1/1")
    umowa_drugiej = _osoba(cfg, conn, kontekst, 2, obowiazuje_od_tekst="2025-01-01", wymiar_etatu="1/1")
    _lista_zatwierdzona(cfg, conn, kontekst, "2026-11", [(umowa_drugiej, "5000.00")])
    wynik = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)
    uslugi_zlozenia.odnotuj(
        conn,
        kontekst=kontekst,
        kanal="zus_dra",
        rodzaj="ZUS DRA",
        okres="2026-12",
        zlozono="2026-12-15",
        plik_zlozony=wynik.sciezka,
    )
    conn.execute("UPDATE umowa_placowa SET wymiar_etatu = NULL WHERE id = ?", (umowa_id,))
    conn.commit()
    return umowa_id


def test_korekta_bez_wymiaru_gdy_osoby_nie_ma_w_zlozonej_dra_przechodzi(tmp_path, conn, kontekst):
    # Złożona DRA za 2026-12 niesie tylko osobę nr 2: osoba nr 1 nie ma w niej ani listy, ani bloku ZUSRCA, więc
    # wymiar 1/1 niczego w tej deklaracji nie zmienia. Odmowa zostawiłaby umowę bez wymiaru na stałe, bo bez
    # wymiaru nie powstanie DRA z pierwszą listą tej osoby.
    cfg = _cfg(tmp_path)
    umowa_id = _dwie_osoby_z_zlozona_dra_bez_p3_pierwszej(cfg, conn, kontekst)
    _skoryguj(cfg, conn, kontekst, umowa_id, obowiazuje_od_tekst="2026-12-01")
    assert conn.execute("SELECT wymiar_etatu FROM umowa_placowa WHERE id = ?", (umowa_id,)).fetchone() == ("1/1",)
    assert conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'umowa_placowa_skorygowana'"
    ).fetchone() == (1,)


def test_korekta_bez_wymiaru_na_pelny_etat_bez_pliku_dra_odmawia(tmp_path, conn, kontekst):
    # Złożona DRA bez pliku na dysku nie ma z czego odczytać III.B p3: odmowa, nie zgadywanie 1/1.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa_bez_wymiaru_z_zlozona_dra(cfg, conn, kontekst, wymiar_w_dra="1/1")
    uslugi_zus.sciezka_pliku_platnika(cfg, "2026-12").unlink()
    with pytest.raises(NieprawidloweDaneError, match="Nie ma złożonego pliku DRA") as blad:
        _skoryguj(cfg, conn, kontekst, umowa_id)
    assert blad.value.kod == "place.dra_wymiar_brak_pliku"
    assert conn.execute("SELECT wymiar_etatu FROM umowa_placowa").fetchone() == (None,)


def test_korekta_bez_wymiaru_z_inna_zmiana_przy_zlozonej_dra_odmawia(tmp_path, conn, kontekst):
    # Wymiar NULL -> 1/1 razem z PIT-2 w jednym zapisie. Sam wpis wymiaru przechodzi (reguła wpisu 1/1), ale gdy zapis
    # zmienia też inne pole, wraca pod regułę DRA: zmiana wymiaru rusza okres złożonej deklaracji. Odmowa
    # podpowiada, żeby najpierw zapisać sam wymiar, a PIT-2 osobno.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa_bez_wymiaru_z_zlozona_dra(cfg, conn, kontekst, wymiar_w_dra="1/1")
    with pytest.raises(NieprawidloweDaneError, match="rozliczony w DRA") as blad:
        _skoryguj(cfg, conn, kontekst, umowa_id, pit2=True)
    assert "Najpierw zapisz sam wymiar 1/1" in str(blad.value)
    assert conn.execute("SELECT wymiar_etatu, pit2 FROM umowa_placowa").fetchone() == (None, 0)


def _lista_z_wyplata(
    cfg,
    conn,
    kontekst,
    miesiac: str,
    data_wyplaty: str,
    pozycje: list[tuple[int, str]],
    *,
    dni_przepracowane_tekst: str | None = None,
) -> None:
    """Lista za `miesiac` z jawnym dniem wypłaty (inaczej niż `_lista_zatwierdzona`, która wylicza termin z art. 85 KP).
    `dni_przepracowane_tekst` idzie do każdej pozycji listy: umowa od środka miesiąca bez tej liczby dni odmawia."""
    lista_id = uslugi_place.utworz_liste_plac(
        cfg,
        conn,
        kontekst=kontekst,
        miesiac_tekst=miesiac,
        data_wyplaty_tekst=data_wyplaty,
        numer_tekst=f"{miesiac[5:]}/{miesiac[:4]}",
    )
    for umowa_id, brutto in pozycje:
        uslugi_place.dodaj_pozycje_listy_plac(
            cfg,
            conn,
            kontekst=kontekst,
            lista_id=lista_id,
            umowa_id=umowa_id,
            brutto_tekst=brutto,
            dni_przepracowane_tekst=dni_przepracowane_tekst,
        )
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)


def test_uzupelnienie_wymiaru_nie_sprawdza_dra_z_lista_innej_osoby(tmp_path, conn, kontekst):
    """Umowa A od 15.03.2026 bez wymiaru (wiersz sprzed migracji 0104). Na liście za marzec 2026 jest też osoba B,
    której lista jest wypłacona 31.03, więc DRA za marzec niesie B, a nie A. Lista A jest wypłacona 10.04 i to DRA
    za kwiecień wykazuje A z wymiarem 1/1. Uzupełnienie 1/1 dla A sprawdza więc tylko DRA za kwiecień. DRA za marzec,
    w której A nie ma bloku, nie dotyczy tego uzupełnienia. Przed poprawką lista B wchodziła do sprawdzenia i odmawiałoby."""
    cfg = _cfg(tmp_path)
    _stopa_od_2025(cfg, conn, kontekst)
    umowa_a = _osoba(cfg, conn, kontekst, 1, obowiazuje_od_tekst="2026-03-15", wymiar_etatu="1/1")
    umowa_b = _osoba(cfg, conn, kontekst, 2, obowiazuje_od_tekst="2025-01-01", wymiar_etatu="1/1")
    _lista_z_wyplata(cfg, conn, kontekst, "2026-03", "2026-03-31", [(umowa_b, "5000.00")])
    # Od 15.03 w marcu obowiązuje 17 dni (15.–31.03): bez dni pozycja za część miesiąca jest odmową.
    _lista_z_wyplata(cfg, conn, kontekst, "2026-03", "2026-04-10", [(umowa_a, "5000.00")], dni_przepracowane_tekst="17")
    for miesiac, zlozono in (("2026-03", "2026-04-15"), ("2026-04", "2026-05-15")):
        wynik = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, miesiac, dzis=DZIS)
        uslugi_zlozenia.odnotuj(
            conn,
            kontekst=kontekst,
            kanal="zus_dra",
            rodzaj="ZUS DRA",
            okres=miesiac,
            zlozono=zlozono,
            plik_zlozony=wynik.sciezka,
        )
    conn.execute("UPDATE umowa_placowa SET wymiar_etatu = NULL WHERE id = ?", (umowa_a,))
    conn.commit()

    _skoryguj(cfg, conn, kontekst, umowa_a, obowiazuje_od_tekst="2026-03-15", wymiar_etatu="1/1")

    assert conn.execute("SELECT wymiar_etatu FROM umowa_placowa WHERE id = ?", (umowa_a,)).fetchone() == ("1/1",)


def test_korekta_wymiaru_1_2_bez_blokady_gdy_okres_nie_jest_rozliczony(tmp_path, conn, kontekst):
    # Umowa od 1.01.2026 bez złożonej DRA: zmiana wymiaru na 1/2 jest zwykłą korektą.
    cfg = _cfg(tmp_path)
    umowa_id = _osoba(cfg, conn, kontekst, 1, obowiazuje_od_tekst="2026-01-01", wymiar_etatu="1/1")
    _skoryguj(cfg, conn, kontekst, umowa_id, obowiazuje_od_tekst="2026-01-01", wymiar_etatu="1/2")
    assert conn.execute("SELECT wymiar_etatu FROM umowa_placowa").fetchone() == ("1/2",)


def test_korekta_bez_wymiaru_gdy_plik_dra_zmieniony_po_zlozeniu_odmawia(tmp_path, conn, kontekst):
    # W rejestrze złożeń jest skrót pliku DRA z chwili złożenia. Plik podmieniony na dysku ma inny skrót, więc nie jest
    # złożoną deklaracją, nawet gdy jego III.B p3 wykazuje 1/1. Dopisany komentarz po korzeniu XML zmienia tylko
    # skrót: wymiar w pliku zostaje 1/1, więc bez porównania skrótów korekta NULL -> 1/1 by przeszła.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa_bez_wymiaru_z_zlozona_dra(cfg, conn, kontekst, wymiar_w_dra="1/1")
    sciezka = uslugi_zus.sciezka_pliku_platnika(cfg, "2026-12")
    sciezka.write_bytes(sciezka.read_bytes() + b"<!-- zmiana po zlozeniu -->\n")
    with pytest.raises(NieprawidloweDaneError, match="Nie ma złożonego pliku DRA") as blad:
        _skoryguj(cfg, conn, kontekst, umowa_id)
    assert blad.value.kod == "place.dra_wymiar_brak_pliku"
    assert conn.execute("SELECT wymiar_etatu FROM umowa_placowa").fetchone() == (None,)


def test_korekta_bez_wymiaru_gdy_zlozenie_dra_odrzucone_odmawia(tmp_path, conn, kontekst):
    # To samo DRA z 1/1 w pliku, ale złożenie odrzucone przez ZUS nie jest złożoną deklaracją: jego skrót jest pomijany,
    # więc nie ma skąd odczytać wymiaru. Bez filtra statusu korekta przeszłaby na tym samym pliku.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa_bez_wymiaru_z_zlozona_dra(cfg, conn, kontekst, wymiar_w_dra="1/1")
    zlozenie = uslugi_zlozenia.lista(conn, kanal="zus_dra", okres="2026-12")
    uslugi_zlozenia.zmien_status(conn, kontekst=kontekst, id_wpisu=zlozenie[0].id, status="odrzucone")
    with pytest.raises(NieprawidloweDaneError, match="Nie ma złożonego pliku DRA") as blad:
        _skoryguj(cfg, conn, kontekst, umowa_id)
    assert blad.value.kod == "place.dra_wymiar_brak_pliku"
    assert conn.execute("SELECT wymiar_etatu FROM umowa_placowa").fetchone() == (None,)


def test_zwolnienie_bezrobotny_50_odmawia_przy_zapisie_gdy_w_dniu_zdarzenia_brakuje_50_lat(tmp_path, conn, kontekst):
    """Osoba urodzona 1.01.1976 ma w dniu 31.12.2025 ukończone 49 lat, więc zwolnienie „bezrobotny 50+” (zdarzenie:
    zawarcie umowy z PUP) jest niezgodne z wiekiem. Zapis odmawia z kodem place.zwolnienie_fp i nie wpisuje umowy.
    Przed poprawką zapis przechodził, a goły ValueError wychodził dopiero przy liczeniu listy."""
    cfg = _cfg(tmp_path)
    _stopa_od_2025(cfg, conn, kontekst)
    with pytest.raises(NieprawidloweDaneError, match="50 lat") as blad:
        _osoba(
            cfg, conn, kontekst, 1, pesel=PESEL_ZARZAD, obowiazuje_od_tekst="2026-01-01",
            zwolnienie_fp="bezrobotny_50", zwolnienie_fp_data="2025-12-31",
        )
    assert blad.value.kod == "place.zwolnienie_fp"
    assert conn.execute("SELECT COUNT(*) FROM umowa_placowa").fetchone() == (0,)


def test_zwolnienie_bezrobotny_50_przechodzi_w_dniu_50_urodzin(tmp_path, conn, kontekst):
    """Ta sama osoba, urodzona 1.01.1976, ma w dniu 1.01.2026 dokładnie 50 lat. Granica jest włączona: zapis przechodzi
    i zwolnienie trafia do wiersza."""
    cfg = _cfg(tmp_path)
    _stopa_od_2025(cfg, conn, kontekst)
    _osoba(
        cfg, conn, kontekst, 1, pesel=PESEL_ZARZAD, obowiazuje_od_tekst="2026-01-01",
        zwolnienie_fp="bezrobotny_50", zwolnienie_fp_data="2026-01-01",
    )
    assert conn.execute("SELECT zwolnienie_fp, zwolnienie_fp_data FROM umowa_placowa").fetchone() == (
        "bezrobotny_50", "2026-01-01",
    )


def test_zwolnienie_bezrobotny_do_30_odmawia_gdy_w_dniu_zdarzenia_jest_36_lat(tmp_path, conn, kontekst):
    """Osoba urodzona 1.01.1990 ma 36 lat w dniu 10.06.2026. „Bezrobotny do 30 lat” wymaga wieku poniżej 30, więc
    zapis odmawia z kodem place.zwolnienie_fp i nie wpisuje umowy."""
    cfg = _cfg(tmp_path)
    _stopa_od_2025(cfg, conn, kontekst)
    with pytest.raises(NieprawidloweDaneError, match="poniżej 30 lat") as blad:
        _osoba(
            cfg, conn, kontekst, 1, pesel=PESEL_PRACOWNIK, obowiazuje_od_tekst="2026-06-10",
            zwolnienie_fp="bezrobotny_do_30", zwolnienie_fp_data="2026-06-10",
        )
    assert blad.value.kod == "place.zwolnienie_fp"
    assert conn.execute("SELECT COUNT(*) FROM umowa_placowa").fetchone() == (0,)


def test_zwolnienie_bezrobotny_do_30_przechodzi_w_dniu_29_urodzin(tmp_path, conn, kontekst):
    """Osoba urodzona 1.01.1990 ma w dniu 31.12.2019 ukończone 29 lat, czyli poniżej 30: zapis przechodzi."""
    cfg = _cfg(tmp_path)
    _stopa_od_2025(cfg, conn, kontekst)
    _osoba(
        cfg, conn, kontekst, 1, pesel=PESEL_PRACOWNIK, obowiazuje_od_tekst="2020-01-01",
        zwolnienie_fp="bezrobotny_do_30", zwolnienie_fp_data="2019-12-31",
    )
    assert conn.execute("SELECT zwolnienie_fp, zwolnienie_fp_data FROM umowa_placowa").fetchone() == (
        "bezrobotny_do_30", "2019-12-31",
    )


def test_zwolnienie_fp_przy_zlozonej_dra_za_miesiac_przed_zmiana_przechodzi(tmp_path, conn, kontekst):
    """Umowa o pracę od 1.01.2026 bez zwolnienia i złożona DRA za marzec 2026. Zwolnienie po powrocie z urlopu
    (zdarzenie 10.06.2026) zaczyna działać od 1.07.2026, więc marzec płaci tak samo przed i po korekcie i DRA za marzec
    nie blokuje zmiany. Przed poprawką cały okres umowy wchodził do sprawdzenia i korekta odmawiała."""
    cfg = _cfg(tmp_path)
    _stopa_od_2025(cfg, conn, kontekst)
    umowa_id = _osoba(cfg, conn, kontekst, 1, obowiazuje_od_tekst="2026-01-01")
    uslugi_zlozenia.odnotuj(
        conn, kontekst=kontekst, kanal="zus_dra", rodzaj="ZUS DRA", okres="2026-03", zlozono="2026-03-20"
    )
    _skoryguj(
        cfg, conn, kontekst, umowa_id, obowiazuje_od_tekst="2026-01-01",
        zwolnienie_fp="powrot_z_urlopu", zwolnienie_fp_data="2026-06-10",
    )
    assert conn.execute("SELECT zwolnienie_fp, zwolnienie_fp_data FROM umowa_placowa").fetchone() == (
        "powrot_z_urlopu", "2026-06-10",
    )


def test_zwolnienie_fp_przy_zlozonej_dra_za_miesiac_zmiany_przechodzi_i_zostawia_dra_i_pozycje(
    tmp_path, conn, kontekst
):
    """Ta sama umowa, złożona DRA za wypłatę sierpnia 2026, czyli za listę lipca 2026, która jest pierwszym miesiącem
    działania zwolnienia. Zwolnienie działa od pierwszego miesiąca bez złożonej DRA, więc korekta przechodzi: zapisuje
    rodzaj i datę zdarzenia, a złożenie DRA i zatwierdzona pozycja zostają bez zmian. Wynik wymienia lipiec w `uwagi`,
    bo ma za niego zatwierdzoną listę z złożoną DRA.
    Ręcznie: pozycja 5000,00 zł, składka FP 5000 × 2,45 % = 122,50 zł; zatwierdzonej listy korekta nie przelicza, więc składka zostaje."""
    cfg = _cfg(tmp_path)
    _stopa_od_2025(cfg, conn, kontekst)
    umowa_id = _osoba(cfg, conn, kontekst, 1, obowiazuje_od_tekst="2026-01-01")
    lista = uslugi_place.utworz_liste_plac(
        cfg, conn, kontekst=kontekst, miesiac_tekst="2026-07", data_wyplaty_tekst="2026-08-10", numer_tekst="7/2026"
    )
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista, umowa_id=umowa_id, brutto_tekst="5000,00"
    )
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista)
    uslugi_zlozenia.odnotuj(
        conn, kontekst=kontekst, kanal="zus_dra", rodzaj="ZUS DRA", okres="2026-08", zlozono="2026-08-20"
    )
    zlozenia_przed = conn.execute("SELECT * FROM zlozenie ORDER BY id").fetchall()
    pozycje_przed = conn.execute("SELECT * FROM pozycja_listy_plac ORDER BY id").fetchall()

    wynik = _skoryguj(
        cfg, conn, kontekst, umowa_id, obowiazuje_od_tekst="2026-01-01",
        zwolnienie_fp="powrot_z_urlopu", zwolnienie_fp_data="2026-06-10",
    )

    assert conn.execute("SELECT zwolnienie_fp, zwolnienie_fp_data FROM umowa_placowa").fetchone() == (
        "powrot_z_urlopu", "2026-06-10",
    )
    assert conn.execute("SELECT * FROM zlozenie ORDER BY id").fetchall() == zlozenia_przed
    assert conn.execute("SELECT * FROM pozycja_listy_plac ORDER BY id").fetchall() == pozycje_przed
    assert len(wynik.uwagi) == 1
    assert "2026-07" in wynik.uwagi[0] and "DRA" in wynik.uwagi[0]


def test_zmiana_daty_zwolnienia_przesuwajacej_start_przed_zlozona_dra_przechodzi(tmp_path, conn, kontekst):
    """Zwolnienie zapisane ze zdarzeniem 10.06.2026 działa od lipca 2026. Korekta przesuwa zdarzenie na 10.02.2026, więc
    zwolnienie działa od marca. Złożona DRA za luty 2026 nie ma zmienionego miesiąca i korekta przechodzi. Przed poprawką
    cały okres od 1.01.2026 wchodził do sprawdzenia, więc DRA za luty blokowała zmianę."""
    cfg = _cfg(tmp_path)
    _stopa_od_2025(cfg, conn, kontekst)
    umowa_id = _osoba(
        cfg, conn, kontekst, 1, obowiazuje_od_tekst="2026-01-01",
        zwolnienie_fp="powrot_z_urlopu", zwolnienie_fp_data="2026-06-10",
    )
    uslugi_zlozenia.odnotuj(
        conn, kontekst=kontekst, kanal="zus_dra", rodzaj="ZUS DRA", okres="2026-02", zlozono="2026-02-20"
    )
    _skoryguj(
        cfg, conn, kontekst, umowa_id, obowiazuje_od_tekst="2026-01-01",
        zwolnienie_fp="powrot_z_urlopu", zwolnienie_fp_data="2026-02-10",
    )
    assert conn.execute("SELECT zwolnienie_fp_data FROM umowa_placowa").fetchone() == ("2026-02-10",)


def test_uzupelnienie_z_nieokreslonej_na_kwote_zlecenia_przy_zlozonej_dra_przechodzi(tmp_path, conn, kontekst):
    """Zlecenie z odpowiedzią „nieokreślona” i złożona DRA za listopad 2026. Korekta wpisuje kwotę 200,00. Kwota nie
    zmienia składek, a zatwierdzonej pozycji tu nie ma, więc korekta przechodzi i zapisuje 200,00 bez flagi."""
    cfg = _cfg(tmp_path)
    _stopa_od_2025(cfg, conn, kontekst)
    umowa_id = _osoba(
        cfg, conn, kontekst, 1, rodzaj="umowa_zlecenia", kod_tytulu="041100", kup="procent20",
        naleznosc_nieokreslona=True, obowiazuje_od_tekst="2026-01-01",
    )
    uslugi_zlozenia.odnotuj(
        conn, kontekst=kontekst, kanal="zus_dra", rodzaj="ZUS DRA", okres="2026-11", zlozono="2026-11-20"
    )
    _skoryguj(
        cfg, conn, kontekst, umowa_id,
        rodzaj="umowa_zlecenia", kod_tytulu="041100", kup="procent20", wymiar_etatu=None,
        obowiazuje_od_tekst="2026-01-01", naleznosc_umowy_tekst="200,00",
    )
    kwota, nieokreslona = conn.execute(
        "SELECT naleznosc_umowy, naleznosc_nieokreslona FROM umowa_placowa"
    ).fetchone()
    assert (Decimal(str(kwota)), nieokreslona) == (Decimal("200"), 0)


def test_dobrowolne_chorobowe_limit_250_procent_idzie_na_osobe_i_miesiac(tmp_path, conn, kontekst):
    """Zlecenie z dobrowolnym chorobowym i dwie listy za sierpień 2026, obie wypłacone 10.09.2026: 20 000 zł na
    pierwszej (zatwierdzonej) i 10 000 zł na drugiej. Limit art. 20 ust. 3 u.s.u.s. to 250 % prognozy 2026 (9 420 zł),
    czyli 23 550,00 zł na osobę i miesiąc. Ręcznie: pierwsza pozycja 20 000 × 2,45 % = 490,00 zł; druga dostaje
    resztę 23 550 − 20 000 = 3 550 zł, a 3 550 × 2,45 % = 86,975, w górę do grosza 86,98 zł. Razem 576,98 zł,
    jak przy jednym limicie na cały miesiąc. Przed poprawką każda pozycja dostała pełny limit: 245,00 zł, razem 735,00 zł."""
    cfg = _cfg(tmp_path)
    _stopa_od_2025(cfg, conn, kontekst)
    umowa_id = _osoba(
        cfg, conn, kontekst, 1, rodzaj="umowa_zlecenia", kod_tytulu="041100", kup="procent20",
        dobrowolne_chorobowe=True, naleznosc_umowy_tekst="30000,00", obowiazuje_od_tekst="2026-01-01",
    )
    lista_a = uslugi_place.utworz_liste_plac(
        cfg, conn, kontekst=kontekst, miesiac_tekst="2026-08", data_wyplaty_tekst="2026-09-10", numer_tekst="8/2026-A"
    )
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_a, umowa_id=umowa_id, brutto_tekst="20000", godziny_tekst="100"
    )
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_a)
    lista_b = uslugi_place.utworz_liste_plac(
        cfg, conn, kontekst=kontekst, miesiac_tekst="2026-08", data_wyplaty_tekst="2026-09-10", numer_tekst="8/2026-B"
    )
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_b, umowa_id=umowa_id, brutto_tekst="10000", godziny_tekst="50"
    )
    skladki = [
        Decimal(str(w[0]))
        for w in conn.execute("SELECT chorobowe_ubezpieczonego FROM pozycja_listy_plac ORDER BY id").fetchall()
    ]
    assert skladki == [Decimal("490.00"), Decimal("86.98")]


def _zlecenie_z_dobrowolnym_chorobowym(cfg, conn, kontekst, obowiazuje_od: str = "2026-01-01") -> int:
    _stopa_od_2025(cfg, conn, kontekst)
    return _osoba(
        cfg,
        conn,
        kontekst,
        1,
        rodzaj="umowa_zlecenia",
        kod_tytulu="041100",
        kup="procent20",
        dobrowolne_chorobowe=True,
        naleznosc_umowy_tekst="30000,00",
        obowiazuje_od_tekst=obowiazuje_od,
    )


def _zeruj_podstawe_chorobowa(conn) -> None:
    """Pozycje sprzed migracji 0476 nie mają zapisanej podstawy chorobowej: ten stan odtwarza NULL."""
    conn.execute("UPDATE pozycja_listy_plac SET podstawa_chorobowa = NULL")


def _rca_osoby(conn):
    """Zbiór RCA jednej osoby z zatwierdzonych list (III.B: podstawa chorobowa i składki)."""
    zbiory, _fp_fs, _fgsp = uslugi_zus._zbierz_osoby(conn, place_lista.lista_list(conn))
    (osoba,) = zbiory.values()
    return osoba


def test_rca_podstawa_chorobowa_po_limicie_na_osobe_i_miesiac(tmp_path, conn, kontekst):
    """Zlecenie z dobrowolnym chorobowym: 20 000 zł i 10 000 zł w jednym miesiącu, obie listy zatwierdzone. Limit to
    23 550,00 zł na osobę i miesiąc (250 % prognozy 9 420 zł). Ręcznie: pierwsza pozycja mieści się w limicie w całości,
    20 000 × 2,45 % = 490,00 zł. Druga dostaje resztę 23 550 − 20 000 = 3 550 zł, a 3 550 × 2,45 % = 86,975, czyli 86,98 zł.
    RCA: podstawa chorobowa 20 000 + 3 550 = 23 550,00 zł, czyli równa limitowi, a składki 490,00 + 86,98 = 576,98 zł.
    Podstawa E i R bez zmian: 20 000 + 10 000 = 30 000,00 zł, bo roczny limit E i R nie jest bliski. Emerytalne
    30 000 × 9,76 % = 2 928,00 zł (1 952,00 + 976,00), rentowe 30 000 × 1,5 % = 450,00 zł (300,00 + 150,00)."""
    cfg = _cfg(tmp_path)
    umowa_id = _zlecenie_z_dobrowolnym_chorobowym(cfg, conn, kontekst)
    _lista_z_pozycjami(
        cfg, conn, kontekst, miesiac="2026-08", wyplata="2026-09-10", numer="8/2026-A", pozycje=[(umowa_id, "20000")]
    )
    _lista_z_pozycjami(
        cfg, conn, kontekst, miesiac="2026-08", wyplata="2026-09-10", numer="8/2026-B", pozycje=[(umowa_id, "10000")]
    )

    osoba = _rca_osoby(conn)

    assert osoba.podstawa_chorobowa == Decimal("23550.00")
    assert osoba.chorobowe_ub == Decimal("576.98")
    assert osoba.podstawa_er == Decimal("30000.00")
    assert osoba.emerytalne_ub == Decimal("2928.00")
    assert osoba.rentowe_ub == Decimal("450.00")


def test_stara_pozycja_bez_podstawy_ponizej_limitu_przechodzi(tmp_path, conn, kontekst):
    """Pozycja sprzed migracji 0476 (NULL) na 5 000 zł. Suma dobrowolnych podstaw osoby w miesiącu to 5 000 zł, a limit
    to 23 550 zł, więc przycięta podstawa równa się pełnej: 5 000,00 zł. Składka 5 000 × 2,45 % = 122,50 zł."""
    cfg = _cfg(tmp_path)
    umowa_id = _zlecenie_z_dobrowolnym_chorobowym(cfg, conn, kontekst)
    _lista_z_pozycjami(
        cfg, conn, kontekst, miesiac="2026-08", wyplata="2026-09-10", numer="8/2026-A", pozycje=[(umowa_id, "5000")]
    )
    _zeruj_podstawe_chorobowa(conn)

    osoba = _rca_osoby(conn)

    assert osoba.podstawa_chorobowa == Decimal("5000.00")
    assert osoba.chorobowe_ub == Decimal("122.50")


def test_stara_jedyna_pozycja_powyzej_limitu_dostaje_limit_gdy_skladka_sie_zgadza(tmp_path, conn, kontekst):
    """Jedyna pozycja osoby sprzed migracji 0476 (NULL), 30 000 zł. Składkę policzono od limitu:
    23 550,00 × 2,45 % = 576,975, czyli 576,98 zł, więc podstawą w RCA jest limit 23 550,00 zł."""
    cfg = _cfg(tmp_path)
    umowa_id = _zlecenie_z_dobrowolnym_chorobowym(cfg, conn, kontekst)
    _lista_z_pozycjami(
        cfg, conn, kontekst, miesiac="2026-08", wyplata="2026-09-10", numer="8/2026-A", pozycje=[(umowa_id, "30000")]
    )
    _zeruj_podstawe_chorobowa(conn)

    osoba = _rca_osoby(conn)

    assert osoba.podstawa_chorobowa == Decimal("23550.00")
    assert osoba.chorobowe_ub == Decimal("576.98")


def test_stare_dwie_pozycje_powyzej_limitu_odmawiaja_i_wskazuja_liste(tmp_path, conn, kontekst):
    """Dwie pozycje osoby sprzed migracji 0476 (NULL): 20 000 zł i 10 000 zł, razem ponad limit 23 550,00 zł.
    Nie wiadomo, jak je przycięto, więc RCA odmawia i nazywa listy, których to dotyczy."""
    cfg = _cfg(tmp_path)
    umowa_id = _zlecenie_z_dobrowolnym_chorobowym(cfg, conn, kontekst)
    for numer, kwota in (("8/2026-A", "20000"), ("8/2026-B", "10000")):
        _lista_z_pozycjami(
            cfg, conn, kontekst, miesiac="2026-08", wyplata="2026-09-10", numer=numer, pozycje=[(umowa_id, kwota)]
        )
    _zeruj_podstawe_chorobowa(conn)

    with pytest.raises(NieprawidloweDaneError) as blad:
        _rca_osoby(conn)

    assert blad.value.kod == "zus.dra_rca_podstawa_chorobowa"
    assert "lista nr 8/2026-A" in str(blad.value)
    assert "lista nr 8/2026-B" in str(blad.value)
    assert "`place lista podstawa-chorobowa --id 1 --podstawa KWOTA`" in str(blad.value)
    assert "`place lista podstawa-chorobowa --id 2 --podstawa KWOTA`" in str(blad.value)


@pytest.mark.parametrize("kolejnosc", [("2025-12", "2026-01"), ("2026-01", "2025-12")])
def test_limit_chorobowej_z_miesiaca_wyplaty_niezalezny_od_kolejnosci_list(tmp_path, conn, kontekst, kolejnosc):
    """Zlecenie z dobrowolnym chorobowym, dwie listy wypłacone 10.01.2026, po 12 000 zł: za grudzień 2025 i za styczeń 2026.
    Limit bierze się z miesiąca wypłaty, czyli ze stycznia 2026: 250 % prognozy 9 420 zł = 23 550,00 zł. Pierwsza
    pozycja w kolejności mieści się w limicie w całości: 12 000 × 2,45 % = 294,00 zł. Druga dostaje resztę
    23 550 − 12 000 = 11 550 zł, a 11 550 × 2,45 % = 282,975, czyli 282,98 zł. RCA: podstawa 12 000 + 11 550 = 23 550,00 zł,
    składki 294,00 + 282,98 = 576,98 zł, bez względu na to, która lista jest pierwsza. Przed poprawką limit listy za
    grudzień był z roku 2025 (prognoza 8 673 zł, limit 21 682,50 zł), więc przy kolejności styczeń, grudzień wychodziło
    294,00 + 237,22 = 531,22 zł."""
    cfg = _cfg(tmp_path)
    umowa_id = _zlecenie_z_dobrowolnym_chorobowym(cfg, conn, kontekst, obowiazuje_od="2025-01-01")
    for miesiac in kolejnosc:
        _lista_z_pozycjami(
            cfg, conn, kontekst, miesiac=miesiac, wyplata="2026-01-10", numer=f"{miesiac}-A",
            pozycje=[(umowa_id, "12000")],
        )

    osoba = _rca_osoby(conn)

    assert osoba.podstawa_chorobowa == Decimal("23550.00")
    assert osoba.chorobowe_ub == Decimal("576.98")


def test_rca_limit_starej_pozycji_z_miesiaca_wyplaty(tmp_path, conn, kontekst):
    """Pozycja sprzed migracji 0476 (NULL) za grudzień 2025, wypłacona 10.01.2026, 30 000 zł. Składkę zapisano od limitu
    z miesiąca wypłaty: 23 550,00 × 2,45 % = 576,975, czyli 576,98 zł. RCA bierze limit z tego samego miesiąca, więc
    podstawa to 23 550,00 zł i składka się zgadza. Limit z grudnia 2025 (21 682,50 zł) dałby 21 682,50 × 2,45 % = 531,22 zł,
    to nie zgadza się z zapisaną składką i RCA by odmówił."""
    cfg = _cfg(tmp_path)
    umowa_id = _zlecenie_z_dobrowolnym_chorobowym(cfg, conn, kontekst, obowiazuje_od="2025-01-01")
    _lista_z_pozycjami(
        cfg, conn, kontekst, miesiac="2025-12", wyplata="2026-01-10", numer="12/2025-A", pozycje=[(umowa_id, "30000")]
    )
    _zeruj_podstawe_chorobowa(conn)

    osoba = _rca_osoby(conn)

    assert osoba.podstawa_chorobowa == Decimal("23550.00")
    assert osoba.chorobowe_ub == Decimal("576.98")


def test_pracownik_ponad_limit_ma_rca_bez_zmian(tmp_path, conn, kontekst):
    """Pracownik z obowiązkową składką chorobową nie ma limitu 250 %: 30 000 zł na umowie o pracę. Pozycja sprzed
    migracji 0476 (NULL) też idzie w całości i nie jest odmawiana. Ręcznie: podstawa chorobowa 30 000,00 zł,
    składka 30 000 × 2,45 % = 735,00 zł."""
    cfg = _cfg(tmp_path)
    _stopa_od_2025(cfg, conn, kontekst)
    umowa_id = _osoba(cfg, conn, kontekst, 1)
    _lista_z_pozycjami(
        cfg, conn, kontekst, miesiac="2026-08", wyplata="2026-09-10", numer="8/2026", pozycje=[(umowa_id, "30000")]
    )
    _zeruj_podstawe_chorobowa(conn)

    osoba = _rca_osoby(conn)

    assert osoba.podstawa_chorobowa == Decimal("30000.00")
    assert osoba.chorobowe_ub == Decimal("735.00")


def test_podstawa_chorobowa_wpisana_poleceniem_daje_rca_limit(tmp_path, conn, kontekst):
    """Dwie stare pozycje tej osoby ponad limit (20 000 zł i 10 000 zł): RCA odmawia, a płatnik wpisuje podstawy poleceniem.
    Ręcznie: 20 000 × 2,45 % = 490,00 zł; druga pozycja dostaje podstawę 3 550 zł, 3 550 × 2,45 % = 86,975, czyli 86,98 zł.
    Razem podstawa 23 550,00 zł i składka 576,98 zł, jak przy liczeniu od limitu. Każdy wpis idzie do dziennika."""
    cfg = _cfg(tmp_path)
    umowa_id = _zlecenie_z_dobrowolnym_chorobowym(cfg, conn, kontekst)
    _lista_z_pozycjami(
        cfg, conn, kontekst, miesiac="2026-08", wyplata="2026-09-10", numer="8/2026-A", pozycje=[(umowa_id, "20000")]
    )
    _lista_z_pozycjami(
        cfg, conn, kontekst, miesiac="2026-08", wyplata="2026-09-10", numer="8/2026-B", pozycje=[(umowa_id, "10000")]
    )
    _zeruj_podstawe_chorobowa(conn)
    pozycja_a, pozycja_b = [w[0] for w in conn.execute("SELECT id FROM pozycja_listy_plac ORDER BY id").fetchall()]

    uslugi_place.ustaw_podstawe_chorobowej_pozycji(
        cfg, conn, kontekst=kontekst, pozycja_id=pozycja_a, podstawa_tekst="20000,00"
    )
    uslugi_place.ustaw_podstawe_chorobowej_pozycji(
        cfg, conn, kontekst=kontekst, pozycja_id=pozycja_b, podstawa_tekst="3550,00"
    )

    osoba = _rca_osoby(conn)
    assert osoba.podstawa_chorobowa == Decimal("23550.00")
    assert osoba.chorobowe_ub == Decimal("576.98")
    operacje = [w["operacja"] for w in dziennik.wpisy(conn, encja="pozycja_listy_plac")]
    assert operacje.count(uslugi_place.OPERACJA_PODSTAWA_CHOROBOWA) == 2


def test_podstawa_niezgodna_ze_skladka_odmawia_i_nic_nie_zapisuje(tmp_path, conn, kontekst):
    """Pozycja 10 000 zł ze składką 245,00 zł (10 000 × 2,45 %). Podstawa 3 000 zł daje 3 000 × 2,45 % = 73,50 zł, więc
    nie pasuje do składki: program nie zapisuje podstawy, pozycja zostaje bez niej i dziennik nie ma wpisu."""
    cfg = _cfg(tmp_path)
    umowa_id = _zlecenie_z_dobrowolnym_chorobowym(cfg, conn, kontekst)
    _lista_z_pozycjami(
        cfg, conn, kontekst, miesiac="2026-08", wyplata="2026-09-10", numer="8/2026-A", pozycje=[(umowa_id, "10000")]
    )
    _zeruj_podstawe_chorobowa(conn)
    pozycja = conn.execute("SELECT id FROM pozycja_listy_plac").fetchone()[0]

    with pytest.raises(NieprawidloweDaneError, match="Podstawa nie pasuje do składki") as blad:
        uslugi_place.ustaw_podstawe_chorobowej_pozycji(
            cfg, conn, kontekst=kontekst, pozycja_id=pozycja, podstawa_tekst="3000,00"
        )
    assert blad.value.kod == "place.podstawa_chorobowa"
    assert conn.execute("SELECT podstawa_chorobowa FROM pozycja_listy_plac WHERE id = ?", (pozycja,)).fetchone() == (None,)
    assert not [w for w in dziennik.wpisy(conn, encja="pozycja_listy_plac") if w["operacja"] == uslugi_place.OPERACJA_PODSTAWA_CHOROBOWA]


def test_podstawa_ponad_limit_odmawia(tmp_path, conn, kontekst):
    """Jedyna pozycja 30 000 zł. Podstawa 30 000 zł przekracza limit 250 % (23 550,00 zł), więc odmowa przed sprawdzeniem
    składki, a pozycja zostaje bez podstawy."""
    cfg = _cfg(tmp_path)
    umowa_id = _zlecenie_z_dobrowolnym_chorobowym(cfg, conn, kontekst)
    _lista_z_pozycjami(
        cfg, conn, kontekst, miesiac="2026-08", wyplata="2026-09-10", numer="8/2026-A", pozycje=[(umowa_id, "30000")]
    )
    _zeruj_podstawe_chorobowa(conn)
    pozycja = conn.execute("SELECT id FROM pozycja_listy_plac").fetchone()[0]

    with pytest.raises(NieprawidloweDaneError, match="przekracza limit 250") as blad:
        uslugi_place.ustaw_podstawe_chorobowej_pozycji(
            cfg, conn, kontekst=kontekst, pozycja_id=pozycja, podstawa_tekst="30000,00"
        )
    assert blad.value.kod == "place.podstawa_chorobowa"
    assert conn.execute("SELECT podstawa_chorobowa FROM pozycja_listy_plac WHERE id = ?", (pozycja,)).fetchone() == (None,)


def _zlecenie_z_zlozona_dra_za_listopad(cfg, conn, kontekst, *, naleznosc_umowy_tekst: str | None) -> int:
    """Zlecenie od 1.01.2026 (KUP 20 %) i złożona DRA za listopad 2026. Umowa nie ma wpisanego wymiaru."""
    _stopa_od_2025(cfg, conn, kontekst)
    umowa_id = _osoba(
        cfg,
        conn,
        kontekst,
        1,
        rodzaj="umowa_zlecenia",
        kod_tytulu="041100",
        kup="procent20",
        naleznosc_umowy_tekst=naleznosc_umowy_tekst,
    )
    uslugi_zlozenia.odnotuj(
        conn, kontekst=kontekst, kanal="zus_dra", rodzaj="ZUS DRA", okres="2026-11", zlozono="2026-11-20"
    )
    return umowa_id


def test_uzupelnienie_kwoty_zlecenia_przy_zlozonej_dra_przechodzi_i_pozycja_w_progu_sie_liczy(
    tmp_path, conn, kontekst
):
    """Zlecenie bez odpowiedzi o kwotę należności i złożona DRA za listopad 2026. Uzupełnienie kwoty 200,00 nie zmienia
    żadnej zapisanej pozycji (bez odpowiedzi nie ma ryczałtu), więc nie jest zmianą dla DRA i przechodzi. Potem pozycja
    150 zł na liście za grudzień liczy ryczałt 12 % z progu: 150 × 12 % = 18 zł, KUP 0 (art. 30 ust. 1 pkt 5a PIT).
    Przed poprawką uzupełnienie odmawiało jak zmiana pól, bo kwota szła pod regułę DRA."""
    cfg = _cfg(tmp_path)
    umowa_id = _zlecenie_z_zlozona_dra_za_listopad(cfg, conn, kontekst, naleznosc_umowy_tekst=None)
    _skoryguj(
        cfg,
        conn,
        kontekst,
        umowa_id,
        rodzaj="umowa_zlecenia",
        kod_tytulu="041100",
        kup="procent20",
        wymiar_etatu=None,
        obowiazuje_od_tekst="2026-01-01",
        naleznosc_umowy_tekst="200,00",
    )
    assert Decimal(str(conn.execute("SELECT naleznosc_umowy FROM umowa_placowa").fetchone()[0])) == Decimal("200")

    lista_id = uslugi_place.utworz_liste_plac(
        cfg,
        conn,
        kontekst=kontekst,
        miesiac_tekst="2026-12",
        data_wyplaty_tekst="2027-01-10",
        numer_tekst="12/2026",
    )
    pozycja_id = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id, brutto_tekst="150", godziny_tekst="4"
    ).id
    ryczalt, zaliczka = conn.execute(
        "SELECT ryczalt_zlecenia, zaliczka FROM pozycja_listy_plac WHERE id = ?", (pozycja_id,)
    ).fetchone()
    assert ryczalt == 1
    assert Decimal(str(zaliczka)) == Decimal("18")


def test_zmiana_podanej_kwoty_zlecenia_przy_zlozonej_dra_przechodzi(tmp_path, conn, kontekst):
    """Aneks podnosi kwotę należności z 200,00 na 250,00, a DRA za listopad 2026 z tą umową jest złożona. Kwota decyduje
    o ryczałcie PIT, nie o składkach, więc korekta przechodzi. Bez tego odmowa „kwota nieaktualna” odsyłała do polecenia,
    które samo odmawiało z powodu DRA."""
    cfg = _cfg(tmp_path)
    umowa_id = _zlecenie_z_zlozona_dra_za_listopad(cfg, conn, kontekst, naleznosc_umowy_tekst="200,00")
    _skoryguj(
        cfg,
        conn,
        kontekst,
        umowa_id,
        rodzaj="umowa_zlecenia",
        kod_tytulu="041100",
        kup="procent20",
        wymiar_etatu=None,
        obowiazuje_od_tekst="2026-01-01",
        naleznosc_umowy_tekst="250,00",
    )
    assert Decimal(str(conn.execute("SELECT naleznosc_umowy FROM umowa_placowa").fetchone()[0])) == Decimal("250")


def test_zmiana_kup_i_pit2_przy_zlozonej_dra_przechodzi_a_dra_zostaje_bajt_w_bajt(tmp_path, conn, kontekst):
    """Umowa o pracę z wymiarem 1/1, lista za 2026-11 (5000,00) weszła do złożonej DRA za 2026-12, jak w
    `_umowa_bez_wymiaru_z_zlozona_dra`. Korekta samego KUP (podstawowe na podwyzszone) i osobno PIT-2 (nie na tak)
    nie zmienia żadnego pola, które DRA czyta, więc obie przechodzą. DRA za 2026-12 zbudowana ponownie ma te
    same bajty co złożona. Przed poprawką obie korekty odmawiały: zmiana pola rusza cały okres, w którym DRA
    je wykazuje."""
    cfg = _cfg(tmp_path)
    _stopa_od_2025(cfg, conn, kontekst)
    umowa_id = _osoba(cfg, conn, kontekst, 1, obowiazuje_od_tekst="2025-01-01", wymiar_etatu="1/1")
    _lista_zatwierdzona(cfg, conn, kontekst, "2026-11", [(umowa_id, "5000.00")])
    zlozona = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)
    uslugi_zlozenia.odnotuj(
        conn,
        kontekst=kontekst,
        kanal="zus_dra",
        rodzaj="ZUS DRA",
        okres="2026-12",
        zlozono="2026-12-15",
        plik_zlozony=zlozona.sciezka,
    )
    zlozone_bajty = zlozona.sciezka.read_bytes()

    _skoryguj(cfg, conn, kontekst, umowa_id, kup="podwyzszone")
    _skoryguj(cfg, conn, kontekst, umowa_id, kup="podwyzszone", pit2=True)

    assert conn.execute("SELECT kup, pit2 FROM umowa_placowa").fetchone() == ("podwyzszone", 1)
    ponownie = uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2026-12", dzis=DZIS)
    assert ponownie.xml == zlozone_bajty
