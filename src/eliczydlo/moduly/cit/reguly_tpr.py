"""Reguły informacji o cenach transferowych: czy się ją składa, termin, zakres i wielkość firmy.

Spółka z o.o. liczy się z przepisów CIT, a JDG i spółka cywilna z przepisów PIT. Zakres transakcji zwolnionych
i zakres pozostałych liczy się osobno, bo transakcje zwolnione trafiają do węższej informacji.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from eliczydlo.moduly.cit.dane_tpr import DaneTpr, ZakresTpr
from eliczydlo.moduly.cit.podstawy import (
    CIT_11T_1,
    CIT_11T_2,
    CIT_11T_2_7,
    CIT_11T_2C,
    CIT_11T_2D,
    CIT_11T_4,
    PIT_23ZF_1,
    PIT_23ZF_2,
    PIT_23ZF_2_7,
    PIT_23ZF_2C,
    PIT_23ZF_2D,
    PIT_23ZF_3,
    PIT_23ZF_4,
)
from eliczydlo.silnik.firma import Forma, Opodatkowanie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

# Tabele od 1.04.2026, jak przy dokumentacji, bo od tej daty program zna brzmienie przepisów dla JDG i spółki cywilnej.
OD = date(2026, 4, 1)
OKNO = Okno(OD, None)

KLUCZ_TERMINU_CIT = "cit.tpr_termin"
KLUCZ_TERMINU_PIT = "cit.tpr_termin_pit"
# Nazwa, pod którą termin wyniku czyta usługa, także przy zobowiązaniu. Przepis ma inny klucz, więc to osobna nazwa.
KLUCZ_WYNIKU_TERMINU = "termin_tpr"
# Okres od roku 2026. Rok rozpoczęty wcześniej liczy się według dawnego brzmienia.
KLUCZ_ZAKRES_UPROSZCZONY = "cit.tpr_zakres_uproszczony"

KODY_ODMOW: tuple[str, ...] = (
    "cit.tpr_brak_wielkosci",
    "cit.tpr_zlozenie_obce",
    "cit.tpr_rok_nie_konczy_sie",
)


@dataclass(frozen=True, slots=True)
class _Zestaw:
    # Klucz terminu i podstawy ustępów jednej ustawy. CIT i PIT różnią się tylko tym.
    termin: str
    skladana: tuple[Podstawa, ...]
    zwolnione: tuple[Podstawa, ...]
    pelny: tuple[Podstawa, ...]
    bez_finansowych: tuple[Podstawa, ...]
    oswiadczenie: tuple[Podstawa, ...]


_ZESTAW_CIT = _Zestaw(
    termin=KLUCZ_TERMINU_CIT,
    skladana=(CIT_11T_1,),
    zwolnione=(CIT_11T_4,),
    pelny=(CIT_11T_2,),
    bez_finansowych=(CIT_11T_2C, CIT_11T_2D),
    oswiadczenie=(CIT_11T_2_7,),
)

_ZESTAW_PIT = _Zestaw(
    termin=KLUCZ_TERMINU_PIT,
    skladana=(PIT_23ZF_1, PIT_23ZF_3),
    zwolnione=(PIT_23ZF_4,),
    pelny=(PIT_23ZF_2,),
    bez_finansowych=(PIT_23ZF_2C, PIT_23ZF_2D),
    oswiadczenie=(PIT_23ZF_2_7,),
)


def _zakres_pozostalych(d: DaneTpr, uproszczony: bool, z: _Zestaw) -> ZakresTpr:
    # Przed 2026 r. informacja o pozostałych transakcjach jest pełna niezależnie od wielkości firmy.
    if not uproszczony:
        return ZakresTpr.PELNY
    if d.mikro_lub_maly is None:
        raise Odmowa(
            "cit.tpr_brak_wielkosci",
            "Nie wiadomo, czy firma była mikro- albo małym przedsiębiorcą.",
            "Podaj wielkość firmy w ostatnim roku podatkowym.",
            pole="mikro_lub_maly",
            przepisy=z.bez_finansowych,
        )
    return ZakresTpr.BEZ_INFORMACJI_FINANSOWYCH if d.mikro_lub_maly else ZakresTpr.PELNY


def _informacja(r: Rachunek, d: DaneTpr, z: _Zestaw) -> Obliczenie:
    skladana = d.obowiazek_dokumentacji or d.transakcje_zwolnione
    r.ustal(
        "skladana",
        "Informacja o cenach transferowych jest składana",
        skladana,
        "Informację składa się." if skladana else "Informacji nie składa się.",
        z.skladana,
    )
    if not skladana:
        return r.wynik()
    # Termin liczy się od końca roku, bo od tego dnia odlicza się jedenaście miesięcy.
    r.termin(z.termin, d.koniec_roku, jako=KLUCZ_WYNIKU_TERMINU)
    uproszczony = r.obowiazuje(KLUCZ_ZAKRES_UPROSZCZONY, d.poczatek_roku, jako="zakres_uproszczony")
    if d.transakcje_zwolnione:
        r.ustal(
            "zakres_zwolnionych",
            "Zakres transakcji zwolnionych z dokumentacji",
            ZakresTpr.TYLKO_TRANSAKCJE.value,
            "Dla transakcji zwolnionych informacja obejmuje tylko transakcje.",
            z.zwolnione,
        )
    if d.obowiazek_dokumentacji:
        zakres = _zakres_pozostalych(d, uproszczony, z)
        r.ustal(
            "zakres_pozostalych",
            "Zakres pozostałych transakcji",
            zakres.value,
            "Zakres informacji dla pozostałych transakcji.",
            z.bez_finansowych if zakres is ZakresTpr.BEZ_INFORMACJI_FINANSOWYCH else z.pelny,
        )
    # Oświadczenie o cenach było w dawnym brzmieniu i nie występuje od roku 2026.
    oswiadczenie = d.obowiazek_dokumentacji and not uproszczony
    r.ustal(
        "oswiadczenie_o_cenach",
        "Informacja zawiera oświadczenie o cenach",
        oswiadczenie,
        "Informacja zawiera oświadczenie." if oswiadczenie else "Informacja nie zawiera oświadczenia.",
        z.oswiadczenie,
    )
    return r.wynik()


def informacja_tpr_cit(r: Rachunek, d: DaneTpr) -> Obliczenie:
    return _informacja(r, d, _ZESTAW_CIT)


def informacja_tpr_pit(r: Rachunek, d: DaneTpr) -> Obliczenie:
    return _informacja(r, d, _ZESTAW_PIT)


# Spółka z o.o. ma oba opodatkowania CIT, a JDG i spółka cywilna wszystkie swoje księgi i formy opodatkowania.
# Wiersze obejmują wszystkie cechy z `DOPUSZCZALNE`, więc żaden `Brak` nie jest potrzebny.
WYBOR_INFORMACJI_TPR: Wybor[DaneTpr] = Wybor(
    "cit.informacja_tpr",
    OD,
    (
        Wiersz(
            gdy=Gdy(forma=(Forma.SPOLKA_ZOO,), opodatkowanie=(Opodatkowanie.CIT, Opodatkowanie.CIT_ESTONSKI)),
            regula=informacja_tpr_cit,
            okno=OKNO,
        ),
        Wiersz(gdy=Gdy(forma=(Forma.JDG, Forma.SPOLKA_CYWILNA)), regula=informacja_tpr_pit, okno=OKNO),
    ),
)
