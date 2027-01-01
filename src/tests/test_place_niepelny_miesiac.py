"""Pozycja za część miesiąca: pracownik zatrudniony od 15. dnia (dni przepracowane w pozycji).

Minimalne wynagrodzenie za pełny miesiąc 2026 to 4806 zł. Listopad 2026 ma 160 godzin wymiaru (20 dni
roboczych, 11. listopada to święto). Od 15. listopada zostaje 88 godzin (16.–30. listopada, 11 dni roboczych),
więc minimum wychodzi 4806 × 88 / 160 = 2643,30 zł (§ 12 ust. 2 rozporządzenia z 29.05.1996, godziny, nie dni
kalendarzowe). Podstawę składek i zaliczki nadal stanowi wynagrodzenie faktyczne, a próg podstawy FP to
minimum proporcjonalne.
Stawki FP i FS 2026 z rejestru reguł; test liczy oczekiwaną kwotę FP z tych stawek ręcznie.

Dane fikcyjne: PESEL ma poprawną cyfrę kontrolną, nazwisko wymyślone.
"""

from __future__ import annotations

from datetime import date
from decimal import ROUND_HALF_UP, Decimal

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.podatki import rejestr_regul
from eliczydlo.uslugi import place as uslugi_place
from tests.stare_fikstury import NIP_TESTOWY, czas_pracy_tak, oznacz_podmiot

PESEL_PRACOWNIKA = "85122000017"  # 1985-12-20, mężczyzna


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


def _umowa(
    cfg, conn, kontekst, *, rodzaj="umowa_o_prace", od="2026-11-15", do=None, wymiar_etatu="1/1",
    naleznosc_umowy_tekst=None,
) -> int:
    kod = "011000" if rodzaj == "umowa_o_prace" else "041100"
    kup = "podstawowe" if rodzaj == "umowa_o_prace" else "procent20"
    argumenty = {
        "imie": "Anna",
        "nazwisko": "Testowa",
        "pesel": PESEL_PRACOWNIKA,
        "rodzaj": rodzaj,
        "obowiazuje_od_tekst": od,
        "obowiazuje_do_tekst": do,
        "wynagradzany": True,
        "kod_tytulu": kod,
        "kup": kup,
        "zarzad_inny_platnik": None,
        "pit2": False,
        "ppk": "nie_uczestniczy",
        "dobrowolne_chorobowe": False,
        "wymiar_etatu": wymiar_etatu if rodzaj == "umowa_o_prace" else None,
        "naleznosc_umowy_tekst": naleznosc_umowy_tekst,
    }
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


def _lista(cfg, conn, kontekst, *, nieobecnosci: str = "brak") -> int:
    return uslugi_place.utworz_liste_plac(
        cfg,
        conn,
        kontekst=kontekst,
        miesiac_tekst="2026-11",
        data_wyplaty_tekst="2026-12-10",
        numer_tekst="11/2026",
        nieobecnosci=nieobecnosci,
    )


def _pozycja(cfg, conn, kontekst, lista_id, umowa_id, brutto, **kw) -> int:
    return uslugi_place.dodaj_pozycje_listy_plac(
        cfg,
        conn,
        kontekst=kontekst,
        lista_id=lista_id,
        umowa_id=umowa_id,
        brutto_tekst=brutto,
        **kw,
    ).id


def _fp_fs_i_podstawa(conn, pozycja_id: int) -> tuple[Decimal, Decimal]:
    fp_fs, podstawa = conn.execute(
        "SELECT fp_fs, podstawa_spoeczna FROM pozycja_listy_plac WHERE id = ?", (pozycja_id,)
    ).fetchone()
    return Decimal(fp_fs), Decimal(podstawa)


def test_zatrudnienie_od_15_dnia_daje_fp_od_proporcjonalnego_minimum(tmp_path, conn, kontekst):
    # 2650 zł ≥ 2643,30 zł (4806 × 88/160): podstawa przekracza minimum za 16 dni, więc FP i FS
    # się liczą. Przy pełnym minimum (4806 zł) FP wyszłoby zero.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, od="2026-11-15")
    _stopa(cfg, conn, kontekst)
    lista_id = _lista(cfg, conn, kontekst)
    pozycja_id = _pozycja(cfg, conn, kontekst, lista_id, umowa_id, "2650,00", dni_przepracowane_tekst="16")
    fp_fs, podstawa = _fp_fs_i_podstawa(conn, pozycja_id)
    assert podstawa == Decimal("2650")
    stawka = (
        rejestr_regul.wartosc(rejestr_regul.FP_STAWKA, date(2026, 11, 1))
        + rejestr_regul.wartosc(rejestr_regul.FS_STAWKA, date(2026, 11, 1))
    )
    assert fp_fs == (Decimal("2650") * stawka).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def test_zatrudnienie_od_15_dnia_ponizej_minimum_proporcjonalnego_odmawia(tmp_path, conn, kontekst):
    # 2500 zł < 2643,30 zł: wynagrodzenie za 16 dni jest poniżej minimum proporcjonalnego.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, od="2026-11-15")
    _stopa(cfg, conn, kontekst)
    lista_id = _lista(cfg, conn, kontekst)
    with pytest.raises(NieprawidloweDaneError, match="proporcjonalnego") as blad:
        _pozycja(cfg, conn, kontekst, lista_id, umowa_id, "2500,00", dni_przepracowane_tekst="16")
    assert blad.value.kod == "place.minimalne"
    assert conn.execute("SELECT COUNT(*) FROM pozycja_listy_plac").fetchone()[0] == 0


