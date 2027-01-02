"""Stawka amortyzacyjna z Wykazu i jej zmiana przez podatnika (art. 22i ustawy o PIT)."""

from __future__ import annotations

from datetime import date
from typing import assert_never

from eliczydlo.moduly.kpir.dane_srodki import DaneStawkiWykazu, RodzajPodwyzszenia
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
)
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
