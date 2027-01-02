"""Reguły małego podatnika i stawki CIT: limit przychodów, wyłączenia z art. 19 ust. 1a i 1c i wybór 9 % albo 19 %."""

from __future__ import annotations

from decimal import Decimal
from typing import assert_never

from eliczydlo.moduly.cit.dane import StatusCit, pelne_miesiace
from eliczydlo.moduly.cit.dane_stawka import DaneMalyPodatnik, DaneStawka, Utworzenie, WkladDoInnego
from eliczydlo.moduly.cit.podstawy import (
    BRAK_FORMA,
    BRAK_RYCZALT,
    CIT_4A_10,
    CIT_19_1,
    CIT_19_1_1,
    CIT_19_1_2,
    CIT_19_1_2_A,
    CIT_19_1_2_B,
    CIT_19_1A,
    CIT_19_1A_1,
    CIT_19_1A_3,
    CIT_19_1A_4,
    CIT_19_1A_5,
    CIT_19_1C_1,
    CIT_19_1C_2A,
    CIT_19_1C_2B,
    CIT_19_1D,
    CIT_19_1E,
    OD_ROKU_PODATKOWEGO,
)
from eliczydlo.silnik.firma import Forma, Opodatkowanie
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Relacja, Rachunek
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

KODY_ODMOW: tuple[str, ...] = ("cit.status_nieaktualny",)

_CO_DALEJ_ODPOWIEDZI = "Uzupełnij odpowiedzi za ten rok podatkowy."
_KOMUNIKAT_BRAKU = "Brakuje odpowiedzi potrzebnej do tego formularza."


def maly_podatnik(r: Rachunek, d: DaneMalyPodatnik) -> Obliczenie:
    """Czy przychód z VAT poprzedniego roku nie przekroczył limitu małego podatnika, art. 4a pkt 10."""
    limit_eur = r.przepis("cit.limit_malego_podatnika")
    kurs = r.dana("kurs_malego", "Średni kurs euro z pierwszego dnia roboczego października", d.kurs_euro,
                  Jednostka.ZL_ZA_EUR)
    limit_surowy = r.przelicz("limit_surowy_zl", "Limit małego podatnika przed zaokrągleniem", limit_eur, kurs,
                              (CIT_4A_10,))
    limit_zl = r.zaokraglij("limit_zl", "Limit małego podatnika", limit_surowy, Zaokraglenie.TYSIAC_ZL_OD_POLOWY,
                            (CIT_4A_10,))
    przychod = r.dana("przychod", "Przychód z VAT w poprzednim roku podatkowym",
                      d.przychod_z_vat_poprzedni_rok, Jednostka.ZL)
    r.porownaj("maly_podatnik", "Przychód nie przekroczył limitu", przychod, Relacja.NIE_WIEKSZE, limit_zl,
               (CIT_4A_10,))
    return r.wynik(limit_zl)


def _wklad(wartosc: Decimal | None, pole: str) -> Decimal:
    # Brak wkładu, którego reguła potrzebuje, to odmowa z nazwą pola, a nie zero.
    if wartosc is None:
        raise Odmowa(
            kod="cit.brak_odpowiedzi",
            komunikat=_KOMUNIKAT_BRAKU,
            co_dalej=_CO_DALEJ_ODPOWIEDZI,
            pole=pole,
            przepisy=(CIT_19_1A,),
        )
    return wartosc


def _kurs_wkladu(kurs: Decimal | None) -> Decimal:
    # Usługa czyta kurs razem z wkładem, więc brak kursu przy wkładzie to błąd programu.
    if kurs is None:
        raise ValueError("Kurs wkładu trzeba podać razem z wkładem. To błąd programu.")
    return kurs


def _prog(
    r: Rachunek, klucz: str, nazwa: str, prog_eur: Kwota, kurs: Decimal, przepisy: tuple[Podstawa, ...]
) -> Kwota:
    # Próg w euro przelicza się kursem z października i zaokrągla do 1000 zł, tak jak limit małego podatnika.
    kurs_kwota = r.dana(f"{klucz}_kurs", f"Kurs euro dla progu: {nazwa}", kurs, Jednostka.ZL_ZA_EUR)
    surowy = r.przelicz(f"{klucz}_surowy", f"{nazwa} przed zaokrągleniem", prog_eur, kurs_kwota, przepisy)
    return r.zaokraglij(klucz, nazwa, surowy, Zaokraglenie.TYSIAC_ZL_OD_POLOWY, przepisy)


