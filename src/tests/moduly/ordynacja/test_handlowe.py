"""Odsetki handlowe i rekompensata za transakcje między firmami.

Oczekiwane wartości są z tabel i przykładów N11-2-3 (stawki z obwieszczeń, liczby z opisu kroku), a nie z kodu.
Kurs NBP jest podmieniony, bo usługa czyta go z bazy. Test dzienników kursu sprawdza, który dzień kursu podaje.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
from typing import cast

import pytest

from eliczydlo.moduly.ordynacja import operacje as ordynacja_operacje
from eliczydlo.moduly.ordynacja import reguly as ordynacja_reguly
from eliczydlo.moduly.ordynacja import usluga as ordynacja_usluga
from eliczydlo.moduly.ordynacja import usluga_handlowe
from eliczydlo.moduly.ordynacja.dane_handlowe import DaneRekompensaty, PoliczDlugHandlowy, RodzajDluznika
from eliczydlo.moduly.ordynacja.dane_odsetki_roczne import WplataDluznika
from eliczydlo.moduly.ordynacja.operacje_handlowe import OPERACJE_HANDLOWE, WynikDlugHandlowego, _dlug_handlowy
from eliczydlo.moduly.ordynacja.reguly_handlowe import REKOMPENSATA_HANDLOWA
from eliczydlo.moduly.rdzen.dane_kurs import KursNbp
from eliczydlo.operacje.deklaracja import Skutek
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa

PRZEPISY = wczytaj()
CECHY = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)
KURS_EURO = Decimal("4.3000")
UWAGA_KOSZTY = (
    "Jedna umówiona część świadczenia to jedna rekompensata. "
    "Koszty odzyskiwania ponad tę kwotę (art. 10 ust. 2) nie są tu policzone."
)


@dataclass(frozen=True, slots=True)
class _FirmaProbna:
    def na_dzien(self, dzien: date) -> Cechy:
        return CECHY


@dataclass(frozen=True, slots=True)
class _KontekstProbny:
    firma: _FirmaProbna
    przepisy: object


def _k() -> Kontekst:
    # Usługa czyta z kontekstu tylko firmę i przepisy, a kurs podmienia fixture.
    return cast(Kontekst, _KontekstProbny(firma=_FirmaProbna(), przepisy=PRZEPISY))


@pytest.fixture(autouse=True)
def zapis_kursu(monkeypatch: pytest.MonkeyPatch) -> list[date]:
    dni: list[date] = []

    def _kurs(k: Kontekst, waluta: str, dzien: date) -> KursNbp:
        assert waluta == "EUR"
        dni.append(dzien)
        return KursNbp(kurs=KURS_EURO, tabela="probna", data=dzien)

    monkeypatch.setattr(usluga_handlowe, "kurs_nbp_dnia", _kurs)
    return dni


BAZA = PoliczDlugHandlowy(
    faktura_id=None,
    swiadczenie=Decimal("36500"),
    wymagalne_od=date(2024, 12, 31),
    zaplacono=date(2024, 12, 31),
    wplaty=(),
    dluznik=RodzajDluznika.NIEPUBLICZNY,
    spelniono_swiadczenie=True,
    obie_strony_objete=True,
    upadlosc_lub_restrukturyzacja=False,
    wyzsza_stopa_umowna=False,
)


def _p(**zmiany: object) -> PoliczDlugHandlowy:
    return replace(BAZA, **zmiany)


def _odsetki(p: PoliczDlugHandlowy) -> Decimal:
    return usluga_handlowe.dlug_handlowy(_k(), p).odsetki.kwota("odsetki").wartosc


# Jeden dzień opóźnienia na 10 000 zł: stawka okna z obwieszczenia, dzielnik dni roku, zaokrąglenie do grosza.
@pytest.mark.parametrize(
    ("dzien", "dluznik", "oczekiwane"),
    [
        pytest.param(date(2024, 3, 1), RodzajDluznika.NIEPUBLICZNY, Decimal("4.30"), id="2024-H1-pozostali"),
        pytest.param(date(2024, 3, 1), RodzajDluznika.PUBLICZNY_LECZNICZY, Decimal("3.76"), id="2024-H1-leczniczy"),
        pytest.param(date(2024, 9, 1), RodzajDluznika.NIEPUBLICZNY, Decimal("4.30"), id="2024-H2-pozostali"),
        pytest.param(date(2024, 9, 1), RodzajDluznika.PUBLICZNY_LECZNICZY, Decimal("3.76"), id="2024-H2-leczniczy"),
        pytest.param(date(2025, 2, 1), RodzajDluznika.NIEPUBLICZNY, Decimal("4.32"), id="2025-H1-pozostali"),
        pytest.param(date(2025, 2, 1), RodzajDluznika.PUBLICZNY_LECZNICZY, Decimal("3.77"), id="2025-H1-leczniczy"),
        pytest.param(date(2025, 8, 1), RodzajDluznika.NIEPUBLICZNY, Decimal("4.18"), id="2025-H2-pozostali"),
        pytest.param(date(2025, 8, 1), RodzajDluznika.PUBLICZNY_LECZNICZY, Decimal("3.63"), id="2025-H2-leczniczy"),
        pytest.param(date(2026, 3, 1), RodzajDluznika.NIEPUBLICZNY, Decimal("3.84"), id="2026-H1-pozostali"),
        pytest.param(date(2026, 3, 1), RodzajDluznika.PUBLICZNY_LECZNICZY, Decimal("3.29"), id="2026-H1-leczniczy"),
        pytest.param(date(2026, 8, 1), RodzajDluznika.NIEPUBLICZNY, Decimal("3.77"), id="2026-H2-pozostali"),
        pytest.param(date(2026, 8, 1), RodzajDluznika.PUBLICZNY_LECZNICZY, Decimal("3.22"), id="2026-H2-leczniczy"),
        pytest.param(date(2027, 3, 1), RodzajDluznika.NIEPUBLICZNY, Decimal("3.77"), id="2027-H1-pozostali"),
        pytest.param(date(2027, 3, 1), RodzajDluznika.PUBLICZNY_LECZNICZY, Decimal("3.22"), id="2027-H1-leczniczy"),
    ],
)
def test_stawka_z_okna_i_rodzaju_dluznika(dzien: date, dluznik: RodzajDluznika, oczekiwane: Decimal) -> None:
    p = _p(swiadczenie=Decimal("10000"), wymagalne_od=dzien, zaplacono=dzien, dluznik=dluznik)
    assert _odsetki(p) == oczekiwane


def test_niejasne_1_rok_przestepny_dzieli_przez_366_dni() -> None:
    # 36 500 zł, jeden dzień 31.12.2024, 15,75 %: przy 366 dniach 15,71 zł, przy 365 byłoby 15,75 zł.
    assert _odsetki(_p()) == Decimal("15.71")


def test_niejasne_2_dzien_zaplaty_wlicza_sie_do_odsetek() -> None:
    # 10 000 zł, 13,75 %, jeden dzień w 2025 r. z dniem zapłaty: 3,77 zł.
    p = _p(
        swiadczenie=Decimal("10000"),
        wymagalne_od=date(2025, 3, 10),
        zaplacono=date(2025, 3, 10),
        dluznik=RodzajDluznika.PUBLICZNY_LECZNICZY,
    )
    assert _odsetki(p) == Decimal("3.77")


def test_dzien_wplaty_nalezy_do_odcinka_sprzed_wplaty() -> None:
    # 10 000 zł przez 2 dni (1.03 i 2.03) po 10 000 zł, potem 9 000 zł w dniu 3.03: 3 987,50 zł / 365 = 10,92 zł.
    p = _p(
        swiadczenie=Decimal("10000"),
        wymagalne_od=date(2025, 3, 1),
        zaplacono=date(2025, 3, 3),
        wplaty=(WplataDluznika(date(2025, 3, 2), Decimal("1000")),),
        dluznik=RodzajDluznika.PUBLICZNY_LECZNICZY,
    )
    assert _odsetki(p) == Decimal("10.92")


def test_wplaty_z_jednego_dnia_sie_sumuja() -> None:
    p = _p(
        swiadczenie=Decimal("10000"),
        wymagalne_od=date(2025, 3, 1),
        zaplacono=date(2025, 3, 3),
        wplaty=(
            WplataDluznika(date(2025, 3, 2), Decimal("500")),
            WplataDluznika(date(2025, 3, 2), Decimal("500")),
        ),
        dluznik=RodzajDluznika.PUBLICZNY_LECZNICZY,
    )
    assert _odsetki(p) == Decimal("10.92")


def test_wplata_sprzed_opoznienia_zmniejsza_pierwszy_odcinek() -> None:
    # 4 000 zł wpłacone 28.02, przed pierwszym dniem opóźnienia; 6 000 zł przez 31 dni od 1.03 do 31.03.2025.
    p = _p(
        swiadczenie=Decimal("10000"),
        wymagalne_od=date(2025, 3, 1),
        zaplacono=date(2025, 3, 31),
        wplaty=(WplataDluznika(date(2025, 2, 28), Decimal("4000")),),
        dluznik=RodzajDluznika.PUBLICZNY_LECZNICZY,
    )
    assert _odsetki(p) == Decimal("70.07")


def test_odcinek_bez_dlugu_zostaje_pominiety() -> None:
    # Cały dług wpłacony 2.03: odsetki tylko za 1.03 i 2.03, 2 750 zł / 365 = 7,53 zł, bez odcinka zerowego.
    p = _p(
        swiadczenie=Decimal("10000"),
        wymagalne_od=date(2025, 3, 1),
        zaplacono=date(2025, 3, 10),
        wplaty=(WplataDluznika(date(2025, 3, 2), Decimal("10000")),),
        dluznik=RodzajDluznika.PUBLICZNY_LECZNICZY,
    )
    assert _odsetki(p) == Decimal("7.53")


@pytest.mark.parametrize(
    ("zmiany", "kod", "pole"),
    [
        pytest.param(
            {"obie_strony_objete": False, "upadlosc_lub_restrukturyzacja": True},
            "ordynacja.nie_transakcja_handlowa",
            "obie_strony_objete",
            id="obie-strony-pierwsza-w-kolejnosci",
        ),
        pytest.param(
            {"spelniono_swiadczenie": False},
            "ordynacja.swiadczenie_niespelnione",
            "spelniono_swiadczenie",
            id="niespelnione",
        ),
        pytest.param(
            {"upadlosc_lub_restrukturyzacja": True},
            "ordynacja.dlug_w_upadlosci",
            "upadlosc_lub_restrukturyzacja",
            id="upadlosc",
        ),
        pytest.param(
            {"wyzsza_stopa_umowna": True}, "ordynacja.odsetki_umowne", "wyzsza_stopa_umowna", id="umowne-pozostali"
        ),
        pytest.param(
            {"zaplacono": date(2024, 12, 30)}, "ordynacja.zaplata_przed_opoznieniem", "zaplacono", id="zaplacono-przed"
        ),
        pytest.param(
            {"wplaty": (WplataDluznika(date(2024, 12, 30), Decimal("36500")),), "zaplacono": date(2025, 1, 2)},
            "ordynacja.zaplata_przed_opoznieniem",
            "zaplacono",
            id="zaplacono-caly-dlug-przed",
        ),
        pytest.param(
            {"wplaty": (WplataDluznika(date(2025, 1, 1), Decimal("40000")),), "zaplacono": date(2025, 1, 2)},
            "ordynacja.wplaty_ponad_dlug",
            "wplaty",
            id="wplaty-ponad-dlug",
        ),
    ],
)
def test_odmowy_w_kolejnosci_tabeli(zmiany: dict[str, object], kod: str, pole: str) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga_handlowe.dlug_handlowy(_k(), _p(**zmiany))
    assert blad.value.kod == kod
    assert blad.value.pole == pole


def test_odmowa_przed_rekompensata_nie_pobiera_kursu(zapis_kursu: list[date]) -> None:
    with pytest.raises(Odmowa):
        usluga_handlowe.dlug_handlowy(_k(), _p(obie_strony_objete=False))
    assert zapis_kursu == []


def test_wyzsza_stopa_przy_dluzniku_publicznym_nie_odmawia_i_zostawia_uwage() -> None:
    p = _p(dluznik=RodzajDluznika.PUBLICZNY, wyzsza_stopa_umowna=True)
    wynik = usluga_handlowe.dlug_handlowy(_k(), p)
    # Dłużnik publiczny płaci stopę z art. 4 pkt 3 lit. b, a 36 500 zł przez jeden dzień w 2024 r. to 15,71 zł.
    assert "uwaga.umowa" in {u.klucz for u in wynik.odsetki.ustalenia}
    assert wynik.odsetki.kwota("odsetki").wartosc == Decimal("15.71")


def test_brak_stawki_przed_2024_to_odmowa_braku_reguly() -> None:
    with pytest.raises(Odmowa) as blad:
        usluga_handlowe.dlug_handlowy(
            _k(), _p(wymagalne_od=date(2023, 12, 31), zaplacono=date(2023, 12, 31))
        )
    assert blad.value.kod == "przepisy.brak_reguly"


def test_brak_stawki_od_1_lipca_2027_to_odmowa_braku_wartosci() -> None:
    with pytest.raises(Odmowa) as blad:
        usluga_handlowe.dlug_handlowy(_k(), _p(wymagalne_od=date(2027, 7, 1), zaplacono=date(2027, 7, 1)))
    assert blad.value.kod == "przepisy.brak_wartosci"


@pytest.mark.parametrize(
    ("wymagalne_od", "dzien_kursu"),
    [
        pytest.param(date(2024, 1, 1), date(2023, 12, 29), id="niedziela-31.12.2023-przesunieta"),
        pytest.param(date(2025, 3, 15), date(2025, 2, 28), id="koniec-lutego-2025"),
        pytest.param(date(2026, 5, 1), date(2026, 4, 30), id="koniec-kwietnia-2026"),
        pytest.param(date(2027, 1, 1), date(2026, 12, 31), id="koniec-roku-2026"),
    ],
)
def test_dzien_kursu_rekompensaty_to_ostatni_roboczy_dzien_poprzedniego_miesiaca(
    wymagalne_od: date, dzien_kursu: date, zapis_kursu: list[date]
) -> None:
    assert PRZEPISY.termin("ordynacja.dzien_kursu_rekompensaty", wymagalne_od).dzien == dzien_kursu
    wynik = usluga_handlowe.dlug_handlowy(
        _k(), _p(swiadczenie=Decimal("4800"), wymagalne_od=wymagalne_od, zaplacono=wymagalne_od)
    )
    assert wynik.dzien_kursu == dzien_kursu
    assert zapis_kursu == [dzien_kursu]


def test_rekompensata_40_euro_przelicza_kursem_nbp() -> None:
    # 4 800 zł to wartość do 5000 zł włącznie: 40 euro razy 4,30 zł.
    wynik = usluga_handlowe.dlug_handlowy(
        _k(), _p(swiadczenie=Decimal("4800"), wymagalne_od=date(2024, 1, 1), zaplacono=date(2024, 1, 1))
    )
    assert wynik.rekompensata.kwota("rekompensata").wartosc == Decimal("172.00")
    assert UWAGA_KOSZTY in {u.wartosc for u in wynik.rekompensata.ustalenia if u.klucz == "uwaga.koszty"}


@pytest.mark.parametrize(
    ("swiadczenie", "oczekiwana"),
    [
        pytest.param("5000", Decimal("172.00"), id="5000-wlacznie-40-euro"),
        pytest.param("5000.01", Decimal("301.00"), id="powyzej-5000-70-euro"),
        pytest.param("49999.99", Decimal("301.00"), id="ponizej-50000-70-euro"),
        pytest.param("50000", Decimal("430.00"), id="50000-wlacznie-100-euro"),
    ],
)
def test_progi_rekompensaty(swiadczenie: str, oczekiwana: Decimal) -> None:
    dane = DaneRekompensaty(Decimal(swiadczenie), date(2024, 1, 1), KURS_EURO)
    wynik = policz(REKOMPENSATA_HANDLOWA, dane, cechy=CECHY, na_dzien=date(2024, 1, 1), przepisy=PRZEPISY)
    assert wynik.kwota("rekompensata").wartosc == oczekiwana


def test_rekompensata_zaokragla_do_grosza_od_polowy() -> None:
    # 70 euro razy 4,3275 zł to 302,925 zł, od połowy w górę daje 302,93 zł.
    dane = DaneRekompensaty(Decimal("10000"), date(2024, 1, 1), Decimal("4.3275"))
    wynik = policz(REKOMPENSATA_HANDLOWA, dane, cechy=CECHY, na_dzien=date(2024, 1, 1), przepisy=PRZEPISY)
    assert wynik.kwota("rekompensata").wartosc == Decimal("302.93")


def test_operacja_dlug_handlowy_jest_odczytem_i_zwraca_kwoty_z_uwagami() -> None:
    assert [operacja.klucz for operacja in OPERACJE_HANDLOWE] == ["ordynacja.dlug_handlowy"]
    assert all(operacja.skutek == Skutek.ODCZYT for operacja in OPERACJE_HANDLOWE)
    wynik: WynikDlugHandlowego = _dlug_handlowy(
        _k(),
        _p(
            swiadczenie=Decimal("10000"),
            wymagalne_od=date(2025, 3, 1),
            zaplacono=date(2025, 3, 1),
            dluznik=RodzajDluznika.PUBLICZNY_LECZNICZY,
        ),
    )
    assert wynik.odsetki == Decimal("3.77")
    assert wynik.rekompensata == Decimal("301.00")
    assert wynik.dzien_kursu == date(2025, 2, 28)
    assert UWAGA_KOSZTY in wynik.uwagi


def test_uwaga_o_kolejnosci_wplat_wraca_w_wyniku_operacji() -> None:
    wynik = _dlug_handlowy(
        _k(),
        _p(
            swiadczenie=Decimal("10000"),
            wymagalne_od=date(2025, 3, 1),
            zaplacono=date(2025, 3, 3),
            wplaty=(WplataDluznika(date(2025, 3, 2), Decimal("1000")),),
            dluznik=RodzajDluznika.PUBLICZNY_LECZNICZY,
        ),
    )
    assert any(uwaga.startswith("Wpłata zmniejsza należność główną.") for uwaga in wynik.uwagi)


def test_wiring_reguly_i_operacje_skladaja_nowe_czesci() -> None:
    assert ordynacja_reguly.WYBORY.count(REKOMPENSATA_HANDLOWA) == 1
    assert any(operacja.klucz == "ordynacja.dlug_handlowy" for operacja in ordynacja_operacje.OPERACJE)
    assert "ordynacja.odsetki_umowne" in ordynacja_usluga.KODY_ODMOW
    assert "ordynacja.wplaty_ponad_dlug" in ordynacja_usluga.KODY_ODMOW
