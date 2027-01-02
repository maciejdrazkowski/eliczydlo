"""Reguły zarządu spółki z o.o.: koniec mandatu członka, dane na pismach i badanie na żądanie wspólników."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.rdzen.dane_zarzad import DaneBadania, DaneMandatu, DanePisma, RokObrotowy
from eliczydlo.moduly.rdzen.podstawy import (
    BRAK_ZOO,
    KSH_11_3,
    KSH_202_1,
    KSH_202_2,
    KSH_202_3,
    KSH_202_4,
    KSH_206_1,
    KSH_223,
)
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Stan, Wiersz, Wybor

# Stan prawny najstarszego przeczytanego tekstu KSH: DU/2000/1037 t.j. 2024 poz. 18, od 5.12.2023.
OD = date(2023, 12, 5)

_TYLKO_ZOO = Gdy(forma=(Forma.SPOLKA_ZOO,))

_BRAK_ZOO = Brak(
    gdy=Gdy(forma=(Forma.JDG, Forma.SPOLKA_CYWILNA)),
    stan=Stan.NIE_DOTYCZY,
    kod=BRAK_ZOO[0],
    komunikat=BRAK_ZOO[1],
    co_dalej=BRAK_ZOO[2],
    okno=Okno(OD, None),
)

KODY_ODMOW: tuple[str, ...] = (
    "rdzen.mandat_przed_powolaniem",
    "rdzen.mandat_brak_lat",
    "rdzen.nominal_ponad_kapital",
    "rdzen.czlonka_nie_ma",
    "rdzen.brak_danych_spolki",
)

KOD_BRAK_LAT = "rdzen.mandat_brak_lat"


def mandat(r: Rachunek, d: DaneMandatu) -> Obliczenie:
    if d.koniec is not None and d.koniec < d.powolano:
        raise Odmowa(
            "rdzen.mandat_przed_powolaniem",
            "Mandat nie może się skończyć przed powołaniem.",
            "Popraw datę.",
            pole="dzien",
            przepisy=(KSH_202_1,),
        )
    if d.umowa_do is not None:
        r.ustal(
            "koniec_z_umowy",
            "Koniec mandatu z umowy spółki",
            d.umowa_do,
            "Umowa spółki określa koniec mandatu, bo stanowi inaczej niż ustawa.",
            (KSH_202_1,),
        )
        koniec = d.umowa_do
    else:
        koniec = _koniec_z_lat(r, d)
    # Koniec zapisany przez użytkownika wygrywa, gdy jest wcześniejszy albo gdy nie ma innego końca.
    if d.koniec is not None and (koniec is None or d.koniec < koniec):
        koniec = d.koniec
    if koniec is None:
        r.ustal("trwa", "Mandat trwa", True, "Program nie zna dnia końca mandatu.", (KSH_202_1,))
    else:
        r.ustal("trwa", "Mandat trwa", False, "Mandat ma dzień końca.", (KSH_202_1,))
        r.ustal("mandat_do", "Dzień końca mandatu", koniec, "Mandat kończy się tego dnia.", (KSH_202_4,))
    return r.wynik()


def _koniec_z_lat(r: Rachunek, d: DaneMandatu) -> date | None:
    if d.ostatni_rok_do is not None:
        return _koniec_po_dacie(r, d, d.ostatni_rok_do)
    poczatek = d.wspolna_od or d.powolano
    r.ustal(
        "poczatek_liczenia",
        "Początek liczenia kadencji",
        poczatek,
        "Kadencję liczy się od wspólnej kadencji zarządu, a bez niej od powołania.",
        (KSH_202_3,) if d.wspolna_od is not None else (KSH_202_1,),
    )
    if not d.lata:
        raise _brak_lat()
    granica = r.przesun(
        "granica_lat",
        "Granica liczenia pełnych lat",
        poczatek,
        r.przepis("rdzen.mandat_luka_lat"),
        (KSH_202_1,),
    )
    pierwszy = d.lata[0]
    if pierwszy.od > poczatek and r.porownaj_dni(
        "brak_dawnych_lat",
        "Pierwszy rok obrotowy przypada po granicy",
        pierwszy.od,
        Relacja.NIE_MNIEJSZE,
        granica,
        (KSH_202_1,),
    ):
        raise _brak_lat()
    pelne = tuple(
        rok
        for rok in d.lata
        if r.porownaj_dni(
            f"pelny_rok_{rok.od.year}",
            "Rok obrotowy zaczyna się nie wcześniej niż początek liczenia",
            rok.od,
            Relacja.NIE_MNIEJSZE,
            poczatek,
            (KSH_202_2,),
        )
    )
    numer = d.kadencja_lat or 1
    if len(pelne) < numer:
        # Rok o tym numerze jeszcze nie jest w programie, więc kadencja trwa.
        return None
    rok = pelne[numer - 1]
    r.ustal(
        "rok_kadencji",
        "Ostatni dzień roku kadencji",
        rok.do,
        "Mandat kończy się po zatwierdzeniu sprawozdania za ten rok.",
        (KSH_202_2,),
    )
    return _zatwierdzenie(r, rok)


def _koniec_po_dacie(r: Rachunek, d: DaneMandatu, dzien: date) -> date | None:
    pierwszy_od = d.lata[0].od if d.lata else d.powolano
    if dzien < pierwszy_od:
        raise _brak_lat()
    r.ustal(
        "rok_kadencji",
        "Ostatni dzień roku kadencji",
        dzien,
        "Ostatni dzień kadencji podany przez użytkownika.",
        (KSH_202_2,),
    )
    rok = next((rok for rok in d.lata if rok.do == dzien), None)
    if rok is None:
        # Rok z tym końcem jeszcze nie ma w programie, więc kadencja trwa.
        return None
    return _zatwierdzenie(r, rok)


def _zatwierdzenie(r: Rachunek, rok: RokObrotowy) -> date | None:
    if rok.zatwierdzono is not None:
        r.ustal(
            "zatwierdzono",
            "Dzień zatwierdzenia sprawozdania za rok kadencji",
            rok.zatwierdzono,
            "Zgromadzenie zatwierdzające sprawozdanie kończy mandat.",
            (KSH_202_2,),
        )
    return rok.zatwierdzono


def _brak_lat() -> Odmowa:
    return Odmowa(
        KOD_BRAK_LAT,
        "Program nie zna lat obrotowych od powołania.",
        "Podaj ostatni dzień ostatniego roku kadencji albo znany dzień końca mandatu.",
        pole="powolano",
        przepisy=(KSH_202_1,),
    )


def dane_na_pismach(r: Rachunek, d: DanePisma) -> Obliczenie:
    braki: list[str] = []
    firma = f"{d.firma} w organizacji" if d.w_organizacji else d.firma
    r.ustal("firma", "Firma na piśmie", firma, "Firma z dopiskiem „w organizacji”, dopóki spółka nie jest wpisana.", (KSH_11_3,))
    r.ustal("siedziba", "Siedziba spółki", d.siedziba, "Siedziba spółki na piśmie.", (KSH_206_1,))
    if d.adres is None:
        braki.append("adres")
    else:
        r.ustal("adres", "Adres spółki", d.adres, "Adres spółki na piśmie.", (KSH_206_1,))
    if not d.w_organizacji:
        # Sąd i numer KRS są na piśmie dopiero po wpisie do rejestru.
        if d.sad is None:
            braki.append("sąd rejestrowy")
        else:
            r.ustal("sad", "Sąd rejestrowy", d.sad, "Sąd, w którym jest dokumentacja spółki.", (KSH_206_1,))
        if d.krs is None:
            braki.append("numer KRS")
        else:
            r.ustal("krs", "Numer KRS", d.krs, "Numer, pod którym spółka jest wpisana do rejestru.", (KSH_206_1,))
    r.ustal("nip", "NIP spółki", d.nip, "Numer identyfikacji podatkowej spółki.", (KSH_206_1,))
    if d.kapital is None:
        braki.append("kapitał zakładowy")
    else:
        r.dana("kapital", "Kapitał zakładowy", d.kapital, Jednostka.ZL)
    r.ustal(
        "informacja_o_wkladach",
        "Informacja o niewniesionych wkładach",
        d.umowa_z_wzorca and d.wklady_niewniesione,
        "Przy wzorcu umowy pismo mówi o niewniesionych wkładach, dopóki kapitał nie jest pokryty.",
        (KSH_206_1,),
    )
    if d.grupa_spolek is not None:
        r.ustal("grupa_spolek", "Oznaczenie grupy spółek", d.grupa_spolek, "Spółka należy do grupy.", (KSH_206_1,))
    r.ustal(
        "braki",
        "Brakujące dane na piśmie",
        ", ".join(braki) or "brak",
        "Brak wymaganej danej nie jest odmową, tylko wymieniony brak.",
        (KSH_206_1,),
    )
    return r.wynik()


def badanie_na_zadanie(r: Rachunek, d: DaneBadania) -> Obliczenie:
    kapital = r.dana("kapital", "Kapitał zakładowy", d.kapital, Jednostka.ZL)
    nominal = r.dana("nominal_zadajacych", "Nominał udziałów wspólników żądających badania", d.nominal_zadajacych, Jednostka.ZL)
    if not r.porownaj(
        "w_kapitale",
        "Nominał udziałów nie przekracza kapitału",
        nominal,
        Relacja.NIE_WIEKSZE,
        kapital,
        (KSH_223,),
    ):
        raise Odmowa(
            "rdzen.nominal_ponad_kapital",
            "Udziały wspólników przekraczają kapitał zakładowy.",
            "Sprawdź kwotę w księdze udziałów.",
            pole="nominal_zadajacych",
            przepisy=(KSH_223,),
        )
    czesc = r.przepis("rdzen.badanie_na_zadanie_czesc")
    prog = r.iloczyn("prog_badania", "Próg żądania badania", kapital, czesc, przepisy=(KSH_223,))
    r.porownaj("moga_zadac", "Wspólnicy mogą żądać badania", nominal, Relacja.NIE_MNIEJSZE, prog, (KSH_223,))
    return r.wynik(nominal)


W_MANDAT: Wybor[DaneMandatu] = Wybor(
    klucz="rdzen.mandat",
    od=OD,
    wiersze=(
        Wiersz(gdy=_TYLKO_ZOO, regula=mandat, okno=Okno(OD, None)),
        _BRAK_ZOO,
    ),
)

W_DANE_NA_PISMACH: Wybor[DanePisma] = Wybor(
    klucz="rdzen.dane_na_pismach",
    od=OD,
    wiersze=(
        Wiersz(gdy=_TYLKO_ZOO, regula=dane_na_pismach, okno=Okno(OD, None)),
        _BRAK_ZOO,
    ),
)

W_BADANIE: Wybor[DaneBadania] = Wybor(
    klucz="rdzen.badanie_na_zadanie",
    od=OD,
    wiersze=(
        Wiersz(gdy=_TYLKO_ZOO, regula=badanie_na_zadanie, okno=Okno(OD, None)),
        _BRAK_ZOO,
    ),
)
