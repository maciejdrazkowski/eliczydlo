"""Reguła rozliczenia w czasie: rata równa z zaokrągleniem do grosza, reszta na ostatniej racie, próg do porównania."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.ksiegi.dane_rozliczenie import DaneRaty
from eliczydlo.moduly.ksiegi.podstawy import UOR_6_2
from eliczydlo.moduly.ksiegi.reguly_wspolne import brak_ksiag
from eliczydlo.silnik.firma import Ksiega
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

# Początek danych ksiąg, taki sam jak w roku obrotowym: od tego dnia znany jest tekst ustawy z 2022 roku.
OD = date(2022, 11, 2)


def sprawdz_rate(r: Rachunek, d: DaneRaty) -> Obliczenie:
    kwota = r.dana("kwota", "Kwota do rozliczenia", d.kwota, Jednostka.ZL)
    prog = r.dana("prog", "Próg rozliczeń z polityki", d.prog, Jednostka.ZL)
    miesiecy = r.dana("miesiecy", "Liczba miesięcy rozliczenia", Decimal(d.miesiecy), Jednostka.MIESIACE)
    # Kwota równa progowi jest rozliczana, więc niższa od progu to dopiero odmowa usługi.
    r.porownaj("ponizej_progu", "Kwota niższa niż próg", kwota, Relacja.MNIEJSZE, prog, (UOR_6_2,))
    rowna = r.iloraz("rowna", "Kwota na jeden miesiąc", kwota, miesiecy, (UOR_6_2,))
    zaokraglona = r.zaokraglij(
        "zaokraglona", "Rata po zaokrągleniu do grosza", rowna, Zaokraglenie.GROSZ_OD_POLOWY, (UOR_6_2,)
    )
    if d.numer_raty == d.miesiecy:
        # Zaokrąglone raty nie sumują się do kwoty, więc różnicę dokłada się do ostatniej raty.
        razem = r.iloczyn("razem", "Raty zaokrąglone razem", zaokraglona, miesiecy, przepisy=(UOR_6_2,))
        reszta = r.roznica("reszta", "Reszta z zaokrąglenia", kwota, razem, przepisy=(UOR_6_2,))
        rata = r.suma("rata", "Rata ostatnia", zaokraglona, reszta, przepisy=(UOR_6_2,))
    else:
        # Suma z jednym składnikiem to zaokrąglona kwota bez zmian, a daje jej klucz `rata` jak przy ostatniej racie.
        rata = r.suma("rata", "Rata", zaokraglona, przepisy=(UOR_6_2,))
    return r.wynik(rata)


WYBOR_RATA = Wybor[DaneRaty](
    klucz="ksiegi.rata_rozliczenia",
    od=OD,
    wiersze=(
        Wiersz(gdy=Gdy(ksiega=(Ksiega.KSIEGI_RACHUNKOWE,)), regula=sprawdz_rate, okno=Okno(OD, None)),
        brak_ksiag(OD),
    ),
)

WYBORY: tuple[Wybor[DaneRaty], ...] = (WYBOR_RATA,)
