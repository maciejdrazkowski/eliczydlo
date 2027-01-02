"""Warunki ryczałtu od dochodów spółek (art. 28j ust. 1): powiązania, przychody pasywne, zatrudnienie albo wydatki
na wynagrodzenia i warunki formalne."""

from __future__ import annotations

from decimal import Decimal

from eliczydlo.moduly.cit.dane import ostatni_dzien_miesiaca
from eliczydlo.moduly.cit.dane_estonski import (
    DanePowiazania,
    DanePrzychodowPasywnych,
    DaneWarunkowFormalnych,
    DaneZatrudnienia,
    MiesiacWynagrodzen,
)
from eliczydlo.moduly.cit.podstawy import (
    BRAK_FORMA,
    CIT_11A_1_4,
    CIT_28C_1,
    CIT_28J_1_2,
    CIT_28J_1_2_G,
    CIT_28J_1_3_A,
    CIT_28J_1_3_B,
    CIT_28J_1_3_B_NOWE,
    CIT_28J_1_4,
    CIT_28J_1_5,
    CIT_28J_1_6,
    CIT_28J_2_1,
    CIT_28J_2_2,
    CIT_28J_3_1,
    CIT_28J_3_2,
    OD_ROKU_PODATKOWEGO,
)
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Gdy, Regula, Wiersz, Wybor

KODY_ODMOW: tuple[str, ...] = ("cit.estonski_brak_miesiecy",)

_OKNO = Okno(OD_ROKU_PODATKOWEGO, None)


def powiazanie(r: Rachunek, d: DanePowiazania) -> Obliczenie:
    """Powiązanie z art. 28c pkt 1: udział co najmniej 5 % albo inne powiązanie z art. 11a ust. 1 pkt 4."""
    udzial = r.dana("udzial", "Udział w kapitale, głosach albo zysku", d.udzial, Jednostka.ULAMEK)
    prog = r.przepis("cit.estonski_prog_powiazania")
    prog_udzialu = r.porownaj(
        "prog_udzialu",
        "Udział nie mniejszy niż próg powiązania",
        udzial,
        Relacja.NIE_MNIEJSZE,
        prog,
        (CIT_28C_1,),
    )
    powiazany = prog_udzialu or d.inne_powiazanie_art_11a
    opis = (
        "Udział osiąga próg albo zachodzi inne powiązanie z art. 11a."
        if powiazany
        else "Udział jest poniżej progu i nie ma innego powiązania z art. 11a."
    )
    r.ustal("powiazany", "Podmioty są powiązane", powiazany, opis, (CIT_28C_1, CIT_11A_1_4))
    return r.wynik()


def przychody_pasywne(r: Rachunek, d: DanePrzychodowPasywnych) -> Obliczenie:
    """Przychody pasywne są mniejsze niż połowa przychodów z poprzedniego roku, art. 28j ust. 1 pkt 2."""
    if d.rozpoczynajacy_w_pierwszym_roku:
        # W pierwszym roku opodatkowania przepis uznaje warunek za spełniony, więc przychodów nie czyta się wcale.
        r.ustal(
            "spelniony",
            "Warunek przychodów pasywnych spełniony",
            True,
            "Podatnik rozpoczynający działalność w pierwszym roku opodatkowania spełnia warunek.",
            (CIT_28J_2_1,),
        )
        return r.wynik()

    ogolem = r.dana("ogolem_z_vat", "Przychody z działalności poprzedniego roku z VAT", d.ogolem_z_vat, Jednostka.ZL)
    pasywne = r.suma(
        "pasywne",
        "Przychody pasywne razem",
        r.dana("wierzytelnosci", "Przychody z wierzytelności", d.wierzytelnosci, Jednostka.ZL),
        r.dana("odsetki_i_pozyczki", "Odsetki i pożytki od pożyczek", d.odsetki_i_pozyczki, Jednostka.ZL),
        r.dana(
            "czesc_odsetkowa_leasingu", "Część odsetkowa raty leasingowej", d.czesc_odsetkowa_leasingu, Jednostka.ZL
        ),
        r.dana("poreczenia_i_gwarancje", "Przychody z poręczeń i gwarancji", d.poreczenia_i_gwarancje, Jednostka.ZL),
        r.dana(
            "prawa_autorskie_i_wlasnosc",
            "Przychody z praw autorskich albo praw własności przemysłowej",
            d.prawa_autorskie_i_wlasnosc,
            Jednostka.ZL,
        ),
        r.dana(
            "instrumenty_finansowe",
            "Przychody ze zbycia i realizacji praw z instrumentów finansowych",
            d.instrumenty_finansowe,
            Jednostka.ZL,
        ),
        r.dana(
            "powiazani_bez_wartosci_dodanej",
            "Transakcje z podmiotami powiązanymi w rozumieniu ustawy, nie według progu 5 %",
            d.powiazani_bez_wartosci_dodanej,
            Jednostka.ZL,
        ),
    )
    prog = r.przepis("cit.estonski_prog_pasywnych")
    limit = r.iloczyn(
        "limit_pasywnych",
        "Limit przychodów pasywnych: 50 % przychodów z poprzedniego roku",
        ogolem,
        prog,
        przepisy=(CIT_28J_1_2,),
    )
    ponizej = r.porownaj(
        "ponizej_polowy",
        "Przychody pasywne są mniejsze niż połowa przychodów",
        pasywne,
        Relacja.MNIEJSZE,
        limit,
        (CIT_28J_1_2, CIT_28J_1_2_G),
    )
    opis = (
        "Przychody pasywne są mniejsze niż 50 % przychodów z poprzedniego roku."
        if ponizej
        else "Przychody pasywne nie są mniejsze niż 50 % przychodów z poprzedniego roku."
    )
    r.ustal("spelniony", "Warunek przychodów pasywnych spełniony", ponizej, opis, (CIT_28J_1_2,))
    return r.wynik()


