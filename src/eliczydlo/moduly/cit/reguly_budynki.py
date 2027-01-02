"""Reguła podatku od przychodów z budynków, art. 24b ustawy o CIT: przychód każdego budynku, podstawa i podatek za miesiąc.

Przychód liczy się z wartości i powierzchni, a mnożenie idzie przed dzieleniem, żeby ułamek nie tracił dokładności.
Podstawę i podatek zaokrągla się do pełnych złotych, jak każe art. 63 § 1 Ordynacji podatkowej.
"""

from __future__ import annotations

from eliczydlo.moduly.cit.dane_budynki import Budynek, DaneBudynki
from eliczydlo.moduly.cit.podstawy import (
    BRAK_FORMA,
    BRAK_RYCZALT,
    CIT_24B_1_3,
    CIT_24B_2,
    CIT_24B_6,
    CIT_24B_7,
    CIT_24B_8,
    CIT_24B_9,
    CIT_24B_10,
    OD_ROKU_PODATKOWEGO,
    OP_63_1,
)
from eliczydlo.silnik.firma import Forma, Opodatkowanie
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

KODY_ODMOW: tuple[str, ...] = ("cit.powierzchnia_bledna",)

_KLUCZ_STAWKA = "cit.budynki_stawka"
_KLUCZ_KWOTA_WOLNA = "cit.budynki_kwota_wolna"
_KLUCZ_PROG = "cit.budynki_prog_powierzchni"
_KLUCZ_TERMIN = "cit.budynki_termin"
_GDY_SPOLKA_CIT = Gdy(forma=(Forma.SPOLKA_ZOO,), opodatkowanie=(Opodatkowanie.CIT,))
_OKNO_OD_ROKU = Okno(OD_ROKU_PODATKOWEGO, None)


def sprawdz_powierzchnie(b: Budynek, numer: int) -> None:
    """Odmowa, gdy całkowita powierzchnia wynosi zero, a oddana albo społeczna jest ujemna albo większa od całkowitej.

    Ta sama kontrola stoi przed liczeniem i przed zapisem, więc zła powierzchnia nie trafia do bazy.
    """
    zla = (
        b.powierzchnia <= 0
        or b.powierzchnia_oddana < 0
        or b.powierzchnia_spoleczna < 0
        or b.powierzchnia_oddana > b.powierzchnia
        or b.powierzchnia_spoleczna > b.powierzchnia
    )
    if zla:
        raise Odmowa(
            kod="cit.powierzchnia_bledna",
            komunikat="Oddana albo społeczna powierzchnia jest większa niż cała albo całkowita wynosi zero.",
            co_dalej="Popraw powierzchnię budynku.",
            pole=f"budynki.{numer}.powierzchnia_oddana",
            przepisy=(CIT_24B_7,),
        )


def _powierzchnie(r: Rachunek, numer: int, b: Budynek) -> tuple[Kwota, Kwota]:
    oddana = r.dana(
        f"budynek.{numer}.oddana", f"Powierzchnia oddana, {b.nazwa}", b.powierzchnia_oddana,
        Jednostka.METRY_KWADRATOWE,
    )
    calkowita = r.dana(
        f"budynek.{numer}.calkowita", f"Powierzchnia całkowita, {b.nazwa}", b.powierzchnia,
        Jednostka.METRY_KWADRATOWE,
    )
    return oddana, calkowita


def _pomijany(r: Rachunek, numer: int, b: Budynek, oddana: Kwota, calkowita: Kwota, prog: Kwota) -> bool:
    # Zwolniony program i udział oddanej powierzchni nie większy niż próg wyłączają budynek z przychodu.
    if b.zwolniony_program:
        r.ustal(
            f"budynek.{numer}.zwolniony", f"Program zwolniony, {b.nazwa}", True,
            "Budynek w programie zwolnionym z podatku.", (CIT_24B_2,),
        )
        return True
    udzial = r.iloraz(f"budynek.{numer}.udzial", f"Udział oddanej powierzchni, {b.nazwa}", oddana, calkowita)
    return r.porownaj(
        f"budynek.{numer}.ponizej_progu", f"Udział nie przekracza progu, {b.nazwa}", udzial, Relacja.NIE_WIEKSZE,
        prog, (CIT_24B_7,),
    )


