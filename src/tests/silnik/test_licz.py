"""Liczenie reguły: zwolnienie z pełnym śladem, zaliczka narastająca wspólnika, odmowa po porównaniu."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import TYPE_CHECKING

import pytest

from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.licz import policz, przebieg
from eliczydlo.silnik.odmowa import Odmowa, OpisOdmowy
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Relacja
from eliczydlo.silnik.wybor import Gdy, Podmiot, Wiersz, Wybor
from przepisy_rachunku import PrzepisyRachunku

if TYPE_CHECKING:
    from collections.abc import Callable

    from eliczydlo.silnik.rachunek import Rachunek
    from eliczydlo.silnik.slad import Obliczenie

OD = date(2026, 1, 1)
PODSTAWA = Podstawa(eli="DU/2099/1", jednostka="art. 1")
WSPOLNIK = Cechy(Forma.SPOLKA_CYWILNA, Ksiega.KPIR, Opodatkowanie.LINIOWY, StatusVat.CZYNNY)
ZL = Jednostka.ZL


def _wybor[D](regula: Callable[[Rachunek, D], Obliczenie], klucz: str) -> Wybor[D]:
    wiersz = Wiersz(Gdy(), regula, Okno(OD, None))
    return Wybor(klucz=klucz, od=OD, wiersze=(wiersz,), dotyczy=(Podmiot.WSPOLNIK,))


def _zwolnienie(r: Rachunek, wartosc: Decimal) -> Obliczenie:
    kwota = r.dana("wartosc", "Wartość rzeczy", wartosc, ZL)
    podstawa = r.zaokraglij("podstawa", "Podstawa", kwota, Zaokraglenie.ZLOTY_OD_50_GR, (PODSTAWA,))
    prog = r.przepis("test.prog")
    if r.porownaj("zwolnienie", "Podstawa mieści się w zwolnieniu", podstawa, Relacja.NIE_WIEKSZE, prog, (PODSTAWA,)):
        return r.wynik(r.zero("podatek", "Podatek", "sprzedaż zwolniona", (PODSTAWA,), (podstawa, prog)))
    stawka = r.dana("stawka", "Stawka", Decimal("0.19"), Jednostka.ULAMEK)
    return r.wynik(r.iloczyn("podatek", "Podatek", podstawa, stawka, przepisy=(PODSTAWA,)))


def test_zwolnienie_nie_gubi_sladu() -> None:
    wybor = _wybor(_zwolnienie, "test.zwolnienie")
    przepisy = PrzepisyRachunku()
    obliczenie = policz(wybor, Decimal("3000.49"), cechy=WSPOLNIK, na_dzien=date(2026, 11, 3), przepisy=przepisy)
    podstawa = obliczenie.kwota("podstawa")
    prog = obliczenie.kwota("test.prog")
    podatek = obliczenie.kwota("podatek")
    zwolnienie = obliczenie.ustalenie("zwolnienie")
    assert podstawa.wartosc == Decimal("3000")
    assert prog.wartosc == Decimal("3000")
    assert podatek.wartosc == 0
    assert podatek.skladniki == (podstawa, prog)
    assert zwolnienie.wartosc is True
    assert zwolnienie.skladniki == (podstawa, prog)
    assert obliczenie.wyniki == ("podatek",)


@dataclass(frozen=True, slots=True)
class _Zaliczka:
    przychod: Decimal
    koszty: Decimal
    skladki: Decimal
    ulga: Decimal
    wczesniejsze: tuple[Decimal, ...]


def _zaliczka(r: Rachunek, d: _Zaliczka) -> Obliczenie:
    przychod = r.dana("przychod", "Przychód od początku roku", d.przychod, ZL)
    koszty = r.dana("koszty", "Koszty od początku roku", d.koszty, ZL)
    dochod_spolki = r.roznica("dochod_spolki", "Dochód spółki", przychod, koszty, przepisy=(PODSTAWA,))
    # Udział 1/2 zapisany jak w przykładzie: razy 1, przez 2.
    licznik = r.dana("licznik", "Licznik", Decimal(1), Jednostka.SZTUKI)
    z_udzialem = r.iloczyn("z_udzialem", "Dochód razy licznik", dochod_spolki, licznik)
    mianownik = r.dana("mianownik", "Mianownik", Decimal(2), Jednostka.SZTUKI)
    dochod = r.iloraz("dochod_wspolnika", "Dochód wspólnika", z_udzialem, mianownik)
    po_odliczeniach = r.roznica(
        "po_odliczeniach",
        "Dochód po odliczeniach",
        dochod,
        r.dana("skladki", "Składki", d.skladki, ZL),
        r.dana("ulga", "Ulga", d.ulga, ZL),
        przepisy=(PODSTAWA,),
    )
    podstawa = r.zaokraglij("podstawa", "Podstawa", po_odliczeniach, Zaokraglenie.ZLOTY_OD_50_GR, (PODSTAWA,))
    podatek = r.iloczyn("podatek", "Podatek od początku roku", podstawa, r.przepis("test.stawka_zaliczki"))
    wczesniej = r.suma(
        "wczesniej",
        "Zaliczki z poprzednich okresów",
        *(r.dana(f"wczesniejsza.{i}", "Zaliczka", kwota, ZL) for i, kwota in enumerate(d.wczesniejsze)),
    )
    zaliczka = r.roznica("zaliczka", "Zaliczka", podatek, wczesniej, przepisy=(PODSTAWA,))
    r.termin("test.termin_zaliczki", r.dzien)
    return r.wynik(zaliczka)


def test_zaliczka_narastajaca_wspolnika_jak_w_tabeli() -> None:
    wybor = _wybor(_zaliczka, "test.zaliczka")
    przepisy = PrzepisyRachunku()

    dane = _Zaliczka(Decimal("100000"), Decimal("50000"), Decimal("1500.20"), Decimal("1000"), ())
    styczen = policz(wybor, dane, cechy=WSPOLNIK, na_dzien=date(2027, 1, 31), przepisy=przepisy)
    assert styczen.kwota("dochod_wspolnika").wartosc == Decimal("25000")
    assert styczen.kwota("po_odliczeniach").wartosc == Decimal("22499.80")
    assert styczen.kwota("podstawa").wartosc == Decimal("22500")
    assert styczen.kwota("wczesniej").wartosc == 0
    assert styczen.kwota("podatek").wartosc == Decimal("4275")
    assert styczen.kwota("zaliczka").wartosc == Decimal("4275")
    assert styczen.termin("test.termin_zaliczki").dzien == date(2027, 2, 22)

    dane = _Zaliczka(Decimal("200000"), Decimal("80000"), Decimal("3000.40"), Decimal("2000"), (Decimal("4275"),))
    luty = policz(wybor, dane, cechy=WSPOLNIK, na_dzien=date(2027, 2, 28), przepisy=przepisy)
    assert luty.kwota("dochod_wspolnika").wartosc == Decimal("60000")
    assert luty.kwota("po_odliczeniach").wartosc == Decimal("54999.60")
    assert luty.kwota("podstawa").wartosc == Decimal("55000")
    assert luty.kwota("podatek").wartosc == Decimal("10450")
    assert luty.kwota("zaliczka").wartosc == Decimal("6175")
    assert luty.termin("test.termin_zaliczki").dzien == date(2027, 3, 22)


def _limit(r: Rachunek, dochod: Decimal) -> Obliczenie:
    prog = r.dana("prog", "Limit", Decimal("3000"), ZL)
    kwota = r.dana("dochod", "Dochód", dochod, ZL)
    r.porownaj("limit", "Dochód mieści się w limicie", kwota, Relacja.NIE_WIEKSZE, prog, (PODSTAWA,))
    raise Odmowa("test.limit", "Dochód przekracza limit.", "Zmniejsz dochód albo sprawdź dane.", przepisy=(PODSTAWA,))


def test_przebieg_odmowy_po_porownaniu_oddaje_ustalenie_i_opis() -> None:
    wybor = _wybor(_limit, "test.limit")

    wynik = przebieg(wybor, Decimal("3001"), cechy=WSPOLNIK, na_dzien=date(2026, 6, 1), przepisy=PrzepisyRachunku())

    assert wynik.wiersz == 1
    assert wynik.obliczenie is None
    assert wynik.odmowa == OpisOdmowy(
        kod="test.limit",
        komunikat="Dochód przekracza limit.",
        co_dalej="Zmniejsz dochód albo sprawdź dane.",
        pole=None,
        przepisy=(PODSTAWA,),
    )
    assert tuple(kwota.klucz for kwota in wynik.kwoty) == ("prog", "dochod")
    assert [(u.klucz, u.wartosc) for u in wynik.ustalenia] == [("limit", False)]

    with pytest.raises(Odmowa, match="przekracza limit"):
        policz(wybor, Decimal("3001"), cechy=WSPOLNIK, na_dzien=date(2026, 6, 1), przepisy=PrzepisyRachunku())
