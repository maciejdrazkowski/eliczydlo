"""Reguła odliczeń od przychodu ryczałtu, w kolejności kroków z opisu N02-2-1.

Reguła nic nie zapisuje i nie czyta bazy. Dane wchodzą jako `DaneOdliczen`, a przepisy czyta przez `Rachunek`.
Klucze kwot: `uzyte.*` to odliczenia, `ogolne.<kod>` i `dzialalnosci.<kod>` to podział na części, `po_odliczeniach.<kod>` to wynik.
"""

from __future__ import annotations

from decimal import Decimal

from eliczydlo.moduly.ryczalt.dane import ZrodloPrzychodu
from eliczydlo.moduly.ryczalt.dane_odliczenia import DaneOdliczen
from eliczydlo.moduly.ryczalt.podstawy import PIT_9_3, RYCZ_11_1, RYCZ_11_1A, RYCZ_11_3, RYCZ_11_3A, RYCZ_21_3
from eliczydlo.moduly.ryczalt.reguly_wspolne import OD, PozycjaPodzialu, _podziel, formy_ryczaltu_i_najmu
from eliczydlo.silnik.kwoty import Jednostka, wartosc_tekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.rachunek import Rachunek
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Podmiot, Wybor

KODY_ODMOW: tuple[str, ...] = (
    "ryczalt.przychod_ujemny",
    "ryczalt.odliczenie_ujemne",
    "ryczalt.tylko_w_zeznaniu",
)

# Pola, których art. 21 ust. 3 pozwala nie odliczać we wpłacie, bo rozlicza je zeznanie roczne.
_ROCZNE = frozenset({"skladki_zagraniczne", "zwrot_swiadczen", "osobiste_pit", "terminal", "zabytki", "termomodernizacja"})

# Nazwy kwot wyniku, gdy nie ma części: te same kwoty `uzyte.*` są zerem, żeby wynik miał ten sam kształt.
_NAZWY_UZYTYCH: tuple[tuple[str, str], ...] = (
    ("uzyte.strata_dzialalnosci", "Odliczona strata z działalności"),
    ("uzyte.strata_najmu", "Odliczona strata z najmu"),
    ("uzyte.spoleczne", "Odliczone składki społeczne"),
    ("uzyte.skladki_zagraniczne", "Odliczone składki zagraniczne"),
    ("uzyte.zwrot_swiadczen", "Odliczony zwrot świadczeń"),
    ("uzyte.osobiste_pit", "Odliczone wydatki osobiste"),
    ("uzyte.zdrowotna", "Odliczona składka zdrowotna"),
    ("uzyte.terminal", "Odliczony terminal płatniczy"),
    ("uzyte.zabytki", "Odliczone wydatki na zabytek"),
    ("uzyte.termomodernizacja", "Odliczona termomodernizacja"),
)
_POWOD_ZERA = "Zero jako dolna granica odliczenia, żeby wynik nie był ujemny."
_POWOD_BEZ_CZESCI = "Bez części przychodu nie ma od czego odliczyć."


def odliczenia_od_przychodu(r: Rachunek, d: DaneOdliczen) -> Obliczenie:
    _sprawdz_dane(d)
    if not d.roczne:
        _sprawdz_tylko_w_zeznaniu(d)
    if not d.czesci:
        return _bez_czesci(r)
    return _policz(r, d)


