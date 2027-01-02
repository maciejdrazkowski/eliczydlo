"""Operacje przeniesienia ksiąg: sprawdzenie, zgoda, przełączenie, cofnięcie i odtworzenie kopii.

Wszystkie działają bez otwartej firmy, bo przełączenie zmienia pliki firmy, zanim firma ma bazę
w nowym programie. Przełączenie, cofnięcie i odtworzenie wykonują się tylko w osobnym procesie wiersza poleceń,
więc strona daje dla nich sam podgląd.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import BinaryIO, Never

from eliczydlo.operacje.blokada import zajmij, zwolnij
from eliczydlo.operacje.deklaracja import (
    KolumnaWyniku,
    KrokPotwierdzenia,
    Operacja,
    PoleWejscia,
    Skutek,
    WynikKarta,
    Zakres,
)
from eliczydlo.przeniesienie import cofniecie, przelaczenie
from eliczydlo.przeniesienie.cel import WyborSprawy
from eliczydlo.przeniesienie.cofniecie import PodgladCofniecia, PolecenieCofnij, WynikCofniecia
from eliczydlo.przeniesienie.liczenie import ZmianaLiczenia
from eliczydlo.przeniesienie.przelaczenie import (
    PodgladWykonania,
    PolecenieWykonaj,
    WynikPrzelaczenia,
    config_firmy,
    pary_wyborow,
)
from eliczydlo.przeniesienie.raport import Raport
from eliczydlo.silnik import potwierdzenie
from eliczydlo.silnik.baza import otworz
from eliczydlo.silnik.baza import wykonanie as wykonania
from eliczydlo.silnik.baza.kopia import (
    Kopia,
    blad_pliku,
    katalog_kopii_firmy,
    kopie,
    odtworz_kopie,
    ostatni_wpis,
    sprawdz_odtworzenie,
    zajeta,
)
from eliczydlo.silnik.kodek import do_json, z_json
from eliczydlo.silnik.kontekst import KontekstProgramu
from eliczydlo.silnik.odmowa import INNE_DANE, Odmowa, OpisOdmowy
from eliczydlo.stan_firmy import sciezka_nowej, sciezka_starej


@dataclass(frozen=True, slots=True)
class Sprawdz:
    # Bez odpowiedzi sprawdzenie daje listę spraw, a nie zgodność, więc wybory mogą być puste
    wybory: tuple[WyborSprawy, ...] | None
    # Brak pola znaczy: podgląd nie zostaje
    podglad: bool | None


@dataclass(frozen=True, slots=True)
class Zatwierdz:
    skrot: str
    wybory: tuple[WyborSprawy, ...] | None


@dataclass(frozen=True, slots=True)
class OdtworzKopie:
    # Nazwa z listy kopii, a nie ścieżka, żeby wiersz poleceń nie wskazał pliku spoza katalogu kopii
    kopia: str


@dataclass(frozen=True, slots=True)
class ZatwierdzonyRaport:
    skrot: str


@dataclass(frozen=True, slots=True)
class OdtworzonaKopia:
    kopia: str


@dataclass(frozen=True, slots=True)
class PodgladOdtworzenia:
    skutki: tuple[str, ...]
    kopia: str
    utworzono: str
    ostatni_wpis: str


_POLA_WYBORU = (
    PoleWejscia("sprawa", "Sprawa"),
    PoleWejscia("wybor", "Wybór"),
    PoleWejscia("powod", "Powód"),
)


def _wybrana_kopia(config: Path, nazwa: str) -> Kopia:
    katalog = katalog_kopii_firmy(config)
    for kopia in kopie(katalog):
        if kopia.nazwa == nazwa:
            return kopia
    raise Odmowa(
        kod="przeniesienie.kopia_nieznana",
        komunikat=f"W katalogu {katalog} nie ma kopii {nazwa}.",
        co_dalej="Podaj nazwę pliku kopii z listy kopii tej firmy.",
    )


def _sprawdz(k: KontekstProgramu, d: Sprawdz) -> Raport:
    config_firmy(k)
    return przelaczenie.sprawdz(k, d.wybory or (), podglad=d.podglad is True)


def _zatwierdz(k: KontekstProgramu, d: Zatwierdz) -> ZatwierdzonyRaport:
    config_firmy(k)
    przelaczenie.zatwierdz(k, d.skrot, d.wybory or ())
    return ZatwierdzonyRaport(skrot=d.skrot)


def _odmow_po_cofnieciu(k: KontekstProgramu) -> None:
    # Po cofnięciu firma jest w starym programie, więc powtórka tego samego przełączenia nie może go odtworzyć.
    if cofniecie.przelaczenie_cofniete_tym_id(k):
        raise Odmowa(
            kod="przeniesienie.juz_cofniete",
            komunikat="Ten identyfikator już cofnął przełączenie, a firma jest w starym programie.",
            co_dalej="Nie wykonuj go ponownie. Nowe przełączenie zacznij od sprawdzenia i zgody na raport z nowym identyfikatorem polecenia.",
        )


def _podglad_wykonaj(k: KontekstProgramu, p: PolecenieWykonaj) -> PodgladWykonania:
    config_firmy(k)
    return przelaczenie.podglad_wykonaj(k, p)


def _wykonaj(k: KontekstProgramu, p: PolecenieWykonaj) -> WynikPrzelaczenia:
    config_firmy(k)
    _odmow_po_cofnieciu(k)
    return przelaczenie.wykonaj(k, p)


def _zapisany_przelaczenia(k: KontekstProgramu, p: PolecenieWykonaj) -> WynikPrzelaczenia | OpisOdmowy | None:
    # Po przełączeniu podgląd odmawia, więc powtórka z tym samym id oddaje zapisany wynik przed podglądem
    zapisany = przelaczenie.zapisany_przelaczenie(k)
    if zapisany is None or zapisany[0] != k.id_polecenia:
        return None
    if zapisany[1] != p.skrot_raportu:
        return INNE_DANE
    return przelaczenie.powtorka(k)


def _podglad_cofnij(k: KontekstProgramu, p: PolecenieCofnij) -> PodgladCofniecia:
    config_firmy(k)
    return cofniecie.podglad_cofnij(k, p)


def _cofnij(k: KontekstProgramu, p: PolecenieCofnij) -> WynikCofniecia:
    config_firmy(k)
    return cofniecie.cofnij(k, p)


def _odtworz_podglad(k: KontekstProgramu, d: OdtworzKopie) -> PodgladOdtworzenia:
    stara = sciezka_starej(config_firmy(k))
    kopia = _wybrana_kopia(config_firmy(k), d.kopia)
    # Odmowy wychodzą już w podglądzie, zanim użytkownik potwierdzi. Warunki są te same co w `odtworz_kopie`.
    # Podgląd nie zmienia plików. Bieżącą bazę sprawdza się na kopii w katalogu tymczasowym, więc gorący dziennik zostaje na miejscu.
    sprawdz_odtworzenie(stara, kopia.plik)
    nowa = sciezka_nowej(stara)
    wpis = ostatni_wpis(kopia.plik)
    # Odsunięcie dotyczy tylko uszkodzonej nowej bazy, a tej może nie być, bo odtworzenie może założyć ją od zera.
    skutki = [f"Nowa baza {nowa.name} powstanie z kopii {kopia.nazwa}."]
    if nowa.exists():
        skutki.append("Uszkodzona nowa baza razem z dziennikiem zostanie odsunięta pod nową nazwę, nie skasowana.")
    # Odtworzenie cofa dane do chwili kopii, więc ostatni wpis trzeba pokazać przed potwierdzeniem.
    return PodgladOdtworzenia(
        skutki=tuple(skutki),
        kopia=kopia.nazwa,
        utworzono=kopia.utworzono.isoformat(),
        ostatni_wpis="brak wpisów" if wpis is None else wpis.isoformat(),
    )


def _zapisany_zatwierdzenia(k: KontekstProgramu, d: Zatwierdz) -> ZatwierdzonyRaport | OpisOdmowy | None:
    # Zgoda z tym samym id wraca bez przepisywania pliku, bo powtórka nie zmienia jej czasu ani osoby
    config_firmy(k)
    zgoda = przelaczenie.zapisane_zatwierdzenie(k)
    if zgoda is None:
        return None
    # Zgoda z przycisku nie niesie odpowiedzi, więc porównuje się tylko podane; te same co w zgodzie to powtórka
    podane = d.wybory or ()
    if zgoda.skrot != d.skrot or (podane and pary_wyborow(podane) != pary_wyborow(zgoda.wybory)):
        return INNE_DANE
    return ZatwierdzonyRaport(skrot=zgoda.skrot)


def _zapisany_cofnij(k: KontekstProgramu, _p: PolecenieCofnij) -> WynikCofniecia | None:
    config_firmy(k)
    return cofniecie.zapisany_cofniecie(k)


def _zapisany_odtworzenia(k: KontekstProgramu, d: OdtworzKopie) -> OdtworzonaKopia | OpisOdmowy | None:
    # Ślad leży w nowej bazie. Sprawna nowa baza po odtworzeniu nie jest tu odmową, bo to właśnie jest zapisany wynik.
    if k.id_polecenia is None:
        return None
    nowa = sciezka_nowej(sciezka_starej(config_firmy(k)))
    if not nowa.is_file():
        return None
    try:
        with closing(otworz(nowa, tylko_odczyt=True)) as conn:
            wiersz = wykonania.czytaj(conn, k.id_polecenia)
    except sqlite3.DatabaseError:
        # Nie do odczytania plik nie daje śladu, więc decyduje zwykła ścieżka, która go sprawdza.
        return None
    if wiersz is None:
        return None
    if wiersz.operacja != ODTWORZ_KOPIE.klucz or wiersz.skrot_danych != wykonania.skrot_zapisu(do_json(d)):
        return INNE_DANE
    if wiersz.wynik_json is None:
        raise ValueError("Odtworzenie zakończone bez wyniku to błąd programu.")
    return z_json(OdtworzonaKopia, wiersz.wynik_json)


def _slad_odtworzenia(
    k: KontekstProgramu, id_polecenia: str, kopia: Path, dane_json: str, wynik: OdtworzonaKopia
) -> Callable[[sqlite3.Connection], None] | None:
    # Ślad idzie do nowej bazy w tej samej transakcji co odtworzenie. Kopia może już go nieść z tym samym poleceniem
    # i danymi. Wtedy przenosi się razem z plikiem, więc nic nie dopisujemy. Ślad z innymi danymi odmawia przed zmianą
    # plików, bo odsunięcie uszkodzonej bazy jest już nieodwracalne.
    with closing(otworz(kopia, tylko_odczyt=True)) as conn:
        istniejacy = wykonania.czytaj(conn, id_polecenia)
    if istniejacy is None:
        return partial(
            wykonania.zapisz_program,
            id_polecenia=id_polecenia,
            operacja=ODTWORZ_KOPIE.klucz,
            wejscie=k.wykonawca.wejscie.name,
            osoba=k.wykonawca.osoba,
            dane_json=dane_json,
            wynik_json=do_json(wynik),
            teraz=k.zegar.teraz(),
        )
    if istniejacy.operacja != ODTWORZ_KOPIE.klucz or istniejacy.skrot_danych != wykonania.skrot_zapisu(dane_json):
        raise Odmowa(kod=INNE_DANE.kod, komunikat=INNE_DANE.komunikat, co_dalej=INNE_DANE.co_dalej)
    return None


# Blokada odtworzenia leży w katalogu blokad firmy. Nazwa nie jest szesnastkowa, więc nie zderza się z id poleceń.
BLOKADA_ODTWORZENIA = "odtworzenie"


def _zajmij_odtworzenie(nowa: Path) -> BinaryIO:
    try:
        uchwyt = zajmij(nowa, BLOKADA_ODTWORZENIA)
    except OSError as blad:
        raise blad_pliku(blad, nowa) from blad
    if uchwyt is None:
        raise zajeta(nowa)
    return uchwyt


def _odtworz(k: KontekstProgramu, d: OdtworzKopie) -> OdtworzonaKopia:
    # Blokada obejmuje podgląd, powtórkę i odtworzenie, więc drugie odtworzenie czeka albo odmawia przed zmianą plików.
    if k.id_polecenia is None:
        raise ValueError("Odtworzenie bez id_polecenia to błąd programu: wpis dziennika nie ma numeru polecenia.")
    stara = sciezka_starej(config_firmy(k))
    uchwyt = _zajmij_odtworzenie(sciezka_nowej(stara))
    try:
        # Ślad sprawdza się dopiero pod blokadą: wcześniejsze odtworzenie mogło zakończyć się, gdy ten czekał na zajecie.
        zapisany = _zapisany_odtworzenia(k, d)
        if isinstance(zapisany, OdtworzonaKopia):
            return zapisany
        if isinstance(zapisany, OpisOdmowy):
            raise Odmowa(kod=zapisany.kod, komunikat=zapisany.komunikat, co_dalej=zapisany.co_dalej)
        potwierdzenie.sprawdz(k, _odtworz_podglad(k, d))
        kopia = _wybrana_kopia(config_firmy(k), d.kopia)
        wynik = OdtworzonaKopia(kopia=kopia.nazwa)
        slad = _slad_odtworzenia(k, k.id_polecenia, kopia.plik, do_json(d), wynik)
        odtworz_kopie(
            stara,
            kopia.plik,
            k.zegar,
            id_polecenia=k.id_polecenia,
            osoba=k.wykonawca.osoba,
            wejscie=k.wykonawca.wejscie.name,
            slad=slad,
        )
        return wynik
    finally:
        zwolnij(uchwyt)


def _zdanie_sprawdzenia(w: Raport) -> str:
    # Zmiany w liczeniu idą za dowodem, tak samo w CLI i na stronie, bo oba wołają tę samą operację.
    return " ".join((_zdanie_dowodu(w), *(_zdanie_zmiany(z) for z in w.zmiany)))


def _zdanie_dowodu(w: Raport) -> str:
    # Odmowa z budowy mówi, czemu przełączenia nie będzie, więc idzie przed dowodem.
    # Sprawy są zawsze, także gdy dowód jest niezgodny, bo użytkownik musi wiedzieć, co rozstrzygnąć.
    czesci: list[str] = []
    if w.odmowy:
        pierwsza = w.odmowy[0]
        czesci.append(f"{pierwsza.opis} {pierwsza.co_dalej}")
    elif not w.zgodny:
        czesci.append("Dowód niezgodny z kopią. Nowe księgi się nie przełączą.")
    if w.sprawy:
        opisy = "; ".join(s.opis for s in w.sprawy)
        czesci.append(f"Otwarte sprawy: {len(w.sprawy)} ({opisy}). Rozstrzygnij je i sprawdź ponownie.")
    if not w.niesprawdzone:
        return " ".join(czesci) if czesci else "Dowód zgodny, bez otwartych spraw."
    if not czesci:
        czesci.append("Dowód zgodny dla porównanych tabel, bez otwartych spraw.")
    # Zgodność dotyczy tylko porównanych tabel, więc zdanie podaje też tabele, których nie sprawdzono.
    czesci.append(f"Porównano tabel: {len(w.tabele)}, nie sprawdzono: {len(w.niesprawdzone)}.")
    czesci.append(f"Niesprawdzone tabele: {', '.join(w.niesprawdzone)}.")
    return " ".join(czesci)


def _zdanie_zmiany(z: ZmianaLiczenia) -> str:
    return f"Zmiana w liczeniu {z.modul}, {z.pole}: okresów {len(z.wyniki)}."


def _zdanie_zgody(w: ZatwierdzonyRaport) -> str:
    return f"Zgoda na raport {w.skrot} zapisana."


def _zdanie_przelaczenia(w: WynikPrzelaczenia) -> str:
    # Ostrzeżenia wchodzą do zdania, bo CLI i strona pokazują z wyniku tylko zdanie.
    if w.powtorzone:
        zdanie = "Firma jest w nowych księgach po tym przełączeniu."
    else:
        zdanie = "Firma przełączona na nowe księgi."
    return " ".join((zdanie, *w.ostrzezenia))


def _pytanie_przelaczenia(p: PodgladWykonania) -> str:
    return f"Przełączyć firmę na nowe księgi według raportu {p.skrot_raportu}?"


def _zdanie_cofniecia(w: WynikCofniecia) -> str:
    if w.powtorzone:
        return f"Przełączenie było już cofnięte. Nowe księgi są w pliku {w.odsunieta}."
    return f"Firma wróciła do starego programu. Nowe księgi odsunięte do pliku {w.odsunieta}."


def _pytanie_cofniecia(p: PodgladCofniecia) -> str:
    return f"Cofnąć przełączenie na stary program? Wpisów do ręcznego przeniesienia: {len(p.wpisy)}."


def _zdanie_odtworzenia(w: OdtworzonaKopia) -> str:
    return f"Nowe księgi odtworzone z kopii {w.kopia}."


def _pytanie_odtworzenia(p: PodgladOdtworzenia) -> str:
    return f"Odtworzyć nowe księgi z kopii {p.kopia}?"


SPRAWDZ: Operacja[Sprawdz, Raport, Never, Never] = Operacja(
    klucz="przeniesienie.sprawdz",
    nazwa="Sprawdzenie przeniesienia",
    opis="Buduje nowe księgi z kopii starej bazy i pokazuje raport z dowodem zgodności. Stara baza się nie zmienia.",
    skutek=Skutek.ODCZYT,
    polecenie=Sprawdz,
    wykonaj=_sprawdz,
    pola=(
        PoleWejscia("wybory", "Wybory spraw", pozycje=_POLA_WYBORU),
        PoleWejscia("podglad", "Zostaw podgląd do odczytu"),
    ),
    wynik=WynikKarta(
        zdanie=_zdanie_sprawdzenia,
        pola=(
            KolumnaWyniku("skrot", "Skrót raportu"),
            KolumnaWyniku("zgodny", "Zgodny"),
            KolumnaWyniku("pelny", "Pełny"),
        ),
    ),
    zakres=Zakres.PROGRAM,
)

ZATWIERDZ: Operacja[Zatwierdz, ZatwierdzonyRaport, Never, Never] = Operacja(
    klucz="przeniesienie.zatwierdz",
    nazwa="Zgoda na raport",
    opis="Zapisuje zgodę na raport ostatniego sprawdzenia. Inny skrót albo otwarta sprawa niczego nie zapisują.",
    skutek=Skutek.ZAPIS,
    polecenie=Zatwierdz,
    wykonaj=_zatwierdz,
    pola=(
        PoleWejscia("skrot", "Skrót raportu"),
        PoleWejscia("wybory", "Wybory spraw", pozycje=_POLA_WYBORU),
    ),
    wynik=WynikKarta(zdanie=_zdanie_zgody),
    cofniecie="Zgody nie cofa się w programie. Nowe sprawdzenie zastępuje raport, a zgoda działa tylko dla raportu o tym skrócie.",
    zakres=Zakres.PROGRAM,
    zapisany_wynik=_zapisany_zatwierdzenia,
)

WYKONAJ: Operacja[PolecenieWykonaj, WynikPrzelaczenia, Never, PodgladWykonania] = Operacja(
    klucz="przeniesienie.wykonaj",
    nazwa="Przełączenie na nowe księgi",
    opis="Przełącza firmę na nowe księgi według zgodnego raportu. Działa tylko w osobnym procesie wiersza poleceń.",
    skutek=Skutek.ZAPIS,
    polecenie=PolecenieWykonaj,
    wykonaj=_wykonaj,
    pola=(PoleWejscia("skrot_raportu", "Skrót raportu"),),
    wynik=WynikKarta(
        zdanie=_zdanie_przelaczenia,
        pola=(KolumnaWyniku("powtorzone", "Powtórzone"),),
    ),
    cofniecie="Cofnięcie w osobnym procesie wiersza poleceń, przez operację przeniesienia cofnij.",
    potwierdzenie=KrokPotwierdzenia(
        podglad=_podglad_wykonaj,
        pytanie=_pytanie_przelaczenia,
        dane=(KolumnaWyniku("skrot_raportu", "Skrót raportu"),),
        przycisk="Przełącz",
    ),
    zakres=Zakres.PROGRAM,
    osobny_proces=True,
    zapisany_wynik=_zapisany_przelaczenia,
)

COFNIJ: Operacja[PolecenieCofnij, WynikCofniecia, Never, PodgladCofniecia] = Operacja(
    klucz="przeniesienie.cofnij",
    nazwa="Cofnięcie przełączenia",
    opis="Cofa przełączenie na stary program i odsuwa nowe księgi. Działa tylko w osobnym procesie wiersza poleceń.",
    skutek=Skutek.ZAPIS,
    polecenie=PolecenieCofnij,
    wykonaj=_cofnij,
    pola=(),
    wynik=WynikKarta(zdanie=_zdanie_cofniecia),
    cofniecie=(
        "Wpisy zrobione w nowych księgach po przełączeniu trzeba wprowadzić ręcznie w starym programie. "
        "Nowy plik zostaje odsunięty, nie skasowany."
    ),
    potwierdzenie=KrokPotwierdzenia(
        podglad=_podglad_cofnij,
        pytanie=_pytanie_cofniecia,
        dane=(),
        przycisk="Cofnij",
    ),
    zakres=Zakres.PROGRAM,
    osobny_proces=True,
    zapisany_wynik=_zapisany_cofnij,
)

ODTWORZ_KOPIE: Operacja[OdtworzKopie, OdtworzonaKopia, Never, PodgladOdtworzenia] = Operacja(
    klucz="przeniesienie.odtworz_kopie",
    nazwa="Odtworzenie nowych ksiąg z kopii",
    opis="Zakłada nową bazę firmy z wybranej kopii, gdy nowej bazy nie ma albo jest uszkodzona.",
    skutek=Skutek.ZAPIS,
    polecenie=OdtworzKopie,
    wykonaj=_odtworz,
    pola=(PoleWejscia("kopia", "Nazwa kopii"),),
    wynik=WynikKarta(zdanie=_zdanie_odtworzenia),
    cofniecie="Odtworzona baza zastępuje nową bazę firmy. Uszkodzona nowa baza zostaje odsunięta, nie kasowana.",
    potwierdzenie=KrokPotwierdzenia(
        podglad=_odtworz_podglad,
        pytanie=_pytanie_odtworzenia,
        dane=(
            KolumnaWyniku("kopia", "Kopia"),
            KolumnaWyniku("utworzono", "Utworzono"),
            KolumnaWyniku("ostatni_wpis", "Ostatni wpis w kopii"),
        ),
        przycisk="Odtwórz",
    ),
    zakres=Zakres.PROGRAM,
    osobny_proces=True,
    zapisany_wynik=_zapisany_odtworzenia,
)

OPERACJE = (SPRAWDZ, ZATWIERDZ, WYKONAJ, COFNIJ, ODTWORZ_KOPIE)
