"""Reguły obowiązków: opłata za korzystanie ze środowiska, gotówka AML, PKD 2007 i opłata za pełnomocnictwo.

Wartości progów i stawek biorą się z faktów `rdzen.*`, a nie z kodu. Tu jest tylko rachunek i wybór podstawy.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.rdzen.dane_obowiazki import (
    Adresat,
    DaneGotowki,
    DanePelnomocnictwa,
    DanePkd,
    DaneSrodowiska,
    Kierunek,
    Pelnomocnictwo,
)
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Gdy, Podmiot, Wiersz, Wybor

# Ustawa Prawo ochrony środowiska, DU/2001/627: opłaty, wykaz i podwyżka progu przez sejmik.
POS_284_1 = Podstawa("DU/2001/627", "art. 284 ust. 1")
POS_284_2 = Podstawa("DU/2001/627", "art. 284 ust. 2")
POS_286_1 = Podstawa("DU/2001/627", "art. 286 ust. 1")
POS_289_1 = Podstawa("DU/2001/627", "art. 289 ust. 1")
# Zdanie drugie art. 289 ust. 1 zwalnia z wykazu, gdy każdy rodzaj nie przekracza 100 zł; jednostka to sam ust. 1.
POS_289_1_ZD2 = Podstawa("DU/2001/627", "art. 289 ust. 1")
POS_289_2 = Podstawa("DU/2001/627", "art. 289 ust. 2")

# Ustawa o przeciwdziałaniu praniu pieniędzy, DU/2018/723: płatności za towary w gotówce.
AML_2_1_23 = Podstawa("DU/2018/723", "art. 2 ust. 1 pkt 23")
# Ten sam akt, art. 5: przeliczenie kwoty w euro po średnim kursie NBP.
AML_5 = Podstawa("DU/2018/723", "art. 5")

# Rozporządzenie o PKD 2025, DU/2024/1936: przejściowe używanie kodów PKD 2007.
PKD_2_2 = Podstawa("DU/2024/1936", "§ 2 ust. 2")
PKD_2_3 = Podstawa("DU/2024/1936", "§ 2 ust. 3")
PKD_6 = Podstawa("DU/2024/1936", "§ 6")

# Ustawa o opłacie skarbowej, DU/2006/1635: pełnomocnictwa i zwolnienia.
OPL_1_1_2 = Podstawa("DU/2006/1635", "art. 1 ust. 1 pkt 2")
OPL_2_1_1_B = Podstawa("DU/2006/1635", "art. 2 ust. 1 pkt 1 lit. b")
OPL_6_1_4 = Podstawa("DU/2006/1635", "art. 6 ust. 1 pkt 4")
OPL_6_2 = Podstawa("DU/2006/1635", "art. 6 ust. 2")
OPL_ZAL_CZ_IV = Podstawa("DU/2006/1635", "zał. 1 cz. IV")
# Zwolnienie pełnomocnictwa dla małżonka, wstępnego, zstępnego i rodzeństwa to pkt 3 części IV załącznika.
# Gramatyka nie zna punktu po części, więc jednostką jest cała część IV.
OPL_ZAL_CZ_IV_3 = Podstawa("DU/2006/1635", "zał. 1 cz. IV")
# Pkt 5 i 6 części IV załącznika (pełnomocnictwo do deklaracji elektronicznych i ogólne podatkowe), jednostką jest część IV.
OPL_ZAL_CZ_IV_5 = Podstawa("DU/2006/1635", "zał. 1 cz. IV")
OPL_ZAL_CZ_IV_6 = Podstawa("DU/2006/1635", "zał. 1 cz. IV")

DZIEN_OPLATY_SRODOWISKOWEJ_OD = date(2023, 12, 7)
DZIEN_GOTOWKI_AML_OD = date(2023, 4, 17)
DZIEN_PKD_OD = date(2025, 1, 1)
DZIEN_OPLATY_PELNOMOCNICTWA_OD = date(2023, 8, 30)

# Kody odmów zgłaszane przez reguły. Rodzaj podany dwa razy nie może się po cichu zsumować.
KODY_ODMOW: tuple[str, ...] = (
    "rdzen.prog_srodowiska_za_niski",
    "rdzen.prog_srodowiska_za_wysoki",
    "rdzen.srodowisko_rodzaj_powtorzony",
    "rdzen.brak_pelnomocnika",
)

_NAZWY_RODZAJU: dict[str, str] = {
    "gazy_i_pyly": "gazy i pyły",
    "uprawnienia_do_emisji": "uprawnienia do emisji",
    "skladowanie_odpadow": "składowanie odpadów",
}

_NAZWY_KIERUNKU: dict[Kierunek, str] = {
    Kierunek.PRZYJETA: "przyjęta",
    Kierunek.DOKONANA: "dokonana",
}


def oplata_srodowiskowa(r: Rachunek, d: DaneSrodowiska) -> Obliczenie:
    rodzaje = [oplata.rodzaj for oplata in d.oplaty]
    if len(set(rodzaje)) != len(rodzaje):
        raise Odmowa(
            kod="rdzen.srodowisko_rodzaj_powtorzony",
            komunikat="Jeden rodzaj korzystania podano dwa razy.",
            co_dalej="Zsumuj kwoty tego rodzaju w jednym wierszu.",
            pole="oplaty",
        )
    prog_ustawowy = r.przepis("rdzen.srodowisko_prog_oplaty")
    prog = prog_ustawowy
    if d.prog_uchwaly is not None:
        uchwala = r.dana("prog_uchwaly", "Próg z uchwały sejmiku", d.prog_uchwaly, Jednostka.ZL)
        # Sejmik może tylko podnieść próg, więc uchwała niższa od progu ustawowego nie zmienia go i jest odmową.
        if r.porownaj(
            "prog_uchwaly_za_niski",
            "Próg z uchwały poniżej progu ustawowego",
            uchwala,
            Relacja.MNIEJSZE,
            prog_ustawowy,
            przepisy=(POS_289_2,),
        ):
            raise Odmowa(
                kod="rdzen.prog_srodowiska_za_niski",
                komunikat="Sejmik może tylko podnieść próg, nie obniżyć go.",
                co_dalej="Zostaw pole puste albo sprawdź uchwałę sejmiku.",
                pole="prog_uchwaly",
                przepisy=(POS_289_2,),
            )
        podwyzszenie = r.przepis("rdzen.srodowisko_podwyzszenie")
        dodatek = r.iloczyn("prog_podwyzszenie", "Podwyżka progu", prog_ustawowy, podwyzszenie, przepisy=(POS_289_2,))
        prog_maks = r.suma("prog_maks", "Największy dozwolony próg", prog_ustawowy, dodatek, przepisy=(POS_289_2,))
        if r.porownaj(
            "prog_uchwaly_za_wysoki",
            "Próg z uchwały ponad dozwoloną podwyżkę",
            uchwala,
            Relacja.WIEKSZE,
            prog_maks,
            przepisy=(POS_289_2,),
        ):
            raise Odmowa(
                kod="rdzen.prog_srodowiska_za_wysoki",
                komunikat="Sejmik może podnieść próg najwyżej o połowę.",
                co_dalej="Sprawdź uchwałę sejmiku.",
                pole="prog_uchwaly",
                przepisy=(POS_289_2,),
            )
        prog = uchwala
    # Każdy rodzaj porównuje się z progiem osobno, bo kwota jednego rodzaju nie wchodzi w próg drugiego.
    kwoty: list[Kwota] = []
    nalezne: list[Kwota] = []
    for oplata in d.oplaty:
        klucz = oplata.rodzaj.name.lower()
        nazwa = _NAZWY_RODZAJU[klucz]
        kwota = r.dana(f"oplata.{klucz}", f"Opłata za {nazwa}", oplata.kwota, Jednostka.ZL)
        kwoty.append(kwota)
        if r.porownaj(
            f"zwolniona.{klucz}",
            f"Opłata za {nazwa} nie więcej niż próg",
            kwota,
            Relacja.NIE_WIEKSZE,
            prog,
            przepisy=(POS_289_1,),
        ):
            nalezne.append(
                r.zero(
                    f"do_zaplaty.{klucz}",
                    f"Opłata za {nazwa} po progu",
                    "Kwota nie przekracza progu, więc opłaty za ten rodzaj nie ma.",
                    (POS_289_1,),
                )
            )
        else:
            nalezne.append(kwota)
    # Wykaz nie jest potrzebny, gdy każdy rodzaj mieści się w progu wykazu.
    prog_wykazu = r.przepis("rdzen.srodowisko_prog_wykazu")
    bez_wykazu = True
    for kwota in kwoty:
        nie_wiecej = r.porownaj(
            f"wykaz.{kwota.klucz}",
            f"{kwota.nazwa} nie więcej niż próg wykazu",
            kwota,
            Relacja.NIE_WIEKSZE,
            prog_wykazu,
            przepisy=(POS_289_1_ZD2, POS_286_1),
        )
        bez_wykazu = bez_wykazu and nie_wiecej
    r.ustal(
        "bez_wykazu",
        "Bez wykazu",
        bez_wykazu,
        "Wykazu nie przedkłada się, gdy każdy rodzaj nie przekracza progu wykazu.",
        (POS_289_1_ZD2,),
    )
    do_zaplaty = r.suma("do_zaplaty", "Do zapłaty za środowisko", *nalezne, przepisy=(POS_284_1, POS_284_2))
    if do_zaplaty.wartosc > 0 or not bez_wykazu:
        r.termin("rdzen.termin_oplaty_srodowiskowej", r.dzien)
    return r.wynik(do_zaplaty)


def gotowka_aml(r: Rachunek, d: DaneGotowki) -> Obliczenie:
    r.ustal(
        "kierunek",
        "Kierunek płatności",
        _NAZWY_KIERUNKU[d.kierunek],
        "Płatność jest przyjęta albo dokonana przez firmę.",
        (AML_2_1_23,),
    )
    # Próg dotyczy płatności za towary, więc płatność za usługę nigdy nie zobowiązuje do zgłoszenia.
    if not d.za_towar:
        r.ustal(
            "instytucja_obowiazana",
            "Instytucja obowiązana",
            False,
            "Próg dotyczy płatności za towary, a ta płatność jest za usługę.",
            (AML_2_1_23,),
        )
        return r.wynik()
    kwota = r.dana("kwota", "Kwota płatności", d.kwota, Jednostka.ZL)
    kurs = r.dana("kurs", "Kurs średni NBP w dniu transakcji", d.kurs, Jednostka.ZL_ZA_EUR)
    # Przeliczenia nie zaokrągla się, bo próg porównuje się z dokładną wartością w euro.
    euro = r.na_euro("kwota_euro", "Kwota płatności w euro", kwota, kurs, przepisy=(AML_5,))
    prog = r.przepis("rdzen.gotowka_aml_prog")
    r.ustal(
        "instytucja_obowiazana",
        "Instytucja obowiązana",
        r.porownaj(
            "prog_gotowki",
            "Kwota w euro równa progowi albo wyższa",
            euro,
            Relacja.NIE_MNIEJSZE,
            prog,
            przepisy=(AML_2_1_23,),
        ),
        "Próg jest włączny: od kwoty równej progowi firma jest instytucją obowiązaną i stosuje środki bezpieczeństwa finansowego.",
        (AML_2_1_23,),
    )
    return r.wynik(euro)


def pkd_jdg(r: Rachunek, d: DanePkd) -> Obliczenie:
    wolno = r.obowiazuje("rdzen.pkd_2007_przejsciowo")
    # Kod PKD 2007 wolno użyć najpóźniej w dniu zmiany wpisu, więc dzień zmiany jeszcze go dopuszcza.
    if wolno and d.zmiana_wpisu is not None:
        wolno = r.porownaj_dni(
            "zmiana_wpisu",
            "Dzień użycia nie jest późniejszy niż zmiana wpisu w CEIDG",
            r.dzien,
            Relacja.NIE_WIEKSZE,
            d.zmiana_wpisu,
            przepisy=(PKD_2_2,),
        )
    r.ustal(
        "wolno",
        "Kod PKD 2007 wolno użyć",
        wolno,
        "Kod PKD 2007 wolno użyć w okresie przejściowym do dnia zmiany wpisu.",
        (PKD_2_2, PKD_6),
    )
    return r.wynik()


def pkd_spolka(r: Rachunek, d: DanePkd) -> Obliczenie:
    wolno = r.obowiazuje("rdzen.pkd_2007_przejsciowo")
    # Spółka przechodzi na PKD 2025 od dnia wniosku, więc w dniu wniosku kod PKD 2007 już nie wystarcza.
    if wolno and d.zmiana_wpisu is not None:
        wolno = r.porownaj_dni(
            "wniosek_pkd",
            "Dzień użycia przed wnioskiem o zmianę przedmiotu",
            r.dzien,
            Relacja.MNIEJSZE,
            d.zmiana_wpisu,
            przepisy=(PKD_2_3,),
        )
    r.ustal(
        "wolno",
        "Kod PKD 2007 wolno użyć",
        wolno,
        "Spółka używa kodu PKD 2007 tylko do dnia wniosku o zmianę przedmiotu, w okresie przejściowym.",
        (PKD_2_3, PKD_6),
    )
    return r.wynik()


def oplata_pelnomocnictwa(r: Rachunek, d: DanePelnomocnictwa) -> Obliczenie:
    if d.stosunki < 1:
        raise Odmowa(
            kod="rdzen.brak_pelnomocnika",
            komunikat="Podaj, ilu pełnomocników wymienia dokument.",
            co_dalej="Wpisz liczbę.",
            pole="stosunki",
            przepisy=(OPL_ZAL_CZ_IV,),
        )
    zwolnienie = _zwolnienie(d)
    if zwolnienie is not None:
        powod, podstawa = zwolnienie
        # Zakres z art. 1 ust. 1 pkt 2 cytuje się zawsze, a zwolnienie dokłada swoją podstawę.
        zakres = (OPL_1_1_2,) if podstawa == OPL_1_1_2 else (OPL_1_1_2, podstawa)
        r.ustal("platna", "Za złożenie dokumentu należy się opłata skarbowa", False, powod, zakres)
        return r.wynik(r.zero("oplata", "Opłata za pełnomocnictwo", powod, (podstawa,)))
    r.ustal(
        "platna", "Za złożenie dokumentu należy się opłata skarbowa", True,
        "Dokument idzie do urzędu albo sądu i nie ma zwolnienia.", (OPL_1_1_2,),
    )
    # Obowiązek zapłaty powstaje przy złożeniu dokumentu, więc termin istnieje tylko wtedy, gdy opłata jest.
    r.ustal(
        "termin_zaplaty", "Dzień, z którym powstaje obowiązek zapłaty", r.dzien,
        "Opłatę skarbową płaci się w dniu złożenia dokumentu.", (OPL_6_1_4, OPL_6_2),
    )
    stawka = r.przepis("rdzen.oplata_pelnomocnictwo")
    stosunki = r.dana("stosunki", "Liczba stosunków pełnomocnictwa", Decimal(d.stosunki), Jednostka.SZTUKI)
    # Załącznik płaci od każdego stosunku pełnomocnictwa, a osoby bliskie wyłącza się wyżej.
    oplata = r.iloczyn("oplata", "Opłata za pełnomocnictwo", stawka, stosunki, przepisy=(OPL_ZAL_CZ_IV,))
    return r.wynik(oplata)


def _zwolnienie(d: DanePelnomocnictwa) -> tuple[str, Podstawa] | None:
    # Kolejność jak w opisie: najpierw adresat, potem sprawa, potem osoba, potem rodzaj dokumentu.
    if d.adresat is not Adresat.URZAD_ALBO_SAD:
        return ("Dokument nie idzie do urzędu ani sądu, więc opłaty nie ma.", OPL_1_1_2)
    if d.ubezpieczenia:
        return ("Sprawa ubezpieczeń społecznych jest zwolniona.", OPL_2_1_1_B)
    if d.bliska_osoba:
        return ("Pełnomocnictwo dla małżonka, wstępnego, zstępnego lub rodzeństwa jest zwolnione.", OPL_ZAL_CZ_IV_3)
    if d.rodzaj is Pelnomocnictwo.DEKLARACJE_ELEKTRONICZNE:
        return ("Pełnomocnictwo do podpisywania deklaracji elektronicznych jest zwolnione.", OPL_ZAL_CZ_IV_5)
    if d.rodzaj is Pelnomocnictwo.OGOLNE_PODATKOWE:
        return ("Pełnomocnictwo ogólne w sprawach podatkowych jest zwolnione.", OPL_ZAL_CZ_IV_6)
    return None


# Przedsiębiorcami są wspólnicy spółki cywilnej (art. 4 ust. 2 ustawy Prawo przedsiębiorców, DU/2018/646), a opłatę wnosi podmiot korzystający ze środowiska (art. 284 ust. 1 POŚ).
OPLATA_SRODOWISKOWA: Wybor[DaneSrodowiska] = Wybor(
    klucz="rdzen.oplata_srodowiskowa",
    od=DZIEN_OPLATY_SRODOWISKOWEJ_OD,
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
    wiersze=(Wiersz(Gdy(), oplata_srodowiskowa, Okno(DZIEN_OPLATY_SRODOWISKOWEJ_OD, None)),),
)

GOTOWKA_AML: Wybor[DaneGotowki] = Wybor(
    klucz="rdzen.gotowka_aml",
    od=DZIEN_GOTOWKI_AML_OD,
    wiersze=(Wiersz(Gdy(), gotowka_aml, Okno(DZIEN_GOTOWKI_AML_OD, None)),),
)

PKD: Wybor[DanePkd] = Wybor(
    klucz="rdzen.pkd_2007",
    od=DZIEN_PKD_OD,
    wiersze=(
        Wiersz(Gdy(forma=(Forma.JDG,)), pkd_jdg, Okno(DZIEN_PKD_OD, None)),
        Wiersz(Gdy(forma=(Forma.SPOLKA_CYWILNA, Forma.SPOLKA_ZOO)), pkd_spolka, Okno(DZIEN_PKD_OD, None)),
    ),
)

OPLATA_PELNOMOCNICTWA: Wybor[DanePelnomocnictwa] = Wybor(
    klucz="rdzen.oplata_za_pelnomocnictwo",
    od=DZIEN_OPLATY_PELNOMOCNICTWA_OD,
    wiersze=(Wiersz(Gdy(), oplata_pelnomocnictwa, Okno(DZIEN_OPLATY_PELNOMOCNICTWA_OD, None)),),
)

WYBORY: tuple[
    Wybor[DaneSrodowiska] | Wybor[DaneGotowki] | Wybor[DanePkd] | Wybor[DanePelnomocnictwa], ...
] = (OPLATA_SRODOWISKOWA, GOTOWKA_AML, PKD, OPLATA_PELNOMOCNICTWA)
