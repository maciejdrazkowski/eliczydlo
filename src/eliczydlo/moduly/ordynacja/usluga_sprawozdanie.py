"""Usługa sprawozdania o terminach zapłaty: odpowiedź za rok danych, wynik reguły i pozycje na liście terminów."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.ordynacja.dane_sprawozdanie import DaneSprawozdania, OznaczSprawozdanie, WynikSprawozdania
from eliczydlo.moduly.ordynacja.reguly_sprawozdanie import KLUCZ_TERMINU, KLUCZ_WYBORU, SPRAWOZDANIE
from eliczydlo.moduly.rdzen import usluga_zapisy as rdzen_zapisy
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz as policz_regule
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.wybor import Stan
from eliczydlo.silnik.zobowiazanie import Zobowiazanie

KODY_ODMOW: tuple[str, ...] = ("ordynacja.sprawozdanie_przyszly_rok",)

RODZAJ = KLUCZ_WYBORU
KOD = "na_liscie"
TAK = "TAK"
NIE = "NIE"
WYLACZONY = "WYLACZONY"
# Obowiązek z art. 13a dotyczy danych podanych od 2023 r., więc lata wcześniejsze nie mają pozycji.
PIERWSZY_ROK_DANYCH = 2023


def _dzien_danych(rok: int) -> date:
    # Odpowiedź i cechy firmy liczy się na 31 grudnia roku, w którym podano dane.
    return date(rok, 12, 31)


def _odpowiedz(k: Kontekst, rok: int) -> str | None:
    wpis = rdzen_zapisy.oswiadczenie(k, RODZAJ, KOD, Okres.rok(rok))
    return None if wpis is None else wpis.wartosc


def _dane_z_odpowiedzi(odpowiedz: str | None) -> DaneSprawozdania:
    match odpowiedz:
        case None:
            return DaneSprawozdania(na_liscie=None, wylaczony=False)
        case "TAK":
            return DaneSprawozdania(na_liscie=True, wylaczony=False)
        case "NIE":
            return DaneSprawozdania(na_liscie=False, wylaczony=False)
        case "WYLACZONY":
            return DaneSprawozdania(na_liscie=True, wylaczony=True)
        case _:
            raise ValueError(f"Oświadczenie sprawozdania ma nieznaną wartość {odpowiedz!r}.")


def _policz(k: Kontekst, rok: int, dane: DaneSprawozdania) -> Obliczenie:
    dzien = _dzien_danych(rok)
    return policz_regule(
        SPRAWOZDANIE,
        dane,
        cechy=k.firma.na_dzien(dzien),
        na_dzien=dzien,
        przepisy=k.przepisy,
    )


def _bool(wartosc: date | bool | str) -> bool:
    if not isinstance(wartosc, bool):
        raise ValueError("Ustalenie o składaniu sprawozdania nie jest wartością logiczną, to błąd programu.")
    return wartosc


def _wartosc_odpowiedzi(p: OznaczSprawozdanie) -> str:
    if not p.na_liscie:
        return NIE
    if p.wylaczony:
        return WYLACZONY
    return TAK


def oznacz_sprawozdanie(k: Kontekst, p: OznaczSprawozdanie) -> WynikSprawozdania:
    dzis = k.zegar.dzis()
    if p.rok > dzis.year:
        raise Odmowa(
            kod="ordynacja.sprawozdanie_przyszly_rok",
            komunikat="Lista za ten rok jeszcze nie powstała.",
            co_dalej="Wpisz rok, w którym podano dane.",
            pole="rok",
        )
    # Odpowiedź dla roku, którego firma nie ma w ogóle albo który nie jest obowiązkowy, nie zapisuje się.
    _policz(k, p.rok, DaneSprawozdania(na_liscie=True, wylaczony=False))
    okres = Okres.rok(p.rok)
    with transakcja(k.conn):
        poprzednie = rdzen_zapisy.oswiadczenie(k, RODZAJ, KOD, okres)
        if poprzednie is not None:
            rdzen_zapisy.cofnij_oswiadczenie(k, poprzednie.id, "Nowa odpowiedź")
        rdzen_zapisy.zapisz_oswiadczenie(k, RODZAJ, KOD, okres, _wartosc_odpowiedzi(p), dzis)
    return sprawozdanie(k, p.rok)


def sprawozdanie(k: Kontekst, rok: int) -> WynikSprawozdania:
    obliczenie = _policz(k, rok, _dane_z_odpowiedzi(_odpowiedz(k, rok)))
    skladane = _bool(obliczenie.ustalenie("skladane").wartosc)
    termin = obliczenie.termin(KLUCZ_TERMINU) if skladane else None
    return WynikSprawozdania(rok=rok, skladane=skladane, termin=termin)


def zobowiazania_sprawozdania(k: Kontekst, okres: Okres) -> tuple[Zobowiazanie, ...]:
    wynik: list[Zobowiazanie] = []
    # Termin za rok danych wypada 30 kwietnia roku następnego, więc sprawdzamy lata o jeden wcześniejsze.
    for rok in range(max(PIERWSZY_ROK_DANYCH, okres.od.year - 1), okres.do.year):
        dzien = _dzien_danych(rok)
        try:
            cechy = k.firma.na_dzien(dzien)
        except Odmowa as odmowa:
            # Firma, która na ten dzień jeszcze nie działała, nie ma sprawozdania za ten rok.
            if odmowa.kod == "firma.brak_cech":
                continue
            raise
        if SPRAWOZDANIE.dostepnosc(cechy, dzien).stan is not Stan.LICZY:
            continue
        odpowiedz = _odpowiedz(k, rok)
        if odpowiedz in (NIE, WYLACZONY):
            continue
        obliczenie = policz_regule(
            SPRAWOZDANIE,
            DaneSprawozdania(na_liscie=True, wylaczony=False),
            cechy=cechy,
            na_dzien=dzien,
            przepisy=k.przepisy,
        )
        termin = obliczenie.termin(KLUCZ_TERMINU)
        if termin is None:
            raise ValueError("Sprawozdanie składane bez terminu to błąd programu.")
        if not okres.od <= termin.dzien <= okres.do:
            continue
        nazwa = (
            "Złóż sprawozdanie o terminach zapłaty"
            if odpowiedz == TAK
            else "Sprawdź, czy składasz sprawozdanie o terminach zapłaty"
        )
        wynik.append(
            Zobowiazanie(
                klucz=KLUCZ_WYBORU,
                nazwa=nazwa,
                kwota=None,
                termin=termin,
                encja="rok",
                encja_id=str(rok),
            )
        )
    return tuple(wynik)
