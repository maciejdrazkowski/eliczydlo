"""Reguły odsetek, długu na kapitał i odpisu należności CIT: koszt niepodatkowy (NKUP) z art. 16 ust. 1.

Reguły zwracają tylko kwoty i ustalenia. Zapis różnic robi usługa.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date

from eliczydlo.moduly.cit.dane_finansowanie_nkup import (
    CelDlugu,
    DaneDluguNaKapital,
    DaneOdpisuNaleznosci,
    DaneOdsetek,
    PrzeslankaNiesciagalnosci,
)
from eliczydlo.moduly.cit.podstawy import (
    BRAK_FORMA,
    BRAK_RYCZALT,
    CIT_16_1_11,
    CIT_16_1_13,
    CIT_16_1_13E,
    CIT_16_1_13F,
    CIT_16_1_1D,
    CIT_16_1_1E,
    CIT_16_1_26A,
    CIT_16_2A_1,
)
from eliczydlo.silnik.firma import Forma, Opodatkowanie
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

KODY_ODMOW: tuple[str, ...] = (
    "cit.odsetki_ponad_naliczone",
    "cit.dlug_brak_odpowiedzi",
    "cit.dlug_brak_pierwotnego",
    "cit.dlug_kapital_ponad_calosc",
    "cit.dlug_kapital_zero",
    "cit.odpis_brak_uzasadnienia",
)

# Brzmienie pkt 11 do 13f i 26a oraz ust. 2a pkt 1 art. 16 obowiązuje od 17.01.2025 (DU/2025/278).
OD = date(2025, 1, 17)
_OKNO = Okno(OD, None)
_GDY_SPOLKA_CIT = Gdy(forma=(Forma.SPOLKA_ZOO,), opodatkowanie=(Opodatkowanie.CIT,))
# Odmowy form w podstawach zaczynają się od 18.03.2026, a ten wybór musi pokryć cały okres od 17.01.2025.
_BRAK_RYCZALT = replace(BRAK_RYCZALT, okno=_OKNO)
_BRAK_FORMA = replace(BRAK_FORMA, okno=_OKNO)

_PRZEPISY_ODSETEK: tuple[Podstawa, ...] = (CIT_16_1_11,)
_PRZEPISY_ODPISU: tuple[Podstawa, ...] = (CIT_16_1_26A, CIT_16_2A_1)
_PRZEPISY_KOLEJNEGO: tuple[Podstawa, ...] = (CIT_16_1_1D, CIT_16_1_1E)

_OPIS_NIEJASNE = (
    "Przepis o kolejnym finansowaniu (art. 16 ust. 1d i 1e) obowiązuje od roku podatkowego 2027. "
    "Dla roku przed 2027 liczy się proporcję tak jak po zmianie i zaznacza to jako niejasne."
)
_OPIS_OBOWIAZUJE = "Przepis o kolejnym finansowaniu obowiązuje dla tego roku."


def _grosze(r: Rachunek, klucz: str, nazwa: str, kwota: Kwota) -> Kwota:
    # Każdy wynik zaokrąglamy do groszy. To założenie techniczne, nie treść przepisu.
    return r.zaokraglij(klucz, nazwa, kwota, Zaokraglenie.GROSZ_OD_POLOWY, przepisy=())


def _brak_odpowiedzi(pole: str, przepisy: tuple[Podstawa, ...]) -> Odmowa:
    return Odmowa(
        kod="cit.dlug_brak_odpowiedzi",
        komunikat="Brakuje odpowiedzi o finansowaniu.",
        co_dalej="Uzupełnij pole i zapisz ponownie.",
        pole=pole,
        przepisy=przepisy,
    )


def _ponad_calosc(pole: str, przepisy: tuple[Podstawa, ...]) -> Odmowa:
    return Odmowa(
        kod="cit.dlug_kapital_ponad_calosc",
        komunikat="Kwota na ten cel jest większa niż cały dług.",
        co_dalej="Popraw kwoty i zapisz ponownie.",
        pole=pole,
        przepisy=przepisy,
    )


def odsetki_niezaplacone(r: Rachunek, d: DaneOdsetek) -> Obliczenie:
    """Odsetki naliczone, lecz niezapłacone albo umorzone: koszt dopiero przy zapłacie, umorzone nigdy."""
    naliczone = r.dana("naliczone", "Odsetki naliczone", d.naliczone, Jednostka.ZL)
    zaplacone = r.dana("zaplacone", "Odsetki zapłacone", d.zaplacone, Jednostka.ZL)
    umorzone = r.dana("umorzone", "Odsetki umorzone", d.umorzone, Jednostka.ZL)
    zaplacone_i_umorzone = r.suma(
        "zaplacone_i_umorzone", "Odsetki zapłacone i umorzone", zaplacone, umorzone, przepisy=_PRZEPISY_ODSETEK
    )
    if r.porownaj(
        "ponad_naliczone",
        "Zapłacone i umorzone większe od naliczonych",
        zaplacone_i_umorzone,
        Relacja.WIEKSZE,
        naliczone,
        przepisy=_PRZEPISY_ODSETEK,
    ):
        raise Odmowa(
            kod="cit.odsetki_ponad_naliczone",
            komunikat="Zapłacone i umorzone odsetki są większe niż naliczone.",
            co_dalej="Popraw kwoty i zapisz ponownie.",
            pole="zaplacone",
            przepisy=_PRZEPISY_ODSETEK,
        )
    if d.od_wlasnego_kapitalu:
        # Odsetki od własnego kapitału nie stają się kosztem po zapłacie, więc cała kwota jest trwała.
        trwale_surowe = r.suma("trwale_surowe", "Odsetki od własnego kapitału", naliczone, przepisy=(CIT_16_1_13,))
        do_uznania_surowe = r.zero(
            "do_uznania_surowe",
            "Odsetki do uznania przy zapłacie",
            "Odsetki od własnego kapitału nie stają się kosztem po zapłacie.",
            przepisy=(CIT_16_1_13,),
        )
    else:
        trwale_surowe = r.suma("trwale_surowe", "Odsetki umorzone", umorzone, przepisy=_PRZEPISY_ODSETEK)
        do_uznania_surowe = r.roznica(
            "do_uznania_surowe",
            "Odsetki niezapłacone, do uznania przy zapłacie",
            naliczone,
            zaplacone,
            umorzone,
            przepisy=_PRZEPISY_ODSETEK,
        )
    trwale = _grosze(r, "trwale", "Odsetki trwale poza kosztem", trwale_surowe)
    do_uznania = _grosze(r, "do_uznania", "Odsetki do uznania przy zapłacie", do_uznania_surowe)
    nkup = r.suma("nkup", "Koszt niepodatkowy", do_uznania, trwale, przepisy=_PRZEPISY_ODSETEK)
    return r.wynik(nkup, trwale, do_uznania)


def dlug_na_kapital(r: Rachunek, d: DaneDluguNaKapital) -> Obliczenie:
    """Koszt długu na nabycie spółki albo na transakcję kapitałową, w udziale kapitału przeznaczonego na cel."""
    koszty = r.dana("koszty", "Koszty finansowania dłużnego", d.koszty, Jednostka.ZL)
    obowiazuje = r.obowiazuje("cit.dlug_kolejny", d.poczatek_roku)
    niejasne = d.kolejne_finansowanie and not obowiazuje
    r.ustal(
        "niejasne",
        "Przepis niejasny",
        niejasne,
        _OPIS_NIEJASNE if niejasne else _OPIS_OBOWIAZUJE,
        przepisy=_PRZEPISY_KOLEJNEGO,
    )
    if d.cel is CelDlugu.NABYCIE_SPOLKI:
        przepisy = (CIT_16_1_13E,)
        if d.kontynuacja_dzialalnosci is None:
            raise _brak_odpowiedzi("kontynuacja_dzialalnosci", przepisy)
        objete = d.kontynuacja_dzialalnosci
        powod = "Brak kontynuacji działalności spółki: pkt 13e tu nie obejmuje kosztu."
    else:
        przepisy = (CIT_16_1_13F,)
        if d.od_powiazanego is None:
            raise _brak_odpowiedzi("od_powiazanego", przepisy)
        objete = d.od_powiazanego and not d.nabycie_niepowiazanego and not d.od_banku_ue
        powod = "Dług nie jest od podmiotu powiązanego albo wchodzi w wyjątek z pkt 13f lit. a lub b."
    if not objete:
        nkup_surowy = r.zero("nkup_surowy", "Koszt niepodatkowy", powod, przepisy=przepisy)
    else:
        if d.kapital_calkowity <= 0:
            raise Odmowa(
                kod="cit.dlug_kapital_zero",
                komunikat="Całkowity kapitał finansowania musi być większy od zera.",
                co_dalej="Popraw kwotę kapitału i zapisz ponownie.",
                pole="kapital_calkowity",
                przepisy=przepisy,
            )
        calosc = r.dana("kapital_calkowity", "Całkowity kapitał finansowania", d.kapital_calkowity, Jednostka.ZL)
        if d.kolejne_finansowanie:
            # Przy kolejnym finansowaniu udział to niespłacona część pierwotnego długu, ust. 1e pkt 2.
            if d.niesplacony_pierwotny is None:
                raise Odmowa(
                    kod="cit.dlug_brak_pierwotnego",
                    komunikat="Brakuje niespłaconej kwoty pierwotnego długu.",
                    co_dalej="Uzupełnij pole i zapisz ponownie.",
                    pole="niesplacony_pierwotny",
                    przepisy=przepisy,
                )
            if d.niesplacony_pierwotny > d.kapital_calkowity:
                raise _ponad_calosc("niesplacony_pierwotny", przepisy)
            czesc = r.dana(
                "niesplacony_pierwotny",
                "Niespłacona kwota pierwotnego długu",
                d.niesplacony_pierwotny,
                Jednostka.ZL,
            )
        else:
            if d.kapital_na_cel > d.kapital_calkowity:
                raise _ponad_calosc("kapital_na_cel", przepisy)
            czesc = r.dana("kapital_na_cel", "Kapitał przeznaczony na cel", d.kapital_na_cel, Jednostka.ZL)
        nkup_surowy = r.proporcja("nkup_surowy", "Koszt niepodatkowy", koszty, czesc, calosc, przepisy=przepisy)
    nkup = _grosze(r, "nkup", "Koszt niepodatkowy", nkup_surowy)
    return r.wynik(nkup)


def odpis_naleznosci(r: Rachunek, d: DaneOdpisuNaleznosci) -> Obliczenie:
    """Odpis należności: bez uprawdopodobnienia cały jest NKUP, z uprawdopodobnieniem NKUP jest część ponad przychód należny."""
    odpis = r.dana("odpis", "Odpis należności", d.odpis, Jednostka.ZL)
    # Należność idzie do śladu, żeby wyjaśnienie pokazało, z jakiej kwoty liczono odpis.
    r.dana("naleznosc", "Należność", d.naleznosc, Jednostka.ZL)
    if d.przeslanka is PrzeslankaNiesciagalnosci.BRAK:
        nkup_surowy = r.suma("nkup_surowy", "Koszt niepodatkowy", odpis, przepisy=_PRZEPISY_ODPISU)
    else:
        if d.przeslanka is PrzeslankaNiesciagalnosci.INNA_UPRAWDOPODOBNIONA and not (d.uzasadnienie or "").strip():
            # Lista w ust. 2a pkt 1 jest przykładowa („w szczególności”), więc inna przesłanka wymaga opisu.
            raise Odmowa(
                kod="cit.odpis_brak_uzasadnienia",
                komunikat="Ta podstawa odpisu wymaga uzasadnienia.",
                co_dalej="Opisz, dlaczego należność jest nieściągalna.",
                pole="uzasadnienie",
                przepisy=_PRZEPISY_ODPISU,
            )
        w_przychodach = r.dana(
            "w_przychodach_naleznych",
            "Część należności ujęta w przychodach należnych",
            d.w_przychodach_naleznych,
            Jednostka.ZL,
        )
        koszt = r.mniejsza("koszt", "Odpis zaliczony do kosztów", odpis, w_przychodach, przepisy=_PRZEPISY_ODPISU)
        nkup_surowy = r.roznica("nkup_surowy", "Odpis ponad przychód należny", odpis, koszt, przepisy=_PRZEPISY_ODPISU)
    nkup = _grosze(r, "nkup", "Koszt niepodatkowy", nkup_surowy)
    return r.wynik(nkup)


WYBOR_ODSETEK: Wybor[DaneOdsetek] = Wybor(
    klucz="cit.odsetki_niezaplacone",
    od=OD,
    wiersze=(Wiersz(gdy=_GDY_SPOLKA_CIT, regula=odsetki_niezaplacone, okno=_OKNO), _BRAK_RYCZALT, _BRAK_FORMA),
)

WYBOR_DLUGU_NA_KAPITAL: Wybor[DaneDluguNaKapital] = Wybor(
    klucz="cit.dlug_na_kapital",
    od=OD,
    wiersze=(Wiersz(gdy=_GDY_SPOLKA_CIT, regula=dlug_na_kapital, okno=_OKNO), _BRAK_RYCZALT, _BRAK_FORMA),
)

WYBOR_ODPISU_NALEZNOSCI: Wybor[DaneOdpisuNaleznosci] = Wybor(
    klucz="cit.odpis_naleznosci",
    od=OD,
    wiersze=(Wiersz(gdy=_GDY_SPOLKA_CIT, regula=odpis_naleznosci, okno=_OKNO), _BRAK_RYCZALT, _BRAK_FORMA),
)

WYBORY: tuple[Wybor[DaneOdsetek] | Wybor[DaneDluguNaKapital] | Wybor[DaneOdpisuNaleznosci], ...] = (
    WYBOR_ODSETEK,
    WYBOR_DLUGU_NA_KAPITAL,
    WYBOR_ODPISU_NALEZNOSCI,
)
