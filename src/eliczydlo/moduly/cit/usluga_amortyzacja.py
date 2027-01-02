"""Usługi stawek amortyzacyjnych CIT: cztery reguły liczone tabelą wyboru i szukanie wierszy Wykazu po symbolu KŚT."""

from __future__ import annotations

from dataclasses import replace
from datetime import date

from eliczydlo.moduly.cit.dane_amortyzacja import (
    DaneOdpisuCit,
    DaneStawkiIndywidualnejCit,
    DaneStawkiWnip,
    DaneStawkiWykazu,
    DaneZmianyStawki,
    UjetyOdpis,
    UjmijOdpis,
)
from eliczydlo.moduly.cit.dane_roznice import (
    CharakterRoznicy,
    DaneRoznicyAmortyzacji,
    DodajRoznice,
    KategoriaNkup,
    OdwrocRoznice,
    RodzajRoznicy,
)
from eliczydlo.moduly.cit.dane_wartosc_poczatkowa import DanePrzyjeciaCit, DaneUlepszeniaCit
from eliczydlo.moduly.cit.reguly_amortyzacja import WYBOR_ODPIS_PODATKOWY
from eliczydlo.moduly.cit.reguly_roznice import WYBOR_ROZNICY_AMORTYZACJI
from eliczydlo.moduly.cit.usluga_rok import rok_podatkowy
from eliczydlo.moduly.cit.usluga_roznice import dodaj_roznice, odwroc_roznice
from eliczydlo.moduly.cit.reguly_stawki_amortyzacji import (
    WYBOR_STAWKA_INDYWIDUALNA,
    WYBOR_STAWKA_WNIP,
    WYBOR_STAWKA_WYKAZU,
    WYBOR_ZMIANA_STAWKI,
)
from eliczydlo.moduly.cit.reguly_wartosc_poczatkowa import WYBOR_KWALIFIKACJA, WYBOR_ULEPSZENIE, WYBOR_WARTOSC
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.podstawa import Tabela, WierszTabeli
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Wybor


def _licz[D](k: Kontekst, wybor: Wybor[D], dane: D, na_dzien: date) -> Obliczenie:
    return policz(wybor, dane, cechy=k.firma.na_dzien(na_dzien), na_dzien=na_dzien, przepisy=k.przepisy)


# Każda funkcja dostaje `na_dzien` = ostatni dzień roku podatkowego, w którym składnik wprowadzono albo zmieniono stawkę.
# Rok podatkowy ustala wywołujący z profilu CIT, żeby ta usługa nie zależała od usługi roku.


def stawka_wykazu(k: Kontekst, d: DaneStawkiWykazu, na_dzien: date) -> Obliczenie:
    return _licz(k, WYBOR_STAWKA_WYKAZU, d, na_dzien)


def stawka_indywidualna(k: Kontekst, d: DaneStawkiIndywidualnejCit, na_dzien: date) -> Obliczenie:
    return _licz(k, WYBOR_STAWKA_INDYWIDUALNA, d, na_dzien)


def stawka_wnip(k: Kontekst, d: DaneStawkiWnip, na_dzien: date) -> Obliczenie:
    return _licz(k, WYBOR_STAWKA_WNIP, d, na_dzien)


def zmiana_stawki(k: Kontekst, d: DaneZmianyStawki, na_dzien: date) -> Obliczenie:
    return _licz(k, WYBOR_ZMIANA_STAWKI, d, na_dzien)


def wiersze_wykazu(tabela: Tabela, symbol: str) -> tuple[WierszTabeli, ...]:
    """Wiersze Wykazu dla symbolu KŚT: najdłuższy pasujący przedrostek i wszystkie jego trafienia.

    Wybór jednego wiersza zostawia się użytkownikowi, bo stawka zależy od rodzaju środka, a nie od samego symbolu.
    """
    for dlugosc in range(len(symbol), 0, -1):
        trafienia = tabela.dla_symbolu(symbol[:dlugosc])
        if trafienia:
            return trafienia
    return ()


