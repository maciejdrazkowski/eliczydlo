"""Stawka amortyzacyjna z Wykazu i jej zmiana przez podatnika (art. 22i ustawy o PIT)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import assert_never

from eliczydlo.moduly.kpir.dane_srodki import (
    DaneStawkiIndywidualnej,
    DaneStawkiWykazu,
    RodzajIndywidualny,
    RodzajPodwyzszenia,
)
from eliczydlo.moduly.kpir.podstawy import (
    PIT_22I_2,
    PIT_22I_2_1A,
    PIT_22I_2_1B,
    PIT_22I_2_2,
    PIT_22I_2_3,
    PIT_22I_3,
    PIT_22I_4,
    PIT_22I_5,
    PIT_22I_6,
    PIT_22I_8_2,
    PIT_22I_9,
    PIT_22J_1,
    PIT_22J_1_3,
    PIT_22J_1_3_A,
    PIT_22J_1_3_B,
    PIT_22J_1_4,
    PIT_22J_2_1,
    PIT_22J_2_2,
    PIT_22J_3_1,
    PIT_22J_3_2,
    PIT_22J_4,
)
from eliczydlo.moduly.kpir.reguly_srodki_wspolne import odpisy_pit
from eliczydlo.silnik.firma import Forma, Ksiega
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Stan, Wiersz, Wybor

KLUCZ_WYKAZU = "pit.wykaz_stawek_amortyzacyjnych"
KLUCZ_TERMINU_JPK = "kpir.termin_jpk_rocznego"
OD_WYKAZU = date(2026, 4, 1)
KONIEC_WYKAZU_2026 = date(2026, 12, 31)
OD_2027 = date(2027, 1, 1)

KODY_ODMOW: tuple[str, ...] = (
    "kpir.stawka_inny_symbol",
    "kpir.stawka_dwie_zmiany",
    "kpir.wspolczynnik_grupa",
    "kpir.wspolczynnik_za_wysoki",
    "kpir.wspolczynnik_za_niski",
    "kpir.stawka_ponad_wykaz",
    "kpir.stawka_niedodatnia",
    "kpir.brak_dnia_okolicznosci",
    "kpir.stawka_zly_miesiac",
    "kpir.stawka_za_pozno",
    "kpir.stawka_ryczalt",
    "kpir.indywidualna_nie_pierwszy",
    "kpir.indywidualna_warunki",
    "kpir.indywidualna_brak_daty",
    "kpir.okres_za_krotki",
)


def _wspolczynnik_najwyzszy(rodzaj: RodzajPodwyzszenia) -> tuple[str, Podstawa]:
    match rodzaj:
        case RodzajPodwyzszenia.POGORSZONE:
            return "kpir.wsp_pogorszone", PIT_22I_2_1A
        case RodzajPodwyzszenia.ZLE:
            return "kpir.wsp_zle", PIT_22I_2_1B
        case RodzajPodwyzszenia.INTENSYWNE:
            return "kpir.wsp_intensywne", PIT_22I_2_2
        case RodzajPodwyzszenia.POSTEP_TECHNICZNY:
            return "kpir.wsp_postep", PIT_22I_2_3
        case _:
            assert_never(rodzaj)


def _grupa_dozwolona(rodzaj: RodzajPodwyzszenia, grupa: int) -> bool:
    # Grupy z pierwszej cyfry KŚT: pogorszone i złe warunki dotyczą budynków (1, 2), intensywne maszyn (3 do 8),
    # postęp techniczny tylko maszyn, które się szybko starzeją (4, 5, 6, 8).
    match rodzaj:
        case RodzajPodwyzszenia.POGORSZONE | RodzajPodwyzszenia.ZLE:
            return grupa in (1, 2)
        case RodzajPodwyzszenia.INTENSYWNE:
            return 3 <= grupa <= 8
        case RodzajPodwyzszenia.POSTEP_TECHNICZNY:
            return grupa in (4, 5, 6, 8)
        case _:
            assert_never(rodzaj)


def _nastepny_miesiac(dzien: date) -> tuple[int, int]:
    return (dzien.year + 1, 1) if dzien.month == 12 else (dzien.year, dzien.month + 1)


def _sprawdz_miesiac_podwyzszenia(r: Rachunek, d: DaneStawkiWykazu, rodzaj: RodzajPodwyzszenia, klucz: str) -> None:
    miesiac = (d.miesiac_od.od.year, d.miesiac_od.od.month)
    wprowadzenie = d.data_wprowadzenia
    match rodzaj:
        case RodzajPodwyzszenia.POSTEP_TECHNICZNY:
            # Ust. 4: miesiąc po wprowadzeniu albo styczeń późniejszego roku.
            dozwolony = miesiac == _nastepny_miesiac(wprowadzenie) or (
                miesiac[1] == 1 and miesiac[0] > wprowadzenie.year
            )
            przepisy: tuple[Podstawa, ...] = (PIT_22I_4,)
        case RodzajPodwyzszenia.POGORSZONE | RodzajPodwyzszenia.ZLE | RodzajPodwyzszenia.INTENSYWNE:
            # Ust. 3: miesiąc po późniejszym z dni, gdy warunki się zmieniły i gdy wprowadzono środek.
            okolicznosci = d.dzien_okolicznosci
            if okolicznosci is None:
                raise Odmowa(
                    "kpir.brak_dnia_okolicznosci",
                    "Brakuje dnia, w którym warunki się zmieniły.",
                    "Wpisz ten dzień.",
                    pole="dzien_okolicznosci",
                    przepisy=(PIT_22I_3,),
                )
            pozniejszy = max(okolicznosci, wprowadzenie)
            dozwolony = miesiac == _nastepny_miesiac(pozniejszy)
            przepisy = (PIT_22I_3,)
        case _:
            assert_never(rodzaj)
    r.ustal(klucz, "Miesiąc zmiany podwyższenia jest dozwolony", dozwolony, "miesiąc zmiany wg przepisu", przepisy)
    if not dozwolony:
        raise Odmowa(
            "kpir.stawka_zly_miesiac",
            "Zmiana stawki nie może zacząć się w tym miesiącu.",
            "Wybierz miesiąc dozwolony dla tej zmiany.",
            pole="miesiac_od",
            przepisy=przepisy,
        )


def _sprawdz_miesiac_obnizenia(r: Rachunek, d: DaneStawkiWykazu) -> None:
    # Ust. 5: obniżenie zaczyna się, zmienia albo kończy w miesiącu wprowadzenia albo w styczniu późniejszego roku.
    miesiac = (d.miesiac_od.od.year, d.miesiac_od.od.month)
    wprowadzenie = d.data_wprowadzenia
    dozwolony = miesiac == (wprowadzenie.year, wprowadzenie.month) or (
        miesiac[1] == 1 and miesiac[0] > wprowadzenie.year
    )
    r.ustal("miesiac.obnizenie", "Miesiąc zmiany obniżenia jest dozwolony", dozwolony,
            "miesiąc zmiany wg przepisu", (PIT_22I_5,))
    if not dozwolony:
        raise Odmowa(
            "kpir.stawka_zly_miesiac",
            "Zmiana stawki nie może zacząć się w tym miesiącu.",
            "Wybierz miesiąc dozwolony dla tej zmiany.",
            pole="miesiac_od",
            przepisy=(PIT_22I_5,),
        )


def _stawka(r: Rachunek, d: DaneStawkiWykazu, *, ryczalt: bool) -> Obliczenie:
    if ryczalt and (d.podwyzszenie is RodzajPodwyzszenia.POSTEP_TECHNICZNY or d.stawka_obnizona is not None):
        raise Odmowa(
            "kpir.stawka_ryczalt",
            "Przy ryczałcie nie wolno obniżać stawki ani podwyższać jej z powodu postępu technicznego.",
            "Zostaw stawkę z Wykazu.",
            pole="podwyzszenie",
            przepisy=(PIT_22I_8_2,),
        )

    # Kod wykazu wskazuje wiersz; jego symbol musi obejmować symbol KŚT, a krótszy wiersz odpada, gdy dłuższy bez gwiazdki
    # też pasuje. Wtedy środek trafia do innego wiersza Wykazu.
    tabela = r.tabela(KLUCZ_WYKAZU, r.dzien)
    wiersz = tabela.dla_kodu(d.kod_wykazu)
    dluzszy = any(
        len(w.symbol) > len(wiersz.symbol) and not w.wezszy_niz_rodzaj and d.symbol_kst.startswith(w.symbol)
        for w in tabela.wiersze
    )
    if not d.symbol_kst.startswith(wiersz.symbol) or dluzszy:
        raise Odmowa(
            "kpir.stawka_inny_symbol",
            "Wybrany wiersz Wykazu nie obejmuje tego symbolu KŚT.",
            "Wybierz wiersz z listy dla symbolu.",
            pole="kod_wykazu",
            przepisy=(PIT_22I_2,),
        )
    wykaz = r.wiersz_tabeli(KLUCZ_WYKAZU, kod=d.kod_wykazu, jako="wykaz").kwota("stawka")
    wsp = r.dana("wspolczynnik", "Współczynnik podwyższenia", d.wspolczynnik, Jednostka.ULAMEK)

    if d.podwyzszenie is not None and d.stawka_obnizona is not None:
        raise Odmowa(
            "kpir.stawka_dwie_zmiany",
            "Nie można jednocześnie podwyższyć i obniżyć stawki.",
            "Zostaw jedną zmianę.",
            przepisy=(PIT_22I_6,),
        )
    if d.podwyzszenie is None and d.wspolczynnik != 1:
        raise ValueError("Bez podwyższenia współczynnik musi wynosić 1: błąd programu.")

    zmiana_podwyzszenia = d.podwyzszenie != d.poprzednie_podwyzszenie
    zmiana_obnizenia = d.stawka_obnizona != d.poprzednia_obnizona
    if zmiana_podwyzszenia:
        wymaga_dnia = [
            rodzaj
            for rodzaj in (d.podwyzszenie, d.poprzednie_podwyzszenie)
            if rodzaj is not None and rodzaj is not RodzajPodwyzszenia.POSTEP_TECHNICZNY
        ]
        if wymaga_dnia and d.dzien_okolicznosci is None:
            raise Odmowa(
                "kpir.brak_dnia_okolicznosci",
                "Brakuje dnia, w którym warunki się zmieniły.",
                "Wpisz ten dzień.",
                pole="dzien_okolicznosci",
                przepisy=(PIT_22I_3,),
            )

    if d.podwyzszenie is not None:
        if not _grupa_dozwolona(d.podwyzszenie, int(d.symbol_kst[0])):
            raise Odmowa(
                "kpir.wspolczynnik_grupa",
                "Ten powód podwyższenia nie dotyczy tej grupy środków trwałych.",
                "Wybierz inny powód albo stawkę z Wykazu.",
                pole="podwyzszenie",
                przepisy=(PIT_22I_2,),
            )
        klucz_limitu, podstawa_limitu = _wspolczynnik_najwyzszy(d.podwyzszenie)
        limit = r.przepis(klucz_limitu)
        if not r.porownaj(
            "wspolczynnik_w_granicy", "Współczynnik nie przekracza limitu", wsp, Relacja.NIE_WIEKSZE, limit,
            (podstawa_limitu,),
        ):
            raise Odmowa(
                "kpir.wspolczynnik_za_wysoki",
                "Współczynnik przekracza ustawowy limit.",
                "Wpisz współczynnik do limitu.",
                pole="wspolczynnik",
                przepisy=(podstawa_limitu,),
            )
        if d.wspolczynnik < 1:
            raise Odmowa(
                "kpir.wspolczynnik_za_niski",
                "Współczynnik podwyższenia nie może być mniejszy niż 1.",
                "Aby obniżyć stawkę, podaj stawkę obniżoną.",
                pole="wspolczynnik",
                przepisy=(PIT_22I_2,),
            )

    if zmiana_podwyzszenia:
        if d.podwyzszenie is not None:
            _sprawdz_miesiac_podwyzszenia(r, d, d.podwyzszenie, "miesiac.podwyzszenie_nowe")
        if d.poprzednie_podwyzszenie is not None:
            _sprawdz_miesiac_podwyzszenia(r, d, d.poprzednie_podwyzszenie, "miesiac.podwyzszenie_poprzednie")

    if d.stawka_obnizona is not None:
        if d.stawka_obnizona <= 0:
            raise Odmowa(
                "kpir.stawka_niedodatnia",
                "Stawka musi być większa od zera.",
                "Podaj stawkę większą od zera.",
                pole="stawka_obnizona",
                przepisy=(PIT_22I_5,),
            )
        obnizona = r.dana("stawka_obnizona", "Stawka obniżona", d.stawka_obnizona, Jednostka.ULAMEK)
        if not r.porownaj(
            "obnizenie", "Stawka obniżona nie wyższa niż w Wykazie", obnizona, Relacja.NIE_WIEKSZE, wykaz, (PIT_22I_5,),
        ):
            raise Odmowa(
                "kpir.stawka_ponad_wykaz",
                "Stawka obniżona jest wyższa niż w Wykazie.",
                "Podaj stawkę nie wyższą niż w Wykazie.",
                pole="stawka_obnizona",
                przepisy=(PIT_22I_5,),
            )
        stawka: Kwota = obnizona
    else:
        stawka = wykaz

    if zmiana_obnizenia:
        _sprawdz_miesiac_obnizenia(r, d)

    if d.miesiac_od.od.year <= 2026:
        # Do 2026 r. decyzja musi zapaść najpóźniej w ostatnim dniu miesiąca zmiany.
        koniec = r.koniec_miesiaca("koniec_miesiaca_zmiany", "Koniec miesiąca zmiany", d.miesiac_od.od, (PIT_22I_9,))
        if not r.porownaj_dni(
            "decyzja_w_terminie", "Decyzja nie później niż koniec miesiąca zmiany", d.dzien_decyzji,
            Relacja.NIE_WIEKSZE, koniec, (PIT_22I_9,),
        ):
            raise Odmowa(
                "kpir.stawka_za_pozno",
                "Termin na zmianę stawki za ten rok minął.",
                "Zmień stawkę od stycznia następnego roku.",
                pole="dzien_decyzji",
                przepisy=(PIT_22I_9,),
            )
    else:
        # Od 2027 r. decyzja musi zapaść w terminie przesłania księgi za rok zmiany (ust. 9).
        koniec_roku = r.koniec_roku("koniec_roku_zmiany", "Koniec roku zmiany", d.miesiac_od.od, (PIT_22I_9,))
        termin = r.termin(KLUCZ_TERMINU_JPK, koniec_roku)
        if not r.porownaj_dni(
            "decyzja_w_terminie", "Decyzja w terminie przesłania księgi", d.dzien_decyzji,
            Relacja.NIE_WIEKSZE, termin.dzien, (PIT_22I_9,),
        ):
            raise Odmowa(
                "kpir.stawka_za_pozno",
                "Termin na zmianę stawki za ten rok minął.",
                "Zmień stawkę od stycznia następnego roku.",
                pole="dzien_decyzji",
                przepisy=(PIT_22I_9,),
            )

    roczna = r.iloczyn("stawka_roczna", "Stawka roczna", stawka, wsp, przepisy=(PIT_22I_6,))
    return r.wynik(stawka, wsp, roczna)


def stawka_wykazu(r: Rachunek, d: DaneStawkiWykazu) -> Obliczenie:
    return _stawka(r, d, ryczalt=False)


def stawka_wykazu_2027(r: Rachunek, d: DaneStawkiWykazu) -> Obliczenie:
    return _stawka(r, d, ryczalt=False)


def stawka_wykazu_ryczalt(r: Rachunek, d: DaneStawkiWykazu) -> Obliczenie:
    return _stawka(r, d, ryczalt=True)


GDY_KPIR = Gdy(forma=(Forma.JDG, Forma.SPOLKA_CYWILNA), ksiega=(Ksiega.KPIR, Ksiega.KSIEGI_RACHUNKOWE))
GDY_RYCZALT = Gdy(forma=(Forma.JDG, Forma.SPOLKA_CYWILNA), ksiega=(Ksiega.EWIDENCJA_RYCZALTU,))

WYBOR_STAWKI_WYKAZU = Wybor[DaneStawkiWykazu](
    klucz="kpir.stawka_wykazu",
    od=OD_WYKAZU,
    wiersze=(
        Wiersz(gdy=GDY_KPIR, regula=stawka_wykazu, okno=Okno(OD_WYKAZU, KONIEC_WYKAZU_2026)),
        Wiersz(gdy=GDY_KPIR, regula=stawka_wykazu_2027, okno=Okno(OD_2027, None)),
        Wiersz(gdy=GDY_RYCZALT, regula=stawka_wykazu_ryczalt, okno=Okno(OD_WYKAZU, None)),
        Brak(
            gdy=Gdy(forma=(Forma.SPOLKA_ZOO,)),
            stan=Stan.NIE_DOTYCZY,
            kod="kpir.spolka_cit",
            komunikat="Spółka z o.o. liczy amortyzację według ustawy o CIT.",
            co_dalej="Użyj operacji amortyzacji spółki.",
            okno=Okno(OD_WYKAZU, None),
        ),
    ),
)

WYBORY: tuple[Wybor[DaneStawkiWykazu], ...] = (WYBOR_STAWKI_WYKAZU,)


# Indywidualna stawka (art. 22j): okres nie krótszy niż ustawowy, dla ruchomości i budynków, których warunki
# używania albo ulepszenia są spełnione. Inwestycje w obcych środkach trwałych (ust. 4) nie mają tych warunków.
OD_INDYWIDUALNEJ = date(2025, 1, 9)
KLUCZ_OKRES_INDYWIDUALNY = "kpir.okres_indywidualny"
INWESTYCJE_INDYWIDUALNE = (
    RodzajIndywidualny.INWESTYCJA_BUDYNEK,
    RodzajIndywidualny.INWESTYCJA_RUCHOMOSC,
    RodzajIndywidualny.INWESTYCJA_TRANSPORT,
)
BUDYNKI_INDYWIDUALNE = (
    RodzajIndywidualny.BUDYNEK,
    RodzajIndywidualny.BUDYNEK_KROTKI,
    RodzajIndywidualny.BUDYNEK_NIEMIESZKALNY,
)


def _pelne_lata(od: date, do: date) -> int:
    # Rocznica w dniu wprowadzenia liczy się jako pełny rok, więc porównuje się dni w roku.
    lata = do.year - od.year
    if (do.month, do.day) < (od.month, od.day):
        lata -= 1
    return lata


def _okres_minimalny(r: Rachunek, d: DaneStawkiIndywidualnej, wartosc: Kwota) -> Kwota:
    match d.rodzaj:
        case RodzajIndywidualny.RUCHOMOSC | RodzajIndywidualny.INWESTYCJA_RUCHOMOSC:
            return r.wiersz_tabeli(KLUCZ_OKRES_INDYWIDUALNY, kwota=wartosc, jako="okres_wartosci").kwota("miesiace")
        case RodzajIndywidualny.TRANSPORT | RodzajIndywidualny.INWESTYCJA_TRANSPORT:
            return r.przepis("kpir.okres_transport", jako="okres_transportu")
        case RodzajIndywidualny.BUDYNEK | RodzajIndywidualny.BUDYNEK_KROTKI | RodzajIndywidualny.INWESTYCJA_BUDYNEK:
            if d.rodzaj is RodzajIndywidualny.BUDYNEK:
                lata = r.przepis("kpir.okres_budynek", jako="okres_budynku")
                przepisy: tuple[Podstawa, ...] = (PIT_22J_1_3,)
            elif d.rodzaj is RodzajIndywidualny.BUDYNEK_KROTKI:
                lata = r.przepis("kpir.okres_budynek_krotki", jako="okres_budynku_krotkiego")
                przepisy = (PIT_22J_1_3_A, PIT_22J_1_3_B)
            else:
                lata = r.przepis("kpir.okres_inwestycja_budynek", jako="okres_inwestycji_budynku")
                przepisy = (PIT_22J_4,)
            miesiace = r.przepis("kpir.miesiace_w_roku", jako="miesiace_okresu")
            return r.iloczyn("okres_minimalny_budynku", "Okres minimalny budynku w miesiącach", miesiace, lata,
                             przepisy=przepisy)
        case RodzajIndywidualny.BUDYNEK_NIEMIESZKALNY:
            if d.oddano_pierwszy_raz is None:
                raise Odmowa(
                    "kpir.indywidualna_brak_daty",
                    "Brakuje dnia pierwszego oddania budynku do używania.",
                    "Wpisz ten dzień.",
                    pole="oddano_pierwszy_raz",
                    przepisy=(PIT_22J_1_4,),
                )
            pelne = r.dana(
                "pelne_lata", "Pełne lata od pierwszego oddania",
                Decimal(_pelne_lata(d.oddano_pierwszy_raz, d.data_wprowadzenia)), Jednostka.LATA,
            )
            czterdziesci = r.przepis("kpir.okres_budynek_niemieszkalny", jako="okres_niemieszkalnego")
            pozostale = r.roznica(
                "okres_po_pelnych_latach", "Okres po odliczeniu pełnych lat", czterdziesci, pelne,
                przepisy=(PIT_22J_1_4,),
            )
            minimum = r.przepis("kpir.okres_budynek_niemieszkalny_min", jako="okres_niemieszkalnego_min")
            lata = r.wieksza(
                "najkrotszy_okres_lat", "Najkrótszy okres, nie mniej niż 10 lat", pozostale, minimum,
                przepisy=(PIT_22J_1_4,),
            )
            miesiace = r.przepis("kpir.miesiace_w_roku", jako="miesiace_okresu")
            return r.iloczyn(
                "okres_minimalny_budynku", "Okres minimalny budynku w miesiącach", miesiace, lata,
                przepisy=(PIT_22J_1_4,),
            )
        case _:
            raise ValueError(f"Nieznany rodzaj indywidualny: {d.rodzaj}.")


def stawka_indywidualna(r: Rachunek, d: DaneStawkiIndywidualnej) -> Obliczenie:
    """Stawka indywidualna z okresu amortyzacji, art. 22j ust. 1 do 4."""
    inwestycja = d.rodzaj in INWESTYCJE_INDYWIDUALNE
    # Ust. 4 nie wymaga, by składnik był po raz pierwszy wprowadzony do ewidencji, więc inwestycje tego nie sprawdzają.
    if not inwestycja and not d.pierwszy_raz:
        raise Odmowa(
            "kpir.indywidualna_nie_pierwszy",
            "Stawkę indywidualną można ustalić tylko przy pierwszym wprowadzeniu do ewidencji.",
            "Użyj stawki z Wykazu.",
            pole="pierwszy_raz",
            przepisy=(PIT_22J_1,),
        )
    wartosc = r.dana("wartosc_poczatkowa", "Wartość początkowa", d.wartosc_poczatkowa, Jednostka.ZL)
    if not inwestycja:
        budynek = d.rodzaj in BUDYNKI_INDYWIDUALNE
        if budynek:
            prog_uzywania = r.przepis("kpir.uzywany_budynek", jako="prog_uzywania")
            udzial = r.przepis("kpir.ulepszony_budynek", jako="prog_ulepszenia")
            przepis_uzywania, przepis_ulepszenia = PIT_22J_3_1, PIT_22J_3_2
        else:
            prog_uzywania = r.przepis("kpir.uzywany_ruchomosc", jako="prog_uzywania")
            udzial = r.przepis("kpir.ulepszony_ruchomosc", jako="prog_ulepszenia")
            przepis_uzywania, przepis_ulepszenia = PIT_22J_2_1, PIT_22J_2_2
        uzywany = False
        if d.uzywany_miesiecy is not None:
            miesiace_uzywania = r.dana(
                "uzywany_miesiecy", "Miesiące używania przed nabyciem", Decimal(d.uzywany_miesiecy), Jednostka.MIESIACE,
            )
            uzywany = r.porownaj(
                "uzywany_dosc", "Używany co najmniej tyle miesięcy", miesiace_uzywania, Relacja.NIE_MNIEJSZE,
                prog_uzywania, (przepis_uzywania,),
            )
        ulepszony = False
        if d.wydatki_na_ulepszenie is not None:
            wydatki = r.dana(
                "wydatki_na_ulepszenie", "Wydatki na ulepszenie", d.wydatki_na_ulepszenie, Jednostka.ZL,
            )
            minimum_ulepszenia = r.iloczyn(
                "minimum_ulepszenia", "Udział wartości początkowej", wartosc, udzial, przepisy=(przepis_ulepszenia,),
            )
            ulepszony = r.porownaj(
                "ulepszony_dosc", "Ulepszony co najmniej w podanym udziale", wydatki, Relacja.NIE_MNIEJSZE,
                minimum_ulepszenia, (przepis_ulepszenia,),
            )
        if not (uzywany or ulepszony):
            raise Odmowa(
                "kpir.indywidualna_warunki",
                "Składnik nie spełnia warunków używanego ani ulepszonego.",
                "Podaj okres używania albo wydatki na ulepszenie lub użyj stawki z Wykazu.",
                pole="uzywany_miesiecy",
                przepisy=(PIT_22J_1,),
            )
    okres = r.dana("okres_miesiecy", "Okres amortyzacji", Decimal(d.okres_miesiecy), Jednostka.MIESIACE)
    najkrotszy = _okres_minimalny(r, d, wartosc)
    if not r.porownaj(
        "okres_dozwolony", "Okres nie krótszy niż ustawowy", okres, Relacja.NIE_MNIEJSZE, najkrotszy, (PIT_22J_1,),
    ):
        raise Odmowa(
            "kpir.okres_za_krotki",
            "Wybrany okres amortyzacji jest krótszy niż dozwolony.",
            "Wpisz okres nie krótszy niż wskazany.",
            pole="okres_miesiecy",
            przepisy=(PIT_22J_1,),
        )
    miesiace_w_roku = r.przepis("kpir.miesiace_w_roku", jako="miesiace_w_roku")
    stawka = r.iloraz("stawka", "Stawka amortyzacji", miesiace_w_roku, okres, przepisy=(PIT_22J_1,))
    return r.wynik(stawka, najkrotszy)


WYBOR_STAWKI_INDYWIDUALNEJ = Wybor[DaneStawkiIndywidualnej](
    klucz="kpir.stawka_indywidualna",
    od=OD_INDYWIDUALNEJ,
    wiersze=odpisy_pit(stawka_indywidualna, Okno(OD_INDYWIDUALNEJ, None)),
)
