"""Rachunek: tabela progów, odcinki stóp w okresie, działania na dacie i proporcja. Dane są fikcyjne."""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.silnik import slad
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.podstawa import Podstawa, Tabela, Wartosc, WierszTabeli
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Obliczenie
from przepisy_rachunku import PrzepisyRachunku

JDG_KPIR = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)
_PODSTAWA = Podstawa(eli="DU/2099/2", jednostka="art. 1", cytat="Przepis testowy.")
_OKNO = Okno(date(2026, 1, 1), None)


def _wiersz(
    kod: str, ponad: str | None, do: str | None, stala: str, stawka: str, zmniejszajaca: str
) -> WierszTabeli:
    def kolumna(nazwa: str, wartosc: str, jednostka: Jednostka) -> Wartosc:
        return Wartosc(
            f"test.podatek/{kod}/{nazwa}", f"Kolumna {nazwa}", Decimal(wartosc), jednostka, _OKNO, (_PODSTAWA,)
        )

    return WierszTabeli(
        kod=kod,
        nazwa=f"Próg {kod}",
        ponad=None if ponad is None else Decimal(ponad),
        do=None if do is None else Decimal(do),
        do_wlacznie=True,
        wartosci=(
            kolumna("kwota_stala", stala, Jednostka.ZL),
            kolumna("stawka", stawka, Jednostka.ULAMEK),
            kolumna("kwota_zmniejszajaca", zmniejszajaca, Jednostka.ZL),
        ),
    )


# Skala testowa z wartościami jak w DU/1991/350 art. 27 ust. 1: 12 % do 120 000 zł, potem 32 % od nadwyżki.
_TABELA = Tabela(
    klucz="test.podatek",
    nazwa="Skala podatku testowa",
    jednostka_progu=Jednostka.ZL,
    wiersze=(
        _wiersz("1", None, "120000", "0", "0.12", "3600"),
        _wiersz("2", "120000", None, "10800", "0.32", "0"),
    ),
    okno=_OKNO,
    podstawy=(_PODSTAWA,),
)

_STOPY = (
    Wartosc("test.stopa", "Stopa testowa", Decimal("0.10"), Jednostka.ULAMEK,
            Okno(date(2027, 1, 1), date(2027, 6, 30)), (_PODSTAWA,)),
    Wartosc("test.stopa", "Stopa testowa", Decimal("0.08"), Jednostka.ULAMEK,
            Okno(date(2027, 7, 1), None), (_PODSTAWA,)),
)


class PrzepisyPodatku(PrzepisyRachunku):
    """Tabela `test.podatek` z dwoma progami. Reszta odczytu idzie do `PrzepisyRachunku`."""

    def tabela(self, klucz: str, dzien: date) -> Tabela:
        return _TABELA if klucz == "test.podatek" else super().tabela(klucz, dzien)


class PrzepisyStopy(PrzepisyRachunku):
    """Stopa `test.stopa` zmienia się 1.07.2027. Reszta odczytu idzie do `PrzepisyRachunku`."""

    def wartosci(self, klucz: str, okres: Okres) -> tuple[Wartosc, ...]:
        if klucz != "test.stopa":
            return super().wartosci(klucz, okres)
        return tuple(wersja for wersja in _STOPY if okres.przytnij(wersja.okno) is not None)


def _podatek(r: Rachunek, podstawa: Decimal) -> Obliczenie:
    dochod = r.dana("podstawa", "Podstawa opodatkowania", podstawa, Jednostka.ZL)
    wiersz = r.wiersz_tabeli("test.podatek", kwota=dochod)
    prog = r.tabela("test.podatek").dla_kwoty(podstawa).ponad or Decimal(0)
    nadwyzka = r.roznica(
        "nadwyzka", "Nadwyżka ponad próg", dochod, r.dana("prog", "Próg wiersza", prog, Jednostka.ZL)
    )
    surowy = r.iloczyn("podatek_od_nadwyzki", "Podatek od nadwyżki", nadwyzka, wiersz.kwota("stawka"))
    stala = wiersz.kwota("kwota_stala")
    zmniejszajaca = wiersz.kwota("kwota_zmniejszajaca")
    przed_zmniejszeniem = r.suma("podatek_przed_zmniejszeniem", "Podatek przed zmniejszeniem", stala, surowy)
    netto = r.roznica("podatek_netto", "Podatek po zmniejszeniu", przed_zmniejszeniem, zmniejszajaca)
    zero = r.zero("zero", "Zero", "brak podatku ujemnego", ())
    return r.wynik(r.wieksza("podatek", "Podatek nie mniej niż zero", netto, zero))


@pytest.mark.parametrize(
    ("podstawa", "kod", "podatek"),
    [("20000", "1", "0"), ("120000", "1", "10800"), ("150000", "2", "20400")],
)
def test_przyjecie_2_skala_z_tabela(podstawa: str, kod: str, podatek: str) -> None:
    r = Rachunek(JDG_KPIR, date(2027, 2, 1), PrzepisyPodatku(), "test:skala", policz)

    obliczenie = _podatek(r, Decimal(podstawa))

    assert obliczenie.ustalenie("test.podatek/" + kod + "/wiersz").wartosc == kod
    assert obliczenie.kwota("podatek").wartosc == Decimal(podatek)