def zatrudnienie(r: Rachunek, d: DaneZatrudnienia) -> Obliczenie:
    """Warunek art. 28j ust. 1 pkt 3: start działalności, etaty, a gdy one nie wystarczą, wydatki na wynagrodzenia."""
    okres = Okres(d.rok_od, d.rok_do)
    start = _start_dzialalnosci(r, d)
    etaty = not start and _etaty(r, d, okres)
    wydatki = not start and not etaty and _wydatki(r, d, okres)
    spelniony = start or etaty or wydatki
    sposob = "start" if start else "etaty" if etaty else "wynagrodzenia" if wydatki else "brak"
    opis = (
        "Zatrudnienie albo wydatki na wynagrodzenia spełniają warunek."
        if spelniony
        else "Zatrudnienie ani wydatki na wynagrodzenia nie spełniają warunku."
    )
    r.ustal(
        "spelniony",
        "Warunek zatrudnienia albo wydatków spełniony",
        spelniony,
        opis,
        (CIT_28J_1_3_A, CIT_28J_1_3_B, CIT_28J_2_2),
    )
    r.ustal(
        "sposob",
        "Sposób spełnienia warunku zatrudnienia",
        sposob,
        "Pierwszy spełniony sposób w kolejności: start, etaty, wynagrodzenia.",
        (),
    )
    return r.wynik()


def _start_dzialalnosci(r: Rachunek, d: DaneZatrudnienia) -> bool:
    przepisy = (CIT_28J_2_2,)
    if d.rok_od_rozpoczecia is None:
        r.ustal(
            "start_dzialalnosci",
            "Działalność trwa dłużej niż trzy lata",
            False,
            "Po trzech latach działalności warunku startu nie ma.",
            przepisy,
        )
        return False
    ostatni_rok = 1 + int(r.przepis("cit.estonski_lata_startu").wartosc)
    if not 1 <= d.rok_od_rozpoczecia <= ostatni_rok:
        raise ValueError(f"Rok od rozpoczęcia działalności {d.rok_od_rozpoczecia} jest poza zakresem startu.")
    if d.rok_od_rozpoczecia == 1:
        r.ustal(
            "start_dzialalnosci",
            "Pierwszy rok działalności",
            True,
            "Pierwszy rok działalności spełnia warunek startu.",
            przepisy,
        )
        return True

    etaty_koniec = r.dana("etaty_na_koniec", "Etaty na koniec roku", d.etaty_na_koniec, Jednostka.SZTUKI)
    etaty_poprzednio = r.dana(
        "etaty_na_koniec_poprzedniego",
        "Etaty na koniec poprzedniego roku",
        d.etaty_na_koniec_poprzedniego,
        Jednostka.SZTUKI,
    )
    docelowe = r.porownaj(
        "docelowe_etaty",
        "Etaty na koniec roku co najmniej docelowe",
        etaty_koniec,
        Relacja.NIE_MNIEJSZE,
        r.przepis("cit.estonski_etaty"),
        przepisy,
    )
    przyrost = r.roznica("przyrost_etatow", "Przyrost etatów w roku", etaty_koniec, etaty_poprzednio)
    przyrost_wystarcza = r.porownaj(
        "przyrost_wystarcza",
        "Przyrost etatów co najmniej wymagany wzrost",
        przyrost,
        Relacja.NIE_MNIEJSZE,
        r.przepis("cit.estonski_wzrost_etatow"),
        przepisy,
    )
    start = docelowe or przyrost_wystarcza
    opis = (
        "Zatrudnienie osiąga docelową liczbę etatów albo rośnie o wymagany wzrost."
        if start
        else "Zatrudnienie nie osiąga docelowej liczby etatów ani nie rośnie o wymagany wzrost."
    )
    r.ustal("start_dzialalnosci", "Rok startu spełnia warunek zatrudnienia", start, opis, przepisy)
    return start


