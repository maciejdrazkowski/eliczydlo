"""Pozycja za część miesiąca: pracownik zatrudniony od 15. dnia (dni przepracowane w pozycji).

Minimalne wynagrodzenie za pełny miesiąc 2026 to 4806 zł. Za 16 dni z 30 (15.–30. listopada)
wychodzi 4806 × 16 / 30 = 2563,20 zł (proporcja dni, zaokrąglona do grosza). Podstawę składek
i zaliczki nadal stanowi wynagrodzenie faktyczne, a próg podstawy FP to minimum proporcjonalne.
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
from tests.conftest import NIP_TESTOWY, oznacz_podmiot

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


def _umowa(cfg, conn, kontekst, *, rodzaj="umowa_o_prace", od="2026-11-15", do=None) -> int:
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
        "wymiar_etatu": "1/1" if rodzaj == "umowa_o_prace" else None,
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


def _lista(cfg, conn, kontekst) -> int:
    return uslugi_place.utworz_liste_plac(
        cfg,
        conn,
        kontekst=kontekst,
        miesiac_tekst="2026-11",
        data_wyplaty_tekst="2026-12-10",
        numer_tekst="11/2026",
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
    )


def _fp_fs_i_podstawa(conn, pozycja_id: int) -> tuple[Decimal, Decimal]:
    fp_fs, podstawa = conn.execute(
        "SELECT fp_fs, podstawa_spoeczna FROM pozycja_listy_plac WHERE id = ?", (pozycja_id,)
    ).fetchone()
    return Decimal(fp_fs), Decimal(podstawa)


def test_zatrudnienie_od_15_dnia_daje_fp_od_proporcjonalnego_minimum(tmp_path, conn, kontekst):
    # 2600 zł ≥ 2563,20 zł (4806 × 16/30): podstawa przekracza minimum za 16 dni, więc FP i FS
    # się liczą. Przy pełnym minimum (4806 zł) FP wyszłoby zero.
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, od="2026-11-15")
    _stopa(cfg, conn, kontekst)
    lista_id = _lista(cfg, conn, kontekst)
    pozycja_id = _pozycja(cfg, conn, kontekst, lista_id, umowa_id, "2600,00", dni_przepracowane_tekst="16")
    fp_fs, podstawa = _fp_fs_i_podstawa(conn, pozycja_id)
    assert podstawa == Decimal("2600")
    stawka = (
        rejestr_regul.wartosc(rejestr_regul.FP_STAWKA, date(2026, 11, 1))
        + rejestr_regul.wartosc(rejestr_regul.FS_STAWKA, date(2026, 11, 1))
    )
    assert fp_fs == (Decimal("2600") * stawka).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def test_zatrudnienie_od_15_dnia_ponizej_minimum_proporcjonalnego_odmawia(tmp_path, conn, kontekst):
    # 2500 zł < 2563,20 zł: wynagrodzenie za 16 dni jest poniżej minimum proporcjonalnego.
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
    umowa_id = _umowa(cfg, conn, kontekst, rodzaj="umowa_zlecenia", od="2026-01-01")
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
    _pozycja(cfg, conn, kontekst, lista_id, umowa_id, "2600,00", dni_przepracowane_tekst="16")
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)
    status = conn.execute("SELECT status FROM lista_plac WHERE id = ?", (lista_id,)).fetchone()[0]
    assert status == "zatwierdzona"
