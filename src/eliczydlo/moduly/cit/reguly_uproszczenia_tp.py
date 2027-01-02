"""Reguły uproszczeń cen transferowych: usługi o niskiej wartości dodanej (art. 11f) i pożyczki (art. 11g)."""

from __future__ import annotations

from dataclasses import replace
from datetime import date

from eliczydlo.moduly.cit.dane_uproszczenia_tp import DanePozyczkiTp, DaneUslugNiskiejWartosci
from eliczydlo.moduly.cit.podstawy import (
    BRAK_FORMA,
    CIT_11F_1,
    CIT_11F_1_1,
    CIT_11F_1_1A,
    CIT_11F_1_1B,
    CIT_11F_1_2,
    CIT_11F_1_3,
    CIT_11F_2,
    CIT_11F_2_1,
    CIT_11F_2_2,
    CIT_11F_2_3,
    CIT_11F_2_4,
    CIT_11G_1_1,
    CIT_11G_1_2,
    CIT_11G_1_3,
    CIT_11G_1_4,
    CIT_11G_1_5,
    CIT_11G_STOPA,
    CIT_11N_11,
    CIT_11N_12,
)
from eliczydlo.silnik.firma import Forma, Opodatkowanie
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Relacja, Rachunek
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Regula, Wiersz, Wybor

# Stan prawny najstarszego przeczytanego tekstu DU/2025/278 (t.j. 17.01.2025).
OD = date(2025, 1, 17)
OKNO = Okno(OD, None)


def _wiersze[D](regula: Regula[D]) -> tuple[Wiersz[D] | Brak, ...]:
    # Spółka z o.o. z CIT i CIT estońskim. Wiersz obejmuje oba statusy VAT, bo przepis od nich nie zależy.
    return (
        Wiersz(
            gdy=Gdy(forma=(Forma.SPOLKA_ZOO,), opodatkowanie=(Opodatkowanie.CIT, Opodatkowanie.CIT_ESTONSKI)),
            regula=regula,
            okno=OKNO,
        ),
        # Okno odmowy bierze się z tabeli, bo BRAK_FORMA zaczyna się od roku podatkowego, a ta tabela od 17.01.2025.
        replace(BRAK_FORMA, okno=OKNO),
    )


def _warunek(r: Rachunek, klucz: str, nazwa: str, spelniony: bool, przepisy: tuple[Podstawa, ...]) -> bool:
    opis = "Warunek jest spełniony." if spelniony else "Warunek nie jest spełniony."
    r.ustal(klucz, nazwa, spelniony, opis, przepisy)
    return spelniony


def uslugi_niskiej_wartosci(r: Rachunek, d: DaneUslugNiskiejWartosci) -> Obliczenie:
    raj = d.uslugodawca_z_raju
    if raj is None:
        raise Odmowa(
            "cit.tp_brak_kraju",
            "Nie wiadomo, czy kontrahent jest z kraju stosującego szkodliwą konkurencję podatkową.",
            "Podaj, czy kontrahent jest z takiego kraju.",
            pole="uslugodawca_z_raju",
            przepisy=(CIT_11F_1_2,),
        )
    if d.wartosc_lacznie == 0:
        raise Odmowa(
            "cit.tp_uslugi_brak_wartosci",
            "Łączna wartość usług wynosi 0.",
            "Wpisz łączną wartość usług.",
            pole="wartosc_lacznie",
            przepisy=(CIT_11F_2_3,),
        )

    narzut = r.dana("narzut", "Narzut na kosztach usług", d.narzut, Jednostka.ULAMEK)
    prog_narzutu = r.przepis("cit.tp_uslugi_narzut")
    if d.nabycie:
        narzut_ok = r.porownaj(
            "narzut_w_granicy",
            "Narzut nie przekracza progu przy nabyciu usług",
            narzut,
            Relacja.NIE_WIEKSZE,
            prog_narzutu,
            (CIT_11F_1_1A,),
        )
    else:
        narzut_ok = r.porownaj(
            "narzut_w_granicy",
            "Narzut nie jest niższy od progu przy świadczeniu usług",
            narzut,
            Relacja.NIE_MNIEJSZE,
            prog_narzutu,
            (CIT_11F_1_1B,),
        )

    dla_obcych = r.dana(
        "wartosc_dla_obcych", "Wartość usług dla podmiotów niepowiązanych", d.wartosc_dla_obcych, Jednostka.ZL
    )
    lacznie = r.dana("wartosc_lacznie", "Łączna wartość usług", d.wartosc_lacznie, Jednostka.ZL)
    udzial = r.iloraz("udzial_obcych", "Udział usług dla podmiotów niepowiązanych", dla_obcych, lacznie)
    udzial_ok = r.porownaj(
        "udzial_obcych_w_granicy",
        "Udział usług dla podmiotów niepowiązanych nie przekracza progu",
        udzial,
        Relacja.NIE_WIEKSZE,
        r.przepis("cit.tp_uslugi_udzial_obcych"),
        (CIT_11F_2_3,),
    )

    wszystkie = (
        narzut_ok,
        udzial_ok,
        _warunek(
            r,
            "metoda_dopuszczalna",
            "Narzut ustalono metodą z art. 11d ust. 1 pkt 3 albo 4",
            d.metoda_dopuszczalna,
            (CIT_11F_1_1,),
        ),
        _warunek(
            r,
            "usluga_spoza_raju",
            "Usługodawca nie jest z kraju stosującego szkodliwą konkurencję",
            not raj,
            (CIT_11F_1_2,),
        ),
        _warunek(r, "kalkulacja", "Usługobiorca ma kalkulację kosztów", d.kalkulacja, (CIT_11F_1_3,)),
        _warunek(r, "z_zalacznika_6", "Usługa jest z załącznika nr 6 do ustawy", d.z_zalacznika_6, (CIT_11F_2,)),
        _warunek(r, "wspomagajace", "Usługa wspomaga działalność usługobiorcy", d.wspomagajace, (CIT_11F_2_1,)),
        _warunek(
            r,
            "nie_glowna_dzialalnosc_grupy",
            "Usługa nie jest głównym przedmiotem działalności grupy",
            not d.glowna_dzialalnosc_grupy,
            (CIT_11F_2_2,),
        ),
        _warunek(r, "nie_odsprzedaz", "Usługa nie jest odsprzedawana dalej", not d.odsprzedaz, (CIT_11F_2_4,)),
    )
    uproszczenie = all(wszystkie)
    r.ustal(
        "uproszczenie",
        "Usługa spełnia warunki uproszczenia",
        uproszczenie,
        "Wszystkie warunki są spełnione." if uproszczenie else "Co najmniej jeden warunek nie jest spełniony.",
        (CIT_11F_1, CIT_11N_11),
    )
    return r.wynik()