def _etaty(r: Rachunek, d: DaneZatrudnienia, okres: Okres) -> bool:
    maly_pierwszy = d.maly and d.pierwszy_rok_ryczaltu
    if maly_pierwszy:
        dni = r.dana("dni_z_1_etatem", "Dni zatrudnienia na jeden etat", Decimal(d.dni_z_1_etatem), Jednostka.DNI)
        przepisy = (CIT_28J_3_1,)
    else:
        dni = r.dana("dni_z_3_etatami", "Dni zatrudnienia na trzy etaty", Decimal(d.dni_z_3_etatami), Jednostka.DNI)
        przepisy = (CIT_28J_1_3_A,)

    if _dwanascie_miesiecy(r, d, okres):
        wymagane = r.przepis("cit.estonski_etaty_dni")
    else:
        # Rok krótszy albo dłuższy niż dwanaście miesięcy: próg to 82 % dni roku, bez zaokrąglenia.
        dni_roku = r.dni("dni_roku", "Dni w roku podatkowym", okres, (CIT_28J_1_3_A,))
        wymagane = r.iloczyn(
            "wymagane_dni",
            "Wymagane dni: 82 % dni roku",
            dni_roku,
            r.przepis("cit.estonski_etaty_udzial_dni"),
            przepisy=(CIT_28J_1_3_A,),
        )
    return r.porownaj(
        "dni_etatow",
        "Dni zatrudnienia co najmniej wymagane",
        dni,
        Relacja.NIE_MNIEJSZE,
        wymagane,
        przepisy,
    )


def _dwanascie_miesiecy(r: Rachunek, d: DaneZatrudnienia, okres: Okres) -> bool:
    # Rok liczy się jako dwanaście miesięcy kalendarzowych tylko od pierwszego dnia miesiąca do jego końca.
    dwanascie = (
        d.rok_od.day == 1
        and d.rok_do == ostatni_dzien_miesiaca(d.rok_do)
        and len(okres.miesiace()) == 12
    )
    opis = (
        "Rok obejmuje dwanaście kolejnych miesięcy kalendarzowych."
        if dwanascie
        else "Rok nie obejmuje dwunastu kolejnych miesięcy kalendarzowych."
    )
    r.ustal("dwanascie_miesiecy", "Rok ma dwanaście miesięcy kalendarzowych", dwanascie, opis, (CIT_28J_1_3_A,))
    return dwanascie


def _wydatki(r: Rachunek, d: DaneZatrudnienia, okres: Okres) -> bool:
    _sprawdz_miesiace(d, okres)
    przecietne = r.przepis("cit.przecietne_wynagrodzenie_iii_kwartalu", d.rok_od)
    if d.maly and d.pierwszy_rok_ryczaltu:
        # Mały podatnik w pierwszym roku liczy najpierw próg uproszczony: jedna krotność i tylko umowy inne niż o pracę.
        uproszczony = _wydatki_progu(
            r,
            d,
            przecietne,
            przedrostek="uproszczony_",
            krotnosc="cit.estonski_krotnosc_maly",
            osoby="cit.estonski_osoby_maly",
            z_umowa_o_prace=False,
            przepisy=(CIT_28J_3_2,),
        )
        if uproszczony:
            return True
    # Zwykły próg liczy wydatki według brzmienia roku: od roku po 31.12.2026 także umowy o pracę.
    z_umowa_o_prace = r.obowiazuje("cit.estonski_nowe_brzmienie", d.rok_od, jako="nowe_brzmienie")
    return _wydatki_progu(
        r,
        d,
        przecietne,
        przedrostek="",
        krotnosc="cit.estonski_krotnosc",
        osoby="cit.estonski_osoby",
        z_umowa_o_prace=z_umowa_o_prace,
        # Od nowego brzmienia próg czyta także art. 2 pkt 15 lit. a DU/2026/1585.
        przepisy=(CIT_28J_1_3_B, CIT_28J_1_3_B_NOWE) if z_umowa_o_prace else (CIT_28J_1_3_B,),
    )


