"""Reguły reorganizacji spółki: przekształcenie, połączenie, podział i odpowiedzialność wspólników po przekształceniu."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.rdzen.dane_reorganizacja import (
    DanePodzialuSpolki,
    DanePolaczenia,
    DanePrzeksztalceniaSpolki,
    DaneOdpowiedzialnosci,
    DaneWarunkowJdg,
    RodzajPodzialu,
    SpolkaDocelowa,
    TrybPolaczenia,
)
from eliczydlo.moduly.rdzen.podstawy import (
    KSH_500_2,
    KSH_500_2_1,
    KSH_504_1,
    KSH_516_7,
    KSH_529_1,
    KSH_530,
    KSH_535_3,
    KSH_539_1,
    KSH_551_3,
    KSH_551_4,
    KSH_551_5,
    KSH_560_1,
    KSH_572,
    KSH_574,
    KSH_584,
    KSH_584_5,
    KSH_584_13,
)
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Stan, Wiersz, Wybor

# Stan prawny najstarszego przeczytanego tekstu KSH (DU/2024/18) to 5.12.2023.
OD = date(2023, 12, 5)

KODY_ODMOW_REORGANIZACJI: tuple[str, ...] = (
    "rdzen.brak_odpowiedzi_prowadzenie",
    "rdzen.brak_pierwszego_zawiadomienia",
    "rdzen.jdg_tylko_kapitalowa",
    "rdzen.polaczenie_uproszczone",
)


def _brak_odpowiedzi_prowadzenie() -> Odmowa:
    return Odmowa(
        kod="rdzen.brak_odpowiedzi_prowadzenie",
        komunikat="Nie wiadomo, czy wszyscy wspólnicy prowadzą sprawy spółki.",
        co_dalej="Zaznacz tak albo nie.",
        pole="wszyscy_prowadza_sprawy",
        przepisy=(KSH_551_3, KSH_572),
    )


def _brak_pierwszego_zawiadomienia(przepisy: tuple[Podstawa, ...]) -> Odmowa:
    # Odstęp między zawiadomieniami liczy się od pierwszego, więc drugie bez pierwszego nie ma podstawy.
    return Odmowa(
        kod="rdzen.brak_pierwszego_zawiadomienia",
        komunikat="Podano drugie zawiadomienie bez pierwszego.",
        co_dalej="Wpisz datę pierwszego zawiadomienia.",
        pole="pierwsze",
        przepisy=przepisy,
    )


def _jdg_tylko_kapitalowa() -> Odmowa:
    return Odmowa(
        kod="rdzen.jdg_tylko_kapitalowa",
        komunikat="Działalność można przekształcić tylko w spółkę kapitałową.",
        co_dalej="Wybierz spółkę kapitałową.",
        pole="docelowa",
        przepisy=(KSH_584_13,),
    )


def _polaczenie_uproszczone() -> Odmowa:
    return Odmowa(
        kod="rdzen.polaczenie_uproszczone",
        komunikat="Tego uproszczonego połączenia program nie obsługuje.",
        co_dalej="Ustal terminy z prawnikiem.",
        pole="tryb",
        przepisy=(KSH_516_7,),
    )


def _zawiadomienia(
    r: Rachunek,
    klucz_terminu: str,
    dzien: date,
    pierwsze: date | None,
    drugie: date | None,
    przepisy: tuple[Podstawa, ...],
    *,
    jako: str = "",
) -> None:
    # Termin pierwszego zawiadomienia liczy się zawsze, także gdy nic nie wysłano, bo karta pokazuje dzień graniczny.
    t1 = r.termin(klucz_terminu, dzien, jako=jako)
    if pierwsze is None:
        if drugie is not None:
            raise _brak_pierwszego_zawiadomienia(przepisy)
        return
    r.porownaj_dni("pierwsze_w_terminie", "Pierwsze zawiadomienie w terminie", pierwsze, Relacja.NIE_WIEKSZE, t1.dzien, przepisy)
    t2 = r.termin("rdzen.zawiadomienie_drugie", pierwsze)
    if drugie is None:
        return
    r.porownaj_dni("odstep_zachowany", "Odstęp między zawiadomieniami zachowany", drugie, Relacja.NIE_MNIEJSZE, t2.dzien, przepisy)
    r.porownaj_dni("drugie_przed_uchwala", "Drugie zawiadomienie przed dniem uchwały", drugie, Relacja.MNIEJSZE, dzien, przepisy)


def przeksztalcenie_spolki(r: Rachunek, d: DanePrzeksztalceniaSpolki) -> Obliczenie:
    # Przepis nie zna wyjątku, więc zakaz jest wynikiem reguły, a nie odmową: nie ma przekształcenia, więc nie ma zawiadomień.
    if d.w_upadlosci or d.dzieli_majatek_w_likwidacji:
        r.ustal(
            "przeksztalcenie_dozwolone",
            "Przekształcenie dozwolone",
            False,
            "Spółka w upadłości albo dzieląca majątek w likwidacji nie może się przekształcić.",
            (KSH_551_4,),
        )
        r.ustal(
            "zawiadomienia_wymagane",
            "Zawiadomienia wymagane",
            False,
            "Bez przekształcenia zawiadomienia wspólników nie są wymagane.",
            (KSH_551_4,),
        )
        return r.wynik()
    r.ustal(
        "przeksztalcenie_dozwolone",
        "Przekształcenie dozwolone",
        True,
        "Spółka nie jest w upadłości i nie dzieli majątku w likwidacji.",
        (KSH_551_4,),
    )
    if r.cechy.forma is Forma.SPOLKA_CYWILNA:
        if d.wszyscy_prowadza_sprawy is None:
            raise _brak_odpowiedzi_prowadzenie()
        if d.wszyscy_prowadza_sprawy:
            # Gdy wszyscy wspólnicy prowadzą sprawy, nie ma zawiadomień do wysłania.
            r.ustal(
                "zawiadomienia_wymagane",
                "Zawiadomienia wymagane",
                False,
                "Wszyscy wspólnicy prowadzą sprawy, więc zawiadomień nie wysyła się.",
                (KSH_551_3, KSH_572),
            )
            return r.wynik()
    r.ustal(
        "zawiadomienia_wymagane",
        "Zawiadomienia wymagane",
        True,
        "Wspólnicy muszą dostać zawiadomienia przed uchwałą.",
        (KSH_560_1,),
    )
    _zawiadomienia(r, "rdzen.zawiadomienie_miesiac_przed", d.uchwala, d.pierwsze, d.drugie, (KSH_560_1, KSH_504_1))
    return r.wynik()


def warunki_przeksztalcenia_jdg(r: Rachunek, d: DaneWarunkowJdg) -> Obliczenie:
    # Kolejność nazw z warunków art. 584(5) pkt 1 do 5, tak jak w formularzu.
    warunki = (
        (d.plan, "plan przekształcenia"),
        (d.opinia_bieglego, "opinia biegłego"),
        (d.oswiadczenie, "oświadczenie o przekształceniu"),
        (d.organy, "powołanie organów"),
        (d.akt_zalozycielski, "akt założycielski"),
    )
    braki = tuple(nazwa for spelniony, nazwa in warunki if not spelniony)
    r.ustal(
        "brakuje",
        "Warunki, których brakuje",
        ", ".join(braki) if braki else "nic",
        "Nazwy niespełnionych warunków po przecinku, albo nic, gdy spełnione są wszystkie.",
        (KSH_584_5,),
    )
    r.ustal(
        "komplet",
        "Wszystkie warunki spełnione",
        not braki,
        "Cel to jednoosobowa spółka kapitałowa, a warunki są z art. 584(5).",
        (KSH_551_5, KSH_584_5),
    )
    return r.wynik()


def odpowiedzialnosc_jdg(r: Rachunek, d: DaneOdpowiedzialnosci) -> Obliczenie:
    if d.docelowa is SpolkaDocelowa.OSOBOWA:
        raise _jdg_tylko_kapitalowa()
    lata = r.przepis("rdzen.odpowiedzialnosc_przeksztalcenie_lata")
    r.przesun("odpowiada_do", "Odpowiedzialność wspólnika do", d.dzien_przeksztalcenia, lata, (KSH_584_13,))
    return r.wynik()


def odpowiedzialnosc_wspolnikow(r: Rachunek, d: DaneOdpowiedzialnosci) -> Obliczenie:
    # Podstawa zależy od tego, w jaką spółkę przekształca się spółkę cywilną: art. 574 dla kapitałowej, art. 584 dla osobowej.
    podstawa = KSH_574 if d.docelowa is SpolkaDocelowa.KAPITALOWA else KSH_584
    lata = r.przepis("rdzen.odpowiedzialnosc_przeksztalcenie_lata")
    r.przesun("odpowiada_do", "Odpowiedzialność wspólnika do", d.dzien_przeksztalcenia, lata, (podstawa,))
    return r.wynik()


def polaczenie_spolek(r: Rachunek, d: DanePolaczenia) -> Obliczenie:
    if d.tryb is TrybPolaczenia.INNY_UPROSZCZONY:
        raise _polaczenie_uproszczone()
    if d.tryb is TrybPolaczenia.MALE_SPOLKI_OSOB_FIZYCZNYCH and not d.sprzeciw_wspolnika:
        # Bez sprzeciwu mała spółka osób fizycznych nie ogłasza planu.
        r.ustal(
            "ogloszenie_wymagane",
            "Ogłoszenie planu wymagane",
            False,
            "Mała spółka osób fizycznych bez sprzeciwu wspólnika nie ogłasza planu.",
            (KSH_516_7,),
        )
        return r.wynik()
    r.ustal(
        "ogloszenie_wymagane",
        "Ogłoszenie planu wymagane",
        True,
        "Plan połączenia trzeba ujawnić przed zgromadzeniem.",
        (KSH_500_2,),
    )
    t = r.termin("rdzen.plan_polaczenia_jawny", d.zgromadzenie)
    if d.plan_jawny_od is not None:
        r.porownaj_dni("plan_w_terminie", "Plan ujawniony w terminie", d.plan_jawny_od, Relacja.NIE_WIEKSZE, t.dzien, (KSH_500_2,))
    r.ustal(
        "sposob_jawnosci",
        "Sposób jawności planu",
        "strona internetowa" if d.plan_na_stronie else "ogłoszenie",
        "Plan jest jawny przez stronę internetową albo przez ogłoszenie.",
        (KSH_500_2_1,),
    )
    _zawiadomienia(r, "rdzen.zawiadomienie_miesiac_przed", d.zgromadzenie, d.pierwsze, d.drugie, (KSH_504_1,))
    return r.wynik()


def podzial_spolki(r: Rachunek, d: DanePodzialuSpolki) -> Obliczenie:
    r.ustal(
        "plan_wymagany",
        "Plan podziału wymagany",
        True,
        "Każdy podział wymaga planu podziału.",
        (KSH_529_1,),
    )
    # Przejęcie i zakładanie nowych spółek kończą byt spółki dzielonej, a wydzielenie i wyodrębnienie nie.
    spolka_znika = d.rodzaj in (
        RodzajPodzialu.PRZEJECIE,
        RodzajPodzialu.NOWE_SPOLKI,
        RodzajPodzialu.PRZEJECIE_I_NOWA_SPOLKA,
    )
    r.ustal(
        "spolka_znika",
        "Spółka dzielona przestaje istnieć",
        spolka_znika,
        "Przy wydzieleniu i wyodrębnieniu spółka dzielona zostaje.",
        (KSH_529_1, KSH_530),
    )
    t = r.termin("rdzen.podzial_szesc_tygodni", d.uchwala)
    if d.plan_jawny_od is not None:
        r.porownaj_dni("plan_w_terminie", "Plan ujawniony w terminie", d.plan_jawny_od, Relacja.NIE_WIEKSZE, t.dzien, (KSH_535_3,))
    r.ustal(
        "sposob_jawnosci",
        "Sposób jawności planu",
        "strona internetowa" if d.plan_na_stronie else "ogłoszenie",
        "Plan jest jawny przez stronę internetową albo przez ogłoszenie.",
        (KSH_535_3,),
    )
    _zawiadomienia(r, "rdzen.podzial_szesc_tygodni", d.uchwala, d.pierwsze, d.drugie, (KSH_539_1,), jako="termin_zawiadomienia")
    return r.wynik()


PRZEKSZTALCENIE_SPOLKI = Wybor(
    klucz="rdzen.przeksztalcenie_spolki",
    od=OD,
    wiersze=(
        Wiersz(
            gdy=Gdy(forma=(Forma.SPOLKA_ZOO, Forma.SPOLKA_CYWILNA)),
            regula=przeksztalcenie_spolki,
            okno=Okno(OD, None),
        ),
        Brak(
            gdy=Gdy(forma=(Forma.JDG,)),
            stan=Stan.NIE_DOTYCZY,
            kod="rdzen.przeksztalcenie_jdg_osobno",
            komunikat="Jednoosobowa działalność ma osobny tryb przekształcenia.",
            co_dalej="Otwórz przekształcenie działalności w spółkę.",
            okno=Okno(OD, None),
            przepisy=(KSH_551_5,),
        ),
    ),
)

WARUNKI_PRZEKSZTALCENIA_JDG = Wybor(
    klucz="rdzen.warunki_przeksztalcenia_jdg",
    od=OD,
    wiersze=(
        Wiersz(gdy=Gdy(forma=(Forma.JDG,)), regula=warunki_przeksztalcenia_jdg, okno=Okno(OD, None)),
        Brak(
            gdy=Gdy(forma=(Forma.SPOLKA_ZOO, Forma.SPOLKA_CYWILNA)),
            stan=Stan.NIE_DOTYCZY,
            kod="rdzen.warunki_tylko_jdg",
            komunikat="Te warunki dotyczą jednoosobowej działalności.",
            co_dalej="Otwórz przekształcenie spółki.",
            okno=Okno(OD, None),
        ),
    ),
)

ODPOWIEDZIALNOSC_PRZEKSZTALCENIA = Wybor(
    klucz="rdzen.odpowiedzialnosc_przeksztalcenie",
    od=OD,
    wiersze=(
        Wiersz(gdy=Gdy(forma=(Forma.JDG,)), regula=odpowiedzialnosc_jdg, okno=Okno(OD, None)),
        Wiersz(
            gdy=Gdy(forma=(Forma.SPOLKA_CYWILNA,)),
            regula=odpowiedzialnosc_wspolnikow,
            okno=Okno(OD, None),
        ),
        Brak(
            gdy=Gdy(forma=(Forma.SPOLKA_ZOO,)),
            stan=Stan.NIE_DOTYCZY,
            kod="rdzen.odpowiedzialnosc_nie_dotyczy",
            komunikat="Wspólnicy spółki z o.o. nie mają odpowiedzialności, o której mówi ten przepis.",
            co_dalej="Nic nie trzeba robić.",
            okno=Okno(OD, None),
        ),
    ),
)

POLACZENIE_SPOLEK = Wybor(
    klucz="rdzen.polaczenie_spolek",
    od=OD,
    wiersze=(
        Wiersz(gdy=Gdy(forma=(Forma.SPOLKA_ZOO,)), regula=polaczenie_spolek, okno=Okno(OD, None)),
        Brak(
            gdy=Gdy(forma=(Forma.JDG, Forma.SPOLKA_CYWILNA)),
            stan=Stan.NIE_DOTYCZY,
            kod="rdzen.polaczenie_tylko_spolka",
            komunikat="Program planuje połączenie tylko dla spółki z o.o.",
            co_dalej="Ustal terminy z prawnikiem.",
            okno=Okno(OD, None),
        ),
    ),
)

PODZIAL_SPOLKI = Wybor(
    klucz="rdzen.podzial_spolki",
    od=OD,
    wiersze=(
        Wiersz(gdy=Gdy(forma=(Forma.SPOLKA_ZOO,)), regula=podzial_spolki, okno=Okno(OD, None)),
        Brak(
            gdy=Gdy(forma=(Forma.JDG, Forma.SPOLKA_CYWILNA)),
            stan=Stan.NIE_DOTYCZY,
            kod="rdzen.podzial_spolki_tylko_spolka",
            komunikat="Program planuje podział tylko dla spółki z o.o.",
            co_dalej="Ustal terminy z prawnikiem.",
            okno=Okno(OD, None),
        ),
    ),
)

WYBORY_REORGANIZACJI: tuple[
    Wybor[DanePrzeksztalceniaSpolki]
    | Wybor[DaneWarunkowJdg]
    | Wybor[DaneOdpowiedzialnosci]
    | Wybor[DanePolaczenia]
    | Wybor[DanePodzialuSpolki],
    ...,
] = (
    PRZEKSZTALCENIE_SPOLKI,
    WARUNKI_PRZEKSZTALCENIA_JDG,
    ODPOWIEDZIALNOSC_PRZEKSZTALCENIA,
    POLACZENIE_SPOLEK,
    PODZIAL_SPOLKI,
)
