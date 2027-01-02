"""Inwentaryzacja: metoda, częstotliwość, okno i odstąpienie od inwentaryzacji (UoR art. 26 ust. 1, 3, 4 i 5)."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.ksiegi.dane_inwentaryzacja import (
    DaneInwentaryzacji,
    DaneOdstapienia,
    DaneRoznicy,
    Odstapienie,
    PowodInwentaryzacji,
    RodzajSkladnika,
)
from eliczydlo.moduly.ksiegi.podstawy import (
    OD,
    UOR_12_3B,
    UOR_26_1,
    UOR_26_1_1,
    UOR_26_1_2,
    UOR_26_1_3,
    UOR_26_3_1,
    UOR_26_3_2,
    UOR_26_3_3,
    UOR_26_4,
    UOR_26_5_2,
    UOR_26_5_3,
    UOR_27_2,
)
from eliczydlo.moduly.ksiegi.reguly_wspolne import brak_ksiag
from eliczydlo.silnik.firma import Forma, Ksiega
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.okres import Okno, dzien_przed
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

# Dziewięć pierwszych rodzajów liczy się spisem z natury, a część pozostałych potwierdzeniem salda.
_SPIS_Z_NATURY = (
    RodzajSkladnika.GOTOWKA,
    RodzajSkladnika.PAPIERY_MATERIALNE,
    RodzajSkladnika.ZAPASY,
    RodzajSkladnika.ZAPASY_STRZEZONE,
    RodzajSkladnika.SRODKI_TRWALE,
    RodzajSkladnika.SRODKI_TRWALE_STRZEZONE,
    RodzajSkladnika.NIERUCHOMOSC,
    RodzajSkladnika.NIERUCHOMOSC_INWESTYCYJNA,
    RodzajSkladnika.MASZYNY_W_BUDOWIE,
)
_POTWIERDZENIE_SALDA = (
    RodzajSkladnika.RACHUNEK_BANKOWY,
    RodzajSkladnika.NALEZNOSC,
    RodzajSkladnika.POZYCZKA_UDZIELONA,
    RodzajSkladnika.POWIERZONE_KONTRAHENTOM,
)
# Dla tych rodzajów przy końcu roku nie ma okna z art. 26 ust. 3 pkt 1, więc liczy się dzień inwentaryzacji.
_BEZ_OKNA = (RodzajSkladnika.GOTOWKA, RodzajSkladnika.RACHUNEK_BANKOWY, RodzajSkladnika.PAPIERY_MATERIALNE)
_SRODKI_STRZEZONE = (
    RodzajSkladnika.SRODKI_TRWALE_STRZEZONE,
    RodzajSkladnika.NIERUCHOMOSC,
    RodzajSkladnika.NIERUCHOMOSC_INWESTYCYJNA,
)


def _dzien_inwentaryzacji(r: Rachunek, d: DaneInwentaryzacji) -> date:
    if d.powod is PowodInwentaryzacji.KONIEC_ROKU:
        dzien = d.data_zdarzenia
        przepis = UOR_26_1
        opis = "Ostatni dzień roku obrotowego."
    elif d.powod is PowodInwentaryzacji.ZAKONCZENIE_DZIALALNOSCI:
        dzien = d.data_zdarzenia
        przepis = UOR_26_4
        opis = "Dzień zakończenia działalności."
    else:
        # Dzień przed likwidacją albo upadłością, bo stan trzeba ustalić zanim jednostka przestanie działać.
        dzien = dzien_przed(d.data_zdarzenia)
        przepis = UOR_26_4
        opis = "Dzień poprzedzający postawienie w stan likwidacji albo ogłoszenie upadłości."
    r.ustal("dzien_inwentaryzacji", "Dzień, na który ustala się stan", dzien, opis, (przepis,))
    return dzien


def _metoda(r: Rachunek, d: DaneInwentaryzacji) -> None:
    # Gdy spis albo potwierdzenie nie są możliwe, metodą staje się weryfikacja z art. 26 ust. 1 pkt 3.
    podstawowa = d.rodzaj in _SPIS_Z_NATURY or d.rodzaj in _POTWIERDZENIE_SALDA
    if podstawowa and not d.metoda_podstawowa_niemozliwa:
        if d.rodzaj in _SPIS_Z_NATURY:
            metoda, przepis, opis = "SPIS", UOR_26_1_1, "Spis z natury."
        else:
            metoda, przepis, opis = "POTWIERDZENIE_SALDA", UOR_26_1_2, "Potwierdzenie salda."
    else:
        metoda, przepis = "WERYFIKACJA", UOR_26_1_3
        opis = "Porównanie danych ksiąg z dokumentami i weryfikacja wartości."
    r.ustal("metoda", "Metoda inwentaryzacji", metoda, opis, (przepis,))


def _fakt_lat(d: DaneInwentaryzacji) -> tuple[str, Podstawa] | None:
    # Częstotliwość z przepisów dotyczy tylko spisu przy końcu roku, a nie przy zakończeniu albo likwidacji.
    if d.powod is not PowodInwentaryzacji.KONIEC_ROKU:
        return None
    if d.rodzaj is RodzajSkladnika.ZAPASY_STRZEZONE:
        return "ksiegi.inwentaryzacja_zapasy_strzezone_lata", UOR_26_3_2
    if d.rodzaj in _SRODKI_STRZEZONE:
        return "ksiegi.inwentaryzacja_srodki_strzezone_lata", UOR_26_3_3
    return None


def _czestotliwosc(r: Rachunek, d: DaneInwentaryzacji) -> None:
    lata = _fakt_lat(d)
    if lata is None:
        przepis = UOR_26_1 if d.powod is PowodInwentaryzacji.KONIEC_ROKU else UOR_26_4
        r.ustal(
            "wymagana", "Inwentaryzacja wymagana", True,
            "Częstotliwość z przepisów nie dotyczy tego składnika albo powodu.", (przepis,),
        )
        return
    klucz, przepis = lata
    if d.data_poprzedniej is None:
        r.ustal(
            "wymagana", "Inwentaryzacja wymagana", True,
            "Nie było poprzedniej inwentaryzacji tego składnika.", (przepis,),
        )
        return
    # Spis, który wypadłby po następnym końcu roku, trzeba zrobić teraz, bo kolejny termin już go nie obejmie.
    kolejna = r.przesun(
        "termin_kolejnej", "Termin kolejnej inwentaryzacji", d.data_poprzedniej, r.przepis(klucz), (przepis,),
    )
    r.porownaj_dni(
        "wymagana", "Inwentaryzacja wymagana", kolejna, Relacja.MNIEJSZE, d.nastepny_dzien_bilansowy, (przepis,),
    )


def _okno(r: Rachunek, d: DaneInwentaryzacji, dzien: date) -> None:
    if d.powod is PowodInwentaryzacji.KONIEC_ROKU and d.rodzaj not in _BEZ_OKNA:
        termin = r.termin("ksiegi.termin_inwentaryzacji", dzien)
        if termin.najwczesniej is None:
            raise ValueError("Termin inwentaryzacji bez najwcześniejszego dnia nie wyznacza okna.")
        rozpocznij, zakoncz = termin.najwczesniej, termin.dzien
        opis_poczatku = "Rozpoczęto niewcześniej niż 3 miesiące przed końcem roku obrotowego."
        opis_konca = "Zakończono do 15 dnia następnego roku."
    else:
        rozpocznij = zakoncz = dzien
        opis_poczatku = opis_konca = "Bez okna: stan ustala się na dzień inwentaryzacji."
    r.ustal("rozpocznij_od", "Inwentaryzację wolno rozpocząć od dnia", rozpocznij, opis_poczatku, (UOR_26_3_1,))
    r.ustal("zakoncz_do", "Inwentaryzację trzeba zakończyć do dnia", zakoncz, opis_konca, (UOR_26_3_1,))


def inwentaryzacja(r: Rachunek, d: DaneInwentaryzacji) -> Obliczenie:
    dzien = _dzien_inwentaryzacji(r, d)
    _metoda(r, d)
    _czestotliwosc(r, d)
    _okno(r, d, dzien)
    return r.wynik()


def _zawieszenie(r: Rachunek, d: DaneOdstapienia) -> None:
    # Zawieszenie bez odpisów pozwala nie zamykać ksiąg, więc także nie trzeba robić inwentaryzacji na koniec roku.
    wolno = d.zawieszona_caly_rok and not d.odpisy_lub_inne_zdarzenia
    opis = (
        "Działalność zawieszona cały rok, bez odpisów i innych zdarzeń, więc księgi nie są zamykane."
        if wolno
        else "Odpisy, inne zdarzenia albo brak pełnego roku zawieszenia nie pozwalają odstąpić."
    )
    r.ustal("wolno_odstapic", "Można odstąpić od inwentaryzacji", wolno, opis, (UOR_26_5_3, UOR_12_3B))


def odstapienie_zoo(r: Rachunek, d: DaneOdstapienia) -> Obliczenie:
    # Spółki kapitałowe są wyjęte z odstąpienia przy połączeniu albo podziale, więc tu nie ma umowy do sprawdzenia.
    if d.powod is Odstapienie.POLACZENIE_LUB_PODZIAL:
        r.ustal(
            "wolno_odstapic", "Można odstąpić od inwentaryzacji", False,
            "Spółka kapitałowa nie odstępuje od inwentaryzacji przy połączeniu albo podziale.", (UOR_26_5_2,),
        )
    else:
        _zawieszenie(r, d)
    return r.wynik()


def odstapienie_osoby(r: Rachunek, d: DaneOdstapienia) -> Obliczenie:
    if d.powod is Odstapienie.POLACZENIE_LUB_PODZIAL:
        r.ustal(
            "wolno_odstapic", "Można odstąpić od inwentaryzacji", d.umowa_pisemna,
            "Przy połączeniu albo podziale potrzebna jest pisemna umowa stron.", (UOR_26_5_2,),
        )
    else:
        _zawieszenie(r, d)
    return r.wynik()


WYBOR_INWENTARYZACJA = Wybor[DaneInwentaryzacji](
    klucz="ksiegi.inwentaryzacja",
    od=OD,
    wiersze=(
        Wiersz(gdy=Gdy(ksiega=(Ksiega.KSIEGI_RACHUNKOWE,)), regula=inwentaryzacja, okno=Okno(OD, None)),
        brak_ksiag(OD),
    ),
)

WYBOR_ODSTAPIENIE = Wybor[DaneOdstapienia](
    klucz="ksiegi.odstapienie_inwentaryzacji",
    od=OD,
    wiersze=(
        Wiersz(gdy=Gdy(forma=(Forma.SPOLKA_ZOO,)), regula=odstapienie_zoo, okno=Okno(OD, None)),
        Wiersz(
            gdy=Gdy(forma=(Forma.JDG, Forma.SPOLKA_CYWILNA), ksiega=(Ksiega.KSIEGI_RACHUNKOWE,)),
            regula=odstapienie_osoby,
            okno=Okno(OD, None),
        ),
        brak_ksiag(OD),
    ),
)


def roznica_inwentaryzacyjna(r: Rachunek, d: DaneRoznicy) -> Obliczenie:
    # Stan ustala się na dzień bilansowy: ruchy po spisie trzeba odjąć, a ruchy po dniu bilansowym dodać.
    spis_po_dniu = r.porownaj_dni(
        "spis_po_dniu", "Spis po dniu ustalenia stanu", d.data_spisu, Relacja.WIEKSZE, d.dzien, (UOR_26_3_1,),
    )
    stwierdzony = r.dana("stan_stwierdzony", "Stan stwierdzony w spisie", d.stan_stwierdzony, Jednostka.ZL)
    zwiekszenia = r.dana("zwiekszenia", "Przychody między spisem a dniem", d.zwiekszenia, Jednostka.ZL)
    zmniejszenia = r.dana("zmniejszenia", "Rozchody między spisem a dniem", d.zmniejszenia, Jednostka.ZL)
    ksiegowy = r.dana("stan_ksiegowy", "Stan księgowy na dzień ustalenia", d.stan_ksiegowy, Jednostka.ZL)
    if spis_po_dniu:
        po_cofnieciu = r.roznica(
            "stan_po_cofnieciu", "Stan stwierdzony bez przychodów po spisie", stwierdzony, zwiekszenia,
            przepisy=(UOR_26_3_1,),
        )
        ustalony = r.suma(
            "stan_ustalony", "Stan ustalony na dzień ustalenia", po_cofnieciu, zmniejszenia, przepisy=(UOR_26_3_1,),
        )
    else:
        po_dodaniu = r.suma(
            "stan_po_dodaniu", "Stan stwierdzony z przychodami", stwierdzony, zwiekszenia, przepisy=(UOR_26_3_1,),
        )
        ustalony = r.roznica(
            "stan_ustalony", "Stan ustalony na dzień ustalenia", po_dodaniu, zmniejszenia, przepisy=(UOR_26_3_1,),
        )
    roznica = r.roznica(
        "roznica", "Różnica między stanem ustalonym a księgowym", ustalony, ksiegowy, przepisy=(UOR_27_2,),
    )
    r.porownaj(
        "nadwyzka", "Nadwyżka: stan ustalony większy od księgowego", ustalony, Relacja.WIEKSZE, ksiegowy,
        (UOR_27_2,),
    )
    r.porownaj(
        "niedobor", "Niedobór: stan ustalony mniejszy od księgowego", ustalony, Relacja.MNIEJSZE, ksiegowy,
        (UOR_27_2,),
    )
    return r.wynik(roznica)


WYBOR_ROZNICA = Wybor[DaneRoznicy](
    klucz="ksiegi.roznica_inwentaryzacyjna",
    od=OD,
    wiersze=(
        Wiersz(gdy=Gdy(ksiega=(Ksiega.KSIEGI_RACHUNKOWE,)), regula=roznica_inwentaryzacyjna, okno=Okno(OD, None)),
        brak_ksiag(OD),
    ),
)

WYBORY: tuple[Wybor[DaneInwentaryzacji] | Wybor[DaneOdstapienia] | Wybor[DaneRoznicy], ...] = (
    WYBOR_INWENTARYZACJA,
    WYBOR_ODSTAPIENIE,
    WYBOR_ROZNICA,
)