def _sprawdz_miesiace(d: DaneZatrudnienia, okres: Okres) -> None:
    podane = [(miesiac.pierwszy_dzien.year, miesiac.pierwszy_dzien.month) for miesiac in d.miesiace]
    if len(set(podane)) != len(podane):
        raise ValueError("Miesiące roku powtarzają się w liście wynagrodzeń.")
    oczekiwane = {(miesiac.od.year, miesiac.od.month) for miesiac in okres.miesiace()}
    if set(podane) != oczekiwane:
        raise Odmowa(
            kod="cit.estonski_brak_miesiecy",
            komunikat="Podaj wynagrodzenia za każdy miesiąc roku podatkowego.",
            co_dalej="Uzupełnij listy płac albo wpisz brakujące miesiące.",
            pole="miesiace",
            przepisy=(CIT_28J_1_3_B,),
        )


def _wydatki_progu(
    r: Rachunek,
    d: DaneZatrudnienia,
    przecietne: Kwota,
    *,
    przedrostek: str,
    krotnosc: str,
    osoby: str,
    z_umowa_o_prace: bool,
    przepisy: tuple[Podstawa, ...],
) -> bool:
    # Każdy miesiąc musi osiągnąć próg, więc wynik to najmniejsza wartość z miesięcy.
    wydatki: list[Kwota] = []
    liczba_osob: list[Kwota] = []
    for miesiac in d.miesiace:
        wydatki.append(_wydatki_miesiaca(r, miesiac, przedrostek, z_umowa_o_prace))
        liczba = miesiac.osoby_razem if z_umowa_o_prace else miesiac.osoby_inne
        liczba_osob.append(
            r.dana(
                f"{przedrostek}osoby@{miesiac.pierwszy_dzien.isoformat()}",
                "Osoby z wynagrodzeniem w miesiącu",
                Decimal(liczba),
                Jednostka.SZTUKI,
            )
        )

    prog = r.iloczyn(
        f"{przedrostek}prog_wydatkow",
        "Próg miesięcznych wydatków na wynagrodzenia",
        przecietne,
        r.przepis(krotnosc),
        przepisy=przepisy,
    )
    najnizsze = r.mniejsza(
        f"{przedrostek}najnizsze_wydatki",
        "Najniższe miesięczne wydatki w roku",
        wydatki[0],
        *wydatki[1:],
        przepisy=przepisy,
    )
    wydatki_ok = r.porownaj(
        f"{przedrostek}wydatki_wystarczaja",
        "Wydatki co najmniej próg w każdym miesiącu",
        najnizsze,
        Relacja.NIE_MNIEJSZE,
        prog,
        przepisy,
    )
    najmniej_osob = r.mniejsza(
        f"{przedrostek}najmniej_osob",
        "Najmniejsza liczba osób w miesiącu roku",
        liczba_osob[0],
        *liczba_osob[1:],
        przepisy=przepisy,
    )
    osoby_ok = r.porownaj(
        f"{przedrostek}osoby_wystarczaja",
        "Liczba osób co najmniej próg w każdym miesiącu",
        najmniej_osob,
        Relacja.NIE_MNIEJSZE,
        r.przepis(osoby),
        przepisy,
    )
    return wydatki_ok and osoby_ok


