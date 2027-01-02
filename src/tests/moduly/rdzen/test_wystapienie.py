"""Wystąpienie wspólnika: przykłady 001 do 011 z opisu kroku, odmowy reguły i usługi oraz przypadki W-01 do W-12.

Wartości są przepisane z opisu kroku, nie policzone tą samą funkcją, którą testujemy.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.rdzen import usluga_wystapienie as usluga
from eliczydlo.moduly.rdzen.dane_osoby import Adres, Rola, UdzialWspolnika, UstawWspolnikow, ZapiszOsobe
from eliczydlo.moduly.rdzen.dane_wystapienie import CofnijWystapienie, DaneWystapienia, KwotyWystapienia, Wystap
from eliczydlo.moduly.rdzen.reguly_wystapienie import WYSTAPIENIE_WSPOLNIKA
from eliczydlo.moduly.rdzen.usluga_osoby import ustaw_wspolnikow, zapisz_osobe
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, Opodatkowanie, OkresCech, StatusVat, Wspolnik
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy
from tests.silnik.przepisy_testowe import PrzepisyTestowe

SPOLKA_SKALA = Cechy(Forma.SPOLKA_CYWILNA, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)
SPOLKA_LINIOWY = Cechy(Forma.SPOLKA_CYWILNA, Ksiega.KPIR, Opodatkowanie.LINIOWY, StatusVat.CZYNNY)
SPOLKA_RYCZALT = Cechy(Forma.SPOLKA_CYWILNA, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT, StatusVat.CZYNNY)
SPOLKA_FIRMA = Cechy(Forma.SPOLKA_CYWILNA, Ksiega.KPIR, Opodatkowanie.U_WSPOLNIKOW, StatusVat.CZYNNY)
JDG_KPIR = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)

ZEGAR_1_03_2027 = Zegar(datetime(2027, 3, 1, 12, 0, tzinfo=UTC))
BRAK_ADRESU = Adres(None, None, None, None, None, None, None, None)
UWAGA_JEDEN = (
    "Został jeden wspólnik. Zapisz koniec działalności spółki. Zrób to w operacji rdzen.dzialalnosc_zakoncz."
)

# Wartości z przykładu 001: 100 000 środków, nadwyżka 60 000, wypłaty 20 000, niekosztowe 5 000, udział 50 000.
_Z001 = {
    "srodki": Decimal("100000"),
    "nadwyzka": Decimal("60000"),
    "wyplaty": Decimal("20000"),
    "wydatki_niekosztowe": Decimal("5000"),
    "wydatki_na_udzial": Decimal("50000"),
}


def _dane(**zmiany: Decimal) -> DaneWystapienia:
    return DaneWystapienia(**{**_Z001, **zmiany})


def _policz(dane: DaneWystapienia, cechy: Cechy, dzien: date) -> tuple[Decimal, Decimal]:
    obliczenie = policz(WYSTAPIENIE_WSPOLNIKA, dane, cechy=cechy, na_dzien=dzien, przepisy=PrzepisyTestowe())
    return obliczenie.kwota("przychod").wartosc, obliczenie.kwota("dochod").wartosc


# Przykłady z opisu: kolumny to środki, nadwyżka, wypłaty, wydatki niekosztowe, udział, przychód i dochód.
@pytest.mark.parametrize(
    ("dane", "cechy", "dzien", "przychod", "dochod"),
    [
        pytest.param(_dane(), SPOLKA_SKALA, date(2026, 7, 10), Decimal("65000"), Decimal("15000"), id="001"),
        pytest.param(
            _dane(nadwyzka=Decimal("20000")), SPOLKA_SKALA, date(2026, 7, 10), Decimal("100000"), Decimal("50000"),
            id="002",
        ),
        pytest.param(
            _dane(nadwyzka=Decimal("25000")), SPOLKA_SKALA, date(2026, 7, 10), Decimal("100000"), Decimal("50000"),
            id="003",
        ),
        pytest.param(
            _dane(srodki=Decimal("30000"), wydatki_na_udzial=Decimal("10000")),
            SPOLKA_SKALA, date(2026, 7, 10), Decimal("0"), Decimal("-10000"), id="004",
        ),
        pytest.param(
            _dane(
                srodki=Decimal("100000"),
                nadwyzka=Decimal("-10000"),
                wyplaty=Decimal("0"),
                wydatki_niekosztowe=Decimal("0"),
                wydatki_na_udzial=Decimal("100000"),
            ),
            SPOLKA_SKALA, date(2026, 7, 10), Decimal("100000"), Decimal("0"), id="005",
        ),
        pytest.param(_dane(), SPOLKA_LINIOWY, date(2025, 1, 31), Decimal("65000"), Decimal("15000"), id="008"),
        pytest.param(_dane(), SPOLKA_SKALA, date(2026, 12, 31), Decimal("65000"), Decimal("15000"), id="009"),
        pytest.param(_dane(), SPOLKA_SKALA, date(2027, 1, 1), Decimal("65000"), Decimal("15000"), id="010"),
        pytest.param(_dane(), SPOLKA_SKALA, date(2027, 2, 15), Decimal("65000"), Decimal("15000"), id="011"),
    ],
)
def test_przyklady_reguly(dane: DaneWystapienia, cechy: Cechy, dzien: date, przychod: Decimal, dochod: Decimal) -> None:
    assert _policz(dane, cechy, dzien) == (przychod, dochod)


def test_przyklad_006_ryczalt_nie_jest_liczony() -> None:
    with pytest.raises(Odmowa) as blad:
        _policz(_dane(), SPOLKA_RYCZALT, date(2026, 7, 10))
    assert blad.value.kod == "rdzen.wystapienie_ryczalt"


# --- Usługa: baza z osobami i składem spółki cywilnej ---


@pytest.fixture
def baza(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza_testowa(tmp_path / "wystapienie.sqlite")
    yield polaczenie
    polaczenie.close()


def _kontekst(conn: sqlite3.Connection) -> Kontekst:
    firma = Firma(
        id="spolka-testowa",
        nazwa="Spółka testowa",
        okresy=(OkresCech(okno=Okno(od=date(2000, 1, 1), do=None), cechy=SPOLKA_FIRMA),),
    )
    return replace(kontekst_testowy(conn), firma=firma, zegar=ZEGAR_1_03_2027)


def _odswiez(k: Kontekst) -> Kontekst:
    """Firma wczytuje wspólników z bazy, tak jak przy każdym poleceniu programu."""
    wiersze = k.conn.execute(
        'SELECT id, nazwa, udzial_licznik, udzial_mianownik, forma, od, "do" FROM wspolnik ORDER BY id'
    ).fetchall()
    wspolnicy = tuple(
        Wspolnik(
            id=str(wid),
            nazwa=nazwa,
            udzial_licznik=licznik,
            udzial_mianownik=mianownik,
            opodatkowanie=Opodatkowanie[forma],
            okno=Okno(date.fromisoformat(od), None if do is None else date.fromisoformat(do)),
        )
        for wid, nazwa, licznik, mianownik, forma, od, do in wiersze
    )
    return replace(k, firma=replace(k.firma, wspolnicy=wspolnicy))


def _osoba(k: Kontekst, imie: str, pesel: str) -> int:
    return zapisz_osobe(
        k,
        ZapiszOsobe(
            id=None,
            imie=imie,
            nazwisko="Testowa",
            pesel=pesel,
            data_urodzenia=None,
            kobieta=None,
            nip=None,
            rola=Rola.WSPOLNIK,
            adres=BRAK_ADRESU,
            kod_urzedu_skarbowego=None,
        ),
    )


def _udzial(osoba_id: int, licznik: int, mianownik: int) -> UdzialWspolnika:
    return UdzialWspolnika(osoba_id=osoba_id, licznik=licznik, mianownik=mianownik, forma=Opodatkowanie.SKALA)


def _trzech(k: Kontekst) -> tuple[Kontekst, int, int, int]:
    """Trzech wspólników po 1/3 od 1.01.2024."""
    a = _osoba(k, "Anna", "85030700009")
    b = _osoba(k, "Beata", "44051401458")
    c = _osoba(k, "Cezary", "00210100004")
    ustaw_wspolnikow(
        k,
        UstawWspolnikow(od=date(2024, 1, 1), wspolnicy=(_udzial(a, 1, 3), _udzial(b, 1, 3), _udzial(c, 1, 3))),
    )
    return _odswiez(k), a, b, c


def _okna(k: Kontekst, osoba_id: int) -> list[sqlite3.Row]:
    kursor = k.conn.cursor()
    kursor.row_factory = sqlite3.Row
    return list(kursor.execute("SELECT * FROM wspolnik WHERE osoba_id = ? ORDER BY od, id", (osoba_id,)).fetchall())


def _okno_na(k: Kontekst, osoba_id: int, dzien: date) -> sqlite3.Row:
    for wiersz in _okna(k, osoba_id):
        if wiersz["od"] <= dzien.isoformat() and (wiersz["do"] is None or wiersz["do"] >= dzien.isoformat()):
            return wiersz
    raise AssertionError(f"Osoba {osoba_id} nie ma okna na {dzien}")


def _wystap(
    wspolnik_id: str,
    pozostali: tuple[UdzialWspolnika, ...] = (),
    *,
    ostatni: date = date(2026, 12, 31),
    dzien: date = date(2027, 2, 15),
    jedna: bool = True,
    wyplaty: Decimal = Decimal("20000"),
) -> Wystap:
    return Wystap(
        wspolnik_id=wspolnik_id,
        ostatni_dzien=ostatni,
        dzien_otrzymania=dzien,
        jedna_wyplata=jedna,
        srodki=Decimal("100000"),
        nadwyzka=Decimal("60000"),
        wyplaty=wyplaty,
        wydatki_niekosztowe=Decimal("5000"),
        wydatki_na_udzial=Decimal("50000"),
        pozostali=pozostali,
    )


def test_w01_odchodzacy_ma_koniec_a_pozostali_nowe_udzialy(baza: sqlite3.Connection) -> None:
    k, a, b, c = _trzech(_kontekst(baza))
    okno_a = str(_okno_na(k, a, date(2026, 12, 31))["id"])
    wynik = usluga.wystap(k, _wystap(okno_a, (_udzial(b, 1, 2), _udzial(c, 1, 2))))
    assert wynik.przychod == Decimal("65000")
    assert _okno_na(k, a, date(2026, 12, 31))["do"] == "2026-12-31"
    k = _odswiez(k)
    for osoba in (b, c):
        nowe = _okno_na(k, osoba, date(2027, 1, 1))
        assert (nowe["udzial_licznik"], nowe["udzial_mianownik"]) == (1, 2)
        assert nowe["od"] == "2027-01-01"


def test_w02_odczyt_kwot_po_wystapieniu(baza: sqlite3.Connection) -> None:
    k, a, b, c = _trzech(_kontekst(baza))
    okno_a = str(_okno_na(k, a, date(2026, 12, 31))["id"])
    usluga.wystap(k, _wystap(okno_a, (_udzial(b, 1, 2), _udzial(c, 1, 2))))
    k = _odswiez(k)
    assert usluga.wystapienie(k, okno_a, 2026) is None
    assert usluga.wystapienie(k, okno_a, 2027) == KwotyWystapienia(
        dzien=date(2027, 2, 15), przychod=Decimal("65000"), dochod=Decimal("15000")
    )


def test_w03_cofniecie_przywraca_sklad_od_nowego_roku(baza: sqlite3.Connection) -> None:
    k, a, b, c = _trzech(_kontekst(baza))
    okno_a = str(_okno_na(k, a, date(2026, 12, 31))["id"])
    usluga.wystap(k, _wystap(okno_a, (_udzial(b, 1, 2), _udzial(c, 1, 2))))
    k = _odswiez(k)
    usluga.cofnij_wystapienie(k, CofnijWystapienie(wspolnik_id=okno_a, powod="Pomyłka w dacie"))
    assert usluga.wystapienie(k, okno_a, 2026) is None
    assert usluga.wystapienie(k, okno_a, 2027) is None
    for osoba in (a, b, c):
        okno = _okno_na(k, osoba, date(2027, 1, 1))
        assert (okno["udzial_licznik"], okno["udzial_mianownik"]) == (1, 3)


def test_w04_osoba_nie_jest_wspolnikiem_w_ostatnim_dniu(baza: sqlite3.Connection) -> None:
    k, a, _, _ = _trzech(_kontekst(baza))
    okno_a = str(_okno_na(k, a, date(2026, 12, 31))["id"])
    with pytest.raises(Odmowa) as blad:
        usluga.wystap(k, _wystap(okno_a, ostatni=date(2023, 6, 30)))
    assert blad.value.kod == "rdzen.wspolnika_nie_ma"


def test_w05_jdg_nie_jest_spolka_cywilna(baza: sqlite3.Connection) -> None:
    k, a, _, _ = _trzech(_kontekst(baza))
    okno_a = str(_okno_na(k, a, date(2026, 12, 31))["id"])
    jdg = replace(k, firma=replace(k.firma, okresy=(OkresCech(okno=Okno(date(2000, 1, 1), None), cechy=JDG_KPIR),)))
    with pytest.raises(Odmowa) as blad:
        usluga.wystap(jdg, _wystap(okno_a))
    assert blad.value.kod == "rdzen.tylko_spolka_cywilna"


def test_w06_raty_bez_jednej_wyplaty_i_druga_w_roku(baza: sqlite3.Connection) -> None:
    k, a, b, c = _trzech(_kontekst(baza))
    okno_a = str(_okno_na(k, a, date(2026, 12, 31))["id"])
    with pytest.raises(Odmowa) as bez_jednej:
        usluga.wystap(k, _wystap(okno_a, jedna=False))
    assert bez_jednej.value.kod == "rdzen.wystapienie_raty"
    usluga.wystap(k, _wystap(okno_a, (_udzial(b, 1, 2), _udzial(c, 1, 2))))
    k = _odswiez(k)
    with pytest.raises(Odmowa) as druga:
        usluga.wystap(k, _wystap(okno_a, dzien=date(2027, 2, 20)))
    assert druga.value.kod == "rdzen.wystapienie_raty"


def test_w07_wyplata_z_przyszlosci(baza: sqlite3.Connection) -> None:
    k, a, _, _ = _trzech(_kontekst(baza))
    okno_a = str(_okno_na(k, a, date(2026, 12, 31))["id"])
    with pytest.raises(Odmowa) as blad:
        usluga.wystap(k, _wystap(okno_a, dzien=date(2027, 3, 2)))
    assert blad.value.kod == "rdzen.wystapienie_z_przyszlosci"
    assert blad.value.pole == "dzien_otrzymania"


def test_w08_wyplata_przed_koncem_okna(baza: sqlite3.Connection) -> None:
    k, a, _, _ = _trzech(_kontekst(baza))
    okno_a = str(_okno_na(k, a, date(2026, 12, 31))["id"])
    with pytest.raises(Odmowa) as blad:
        usluga.wystap(k, _wystap(okno_a, dzien=date(2026, 12, 30)))
    assert blad.value.kod == "rdzen.wystapienie_przed_koncem"


def test_w09_zostaje_jeden_wspolnik_daje_uwage(baza: sqlite3.Connection) -> None:
    k = _kontekst(baza)
    a = _osoba(k, "Anna", "85030700009")
    b = _osoba(k, "Beata", "44051401458")
    ustaw_wspolnikow(k, UstawWspolnikow(od=date(2024, 1, 1), wspolnicy=(_udzial(a, 1, 2), _udzial(b, 1, 2))))
    k = _odswiez(k)
    okno_a = str(_okno_na(k, a, date(2026, 12, 31))["id"])
    wynik = usluga.wystap(k, _wystap(okno_a))
    assert wynik.uwagi == (UWAGA_JEDEN,)
    assert _okno_na(k, a, date(2026, 12, 31))["do"] == "2026-12-31"


def test_w10_sklad_zmieniony_krokiem_10_pusta_lista_bez_zmian(baza: sqlite3.Connection) -> None:
    k, a, b, c = _trzech(_kontekst(baza))
    ustaw_wspolnikow(k, UstawWspolnikow(od=date(2027, 1, 1), wspolnicy=(_udzial(b, 1, 2), _udzial(c, 1, 2))))
    k = _odswiez(k)
    liczba_okien_b = len(_okna(k, b))
    okno_a = str(_okno_na(k, a, date(2026, 12, 31))["id"])
    usluga.wystap(k, _wystap(okno_a))
    assert len(_okna(k, b)) == liczba_okien_b
    assert usluga.wystapienie(k, okno_a, 2027) == KwotyWystapienia(
        dzien=date(2027, 2, 15), przychod=Decimal("65000"), dochod=Decimal("15000")
    )


def test_w11_zapisany_sklad_z_lista_pozostalych_odmawia(baza: sqlite3.Connection) -> None:
    k, a, b, c = _trzech(_kontekst(baza))
    ustaw_wspolnikow(k, UstawWspolnikow(od=date(2027, 1, 1), wspolnicy=(_udzial(b, 1, 2), _udzial(c, 1, 2))))
    k = _odswiez(k)
    okno_a = str(_okno_na(k, a, date(2026, 12, 31))["id"])
    pozostali = (_udzial(b, 1, 2), _udzial(c, 1, 2))
    with pytest.raises(Odmowa) as blad:
        usluga.wystap(k, _wystap(okno_a, pozostali))
    assert blad.value.kod == "rdzen.wystapienie_sklad"
    assert blad.value.pole == "pozostali"
    with pytest.raises(Odmowa) as podglad:
        usluga.podglad_wystap(k, _wystap(okno_a, pozostali))
    assert podglad.value.kod == "rdzen.wystapienie_sklad"


def test_w12_stary_numer_okna_daje_te_same_kwoty(baza: sqlite3.Connection) -> None:
    k, a, b, c = _trzech(_kontekst(baza))
    stary = str(_okno_na(k, a, date(2026, 1, 1))["id"])
    ustaw_wspolnikow(
        k,
        UstawWspolnikow(od=date(2026, 7, 1), wspolnicy=(_udzial(a, 1, 2), _udzial(b, 1, 4), _udzial(c, 1, 4))),
    )
    k = _odswiez(k)
    nowy = str(_okno_na(k, a, date(2026, 12, 31))["id"])
    assert nowy != stary
    usluga.wystap(k, _wystap(nowy, (_udzial(b, 1, 2), _udzial(c, 1, 2))))
    k = _odswiez(k)
    wynik_nowy = usluga.wystapienie(k, nowy, 2027)
    assert wynik_nowy is not None
    assert usluga.wystapienie(k, stary, 2027) == wynik_nowy


def test_w13_cofniecie_wraca_na_dawne_okno_i_ponowny_zapis_przechodzi(baza: sqlite3.Connection) -> None:
    k, a, b, c = _trzech(_kontekst(baza))
    okno_a = str(_okno_na(k, a, date(2026, 12, 31))["id"])
    usluga.wystap(k, _wystap(okno_a, (_udzial(b, 1, 2), _udzial(c, 1, 2))))
    k = _odswiez(k)
    usluga.cofnij_wystapienie(k, CofnijWystapienie(wspolnik_id=okno_a, powod="Zła kwota"))
    k = _odswiez(k)
    # Cofnięcie otwiera dawne okno, więc nie powstaje nowe okno odchodzącego.
    assert len(_okna(k, a)) == 1
    assert str(_okno_na(k, a, date(2027, 1, 1))["id"]) == okno_a
    assert _okno_na(k, a, date(2027, 1, 1))["do"] is None
    for osoba in (b, c):
        okno = _okno_na(k, osoba, date(2027, 1, 1))
        assert (okno["udzial_licznik"], okno["udzial_mianownik"]) == (1, 3)
    usluga.wystap(k, _wystap(okno_a, (_udzial(b, 1, 2), _udzial(c, 1, 2))))
    k = _odswiez(k)
    assert usluga.wystapienie(k, okno_a, 2027) == KwotyWystapienia(
        dzien=date(2027, 2, 15), przychod=Decimal("65000"), dochod=Decimal("15000")
    )


def test_w14_cofniecie_starego_okna_przy_pozniejszym_oknie_odmawia(baza: sqlite3.Connection) -> None:
    k = _kontekst(baza)
    a = _osoba(k, "Anna", "85030700009")
    b = _osoba(k, "Beata", "44051401458")
    ustaw_wspolnikow(k, UstawWspolnikow(od=date(2024, 1, 1), wspolnicy=(_udzial(a, 1, 2), _udzial(b, 1, 2))))
    k = _odswiez(k)
    ustaw_wspolnikow(k, UstawWspolnikow(od=date(2026, 4, 1), wspolnicy=(_udzial(a, 3, 5), _udzial(b, 2, 5))))
    k = _odswiez(k)
    stary = str(_okno_na(k, a, date(2026, 3, 31))["id"])
    nowy = str(_okno_na(k, a, date(2026, 4, 1))["id"])
    usluga.wystap(k, _wystap(nowy, ostatni=date(2026, 6, 30)))
    k = _odswiez(k)
    with pytest.raises(Odmowa) as blad:
        usluga.cofnij_wystapienie(k, CofnijWystapienie(wspolnik_id=stary, powod="Zła kwota"))
    assert blad.value.kod == "rdzen.wystapienie_pozniejsze_okno"
    # Odmowa przychodzi przed zapisem, więc okno po wystąpieniu zostaje takie, jakie było.
    assert _okno_na(k, a, date(2026, 6, 30))["do"] == "2026-06-30"
    assert _okno_na(k, a, date(2026, 3, 31))["do"] == "2026-03-31"


def test_podglad_pokazuje_kwoty_i_osobe(baza: sqlite3.Connection) -> None:
    k, a, b, c = _trzech(_kontekst(baza))
    okno_a = str(_okno_na(k, a, date(2026, 12, 31))["id"])
    podglad = usluga.podglad_wystap(k, _wystap(okno_a, (_udzial(b, 1, 2), _udzial(c, 1, 2))))
    assert podglad.osoba == "Anna Testowa"
    assert (podglad.przychod, podglad.dochod) == (Decimal("65000"), Decimal("15000"))


def test_kwota_ujemna_wskazuje_pole(baza: sqlite3.Connection) -> None:
    k, a, b, c = _trzech(_kontekst(baza))
    okno_a = str(_okno_na(k, a, date(2026, 12, 31))["id"])
    # Pozostali wspólnicy muszą zostać, bo inaczej odmowa dotyczy liczby wspólników, a nie kwoty.
    with pytest.raises(Odmowa) as blad:
        usluga.wystap(k, _wystap(okno_a, (_udzial(b, 1, 2), _udzial(c, 1, 2)), wyplaty=Decimal("-1")))
    assert blad.value.kod == "rdzen.kwota_ujemna"
    assert blad.value.pole == "wyplaty"
