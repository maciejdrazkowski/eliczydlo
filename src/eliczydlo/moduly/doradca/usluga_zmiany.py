"""Usługa „Zmiany w prawie”: zmiany widoczne dla firmy na dzień, w kolejności do czytania, i liczba na Miesiąc."""

from __future__ import annotations

import calendar
from datetime import date, timedelta

from eliczydlo.moduly.cit import usluga as cit_usluga
from eliczydlo.moduly.doradca import karty, sposoby
from eliczydlo.moduly.doradca.dane_pomysly import PrzepisPomyslu
from eliczydlo.moduly.doradca.dane_zmiany import PokazZmianyPrawa, WierszZmiany, WynikZmian, ZmianaPrawa
from eliczydlo.moduly.doradca.sposoby import wypelnij
from eliczydlo.moduly.doradca.usluga_pomysly import karty_firmy
from eliczydlo.moduly.doradca.zmiany import wczytaj_zmiany
from eliczydlo.silnik.firma import Opodatkowanie
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import dzien_po, dzien_przed
from eliczydlo.silnik.zastrzezenie import tekst_zastrzezenia

_KOD_BRAK_CECH = "firma.brak_cech"
_OPODATKOWANIE_CIT = (Opodatkowanie.CIT, Opodatkowanie.CIT_ESTONSKI)
_ZDANIE_PUSTO = "Nie mamy zapisanych zmian dla Twojej firmy."
_ZDANIE_BRAK_TERMINU = "(tego terminu program jeszcze nie zna)"
# Liczba dni, w których zmiana z Miesiąca jest policzona: od 30 dni wstecz do 60 dni naprzód.
_DNI_WSTECZ = 30
_DNI_NAPRZOD = 60


def zmiany_prawa(k: Kontekst, p: PokazZmianyPrawa) -> WynikZmian:
    dzien = k.zegar.dzis() if p.dzien is None else p.dzien
    zmiany = wczytaj_zmiany()
    wiersze: list[WierszZmiany] = []
    for z in zmiany.zmiany:
        if dzien > _koniec_widocznosci(k, z):
            continue
        # Cechy firmy i karty sprawdza się na dzień zmiany, gdy ten jest późniejszy niż pytanie.
        dzien_zmiany = max(dzien, z.od)
        if not _pasuje(k, z, dzien_zmiany, dzien):
            continue
        od, od_opis = _od(k, z, dzien_zmiany)
        wiersze.append(
            WierszZmiany(
                id=int(z.kod[1:]),
                od=od,
                od_opis=od_opis,
                zdanie=_zdanie(k, z, dzien_zmiany),
                przepisy=tuple(
                    PrzepisPomyslu(nazwa=f"{podstawa.eli}, {podstawa.jednostka}", tresc=podstawa.cytat)
                    for podstawa in z.podstawy
                ),
                karty=karty_firmy(k, z.karty, dzien_zmiany),
                sposoby=_odsylacze_sposobow(z.sposoby),
                przyszla=od > dzien,
            )
        )
    # Najpierw przyszłe, od najbliższej, potem obowiązujące, od najnowszej.
    przyszle = sorted((w for w in wiersze if w.przyszla), key=lambda w: (w.od, w.id))
    obowiazujace = sorted((w for w in wiersze if not w.przyszla), key=lambda w: (w.od, w.id), reverse=True)
    zdanie = f"Zmiany w prawie sprawdzono do {_data_tekst(zmiany.sprawdzono_do)}. Późniejszych program nie zna."
    if not przyszle and not obowiazujace:
        zdanie = f"{_ZDANIE_PUSTO} {zdanie}"
    return WynikZmian(
        wiersze=(*przyszle, *obowiazujace),
        sprawdzono_do=zmiany.sprawdzono_do,
        zdanie=zdanie,
        zastrzezenie=tekst_zastrzezenia(k.przepisy.stan_prawny),
    )