def test_przyjecie_3_wartosc_zmienia_sie_w_okresie() -> None:
    r = Rachunek(JDG_KPIR, date(2027, 6, 21), PrzepisyStopy(), "test:odcinki", policz)
    dochod = r.dana("dochod", "Dochód", Decimal("1000"), Jednostka.ZL)
    dzielnik = r.dana("dzielnik", "Dni w roku", Decimal("365"), Jednostka.DNI)

    odcinki = r.odcinki("test.stopa", Okres(date(2027, 6, 21), date(2027, 7, 10)))

    assert [odcinek.wartosc.klucz for odcinek in odcinki] == ["test.stopa@2027-06-21", "test.stopa@2027-07-01"]
    czesci = []
    for indeks, odcinek in enumerate(odcinki):
        dni = r.dni(f"dni_{indeks}", "Dni odcinka", odcinek.okres)
        assert dni.wartosc == Decimal("10")
        surowe = r.iloczyn(f"odsetki_{indeks}", "Odsetki odcinka", dochod, odcinek.wartosc, dni)
        w_roku = r.iloraz(f"odsetki_w_roku_{indeks}", "Odsetki w skali roku", surowe, dzielnik)
        czesci.append(
            r.zaokraglij(
                f"odsetki_grosze_{indeks}", "Odsetki do groszy", w_roku, Zaokraglenie.GROSZ_OD_POLOWY, ()
            )
        )

    assert [czesc.wartosc for czesc in czesci] == [Decimal("2.74"), Decimal("2.19")]
    assert r.suma("razem", "Razem", *czesci).wartosc == Decimal("4.93")


def _zaliczka(dzien: date) -> Obliczenie:
    r = Rachunek(JDG_KPIR, dzien, PrzepisyRachunku(), "test:zaliczka", policz)
    dochod = r.dana("dochod", "Dochód miesiąca", Decimal("10000"), Jednostka.ZL)
    stawka = r.przepis("test.stawka_zaliczki")
    return r.wynik(r.iloczyn("podatek", "Zaliczka miesiąca", dochod, stawka))


def test_przyjecie_6_dwanascie_miesiecy_i_wezel_raz_w_json() -> None:
    miesiace = [_zaliczka(date(2027, miesiac, 1)) for miesiac in range(1, 13)]
    assert all(miesiac.kwota("podatek").wartosc == Decimal("1900") for miesiac in miesiace)

    r = Rachunek(JDG_KPIR, date(2027, 12, 1), PrzepisyRachunku(), "test:rok", policz)
    zaliczki = tuple(
        r.z_obliczenia(f"zaliczka_{miesiac:02d}", f"Zaliczka za miesiąc {miesiac}", obliczenie, "podatek")
        for miesiac, obliczenie in enumerate(miesiace, start=1)
    )
    grudzien = r.wynik(r.suma("rok", "Zaliczki w roku", *zaliczki))
    assert grudzien.kwota("rok").wartosc == Decimal("22800")

    tekst = slad.do_json(grudzien)
    klucze = [wezel["klucz"] for wezel in json.loads(tekst)["wezly"]]
    assert klucze.count("zaliczka_01") == 1
    assert klucze.count("podatek") == 1
    assert slad.do_json(slad.z_json(tekst)) == tekst
    assert slad.z_json(tekst) == grudzien


def test_przyjecie_9_dzialania_na_dacie() -> None:
    r = Rachunek(JDG_KPIR, date(2021, 6, 10), PrzepisyRachunku(), "test:daty", policz)

    assert r.koniec_roku("koniec_roku_2021", "Koniec roku", date(2021, 6, 10), ()) == date(2021, 12, 31)
    assert r.koniec_miesiaca("koniec_miesiaca_2021", "Koniec miesiąca", date(2021, 6, 10), ()) == date(2021, 6, 30)
    assert r.poczatek_nastepnego_miesiaca(
        "poczatek_2021", "Początek następnego miesiąca", date(2021, 6, 10), ()
    ) == date(2021, 7, 1)
    assert r.koniec_miesiaca("koniec_miesiaca_2028", "Koniec miesiąca", date(2028, 2, 10), ()) == date(2028, 2, 29)
    assert r.poczatek_nastepnego_miesiaca(
        "poczatek_2022", "Początek następnego miesiąca", date(2021, 12, 31), ()
    ) == date(2022, 1, 1)


def test_przesun_i_porownanie_dat() -> None:
    r = Rachunek(JDG_KPIR, date(2021, 6, 10), PrzepisyRachunku(), "test:przesun", policz)

    dni = r.dana("dni", "Dwadzieścia dni", Decimal("20"), Jednostka.DNI)
    miesiac = r.dana("miesiac", "Jeden miesiąc", Decimal("1"), Jednostka.MIESIACE)
    assert r.przesun("przesuniecie_dni", "Przesunięcie o dni", date(2021, 6, 10), dni, ()) == date(2021, 6, 30)
    assert r.przesun("przesuniecie_miesiac", "Przesunięcie o miesiąc", date(2027, 1, 31), miesiac, ()) == date(
        2027, 2, 28
    )
    assert r.porownaj_dni("przed_koncem", "Przed końcem roku", date(2021, 6, 10), Relacja.MNIEJSZE, date(2021, 12, 31))


def test_przyjecie_10_proporcja_mnozy_przed_dzieleniem() -> None:
    r = Rachunek(JDG_KPIR, date(2027, 2, 1), PrzepisyRachunku(), "test:proporcja", policz)
    kwota = r.dana("kwota", "Kwota", Decimal("0.03"), Jednostka.ZL)
    czesc = r.dana("czesc", "Część", Decimal("5"), Jednostka.ZL)
    calosc = r.dana("calosc", "Całość", Decimal("6"), Jednostka.ZL)

    wynik = r.proporcja("proporcja", "Proporcja", kwota, czesc, calosc)
    assert wynik.wartosc == Decimal("0.025")

    zaokraglony = r.zaokraglij("proporcja_grosze", "Proporcja do groszy", wynik, Zaokraglenie.GROSZ_OD_POLOWY, ())
    assert zaokraglony.wartosc == Decimal("0.03")
