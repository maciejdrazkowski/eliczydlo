"""Reguły ewidencji przebiegu pojazdu: ewidencja do VAT, pojazd specjalny i ewidencja kilometrówki.

Ewidencja przebiegu jest potrzebna firmie czynnej na VAT i nie jest potrzebna firmie zwolnionej. Pojazd specjalny
z § 2 rozporządzenia nie wymaga ewidencji, a kilometrówka jest kosztem tylko z ewidencją potwierdzoną co miesiąc.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import assert_never

from eliczydlo.moduly.kpir.dane_pojazd import (
    DaneKilometrowki,
    DanePrzebiegu,
    PojazdSpecjalny,
    PrzeznaczeniePojazdu,
    Przejazd,
)
from eliczydlo.moduly.kpir.podstawy import (
    PIT_23_5,
    PIT_23_7,
    ROZP_709_2,
    ROZP_709_2_1,
    ROZP_709_2_2,
    ROZP_709_2_3,
    VAT_86A_5_2B,
    VAT_86A_7,
    VAT_86A_8,
)
from eliczydlo.moduly.kpir.reguly_srodki_wspolne import koszty_pit
from eliczydlo.silnik.firma import StatusVat
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Stan, Wiersz, Wybor

OD_PRZEBIEGU = date(2014, 4, 1)
OD_POJAZDU_SPECJALNEGO = date(2014, 6, 1)
# Kilometrówka według przepisów obowiązujących od początku reguł programu (domyślny początek KPiR).
OD_KILOMETROWKI = date(2024, 2, 9)

KODY_ODMOW: tuple[str, ...] = (
    "kpir.brak_numeru_pojazdu",
    "kpir.brak_stanu_licznika",
    "kpir.licznik_cofniety",
)


def _wpis_pelny(przejazd: Przejazd) -> bool:
    # Udostępnienie pojazdu ma stan licznika na wydanie i zwrot, zwykły przejazd ma trasę i osobę.
    if przejazd.udostepnienie:
        return przejazd.licznik_wydania is not None and przejazd.licznik_zwrotu is not None
    return all(tekst.strip() for tekst in (przejazd.skad, przejazd.dokad, przejazd.osoba))


def _numery_rosnace(przejazdy: tuple[Przejazd, ...]) -> bool:
    # Luka po cofniętym wpisie jest dozwolona, bo numer cofniętego wpisu zostaje w ewidencji.
    return all(poprzedni.nr < nastepny.nr for poprzedni, nastepny in zip(przejazdy, przejazdy[1:], strict=False))


def ewidencja_przebiegu(r: Rachunek, d: DanePrzebiegu) -> Obliczenie:
    if d.nr_rejestracyjny is None or not d.nr_rejestracyjny.strip():
        raise Odmowa(
            "kpir.brak_numeru_pojazdu",
            "Pojazd nie ma numeru rejestracyjnego.",
            "Uzupełnij go w kartotece pojazdu.",
            pole="nr_rejestracyjny",
            przepisy=(VAT_86A_7,),
        )
    if d.licznik_poczatek is None:
        raise Odmowa(
            "kpir.brak_stanu_licznika",
            "Brakuje stanu licznika na początek albo koniec okresu.",
            "Wpisz stan licznika.",
            pole="licznik_poczatek",
            przepisy=(VAT_86A_7,),
        )
    if d.licznik_koniec is None:
        raise Odmowa(
            "kpir.brak_stanu_licznika",
            "Brakuje stanu licznika na początek albo koniec okresu.",
            "Wpisz stan licznika.",
            pole="licznik_koniec",
            przepisy=(VAT_86A_7,),
        )
    if d.licznik_koniec < d.licznik_poczatek:
        raise Odmowa(
            "kpir.licznik_cofniety",
            "Stan końcowy licznika jest mniejszy niż początkowy.",
            "Popraw stan licznika.",
            pole="licznik_koniec",
            przepisy=(VAT_86A_7,),
        )

    poczatek = r.dana(
        "licznik_poczatek", "Stan licznika na początek okresu", Decimal(d.licznik_poczatek), Jednostka.KILOMETRY,
    )
    koniec = r.dana(
        "licznik_koniec", "Stan licznika na koniec okresu", Decimal(d.licznik_koniec), Jednostka.KILOMETRY,
    )
    km_licznik = r.roznica("km_licznik", "Przebieg wg licznika", koniec, poczatek, przepisy=(VAT_86A_7,))
    # Klucz z numerem pozycji, a nie z numerem wpisu, bo numer może się powtórzyć między oknami.
    wpisy = tuple(
        r.dana(f"wpis.{indeks}", f"Kilometry wpisu {indeks}", Decimal(przejazd.km), Jednostka.KILOMETRY)
        for indeks, przejazd in enumerate(d.przejazdy, start=1)
    )
    km_wpisy = r.suma(
        "km_wpisy", "Suma kilometrów z wpisów", *wpisy, przepisy=(VAT_86A_7,), jednostka=Jednostka.KILOMETRY,
    )

    zgodne = r.porownaj(
        "kilometry_zgodne", "Suma wpisów równa przebiegowi z licznika", km_licznik, Relacja.ROWNE, km_wpisy,
        (VAT_86A_7,),
    )
    rosnace = _numery_rosnace(d.przejazdy)
    r.ustal("numery_rosnace", "Numery wpisów rosną bez powtórzeń", rosnace,
            "Luka po cofniętym wpisie jest dozwolona i pokazana.", (VAT_86A_7,))
    pelne = all(_wpis_pelny(przejazd) for przejazd in d.przejazdy)
    r.ustal("wpisy_pelne", "Wpisy mają wymagane dane", pelne,
            "Udostępnienie wymaga obu liczników, zwykły przejazd trasy i osoby.", (VAT_86A_7, VAT_86A_8))
    # Potwierdzenie jest wymagane, gdy jechał ktoś inny niż podatnik.
    potwierdzona = d.potwierdzono is not None or all(przejazd.podatnik for przejazd in d.przejazdy)
    r.ustal("potwierdzona", "Ewidencja potwierdzona przez podatnika", potwierdzona,
            "Potwierdzenie jest wymagane, gdy jechał ktoś inny niż podatnik.", (VAT_86A_7,))
    kompletna = zgodne and rosnace and pelne and potwierdzona
    r.ustal("kompletna", "Ewidencja przebiegu kompletna", kompletna,
            "Wszystkie warunki ewidencji z art. 86a ust. 7 są spełnione.", (VAT_86A_7,))
    return r.wynik(km_licznik, km_wpisy)


def _przepis_przeznaczenia(przeznaczenie: PrzeznaczeniePojazdu) -> Podstawa:
    match przeznaczenie:
        case PrzeznaczeniePojazdu.POMOC_DROGOWA:
            return ROZP_709_2_1
        case PrzeznaczeniePojazdu.POGRZEBOWY:
            return ROZP_709_2_2
        case PrzeznaczeniePojazdu.BANKOWOZ_A_B:
            return ROZP_709_2_3
        case PrzeznaczeniePojazdu.INNE:
            return ROZP_709_2
        case _:
            assert_never(przeznaczenie)


def pojazd_specjalny(r: Rachunek, d: PojazdSpecjalny) -> Obliczenie:
    przepis = _przepis_przeznaczenia(d.przeznaczenie)
    objete = d.przeznaczenie is not PrzeznaczeniePojazdu.INNE
    r.ustal("przeznaczenie", "Przeznaczenie objęte wyjątkiem z § 2", objete,
            "Inne pojazdy specjalne nie są objęte wyjątkiem.", (ROZP_709_2,))
    dokument = d.dokument_pojazdu_specjalnego
    r.ustal("dokument", "Dokument pojazdu specjalnego", dokument,
            "Dokument wydany zgodnie z przepisami o ruchu drogowym.", (przepis,))
    warunki = d.warunki_odrebne
    r.ustal("warunki", "Warunki odrębne dla przeznaczenia", warunki,
            "Odrębne przepisy określają warunki dla tego przeznaczenia.", (przepis,))
    przedmiot_wymagany = d.przeznaczenie in (PrzeznaczeniePojazdu.POGRZEBOWY, PrzeznaczeniePojazdu.BANKOWOZ_A_B)
    przedmiot = d.przedmiot_dzialalnosci
    if przedmiot_wymagany:
        r.ustal("przedmiot", "Przedmiot działalności zgodny z przeznaczeniem", przedmiot,
                "Dla tego przeznaczenia liczy się przedmiot działalności.", (przepis,))
    bez_ewidencji = objete and dokument and warunki and (przedmiot or not przedmiot_wymagany)
    # Wynik dotyczy samej ewidencji, a nie prawa do odliczenia 100 % VAT.
    r.ustal("bez_ewidencji", "Pojazd nie wymaga ewidencji przebiegu", bez_ewidencji,
            "Wynik dotyczy ewidencji, a nie prawa do odliczenia w całości.", (przepis,))
    return r.wynik()


def ewidencja_kilometrowki(r: Rachunek, d: DaneKilometrowki) -> Obliczenie:
    koniec = d.miesiac.do
    r.ustal("ewidencja_jest", "Ewidencja przebiegu pojazdu jest prowadzona", d.ewidencja_jest,
            "Bez ewidencji wydatki na pojazd nie są kosztem.", (PIT_23_5,))
    r.ustal("pola_ust_7", "Ewidencja ma dane z art. 23 ust. 7", d.pola_ust_7,
            "Ewidencja zawiera dane wymagane przez art. 23 ust. 7.", (PIT_23_7,))
    if d.potwierdzono is None:
        r.ustal("potwierdzenie", "Brak potwierdzenia ewidencji", False,
                "Ewidencja nie została potwierdzona na koniec miesiąca.", (PIT_23_5,))
        potwierdzone = False
    else:
        # Późniejsze potwierdzenie jest dopuszczone, a wynik pokazuje jego dzień.
        potwierdzone = r.porownaj_dni(
            "po_koncu_miesiaca", "Potwierdzenie na koniec miesiąca albo później", d.potwierdzono,
            Relacja.NIE_MNIEJSZE, koniec, (PIT_23_5,),
        )
    koszt = d.ewidencja_jest and d.pola_ust_7 and potwierdzone
    r.ustal("koszt_dozwolony", "Wydatki na przejazdy są kosztem", koszt,
            "Koszt wymaga ewidencji z danymi i potwierdzenia na koniec miesiąca.", (PIT_23_5,))
    return r.wynik()


def _brak_vat(okno: Okno) -> Brak:
    return Brak(
        gdy=Gdy(vat=(StatusVat.ZWOLNIONY,)),
        stan=Stan.NIE_DOTYCZY,
        kod="kpir.ewidencja_vat_niepotrzebna",
        komunikat="Firma zwolniona z VAT nie musi prowadzić tej ewidencji.",
        co_dalej="Nic nie trzeba robić.",
        okno=okno,
        przepisy=(VAT_86A_5_2B,),
    )


_OKNO_PRZEBIEGU = Okno(OD_PRZEBIEGU, None)
_OKNO_SPECJALNEGO = Okno(OD_POJAZDU_SPECJALNEGO, None)

WYBOR_EWIDENCJA_PRZEBIEGU = Wybor[DanePrzebiegu](
    klucz="kpir.ewidencja_przebiegu",
    od=OD_PRZEBIEGU,
    wiersze=(
        Wiersz(gdy=Gdy(vat=(StatusVat.CZYNNY,)), regula=ewidencja_przebiegu, okno=_OKNO_PRZEBIEGU),
        _brak_vat(_OKNO_PRZEBIEGU),
    ),
)

WYBOR_POJAZD_SPECJALNY = Wybor[PojazdSpecjalny](
    klucz="kpir.pojazd_specjalny",
    od=OD_POJAZDU_SPECJALNEGO,
    wiersze=(
        Wiersz(gdy=Gdy(vat=(StatusVat.CZYNNY,)), regula=pojazd_specjalny, okno=_OKNO_SPECJALNEGO),
        _brak_vat(_OKNO_SPECJALNEGO),
    ),
)

# Kilometrówka jest kosztem tylko w księdze prowadzonej przez podatnika PIT, tak jak pozostałe koszty.
WYBOR_EWIDENCJA_KILOMETROWKI = Wybor[DaneKilometrowki](
    klucz="kpir.ewidencja_kilometrowki",
    od=OD_KILOMETROWKI,
    wiersze=koszty_pit(ewidencja_kilometrowki, Okno(OD_KILOMETROWKI, None)),
)
