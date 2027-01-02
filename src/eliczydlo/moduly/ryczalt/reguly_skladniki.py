"""Zbycie składnika majątku w ewidencji ryczałtu: przychód objęty ryczałtem albo wyjście poza ryczałt.

Reguła zwraca przychód objęty ryczałtem i stawkę. Gdy składnik wychodzi poza ryczałt, przychód objęty ryczałtem to zero.
"""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.ryczalt.dane import Punkt
from eliczydlo.moduly.ryczalt.dane_skladniki import DaneZbycia, GrupaSkladnika, RodzajSkladnika
from eliczydlo.moduly.ryczalt.podstawy import (
    DU_2021_2105_51,
    INNA_KSIEGA,
    OP_12_4,
    PIT_10_2_4,
    PIT_14_2_19,
    PIT_21_1_131,
    PIT_30E,
    U_12_1_7_E,
    U_12_1_7_F,
    U_12_10,
    U_12_10_2,
    U_12_10A,
    U_6_1,
)
from eliczydlo.silnik.firma import Ksiega
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Stan, Wiersz, Wybor

OD = date(2024, 4, 11)
# Składnik nabyty do tego dnia wypada z ryczałtu (DU/2021/2105 art. 51), bo przepisy dotyczą nabyć od 2022 r.
_KONIEC_2021 = date(2021, 12, 31)


def _kwota_niedodatnia() -> Odmowa:
    # Pole to pole formularza zbycia. Tabela odmów podaje ogólne `kwota`, a tu formularz ma `przychod`.
    return Odmowa(
        "ryczalt.kwota_niedodatnia",
        "Kwota musi być większa od zera.",
        "Popraw kwotę. Zwrot lub rabat zapisz jako zmniejszenie przychodu.",
        pole="przychod",
        przepisy=(U_12_1_7_F,),
    )


def _zbycie_niespojne(przepisy: tuple[Podstawa, ...]) -> Odmowa:
    return Odmowa(
        "ryczalt.zbycie_niespojne",
        "Rodzaj składnika nie pasuje do grupy: spółdzielcze prawo do lokalu to prawo majątkowe, "
        "a po leasingu sprzedaje się rzecz ruchomą.",
        "Zmień rodzaj albo grupę składnika.",
        pole="grupa",
        przepisy=przepisy,
    )


def _brak_daty_nabycia(przepisy: tuple[Podstawa, ...]) -> Odmowa:
    return Odmowa(
        "ryczalt.brak_daty_nabycia",
        "Brakuje daty nabycia lub wybudowania.",
        "Podaj datę.",
        pole="nabyto",
        przepisy=przepisy,
    )


def _brak_wartosci_poczatkowej(przepisy: tuple[Podstawa, ...]) -> Odmowa:
    return Odmowa(
        "ryczalt.brak_wartosci_poczatkowej",
        "Brakuje wartości początkowej składnika.",
        "Podaj wartość z dnia przyjęcia.",
        pole="wartosc_poczatkowa",
        przepisy=przepisy,
    )


def _grupa_nie_pasuje(d: DaneZbycia) -> bool:
    if d.grupa is GrupaSkladnika.SPOLDZIELCZE_UZYTKOWE:
        return d.rodzaj is not RodzajSkladnika.PRAWO_LUB_NIERUCHOMOSC
    if d.grupa is GrupaSkladnika.PO_LEASINGU:
        return d.rodzaj is not RodzajSkladnika.RUCHOMY
    return False


def _nabyto(d: DaneZbycia, przepisy: tuple[Podstawa, ...]) -> date:
    if d.nabyto is None:
        raise _brak_daty_nabycia(przepisy)
    return d.nabyto


def _wartosc_poczatkowa(r: Rachunek, d: DaneZbycia, przepisy: tuple[Podstawa, ...]) -> Kwota:
    if d.wartosc_poczatkowa is None:
        raise _brak_wartosci_poczatkowej(przepisy)
    return r.dana("wartosc_poczatkowa", "Wartość początkowa", d.wartosc_poczatkowa, Jednostka.ZL)


