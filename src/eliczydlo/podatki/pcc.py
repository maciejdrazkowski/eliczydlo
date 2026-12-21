"""Podatek od czynności cywilnoprawnych (PCC) od umowy spółki.

Stawkę trzyma rejestr reguł (`podatki.rejestr_regul`), a nie ten moduł.
Tu są tylko arytmetyka i termin, które wołają wszyscy wpisujący czynność
(umowa spółki na skrzynce, czynności JDG z `uslugi.czynnosci_cywilnoprawne`).

Podstawą jest wartość wkładu po odjęciu opłat, które notariusz albo sąd
pobiera od umowy (ustawa o PCC, art. 6 ust. 9). Wynik zaokrągla się do pełnych
złotych tak, że końcówka poniżej 50 groszy przechodzi w dół, a 50 groszy i
więcej w górę (Ordynacja podatkowa, art. 63 § 1).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from eliczydlo.podatki import rejestr_regul

#: Termin zapłaty i deklaracji (art. 10 ust. 1 ustawy o PCC) czyta się z rejestru
#: (`PCC_ZGLOSZENIE_TERMIN_DNI`). Ten moduł daje dzień ustawowy, przesunięcie robi terminarz.


def podstawa_opodatkowania_grosze(kapital_grosze: int, oplaty_grosze: int) -> int:
    """Wartość wkładu po odjęciu opłat, w groszach. Ujemna podstawa to błąd
    wołającego, nie wynik: usługa zdejmuje ją odmową przed tym rachunkiem."""
    podstawa = kapital_grosze - oplaty_grosze
    if podstawa < 0:
        raise ValueError("podstawa PCC nie może być ujemna")
    return podstawa


def podatek_od_umowy_spolki(kapital_grosze: int, oplaty_grosze: int, na_dzien: date) -> int:
    """Podatek w pełnych złotych od umowy spółki zawartej `na_dzien`."""
    podstawa = podstawa_opodatkowania_grosze(kapital_grosze, oplaty_grosze)
    stawka = rejestr_regul.wartosc(rejestr_regul.PCC_UMOWA_SPOLKI_STAWKA, na_dzien)
    kwota_zl = (Decimal(podstawa) / Decimal(100)) * stawka
    return int(kwota_zl.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


#: Pożyczka od wspólnika: wspólnik pożycza spółce.
POZYCZKA_OD_WSPOLNIKA = "od_wspolnika"
#: Pożyczka dla wspólnika: spółka pożycza wspólnikowi.
POZYCZKA_DLA_WSPOLNIKA = "dla_wspolnika"


@dataclass(frozen=True)
class RozstrzygniecieUmowyPozyczki:
    """Co PCC mówi o pożyczce z udziałem wspólnika: czy spółka ma pozycję i kto płaci."""

    #: Pożyczka od wspólnika jest zwolniona (ustawa o PCC, art. 9 pkt 10 lit. i).
    zwolniona: bool
    #: Kto płaci 0,5 % (art. 4 pkt 7), gdy nie jest zwolniona; `None` przy zwolnieniu.
    platnik: str | None
    #: Zdanie dla wpisującego, które mówi, czego spółka nie wpisuje w deklaracji.
    komunikat: str


def rozstrzygnij_pozyczke_wspolnika(kierunek: str) -> RozstrzygniecieUmowyPozyczki:
    """Rozstrzygnięcie dla umowy pożyczki, w której jedną stroną jest wspólnik.

    Odmowa, gdy kierunek nie jest jednym z dwóch znanych: program nie zgaduje, kto pożycza."""
    if kierunek == POZYCZKA_OD_WSPOLNIKA:
        return RozstrzygniecieUmowyPozyczki(
            zwolniona=True,
            platnik=None,
            komunikat=(
                "Pożyczka od wspólnika jest zwolniona z PCC (art. 9 pkt 10 lit. i ustawy o PCC): "
                "spółka nie wpisuje pozycji."
            ),
        )
    if kierunek == POZYCZKA_DLA_WSPOLNIKA:
        return RozstrzygniecieUmowyPozyczki(
            zwolniona=False,
            platnik="wspólnik",
            komunikat=(
                "Pożyczka dla wspólnika: spółka nie ma pozycji PCC, a podatek od tej pożyczki "
                "płaci wspólnik (art. 4 pkt 7 ustawy o PCC)."
            ),
        )
    raise ValueError(f"nieznany kierunek pożyczki: {kierunek!r}")


def termin_zaplaty(data_powstania: date) -> date:
    """Dzień ustawowy zapłaty (przed przesunięciem na dzień roboczy)."""
    dni = rejestr_regul.wartosc(rejestr_regul.PCC_ZGLOSZENIE_TERMIN_DNI, data_powstania)
    return data_powstania + timedelta(days=int(dni))


#: Czynności cywilnoprawne JDG, które wpisuje człowiek. Podatek płaci strona
#: wskazana w przepisie: kupujący rzeczy ruchomych (art. 4 pkt 1), biorący
#: pożyczkę (art. 4 pkt 7). Pożyczka udzielona przez JDG nie ma podatku.
ZAKUP_RUCHOMOSCI = "zakup_od_osoby_prywatnej"
POZYCZKA_ZACIAGNIETA = "pozyczka_zaciagnieta"
POZYCZKA_UDZIELONA = "pozyczka_udzielona"


def podatek_od_czynnosci(rodzaj: str, wartosc_grosze: int, na_dzien: date) -> int:
    """Podatek w pełnych złotych od czynności zawartej `na_dzien`. Zero znaczy
    zwolnienie albo brak obowiązku: wołający nie tworzy wtedy pozycji.

    Zwolnienie liczy się od podstawy NIE PRZEKRACZAJĄCEJ kwoty z rejestru, czyli
    kwota równa progowi jest jeszcze zwolniona."""
    if rodzaj == POZYCZKA_UDZIELONA:
        return 0
    if rodzaj == ZAKUP_RUCHOMOSCI:
        prog = rejestr_regul.wartosc(rejestr_regul.PCC_RUCHOMOSCI_PROG_ZWOLNIENIA, na_dzien)
        stawka = rejestr_regul.wartosc(rejestr_regul.PCC_RUCHOMOSCI_STAWKA, na_dzien)
    elif rodzaj == POZYCZKA_ZACIAGNIETA:
        prog = rejestr_regul.wartosc(rejestr_regul.PCC_POZYCZKA_PROG_ZWOLNIENIA, na_dzien)
        stawka = rejestr_regul.wartosc(rejestr_regul.PCC_POZYCZKA_STAWKA, na_dzien)
    else:
        raise ValueError(f"nieznany rodzaj czynności PCC: {rodzaj!r}")
    kwota_zl = Decimal(wartosc_grosze) / Decimal(100)
    if kwota_zl <= prog:
        return 0
    podatek = kwota_zl * stawka
    return int(podatek.quantize(Decimal("1"), rounding=ROUND_HALF_UP))
