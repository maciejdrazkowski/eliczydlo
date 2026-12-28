"""Wynagrodzenie za czas choroby i ekwiwalent za urlop na liście płac (art. 85, 92, 149 i 171 KP).

Wartości oczekiwane policzone z przepisów: podstawa 6000 zł, 10 dni → 1600,00; ciąża → 2000,00; pracownik po 50.
roku życia, 20 dni → 14 dni po 2240,00 (reszta na zasiłku ZUS); lista bez ewidencji czasu pracy → odmowa; termin
wypłaty za grudzień 2026 (10.01.2027, niedziela) → 8.01.2027.

Podstawa 6000 zł po składkach (art. 3 pkt 3) to brutto 6953,30 zł w każdym z 12 miesięcy przed listopadem 2026:
6953,30 − 9,76 % − 1,5 % − 2,45 % = 6000,00 (składki z zaokrągleniem do grosza).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.place import ekwiwalent as place_ekwiwalent
from eliczydlo.place import kartoteka as place_kartoteka
from eliczydlo.place import lista as lista_plac
from eliczydlo.place import zasilki as z
from eliczydlo.uslugi import place as uslugi_place

#: Dzień, na który liczą się wartości z rejestru reguł.
NA_DZIEN = date(2026, 6, 1)
from tests.conftest import czas_pracy_tak, oznacz_podmiot
from tests.test_place_lista import _cfg, _ewidencja, _historia_12, _stopa, _umowa
from tests.test_zus_kedu_platnika import _zasilek

PESEL_PO_50 = "70031500017"  # 1970-03-15: w 2026 r. ukończył 50 lat, więc 14 dni (art. 92 § 5 KP)
BRUTTO_PODSTAWA_6000 = "6953.30"
D = Decimal


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


# --- czyste funkcje: stawka, limit, termin, ekwiwalent -----------------------------

@pytest.mark.parametrize("przyczyna, stopa", [("brak", D("0.80")), ("ciaza", D("1.00")),
                                              ("wypadek_w_drodze", D("1.00")), ("dawca", D("1.00"))])
def test_stopa_chorobowego_wedlug_przyczyny(przyczyna, stopa):
    assert z.stopa_wynagrodzenia_chorobowego(przyczyna, na_dzien=NA_DZIEN) == stopa


@pytest.mark.parametrize("przyczyna", [None, "", "inna"])
def test_stopa_chorobowego_bez_przyczyny_odmawia(przyczyna):
    with pytest.raises(NieprawidloweDaneError):
        z.stopa_wynagrodzenia_chorobowego(przyczyna, na_dzien=NA_DZIEN)


def test_kwota_6000_10_dni_to_1600_i_ciaza_2000():
    assert z.kwota_zasilku(D("6000"), 10, z.stopa_wynagrodzenia_chorobowego("brak", na_dzien=NA_DZIEN), na_dzien=NA_DZIEN) == D("1600.00")
    assert z.kwota_zasilku(D("6000"), 10, z.stopa_wynagrodzenia_chorobowego("ciaza", na_dzien=NA_DZIEN), na_dzien=NA_DZIEN) == D("2000.00")


def test_limit_dni_po_50_roku_zycia():
    # Ukończył 50 lat w 2020 r.: w 2026 r. limit 14 dni (art. 92 § 5 KP: niezdolność po roku ukończenia 50 lat).
    assert z.limit_dni_chorobowego(date(1970, 3, 15), 2026, zwykly=33, po_50=14) == 14
    # Ukończy 50 lat w 2026 r.: w roku ukończenia jeszcze 33 dni, od 2027 r. 14.
    assert z.limit_dni_chorobowego(date(1976, 5, 1), 2026, zwykly=33, po_50=14) == 33
    assert z.limit_dni_chorobowego(date(1976, 5, 1), 2027, zwykly=33, po_50=14) == 14


def test_wspolczynnik_ekwiwalentu_2026_pelny_etat():
    # 2026: 261 dni od poniedziałku do piątku, minus 8 świąt w dni robocze (w tym Wigilia, dzień wolny od 2025 r.)
    # i minus 2 święta w sobotę (15.08 i 26.12, art. 130 § 2 KP): 251. Wymiar 2008 godzin. 251 / 12 = 20,9166… -> 20,92.
    assert place_ekwiwalent.dni_robocze_roku(2026) == 251
    assert place_ekwiwalent.wspolczynnik_ekwiwalentu(2026, D("1")) == D("20.92")


def test_wspolczynnik_ekwiwalentu_2025_swieta_w_sobote_obnizaja_wymiar():
    # 2025: 261 dni pon.–pt., 10 świąt w dni robocze (w tym 24.12, 26.12) i 2 w soboty (03.05, 01.11): 249.
    assert place_ekwiwalent.dni_robocze_roku(2025) == 249


def test_wspolczynnik_ekwiwalentu_obniza_sie_przy_niepelnym_etacie():
    # 251 / 24 = 10,4583… -> 10,46.
    assert place_ekwiwalent.wspolczynnik_ekwiwalentu(2026, D("0.5")) == D("10.46")


def test_wspolczynnik_ekwiwalentu_odmawia_poza_zakresem_etatu():
    with pytest.raises(NieprawidloweDaneError):
        place_ekwiwalent.wspolczynnik_ekwiwalentu(2026, D("0"))
    with pytest.raises(NieprawidloweDaneError):
        place_ekwiwalent.wspolczynnik_ekwiwalentu(2026, D("1.5"))


def test_ekwiwalent_6000_za_40_godzin_przy_normie_8_i_wspolczynniku_20_92():
    # 40 godzin to 5 dni po 8 godzin: 6000 × 40 / (20,92 × 8) = 1434,0344 → 1434,03.
    wsp = place_ekwiwalent.wspolczynnik_ekwiwalentu(2026, D("1"))
    assert place_ekwiwalent.ekwiwalent_za_godziny(D("6000"), wsp, 40, 8) == D("1434.03")


def test_ekwiwalent_44_godziny_przy_normie_8():
    # Pełny etat, 44 godziny: 6000 × 44 / (20,92 × 8) = 264000 / 167,36 = 1577,4378 → 1577,44.
    wsp = place_ekwiwalent.wspolczynnik_ekwiwalentu(2026, D("1"))
    assert place_ekwiwalent.ekwiwalent_za_godziny(D("6000"), wsp, 44, 8) == D("1577.44")


def test_ekwiwalent_44_godziny_przy_normie_7():
    # Ten sam etat, norma 7 godzin: 6000 × 44 / (20,92 × 7) = 264000 / 146,44 = 1802,7861 → 1802,79.
    wsp = place_ekwiwalent.wspolczynnik_ekwiwalentu(2026, D("1"))
    assert place_ekwiwalent.ekwiwalent_za_godziny(D("6000"), wsp, 44, 7) == D("1802.79")


@pytest.mark.parametrize("stopien, norma", [("0", 8), ("1", 8), ("2", 7), ("3", 7), ("4", 8)])
def test_norma_dobowa_7_godzin_tylko_przy_stopniu_2_lub_3(stopien, norma):
    assert place_ekwiwalent.norma_dobowa(stopien) == norma


def test_ekwiwalent_odmawia_zero_godzin():
    wsp = place_ekwiwalent.wspolczynnik_ekwiwalentu(2026, D("1"))
    with pytest.raises(NieprawidloweDaneError):
        place_ekwiwalent.ekwiwalent_za_godziny(D("6000"), wsp, 0, 8)


def test_ekwiwalent_suma_12_miesiecy_dalaby_wynik_12_razy_za_wysoki():
    # Gdyby program przyjmował sumę 12 miesięcy (72000) jako podstawę, wyszedłby ekwiwalent 17208,41 (72000 × 40 / (20,92 × 8)).
    # Miesięczna podstawa 6000 daje 1434,03: 12-krotnie za wysoko.
    wsp = place_ekwiwalent.wspolczynnik_ekwiwalentu(2026, D("1"))
    assert place_ekwiwalent.ekwiwalent_za_godziny(D("72000"), wsp, 40, 8) == D("17208.41")
    assert place_ekwiwalent.ekwiwalent_za_godziny(D("72000") / 12, wsp, 40, 8) == D("1434.03")


def test_termin_wyplaty_grudzien_2026_przesuniety_z_niedzieli_na_pietek():
    # 10.01.2027 to niedziela: art. 85 § 3 KP przesuwa termin wstecz na piątek 8.01.2027.
    assert uslugi_place.termin_wyplaty_wynagrodzenia("2026-12") == date(2027, 1, 8)


def test_termin_wyplaty_listopad_2026_bez_przesuniecia():
    assert uslugi_place.termin_wyplaty_wynagrodzenia("2026-11") == date(2026, 12, 10)


# --- usługa: liczenie kwoty na liście ----------------------------------------------

def _lista_listopad(cfg, conn, kontekst, nieobecnosci: str = "wystepuja") -> int:
    return uslugi_place.utworz_liste_plac(
        cfg,
        conn,
        kontekst=kontekst,
        miesiac_tekst="2026-11",
        data_wyplaty_tekst="2026-12-10",
        numer_tekst="11/2026",
        nieobecnosci=nieobecnosci,
    )


def _chorobowe(cfg, conn, kontekst, lista_id: int, umowa_id: int, *, od: str, do: str, przyczyna: str | None = "brak"):
    return uslugi_place.dodaj_nieobecnosc_listy_plac(
        cfg,
        conn,
        kontekst=kontekst,
        lista_id=lista_id,
        umowa_id=umowa_id,
        rodzaj="choroba",
        okres_od_tekst=od,
        okres_do_tekst=do,
        przyczyna=przyczyna,
        czas_pracy_tekst=czas_pracy_tak("2026-11"),
        dni_u_innych_platnikow_tekst="0",
    )


def test_choroba_10_dni_80_procent_z_podstawy_6000(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, od="2025-01-01")
    _stopa(cfg, conn, kontekst)
    _historia_12(cfg, conn, kontekst, umowa_id)
    lista_id = _lista_listopad(cfg, conn, kontekst)
    _ewidencja(cfg, conn, kontekst, lista_id, umowa_id)

    wynik = _chorobowe(cfg, conn, kontekst, lista_id, umowa_id, od="2026-11-02", do="2026-11-11")

    assert (wynik.dni_platnika, wynik.dni_zasilku) == (10, 0)
    assert wynik.kwota == D("1600.00")
    assert conn.execute("SELECT liczba_dni, kwota FROM nieobecnosc_listy_plac").fetchone() == (10, "1600.00")


def test_choroba_w_ciazy_100_procent(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, od="2025-01-01")
    _stopa(cfg, conn, kontekst)
    _historia_12(cfg, conn, kontekst, umowa_id)
    lista_id = _lista_listopad(cfg, conn, kontekst)
    _ewidencja(cfg, conn, kontekst, lista_id, umowa_id)

    wynik = _chorobowe(cfg, conn, kontekst, lista_id, umowa_id, od="2026-11-02", do="2026-11-11", przyczyna="ciaza")

    assert wynik.kwota == D("2000.00")


def test_choroba_po_50_roku_zycia_14_dni_reszta_na_zasilku(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, pesel=PESEL_PO_50, od="2025-01-01")
    _stopa(cfg, conn, kontekst)
    _historia_12(cfg, conn, kontekst, umowa_id)
    lista_id = _lista_listopad(cfg, conn, kontekst)
    _ewidencja(cfg, conn, kontekst, lista_id, umowa_id)

    wynik = _chorobowe(cfg, conn, kontekst, lista_id, umowa_id, od="2026-11-01", do="2026-11-20")

    assert (wynik.dni_platnika, wynik.dni_zasilku) == (14, 6)
    assert wynik.kwota == D("2240.00")
    assert wynik.okres_do_platnika == date(2026, 11, 14)


def test_limit_roku_liczy_dni_juz_wpisane_w_roku(tmp_path, conn, kontekst):
    # 30 dni wpisanych wcześniej w 2026 r. (seria wpisów do limitu 33): na listopad zostają 3 dni płatnika.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, od="2025-01-01")
    _stopa(cfg, conn, kontekst)
    _historia_12(cfg, conn, kontekst, umowa_id)
    lista_id = _lista_listopad(cfg, conn, kontekst)
    _ewidencja(cfg, conn, kontekst, lista_id, umowa_id)
    lista_plac.wstaw_nieobecnosc(
        conn,
        lista_plac_id=lista_id,
        umowa_id=umowa_id,
        kod_swiadczenia="331",
        okres_od=date(2026, 1, 1),
        okres_do=date(2026, 1, 30),
        liczba_dni=30,
        kwota=D("4800.00"),
        podstawa_wymiaru=D("4314.50"),
    )

    wynik = _chorobowe(cfg, conn, kontekst, lista_id, umowa_id, od="2026-11-01", do="2026-11-05")

    assert (wynik.dni_platnika, wynik.dni_zasilku) == (3, 2)
    assert wynik.kwota == D("480.00")


def test_wyczerpany_limit_odmawia_bez_wiersza(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, od="2025-01-01")
    _stopa(cfg, conn, kontekst)
    _historia_12(cfg, conn, kontekst, umowa_id)
    lista_id = _lista_listopad(cfg, conn, kontekst)
    _ewidencja(cfg, conn, kontekst, lista_id, umowa_id)
    lista_plac.wstaw_nieobecnosc(
        conn, lista_plac_id=lista_id, umowa_id=umowa_id, kod_swiadczenia="331",
        okres_od=date(2026, 1, 1), okres_do=date(2026, 1, 31), liczba_dni=31, kwota=D("4960.00"),
        podstawa_wymiaru=D("4314.50"),
    )
    lista_plac.wstaw_nieobecnosc(
        conn, lista_plac_id=lista_id, umowa_id=umowa_id, kod_swiadczenia="331",
        okres_od=date(2026, 2, 1), okres_do=date(2026, 2, 2), liczba_dni=2, kwota=D("320.00"),
        podstawa_wymiaru=D("4314.50"),
    )

    with pytest.raises(NieprawidloweDaneError, match="Limit 33"):
        _chorobowe(cfg, conn, kontekst, lista_id, umowa_id, od="2026-11-01", do="2026-11-02")
    assert conn.execute("SELECT COUNT(*) FROM nieobecnosc_listy_plac").fetchone()[0] == 2


def test_lista_bez_ewidencji_czasu_pracy_odmawia(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, od="2025-01-01")
    _stopa(cfg, conn, kontekst)
    _historia_12(cfg, conn, kontekst, umowa_id)
    lista_id = _lista_listopad(cfg, conn, kontekst)

    with pytest.raises(NieprawidloweDaneError) as blad:
        _chorobowe(cfg, conn, kontekst, lista_id, umowa_id, od="2026-11-02", do="2026-11-11")
    assert blad.value.kod == "place.ewidencja"
    assert conn.execute("SELECT COUNT(*) FROM nieobecnosc_listy_plac").fetchone()[0] == 0


def test_choroba_bez_przyczyny_odmawia(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, od="2025-01-01")
    _stopa(cfg, conn, kontekst)
    _historia_12(cfg, conn, kontekst, umowa_id)
    lista_id = _lista_listopad(cfg, conn, kontekst)
    _ewidencja(cfg, conn, kontekst, lista_id, umowa_id)

    with pytest.raises(NieprawidloweDaneError, match="przyczyny"):
        _chorobowe(cfg, conn, kontekst, lista_id, umowa_id, od="2026-11-02", do="2026-11-11", przyczyna=None)
    assert conn.execute("SELECT COUNT(*) FROM nieobecnosc_listy_plac").fetchone()[0] == 0


def test_kontynuacja_bez_zapisanej_podstawy_przyjmuje_podstawe_od_platnika(tmp_path, conn, kontekst):
    # Wpis sprzed 0267 bez podstawy (NULL): kontynuacja po 4 dniach przerwy odmawia, dopóki płatnik nie poda podstawy.
    # Z podstawą 5500,00 od płatnika wpis przechodzi: 5500 × 5 dni × 80 % / 30 = 733,33 zł, a podstawa zapisuje się w wierszu.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, od="2025-01-01")
    _stopa(cfg, conn, kontekst)
    _historia_12(cfg, conn, kontekst, umowa_id)
    lista_id = _lista_listopad(cfg, conn, kontekst)
    _ewidencja(cfg, conn, kontekst, lista_id, umowa_id)
    _chorobowe(cfg, conn, kontekst, lista_id, umowa_id, od="2026-11-02", do="2026-11-05")
    conn.execute("UPDATE nieobecnosc_listy_plac SET podstawa_wymiaru = NULL")

    def wpis(podstawa_przejeta_tekst):
        return uslugi_place.dodaj_nieobecnosc_listy_plac(
            cfg,
            conn,
            kontekst=kontekst,
            lista_id=lista_id,
            umowa_id=umowa_id,
            rodzaj="choroba",
            okres_od_tekst="2026-11-10",
            okres_do_tekst="2026-11-14",
            przyczyna="brak",
            czas_pracy_tekst=czas_pracy_tak("2026-11"),
            dni_u_innych_platnikow_tekst="0",
            podstawa_przejeta_tekst=podstawa_przejeta_tekst,
        )

    with pytest.raises(NieprawidloweDaneError, match="nie jest zapisana"):
        wpis(None)
    wynik = wpis("5500,00")
    assert wynik.kwota == D("733.33")
    assert conn.execute(
        "SELECT podstawa_wymiaru FROM nieobecnosc_listy_plac WHERE id = ?", (wynik.id,)
    ).fetchone() == ("5500.00",)


def _wpis_kontynuacji(cfg, conn, kontekst, lista_id: int, umowa_id: int, podstawa_przejeta_tekst: str | None):
    return uslugi_place.dodaj_nieobecnosc_listy_plac(
        cfg,
        conn,
        kontekst=kontekst,
        lista_id=lista_id,
        umowa_id=umowa_id,
        rodzaj="choroba",
        okres_od_tekst="2026-11-10",
        okres_do_tekst="2026-11-14",
        przyczyna="brak",
        czas_pracy_tekst=czas_pracy_tak("2026-11"),
        dni_u_innych_platnikow_tekst="0",
        podstawa_przejeta_tekst=podstawa_przejeta_tekst,
    )


@pytest.mark.parametrize(
    "tekst, zapisana, kwota",
    [("5500", "5500.00", "733.33"), ("5000,5", "5000.50", "666.73")],
)
def test_podstawa_przejeta_bez_groszy_zapisuje_sie_z_dwoma_miejscami(tmp_path, conn, kontekst, tekst, zapisana, kwota):
    # Podstawa od płatnika „5500” albo „5000,5” wchodzi do CHECK podstawa_wymiaru jako 5500.00 albo 5000.50.
    # 5500 × 5 × 80 % / 30 = 733,33; 5000,50 × 5 × 80 % / 30 = 666,7333 → 666,73.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, od="2025-01-01")
    _stopa(cfg, conn, kontekst)
    _historia_12(cfg, conn, kontekst, umowa_id)
    lista_id = _lista_listopad(cfg, conn, kontekst)
    _ewidencja(cfg, conn, kontekst, lista_id, umowa_id)
    _chorobowe(cfg, conn, kontekst, lista_id, umowa_id, od="2026-11-02", do="2026-11-05")
    conn.execute("UPDATE nieobecnosc_listy_plac SET podstawa_wymiaru = NULL")

    wynik = _wpis_kontynuacji(cfg, conn, kontekst, lista_id, umowa_id, tekst)

    assert wynik.kwota == D(kwota)
    assert conn.execute(
        "SELECT podstawa_wymiaru FROM nieobecnosc_listy_plac WHERE id = ?", (wynik.id,)
    ).fetchone() == (zapisana,)


def test_podstawa_przejeta_bez_wczesniejszej_niezdolnosci_odmawia(tmp_path, conn, kontekst):
    # Brak poprzedniej niezdolności w programie: podstawa od płatnika nie ma do czego się odnosić. Odmowa, nie pominięcie.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, od="2025-01-01")
    _stopa(cfg, conn, kontekst)
    _historia_12(cfg, conn, kontekst, umowa_id)
    lista_id = _lista_listopad(cfg, conn, kontekst)
    _ewidencja(cfg, conn, kontekst, lista_id, umowa_id)

    with pytest.raises(NieprawidloweDaneError, match="nie ma wcześniejszej niezdolności"):
        _wpis_kontynuacji(cfg, conn, kontekst, lista_id, umowa_id, "5500,00")
    assert conn.execute("SELECT COUNT(*) FROM nieobecnosc_listy_plac").fetchone() == (0,)


def test_podstawa_przejeta_przy_przerwie_dluzszej_niz_miesiac_odmawia(tmp_path, conn, kontekst):
    # Poprzednia niezdolność w 2026-09 (do 5.09), nowa od 10.11: przerwa 65 dni, więc to nowa niezdolność z 12 miesięcy.
    # Podstawa od płatnika się jej nie stosuje: odmowa. Bez niej wpis przechodzi z podstawą z historii.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, od="2025-01-01")
    _stopa(cfg, conn, kontekst)
    _historia_12(cfg, conn, kontekst, umowa_id)
    lista_id = _lista_listopad(cfg, conn, kontekst)
    _ewidencja(cfg, conn, kontekst, lista_id, umowa_id)
    conn.execute(
        "INSERT INTO nieobecnosc_zus_rsa (umowa_placowa_id, miesiac_naleznosci, kod_swiadczenia, okres_od, okres_do) "
        "VALUES (?, '2026-09', '313', '2026-09-01', '2026-09-05')",
        (umowa_id,),
    )

    with pytest.raises(NieprawidloweDaneError, match="jest dłuższa niż miesiąc"):
        _wpis_kontynuacji(cfg, conn, kontekst, lista_id, umowa_id, "5500,00")
    wynik = _wpis_kontynuacji(cfg, conn, kontekst, lista_id, umowa_id, None)
    # Podstawa z historii 12 miesięcy: 6000,00 (brutto 6953,30 minus 9,76 %, 1,5 % i 2,45 %). 6000 × 5 × 80 % / 30 = 800,00.
    assert wynik.kwota == D("800.00")
    assert conn.execute(
        "SELECT podstawa_wymiaru FROM nieobecnosc_listy_plac WHERE id = ?", (wynik.id,)
    ).fetchone() == ("6000.00",)


def test_ekwiwalent_przy_stopniu_2_liczy_norme_7_godzin(tmp_path, conn, kontekst):
    # Stopień 2 w miesiącu listy: dzień urlopu to 7 godzin. 6000 × 44 / (20,92 × 7) = 1802,79.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, od="2025-01-01")
    _stopa(cfg, conn, kontekst)
    ubezpieczony_id = conn.execute("SELECT ubezpieczony_id FROM umowa_placowa WHERE id = ?", (umowa_id,)).fetchone()[0]
    place_kartoteka.ustaw_status_osoby(conn, ubezpieczony_id, prawo="0", stopien="2", od_dnia=date(2026, 1, 1))
    lista_id = _lista_listopad(cfg, conn, kontekst)

    wynik = uslugi_place.zapisz_ekwiwalent_urlopu_listy(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
        godziny_tekst="44", podstawa_miesieczna_tekst="6000,00",
    )

    assert wynik.godziny == 44
    assert wynik.kwota == D("1802.79")


def test_ekwiwalent_odmawia_zero_godzin_w_usludze(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, od="2025-01-01")
    _stopa(cfg, conn, kontekst)
    lista_id = _lista_listopad(cfg, conn, kontekst)
    with pytest.raises(NieprawidloweDaneError, match="co najmniej 1"):
        uslugi_place.zapisz_ekwiwalent_urlopu_listy(
            cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
            godziny_tekst="0", podstawa_miesieczna_tekst="6000,00",
        )
    assert conn.execute("SELECT COUNT(*) FROM ekwiwalent_urlopu_listy").fetchone() == (0,)


def test_ekwiwalent_wchodzi_do_brutto_pozycji(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, od="2025-01-01")
    _stopa(cfg, conn, kontekst)
    lista_id = _lista_listopad(cfg, conn, kontekst)

    wynik = uslugi_place.zapisz_ekwiwalent_urlopu_listy(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
        godziny_tekst="40", podstawa_miesieczna_tekst="6000,00",
    )

    # 2026: współczynnik 251 / 12 = 20,9166… -> 20,92; 6000 × 40 / (20,92 × 8) = 1434,03.
    assert wynik.kwota == D("1434.03")
    assert wynik.wspolczynnik == D("20.92")
    assert conn.execute(
        "SELECT godziny, podstawa_miesieczna, kwota, wspolczynnik FROM ekwiwalent_urlopu_listy"
    ).fetchone() == (40, "6000.00", "1434.03", "20.9200000000")

    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id, brutto_tekst="6000,00",
    )
    assert conn.execute("SELECT brutto FROM pozycja_listy_plac").fetchone()[0] == "7434.03"


def test_pozycja_z_samym_ekwiwalentem_przyjmuje_brutto_zero(tmp_path, conn, kontekst):
    # Osoba, która w miesiącu dostaje tylko ekwiwalent za 5 dni urlopu (podstawa 6000,00): 6000 × 5 / 20,92 = 1434,03.
    # Pozycja z brutto 0 przyjmuje ekwiwalent jako brutto, a lista się zatwierdza. Przed poprawką brutto 0 odmawiało
    # przy walidacji, choć zatwierdzenie samo wymaga tej pozycji.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, od="2025-01-01")
    _stopa(cfg, conn, kontekst)
    lista_id = _lista_listopad(cfg, conn, kontekst, nieobecnosci="brak")
    uslugi_place.zapisz_ekwiwalent_urlopu_listy(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
        dni_tekst="5", podstawa_miesieczna_tekst="6000,00",
    )

    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id, brutto_tekst="0",
    )
    assert conn.execute("SELECT brutto FROM pozycja_listy_plac").fetchone()[0] == "1434.03"

    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id, dzisiaj=date(2026, 12, 10))
    assert lista_plac.odczytaj_liste(conn, lista_id).status == "zatwierdzona"


def test_brutto_obejmujace_chorobowe_z_listy_mowi_ile_z_niego_to_chorobowe(tmp_path, conn, kontekst):
    # Nieobecność z wynagrodzeniem za czas choroby 500,00 na tej liście i pozycja brutto 6000,00. Brutto obejmuje
    # chorobowe, więc uwaga podaje, ile z niego to chorobowe (500,00) i ile za pracę (5500,00). Brutto nie zmienia się.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, od="2025-01-01")
    _stopa(cfg, conn, kontekst)
    lista_id = _lista_listopad(cfg, conn, kontekst)
    _ewidencja(cfg, conn, kontekst, lista_id, umowa_id)
    lista_plac.wstaw_nieobecnosc(
        conn, lista_plac_id=lista_id, umowa_id=umowa_id, kod_swiadczenia="331",
        okres_od=date(2026, 11, 2), okres_do=date(2026, 11, 3), liczba_dni=2,
        kwota=D("500.00"), podstawa_wymiaru=D("6000.00"),
    )

    wynik = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id, brutto_tekst="6000,00",
    )

    assert any("500,00" in uwaga and "5500,00" in uwaga for uwaga in wynik.uwagi)
    assert conn.execute("SELECT brutto FROM pozycja_listy_plac").fetchone()[0] == "6000.00"


def test_chorobowe_wieksze_od_wpisanego_brutto_odmawia_mimo_ekwiwalentu(tmp_path, conn, kontekst):
    # Chorobowe 500,00 na tej liście i brutto wpisane 0 przy ekwiwalencie 1434,03. Ekwiwalent wchodzi do brutto, więc
    # suma pokryłaby chorobowe, ale wpisane brutto go nie obejmuje: za pracę wyszłoby -500,00. Odmowa bez pozycji.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, od="2025-01-01")
    _stopa(cfg, conn, kontekst)
    lista_id = _lista_listopad(cfg, conn, kontekst)
    _ewidencja(cfg, conn, kontekst, lista_id, umowa_id)
    lista_plac.wstaw_nieobecnosc(
        conn, lista_plac_id=lista_id, umowa_id=umowa_id, kod_swiadczenia="331",
        okres_od=date(2026, 11, 2), okres_do=date(2026, 11, 3), liczba_dni=2,
        kwota=D("500.00"), podstawa_wymiaru=D("6000.00"),
    )
    uslugi_place.zapisz_ekwiwalent_urlopu_listy(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
        dni_tekst="5", podstawa_miesieczna_tekst="6000,00",
    )

    with pytest.raises(NieprawidloweDaneError, match="jest większe od wpisanego brutto") as blad:
        uslugi_place.dodaj_pozycje_listy_plac(
            cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id, brutto_tekst="0",
        )
    assert blad.value.kod == "place.nieobecnosci"
    assert conn.execute("SELECT COUNT(*) FROM pozycja_listy_plac").fetchone()[0] == 0


def test_zatwierdzenie_listy_ze_starym_ekwiwalentem_odmawia(tmp_path, conn, kontekst):
    # Ekwiwalent sprzed poprawki (bez podstawy, liczony od sumy 12 miesięcy) z pozycją już na liście: zatwierdzenie
    # odmawia, zanim kwota pójdzie do DRA i PIT. Lista zostaje robocza.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, od="2025-01-01")
    _stopa(cfg, conn, kontekst)
    lista_id = _lista_listopad(cfg, conn, kontekst)
    uslugi_place.zapisz_ekwiwalent_urlopu_listy(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
        godziny_tekst="40", podstawa_miesieczna_tekst="6000,00",
    )
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id, brutto_tekst="6000,00",
    )
    conn.execute("UPDATE ekwiwalent_urlopu_listy SET podstawa_miesieczna = NULL")
    with pytest.raises(NieprawidloweDaneError, match="sprzed poprawki") as blad:
        uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id, dzisiaj=date(2026, 12, 10))
    assert blad.value.kod == "place.ekwiwalent"
    assert "usuń ją z roboczej listy" in str(blad.value)
    assert lista_plac.odczytaj_liste(conn, lista_id).status != "zatwierdzona"


def test_ekwiwalent_bez_pozycji_umowy_odmawia_zatwierdzenia(tmp_path, conn, kontekst):
    # Ekwiwalent wpisany dla umowy A, a na liście jest tylko pozycja umowy B: kwota nie trafi do DRA ani PIT,
    # a osobno ekwiwalentu nie usuwa się, więc zatwierdzenie odmawia. Kwota ręcznie: 6000 × 5 / 20,92 = 1434,03 zł
    # (ta sama wartość co w test_ekwiwalent_wchodzi_do_brutto_pozycji). Przed poprawką lista się zatwierdzała.
    cfg = _cfg(tmp_path)
    umowa_a = _umowa(cfg, conn, kontekst, od="2025-01-01")
    umowa_b = _umowa(cfg, conn, kontekst, pesel="85122000017", od="2025-01-01")
    _stopa(cfg, conn, kontekst)
    lista_id = _lista_listopad(cfg, conn, kontekst)
    uslugi_place.zapisz_ekwiwalent_urlopu_listy(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_a,
        godziny_tekst="40", podstawa_miesieczna_tekst="6000,00",
    )
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_b, brutto_tekst="6000,00",
    )
    with pytest.raises(NieprawidloweDaneError, match="nie ma pozycji na tej liście") as blad:
        uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id, dzisiaj=date(2026, 12, 10))
    assert blad.value.kod == "place.ekwiwalent"
    assert "1434,03" in str(blad.value)
    assert "usuń roboczą listę" in str(blad.value)
    assert lista_plac.odczytaj_liste(conn, lista_id).status != "zatwierdzona"


def test_droga_z_komunikatu_zatwierdza_te_sama_liste(tmp_path, conn, kontekst):
    # Ekwiwalent sprzed poprawki z pozycją na roboczej liście. Droga z komunikatu na tej samej liście: usuń pozycję,
    # wpisz ekwiwalent ponownie z podstawą 6000,00 (40 godzin: 6000 × 40 / (20,92 × 8) = 1434,03), dodaj pozycję od nowa.
    # Lista się zatwierdza, a brutto to 6000 + 1434,03 = 7434,03. Lista bez nieobecności: oświadczenie „brak”,
    # bo ten test nie ma żadnej nieobecności do wpisania.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, od="2025-01-01")
    _stopa(cfg, conn, kontekst)
    lista_id = _lista_listopad(cfg, conn, kontekst, nieobecnosci="brak")
    uslugi_place.zapisz_ekwiwalent_urlopu_listy(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
        godziny_tekst="40", podstawa_miesieczna_tekst="6000,00",
    )
    pozycja_id = uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id, brutto_tekst="6000,00",
    ).id
    conn.execute("UPDATE ekwiwalent_urlopu_listy SET podstawa_miesieczna = NULL")
    uslugi_place.usun_pozycje_listy_plac(cfg, conn, kontekst=kontekst, pozycja_id=pozycja_id)
    wynik = uslugi_place.zapisz_ekwiwalent_urlopu_listy(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
        godziny_tekst="40", podstawa_miesieczna_tekst="6000,00",
    )
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id, brutto_tekst="6000,00",
    )
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id, dzisiaj=date(2026, 12, 10))

    assert wynik.kwota == D("1434.03")
    assert lista_plac.odczytaj_liste(conn, lista_id).status == "zatwierdzona"
    assert conn.execute("SELECT brutto FROM pozycja_listy_plac").fetchone()[0] == "7434.03"


def test_ekwiwalent_sprzed_poprawki_odmawia_pozycji(tmp_path, conn, kontekst):
    # Wiersz z migracji 0267 bez podstawy (liczony od sumy 12 miesięcy) nie wchodzi do brutto: program nie przelicza go sam.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, od="2025-01-01")
    _stopa(cfg, conn, kontekst)
    lista_id = _lista_listopad(cfg, conn, kontekst)
    uslugi_place.zapisz_ekwiwalent_urlopu_listy(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
        godziny_tekst="40", podstawa_miesieczna_tekst="6000,00",
    )
    conn.execute("UPDATE ekwiwalent_urlopu_listy SET podstawa_miesieczna = NULL")
    with pytest.raises(NieprawidloweDaneError, match="sprzed poprawki"):
        uslugi_place.dodaj_pozycje_listy_plac(
            cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id, brutto_tekst="6000,00",
        )
    assert conn.execute("SELECT COUNT(*) FROM pozycja_listy_plac").fetchone()[0] == 0


def test_ekwiwalent_ponowny_zapis_poprawia_wpis(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, od="2025-01-01")
    _stopa(cfg, conn, kontekst)
    lista_id = _lista_listopad(cfg, conn, kontekst)
    uslugi_place.zapisz_ekwiwalent_urlopu_listy(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
        godziny_tekst="40", podstawa_miesieczna_tekst="6000,00",
    )
    uslugi_place.zapisz_ekwiwalent_urlopu_listy(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
        godziny_tekst="16", podstawa_miesieczna_tekst="6000,00",
    )
    assert conn.execute("SELECT COUNT(*) FROM ekwiwalent_urlopu_listy").fetchone()[0] == 1
    # Ponowny zapis liczy kwotę od nowych godzin: 6000 × 16 / (20,92 × 8) = 573,61, a nie zostaje 1434,03 z pierwszego zapisu.
    assert conn.execute("SELECT godziny, podstawa_miesieczna, kwota FROM ekwiwalent_urlopu_listy").fetchone() == (
        16, "6000.00", "573.61",
    )


def test_ewidencja_zero_przepracowanych_godzin_dozwolone_wymiar_zero_nie(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, od="2025-01-01")
    lista_id = _lista_listopad(cfg, conn, kontekst)
    _ewidencja(cfg, conn, kontekst, lista_id, umowa_id)
    with pytest.raises(NieprawidloweDaneError):
        uslugi_place.zapisz_ewidencje_czasu_pracy_listy(
            cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
            godziny_przepracowane_tekst="0,00", godziny_wymiaru_tekst="0,00",
        )
    uslugi_place.zapisz_ewidencje_czasu_pracy_listy(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
        godziny_przepracowane_tekst="0,00", godziny_wymiaru_tekst="160,00",
    )
    assert conn.execute("SELECT godziny_przepracowane FROM ewidencja_czasu_pracy_listy").fetchone()[0] == "0.00"


def test_wyniki_zapisow_przechodza_przez_kodek_zdalny():
    # Okno na laptopie dostaje wynik zapisu przez kodek: oba wyniki muszą być w rejestrze `_DANE`.
    from eliczydlo.klienci import zdalne_kodek
    from eliczydlo.uslugi.place import WynikEkwiwalentu, WynikNieobecnosci

    nieobecnosc = WynikNieobecnosci(
        id=7, dni_platnika=10, dni_zasilku=0, okres_do_platnika=date(2026, 11, 10), kwota=D("1600.00"),
    )
    ekwiwalent = WynikEkwiwalentu(id=3, godziny=40, wspolczynnik=D("20.92"), kwota=D("1434.03"))
    assert zdalne_kodek.odkoduj(zdalne_kodek.zakoduj(nieobecnosc)) == nieobecnosc
    assert zdalne_kodek.odkoduj(zdalne_kodek.zakoduj(ekwiwalent)) == ekwiwalent


def test_kwoty_bez_czesci_ulamkowej_zapisuja_sie_z_dwoma_miejscami(tmp_path, conn, kontekst):
    # „6000” i „160” bez groszy: zapis ma dwa miejsca po przecinku, bo CHECK w migracjach 0152 i 0153 tego wymaga.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, od="2025-01-01")
    _stopa(cfg, conn, kontekst)
    lista_id = _lista_listopad(cfg, conn, kontekst)
    uslugi_place.zapisz_ewidencje_czasu_pracy_listy(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
        godziny_przepracowane_tekst="160", godziny_wymiaru_tekst="160",
    )
    uslugi_place.zapisz_ekwiwalent_urlopu_listy(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
        godziny_tekst="40", podstawa_miesieczna_tekst="6000",
    )
    assert conn.execute(
        "SELECT godziny_przepracowane, godziny_wymiaru FROM ewidencja_czasu_pracy_listy"
    ).fetchone() == ("160.00", "160.00")
    assert conn.execute("SELECT podstawa_miesieczna, kwota FROM ekwiwalent_urlopu_listy").fetchone() == (
        "6000.00", "1434.03",
    )


def test_limit_33_dni_liczy_sie_po_osobie_nie_po_umowie(tmp_path, conn, kontekst):
    # 30 dni wpisanych na umowie, która kończy się 30 czerwca 2026. Nowa umowa tej samej osoby od 1 lipca:
    # limit 33 dni dotyczy pracownika, więc w 2026 r. wykorzystane są 30 dni (nie 0) i zostają 3 dni.
    cfg = _cfg(tmp_path)
    stara_id = _umowa(cfg, conn, kontekst, od="2025-01-01", do="2026-06-30")
    nowa_id = _umowa(cfg, conn, kontekst, od="2026-07-01")
    _stopa(cfg, conn, kontekst)
    lista_id = _lista_listopad(cfg, conn, kontekst)
    lista_plac.wstaw_nieobecnosc(
        conn, lista_plac_id=lista_id, umowa_id=stara_id, kod_swiadczenia="331",
        okres_od=date(2026, 1, 1), okres_do=date(2026, 1, 30), liczba_dni=30,
        kwota=D("4800.00"), podstawa_wymiaru=D("6000.00"),
    )
    assert lista_plac.dni_chorobowe_w_roku(conn, nowa_id, 2026) == 30


def test_zasilek_zus_313_nachodzi_na_chorobowe_z_listy_odmawia(tmp_path, conn, kontekst):
    # Wynagrodzenie za czas choroby 2–4 listopada 2026 (3 dni po 160 zł przy podstawie 6000 zł = 480,00 zł) jest na liście.
    # Zasiłek ZUS 313 za te same dni przechodził przed poprawką; teraz odmowa bez wiersza.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, od="2025-01-01")
    _stopa(cfg, conn, kontekst)
    lista_id = _lista_listopad(cfg, conn, kontekst)
    lista_plac.wstaw_nieobecnosc(
        conn, lista_plac_id=lista_id, umowa_id=umowa_id, kod_swiadczenia="331",
        okres_od=date(2026, 11, 2), okres_do=date(2026, 11, 4), liczba_dni=3,
        kwota=D("480.00"), podstawa_wymiaru=D("6000.00"),
    )
    with pytest.raises(NieprawidloweDaneError, match="nachodzi na wynagrodzenie") as blad:
        uslugi_place.dodaj_nieobecnosc_zus_rsa(
            cfg, conn, kontekst=kontekst, **_zasilek(umowa_id, przyczyna_100="brak")
        )
    assert blad.value.kod == "place.okres"
    assert conn.execute("SELECT COUNT(*) FROM nieobecnosc_zus_rsa").fetchone()[0] == 0


def test_chorobowe_z_listy_nachodzi_na_zasilek_zus_odmawia(tmp_path, conn, kontekst):
    # Zasiłek ZUS 313 za 2–4 listopada 2026 jest zapisany; wynagrodzenie za te same dni na liście odmawia bez wiersza.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, od="2025-01-01")
    _stopa(cfg, conn, kontekst)
    uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg, conn, kontekst=kontekst, **_zasilek(umowa_id, przyczyna_100="brak")
    )
    lista_id = _lista_listopad(cfg, conn, kontekst)
    _ewidencja(cfg, conn, kontekst, lista_id, umowa_id)
    with pytest.raises(NieprawidloweDaneError, match="nachodzi na zasiłek ZUS") as blad:
        _chorobowe(cfg, conn, kontekst, lista_id, umowa_id, od="2026-11-02", do="2026-11-04")
    assert blad.value.kod == "place.okres"
    assert conn.execute("SELECT COUNT(*) FROM nieobecnosc_listy_plac").fetchone()[0] == 0


def _choroba_z_oswiadczeniem(cfg, conn, kontekst, lista_id: int, umowa_id: int, dni_u_innych: str | None):
    return uslugi_place.dodaj_nieobecnosc_listy_plac(
        cfg,
        conn,
        kontekst=kontekst,
        lista_id=lista_id,
        umowa_id=umowa_id,
        rodzaj="choroba",
        okres_od_tekst="2026-11-02",
        okres_do_tekst="2026-11-11",
        przyczyna="brak",
        czas_pracy_tekst=czas_pracy_tak("2026-11"),
        dni_u_innych_platnikow_tekst=dni_u_innych,
    )


def test_oswiadczenie_o_dniach_u_innych_platnikow_zmniejsza_limit(tmp_path, conn, kontekst):
    # Osoba wykorzystała 30 dni choroby u innego płatnika w 2026 r. Limit 33 zostaje 3 dni na liście: 10 dni
    # nieobecności daje 3 dni płatnika i 7 na zasiłek. Ręcznie: 6000,00 × 3 × 80 % / 30 = 480,00 zł.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, od="2025-01-01")
    _stopa(cfg, conn, kontekst)
    _historia_12(cfg, conn, kontekst, umowa_id)
    lista_id = _lista_listopad(cfg, conn, kontekst)
    _ewidencja(cfg, conn, kontekst, lista_id, umowa_id)

    wynik = _choroba_z_oswiadczeniem(cfg, conn, kontekst, lista_id, umowa_id, "30")

    assert (wynik.dni_platnika, wynik.dni_zasilku) == (3, 7)
    assert wynik.kwota == D("480.00")
    assert conn.execute("SELECT dni_u_innych_platnikow FROM oswiadczenie_chorobowe_roku").fetchone() == (30,)


def test_brak_wartosci_oswiadczenia_wymienia_okres_przed_wdrozeniem(tmp_path, conn, kontekst):
    # Pytanie obejmuje dni u innych płatników oraz u tego płatnika przed rozpoczęciem pracy w programie, bo
    # limit 33 dni w roku liczy też te dni. Brak wartości (None) to odmowa, która mówi o tym okresie.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, od="2025-01-01")
    _stopa(cfg, conn, kontekst)
    _historia_12(cfg, conn, kontekst, umowa_id)
    lista_id = _lista_listopad(cfg, conn, kontekst)
    _ewidencja(cfg, conn, kontekst, lista_id, umowa_id)

    with pytest.raises(NieprawidloweDaneError, match="przed rozpoczęciem pracy w programie") as blad:
        _choroba_z_oswiadczeniem(cfg, conn, kontekst, lista_id, umowa_id, None)
    assert blad.value.kod == "place.oswiadczenie"
    assert conn.execute("SELECT COUNT(*) FROM nieobecnosc_listy_plac").fetchone()[0] == 0


def test_brak_oswiadczenia_o_dniach_u_innych_platnikow_odmawia(tmp_path, conn, kontekst):
    # Bez deklaracji program nie zakłada zera: odmowa z kodem, bez wiersza nieobecności i bez zapisu oświadczenia.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, od="2025-01-01")
    _stopa(cfg, conn, kontekst)
    _historia_12(cfg, conn, kontekst, umowa_id)
    lista_id = _lista_listopad(cfg, conn, kontekst)
    _ewidencja(cfg, conn, kontekst, lista_id, umowa_id)

    with pytest.raises(NieprawidloweDaneError) as blad:
        _choroba_z_oswiadczeniem(cfg, conn, kontekst, lista_id, umowa_id, "  ")
    assert blad.value.kod == "place.oswiadczenie"
    assert conn.execute("SELECT COUNT(*) FROM nieobecnosc_listy_plac").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM oswiadczenie_chorobowe_roku").fetchone()[0] == 0