def _poza_ryczaltem(r: Rachunek, sposob: str, opis: str, przepisy: tuple[Podstawa, ...]) -> Obliczenie:
    r.ustal("sposob", "Sposób opodatkowania", sposob, opis, przepisy)
    return r.wynik(r.zero("przychod_zbycia", "Przychód objęty ryczałtem", opis, przepisy))


def _mieszkalny(r: Rachunek, d: DaneZbycia) -> Obliczenie:
    nabyto = _nabyto(d, (U_12_10A,))
    rok = r.koniec_roku("rok_nabycia", "Koniec roku nabycia", nabyto, (U_12_10A,))
    lata = r.przepis("ryczalt.zbycie_mieszkalnej_lata")
    koniec = r.przesun("koniec_pieciu_lat", "Koniec pięciu lat", rok, lata, (U_12_10A,))
    if r.porownaj_dni(
        "przed_uplywem", "Sprzedaż przed upływem pięciu lat", r.dzien, Relacja.NIE_WIEKSZE, koniec, (U_12_10A,)
    ):
        return _poza_ryczaltem(
            r,
            "art_30e",
            "Sprzedaż przed upływem pięciu lat podlega art. 30e PIT, poza ryczałtem.",
            (U_12_10A, PIT_21_1_131, PIT_30E),
        )
    return _poza_ryczaltem(r, "poza_ryczaltem", "Sprzedaż po upływie pięciu lat nie podlega ryczałtowi.", (U_12_10A,))


def _podstawy_wycofania(d: DaneZbycia) -> tuple[Podstawa, ...]:
    # Po leasingu podstawą jest art. 10 ust. 2 pkt 4 PIT. Ruchomości liczą się z art. 12 ust. 1 pkt 7 lit. f,
    # a prawa i nieruchomości z art. 12 ust. 10.
    if d.grupa is GrupaSkladnika.PO_LEASINGU:
        return (PIT_10_2_4, OP_12_4)
    if d.rodzaj is RodzajSkladnika.RUCHOMY:
        return (U_12_1_7_F, OP_12_4)
    return (U_12_10, OP_12_4)


def _szesc_lat_trwa(r: Rachunek, d: DaneZbycia, wycofano: date) -> bool:
    przepisy = _podstawy_wycofania(d)
    poczatek = r.poczatek_nastepnego_miesiaca("poczatek_okresu", "Początek sześciu lat", wycofano, (OP_12_4,))
    lata = r.przepis("ryczalt.zbycie_wycofanego_lata")
    koniec = r.przesun("koniec_szesciu_lat", "Koniec sześciu lat", poczatek, lata, przepisy)
    return r.porownaj_dni("szesc_lat_trwa", "Sześć lat jeszcze nie upłynęło", r.dzien, Relacja.NIE_WIEKSZE, koniec, przepisy)


def _ryczalt(r: Rachunek, d: DaneZbycia, przychod: Kwota) -> Obliczenie:
    if d.rodzaj is RodzajSkladnika.RUCHOMY:
        # Rzecz po leasingu ma osobną literę podpunktu, bo przepis wymienia ją w lit. e.
        podstawa = (U_12_1_7_E,) if d.grupa is GrupaSkladnika.PO_LEASINGU else (U_12_1_7_F,)
        przychod_zbycia = r.suma("przychod_zbycia", "Przychód objęty ryczałtem", przychod, przepisy=podstawa)
        r.ustal("sposob", "Sposób opodatkowania", "ryczalt", "Zbycie ruchomego składnika podlega ryczałtowi.", podstawa)
        r.ustal("punkt", "Punkt ewidencji", Punkt.P7.name, "Ruchomy składnik majątku, punkt 7.", podstawa)
        stawka = r.przepis("ryczalt.stawka_7", jako="stawka")
    else:
        podstawa = (U_12_10,)
        przychod_zbycia = r.suma("przychod_zbycia", "Przychód objęty ryczałtem", przychod, przepisy=podstawa)
        r.ustal(
            "sposob", "Sposób opodatkowania", "ryczalt", "Zbycie prawa albo nieruchomości podlega ryczałtowi.", podstawa
        )
        r.ustal("punkt", "Punkt ewidencji", Punkt.ZBYCIE_PRAW.name, "Zbycie praw majątkowych i nieruchomości.", podstawa)
        stawka = r.przepis("ryczalt.stawka_zbycia_praw", jako="stawka")
    return r.wynik(przychod_zbycia, stawka)


