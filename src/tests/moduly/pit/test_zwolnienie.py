"""Zapis i odczyt zwolnienia z zaliczek: wiersze 13-01 do 13-07 z N01-pit-1z4.przyklady.md.

Oczekiwane wartości są przepisane z przykładów, a nie liczone funkcjami, które testujemy.
Kursy NBP są fikcyjne i podawane przez atrapę, bo testy nie mają dostępu do bazy kursów.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.pit import usluga_zwolnienie as usluga
from eliczydlo.moduly.pit.dane_zapis_zwolnienia import (
    EtatZaMiesiac,
    ZapiszUtrate,
    ZapiszZwolnienie,
)
from eliczydlo.moduly.pit.dane_zwolnienie import SkutekUtraty
from eliczydlo.moduly.rdzen import usluga_zapisy
from eliczydlo.moduly.rdzen.dane_kurs import KursNbp
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, Opodatkowanie, OkresCech, StatusVat, Wspolnik
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.podstawa import Przepisy
from eliczydlo.silnik.porty import Porty
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

# Kursy euro z ostatnich dni lat, których dotyczy przykład: 2024 przed rozpoczęciem i 2025 przed rokiem zwolnienia.
KURSY_FIKCYJNE: dict[date, Decimal] = {
    date(2024, 12, 31): Decimal("4.2730"),
    date(2025, 12, 31): Decimal("4.2000"),
}

# Dziesięć miesięcy od marca do grudnia 2025 r., po pięć etatów w każdym, jak w przykładzie.
ETATY_PRZED = tuple(EtatZaMiesiac(Okres.miesiac(2025, m), Decimal(5)) for m in range(3, 13))


@pytest.fixture(scope="module")
def przepisy() -> Przepisy:
    return wczytaj()


@pytest.fixture(autouse=True)
def kursy_fikcyjne(monkeypatch: pytest.MonkeyPatch) -> None:
    def kurs(_k: Kontekst, _waluta: str, najpozniej: date) -> KursNbp:
        return KursNbp(kurs=KURSY_FIKCYJNE[najpozniej], tabela="fikcyjna", data=najpozniej)

    monkeypatch.setattr(usluga, "kurs_nbp", kurs)


@pytest.fixture
def k(tmp_path: Path, przepisy: Przepisy) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "zwolnienie.sqlite")
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.execute(
        "INSERT INTO podmiot (id, nip, data_rozpoczecia, utworzono) VALUES (1, '1234567890', '2025-03-01', '')"
    )
    conn.commit()
    yield replace(kontekst_testowy(conn), przepisy=przepisy, porty=Porty.zabronione())
    conn.close()


def _zgloszenie(
    *,
    pierwszy: bool | None = True,
    maly: bool | None = True,
    oswiadczenie: date | None = date(2026, 1, 20),
) -> ZapiszZwolnienie:
    # Dane bazowe z przykładu: start 1.03.2025, przychód 42 730 za 10 miesięcy, majątek 0.
    return ZapiszZwolnienie(
        rok=2026,
        wspolnik_id=None,
        oswiadczenie=oswiadczenie,
        pierwszy_raz=pierwszy,
        maly_przedsiebiorca=maly,
        majatek_rodziny=Decimal(0),
        przychod_przed=Decimal("42730"),
        etaty_przed=ETATY_PRZED,
    )


def _utrata(*, dzien: date, przychod: Decimal | None = Decimal("12000")) -> ZapiszUtrate:
    return ZapiszUtrate(
        rok_zwolnienia=2026,
        dzien_utraty=dzien,
        wspolnik_id=None,
        likwidacja_lub_upadlosc=False,
        zaleglosc=False,
        przychod_roku=przychod,
        etaty_najwyzsze=Decimal(5),
        etaty=Decimal(5),
    )


# 13-01: zapis danych bazowych z N01-1-7 daje zgłoszone zwolnienie, które obowiązuje.
def test_zapis_bazowy_daje_zgloszone_i_zwolnione(k: Kontekst) -> None:
    stan = usluga.zapisz_zwolnienie(k, _zgloszenie())
    assert stan.zgloszone is True
    assert stan.obliczenie is not None
    assert stan.obliczenie.ustalenie("zwolniony").wartosc is True


# 13-02: brak oświadczenia to zwykła zaliczka, bez zgłoszenia i bez obliczenia.
def test_brak_oswiadczenia_daje_zwykla_zaliczke(k: Kontekst) -> None:
    stan = usluga.zapisz_zwolnienie(k, _zgloszenie(oswiadczenie=None, pierwszy=None, maly=None))
    assert stan.zgloszone is False
    assert stan.obliczenie is None


# 13-03: oświadczenie bez odpowiedzi o mały przedsiębiorstwo to odmowa z nazwą pola, nie „nie”.
def test_brak_odpowiedzi_o_malego_przedsiebiorce_odmawia_z_polem(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga.zapisz_zwolnienie(k, _zgloszenie(maly=None))
    assert blad.value.kod == "pit.zwolnienie_brak_odpowiedzi"
    assert blad.value.pole == "maly_przedsiebiorca"


# 13-04: utrata 15.09.2026 daje skutek ZALICZKI i termin zaliczek na 20.10.2026.
def test_utrata_we_wrzesniu_daje_zaliczki_z_terminem_20_10(k: Kontekst) -> None:
    usluga.zapisz_zwolnienie(k, _zgloszenie())
    stan = usluga.zapisz_utrate(k, _utrata(dzien=date(2026, 9, 15)))
    assert stan.utrata is not None
    assert stan.utrata.ustalenie("skutek").wartosc == SkutekUtraty.ZALICZKI
    termin = stan.utrata.termin("pit.zwolnienie_utrata")
    assert termin is not None
    assert termin.dzien == date(2026, 10, 20)


# 13-05: utrata bez zgłoszonego zwolnienia w tym roku odmawia z kodem roku zwolnienia.
def test_utrata_bez_zgloszenia_odmawia(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga.zapisz_utrate(k, _utrata(dzien=date(2026, 9, 15)))
    assert blad.value.kod == "pit.utrata_bez_zwolnienia"
    assert blad.value.pole == "rok_zwolnienia"


# 13-06: dzień utraty sprzed roku zwolnienia odmawia i nic nie zapisuje.
def test_utrata_przed_rokiem_zwolnienia_odmawia(k: Kontekst) -> None:
    usluga.zapisz_zwolnienie(k, _zgloszenie())
    with pytest.raises(Odmowa) as blad:
        usluga.zapisz_utrate(k, _utrata(dzien=date(2025, 12, 31)))
    assert blad.value.kod == "pit.utrata_przed_zwolnieniem"
    assert blad.value.pole == "dzien_utraty"
    assert usluga_zapisy.oswiadczenie(k, "pit.zwolnienie_utrata", "dzien", Okres.rok(2026)) is None


# 13-07: liniowiec nie zapisuje zwolnienia, a baza nie dostaje żadnego wpisu.
def test_liniowy_nie_zapisuje_zwolnienia(k: Kontekst) -> None:
    liniowy = Firma(
        id="firma-liniowa",
        nazwa="Firma liniowa",
        okresy=(
            OkresCech(
                okno=Okno(od=date(2026, 1, 1), do=None),
                cechy=Cechy(
                    forma=Forma.JDG,
                    ksiega=Ksiega.KPIR,
                    opodatkowanie=Opodatkowanie.LINIOWY,
                    vat=StatusVat.ZWOLNIONY,
                ),
            ),
        ),
    )
    k_liniowy = replace(k, firma=liniowy)
    with pytest.raises(Odmowa) as blad:
        usluga.zapisz_zwolnienie(k_liniowy, _zgloszenie())
    assert blad.value.kod == "pit.zwolnienie_tylko_skala"
    assert usluga_zapisy.oswiadczenie(k, "pit.zwolnienie_zaliczek", "zlozono", Okres.rok(2026)) is None


# Etaty sprzed programu muszą obejmować dokładnie miesiące od rozpoczęcia, bez brakujących i zbędnych.
def test_etaty_przed_programem_bez_brakujacego_miesiaca_odmawiaja(k: Kontekst) -> None:
    brakujacy = ETATY_PRZED[:-1]
    zgloszenie = replace(_zgloszenie(), etaty_przed=brakujacy)
    with pytest.raises(Odmowa) as blad:
        usluga.zapisz_zwolnienie(k, zgloszenie)
    assert blad.value.kod == "pit.zwolnienie_etaty_przed"
    assert blad.value.pole == "etaty_przed"


def _spolka_z_zmianaudzialu(k: Kontekst) -> Kontekst:
    # Wspólnik W1 ma udział 1/2 do 30.06.2026 i 3/4 od 1.07.2026, więc zmiana jest w środku roku.
    wspolnicy = (
        Wspolnik("W1", "Wspólnik testowy", 1, 2, Opodatkowanie.SKALA, Okno(date(2026, 1, 1), date(2026, 6, 30))),
        Wspolnik("W1", "Wspólnik testowy", 3, 4, Opodatkowanie.SKALA, Okno(date(2026, 7, 1), None)),
    )
    return replace(k, firma=replace(k.firma, wspolnicy=wspolnicy))


# Przychody: 1000 zł 10.02.2026 (udział 1/2 = 500) i 2000 zł 10.09.2026 (udział 3/4 = 1500), razem 2000.
# Jeden udział dla całego roku dałby 1500 (1/2) albo 2250 (3/4), więc wynik 2000 potwierdza udział z dnia.
def test_przychod_wspolnika_liczy_udzial_z_dnia_przy_zmianie_udzialu(k: Kontekst) -> None:
    dni = ((date(2026, 2, 10), Decimal("1000")), (date(2026, 9, 10), Decimal("2000")))
    wynik = usluga._przychod_wedlug_udzialu(_spolka_z_zmianaudzialu(k), "W1", dni)
    assert wynik == Decimal("2000")


# Przychód dnia bez okna wspólnika nie ma udziału, więc program odmawia zamiast zgadywać udział.
def test_przychod_dnia_bez_okna_wspolnika_odmawia(k: Kontekst) -> None:
    dni = ((date(2025, 12, 31), Decimal("1000")),)
    with pytest.raises(Odmowa) as blad:
        usluga._przychod_wedlug_udzialu(_spolka_z_zmianaudzialu(k), "W1", dni)
    assert blad.value.kod == "firma.brak_wspolnika"