def pozyczka_uproszczona(r: Rachunek, d: DanePozyczkiTp) -> Obliczenie:
    raj = d.pozyczkodawca_z_raju
    if raj is None:
        raise Odmowa(
            "cit.tp_brak_kraju",
            "Nie wiadomo, czy kontrahent jest z kraju stosującego szkodliwą konkurencję podatkową.",
            "Podaj, czy kontrahent jest z takiego kraju.",
            pole="pozyczkodawca_z_raju",
            przepisy=(CIT_11G_1_5,),
        )
    stopa_wymagana = r.obowiazuje("cit.tp_pozyczka_stopa_zmienna", d.poczatek_roku)
    if stopa_wymagana and d.stopa_zmienna_co_3_miesiace is None:
        raise Odmowa(
            "cit.tp_pozyczka_brak_stopy",
            "Nie wiadomo, czy stopa jest zmienna.",
            "Podaj, czy stopę aktualizuje się co najmniej co 3 miesiące.",
            pole="stopa_zmienna_co_3_miesiace",
            przepisy=(CIT_11G_STOPA,),
        )

    # Limit i okres czyta się na dzień rozliczenia (koniec roku), jak w planie N09-3-14. Limit dotyczy poziomu w trakcie
    # roku (art. 11g ust. 1 pkt 4), a dzień zawarcia umowy mógłby wypaść przed pierwszą wersją przepisu w programie.
    lata = r.przepis("cit.tp_pozyczka_lata")
    koniec = r.przesun("koniec_okresu_pozyczki", "Koniec pięcioletniego okresu pożyczki", d.dzien_umowy, lata, (CIT_11G_1_3,))
    okres_ok = r.porownaj_dni(
        "okres_w_granicy",
        "Spłata przypada najpóźniej w końcu okresu pożyczki",
        d.dzien_splaty,
        Relacja.NIE_WIEKSZE,
        koniec,
        (CIT_11G_1_3,),
    )
    poziom = r.dana(
        "najwyzszy_poziom",
        "Najwyższy łączny poziom pożyczek z podmiotami powiązanymi w roku",
        d.najwyzszy_poziom_w_roku,
        Jednostka.ZL,
    )
    poziom_ok = r.porownaj(
        "poziom_w_granicy",
        "Poziom pożyczek nie przekracza limitu",
        poziom,
        Relacja.NIE_WIEKSZE,
        r.przepis("cit.tp_pozyczka_limit"),
        (CIT_11G_1_4,),
    )

    # Warunek stopy zmiennej istnieje tylko, gdy przepis obowiązuje (rok zaczynający się po 31.12.2026, art. 4 ust. 2 pkt 1
    # DU/2026/1585). Przed tym rokiem ustalenia nie ma, bo nie ma czego sprawdzać.
    stopa = (
        (
            _warunek(
                r,
                "stopa_zmienna",
                "Stopa zmienna, aktualizowana co najmniej co 3 miesiące, gdy rok zaczyna się od 2027",
                d.stopa_zmienna_co_3_miesiace is True,
                (CIT_11G_1_1, CIT_11G_STOPA),
            ),
        )
        if stopa_wymagana
        else ()
    )
    wszystkie = (
        okres_ok,
        poziom_ok,
        _warunek(r, "bez_innych_oplat", "Nie przewidziano innych opłat niż odsetki", not d.inne_oplaty, (CIT_11G_1_2,)),
        _warunek(
            r,
            "oprocentowanie_z_obwieszczenia",
            "Oprocentowanie ustalono z obwieszczenia ministra finansów",
            d.oprocentowanie_z_obwieszczenia,
            (CIT_11G_1_1,),
        ),
        _warunek(
            r,
            "pozyczkodawca_spoza_raju",
            "Pożyczkodawca nie jest z kraju stosującego szkodliwą konkurencję",
            not raj,
            (CIT_11G_1_5,),
        ),
        *stopa,
    )
    uproszczenie = all(wszystkie)
    r.ustal(
        "uproszczenie",
        "Pożyczka spełnia warunki uproszczenia",
        uproszczenie,
        "Wszystkie warunki są spełnione." if uproszczenie else "Co najmniej jeden warunek nie jest spełniony.",
        (CIT_11G_1_1, CIT_11N_12),
    )
    return r.wynik()


WYBOR_USLUGI: Wybor[DaneUslugNiskiejWartosci] = Wybor(
    "cit.uslugi_niskiej_wartosci", OD, _wiersze(uslugi_niskiej_wartosci)
)

WYBOR_POZYCZKI: Wybor[DanePozyczkiTp] = Wybor("cit.pozyczka_uproszczona", OD, _wiersze(pozyczka_uproszczona))