def test_dni_wieksze_niz_okres_umowy_odmawiaja(tmp_path, conn, kontekst):
    # Umowa od 15 listopada obowiązuje 16 dni, więc 17 dni przepracowanych to błąd danych.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, od="2026-11-15")
    _stopa(cfg, conn, kontekst)
    lista_id = _lista(cfg, conn, kontekst)
    with pytest.raises(NieprawidloweDaneError, match="obowiązuje w tym miesiącu 16 dni") as blad:
        _pozycja(cfg, conn, kontekst, lista_id, umowa_id, "2600,00", dni_przepracowane_tekst="17")
    assert blad.value.kod == "place.dni"


def test_bez_dni_umowa_od_polowy_miesiaca_nadal_odmawia(tmp_path, conn, kontekst):
    # Bez dni przepracowanych pozycja wymaga pełnego miesiąca obowiązywania, jak dotąd.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, od="2026-11-15")
    _stopa(cfg, conn, kontekst)
    lista_id = _lista(cfg, conn, kontekst)
    with pytest.raises(NieprawidloweDaneError, match="nie obejmuje całego miesiąca") as blad:
        _pozycja(cfg, conn, kontekst, lista_id, umowa_id, "2600,00")
    assert blad.value.kod == "place.okres"


def test_dni_dla_zlecenia_odmawiaja(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(
        cfg, conn, kontekst, rodzaj="umowa_zlecenia", od="2026-01-01", naleznosc_umowy_tekst="2600,00",
    )
    _stopa(cfg, conn, kontekst)
    lista_id = _lista(cfg, conn, kontekst)
    with pytest.raises(NieprawidloweDaneError, match="wyłącznie umowy o pracę") as blad:
        _pozycja(
            cfg, conn, kontekst, lista_id, umowa_id, "2600,00",
            dni_przepracowane_tekst="16", godziny_tekst="80",
        )
    assert blad.value.kod == "place.dni"


@pytest.mark.parametrize("tekst", ["0", "32", "dwa"])
def test_dni_spoza_zakresu_odmawiaja(tmp_path, conn, kontekst, tekst):
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, od="2026-11-01")
    _stopa(cfg, conn, kontekst)
    lista_id = _lista(cfg, conn, kontekst)
    with pytest.raises(NieprawidloweDaneError, match="od 1 do 31") as blad:
        _pozycja(cfg, conn, kontekst, lista_id, umowa_id, "6000,00", dni_przepracowane_tekst=tekst)
    assert blad.value.kod == "place.dni"


def test_zatwierdzenie_listy_z_pozycja_od_polowy_miesiaca(tmp_path, conn, kontekst):
    # Zatwierdzenie nie może odrzucić pozycji, którą dodanie już uznało za poprawną.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, od="2026-11-15")
    _stopa(cfg, conn, kontekst)
    lista_id = _lista(cfg, conn, kontekst)
    _pozycja(cfg, conn, kontekst, lista_id, umowa_id, "2650,00", dni_przepracowane_tekst="16")
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)
    status = conn.execute("SELECT status FROM lista_plac WHERE id = ?", (lista_id,)).fetchone()[0]
    assert status == "zatwierdzona"


def _fep_pozycji(conn, pozycja_id: int) -> str:
    return conn.execute("SELECT fep FROM pozycja_listy_plac WHERE id = ?", (pozycja_id,)).fetchone()[0]


def test_fep_od_polowy_miesiaca_razem_z_zatrudnieniem_wchodzi_w_calosci(tmp_path, conn, kontekst):
    # Umowa i znacznik FEP od 15 listopada: podstawa to dni umowy, a FEP obejmuje je wszystkie.
    # 2650 zł × 1,5 % = 39,75 zł; program nie dzieli podstawy, więc nie odmawia.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, od="2026-11-15")
    _stopa(cfg, conn, kontekst)
    uslugi_place.ustaw_znacznik_fep(
        cfg, conn, kontekst=kontekst, umowa_id=umowa_id, od_dnia_tekst="2026-11-15", podstawa="praca pod ziemiaą"
    )
    lista_id = _lista(cfg, conn, kontekst)
    pozycja_id = _pozycja(cfg, conn, kontekst, lista_id, umowa_id, "2650,00", dni_przepracowane_tekst="16")
    assert _fep_pozycji(conn, pozycja_id) == "39.75"


