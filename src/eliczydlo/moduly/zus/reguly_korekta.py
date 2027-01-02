"""Reguła korekty dokumentów ZUS: czy trzeba korygować, czy z raportem i do kiedy."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.zus.dane_korekta import DaneKorekty, PrzyczynaKorekty
from eliczydlo.moduly.zus.podstawy import SUS_18_8A, SUS_41_6, SUS_41_6A, SUS_41_6B, SUS_47_3, SUS_47_3A
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

# Terminy i próg korekty czyta się z przepisów od tego samego stanu prawnego co pozostałe terminy modułu.
OD = date(2024, 4, 3)

KLUCZ_PROGU = "zus.korekta_prog_podstawy"
KLUCZ_TERMINU = "zus.termin_korekty"
KLUCZ_TERMINU_PO_KONTROLI = "zus.termin_korekty_po_kontroli"
KOD_DEKLAROWANA_BEZ_KOREKTY = "zus.deklarowana_bez_korekty"


def _korekta(r: Rachunek, d: DaneKorekty) -> Obliczenie:
    # Zadeklarowanej podstawy za ten miesiąc nie obniża się korektą, więc to odmowa, a nie korekta.
    if d.obnizenie_deklarowanej:
        raise Odmowa(
            kod=KOD_DEKLAROWANA_BEZ_KOREKTY,
            komunikat="Podwyższonej podstawy nie można obniżyć za miesiąc, w którym ją zadeklarowano.",
            co_dalej="Zmień podstawę od następnego miesiąca.",
            pole="obnizenie_deklarowanej",
            przepisy=(SUS_18_8A,),
        )
    # Różnica do progu obowiązuje tylko dla podstawy niezadeklarowanej. Przy zadeklarowanej kwocie każda zmiana wymaga korekty.
    if d.roznica_podstawy is not None and not d.podstawa_deklarowana:
        roznica = r.dana("zus.roznica_podstawy", "Różnica podstawy wymiaru", d.roznica_podstawy, Jednostka.ZL)
        prog = r.przepis(KLUCZ_PROGU)
        if r.porownaj(
            "roznica_w_progu",
            "Różnica nie większa niż próg",
            roznica,
            Relacja.NIE_WIEKSZE,
            prog,
            (SUS_41_6A, SUS_41_6B),
        ):
            r.ustal(
                "korekta_wymagana",
                "Korekta wymagana",
                False,
                "Różnica nie przekracza progu, więc korekty nie trzeba składać.",
                (SUS_41_6A, SUS_41_6B),
            )
            return r.wynik()
    if d.roznica_podstawy is None:
        # Bez zmiany podstawy korekta dotyczy innych danych raportu (art. 41 ust. 6), więc próg nie ma znaczenia.
        r.ustal(
            "korekta_wymagana",
            "Korekta wymagana",
            True,
            "Nieprawidłowość dotyczy innych danych niż podstawa wymiaru.",
            (SUS_41_6,),
        )
    else:
        r.ustal(
            "korekta_wymagana",
            "Korekta wymagana",
            True,
            "Różnica przekracza próg albo podstawa jest zadeklarowana.",
            (SUS_41_6A, SUS_41_6B),
        )
    # Gdy korekta dotyczy tylko danych z deklaracji, raport imienny się nie składa. Art. 47 ust. 3 wymaga raportu razem z deklaracją, a ust. 3a zwalnia z niego przy zmianie tylko w deklaracji.
    r.ustal(
        "raport_korygujacy",
        "Raport korygujący",
        not d.tylko_deklaracja,
        "Przy zmianie tylko w deklaracji raportu nie składa się.",
        (SUS_47_3, SUS_47_3A),
    )
    # Kontrola ma dłuższy termin, bo liczy się od protokołu, a nie od stwierdzenia w firmie.
    klucz = KLUCZ_TERMINU_PO_KONTROLI if d.przyczyna is PrzyczynaKorekty.KONTROLA else KLUCZ_TERMINU
    r.termin(klucz, d.dzien)
    return r.wynik()


WYBOR_KOREKTY: Wybor[DaneKorekty] = Wybor(
    klucz="zus.korekta_dokumentow",
    od=OD,
    wiersze=(Wiersz(gdy=Gdy(), regula=_korekta, okno=Okno(OD, None)),),
)