def _utworzona_wedlug_19_1a(r: Rachunek, d: DaneStawka, prog_eur: Kwota) -> bool:
    wynik: bool
    podstawy: tuple[Podstawa, ...]
    match d.utworzenie:
        case Utworzenie.ZWYKLE:
            wynik = False
            podstawy = (CIT_19_1A,)
        case Utworzenie.PRZEKSZTALCENIE_POLACZENIE_PODZIAL:
            wynik = True
            podstawy = (CIT_19_1A_1,)
        case Utworzenie.MAJATEK_Z_LIKWIDACJI:
            wynik = True
            podstawy = (CIT_19_1A_4,)
        case Utworzenie.WKLAD_ZALOZYCIELI:
            # Przepis mówi o kwocie co najmniej progu, więc równość już wyłącza stawkę 9 %.
            podstawy = (CIT_19_1A_3,)
            wklad = r.dana("wklad_otrzymany", "Wartość wkładu założycieli",
                           _wklad(d.wklad_otrzymany, "wklad_otrzymany"), Jednostka.ZL)
            prog = _prog(r, "prog_utworzenia_zl", "Próg wkładu założycieli", prog_eur,
                         _kurs_wkladu(d.kurs_wkladu_otrzymanego), podstawy)
            wynik = r.porownaj("wklad_zalozycieli", "Wkład założycieli nie mniejszy niż próg", wklad,
                               Relacja.NIE_MNIEJSZE, prog, podstawy)
        case Utworzenie.WKLAD_PO_UTWORZENIU:
            # Przy wkładzie po utworzeniu równość nie wyłącza, bo przepis mówi o wartości przekraczającej próg.
            podstawy = (CIT_19_1A_5,)
            wklad = r.dana("wklad_otrzymany", "Wartość wkładu po utworzeniu",
                           _wklad(d.wklad_otrzymany, "wklad_otrzymany"), Jednostka.ZL)
            prog = _prog(r, "prog_wkladu_zl", "Próg wkładu po utworzeniu", prog_eur,
                         _kurs_wkladu(d.kurs_wkladu_otrzymanego), podstawy)
            wynik = r.porownaj("wklad_po_utworzeniu", "Wkład przekracza próg", wklad, Relacja.WIEKSZE, prog,
                               podstawy)
        case _:
            assert_never(d.utworzenie)
    r.ustal("utworzona_wedlug_19_1a", "Podatnik utworzony według art. 19 ust. 1a", wynik,
            "Przekształcenie, wkład albo likwidacja według art. 19 ust. 1a.", podstawy)
    return wynik


def _wylaczenie_wklad(r: Rachunek, d: DaneStawka, prog_eur: Kwota) -> bool:
    wynik: bool
    podstawy: tuple[Podstawa, ...]
    match d.wklad_do_innego:
        case WkladDoInnego.BRAK:
            wynik = False
            podstawy = (CIT_19_1,)
        case WkladDoInnego.PODZIAL:
            wynik = True
            podstawy = (CIT_19_1C_1,)
        case WkladDoInnego.WKLAD:
            podstawy = (CIT_19_1C_2A,)
            wklad = r.dana("wklad_wniesiony", "Wartość wkładu wniesionego do innego podmiotu",
                           _wklad(d.wklad_wniesiony, "wklad_wniesiony"), Jednostka.ZL)
            prog = _prog(r, "prog_wkladu_wniesionego_zl", "Próg wkładu wniesionego", prog_eur,
                         _kurs_wkladu(d.kurs_wkladu_wniesionego), podstawy)
            wynik = r.porownaj("wklad_wniesiony", "Wkład wniesiony przekracza próg", wklad, Relacja.WIEKSZE, prog,
                               podstawy)
        case WkladDoInnego.MAJATEK_Z_LIKWIDACJI:
            wynik = True
            podstawy = (CIT_19_1C_2B,)
        case _:
            assert_never(d.wklad_do_innego)
    r.ustal("wylaczenie_wklad", "Wyłączenie z art. 19 ust. 1c", wynik,
            "Zdarzenie z tego albo poprzedniego roku podatkowego wyłącza stawkę 9 %.", podstawy)
    return wynik


