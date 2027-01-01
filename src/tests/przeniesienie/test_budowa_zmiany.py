"""Zmiany w liczeniu w raporcie przeniesienia: tylko okresy pasujące do cech firmy.

Moduły próbne mają kontrolę liczenia. Jeden pasuje do cech JDG, drugi do spółki z o.o. Firma ma
JDG w 2026 roku i spółkę od 2027 roku. Wartości oczekiwane są wpisane ręcznie, a nie liczone
przez `_zmiany`.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import cast

from eliczydlo.przeniesienie import budowa
from eliczydlo.przeniesienie.gotowosc import Gotowosc
from eliczydlo.przeniesienie.liczenie import KontrolaLiczenia, WynikOkresu, ZmianaLiczenia
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, Opodatkowanie, OkresCech, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.wybor import Gdy

OKRES_2026 = Okres(od=date(2026, 1, 1), do=date(2026, 12, 31))
OKRES_2027 = Okres(od=date(2027, 1, 1), do=date(2027, 12, 31))
FIRMA = Firma(
    id="F-TEST",
    nazwa="Firma próbna",
    okresy=(
        OkresCech(
            okno=Okno(od=date(2026, 1, 1), do=date(2026, 12, 31)),
            cechy=Cechy(
                forma=Forma.JDG,
                ksiega=Ksiega.KPIR,
                opodatkowanie=Opodatkowanie.LINIOWY,
                vat=StatusVat.CZYNNY,
            ),
        ),
        OkresCech(
            okno=Okno(od=date(2027, 1, 1), do=None),
            cechy=Cechy(
                forma=Forma.SPOLKA_ZOO,
                ksiega=Ksiega.KSIEGI_RACHUNKOWE,
                opodatkowanie=Opodatkowanie.CIT,
                vat=StatusVat.CZYNNY,
            ),
        ),
    ),
)
KONTEKST = cast(Kontekst, object())


def _wynik(okres: Okres, policzona: str) -> WynikOkresu:
    return WynikOkresu(
        okres=okres,
        zapisana=None,
        policzona=Decimal(policzona),
        odmowa=None,
        skutek_w_otwartym=None,
    )


def test_modul_z_pasujaca_cecha_daje_tylko_okres_jdg() -> None:
    wynik_2026 = _wynik(OKRES_2026, "1500.00")
    kontrola = KontrolaLiczenia(
        pole="pit",
        funkcja=lambda _k: (wynik_2026, _wynik(OKRES_2027, "0.00")),
    )

    zmiany = budowa._zmiany(
        FIRMA,
        KONTEKST,
        ("modul_jdg",),
        {"modul_jdg": (kontrola,)},
        gotowe=(Gotowosc(modul="modul_jdg", gdy=Gdy(forma=(Forma.JDG,))),),
    )

    # Okres 2027 ma spółkę, więc wynik dla JDG się go nie trzyma.
    assert zmiany == (ZmianaLiczenia(modul="modul_jdg", pole="pit", wyniki=(wynik_2026,)),)


def test_modul_z_niepasujaca_cecha_nie_jest_wolany() -> None:
    wolania: list[str] = []

    def kontrola_spolki(_k: Kontekst) -> tuple[WynikOkresu, ...]:
        wolania.append("spolka")
        return (_wynik(OKRES_2027, "2760.00"),)

    zmiany = budowa._zmiany(
        FIRMA,
        KONTEKST,
        ("modul_cywilna",),
        {"modul_cywilna": (KontrolaLiczenia(pole="ksiegi", funkcja=kontrola_spolki),)},
        gotowe=(Gotowosc(modul="modul_cywilna", gdy=Gdy(forma=(Forma.SPOLKA_CYWILNA,))),),
    )

    # Firma nie ma spółki cywilnej w żadnym okresie, więc funkcja kontroli nie jest w ogóle wywoływana.
    assert zmiany == ()
    assert wolania == []


def test_modul_spolki_zoo_pokazuje_okres_2027() -> None:
    wynik_2027 = _wynik(OKRES_2027, "2760.00")
    kontrola = KontrolaLiczenia(
        pole="ksiegi",
        funkcja=lambda _k: (_wynik(OKRES_2026, "1500.00"), wynik_2027),
    )

    zmiany = budowa._zmiany(
        FIRMA,
        KONTEKST,
        ("modul_zoo",),
        {"modul_zoo": (kontrola,)},
        gotowe=(Gotowosc(modul="modul_zoo", gdy=Gdy(forma=(Forma.SPOLKA_ZOO,))),),
    )

    assert zmiany == (ZmianaLiczenia(modul="modul_zoo", pole="ksiegi", wyniki=(wynik_2027,)),)


def test_modul_bez_kontroli_nie_daje_zmian() -> None:
    zmiany = budowa._zmiany(
        FIRMA,
        KONTEKST,
        ("modul_bez_kontroli",),
        {"modul_bez_kontroli": ()},
        gotowe=(Gotowosc(modul="modul_bez_kontroli", gdy=Gdy(forma=(Forma.JDG,))),),
    )

    assert zmiany == ()