def _policz(r: Rachunek, d: DaneOdliczen) -> Obliczenie:
    zero = r.zero("zero", "Zero", _POWOD_ZERA, ())
    przychody = tuple(
        r.dana(f"przychod.{czesc.kod}", f"Przychód ze stawką {wartosc_tekst(czesc.stawka, Jednostka.ULAMEK)}",
               czesc.przychod, Jednostka.ZL)
        for czesc in d.czesci
    )
    wagi = tuple(PozycjaPodzialu(czesc.kod, kwota, kwota) for czesc, kwota in zip(d.czesci, przychody, strict=True))
    przychod_d = r.suma(
        "przychod_dzialalnosci", "Przychód z działalności",
        *(kwota for czesc, kwota in zip(d.czesci, przychody, strict=True) if czesc.zrodlo is ZrodloPrzychodu.DZIALALNOSC),
    )
    przychod_n = r.suma(
        "przychod_najmu", "Przychód z najmu prywatnego",
        *(kwota for czesc, kwota in zip(d.czesci, przychody, strict=True) if czesc.zrodlo is ZrodloPrzychodu.NAJEM_PRYWATNY),
    )
    przychod_s = r.suma("przychod_razem", "Przychód razem", przychod_d, przychod_n)

    # Strata z działalności nie przekracza przychodu z działalności, a strata z najmu przychodu z najmu (art. 9 ust. 3 PIT).
    strata_d = r.dana("strata_dzialalnosci", "Wpisana strata z działalności", d.strata_dzialalnosci, Jednostka.ZL)
    strata_n = r.dana("strata_najmu", "Wpisana strata z najmu", d.strata_najmu, Jednostka.ZL)
    u_strata_d = r.mniejsza(
        "uzyte.strata_dzialalnosci", "Odliczona strata z działalności", strata_d, przychod_d, przepisy=(PIT_9_3,)
    )
    u_strata_n = r.mniejsza(
        "uzyte.strata_najmu", "Odliczona strata z najmu", strata_n, przychod_n, przepisy=(PIT_9_3,)
    )

    # Kwoty z punktu 5 biorą się po kolei z tego, co zostało z przychodu po stratach (art. 11 ust. 1 ustawy o ryczałcie).
    zostalo = r.roznica(
        "zostalo.po_stratach", "Przychód po odliczonych stratach", przychod_s, u_strata_d, u_strata_n
    )
    po_stratach = zostalo
    u_sp, zostalo = _odlicz(r, "spoleczne", "Odliczone składki społeczne", d.spoleczne, zostalo)
    u_sz, zostalo = _odlicz(r, "skladki_zagraniczne", "Odliczone składki zagraniczne", d.skladki_zagraniczne, zostalo)
    u_zw, zostalo = _odlicz(r, "zwrot_swiadczen", "Odliczony zwrot świadczeń", d.zwrot_swiadczen, zostalo)
    u_os, zostalo = _odlicz(r, "osobiste_pit", "Odliczone wydatki osobiste", d.osobiste_pit, zostalo)
    ogolne_1 = r.suma(
        "ogolne_1", "Odliczenia ogólne przed podziałem", u_strata_d, u_strata_n, u_sp, u_sz, u_zw, u_os
    )
    nie_strat = r.suma("ogolne_nie_strat", "Odliczenia ogólne bez strat", u_sp, u_sz, u_zw, u_os)

    # Udział części działalności w odliczeniach ogólnych zmniejsza przychód z działalności przed odliczeniami zdrowotnej.
    udzialy_1 = _podziel(r, "udzial_ogolne", "Udział w odliczeniach ogólnych", ogolne_1, wagi)
    udzial_d = r.suma(
        "udzial_ogolne_dzialalnosc", "Udział części działalności w odliczeniach ogólnych",
        *(udzial for czesc, udzial in zip(d.czesci, udzialy_1, strict=True) if czesc.zrodlo is ZrodloPrzychodu.DZIALALNOSC),
    )
    dostepne_d_1 = r.roznica("dostepne_dzialalnosci_1", "Pozostało do odliczeń z działalności", przychod_d, udzial_d)

    # Połowa zapłaconej składki zdrowotnej, bez tego, co już odliczono w poprzednich okresach roku (art. 11 ust. 1a).
    udzial_zdr = r.przepis("ryczalt.skladka_zdrowotna_udzial")
    zdrowotna_zaplacona = r.dana(
        "zdrowotna_zaplacona", "Wpisana składka zdrowotna zapłacona", d.zdrowotna_zaplacona, Jednostka.ZL
    )
    zdrowotna_odliczona = r.dana(
        "zdrowotna_odliczona", "Wpisana składka zdrowotna odliczona wcześniej", d.zdrowotna_odliczona, Jednostka.ZL
    )
    polowa = r.iloczyn(
        "zdrowotna_polowa", "Połowa zapłaconej składki zdrowotnej", zdrowotna_zaplacona, udzial_zdr,
        przepisy=(RYCZ_11_1A,),
    )
    roznica_zdr = r.roznica(
        "zdrowotna_roznica", "Połowa pomniejszona o odliczoną składkę", polowa, zdrowotna_odliczona
    )
    prawo_zdr = r.wieksza("zdrowotna_prawo", "Składka zdrowotna do odliczenia", roznica_zdr, zero)
    u_zdr = r.mniejsza(
        "uzyte.zdrowotna", "Odliczona składka zdrowotna", prawo_zdr, dostepne_d_1, przepisy=(RYCZ_11_1A,)
    )

    # Terminal płatniczy to wydatek na działalność, więc odlicza się tylko od części działalności (art. 11 ust. 3a).
    dostepne_d = r.roznica(
        "dostepne_dzialalnosci", "Pozostało do odliczeń z działalności", dostepne_d_1, u_zdr
    )
    terminal = r.dana("terminal", "Wpisany terminal płatniczy", d.terminal, Jednostka.ZL)
    u_term = r.mniejsza(
        "uzyte.terminal", "Odliczony terminal płatniczy", terminal, dostepne_d, przepisy=(RYCZ_11_3A,)
    )
    tylko_d = r.suma("tylko_dzialalnosc", "Odliczenia tylko z działalności", u_zdr, u_term)

    # Pozostało do odliczeń ogólnych. Gdy jest najem i odliczenia tylko z działalności, przychód rozkłada się proporcjonalnie
    # także na działalność, z której już odjęto odliczenia tylko z działalności (art. 11 ust. 3).
    if przychod_n.wartosc == 0 or tylko_d.wartosc == 0:
        dostepne_ogolne = r.roznica("dostepne_ogolne", "Pozostało do odliczeń", przychod_s, ogolne_1, tylko_d)
    else:
        przychod_d_po_stracie = r.roznica(
            "przychod_dzialalnosci_po_stracie", "Przychód z działalności po stracie", przychod_d, u_strata_d
        )
        przychod_d_bez_tylko = r.roznica(
            "przychod_dzialalnosci_bez_tylko", "Przychód z działalności bez odliczeń tylko z działalności",
            przychod_d_po_stracie, tylko_d,
        )
        proporcja = r.proporcja(
            "dostepne_ogolne_proporcja", "Przychód razem w części działalności",
            po_stratach, przychod_d_bez_tylko, przychod_d_po_stracie, przepisy=(RYCZ_11_3,),
        )
        surowe = r.roznica("dostepne_ogolne_surowe", "Pozostało do odliczeń przed zerem", proporcja, nie_strat)
        dostepne_ogolne = r.wieksza("dostepne_ogolne", "Pozostało do odliczeń", surowe, zero)

    zabytki = r.dana("zabytki", "Wpisane wydatki na zabytek", d.zabytki, Jednostka.ZL)
    u_zab = r.mniejsza("uzyte.zabytki", "Odliczone wydatki na zabytek", zabytki, dostepne_ogolne, przepisy=(RYCZ_11_1,))
    po_zabytkach = r.roznica(
        "dostepne_ogolne_po_zabytkach", "Pozostało do odliczeń po zabytkach", dostepne_ogolne, u_zab
    )
    termomodernizacja = r.dana(
        "termomodernizacja", "Wpisana termomodernizacja", d.termomodernizacja, Jednostka.ZL
    )
    u_termo = r.mniejsza(
        "uzyte.termomodernizacja", "Odliczona termomodernizacja", termomodernizacja, po_zabytkach, przepisy=(RYCZ_11_1,)
    )

    # Odliczenia ogólne dzielą się na wszystkie części, z granicą równą przychodowi części (F.1 wzoru).
    ogolne_razem = r.suma("odliczenia_ogolne", "Odliczenia ogólne", ogolne_1, u_zab, u_termo)
    ogolne = _podziel(r, "ogolne", "Odliczenia ogólne", ogolne_razem, wagi)
    ogolne_po_kodzie = {czesc.kod: kwota for czesc, kwota in zip(d.czesci, ogolne, strict=True)}

    # Odliczenia tylko z działalności dzielą się na części działalności, z granicą pomniejszoną o odliczenia ogólne (F.2).
    pozycje_d: list[PozycjaPodzialu] = []
    for czesc, przychod in zip(d.czesci, przychody, strict=True):
        if czesc.zrodlo is ZrodloPrzychodu.DZIALALNOSC:
            granica = r.roznica(
                f"granica_dzialalnosci.{czesc.kod}",
                f"Przychód pomniejszony o odliczenia ogólne: {czesc.kod}",
                przychod,
                ogolne_po_kodzie[czesc.kod],
            )
            pozycje_d.append(PozycjaPodzialu(czesc.kod, przychod, granica))
    dzialalnosci = _podziel(r, "dzialalnosci", "Odliczenia z działalności", tylko_d, tuple(pozycje_d))
    dzialalnosci_po_kodzie = {pozycja.kod: kwota for pozycja, kwota in zip(pozycje_d, dzialalnosci, strict=True)}

    po_odliczeniach: list[Kwota] = []
    for czesc, przychod in zip(d.czesci, przychody, strict=True):
        przed_zerem = r.roznica(
            f"po_odliczeniach_przed_zerem.{czesc.kod}",
            "Przychód po odliczeniach przed zerem",
            przychod,
            ogolne_po_kodzie[czesc.kod],
            dzialalnosci_po_kodzie.get(czesc.kod, zero),
        )
        stawka = wartosc_tekst(czesc.stawka, Jednostka.ULAMEK)
        po_odliczeniach.append(
            r.wieksza(f"po_odliczeniach.{czesc.kod}", f"Przychód po odliczeniach, stawka {stawka}", przed_zerem, zero)
        )

    return r.wynik(
        *po_odliczeniach,
        u_strata_d,
        u_strata_n,
        u_sp,
        u_sz,
        u_zw,
        u_os,
        u_zdr,
        u_term,
        u_zab,
        u_termo,
        dostepne_d,
        dostepne_ogolne,
    )