def zbycie_skladnika(r: Rachunek, d: DaneZbycia) -> Obliczenie:
    if d.przychod <= 0:
        raise _kwota_niedodatnia()
    if _grupa_nie_pasuje(d):
        raise _zbycie_niespojne((PIT_14_2_19,) if d.grupa is GrupaSkladnika.PO_LEASINGU else (U_12_10,))
    przychod = r.dana("przychod", "Przychód ze sprzedaży", d.przychod, Jednostka.ZL)
    if d.rodzaj is RodzajSkladnika.MIESZKALNY:
        return _mieszkalny(r, d)
    if d.grupa is GrupaSkladnika.NISKOCENNY:
        wartosc = _wartosc_poczatkowa(r, d, (U_12_1_7_F,) if d.rodzaj is RodzajSkladnika.RUCHOMY else (U_12_10_2,))
        prog = r.przepis("ryczalt.zbycie_niskocenny_prog")
        if r.porownaj(
            "niskocenny_wylaczony", "Wartość nie przekracza progu", wartosc, Relacja.NIE_WIEKSZE, prog,
            (U_12_1_7_F, U_12_10_2),
        ):
            return _poza_ryczaltem(
                r,
                "poza_ryczaltem",
                "Składnik niskocenny, którego wartość nie przekracza progu, jest poza ryczałtem.",
                (U_12_1_7_F, U_12_10_2),
            )
    if d.grupa is GrupaSkladnika.PO_LEASINGU:
        nabyto = _nabyto(d, (DU_2021_2105_51, PIT_14_2_19))
        if r.porownaj_dni(
            "nabyte_przed_2022", "Nabyte przed 2022 r.", nabyto, Relacja.NIE_WIEKSZE, _KONIEC_2021,
            (DU_2021_2105_51, PIT_14_2_19),
        ):
            return _poza_ryczaltem(
                r,
                "poza_ryczaltem",
                "Rzecz nabyta przed 2022 r. nie podlega ryczałtowi od zbycia.",
                (DU_2021_2105_51, PIT_14_2_19),
            )
    if d.wycofano is not None and not _szesc_lat_trwa(r, d, d.wycofano):
        return _poza_ryczaltem(
            r,
            "poza_ryczaltem",
            "Od wycofania składnika z działalności minęło sześć lat.",
            _podstawy_wycofania(d),
        )
    return _ryczalt(r, d, przychod)


# Ewidencja ryczałtu to jedyna księga, w której liczy się zbycie. W księgach firmy przychód zapisuje się gdzie indziej.
ZBYCIE = Wybor(
    klucz="ryczalt.zbycie",
    od=OD,
    wiersze=(
        Wiersz(gdy=Gdy(ksiega=(Ksiega.EWIDENCJA_RYCZALTU,)), regula=zbycie_skladnika, okno=Okno(OD, None)),
        Brak(
            gdy=Gdy(ksiega=(Ksiega.KPIR, Ksiega.KSIEGI_RACHUNKOWE)),
            stan=Stan.NIE_DOTYCZY,
            kod=INNA_KSIEGA.kod,
            komunikat=INNA_KSIEGA.komunikat,
            co_dalej=INNA_KSIEGA.co_dalej,
            okno=Okno(OD, None),
            przepisy=(U_6_1,),
        ),
    ),
)
