"""Reguły ewidencji przebiegu pojazdu: ewidencja do VAT, pojazd specjalny i kilometrówka w kosztach PIT.

Ewidencja przebiegu jest wymagana firmie czynnej na VAT, a firmie zwolnionej nie jest. Pojazd specjalny z § 2
rozporządzenia nie wymaga ewidencji, gdy ma dokument i warunki odrębne, a dla bankowozu i pogrzebowego także
przedmiot działalności. Kilometrówka jest kosztem tylko wtedy, gdy ewidencja istnieje, ma dane z art. 23 ust. 7
i została potwierdzona najpóźniej na koniec miesiąca.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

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

# Od tego dnia program zna tekst przepisów o ewidencji przebiegu, a wcześniej odmawia.
OD_PRZEBIEGU = date(2014, 4, 1)
OD_POJAZDU_SPECJALNEGO = date(2014, 6, 1)
# Najstarszy tekst PIT w zbiorze, DU/2024/226 (tj.), ma ust. 5 art. 23 o ewidencji potwierdzanej na koniec miesiąca
# w tym samym brzmieniu co późniejsze teksty (DU/2025/163, DU/2026/592). Od dnia wejścia w życie tego tekstu, 9.02.2024,
# tak jak przy amortyzacji z tego samego aktu. Metadane zbioru podają stan prawny 6.02.2024, rozbieżność do sprawdzenia.
# Starszych tekstów w zbiorze nie ma, więc przed tym dniem program odmawia.
OD_KILOMETROWKI = date(2024, 2, 9)

KODY_ODMOW: tuple[str, ...] = (
    "kpir.brak_numeru_pojazdu",
    "kpir.brak_stanu_licznika",
    "kpir.licznik_cofniety",
)

_PODSTAWA_EWIDENCJI: tuple[Podstawa, ...] = (VAT_86A_7,)


def _numery_rosnace(przejazdy: tuple[Przejazd, ...]) -> bool:
    # Każde okno ewidencji numeruje wpisy od nowa, więc kolejność sprawdza się osobno w każdym oknie.
    # Luka po cofniętym wpisie jest dozwolona, bo numer cofniętego wpisu zostaje w ewidencji.
    ostatni: dict[date | None, int] = {}
    for przejazd in przejazdy:
        if przejazd.nr <= ostatni.get(przejazd.okno_od, 0):
            return False
        ostatni[przejazd.okno_od] = przejazd.nr
    return True


def _wpis_pelny(przejazd: Przejazd) -> bool:
    # Udostępnienie ma oba stany licznika, bo pojazd wydano i zwrócono. Zwykły przejazd ma trasę i osobę.
    if przejazd.udostepnienie:
        return przejazd.licznik_wydania is not None and przejazd.licznik_zwrotu is not None
    return all(tekst.strip() for tekst in (przejazd.skad, przejazd.dokad, przejazd.osoba))


def ewidencja_przebiegu(r: Rachunek, d: DanePrzebiegu) -> Obliczenie:
    if d.nr_rejestracyjny is None or not d.nr_rejestracyjny.strip():
        raise Odmowa(
            "kpir.brak_numeru_pojazdu",
            "Pojazd nie ma numeru rejestracyjnego.",
            "Uzupełnij go w kartotece pojazdu.",
            pole="nr_rejestracyjny",
        )
    if d.licznik_poczatek is None:
        raise Odmowa(
            "kpir.brak_stanu_licznika",
            "Brakuje stanu licznika na początek albo koniec okresu.",
            "Wpisz stan licznika.",
            pole="licznik_poczatek",
        )
    if d.licznik_koniec is None:
        raise Odmowa(
            "kpir.brak_stanu_licznika",
            "Brakuje stanu licznika na początek albo koniec okresu.",
            "Wpisz stan licznika.",
            pole="licznik_koniec",
        )
    if d.licznik_koniec < d.licznik_poczatek:
        raise Odmowa(
            "kpir.licznik_cofniety",
            "Stan końcowy licznika jest mniejszy niż początkowy.",
            "Popraw stan licznika.",
            pole="licznik_koniec",
        )

    poczatek = r.dana(
        "licznik_poczatek", "Stan licznika na początek okresu", Decimal(d.licznik_poczatek), Jednostka.KILOMETRY
    )
    koniec = r.dana(
        "licznik_koniec", "Stan licznika na koniec okresu", Decimal(d.licznik_koniec), Jednostka.KILOMETRY
    )
    km_licznik = r.roznica(
        "km_licznik", "Przebieg wg licznika", koniec, poczatek, przepisy=_PODSTAWA_EWIDENCJI
    )
    # Klucz z numerem pozycji w okresie, bo numery przejazdów zaczynają się od nowa w każdym oknie ewidencji.
    wpisy = tuple(
        r.dana(f"km_wpisu.{indeks}", f"Kilometry przejazdu {indeks}", Decimal(przejazd.km), Jednostka.KILOMETRY)
        for indeks, przejazd in enumerate(d.przejazdy, start=1)
    )
    km_wpisy = r.suma(
        "km_wpisy", "Suma kilometrów z wpisów", *wpisy, przepisy=_PODSTAWA_EWIDENCJI,
        jednostka=Jednostka.KILOMETRY,
    )

    zgodne = r.porownaj(
        "kilometry_zgodne", "Suma wpisów równa przebiegowi z licznika", km_licznik, Relacja.ROWNE, km_wpisy,
        _PODSTAWA_EWIDENCJI,
    )
    rosnace = _numery_rosnace(d.przejazdy)
    r.ustal(
        "numery_rosnace", "Numery wpisów rosną bez powtórzeń", rosnace,
        "Luka po cofniętym wpisie jest dozwolona i pokazana.", _PODSTAWA_EWIDENCJI,
    )
    pelne = all(_wpis_pelny(przejazd) for przejazd in d.przejazdy)
    r.ustal(
        "wpisy_pelne", "Wpisy mają wymagane dane", pelne,
        "Udostępnienie wymaga obu liczników, zwykły przejazd trasy i osoby.", (VAT_86A_7, VAT_86A_8),
    )
    # Potwierdzenie jest wymagane, gdy jechał ktoś inny niż podatnik, a przy samym podatniku nie jest potrzebne.
    potwierdzona = d.potwierdzono is not None or all(przejazd.podatnik for przejazd in d.przejazdy)
    r.ustal(
        "potwierdzona", "Ewidencja potwierdzona przez podatnika", potwierdzona,
        "Potwierdzenie jest wymagane, gdy jechał ktoś inny niż podatnik.", _PODSTAWA_EWIDENCJI,
    )
    kompletna = zgodne and rosnace and pelne and potwierdzona
    r.ustal(
        "kompletna", "Ewidencja przebiegu kompletna", kompletna,
        "Wszystkie warunki ewidencji z art. 86a ust. 7 są spełnione.", _PODSTAWA_EWIDENCJI,
    )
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


def pojazd_specjalny(r: Rachunek, d: PojazdSpecjalny) -> Obliczenie:
    podstawa = _przepis_przeznaczenia(d.przeznaczenie)
    objete = d.przeznaczenie is not PrzeznaczeniePojazdu.INNE
    # Pomoc drogowa nie wymaga przedmiotu działalności (§ 2 pkt 1). Pogrzebowy i bankowóz go wymagają (pkt 2 i 3).
    wymaga_przedmiotu = d.przeznaczenie in (PrzeznaczeniePojazdu.POGRZEBOWY, PrzeznaczeniePojazdu.BANKOWOZ_A_B)
    bez_ewidencji = bool(
        objete
        and d.dokument_pojazdu_specjalnego
        and d.warunki_odrebne
        and (d.przedmiot_dzialalnosci or not wymaga_przedmiotu)
    )
    # Wynik dotyczy samej ewidencji, a nie prawa do odliczenia 100 % VAT.
    r.ustal(
        "bez_ewidencji", "Pojazd specjalny nie wymaga ewidencji przebiegu", bez_ewidencji,
        "Wynik dotyczy ewidencji, a nie prawa do odliczenia w całości.", (podstawa,),
    )
    return r.wynik()


def ewidencja_kilometrowki(r: Rachunek, d: DaneKilometrowki) -> Obliczenie:
    r.ustal(
        "ewidencja_jest", "Ewidencja przebiegu pojazdu jest prowadzona", d.ewidencja_jest,
        "Bez ewidencji wydatki na pojazd nie są kosztem.", (PIT_23_5,),
    )
    r.ustal(
        "pola_ust_7", "Ewidencja ma dane z art. 23 ust. 7", d.pola_ust_7,
        "Ewidencja zawiera dane wymagane przez art. 23 ust. 7.", (PIT_23_7,),
    )
    # Brak potwierdzenia daje fałsz. Późniejsze potwierdzenie jest dopuszczone, a wynik pokazuje jego dzień.
    potwierdzona = d.potwierdzono is not None and r.porownaj_dni(
        "po_koncu_miesiaca", "Potwierdzenie na koniec miesiąca albo później", d.potwierdzono,
        Relacja.NIE_MNIEJSZE, d.miesiac.do, (PIT_23_5,),
    )
    koszt = d.ewidencja_jest and d.pola_ust_7 and potwierdzona
    r.ustal(
        "koszt_dozwolony", "Wydatki na przejazdy są kosztem", koszt,
        "Koszt wymaga ewidencji z danymi i potwierdzenia na koniec miesiąca.", (PIT_23_5,),
    )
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
_OKNO_KILOMETROWKI = Okno(OD_KILOMETROWKI, None)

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

# Kilometrówka jest kosztem tylko w księdze PIT, tak jak pozostałe koszty, więc wiersze idą przez `koszty_pit`.
WYBOR_EWIDENCJA_KILOMETROWKI = Wybor[DaneKilometrowki](
    klucz="kpir.ewidencja_kilometrowki",
    od=OD_KILOMETROWKI,
    wiersze=koszty_pit(ewidencja_kilometrowki, _OKNO_KILOMETROWKI),
)
