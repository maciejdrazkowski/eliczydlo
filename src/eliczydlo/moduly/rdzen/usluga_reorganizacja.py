"""Usługa reorganizacji spółki: odczyt planu przekształcenia, połączenia, podziału i odpowiedzialności wspólników. Bez zapisu."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.rdzen.dane_reorganizacja import (
    DaneOdpowiedzialnosci,
    DanePodzialuSpolki,
    DanePolaczenia,
    DanePrzeksztalceniaSpolki,
    DaneWarunkowJdg,
    SprawdzWarunkiJdg,
    WynikPlanu,
)
from eliczydlo.moduly.rdzen.reguly_reorganizacja import (
    ODPOWIEDZIALNOSC_PRZEKSZTALCENIA,
    PODZIAL_SPOLKI,
    POLACZENIE_SPOLEK,
    PRZEKSZTALCENIE_SPOLKI,
    WARUNKI_PRZEKSZTALCENIA_JDG,
)
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.okres import dzien_przed
from eliczydlo.silnik.slad import Obliczenie


def przeksztalcenie_plan(k: Kontekst, p: DanePrzeksztalceniaSpolki) -> WynikPlanu:
    o = policz(
        PRZEKSZTALCENIE_SPOLKI,
        p,
        cechy=k.firma.na_dzien(p.uchwala),
        na_dzien=p.uchwala,
        przepisy=k.przepisy,
    )
    if not _bool(o, "przeksztalcenie_dozwolone"):
        zdanie = "Tej spółki nie można przekształcić."
    elif _bool(o, "zawiadomienia_wymagane"):
        zdanie = f"Pierwsze zawiadomienie wysłać najpóźniej {_dzien(_termin(o, 'rdzen.zawiadomienie_miesiac_przed'))}."
    else:
        zdanie = "Zawiadomienia wspólników nie są wymagane."
    return WynikPlanu(zdanie=_z_brakami(zdanie, o), ustalenia=o.ustalenia)


def warunki_przeksztalcenia_jdg(k: Kontekst, p: SprawdzWarunkiJdg) -> WynikPlanu:
    dane = DaneWarunkowJdg(
        plan=p.plan,
        opinia_bieglego=p.opinia_bieglego,
        oswiadczenie=p.oswiadczenie,
        organy=p.organy,
        akt_zalozycielski=p.akt_zalozycielski,
    )
    o = policz(
        WARUNKI_PRZEKSZTALCENIA_JDG,
        dane,
        cechy=k.firma.na_dzien(p.planowany_wpis),
        na_dzien=p.planowany_wpis,
        przepisy=k.przepisy,
    )
    if _bool(o, "komplet"):
        zdanie = "Warunki przekształcenia są spełnione."
    else:
        zdanie = f"Brakuje: {_tekst(o, 'brakuje')}."
    return WynikPlanu(zdanie=zdanie, ustalenia=o.ustalenia)


def odpowiedzialnosc_po_przeksztalceniu(k: Kontekst, p: DaneOdpowiedzialnosci) -> WynikPlanu:
    # Cechy firmy bierze się z dnia przed przekształceniem, bo to one obowiązywały przy przekształcaniu.
    o = policz(
        ODPOWIEDZIALNOSC_PRZEKSZTALCENIA,
        p,
        cechy=k.firma.na_dzien(dzien_przed(p.dzien_przeksztalcenia)),
        na_dzien=p.dzien_przeksztalcenia,
        przepisy=k.przepisy,
    )
    zdanie = f"Odpowiedzialność wspólnika trwa do {_dzien(_data(o, 'odpowiada_do'))}."
    return WynikPlanu(zdanie=zdanie, ustalenia=o.ustalenia)


def polaczenie_plan(k: Kontekst, p: DanePolaczenia) -> WynikPlanu:
    o = policz(
        POLACZENIE_SPOLEK,
        p,
        cechy=k.firma.na_dzien(p.zgromadzenie),
        na_dzien=p.zgromadzenie,
        przepisy=k.przepisy,
    )
    if _bool(o, "ogloszenie_wymagane"):
        zdanie = f"Plan połączenia ujawnić najpóźniej {_dzien(_termin(o, 'rdzen.plan_polaczenia_jawny'))}."
    else:
        zdanie = "Plan połączenia nie jest ogłaszany."
    return WynikPlanu(zdanie=_z_brakami(zdanie, o), ustalenia=o.ustalenia)


def podzial_spolki_plan(k: Kontekst, p: DanePodzialuSpolki) -> WynikPlanu:
    o = policz(
        PODZIAL_SPOLKI,
        p,
        cechy=k.firma.na_dzien(p.uchwala),
        na_dzien=p.uchwala,
        przepisy=k.przepisy,
    )
    zdanie = f"Plan podziału ujawnić najpóźniej {_dzien(_termin(o, 'rdzen.podzial_szesc_tygodni'))}."
    return WynikPlanu(zdanie=_z_brakami(zdanie, o), ustalenia=o.ustalenia)


# Karta pokazuje tylko zdanie, więc każdy niespełniony warunek z reguły dopisuje się do niego.
_NIESPELNIONE_WARUNKI: tuple[tuple[str, str], ...] = (
    ("pierwsze_w_terminie", "Pierwsze zawiadomienie przyszło po terminie."),
    ("odstep_zachowany", "Drugie zawiadomienie przyszło przed upływem odstępu."),
    ("drugie_przed_uchwala", "Drugie zawiadomienie nie jest wysłane przed dniem uchwały."),
    ("plan_w_terminie", "Plan ujawniono po terminie."),
)


def _z_brakami(zdanie: str, o: Obliczenie) -> str:
    stan = {ustalenie.klucz: ustalenie.wartosc for ustalenie in o.ustalenia}
    return " ".join([zdanie, *(tekst for klucz, tekst in _NIESPELNIONE_WARUNKI if stan.get(klucz) is False)])


def _bool(o: Obliczenie, klucz: str) -> bool:
    wartosc = o.ustalenie(klucz).wartosc
    if not isinstance(wartosc, bool):
        raise ValueError(f"Ustalenie {klucz} nie jest wartością prawda albo fałsz, to błąd programu.")
    return wartosc


def _tekst(o: Obliczenie, klucz: str) -> str:
    wartosc = o.ustalenie(klucz).wartosc
    if not isinstance(wartosc, str):
        raise ValueError(f"Ustalenie {klucz} nie jest tekstem, to błąd programu.")
    return wartosc


def _data(o: Obliczenie, klucz: str) -> date:
    wartosc = o.ustalenie(klucz).wartosc
    if not isinstance(wartosc, date):
        raise ValueError(f"Ustalenie {klucz} nie jest datą, to błąd programu.")
    return wartosc


def _termin(o: Obliczenie, klucz: str) -> date:
    termin = o.termin(klucz)
    if termin is None:
        raise ValueError(f"Reguła nie zapisała terminu {klucz}, to błąd programu.")
    return termin.dzien


def _dzien(dzien: date) -> str:
    return f"{dzien.day}.{dzien.month:02d}.{dzien.year}"