def test_fep_do_polowy_miesiaca_razem_z_rozwiazaniem_wchodzi_w_calosci(tmp_path, conn, kontekst):
    # Umowa od 1 do 15 listopada, FEP od 1 października do 15 listopada: obejmuje wszystkie 15 dni umowy.
    # 2600 zł × 1,5 % = 39,00 zł.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, od="2026-11-01", do="2026-11-15")
    _stopa(cfg, conn, kontekst)
    uslugi_place.ustaw_znacznik_fep(
        cfg, conn, kontekst=kontekst, umowa_id=umowa_id, od_dnia_tekst="2026-10-01", podstawa="pod ziemią"
    )
    uslugi_place.zakoncz_znacznik_fep(
        cfg, conn, kontekst=kontekst, umowa_id=umowa_id, do_dnia_tekst="2026-11-15"
    )
    lista_id = _lista(cfg, conn, kontekst)
    pozycja_id = _pozycja(cfg, conn, kontekst, lista_id, umowa_id, "2600,00", dni_przepracowane_tekst="15")
    assert _fep_pozycji(conn, pozycja_id) == "39.00"


def test_fep_obejmujacy_tylko_czesc_dni_umowy_nadal_odmawia(tmp_path, conn, kontekst):
    # Umowa od 15 listopada, FEP od 20 listopada: część dni umowy bez FEP, a podstawy nie da się podzielić.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, od="2026-11-15")
    _stopa(cfg, conn, kontekst)
    uslugi_place.ustaw_znacznik_fep(
        cfg, conn, kontekst=kontekst, umowa_id=umowa_id, od_dnia_tekst="2026-11-20", podstawa="pod ziemią"
    )
    lista_id = _lista(cfg, conn, kontekst)
    with pytest.raises(NieprawidloweDaneError, match="tylko część dni umowy") as blad:
        _pozycja(cfg, conn, kontekst, lista_id, umowa_id, "2650,00", dni_przepracowane_tekst="16")
    assert blad.value.kod == "place.fep_czesc_miesiaca"


def test_minimum_za_czesc_miesiaca_liczy_sie_godzinami_nie_dniami(tmp_path, conn, kontekst):
    # Umowa od 15 listopada 2026: 88 z 160 godzin wymiaru listopada, 4806 × 88 / 160 = 2643,30 zł.
    # Dniami wyszłoby 4806 × 16 / 30 = 2563,20 zł i 2600 zł przeszłoby, więc ten test jest czerwony bez poprawki.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, od="2026-11-15")
    _stopa(cfg, conn, kontekst)
    lista_id = _lista(cfg, conn, kontekst)
    with pytest.raises(NieprawidloweDaneError, match="proporcjonalnego 2643,30") as blad:
        _pozycja(cfg, conn, kontekst, lista_id, umowa_id, "2600,00", dni_przepracowane_tekst="16")
    assert blad.value.kod == "place.minimalne"
    assert conn.execute("SELECT COUNT(*) FROM pozycja_listy_plac").fetchone()[0] == 0
    _pozycja(cfg, conn, kontekst, lista_id, umowa_id, "2643,30", dni_przepracowane_tekst="16")
    assert conn.execute("SELECT COUNT(*) FROM pozycja_listy_plac").fetchone()[0] == 1


def test_polowa_etatu_minimum_za_okres_mnozy_sie_przez_wymiar(tmp_path, conn, kontekst):
    # Umowa 1/2 od 16 listopada: 15 dni, 88 godzin wymiaru z 160. Minimum za okres: 4806 × 88 / 160 = 2643,30 zł;
    # × 1/2 = 1321,65 zł. Próg odmowy to dokładnie to minimum, więc 1321,65 zł przechodzi.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, od="2026-11-16", wymiar_etatu="1/2")
    _stopa(cfg, conn, kontekst)
    lista_id = _lista(cfg, conn, kontekst)
    _pozycja(cfg, conn, kontekst, lista_id, umowa_id, "1321,65", dni_przepracowane_tekst="15")
    assert conn.execute("SELECT COUNT(*) FROM pozycja_listy_plac").fetchone()[0] == 1


