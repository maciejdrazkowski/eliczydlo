"""Usługa „Sprawdź pomysł”: lista po frazie i formie firmy, szczegóły jednego sposobu i karty firmy."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.cit import usluga as cit_usluga
from eliczydlo.moduly.doradca import karty, sposoby, szukanie
from eliczydlo.moduly.doradca.dane_karty import Karta
from eliczydlo.moduly.doradca.dane_pomysly import (
    CzescPomyslu,
    KartaPomyslu,
    PokazPomysl,
    PokazPomysly,
    PozycjaPomyslu,
    PrzepisPomyslu,
    SzczegolyPomyslu,
    WierszPomyslu,
    WynikPomyslow,
)
from eliczydlo.moduly.doradca.dane_sposoby import KluczPrzykladu, KoniecWedlug, Pomysl, Sposob, Zakladka
from eliczydlo.moduly.doradca.sposoby import na_dzien, wartosc_klucza, wypelnij
from eliczydlo.silnik.firma import Opodatkowanie
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.zastrzezenie import tekst_zastrzezenia

KODY_ODMOW: tuple[str, ...] = ("doradca.pomysl_nieznany",)

# Liczenia, które nie dają kwoty. Karta z nimi nie odsyła do kwoty dla firmy.
BEZ_KWOTY: tuple[str, ...] = ("WZOR", "TERMIN", "LICZNIK_JPK", "DNI_ROBOCZE")

_ZDANIE_INNYCH = "Ten pomysł jest w spisie, ale nie dotyczy Twojej firmy. Wybierz „Pokaż wszystkie”."
ZDANIE_PUSTO = "Nie mamy tego pomysłu w spisie. To nie znaczy, że wolno."
_ZDANIE_FORMA = "Nie znamy formy firmy na ten dzień, więc pokazujemy wszystkie sposoby."
_ZDANIE_KWOTA_KARTA = "Kwotę dla Twojej firmy pokazuje karta."
_OPODATKOWANIE_CIT = (Opodatkowanie.CIT, Opodatkowanie.CIT_ESTONSKI)
_KOD_BRAK_CECH = "firma.brak_cech"


def pomysly(k: Kontekst, p: PokazPomysly) -> WynikPomyslow:
    dzien = _dzien(k, p.dzien)
    forma_nieznana = not _forma_znana(k, dzien)
    fraza = szukanie.uprosc(p.szukaj)

    # Trafienia w nazwie idą pierwsze, potem reszta, a w każdej grupie kolejność kodów.
    trafienia = sorted(
        (
            (fraza not in szukanie.uprosc(s.nazwa), s.kod, s)
            for s in sposoby.katalog()
            if _pasuje_do_frazy(s, fraza)
        ),
        key=lambda trafienie: (trafienie[0], trafienie[1]),
    )

    pokazane: list[tuple[Sposob, Pomysl]] = []
    ile_innych = 0
    for _, _, s in trafienia:
        stan = na_dzien(k, s, dzien, _koniec(k, s, dzien))
        if p.wszystkie or forma_nieznana or karty.pasuje_do_firmy(s.dotyczy, k.firma, dzien):
            pokazane.append((s, stan))
        else:
            ile_innych += 1

    ile_mozna = sum(1 for _, stan in pokazane if stan.zakladka is Zakladka.MOZNA)
    ile_uwazaj = sum(1 for _, stan in pokazane if stan.zakladka is Zakladka.UWAZAJ)
    wybrane = tuple((s, stan) for s, stan in pokazane if p.zakladka is None or stan.zakladka is p.zakladka)
    wiersze = tuple(_wiersz(k, s, stan, dzien) for s, stan in wybrane)
    return WynikPomyslow(
        wiersze=wiersze,
        ile_mozna=ile_mozna,
        ile_uwazaj=ile_uwazaj,
        ile_innych=ile_innych,
        zdanie=_zdanie_wyniku(p.zakladka, ile_mozna, ile_uwazaj, ile_innych, forma_nieznana),
        sprawdzono_od=min((s.sprawdzono for s, _ in wybrane), default=None),
        forma_nieznana=forma_nieznana,
        zastrzezenie=tekst_zastrzezenia(k.przepisy.stan_prawny),
    )


def pomysl(k: Kontekst, p: PokazPomysl) -> SzczegolyPomyslu:
    s = _sposob_kodu(p.kod)
    dzien = _dzien(k, p.dzien)
    wynik = na_dzien(k, s, dzien, _koniec(k, s, dzien))
    karty_dla_firmy = _karty_firmy(k, s.karty, dzien)
    return SzczegolyPomyslu(
        id=_id(s),
        kod=s.kod,
        nazwa=wypelnij(s.nazwa, s.wartosci, k.przepisy, dzien),
        etykieta=wynik.etykieta,
        zdanie=wypelnij(s.zdanie, s.wartosci, k.przepisy, dzien),
        komunikat=wypelnij(wynik.komunikat, s.wartosci, k.przepisy, dzien),
        dotyczy=s.dotyczy_opis,
        czesci=_czesci(k, wynik.sposob, karty_dla_firmy, dzien),
        przepisy=tuple(
            PrzepisPomyslu(nazwa=f"{p.podstawa.eli}, {p.podstawa.jednostka}", tresc=p.podstawa.cytat)
            for p in s.podstawy
        ),
        karty=tuple(_karta_pomyslu(karta) for karta in karty_dla_firmy),
        sprawdzono=s.sprawdzono,
        zastrzezenie=tekst_zastrzezenia(k.przepisy.stan_prawny),
    )


def karty_firmy(k: Kontekst, kody: tuple[str, ...], dzien: date) -> tuple[KartaPomyslu, ...]:
    return tuple(_karta_pomyslu(karta) for karta in _karty_firmy(k, kody, dzien))


def _dzien(k: Kontekst, dzien: date | None) -> date:
    return k.zegar.dzis() if dzien is None else dzien


def _id(s: Sposob) -> int:
    return int(s.kod[1:])


def _sposob_kodu(kod: str) -> Sposob:
    try:
        return sposoby.sposob(kod)
    except KeyError as blad:
        raise Odmowa(
            "doradca.pomysl_nieznany",
            "Nie ma pomysłu o tym kodzie.",
            "Znajdź go na liście „Sprawdź pomysł”.",
            pole="kod",
        ) from blad


def _pasuje_do_frazy(s: Sposob, fraza: str) -> bool:
    if not fraza:
        return True
    return any(fraza in szukanie.uprosc(tekst) for tekst in (s.nazwa, s.zdanie, s.co_mowia_zle))


def _forma_znana(k: Kontekst, dzien: date) -> bool:
    try:
        k.firma.na_dzien(dzien)
    except Odmowa as odmowa:
        if odmowa.kod == _KOD_BRAK_CECH:
            return False
        raise
    return True


def _koniec(k: Kontekst, s: Sposob, dzien: date) -> date | None:
    if s.koniec_wedlug is KoniecWedlug.KALENDARZ or s.obowiazuje_do is None:
        return s.obowiazuje_do
    if not _na_cit(k, dzien):
        return s.obowiazuje_do
    try:
        return cit_usluga.rok_podatkowy(k, s.obowiazuje_do).do
    except Odmowa:
        return s.obowiazuje_do


def _na_cit(k: Kontekst, dzien: date) -> bool:
    if not _forma_znana(k, dzien):
        return False
    return k.firma.na_dzien(dzien).opodatkowanie in _OPODATKOWANIE_CIT


def _zdanie_wyniku(
    zakladka: Zakladka | None, ile_mozna: int, ile_uwazaj: int, ile_innych: int, forma_nieznana: bool
) -> str:
    if zakladka is Zakladka.MOZNA and ile_mozna == 0 and ile_uwazaj > 0:
        return "Ten pomysł jest w zakładce Uważaj."
    if zakladka is Zakladka.UWAZAJ and ile_uwazaj == 0 and ile_mozna > 0:
        return "Ten pomysł jest w zakładce Można."
    if ile_mozna == 0 and ile_uwazaj == 0:
        return _ZDANIE_INNYCH if ile_innych > 0 else ZDANIE_PUSTO
    if forma_nieznana:
        return _ZDANIE_FORMA
    return ""


def _wiersz(k: Kontekst, s: Sposob, stan: Pomysl, dzien: date) -> WierszPomyslu:
    return WierszPomyslu(
        id=_id(s),
        kod=s.kod,
        nazwa=wypelnij(s.nazwa, s.wartosci, k.przepisy, dzien),
        etykieta=stan.etykieta,
        zdanie=wypelnij(s.zdanie, s.wartosci, k.przepisy, dzien),
        komunikat=wypelnij(stan.komunikat, s.wartosci, k.przepisy, dzien),
        dotyczy=s.dotyczy_opis,
        zakladka=stan.zakladka,
    )


def _karty_firmy(k: Kontekst, kody: tuple[str, ...], dzien: date) -> tuple[Karta, ...]:
    # Bez cech firmy nie wiadomo, która karta do niej pasuje, więc zostają wszystkie ważne.
    forma_znana = _forma_znana(k, dzien)
    return tuple(
        karta
        for karta in karty.katalog()
        if karta.kod in kody
        and karty.karta_wazna(karta, dzien)
        and (not forma_znana or karty.pasuje_do_firmy(karta.dotyczy, k.firma, dzien))
    )


def _karta_pomyslu(karta: Karta) -> KartaPomyslu:
    return KartaPomyslu(
        kod=karta.kod,
        nazwa=karta.skrot_listy,
        tytul_karty=karta.tytul,
        adres=f"/doradca/karta?kod={karta.kod}",
    )


def _czesci(k: Kontekst, s: Sposob, karty_dla_firmy: tuple[Karta, ...], dzien: date) -> tuple[CzescPomyslu, ...]:
    def tekst(wartosc: str) -> str:
        return wypelnij(wartosc, s.wartosci, k.przepisy, dzien)

    def jedna(wartosc: str) -> tuple[PozycjaPomyslu, ...]:
        return (PozycjaPomyslu(tekst=tekst(wartosc), zrodlo=""),) if wartosc else ()

    sekcje: tuple[tuple[str, tuple[PozycjaPomyslu, ...]], ...] = (
        ("Warunki", tuple(PozycjaPomyslu(tekst=tekst(w), zrodlo="") for w in s.warunki)),
        ("Kroki", tuple(PozycjaPomyslu(tekst=tekst(krok), zrodlo="") for krok in s.kroki)),
        ("Ile daje", _ile_daje(k, s, karty_dla_firmy, dzien)),
        ("Dlaczego", jedna(s.dlaczego)),
        ("Za", tuple(PozycjaPomyslu(tekst=tekst(a.teza), zrodlo=a.zrodlo) for a in s.za)),
        ("Przeciw", tuple(PozycjaPomyslu(tekst=tekst(a.teza), zrodlo=a.zrodlo) for a in s.przeciw)),
        ("Co może pójść źle", jedna(s.co_moze_pojsc_zle)),
        ("Co mówią źle", jedna(s.co_mowia_zle)),
        ("Co się zmienia w 2027 r.", jedna(s.na_2027)),
        ("Wyroki", tuple(PozycjaPomyslu(tekst=tekst(o.teza), zrodlo=o.sygnatura) for o in s.orzeczenia)),
    )
    return tuple(CzescPomyslu(tytul=tytul, pozycje=pozycje) for tytul, pozycje in sekcje if pozycje)


def _ile_daje(
    k: Kontekst, s: Sposob, karty_dla_firmy: tuple[Karta, ...], dzien: date
) -> tuple[PozycjaPomyslu, ...]:
    pozycje: list[PozycjaPomyslu] = []
    tekst = _tekst_ile_daje(k, s, dzien)
    if tekst:
        pozycje.append(PozycjaPomyslu(tekst=tekst, zrodlo=""))
    if any(liczenie.rodzaj.name not in BEZ_KWOTY for karta in karty_dla_firmy for liczenie in karta.liczenia):
        pozycje.append(PozycjaPomyslu(tekst=_ZDANIE_KWOTA_KARTA, zrodlo=""))
    return tuple(pozycje)


def _tekst_ile_daje(k: Kontekst, s: Sposob, dzien: date) -> str:
    if not s.ile_daje:
        return ""
    tekst = wypelnij(s.ile_daje, s.wartosci, k.przepisy, dzien)
    if s.przyklad is None:
        return tekst
    rok = s.przyklad.dzien.year
    for klucz in s.przyklad.klucze:
        if klucz.na_dzien is not None:
            # Klucz z własnym dniem ma wartość zamrożoną przez przepis przejściowy, więc się go nie porównuje.
            continue
        zmieniona = _nazwa_zmienionej(k, klucz, s.przyklad.dzien, dzien)
        if zmieniona is not None:
            return f"Przykład liczono dla {rok} r. Od tego czasu zmieniła się kwota: {zmieniona}."
    return f"Przykład na {rok} r.: {tekst}"


def _nazwa_zmienionej(k: Kontekst, klucz: KluczPrzykladu, dzien_przykladu: date, dzien: date) -> str | None:
    wartosc_przykladu = wartosc_klucza(k.przepisy, klucz.klucz, dzien_przykladu)
    try:
        wartosc_dzis = wartosc_klucza(k.przepisy, klucz.klucz, dzien)
    except Odmowa:
        return wartosc_przykladu.nazwa
    return None if wartosc_dzis.wartosc == wartosc_przykladu.wartosc else wartosc_przykladu.nazwa