def zmiany_na_miesiac(k: Kontekst) -> int:
    """Liczba zmian z listy na dziś, których dzień wypada od 30 dni wstecz do 60 dni naprzód. Tylko czyta."""
    dzis = k.zegar.dzis()
    wynik = zmiany_prawa(k, PokazZmianyPrawa(dzien=dzis))
    od_granicy = dzis - timedelta(days=_DNI_WSTECZ)
    do_granicy = dzis + timedelta(days=_DNI_NAPRZOD)
    return sum(1 for w in wynik.wiersze if od_granicy <= w.od <= do_granicy)


def _pasuje(k: Kontekst, z: ZmianaPrawa, dzien_zmiany: date, dzien: date) -> bool:
    # Bez cech firmy na dzień zmiany patrzymy na dzień pytania, a bez cech i tam pokazujemy wszystkie zmiany.
    for na_dzien in (dzien_zmiany, dzien):
        try:
            return karty.pasuje_do_firmy(z.dotyczy, k.firma, na_dzien)
        except Odmowa as odmowa:
            if odmowa.kod != _KOD_BRAK_CECH:
                raise
    return True


def _koniec_widocznosci(k: Kontekst, z: ZmianaPrawa) -> date:
    dni = _terminy(k, z)
    znane = [dzien for dzien in dni if dzien is not None]
    # Zmiana z terminem zostaje do ostatniego z tych dni. Bez terminu, albo gdy program go nie zna, rok od `od`.
    if not dni or len(znane) != len(dni):
        return _rok_po(z.od)
    return max(znane)


def _terminy(k: Kontekst, z: ZmianaPrawa) -> tuple[date | None, ...]:
    wynik: list[date | None] = []
    for t in z.terminy:
        try:
            wynik.append(k.przepisy.termin(t.klucz, t.zdarzenie).dzien)
        except Odmowa:
            wynik.append(None)
    return tuple(wynik)


def _zdanie(k: Kontekst, z: ZmianaPrawa, dzien: date) -> str:
    tekst = wypelnij(z.zdanie, z.wartosci, k.przepisy, dzien)
    for t, dzien_terminu in zip(z.terminy, _terminy(k, z), strict=True):
        zapis = _ZDANIE_BRAK_TERMINU if dzien_terminu is None else _data_tekst(dzien_terminu)
        tekst = tekst.replace("{" + t.nazwa + "}", zapis)
    return tekst


def _od(k: Kontekst, z: ZmianaPrawa, dzien: date) -> tuple[date, str]:
    if z.wedlug_roku_cit and _na_cit(k, dzien):
        try:
            okres = cit_usluga.rok_podatkowy(k, z.od)
        except Odmowa:
            # Bez roku podatkowego program nie wie, kiedy zaczyna się rok, więc zmiana zostaje przy dacie z przepisu.
            return z.od, f"Od roku podatkowego, który zaczyna się po {_data_tekst(dzien_przed(z.od))}"
        if okres.od < z.od:
            # Rok zaczął się przed zmianą, więc zmiana zaczyna się z następnym rokiem podatkowym.
            od = dzien_po(okres.do)
            return od, f"Od {_data_tekst(od)}"
    return z.od, f"Od {_data_tekst(z.od)}"


def _na_cit(k: Kontekst, dzien: date) -> bool:
    try:
        cechy = k.firma.na_dzien(dzien)
    except Odmowa as odmowa:
        if odmowa.kod == _KOD_BRAK_CECH:
            return False
        raise
    return cechy.opodatkowanie in _OPODATKOWANIE_CIT


def _odsylacze_sposobow(kody: tuple[str, ...]) -> tuple[tuple[str, str], ...]:
    # Odsyłacz tylko do sposobu, który jest w katalogu, bo inaczej strona nie miałaby dokąd prowadzić.
    znane = {s.kod for s in sposoby.katalog()}
    return tuple((kod, f"/doradca/pomysly?kod={kod}") for kod in kody if kod in znane)


def _rok_po(dzien: date) -> date:
    # W dniu 29 lutego rok później nie ma tego dnia, więc granica wypada na ostatni dzień miesiąca.
    rok = dzien.year + 1
    return date(rok, dzien.month, min(dzien.day, calendar.monthrange(rok, dzien.month)[1]))


def _data_tekst(dzien: date) -> str:
    return f"{dzien.day}.{dzien.month:02d}.{dzien.year}"