def stawka(r: Rachunek, d: DaneStawka) -> Obliczenie:
    """Stawka dla innych źródeł: 9 % dla małego podatnika w limicie, inaczej 19 %. Zyski kapitałowe są po 19 %."""
    if d.status is StatusCit.ROZPOCZYNAJACY and d.numer_roku > 1:
        raise Odmowa(
            kod="cit.status_nieaktualny",
            komunikat="Status rozpoczynającego działalność dotyczy pierwszego roku podatkowego.",
            co_dalej="Zapisz nowy status od początku tego roku.",
            pole="status",
            przepisy=(CIT_19_1E,),
        )
    # Limit liczy się w euro za pełne miesiące, potem przelicza kursem roku i zaokrągla do 1000 zł.
    limit_eur = r.przepis("cit.limit_przychodow_euro")
    miesiace = r.dana("pelne_miesiace", "Pełne miesiące roku podatkowego", Decimal(pelne_miesiace(d.rok)),
                      Jednostka.MIESIACE)
    dwanascie = r.dana("dwanascie_miesiecy", "Miesiące roku zwykłego", Decimal(12), Jednostka.MIESIACE)
    limit_roku_eur = r.proporcja("limit_roku_eur", "Limit przychodów za rok podatkowy", limit_eur, miesiace,
                                 dwanascie, (CIT_19_1_2_A, CIT_19_1_2_B))
    kurs_roku = r.dana("kurs_roku", "Średni kurs euro z pierwszego dnia roboczego roku podatkowego", d.kurs_roku,
                       Jednostka.ZL_ZA_EUR)
    limit_surowy = r.przelicz("limit_surowy_zl", "Limit przychodów przed zaokrągleniem", limit_roku_eur, kurs_roku,
                              (CIT_19_1_2_A,))
    limit_zl = r.zaokraglij("limit_przychodow_zl", "Limit przychodów dla stawki obniżonej", limit_surowy,
                            Zaokraglenie.TYSIAC_ZL_OD_POLOWY, (CIT_19_1_2_A,))

    przychody = r.dana("przychody_roku", "Przychody roku podatkowego", d.przychody_roku, Jednostka.ZL)
    w_limicie = r.porownaj("przychody_w_limicie", "Przychody nie większe niż limit", przychody,
                           Relacja.NIE_WIEKSZE, limit_zl, (CIT_19_1_2,))

    prog_eur = r.przepis("cit.prog_wkladu")
    utworzona = _utworzona_wedlug_19_1a(r, d, prog_eur)
    # Ustalenie trafia do wyniku także wtedy, gdy wyłączenie nie działa, żeby ślad pokazywał, że przepis sprawdzono.
    wylaczenie_utworzenie = utworzona and d.numer_roku in (1, 2)
    r.ustal("wylaczenie_utworzenie", "Pierwszy albo drugi rok od utworzenia", wylaczenie_utworzenie,
            "W roku utworzenia i w roku następnym nie stosuje się stawki 9 %.", (CIT_19_1A,))
    wylaczenie_wkladu = _wylaczenie_wklad(r, d, prog_eur)

    obnizona = (
        d.status in (StatusCit.MALY, StatusCit.ROZPOCZYNAJACY)
        and w_limicie
        and not wylaczenie_utworzenie
        and not wylaczenie_wkladu
    )
    r.ustal("obnizona", "Stawka 9 % przysługuje", obnizona,
            "Mały podatnik w limicie bez wyłączeń z art. 19 ust. 1a i 1c.", (CIT_19_1_2, CIT_19_1D))

    stawka_podstawowa = r.przepis("cit.stawka_podstawowa")
    stawka_obnizona = r.przepis("cit.stawka_obnizona")
    wybrana = stawka_obnizona if obnizona else stawka_podstawowa
    stawka_innych = r.suma("stawka", "Stawka dla innych źródeł", wybrana, przepisy=(CIT_19_1_1, CIT_19_1_2))
    stawka_kapitalowa = r.suma("stawka_kapitalowe", "Stawka dla zysków kapitałowych", stawka_podstawowa,
                               przepisy=(CIT_19_1_1,))
    return r.wynik(stawka_innych, stawka_kapitalowa, limit_zl)


WYBOR_MALY_PODATNIK: Wybor[DaneMalyPodatnik] = Wybor(
    klucz="cit.maly_podatnik",
    od=OD_ROKU_PODATKOWEGO,
    wiersze=(
        Wiersz(
            gdy=Gdy(forma=(Forma.SPOLKA_ZOO,), opodatkowanie=(Opodatkowanie.CIT, Opodatkowanie.CIT_ESTONSKI)),
            regula=maly_podatnik,
            okno=Okno(OD_ROKU_PODATKOWEGO, None),
        ),
        BRAK_FORMA,
    ),
)

WYBOR_STAWKA: Wybor[DaneStawka] = Wybor(
    klucz="cit.stawka",
    od=OD_ROKU_PODATKOWEGO,
    wiersze=(
        Wiersz(
            gdy=Gdy(forma=(Forma.SPOLKA_ZOO,), opodatkowanie=(Opodatkowanie.CIT,)),
            regula=stawka,
            okno=Okno(OD_ROKU_PODATKOWEGO, None),
        ),
        BRAK_RYCZALT,
        BRAK_FORMA,
    ),
)

WYBORY: tuple[Wybor[DaneMalyPodatnik] | Wybor[DaneStawka], ...] = (WYBOR_MALY_PODATNIK, WYBOR_STAWKA)
