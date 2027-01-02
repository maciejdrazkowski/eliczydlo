"""Import towarów rozliczany w deklaracji (art. 33a ustawy o VAT): warunki, terminy korekty i odmowy."""

from __future__ import annotations

from eliczydlo.moduly.vat.dane_import import DaneImportu33a
from eliczydlo.moduly.vat.podstawy import (
    ART_33A_1,
    ART_33A_2,
    ART_33A_2_PKT_1,
    ART_33A_2_PKT_3,
    ART_33A_2A,
    ART_33A_2D,
    ART_33A_3,
    OD_2027,
    OD_D1,
    USTAWA_2026_1270_ART_1_PKT_11_A,
)
from eliczydlo.silnik.firma import StatusVat
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, dzien_przed
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Stan, Wiersz, Wybor

KODY_ODMOW: tuple[str, ...] = ("vat.import_bez_warunkow",)


def import_bez_warunkow() -> Odmowa:
    return Odmowa(
        kod="vat.import_bez_warunkow",
        komunikat="Nie spełniono warunków rozliczenia importu w deklaracji.",
        co_dalej="Zapłać VAT w urzędzie celnym albo uzupełnij dokumenty.",
        pole="import_33a",
        przepisy=(ART_33A_1, ART_33A_2),
    )


def _import_w_deklaracji(
    r: Rachunek,
    d: DaneImportu33a,
    przedstawiciel: bool,
    podstawy_przedstawiciela: tuple[Podstawa, ...],
) -> Obliczenie:
    # Zaświadczenie wydane nie wcześniej niż 6 miesięcy przed importem jest aktualne.
    najwczesniej_aktualne = r.termin("vat.import_zaswiadczenia", d.dlug_celny).dzien
    zaswiadczenie = d.zaswiadczenia is not None and r.porownaj_dni(
        "zaswiadczenie",
        "Zaświadczenie nie starsze niż 6 miesięcy przed importem",
        d.zaswiadczenia,
        Relacja.NIE_MNIEJSZE,
        najwczesniej_aktualne,
        (ART_33A_2_PKT_1,),
    )
    dokumenty = d.oswiadczenie or d.dokumenty_u_naczelnika or zaswiadczenie
    r.ustal(
        "dokumenty",
        "Dokumenty o braku zaległości",
        dokumenty,
        "Dokumenty są, gdy złożono oświadczenie, naczelnik ma aktualne dokumenty "
        "albo zaświadczenie nie jest za stare.",
        (ART_33A_2_PKT_1, ART_33A_2A, ART_33A_3),
    )
    zgloszenie = przedstawiciel or d.aeo_lub_uproszczenie
    r.ustal(
        "zgloszenie",
        "Zgłoszenie przez przedstawiciela albo status AEO",
        zgloszenie,
        "Zgłoszenie robi przedstawiciel, a bez niego wystarcza status AEO albo pozwolenie na uproszczenie.",
        (*podstawy_przedstawiciela, ART_33A_2D),
    )
    w_deklaracji = dokumenty and zgloszenie
    r.ustal(
        "w_deklaracji",
        "Import rozliczany w deklaracji",
        w_deklaracji,
        "Import rozlicza się w deklaracji, gdy spełnione są oba warunki: dokumenty i zgłoszenie.",
        (ART_33A_1,),
    )
    # Korekta z ust. 6a dotyczy tylko importu, który można rozliczyć według ust. 1.
    if w_deklaracji:
        r.termin("vat.import_korekta", d.dlug_celny)
    return r.wynik()


# Do 31.12.2026 liczy się tylko zgłoszenie celne przedstawiciela (art. 33a ust. 2 pkt 3 w dawnym brzmieniu).
def import_w_deklaracji(r: Rachunek, d: DaneImportu33a) -> Obliczenie:
    return _import_w_deklaracji(r, d, d.przedstawiciel, (ART_33A_2_PKT_3,))


# Od 1.01.2027 liczą się też zgłoszenie uzupełniające i rozliczenie zamknięcia przez przedstawiciela.
def import_w_deklaracji_od_2027(r: Rachunek, d: DaneImportu33a) -> Obliczenie:
    return _import_w_deklaracji(
        r,
        d,
        d.przedstawiciel or d.przedstawiciel_uzupelnienie_lub_zamkniecie,
        (ART_33A_2_PKT_3, USTAWA_2026_1270_ART_1_PKT_11_A),
    )


# Firma zwolniona nie rozlicza importu w deklaracji, bo art. 33a ust. 1 mówi o podatniku czynnym.
BRAK_IMPORTU_ZWOLNIONY = Brak(
    gdy=Gdy(vat=(StatusVat.ZWOLNIONY,)),
    stan=Stan.NIE_DOTYCZY,
    kod="vat.import_zwolniony",
    komunikat="Firma zwolniona z VAT nie rozlicza importu w deklaracji.",
    co_dalej="Zapłać VAT w urzędzie celnym.",
    okno=Okno(OD_D1, None),
    przepisy=(ART_33A_1,),
)

WYBOR_IMPORT_W_DEKLARACJI = Wybor(
    klucz="vat.import_w_deklaracji",
    od=OD_D1,
    wiersze=(
        Wiersz(
            gdy=Gdy(vat=(StatusVat.CZYNNY,)),
            regula=import_w_deklaracji,
            okno=Okno(OD_D1, dzien_przed(OD_2027)),
        ),
        Wiersz(
            gdy=Gdy(vat=(StatusVat.CZYNNY,)),
            regula=import_w_deklaracji_od_2027,
            okno=Okno(OD_2027, None),
        ),
        BRAK_IMPORTU_ZWOLNIONY,
    ),
)

WYBORY: tuple[Wybor[DaneImportu33a], ...] = (WYBOR_IMPORT_W_DEKLARACJI,)