def _wydatki_miesiaca(
    r: Rachunek, miesiac: MiesiacWynagrodzen, przedrostek: str, z_umowa_o_prace: bool
) -> Kwota:
    iso = miesiac.pierwszy_dzien.isoformat()
    inne = r.dana(
        f"{przedrostek}wynagrodzenia_inne@{iso}",
        "Wynagrodzenia z umów innych niż umowa o pracę",
        miesiac.wynagrodzenia_inne,
        Jednostka.ZL,
    )
    if not z_umowa_o_prace:
        return inne
    praca = r.dana(
        f"{przedrostek}wynagrodzenia_praca@{iso}",
        "Wynagrodzenia z umowy o pracę",
        miesiac.wynagrodzenia_praca,
        Jednostka.ZL,
    )
    return r.suma(f"{przedrostek}wydatki@{iso}", "Wydatki na wynagrodzenia w miesiącu", praca, inne)


def warunki_formalne(r: Rachunek, d: DaneWarunkowFormalnych) -> Obliczenie:
    """Cztery warunki formalne z art. 28j ust. 1 pkt 4 do 6, każdy zapisany osobno."""
    wyniki = (
        _pole(
            r,
            "wspolnicy_tylko_osoby_fizyczne",
            "Wspólnicy są tylko osobami fizycznymi",
            d.wspolnicy_tylko_osoby_fizyczne,
            (CIT_28J_1_4,),
        ),
        _pole(
            r,
            "wspolnicy_bez_praw_z_fundacji_i_trustow",
            "Wspólnicy nie mają praw z fundacji i trustów, "
            "fundatorzy i beneficjenci fundacji rodzinnej nie naruszają warunku",
            d.wspolnicy_bez_praw_z_fundacji_i_trustow,
            (CIT_28J_1_4,),
        ),
        _pole(
            r,
            "brak_udzialow_i_praw_w_innych_podmiotach",
            "Spółka nie ma udziałów ani praw w innych podmiotach",
            d.brak_udzialow_i_praw_w_innych_podmiotach,
            (CIT_28J_1_5,),
        ),
        _pole(
            r,
            "brak_sprawozdan_msr",
            "Spółka nie sporządza sprawozdań finansowych według MSR",
            d.brak_sprawozdan_msr,
            (CIT_28J_1_6,),
        ),
    )
    spelniony = all(wyniki)
    opis = (
        "Wszystkie warunki formalne są spełnione."
        if spelniony
        else "Co najmniej jeden warunek formalny nie jest spełniony."
    )
    r.ustal(
        "spelniony",
        "Warunki formalne spełnione",
        spelniony,
        opis,
        (CIT_28J_1_4, CIT_28J_1_5, CIT_28J_1_6),
    )
    return r.wynik()


def _pole(r: Rachunek, klucz: str, nazwa: str, spelniony: bool, przepisy: tuple[Podstawa, ...]) -> bool:
    opis = "Warunek jest spełniony." if spelniony else "Warunek nie jest spełniony."
    r.ustal(klucz, nazwa, spelniony, opis, przepisy)
    return spelniony


def _wybor[D](klucz: str, regula: Regula[D]) -> Wybor[D]:
    # Spółka z CIT i CIT estońskim: przepis od tych statusów nie zależy, więc jeden wiersz obejmuje oba.
    return Wybor(
        klucz=klucz,
        od=OD_ROKU_PODATKOWEGO,
        wiersze=(Wiersz(gdy=Gdy(forma=(Forma.SPOLKA_ZOO,)), regula=regula, okno=_OKNO), BRAK_FORMA),
    )


WYBOR_POWIAZANIE: Wybor[DanePowiazania] = _wybor("cit.estonski_powiazanie", powiazanie)
WYBOR_PRZYCHODY_PASYWNE: Wybor[DanePrzychodowPasywnych] = _wybor("cit.estonski_przychody_pasywne", przychody_pasywne)
WYBOR_ZATRUDNIENIE: Wybor[DaneZatrudnienia] = _wybor("cit.estonski_zatrudnienie", zatrudnienie)
WYBOR_WARUNKI_FORMALNE: Wybor[DaneWarunkowFormalnych] = _wybor("cit.estonski_warunki_formalne", warunki_formalne)

WYBORY: tuple[
    Wybor[DanePowiazania]
    | Wybor[DanePrzychodowPasywnych]
    | Wybor[DaneZatrudnienia]
    | Wybor[DaneWarunkowFormalnych],
    ...,
] = (WYBOR_POWIAZANIE, WYBOR_PRZYCHODY_PASYWNE, WYBOR_ZATRUDNIENIE, WYBOR_WARUNKI_FORMALNE)