def _odlicz(r: Rachunek, pole: str, nazwa: str, wpisana: Decimal, zostalo: Kwota) -> tuple[Kwota, Kwota]:
    # Wpisana kwota idzie najwyżej do tego, co zostało z przychodu. Reszta zostaje na następne pozycje.
    kwota = r.dana(pole, f"Wpisana kwota: {nazwa}", wpisana, Jednostka.ZL)
    uzyte = r.mniejsza(f"uzyte.{pole}", nazwa, kwota, zostalo, przepisy=(RYCZ_11_1,))
    r.roznica(f"zostaje.{pole}", f"Niewykorzystana kwota: {nazwa}", kwota, uzyte)
    nowe_zostalo = r.roznica(f"zostalo.po_{pole}", "Przychód po odliczeniu", zostalo, uzyte)
    return uzyte, nowe_zostalo


def _bez_czesci(r: Rachunek) -> Obliczenie:
    uzyte = tuple(r.zero(klucz, nazwa, _POWOD_BEZ_CZESCI, ()) for klucz, nazwa in _NAZWY_UZYTYCH)
    dostepne_d = r.zero("dostepne_dzialalnosci", "Pozostało do odliczeń z działalności", _POWOD_BEZ_CZESCI, ())
    dostepne_ogolne = r.zero("dostepne_ogolne", "Pozostało do odliczeń", _POWOD_BEZ_CZESCI, ())
    return r.wynik(*uzyte, dostepne_d, dostepne_ogolne)


