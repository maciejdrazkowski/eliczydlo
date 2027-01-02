"""Reguły stawek amortyzacyjnych CIT: Wykaz, indywidualna stawka, wartości niematerialne i zmiana stawki, art. 16i do 16m."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.cit.dane_amortyzacja import (
    DaneStawkiIndywidualnejCit,
    DaneStawkiWnip,
    DaneStawkiWykazu,
    DaneZmianyStawki,
    PrzyczynaWspolczynnika,
    RodzajSkladnika,
    RodzajWnip,
    RodzajZmianyStawki,
)
from eliczydlo.moduly.cit.podstawy import (
    BRAK_FORMA,
    BRAK_RYCZALT,
    CIT_16I_2_1_A,
    CIT_16I_2_1_B,
    CIT_16I_2_2,
    CIT_16I_2_3,
    CIT_16I_3,
    CIT_16I_4,
    CIT_16I_5,
    CIT_16I_9,
    CIT_16I_9_WPROWADZENIE,
    CIT_16J_1,
    CIT_16J_1_1,
    CIT_16J_1_4,
    CIT_16M_1,
    CIT_16M_2,
    OD_ROKU_PODATKOWEGO,
)
from eliczydlo.silnik.firma import Forma, Opodatkowanie
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Regula, Wiersz, Wybor

KLUCZ_WYKAZU = "cit.wykaz_stawek"
KLUCZ_WSPOLCZYNNIKI = "cit.wspolczynniki_stawki"
KLUCZ_OKRESY_INDYWIDUALNE = "cit.okresy_indywidualne"
KLUCZ_PROGI_MASZYN = "cit.progi_maszyn"
KLUCZ_UZYWANY = "cit.uzywany_miesiace"
KLUCZ_ULEPSZONY = "cit.ulepszony_udzial"
KLUCZ_OKRESY_WNIP = "cit.okresy_wnip"
KLUCZ_ZMIANA_PO_ROKU = "cit.zmiana_stawki_po_roku"

KODY_ODMOW: tuple[str, ...] = (
    "cit.stawka_wspolczynnik",
    "cit.stawka_powyzej_wykazu",
    "cit.stawka_indywidualna_warunki",
    "cit.okres_amortyzacji_za_krotki",
    "cit.zmiana_stawki_miesiac",
    "cit.zmiana_stawki_po_terminie",
)

_KOD_WSPOLCZYNNIKA: dict[PrzyczynaWspolczynnika, str] = {
    PrzyczynaWspolczynnika.POGORSZONE: "pogorszone",
    PrzyczynaWspolczynnika.ZLE: "zle",
    PrzyczynaWspolczynnika.INTENSYWNE: "intensywne",
    PrzyczynaWspolczynnika.POSTEP: "postep",
}
_PODSTAWA_WSPOLCZYNNIKA: dict[PrzyczynaWspolczynnika, Podstawa] = {
    PrzyczynaWspolczynnika.POGORSZONE: CIT_16I_2_1_A,
    PrzyczynaWspolczynnika.ZLE: CIT_16I_2_1_B,
    PrzyczynaWspolczynnika.INTENSYWNE: CIT_16I_2_2,
    PrzyczynaWspolczynnika.POSTEP: CIT_16I_2_3,
}
_PODSTAWY_WSPOLCZYNNIKA: tuple[Podstawa, ...] = (CIT_16I_2_1_A, CIT_16I_2_1_B, CIT_16I_2_2, CIT_16I_2_3)
# Pozycje Wykazu, w których wolno podwyższać stawkę danym współczynnikiem, art. 16i ust. 2 pkt 1 do 3.
_POZYCJE_WSPOLCZYNNIKA: dict[PrzyczynaWspolczynnika, frozenset[str]] = {
    PrzyczynaWspolczynnika.POGORSZONE: frozenset({"01", "02"}),
    PrzyczynaWspolczynnika.ZLE: frozenset({"01", "02"}),
    PrzyczynaWspolczynnika.POSTEP: frozenset({"04", "05", "06", "08"}),
    PrzyczynaWspolczynnika.INTENSYWNE: frozenset({"03", "04", "05", "06", "07"}),
}
_KOD_WNIP: dict[RodzajWnip, str] = {
    RodzajWnip.LICENCJA_I_PRAWA_AUTORSKIE: "licencja_i_prawa_autorskie",
    RodzajWnip.LICENCJA_FILMOWA: "licencja_filmowa",
    RodzajWnip.PRACE_ROZWOJOWE: "prace_rozwojowe",
    RodzajWnip.POZOSTALE: "pozostale",
}

_OKNO = Okno(OD_ROKU_PODATKOWEGO, None)


def _odmowa_wspolczynnika(przepisy: tuple[Podstawa, ...]) -> Odmowa:
    return Odmowa(
        kod="cit.stawka_wspolczynnik",
        komunikat="Współczynnik jest niedozwolony dla tego środka.",
        co_dalej="Wpisz współczynnik z podanego zakresu.",
        pole="wspolczynnik",
        przepisy=przepisy,
    )


def _wspolczynnik_dozwolony(przyczyna: PrzyczynaWspolczynnika, kod_pozycji: str, symbol: str) -> bool:
    # Morski tabor pływający (symbole KŚT 77, 770, 773) jest wyłączony z podwyższenia intensywnego, art. 16i ust. 2 pkt 2.
    if przyczyna is PrzyczynaWspolczynnika.INTENSYWNE and symbol.startswith("77"):
        return False
    return kod_pozycji in _POZYCJE_WSPOLCZYNNIKA[przyczyna]


def stawka_wykazu(r: Rachunek, d: DaneStawkiWykazu) -> Obliczenie:
    """Stawka z Wykazu, podwyższona współczynnikiem albo obniżona, art. 16i ust. 2 i 5."""
    wiersz = r.tabela(KLUCZ_WYKAZU).dla_kodu(d.kod_wiersza)
    stawka = r.wiersz_tabeli(KLUCZ_WYKAZU, kod=d.kod_wiersza, jako="stawka_wykazu").kwota("stawka")
    if d.przyczyna is PrzyczynaWspolczynnika.BRAK:
        if d.wspolczynnik is not None:
            raise _odmowa_wspolczynnika(_PODSTAWY_WSPOLCZYNNIKA)
        return r.wynik(stawka)
    if d.przyczyna is PrzyczynaWspolczynnika.OBNIZENIE:
        if d.stawka_obnizona is None:
            raise ValueError("Obniżenie stawki wymaga stawki obniżonej.")
        obnizona = r.dana("stawka_obnizona", "Stawka obniżona", d.stawka_obnizona, Jednostka.ULAMEK)
        if not r.porownaj(
            "nie_wyzsza_niz_wykaz",
            "Stawka obniżona nie wyższa niż w Wykazie",
            obnizona,
            Relacja.NIE_WIEKSZE,
            stawka,
            (CIT_16I_5,),
        ):
            raise Odmowa(
                kod="cit.stawka_powyzej_wykazu",
                komunikat="Obniżona stawka nie może być wyższa niż w Wykazie.",
                co_dalej="Wpisz niższą stawkę.",
                pole="stawka_obnizona",
                przepisy=(CIT_16I_5,),
            )
        return r.wynik(obnizona)
    podstawa = _PODSTAWA_WSPOLCZYNNIKA[d.przyczyna]
    if d.wspolczynnik is None or not _wspolczynnik_dozwolony(d.przyczyna, wiersz.kod.split("_")[0], wiersz.symbol):
        raise _odmowa_wspolczynnika((podstawa,))
    najwyzszy = r.wiersz_tabeli(
        KLUCZ_WSPOLCZYNNIKI, kod=_KOD_WSPOLCZYNNIKA[d.przyczyna], jako="najwyzszy_wspolczynnik"
    ).kwota("najwyzszy")
    wspolczynnik = r.dana("wspolczynnik", "Współczynnik podwyższenia", d.wspolczynnik, Jednostka.ULAMEK)
    jeden = r.dana("jeden", "Współczynnik nie niższy niż 1", Decimal(1), Jednostka.ULAMEK)
    nie_wyzszy = r.porownaj(
        "nie_wyzszy_niz_tabela",
        "Współczynnik nie wyższy niż w tabeli",
        wspolczynnik,
        Relacja.NIE_WIEKSZE,
        najwyzszy,
        (podstawa,),
    )
    nie_nizszy = r.porownaj(
        "nie_nizszy_niz_jeden",
        "Współczynnik nie niższy niż 1",
        wspolczynnik,
        Relacja.NIE_MNIEJSZE,
        jeden,
        (podstawa,),
    )
    if not (nie_wyzszy and nie_nizszy):
        raise _odmowa_wspolczynnika((podstawa,))
    podwyzszona = r.iloczyn(
        "stawka_podwyzszona", "Stawka z Wykazu razy współczynnik", stawka, wspolczynnik, przepisy=(podstawa,)
    )
    return r.wynik(podwyzszona)


def pelne_lata(od: date, do: date) -> int:
    """Liczba pełnych lat od dnia `od` do dnia `do`. Niepełny rok się nie liczy."""
    lata = do.year - od.year
    if (do.month, do.day) < (od.month, od.day):
        lata -= 1
    return lata


def _najkrotszy_okres_indywidualny(r: Rachunek, d: DaneStawkiIndywidualnejCit, wartosc: Kwota) -> Kwota:
    """Najkrótszy okres z tabel art. 16j ust. 1. Budynek 2,5 % ma okres pomniejszony o pełne lata od pierwszego oddania."""
    match d.rodzaj:
        case RodzajSkladnika.MASZYNA_GRUPY_3_6_8:
            prog = r.wiersz_tabeli(KLUCZ_PROGI_MASZYN, kwota=wartosc, jako="prog_maszyny")
            return r.wiersz_tabeli(KLUCZ_OKRESY_INDYWIDUALNE, kod=prog.kod, jako="okres_maszyny").kwota("miesiace")
        case RodzajSkladnika.SRODEK_TRANSPORTU:
            return r.wiersz_tabeli(KLUCZ_OKRESY_INDYWIDUALNE, kod="transport", jako="okres_transportu").kwota(
                "miesiace"
            )
        case RodzajSkladnika.BUDYNEK_LUB_BUDOWLA:
            return r.wiersz_tabeli(KLUCZ_OKRESY_INDYWIDUALNE, kod="budynek", jako="okres_budynku").kwota("miesiace")
        case RodzajSkladnika.BUDYNEK_TRZYLETNI:
            return r.wiersz_tabeli(
                KLUCZ_OKRESY_INDYWIDUALNE, kod="budynek_trzyletni", jako="okres_budynku_trzyletniego"
            ).kwota("miesiace")
        case RodzajSkladnika.BUDYNEK_STAWKA_2_5:
            if d.oddano_pierwszy_raz is None:
                raise ValueError("Budynek ze stawką 2,5 % wymaga daty pierwszego oddania do używania.")
            najmniej = r.wiersz_tabeli(
                KLUCZ_OKRESY_INDYWIDUALNE, kod="budynek_2_5_najmniej", jako="okres_2_5_najmniej"
            ).kwota("miesiace")
            calosc = r.wiersz_tabeli(
                KLUCZ_OKRESY_INDYWIDUALNE, kod="budynek_2_5_calosc", jako="okres_2_5_calosc"
            ).kwota("miesiace")
            lata = pelne_lata(d.oddano_pierwszy_raz, d.wprowadzono)
            odjete = r.dana(
                "odjete_miesiace",
                "Miesiące za pełne lata od pierwszego oddania",
                Decimal(12 * lata),
                Jednostka.MIESIACE,
            )
            pozostale = r.roznica(
                "okres_po_pelnych_latach",
                "Okres po odliczeniu pełnych lat",
                calosc,
                odjete,
                przepisy=(CIT_16J_1_4,),
            )
            return r.wieksza(
                "najkrotszy_okres_2_5",
                "Najkrótszy okres, nie mniej niż 10 lat",
                pozostale,
                najmniej,
                przepisy=(CIT_16J_1_4,),
            )
        case _:
            raise ValueError(f"Nieznany rodzaj składnika: {d.rodzaj}.")


def stawka_indywidualna(r: Rachunek, d: DaneStawkiIndywidualnejCit) -> Obliczenie:
    """Indywidualna stawka dla używanego albo ulepszonego środka, art. 16j ust. 1 do 3."""
    if not d.pierwszy_raz_w_ewidencji:
        raise Odmowa(
            kod="cit.stawka_indywidualna_warunki",
            komunikat="Środek nie jest używany ani ulepszony w rozumieniu ustawy.",
            co_dalej="Użyj stawki z Wykazu.",
            pole="pierwszy_raz_w_ewidencji",
            przepisy=(CIT_16J_1,),
        )
    budynek = d.rodzaj in (
        RodzajSkladnika.BUDYNEK_LUB_BUDOWLA,
        RodzajSkladnika.BUDYNEK_TRZYLETNI,
        RodzajSkladnika.BUDYNEK_STAWKA_2_5,
    )
    kod_warunkow = "budynek" if budynek else "ogolne"
    prog_miesiecy = r.wiersz_tabeli(KLUCZ_UZYWANY, kod=kod_warunkow, jako="prog_uzywania").kwota("miesiace")
    udzial = r.wiersz_tabeli(KLUCZ_ULEPSZONY, kod=kod_warunkow, jako="prog_ulepszenia").kwota("udzial")
    wartosc = r.dana("wartosc_poczatkowa", "Wartość początkowa", d.wartosc_poczatkowa, Jednostka.ZL)
    uzywany = False
    if d.uzywany_miesiecy is not None:
        miesiace = r.dana(
            "uzywany_miesiecy", "Miesiące używania przed nabyciem", Decimal(d.uzywany_miesiecy), Jednostka.MIESIACE
        )
        uzywany = r.porownaj(
            "uzywany_dosc",
            "Używany co najmniej tyle miesięcy",
            miesiace,
            Relacja.NIE_MNIEJSZE,
            prog_miesiecy,
            (CIT_16J_1_1,),
        )
    ulepszony = False
    if d.wydatki_na_ulepszenie is not None:
        wydatki = r.dana("wydatki_na_ulepszenie", "Wydatki na ulepszenie", d.wydatki_na_ulepszenie, Jednostka.ZL)
        minimum = r.iloczyn(
            "minimum_ulepszenia", "Udział wartości początkowej", wartosc, udzial, przepisy=(CIT_16J_1_1,)
        )
        ulepszony = r.porownaj(
            "ulepszony_dosc",
            "Ulepszony co najmniej w podanym udziale",
            wydatki,
            Relacja.NIE_MNIEJSZE,
            minimum,
            (CIT_16J_1_1,),
        )
    if not (uzywany or ulepszony):
        raise Odmowa(
            kod="cit.stawka_indywidualna_warunki",
            komunikat="Środek nie jest używany ani ulepszony w rozumieniu ustawy.",
            co_dalej="Użyj stawki z Wykazu.",
            pole="uzywany_miesiecy",
            przepisy=(CIT_16J_1,),
        )
    okres = r.dana("okres_miesiecy", "Okres amortyzacji", Decimal(d.okres_miesiecy), Jednostka.MIESIACE)
    najkrotszy = _najkrotszy_okres_indywidualny(r, d, wartosc)
    if not r.porownaj(
        "okres_nie_krotszy", "Okres nie krótszy niż ustawowy", okres, Relacja.NIE_MNIEJSZE, najkrotszy, (CIT_16J_1,)
    ):
        raise Odmowa(
            kod="cit.okres_amortyzacji_za_krotki",
            komunikat="Okres amortyzacji jest krótszy niż ustawowy.",
            co_dalej="Wpisz co najmniej podaną liczbę miesięcy.",
            pole="okres_miesiecy",
            przepisy=(CIT_16J_1,),
        )
    dwanascie = r.dana("dwanascie_miesiecy", "Miesięcy w roku", Decimal(12), Jednostka.MIESIACE)
    stawka = r.iloraz("stawka", "Stawka amortyzacji", dwanascie, okres, przepisy=(CIT_16J_1,))
    najkrotszy_wynik = r.mniejsza("najkrotszy_okres", "Najkrótszy okres z tabeli", najkrotszy, przepisy=(CIT_16J_1,))
    return r.wynik(najkrotszy_wynik, stawka)


def stawka_wnip(r: Rachunek, d: DaneStawkiWnip) -> Obliczenie:
    """Stawka dla wartości niematerialnej i prawnej na cały okres amortyzacji, art. 16m i 16i ust. 3."""
    najkrotszy = r.wiersz_tabeli(KLUCZ_OKRESY_WNIP, kod=_KOD_WNIP[d.rodzaj], jako="okres_wnip").kwota("miesiace")
    wymagany = najkrotszy
    if d.rodzaj is RodzajWnip.LICENCJA_FILMOWA and d.okres_umowy_miesiecy is not None:
        umowa = r.dana("okres_umowy", "Okres używania z umowy", Decimal(d.okres_umowy_miesiecy), Jednostka.MIESIACE)
        if r.porownaj(
            "umowa_krotsza", "Okres z umowy krótszy niż ustawowy", umowa, Relacja.MNIEJSZE, najkrotszy, (CIT_16M_2,)
        ):
            wymagany = umowa
    okres = r.dana("okres_miesiecy", "Okres amortyzacji", Decimal(d.okres_miesiecy), Jednostka.MIESIACE)
    if not r.porownaj(
        "okres_nie_krotszy", "Okres nie krótszy niż ustawowy", okres, Relacja.NIE_MNIEJSZE, wymagany, (CIT_16M_1,)
    ):
        raise Odmowa(
            kod="cit.okres_amortyzacji_za_krotki",
            komunikat="Okres amortyzacji jest krótszy niż ustawowy.",
            co_dalej="Wpisz co najmniej podaną liczbę miesięcy.",
            pole="okres_miesiecy",
            przepisy=(CIT_16M_1,),
        )
    dwanascie = r.dana("dwanascie_miesiecy", "Miesięcy w roku", Decimal(12), Jednostka.MIESIACE)
    stawka = r.iloraz("stawka", "Stawka amortyzacji na cały okres", dwanascie, okres, przepisy=(CIT_16M_1,))
    return r.wynik(stawka)


def _podstawa_zmiany(d: DaneZmianyStawki) -> Podstawa:
    if d.rodzaj is RodzajZmianyStawki.OBNIZENIE:
        return CIT_16I_5
    if d.przyczyna is PrzyczynaWspolczynnika.POSTEP:
        return CIT_16I_4
    return CIT_16I_3


def _pierwszy_dzien_miesiaca(dzien: date) -> date:
    return dzien.replace(day=1)


def _pierwszy_dzien_nastepnego_miesiaca(dzien: date) -> date:
    if dzien.month == 12:
        return date(dzien.year + 1, 1, 1)
    return date(dzien.year, dzien.month + 1, 1)


def _dozwolone_miesiace(d: DaneZmianyStawki) -> frozenset[date]:
    """Pierwsze dni miesięcy, od których wolno zmienić stawkę, według art. 16i ust. 3 do 5."""
    nastepny_rok = date(d.wprowadzono.year + 1, 1, 1)
    if d.rodzaj is RodzajZmianyStawki.OBNIZENIE:
        return frozenset({_pierwszy_dzien_miesiaca(d.wprowadzono), nastepny_rok})
    if d.przyczyna is PrzyczynaWspolczynnika.POSTEP:
        return frozenset({_pierwszy_dzien_nastepnego_miesiaca(d.wprowadzono), nastepny_rok})
    if d.przyczyna in (
        PrzyczynaWspolczynnika.POGORSZONE,
        PrzyczynaWspolczynnika.ZLE,
        PrzyczynaWspolczynnika.INTENSYWNE,
    ):
        # Dzień okoliczności to wystąpienie warunków przy podwyższeniu albo ustanie przy rezygnacji.
        if d.dzien_okolicznosci is None:
            raise ValueError("Zmiana stawki z powodu warunków wymaga dnia okoliczności.")
        return frozenset({_pierwszy_dzien_nastepnego_miesiaca(d.dzien_okolicznosci)})
    return frozenset()


def _odmowa_miesiaca(przepis: Podstawa) -> Odmowa:
    return Odmowa(
        kod="cit.zmiana_stawki_miesiac",
        komunikat="Od tego miesiąca stawki nie można zmienić.",
        co_dalej="Wybierz dopuszczalny miesiąc.",
        pole="od_miesiaca",
        przepisy=(przepis,),
    )


def zmiana_stawki(r: Rachunek, d: DaneZmianyStawki) -> Obliczenie:
    """Podwyższenie, obniżenie albo rezygnacja ze stawki w roku podatkowym, art. 16i ust. 3 do 5, 8 i 9."""
    podstawa = _podstawa_zmiany(d)
    if d.dzialalnosc_zwolniona or d.od_miesiaca.od not in _dozwolone_miesiace(d):
        raise _odmowa_miesiaca(podstawa)
    ust_9 = r.obowiazuje(KLUCZ_ZMIANA_PO_ROKU, d.poczatek_roku, jako="zmiana_po_roku")
    if ust_9:
        w_terminie = r.porownaj_dni(
            "zmiana_do_terminu",
            "Zmiana nie później niż termin zeznania za rok",
            d.dzien_zmiany,
            Relacja.NIE_WIEKSZE,
            d.termin_zeznania,
            (CIT_16I_9, CIT_16I_9_WPROWADZENIE),
        )
    else:
        # Przed 2027 r. przepis nie podaje granicy, więc przyjmuje się ostrożniej koniec miesiąca, od którego zmiana działa.
        w_terminie = r.porownaj_dni(
            "zmiana_do_konca_miesiaca",
            "Zmiana nie później niż koniec miesiąca, od którego działa",
            d.dzien_zmiany,
            Relacja.NIE_WIEKSZE,
            d.od_miesiaca.do,
            (CIT_16I_9,),
        )
    if not w_terminie:
        raise Odmowa(
            kod="cit.zmiana_stawki_po_terminie",
            komunikat="Minął termin zeznania za ten rok.",
            co_dalej="Zmień stawkę od następnego roku.",
            pole="dzien_zmiany",
            przepisy=(CIT_16I_9,),
        )
    r.ustal("dozwolona", "Zmiana stawki dozwolona", True, "Zmiana w terminie i od dopuszczalnego miesiąca.", (podstawa,))
    return r.wynik()


def _wiersze[D](regula: Regula[D]) -> tuple[Wiersz[D] | Brak, ...]:
    return (
        Wiersz(
            gdy=Gdy(forma=(Forma.SPOLKA_ZOO,), opodatkowanie=(Opodatkowanie.CIT,)),
            regula=regula,
            okno=_OKNO,
        ),
        BRAK_RYCZALT,
        BRAK_FORMA,
    )


WYBOR_STAWKA_WYKAZU: Wybor[DaneStawkiWykazu] = Wybor(
    klucz="cit.stawka_wykazu", od=OD_ROKU_PODATKOWEGO, wiersze=_wiersze(stawka_wykazu)
)
WYBOR_STAWKA_INDYWIDUALNA: Wybor[DaneStawkiIndywidualnejCit] = Wybor(
    klucz="cit.stawka_indywidualna", od=OD_ROKU_PODATKOWEGO, wiersze=_wiersze(stawka_indywidualna)
)
WYBOR_STAWKA_WNIP: Wybor[DaneStawkiWnip] = Wybor(
    klucz="cit.stawka_wnip", od=OD_ROKU_PODATKOWEGO, wiersze=_wiersze(stawka_wnip)
)
WYBOR_ZMIANA_STAWKI: Wybor[DaneZmianyStawki] = Wybor(
    klucz="cit.zmiana_stawki", od=OD_ROKU_PODATKOWEGO, wiersze=_wiersze(zmiana_stawki)
)

WYBORY: tuple[
    Wybor[DaneStawkiWykazu] | Wybor[DaneStawkiIndywidualnejCit] | Wybor[DaneStawkiWnip] | Wybor[DaneZmianyStawki],
    ...,
] = (WYBOR_STAWKA_WYKAZU, WYBOR_STAWKA_INDYWIDUALNA, WYBOR_STAWKA_WNIP, WYBOR_ZMIANA_STAWKI)
