"""Przykłady reguły `pit.odliczenie_ikze`: limit wpłat na IKZE z obwieszczeń MRPiPS. Oczekiwane wartości są z tabeli I01 do I11."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.pit.dane_odliczenia import DaneIkze
from eliczydlo.moduly.pit.podstawy import PIT_26_1_2B, PIT_30C_2_3, RYCZALT_11_1
from eliczydlo.moduly.pit.reguly_odliczenia import ODLICZENIE_IKZE
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Brzmienie, Podstawa, Stosowanie, Tabela, Termin, Wartosc
from eliczydlo.silnik.slad import Obliczenie

# Limity z pkt 1 i 2 obwieszczeń MP/2025/1156 (2026) i MP/2026/1062 (2027), art. 13a ust. 1 i 1a ustawy o IKE i IKZE.
_PODSTAWY_OGOLNY_2026 = (Podstawa("DU/2004/1205", "art. 13a ust. 1"), Podstawa("MP/2025/1156", "pkt 1"))
_PODSTAWY_OGOLNY_2027 = (Podstawa("DU/2004/1205", "art. 13a ust. 1"), Podstawa("MP/2026/1062", "pkt 1"))
_PODSTAWY_DZIALALNOSC_2026 = (Podstawa("DU/2004/1205", "art. 13a ust. 1a"), Podstawa("MP/2025/1156", "pkt 2"))
_PODSTAWY_DZIALALNOSC_2027 = (Podstawa("DU/2004/1205", "art. 13a ust. 1a"), Podstawa("MP/2026/1062", "pkt 2"))

_WARTOSCI: dict[str, tuple[Wartosc, ...]] = {
    "pit.ikze_limit_ogolny": (
        Wartosc(
            "pit.ikze_limit_ogolny",
            "Roczny limit wpłat na IKZE, osoba bez działalności",
            Decimal("11304"),
            Jednostka.ZL,
            Okno(date(2026, 1, 1), date(2026, 12, 31)),
            _PODSTAWY_OGOLNY_2026,
        ),
        Wartosc(
            "pit.ikze_limit_ogolny",
            "Roczny limit wpłat na IKZE, osoba bez działalności",
            Decimal("12039.60"),
            Jednostka.ZL,
            Okno(date(2027, 1, 1), date(2027, 12, 31)),
            _PODSTAWY_OGOLNY_2027,
        ),
    ),
    "pit.ikze_limit_dzialalnosc": (
        Wartosc(
            "pit.ikze_limit_dzialalnosc",
            "Roczny limit wpłat na IKZE, osoba prowadząca działalność",
            Decimal("16956"),
            Jednostka.ZL,
            Okno(date(2026, 1, 1), date(2026, 12, 31)),
            _PODSTAWY_DZIALALNOSC_2026,
        ),
        Wartosc(
            "pit.ikze_limit_dzialalnosc",
            "Roczny limit wpłat na IKZE, osoba prowadząca działalność",
            Decimal("18059.40"),
            Jednostka.ZL,
            Okno(date(2027, 1, 1), date(2027, 12, 31)),
            _PODSTAWY_DZIALALNOSC_2027,
        ),
    ),
}


class _Przepisy:
    """Protokół `Przepisy` tylko dla limitów IKZE używanych przez regułę odliczenia."""

    stan_prawny = date(2027, 1, 1)

    def wartosc(self, klucz: str, dzien: date) -> Wartosc:
        for wartosc in _WARTOSCI.get(klucz, ()):
            if wartosc.okno.zawiera(dzien):
                return wartosc
        raise Odmowa("przepisy.brak_wartosci", f"Nie znamy wartości {klucz} na {dzien}.", "Sprawdź stan prawny.")

    def termin(self, klucz: str, zdarzenie: date, wersja_na: date | None = None) -> Termin:
        raise NotImplementedError("Terminy nie są używane przez regułę odliczenia IKZE.")

    def wartosci(self, klucz: str, okres: object) -> tuple[Wartosc, ...]:
        raise NotImplementedError("Odcinki nie są używane przez regułę odliczenia IKZE.")

    def tabela(self, klucz: str, dzien: date) -> Tabela:
        raise NotImplementedError("Tabele nie są używane przez regułę odliczenia IKZE.")

    def obowiazuje(self, klucz: str, dzien: date) -> Stosowanie:
        raise NotImplementedError("Stosowanie nie jest używane przez regułę odliczenia IKZE.")

    def brzmienie(self, podstawa: Podstawa, dzien: date) -> Brzmienie:
        raise NotImplementedError("Brzmienie nie jest używane przez regułę odliczenia IKZE.")


JDG_SKALA = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
JDG_LINIOWY = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.LINIOWY, vat=StatusVat.CZYNNY)
JDG_RYCZALT = Cechy(
    forma=Forma.JDG, ksiega=Ksiega.EWIDENCJA_RYCZALTU, opodatkowanie=Opodatkowanie.RYCZALT, vat=StatusVat.CZYNNY
)
SPOLKA_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO, ksiega=Ksiega.KSIEGI_RACHUNKOWE, opodatkowanie=Opodatkowanie.CIT, vat=StatusVat.CZYNNY
)
SPOLKA_CYWILNA = Cechy(
    forma=Forma.SPOLKA_CYWILNA, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.U_WSPOLNIKOW, vat=StatusVat.CZYNNY
)

ROK_2026 = date(2026, 12, 31)
ROK_2027 = date(2027, 12, 31)


def _licz(
    wplaty: str,
    *,
    dzien: date = ROK_2026,
    dzialalnosc: bool = True,
    cechy: Cechy = JDG_SKALA,
) -> Obliczenie:
    dane = DaneIkze(wplaty=Decimal(wplaty), prowadzi_dzialalnosc=dzialalnosc)
    return policz(ODLICZENIE_IKZE, dane, cechy=cechy, na_dzien=dzien, przepisy=_Przepisy())


@pytest.mark.parametrize(
    ("dzien", "dzialalnosc", "wplaty", "odliczenie", "ponad_limit"),
    [
        pytest.param(ROK_2026, True, "16955", "16955", "0", id="I01"),
        pytest.param(ROK_2026, True, "16956", "16956", "0", id="I02"),
        pytest.param(ROK_2026, True, "16957", "16956", "1", id="I03"),
        pytest.param(ROK_2026, False, "11305", "11304", "1", id="I04"),
        pytest.param(ROK_2026, True, "17500", "16956", "544", id="I05"),
        pytest.param(ROK_2027, True, "17500", "17500", "0", id="I06"),
        pytest.param(ROK_2027, True, "18060", "18059.40", "0.60", id="I07"),
        pytest.param(ROK_2027, False, "12040", "12039.60", "0.40", id="I08"),
    ],
)
def test_ikze_limit_z_obwieszczenia(
    dzien: date, dzialalnosc: bool, wplaty: str, odliczenie: str, ponad_limit: str
) -> None:
    obliczenie = _licz(wplaty, dzien=dzien, dzialalnosc=dzialalnosc)
    assert obliczenie.kwota("odliczenie").wartosc == Decimal(odliczenie)
    assert obliczenie.kwota("ponad_limit").wartosc == Decimal(ponad_limit)


def test_i09_liniowy_2026_bez_obciecia() -> None:
    # Przykład nie podaje działalności, więc przyjmuje się JDG prowadzącą działalność przez cały rok.
    obliczenie = _licz("5000", cechy=JDG_LINIOWY)
    assert obliczenie.kwota("odliczenie").wartosc == Decimal("5000")
    assert obliczenie.kwota("ponad_limit").wartosc == Decimal("0")


def test_i10_ryczalt_2026_bez_obciecia() -> None:
    # Tak samo jak w I09: działalność przyjęta na cały rok.
    obliczenie = _licz("5000", cechy=JDG_RYCZALT)
    assert obliczenie.kwota("odliczenie").wartosc == Decimal("5000")
    assert obliczenie.kwota("ponad_limit").wartosc == Decimal("0")


def test_i11_wplaty_ujemne_daja_odmowe() -> None:
    with pytest.raises(Odmowa) as blad:
        _licz("-1")
    assert blad.value.kod == "pit.kwota_ujemna"
    assert blad.value.pole == "wplaty"


@pytest.mark.parametrize(
    ("cechy", "podstawa"),
    [
        pytest.param(JDG_SKALA, PIT_26_1_2B, id="skala"),
        pytest.param(JDG_LINIOWY, PIT_30C_2_3, id="liniowy"),
        pytest.param(JDG_RYCZALT, RYCZALT_11_1, id="ryczalt"),
    ],
)
def test_podstawa_odliczenia_zalezy_od_opodatkowania(cechy: Cechy, podstawa: Podstawa) -> None:
    obliczenie = _licz("5000", cechy=cechy)
    assert obliczenie.kwota("odliczenie").przepisy == (podstawa,)


@pytest.mark.parametrize(
    ("cechy", "kod"),
    [
        pytest.param(SPOLKA_ZOO, "pit.podatnik_nie_osoba", id="spolka-zoo"),
        pytest.param(SPOLKA_CYWILNA, "pit.licz_dla_wspolnika", id="spolka-cywilna"),
    ],
)
def test_odliczenie_ikze_bez_pit_dla_spolki_daje_odmowe(cechy: Cechy, kod: str) -> None:
    with pytest.raises(Odmowa) as blad:
        _licz("5000", cechy=cechy)
    assert blad.value.kod == kod
