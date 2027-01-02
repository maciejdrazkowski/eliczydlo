"""Przychód wpisu i udziału ryczałtu: udział wspólnika w spółce i wpis ewidencji z dowodu.

Oba wybory czytają tylko cechy firmy i dzień, a kwoty bierzą z danych. Przychód udziału liczy się bez zaokrąglenia,
bo ryczałt zaokrągla dopiero reguła rozliczenia.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.ryczalt.dane_przychod import DaneUdzialu, DaneWpisu
from eliczydlo.moduly.ryczalt.podstawy import INNA_KSIEGA, PIT_14_1, SPOLKA_ZOO, U_12_5, U_WSPOLNIKA
from eliczydlo.silnik.firma import Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Rachunek
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Podmiot, Stan, Wiersz, Wybor

# Najstarszy tekst ustawy o ryczałcie, z którego czytamy przepisy, to DU/2024/776.
OD = date(2024, 4, 11)


def przychod_udzialu(r: Rachunek, d: DaneUdzialu) -> Obliczenie:
    przychod = r.dana("przychod", "Przychód", d.przychod, Jednostka.ZL)
    licznik = r.dana("udzial_licznik", "Udział, licznik", Decimal(d.udzial_licznik), Jednostka.SZTUKI)
    mianownik = r.dana("udzial_mianownik", "Udział, mianownik", Decimal(d.udzial_mianownik), Jednostka.SZTUKI)
    # Udział większy od całości albo zerowy dałby przychód spoza przychodu spółki, więc odmawiamy.
    if licznik.wartosc < 1 or licznik.wartosc > mianownik.wartosc:
        raise Odmowa(
            "ryczalt.udzial_poza_zakresem",
            "Udział musi być większy od zera i nie większy niż całość.",
            "Popraw udział.",
            pole="udzial_licznik",
        )
    iloczyn_udzialu = r.iloczyn(
        "iloczyn_udzialu", "Przychód razy licznik", przychod, licznik, przepisy=(U_12_5,)
    )
    przychod_podatnika = r.iloraz(
        "przychod_podatnika", "Przychód podatnika", iloczyn_udzialu, mianownik, przepisy=(U_12_5,)
    )
    return r.wynik(przychod_podatnika)


def przychod_wpisu_czynny(r: Rachunek, d: DaneWpisu) -> Obliczenie:
    kwota = r.dana("kwota_dowodu", "Kwota z dowodu", d.kwota_dowodu, Jednostka.ZL)
    # Kwota idzie pierwsza: zerowy wpis jest błędem bez względu na to, czy wpisano VAT.
    if kwota.wartosc <= 0:
        raise Odmowa(
            "ryczalt.kwota_niedodatnia",
            "Kwota musi być większa od zera.",
            "Popraw kwotę. Zwrot lub rabat zapisz jako zmniejszenie przychodu.",
            pole="kwota_dowodu",
        )
    vat_nalezny = d.vat_nalezny
    if vat_nalezny is None:
        raise Odmowa(
            "ryczalt.brak_vat",
            "Podaj VAT należny z dowodu.",
            "Wpisz kwotę VAT, także gdy wynosi zero.",
            pole="vat_nalezny",
        )
    vat = r.dana("vat_nalezny", "VAT należny", vat_nalezny, Jednostka.ZL)
    if vat.wartosc < 0:
        raise Odmowa(
            "ryczalt.vat_ujemny",
            "VAT nie może być ujemny.",
            "Popraw VAT. Korektę zapisz jako zmniejszenie.",
            pole="vat_nalezny",
        )
    if vat.wartosc >= kwota.wartosc:
        raise Odmowa(
            "ryczalt.vat_za_duzy",
            "VAT nie może być równy kwocie dowodu ani od niej większy.",
            "Sprawdź kwotę i VAT.",
            pole="vat_nalezny",
        )
    przychod = r.roznica("przychod", "Przychód", kwota, vat, przepisy=(PIT_14_1,))
    return r.wynik(przychod)


def przychod_wpisu_zwolniony(r: Rachunek, d: DaneWpisu) -> Obliczenie:
    kwota = r.dana("kwota_dowodu", "Kwota z dowodu", d.kwota_dowodu, Jednostka.ZL)
    if d.vat_nalezny is not None:
        raise Odmowa(
            "ryczalt.vat_u_zwolnionego",
            "Firma zwolniona z VAT nie podaje VAT należnego.",
            "Usuń VAT albo popraw status VAT firmy.",
            pole="vat_nalezny",
        )
    # Bez VAT do odjęcia przychód to kwota z dowodu. Suma z jednym składnikiem daje ją pod kluczem `przychod`.
    przychod = r.suma("przychod", "Przychód", kwota, przepisy=(PIT_14_1,))
    return r.wynik(przychod)


PRZYCHOD_UDZIALU = Wybor(
    klucz="ryczalt.przychod_udzialu",
    od=OD,
    wiersze=(
        Wiersz(
            gdy=Gdy(opodatkowanie=(Opodatkowanie.RYCZALT, Opodatkowanie.SKALA, Opodatkowanie.LINIOWY)),
            regula=przychod_udzialu,
            okno=Okno(OD, None),
        ),
        Brak(
            gdy=Gdy(opodatkowanie=(Opodatkowanie.U_WSPOLNIKOW,)),
            stan=Stan.NIE_DOTYCZY,
            kod=U_WSPOLNIKA.kod,
            komunikat=U_WSPOLNIKA.komunikat,
            co_dalej=U_WSPOLNIKA.co_dalej,
            okno=Okno(OD, None),
        ),
        Brak(
            gdy=Gdy(opodatkowanie=(Opodatkowanie.CIT, Opodatkowanie.CIT_ESTONSKI)),
            stan=Stan.NIE_DOTYCZY,
            kod=SPOLKA_ZOO.kod,
            komunikat=SPOLKA_ZOO.komunikat,
            co_dalej=SPOLKA_ZOO.co_dalej,
            okno=Okno(OD, None),
        ),
    ),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)

PRZYCHOD_WPISU = Wybor(
    klucz="ryczalt.przychod_wpisu",
    od=OD,
    wiersze=(
        Wiersz(
            gdy=Gdy(ksiega=(Ksiega.EWIDENCJA_RYCZALTU,), vat=(StatusVat.CZYNNY,)),
            regula=przychod_wpisu_czynny,
            okno=Okno(OD, None),
        ),
        Wiersz(
            gdy=Gdy(ksiega=(Ksiega.EWIDENCJA_RYCZALTU,), vat=(StatusVat.ZWOLNIONY,)),
            regula=przychod_wpisu_zwolniony,
            okno=Okno(OD, None),
        ),
        Brak(
            gdy=Gdy(ksiega=(Ksiega.KPIR, Ksiega.KSIEGI_RACHUNKOWE)),
            stan=Stan.NIE_DOTYCZY,
            kod=INNA_KSIEGA.kod,
            komunikat=INNA_KSIEGA.komunikat,
            co_dalej=INNA_KSIEGA.co_dalej,
            okno=Okno(OD, None),
        ),
    ),
    dotyczy=(Podmiot.FIRMA,),
)
