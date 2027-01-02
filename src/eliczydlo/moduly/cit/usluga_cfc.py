"""Usługa zagranicznych jednostek kontrolowanych CIT: zapis i cofnięcie jednostki, lista roku i termin rejestru.

Każdy zapis idzie w transakcji i zostaje w dzienniku. Status liczy `reguly_cfc`, a SQL jest w `baza_cfc`.
"""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.cit import baza_cfc
from eliczydlo.moduly.cit.dane_cfc import (
    CofnietyCfc,
    CofnijCfc,
    DaneStatusuCfc,
    DaneTerminuRejestrowCfc,
    JednostkaCfc,
    KwotyPodatkuCfc,
    ListaCfc,
    PokazCfc,
    StatusCfc,
    WierszCfc,
    ZapiszCfc,
    ZapisanyCfc,
)
from eliczydlo.moduly.cit.reguly_cfc import KLUCZ_USTALENIA_TERMINU, WYBOR_CFC, WYBOR_TERMIN_REJESTROW
from eliczydlo.moduly.cit.usluga_rok import rok_podatkowy
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import na_grosze
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.podstawa import Termin
from eliczydlo.silnik.transakcja import transakcja

_TABELA = "cit_cfc_rok"
_OP_ZAPISZ = "cit.cfc_zapisz"
_OP_COFNIJ = "cit.cfc_cofnij"

KOD_DNI = "cit.cfc_dni"
KOD_PODATNICY = "cit.cfc_podatnicy"
KOD_ROK = "cit.cfc_rok"
KOD_NIEZNANA = "cit.cfc_nieznana"
KOD_BEZ_POWODU = "cit.cfc_bez_powodu"
# Kody z usługi. Odmowy reguł są w `reguly_cfc.KODY_ODMOW`.
KODY_ODMOW: tuple[str, ...] = (KOD_DNI, KOD_PODATNICY, KOD_ROK, KOD_NIEZNANA, KOD_BEZ_POWODU)


def zapisz_cfc(k: Kontekst, p: ZapiszCfc) -> ZapisanyCfc:
    _sprawdz_zapisu(p)
    status = _status(k, p.rok, p.status)
    naglowek = _naglowek(p)
    with transakcja(k.conn):
        zapis_id = baza_cfc.dodaj(k.conn, naglowek, k.zegar.teraz())
        dziennik.zapisz(k, _OP_ZAPISZ, _TABELA, zapis_id, None, p)
    return ZapisanyCfc(zapis_id, p.nazwa.strip(), status)


def cofnij_cfc(k: Kontekst, p: CofnijCfc) -> CofnietyCfc:
    wiersz = baza_cfc.wczytaj(k.conn, p.cfc_id)
    if wiersz is None or wiersz.cofnieta or wiersz.cofa_id is not None:
        raise Odmowa(
            kod=KOD_NIEZNANA,
            komunikat="Nie ma czynnej jednostki o tym numerze.",
            co_dalej="Wybierz jednostkę z listy.",
            pole="cfc_id",
        )
    powod = p.powod.strip()
    if not powod:
        raise Odmowa(
            kod=KOD_BEZ_POWODU,
            komunikat="Cofnięcie musi mieć powód.",
            co_dalej="Napisz, dlaczego cofasz jednostkę.",
            pole="powod",
        )
    with transakcja(k.conn):
        cofniecie_id = baza_cfc.cofnij(k.conn, p.cfc_id, powod, k.zegar.teraz())
        dziennik.zapisz(k, _OP_COFNIJ, _TABELA, cofniecie_id, None, p)
    return CofnietyCfc(cofniecie_id, wiersz.nazwa)


def jednostki_cfc(k: Kontekst, rok_spolki: Okres) -> tuple[JednostkaCfc, ...]:
    """Czynne jednostki, których rok kończy się w roku podatkowym spółki."""
    return baza_cfc.czynne_w_okresie(k.conn, rok_spolki)


def pokaz_cfc(k: Kontekst, p: PokazCfc) -> ListaCfc:
    rok = rok_podatkowy(k, p.dzien)
    wiersze = tuple(
        WierszCfc(j.id, j.nazwa, j.kraj, _zakres(j.rok), opis_statusu(_status(k, j.rok, j.status)))
        for j in jednostki_cfc(k, rok)
    )
    return ListaCfc(wiersze)


def termin_rejestrow(k: Kontekst, otrzymano: date) -> Termin:
    """Dzień, do którego trzeba udostępnić rejestr po żądaniu urzędu, art. 24a ust. 14."""
    dane = DaneTerminuRejestrowCfc(otrzymano)
    obliczenie = policz(
        WYBOR_TERMIN_REJESTROW,
        dane,
        cechy=k.firma.na_dzien(otrzymano),
        na_dzien=otrzymano,
        przepisy=k.przepisy,
    )
    termin = obliczenie.termin(KLUCZ_USTALENIA_TERMINU)
    if termin is None:
        raise ValueError("Termin rejestru bez terminu to błąd programu.")
    return termin