def test_minimum_za_czesc_miesiaca_pomniejsza_sie_o_dni_choroby_z_listy(tmp_path, conn, kontekst):
    # Umowa od 15 listopada 2026: minimum za okres 4806 × 88 / 160 = 2643,30 zł. Pięć dni choroby z listy (16-20 listopada)
    # zmniejsza je o 4806 × 5 / 30 = 801,00 zł (§ 11 ust. 1 rozporządzenia z 29.05.1996), czyli próg to 1842,30 zł.
    # Brutto pozycji obejmuje chorobowe, a z progiem porównuje się samą płacę za pracę: grosz poniżej progu odmawia,
    # choć brutto z chorobowym jest od niego wyższe.
    cfg = _cfg(tmp_path)
    # Pierwsza niezdolność w tej umowie nie ma pełnego miesiąca ubezpieczenia, więc program nie liczy podstawy z
    # historii, a podstawa od płatnika wchodzi tylko jako kontynuacja (art. 43). Poprzednia umowa bez przerwy (do 13.11,
    # piątek) ma niezdolność z ZUS 20-23.10 bez zapisanej podstawy: przerwa 23 dni, więc kontynuacja z podstawą
    # 4806,00 od płatnika przechodzi.
    umowa_poprzednia = _umowa(cfg, conn, kontekst, od="2026-01-01", do="2026-11-13")
    conn.execute(
        "INSERT INTO nieobecnosc_zus_rsa (umowa_placowa_id, miesiac_naleznosci, kod_swiadczenia, okres_od, okres_do) "
        "VALUES (?, '2026-10', '313', '2026-10-20', '2026-10-23')",
        (umowa_poprzednia,),
    )
    umowa_id = _umowa(cfg, conn, kontekst, od="2026-11-15")
    _stopa(cfg, conn, kontekst)
    # Nieobecności wchodzą tylko na listę z „wystepuja”; domyślne „brak” odmawia.
    lista_id = _lista(cfg, conn, kontekst, nieobecnosci="wystepuja")
    # Ewidencja czasu pracy przed chorobą (art. 149 § 1 KP). Ręcznie: od 15.11 do końca miesiąca 88 godzin (16–30.11,
    # 11 dni roboczych po 8), choroba 16–20.11 to pięć dni roboczych, czyli 40 godzin: przepracowane 48,00, wymiar 160,00.
    uslugi_place.zapisz_ewidencje_czasu_pracy_listy(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
        godziny_przepracowane_tekst="48,00", godziny_wymiaru_tekst="160,00",
    )
    uslugi_place.dodaj_nieobecnosc_listy_plac(
        cfg,
        conn,
        kontekst=kontekst,
        lista_id=lista_id,
        umowa_id=umowa_id,
        rodzaj="choroba",
        okres_od_tekst="2026-11-16",
        okres_do_tekst="2026-11-20",
        przyczyna="brak",
        czas_pracy_tekst=czas_pracy_tak("2026-11"),
        dni_u_innych_platnikow_tekst="0",
        podstawa_przejeta_tekst="4806,00",
    )
    podstawa = conn.execute(
        "SELECT podstawa_wymiaru FROM nieobecnosc_listy_plac WHERE umowa_placowa_id = ?", (umowa_id,)
    ).fetchone()
    assert tuple(podstawa) == ("4806.00",)
    chorobowe = uslugi_place._wynagrodzenie_chorobowe(conn, lista_id, umowa_id)
    assert chorobowe > 0
    ponizej = str(Decimal("1842.29") + chorobowe).replace(".", ",")
    rowno = str(Decimal("1842.30") + chorobowe).replace(".", ",")
    with pytest.raises(NieprawidloweDaneError, match="proporcjonalnego 1842,30") as blad:
        _pozycja(cfg, conn, kontekst, lista_id, umowa_id, ponizej, dni_przepracowane_tekst="16")
    assert blad.value.kod == "place.minimalne"
    _pozycja(cfg, conn, kontekst, lista_id, umowa_id, rowno, dni_przepracowane_tekst="16")
    assert conn.execute("SELECT COUNT(*) FROM pozycja_listy_plac").fetchone()[0] == 1


def test_polowa_etatu_ponizej_1321_65_odmawia(tmp_path, conn, kontekst):
    # 1321,64 zł < 1321,65 zł (2643,30 × 1/2): odmowa z kodem minimalnego wynagrodzenia.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, od="2026-11-16", wymiar_etatu="1/2")
    _stopa(cfg, conn, kontekst)
    lista_id = _lista(cfg, conn, kontekst)
    with pytest.raises(NieprawidloweDaneError, match="proporcjonalnego 1321,65") as blad:
        _pozycja(cfg, conn, kontekst, lista_id, umowa_id, "1321,64", dni_przepracowane_tekst="15")
    assert blad.value.kod == "place.minimalne"
    assert conn.execute("SELECT COUNT(*) FROM pozycja_listy_plac").fetchone()[0] == 0