def _sprawdz_dane(d: DaneOdliczen) -> None:
    for indeks, czesc in enumerate(d.czesci):
        if czesc.przychod < 0:
            raise Odmowa(
                "ryczalt.przychod_ujemny",
                "Przychód ze stawką jest ujemny.",
                "Sprawdź korekty w ewidencji przychodów.",
                pole=f"czesci.{indeks}.przychod",
            )
    for pole, wartosc in _kwoty_odliczen(d):
        if wartosc < 0:
            raise Odmowa(
                "ryczalt.odliczenie_ujemne",
                "Kwota odliczenia nie może być ujemna.",
                "Popraw kwotę.",
                pole=pole,
            )


def _sprawdz_tylko_w_zeznaniu(d: DaneOdliczen) -> None:
    for pole, wartosc in _kwoty_odliczen(d):
        if pole in _ROCZNE and wartosc > 0:
            raise Odmowa(
                "ryczalt.tylko_w_zeznaniu",
                "To odliczenie rozlicza dopiero zeznanie roczne.",
                "Policz zeznanie za rok.",
                pole=pole,
                przepisy=(RYCZ_21_3,),
            )


def _kwoty_odliczen(d: DaneOdliczen) -> tuple[tuple[str, Decimal], ...]:
    # Kolejność jest kolejnością pól formularza, więc odmowa wskazuje pierwsze pole do poprawy.
    return (
        ("strata_dzialalnosci", d.strata_dzialalnosci),
        ("strata_najmu", d.strata_najmu),
        ("spoleczne", d.spoleczne),
        ("skladki_zagraniczne", d.skladki_zagraniczne),
        ("zwrot_swiadczen", d.zwrot_swiadczen),
        ("osobiste_pit", d.osobiste_pit),
        ("zdrowotna_zaplacona", d.zdrowotna_zaplacona),
        ("zdrowotna_odliczona", d.zdrowotna_odliczona),
        ("terminal", d.terminal),
        ("zabytki", d.zabytki),
        ("termomodernizacja", d.termomodernizacja),
    )


ODLICZENIA = Wybor(
    klucz="ryczalt.odliczenia",
    od=OD,
    wiersze=formy_ryczaltu_i_najmu(odliczenia_od_przychodu),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)