def opis_statusu(status: StatusCfc) -> str:
    if status.jest_cfc:
        opis = f"Kontrolowana, {status.punkt}"
    elif status.punkt == "ust. 16":
        opis = "Nie, działalność w UE, ust. 16"
    else:
        opis = "Nie"
    if status.rejestr_wymagany:
        opis += ", rejestr wymagany"
    return opis


def _sprawdz_zapisu(p: ZapiszCfc) -> None:
    if p.podatek.dni_kontroli > p.podatek.dni_roku:
        raise Odmowa(
            kod=KOD_DNI,
            komunikat="Dni kontroli przekraczają dni roku jednostki.",
            co_dalej="Popraw liczbę dni.",
            pole="dni_kontroli",
        )
    if p.podatek.liczba_podatnikow < 1:
        raise Odmowa(
            kod=KOD_PODATNICY,
            komunikat="Liczba podatników musi wynosić co najmniej 1.",
            co_dalej="Wpisz liczbę polskich podatników razem ze spółką.",
            pole="liczba_podatnikow",
        )


def _status(k: Kontekst, rok: Okres, dane: DaneStatusuCfc) -> StatusCfc:
    # Status liczy się na koniec roku jednostki, bo od tego dnia zależą progi.
    obliczenie = policz(WYBOR_CFC, dane, cechy=k.firma.na_dzien(rok.do), na_dzien=rok.do, przepisy=k.przepisy)
    punkt = obliczenie.ustalenie("punkt").wartosc
    if not isinstance(punkt, str):
        raise ValueError("Ustalenie punktu CFC nie jest tekstem. To błąd programu.")
    return StatusCfc(
        jest_cfc=_logiczna(obliczenie.ustalenie("jest_cfc").wartosc),
        punkt=punkt or None,
        rejestr_wymagany=_logiczna(obliczenie.ustalenie("rejestr_wymagany").wartosc),
    )


def _logiczna(wartosc: date | bool | str) -> bool:
    if not isinstance(wartosc, bool):
        raise ValueError("Ustalenie CFC nie jest wartością logiczną. To błąd programu.")
    return wartosc


def _zakres(okres: Okres) -> str:
    return f"{okres.od:%d.%m.%Y} do {okres.do:%d.%m.%Y}"


def _naglowek(p: ZapiszCfc) -> dict[str, int | str | None]:
    s = p.status
    t: KwotyPodatkuCfc = p.podatek
    return {
        "nazwa": p.nazwa.strip(),
        "kraj": p.kraj.strip(),
        "od": p.rok.od.isoformat(),
        "do": p.rok.do.isoformat(),
        "panstwo": s.panstwo.value,
        "udzial": str(s.udzial),
        "kontrola_faktyczna": int(s.kontrola_faktyczna),
        "przychody_gr": na_grosze(s.przychody),
        "przychody_pasywne_gr": na_grosze(s.przychody_pasywne),
        "podatek_zaplacony_gr": na_grosze(s.podatek_zaplacony),
        "podatek_polski_hipotetyczny_gr": na_grosze(s.podatek_polski_hipotetyczny),
        "aktywa_gr": na_grosze(s.aktywa),
        "aktywa_pasywne_gr": na_grosze(s.aktywa_pasywne),
        "aktywa_do_proporcji_gr": na_grosze(s.aktywa_do_proporcji),
        "dochod_gr": na_grosze(s.dochod),
        "koszty_zatrudnienia_gr": na_grosze(s.koszty_zatrudnienia),
        "umorzenie_gr": na_grosze(s.umorzenie),
        "przychody_od_niepowiazanych_gr": na_grosze(s.przychody_od_niepowiazanych_w_panstwie),
        "istotna_dzialalnosc_ue": int(s.istotna_dzialalnosc_ue),
        "udzial_w_zysku": str(t.udzial_w_zysku),
        "dni_kontroli": t.dni_kontroli,
        "dni_roku": t.dni_roku,
        "liczba_podatnikow": t.liczba_podatnikow,
        "udzial_wykazany": int(t.udzial_wykazany),
        "udzial_dowiedziony": None if t.udzial_dowiedziony is None else str(t.udzial_dowiedziony),
        "dywidenda_gr": na_grosze(t.dywidenda),
        "dochod_ze_zbycia_gr": na_grosze(t.dochod_ze_zbycia),
        "podatek_zagraniczny_gr": na_grosze(t.podatek_zagraniczny),
        "podatek_jednostki_zaleznej_gr": na_grosze(t.podatek_jednostki_zaleznej),
    }
