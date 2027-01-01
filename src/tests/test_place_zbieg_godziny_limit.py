"""Lista płac: zbieg z etatem, stawka godzinowa zlecenia, limit 30-krotności i ZUS-IWA.

Liczby oczekiwane policzone ręcznie z przepisu (rachunek w komentarzu przy każdym teście).
Stawki 2026: emerytalne 9,76 %, rentowe 1,5 % (ubezpieczony) i 6,5 % (płatnik), chorobowe
2,45 %, FP i FS razem 2,45 %, FGŚP 0,10 %, zdrowotna 9 % (rejestr reguł). Stawki 2027 FP,
FS i FGŚP nie są ogłoszone (ustawa budżetowa), więc test 2027 sprawdza tylko pozycję, która
ich nie potrzebuje.

Dane fikcyjne: PESEL-e mają poprawną cyfrę kontrolną, nazwiska wymyślone.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import NieprawidloweDaneError, PodatkiError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.place import obliczenia
from eliczydlo.podatki import ubezpieczenie as podatki_ubezpieczenie
from eliczydlo.place import kartoteka as place_kartoteka
from eliczydlo.uslugi import place as uslugi_place
from eliczydlo.uslugi import podatki as uslugi_podatki
from eliczydlo.uslugi import skrzynka as uslugi_skrzynka
from tests.stare_fikstury import NIP_TESTOWY, oznacz_podmiot

PESEL_ZLECENIUSZ = "85122000017"  # 1985-12-20, mężczyzna


def _cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Spółka", "nip": NIP_TESTOWY, "forma_prawna": "sp_zoo"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 1, 1)},
            "sciezki": {"eksport": "eksport", "biezace": "biezace"},
        },
    )


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


def _umowa(cfg, conn, kontekst, *, pesel=PESEL_ZLECENIUSZ, od="2027-01-01", do=None, **kw) -> int:
    argumenty = {
        "imie": "Anna",
        "nazwisko": "Testowa",
        "pesel": pesel,
        "rodzaj": "umowa_zlecenia",
        "obowiazuje_od_tekst": od,
        "obowiazuje_do_tekst": do,
        "wynagradzany": True,
        "kod_tytulu": "041100",
        "kup": "procent20",
        "zarzad_inny_platnik": None,
        "pit2": False,
        "ppk": "nie_uczestniczy",
        "dobrowolne_chorobowe": False,
        "wymiar_etatu": None,
    }
    argumenty.update(kw)
    return uslugi_place.zapisz_umowe_placowa(cfg, conn, kontekst=kontekst, **argumenty)


def _stopa(cfg, conn, kontekst) -> None:
    uslugi_place.zapisz_stope_wypadkowa(
        cfg,
        conn,
        kontekst=kontekst,
        obowiazuje_od_tekst="2026-01-01",
        obowiazuje_do_tekst=None,
        stopa_tekst="1,67",
        podstawa="art. 28 ust. 1 ustawy wypadkowej",
    )


def _lista(cfg, conn, kontekst, *, miesiac: str, data_wyplaty: str) -> int:
    return uslugi_place.utworz_liste_plac(
        cfg,
        conn,
        kontekst=kontekst,
        miesiac_tekst=miesiac,
        data_wyplaty_tekst=data_wyplaty,
        numer_tekst=miesiac,
    )


def _pozycje(conn) -> int:
    return conn.execute("SELECT COUNT(*) FROM pozycja_listy_plac").fetchone()[0]


def _kolumna(conn, pozycja_id: int, kolumna: str) -> str | None:
    # Nazwy kolumn są stałe w tym teście (nie z wejścia), więc składanie SQL jest bezpieczne.
    return conn.execute(
        f"SELECT {kolumna} FROM pozycja_listy_plac WHERE id = ?", (pozycja_id,)
    ).fetchone()[0]


def _podstawa_etatu(conn, umowa_id: int, miesiac: str, kwota: str) -> None:
    # Kartoteka podstaw jest jedynym źródłem podstawy z etatu, także dla zleceniobiorcy.
    podatki_ubezpieczenie.zapisz_podstawe_etatu(
        conn, ubezpieczony_id=place_kartoteka.pobierz_umowe(conn, umowa_id).ubezpieczony_id,
        miesiac_od=miesiac, miesiac_do=None, kwota=Decimal(kwota),
    )


def _pesel_z_numerem(nr: int) -> str:
    """PESEL z poprawną cyfrą kontrolną: urodzony 1985-01-01, numer seryjny `nr`."""
    cyfry = [int(c) for c in f"850101{nr:04d}"]
    wagi = [1, 3, 7, 9, 1, 3, 7, 9, 1, 3]
    kontrolna = (10 - sum(c * w for c, w in zip(cyfry, wagi)) % 10) % 10
    return "".join(map(str, cyfry)) + str(kontrolna)


# --- zbieg z etatem (art. 9 ust. 1a u.s.u.s.) --------------------------------

def test_zbieg_4950_w_2027_zlecenie_tylko_zdrowotna(tmp_path, conn, kontekst):
    # Etat u innego płatnika 4950,00 zł = minimalne wynagrodzenie 2027 (art. 9 ust. 1a):
    # zlecenie 3000 zł niesie tylko zdrowotną, 9 % x 3000 = 270,00 zł (art. 79a ust. 1 pkt 1).
    # Emerytalne, rentowe, FP, FGŚP i ich podstawa to zero: bez E/R nie ma czego liczyć, więc
    # brak stawek FP, FS i FGŚP na 2027 r. nie blokuje tej pozycji.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(
        cfg, conn, kontekst, od="2027-01-01", naleznosc_umowy_tekst="3000,00",
        oswiadczenie="zbieg_z_etatem", oswiadczenie_data_tekst="2027-01-01",
    )
    lista_id = _lista(cfg, conn, kontekst, miesiac="2027-01", data_wyplaty="2027-02-10")
    _podstawa_etatu(conn, umowa_id, "2027-01", "4950.00")
    pozycja_id = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
        brutto_tekst="3000", godziny_tekst="90",
    ).id
    assert _kolumna(conn, pozycja_id, "emerytalne_ubezpieczonego") == "0.00"
    assert _kolumna(conn, pozycja_id, "rentowe_ubezpieczonego") == "0.00"
    assert _kolumna(conn, pozycja_id, "emerytalne_platnika") == "0.00"
    assert _kolumna(conn, pozycja_id, "rentowe_platnika") == "0.00"
    assert _kolumna(conn, pozycja_id, "fp_fs") == "0.00"
    assert _kolumna(conn, pozycja_id, "fgsp") == "0.00"
    assert _kolumna(conn, pozycja_id, "podstawa_er") == "0.00"
    assert _kolumna(conn, pozycja_id, "zdrowotna") == "270.00"
    assert _kolumna(conn, pozycja_id, "godziny") == "90.00"


def test_zbieg_4949_99_w_2027_odmawia_bez_zapisu(tmp_path, conn, kontekst):
    # 4949,99 zł < 4950,00 zł (art. 18 ust. 4 pkt 5a): zlecenie obejmuje też E i R, więc
    # program tego nie liczy i odmawia. Lista zostaje bez pozycji.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(
        cfg, conn, kontekst, od="2027-01-01", naleznosc_umowy_tekst="3000,00",
        oswiadczenie="zbieg_z_etatem", oswiadczenie_data_tekst="2027-01-01",
    )
    lista_id = _lista(cfg, conn, kontekst, miesiac="2027-01", data_wyplaty="2027-02-10")
    _podstawa_etatu(conn, umowa_id, "2027-01", "4949.99")
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_place.dodaj_pozycje_listy_plac(
            cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
            brutto_tekst="3000", godziny_tekst="90",
        )
    assert blad.value.kod == "place.zbieg"
    assert "niższa" in str(blad.value)
    assert _pozycje(conn) == 0


def test_zbieg_bez_podstawy_z_etatu_odmawia(tmp_path, conn, kontekst):
    # Brak podstawy z etatu to nie „zero”: zbiegu nie wolno przyjąć bez pokrycia.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(
        cfg, conn, kontekst, od="2027-01-01", naleznosc_umowy_tekst="3000,00",
        oswiadczenie="zbieg_z_etatem", oswiadczenie_data_tekst="2027-01-01",
    )
    lista_id = _lista(cfg, conn, kontekst, miesiac="2027-01", data_wyplaty="2027-02-10")
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_place.dodaj_pozycje_listy_plac(
            cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
            brutto_tekst="3000", godziny_tekst="90",
        )
    assert blad.value.kod == "place.zbieg"
    assert "kartoteka podstaw" in str(blad.value)
    assert _pozycje(conn) == 0


def test_zlecenie_bez_zbiegu_nie_czyta_kartoteki(tmp_path, conn, kontekst):
    # Bez oświadczenia zbieg nie zachodzi, więc podstawa z etatu w kartotece nie zmienia pozycji.
    # Zlecenie 3000 zł w 2026 r.: emerytalne 9,76 % x 3000 = 292,80 zł, mimo wpisu 4950,00 zł.
    cfg = _cfg(tmp_path)
    _stopa(cfg, conn, kontekst)
    umowa_id = _umowa(cfg, conn, kontekst, od="2026-01-01", naleznosc_umowy_tekst="3000,00")
    _podstawa_etatu(conn, umowa_id, "2026-11", "4950.00")
    lista_id = _lista(cfg, conn, kontekst, miesiac="2026-11", data_wyplaty="2026-12-10")
    pozycja_id = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
        brutto_tekst="3000", godziny_tekst="90",
    ).id
    assert _kolumna(conn, pozycja_id, "emerytalne_ubezpieczonego") == "292.80"


# --- stawka godzinowa zlecenia (art. 8a ust. 1 ustawy o minimalnym wynagrodzeniu) ---

def test_zlecenie_100_godzin_za_3000_w_2027_odmawia(tmp_path, conn, kontekst):
    # 3000 zł / 100 godz. = 30,00 zł za godzinę < 32,30 zł (rozporządzenie na 2027 r., § 2).
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, od="2027-01-01", naleznosc_umowy_tekst="3000,00")
    lista_id = _lista(cfg, conn, kontekst, miesiac="2027-01", data_wyplaty="2027-02-10")
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_place.dodaj_pozycje_listy_plac(
            cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
            brutto_tekst="3000", godziny_tekst="100",
        )
    assert blad.value.kod == "place.stawka_godzinowa"
    assert "30,00 zł" in str(blad.value)
    assert "32,30 zł" in str(blad.value)
    assert _pozycje(conn) == 0


def test_zlecenie_bez_godzin_odmawia(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, od="2027-01-01", naleznosc_umowy_tekst="3000,00")
    lista_id = _lista(cfg, conn, kontekst, miesiac="2027-01", data_wyplaty="2027-02-10")
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_place.dodaj_pozycje_listy_plac(
            cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
            brutto_tekst="3000",
        )
    assert blad.value.kod == "place.godziny"
    assert _pozycje(conn) == 0


def test_godziny_przy_umowie_o_prace_odmawia(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(
        cfg, conn, kontekst, rodzaj="umowa_o_prace", od="2027-01-01",
        kod_tytulu="011000", kup="podstawowe", wymiar_etatu="1/1", pesel=PESEL_ZLECENIUSZ,
    )
    lista_id = _lista(cfg, conn, kontekst, miesiac="2027-01", data_wyplaty="2027-02-10")
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_place.dodaj_pozycje_listy_plac(
            cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
            brutto_tekst="6000", godziny_tekst="160",
        )
    assert blad.value.kod == "place.godziny"


@pytest.mark.parametrize(
    ("brutto", "zapisana"),
    [("3140", True), ("3139.99", False)],
)
def test_stawka_godzinowa_2026_granica_31_40(tmp_path, conn, kontekst, brutto, zapisana):
    # 100 godz. x 31,40 zł = 3140,00 zł: równa stawka przechodzi, 1 grosz mniej odmawia.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, od="2026-01-01", naleznosc_umowy_tekst=brutto.replace(".", ","))
    _stopa(cfg, conn, kontekst)
    lista_id = _lista(cfg, conn, kontekst, miesiac="2026-11", data_wyplaty="2026-12-10")
    if zapisana:
        uslugi_place.dodaj_pozycje_listy_plac(
            cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
            brutto_tekst=brutto, godziny_tekst="100",
        )
        assert _pozycje(conn) == 1
    else:
        with pytest.raises(NieprawidloweDaneError) as blad:
            uslugi_place.dodaj_pozycje_listy_plac(
                cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
                brutto_tekst=brutto, godziny_tekst="100",
            )
        assert blad.value.kod == "place.stawka_godzinowa"
        assert _pozycje(conn) == 0


# --- podstawa E i R po limicie rocznym (art. 19 ust. 1 u.s.u.s.) ------------------

def test_limit_er_obcina_tylko_emerytalne_i_rentowe():
    # Brutto 6000 zł, pozostało 4000 zł limitu (art. 19 ust. 1), stawki 2026, stopa wypadkowa 1,67 %.
    # Podstawa E i R = 4000,00 zł. Emerytalne 4000 x 9,76 % = 390,40 zł; rentowe 4000 x 1,5 % = 60,00 zł.
    # Chorobowe 6000 x 2,45 % = 147,00 zł i wypadkowe 6000 x 1,67 % = 100,20 zł (art. 20 ust. 2).
    # FP+FS 6000 x 2,45 % = 147,00 zł (bez limitu, art. 259 ust. 1 u.r.p.s.s.), FGŚP 6000 x 0,10 % = 6,00 zł.
    # Płatnik: emerytalne 4000 x 9,76 % = 390,40 zł, rentowe 4000 x 6,5 % = 260,00 zł.
    # Zdrowotna od 6000 - (390,40 + 60,00 + 147,00) = 5402,60 zł, x 9 % = 486,234 zł -> 486,23 zł.
    # Koszt pracodawcy 6000 + 390,40 + 260,00 + 100,20 + 147,00 + 6,00 = 6903,60 zł.
    dzien = date(2026, 11, 1)
    wynik = obliczenia.wylicz(
        brutto=Decimal("6000"),
        wynagrodzenie_chorobowe=Decimal("0"),
        zasilek_platnika=Decimal("0"),
        zakres=("emerytalne", "rentowe", "wypadkowe", "chorobowe", "zdrowotne"),
        kup="brak",
        pit2=False,
        stopa_wypadkowa=Decimal("0.0167"),
        plec="mezczyzna",
        urodzenie=date(1985, 1, 1),
        pierwszy_dzien=dzien,
        stawki=obliczenia.Stawki.z_rejestru(dzien),
        limit_er=Decimal("4000"),
        ppk_uczestniczy=False,
        ppk_przychod=Decimal("0"),
    )
    assert wynik.podstawa_er == Decimal("4000.00")
    assert wynik.podstawa_spoeczna == Decimal("6000.00")
    assert wynik.emerytalne_ubezpieczonego == Decimal("390.40")
    assert wynik.rentowe_ubezpieczonego == Decimal("60.00")
    assert wynik.chorobowe_ubezpieczonego == Decimal("147.00")
    assert wynik.emerytalne_platnika == Decimal("390.40")
    assert wynik.rentowe_platnika == Decimal("260.00")
    assert wynik.wypadkowe_platnika == Decimal("100.20")
    assert wynik.fp_fs == Decimal("147.00")
    assert wynik.fgsp == Decimal("6.00")
    assert wynik.zdrowotna == Decimal("486.23")
    assert wynik.koszt_pracodawcy == Decimal("6903.60")


def test_bez_limitu_er_podstawa_w_calosci():
    # Ten sam przypadek bez limitu: emerytalne 6000 x 9,76 % = 585,60 zł, podstawa E i R 6000 zł.
    dzien = date(2026, 11, 1)
    wynik = obliczenia.wylicz(
        brutto=Decimal("6000"),
        wynagrodzenie_chorobowe=Decimal("0"),
        zasilek_platnika=Decimal("0"),
        zakres=("emerytalne", "rentowe", "wypadkowe", "chorobowe", "zdrowotne"),
        kup="brak",
        pit2=False,
        stopa_wypadkowa=Decimal("0.0167"),
        plec="mezczyzna",
        urodzenie=date(1985, 1, 1),
        pierwszy_dzien=dzien,
        stawki=obliczenia.Stawki.z_rejestru(dzien),
        ppk_uczestniczy=False,
        ppk_przychod=Decimal("0"),
    )
    assert wynik.podstawa_er == Decimal("6000.00")
    assert wynik.emerytalne_ubezpieczonego == Decimal("585.60")


# --- ZUS-IWA (art. 31 ust. 6 ustawy o ubezpieczeniach wypadkowych) -----------------

def _umowy_wypadkowe(cfg, conn, kontekst, liczba: int, *, do: str | None = "2027-12-31") -> None:
    for nr in range(1, liczba + 1):
        _umowa(
            cfg, conn, kontekst, pesel=_pesel_z_numerem(nr), od="2027-01-01", do=do,
        )


def test_iwa_dla_platnika_z_10_ubezpieczonymi_za_2027(tmp_path, conn, kontekst):
    # 10 osób zgłoszonych przez cały 2027 r.: średnia 10 >= 10 (art. 28 ust. 2 i 3), więc
    # informacja ZUS-IWA za 2027 r. do 31.01.2028 (poniedziałek, bez przesunięcia).
    cfg = _cfg(tmp_path)
    _umowy_wypadkowe(cfg, conn, kontekst, 10)
    assert place_kartoteka.lata_z_informacja_iwa(conn, date(2028, 1, 10), dolicz_wlasciciela=False) == (2027,)
    terminy = uslugi_skrzynka.terminy_podmiotu(cfg, conn, date(2028, 1, 10))
    iwa = [t for t in terminy if "ZUS-IWA za 2027" in t.opis]
    assert [t.data for t in iwa] == [date(2028, 1, 31)]


def test_zawiadomienie_o_stopie_do_20_kwietnia_po_zus_iwa(tmp_path, conn, kontekst):
    # 10 osób w 2027 r.: stopę na 2028 r. ustala ZUS i zawiadamia o niej do 20 kwietnia 2028 r.
    # (art. 28 ust. 2 i art. 32 ust. 1 ustawy wypadkowej). 20.04.2028 to czwartek, bez przesunięcia.
    cfg = _cfg(tmp_path)
    _umowy_wypadkowe(cfg, conn, kontekst, 10)
    terminy = uslugi_skrzynka.terminy_podmiotu(cfg, conn, date(2028, 1, 10))
    zawiadomienia = [t for t in terminy if "Zawiadomienie ZUS o stopie wypadkowej na 2028" in t.opis]
    assert [t.data for t in zawiadomienia] == [date(2028, 4, 20)]


def test_od_10_ubezpieczonych_bez_wpisanej_stopy_odmawia(tmp_path, conn, kontekst):
    # Od 10 ubezpieczonych stopa wypadkowa jest ustalana przez ZUS (art. 28 ust. 2 ustawy wypadkowej),
    # więc stopy z rozporządzenia tu nie wolno wziąć. Bez wpisanej stopy na koniec miesiąca
    # pozycja odmawia i nic nie zapisuje.
    cfg = _cfg(tmp_path)
    _umowy_wypadkowe(cfg, conn, kontekst, 10)
    umowa_id = conn.execute("SELECT id FROM umowa_placowa ORDER BY id LIMIT 1").fetchone()[0]
    conn.execute("UPDATE umowa_placowa SET naleznosc_umowy = '6000.00' WHERE id = ?", (umowa_id,))
    lista_id = _lista(cfg, conn, kontekst, miesiac="2027-01", data_wyplaty="2027-02-10")
    with pytest.raises(PodatkiError, match="ustalona przez") as blad:
        uslugi_place.dodaj_pozycje_listy_plac(
            cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
            brutto_tekst="6000", godziny_tekst="100",
        )
    assert blad.value.kod == "podatki.zakres_skladek_nieobslugiwany"
    assert conn.execute("SELECT COUNT(*) FROM pozycja_listy_plac").fetchone()[0] == 0


def test_iwa_nie_powstaje_przy_9_ubezpieczonych(tmp_path, conn, kontekst):
    # 9 osób: średnia 9 < 10, więc płatnik nie przekazuje ZUS-IWA (art. 28 ust. 1 wypadkowej).
    cfg = _cfg(tmp_path)
    _umowy_wypadkowe(cfg, conn, kontekst, 9)
    assert place_kartoteka.lata_z_informacja_iwa(conn, date(2028, 1, 10), dolicz_wlasciciela=False) == ()


def test_zbieg_4950_w_spolce_podstawa_wpisana_przez_usluge_kartoteki(tmp_path, conn, kontekst):
    # Zleceniobiorca spółki w zbiegu: podstawę wpisuje usługa kartoteki podstaw (brama KPiR jej nie
    # dotyczy), a pozycja spółki ją czyta. Etat u innego płatnika 4950,00 zł = minimum 2027 (art. 9
    # ust. 1a): zlecenie 3000 zł niesie tylko zdrowotną, 9 % x 3000 = 270,00 zł.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(
        cfg, conn, kontekst, od="2027-01-01",
        oswiadczenie="zbieg_z_etatem", oswiadczenie_data_tekst="2027-01-01",
        naleznosc_umowy_tekst="3000,00",
    )
    osoba = place_kartoteka.pobierz_umowe(conn, umowa_id).ubezpieczony_id
    uslugi_podatki.zapisz_podstawe_etatu(
        cfg, conn, kontekst=kontekst, ubezpieczony_id=osoba,
        miesiac_od="2027-01", miesiac_do=None, kwota_tekst="4950,00",
    )
    lista_id = _lista(cfg, conn, kontekst, miesiac="2027-01", data_wyplaty="2027-02-10")
    pozycja_id = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
        brutto_tekst="3000", godziny_tekst="90",
    ).id
    assert _kolumna(conn, pozycja_id, "emerytalne_ubezpieczonego") == "0.00"
    assert _kolumna(conn, pozycja_id, "zdrowotna") == "270.00"


def test_stopa_wypadkowa_wedlug_sredniej_z_poprzedniego_roku(tmp_path, conn, kontekst):
    # Rok składkowy od 1.04.2028 bierze średnią z 2027 r. (art. 28 ust. 3 ustawy wypadkowej). Dziesięć osób
    # przez cały 2027 r. daje 10, więc w kwietniu 2028 r. obowiązuje stopa z ZUS, choć umowy już wygasły.
    # Styczeń 2028 r. to jeszcze rok składkowy 2027/2028: w 2026 r. zgłoszeń nie było, więc liczy się
    # pierwszy miesiąc zgłoszenia (ust. 4), też 10 osób.
    cfg = _cfg(tmp_path)
    _umowy_wypadkowe(cfg, conn, kontekst, 10)
    liczba = place_kartoteka.liczba_ubezpieczonych_do_stopy
    assert liczba(conn, date(2028, 4, 1), dolicz_wlasciciela=False) == 10
    assert liczba(conn, date(2028, 1, 1), dolicz_wlasciciela=False) == 10
    # Od kwietnia 2029 r. decyduje 2028 r., w którym nikogo nie zgłoszono: wtedy liczy się pierwszy miesiąc zgłoszenia
    # (styczeń 2027, 10 osób). Rok bez zgłoszeń sprawdza ta asercja, a nie liczba zgłoszonych w kwietniu 2028 r.
    assert liczba(conn, date(2029, 4, 1), dolicz_wlasciciela=False) == 10


def test_srednia_do_stopy_liczy_miesiace_zgloszenia(tmp_path, conn, kontekst):
    # Dwanaście osób tylko w styczniu 2027 r. i jedna przez cały rok: (13 + 11 * 1) / 12 = 2, a nie 13.
    cfg = _cfg(tmp_path)
    _umowy_wypadkowe(cfg, conn, kontekst, 12, do="2027-01-31")
    _umowa(cfg, conn, kontekst, pesel=_pesel_z_numerem(13), od="2027-01-01", do="2027-12-31")
    assert place_kartoteka.liczba_ubezpieczonych_do_stopy(
        conn, date(2028, 5, 1), dolicz_wlasciciela=False
    ) == 2


def test_granica_roku_skladkowego_w_kwietniu_2029_zmienia_rok_sredniej(tmp_path, conn, kontekst):
    # 12 osób przez cały 2027 r. i 2 osoby przez cały 2028 r.: średnie to 12 (2027) i 2 (2028). Dla 31.03.2029 r.
    # rok składkowy to 1.04.2028-31.03.2029, czyli średnia z 2027 r.; od 1.04.2029 r. średnia z 2028 r. Błędna granica
    # roku (`dzien.year - 1`) dałaby dla 31.03.2029 r. wynik z 2028 r. (2) zamiast 12.
    cfg = _cfg(tmp_path)
    _umowy_wypadkowe(cfg, conn, kontekst, 12)
    for nr in (101, 102):
        _umowa(cfg, conn, kontekst, pesel=_pesel_z_numerem(nr), od="2028-01-01", do="2028-12-31")
    liczba = place_kartoteka.liczba_ubezpieczonych_do_stopy
    assert liczba(conn, date(2029, 3, 31), dolicz_wlasciciela=False) == 12
    assert liczba(conn, date(2029, 4, 1), dolicz_wlasciciela=False) == 2
    # Rok 2029 bez zgłoszeń: liczy się pierwszy miesiąc zgłoszenia (styczeń 2027, 12 osób), zgodnie z art. 28 ust. 4.
    assert liczba(conn, date(2030, 4, 1), dolicz_wlasciciela=False) == 12


@pytest.mark.parametrize(
    ("brutto", "zapisana"),
    [("3050", True), ("3049.99", False)],
)
def test_stawka_godzinowa_2025_granica_30_50(tmp_path, conn, kontekst, brutto, zapisana):
    # Rok 2025: minimalna stawka godzinowa 30,50 zł (rozporządzenie RM z 12.09.2024, Dz.U. 2024 poz. 1362, § 2).
    # 100 godz. x 30,50 zł = 3050,00 zł: równa stawka przechodzi, a emerytalne 9,76 % x 3050 = 297,68 zł.
    # 3049,99 zł to 30,49 zł za godzinę (ROUND_DOWN), poniżej 30,50 zł, odmowa.
    cfg = _cfg(tmp_path)
    # Zlecenie musi mieć kwotę należności (art. 30 ust. 1 pkt 5a: od niej zależy ryczałt), inaczej pozycja odmawia wcześniej.
    umowa_id = _umowa(cfg, conn, kontekst, od="2025-01-01", naleznosc_umowy_tekst="3050,00")
    uslugi_place.zapisz_stope_wypadkowa(
        cfg,
        conn,
        kontekst=kontekst,
        obowiazuje_od_tekst="2025-01-01",
        obowiazuje_do_tekst=None,
        stopa_tekst="1,67",
        podstawa="art. 28 ust. 1 ustawy wypadkowej",
    )
    lista_id = _lista(cfg, conn, kontekst, miesiac="2025-03", data_wyplaty="2025-04-10")
    if zapisana:
        pozycja_id = uslugi_place.dodaj_pozycje_listy_plac(
            cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
            brutto_tekst=brutto, godziny_tekst="100",
        ).id
        assert _kolumna(conn, pozycja_id, "emerytalne_ubezpieczonego") == "297.68"
    else:
        with pytest.raises(NieprawidloweDaneError) as blad:
            uslugi_place.dodaj_pozycje_listy_plac(
                cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
                brutto_tekst=brutto, godziny_tekst="100",
            )
        assert blad.value.kod == "place.stawka_godzinowa"
        assert "30,50 zł" in str(blad.value)
        assert _pozycje(conn) == 0


def test_iwa_liczy_wlasciciela_jdg_w_miesiacach_z_okresem_ubezpieczenia(tmp_path, conn, kontekst):
    # JDG: 9 pracowników i właściciel z okresem ubezpieczenia przez cały 2027 r. Średnia to
    # (9 * 12 + 1 * 12) / 12 = 10 >= 10 (art. 28 ust. 2 i 3 ustawy wypadkowej), więc ZUS-IWA za 2027 r.
    # się należy. Bez właściciela średnia to 9 (test wyżej) i informacji nie ma.
    _umowy_wypadkowe(_cfg(tmp_path), conn, kontekst, 9)
    # Okres właściciela idzie przez usługę z zakresem JDG (wypadkowe w zakresie). Okres bez składki wypadkowej
    # nie daje ani osoby, ani miesiąca w średniej, więc surowy wiersz bez zakresu go pomijałby.
    wlasciciel = podatki_ubezpieczenie.zapisz_ubezpieczonego(
        conn, imie="Jan", nazwisko="Wlasciciel", pesel=_pesel_z_numerem(99), rola="wlasciciel"
    )
    podatki_ubezpieczenie.zapisz_okres(
        conn,
        ubezpieczony_id=wlasciciel,
        kod_tytulu="051100",
        obowiazuje_od=date(2027, 1, 1),
        obowiazuje_do=None,
        podstawa_zdrowotnej="dochod",
        podstawa_deklarowana=None,
        zakres_skladek=("emerytalne", "rentowe", "chorobowe", "wypadkowe", "zdrowotne"),
    )
    assert place_kartoteka.lata_z_informacja_iwa(conn, date(2028, 1, 10), dolicz_wlasciciela=False) == ()
    assert place_kartoteka.lata_z_informacja_iwa(conn, date(2028, 1, 10), dolicz_wlasciciela=True) == (2027,)
