"""Przykłady operacji odsetek, oprocentowania, stawki, ulg i umorzenia modułu ordynacji.

Dane są fikcyjne. Wartości z wynikiem pochodzą z przykładów planu N11 (odsetki ustawowe 11-07 i 11-13, koszty egzekucji
11-16, milczące umorzenie 2-30). Odmowy biorą kod z usługi, a dla oprocentowania i ulg daty z przykładów planu.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.ordynacja.dane_odsetki import WynikOdsetek
from eliczydlo.moduly.ordynacja.dane_ulgi import WynikUmorzenia
from eliczydlo.moduly.ordynacja.operacje_naleznosci import WynikKosztowEgzekucji, WynikOdsetekNaleznosci
from eliczydlo.silnik.kontekst import Kontekst
from tests.operacje.przyklad import PrzykladOperacji


def _bez_stanu(k: Kontekst) -> None:
    """Odczyty liczą z samych pól polecenia, więc przykład nie przygotowuje stanu firmy."""


PRZYKLADY: tuple[PrzykladOperacji, ...] = (
    PrzykladOperacji(
        klucz="ordynacja.odsetki",
        opis="Zapłata w dniu terminu: zwłoki nie ma, więc odsetki są zerem z powodem braku dni.",
        przygotuj=_bez_stanu,
        teksty=(
            ("kwota", "10000.00"),
            ("termin", "2026-04-01"),
            ("zaplata", "2026-04-01"),
            ("rodzaj", "PODSTAWOWA"),
        ),
        wynik=WynikOdsetek(
            odsetki_surowe=Decimal("0"),
            odsetki_naliczone=Decimal("0"),
            odsetki=Decimal("0"),
        ),
    ),
    PrzykladOperacji(
        klucz="ordynacja.odsetki",
        opis="Kwota zaległości minus 0,01 zł: odmowa, program nie liczy odsetek od ujemnej kwoty.",
        przygotuj=_bez_stanu,
        teksty=(
            ("kwota", "-0.01"),
            ("termin", "2026-03-31"),
            ("zaplata", "2026-04-30"),
            ("rodzaj", "PODSTAWOWA"),
        ),
        wynik=None,
        kod_odmowy="ordynacja.kwota_ujemna",
    ),
    PrzykladOperacji(
        klucz="ordynacja.odsetki",
        opis="Okres bez odsetek w maju, a zwłoka kończy się w kwietniu: odmowa, okres nie mieści się w zwłoce.",
        przygotuj=_bez_stanu,
        teksty=(
            ("kwota", "10000.00"),
            ("termin", "2026-03-31"),
            ("zaplata", "2026-04-30"),
            ("rodzaj", "PODSTAWOWA"),
            ("bez_odsetek.0.okres", "2026-05"),
            ("bez_odsetek.0.powod", "ZABEZPIECZENIE"),
        ),
        wynik=None,
        kod_odmowy="ordynacja.okres_bez_odsetek_poza",
    ),
    PrzykladOperacji(
        klucz="ordynacja.odsetki_ustawowe",
        opis="Należność 36 500 zł z dwoma dniami zwłoki w marcu 2026: odsetki 18,75 zł według stawek 9,50 i 9,25 %.",
        przygotuj=_bez_stanu,
        teksty=(
            ("kwota", "36500.00"),
            ("od", "2026-03-04"),
            ("do", "2026-03-05"),
        ),
        wynik=WynikOdsetekNaleznosci(odsetki=Decimal("18.75"), uwagi=()),
    ),
    PrzykladOperacji(
        klucz="ordynacja.odsetki_ustawowe",
        opis="Należność ujemna 1 zł: odmowa, kwota nie może być ujemna.",
        przygotuj=_bez_stanu,
        teksty=(
            ("kwota", "-1.00"),
            ("od", "2026-03-01"),
            ("do", "2026-03-31"),
        ),
        wynik=None,
        kod_odmowy="ordynacja.naleznosc_ujemna",
    ),
    PrzykladOperacji(
        klucz="ordynacja.odsetki_stale",
        opis="Należność 36 500 zł, stopa 10 %, jeden dzień w lutym 2027: odsetki stałe wynoszą 10,00 zł.",
        przygotuj=_bez_stanu,
        teksty=(
            ("kwota", "36500.00"),
            ("stopa", "0.10"),
            ("od", "2027-02-01"),
            ("do", "2027-02-01"),
        ),
        wynik=WynikOdsetekNaleznosci(
            odsetki=Decimal("10.00"),
            uwagi=("Nie sprawdzono, czy stopa mieści się w odsetkach maksymalnych.",),
        ),
    ),
    PrzykladOperacji(
        klucz="ordynacja.odsetki_stale",
        opis="Stopa ujemna minus 0,01: odmowa, stopa odsetek nie może być ujemna.",
        przygotuj=_bez_stanu,
        teksty=(
            ("kwota", "36500.00"),
            ("stopa", "-0.01"),
            ("od", "2027-02-01"),
            ("do", "2027-02-01"),
        ),
        wynik=None,
        kod_odmowy="ordynacja.stopa_ujemna",
    ),
    PrzykladOperacji(
        klucz="ordynacja.koszty_egzekucji",
        opis="Należność 10 000 zł, odsetki 200 zł, upomnienie 16 zł, wyegzekwowane w grudniu 2026: koszty 1121,60 zł.",
        przygotuj=_bez_stanu,
        teksty=(
            ("naleznosc", "10000.00"),
            ("odsetki", "200.00"),
            ("upomnienie", "16.00"),
            ("dobrowolnie", "nie"),
            ("dzien", "2026-12-01"),
        ),
        wynik=WynikKosztowEgzekucji(
            oplata_manipulacyjna=Decimal("100.00"),
            oplata_egzekucyjna=Decimal("1021.60"),
            razem=Decimal("1121.60"),
            uwagi=(
                "Nie doliczono wydatków egzekucyjnych ani opłat za protokoły.",
                "Gdy część wyegzekwowano, a część zapłacono, limit liczy się według art. 64 § 5a, czego tu nie policzono.",
            ),
        ),
    ),
    PrzykladOperacji(
        klucz="ordynacja.stawka_odsetek",
        opis="Korekta własna bez daty korekty: odmowa, bez niej nie wiadomo, która stawka odsetek obowiązuje.",
        przygotuj=_bez_stanu,
        teksty=(
            ("kwota", "10000.00"),
            ("podatek_vat", "nie"),
            ("ujawnienie", "KOREKTA_WLASNA"),
            ("termin_deklaracji", "2026-01-26"),
            ("zaplata", "2026-03-10"),
            ("dzien_po_terminie", "2026-01-27"),
            ("sankcja_vat", "nie"),
        ),
        wynik=None,
        kod_odmowy="ordynacja.brak_danych_stawki",
    ),
    PrzykladOperacji(
        klucz="ordynacja.prolongacyjna",
        opis="Termin raty 25.03.2026 przed początkiem ulgi dla zaległości: odmowa, raty nie da się ustalić wcześniej.",
        przygotuj=_bez_stanu,
        teksty=(
            ("kwota", "10000.00"),
            ("rodzaj", "ZALEGLOSC"),
            ("termin_pierwotny", "2026-02-25"),
            ("podanie", "2026-03-25"),
            ("termin_raty", "2026-03-25"),
            ("decyzja", "2026-04-10"),
            ("kleska_albo_wypadek_losowy", "nie"),
            ("podatek_panstwowy", "tak"),
        ),
        wynik=None,
        kod_odmowy="ordynacja.termin_raty_za_wczesny",
    ),
    PrzykladOperacji(
        klucz="ordynacja.oprocentowanie",
        opis="Nadpłata ze zwrotu VAT: odmowa, zwrot VAT ma własne terminy i oprocentowanie w module VAT.",
        przygotuj=_bez_stanu,
        teksty=(
            ("zrodlo", "ZWROT_VAT"),
            ("kwota", "10000.00"),
            ("powstanie", "2026-04-01"),
            ("podatek_dochodowy", "nie"),
            ("zeznanie_elektroniczne_pit", "nie"),
            ("opoznil_podatnik", "nie"),
            ("przyczynil_sie_organ", "nie"),
        ),
        wynik=None,
        kod_odmowy="ordynacja.zwrot_vat",
    ),
    PrzykladOperacji(
        klucz="ordynacja.oprocentowanie",
        opis="Stwierdzenie nadpłaty bez dnia wniosku: odmowa, bez daty nie da się ustalić terminu zwrotu.",
        przygotuj=_bez_stanu,
        teksty=(
            ("zrodlo", "STWIERDZENIE"),
            ("kwota", "10000.00"),
            ("powstanie", "2026-04-01"),
            ("podatek_dochodowy", "nie"),
            ("zeznanie_elektroniczne_pit", "nie"),
            ("opoznil_podatnik", "nie"),
            ("przyczynil_sie_organ", "nie"),
        ),
        wynik=None,
        kod_odmowy="ordynacja.brak_daty_nadplaty",
    ),
    PrzykladOperacji(
        klucz="ordynacja.oprocentowanie",
        opis="Orzeczenie TSUE z wnioskiem 30.09.2026 bez daty publikacji: odmowa, termin biegnie od późniejszej z dat.",
        przygotuj=_bez_stanu,
        teksty=(
            ("zrodlo", "ORZECZENIE_TK_TSUE"),
            ("kwota", "10000.00"),
            ("powstanie", "2026-10-01"),
            ("wniosek", "2026-09-30"),
            ("podatek_dochodowy", "nie"),
            ("zeznanie_elektroniczne_pit", "nie"),
            ("zwrot", "2026-10-10"),
            ("opoznil_podatnik", "nie"),
            ("przyczynil_sie_organ", "nie"),
        ),
        wynik=None,
        kod_odmowy="ordynacja.brak_daty_nadplaty",
    ),
    PrzykladOperacji(
        klucz="ordynacja.milczace_umorzenie",
        opis="Wniosek o umorzenie 4.01.2027 bez decyzji: załatwiono milcząco, koniec terminu 5.03.2027.",
        przygotuj=_bez_stanu,
        teksty=(
            ("wniosek", "2027-01-04"),
            ("rok_podatkowy_od", "2027-01-01"),
            ("kwota_w_roku", "4950.00"),
            ("wezwanie", "nie"),
            ("odmowa_zgody", "nie"),
            ("stan_nadzwyczajny", "nie"),
            ("dni_zawieszenia", "0"),
        ),
        wynik=WynikUmorzenia(
            milczaco=True,
            koniec=date(2027, 3, 5),
            zalatwiono=date(2027, 3, 6),
            ostateczne=date(2027, 3, 19),
        ),
    ),
    PrzykladOperacji(
        klucz="ordynacja.milczace_umorzenie",
        opis="Wniosek o umorzenie z rokiem podatkowym od 2026: przepisy o milczącym załatwieniu są od 2027, odmowa.",
        przygotuj=_bez_stanu,
        teksty=(
            ("wniosek", "2026-12-31"),
            ("rok_podatkowy_od", "2026-01-01"),
            ("kwota_w_roku", "4950.00"),
            ("wezwanie", "nie"),
            ("odmowa_zgody", "nie"),
            ("stan_nadzwyczajny", "nie"),
            ("dni_zawieszenia", "0"),
        ),
        wynik=None,
        kod_odmowy="przepisy.brak_reguly",
    ),
)