def _przychod(r: Rachunek, numer: int, b: Budynek, oddana: Kwota, calkowita: Kwota) -> Kwota:
    # Wartość według powierzchni oddanej, ust. 6, a potem według części poza programem społecznym, ust. 8.
    wartosc = r.dana(
        f"budynek.{numer}.wartosc", f"Wartość początkowa, {b.nazwa}", b.wartosc_poczatkowa, Jednostka.ZL,
    )
    wedlug_oddanej = r.proporcja(
        f"budynek.{numer}.wedlug_oddanej", f"Wartość według powierzchni oddanej, {b.nazwa}", wartosc, oddana,
        calkowita, (CIT_24B_6,),
    )
    spoleczna = r.dana(
        f"budynek.{numer}.spoleczna", f"Powierzchnia społeczna, {b.nazwa}", b.powierzchnia_spoleczna,
        Jednostka.METRY_KWADRATOWE,
    )
    poza_programem = r.roznica(
        f"budynek.{numer}.poza_programem", f"Powierzchnia poza programem społecznym, {b.nazwa}",
        calkowita, spoleczna, przepisy=(CIT_24B_8,),
    )
    return r.proporcja(
        f"budynek.{numer}.przychod", f"Przychód z budynku, {b.nazwa}", wedlug_oddanej, poza_programem, calkowita,
        (CIT_24B_8,),
    )


def budynki(r: Rachunek, d: DaneBudynki) -> Obliczenie:
    """Podatek od przychodów z budynków za miesiąc, art. 24b ust. 1, 6 do 9 i 11."""
    stawka = r.przepis(_KLUCZ_STAWKA)
    kwota_wolna_pelna = r.przepis(_KLUCZ_KWOTA_WOLNA)
    prog = r.przepis(_KLUCZ_PROG)
    przychody: list[Kwota] = []
    for numer, b in enumerate(d.budynki):
        sprawdz_powierzchnie(b, numer)
        oddana, calkowita = _powierzchnie(r, numer, b)
        if _pomijany(r, numer, b, oddana, calkowita, prog):
            continue
        przychody.append(_przychod(r, numer, b, oddana, calkowita))

    suma = r.suma("suma_przychodow", "Przychód z budynków", *przychody, przepisy=(CIT_24B_1_3,))
    if d.przychody_powiazanych > 0:
        # Kwota wolna przypada proporcjonalnie do przychodów własnych w sumie z przychodami podmiotów powiązanych, ust. 10.
        powiazane = r.dana(
            "przychody_powiazanych", "Przychody podmiotów powiązanych", d.przychody_powiazanych, Jednostka.ZL,
        )
        razem = r.suma("przychody_razem", "Przychody własne i powiązanych", suma, powiazane, przepisy=(CIT_24B_10,))
        kwota_wolna = r.proporcja("kwota_wolna", "Kwota wolna", kwota_wolna_pelna, suma, razem, (CIT_24B_10,))
    else:
        kwota_wolna = r.suma("kwota_wolna", "Kwota wolna", kwota_wolna_pelna, przepisy=(CIT_24B_9,))

    nadwyzka = r.roznica(
        "podstawa_przed_zaokragleniem", "Przychód pomniejszony o kwotę wolną", suma, kwota_wolna, przepisy=(CIT_24B_9,),
    )
    zero = r.zero("zero_podstawy", "Zero", "Podstawa nie może być ujemna.", (CIT_24B_9,))
    nieujemna = r.wieksza("podstawa_nieujemna", "Podstawa nie mniej niż zero", nadwyzka, zero, przepisy=(CIT_24B_9,))
    podstawa = r.zaokraglij("podstawa", "Podstawa", nieujemna, Zaokraglenie.ZLOTY_OD_50_GR, (CIT_24B_9, OP_63_1))
    podatek_przed = r.iloczyn(
        "podatek_przed_zaokragleniem", "Podatek przed zaokrągleniem", podstawa, stawka, przepisy=(CIT_24B_1_3,),
    )
    podatek = r.zaokraglij(
        "podatek", "Podatek od budynków", podatek_przed, Zaokraglenie.ZLOTY_OD_50_GR, (CIT_24B_1_3, OP_63_1),
    )
    # Termin za miesiąc, ust. 11. Liczy go reguła, żeby ślad pokazał dzień ustawowy i dzień po przesunięciu.
    r.termin(_KLUCZ_TERMIN, d.koniec_miesiaca, wersja_na=r.dzien)
    return r.wynik(suma, kwota_wolna, podstawa, podatek)


WYBOR_BUDYNKI: Wybor[DaneBudynki] = Wybor(
    klucz="cit.budynki",
    od=OD_ROKU_PODATKOWEGO,
    wiersze=(
        Wiersz(gdy=_GDY_SPOLKA_CIT, regula=budynki, okno=_OKNO_OD_ROKU),
        BRAK_RYCZALT,
        BRAK_FORMA,
    ),
)

WYBORY: tuple[Wybor[DaneBudynki], ...] = (WYBOR_BUDYNKI,)