def wartosc_i_kwalifikacja(k: Kontekst, dane: DanePrzyjeciaCit) -> tuple[Obliczenie, Obliczenie]:
    """Wartość początkowa, a potem kwalifikacja z tą wartością.

    Pole `kwalifikacja.wartosc_poczatkowa` podane przez wołającego jest pomijane, bo wartość liczy się tutaj.
    """
    dzien = dane.kwalifikacja.data_przyjecia
    wartosc = _licz(k, WYBOR_WARTOSC, dane.wartosc, dzien)
    kwalifikacja = replace(dane.kwalifikacja, wartosc_poczatkowa=wartosc.kwota("wartosc_poczatkowa").wartosc)
    return wartosc, _licz(k, WYBOR_KWALIFIKACJA, kwalifikacja, dzien)


def ulepszenie(k: Kontekst, dane: DaneUlepszeniaCit, dzien: date) -> Obliczenie:
    return _licz(k, WYBOR_ULEPSZENIE, dane, dzien)


def odpis_miesiaca(k: Kontekst, dane: DaneOdpisuCit) -> Obliczenie:
    """Odpis podatkowy za ratę, liczony na ostatni dzień raty. Niczego nie zapisuje."""
    return _licz(k, WYBOR_ODPIS_PODATKOWY, dane, dane.rata.do)


def ujmij_odpis(k: Kontekst, p: UjmijOdpis) -> UjetyOdpis:
    """Zapisuje różnice odpisu w ewidencji. Wołający trzyma transakcję. Zerowe kwoty nie tworzą wpisów."""
    wynik = _licz(
        k,
        WYBOR_ROZNICY_AMORTYZACJI,
        DaneRoznicyAmortyzacji(odpis_bilansowy=p.odpis_bilansowy, odpis_podatkowy=p.odpis),
        rok_podatkowy(k, p.dzien).do,
    )
    roznice: list[int] = []
    nkup_amortyzacji = wynik.kwota("nkup").wartosc
    if nkup_amortyzacji > 0:
        roznice.append(
            dodaj_roznice(
                k,
                DodajRoznice(
                    rodzaj=RodzajRoznicy.NKUP,
                    zrodlo=p.zrodlo,
                    kategoria=KategoriaNkup.AMORTYZACJA,
                    data_ujecia=p.dzien,
                    kwota=nkup_amortyzacji,
                    opis=f"Odpis bilansowy wyższy od podatkowego: {p.srodek_opis}",
                    charakter=CharakterRoznicy.PRZEJSCIOWY,
                    dekret_id=p.dekret_id,
                ),
            ).id
        )
    koszt_spoza_ksiag = wynik.kwota("koszt_spoza_ksiag").wartosc
    if koszt_spoza_ksiag > 0:
        roznice.append(
            dodaj_roznice(
                k,
                DodajRoznice(
                    rodzaj=RodzajRoznicy.KOSZT_PODATKOWY_SPOZA_KSIAG,
                    zrodlo=p.zrodlo,
                    kategoria=None,
                    data_ujecia=p.dzien,
                    kwota=koszt_spoza_ksiag,
                    opis=f"Odpis podatkowy wyższy od bilansowego: {p.srodek_opis}",
                    dekret_id=p.dekret_id,
                ),
            ).id
        )
    # Część sfinansowana i część samochodowa to osobne koszty niepodatkowe, więc każda dostaje własny wpis.
    for kategoria, kwota, opis in (
        (KategoriaNkup.ODPIS_SFINANSOWANY, p.nkup, "Odpis sfinansowany z dochodów"),
        (KategoriaNkup.SAMOCHOD_ODPIS, p.samochod_nkup, "Odpis samochodu, część niepodatkowa"),
    ):
        if kwota > 0:
            roznice.append(
                dodaj_roznice(
                    k,
                    DodajRoznice(
                        rodzaj=RodzajRoznicy.NKUP,
                        zrodlo=p.zrodlo,
                        kategoria=kategoria,
                        data_ujecia=p.dzien,
                        kwota=kwota,
                        opis=f"{opis}: {p.srodek_opis}",
                        charakter=CharakterRoznicy.TRWALY,
                        dekret_id=p.dekret_id,
                    ),
                ).id
            )
    return UjetyOdpis(tuple(roznice))


def odwroc_odpis(k: Kontekst, roznice: tuple[int, ...], dzien: date) -> None:
    """Pełne odwrócenie każdej różnicy odpisu. Drugie odwrócenie tej samej różnicy odmawia jak przy każdej różnicy."""
    for roznica_id in roznice:
        odwroc_roznice(k, OdwrocRoznice(roznica_id=roznica_id, data_ujecia=dzien))
