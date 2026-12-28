"""Usługa kartoteki płacowej: osoby zgłaszane przez płatnika, ich umowy i
stopa wypadkowa płatnika.

Jedyna droga zapisu dla CLI, okna i strony. Każda odmowa jest sprawdzana
PRZED pierwszym zapisem; zapis, zakończenie i korekta idą w jednej transakcji
z dziennikiem, więc odmowa nie zostawia połowy zmiany. Zmiana wiersza, który
okres już rozliczony w DRA używa, to odmowa z nazwanym okresem: złożonej DRA
program nie przerabia.
"""

from __future__ import annotations

import contextlib
import dataclasses
import hashlib
import os
import re
import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal, InvalidOperation, ROUND_UP
from pathlib import Path

from typing import Callable, Literal

from eliczydlo.bledy import KonfiguracjaError, NieprawidloweDaneError, PodatkiError
from eliczydlo.core import dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.kwoty import formatuj_kwote, parsuj_kwote
from eliczydlo.core.transakcja import transakcja
from eliczydlo.kpir import model as kpir_model
from eliczydlo.ksiegi import dziennik as ksiegi_dziennik
from eliczydlo.ksiegi import model as ksiegi_model
from eliczydlo.ksiegi import polityka as ksiegi_polityka
from eliczydlo.ksiegi.dziennik import PozycjaDekretu
from eliczydlo.ksiegi.model import Strona
from eliczydlo.place import fep as place_fep
from eliczydlo.place import kartoteka
from eliczydlo.place import lista as lista_plac
from eliczydlo.place import ekwiwalent as place_ekwiwalent
from eliczydlo.place import obliczenia
from eliczydlo.place import pit11 as place_pit11
from eliczydlo.place import pit8ar as place_pit8ar
from eliczydlo.place.kartoteka import StopaWypadkowa as StopaWypadkowa
from eliczydlo.place.kartoteka import UmowaPlacowa as UmowaPlacowa
from eliczydlo.place.kartoteka import ZnacznikNiepelnosprawnosci as ZnacznikNiepelnosprawnosci
from eliczydlo.place.lista import ListaPlac as ListaPlac
from eliczydlo.place.lista import PozycjaListy as PozycjaListy
from eliczydlo.ksiegi import zamkniecie as ksiegi_zamkniecie
from eliczydlo.podatki import cit as podatki_cit
from eliczydlo.podatki import kody_tytulu
from eliczydlo.podatki import pit4r
from eliczydlo.podatki import pit8ar as podatki_pit8ar
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.place import zasilek_zus as place_zasilek_zus
from eliczydlo.place import zasilki as place_zasilki
from eliczydlo.podatki import rejestr_regul
from eliczydlo.podatki import pit11 as podatki_pit11
from eliczydlo.podatki import skladki_spoleczne as podatki_skladki_spoleczne
from eliczydlo.podatki import ubezpieczenie as podatki_ubezpieczenie
from eliczydlo.podatki import urzedy
from eliczydlo.podatki import wplaty as podatki_wplaty
from eliczydlo.terminarz import model as terminarz_model
from eliczydlo.uslugi import cit as uslugi_cit
from eliczydlo.uslugi import dokumenty as uslugi_dokumenty
from eliczydlo.uslugi import dywidenda as uslugi_dywidenda
from eliczydlo.uslugi import ksiegi_dokumenty
from eliczydlo.uslugi import plan_zmiany
from eliczydlo.uslugi import podatki as uslugi_podatki
from eliczydlo.uslugi import rezydencja as uslugi_rezydencja
from eliczydlo.uslugi import zamkniecie_okresu
from eliczydlo.uslugi import zawieszenie as uslugi_zawieszenie
from eliczydlo.uslugi import zus as uslugi_zus
from eliczydlo.uslugi import zlozenia as uslugi_zlozenia
from eliczydlo.terminarz.swieta import swieta_ustawowe
from eliczydlo.uslugi.kpir import powod_po_zakonczeniu, wymagaj_przed_zakonczeniem
from eliczydlo.uslugi.wejscie import operacja
from eliczydlo.zlozenia import model as zlozenia_model
from eliczydlo.zus import kedu_platnika
from eliczydlo.place import pfron as place_pfron
from eliczydlo.place.pfron import WplataPfron as WplataPfron
from eliczydlo.place import zfss as place_zfss

#: Kanał złożenia DRA w rejestrze `zlozenie` (ten sam, którego używa `uslugi.zus`).
KANAL_DRA = "zus_dra"

#: Rodzaj złożenia DRA w rejestrze `zlozenie` — ten sam napis, co
#: `uslugi.zus.RODZAJ_ZLOZENIA`; tu jest jego kopia, bo `uslugi.zus` od
#: warstwy obowiązków płatnika zacznie importować ten pakiet i import
#: w drugą stronę zrobiłby pętlę.
RODZAJ_DRA = "ZUS DRA"
_OKRES_MIESIECZNY_DRA = re.compile(r"\d{4}-(0[1-9]|1[0-2])")

#: Stan złożenia, po którym okres NIE jest rozliczony: ZUS odrzucił DRA.
STAN_ODRZUCONE = "odrzucone"

PODPOWIEDZ_ZRODLA_STOPY = (
    "art. 28 ust. 1 ustawy wypadkowej (płatnik do 9 ubezpieczonych) albo informacja ZUS "
    "(od 10 ubezpieczonych, art. 32 ust. 1)"
)


@dataclass(frozen=True)
class _Pola:
    """Pola umowy po sprawdzeniu: to, co idzie do bazy i do dziennika."""

    pesel: str
    od: date
    do: date | None
    kod: str | None
    zakres: tuple[str, ...]
    oswiadczenie: str | None
    oswiadczenie_data: date | None
    zarzad_inny_platnik: bool | None
    dzielo_na_rzecz_pracodawcy: bool | None
    wymiar_etatu: str | None
    ppk_rezygnacja: date | None
    zwolnienie_fp: str | None
    zwolnienie_fp_data: date | None


def _data(tekst: str, pole: str) -> date:
    try:
        return date.fromisoformat(tekst.strip())
    except ValueError as blad:
        raise NieprawidloweDaneError(
            f"{pole}: „{tekst}” nie jest datą w postaci RRRR-MM-DD.", kod="place.data"
        ) from blad


def _data_do(tekst: str | None, pole: str) -> date | None:
    if tekst is None or not tekst.strip():
        return None
    return _data(tekst, pole)


def _nachodzi(od: date, do: date | None, pierwszy: date, ostatni: date) -> bool:
    return od <= ostatni and (date.max if do is None else do) >= pierwszy


def _okresy_dra_nachodzace(conn: sqlite3.Connection, przedzial: tuple[date, date | None]) -> list[str]:
    """Miesiące rozliczone w DRA, które przedział nachodzi, od najwcześniejszego.

    DRA z okresem `RRRR-MM` niesie osoby i stopę z list wypłaconych w tym miesiącu, czyli zwykle z miesiąca
    poprzedniego. Dotknięte są więc sam okres DRA i miesiące należności zatwierdzonych list wypłaconych w
    okresach ze złożoną DRA. Złożenie to wpis z kanału `zus_dra` złożony i nieodrzucony."""
    # Wpis z okresem spoza RRRR-MM (np. rok) nie ma miesiąca do granic, więc zostaje poza filtrem.
    okresy_dra = {
        z.okres
        for z in uslugi_zlozenia.lista(conn, kanal=KANAL_DRA)
        if z.okres and z.status != STAN_ODRZUCONE and _OKRES_MIESIECZNY_DRA.fullmatch(z.okres)
    }
    dotkniete = set(okresy_dra)
    if okresy_dra:
        for lista in lista_plac.lista_list(conn):
            if lista.status == STATUS_ZATWIERDZONA and lista.data_wyplaty.strftime("%Y-%m") in okresy_dra:
                dotkniete.add(lista.miesiac_naleznosci)
    nachodzace: list[str] = []
    for miesiac in sorted(dotkniete):
        pierwszy, ostatni = kartoteka.granice_miesiaca(miesiac)
        if _nachodzi(*przedzial, pierwszy, ostatni):
            nachodzace.append(miesiac)
    return nachodzace


def _odejmij(a: tuple[date, date | None], b: tuple[date, date | None]) -> list[tuple[date, date | None]]:
    """Dni przedziału `a`, których nie ma w `b`. `None` w końcu to przedział bez końca."""
    koniec_b = date.max if b[1] is None else b[1]
    if not _nachodzi(a[0], a[1], b[0], koniec_b):
        return [a]
    wynik: list[tuple[date, date | None]] = []
    if b[0] > a[0]:
        wynik.append((a[0], b[0] - timedelta(days=1)))
    koniec_a = date.max if a[1] is None else a[1]
    if b[1] is not None and b[1] < koniec_a:
        wynik.append((b[1] + timedelta(days=1), a[1]))
    return wynik


def _okresy_dra_umowy(
    conn: sqlite3.Connection, przedzial: tuple[date, date | None], umowa_id: int
) -> tuple[list[str], bool]:
    """Złożone DRA płatnika, które mają potwierdzić wymiar etatu tej umowy, i znak, czy niosą jej pozycję.
    Najpierw te, które niosą zatwierdzoną listę
    z jej pozycją: plik DRA za `RRRR-MM` niesie listy wypłacone w tym miesiącu, a ich należność jest zwykle z miesiąca
    poprzedniego, więc III.B p3 osoby leży w pliku miesiąca wypłaty. DRA z samą listą innej osoby się nie liczy, bo tej
    umowy nie wykazuje. Gdy żadna złożona DRA nie niesie pozycji tej umowy, wchodzą złożone DRA za miesiące umowy ze
    znakiem False: osoba może w nich mieć blok bez listy, ale jego brak niczemu nie przeczy.
    Okres z listą tej umowy liczy także złożenie odrzucone: wtedy złożonego pliku nie ma, więc `_wymiary_osoby_w_zlozonej_dra`
    odmawia, zamiast przepuścić korektę na pliku, którego ZUS nie przyjął."""
    okresy_dra = {
        z.okres
        for z in uslugi_zlozenia.lista(conn, kanal=KANAL_DRA)
        if z.okres and _OKRES_MIESIECZNY_DRA.fullmatch(z.okres)
    }
    okresy_zlozone = {
        z.okres
        for z in uslugi_zlozenia.lista(conn, kanal=KANAL_DRA)
        if z.okres and z.status != STAN_ODRZUCONE and _OKRES_MIESIECZNY_DRA.fullmatch(z.okres)
    }
    wynik: set[str] = set()
    for lista in lista_plac.lista_list(conn):
        if lista.status != STATUS_ZATWIERDZONA:
            continue
        wyplata = lista.data_wyplaty.strftime("%Y-%m")
        if wyplata not in okresy_dra:
            continue
        if not any(pozycja.umowa_id == umowa_id for pozycja in pozycje_listy_plac(conn, lista.id)):
            continue
        pierwszy, ostatni = kartoteka.granice_miesiaca(lista.miesiac_naleznosci)
        if _nachodzi(*przedzial, pierwszy, ostatni):
            wynik.add(wyplata)
    if wynik:
        return sorted(wynik), True
    return sorted(
        okres for okres in okresy_zlozone if _nachodzi(*przedzial, *kartoteka.granice_miesiaca(okres))
    ), False



def _zmienione_czesci(
    stary: tuple[date, date | None],
    nowy: tuple[date, date | None],
    *,
    zmiana_pol: bool,
) -> list[tuple[date, date | None]]:
    """Części okresu, które zmiana rusza. Samo przesunięcie końca rusza tylko dni, które
    znikają albo przybywają: zamknięcie umowy 30 czerwca rusza od 1 lipca, a nie cały okres
    bez końca. Zmiana pola rusza cały stary i nowy okres, bo złożona DRA wykazuje pola za
    każdy miesiąc, w którym umowa lub stopa trwa."""
    if zmiana_pol:
        return [stary, nowy]
    return [*_odejmij(stary, nowy), *_odejmij(nowy, stary)]


def _sprawdz_dra(conn: sqlite3.Connection, przedzialy: list[tuple[date, date | None]]) -> None:
    """Odmowa, gdy którakolwiek z części zmiany (`_zmienione_czesci`) dotyka okresu rozliczonego
    w DRA. Odmowa nazywa najwcześniejszy taki okres."""
    dotkniete: set[str] = set()
    for przedzial in przedzialy:
        dotkniete.update(_okresy_dra_nachodzace(conn, przedzial))
    if dotkniete:
        okres = min(dotkniete)
        raise NieprawidloweDaneError(
            f"Okres {okres} jest rozliczony w DRA (złożenie jest w rejestrze) i używa tej "
            "pozycji. Zmiana jest zablokowana, a złożona DRA zostaje bez zmian. Korekta DRA "
            "jest poza zakresem programu.",
            kod="place.dra",
        )


def _sprawdz_zatwierdzone_poza_okresem(
    conn: sqlite3.Connection, umowa_id: int, stary: tuple[date, date | None], od: date, do: date | None
) -> None:
    """Odmowa, gdy zmiana okresu `stary` na `od`–`do` wycina miesiąc, w którym zatwierdzona lista ma pozycję tej
    umowy. Miesiąc należności spoza starego okresu (np. przychód PPK po ustaniu umowy) nie jest wycinany.

    Taka lista niesie składki do DRA za ten miesiąc. Po zmianie dat kartoteka przestaje wymagać DRA za ten
    miesiąc (`place.kartoteka.czy_platnik_skladek`), więc składki z zatwierdzonej listy by przepadły. Zatwierdzonej
    listy program nie zmienia, więc odmowa jest jedyną drogą."""
    def w_okresie(miesiac: str, poczatek: date, koniec: date | None) -> bool:
        return poczatek.strftime("%Y-%m") <= miesiac and (koniec is None or miesiac <= koniec.strftime("%Y-%m"))

    for miesiac, lista_id in lista_plac.zatwierdzone_miesiace_umowy(conn, umowa_id):
        if w_okresie(miesiac, *stary) and not w_okresie(miesiac, od, do):
            raise NieprawidloweDaneError(
                f"Lista płac nr {lista_id} jest zatwierdzona i ma pozycję tej umowy w miesiącu {miesiac} "
                "(miesiąc należności). Zmiana dat wykluczy ten miesiąc, a składki z tej listy nie trafią "
                "do DRA. Zatwierdzonej listy program nie zmienia, więc zmiana jest zablokowana.",
                kod="place.dra",
            )


def _sprawdz_nakladanie(
    conn: sqlite3.Connection,
    ubezpieczony_id: int,
    rodzaj: str,
    od: date,
    do: date | None,
    *,
    pomin_id: int | None,
) -> None:
    """Odmowa, gdy umowa tej osoby nachodzi na inną niedopuszczalną parą.

    Dopuszczalna para (pracownik z powołaniem, kod 22 50) nie jest nakładaniem."""
    nachodzace = kartoteka.umowy_osoby_nakladajace(
        conn, ubezpieczony_id, od, do, pomin_id=pomin_id
    )
    niedopuszczalne = [
        (id_umowy, inny)
        for id_umowy, inny in nachodzace
        if frozenset({rodzaj, inny}) not in kartoteka.PARY_DOPUSZCZALNE_NAKLADANIE
    ]
    if not niedopuszczalne:
        return
    rodzaje = {rodzaj, *(inny for _, inny in niedopuszczalne)}
    if rodzaje == {"umowa_o_prace", "umowa_zlecenia"}:
        raise NieprawidloweDaneError(
            "Ta osoba ma u tego płatnika umowę o pracę nachodzącą na ten okres. "
            "Zlecenie zawarte z własnym pracownikiem nie jest w tym programie "
            "obsługiwane (art. 8 ust. 2a u.s.u.s.).",
            kod="place.nakladanie",
        )
    raise NieprawidloweDaneError(
        f"Ta osoba ma już umowę nachodzącą na ten okres (nr {niedopuszczalne[0][0]}). "
        "Program nie obsługuje równoległych umów tego rodzaju u tego płatnika.",
        kod="place.nakladanie",
    )


def _sprawdz_pola_umowy(
    cfg: Konfiguracja,
    *,
    pesel: str,
    rodzaj: str,
    obowiazuje_od_tekst: str,
    obowiazuje_do_tekst: str | None,
    wynagradzany: bool,
    kod_tytulu: str | None,
    kup: str,
    ppk: str,
    dobrowolne_chorobowe: bool,
    oswiadczenie: str | None,
    oswiadczenie_data_tekst: str | None,
    zarzad_inny_platnik: bool | None,
    dzielo_na_rzecz_pracodawcy: bool | None,
    wymiar_etatu_tekst: str | None,
    ppk_rezygnacja_tekst: str | None,
    zwolnienie_fp: str | None = None,
    zwolnienie_fp_data_tekst: str | None = None,
) -> _Pola:
    """Wszystkie odmowy dotyczące samej umowy, bez dostępu do bazy. Zwraca pola
    gotowe do zapisu. Wspólne dla zapisu i korekty."""
    if rodzaj not in kartoteka.RODZAJE_UMOWY:
        raise NieprawidloweDaneError(
            f"Rodzaj „{rodzaj}” nie jest znany. Dopuszczalne: "
            + ", ".join(kartoteka.RODZAJE_UMOWY)
            + ".",
            kod="place.rodzaj",
        )
    pesel_czysty = kartoteka.sprawdz_pesel(pesel)
    od = _data(obowiazuje_od_tekst, "Obowiązuje od")
    do = _data_do(obowiazuje_do_tekst, "Obowiązuje do")
    if do is not None and do < od:
        raise NieprawidloweDaneError(
            "Data końca umowy jest wcześniejsza niż jej początek.", kod="place.okres"
        )

    if rodzaj == "powolanie":
        if zarzad_inny_platnik is None:
            raise NieprawidloweDaneError(
                "Podaj, czy członek zarządu jest także u innego płatnika (tak albo nie). "
                "Od tego zależy limit z art. 22 ust. 2 pkt 2 ustawy o PIT, więc program nie zgaduje.",
                kod="place.zarzad",
            )
    elif zarzad_inny_platnik is not None:
        raise NieprawidloweDaneError(
            "Pole „członek zarządu u innego płatnika” dotyczy wyłącznie powołania.",
            kod="place.zarzad",
        )

    if rodzaj == "umowa_o_dzielo":
        if dzielo_na_rzecz_pracodawcy is None:
            raise NieprawidloweDaneError(
                "Podaj, czy dzieło wykonujesz na rzecz własnego pracodawcy (tak albo nie). Od tej odpowiedzi "
                "zależy, czy dzieło rozlicza pracodawca jako stosunek pracy (art. 8 ust. 2a ustawy o systemie "
                "ubezpieczeń społecznych), więc program nie zgaduje.",
                kod="place.dzielo",
            )
    elif dzielo_na_rzecz_pracodawcy is not None:
        raise NieprawidloweDaneError(
            "Pole „dzieło na rzecz własnego pracodawcy” dotyczy wyłącznie umowy o dzieło.",
            kod="place.dzielo",
        )

    wymiar_etatu: str | None = None
    if rodzaj == "umowa_o_prace":
        if wymiar_etatu_tekst is None or not wymiar_etatu_tekst.strip():
            raise NieprawidloweDaneError(
                "Podaj wymiar etatu umowy o pracę jako ułamek, np. 1/1 albo 1/2. Od niego zależy minimum "
                "z art. 45 ust. 1 ustawy zasiłkowej i wymiar w DRA, więc program nie zgaduje.",
                kod="place.wymiar",
            )
        wymiar_etatu = kartoteka.normalizuj_wymiar(wymiar_etatu_tekst)
    elif wymiar_etatu_tekst is not None and wymiar_etatu_tekst.strip():
        raise NieprawidloweDaneError(
            "Wymiar etatu dotyczy wyłącznie umowy o pracę.",
            kod="place.wymiar",
        )

    if rodzaj != "powolanie" and not wynagradzany:
        raise NieprawidloweDaneError(
            "Umowa o pracę i umowa zlecenia są odpłatne: wynagradzany musi być tak.",
            kod="place.wynagrodzenie",
        )

    dozwolone_kup = kartoteka.kup_dozwolone(rodzaj, wynagradzany=wynagradzany)
    if kup not in dozwolone_kup:
        raise NieprawidloweDaneError(
            f"KUP „{kup}” nie pasuje do tego rodzaju umowy. Dopuszczalne: "
            + ", ".join(dozwolone_kup)
            + ".",
            kod="place.kup",
        )

    if ppk not in kartoteka.PPK_ZNANE:
        raise NieprawidloweDaneError(
            f"PPK „{ppk}” nie jest znane. Dopuszczalne: " + ", ".join(kartoteka.PPK_ZNANE) + ".",
            kod="place.ppk",
        )
    if ppk == "uczestniczy" and not kartoteka.ppk_mozliwy(
        rodzaj,
        kartoteka.zakres_skladek_dla(
            rodzaj,
            wynagradzany=wynagradzany,
            dobrowolne_chorobowe=dobrowolne_chorobowe,
            oswiadczenie=oswiadczenie,
        ),
    ):
        raise NieprawidloweDaneError(
            "Wpłaty PPK program liczy dla pracownika (umowa o pracę) i dla zleceniobiorcy podlegającego "
            "obowiązkowo emerytalnemu i rentowym (ustawa o PPK, art. 2 ust. 1 pkt 18 lit. d). Ta umowa tych "
            "składek nie ma, więc PPK jej nie dotyczy: zostaje z „nie_uczestniczy”.",
            kod="place.ppk",
        )
    ppk_rezygnacja: date | None = None
    if ppk_rezygnacja_tekst is not None and ppk_rezygnacja_tekst.strip():
        if ppk != "nie_uczestniczy":
            raise NieprawidloweDaneError(
                "Data rezygnacji z PPK dotyczy wyłącznie umowy bez uczestnictwa („nie_uczestniczy”): "
                "rezygnacja to deklaracja uczestnika (art. 23 ust. 2 ustawy o PPK).",
                kod="place.ppk",
            )
        ppk_rezygnacja = _data(ppk_rezygnacja_tekst, "Data rezygnacji z PPK")

    zwolnienie_fp_data: date | None = None
    data_zwolnienia = (zwolnienie_fp_data_tekst or "").strip()
    if zwolnienie_fp is not None or data_zwolnienia:
        if rodzaj != "umowa_o_prace":
            raise NieprawidloweDaneError(
                "Zwolnienie z FP i FGŚP dotyczy wyłącznie umowy o pracę (art. 263 ustawy o rynku pracy, "
                "art. 9a ustawy o ochronie roszczeń pracowniczych).",
                kod="place.zwolnienie_fp",
            )
        if zwolnienie_fp not in obliczenia.ZWOLNIENIA_FP:
            raise NieprawidloweDaneError(
                "Rodzaj zwolnienia z FP i FGŚP: " + ", ".join(obliczenia.ZWOLNIENIA_FP) + ".",
                kod="place.zwolnienie_fp",
            )
        if not data_zwolnienia:
            raise NieprawidloweDaneError(
                "Zwolnienie z FP i FGŚP wymaga daty zdarzenia: powrotu z urlopu albo zawarcia umowy o pracę.",
                kod="place.zwolnienie_fp",
            )
        zwolnienie_fp_data = _data(data_zwolnienia, "Data zdarzenia zwolnienia z FP i FGŚP")
        # Wiek liczy się w dniu zdarzenia. Bez tego sprawdzenia odmowa wychodzi dopiero przy liczeniu listy.
        if zwolnienie_fp in ("bezrobotny_50", "bezrobotny_do_30") and not obliczenia.wiek_zgodny_z_zwolnieniem_fp(
            zwolnienie_fp, kartoteka.data_urodzenia_z_pesel(pesel_czysty), zwolnienie_fp_data
        ):
            warunek = "ukończonych 50 lat" if zwolnienie_fp == "bezrobotny_50" else "poniżej 30 lat"
            raise NieprawidloweDaneError(
                f"Zwolnienie z FP i FGŚP wymaga, by w dniu zdarzenia ({zwolnienie_fp_data.isoformat()}) osoba miała "
                f"{warunek}. Ta osoba tego warunku nie spełnia, więc umowy program nie zapisuje.",
                kod="place.zwolnienie_fp",
            )

    if dobrowolne_chorobowe and rodzaj != "umowa_zlecenia":
        raise NieprawidloweDaneError(
            "Dobrowolne chorobowe dotyczy wyłącznie umowy zlecenia.", kod="place.zakres"
        )

    oczekiwany_kod = kartoteka.kod_tytulu_dla(rodzaj, wynagradzany=wynagradzany, oswiadczenie=oswiadczenie)
    kod_zapisany: str | None
    if oczekiwany_kod is None:
        if kod_tytulu is not None and kod_tytulu.strip():
            raise NieprawidloweDaneError(
                "Ta umowa nie ma kodu tytułu: nieodpłatne powołanie nie podlega składkom u tego płatnika, "
                "a zlecenie studenta do 26 lat nie podlega ubezpieczeniom. Zostaw kod pusty.",
                kod="place.kod",
            )
        kod_zapisany = None
    else:
        if kod_tytulu is None or not kod_tytulu.strip():
            raise NieprawidloweDaneError(
                f"Podaj kod tytułu {oczekiwany_kod} ({kody_tytulu.opis(oczekiwany_kod)}).",
                kod="place.kod",
            )
        try:
            kod_zapisany = kody_tytulu.znormalizuj(kod_tytulu)
        except ValueError as blad:
            raise NieprawidloweDaneError(str(blad), kod="place.kod") from blad
        if kod_zapisany != oczekiwany_kod:
            raise NieprawidloweDaneError(
                f"Kod {kod_zapisany} nie pasuje do rodzaju „{rodzaj}”. "
                f"Dla tego rodzaju jest {oczekiwany_kod}.",
                kod="place.kod",
            )

    if rodzaj == "powolanie" and cfg.forma_prawna == "jdg":
        raise NieprawidloweDaneError(
            "Powołanie (członek zarządu) i prokura dotyczą spółki. Program nie obsługuje "
            "powołania ani prokury w jednoosobowej działalności.",
            kod="place.powolanie",
        )

    oswiadczenie_dzien = _sprawdz_oswiadczenie(
        rodzaj=rodzaj,
        od=od,
        do=do,
        pesel=pesel_czysty,
        dobrowolne_chorobowe=dobrowolne_chorobowe,
        oswiadczenie=oswiadczenie,
        oswiadczenie_data_tekst=oswiadczenie_data_tekst,
    )
    zakres = kartoteka.zakres_skladek_dla(
        rodzaj,
        wynagradzany=wynagradzany,
        dobrowolne_chorobowe=dobrowolne_chorobowe,
        oswiadczenie=oswiadczenie,
    )
    return _Pola(
        pesel=pesel_czysty,
        od=od,
        do=do,
        kod=kod_zapisany,
        zakres=zakres,
        oswiadczenie=oswiadczenie,
        oswiadczenie_data=oswiadczenie_dzien,
        zarzad_inny_platnik=zarzad_inny_platnik,
        dzielo_na_rzecz_pracodawcy=dzielo_na_rzecz_pracodawcy,
        wymiar_etatu=wymiar_etatu,
        ppk_rezygnacja=ppk_rezygnacja,
        zwolnienie_fp=zwolnienie_fp,
        zwolnienie_fp_data=zwolnienie_fp_data,
    )


def _sprawdz_oswiadczenie(
    *,
    rodzaj: str,
    od: date,
    do: date | None,
    pesel: str,
    dobrowolne_chorobowe: bool,
    oswiadczenie: str | None,
    oswiadczenie_data_tekst: str | None,
) -> date | None:
    """Oświadczenie o innym tytule. Bez oświadczenia zakres jest pełny. Student do 26 lat
    wyłącza wszystkie składki z tytułu zlecenia (bez kodu tytułu) tylko w całym okresie przed jego
    26. urodzinami, więc umowa bez daty końca albo sięgająca tych urodzin to odmowa, a nie zgadywanie."""
    if oswiadczenie is None:
        if oswiadczenie_data_tekst is not None and oswiadczenie_data_tekst.strip():
            raise NieprawidloweDaneError(
                "Data oświadczenia bez oświadczenia: wybierz rodzaj oświadczenia.",
                kod="place.oswiadczenie",
            )
        return None
    if oswiadczenie not in kartoteka.OSWIADCZENIA_INNEGO_TYTULU:
        raise NieprawidloweDaneError(
            f"Oświadczenie „{oswiadczenie}” nie jest znane. Dopuszczalne: "
            + ", ".join(kartoteka.OSWIADCZENIA_INNEGO_TYTULU)
            + ".",
            kod="place.oswiadczenie",
        )
    if rodzaj != "umowa_zlecenia":
        raise NieprawidloweDaneError(
            "Oświadczenie o innym tytule dotyczy wyłącznie umowy zlecenia.",
            kod="place.oswiadczenie",
        )
    if oswiadczenie_data_tekst is None or not oswiadczenie_data_tekst.strip():
        raise NieprawidloweDaneError(
            "Podaj datę oświadczenia: bez niej program nie wie, od kiedy je stosować.",
            kod="place.oswiadczenie",
        )
    dzien_oswiadczenia = _data(oswiadczenie_data_tekst, "Data oświadczenia")
    if oswiadczenie == "zbieg_z_etatem":
        # Zbieg nie ma daty granicznej jak student: zakres to sama zdrowotna, a warunek
        # z etatem sprawdza się miesiąc po miesiącu na liście płac.
        if dobrowolne_chorobowe:
            raise NieprawidloweDaneError(
                "Zbieg z etatem nie ma dobrowolnego chorobowego w tym programie.",
                kod="place.oswiadczenie",
            )
        return dzien_oswiadczenia
    if dobrowolne_chorobowe:
        raise NieprawidloweDaneError(
            "Student do 26 lat nie ma dobrowolnego chorobowego w tym programie.",
            kod="place.oswiadczenie",
        )
    granica = kartoteka.dzien_konca_wieku_studenta(pesel)
    if od >= granica:
        raise NieprawidloweDaneError(
            "Osoba ma już 26 lat w dniu początku umowy, więc oświadczenie o studiowaniu "
            "nie wyłącza składek.",
            kod="place.oswiadczenie",
        )
    if do is None or do >= granica:
        raise NieprawidloweDaneError(
            "Umowa dla studenta musi się skończyć przed jego 26. urodzinami. Umowa bez daty "
            "końca albo sięgająca tego dnia nie ma jednoznacznego zakresu, więc program "
            "jej nie zapisuje.",
            kod="place.oswiadczenie",
        )
    if dzien_oswiadczenia >= granica:
        raise NieprawidloweDaneError(
            "Oświadczenie datowane po 26. urodzinach nie wyłącza składek.",
            kod="place.oswiadczenie",
        )
    return dzien_oswiadczenia


def _sprawdz_pit2_i_31c(*, pit2: bool, pit2_platnikow: int) -> None:
    """Oświadczenie PIT-2 wobec jednego, dwóch albo trzech płatników (art. 31b ust. 2 i 3 ustawy
    o PIT). Liczba płatników wybiera dzielnik pomniejszenia, więc bez oświadczenia musi zostać 1."""
    if pit2_platnikow not in (1, 2, 3):
        raise NieprawidloweDaneError(
            "Oświadczenie PIT-2 obejmuje jednego, dwóch albo trzech płatników (art. 31b ust. 2 i 3 "
            "ustawy o PIT).",
            kod="place.pit2",
        )
    if not pit2 and pit2_platnikow != 1:
        raise NieprawidloweDaneError(
            "Liczba płatników dotyczy oświadczenia PIT-2. Bez oświadczenia zostaw jednego płatnika.",
            kod="place.pit2",
        )


def _sprawdz_dzielo_u_pracodawcy(
    conn: sqlite3.Connection,
    ubezpieczony_id: int,
    rodzaj: str,
    od: date,
    do: date | None,
    *,
    pomin_id: int | None,
) -> None:
    """Umowa o dzieło zawarta z pracodawcą, z którym osoba jest w stosunku pracy, podlega
    ubezpieczeniom jak zatrudnienie (art. 8 ust. 2a ustawy o systemie ubezpieczeń społecznych).
    Program tego nie liczy, więc taka umowa jest odmową."""
    if rodzaj != "umowa_o_dzielo":
        return
    wiersz = conn.execute(
        "SELECT 1 FROM umowa_placowa WHERE ubezpieczony_id = ? AND rodzaj = 'umowa_o_prace' "
        "AND id IS NOT ? AND ? <= COALESCE(obowiazuje_do, '9999-12-31') AND ? >= obowiazuje_od LIMIT 1",
        (ubezpieczony_id, pomin_id, od.isoformat(), (do or date.max).isoformat()),
    ).fetchone()
    if wiersz is not None:
        raise NieprawidloweDaneError(
            "Umowa o dzieło z własnym pracodawcą: ta osoba ma u tego płatnika umowę o pracę w tym "
            "okresie. Dzieło wtedy podlega ubezpieczeniom jak zatrudnienie (art. 8 ust. 2a ustawy o "
            "systemie ubezpieczeń społecznych), a program tego nie liczy. Wpisz wynagrodzenie jako "
            "umowę o pracę.",
            kod="place.dzielo",
        )


def _naleznosc_z_wejscia(rodzaj: str, tekst: str | None, nieokreslona: bool) -> tuple[Decimal | None, bool]:
    """Należność z umowy: kwota albo odpowiedź „nieokreślona”. Obie naraz to odmowa. Dla rodzaju bez ryczałtu 12 %
    (`obliczenia.RODZAJE_RYCZALTU_ZLECEN`) każda odpowiedź to odmowa. Brak odpowiedzi przy zapisie nie jest odmową:
    odmawia lista, gdy musiałaby wybrać stawkę bez tej kwoty."""
    podana = tekst is not None and tekst.strip() != ""
    if rodzaj not in obliczenia.RODZAJE_RYCZALTU_ZLECEN:
        if podana or nieokreslona:
            raise NieprawidloweDaneError(
                "Należność z umowy dotyczy umowy zlecenia, umowy o dzieło i powołania (art. 30 ust. 1 pkt 5a "
                "ustawy o PIT).",
                kod="place.naleznosc",
            )
        return None, False
    if podana and nieokreslona:
        raise NieprawidloweDaneError(
            "Podaj albo kwotę należności z umowy, albo odpowiedź, że nie jest określona. Oba naraz się wykluczają.",
            kod="place.naleznosc",
        )
    if tekst is None or not tekst.strip():
        return None, nieokreslona
    kwota = parsuj_kwote(tekst)
    if kwota <= 0 or kwota != kwota.quantize(Decimal("0.01")):
        raise NieprawidloweDaneError(
            f"Należność z umowy musi być dodatnią kwotą w złotych i groszach, podano {tekst}.",
            kod="place.naleznosc",
        )
    return kwota, False


def _slownik_umowy(
    *,
    ubezpieczony_id: int,
    rodzaj: str,
    od: date,
    do: date | None,
    wynagradzany: bool,
    kod: str | None,
    kup: str,
    pit2: bool,
    ppk: str,
    ppk_rezygnacja: date | None,
    oswiadczenie: str | None,
    oswiadczenie_data: date | None,
    zarzad_inny_platnik: bool | None,
    dzielo_na_rzecz_pracodawcy: bool | None,
    wymiar_etatu: str | None,
    zakres: tuple[str, ...],
    pit2_platnikow: int,
    wniosek_31c: bool,
    naleznosc_umowy: Decimal | None,
    naleznosc_nieokreslona: bool,
    zwolnienie_fp: str | None,
    zwolnienie_fp_data: date | None,
) -> dict[str, object]:
    """Stan umowy do dziennika. PESEL tu nie trafia. Zakres to zbiór: baza zwraca go posortowany,
    a program w kolejności `kartoteka.SKLADKI`, więc porównanie przed i po musi iść po posortowanej postaci."""
    return {
        "ubezpieczony_id": ubezpieczony_id,
        "rodzaj": rodzaj,
        "obowiazuje_od": od.isoformat(),
        "obowiazuje_do": None if do is None else do.isoformat(),
        "wynagradzany": wynagradzany,
        "kod_tytulu": kod,
        "kup": kup,
        "pit2": pit2,
        "ppk": ppk,
        "ppk_rezygnacja": None if ppk_rezygnacja is None else ppk_rezygnacja.isoformat(),
        "oswiadczenie": oswiadczenie,
        "oswiadczenie_data": None if oswiadczenie_data is None else oswiadczenie_data.isoformat(),
        "zarzad_inny_platnik": zarzad_inny_platnik,
        "dzielo_na_rzecz_pracodawcy": dzielo_na_rzecz_pracodawcy,
        "wymiar_etatu": wymiar_etatu,
        "zakres": sorted(zakres),
        "pit2_platnikow": pit2_platnikow,
        "wniosek_31c": wniosek_31c,
        "naleznosc_umowy": None if naleznosc_umowy is None else str(naleznosc_umowy),
        "naleznosc_nieokreslona": naleznosc_nieokreslona,
        "zwolnienie_fp": zwolnienie_fp,
        "zwolnienie_fp_data": None if zwolnienie_fp_data is None else zwolnienie_fp_data.isoformat(),
    }


#: Pola, których zmiana nie rusza złożonej DRA: daty obowiązywania (osobna zmiana okresu), uczestnictwo w PPK
#: oraz należność z umowy. Wpłaty PPK nie wchodzą do podstawy ani kwot DRA (III.B p28 zostaje puste, zob.
#: zus/kedu_platnika.py), a wpłaty zatwierdzonych list są zapisane na ich pozycjach i zmiana umowy ich nie
#: przelicza. Kwota należności i odpowiedź „nieokreślona” nie wchodzą do DRA ani do tytułu ubezpieczenia.
_POLA_POZA_DRA: frozenset[str] = frozenset(
    {"obowiazuje_od", "obowiazuje_do", "ppk", "ppk_rezygnacja", "naleznosc_umowy", "naleznosc_nieokreslona"}
)


#: Pola zwolnienia z FP i FGŚP. Ich zmiana nie wchodzi do `_zmienione_czesci`: od pierwszego miesiąca bez złożonej DRA
#: zwolnienie działa, a miesiące z DRA zostają bez zmian (`_uwagi_zmiany_zwolnienia_fp`).
_POLA_ZWOLNIENIA_FP: frozenset[str] = frozenset({"zwolnienie_fp", "zwolnienie_fp_data"})


def _bez_okresu(dane: dict[str, object]) -> dict[str, object]:
    """Stan umowy bez pól, których zmiana nie rusza DRA całego okresu: zmiana okresu, należności i zwolnienia FP
    to osobne zmiany dla DRA."""
    return {k: v for k, v in dane.items() if k not in _POLA_POZA_DRA and k not in _POLA_ZWOLNIENIA_FP}


def _miesiac_po(dzien: date) -> date:
    return date(dzien.year + dzien.month // 12, dzien.month % 12 + 1, 1)


def _zwolniony_fp(rodzaj: str | None, zdarzenie: date | None, urodzenie: date, miesiac: date) -> bool:
    """Czy zwolnienie z FP i FGŚP działa w `miesiac`. Wiersz sprzed poprawki z niezgodnym wiekiem nie daje
    zwolnienia: liczenie listy i tak go odrzuca (ValueError w `obliczenia.zwolnienie_fp_w_miesiacu`), a korekta nie zgaduje."""
    if rodzaj is None or zdarzenie is None:
        return False
    if not obliczenia.wiek_zgodny_z_zwolnieniem_fp(rodzaj, urodzenie, zdarzenie):
        return False
    return obliczenia.zwolnienie_fp_w_miesiacu(rodzaj, zdarzenie, urodzenie, miesiac)


def _miesiace_zmiany_zwolnienia_fp(pesel: str, stara: kartoteka.UmowaPlacowa, pola: _Pola) -> list[date]:
    """Pierwsze dni miesięcy w okresie umowy przed korektą albo po niej, w których zwolnienie z FP i FGŚP przed
    korektą i po niej daje inny wynik. Zwolnienie działa od miesiąca po zdarzeniu przez 12 albo 36 miesięcy, więc
    sprawdzamy miesiące od pierwszego po najwcześniejszym zdarzeniu do końca najpóźniejszego okresu."""
    zdarzenia = [d for d in (stara.zwolnienie_fp_data, pola.zwolnienie_fp_data) if d is not None]
    if not zdarzenia:
        return []
    urodzenie = kartoteka.data_urodzenia_z_pesel(pesel)
    okresy = ((stara.obowiazuje_od, stara.obowiazuje_do), (pola.od, pola.do))
    wynik: list[date] = []
    miesiac = _miesiac_po(min(zdarzenia))
    ostatni = date(max(zdarzenia).year + 4, 1, 1)
    while miesiac <= ostatni:
        przed = _zwolniony_fp(stara.zwolnienie_fp, stara.zwolnienie_fp_data, urodzenie, miesiac)
        po = _zwolniony_fp(pola.zwolnienie_fp, pola.zwolnienie_fp_data, urodzenie, miesiac)
        koniec = _miesiac_po(miesiac) - timedelta(days=1)
        if przed != po and any(_nachodzi(od, do, miesiac, koniec) for od, do in okresy):
            wynik.append(miesiac)
        miesiac = _miesiac_po(miesiac)
    return wynik


def _uwagi_zmiany_zwolnienia_fp(
    conn: sqlite3.Connection, umowa_id: int, pesel: str, stara: kartoteka.UmowaPlacowa, pola: _Pola
) -> list[str]:
    """Zwolnienie z FP i FGŚP działa od pierwszego miesiąca bez złożonej DRA. Miesiąc, za który DRA jest złożona,
    zostaje bez zmian: program go nie przelicza, więc wynik go wymienia i mówi o korekcie DRA. Zatwierdzona lista bez
    złożonej DRA też zostaje ze składkami zapisanymi przy niej, bo zatwierdzonej listy program nie zmienia. Robocza
    lista nie wchodzi tu: jej pozycja odmówi przy zatwierdzeniu, zanim trafi do DRA."""
    zatwierdzone = lista_plac.zatwierdzone_miesiace_umowy(conn, umowa_id)
    zlozone_dra: set[str] = set()
    bez_dra: set[str] = set()
    for miesiac in _miesiace_zmiany_zwolnienia_fp(pesel, stara, pola):
        klucz = miesiac.strftime("%Y-%m")
        for miesiac_zatwierdzonej, lista_id in zatwierdzone:
            if miesiac_zatwierdzonej != klucz:
                continue
            lista = lista_plac.odczytaj_liste(conn, lista_id)
            if lista is None:
                continue
            wyplata = lista.data_wyplaty.strftime("%Y-%m")
            if uslugi_zlozenia.czy_zlozono(conn, kanal=KANAL_DRA, rodzaj=RODZAJ_DRA, okres=wyplata):
                zlozone_dra.add(klucz)
            else:
                bez_dra.add(klucz)
    uwagi: list[str] = []
    if zlozone_dra:
        uwagi.append(
            "Zwolnienie z FP i FGŚP działa od pierwszego miesiąca bez złożonej DRA. Miesiące należności "
            f"{', '.join(sorted(zlozone_dra))} mają złożoną DRA za wypłatę, więc te miesiące zostają bez zmian. "
            "Korekta tych DRA jest poza zakresem programu."
        )
    if bez_dra:
        uwagi.append(
            f"Zatwierdzone listy za {', '.join(sorted(bez_dra))} nie mają jeszcze złożonej DRA, a zatwierdzonej "
            "listy program nie zmienia: ich składki zostają zapisane tak, jak były policzone. Korekta tych list "
            "jest poza zakresem programu."
        )
    return uwagi


def _uzupelnia_wymiar_1_1(
    stara: kartoteka.UmowaPlacowa,
    pola: _Pola,
    *,
    rodzaj: str,
    wynagradzany: bool,
    kup: str,
    pit2: bool,
    ppk: str,
    naleznosc: Decimal | None,
    nieokreslona: bool,
) -> bool:
    """Czy korekta tylko wpisuje brakujący wymiar 1/1 w umowie sprzed migracji 0104.

    Tak, gdy cała reszta umowy zostaje. Wtedy o dopuszczeniu decyduje złożona DRA, której III.B p3
    musi wykazywać 1/1 dla tej osoby (`_sprawdz_wymiar_w_zlozonej_dra`). Każda inna zmiana pola albo
    wymiar inny niż 1/1 wraca pod regułę DRA, bo wtedy zmieniłaby złożoną deklarację."""
    if stara.wymiar_etatu is not None or pola.wymiar_etatu != "1/1":
        return False
    return (
        stara.rodzaj == rodzaj
        and stara.obowiazuje_od == pola.od
        and stara.obowiazuje_do == pola.do
        and stara.wynagradzany == wynagradzany
        and stara.kod_tytulu == pola.kod
        and stara.kup == kup
        and stara.pit2 == pit2
        and stara.ppk == ppk
        and stara.ppk_rezygnacja == pola.ppk_rezygnacja
        and stara.oswiadczenie == pola.oswiadczenie
        and stara.oswiadczenie_data == pola.oswiadczenie_data
        and stara.zarzad_inny_platnik == pola.zarzad_inny_platnik
        and stara.zwolnienie_fp == pola.zwolnienie_fp
        and stara.zwolnienie_fp_data == pola.zwolnienie_fp_data
        and stara.naleznosc_umowy == naleznosc
        and stara.naleznosc_nieokreslona == nieokreslona
        and sorted(stara.zakres) == sorted(pola.zakres)
    )


def _wymiary_osoby_w_zlozonej_dra(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, *, pesel: str, kod: str | None
) -> list[tuple[int, int] | None]:
    """III.B p3 tej osoby z pliku DRA płatnika za `okres`, tylko gdy ten plik jest złożony: jego SHA-256
    jest w rejestrze złożeń bez odrzuconych. Brak takiego pliku to odmowa, bo wymiaru nie ma skąd wziąć."""
    sciezka = uslugi_zus.sciezka_pliku_platnika(cfg, okres)
    if not sciezka.is_file():
        raise _brak_zlozonego_pliku_dra(okres, sciezka)
    xml = sciezka.read_bytes()
    skrot = hashlib.sha256(xml).hexdigest()
    zlozone = {
        z.sha256_pliku
        for z in uslugi_zlozenia.lista(conn, kanal=KANAL_DRA, okres=okres)
        if z.sha256_pliku and z.status != STAN_ODRZUCONE
    }
    if skrot not in zlozone:
        raise _brak_zlozonego_pliku_dra(okres, sciezka)
    return kedu_platnika.wymiary_osoby_w_zapisanym_pliku(xml, pesel=pesel, kod_tytulu=kod)


def _brak_zlozonego_pliku_dra(okres: str, sciezka: Path) -> NieprawidloweDaneError:
    return NieprawidloweDaneError(
        f"Nie ma złożonego pliku DRA płatnika za {okres} ({sciezka.name}), więc nie ma z czego odczytać "
        "wymiaru etatu (III.B p3). Uzupełnienie wymiaru jest możliwe dopiero przy złożonej DRA z tym wymiarem.",
        kod="place.dra_wymiar_brak_pliku",
    )


def _sprawdz_wymiar_w_zlozonej_dra(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    przedzial: tuple[date, date | None],
    pesel: str,
    kod: str | None,
    umowa_id: int,
) -> None:
    """Uzupełnienie wymiaru NULL na 1/1 przechodzi, gdy każda złożona DRA za okres tej umowy wykazuje dla
    osoby III.B p3 1/1. Brak p3 tej osoby, inny wymiar albo brak złożonego pliku to odmowa: wymiar DRA
    zmienia się tylko korektą w ePłatniku, a program jej nie robi (korekta DRA jest poza zakresem).
    DRA bez listy tej umowy i bez bloku osoby niczego o wymiarze nie mówi, więc nie blokuje: inaczej osoba
    zostałaby bez wymiaru na stałe, bo bez niego nie powstanie żadna DRA z jej listą."""
    okresy, niosa_pozycje = _okresy_dra_umowy(conn, przedzial, umowa_id)
    for okres in okresy:
        wymiary = _wymiary_osoby_w_zlozonej_dra(cfg, conn, okres, pesel=pesel, kod=kod)
        if not wymiary and not niosa_pozycje:
            continue
        wykazane = [w for w in wymiary if w is not None]
        if not wykazane or len(wykazane) != len(wymiary):
            raise NieprawidloweDaneError(
                f"Złożona DRA za {okres} nie wykazuje wymiaru etatu (III.B p3) tej osoby dla tej umowy, "
                "więc wymiaru 1/1 nie da się uzupełnić. Korekta DRA jest w ePłatniku.",
                kod="place.dra_wymiar",
            )
        if wykazane != [(1, 1)]:
            wykazany = ", ".join(f"{licznik}/{mianownik}" for licznik, mianownik in wykazane)
            raise NieprawidloweDaneError(
                f"Złożona DRA za {okres} wykazuje dla tej osoby wymiar {wykazany} (III.B p3), a wpisujesz 1/1. "
                "Program nie zmienia złożonej deklaracji: korekta DRA idzie w ePłatniku.",
                kod="place.dra_wymiar",
            )


def opis_wymiaru(umowa: kartoteka.UmowaPlacowa) -> str:
    """Wymiar etatu na ekran. Umowa o pracę bez wymiaru (wiersz sprzed migracji 0104) dostaje wprost
    „uzupełnij wymiar”, a nie domyślne 1/1."""
    if umowa.rodzaj != "umowa_o_prace":
        return "—"
    if umowa.wymiar_etatu is None:
        return "uzupełnij wymiar"
    return umowa.wymiar_etatu


def _sprawdz_zawieszenie_umowy(conn: sqlite3.Connection, od: date, do: date | None) -> None:
    """Art. 22 ustawy Prawo przedsiębiorców: w zawieszeniu nie ma pracownika. Umowa o pracę,
    która nachodzi na zawieszenie, nie zostaje wpisana, bo DRA i składki za nią zniknęyby po cichu."""
    zawieszenie = uslugi_zawieszenie.nachodzace_na_okres(conn, od, do)
    if zawieszenie is None:
        return
    raise NieprawidloweDaneError(
        f"Umowa o pracę od {od.isoformat()} nachodzi na zawieszenie działalności "
        f"{uslugi_zawieszenie.opis_zakresu(zawieszenie)} (nr {zawieszenie.id}). Przedsiębiorca "
        "w zawieszeniu nie może zatrudniać pracownika (art. 22 ustawy Prawo przedsiębiorców). "
        "Wznów działalność (`podatki zawieszenie wznow`) albo wpisz umowę od dnia po wznowieniu."
    )


def _nowo_objete_dni(
    stary_od: date, stary_do: date | None, nowy_od: date, nowy_do: date | None
) -> list[tuple[date, date | None]]:
    """Części nowego okresu umowy, których stary okres nie obejmował: dni dopisane z przodu i z tyłu.
    Skrócenie nie daje żadnej części, więc przy zawieszeniu nie ma tu czego sprawdzać."""
    czesci: list[tuple[date, date | None]] = []
    koniec_przodu = stary_od - timedelta(days=1)
    if nowy_do is not None:
        koniec_przodu = min(koniec_przodu, nowy_do)
    if nowy_od <= koniec_przodu:
        czesci.append((nowy_od, koniec_przodu))
    if stary_do is not None:
        poczatek_tylu = max(nowy_od, stary_do + timedelta(days=1))
        if nowy_do is None or poczatek_tylu <= nowy_do:
            czesci.append((poczatek_tylu, nowy_do))
    return czesci


def zapisz_umowe_placowa(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    imie: str,
    nazwisko: str,
    pesel: str,
    rodzaj: str,
    obowiazuje_od_tekst: str,
    obowiazuje_do_tekst: str | None,
    wynagradzany: bool,
    kod_tytulu: str | None,
    kup: str,
    pit2: bool,
    ppk: str,
    dobrowolne_chorobowe: bool,
    oswiadczenie: str | None = None,
    oswiadczenie_data_tekst: str | None = None,
    zarzad_inny_platnik: bool | None = None,
    wymiar_etatu: str | None = None,
    pit2_platnikow: int = 1,
    wniosek_31c: bool = False,
    ppk_rezygnacja_tekst: str | None = None,
    dzielo_na_rzecz_pracodawcy: bool | None = None,
    naleznosc_umowy_tekst: str | None = None,
    naleznosc_nieokreslona: bool = False,
    zwolnienie_fp: str | None = None,
    zwolnienie_fp_data: str | None = None,
) -> int:
    """Wpisuje umowę osoby zgłaszanej przez płatnika i zwraca jej `id`.

    Osoba o tym PESEL-u jest dopisywana do kartoteki z rolą `pracownik`, gdy
    jeszcze jej nie ma; istniejąca osoba z inną rolą to odmowa, bo jej tytuł
    żyje w okresach ubezpieczenia. PESEL nie trafia do dziennika ani do
    komunikatów odmowy.
    """
    pola = _sprawdz_pola_umowy(
        cfg,
        pesel=pesel,
        rodzaj=rodzaj,
        obowiazuje_od_tekst=obowiazuje_od_tekst,
        obowiazuje_do_tekst=obowiazuje_do_tekst,
        wynagradzany=wynagradzany,
        kod_tytulu=kod_tytulu,
        kup=kup,
        ppk=ppk,
        dobrowolne_chorobowe=dobrowolne_chorobowe,
        oswiadczenie=oswiadczenie,
        oswiadczenie_data_tekst=oswiadczenie_data_tekst,
        zarzad_inny_platnik=zarzad_inny_platnik,
        dzielo_na_rzecz_pracodawcy=dzielo_na_rzecz_pracodawcy,
        wymiar_etatu_tekst=wymiar_etatu,
        ppk_rezygnacja_tekst=ppk_rezygnacja_tekst,
        zwolnienie_fp=zwolnienie_fp,
        zwolnienie_fp_data_tekst=zwolnienie_fp_data,
    )
    naleznosc, nieokreslona = _naleznosc_z_wejscia(rodzaj, naleznosc_umowy_tekst, naleznosc_nieokreslona)
    osoba = kartoteka.znajdz_osobe(conn, pola.pesel)
    if osoba is not None:
        _sprawdz_dzielo_u_pracodawcy(conn, osoba[0], rodzaj, pola.od, pola.do, pomin_id=None)
    if osoba is not None:
        if osoba[3] != "pracownik":
            raise NieprawidloweDaneError(
                f"Ten PESEL jest już w kartotece z rolą „{osoba[3]}”. Umowę płacową "
                "można wpisać tylko dla osoby z rolą „pracownik”.",
                kod="place.osoba",
            )
        _sprawdz_nakladanie(conn, osoba[0], rodzaj, pola.od, pola.do, pomin_id=None)
    _sprawdz_pit2_i_31c(pit2=pit2, pit2_platnikow=pit2_platnikow)
    _sprawdz_dra(conn, [(pola.od, pola.do)])
    if rodzaj == "umowa_o_prace":
        _sprawdz_zawieszenie_umowy(conn, pola.od, pola.do)

    with operacja(conn, kontekst), transakcja(conn):
        try:
            if osoba is None:
                ubezpieczony_id = podatki_ubezpieczenie.zapisz_ubezpieczonego(
                    conn, imie=imie, nazwisko=nazwisko, pesel=pola.pesel, rola="pracownik"
                )
            else:
                ubezpieczony_id = osoba[0]
            id_nowy = kartoteka.wstaw_umowe(
                conn,
                dzielo_na_rzecz_pracodawcy=pola.dzielo_na_rzecz_pracodawcy,
                zwolnienie_fp=pola.zwolnienie_fp,
                zwolnienie_fp_data=pola.zwolnienie_fp_data,
                ubezpieczony_id=ubezpieczony_id,
                rodzaj=rodzaj,
                od=pola.od,
                do=pola.do,
                wynagradzany=wynagradzany,
                kod_tytulu=pola.kod,
                kup=kup,
                pit2=pit2,
                ppk=ppk,
                ppk_rezygnacja=pola.ppk_rezygnacja,
                oswiadczenie=pola.oswiadczenie,
                oswiadczenie_data=pola.oswiadczenie_data,
                zarzad_inny_platnik=pola.zarzad_inny_platnik,
                wymiar_etatu=pola.wymiar_etatu,
                zakres=pola.zakres,
                pit2_platnikow=pit2_platnikow,
                wniosek_31c=wniosek_31c,
                naleznosc_umowy=naleznosc,
                naleznosc_nieokreslona=nieokreslona,
            )
        except sqlite3.IntegrityError as blad:
            raise NieprawidloweDaneError(f"Baza odrzuciła umowę: {blad}", kod="place.baza") from blad
        dziennik.zapisz(
            conn,
            operacja="umowa_placowa_zapisana",
            encja="umowa_placowa",
            encja_id=id_nowy,
            dane_po=_slownik_umowy(
                ubezpieczony_id=ubezpieczony_id,
                dzielo_na_rzecz_pracodawcy=pola.dzielo_na_rzecz_pracodawcy,
                rodzaj=rodzaj,
                od=pola.od,
                do=pola.do,
                wynagradzany=wynagradzany,
                kod=pola.kod,
                kup=kup,
                pit2=pit2,
                ppk=ppk,
                ppk_rezygnacja=pola.ppk_rezygnacja,
                oswiadczenie=pola.oswiadczenie,
                oswiadczenie_data=pola.oswiadczenie_data,
                zarzad_inny_platnik=pola.zarzad_inny_platnik,
                wymiar_etatu=pola.wymiar_etatu,
                zakres=pola.zakres,
                pit2_platnikow=pit2_platnikow,
                wniosek_31c=wniosek_31c,
                naleznosc_umowy=naleznosc,
                naleznosc_nieokreslona=nieokreslona,
                zwolnienie_fp=pola.zwolnienie_fp,
                zwolnienie_fp_data=pola.zwolnienie_fp_data,
            ),
        )
        return id_nowy


@dataclass(frozen=True)
class WynikKorektyUmowy:
    """Korekta umowy zapisana. `uwagi` wymieniają miesiące, których zmiana zwolnienia z FP i FGŚP nie dotknęła,
    bo złożona DRA albo zatwierdzona lista je niesie. Okno, strona i CLI pokazują je tak samo."""

    uwagi: tuple[str, ...] = ()


def skoryguj_umowe_placowa(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    umowa_id: int,
    rodzaj: str,
    obowiazuje_od_tekst: str,
    obowiazuje_do_tekst: str | None,
    wynagradzany: bool,
    kod_tytulu: str | None,
    kup: str,
    pit2: bool,
    ppk: str,
    dobrowolne_chorobowe: bool,
    oswiadczenie: str | None = None,
    oswiadczenie_data_tekst: str | None = None,
    zarzad_inny_platnik: bool | None = None,
    wymiar_etatu: str | None = None,
    pit2_platnikow: int,
    wniosek_31c: bool,
    ppk_rezygnacja_tekst: str | None = None,
    dzielo_na_rzecz_pracodawcy: bool | None = None,
    naleznosc_umowy_tekst: str | None = None,
    naleznosc_nieokreslona: bool = False,
    zwolnienie_fp: str | None = None,
    zwolnienie_fp_data: str | None = None,
) -> WynikKorektyUmowy:
    """Korekta umowy: wszystkie pola poza osobą, z tymi samymi odmowami co przy zapisie.
    Zmiana, która dotyka okresu rozliczonego w DRA, jest odmową z nazwanym okresem.
    Zawieszenie (art. 22 ustawy Prawo przedsiębiorców) blokuje tylko dni, które umowa o pracę dopiero
    obejmuje, a przy zmianie rodzaju na umowę o pracę cały okres."""
    stara = kartoteka.pobierz_umowe(conn, umowa_id)
    if stara is None:
        raise NieprawidloweDaneError(f"Nie ma umowy nr {umowa_id}.", kod="place.umowa")
    if zwolnienie_fp is not None and zwolnienie_fp != stara.zwolnienie_fp and not (zwolnienie_fp_data or "").strip():
        # Data zdarzenia należy do rodzaju zwolnienia (powrót z urlopu, zawarcie umowy z PUP): przy zmianie rodzaju
        # starej daty program nie przenosi, bo wskazywałaby inne zdarzenie.
        raise NieprawidloweDaneError(
            "Zmiana rodzaju zwolnienia z FP i FGŚP wymaga nowej daty zdarzenia: powrotu z urlopu albo zawarcia "
            "umowy z PUP, zależnie od rodzaju. Program nie przenosi starej daty na inny rodzaj.",
            kod="place.zwolnienie_fp",
        )
    pesel = kartoteka.pesel_osoby(conn, stara.ubezpieczony_id)
    pola = _sprawdz_pola_umowy(
        cfg,
        pesel=pesel,
        rodzaj=rodzaj,
        obowiazuje_od_tekst=obowiazuje_od_tekst,
        obowiazuje_do_tekst=obowiazuje_do_tekst,
        wynagradzany=wynagradzany,
        kod_tytulu=kod_tytulu,
        kup=kup,
        ppk=ppk,
        dobrowolne_chorobowe=dobrowolne_chorobowe,
        oswiadczenie=oswiadczenie,
        oswiadczenie_data_tekst=oswiadczenie_data_tekst,
        zarzad_inny_platnik=zarzad_inny_platnik,
        dzielo_na_rzecz_pracodawcy=dzielo_na_rzecz_pracodawcy,
        wymiar_etatu_tekst=wymiar_etatu,
        ppk_rezygnacja_tekst=ppk_rezygnacja_tekst,
        zwolnienie_fp=zwolnienie_fp,
        zwolnienie_fp_data_tekst=zwolnienie_fp_data,
    )
    brak_kwoty = naleznosc_umowy_tekst is None or not naleznosc_umowy_tekst.strip()
    if brak_kwoty and not naleznosc_nieokreslona and rodzaj in obliczenia.RODZAJE_RYCZALTU_ZLECEN:
        # Brak wartości w korekcie, także pusty tekst, zostawia zapisaną należność. Wyczyścić ją można
        # odpowiedzią „nieokreślona”; zmiana rodzaju na inny niż zlecenie, dzieło albo powołanie kasuje ją bez pytania.
        naleznosc_umowy_tekst = None if stara.naleznosc_umowy is None else str(stara.naleznosc_umowy)
        naleznosc_nieokreslona = stara.naleznosc_nieokreslona
    naleznosc, nieokreslona = _naleznosc_z_wejscia(rodzaj, naleznosc_umowy_tekst, naleznosc_nieokreslona)
    _sprawdz_nakladanie(conn, stara.ubezpieczony_id, rodzaj, pola.od, pola.do, pomin_id=umowa_id)
    _sprawdz_pit2_i_31c(pit2=pit2, pit2_platnikow=pit2_platnikow)
    _sprawdz_dzielo_u_pracodawcy(conn, stara.ubezpieczony_id, rodzaj, pola.od, pola.do, pomin_id=umowa_id)
    if rodzaj == "umowa_o_prace":
        nowe_dni = (
            _nowo_objete_dni(stara.obowiazuje_od, stara.obowiazuje_do, pola.od, pola.do)
            if stara.rodzaj == "umowa_o_prace"
            else [(pola.od, pola.do)]
        )
        for czesc_od, czesc_do in nowe_dni:
            _sprawdz_zawieszenie_umowy(conn, czesc_od, czesc_do)
    dane_przed = _slownik_umowy(
        ubezpieczony_id=stara.ubezpieczony_id,
        dzielo_na_rzecz_pracodawcy=stara.dzielo_na_rzecz_pracodawcy,
        rodzaj=stara.rodzaj,
        od=stara.obowiazuje_od,
        do=stara.obowiazuje_do,
        wynagradzany=stara.wynagradzany,
        kod=stara.kod_tytulu,
        kup=stara.kup,
        pit2=stara.pit2,
        ppk=stara.ppk,
        ppk_rezygnacja=stara.ppk_rezygnacja,
        oswiadczenie=stara.oswiadczenie,
        oswiadczenie_data=stara.oswiadczenie_data,
        zarzad_inny_platnik=stara.zarzad_inny_platnik,
        wymiar_etatu=stara.wymiar_etatu,
        zakres=stara.zakres,
        pit2_platnikow=stara.pit2_platnikow,
        wniosek_31c=stara.wniosek_31c,
        naleznosc_umowy=stara.naleznosc_umowy,
        naleznosc_nieokreslona=stara.naleznosc_nieokreslona,
        zwolnienie_fp=stara.zwolnienie_fp,
        zwolnienie_fp_data=stara.zwolnienie_fp_data,
    )
    dane_po = _slownik_umowy(
        ubezpieczony_id=stara.ubezpieczony_id,
        dzielo_na_rzecz_pracodawcy=pola.dzielo_na_rzecz_pracodawcy,
        rodzaj=rodzaj,
        od=pola.od,
        do=pola.do,
        wynagradzany=wynagradzany,
        kod=pola.kod,
        kup=kup,
        pit2=pit2,
        ppk=ppk,
        ppk_rezygnacja=pola.ppk_rezygnacja,
        oswiadczenie=pola.oswiadczenie,
        oswiadczenie_data=pola.oswiadczenie_data,
        zarzad_inny_platnik=pola.zarzad_inny_platnik,
        wymiar_etatu=pola.wymiar_etatu,
        zakres=pola.zakres,
        pit2_platnikow=pit2_platnikow,
        wniosek_31c=wniosek_31c,
        naleznosc_umowy=naleznosc,
        naleznosc_nieokreslona=nieokreslona,
        zwolnienie_fp=pola.zwolnienie_fp,
        zwolnienie_fp_data=pola.zwolnienie_fp_data,
    )
    uwagi_zwolnienia: tuple[str, ...] = ()
    if _uzupelnia_wymiar_1_1(
        stara,
        pola,
        rodzaj=rodzaj,
        wynagradzany=wynagradzany,
        kup=kup,
        pit2=pit2,
        ppk=ppk,
        naleznosc=naleznosc,
        nieokreslona=nieokreslona,
    ):
        _sprawdz_wymiar_w_zlozonej_dra(
            cfg,
            conn,
            przedzial=(stara.obowiazuje_od, stara.obowiazuje_do),
            pesel=pesel,
            kod=pola.kod,
            umowa_id=stara.id,
        )
    else:
        zmiana_pol = _bez_okresu(dane_przed) != _bez_okresu(dane_po)
        czesci = _zmienione_czesci(
            (stara.obowiazuje_od, stara.obowiazuje_do), (pola.od, pola.do), zmiana_pol=zmiana_pol
        )
        _sprawdz_dra(conn, czesci)
        if not zmiana_pol and any(dane_przed[k] != dane_po[k] for k in _POLA_ZWOLNIENIA_FP):
            uwagi_zwolnienia = tuple(_uwagi_zmiany_zwolnienia_fp(conn, umowa_id, pesel, stara, pola))
    _sprawdz_zatwierdzone_poza_okresem(
        conn, umowa_id, (stara.obowiazuje_od, stara.obowiazuje_do), pola.od, pola.do
    )

    with operacja(conn, kontekst), transakcja(conn):
        try:
            kartoteka.aktualizuj_umowe(
                conn,
                umowa_id,
                dzielo_na_rzecz_pracodawcy=pola.dzielo_na_rzecz_pracodawcy,
                zwolnienie_fp=pola.zwolnienie_fp,
                zwolnienie_fp_data=pola.zwolnienie_fp_data,
                rodzaj=rodzaj,
                od=pola.od,
                do=pola.do,
                wynagradzany=wynagradzany,
                kod_tytulu=pola.kod,
                kup=kup,
                pit2=pit2,
                ppk=ppk,
                ppk_rezygnacja=pola.ppk_rezygnacja,
                oswiadczenie=pola.oswiadczenie,
                oswiadczenie_data=pola.oswiadczenie_data,
                zarzad_inny_platnik=pola.zarzad_inny_platnik,
                wymiar_etatu=pola.wymiar_etatu,
                zakres=pola.zakres,
                pit2_platnikow=pit2_platnikow,
                wniosek_31c=wniosek_31c,
                naleznosc_umowy=naleznosc,
                naleznosc_nieokreslona=nieokreslona,
            )
        except sqlite3.IntegrityError as blad:
            raise NieprawidloweDaneError(f"Baza odrzuciła korektę: {blad}", kod="place.baza") from blad
        dziennik.zapisz(
            conn,
            operacja="umowa_placowa_skorygowana",
            encja="umowa_placowa",
            encja_id=umowa_id,
            dane_przed=dane_przed,
            dane_po=dane_po,
        )
    return WynikKorektyUmowy(uwagi=uwagi_zwolnienia)


def zakoncz_umowe_placowa(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    umowa_id: int,
    obowiazuje_do_tekst: str,
) -> None:
    """Zamyka otwartą umowę datą końca. Koniec przesuwa skutki w czasie, więc tak
    samo jak korekta jest odmową, gdy dotyka okresu rozliczonego w DRA. Zmienić
    zakończoną umowę można przez korektę."""
    umowa = kartoteka.pobierz_umowe(conn, umowa_id)
    if umowa is None:
        raise NieprawidloweDaneError(f"Nie ma umowy nr {umowa_id}.", kod="place.umowa")
    if umowa.obowiazuje_do is not None:
        raise NieprawidloweDaneError(
            f"Umowa nr {umowa_id} jest już zakończona ({umowa.obowiazuje_do.isoformat()}). "
            "Datę zmienia korekta.",
            kod="place.umowa",
        )
    do = _data(obowiazuje_do_tekst, "Obowiązuje do")
    if do < umowa.obowiazuje_od:
        raise NieprawidloweDaneError(
            "Data końca umowy jest wcześniejsza niż jej początek.", kod="place.okres"
        )
    _sprawdz_dra(conn, _odejmij((umowa.obowiazuje_od, None), (umowa.obowiazuje_od, do)))
    _sprawdz_zatwierdzone_poza_okresem(conn, umowa_id, (umowa.obowiazuje_od, None), umowa.obowiazuje_od, do)
    with operacja(conn, kontekst), transakcja(conn):
        kartoteka.zakoncz_umowe(conn, umowa_id, do)
        dziennik.zapisz(
            conn,
            operacja="umowa_placowa_zakonczona",
            encja="umowa_placowa",
            encja_id=umowa_id,
            dane_przed={"obowiazuje_do": None},
            dane_po={"obowiazuje_do": do.isoformat()},
        )


def _sprawdz_stope(
    *,
    obowiazuje_od_tekst: str,
    obowiazuje_do_tekst: str | None,
    stopa_tekst: str,
    podstawa: str,
) -> tuple[date, date | None, str]:
    od = _data(obowiazuje_od_tekst, "Obowiązuje od")
    stopa = kartoteka.normalizuj_stope(
        stopa_tekst,
        najmniejsza=rejestr_regul.wartosc(rejestr_regul.ZUS_STOPA_WYPADKOWA_MIN, od) * 100,
        najwieksza=rejestr_regul.wartosc(rejestr_regul.ZUS_STOPA_WYPADKOWA_MAX, od) * 100,
    )
    if not podstawa.strip():
        raise NieprawidloweDaneError(
            "Podaj źródło stopy (" + PODPOWIEDZ_ZRODLA_STOPY + "). Stopa bez źródła "
            "nie trafia do programu.",
            kod="place.stopa",
        )
    do = _data_do(obowiazuje_do_tekst, "Obowiązuje do")
    if do is not None and do < od:
        raise NieprawidloweDaneError(
            "Data końca stopy jest wcześniejsza niż jej początek.", kod="place.okres"
        )
    return od, do, stopa


def zapisz_stope_wypadkowa(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    obowiazuje_od_tekst: str,
    obowiazuje_do_tekst: str | None,
    stopa_tekst: str,
    podstawa: str,
) -> int:
    """Wpisuje stopę wypadkowę płatnika z okresem i źródłem. Nakładanie okresów
    odrzuca wyzwalacz bazy, a czytelny komunikat dostaje wołający."""
    od, do, stopa = _sprawdz_stope(
        obowiazuje_od_tekst=obowiazuje_od_tekst,
        obowiazuje_do_tekst=obowiazuje_do_tekst,
        stopa_tekst=stopa_tekst,
        podstawa=podstawa,
    )
    _sprawdz_dra(conn, [(od, do)])
    with operacja(conn, kontekst), transakcja(conn):
        try:
            id_nowy = kartoteka.wstaw_stope(conn, od=od, do=do, stopa=stopa, podstawa=podstawa)
        except sqlite3.IntegrityError as blad:
            raise NieprawidloweDaneError(f"Baza odrzuciła stopę: {blad}", kod="place.stopa") from blad
        dziennik.zapisz(
            conn,
            operacja="stopa_wypadkowa_zapisana",
            encja="stopa_wypadkowa_platnika",
            encja_id=id_nowy,
            dane_po={
                "obowiazuje_od": od.isoformat(),
                "obowiazuje_do": None if do is None else do.isoformat(),
                "stopa": stopa,
                "podstawa": podstawa.strip(),
            },
        )
        return id_nowy


#: Tekst z formularza („nie”, „emerytura”, „renta”) na znak kodu tytułu (zał. nr 24 cz. I pkt 2).
_PRAWO_EMERYTURY_Z_FORMULARZA = {"nie": "0", "emerytura": "1", "renta": "2"}


def zapisz_status_osoby(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    pesel_tekst: str,
    prawo_emerytury_renty: str,
    stopien_tekst: str,
    od_dnia_tekst: str,
) -> None:
    """Karta osoby: prawo do emerytury lub renty i stopień niepełnosprawności. Status obowiązuje od pierwszego dnia
    miesiąca (jeden kod tytułu na miesiąc w DRA) i nie zmienia zatwierdzonych list tej osoby. Te dwa pola idą do
    piątego i szóstego znaku kodu tytułu w DRA i RCA. Osoba musi już być w kartotece (ma umowę),
    a stopnia nie wolno zgadywać: bez orzeczenia wpisuje się 0."""
    pesel = kartoteka.sprawdz_pesel(pesel_tekst)
    znak_prawa = _PRAWO_EMERYTURY_Z_FORMULARZA.get(prawo_emerytury_renty.strip().lower())
    if znak_prawa is None:
        raise NieprawidloweDaneError(
            "Prawo do emerytury lub renty: nie, emerytura albo renta.", kod="place.status"
        )
    stopien = stopien_tekst.strip()
    if stopien not in kartoteka.STOPNIE_NIEPELNOSPRAWNOSCI:
        raise NieprawidloweDaneError(
            "Stopień niepełnosprawności: 0 (bez orzeczenia), 1 (lekki), 2 (umiarkowany), "
            "3 (znaczny) albo 4 (orzeczenie do 16. roku życia).",
            kod="place.status",
        )
    osoba = kartoteka.znajdz_osobe(conn, pesel)
    if osoba is None:
        raise NieprawidloweDaneError(
            "Nie ma takiej osoby w kartotece. Najpierw dodaj jej umowę płacową.", kod="place.osoba"
        )
    if not od_dnia_tekst.strip():
        raise NieprawidloweDaneError(
            "Podaj datę, od której status obowiązuje (RRRR-MM-DD, pierwszy dzień miesiąca). "
            "Program nie wpisuje daty domyślnej.",
            kod="place.status",
        )
    od_dnia = _data(od_dnia_tekst, "Status obowiązuje od")
    if od_dnia.day != 1:
        raise NieprawidloweDaneError(
            f"Status obowiązuje od pierwszego dnia miesiąca, a podano {od_dnia.isoformat()}: kod tytułu w DRA jest "
            "jeden na miesiąc. Wpisz 1. dzień miesiąca, od którego status obowiązuje.",
            kod="place.status",
        )
    ubezpieczony_id, imie, nazwisko, _ = osoba
    zatwierdzone = lista_plac.zatwierdzone_miesiace_osoby_od(
        conn, ubezpieczony_id, od_dnia.strftime("%Y-%m"), tylko_umowy_o_prace=False
    )
    if zatwierdzone:
        raise NieprawidloweDaneError(
            f"Zatwierdzona lista za {zatwierdzone[0]} ma pozycję tej osoby policzoną ze starym statusem. Status od "
            f"{od_dnia.isoformat()} nie zmieni tej listy ani jej DRA, a program ich nie koryguje. Ustaw status od miesiąca "
            f"następnego po ostatniej zatwierdzonej liście (za {zatwierdzone[-1]}).",
            kod="place.status",
        )
    with operacja(conn, kontekst), transakcja(conn):
        przed = kartoteka.status_osoby(conn, ubezpieczony_id, od_dnia.strftime("%Y-%m"))
        kartoteka.ustaw_status_osoby(
            conn, ubezpieczony_id, prawo=znak_prawa, stopien=stopien, od_dnia=od_dnia
        )
        dziennik.zapisz(
            conn,
            operacja="status_osoby_zapisany",
            encja="ubezpieczony",
            encja_id=ubezpieczony_id,
            dane_przed={"prawo_emerytury_renty": przed[0], "stopien_niepelnosprawnosci": przed[1]},
            dane_po={
                "osoba": f"{imie} {nazwisko}",
                "od_dnia": od_dnia.isoformat(),
                "prawo_emerytury_renty": znak_prawa,
                "stopien_niepelnosprawnosci": stopien,
            },
        )


#: Kolumny danych zgłoszenia, które wracają do dziennika zdarzeń. Adresów dziennik nie niesie: to dane osobowe,
#: a zgłoszenie ich potrzebuje, nie historia zmian.
_KOLUMNY_W_DZIENNIKU: tuple[str, ...] = ("nazwisko_rodowe", "obywatelstwo", "kod_zawodu", "kod_oddzialu_nfz")

_ETYKIETY_ADRESU: dict[str, str] = {
    "kod": "kod pocztowy",
    "miejscowosc": "miejscowość",
    "gmina": "gmina",
    "ulica": "ulica",
    "dom": "numer domu",
    "lokal": "numer lokalu",
    "telefon": "telefon",
}
#: Najwięcej znaków pola adresu w t_ADZMAP, t_ADKRAP i t_ADKB (kedu_5_7.xsd).
_NAJWIECEJ_ZNAKOW_ADRESU: dict[str, int] = {
    "miejscowosc": 26,
    "gmina": 26,
    "ulica": 30,
    "dom": 7,
    "lokal": 7,
    "telefon": 12,
}
#: Pola, bez których adres nie jest adresem. Ulica nie jest wymagana, bo miejscowość może nie mieć ulic.
_WYMAGANE_W_ADRESIE: tuple[str, ...] = ("kod", "miejscowosc", "dom")


def _cyfry(nazwa: str, wartosc: str, ile: int) -> str:
    """Kod z samych cyfr o stałej długości (kod zawodu, kod oddziału NFZ). Program sprawdza tylko format."""
    tekst = wartosc.strip()
    if not tekst:
        raise NieprawidloweDaneError(
            f"Brak: {nazwa}. Uzupełnij poleceniem `place osoba dane`.", kod="place.dane_osoby"
        )
    if not re.fullmatch(rf"\d{{{ile}}}", tekst):
        raise NieprawidloweDaneError(f"{nazwa}: {ile} cyfr.", kod="place.dane_osoby")
    return tekst


#: Kody oddziałów wojewódzkich NFZ wpisywane w ZUA VII p2 i ZZA VI p2 (01R–16R). Kod spoza listy to odmowa;
#: to samo ograniczenie ma CHECK kolumny `ubezpieczony.kod_oddzialu_nfz` (migracja 0369).
KODY_ODDZIALOW_NFZ: tuple[str, ...] = tuple(f"{numer:02d}R" for numer in range(1, 17))


def _kod_oddzialu_nfz(wartosc: str) -> str:
    tekst = wartosc.strip()
    if not tekst:
        raise NieprawidloweDaneError(
            "Brak: Kod oddziału NFZ. Uzupełnij poleceniem `place osoba dane`.", kod="place.dane_osoby"
        )
    if tekst not in KODY_ODDZIALOW_NFZ:
        raise NieprawidloweDaneError(
            f"Kod oddziału NFZ {tekst!r} nie jest kodem oddziału: podaj jeden z 01R–16R, np. 07R dla mazowieckiego.",
            kod="place.dane_osoby",
        )
    return tekst


def _pole_adresu(etykieta: str, klucz: str, wartosc: str) -> str:
    """Jedno niepuste pole adresu: format i długość. Kod pocztowy 00-001 zapisuje się jako 00001, bo tak
    wymaga schemat (`\\d{5}`)."""
    nazwa = f"{etykieta}, {_ETYKIETY_ADRESU[klucz]}"
    if klucz == "kod":
        normalny = wartosc.replace("-", "") if re.fullmatch(r"\d{2}-\d{3}", wartosc) else wartosc
        if not re.fullmatch(r"\d{5}", normalny):
            raise NieprawidloweDaneError(f"{nazwa}: 5 cyfr, np. 00-001.", kod="place.dane_osoby")
        return normalny
    najwiecej = _NAJWIECEJ_ZNAKOW_ADRESU[klucz]
    if len(wartosc) > najwiecej:
        raise NieprawidloweDaneError(f"{nazwa}: najwyżej {najwiecej} znaków.", kod="place.dane_osoby")
    if klucz == "telefon" and not re.fullmatch(r"[0-9+ -]+", wartosc):
        raise NieprawidloweDaneError(f"{nazwa}: tylko cyfry, spacje, „+” i „-”.", kod="place.dane_osoby")
    return wartosc


def _adres_do_kolumn(
    etykieta: str, prefiks: str, pola: dict[str, str], *, wymagany: bool
) -> dict[str, str | None]:
    """Kolumny adresu z pól formularza. Adres zamieszkania albo do korespondencji bez żadnego pola znaczy to samo
    co na formularzu: adres jest taki jak zameldowania, więc wszystkie jego kolumny zostają puste."""
    surowe = {klucz: wartosc.strip() for klucz, wartosc in pola.items()}
    if not wymagany and not any(surowe.values()):
        return {f"{prefiks}_{klucz}": None for klucz in surowe}
    kolumny: dict[str, str | None] = {}
    for klucz, wartosc in surowe.items():
        kolumna = f"{prefiks}_{klucz}"
        if wartosc:
            kolumny[kolumna] = _pole_adresu(etykieta, klucz, wartosc)
        elif klucz in _WYMAGANE_W_ADRESIE:
            raise NieprawidloweDaneError(
                f"Brak: {etykieta}, {_ETYKIETY_ADRESU[klucz]}. Uzupełnij poleceniem `place osoba dane`.",
                kod="place.dane_osoby",
            )
        else:
            kolumny[kolumna] = None
    return kolumny


def zapisz_dane_zgloszenia_osoby(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    pesel_tekst: str,
    nazwisko_rodowe: str | None = None,
    obywatelstwo: str | None = None,
    kod_zawodu: str | None = None,
    kod_oddzialu_nfz: str | None = None,
    zameldowanie_kod: str | None = None,
    zameldowanie_miejscowosc: str | None = None,
    zameldowanie_gmina: str | None = None,
    zameldowanie_ulica: str | None = None,
    zameldowanie_dom: str | None = None,
    zameldowanie_lokal: str | None = None,
    zameldowanie_telefon: str | None = None,
    zamieszkanie_kod: str | None = None,
    zamieszkanie_miejscowosc: str | None = None,
    zamieszkanie_gmina: str | None = None,
    zamieszkanie_ulica: str | None = None,
    zamieszkanie_dom: str | None = None,
    zamieszkanie_lokal: str | None = None,
    zamieszkanie_telefon: str | None = None,
    korespondencja_kod: str | None = None,
    korespondencja_miejscowosc: str | None = None,
    korespondencja_ulica: str | None = None,
    korespondencja_dom: str | None = None,
    korespondencja_lokal: str | None = None,
    korespondencja_telefon: str | None = None,
) -> None:
    """Karta osoby: dane do bloków zgłoszenia ZUA i ZZA (art. 36 ust. 10 u.s.u.s.): nazwisko rodowe i obywatelstwo
    (blok IV), kod wykonywanego zawodu, kod oddziału NFZ i adresy. Program ich nie zgaduje i nie podstawia z innego
    pola: wpisuje je człowiek, a osoba musi już być w kartotece. Płeć do bloku IV program czyta z PESEL-u.
    Pole podane zastępuje zapisaną wartość, pole pominięte (None) zostaje z kartoteki, a pusty tekst jest jawnym
    wyczyszczeniem. Okno i strona wczytują zapisane dane przed zmianą (`dane_zgloszenia_osoby_stan`), więc ich
    pusty formularz nie kasuje danych, a CLI zostawia pola, których nie poda."""
    pesel = kartoteka.sprawdz_pesel(pesel_tekst)
    osoba = kartoteka.znajdz_osobe(conn, pesel)
    if osoba is None:
        raise NieprawidloweDaneError(
            "Nie ma takiej osoby w kartotece. Najpierw dodaj ją: umowę płacą albo okres właściciela "
            "w profilu ubezpieczonego.",
            kod="place.osoba",
        )
    ubezpieczony_id, imie, nazwisko, _ = osoba
    przed = kartoteka.dane_zgloszenia_osoby(conn, ubezpieczony_id)

    def zadane(wartosc: str | None, kolumna: str) -> str:
        if wartosc is None:
            return przed[kolumna] or ""
        return wartosc.strip()

    def pola_adresu(prefiks: str, podane: dict[str, str | None]) -> dict[str, str]:
        return {klucz: zadane(wartosc, f"{prefiks}_{klucz}") for klucz, wartosc in podane.items()}

    nazwisko_rodowe_w = zadane(nazwisko_rodowe, "nazwisko_rodowe")
    obywatelstwo_w = zadane(obywatelstwo, "obywatelstwo")
    if not 1 <= len(nazwisko_rodowe_w) <= 31:
        raise NieprawidloweDaneError("Nazwisko rodowe: od 1 do 31 znaków.", kod="place.dane_osoby")
    if not 1 <= len(obywatelstwo_w) <= 22:
        raise NieprawidloweDaneError("Obywatelstwo: od 1 do 22 znaków.", kod="place.dane_osoby")
    kolumny: dict[str, str | None] = {
        "nazwisko_rodowe": nazwisko_rodowe_w,
        "obywatelstwo": obywatelstwo_w,
        "kod_zawodu": _cyfry("Kod wykonywanego zawodu", zadane(kod_zawodu, "kod_zawodu"), 6),
        "kod_oddzialu_nfz": _kod_oddzialu_nfz(zadane(kod_oddzialu_nfz, "kod_oddzialu_nfz")),
    }
    kolumny |= _adres_do_kolumn(
        "adres zameldowania", "zameldowanie",
        pola_adresu("zameldowanie", {
            "kod": zameldowanie_kod, "miejscowosc": zameldowanie_miejscowosc, "gmina": zameldowanie_gmina,
            "ulica": zameldowanie_ulica, "dom": zameldowanie_dom, "lokal": zameldowanie_lokal,
            "telefon": zameldowanie_telefon,
        }),
        wymagany=True,
    )
    kolumny |= _adres_do_kolumn(
        "adres zamieszkania", "zamieszkanie",
        pola_adresu("zamieszkanie", {
            "kod": zamieszkanie_kod, "miejscowosc": zamieszkanie_miejscowosc, "gmina": zamieszkanie_gmina,
            "ulica": zamieszkanie_ulica, "dom": zamieszkanie_dom, "lokal": zamieszkanie_lokal,
            "telefon": zamieszkanie_telefon,
        }),
        wymagany=False,
    )
    kolumny |= _adres_do_kolumn(
        "adres do korespondencji", "korespondencja",
        pola_adresu("korespondencja", {
            "kod": korespondencja_kod, "miejscowosc": korespondencja_miejscowosc,
            "ulica": korespondencja_ulica, "dom": korespondencja_dom, "lokal": korespondencja_lokal,
            "telefon": korespondencja_telefon,
        }),
        wymagany=False,
    )
    with operacja(conn, kontekst), transakcja(conn):
        kartoteka.ustaw_dane_zgloszenia_osoby(conn, ubezpieczony_id, kolumny)
        dziennik.zapisz(
            conn,
            operacja="dane_zgloszenia_osoby_zapisane",
            encja="ubezpieczony",
            encja_id=ubezpieczony_id,
            dane_przed={k: przed[k] for k in _KOLUMNY_W_DZIENNIKU},
            dane_po={"osoba": f"{imie} {nazwisko}", **{k: kolumny[k] for k in _KOLUMNY_W_DZIENNIKU}},
        )


def dane_zgloszenia_osoby_stan(conn: sqlite3.Connection, *, pesel_tekst: str) -> dict[str, str]:
    """Zapisane dane do zgłoszenia osoby jako teksty do formularza (kolumny bez PESEL-u). Brak wartości to pusty tekst.
    Okno i strona wczytują je przed zmianą, żeby pusty formularz nie skasował zapisanych adresów."""
    pesel = kartoteka.sprawdz_pesel(pesel_tekst)
    osoba = kartoteka.znajdz_osobe(conn, pesel)
    if osoba is None:
        raise NieprawidloweDaneError("Nie ma takiej osoby w kartotece.", kod="place.osoba")
    return {klucz: "" if wartosc is None else str(wartosc)
            for klucz, wartosc in kartoteka.dane_zgloszenia_osoby(conn, osoba[0]).items()}


def _liczba_calkowita(tekst: str | None, pole: str) -> int | None:
    if tekst is None or not tekst.strip():
        return None
    if not tekst.strip().isdigit():
        raise NieprawidloweDaneError(f"{pole}: „{tekst}” nie jest liczbą całkowitą.", kod="place.zwolnienie")
    return int(tekst.strip())


def ustaw_zwolnienie_art21(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    umowa_id: int,
    rodzaj: str | None,
    data_tekst: str | None = None,
    rok_od_tekst: str | None = None,
    dzieci_tekst: str | None = None,
    skasuj: bool = False,
) -> None:
    """Zwolnienie z art. 21 ust. 1 pkt 152–154 w umowie, na podstawie oświadczenia pracownika
    (art. 31a ust. 1 ustawy o PIT). Kasowanie to `rodzaj` None z `skasuj` i bez danych; bez `skasuj`
    brak rodzaju to odmowa, a nie cichy skutek. Pkt 152: `rok_od_tekst` to
    pierwszy z czterech lat (rok przeniesienia miejsca zamieszkania albo rok następny). Pkt 153:
    `dzieci_tekst` to liczba dzieci, co najmniej czworo. Pkt 154 nie ma dodatkowych danych: wiek
    bierze program z PESEL, a podleganie ubezpieczeniu emerytalnemu z zakresu umowy.
    Brak danej, której przepis wymaga, to odmowa, a nie wartość domyślna."""
    umowa = kartoteka.pobierz_umowe(conn, umowa_id)
    if umowa is None:
        raise NieprawidloweDaneError(f"Nie ma umowy płacowej nr {umowa_id}.", kod="place.umowa")
    przed = (umowa.zwolnienie_art21, umowa.zwolnienie_data, umowa.zwolnienie_rok_od, umowa.zwolnienie_dzieci)
    dane: tuple[str | None, date | None, int | None, int | None]
    if rodzaj is None:
        if not skasuj:
            raise NieprawidloweDaneError(
                "Brak rodzaju zwolnienia. Kasowanie wymaga jawnej flagi `--skasuj`, a bez niej program nic nie kasuje.",
                kod="place.zwolnienie_kasowanie",
            )
        if data_tekst or rok_od_tekst or dzieci_tekst:
            raise NieprawidloweDaneError(
                "Kasowanie zwolnienia nie przyjmuje daty, roku ani liczby dzieci: podaj same `--skasuj`.",
                kod="place.zwolnienie_kasowanie",
            )
        if umowa.zwolnienie_art21 is None:
            raise NieprawidloweDaneError(
                f"Umowa nr {umowa_id} nie ma zwolnienia z art. 21 ust. 1 pkt 152–154, nie ma czego kasować.",
                kod="place.zwolnienie_kasowanie",
            )
        dane = (None, None, None, None)
    else:
        if skasuj:
            raise NieprawidloweDaneError(
                "Podano rodzaj zwolnienia i `--skasuj` naraz: albo zapisujesz zwolnienie, albo je kasujesz.",
                kod="place.zwolnienie_kasowanie",
            )
        if rodzaj not in kartoteka.ZWOLNIENIA_ART21:
            raise NieprawidloweDaneError(
                f"Zwolnienie „{rodzaj}” nie jest znane. Dopuszczalne: "
                + ", ".join(kartoteka.ZWOLNIENIA_ART21)
                + ".",
                kod="place.zwolnienie",
            )
        if umowa.rodzaj == "umowa_o_dzielo":
            raise NieprawidloweDaneError(
                "Umowa o dzieło nie korzysta z art. 21 ust. 1 pkt 152–154 ustawy o PIT: te punkty "
                "wymieniają stosunek pracy, pracę nakładczą, zlecenie z art. 13 pkt 8, pozarolniczą działalność i zasiłek "
                "macierzyński, a dzieła nie. Oświadczenia nie zapisano.",
                kod="place.zwolnienie",
            )
        if umowa.rodzaj == "powolanie":
            raise NieprawidloweDaneError(
                "Zwolnienia z art. 21 ust. 1 pkt 152–154 dotyczą pracy i zlecenia (art. 13 pkt 8), "
                "nie członka zarządu.",
                kod="place.zwolnienie",
            )
        if data_tekst is None or not data_tekst.strip():
            raise NieprawidloweDaneError(
                "Podaj datę oświadczenia pracownika: od niej program stosuje zwolnienie.",
                kod="place.zwolnienie",
            )
        data = _data(data_tekst, "Data oświadczenia")
        rok_od = _liczba_calkowita(rok_od_tekst, "Rok pierwszy z czterech lat")
        dzieci = _liczba_calkowita(dzieci_tekst, "Liczba dzieci")
        if rodzaj == "powrot_152":
            if rok_od is None:
                raise NieprawidloweDaneError(
                    "Zwolnienie z pkt 152 liczy cztery lata od roku przeniesienia miejsca zamieszkania "
                    "(albo od roku następnego). Podaj ten rok, bo program nie zgaduje.",
                    kod="place.zwolnienie",
                )
            if dzieci is not None:
                raise NieprawidloweDaneError(
                    "Liczba dzieci dotyczy zwolnienia z pkt 153, nie z pkt 152.", kod="place.zwolnienie"
                )
            dane = (rodzaj, data, rok_od, None)
        elif rodzaj == "rodzina_153":
            minimum_dzieci = int(rejestr_regul.wartosc(rejestr_regul.ZWOLNIENIE_RODZINA_DZIECI, data))
            if dzieci is None or dzieci < minimum_dzieci:
                raise NieprawidloweDaneError(
                    f"Zwolnienie z pkt 153 wymaga co najmniej {minimum_dzieci} dzieci w roku podatkowym "
                    "(art. 21 ust. 1 pkt 153 ustawy o PIT). Podaj ich liczbę z oświadczenia.",
                    kod="place.zwolnienie",
                )
            if rok_od is not None:
                raise NieprawidloweDaneError(
                    "Rok pierwszy z czterech lat dotyczy zwolnienia z pkt 152.", kod="place.zwolnienie"
                )
            dane = (rodzaj, data, None, dzieci)
        else:
            if rok_od is not None or dzieci is not None:
                raise NieprawidloweDaneError(
                    "Pkt 154 nie ma roku ani liczby dzieci: wiek bierze program z PESEL.",
                    kod="place.zwolnienie",
                )
            if "emerytalne" not in umowa.zakres:
                raise NieprawidloweDaneError(
                    "Zwolnienie z pkt 154 wymaga podlegania ubezpieczeniu emerytalnemu (art. 21 ust. 1 pkt 154 "
                    "ustawy o PIT). Ta umowa nie ma składki emerytalnej w zakresie.",
                    kod="place.zwolnienie",
                )
            dane = (rodzaj, data, None, None)
    with operacja(conn, kontekst), transakcja(conn):
        kartoteka.ustaw_zwolnienie_umowy(
            conn,
            umowa_id,
            rodzaj=dane[0],
            data=dane[1],
            rok_od=dane[2],
            dzieci=dane[3],
        )
        dziennik.zapisz(
            conn,
            operacja="zwolnienie_art21_zapisane",
            encja="umowa_placowa",
            encja_id=umowa_id,
            dane_przed={
                "zwolnienie_art21": przed[0],
                "zwolnienie_data": None if przed[1] is None else przed[1].isoformat(),
                "zwolnienie_rok_od": przed[2],
                "zwolnienie_dzieci": przed[3],
            },
            dane_po={
                "zwolnienie_art21": dane[0],
                "zwolnienie_data": None if dane[1] is None else dane[1].isoformat(),
                "zwolnienie_rok_od": dane[2],
                "zwolnienie_dzieci": dane[3],
            },
        )


def potwierdz_ciaglosc_zgloszenia_iwa(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, rok_tekst: str
) -> None:
    """Człowiek potwierdza, że płatnik był zgłoszony w ZUS nieprzerwanie od 1 stycznia do 31 grudnia
    roku i przez co najmniej 1 dzień w styczniu (art. 31 ust. 7 ustawy o ubezpieczeniach wypadkowych).
    Program nie ma skąd tego wiedzieć, więc bez potwierdzenia termin ZUS-IWA idzie do skrzynki
    z zaleceniem „sprawdź”, a nic nie jest odmawiane."""
    tekst = rok_tekst.strip()
    if len(tekst) != 4 or not tekst.isdigit() or not 2000 <= int(tekst) <= 2999:
        raise NieprawidloweDaneError("Rok to cztery cyfry, np. 2027.", kod="place.rok")
    rok = int(tekst)
    with operacja(conn, kontekst), transakcja(conn):
        if rok in kartoteka.lata_z_potwierdzona_ciagloscia(conn):
            raise NieprawidloweDaneError(
                f"Ciągłość zgłoszenia za {rok} r. jest już potwierdzona.", kod="place.iwa"
            )
        kartoteka.wstaw_ciaglosc_zgloszenia(conn, rok)
        dziennik.zapisz(
            conn,
            operacja="ciaglosc_zgloszenia_iwa_potwierdzona",
            encja="iwa_ciaglosc_zgloszenia",
            encja_id=rok,
            dane_po={"rok": rok},
        )


def skoryguj_stope_wypadkowa(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    stopa_id: int,
    obowiazuje_od_tekst: str,
    obowiazuje_do_tekst: str | None,
    stopa_tekst: str,
    podstawa: str,
) -> None:
    """Korekta stopy: okres, stopa i źródło. Dotknięcie okresu rozliczonego w DRA to odmowa."""
    stara = kartoteka.pobierz_stope(conn, stopa_id)
    if stara is None:
        raise NieprawidloweDaneError(f"Nie ma stopy nr {stopa_id}.", kod="place.stopa")
    od, do, stopa = _sprawdz_stope(
        obowiazuje_od_tekst=obowiazuje_od_tekst,
        obowiazuje_do_tekst=obowiazuje_do_tekst,
        stopa_tekst=stopa_tekst,
        podstawa=podstawa,
    )
    _sprawdz_dra(
        conn,
        _zmienione_czesci(
            (stara.obowiazuje_od, stara.obowiazuje_do),
            (od, do),
            zmiana_pol=stara.stopa != stopa or stara.podstawa != podstawa.strip(),
        ),
    )
    with operacja(conn, kontekst), transakcja(conn):
        try:
            kartoteka.aktualizuj_stope(
                conn, stopa_id, od=od, do=do, stopa=stopa, podstawa=podstawa
            )
        except sqlite3.IntegrityError as blad:
            raise NieprawidloweDaneError(f"Baza odrzuciła korektę stopy: {blad}", kod="place.stopa") from blad
        dziennik.zapisz(
            conn,
            operacja="stopa_wypadkowa_skorygowana",
            encja="stopa_wypadkowa_platnika",
            encja_id=stopa_id,
            dane_przed={
                "obowiazuje_od": stara.obowiazuje_od.isoformat(),
                "obowiazuje_do": None if stara.obowiazuje_do is None else stara.obowiazuje_do.isoformat(),
                "stopa": stara.stopa,
                "podstawa": stara.podstawa,
            },
            dane_po={
                "obowiazuje_od": od.isoformat(),
                "obowiazuje_do": None if do is None else do.isoformat(),
                "stopa": stopa,
                "podstawa": podstawa.strip(),
            },
        )


def zakoncz_stope_wypadkowa(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    stopa_id: int,
    obowiazuje_do_tekst: str,
) -> None:
    """Zamyka otwartą stopę datą końca. Dotknięcie okresu rozliczonego w DRA to odmowa."""
    stara = kartoteka.pobierz_stope(conn, stopa_id)
    if stara is None:
        raise NieprawidloweDaneError(f"Nie ma stopy nr {stopa_id}.", kod="place.stopa")
    if stara.obowiazuje_do is not None:
        raise NieprawidloweDaneError(
            f"Stopa nr {stopa_id} jest już zakończona ({stara.obowiazuje_do.isoformat()}). "
            "Datę zmienia korekta.",
            kod="place.stopa",
        )
    do = _data(obowiazuje_do_tekst, "Obowiązuje do")
    if do < stara.obowiazuje_od:
        raise NieprawidloweDaneError(
            "Data końca stopy jest wcześniejsza niż jej początek.", kod="place.okres"
        )
    _sprawdz_dra(conn, _odejmij((stara.obowiazuje_od, None), (stara.obowiazuje_od, do)))
    with operacja(conn, kontekst), transakcja(conn):
        kartoteka.zakoncz_stope(conn, stopa_id, do)
        dziennik.zapisz(
            conn,
            operacja="stopa_wypadkowa_zakonczona",
            encja="stopa_wypadkowa_platnika",
            encja_id=stopa_id,
            dane_przed={"obowiazuje_do": None},
            dane_po={"obowiazuje_do": do.isoformat()},
        )


def umowa_placowa(conn: sqlite3.Connection, umowa_id: int) -> UmowaPlacowa:
    """Jedna umowa z kartoteki; nieznany numer to odmowa."""
    umowa = kartoteka.pobierz_umowe(conn, umowa_id)
    if umowa is None:
        raise NieprawidloweDaneError(f"Nie ma umowy nr {umowa_id}.", kod="place.umowa")
    return umowa


def lista_umow_placowych(conn: sqlite3.Connection) -> list[UmowaPlacowa]:
    return kartoteka.lista_umow(conn)


def lista_znacznikow_niepelnosprawnosci(conn: sqlite3.Connection) -> list[kartoteka.ZnacznikNiepelnosprawnosci]:
    """Znaczniki wszystkich osób z numerem (`id`), którym zamyka się albo usuwa znacznik."""
    return kartoteka.lista_znacznikow(conn)


BRAK_DANYCH_INNE_ZRODLA = "brak danych, uzupełnij"


def inne_zrodla_umowy(umowa: UmowaPlacowa) -> str:
    """Kolumna „Inne źródła” listy umów (członek zarządu u innego płatnika).

    Tylko powołanie ma tę wartość. Stare powołanie bez zapisanej odpowiedzi
    ma NULL: to brak danych, nie „nie”, więc program nie zgaduje."""
    if umowa.rodzaj != "powolanie":
        return "—"
    if umowa.zarzad_inny_platnik is None:
        return BRAK_DANYCH_INNE_ZRODLA
    return "tak" if umowa.zarzad_inny_platnik else "nie"


def opcje_kup(rodzaj: str, *, wynagradzany: bool) -> tuple[str, ...]:
    """KUP, które usługa dopuszcza dla tego rodzaju umowy. Okno i strona pokazują tylko te:
    listę układa usługa, nie klient."""
    return kartoteka.kup_dozwolone(rodzaj, wynagradzany=wynagradzany)


def _sprawdz_zarzad_u_innego_platnika(umowa: UmowaPlacowa) -> None:
    """Członek zarządu także u innego płatnika: odmowa listy płac. Koszty z art. 22 ust. 9
    pkt 5 w zw. z art. 13 pkt 7 ustawy o PIT podlegają łącznemu limitowi 4500 zł za rok
    podatkowy (art. 22 ust. 2 pkt 2), a przychodu u innego płatnika program nie zna, więc
    250 zł miesięcznie z ust. 2 pkt 1 nie da się bezpiecznie policzyć. Brak wpisanego pola to
    też odmowa, bo program nie zgaduje."""
    if umowa.rodzaj != "powolanie":
        return
    if umowa.zarzad_inny_platnik is None:
        raise NieprawidloweDaneError(
            f"Umowa nr {umowa.id} (powołanie) nie ma wpisane, czy członek zarządu jest także "
            "u innego płatnika. Popraw umowę przed listą.",
            kod="place.zarzad",
        )
    if umowa.zarzad_inny_platnik:
        raise NieprawidloweDaneError(
            f"Umowa nr {umowa.id}: członek zarządu jest także u innego płatnika. Koszty z art. 22 "
            "ust. 9 pkt 5 w zw. z art. 13 pkt 7 ustawy o PIT podlegają łącznemu limitowi "
            "„nie mogą przekroczyć łącznie 4500 zł za rok podatkowy” (art. 22 ust. 2 pkt 2), "
            "a program nie zna przychodów u innego płatnika. Lista płac nie powstaje.",
            kod="place.zarzad",
        )


def _sprawdz_dzielo_na_rzecz_pracodawcy(umowa: UmowaPlacowa) -> None:
    """Dzieło wykonywane na rzecz własnego pracodawcy, u którego wykonawca jest w stosunku pracy, jest
    dla tego pracodawcy przychodem ze stosunku pracy (art. 8 ust. 2a ustawy o systemie ubezpieczeń
    społecznych). Płatnik tego nie widzi w swojej kartotece, więc pyta wykonawcę. Program nie prowadzi
    takiego dzieła dla innego płatnika, a brak odpowiedzi (umowa sprzed migracji 0219) to odmowa,
    bo program nie zgaduje."""
    if umowa.rodzaj != "umowa_o_dzielo":
        return
    if umowa.dzielo_na_rzecz_pracodawcy is None:
        raise NieprawidloweDaneError(
            f"Umowa nr {umowa.id} (dzieło) nie ma odpowiedzi, czy dzieło wykonujesz na rzecz własnego "
            f"pracodawcy. Wpisz ją poleceniem `place umowa skoryguj --id {umowa.id} "
            "--dzielo-na-rzecz-pracodawcy tak|nie` z resztą pól umowy. Lista płac nie powstaje.",
            kod="place.dzielo",
        )
    if umowa.dzielo_na_rzecz_pracodawcy:
        raise NieprawidloweDaneError(
            f"Umowa nr {umowa.id}: dzieło wykonywane na rzecz własnego pracodawcy. Takie dzieło rozlicza "
            "pracodawca jako stosunek pracy (art. 8 ust. 2a ustawy o systemie ubezpieczeń społecznych), "
            "a program nie prowadzi tego dla innego płatnika. Lista płac nie powstaje.",
            kod="place.dzielo",
        )


def lista_stop_wypadkowych(conn: sqlite3.Connection) -> list[StopaWypadkowa]:
    return kartoteka.lista_stop(conn)


@dataclass(frozen=True)
class StanStopWypadkowych:
    """Stopy płatnika z kartoteki i to, co okno i strona pokazują przy nich: komunikat o stopie
    (od dziesięciu ubezpieczonych brak wpisu jest brakiem, do dziewięciu stopa jest z rozporządzenia)
    oraz zakres stopy z rejestru do podpowiedzi formularza."""

    stopy: list[StopaWypadkowa]
    komunikat: str | None
    zakres: str


def zakres_stopy_wypadkowej(na_dzien: date) -> str:
    """Zakres stopy wypadkowej z rejestru na ten dzień, taki jak przy wpisie (np. „od 0,40 do 8,12 %”)."""
    najmniejsza = rejestr_regul.wartosc(rejestr_regul.ZUS_STOPA_WYPADKOWA_MIN, na_dzien) * 100
    najwieksza = rejestr_regul.wartosc(rejestr_regul.ZUS_STOPA_WYPADKOWA_MAX, na_dzien) * 100
    return f"od {_kwota_tekst(najmniejsza)} do {_kwota_tekst(najwieksza)} %"


def stan_stop_wypadkowych(cfg: Konfiguracja, conn: sqlite3.Connection, *, dzisiaj: date) -> StanStopWypadkowych:
    """Odczyt do okna i strony. Komunikat o braku stopy pojawia się tylko od dziesięciu
    ubezpieczonych, bo do dziewięciu stopę daje rozporządzenie (art. 28 ust. 1 ustawy wypadkowej).
    Liczba ubezpieczonych to średnia z poprzedniego roku, ta sama co w pozycji listy i w DRA."""
    stopy = lista_stop_wypadkowych(conn)
    poczatek, koniec = kartoteka.granice_miesiaca(dzisiaj.strftime("%Y-%m"))
    liczba = kartoteka.liczba_ubezpieczonych_do_stopy(
        conn, poczatek, dolicz_wlasciciela=cfg.forma_prawna == "jdg"
    )
    komunikat: str | None = None
    if liczba < podatki_skladki_spoleczne.prog_stopy_z_zawiadomienia(poczatek):
        stopa = podatki_skladki_spoleczne.stopa_wypadkowa_do_dziewieciu(poczatek) * 100
        komunikat = (
            f"Do dziewięciu ubezpieczonych stopa wypadkowa to {_kwota_tekst(stopa)} % z rozporządzenia. "
            "Wpis stopy w kartotece nie jest potrzebny."
        )
    elif kartoteka.stopa_na_dzien(conn, koniec) is None:
        komunikat = (
            "Brak wpisanej stopy wypadkowej. Stopa bez źródła nie trafia do programu: "
            "dodaj ją z informacją ZUS albo przepisem."
        )
    return StanStopWypadkowych(stopy=stopy, komunikat=komunikat, zakres=zakres_stopy_wypadkowej(dzisiaj))


# --- Lista płac (migracja 0074) --------------------------------------------
#
# Lista za jeden miesiąc należności: kwoty liczy `place.obliczenia` (czyste
# funkcje na Decimal), tu idą wszystkie odmowy PRZED pierwszym zapisem, a
# zapis, zatwierdzenie i dziennik idą w jednej transakcji. Zatwierdzona lista
# jest niezmienialna: nie dochodzą do niej pozycje, nie zatwierdza się jej
# drugi raz, a kwoty z bazy i wydruk są zawsze identyczne.

STATUS_ROBOCZY = lista_plac.STATUS_ROBOCZY
STATUS_ZATWIERDZONA = lista_plac.STATUS_ZATWIERDZONA

ODMOWA_NIEOBECNOSCI = (
    "Oświadczenie o nieobecnościach może mieć wartość „brak” albo „wystepuja”. "
    "Inne wartości nie są obsługiwane; zasiłki ZUS i przerwy w opłacaniu składek "
    "(raport RSA) są poza zakresem programu."
)


def _kwota(tekst: str, pole: str) -> Decimal:
    try:
        kwota = Decimal(str(tekst).strip().replace(" ", "").replace(",", "."))
    except ArithmeticError as blad:
        raise NieprawidloweDaneError(
            f"{pole}: „{tekst}” nie jest kwotą dziesiętną.", kod="place.kwota"
        ) from blad
    if not kwota.is_finite() or kwota <= 0:
        raise NieprawidloweDaneError(
            f"{pole} musi być kwotą większą od zera, a jest „{tekst}”.",
            kod="place.kwota",
        )
    return kwota


def _okres_wyplaty(data_wyplaty: date) -> str:
    return f"{data_wyplaty.year:04d}-{data_wyplaty.month:02d}"


def _sprawdz_zakrywa_miesiac(umowa: UmowaPlacowa, pierwszy: date, ostatni: date) -> None:
    """Pozycja wymaga umowy obejmującej CAŁY miesiąc należności: program liczy
    składki za pełny miesiąc. Niepełny miesiąc (urlop bezpłatny, FP w przeliczeniu
    na okres miesiąca) jest odmową; wynagrodzenie za czas choroby wchodzi przez brutto."""
    if umowa.obowiazuje_od > pierwszy or (
        umowa.obowiazuje_do is not None and umowa.obowiazuje_do < ostatni
    ):
        raise NieprawidloweDaneError(
            f"Umowa nr {umowa.id} nie obejmuje całego miesiąca "
            f"{pierwszy.strftime('%Y-%m')} (obowiązuje od "
            f"{umowa.obowiazuje_od.isoformat()}"
            + (
                f" do {umowa.obowiazuje_do.isoformat()}"
                if umowa.obowiazuje_do is not None
                else ""
            )
            + "). Program liczy pozycję listy tylko za pełny miesiąc obowiązowania.",
            kod="place.okres",
        )


def _sprawdz_dni_przepracowane(
    umowa: UmowaPlacowa,
    dni: int | None,
    pierwszy: date,
    ostatni: date,
    *,
    przychod_ppk_po_ustaniu: bool = False,
) -> None:
    """Pozycja za część miesiąca: umowa o pracę z liczbą dni przepracowanych (np. zatrudnienie
    od 15. dnia). Program nie zgaduje dat, więc dni nie mogą być więcej niż dni, w których umowa
    obowiązuje w tym miesiącu. Bez dni umowa musi obejmować cały miesiąc, chyba że pozycja niesie
    tylko przychód PPK po ustaniu umowy (bez wynagrodzenia nie ma składek za miesiąc). Zlecenie
    i dzieło mają składki za cały miesiąc obowiązywania, więc dni dla nich są odmową."""
    if dni is None:
        if not przychod_ppk_po_ustaniu:
            _sprawdz_zakrywa_miesiac(umowa, pierwszy, ostatni)
        return
    if umowa.rodzaj != "umowa_o_prace":
        raise NieprawidloweDaneError(
            "Dni przepracowane w części miesiąca dotyczą wyłącznie umowy o pracę. Zlecenie, dzieło "
            "i powołanie liczy się za cały miesiąc obowiązywania.",
            kod="place.dni",
        )
    poczatek = max(pierwszy, umowa.obowiazuje_od)
    koniec = ostatni if umowa.obowiazuje_do is None else min(ostatni, umowa.obowiazuje_do)
    obowiazuje = max(0, (koniec - poczatek).days + 1)
    if dni > obowiazuje:
        raise NieprawidloweDaneError(
            f"Umowa nr {umowa.id} obowiązuje w tym miesiącu {obowiazuje} dni, a pozycja podaje {dni} "
            "dni przepracowanych. Liczba dni nie może przekraczać okresu obowiązywania umowy.",
            kod="place.dni",
        )


def _narastajaco(conn: sqlite3.Connection, umowa: UmowaPlacowa, *, rok_wyplaty: int) -> tuple[Decimal, Decimal]:
    """(podstawa E+R, dochod PIT) osoby z ZATWIERDZONYCH list, oba według roku WYPŁATY. Przychód, od którego
    liczy się podstawę E+R, powstaje w dniu wypłaty (art. 4 pkt 9 u.s.u.s. odsyła do PIT), a limit z art. 19
    ust. 1 u.s.u.s. dotyczy "w danym roku kalendarzowym". Dochod PIT do progu art. 32 ust. 2 ma też rok wypłaty."""
    _, podstawa = lista_plac.narastajaco_osoby(
        conn, umowa.ubezpieczony_id, rok=rok_wyplaty, wedlug="data_wyplaty"
    )
    dochod = lista_plac.dochod_pit_narastajaco_osoby(
        conn, umowa.ubezpieczony_id, rok=rok_wyplaty
    )
    return podstawa, dochod


def _przed_miesiaca(
    conn: sqlite3.Connection, umowa: UmowaPlacowa, *, miesiac_naleznosci: str, rok_wyplaty: int
) -> obliczenia.PrzedMiesiacem | None:
    """Wcześniejsze pozycje tej umowy za ten miesiąc z zatwierdzonych list (druga wypłata w miesiącu), albo
    `None`, gdy takich nie ma. Sumy idą do limitu art. 83 jako jeden miesiąc, nie jako osobne pozycje."""
    pozycje = lista_plac.pozycje_miesiaca_zatwierdzone(
        conn, umowa.id, miesiac_naleznosci=miesiac_naleznosci, rok_wyplaty=rok_wyplaty
    )
    if not pozycje:
        return None
    return obliczenia.PrzedMiesiacem(
        brutto=sum((p.brutto for p in pozycje), Decimal("0")),
        # Składki E/R/C pozycji to brutto minus podstawa zdrowotnej (art. 81 ust. 6 u.ś.o.z.).
        spoleczne=sum((p.brutto - p.podstawa_zdrowotnej for p in pozycje), Decimal("0")),
        # Zwolnienie z wynagrodzenia pozycji nie idzie ponad jej brutto (jak w `obliczenia.wylicz`).
        zwolniony=sum(
            (min(p.zwolniony_art21 + p.zwolniony_152_154, p.brutto) for p in pozycje), Decimal("0")
        ),
        zdrowotna=sum((p.zdrowotna for p in pozycje), Decimal("0")),
        podstawa_pit=sum((p.podstawa_pit for p in pozycje), Decimal("0")),
        autorskie=sum((p.kup_autorski for p in pozycje), Decimal("0")),
    )


def _ograniczenie_roczne(data_wyplaty: date) -> Decimal:
    """Roczne ograniczenie podstawy E+R (30-krotność) z roku wypłaty, bo podstawa narasta według tego roku."""
    return rejestr_regul.wartosc(rejestr_regul.ZUS_KWOTA_OGRANICZENIA_ROCZNEJ, date(data_wyplaty.year, 1, 1))


def _sprawdz_progi(*, podstawa_er: Decimal, ograniczenie_roczne: Decimal, rok: int) -> None:
    """Roczne ograniczenie podstawy E/R, 30-krotność (art. 19 ust. 1 u.s.u.s.). Próg skali
    dla przychodów nie odmawia: zaliczkę nad progiem liczy `place.obliczenia` (art. 32 ust. 2)."""
    if podstawa_er > ograniczenie_roczne:
        # Pozycja dostaje tylko resztę limitu, więc wyjście ponad niego oznacza, że inna
        # lista zatwierdzona w międzyczasie zużyła ten limit.
        raise NieprawidloweDaneError(
            f"Podstawa składki emerytalno-rentowej tej osoby w roku {rok} wyniosłaby "
            f"{podstawa_er} zł i przekroczyłaby roczne ograniczenie {ograniczenie_roczne} zł "
            "(30-krotność, art. 19 ust. 1 u.s.u.s.). Inna lista zatwierdzona w międzyczasie "
            "zużyła resztę limitu. Otwórz nową listę i dodaj pozycję ponownie.",
            kod="place.prog",
        )


def _zasilek_platnika_umowy(conn: sqlite3.Connection, umowa_id: int, miesiac_naleznosci: str) -> Decimal:
    """Suma kwot zasiłków wypłaconych przez płatnika za miesiąc (RSA III.B p6). Zasiłek bez kwoty,
    wypłacany przez ZUS, nie wchodzi do listy. Wyrównanie do 100 % (art. 31 ust. 4) idzie na listę miesiąca wniosku."""
    return sum(
        (
            z.kwota
            for z in place_zasilek_zus.dla_umowy_w_miesiacu(conn, umowa_id, miesiac_naleznosci)
            if z.kwota is not None
        ),
        Decimal(0),
    ) + place_zasilek_zus.wyrownanie_do_wyplaty_w_miesiacu(conn, umowa_id, miesiac_naleznosci)


def _zasilek_macierzynski_umowy(conn: sqlite3.Connection, umowa_id: int, miesiac_naleznosci: str) -> Decimal:
    """Część zasiłku płatnika, która jest zasiłkiem macierzyńskim (kody 311, 319, 327). Tylko ona wchodzi
    do zwolnienia z art. 21 ust. 1 pkt 148 i 152–154; zasiłek chorobowy i pozostałe są opodatkowane. Wyrównanie
    do 100 % jest zasiłkiem macierzyńskim, więc idzie tu też."""
    return sum(
        (
            z.kwota
            for z in place_zasilek_zus.dla_umowy_w_miesiacu(conn, umowa_id, miesiac_naleznosci)
            if z.kwota is not None and z.kod_swiadczenia in place_zasilki.KODY_ZASILKU_MACIERZYNSKIEGO
        ),
        Decimal(0),
    ) + place_zasilek_zus.wyrownanie_do_wyplaty_w_miesiacu(conn, umowa_id, miesiac_naleznosci)


def _kwota_grosze(tekst: str, pole: str) -> Decimal:
    """Kwota dodatnia z dokładnie dwoma miejscami po przecinku: wejście pozycji zapisuje się w groszach."""
    kwota = _kwota(tekst, pole)
    if kwota != kwota.quantize(Decimal("0.01")):
        raise NieprawidloweDaneError(
            f"{pole} podaje się z groszami (dwa miejsca po przecinku), a jest „{tekst}”.",
            kod="place.kwota",
        )
    return kwota


def _podstawa_przejeta(tekst: str | None) -> Decimal | None:
    """Podstawa wymiaru, od której płatnik przejmuje kontynuację niezdolności; pusty tekst to brak, a nie zero."""
    if tekst is None or not tekst.strip():
        return None
    # Kwota zapisuje się w bazie z dwoma miejscami (CHECK podstawa_wymiaru): „5500” i „5500,5” to 5500.00 i 5500.50.
    return _kwota_grosze(tekst, "Podstawa wymiaru przejęta od płatnika").quantize(Decimal("0.01"))


def _podstawa_z_etatu(conn: sqlite3.Connection, umowa: UmowaPlacowa, pierwszy: date) -> Decimal | None:
    """Podstawa emerytalna i rentowa z etatu za miesiąc listy z kartoteki podstaw tej osoby.
    Kartoteka jest jedynym źródłem tej kwoty: ta sama osoba, którą składki z działalności
    czytają pod swoim numerem. Zlecenie bez zbiegu jej nie czyta."""
    if umowa.oswiadczenie != "zbieg_z_etatem":
        return None
    return podatki_ubezpieczenie.podstawa_etatu_miesiaca(
        conn, ubezpieczony_id=umowa.ubezpieczony_id, miesiac=pierwszy.strftime("%Y-%m")
    )


def _sprawdz_zbieg(umowa: UmowaPlacowa, podstawa_etatu: Decimal | None, pierwszy: date) -> None:
    """Zbieg z etatem (art. 9 ust. 1a u.s.u.s.): zlecenie niesie tylko zdrowotną, gdy podstawa
    emerytalna i rentowa z etatu za miesiąc nie jest niższa od minimalnego wynagrodzenia. Warunek
    sprawdza ta sama funkcja, którą czytają składki z działalności, więc obie drogi odmawiają tak samo."""
    if umowa.oswiadczenie != "zbieg_z_etatem":
        return
    miesiac = pierwszy.strftime("%Y-%m")
    if podstawa_etatu is None:
        raise NieprawidloweDaneError(
            f"Umowa nr {umowa.id} ma zbieg z etatem, a kartoteka podstaw osoby nr "
            f"{umowa.ubezpieczony_id} nie ma podstawy emerytalnej i rentowej z etatu za {miesiac}. "
            "Bez niej program nie wie, czy zlecenie podlega też emerytalnemu i rentowym. Wpisz ją: "
            f"`podatki podstawa-etatu --ubezpieczony {umowa.ubezpieczony_id} --od {miesiac} --kwota KWOTA`.",
            kod="place.zbieg",
        )
    try:
        podatki_skladki_spoleczne.wymagaj_zbiegu_art_9_ust_1a(podstawa_etatu, miesiac)
    except PodatkiError as blad:
        if blad.kod != "podatki.zakres_skladek_nieobslugiwany":
            raise
        # Komunikat warunku dotyczy składek z działalności; tu chodzi o zlecenie na liście płac.
        raise NieprawidloweDaneError(
            f"Podstawa z etatu {podstawa_etatu} zł za {miesiac} jest niższa niż minimalne "
            "wynagrodzenie (art. 18 ust. 4 pkt 5a): wtedy zlecenie podlega też emerytalnemu i "
            "rentowemu, a umowa ma zakres tylko zdrowotny. Pozycja nie zostanie zapisana.",
            kod="place.zbieg",
        ) from blad


def _sprawdz_stawke_godzinowa(
    umowa: UmowaPlacowa,
    brutto: Decimal,
    godziny: Decimal | None,
    pierwszy: date,
    *,
    zasilek_platnika: Decimal,
) -> None:
    """Art. 8a ust. 1 ustawy o minimalnym wynagrodzeniu za pracę: wynagrodzenie za każdą godzinę
    zlecenia nie może być niższe od minimalnej stawki godzinowej. Program porównuje brutto z
    liczbą godzin wpisaną do pozycji, bo bez godzin nie ma czego porównywać. Pozycja z samym zasiłkiem
    płatnika (brutto 0) nie ma wynagrodzenia za pracę, więc stawki nie ma czego sprawdzać i godziny nie są potrzebne."""
    if brutto == 0 and zasilek_platnika > 0 and umowa.rodzaj == "umowa_zlecenia":
        return
    if umowa.rodzaj != "umowa_zlecenia":
        if godziny is not None:
            raise NieprawidloweDaneError(
                "Liczba godzin dotyczy wyłącznie umowy zlecenia (art. 8a ust. 1 ustawy o minimalnym "
                "wynagrodzeniu za pracę). Ta umowa nie ma godzin.",
                kod="place.godziny",
            )
        return
    if godziny is None:
        raise NieprawidloweDaneError(
            f"Zlecenie nr {umowa.id} wymaga liczby godzin w pozycji za {pierwszy:%Y-%m} (art. 8a ust. 1 "
            "ustawy o minimalnym wynagrodzeniu za pracę: stawka za godzinę nie może być niższa od "
            "minimalnej). Podaj godziny w polu „godziny” (CLI: `--godziny`).",
            kod="place.godziny",
        )
    minimum = rejestr_regul.wartosc(rejestr_regul.MINIMALNA_STAWKA_GODZINOWA, pierwszy)
    if brutto < minimum * godziny:
        stawka = (brutto / godziny).quantize(Decimal("0.01"), rounding=ROUND_DOWN)
        raise NieprawidloweDaneError(
            f"Wynagrodzenie {_kwota_tekst(brutto)} zł za {_kwota_tekst(godziny)} godz. to "
            f"{_kwota_tekst(stawka)} zł za godzinę, poniżej minimalnej stawki godzinowej "
            f"{_kwota_tekst(minimum)} zł (art. 8a ust. 1 ustawy o minimalnym wynagrodzeniu za pracę). "
            "Pozycja nie zostanie zapisana.",
            kod="place.stawka_godzinowa",
        )


#: Rodzaje umowy, których przychodu nie zwalniają pkt 148 ani pkt 152–154: powołanie (członek zarządu)
#: i umowa o dzieło. Przepisy wymieniają pracodawcę, pracę nakładczą, zlecenie z art. 13 pkt 8 i zasiłek
#: macierzyński, a dzieła nie. Zlecenie z art. 13 pkt 8 to każde zlecenie w programie, bo płatnikiem są
#: tylko podmioty prowadzące działalność (`forma_prawna` jdg albo sp_zoo). Zlecenie w ryczałcie 12 % to
#: osobny przypadek: art. 30 ust. 10 ustawy o PIT wyłącza zwolnienie, a `_licz_pozycje` zeruje je przy `ryczalt`.
_RODZAJE_BEZ_ZWOLNIEN = ("powolanie", "umowa_o_dzielo")


def _zwolnienie_mlodych(
    umowa: UmowaPlacowa,
    *,
    brutto: Decimal,
    data_wyplaty: date,
    urodzenie: date,
    stawki: obliczenia.Stawki,
    wykorzystane: Decimal,
) -> Decimal:
    """Przychód zwolniony z art. 21 ust. 1 pkt 148: wypłata przed ukończeniem 26. roku życia,
    do wyczerpania rocznego limitu z art. 21 ust. 44 liczonego z zatwierdzonych list
    roku wypłaty. `brutto` to przychód pozycji razem z wpłatą PPK pracodawcy; zwolnienie idzie
    tylko z przychodu, składki liczy się od wynagrodzenia.
    `wykorzystane` to już zwolnione w roku (pkt 148 i 152–154 z zatwierdzonych list)."""
    if obliczenia.wiek_na_dzien(urodzenie, data_wyplaty) >= int(stawki.zwolnienie_wiek_do):
        return Decimal("0")
    if umowa.rodzaj in _RODZAJE_BEZ_ZWOLNIEN:
        return Decimal("0")
    pozostalo = max(Decimal("0"), stawki.zwolnienie_limit - wykorzystane)
    return min(brutto, pozostalo)


def _zwolnienie_152_154(
    umowa: UmowaPlacowa,
    *,
    brutto: Decimal,
    data_wyplaty: date,
    urodzenie: date,
    plec: str,
    stawki: obliczenia.Stawki,
    wykorzystane: Decimal,
) -> Decimal:
    """Przychód zwolniony z art. 21 ust. 1 pkt 152–154 według oświadczenia pracownika z umowy.
    Bez oświadczenia zero; oświadczenie działa od swojej daty. Pkt 152 to cztery lata od roku
    z oświadczenia, pkt 153 co najmniej czworo dzieci, pkt 154 wiek z PESEL i podleganie
    ubezpieczeniu emerytalnemu. Ten sam limit co pkt 148 (`wykorzystane` już zawiera pkt 148)."""
    if umowa.rodzaj in _RODZAJE_BEZ_ZWOLNIEN:
        return Decimal("0")
    if umowa.zwolnienie_art21 is None or umowa.zwolnienie_data is None:
        return Decimal("0")
    if data_wyplaty < umowa.zwolnienie_data:
        return Decimal("0")
    if umowa.zwolnienie_art21 == "powrot_152":
        if umowa.zwolnienie_rok_od is None:
            return Decimal("0")
        rok_od = umowa.zwolnienie_rok_od
        if not rok_od <= data_wyplaty.year < rok_od + int(stawki.zwolnienie_powrot_lat):
            return Decimal("0")
    elif umowa.zwolnienie_art21 == "rodzina_153":
        if umowa.zwolnienie_dzieci is None or umowa.zwolnienie_dzieci < int(stawki.zwolnienie_rodzina_dzieci):
            return Decimal("0")
    else:
        granica = (
            stawki.zwolnienie_emeryt_wiek_kobieta
            if plec == "kobieta"
            else stawki.zwolnienie_emeryt_wiek_mezczyzna
        )
        if obliczenia.wiek_na_dzien(urodzenie, data_wyplaty) < int(granica):
            return Decimal("0")
        if "emerytalne" not in umowa.zakres:
            return Decimal("0")
    pozostalo = max(Decimal("0"), stawki.zwolnienie_limit - wykorzystane)
    return min(brutto, pozostalo)


def _ppk_w_liscie(umowa: UmowaPlacowa, *, urodzenie: date, data_wyplaty: date) -> tuple[bool, str | None]:
    """Czy ta lista niesie wpłaty PPK za umowę i uwaga dla wołającego, gdy zero wynika z wieku.
    Uczestnik, który zrezygnował, wraca do wpłat od 1 kwietnia roku cyklu (art. 23 ust. 6 ustawy o PPK),
    chyba że w oknie od rezygnacji do tego dnia ukończył 70 lat (ust. 8: wtedy wpłat nie ma). Ukończenie 55 lat
    w tym oknie daje wpłaty tylko na wniosek złożony do końca lutego (ust. 9). Wniosek wpisuje się zmianą
    umowy na uczestnictwo (`ppk` uczestniczy); bez tego lista nie niesie wpłat, a uwaga to mówi wprost."""
    if umowa.ppk == "uczestniczy":
        return True, None
    if umowa.ppk_rezygnacja is None or not kartoteka.ppk_mozliwy(umowa.rodzaj, umowa.zakres):
        return False, None
    rezygnacja = umowa.ppk_rezygnacja
    wznowienie = kartoteka.wznowienie_wplat_ppk(rezygnacja)
    if data_wyplaty < wznowienie:
        return False, None
    koniec_okna = wznowienie - timedelta(days=1)

    def ukonczyl_w_oknie(lata: int) -> bool:
        return obliczenia.wiek_na_dzien(urodzenie, koniec_okna) >= lata > obliczenia.wiek_na_dzien(
            urodzenie, rezygnacja
        )

    if ukonczyl_w_oknie(70):
        return False, None
    if ukonczyl_w_oknie(55):
        uwaga = (
            f"Uczestnik PPK skończył 55 lat po rezygnacji z {rezygnacja:%d.%m.%Y}, a wpłaty wracają od "
            f"{wznowienie:%d.%m.%Y} tylko na wniosek złożony do końca lutego (art. 23 ust. 9 ustawy o PPK). "
            "Bez wniosku ta lista nie niesie wpłat PPK. Wniosek wpisuje się zmianą umowy na uczestnictwo "
            "(skoryguj, ppk uczestniczy, bez daty rezygnacji); od tej zmiany pozycje niosą wpłaty."
        )
        return False, uwaga
    return True, None


def _minimum_przy_wymiarze(umowa: UmowaPlacowa, minimum: Decimal) -> Decimal:
    """Minimum za okres razy wymiar etatu umowy o pracę (art. 8 ust. 1 ustawy o minimalnym wynagrodzeniu).
    Brak wymiaru to odmowa z prośbą o uzupełnienie: program nie zakłada pełnego etatu."""
    if umowa.wymiar_etatu is None:
        raise NieprawidloweDaneError(
            f"Umowa nr {umowa.id} nie ma wymiaru etatu, a minimum za część miesiąca zależy od niego. "
            "Uzupełnij wymiar (np. 1/1 albo 1/2) w kartotece.",
            kod="place.wymiar",
        )
    licznik, _, mianownik = umowa.wymiar_etatu.partition("/")
    wymiar = Decimal(licznik) / Decimal(mianownik)
    return (minimum * wymiar).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


#: Nazwa rodzaju umowy w komunikatach o należności: powołanie to nie zlecenie, więc komunikat je nazywa.
_NAZWA_RODZAJU_NALEZNOSCI = {"umowa_zlecenia": "Zlecenie", "umowa_o_dzielo": "Dzieło", "powolanie": "Powołanie"}


def _limit_chorobowej(umowa: UmowaPlacowa, pierwszy_wyplaty: date, *, podstawa_przed: Decimal) -> Decimal | None:
    """Art. 20 ust. 3 u.s.u.s.: podstawa chorobowego dobrowolnie ubezpieczonego najwyżej 250 % prognozowanego
    przeciętnego wynagrodzenia w miesiącu, na osobę (nie na pozycję). Dlatego od limitu odejmuje się podstawę
    dobrowolnego chorobowego z innych pozycji tej osoby w tym miesiącu wypłaty: zatwierdzonych i z tej listy
    (`podstawa_przed`). Limit też bierze się z miesiąca wypłaty, a nie należności: ta sama suma idzie po wypłacie,
    a odczyt w RCA (`uslugi/zus.py`) liczy ten sam limit, więc zapis i odczyt się zgadzają. Program ma dobrowolne
    chorobowe tylko przy zleceniu (kartoteka nie daje obowiązkowego chorobowego ze zlecenia), więc zlecenie z chorobowym
    w zakresie to dobrowolne ubezpieczenie."""
    if not obliczenia.dobrowolne_chorobowe(umowa.rodzaj, umowa.zakres):
        return None
    return max(Decimal("0"), obliczenia.limit_chorobowej_250(pierwszy_wyplaty) - podstawa_przed)


def _licz_pozycje(
    conn: sqlite3.Connection,
    *,
    umowa: UmowaPlacowa,
    lista_id: int,
    brutto: Decimal,
    wynagrodzenie_chorobowe: Decimal,
    zasilek_platnika: Decimal,
    zasilek_macierzynski: Decimal,
    pierwszy: date,
    ostatni: date,
    data_wyplaty: date,
    podstawa_etatu: Decimal | None,
    godziny: Decimal | None,
    dolicz_wlasciciela: bool,
    natura_kwota: Decimal = Decimal("0"),
    samochod: str | None = None,
    samochod_dni: int | None = None,
    autorskie: Decimal = Decimal("0"),
    dni_przepracowane: int | None = None,
    samochod_odplatnosc: Decimal = Decimal("0"),
    ppk_przychod: Decimal | None = None,
    potwierdz_naleznosc_ppk: bool = False,
) -> tuple[obliczenia.WynikPozycji, str | None]:
    """Wszystkie odmowy związane z liczeniem jednej pozycji, potem czyste
    wyliczenie. Zwraca kwoty po zaokrągleniach i uwagę o wpłatach PPK (None, gdy jej nie ma).

    `brutto` to wynagrodzenie w gotówce. Świadczenie w naturze (`natura_kwota` i samochód
    służbowy) dochodzi do przychodu, ale nie do netto. `autorskie` to część gotówki z praw
    autorskich, z KUP 50% dla umowy z `kup` = tworca."""
    if not umowa.wynagradzany:
        raise NieprawidloweDaneError(
            f"Umowa nr {umowa.id} jest nieodpłatnym powołaniem: osoba nie dostaje "
            "wynagrodzenia od płatnika, więc nie ma jej na liście płac.",
            kod="place.wynagrodzenie",
        )
    if umowa.kod_tytulu is not None and not umowa.zakres:
        raise NieprawidloweDaneError(
            f"Umowa nr {umowa.id} ma kod tytułu {umowa.kod_tytulu}, ale pusty zakres "
            "składek. Uzupełnij zakres umowy (korekta w kartotece) — pozycja bez "
            "zakresu nie mówi, od czego liczyć składki.",
            kod="place.zakres",
        )
    przychod_ppk_po_ustaniu = samochod is None and kartoteka.przychod_ppk_po_ustaniu_umowy(
        umowa.obowiazuje_do, pierwszy, brutto=brutto, natura=natura_kwota, ppk_przychod=ppk_przychod or Decimal(0)
    )
    _sprawdz_dni_przepracowane(
        umowa, dni_przepracowane, pierwszy, ostatni, przychod_ppk_po_ustaniu=przychod_ppk_po_ustaniu
    )
    _sprawdz_zbieg(umowa, podstawa_etatu, pierwszy)
    _sprawdz_stawke_godzinowa(umowa, brutto, godziny, pierwszy, zasilek_platnika=zasilek_platnika)

    stopa: Decimal | None = None
    if "wypadkowe" in umowa.zakres:
        # Stopa za miesiąc wypłaty, czyli okres DRA, w którym składki idą (tak jak stopa właściciela JDG):
        # do dziewięciu ubezpieczonych z rozporządzenia, od dziesięciu z kartoteki (art. 28 ust. 1 i 2 ustawy
        # wypadkowej). Brak stopy to odmowa.
        stopa = podatki_skladki_spoleczne.stopa_wypadkowa_platnika(
            conn, data_wyplaty.replace(day=1), dolicz_wlasciciela=dolicz_wlasciciela
        )

    if wynagrodzenie_chorobowe > brutto:
        raise NieprawidloweDaneError(
            f"Wynagrodzenie za czas choroby ({wynagrodzenie_chorobowe} zł) jest większe "
            f"od brutto pozycji ({brutto} zł). Brutto ma obejmować całe wynagrodzenie, "
            "w tym chorobowe.",
            kod="place.nieobecnosci",
        )
    stawki = obliczenia.Stawki.z_rejestru(pierwszy)
    # Minimalne wynagrodzenie za część miesiąca jest proporcjonalne do godzin wymiaru z dat zatrudnienia
    # (§ 12 ust. 2 rozporządzenia z 29.05.1996), a nie do dni kalendarzowych; za pełny miesiąc to całe minimum.
    # Podstawę FP porównuje się z tym samym progiem.
    godziny_okresu = None
    if dni_przepracowane is not None:
        godziny_okresu = place_ekwiwalent.godziny_wymiaru_w_okresie(
            max(pierwszy, umowa.obowiazuje_od),
            ostatni if umowa.obowiazuje_do is None else min(ostatni, umowa.obowiazuje_do),
        )
    minimum = obliczenia.minimalne_za_okres(
        stawki.minimalne_wynagrodzenie,
        godziny_okresu=godziny_okresu,
        godziny_miesiaca=place_ekwiwalent.godziny_wymiaru_w_okresie(pierwszy, ostatni),
    )
    # Próg FP porównuje podstawę „w przeliczeniu na okres miesiąca” (art. 259 ust. 1 ustawy o rynku pracy
    # i służbach zatrudnienia). Za każdy dzień choroby wynagrodzenie miesięczne maleje o 1/30, więc próg też:
    # pracownik z minimalnym wynagrodzeniem nie wypada z FP przez kilka dni zwolnienia.
    dni_choroby = sum(
        n.liczba_dni for n in lista_plac.nieobecnosci_listy(conn, lista_id) if n.umowa_id == umowa.id
    )
    prog_fp = max(
        Decimal("0"),
        minimum - (stawki.minimalne_wynagrodzenie * dni_choroby / 30).quantize(Decimal("0.01"), rounding=ROUND_UP),
    )
    if dni_przepracowane is not None:
        # Art. 8 ust. 1 ustawy o minimalnym wynagrodzeniu: w niepełnym wymiarze minimum jest proporcjonalne do
        # wymiaru etatu. Za każdy dzień zwolnienia lekarskiego stawka miesięczna maleje o 1/30 (§ 11 ust. 1 i 2
        # rozporządzenia MPiPS z 29.05.1996 r., Dz.U. 2017 poz. 927), a chorobowe z art. 92 Kodeksu pracy jest
        # osobną kwotą. Z minimum za przepracowaną część porównuje się więc brutto bez chorobowego.
        minimum_odmowy = _minimum_przy_wymiarze(umowa, prog_fp)
        placa_za_prace = brutto - wynagrodzenie_chorobowe
        if placa_za_prace < minimum_odmowy:
            raise NieprawidloweDaneError(
                f"Wynagrodzenie {_kwota_tekst(placa_za_prace)} zł za {dni_przepracowane} dni przepracowanych "
                f"(bez wynagrodzenia chorobowego) jest poniżej minimalnego wynagrodzenia proporcjonalnego "
                f"{_kwota_tekst(minimum_odmowy)} zł (minimum za okres pomniejszone o {dni_choroby} dni choroby "
                f"razy wymiar etatu {umowa.wymiar_etatu}). Pozycja nie zostanie zapisana.",
                kod="place.minimalne",
            )

    # Samochód służbowy do celów prywatnych (art. 12 ust. 2a) to natura pracownika.
    natura_samochodu = Decimal("0")
    if samochod is not None:
        if umowa.rodzaj != "umowa_o_prace":
            raise NieprawidloweDaneError(
                "Samochód służbowy do celów prywatnych dotyczy pracownika (art. 12 ust. 2a "
                "ustawy o PIT). Dla tej umowy wpisz natury bez samochodu.",
                kod="place.natura",
            )
        try:
            natura_samochodu = obliczenia.natura_samochodu(
                stawki, samochod, samochod_dni, samochod_odplatnosc
            )
        except ValueError as blad:
            raise NieprawidloweDaneError(str(blad), kod="place.natura") from blad
    natura = natura_kwota + natura_samochodu
    przychod = brutto + natura

    if autorskie and umowa.kup != "tworca":
        raise NieprawidloweDaneError(
            f"Umowa nr {umowa.id} nie ma KUP twórcy. Udział z praw autorskich wymaga umowy "
            "z KUP „tworca” (art. 22 ust. 9 pkt 3 ustawy o PIT).",
            kod="place.kup",
        )
    if autorskie > brutto:
        raise NieprawidloweDaneError(
            f"Udział z praw autorskich ({autorskie} zł) jest większy od wynagrodzenia pozycji "
            f"({brutto} zł).",
            kod="place.kup",
        )
    # KUP twórcy łączy się z zwykłym KUP rodzaju umowy dla reszty przychodu (pracy: stała
    # kwota, zlecenia i dzieła: 20%).
    kup_bazowe = umowa.kup
    if umowa.kup == "tworca":
        kup_bazowe = "podstawowe" if umowa.rodzaj == "umowa_o_prace" else "procent20"
    # Art. 31a ust. 7 ustawy o PIT: po ustaniu stosunku prawnego płatnik pomija oświadczenie z art. 32 ust. 7
    # (KUP podwyższony, 300 zł), więc zostaje KUP podstawowy 250 zł. Wniosek z art. 32 ust. 6 (KUP brak) działa dalej.
    if przychod_ppk_po_ustaniu and kup_bazowe == "podwyzszone":
        kup_bazowe = "podstawowe"

    pesel = kartoteka.pesel_osoby(conn, umowa.ubezpieczony_id)
    # Narastanie roku ze zatwierdzonych list: przychód według roku wypłaty podaje wołający.
    # Podstawa emerytalna i rentowa dostaje tylko resztę rocznego limitu, a nadwyżka nie idzie
    # do składek emerytalnej i rentowej (art. 19 ust. 1 u.s.u.s.).
    podstawa_zatw, dochod_zatw = _narastajaco(conn, umowa, rok_wyplaty=data_wyplaty.year)
    ograniczenie_roczne = _ograniczenie_roczne(data_wyplaty)
    urodzenie = kartoteka.data_urodzenia_z_pesel(pesel)
    ppk_uczestniczy, uwaga_ppk = _ppk_w_liscie(umowa, urodzenie=urodzenie, data_wyplaty=data_wyplaty)
    # Zlecenie, dzieło i powołanie z kwotą należności do progu z rejestru (art. 30 ust. 1 pkt 5a) idą ryczałtem 12%, bez KUP
    # i bez pomniejszenia. Ryczałt nie łączy się z zasiłkiem ani z KUP twórcy w tej samej pozycji.
    # Zlecenie, dzieło albo powołanie nierezydenta idzie ryczałtem 20 % (art. 29 ust. 1 pkt 1), zamiast zaliczki jak dla
    # rezydenta. Ten sam wpis rezydencji czyta zestawienie IFT, więc lista i IFT nie rozjadą się.
    nierezydent = _ryczalt_nierezydenta(conn, umowa)
    ryczalt = not nierezydent and kartoteka.pozycja_idzie_ryczaltem(
        conn,
        umowa_id=umowa.id,
        miesiac_naleznosci=pierwszy.strftime("%Y-%m"),
        przychod=przychod,
        gotowka=brutto,
    )
    nazwa = _NAZWA_RODZAJU_NALEZNOSCI.get(umowa.rodzaj, "Umowa")
    if not (ryczalt or nierezydent):
        # Limit KUP członka zarządu (art. 22 ust. 2 pkt 2) dotyczy pozycji na skali. Ryczałt 12 % i 20 % nierezydenta
        # nie ma KUP, więc przychód u innego płatnika go nie rusza.
        _sprawdz_zarzad_u_innego_platnika(umowa)
    if (ryczalt or nierezydent) and zasilek_platnika:
        stawka, podstawa = (
            ("12 %", "art. 30 ust. 1 pkt 5a ustawy o PIT")
            if ryczalt
            else ("20 % nierezydenta", "art. 29 ust. 1 pkt 1 ustawy o PIT")
        )
        raise NieprawidloweDaneError(
            f"{nazwa} z należnością {przychod} zł idzie ryczałtem {stawka}, a w tej samej pozycji jest zasiłek "
            f"płatnika {zasilek_platnika} zł. Program nie rozlicza w jednej pozycji zasiłku płatnika i należności "
            f"z ryczałtem {stawka} ({podstawa}), więc tę osobę za ten miesiąc trzeba rozliczyć poza programem.",
            kod="place.ryczalt",
        )
    if (ryczalt or nierezydent) and autorskie:
        raise NieprawidloweDaneError(
            f"{nazwa} z należnością {przychod} zł idzie ryczałtem, bez KUP. Udział z praw "
            "autorskich nie łączy się z ryczałtem w tej samej pozycji.",
            kod="place.ryczalt",
        )
    wykorzystane = lista_plac.zwolniono_narastajaco_osoby(
        conn, umowa.ubezpieczony_id, rok=data_wyplaty.year
    )
    # Przychód PPK tej listy (wpłaty pracodawcy z przekazań) stoi w limicie zwolnienia obok wynagrodzenia.
    # Lista sprzed migracji 0217 wlicza własną wpłatę w miesiącu wypłaty, więc bierze ją z własnej kwoty.
    przychod_ppk: Decimal = (
        ppk_przychod
        if ppk_przychod is not None
        else obliczenia.ppk_pracodawcy_kwota(
            stawki,
            brutto=przychod,
            wynagrodzenie_chorobowe=wynagrodzenie_chorobowe,
            zakres=umowa.zakres,
            ppk_uczestniczy=ppk_uczestniczy,
        )
    )
    if (ryczalt or nierezydent) and przychod_ppk:
        # Ryczałt nie łączy się z przychodem PPK w tej samej pozycji. Bez tej odmowy `wylicz` rzuciłoby
        # ValueError, którego lista nie łapie.
        raise NieprawidloweDaneError(
            f"{nazwa} z należnością {przychod} zł idzie ryczałtem, a w tej samej pozycji jest przychód PPK "
            f"{przychod_ppk} zł. Ryczałt nie łączy się z PPK: program nie rozdzieli tej pozycji.",
            kod="place.ryczalt",
        )
    przychod_zwolnienia = przychod + przychod_ppk
    # Przychodu opodatkowanego ryczałtem 12 % i 20 % nie zwalnia się z pkt 148 ani 152–154 (art. 21 ust. 39
    # i art. 30 ust. 10 ustawy o PIT). Zero idzie też do limitu roku, więc ryczałt nie zabiera limitu następnym pozycjom tej osoby.
    zwolniony = (
        Decimal("0")
        if ryczalt or nierezydent
        else _zwolnienie_mlodych(
            umowa,
            brutto=przychod_zwolnienia,
            data_wyplaty=data_wyplaty,
            urodzenie=urodzenie,
            stawki=stawki,
            wykorzystane=wykorzystane,
        )
    )
    # Po ustaniu umowy płatnik pomija też oświadczenie o zwolnieniu z art. 21 ust. 1 pkt 152–154 (art. 31a ust. 7 i 8
    # ustawy o PIT), tak jak PIT-2 i wniosek z art. 31c. Pkt 148 zostaje.
    zwolniony_152 = (
        Decimal("0")
        if ryczalt or nierezydent or przychod_ppk_po_ustaniu
        else _zwolnienie_152_154(
            umowa,
            brutto=przychod_zwolnienia - zwolniony,
            data_wyplaty=data_wyplaty,
            urodzenie=urodzenie,
            plec=obliczenia.plec_z_pesel(pesel),
            stawki=stawki,
            wykorzystane=wykorzystane + zwolniony,
        )
    )
    # Zasiłek macierzyński (art. 21 ust. 1 pkt 148 lit. e i pkt 152–154 lit. d) stoi w tym samym rocznym limicie
    # co wynagrodzenie. Wynagrodzenie i wpłata PPK idą pierwsze, więc zasiłek dostaje resztę limitu.
    zasilek_zw_148 = _zwolnienie_mlodych(
        umowa,
        brutto=zasilek_macierzynski,
        data_wyplaty=data_wyplaty,
        urodzenie=urodzenie,
        stawki=stawki,
        wykorzystane=wykorzystane + zwolniony + zwolniony_152,
    )
    zasilek_zw_152 = Decimal("0") if przychod_ppk_po_ustaniu else _zwolnienie_152_154(
        umowa,
        brutto=zasilek_macierzynski - zasilek_zw_148,
        data_wyplaty=data_wyplaty,
        urodzenie=urodzenie,
        plec=obliczenia.plec_z_pesel(pesel),
        stawki=stawki,
        wykorzystane=wykorzystane + zwolniony + zwolniony_152 + zasilek_zw_148,
    )
    zwolniony += zasilek_zw_148
    zwolniony_152 += zasilek_zw_152
    # Roczny limit KUP twórcy (art. 22 ust. 9a): pierwszy przedział skali, pomniejszony o KUP
    # twórcy już zatwierdzone w roku wypłaty. Przycięcie jest wynikiem przepisu, nie zgadywaniem.
    limit_kup = None
    if autorskie:
        # Art. 22 ust. 9a: KUP z ust. 9 pkt 1–3 (pracownik i twórca) razem nie przekraczają pierwszego progu
        # skali w roku. Art. 22 ust. 9aa dokłada przychód zwolniony ze stosunku pracy. Limit dla części
        # autorskiej to to, co zostaje po KUP i zwolnieniu z innych pozycji oraz z tej pozycji.
        zajete = lista_plac.obciazenie_limitu_kup_roku(
            conn, umowa.ubezpieczony_id, rok=data_wyplaty.year
        )
        # Stały KUP pracownika (art. 22 ust. 2) nie jest w ust. 9 pkt 1–3, więc limitu z ust. 9a nie zajmuje.
        # Zasiłek macierzyński nie jest przychodem ze stosunku pracy, więc jego zwolnienie tu nie wchodzi.
        zwolniony_pracy = (
            zwolniony + zwolniony_152 - zasilek_zw_148 - zasilek_zw_152
            if umowa.rodzaj == "umowa_o_prace"
            else Decimal("0")
        )
        limit_kup = max(Decimal("0"), stawki.prog_skali - zajete - zwolniony_pracy)

    # Znacznik FEP z kartoteki osoby (art. 35 ust. 2 ustawy o emeryturach pomostowych): brak wpisu to brak składki.
    fep_aktywny = _fep_za_miesiac(
        place_fep.odczytaj(conn, umowa.ubezpieczony_id), umowa, pierwszy, ostatni, przychod
    )

    # Kolejna pozycja tej samej osoby w tym samym miesiącu wypłaty dostaje sumy pozycji z list zatwierdzonych
    # i tej listy: stały KUP tego samego tytułu, pomniejszenie z art. 31b, podstawę i składkę FP. Pozycja sprzed
    # migracji 0268 z PIT-2 nie ma zapisanego pomniejszenia, więc jej wykorzystania nie da się odtworzyć: program
    # zatrzymuje się, zamiast zgadywać. Bez PIT-2 pomniejszenia nie ma i ta blokada nie dotyczy.
    suma_miesiaca = lista_plac.sumy_miesiaca_osoby(
        conn, umowa.ubezpieczony_id, miesiac=data_wyplaty.strftime("%Y-%m"),
        rodzaj=umowa.rodzaj, lista_id=lista_id,
    )
    if suma_miesiaca.pomniejszenie_nieznane and umowa.pit2:
        raise NieprawidloweDaneError(
            f"Osoba ma w {data_wyplaty:%Y-%m} pozycję z PIT-2 sprzed migracji 0268, bez zapisanego pomniejszenia "
            "z art. 31b. Program nie zgaduje, ile z niego już wykorzystano, więc nowej pozycji z PIT-2 za ten "
            "miesiąc nie policzy. Rozlicz ten miesiąc poza programem albo zgłoś to właścicielowi.",
            kod="place.miesiac",
        )

    obnizenie = umowa.rodzaj in ("umowa_o_prace", "umowa_zlecenia") and not (ryczalt or nierezydent)
    przed_miesiaca = None
    if obnizenie:
        przed_miesiaca = _przed_miesiaca(
            conn, umowa, miesiac_naleznosci=pierwszy.strftime("%Y-%m"), rok_wyplaty=data_wyplaty.year
        )
        if przed_miesiaca is not None and (autorskie or przed_miesiaca.autorskie):
            raise NieprawidloweDaneError(
                "Druga wypłata w miesiącu z KUP twórcy nie jest jeszcze liczona narastająco: limit "
                "art. 83 nie obejmuje tego KUP w sumie miesiąca. Wpisz tę należność na listę tego miesiąca "
                "bez udziału z praw autorskich albo przenieś KUP twórcy na inny miesiąc.",
                kod="place.kup",
            )

    def wylicz(*, pit2: bool, bez_zaliczki: bool) -> obliczenia.WynikPozycji:
        return obliczenia.wylicz(
            brutto=przychod,
            zwolnienie_fp=umowa.zwolnienie_fp,
            zwolnienie_fp_data=umowa.zwolnienie_fp_data,
            wynagrodzenie_chorobowe=wynagrodzenie_chorobowe,
            zasilek_platnika=zasilek_platnika,
            zakres=umowa.zakres,
            kup=kup_bazowe,
            pit2=pit2,
            stopa_wypadkowa=stopa,
            plec=obliczenia.plec_z_pesel(pesel),
            urodzenie=urodzenie,
            pierwszy_dzien=pierwszy,
            stawki=stawki,
            zwolniony=zwolniony,
            zwolniony_152_154=zwolniony_152,
            zwolniony_zasilek_148=zasilek_zw_148,
            zwolniony_zasilek_152_154=zasilek_zw_152,
            ryczalt=ryczalt,
            ryczalt_nierezydent=nierezydent,
            ppk_uczestniczy=ppk_uczestniczy,
            ppk_przychod=przychod_ppk,
            natura=natura,
            autorskie=autorskie,
            limit_kup_autorski=limit_kup,
            pit2_platnikow=umowa.pit2_platnikow,
            bez_zaliczki=bez_zaliczki,
            limit_er=max(Decimal(0), ograniczenie_roczne - podstawa_zatw),
            limit_chorobowej=_limit_chorobowej(
                umowa, data_wyplaty.replace(day=1), podstawa_przed=suma_miesiaca.podstawa_chorobowa_dobrowolna
            ),
            dochod_narastajaco_przed=dochod_zatw,
            minimum_za_okres=prog_fp,
            fep_aktywny=fep_aktywny,
            art_41=umowa.rodzaj != "umowa_o_prace",
            kup_staly_przed=suma_miesiaca.kup_staly,
            pomniejszenie_przed=suma_miesiaca.pomniejszenie_pit2,
            podstawa_przed_calosc=suma_miesiaca.podstawa,
            fp_podstawa_przed=suma_miesiaca.podstawa_fp,
            fp_przed=suma_miesiaca.fp_fs,
            # Art. 83 ust. 1 obejmuje umowę o pracę i zlecenie (nie ryczałt, nie powołanie bez umowy o pracę).
            # Zwolnienie z art. 21 ust. 1 pkt 148 i 152–154 nie wyłącza obniżenia: ust. 2a tego przepisu
            # obniża składkę od części wolnej do zaliczki bez zwolnienia.
            obnizenie_art_83=obnizenie,
            # Zaliczka z art. 83 ust. 2b ma PIT-2 z oświadczenia tej umowy, także gdy wniosek z art. 31c
            # wyłącza pomniejszenie w zaliczce PIT tej pozycji.
            # Gdy inna umowa tej osoby zużyła już w miesiącu pomniejszenie, 1/12 nie odejmuje się drugi raz.
            pit2_art_83=umowa.pit2 and (przed_miesiaca is not None or suma_miesiaca.pomniejszenie_pit2 == 0),
            miesiac_przed=przed_miesiaca,
        )

    # Art. 31a ust. 7 ustawy o PIT: po ustaniu stosunku prawnego płatnik przy obliczaniu zaliczki pomija wnioski
    # i oświadczenia złożone wcześniej (wniosek z art. 31c, PIT-2). Pozycja z samym przychodem PPK po ustaniu
    # umowy liczy się więc bez nich: zaliczka 12 % z przychodu, bez pomniejszenia.
    wynik = wylicz(pit2=umowa.pit2 and not przychod_ppk_po_ustaniu, bez_zaliczki=False)
    # Wniosek z art. 31c: dopóki dochód u tego płatnika w roku (łącznie z tą pozycją) nie przekroczy
    # progu, zaliczki się nie pobiera. Po przekroczeniu zaliczki liczy się bez pomniejszenia z art. 31b.
    if umowa.wniosek_31c and not (ryczalt or nierezydent or przychod_ppk_po_ustaniu):
        przed = lista_plac.suma_roku_wyplaty_osoby(
            conn, umowa.ubezpieczony_id, rok=data_wyplaty.year, kolumna="podstawa_pit"
        )
        if przed + wynik.podstawa_pit <= stawki.wniosek_31c_prog_dochodu:
            wynik = wylicz(pit2=umowa.pit2, bez_zaliczki=True)
        else:
            wynik = wylicz(pit2=False, bez_zaliczki=False)

    if wynik.netto < Decimal("0") and przychod_ppk_po_ustaniu and umowa.obowiazuje_do is not None:
        # Płatnik wpłaca zaliczkę z własnych środków, a ujemne netto staje się należnością od uczestnika.
        # Bez wyraźnego potwierdzenia pozycji nie zapisuje się, bo program nie zgaduje, kto ma tę kwotę zapłacić.
        if not potwierdz_naleznosc_ppk:
            raise NieprawidloweDaneError(
                f"Umowa nr {umowa.id} skończyła się {umowa.obowiazuje_do.isoformat()}, przed miesiącem należności, "
                f"a pozycja ma tylko przychód PPK z przekazania ({przychod_ppk} zł). "
                f"Stały KUP {wynik.kup_staly} zł zostawia podstawę zaliczki {wynik.podstawa_pit} zł, a zaliczka "
                f"({wynik.zaliczka} zł) nie ma z czego być pobrana, bo wynagrodzenia w tym miesiącu nie ma. "
                "Pozycja zapisze się tylko z potwierdzeniem: płatnik wpłaci zaliczkę z własnych środków, a "
                f"{-wynik.netto} zł stanie się należnością od uczestnika, nie wypłatą. Potwierdź: w CLI opcją "
                "--potwierdz-naleznosc-ppk, w oknie polem „Płatnik wpłaca zaliczkę z własnych środków”, na stronie "
                "tym samym polem. Drugą drogą jest nie dopisywać tej pozycji: wtedy lista nie przejdzie kontroli "
                "przychodu PPK. Wniosek z art. 31c ani PIT-2 nie zmieniają tej zaliczki: po ustaniu stosunku "
                "prawnego płatnik pomija wnioski i oświadczenia złożone wcześniej (art. 31a ust. 7 ustawy o PIT).",
                kod="place.ppk",
            )
    elif wynik.netto < Decimal("0") and natura == 0 and przychod_ppk > 0:
        raise NieprawidloweDaneError(
            f"Gotówka z pozycji ({brutto} zł) nie wystarcza na zaliczkę od przychodu PPK z przekazania "
            f"({przychod_ppk} zł). Zaliczka idzie z wynagrodzenia w tym miesiącu, więc wpisz wynagrodzenie "
            "w gotówce tej umowy.",
            kod="place.ppk",
        )
    elif wynik.netto < Decimal("0"):
        raise NieprawidloweDaneError(
            f"Gotówka z pozycji ({brutto} zł) nie wystarcza na składki i zaliczkę od świadczeń "
            f"w naturze ({natura} zł). Natura nie jest wypłacana, więc składki i zaliczka idą z gotówki: "
            "zmniejsz natura albo podnieś wynagrodzenie w gotówce.",
            kod="place.natura",
        )

    _sprawdz_progi(
        podstawa_er=podstawa_zatw + wynik.podstawa_er,
        ograniczenie_roczne=ograniczenie_roczne,
        rok=data_wyplaty.year,
    )
    return wynik, uwaga_ppk


def utworz_liste_plac(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    miesiac_tekst: str,
    data_wyplaty_tekst: str,
    numer_tekst: str = "",
    nieobecnosci: str = "brak",
) -> int:
    """Otwiera listę płac za miesiąc należności z datą wypłaty. Status `roboczy`;
    pozycje dochodzą osobno, zatwierdzenie zamyka dokument."""
    if nieobecnosci not in lista_plac.NIEOBECNOSCI_WARTOSCI:
        raise NieprawidloweDaneError(ODMOWA_NIEOBECNOSCI, kod="place.nieobecnosci")
    pierwszy, _ = kartoteka.granice_miesiaca(miesiac_tekst.strip())
    data_wyplaty = _data(data_wyplaty_tekst, "Data wypłaty")
    with operacja(conn, kontekst), transakcja(conn):
        id_nowy = lista_plac.wstaw_liste(
            conn,
            miesiac_naleznosci=pierwszy.strftime("%Y-%m"),
            data_wyplaty=data_wyplaty,
            numer=numer_tekst,
            nieobecnosci=nieobecnosci,
        )
        dziennik.zapisz(
            conn,
            operacja="lista_plac_utworzona",
            encja="lista_plac",
            encja_id=id_nowy,
            dane_po={
                "miesiac_naleznosci": pierwszy.strftime("%Y-%m"),
                "data_wyplaty": data_wyplaty.isoformat(),
                "numer": numer_tekst.strip(),
                "nieobecnosci": nieobecnosci,
                "status": STATUS_ROBOCZY,
            },
        )
        return id_nowy


@dataclass(frozen=True)
class WynikPozycjiListy:
    """Dopisana pozycja i uwagi, które nie są odmową, a zmieniają skutek pozycji (np. zero wpłat PPK z wieku).
    Uwagi wracają w wyniku, więc okno, strona i CLI pokazują je tak samo."""

    id: int
    uwagi: tuple[str, ...]


def dodaj_pozycje_listy_plac(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    lista_id: int,
    umowa_id: int,
    brutto_tekst: str,
    data_rachunku_tekst: str | None = None,
    godziny_tekst: str | None = None,
    natura_tekst: str = "",
    samochod: str | None = None,
    samochod_dni_tekst: str = "",
    samochod_odplatnosc_tekst: str = "",
    autorskie_tekst: str = "",
    dni_przepracowane_tekst: str | None = None,
    potwierdz_naleznosc_ppk: bool = False,
) -> WynikPozycjiListy:
    """Dopisuje pozycję do roboczej listy. Wejścia i odmowy opisuje `_dodaj_pozycje_bez_plikow`; tu dochodzą
    ostrzeżenia o plikach DRA, które zmiana nazw wykonuje dopiero po zapisie w bazie."""
    # Odczyt listy i pozycji idzie pod tą samą blokadą co zapis: inaczej zatwierdzenie może zmienić listę po odczycie.
    with transakcja(conn):
        wynik = _dodaj_pozycje_bez_plikow(
            cfg,
            conn,
            kontekst=kontekst,
            lista_id=lista_id,
            umowa_id=umowa_id,
            brutto_tekst=brutto_tekst,
            data_rachunku_tekst=data_rachunku_tekst,
            godziny_tekst=godziny_tekst,
            natura_tekst=natura_tekst,
            samochod=samochod,
            samochod_dni_tekst=samochod_dni_tekst,
            samochod_odplatnosc_tekst=samochod_odplatnosc_tekst,
            autorskie_tekst=autorskie_tekst,
            dni_przepracowane_tekst=dni_przepracowane_tekst,
            potwierdz_naleznosc_ppk=potwierdz_naleznosc_ppk,
        )
    return WynikPozycjiListy(id=wynik.id, uwagi=wynik.uwagi + _uwagi_plikow_po_zmianie(cfg, conn, lista_id))


def _dodaj_pozycje_bez_plikow(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    lista_id: int,
    umowa_id: int,
    brutto_tekst: str,
    data_rachunku_tekst: str | None = None,
    godziny_tekst: str | None = None,
    natura_tekst: str = "",
    samochod: str | None = None,
    samochod_dni_tekst: str = "",
    samochod_odplatnosc_tekst: str = "",
    autorskie_tekst: str = "",
    dni_przepracowane_tekst: str | None = None,
    potwierdz_naleznosc_ppk: bool = False,
) -> WynikPozycjiListy:
    """Liczy pozycję dla umowy i dopisuje ją do roboczej listy. Wynik niesie `id` pozycji i uwagi bez odmowy
    (np. zero wpłat PPK z wieku 55+ bez wniosku). `brutto_tekst` to wynagrodzenie
    w gotówce (0 tylko przy zasiłku płatnika w tym miesiącu); `natura_tekst` to świadczenie w naturze bez samochodu, `samochod` to silnik
    samochodu służbowego (`SILNIKI_SAMOCHODU`), `samochod_dni_tekst` to dni prywatnego użycia
    w części miesiąca (pusto = cały miesiąc), `autorskie_tekst` to część gotówki z praw autorskich.
    `godziny_tekst` (zlecenie) jest wejściem pozycji, wymaganym tylko tam, gdzie przepis je wymaga.
    Podstawa z etatu (zbieg z etatem) idzie z kartoteki podstaw osoby, nie z wejścia pozycji.
    Pusta kwota to zero. Odmowy: lista
    zatwierdzona, umowa nieistniejąca albo nieobejmująca miesiąca, brak stopy, brak
    reguły na rok, 30-krotność narastająco, data rachunku przy wynagrodzeniu pracownika,
    zasiłek w pozycji ryczałtowanej. Data rachunku (opcjonalna) jest dowodem kosztu zlecenia
    i zarządu w KPiR; pusta to dowód dzień zatwierdzenia listy.
    `potwierdz_naleznosc_ppk` przyjmuje pozycję z przychodem PPK po ustaniu umowy, której zaliczkę płatnik
    wpłaci z własnych środków: ujemne netto idzie wtedy do należności od uczestnika, a wypłata to 0."""
    lista = lista_plac.odczytaj_liste(conn, lista_id)
    if lista is None:
        raise NieprawidloweDaneError(
            f"Nie ma listy płac nr {lista_id}.", kod="place.lista"
        )
    if lista.status != STATUS_ROBOCZY:
        raise NieprawidloweDaneError(
            f"Lista płac nr {lista_id} jest zatwierdzona i pozycji nie zmienia "
            "(tak wygląda lista, która poszła do DRA i PIT). Otwórz nową listę.",
            kod="place.lista",
        )
    umowa = kartoteka.pobierz_umowe(conn, umowa_id)
    if umowa is None:
        raise NieprawidloweDaneError(
            f"Nie ma umowy płacowej nr {umowa_id}.", kod="place.umowa"
        )
    _sprawdz_dzielo_na_rzecz_pracodawcy(umowa)
    zasilek_platnika = _zasilek_platnika_umowy(conn, umowa_id, lista.miesiac_naleznosci)
    zasilek_macierzynski = _zasilek_macierzynski_umowy(conn, umowa_id, lista.miesiac_naleznosci)
    if lista_plac.zasilek_w_zatwierdzonej_liscie(conn, umowa_id, lista.miesiac_naleznosci, lista_id=lista_id) is not None:
        # Zasiłek za miesiąc wypłaca się raz: zatwierdzona lista tej umowy go już niesie, więc ta pozycja liczy się bez niego.
        zasilek_platnika = zasilek_macierzynski = Decimal(0)
    okres_wyplaty = _okres_wyplaty(lista.data_wyplaty)
    # Przychód PPK z wpłat przekazanych w miesiącu wypłaty (art. 11 ust. 1 ustawy o PIT) dopisuje się do
    # pozycji tej umowy w tej liście. Lista sprzed migracji 0217 nie ma przychodu z przekazań.
    ppk_przychod: Decimal | None = None
    if lista.ppk_od_nastepnego:
        ppk_przychod = lista_plac.przychod_ppk_z_przekazan(conn, okres_wyplaty).get(umowa_id, Decimal(0))
        if ppk_przychod > 0 and lista_plac.pozycja_z_przychodem_ppk_w_zatwierdzonej_liscie(
            conn, umowa_id, okres_wyplaty, lista_id=lista_id
        ) is not None:
            # Przychód z tej wpłaty już wchodzi do zatwierdzonej listy z wypłatą w tym miesiącu. Przychód z jednej
            # wpłaty wchodzi do jednej listy, więc ta pozycja liczy się z przychodem PPK równym 0.
            ppk_przychod = Decimal(0)
    ma_przychod_ppk = ppk_przychod is not None and ppk_przychod > 0
    # Zasiłek płatnika albo przychód PPK bez wynagrodzenia w miesiącu to pozycja z brutto 0.
    brutto = (
        _nieujemna_kwota(brutto_tekst, "Brutto")
        if zasilek_platnika or ma_przychod_ppk
        else _kwota(brutto_tekst, "Brutto")
    )
    data_rachunku: date | None = None
    if data_rachunku_tekst is not None and data_rachunku_tekst.strip():
        data_rachunku = _data(data_rachunku_tekst, "Data rachunku")
        if umowa.rodzaj == "umowa_o_prace":
            raise NieprawidloweDaneError(
                "Data rachunku dotyczy zlecenia i członka zarządu (art. 22 ust. 6b ustawy o PIT). "
                "Wynagrodzenie pracownika ma koszt w miesiącu należności (art. 22 ust. 6ba), "
                "więc pozycja pracownika nie ma rachunku.",
                kod="place.ksiegowanie",
            )
    godziny = (
        None if godziny_tekst is None or not godziny_tekst.strip() else _kwota_grosze(godziny_tekst, "Godziny")
    )
    dni_przepracowane: int | None = None
    if dni_przepracowane_tekst is not None and dni_przepracowane_tekst.strip():
        if not dni_przepracowane_tekst.strip().isdigit() or not 1 <= int(dni_przepracowane_tekst) <= 31:
            raise NieprawidloweDaneError(
                "Dni przepracowane to liczba całkowita od 1 do 31.", kod="place.dni"
            )
        dni_przepracowane = int(dni_przepracowane_tekst)
    ekwiwalent = lista_plac.ekwiwalent_listy(conn, lista_id, umowa_id)
    if ekwiwalent is not None:
        if ekwiwalent.podstawa_miesieczna is None:
            raise NieprawidloweDaneError(
                "Ekwiwalent za urlop tej umowy liczono od sumy 12 miesięcy, sprzed poprawki. Wpisz go ponownie "
                "z miesięczną podstawą (§ 15-17) na tej roboczej liście: program nie przelicza starej kwoty sam.",
                kod="place.ekwiwalent",
            )
        # Ekwiwalent za urlop (art. 171 § 4 Kodeksu pracy) to wynagrodzenie tej wypłaty: składki i zaliczka liczą się od sumy.
        brutto += ekwiwalent.kwota
    pierwszy, ostatni = kartoteka.granice_miesiaca(lista.miesiac_naleznosci)
    podstawa_etatu = _podstawa_z_etatu(conn, umowa, pierwszy)
    natura_kwota = _kwota(natura_tekst, "Natura") if natura_tekst.strip() else Decimal("0")
    autorskie = _kwota(autorskie_tekst, "Udział z praw autorskich") if autorskie_tekst.strip() else Decimal("0")
    samochod_dni: int | None = None
    if samochod_dni_tekst.strip():
        if samochod is None:
            raise NieprawidloweDaneError(
                "Dni prywatnego użycia dotyczą samochodu służbowego: wpisz też jego silnik.",
                kod="place.natura",
            )
        if not samochod_dni_tekst.strip().isdigit():
            raise NieprawidloweDaneError(
                "Dni prywatnego użycia to liczba całkowita od 1 do 30.", kod="place.natura"
            )
        samochod_dni = int(samochod_dni_tekst.strip())
    samochod_odplatnosc = Decimal("0")
    if samochod_odplatnosc_tekst.strip():
        if samochod is None:
            raise NieprawidloweDaneError(
                "Odpłatność za samochód dotyczy samochodu służbowego: wpisz też jego silnik.",
                kod="place.natura",
            )
        samochod_odplatnosc = _kwota(samochod_odplatnosc_tekst, "Odpłatność za samochód")
    wynik, uwaga_ppk = _licz_pozycje(
        conn,
        umowa=umowa,
        lista_id=lista_id,
        brutto=brutto,
        wynagrodzenie_chorobowe=_wynagrodzenie_chorobowe(conn, lista_id, umowa_id),
        zasilek_platnika=zasilek_platnika,
        zasilek_macierzynski=zasilek_macierzynski,
        pierwszy=pierwszy,
        ostatni=ostatni,
        data_wyplaty=lista.data_wyplaty,
        podstawa_etatu=podstawa_etatu,
        godziny=godziny,
        dolicz_wlasciciela=cfg.forma_prawna == "jdg",
        natura_kwota=natura_kwota,
        samochod=samochod,
        samochod_dni=samochod_dni,
        autorskie=autorskie,
        dni_przepracowane=dni_przepracowane,
        samochod_odplatnosc=samochod_odplatnosc,
        ppk_przychod=ppk_przychod,
        potwierdz_naleznosc_ppk=potwierdz_naleznosc_ppk,
    )
    kwoty = {pole: getattr(wynik, pole) for pole in (*lista_plac.KWOTY_POZYCJI, *lista_plac.KWOTY_MIESIECZNE)}
    # Ujemne netto nie mieści się w kolumnie wypłaty (CHECK tylko na cyfry): wypłata to 0, a kwota
    # ujemnego netto idzie do należności od uczestnika. Dodatnie netto zostaje bez zmian.
    naleznosc = max(Decimal(0), -wynik.netto)
    kwoty["netto"] = max(Decimal(0), wynik.netto)
    podstawa = _podstawa_zaliczki(conn, umowa)
    stan = lista_plac.stan_zatwierdzonych_osoby(conn, umowa.ubezpieczony_id, lata=_lata_listy(lista))
    uwagi: tuple[str, ...] = () if uwaga_ppk is None else (uwaga_ppk,)
    if zasilek_platnika > 0:
        uwagi += uslugi_zus.uwagi_zasilku_przy_pozycji(cfg, conn, umowa_id, lista.miesiac_naleznosci, okres_wyplaty)
    with operacja(conn, kontekst), transakcja(conn):
        try:
            id_nowy = lista_plac.wstaw_pozycje(
                conn,
                lista_plac_id=lista_id,
                umowa_id=umowa_id,
                kwoty=kwoty,
                data_rachunku=data_rachunku,
                godziny=godziny,
                dni_przepracowane=dni_przepracowane,
                podstawa_zaliczki=podstawa,
                rodzaj_umowy=umowa.rodzaj,
                stan_zatwierdzonych=stan,
                podstawa_chorobowa=wynik.podstawa_chorobowa,
                # Punkt z karty zwolnienia liczony przy tej pozycji; PIT-11 bierze go z pozycji, nie z karty później.
                rodzaj_152_154=umowa.zwolnienie_art21 if kwoty["zwolniony_152_154"] > 0 else None,
                # Ryczałt 12 % ustalony przy liczeniu; kartoteka później go nie zmienia (migracja 0404).
                ryczalt_zlecenia=wynik.ryczalt_zlecenia,
                naleznosc_od_uczestnika=naleznosc,
                zwolniona_fp=wynik.zwolniony_fp_fgsp,
            )
        except sqlite3.IntegrityError as blad:
            raise NieprawidloweDaneError(
                f"Baza odrzuciła pozycję listy (umowa {umowa_id} jest już na tej "
                f"liście?): {blad}", kod="place.baza"
            ) from blad
        dziennik.zapisz(
            conn,
            operacja="pozycja_listy_plac_dodana",
            encja="pozycja_listy_plac",
            encja_id=id_nowy,
            dane_po={
                "lista_plac_id": lista_id,
                "umowa_placowa_id": umowa_id,
                **{pole: str(kwota) for pole, kwota in kwoty.items()},
                "podstawa_zaliczki": podstawa,
                "podstawa_chorobowa": str(wynik.podstawa_chorobowa),
                "ryczalt_zlecenia": str(int(wynik.ryczalt_zlecenia)),
                "naleznosc_od_uczestnika": str(naleznosc),
                "data_rachunku": None if data_rachunku is None else data_rachunku.isoformat(),
                "podstawa_etatu": None if podstawa_etatu is None else str(podstawa_etatu),
                "godziny": None if godziny is None else str(godziny),
                "samochod_odplatnosc": str(samochod_odplatnosc),
                "uwaga_ppk": uwaga_ppk,
            },
        )
    return WynikPozycjiListy(id=id_nowy, uwagi=uwagi)


#: Rodzaje nieobecności z listy, które program liczy i zgłasza w RSA: nazwa z CLI
#: i wejścia usługi -> kod świadczenia/przerwy z wykazu ZUS.
RODZAJE_NIEOBECNOSCI: dict[str, str] = {
    "choroba": lista_plac.KOD_SWIADCZENIA_CHOROBA,
}


def _wynagrodzenie_chorobowe(conn: sqlite3.Connection, lista_id: int, umowa_id: int) -> Decimal:
    """Suma wynagrodzenia za czas choroby wpisanego na tę listę dla tej umowy.
    Liczy ją `dodaj_pozycje_listy_plac`, więc sumy nie wpisuje wołający."""
    return sum(
        (
            n.kwota
            for n in lista_plac.nieobecnosci_listy(conn, lista_id)
            if n.umowa_id == umowa_id
        ),
        Decimal(0),
    )


#: Kody zasiłków, które ZUSRSA przyjmuje: macierzyński 311, 319, 327, opiekuńczy 312, chorobowy 313,
#: wypadkowy 314 (załącznik nr 24, część XI).
#: (Dz.U. 2026 poz. 518, załącznik nr 24, część XI). Zasiłek wypłacany przez ZUS (płatnik do 20) idzie kodem i
#: okresem; płatnik powyżej 20 podaje też dni i kwotę (art. 61 ust. 1 pkt 1 ustawy zasiłkowej).
#: Okno i strona zgłaszają domyślnie 313 (kod formularza); pozostałe kody wybiera się w formularzu i w CLI.
KOD_ZASILKU_ZUS = "313"
OPISY_KODOW_ZASILKU_ZUS: tuple[tuple[str, str], ...] = (
    ("313", "313 chorobowy"),
    ("314", "314 wypadkowy"),
    ("311", "311 macierzyński (urlop macierzyński)"),
    ("319", "319 macierzyński (urlop rodzicielski)"),
    ("327", "327 macierzyński (urlop ojcowski)"),
    ("312", "312 opiekuńczy"),
)
#: Rodzaje opieki z art. 32 ust. 1 ustawy zasiłkowej, z opisami dla okna i formularza.
OPISY_RODZAJOW_OPIEKI: tuple[tuple[str, str], ...] = (
    ("dziecko_do_8", "dziecko do 8 lat (art. 32 ust. 1 pkt 1)"),
    ("chore_dziecko_do_14", "chore dziecko do 14 lat (pkt 2)"),
    ("dziecko_niepelnosprawne_2a", "dziecko z orzeczeniem o znacznym stopniu niepełnosprawności, chore (pkt 2a)"),
    ("dziecko_niepelnosprawne_2b", "dziecko z orzeczeniem o znacznym stopniu niepełnosprawności (pkt 2b)"),
    ("inny_czlonek", "inny członek rodziny (pkt 3)"),
)


#: Przypadki art. 31, których program nie liczy, z opisami dla okna i formularza.
OPISY_PRZYPADKOW_ART_31: tuple[tuple[str, str], ...] = tuple(place_zasilki.PRZYPADKI_ART_31.items())
#: Przyczyny z art. 11 ust. 2 dla zasiłku chorobowego 313, z opisami dla okna i formularza.
OPISY_PRZYCZYN_ART_11_2: tuple[tuple[str, str], ...] = tuple(place_zasilki.PRZYCZYNY_ART_11_2.items())
#: Przyczyny wynagrodzenia za czas choroby płatnika na liście (art. 92 § 1 pkt 1-3 Kodeksu pracy), z opisami dla okna
#: i formularza. Klucze są tymi samymi co w `place.zasilki.stopa_wynagrodzenia_chorobowego`.
OPISY_PRZYCZYN_CHOROBY_LISTY: tuple[tuple[str, str], ...] = (
    ("brak", "choroba: 80 % wynagrodzenia (art. 92 § 1 pkt 1)"),
    ("ciaza", "choroba w czasie ciąży: 100 % (art. 92 § 1 pkt 2)"),
    ("wypadek_w_drodze", "wypadek w drodze do pracy lub z pracy: 100 % (art. 92 § 1 pkt 2)"),
    ("dawca", "badania albo pobranie komórek, tkanek i narządów: 100 % (art. 92 § 1 pkt 3)"),
)


def _liczba_do_art_61_ust_2(conn: sqlite3.Connection, rok: int) -> tuple[int, str]:
    """Liczba ubezpieczonych zgłoszonych do chorobowego dla zasiłków roku `rok` i jej podstawa.

    Art. 61 ust. 2: stan na 30 listopada roku poprzedniego. Gdy na ten dzień nikogo nie ma,
    liczba z pierwszego miesiąca, w którym płatnik zgłosił kogoś do chorobowego (zdanie
    dalsze). Brak takiego zgłoszenia to odmowa: program nie zgaduje progu.
    """
    stan = date(rok - 1, 11, 30)
    liczba = kartoteka.liczba_zgloszonych_do_chorobowego(conn, stan, stan)
    if liczba > 0:
        return liczba, f"stan na {stan.isoformat()}"
    if kartoteka.chorobowe_zaczete_do(conn, stan):
        raise NieprawidloweDaneError(
            f"Na {stan.isoformat()} nikogo nie ma w chorobowym, ale płatnik zgłaszał kogoś wcześniej. "
            "Zdanie drugie art. 61 ust. 2 liczy pierwszy miesiąc zgłoszenia, a przy wcześniejszych "
            "zgłoszeniach program nie rozstrzyga, który to miesiąc. Odmowa, bez zgadywania.",
            kod="place.zasilek",
        )
    pierwszy = kartoteka.pierwszy_poczatek_chorobowego_po(conn, stan)
    if pierwszy is None:
        raise NieprawidloweDaneError(
            f"Na {stan.isoformat()} nikogo nie zgłoszono do chorobowego, a późniejszego zgłoszenia "
            "nie ma. Art. 61 ust. 2 nie daje liczby, więc program nie ustala progu.",
            kod="place.zasilek",
        )
    od, do = kartoteka.granice_miesiaca(f"{pierwszy:%Y-%m}")
    liczba = kartoteka.liczba_zgloszonych_do_chorobowego(conn, od, do)
    return liczba, f"pierwszy miesiąc zgłoszenia {od:%Y-%m}"


_MIESIAC_RRRR_MM = re.compile(r"\d{4}-\d{2}")


def _miesiace_podstawy(miesiac: str, na_dzien: date) -> list[str]:
    """Miesiące kalendarzowe przed `miesiac`, od najstarszego (art. 36 ust. 1). Liczbę miesięcy bierze się
    z rejestru na `na_dzien` zdarzenia, a nie z dnia wpisu, tak samo jak zasiłek i komunikaty o odpowiedziach."""
    liczba = int(rejestr_regul.wartosc(rejestr_regul.ZASILEK_MIESIECY_PODSTAWY, na_dzien))
    rok, miesiac_nr = int(miesiac[:4]), int(miesiac[5:7])
    wynik: list[str] = []
    for wstecz in range(liczba, 0, -1):
        rok_m, nr_m = divmod(rok * 12 + miesiac_nr - 1 - wstecz, 12)
        wynik.append(f"{rok_m:04d}-{nr_m + 1:02d}")
    return wynik


def _umowy_bez_przerwy(conn: sqlite3.Connection, umowa_id: int) -> frozenset[int]:
    """`umowa_id` i wcześniejsze umowy o pracę tej osoby, które kończą się tuż przed następną. Dni wolne od
    pracy między umowami (umowa do piątku, nowa od poniedziałku) przerwą nie są."""
    umowa = kartoteka.pobierz_umowe(conn, umowa_id)
    if umowa is None or umowa.rodzaj != "umowa_o_prace":
        return frozenset({umowa_id})
    wczesniejsze = [
        u
        for u in kartoteka.lista_umow(conn)
        if u.ubezpieczony_id == umowa.ubezpieczony_id and u.rodzaj == "umowa_o_prace" and u.obowiazuje_do is not None
    ]
    lancuch = {umowa_id}
    poczatek = umowa.obowiazuje_od
    while True:
        ostatni_dzien = poczatek - timedelta(days=1)
        while ostatni_dzien.weekday() >= 5 or ostatni_dzien in swieta_ustawowe(ostatni_dzien.year):
            ostatni_dzien -= timedelta(days=1)
        poprzednia = next(
            (
                u
                for u in wczesniejsze
                if u.id not in lancuch
                and u.obowiazuje_do is not None
                and ostatni_dzien <= u.obowiazuje_do < poczatek
            ),
            None,
        )
        if poprzednia is None:
            return frozenset(lancuch)
        lancuch.add(poprzednia.id)
        poczatek = poprzednia.obowiazuje_od


def _wynagrodzenia_podstawy(conn: sqlite3.Connection, umowa_id: int, miesiace: list[str]) -> list[Decimal]:
    """Wynagrodzenia z zatwierdzonych list za miesiące podstawy `miesiace` (art. 36 ust. 1),
    każde po odliczeniu składek (art. 3 pkt 3). Wchodzą też wcześniejsze umowy o pracę tej osoby, po których
    następna zaczęła się bez przerwy: to jedno ubezpieczenie u tego płatnika. Miesiąc bez pozycji daje zero.
    Które miesiące wchodzą do średniej, rozstrzyga `place.zasilki.podstawa_wymiaru`."""
    zatwierdzone = [lista for lista in lista_plac.lista_list(conn) if lista.status == STATUS_ZATWIERDZONA]
    umowy = _umowy_bez_przerwy(conn, umowa_id)
    wynik: list[Decimal] = []
    for miesiac_m in miesiace:
        suma = Decimal("0")
        for lista in zatwierdzone:
            if lista.miesiac_naleznosci != miesiac_m:
                continue
            for pozycja in lista_plac.pozycje_listy(conn, lista.id):
                if pozycja.umowa_id in umowy:
                    suma += place_zasilki.wynagrodzenie_do_podstawy(
                        pozycja.podstawa_spoeczna,
                        pozycja.emerytalne_ubezpieczonego,
                        pozycja.rentowe_ubezpieczonego,
                        pozycja.chorobowe_ubezpieczonego,
                    )
        wynik.append(suma)
    return wynik


def _odpowiedzi_czasu_pracy(
    tekst: str | None, miesiace: list[str], miesiace_podstawy: list[str] | None = None
) -> dict[str, tuple[bool, Decimal | None]]:
    """Odpowiedzi „przepracował co najmniej połowę czasu pracy” za 12 miesięcy podstawy (art. 38 ust. 2 pkt 1 i 2)
    z jednego pola: `RRRR-MM:tak:KWOTA` albo `RRRR-MM:nie[:KWOTA]`, rozdzielone średnikami. KWOTA to uzupełnienie
    z art. 37 ust. 2 (0,00 albo więcej). Brak miesiąca z listy, miesiąc obcy, powtórzony, zły zapis albo
    ujemna kwota to odmowa."""
    if tekst is None or not tekst.strip():
        miesiecy = len(miesiace)
        raise NieprawidloweDaneError(
            f"Zasiłek z podstawy wymaga odpowiedzi za {miesiecy} miesięcy przed miesiącem niezdolności: "
            "RRRR-MM:tak:KWOTA albo RRRR-MM:nie[:KWOTA]. Brak odpowiedzi to odmowa.",
            kod="place.zasilek",
        )
    odpowiedzi: dict[str, tuple[bool, Decimal | None]] = {}
    for czesc in tekst.split(";"):
        if not czesc.strip():
            continue
        pola = [pole.strip() for pole in czesc.split(":")]
        if len(pola) not in (2, 3) or not _MIESIAC_RRRR_MM.fullmatch(pola[0]) or pola[1] not in ("tak", "nie"):
            raise NieprawidloweDaneError(
                f"Odpowiedź „{czesc.strip()}” nie pasuje do RRRR-MM:tak:KWOTA albo RRRR-MM:nie[:KWOTA].",
                kod="place.zasilek",
            )
        miesiac = pola[0]
        if miesiac in odpowiedzi:
            raise NieprawidloweDaneError(f"Miesiąc {miesiac} jest w odpowiedziach dwa razy.", kod="place.zasilek")
        uzupelnienie: Decimal | None = None
        if len(pola) == 3:
            try:
                uzupelnienie = Decimal(pola[2].replace(" ", "").replace(",", "."))
            except ArithmeticError as blad:
                raise NieprawidloweDaneError(
                    f"Uzupełnienie za {miesiac}: „{pola[2]}” nie jest kwotą dziesiętną.", kod="place.kwota"
                ) from blad
            if not uzupelnienie.is_finite() or uzupelnienie < 0 or uzupelnienie != uzupelnienie.quantize(Decimal("0.01")):
                raise NieprawidloweDaneError(
                    f"Uzupełnienie za {miesiac} musi być kwotą nieujemną z dwoma miejscami po przecinku.",
                    kod="place.kwota",
                )
        odpowiedzi[miesiac] = (pola[1] == "tak", uzupelnienie)
    brak = [m for m in miesiace if m not in odpowiedzi]
    if brak:
        raise NieprawidloweDaneError(
            f"Brak odpowiedzi o czas pracy za: {', '.join(brak)}. Bez tego program nie liczy podstawy.",
            kod="place.zasilek",
        )
    wszystkie = miesiace if miesiace_podstawy is None else miesiace_podstawy
    obce = [m for m in odpowiedzi if m not in wszystkie]
    if obce:
        raise NieprawidloweDaneError(
            f"Miesiące {', '.join(obce)} nie należą do miesięcy podstawy.", kod="place.zasilek"
        )
    return odpowiedzi


def _poczatek_ubezpieczenia(conn: sqlite3.Connection, umowa_id: int) -> date:
    """Początek nieprzerwanego ubezpieczenia tej osoby u płatnika: najwcześniejsza umowa z łańcucha `_umowy_bez_przerwy`."""
    poczatki = [
        umowa.obowiazuje_od
        for umowa in (kartoteka.pobierz_umowe(conn, u) for u in _umowy_bez_przerwy(conn, umowa_id))
        if umowa is not None
    ]
    return min(poczatki)


def _podstawa_zasilku(
    conn: sqlite3.Connection,
    umowa_id: int,
    miesiac: str,
    na_dzien: date,
    czas_pracy_tekst: str | None,
) -> Decimal:
    """Podstawa wymiaru zasiłku pracownika z 12 miesięcy list (art. 36, 38 ust. 1-3, 45 ust. 1).

    Minimum z art. 45 ust. 1 jest na dzień początku niezdolności i dotyczy wyłącznie pracy w pełnym
    wymiarze czasu pracy, więc wymiar bierze się z umowy. Brak wymiaru to odmowa, a nie domyślny pełny etat.
    Odpowiedzi o połowie czasu pracy i uzupełnienia z art. 37 ust. 2 wpisuje płatnik (`czas_pracy_tekst`)."""
    umowa = kartoteka.pobierz_umowe(conn, umowa_id)
    if umowa is None or umowa.wymiar_etatu is None:
        raise NieprawidloweDaneError(
            "Zasiłek liczy się od wymiaru etatu, a ta umowa w kartotece go nie ma: uzupełnij wymiar "
            "(np. 1/1 albo 1/2). Program nie zakłada pełnego etatu.",
            kod="place.wymiar",
        )
    minimalne = rejestr_regul.wartosc(rejestr_regul.MINIMALNE_WYNAGRODZENIE, na_dzien)
    miesiace = _miesiace_podstawy(miesiac, na_dzien)
    # Art. 36 ust. 2: do średniej wchodzą tylko pełne miesiące ubezpieczenia, więc odpowiedzi są za nie.
    pelne = place_zasilki.pelne_miesiace_ubezpieczenia(miesiace, _poczatek_ubezpieczenia(conn, umowa_id))
    odpowiedzi = _odpowiedzi_czasu_pracy(czas_pracy_tekst, list(pelne), miesiace_podstawy=miesiace)
    wynagrodzenia = dict(zip(miesiace, _wynagrodzenia_podstawy(conn, umowa_id, miesiace), strict=True))
    return place_zasilki.podstawa_wymiaru(
        [place_zasilki.MiesiacPodstawy(m, wynagrodzenia[m], odpowiedzi[m][0], odpowiedzi[m][1]) for m in pelne],
        minimalne_wynagrodzenie=minimalne,
        # Wymiar zapisany w umowie jest zredukowany (`normalizuj_wymiar`), więc pełny etat to dokładnie "1/1".
        pelny_wymiar=umowa.wymiar_etatu == "1/1",
        na_dzien=na_dzien,
    )


#: Przerwa między niezdolnościami, przy której podstawa się przenosi (art. 43 ustawy zasiłkowej, „krótsza niż miesiąc
#: kalendarzowy”). Przerwa do 27 dni jest na pewno krótsza od każdego miesiąca, ponad 31 dni na pewno dłuższa. Przerwa
#: 28-31 dni zależy od tego, który miesiąc się liczy: program nie rozstrzyga tego sam i odmawia.
_PRZERWA_KROTSZA_NA_PEWNO_DNI = 27
_PRZERWA_DLUZSZA_NA_PEWNO_DNI = 31


def _przeniesiona_podstawa(
    conn: sqlite3.Connection, umowa_id: int, okres_od: date, podstawa_przejeta: Decimal | None
) -> Decimal | None:
    """Podstawa z poprzedniej niezdolności tej umowy, jeśli `okres_od` jest jej kontynuacją (art. 43).

    Szuka ostatniej nieobecności (zasiłek ZUS albo wynagrodzenie na liście) kończącej się przed `okres_od`. Gdy
    przerwa jest krótsza niż miesiąc, zwraca jej zapisaną podstawę, żeby nie liczyć nowej z 12 miesięcy. Brak
    poprzedniej albo przerwa dłuższa niż miesiąc to `None`: nowa podstawa. Kontynuacja bez zapisanej podstawy
    (wpis sprzed migracji 0267 albo zasiłek wypłacany przez ZUS) bierze podstawę podaną przez płatnika; bez niej to
    odmowa, bo program nie zgaduje. Podana podstawa przy zapisanej musi być tą samą kwotą. Podana podstawa bez
    kontynuacji (brak poprzedniej niezdolności albo przerwa dłuższa niż miesiąc) to odmowa, a nie ciche pominięcie."""
    # Kontynuacja idzie przez te same umowy, co wynagrodzenie w podstawie: nowa umowa bez przerwy to ten sam zasiłek
    # (art. 43 nie różnicuje tytułów), więc jej podstawa nie jest ustalana na nowo.
    umowy = sorted(_umowy_bez_przerwy(conn, umowa_id))
    marki = ", ".join("?" * len(umowy))
    wiersz = conn.execute(
        "SELECT okres_do, podstawa FROM ("
        f"SELECT okres_do, podstawa_wymiaru AS podstawa FROM nieobecnosc_listy_plac WHERE umowa_placowa_id IN ({marki}) "
        "UNION ALL "
        f"SELECT okres_do, podstawa_wymiaru FROM nieobecnosc_zus_rsa WHERE umowa_placowa_id IN ({marki}) "
        ") WHERE okres_do < ? ORDER BY okres_do DESC LIMIT 1",
        (*umowy, *umowy, okres_od.isoformat()),
    ).fetchone()
    if wiersz is None:
        if podstawa_przejeta is not None:
            raise NieprawidloweDaneError(
                f"Podstawa przejęta ({podstawa_przejeta}) podana, ale umowa nie ma wcześniejszej niezdolności w programie, "
                f"więc nie ma kontynuacji, do której by się odnosiła. Program nie pomija jej po cichu: usuń pole.",
                kod="place.zasilek",
            )
        return None
    przerwa = (okres_od - date.fromisoformat(wiersz[0])).days - 1
    if przerwa > _PRZERWA_DLUZSZA_NA_PEWNO_DNI:
        if podstawa_przejeta is not None:
            raise NieprawidloweDaneError(
                f"Podstawa przejęta ({podstawa_przejeta}) podana, ale przerwa {przerwa} dni od niezdolności zakończonej "
                f"{wiersz[0]} jest dłuższa niż miesiąc: to nowa niezdolność z 12 miesięcy, a podstawa przejęta się jej "
                "nie stosuje. Usuń pole.",
                kod="place.zasilek",
            )
        return None
    if przerwa > _PRZERWA_KROTSZA_NA_PEWNO_DNI:
        raise NieprawidloweDaneError(
            f"Przerwa {przerwa} dni między niezdolnościami (do {wiersz[0]}) jest na granicy miesiąca kalendarzowego "
            "(art. 43 ustawy zasiłkowej): program nie rozstrzyga, czy jest krótsza niż miesiąc. Odmowa, bez zgadywania.",
            kod="place.zasilek",
        )
    if wiersz[1] is None:
        if podstawa_przejeta is None:
            raise NieprawidloweDaneError(
                f"Niezdolność od {okres_od.isoformat()} jest kontynuacją niezdolności zakończonej {wiersz[0]}, której podstawa "
                "nie jest zapisana (wpis sprzed poprawki albo zasiłek wypłacany przez ZUS). Program nie zgaduje podstawy: "
                "podaj podstawę wymiaru przejętą od płatnika (pole „podstawa przejęta”).",
                kod="place.zasilek",
            )
        return podstawa_przejeta
    zapisana = Decimal(wiersz[1])
    if podstawa_przejeta is not None and podstawa_przejeta != zapisana:
        raise NieprawidloweDaneError(
            f"Podstawa przejęta ({podstawa_przejeta}) różni się od zapisanej przy niezdolności zakończonej {wiersz[0]} "
            f"({zapisana}). Program nie wybiera między nimi: popraw wpis albo podaj zapisaną kwotę.",
            kod="place.zasilek",
        )
    return zapisana


def _podstawa_nieobecnosci(
    conn: sqlite3.Connection,
    umowa_id: int,
    okres_od: date,
    czas_pracy_tekst: str | None,
    podstawa_przejeta: Decimal | None,
) -> Decimal:
    """Podstawa wymiaru dla nowej niezdolności: przeniesiona w łańcuchu (art. 43), a w pozostałych przypadkach
    z 12 miesięcy przed miesiącem jej powstania (art. 36 ust. 1), nie przed miesiącem należności."""
    przeniesiona = _przeniesiona_podstawa(conn, umowa_id, okres_od, podstawa_przejeta)
    if przeniesiona is not None:
        return przeniesiona
    miesiac_powstania = f"{okres_od.year:04d}-{okres_od.month:02d}"
    return _podstawa_zasilku(conn, umowa_id, miesiac_powstania, okres_od, czas_pracy_tekst)


def _pobiera_wynagrodzenie(cfg: Konfiguracja, jawnie: bool | None) -> bool:
    """Przełącznik „ppłatnik pobiera wynagrodzenie” (art. 3 ust. 2 u.s.u.s.): jawna wartość wołającego
    albo domyślna z `[zus] platnik_pobiera_wynagrodzenie`. Brak klucza to odmowa z jego nazwą (reguła 5)."""
    if jawnie is not None:
        return jawnie
    return cfg.zus_platnik_pobiera_wynagrodzenie


def _ulamek_etatu(tekst: str | None, pole: str) -> Decimal | None:
    """Liczba dziesiętna z przecinkiem albo kropką (np. `0,5`); pusty tekst to brak pola."""
    if tekst is None or not tekst.strip():
        return None
    try:
        return Decimal(tekst.strip().replace(",", "."))
    except InvalidOperation as blad:
        raise NieprawidloweDaneError(f"{pole}: „{tekst}” nie jest liczbą.", kod="place.nieobecnosci") from blad


@dataclass(frozen=True)
class WynikZasilkuZus:
    """Zasiłek ZUS zapisany w ZUSRSA. `uwagi` to ostrzeżenia o plikach DRA, których nazwy nie udało się zmienić po zapisie."""

    id: int
    uwagi: tuple[str, ...] = ()


@dataclass(frozen=True)
class WynikZmiany:
    """Zmiana zapisana w bazie bez nowego id. `uwagi` to ostrzeżenia o plikach DRA, których nazwy nie udało się zmienić:
    zapis się udał, więc okno, strona i CLI pokazują je obok potwierdzenia, a nie jako odmowę."""

    uwagi: tuple[str, ...] = ()


def dodaj_nieobecnosc_zus_rsa(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    umowa_id: int,
    miesiac_naleznosci: str,
    kod_swiadczenia: str,
    okres_od_tekst: str,
    okres_do_tekst: str,
    pobiera_wynagrodzenie: bool | None = None,
    rodzaj_opieki: str | None = None,
    inni_czlonkowie_moga_opiekowac: bool | None = None,
    wariant_wniosku: str | None = None,
    dziecko_do_2_lat: bool | None = None,
    wniosek_30a_data_tekst: str | None = None,
    data_porodu_tekst: str | None = None,
    przypadek_art_31: str | None = None,
    pobiera_zasilek_dla_bezrobotnych: bool | None = None,
    kwota_zasilku_bezrobotnego_tekst: str | None = None,
    przyczyna_100: str | None = None,
    czas_pracy_tekst: str | None = None,
    podstawa_przejeta_tekst: str | None = None,
    dni_czesci_drugiego_rodzica_tekst: str | None = None,
    wymiar_pracy_tekst: str | None = None,
    nie_wykorzystano_urlopu_rodzicielskiego: bool | None = None,
    wyrownanie_do_100: bool | None = None,
) -> WynikZasilkuZus:
    """Zgłasza w ZUSRSA zasiłek ZUS: chorobowy 313, wypadkowy 314, macierzyński 311, 319, 327, opiekuńczy 312.

    Przy 313 `przyczyna_100` (art. 11 ust. 2: `brak`, `ciaza`, `dawca`, `wypadek_w_drodze`) jest wymagana: bez niej
    odmowa, a przy innych kodach nie wolno jej podać. Przy zasiłku płatnika (ponad 20 ubezpieczonych) podstawa
    wymaga `czas_pracy_tekst`: odpowiedzi za 12 miesięcy przed miesiącem należności (art. 38 ust. 2 i 3).

    `rodzaj_opieki` i `inni_czlonkowie_moga_opiekowac` są wymagane przy 312 (art. 32 ust. 1 i art. 34),
    a `wariant_wniosku` przy 311 i 319 (art. 31 ust. 1-3). Przy innych kodach są puste.

    Liczbę ubezpieczonych do chorobowego program bierze z kartoteki (art. 61 ust. 2), nie od
    wołającego. Gdy jest do 20, wypłaca ZUS: zasiłek idzie kodem i okresem, bez dni i kwoty
    (III.B p5 i p6 są opcjonalne w XSD). Gdy jest powyżej 20, wypłaca płatnik: dni i kwota z
    podstawy z 12 zatwierdzonych list (`place.zasilki`) idą do ZUSRSA, a DRA rozlicza kwotę ze
    składek (art. 46 ust. 2 u.s.u.s.). Odmowy: umowa spoza umowy o pracę, kod inny niż 313,
    miesiąc spoza RRRR-MM, okres poza miesiącem albo umową, nakładanie na wpisany zasiłek tej
    umowy, brak zgłoszeń do chorobowego, podstawa bez 12 miesięcy wynagrodzenia z list. Przy zasiłku 313 wypłacanym przez płatnika decyzja o
    wynagrodzeniu (DRA V.02) bierze się z `pobiera_wynagrodzenie` albo z configu; brak klucza, a też
    zasiłki z inną decyzją za ten sam miesiąc, to odmowa. Art. 34 zdanie drugie (`dziecko_do_2_lat`), wniosek
    z art. 30a (`wniosek_30a_data_tekst`) i przypadki art. 31 (`przypadek_art_31`, kod 329) odmawiają z nazwanym
    przepisem, zanim powstanie kwota. Podwyższenie do świadczenia rodzicielskiego (art. 31 ust. 3a-3c) wlicza się w kwotę zasiłku
z kodem 311, 319 i 327. Gdy to podwyższenie wychodzi (kwota dodatnia, płatnik ponad 20 ubezpieczonych), pole
    `pobiera_zasilek_dla_bezrobotnych` (art. 17c ust. 6 ustawy o świadczeniach rodzinnych) musi być podane, gdy
    podwyższenie wychodzi; przy „tak” wymagana jest kwota zasiłku dla bezrobotnych po zaliczce na PIT
    (`kwota_zasilku_bezrobotnego_tekst`). Wtedy świadczenie z art. 31 ust. 3a to różnica z tej kwoty, a nie 1000,00 zł.
    Brak kwoty przy „tak” odmawia. Przy innych kodach pola są puste.
    """
    umowa = kartoteka.pobierz_umowe(conn, umowa_id)
    if umowa is None:
        raise NieprawidloweDaneError(f"Nie ma umowy płacowej nr {umowa_id}.", kod="place.umowa")
    if umowa.rodzaj != "umowa_o_prace":
        raise NieprawidloweDaneError(
            "Zasiłek ZUS w RSA dotyczy pracownika z umową o pracę. Zleceniobiorca i członek "
            "zarządu nie mają tej ścieżki.",
            kod="place.nieobecnosci",
        )
    if kod_swiadczenia in place_zasilki.KODY_POZA_ZAKRESEM:
        raise NieprawidloweDaneError(
            f"Kod świadczenia „{kod_swiadczenia}” nie jest obsługiwany w zasiłku ZUS: "
            f"{place_zasilki.KODY_POZA_ZAKRESEM[kod_swiadczenia]}. Zasiłek nie zostaje zapisany.",
            kod="place.nieobecnosci",
        )
    if kod_swiadczenia not in place_zasilki.KODY_ZASILKU_ZUS:
        raise NieprawidloweDaneError(
            f"Kod świadczenia „{kod_swiadczenia}” nie jest obsługiwany w zasiłku ZUS. "
            f"Obsługiwane: {', '.join(place_zasilki.KODY_ZASILKU_ZUS)}.",
            kod="place.nieobecnosci",
        )
    _sprawdz_przypadek_art_31(kod_swiadczenia, przypadek_art_31)
    kwota_bezrobotnego_wpisana = (kwota_zasilku_bezrobotnego_tekst or "").strip()
    if (
        pobiera_zasilek_dla_bezrobotnych is not None or kwota_bezrobotnego_wpisana
    ) and kod_swiadczenia not in place_zasilki.KODY_ZASILKU_MACIERZYNSKIEGO:
        raise NieprawidloweDaneError(
            "Pytanie o zasiłek dla bezrobotnych (art. 17c ust. 6 ustawy o świadczeniach rodzinnych) dotyczy "
            "tylko zasiłku macierzyńskiego 311, 319 i 327.",
            kod="place.nieobecnosci",
        )
    kwota_bezrobotnego = _kwota_zasilku_bezrobotnego(pobiera_zasilek_dla_bezrobotnych, kwota_bezrobotnego_wpisana)
    pierwszy, ostatni = kartoteka.granice_miesiaca(miesiac_naleznosci)
    okres_od = _data(okres_od_tekst, "Początek zasiłku")
    okres_do = _data(okres_do_tekst, "Koniec zasiłku")
    if okres_od > okres_do:
        raise NieprawidloweDaneError("Koniec zasiłku jest przed jego początkiem.", kod="place.okres")
    if okres_od < pierwszy or okres_do > ostatni:
        raise NieprawidloweDaneError(
            f"Zasiłek {okres_od.isoformat()}–{okres_do.isoformat()} wychodzi poza miesiąc {miesiac_naleznosci}. "
            "Każdy wpis dotyczy jednego miesiąca należności.",
            kod="place.okres",
        )
    if umowa.obowiazuje_od > okres_od or (
        umowa.obowiazuje_do is not None and umowa.obowiazuje_do < okres_do
    ):
        raise NieprawidloweDaneError(
            f"Zasiłek wychodzi poza okres umowy nr {umowa.id}.", kod="place.okres"
        )
    if kod_swiadczenia == "313":
        _sprawdz_okres_zasilkowy(conn, umowa.ubezpieczony_id, okres_od, okres_do, przyczyna_100)
    _sprawdz_pola_kodu(
        kod_swiadczenia, rodzaj_opieki, inni_czlonkowie_moga_opiekowac, dziecko_do_2_lat, na_dzien=okres_od
    )
    if kod_swiadczenia == "319":
        _sprawdz_brak_wniosku_przy_319(conn, umowa.ubezpieczony_id, okres_od)
    # Stopa i wariant sprawdzają się przed każdym zapisem: brak wariantu przy 311 i 319 to odmowa także
    # wtedy, gdy ZUS wypłaca zasiłek i kwoty nie liczymy.
    stopa = place_zasilki.stopa_zasilku(kod_swiadczenia, wariant_wniosku, przyczyna_100, na_dzien=okres_od)
    # Pola art. 31 ust. 3f-4a: bez wartości domyślnych. Odmowa, gdy brakuje albo nie pasują do kodu.
    pola_macierzynskiego = place_zasilki.PolaMacierzynskiego(
        dni_czesci_drugiego_rodzica=_liczba_calkowita(
            dni_czesci_drugiego_rodzica_tekst, "Dni części drugiego rodzica"
        ),
        wymiar_pracy=_ulamek_etatu(wymiar_pracy_tekst, "Wymiar czasu pracy"),
        nie_wykorzystano_urlopu_rodzicielskiego=nie_wykorzystano_urlopu_rodzicielskiego,
        wyrownanie_do_100=wyrownanie_do_100,
    )
    dni_zasilku = place_zasilki.liczba_dni_zasilkowych(
        okres_od, okres_do, maks_dni=place_zasilki.maks_dni_w_miesiacu(kod_swiadczenia, na_dzien=okres_od)
    )
    wniosek_30a, porod = _sprawdz_wniosek_30a(wariant_wniosku, wniosek_30a_data_tekst, data_porodu_tekst)
    if kod_swiadczenia == "311":
        _sprawdz_wniosek_przy_311(conn, umowa.ubezpieczony_id, porod, okres_od, pola_macierzynskiego.wyrownanie_do_100)
    place_zasilki.sprawdz_pola_macierzynskiego(kod_swiadczenia, wariant_wniosku, dni_zasilku, pola_macierzynskiego)
    wyrownanie_kandydaci: list[tuple[int, Decimal, int, Decimal]] = []
    if kod_swiadczenia == "312" and rodzaj_opieki is not None:
        _sprawdz_limit_opieki(conn, umowa.ubezpieczony_id, rodzaj_opieki, okres_od, okres_do)
    zgloszonych, podstawa_liczby = _liczba_do_art_61_ust_2(conn, pierwszy.year)
    platnik_wyplaca = place_zasilki.platnik_wyplaca_zasilki(zgloszonych, na_dzien=okres_od)
    if kod_swiadczenia == "311" and pola_macierzynskiego.wyrownanie_do_100 and not platnik_wyplaca:
        raise NieprawidloweDaneError(
            "Wyrównanie do 100 % wypłaca płatnik, a ten zasiłek wypłaca ZUS: wniosku nie ma gdzie wpisać. "
            "Usuń wniosek o wyrównanie.",
            kod="place.nieobecnosci",
        )
    liczba_dni: int | None = None
    kwota: Decimal | None = None
    podwyzszenie_art_31: Decimal | None = None
    podstawa: Decimal | None = None
    podstawa_przejeta = _podstawa_przejeta(podstawa_przejeta_tekst)
    if not platnik_wyplaca and podstawa_przejeta is not None:
        raise NieprawidloweDaneError(
            "Podstawa przejęta od płatnika nie ma zastosowania: ZUS wypłaca ten zasiłek, więc program nie liczy "
            "jego kwoty. Usuń pole.",
            kod="place.zasilek",
        )
    if platnik_wyplaca:
        liczba_dni = place_zasilki.liczba_dni_zasilkowych(
            okres_od, okres_do, maks_dni=place_zasilki.maks_dni_w_miesiacu(kod_swiadczenia, na_dzien=okres_od)
        )
        podstawa = _podstawa_nieobecnosci(conn, umowa_id, okres_od, czas_pracy_tekst, podstawa_przejeta)
        if kod_swiadczenia in place_zasilki.KODY_ZASILKU_MACIERZYNSKIEGO:
            kwota = place_zasilki.kwota_macierzynskiego(
                podstawa, liczba_dni, kod_swiadczenia, wariant_wniosku, pola_macierzynskiego, na_dzien=okres_od
            )
        else:
            kwota = place_zasilki.kwota_zasilku(podstawa, liczba_dni, stopa, na_dzien=okres_od)
        if kod_swiadczenia in place_zasilki.KODY_ZASILKU_MACIERZYNSKIEGO:
            # Art. 31 ust. 3a i 3c: miesięczna kwota zasiłku poniżej świadczenia rodzicielskiego podwyższana do tej kwoty,
            # za część miesiąca proporcjonalnie. Kwota zasiłku, która idzie do DRA, zawiera podwyższenie (RSA: kod 311).
            swiadczenie = rejestr_regul.wartosc(rejestr_regul.SWIADCZENIE_RODZICIELSKIE_MIESIECZNE, okres_od)
            if kwota_bezrobotnego is not None:
                # Art. 17c ust. 6: przy zasiłku dla bezrobotnych świadczenie to różnica z tym zasiłkiem, a nie 1000,00 zł.
                swiadczenie = place_zasilki.swiadczenie_przy_zasilku_bezrobotnym(swiadczenie, kwota_bezrobotnego)
            dni_miesiaca = int(rejestr_regul.wartosc(rejestr_regul.ZASILEK_DNI_MIESIACA_ZASILKOWEGO, okres_od))
            # Miesięczna kwota z ust. 1-3 to stopa ważona dniami, bez wyrównania i bez zmniejszenia z ust. 4a.
            stopa_miesieczna = place_zasilki.stopa_srednia_macierzynskiego(
                kod_swiadczenia, wariant_wniosku, liczba_dni, pola_macierzynskiego, na_dzien=okres_od
            )
            miesieczna = place_zasilki.kwota_zasilku(podstawa, dni_miesiaca, stopa_miesieczna, na_dzien=okres_od)
            podwyzszenie_art_31 = place_zasilki.podwyzszenie_do_swiadczenia_rodzicielskiego(
                miesieczna, swiadczenie, liczba_dni, na_dzien=okres_od
            )
            if podwyzszenie_art_31 > 0 and pobiera_zasilek_dla_bezrobotnych is None:
                # Art. 31 ust. 3a: podwyższenie wymaga odpowiedzi o zasiłek dla bezrobotnych (art. 17c ust. 6). Bez
                # odpowiedzi odmowa, nie zakładamy „nie”.
                raise NieprawidloweDaneError(
                    "Podwyższenie zasiłku macierzyńskiego do świadczenia rodzicielskiego (art. 31 ust. 3a) wymaga "
                    "odpowiedzi, czy matka pobiera zasiłek dla bezrobotnych w okresie z art. 225 ust. 1 ustawy o rynku pracy, "
                    "w ciągu 30 dni po jego końcu albo w przedłużeniu (art. 17c ust. 6). Bez odpowiedzi program odmawia.",
                    kod="place.nieobecnosci",
                )
            kwota = kwota + podwyzszenie_art_31
    wynagrodzenie_od_zasilku = False
    if platnik_wyplaca and kod_swiadczenia in place_zasilki.KODY_Z_UBEZPIECZENIA_CHOROBOWEGO:
        wynagrodzenie_od_zasilku = _pobiera_wynagrodzenie(cfg, pobiera_wynagrodzenie)
        decyzje = {
            z.pobiera_wynagrodzenie
            for z in place_zasilek_zus.dla_miesiaca(conn, miesiac_naleznosci)
            if z.kwota is not None and z.kod_swiadczenia in place_zasilki.KODY_Z_UBEZPIECZENIA_CHOROBOWEGO
        }
        if decyzje - {wynagrodzenie_od_zasilku}:
            raise NieprawidloweDaneError(
                f"Za {miesiac_naleznosci} są już zasiłki płatnika z inną decyzją o wynagrodzeniu (DRA V.02). "
                "Wynagrodzenie płatnika jest jedną decyzją za cały miesiąc, więc nowy zasiłek musi mieć tę samą.",
                kod="place.zasilek_wynagrodzenie",
            )
    for istniejacy in place_zasilek_zus.dla_umowy_w_miesiacu(conn, umowa_id, miesiac_naleznosci):
        if okres_od <= istniejacy.okres_do and okres_do >= istniejacy.okres_od:
            raise NieprawidloweDaneError(
                f"Zasiłek nachodzi na wpisany już zasiłek tej umowy "
                f"({istniejacy.okres_od.isoformat()}–{istniejacy.okres_do.isoformat()}).",
                kod="place.okres",
            )
    if lista_plac.liczba_nieobecnosci_osoby_w_okresie(conn, umowa.ubezpieczony_id, okres_od, okres_do):
        raise NieprawidloweDaneError(
            f"Zasiłek {okres_od.isoformat()}–{okres_do.isoformat()} nachodzi na wynagrodzenie za czas choroby tej "
            "osoby na liście płac (art. 92 KP). Ten sam dzień nie może być płatny dwa razy: zostaw jeden z wpisów.",
            kod="place.okres",
        )
    if place_zasilek_zus.liczba_w_okresie_osoby(conn, umowa.ubezpieczony_id, okres_od, okres_do):
        raise NieprawidloweDaneError(
            f"Zasiłek {okres_od.isoformat()}–{okres_do.isoformat()} nachodzi na zasiłek tej osoby z innej umowy "
            "(art. 11 ustawy zasiłkowej). Ten sam dzień nie może być płatny dwa razy: zostaw jeden z wpisów.",
            kod="place.okres",
        )
    if kwota is not None and lista_plac.umowa_ma_pozycje_w_miesiacu(conn, umowa_id, miesiac_naleznosci):
        raise NieprawidloweDaneError(
            f"Umowa nr {umowa_id} ma już pozycję na liście za {miesiac_naleznosci}, policzoną bez tego "
            "zasiłku. Zasiłek z kwotą wpisuje się przed pozycją, bo jego kwota wchodzi do zaliczki PIT.",
            kod="place.nieobecnosci",
        )
    # Zasiłek z ZUS zapisuje się także po złożeniu DRA za jego miesiąc: nie zmienia jej sum, a bez wpisu następne DRA
    # brałyby te dni za lukę. Co skorygować w złożonej DRA, mówi `uslugi.zus.korekta_rsa_zasilku`. Zasiłek płatnika
    # zmienia sumy bloku V, a idzie do DRA miesiąca wypłaty listy z jego pozycją. Odmawia więc dopiero wtedy, gdy każda DRA,
    # do której mógłby pójść, jest złożona.
    okresy_dra = sorted(uslugi_zus.okresy_dra_za_naleznosci(conn, miesiac_naleznosci)) if platnik_wyplaca else []
    if okresy_dra and all(
        uslugi_zlozenia.czy_zlozono(conn, kanal=KANAL_DRA, rodzaj=RODZAJ_DRA, okres=okres) for okres in okresy_dra
    ):
        raise NieprawidloweDaneError(
            f"DRA za {', '.join(okresy_dra)} jest już złożona (rejestr złożeń), a zasiłek płatnika za {miesiac_naleznosci} "
            "nie trafi do złożonej deklaracji. Jeśli wypłacasz go później, najpierw utwórz listę płac za "
            f"{miesiac_naleznosci} z tą datą wypłaty. Program nie składa korekty sam. Odmowa, bez zapisu.",
            kod="place.zasilek",
        )
    with operacja(conn, kontekst), transakcja(conn):
        # Kandydaci wyrównania liczą się przed wpisem tego zasiłku, bo jego własny wiersz 311 nie może wejść do wniosku.
        if kod_swiadczenia == "311" and pola_macierzynskiego.wyrownanie_do_100:
            wyrownanie_kandydaci = _sprawdz_wyrownanie_macierzynskiego(conn, umowa.ubezpieczony_id, porod, okres_od)
        id_nowy = place_zasilek_zus.wstaw(
            conn,
            umowa_id=umowa_id,
            miesiac_naleznosci=miesiac_naleznosci,
            kod_swiadczenia=kod_swiadczenia,
            okres_od=okres_od,
            okres_do=okres_do,
            liczba_dni=liczba_dni,
            kwota=kwota,
            pobiera_wynagrodzenie=wynagrodzenie_od_zasilku,
            rodzaj_opieki=rodzaj_opieki,
            wariant_wniosku=wariant_wniosku,
            dziecko_do_2_lat=dziecko_do_2_lat,
            wniosek_30a_data=wniosek_30a,
            data_porodu=porod,
            pobiera_zasilek_dla_bezrobotnych=pobiera_zasilek_dla_bezrobotnych,
            kwota_zasilku_bezrobotnego=kwota_bezrobotnego,
            przyczyna_100=przyczyna_100,
            podstawa_wymiaru=podstawa,
            dni_czesci_drugiego_rodzica=pola_macierzynskiego.dni_czesci_drugiego_rodzica,
            wymiar_pracy=pola_macierzynskiego.wymiar_pracy,
            nie_wykorzystano_urlopu_rodzicielskiego=pola_macierzynskiego.nie_wykorzystano_urlopu_rodzicielskiego,
            wyrownanie_do_100=pola_macierzynskiego.wyrownanie_do_100,
            wyrownanie_macierzynskiego=None,
        )
        # Wniosek z art. 31 ust. 4 wpisany z tym zasiłkiem wyrównuje zasiłki 311 pierwszego roku tej umowy: kwota
        # idzie na listę miesiąca tego zasiłku, jak zasiłek, którego dotyczy.
        if wyrownanie_kandydaci and porod is not None:
            _zapisz_wyrownanie(
                conn,
                umowa_id=umowa_id,
                data_porodu=porod,
                miesiac_naleznosci=miesiac_naleznosci,
                kandydaci=wyrownanie_kandydaci,
                zasilek_id=id_nowy,
                na_dzien=okres_od,
            )
        dziennik.zapisz(
            conn,
            operacja="nieobecnosc_zus_rsa_dodana",
            encja="nieobecnosc_zus_rsa",
            encja_id=id_nowy,
            dane_po={
                "umowa_placowa_id": umowa_id,
                "miesiac_naleznosci": miesiac_naleznosci,
                "kod_swiadczenia": kod_swiadczenia,
                "okres_od": okres_od.isoformat(),
                "okres_do": okres_do.isoformat(),
                "zgloszonych_do_chorobowego": zgloszonych,
                "podstawa_liczby": podstawa_liczby,
                "platnik_wyplaca": platnik_wyplaca,
                "liczba_dni": liczba_dni,
                "kwota": None if kwota is None else str(kwota),
                "pobiera_wynagrodzenie": wynagrodzenie_od_zasilku,
                "rodzaj_opieki": rodzaj_opieki,
                "wariant_wniosku": wariant_wniosku,
                "dziecko_do_2_lat": dziecko_do_2_lat,
                "wniosek_30a_data": None if wniosek_30a is None else wniosek_30a.isoformat(),
                "data_porodu": None if porod is None else porod.isoformat(),
                "pobiera_zasilek_dla_bezrobotnych": pobiera_zasilek_dla_bezrobotnych,
                "kwota_zasilku_bezrobotnego": None if kwota_bezrobotnego is None else str(kwota_bezrobotnego),
                "podwyzszenie_art_31_3a": None if podwyzszenie_art_31 is None else str(podwyzszenie_art_31),
                "przyczyna_100": przyczyna_100,
                "dni_czesci_drugiego_rodzica": pola_macierzynskiego.dni_czesci_drugiego_rodzica,
                "wymiar_pracy": None if pola_macierzynskiego.wymiar_pracy is None else str(pola_macierzynskiego.wymiar_pracy),
                "nie_wykorzystano_urlopu_rodzicielskiego": pola_macierzynskiego.nie_wykorzystano_urlopu_rodzicielskiego,
                "wyrownanie_do_100": pola_macierzynskiego.wyrownanie_do_100,
                "czas_pracy_podstawy": czas_pracy_tekst if platnik_wyplaca else None,
            },
        )
        # Zmiana nazwy pliku DRA idzie w tej samej transakcji co zapis: przerwanie cofa oba, więc plik zostaje zgodny z bazą.
        if platnik_wyplaca:
            uwagi = uslugi_zus.oznacz_niezlozone_pliki(
                cfg, conn, uslugi_zus.okresy_dra_za_naleznosci(conn, miesiac_naleznosci)
            )
        else:
            nowy = place_zasilek_zus.odczytaj(conn, id_nowy)
            assert nowy is not None
            uwagi = uslugi_zus.oznacz_pliki_z_zasilkiem(cfg, conn, nowy)
    return WynikZasilkuZus(id=id_nowy, uwagi=uwagi)


def zloz_wniosek_wyrownania_macierzynskiego(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    umowa_id: int,
    miesiac_naleznosci: str,
    data_porodu_tekst: str,
) -> WynikWnioskuWyrownania:
    """Wniosek o jednorazowe wyrównanie do 100 % (art. 31 ust. 4) w miesiącu bez nowego zasiłku 311: ta sama funkcja
    co CLI `place zasilek-zus wniosek-wyrownania`, okno, strona i tryb zdalny. Wyrównuje zasiłki 311 pierwszego roku
    życia dziecka tej osoby na wszystkich jej umowach, które go jeszcze nie mają, a kwota idzie na listę umowy wniosku za `miesiac_naleznosci`. Odmowa bez
    zapisu, gdy nie ma czego wyrównać, wniosek za ten poród już jest, umowa ma pozycję w tym miesiącu, DRA za ten
    miesiąc jest złożona albo wypłaca ZUS. Zwraca numer wniosku i komunikat, którego DRA za ten miesiąc nie zbuduje."""
    umowa = kartoteka.pobierz_umowe(conn, umowa_id)
    if umowa is None:
        raise NieprawidloweDaneError(f"Nie ma umowy płacowej nr {umowa_id}.", kod="place.umowa")
    if umowa.rodzaj != "umowa_o_prace":
        raise NieprawidloweDaneError(
            "Wyrównanie do 100 % dotyczy pracownika z umową o pracę. Zleceniobiorca i członek zarządu nie mają tej ścieżki.",
            kod="place.nieobecnosci",
        )
    pierwszy, ostatni = kartoteka.granice_miesiaca(miesiac_naleznosci)
    if umowa.obowiazuje_od > ostatni or (umowa.obowiazuje_do is not None and umowa.obowiazuje_do < pierwszy):
        raise NieprawidloweDaneError(
            f"Umowa nr {umowa_id} nie obejmuje żadnego dnia miesiąca {miesiac_naleznosci}: wskaż umowę "
            "obowiązującą w tym miesiącu.",
            kod="place.nieobecnosci",
        )
    porod = _data(data_porodu_tekst, "Data porodu")
    zgloszonych, _ = _liczba_do_art_61_ust_2(conn, pierwszy.year)
    if not place_zasilki.platnik_wyplaca_zasilki(zgloszonych, na_dzien=pierwszy):
        raise NieprawidloweDaneError(
            "Wyrównanie do 100 % wypłaca płatnik, a zasiłki za ten rok wypłaca ZUS: wniosku nie ma gdzie wpisać.",
            kod="place.nieobecnosci",
        )
    with operacja(conn, kontekst), transakcja(conn):
        # Odmowy i kandydaci liczą się w tej samej transakcji co zapis wniosku, więc dwa równoległe wnioski za ten
        # sam poród nie przejdą oba. Kolejność jak dotąd: wniosek za poród, potem pozycja umowy, potem DRA.
        kandydaci = _sprawdz_wyrownanie_macierzynskiego(conn, umowa.ubezpieczony_id, porod, pierwszy)
        if lista_plac.umowa_ma_pozycje_w_miesiacu(conn, umowa_id, miesiac_naleznosci):
            raise NieprawidloweDaneError(
                f"Umowa nr {umowa_id} ma już pozycję na liście za {miesiac_naleznosci}, policzoną bez wyrównania. "
                "Wyrównanie wchodzi do pozycji, więc wniosek składa się przed nią.",
                kod="place.nieobecnosci",
            )
        okres_zlozony = _zlozona_dra_niosaca(conn, miesiac_naleznosci)
        if okres_zlozony is not None:
            raise NieprawidloweDaneError(
                f"DRA za {okres_zlozony} jest już złożona (rejestr złożeń) i niesie zasiłki za "
                f"{miesiac_naleznosci}. Wyrównanie nie trafi do złożonej deklaracji, a program nie składa korekty "
                "sam. Odmowa, bez zapisu.",
                kod="place.zasilek",
            )
        id_wniosku = _zapisz_wyrownanie(
            conn,
            umowa_id=umowa_id,
            data_porodu=porod,
            miesiac_naleznosci=miesiac_naleznosci,
            kandydaci=kandydaci,
            zasilek_id=None,
            na_dzien=pierwszy,
        )
        dziennik.zapisz(
            conn,
            operacja="wyrownanie_macierzynskiego_zlozone",
            encja="wniosek_wyrownania_macierzynskiego",
            encja_id=id_wniosku,
            dane_po={
                "umowa_placowa_id": umowa_id,
                "miesiac_naleznosci": miesiac_naleznosci,
                "data_porodu": porod.isoformat(),
                "zasilek_id": None,
                "wyrownane_zasilki": [id_zasilku for id_zasilku, _, _, _ in kandydaci],
            },
        )
        ostrzezenia: list[str] = []
        for okres in sorted(uslugi_zus.okresy_dra_za_naleznosci(conn, miesiac_naleznosci)):
            ostrzezenia.extend(uslugi_zus.oznacz_plik_dra_nieaktualny(uslugi_zus.sciezka_pliku_platnika(cfg, okres)))
    return WynikWnioskuWyrownania(
        id=id_wniosku,
        komunikat=_komunikat_wniosku(id_wniosku, miesiac_naleznosci),
        uwagi=tuple(ostrzezenia),
    )


@dataclass(frozen=True)
class WynikWnioskuWyrownania:
    """Złożony wniosek o wyrównanie: numer i komunikat dla okna, strony i CLI. `uwagi` to ostrzeżenia o plikach DRA,
    których nazwy nie udało się zmienić po złożeniu."""

    id: int
    komunikat: str
    uwagi: tuple[str, ...] = ()


def _komunikat_wniosku(id_wniosku: int, miesiac_naleznosci: str) -> str:
    """Tekst po złożeniu wniosku. Mówi od razu, czego DRA nie zbuduje, bo wiersza RSA dla wyrównania program nie
    zapisuje: źródła nie podają jego okresu ani liczby dni."""
    return (
        f"Złożono wniosek o wyrównanie do 100 % nr {id_wniosku} na listę za {miesiac_naleznosci}. "
        "Pliku DRA za miesiąc wypłaty tej listy program nie zbuduje: wiersza RSA dla wyrównania nie zapisuje, "
        "bo źródła nie podają jego okresu i liczby dni. Złóż DRA w ePłatniku z kwotami z listy płac albo, gdy lista "
        "nie ma jeszcze pozycji tej umowy, cofnij wniosek."
    )


#: Rodzaje, przy których wyjątek z art. 34 zdanie drugie dotyczy chorego dziecka w wieku do 2 lat: pkt 2 (chore
#: dziecko do 14 lat) i pkt 2a (orzeczenie, „chorym dzieckiem”). Pkt 2b tego słowa nie ma, więc wyjątku nie ma.
_RODZAJE_Z_WYJATKIEM_ART_34 = ("chore_dziecko_do_14", "dziecko_niepelnosprawne_2a")


def _sprawdz_pola_kodu(
    kod_swiadczenia: str,
    rodzaj_opieki: str | None,
    inni_czlonkowie_moga_opiekowac: bool | None,
    dziecko_do_2_lat: bool | None,
    *,
    na_dzien: date,
) -> None:
    """Pola tylko zasiłku opiekuńczego (312): rodzaj z art. 32 ust. 1 i odmowa z art. 34.

    Art. 34 zdanie drugie: wyjątek dotyczy wyłącznie opieki nad chorym dzieckiem w wieku do 2 lat. Dlatego
    przy innych członkach gospodarstwa pytamy o wiek dziecka tylko przy rodzajach chorego dziecka (pkt 2 i 2a),
    a dla pozostałych rodzajów odmawiamy wprost. Pkt 2b nie mówi o chorobie, więc przy innych członkach wyjątku nie ma.

    Program nie zgaduje, czyja to opieka, więc rodzaj i oświadczenie o innych członkach muszą być podane.
    Przy innym kodzie te pola są puste.
    """
    wiek = rejestr_regul.liczba_tekst(rejestr_regul.ZASILEK_OPIEKA_CHORE_DZIECKO_WIEK_LAT, na_dzien)
    if kod_swiadczenia == "312":
        if rodzaj_opieki not in place_zasilki.RODZAJE_OPIEKI:
            raise NieprawidloweDaneError(
                "Zasiłek opiekuńczy (312) wymaga rodzaju opieki z art. 32 ust. 1 ustawy zasiłkowej: "
                + ", ".join(place_zasilki.RODZAJE_OPIEKI)
                + ".",
                kod="place.nieobecnosci",
            )
        if inni_czlonkowie_moga_opiekowac is None:
            raise NieprawidloweDaneError(
                "Zasiłek opiekuńczy (312) wymaga oświadczenia, czy poza ubezpieczonym są w tym gospodarstwie "
                "inni członkowie rodziny mogący zapewnić opiekę (art. 34).",
                kod="place.nieobecnosci",
            )
        if inni_czlonkowie_moga_opiekowac is False:
            if dziecko_do_2_lat is not None:
                raise NieprawidloweDaneError(
                    f"Pole „dziecko do {wiek} lat” dotyczy tylko opieki nad chorym dzieckiem, gdy poza ubezpieczonym "
                    "są inni członkowie rodziny (art. 34).",
                    kod="place.nieobecnosci",
                )
            return
        if rodzaj_opieki not in _RODZAJE_Z_WYJATKIEM_ART_34:
            raise NieprawidloweDaneError(
                "Art. 34 ustawy zasiłkowej: zasiłek opiekuńczy nie przysługuje, gdy inny członek rodziny "
                "we wspólnym gospodarstwie może zapewnić opiekę. Wyjątek dotyczy tylko chorego dziecka w wieku "
                f"do {wiek} lat, a przy tym rodzaju opieki program go nie rozpoznaje.",
                kod="place.nieobecnosci",
            )
        if dziecko_do_2_lat is None:
            raise NieprawidloweDaneError(
                "Opieka nad chorym dzieckiem, gdy inni członkowie gospodarstwa mogą się nim zajać, wymaga pola "
                f"„dziecko do {wiek} lat” (art. 34 zdanie drugie): tak albo nie.",
                kod="place.nieobecnosci",
            )
        if not dziecko_do_2_lat:
            raise NieprawidloweDaneError(
                f"Art. 34 ustawy zasiłkowej: wyjątek dla chorego dziecka dotyczy tylko dziecka w wieku do {wiek} lat, "
                "a to dziecko jest starsze. Zasiłek opiekuńczy nie przysługuje, bo inny członek rodziny "
                "może zapewnić opiekę.",
                kod="place.nieobecnosci",
            )
        return
    if rodzaj_opieki is not None or inni_czlonkowie_moga_opiekowac is not None or dziecko_do_2_lat is not None:
        raise NieprawidloweDaneError(
            f"Rodzaj opieki i art. 34 dotyczą tylko zasiłku opiekuńczego (312), a kod {kod_swiadczenia} ich nie ma.",
            kod="place.nieobecnosci",
        )


def ustaw_znacznik_fep(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    umowa_id: int,
    od_dnia_tekst: str,
    podstawa: str,
) -> None:
    """Znacznik pracownika w szczególnych warunkach albo o szczególnym charakterze w kartotece osoby z umowy `umowa_id`
    (art. 36 ust. 1 ustawy o emeryturach pomostowych). Od `od_dnia_tekst` obowiązek składki na FEP trwa do
    zakończenia (`zakoncz_znacznik_fep`). Ponowny wpis zastępuje znacznik i zeruje dzień końca. Bez podstawy
    (tekstu z uzasadnieniem) i bez umowy o pracy to odmowa: program nie przyjmuje znacznika, którego nie umie
    uzasadnić."""
    umowa = kartoteka.pobierz_umowe(conn, umowa_id)
    if umowa is None:
        raise NieprawidloweDaneError(f"Nie ma umowy płacowej nr {umowa_id}.", kod="place.umowa")
    if umowa.rodzaj != "umowa_o_prace":
        raise NieprawidloweDaneError(
            "Znacznik FEP dotyczy pracownika z umową o pracę. Zleceniobiorca i członek zarządu nie mają tej składki.",
            kod="place.fep",
        )
    if "emerytalne" not in umowa.zakres and "rentowe" not in umowa.zakres:
        raise NieprawidloweDaneError(
            f"Umowa nr {umowa_id} nie ma składki emerytalnej ani rentowej. FEP liczy się od podstawy E/R (art. 36 ust. 2), "
            "więc bez niej nie ma czego liczyć.",
            kod="place.fep",
        )
    od_dnia = _data(od_dnia_tekst, "Od dnia (znacznik FEP)")
    if not podstawa.strip():
        raise NieprawidloweDaneError(
            "Znacznik FEP wymaga podstawy: tekstu, na jakiej podstawie praca jest szczególna. Bez podstawy program nie zapisuje.",
            kod="place.fep",
        )
    zatwierdzone = lista_plac.zatwierdzone_miesiace_osoby_od(
        conn, umowa.ubezpieczony_id, od_dnia.strftime("%Y-%m"), tylko_umowy_o_prace=True
    )
    if zatwierdzone:
        raise NieprawidloweDaneError(
            f"Zatwierdzona lista za {zatwierdzone[0]} ma pozycję tej osoby z umowy o pracę policzoną bez tego "
            f"znacznika, a wpis od {od_dnia.isoformat()} nie zmienia zatwierdzonych list. Program ich nie koryguje: "
            f"wpisz znacznik od miesiąca następnego po ostatniej zatwierdzonej liście (za {zatwierdzone[-1]}) albo popraw listę osobnym krokiem.",
            kod="place.fep",
        )
    with operacja(conn, kontekst), transakcja(conn):
        place_fep.ustaw(
            conn, ubezpieczony_id=umowa.ubezpieczony_id, od_dnia=od_dnia, podstawa=podstawa.strip()
        )
        dziennik.zapisz(
            conn,
            operacja="znacznik_fep_ustawiony",
            encja="ubezpieczony_fep",
            encja_id=umowa.ubezpieczony_id,
            dane_po={
                "umowa_placowa_id": umowa_id,
                "od_dnia": od_dnia.isoformat(),
                "podstawa": podstawa.strip(),
            },
        )


def zakoncz_znacznik_fep(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    umowa_id: int,
    do_dnia_tekst: str,
) -> None:
    """Ostatni dzień obowiązku FEP (art. 35 ust. 2 ustawy o emeryturach pomostowych: ustaje z dniem zaprzestania
    pracy w szczególnych warunkach). Ta sama funkcja w CLI, oknie i na stronie. Odmawia bez zapisu, gdy osoba
    nie ma znacznika, gdy umowa nie jest umową o pracę albo gdy dzień końca wypada przed dniem początku."""
    umowa = kartoteka.pobierz_umowe(conn, umowa_id)
    if umowa is None:
        raise NieprawidloweDaneError(f"Nie ma umowy płacowej nr {umowa_id}.", kod="place.umowa")
    if umowa.rodzaj != "umowa_o_prace":
        raise NieprawidloweDaneError(
            "Znacznik FEP dotyczy pracownika z umową o pracę. Zleceniobiorca i członek zarządu nie mają tej składki.",
            kod="place.fep",
        )
    znacznik = place_fep.odczytaj(conn, umowa.ubezpieczony_id)
    if znacznik is None:
        raise NieprawidloweDaneError(
            f"Umowa nr {umowa_id} nie ma znacznika FEP, więc nie ma czego zakończyć.",
            kod="place.fep",
        )
    do_dnia = _data(do_dnia_tekst, "Do dnia (zakończenie FEP)")
    if do_dnia < znacznik.od_dnia:
        raise NieprawidloweDaneError(
            f"Do dnia {do_dnia.isoformat()} wypada przed dniem początku znacznika ({znacznik.od_dnia.isoformat()}).",
            kod="place.fep",
        )
    with operacja(conn, kontekst), transakcja(conn):
        place_fep.zakoncz(conn, ubezpieczony_id=umowa.ubezpieczony_id, do_dnia=do_dnia)
        dziennik.zapisz(
            conn,
            operacja="znacznik_fep_zakonczony",
            encja="ubezpieczony_fep",
            encja_id=umowa.ubezpieczony_id,
            dane_przed={
                "od_dnia": znacznik.od_dnia.isoformat(),
                "do_dnia": None if znacznik.do_dnia is None else znacznik.do_dnia.isoformat(),
            },
            dane_po={
                "umowa_placowa_id": umowa_id,
                "od_dnia": znacznik.od_dnia.isoformat(),
                "do_dnia": do_dnia.isoformat(),
            },
        )


def _fep_za_miesiac(
    znacznik: place_fep.ZnacznikFep | None,
    umowa: UmowaPlacowa,
    pierwszy: date,
    ostatni: date,
    podstawa: Decimal,
) -> bool:
    """Czy składka FEP wchodzi do pozycji za miesiąc. Obowiązek bywa dzienny (art. 35 ust. 2), a podstawa i składka
    są za miesiąc (art. 36 ust. 2 i art. 37 ust. 1). Podstawę pozycji tworzą dni umowy w miesiącu, więc gdy
    znacznik obejmuje wszystkie te dni (zatrudnienie i FEP od 15. dnia), składka wchodzi w całości. Gdy obejmuje tylko
    ich część, przepisy nie mówią, jaką część podstawy przypisać do dni objętych FEP, więc program odmawia,
    chyba że podstawa wynosi zero: wtedy nie ma czego dzielić. Znacznik dotyczy tylko umowy o pracę tej osoby:
    zlecenie i dzieło tej samej osoby nie mają tej składki (art. 36 ust. 1)."""
    if znacznik is None or umowa.rodzaj != "umowa_o_prace":
        return False
    poczatek = max(pierwszy, umowa.obowiazuje_od)
    koniec = ostatni if umowa.obowiazuje_do is None else min(ostatni, umowa.obowiazuje_do)
    if not place_fep.obejmuje_dni(znacznik, poczatek, koniec):
        return False
    if place_fep.obejmuje_wszystkie_dni(znacznik, poczatek, koniec):
        return True
    if podstawa == 0:
        return False
    fep_od = max(poczatek, znacznik.od_dnia)
    fep_do = koniec if znacznik.do_dnia is None else min(koniec, znacznik.do_dnia)
    raise NieprawidloweDaneError(
        f"Znacznik FEP obejmuje tylko część dni umowy w miesiącu {pierwszy:%m.%Y}: umowa obowiązuje "
        f"od {poczatek.isoformat()} do {koniec.isoformat()}, FEP od {fep_od.isoformat()} do {fep_do.isoformat()}. "
        "Art. 35 ust. 2 ustawy o emeryturach pomostowych liczy obowiązek od dnia do dnia, ale art. 36 ust. 2 "
        "i art. 37 ust. 1 podają podstawę i składkę za miesiąc i nie mówią, jaką część podstawy przypisać do dni. "
        "Program nie dzieli podstawy i nie liczy tej pozycji.",
        kod="place.fep_czesc_miesiaca",
    )


def _sprawdz_przypadek_art_31(kod_swiadczenia: str, przypadek: str | None) -> None:
    """Art. 31 ust. 3h: przypadek, którego program nie liczy. Zgłoszenie to zawsze odmowa
    z nazwanym przepisem, zanim powstanie kwota, więc bez wiersza: zasiłek liczony bez tego przepisu byłby błędny."""
    if przypadek is None:
        return
    opis = place_zasilki.PRZYPADKI_ART_31.get(przypadek)
    if opis is None:
        raise NieprawidloweDaneError(
            f"Przypadek art. 31 „{przypadek}” nie jest znany. Dopuszczalne: "
            + ", ".join(place_zasilki.PRZYPADKI_ART_31)
            + ".",
            kod="place.nieobecnosci",
        )
    if kod_swiadczenia not in ("311", "319", "327"):
        raise NieprawidloweDaneError(
            f"Przypadki art. 31 dotyczą tylko zasiłku macierzyńskiego (311, 319, 327), a kod {kod_swiadczenia} ich nie ma.",
            kod="place.nieobecnosci",
        )
    raise NieprawidloweDaneError(
        f"Program nie liczy tego przypadku: {opis}. Zasiłek nie zostaje zapisany; tę część rozliczenia trzeba policzyć poza programem.",
        kod="place.nieobecnosci",
    )


def _kwota_zasilku_bezrobotnego(pobiera: bool | None, wpisana: str) -> Decimal | None:
    """Art. 17c ust. 6 ustawy o świadczeniach rodzinnych (t.j. Dz.U. 2026 poz. 1240): kwota zasiłku dla bezrobotnych
    po zaliczce na PIT, potrzebna tylko przy odpowiedzi „tak”. Przy „tak” brak kwoty odmawia, bo program nie zgaduje
    wysokości zasiłku. Kwota przy „nie” albo bez odpowiedzi jest błędem wołającego: nie ma czego liczyć."""
    if pobiera is not True:
        if wpisana:
            raise NieprawidloweDaneError(
                "Kwota zasiłku dla bezrobotnych (art. 17c ust. 6 ustawy o świadczeniach rodzinnych) podawana jest "
                "tylko przy odpowiedzi „tak”.",
                kod="place.nieobecnosci",
            )
        return None
    if not wpisana:
        raise NieprawidloweDaneError(
            "Matka pobiera zasiłek dla bezrobotnych (art. 17c ust. 6 ustawy o świadczeniach rodzinnych): świadczenie "
            "rodzicielskie przysługuje w wysokości różnicy z tym zasiłkiem pomniejszonym o zaliczkę na PIT. "
            "Program nie zna tej kwoty, więc bez kwoty zasiłku dla bezrobotnych po zaliczce odmawia i zasiłek nie zostaje "
            "zapisany.",
            kod="place.nieobecnosci",
        )
    return place_zasilki.zasilek_bezrobotny_po_zaliczce(parsuj_kwote(wpisana))


def _zapisz_wyrownanie(
    conn: sqlite3.Connection,
    *,
    umowa_id: int,
    data_porodu: date,
    miesiac_naleznosci: str,
    kandydaci: list[tuple[int, Decimal, int, Decimal]],
    zasilek_id: int | None,
    na_dzien: date,
) -> int:
    """Zapisuje wniosek i wyrównanie na zasiłkach 311 pierwszego roku, które wniosek obejmuje. Kwota każdego wiersza
    to 100 % jego podstawy za jego dni minus kwota pobrana za te dni; cały wniosek idzie na listę `miesiac_naleznosci`.
    Wołający ma transakcję."""
    id_wniosku = place_zasilek_zus.wstaw_wniosek(
        conn,
        umowa_id=umowa_id,
        data_porodu=data_porodu,
        miesiac_naleznosci=miesiac_naleznosci,
        zasilek_id=zasilek_id,
    )
    for id_wyrownywanego, podstawa, dni, pobrana in kandydaci:
        kwota = place_zasilki.kwota_wyrownania_macierzynskiego(podstawa, dni, pobrana, na_dzien=na_dzien)
        conn.execute(
            "UPDATE nieobecnosc_zus_rsa SET wyrownanie_macierzynskiego = ?, "
            "wyrownanie_miesiac_naleznosci = ?, wniosek_id = ? WHERE id = ?",
            (str(kwota), miesiac_naleznosci, id_wniosku, id_wyrownywanego),
        )
    return id_wniosku


def _sprawdz_brak_wniosku_przy_319(conn: sqlite3.Connection, ubezpieczony_id: int, okres_od: date) -> None:
    """Art. 31 ust. 4: wyrównanie przysługuje, gdy w pierwszym roku życia dziecka nie wykorzystano ani jednego dnia
    zasiłku za urlop rodzicielski. Zasiłek 319 w tym roku po złożonym wniosku wyklucza wyrównanie, więc odmawia."""
    for wniosek in place_zasilek_zus.wnioski_osoby(conn, ubezpieczony_id):
        koniec_roku = place_zasilki.koniec_pierwszego_roku_zycia(wniosek.data_porodu)
        if wniosek.data_porodu <= okres_od < koniec_roku:
            raise NieprawidloweDaneError(
                "Wniosek o wyrównanie do 100 % za ten poród jest już złożony. Wyrównanie nie przysługuje, gdy w "
                "pierwszym roku życia dziecka wykorzystano zasiłek za urlop rodzicielski (319, art. 31 ust. 4), "
                "więc 319 w tym roku odmawia.",
                kod="place.nieobecnosci",
            )


def _sprawdz_wniosek_przy_311(
    conn: sqlite3.Connection,
    ubezpieczony_id: int,
    data_porodu: date | None,
    okres_od: date,
    wyrownanie_do_100: bool | None,
) -> None:
    """Zasiłek 311 z pierwszego roku życia dodany po wniosku o wyrównanie za ten poród nie dostaje wyrównania: wniosek
    wyrównuje tylko zasiłki, które były w programie w chwili złożenia. Odmawia przed zapisem, z drogą. Wpis z flagą
    wniosku ma własną odmowę (`_sprawdz_wyrownanie_macierzynskiego`), a zasiłek po pierwszym roku nie należy do wniosku."""
    if data_porodu is None or wyrownanie_do_100:
        return
    wniosek = place_zasilek_zus.wniosek_dla_porodu(conn, ubezpieczony_id, data_porodu)
    if wniosek is None or not data_porodu <= okres_od < place_zasilki.koniec_pierwszego_roku_zycia(data_porodu):
        return
    if wniosek.zasilek_id is None:
        droga = f"cofnij wniosek nr {wniosek.id} (`place zasilek-zus wniosek-wyrownania-usun --id {wniosek.id}`)"
    else:
        droga = (
            f"cofnij wniosek przez usunięcie wpisu 311 nr {wniosek.zasilek_id}, z którym go złożono "
            f"(`place zasilek-zus usun --id {wniosek.zasilek_id}`)"
        )
    raise NieprawidloweDaneError(
        f"Wniosek o wyrównanie do 100 % za poród {data_porodu.isoformat()} jest już złożony i nie obejmie tego zasiłku 311: "
        "wyrównuje tylko zasiłki z pierwszego roku, które były w programie w chwili złożenia. "
        f"Droga: {droga}, dodaj zasiłek, złóż wniosek ponownie.",
        kod="place.nieobecnosci",
    )


def _sprawdz_wyrownanie_macierzynskiego(
    conn: sqlite3.Connection, ubezpieczony_id: int, data_porodu: date | None, okres_od: date
) -> list[tuple[int, Decimal, int, Decimal]]:
    """Art. 31 ust. 4: wyrównanie do 100 % płaci się na wniosek po pierwszym roku życia dziecka, gdy w tym roku nie
    wykorzystano ani jednego dnia zasiłku za urlop rodzicielski (319). Wcześniej program odmawia, nie wypłaca z góry.
    Przepis dotyczy osoby: 319 i zasiłki 311 szuka się na wszystkich umów tej osoby, a wniosek za ten poród też po osobie.
    Wniosek wpisany z zasiłkiem `okres_od` wyrównuje zasiłki 311 w wariancie 81,5 % z pierwszego roku, które
    nie mają jeszcze wyrównania. Zwraca je jako (id, podstawa, dni, pobrana); zasiłki bez nadpłaty (pobrana kwota nie
    niższa niż 100 % podstawy za te dni) odpadają, bo zerowy wiersz blokowałby DRA."""
    if data_porodu is None:
        raise NieprawidloweDaneError("Wyrównanie do 100 % wymaga daty porodu.", kod="place.nieobecnosci")
    koniec_roku = place_zasilki.koniec_pierwszego_roku_zycia(data_porodu)
    if okres_od < koniec_roku:
        raise NieprawidloweDaneError(
            f"Wyrównanie do 100 % (art. 31 ust. 4) płaci się po pierwszym roku życia dziecka, czyli od "
            f"{koniec_roku.isoformat()}. Wcześniej program odmawia.",
            kod="place.nieobecnosci",
        )
    if place_zasilek_zus.wniosek_dla_porodu(conn, ubezpieczony_id, data_porodu) is not None:
        raise NieprawidloweDaneError(
            "Wniosek o wyrównanie do 100 % za ten poród jest już złożony. Drugi wniosek wyrównałby te same zasiłki "
            "po raz drugi.",
            kod="place.nieobecnosci",
        )
    wziete = conn.execute(
        "SELECT COUNT(*) FROM nieobecnosc_zus_rsa AS z JOIN umowa_placowa AS u ON u.id = z.umowa_placowa_id "
        "WHERE u.ubezpieczony_id = ? AND z.kod_swiadczenia = '319' "
        "AND z.okres_od >= ? AND z.okres_od < ?",
        (ubezpieczony_id, data_porodu.isoformat(), koniec_roku.isoformat()),
    ).fetchone()[0]
    if wziete:
        raise NieprawidloweDaneError(
            "W pierwszym roku życia dziecka wykorzystano zasiłek za urlop rodzicielski (319, art. 31 ust. 4): "
            "wyrównanie do 100 % nie przysługuje.",
            kod="place.nieobecnosci",
        )
    wiersze = conn.execute(
        "SELECT z.id, z.podstawa_wymiaru, z.liczba_dni, z.kwota FROM nieobecnosc_zus_rsa AS z "
        "JOIN umowa_placowa AS u ON u.id = z.umowa_placowa_id "
        "WHERE u.ubezpieczony_id = ? AND z.kod_swiadczenia = '311' AND z.wariant_wniosku = 'art_30a' "
        "AND z.data_porodu = ? AND z.okres_od >= ? AND z.okres_od < ? "
        "AND z.wyrownanie_macierzynskiego IS NULL ORDER BY z.id",
        (ubezpieczony_id, data_porodu.isoformat(), data_porodu.isoformat(), koniec_roku.isoformat()),
    ).fetchall()
    if not wiersze:
        raise NieprawidloweDaneError(
            "Wyrównanie do 100 % (art. 31 ust. 4) nie ma czego wyrównywać: w pierwszym roku życia dziecka nie ma "
            "zasiłku macierzyńskiego 311 w wariancie 81,5 % tej osoby, na dowolnej jej umowie, który nie był wyrównany.",
            kod="place.nieobecnosci",
        )
    stopa_100 = rejestr_regul.wartosc(rejestr_regul.ZASILEK_MACIERZYNSKI_STOPA_100, okres_od)
    kandydaci: list[tuple[int, Decimal, int, Decimal]] = []
    suma_pobrana = Decimal("0")
    suma_stu_procent = Decimal("0")
    for id_wiersza, podstawa, dni, pobrana in wiersze:
        if podstawa is None or dni is None or pobrana is None:
            raise NieprawidloweDaneError(
                "Zasiłek 311 z pierwszego roku nie ma zapisanej podstawy, liczby dni ani kwoty, więc wyrównania nie da się policzyć.",
                kod="place.nieobecnosci",
            )
        podstawa_d = Decimal(podstawa)
        dni_i = int(dni)
        kwota_pobrana = Decimal(pobrana)
        suma_pobrana += kwota_pobrana
        suma_stu_procent += place_zasilki.kwota_zasilku(podstawa_d, dni_i, stopa_100, na_dzien=okres_od)
        if place_zasilki.kwota_wyrownania_macierzynskiego(podstawa_d, dni_i, kwota_pobrana, na_dzien=okres_od) > 0:
            kandydaci.append((int(id_wiersza), podstawa_d, dni_i, kwota_pobrana))
    if not kandydaci:
        raise NieprawidloweDaneError(
            "Nie ma czego wyrównywać: za zasiłki 311 tej osoby z pierwszego roku, na wszystkich jej umowach, pobrano "
            f"{_kwota_tekst(suma_pobrana)} zł, a 100 % podstawy za te dni to {_kwota_tekst(suma_stu_procent)} zł "
            "(podwyższenie do świadczenia rodzicielskiego, art. 31 ust. 3a).",
            kod="place.nieobecnosci",
        )
    return kandydaci


def _sprawdz_wniosek_30a(
    wariant: str | None, data_tekst: str | None, data_porodu_tekst: str | None
) -> tuple[date | None, date | None]:
    """Art. 30a ust. 1 i art. 31 ust. 3: wariant 81,5 % wymaga wniosku złożonego niepóźniej niż 21 dni po porodzie.
    Termin liczy program z daty porodu i odmawia po terminie. Data wniosku to oświadczenie wołającego, bo
    program nie wie sam, czy wniosek złożono. Zwraca (data wniosku, data porodu); przy innym wariancie oba None."""
    if wariant != "art_30a":
        if (data_tekst or "").strip() or (data_porodu_tekst or "").strip():
            raise NieprawidloweDaneError(
                "Data wniosku z art. 30a i data porodu dotyczą tylko wariantu art_30a (81,5 %).",
                kod="place.nieobecnosci",
            )
        return None, None
    if not (data_porodu_tekst or "").strip():
        raise NieprawidloweDaneError(
            "Wariant 81,5 % (art. 31 ust. 3) wymaga daty porodu: od niej liczy się termin wniosku z art. 30a "
            "ust. 1 (niepóźniej niż 21 dni po porodzie).",
            kod="place.nieobecnosci",
        )
    if not (data_tekst or "").strip():
        raise NieprawidloweDaneError(
            "Wariant 81,5 % (art. 31 ust. 3) wymaga oświadczenia „wniosek z art. 30a złożony w terminie”: "
            "podaj datę złożenia wniosku. Bez oświadczenia program nie wie, czy wniosek złożono, i odmawia.",
            kod="place.nieobecnosci",
        )
    porod = _data(data_porodu_tekst or "", "Data porodu")
    wniosek = _data(data_tekst or "", "Data złożenia wniosku z art. 30a")
    termin = place_zasilki.termin_wniosku_30a(porod)
    if wniosek > termin:
        raise NieprawidloweDaneError(
            f"Wniosek z art. 30a złożony {wniosek.isoformat()} jest po terminie: niepóźniej niż 21 dni po porodzie "
            f"({porod.isoformat()}), czyli do {termin.isoformat()} (art. 30a ust. 1). Bez wniosku w terminie zasiłek "
            "przysługuje w wariancie standard (art. 31 ust. 1-2), a 81,5 % nie przysługuje.",
            kod="place.nieobecnosci",
        )
    return wniosek, porod


def _sprawdz_okres_zasilkowy(
    conn: sqlite3.Connection, ubezpieczony_id: int, okres_od: date, okres_do: date, przyczyna_100: str | None
) -> None:
    """Art. 8 i 9 ustawy zasiłkowej: zasiłek chorobowy tej osoby z dnia `okres_od` nie przekracza limitu okresu
    zasiłkowego. Okres liczy się po osobie, po wszystkich jej umowach: art. 9 ust. 1-2 wiąże okresy z niezdolnością,
    nie z umową, a od 1.01.2027 art. 9 ust. 4 mówi o jednym okresie dla wszystkich tytułów. Wchodzą zasiłki 313 i dni
    wynagrodzenia za chorobę (331) zapisane w programie; niezdolności sprzed wdrożenia programu w bazie nie ma."""
    wczesniej = [(z.okres_od, z.okres_do, z.przyczyna_100) for z in place_zasilek_zus.chorobowe_osoby(conn, ubezpieczony_id)]
    wczesniej += [(od, do, None) for od, do in lista_plac.okresy_choroby_wynagrodzenia_osoby(conn, ubezpieczony_id)]
    place_zasilki.sprawdz_okres_zasilkowy(wczesniej, okres_od, okres_do, przyczyna_100)


def _sprawdz_limit_opieki(
    conn: sqlite3.Connection, ubezpieczony_id: int, rodzaj_opieki: str, okres_od: date, okres_do: date
) -> None:
    """Art. 33: dni zasiłkowe 312 tej osoby we wszystkich jej umowach w roku nowego zasiłku, z nim włącznie, nie
    przekraczają limitów. Dni liczy się jak przy 313 (art. 11 ust. 4-5), z wpisów, także tych, których ZUS wypłaca."""
    dni: dict[str, int] = {}
    for istniejacy in place_zasilek_zus.dla_osoby_w_roku(conn, ubezpieczony_id, okres_od.year):
        if istniejacy.kod_swiadczenia == "312" and istniejacy.rodzaj_opieki is not None:
            dni[istniejacy.rodzaj_opieki] = dni.get(istniejacy.rodzaj_opieki, 0) + place_zasilki.liczba_dni_zasilkowych(
                istniejacy.okres_od, istniejacy.okres_do, maks_dni=place_zasilki.maks_dni_w_miesiacu("312", na_dzien=okres_od)
            )
    dni[rodzaj_opieki] = dni.get(rodzaj_opieki, 0) + place_zasilki.liczba_dni_zasilkowych(
        okres_od, okres_do, maks_dni=place_zasilki.maks_dni_w_miesiacu("312", na_dzien=okres_od)
    )
    place_zasilki.sprawdz_limit_opieki(dni, rok=okres_od.year)


def _zlozona_dra_niosaca(conn: sqlite3.Connection, miesiac: str) -> str | None:
    """Okres DRA, która niesie wyrównanie za `miesiac` i jest już złożona w rejestrze złożeń, albo None."""
    for okres in sorted(uslugi_zus.okresy_dra_za_naleznosci(conn, miesiac)):
        if uslugi_zlozenia.czy_zlozono(conn, kanal=KANAL_DRA, rodzaj=RODZAJ_DRA, okres=okres):
            return okres
    return None


def _powod_zlozonej_dra(cfg: Konfiguracja, conn: sqlite3.Connection, zasilek: place_zasilek_zus.ZasilekZus) -> str:
    """Powód, gdy zasiłek stoi w RSA złożonej DRA: z ZUS za miesiąc choroby albo, w dawnym układzie RSA, za późniejszy,
    a zasiłek płatnika za miesiąc wypłaty listy (`uslugi.zus.okresy_dra_zasilku`). Decyduje treść złożonego
    pliku. Bez pliku program nie wie, czy zasiłek w nim jest, więc też odmawia, chyba że zasiłek dopisano już po złożeniu."""
    for okres in uslugi_zus.okresy_dra_zasilku(conn, zasilek):
        niesie = uslugi_zus.zasilek_w_zlozonej_dra(cfg, conn, zasilek, okres)
        if niesie is None:
            if uslugi_zus.zasilek_dopisany_po_zlozeniu(conn, zasilek, okres):
                continue
            return (
                f"DRA za {okres} jest już złożona (rejestr złożeń), a jej pliku nie ma na dysku, więc program nie "
                "sprawdzi, czy niesie ten zasiłek. Złożona deklaracja zostaje bez zmian."
            )
        if niesie:
            return (
                f"DRA za {okres} jest już złożona (rejestr złożeń) i niesie zasiłek za "
                f"{zasilek.miesiac_naleznosci}. Złożona deklaracja zostaje bez zmian."
            )
    return ""


def _powod_usuniecia_zasilku(
    cfg: Konfiguracja, conn: sqlite3.Connection, zasilek: place_zasilek_zus.ZasilekZus
) -> str:
    """Pusty napis, gdy zasiłek wolno usunąć; inaczej powód odmowy. Złożona DRA, która niesie
    zasiłek, zostaje nietknięta: usunięcie zmieniłoby jej treść po złożeniu. Wyrównanie do 100 % na zasiłku
    (tym, który wyrównuje, albo wpisanym z wnioskiem) zdejmuje się tylko, gdy jego lista nie ma pozycji umowy.
    Zasiłek płatnika zostaje też wtedy, gdy umowa ma pozycję za jego miesiąc: pozycja ma jego kwotę, więc po usunięciu
    lista, księgi i PIT-11 miałyby zasiłek, którego nie ma DRA."""
    powod = _powod_zlozonej_dra(cfg, conn, zasilek)
    if powod:
        return powod
    if zasilek.kwota is not None:
        powod = _powod_pozycji_z_zasilkiem(conn, zasilek)
        if powod:
            return powod
    if zasilek.wniosek_id is not None:
        # Wyrównanie na wierszu liczy się wobec umowy wniosku, który go objął, bo ta umowa może być inna niż wiersza.
        objety = place_zasilek_zus.odczytaj_wniosek(conn, zasilek.wniosek_id)
        if objety is not None:
            powod = _powod_zmiany_wyrownania(conn, objety.umowa_id, objety.miesiac_naleznosci)
            if powod:
                return powod
    wniosek = place_zasilek_zus.wniosek_z_wpisu(conn, zasilek.id)
    if wniosek is not None:
        return _powod_zmiany_wyrownania(conn, wniosek.umowa_id, wniosek.miesiac_naleznosci)
    return ""


def _powod_pozycji_z_zasilkiem(conn: sqlite3.Connection, zasilek: place_zasilek_zus.ZasilekZus) -> str:
    """Pusty napis, gdy umowa nie ma pozycji za miesiąc zasiłku płatnika; inaczej powód, dla którego zasiłek zostaje."""
    miesiac = zasilek.miesiac_naleznosci
    if not lista_plac.umowa_ma_pozycje_w_miesiacu(conn, zasilek.umowa_id, miesiac):
        return ""
    poczatek = f"Zasiłek płatnika za {miesiac} jest już na liście płac, w pozycji umowy nr {zasilek.umowa_id}. "
    if any(
        lista.status == STATUS_ZATWIERDZONA
        and lista.miesiac_naleznosci == miesiac
        and any(p.umowa_id == zasilek.umowa_id for p in lista_plac.pozycje_listy(conn, lista.id))
        for lista in lista_plac.lista_list(conn)
    ):
        return poczatek + "Lista jest zatwierdzona i się nie zmienia, więc zasiłek zostaje."
    return poczatek + "Najpierw usuń tę pozycję z roboczej listy (`place lista pozycja-usun`), potem zasiłek."


def _powod_zmiany_wyrownania(conn: sqlite3.Connection, umowa_id: int, miesiac: str) -> str:
    """Pusty napis, gdy wyrównanie za `miesiac` wolno zdjąć. Umowa z pozycją na liście tego miesiąca ma wyrównanie
    wliczone w pozycję, więc zdjęcie byłoby rozbieżne z listą, zatwierdzoną czy roboczną (wyrównanie z zatwierdzonej
    listy nie znika). Złożona DRA za ten miesiąc też blokuje zmianę, bo niesie wyrównanie."""
    if lista_plac.umowa_ma_pozycje_w_miesiacu(conn, umowa_id, miesiac):
        return (
            f"Wyrównanie do 100 % (art. 31 ust. 4) za {miesiac} jest już na liście umowy nr {umowa_id}, "
            "wliczone w jej pozycję. Zatwierdzona lista je niesie i nie znika. Najpierw usuń pozycję tej umowy z listy."
        )
    okres = _zlozona_dra_niosaca(conn, miesiac)
    if okres is not None:
        return f"DRA za {okres} jest już złożona i niesie wyrównanie za {miesiac}. Złożona deklaracja zostaje bez zmian."
    return ""


def _powod_usuniecia_wniosku(conn: sqlite3.Connection, wniosek: place_zasilek_zus.WniosekWyrownania) -> str:
    """Pusty napis, gdy wniosek bez wpisu wolno cofnąć. Wniosek z wpisem 311 cofa się usunięciem tego wpisu
    (`usun_nieobecnosc_zus_rsa`), więc tu odmawia. Wniosek bez wpisu zdejmuje wyrównanie tak jak zmiana wyrównania."""
    if wniosek.zasilek_id is not None:
        return (
            f"Wniosek nr {wniosek.id} jest złożony z zasiłkiem 311 nr {wniosek.zasilek_id}: cofa się usunięciem "
            f"tego wpisu (`place zasilek-zus usun --id {wniosek.zasilek_id}`)."
        )
    return _powod_zmiany_wyrownania(conn, wniosek.umowa_id, wniosek.miesiac_naleznosci)


def _powod_usuniecia_nieobecnosci_listy(
    conn: sqlite3.Connection, nieobecnosc: lista_plac.NieobecnoscListy
) -> str:
    """Pusty napis, gdy nieobecność listy wolno usunąć: lista robocza i brak pozycji tej umowy
    na niej. Pozycja liczy się z nieobecnością, więc po jej policzeniu usunięcie rozjechałoby kwoty."""
    lista = lista_plac.odczytaj_liste(conn, nieobecnosc.lista_plac_id)
    if lista is None:
        return "Nie ma listy płac tej nieobecności."
    if lista.status != STATUS_ROBOCZY:
        return (
            f"Lista nr {lista.numer or lista.id} jest zatwierdzona: nieobecności z niej "
            "się nie usuwa."
        )
    if any(p.umowa_id == nieobecnosc.umowa_id for p in lista_plac.pozycje_listy(conn, lista.id)):
        return (
            f"Umowa nr {nieobecnosc.umowa_id} ma już pozycję na liście nr {lista.numer or lista.id}, "
            "policzoną z tą nieobecnością. Najpierw usuń tę pozycję (`place lista pozycja-usun`), "
            "potem nieobecność (`place lista nieobecnosc-usun`)."
        )
    return ""


def _osoba_umowy(conn: sqlite3.Connection, umowa_id: int) -> str:
    umowa = kartoteka.pobierz_umowe(conn, umowa_id)
    return "—" if umowa is None else f"{umowa.imie} {umowa.nazwisko}"


@dataclass(frozen=True)
class WpisNieobecnosci:
    """Nieobecność, którą DRA płatnika za miesiąc niesie: wpis listy (331) albo zasiłek ZUS (313).
    `powod` jest pusty, gdy wpis wolno usunąć (`usuwalny`)."""

    zrodlo: str  # "lista" albo "zus"
    id: int
    osoba: str
    kod: str
    okres_od: date
    okres_do: date
    opis: str
    usuwalny: bool
    powod: str
    #: Co skorygować w złożonej DRA z powodu tego zasiłku (`uslugi.zus.korekta_rsa_zasilku`); jest też w `opis`.
    korekta: str = ""
    #: Co sprawdzić w ePłatniku po usunięciu tego wpisu (`uslugi.zus.sprawdzenie_po_usunieciu_zasilku`).
    po_usunieciu: str = ""


def nieobecnosci_miesiaca_dra(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str
) -> tuple[WpisNieobecnosci, ...]:
    """Nieobecności, które DRA płatnika za `okres` niesie: wpisy list z wypłatą w `okres`, zasiłki płatnika
    z `uslugi.zus.zasilki_platnika_w_dra` i zasiłki z ZUS za `okres`. Zasiłek płatnika bez pozycji na liście jest tu, bo
    bez pozycji DRA go nie rozlicza i może odmówić (`zus.dra_rca_zasilek_bez_pozycji`); starszy taki zasiłek wraca w każdej
    późniejszej DRA, aż dostanie pozycję albo zostanie usunięty. Zasiłek z ZUS za wcześniejszy miesiąc
    jest tu tylko wtedy, gdy złożona DRA wymaga jego korekty; `opis` mówi, co skorygować. Zasiłek przypisany do wcześniejszej
    złożonej DRA bez pliku albo bez tego zasiłku w jej pliku jest tu z uwagą, a do tej DRA nie wchodzi.
    Odczyt dla panelu DRA i RCA w oknie i na stronie; usuwalność liczy ta sama reguła co usuwanie."""
    wpisy: list[WpisNieobecnosci] = []
    for lista in lista_plac.lista_list(conn):
        if _okres_wyplaty(lista.data_wyplaty) != okres:
            continue
        stan = "robocza" if lista.status == STATUS_ROBOCZY else "zatwierdzona"
        for nieobecnosc in lista_plac.nieobecnosci_listy(conn, lista.id):
            powod = _powod_usuniecia_nieobecnosci_listy(conn, nieobecnosc)
            wpisy.append(
                WpisNieobecnosci(
                    zrodlo="lista",
                    id=nieobecnosc.id,
                    osoba=_osoba_umowy(conn, nieobecnosc.umowa_id),
                    kod=nieobecnosc.kod_swiadczenia,
                    okres_od=nieobecnosc.okres_od,
                    okres_do=nieobecnosc.okres_do,
                    opis=f"lista nr {lista.numer or lista.id}, {stan}",
                    usuwalny=powod == "",
                    powod=powod,
                )
            )
    miesiac = uslugi_zus.miesiac_naleznosci_dla_dra(okres)
    wpisy_zasilkow: list[tuple[place_zasilek_zus.ZasilekZus, str, str]] = []
    for zasilki, dopisek, bez_pozycji in (
        (uslugi_zus.zasilki_platnika_w_dra(cfg, conn, okres), "", False),
        (uslugi_zus.zasilki_platnika_bez_pozycji(cfg, conn, okres), ", bez pozycji na liście płac", True),
        (uslugi_zus.zasilki_platnika_bez_pozycji_wczesniej(cfg, conn, okres), ", bez pozycji na liście płac", True),
    ):
        for zasilek in zasilki:
            opis = f"zasiłek płatnika za należności {zasilek.miesiac_naleznosci}{dopisek}"
            uwagi = uslugi_zus.zasilek_do_sprawdzenia(cfg, conn, zasilek, okres, bez_pozycji=bez_pozycji)
            if not bez_pozycji:
                uwagi = (*uwagi, *uslugi_zus.zdanie_zlozonej_tej_dra(cfg, conn, zasilek, okres))
            wpisy_zasilkow.append((zasilek, "; UWAGA: ".join((opis, *uwagi)), ""))
    for zasilek, inna, stan in uslugi_zus.zasilki_wczesniejszej_zlozonej(cfg, conn, okres):
        opis = (
            f"zasiłek płatnika za należności {zasilek.miesiac_naleznosci}; UWAGA: "
            f"{uslugi_zus.zdanie_zlozonej_wczesniejszej(inna, stan, okres)}"
        )
        wpisy_zasilkow.append((zasilek, opis, ""))
    for zasilek in uslugi_zus.zasilki_zus_przy_dra(conn, okres):
        korekta = uslugi_zus.korekta_rsa_zasilku(cfg, conn, zasilek)
        if zasilek.miesiac_naleznosci == okres:
            opis = f"zasiłek ZUS za {okres}" + (f"; KOREKTA: {korekta}" if korekta else "")
            wpisy_zasilkow.append((zasilek, opis, korekta))
        elif korekta:
            wpisy_zasilkow.append((zasilek, f"nie wchodzi do DRA za {okres}; KOREKTA: {korekta}", korekta))
    for zasilek, opis, korekta in wpisy_zasilkow:
        powod = _powod_usuniecia_zasilku(cfg, conn, zasilek)
        wpisy.append(
            WpisNieobecnosci(
                zrodlo="zus",
                id=zasilek.id,
                osoba=_osoba_umowy(conn, zasilek.umowa_id),
                kod=zasilek.kod_swiadczenia,
                okres_od=zasilek.okres_od,
                okres_do=zasilek.okres_do,
                opis=opis,
                usuwalny=powod == "",
                powod=powod,
                korekta=korekta,
                po_usunieciu="" if powod else uslugi_zus.sprawdzenie_po_usunieciu_zasilku(cfg, conn, zasilek),
            )
        )
    for wniosek in place_zasilek_zus.wnioski_bez_wpisu_miesiaca(conn, miesiac):
        powod = _powod_usuniecia_wniosku(conn, wniosek)
        od, do = kartoteka.granice_miesiaca(wniosek.miesiac_naleznosci)
        kwota = place_zasilek_zus.kwota_wniosku(conn, wniosek)
        wpisy.append(
            WpisNieobecnosci(
                zrodlo="wniosek",
                id=wniosek.id,
                osoba=_osoba_umowy(conn, wniosek.umowa_id),
                kod="wyrównanie",
                okres_od=od,
                okres_do=do,
                opis=(
                    f"wniosek nr {wniosek.id}, umowa nr {wniosek.umowa_id}, poród {wniosek.data_porodu.isoformat()}, "
                    f"wyrównanie {_kwota_tekst(kwota)} zł"
                ),
                usuwalny=powod == "",
                powod=powod,
            )
        )
    return tuple(wpisy)


def usun_nieobecnosc_listy_plac(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    nieobecnosc_id: int,
) -> None:
    """Usuwa nieobecność listy płac, dopóki lista jest robocza i nie ma na niej pozycji tej umowy.
    Odmowa idzie wyjątkiem bez zmiany w bazie; dziennik niesie dane sprzed usunięcia."""
    with operacja(conn, kontekst), transakcja(conn):
        # Odczyt powodu i DELETE w jednej transakcji: inaczej równoległy zapis pozycji wejdzie między nimi.
        nieobecnosc = lista_plac.odczytaj_nieobecnosc(conn, nieobecnosc_id)
        if nieobecnosc is None:
            raise NieprawidloweDaneError(
                f"Nie ma nieobecności listy nr {nieobecnosc_id}.", kod="place.nieobecnosci"
            )
        powod = _powod_usuniecia_nieobecnosci_listy(conn, nieobecnosc)
        if powod:
            raise NieprawidloweDaneError(powod, kod="place.lista")
        lista_plac.usun_nieobecnosc(conn, nieobecnosc_id)
        dziennik.zapisz(
            conn,
            operacja="nieobecnosc_listy_plac_usunieta",
            encja="nieobecnosc_listy_plac",
            encja_id=nieobecnosc_id,
            dane_przed={
                "lista_plac_id": nieobecnosc.lista_plac_id,
                "umowa_placowa_id": nieobecnosc.umowa_id,
                "kod_swiadczenia": nieobecnosc.kod_swiadczenia,
                "okres_od": nieobecnosc.okres_od.isoformat(),
                "okres_do": nieobecnosc.okres_do.isoformat(),
                "liczba_dni": nieobecnosc.liczba_dni,
                "kwota": str(nieobecnosc.kwota),
            },
        )


def usun_pozycje_listy_plac(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    pozycja_id: int,
) -> WynikZmiany:
    """Usuwa pozycję z roboczej listy i zwraca ostrzeżenia o plikach DRA po zapisie."""
    lista_id = _usun_pozycje_bez_plikow(conn, kontekst=kontekst, pozycja_id=pozycja_id)
    return WynikZmiany(uwagi=_uwagi_plikow_po_zmianie(cfg, conn, lista_id))


def _usun_pozycje_bez_plikow(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    pozycja_id: int,
) -> int:
    """Usuwa pozycję z ROBOCZEJ listy. Późniejsza pozycja tej osoby na tej liście liczyła KUP i pomniejszenie
    z tej pozycji, więc najpierw usuwa się ją. Zatwierdzona lista to odmowa bez zmiany w bazie."""
    # Odczyt i sprawdzenia są w tej samej transakcji co DELETE: zatwierdzenie z innego połączenia nie wejdzie
    # między nimi. DELETE i tak wymaga statusu roboczego, a zero usuniętych wierszy wycofuje transakcję.
    with operacja(conn, kontekst), transakcja(conn):
        wiersz = conn.execute(
            "SELECT p.lista_plac_id, u.ubezpieczony_id, p.umowa_placowa_id "
            "FROM pozycja_listy_plac AS p JOIN umowa_placowa AS u ON u.id = p.umowa_placowa_id "
            "WHERE p.id = ?",
            (pozycja_id,),
        ).fetchone()
        if wiersz is None:
            raise NieprawidloweDaneError(f"Nie ma pozycji listy nr {pozycja_id}.", kod="place.lista")
        lista_id, ubezpieczony_id, umowa_id = (int(x) for x in wiersz)
        lista = lista_plac.odczytaj_liste(conn, lista_id)
        if lista is None or lista.status != STATUS_ROBOCZY:
            raise NieprawidloweDaneError(
                f"Lista płac nr {lista_id} jest zatwierdzona: jej pozycji nie usuwa się. Zmiany wymagałyby "
                "korekty DRA, która jest poza zakresem programu.",
                kod="place.lista",
            )
        pozniejsza = lista_plac.pozniejsza_pozycja_osoby(conn, lista_id, ubezpieczony_id, pozycja_id)
        if pozniejsza is not None:
            raise NieprawidloweDaneError(
                f"Pozycja nr {pozycja_id} nie jest ostatnią pozycją tej osoby na liście nr {lista_id} "
                f"(późniejsza: nr {pozniejsza}). KUP i pomniejszenie późniejszej pozycji liczono z tej, więc "
                "najpierw usuń późniejszą.",
                kod="place.lista",
            )
        if lista_plac.usun_pozycje(conn, pozycja_id) != 1:
            raise NieprawidloweDaneError(
                f"Lista płac nr {lista_id} została zatwierdzona w trakcie usuwania: jej pozycji nie usuwa się.",
                kod="place.lista",
            )
        dziennik.zapisz(
            conn,
            operacja="pozycja_listy_plac_usunieta",
            encja="pozycja_listy_plac",
            encja_id=pozycja_id,
            dane_przed={"lista_plac_id": lista_id, "umowa_placowa_id": umowa_id},
        )
    return lista_id


#: Pola stanu pozycji, które przeliczenie porównuje przed i po: kwoty, podstawy, flagi i zapisany stan sprawdzany przy
#: zatwierdzeniu. Jedna lista, żeby podgląd i kod planu patrzyły na to samo.
_POLA_PRZELICZENIA: tuple[str, ...] = (
    *lista_plac.KWOTY_POZYCJI,
    *lista_plac.KWOTY_MIESIECZNE,
    "podstawa_zaliczki",
    "rodzaj_umowy",
    "rodzaj_152_154",
    "ryczalt_zlecenia",
    "naleznosc_od_uczestnika",
    "podstawa_chorobowa",
    "zwolniona_fp",
    "stan_zatwierdzonych",
    "data_rachunku",
    "godziny",
    "dni_przepracowane",
)


@dataclass(frozen=True)
class ZmianaPolaPozycji:
    """Jedno pole pozycji, które się zmienia: nazwa kolumny, etykieta po polsku i wartości przed i po, tak jak je pokazuje człowiek."""

    pole: str
    etykieta: str
    przed: str
    po: str


@dataclass(frozen=True)
class ZmianaPozycjiListy:
    """Pozycja, którą przeliczenie usuwa i dodaje od nowa: przed i po w polach, które się różnią, z powodami.
    `przed` i `po` to surowe wartości (do kodu planu), `pola` to te same pola z etykietami i tekstem do pokazania."""

    pozycja_id: int
    umowa_id: int
    osoba: str
    umowa_opis: str
    przed: dict[str, str | None]
    po: dict[str, str | None]
    pola: tuple[ZmianaPolaPozycji, ...]
    powody: tuple[str, ...]
    uwagi: tuple[str, ...]


@dataclass(frozen=True)
class BezZmianyPozycja:
    """Pozycja, którą przeliczenie liczy od nowa bez zmiany kwot ani zapisanego stanu."""

    pozycja_id: int
    umowa_id: int
    osoba: str
    umowa_opis: str


@dataclass(frozen=True)
class NieWchodziPozycja:
    """Pozycja, której przeliczenie nie rusza: powód i osobno droga ręczna, którą trzeba przejść samemu."""

    pozycja_id: int
    umowa_id: int
    osoba: str
    umowa_opis: str
    powod: str
    droga_reczna: str


@dataclass(frozen=True)
class PlanPrzeliczeniaListy:
    """Podgląd przeliczenia roboczej listy. `kod` to 12 znaków sha256 z kanonicznego planu: zatwierdzenie go sprawdza.
    `tekst` to gotowy plan do pokazania (okno, strona, CLI); nie wchodzi do `kod`."""

    lista_id: int
    zmiany: tuple[ZmianaPozycjiListy, ...]
    bez_zmian: tuple[BezZmianyPozycja, ...]
    nie_wchodza: tuple[NieWchodziPozycja, ...]
    kod: str
    tekst: str


@dataclass(frozen=True)
class WynikPrzeliczeniaListy:
    """Zapisane przeliczenie: pary (id przed, id po) i ostrzeżenia o zasiłkach i plikach DRA."""

    lista_id: int
    przeliczone: tuple[tuple[int, int], ...]
    uwagi: tuple[str, ...]

    def linie(self) -> tuple[str, ...]:
        """Komunikat po zapisie dla okna i strony: nagłówek i nowe numery pozycji. Ostrzeżenia są w `uwagi`."""
        return (
            f"Zapisano przeliczenie listy płac nr {self.lista_id}. Lista nie jest zatwierdzona.",
            *(f"Pozycja nr {stara} przeliczona: nowa pozycja nr {nowa}." for stara, nowa in self.przeliczone),
        )


@dataclass(frozen=True)
class _WejsciaPozycji:
    """Wejścia `dodaj_pozycje_listy_plac` odtworzone z zapisu, w postaci tekstowej jak przy wpisie z ręki."""

    brutto: str
    natura: str
    autorskie: str
    data_rachunku: str | None
    godziny: str | None
    dni_przepracowane: str | None
    potwierdz_naleznosc_ppk: bool


@dataclass(frozen=True)
class _DoPrzeliczenia:
    pozycja: PozycjaListy
    wejscia: _WejsciaPozycji


@dataclass(frozen=True)
class _Plan:
    publiczny: PlanPrzeliczeniaListy
    #: Dla każdej osoby ze zmianą: jej pozycje od pierwszej zmienionej, w kolejności zapisu.
    do_przeliczenia: tuple[tuple[_DoPrzeliczenia, ...], ...]


class _WycofajSymulacje(Exception):
    """Koniec symulacji jednej osoby: blok `transakcja` ma się wycofać, a stan po przeliczeniu wraca w `wynik`."""

    def __init__(self, wynik: list[tuple[dict[str, str | None], tuple[str, ...]]]) -> None:
        super().__init__("symulacja przeliczenia")
        self.wynik = wynik


class _BladPozycji(Exception):
    """Odmowa dodania jednej pozycji w symulacji. Niesie jej id, żeby podgląd ją nazwał."""

    def __init__(self, pozycja_id: int, komunikat: str) -> None:
        super().__init__(komunikat)
        self.pozycja_id = pozycja_id
        self.komunikat = komunikat


class _NieodtwarzalnaPozycja(Exception):
    """Wejście pozycji nie da się odtworzyć jednoznacznie. Wiadomość to powód, który widzi podgląd."""

    def __init__(self, komunikat: str, *, rodzaj_nie_usuwaj: bool = False) -> None:
        super().__init__(komunikat)
        #: Rodzaj wpisany poleceniem różni się od karty: usunięcie pozycji da rodzaj z karty, więc ręczna droga odpada.
        self.rodzaj_nie_usuwaj = rodzaj_nie_usuwaj


def _stan_pozycji(conn: sqlite3.Connection, pozycja_id: int) -> dict[str, str | None]:
    """Zapisane wartości pól przeliczenia jednej pozycji, jako tekst albo `None`."""
    wiersz = conn.execute(
        f"SELECT {', '.join(_POLA_PRZELICZENIA)} FROM pozycja_listy_plac WHERE id = ?", (pozycja_id,)
    ).fetchone()
    if wiersz is None:
        raise NieprawidloweDaneError(f"Nie ma pozycji listy nr {pozycja_id}.", kod="place.lista")
    return {
        nazwa: None if wiersz[indeks] is None else str(wiersz[indeks])
        for indeks, nazwa in enumerate(_POLA_PRZELICZENIA)
    }


def _taka_sama(a: str | None, b: str | None) -> bool:
    """Czy dwie zapisane wartości są równe. Liczby porządkuje się jako liczby: ten sam grosz bywa zapisany z innym zapisem."""
    if a is None or b is None:
        return a is b
    try:
        return Decimal(a) == Decimal(b)
    except InvalidOperation:
        return a == b


def _zmienione_pola(przed: dict[str, str | None], po: dict[str, str | None]) -> tuple[str, ...]:
    return tuple(pole for pole in _POLA_PRZELICZENIA if not _taka_sama(przed[pole], po[pole]))


#: Polskie nazwy pól pozycji w podglądzie przeliczenia. Okno, strona i CLI biorą je stąd, żeby pokazywały to samo.
ETYKIETY_POL_POZYCJI: dict[str, str] = {
    "brutto": "Brutto",
    "podstawa_spoeczna": "Podstawa składek społecznych",
    "podstawa_er": "Podstawa emerytalna i rentowa",
    "emerytalne_ubezpieczonego": "Emerytalne ubezpieczonego",
    "rentowe_ubezpieczonego": "Rentowe ubezpieczonego",
    "chorobowe_ubezpieczonego": "Chorobowe ubezpieczonego",
    "podstawa_zdrowotnej": "Podstawa zdrowotnej",
    "zdrowotna": "Zdrowotna",
    "kup": "KUP",
    "podstawa_pit": "Podstawa PIT",
    "zaliczka": "Zaliczka",
    "netto": "Netto",
    "emerytalne_platnika": "Emerytalne płatnika",
    "rentowe_platnika": "Rentowe płatnika",
    "wypadkowe_platnika": "Wypadkowe płatnika",
    "fp_fs": "FP i FS",
    "fgsp": "FGŚP",
    "fep": "FEP",
    "koszt_pracodawcy": "Koszt pracodawcy",
    "zasilek_platnika": "Zasiłek płatnika",
    "zwolniony_art21": "Przychód zwolniony z art. 21 pkt 148",
    "zwolniony_152_154": "Przychód zwolniony z art. 21 pkt 152–154",
    "zwolniony_zasilek_148": "Zwolnienie zasiłku macierzyńskiego, pkt 148",
    "zwolniony_zasilek_152_154": "Zwolnienie zasiłku macierzyńskiego, pkt 152–154",
    "natura": "Natura",
    "autorskie": "Brutto z praw autorskich",
    "kup_autorski": "KUP z praw autorskich",
    "ppk_pracodawcy": "PPK pracodawcy",
    "ppk_uczestnika": "PPK uczestnika",
    "ppk_przychod": "Przychód PPK",
    "kup_staly": "Stały KUP",
    "pomniejszenie_pit2": "Pomniejszenie z PIT-2",
    "podstawa_zaliczki": "Podstawa zaliczki",
    "rodzaj_umowy": "Rodzaj umowy",
    "rodzaj_152_154": "Punkt zwolnienia (art. 21)",
    "ryczalt_zlecenia": "Ryczałt 12 %",
    "naleznosc_od_uczestnika": "Należność od uczestnika",
    "podstawa_chorobowa": "Podstawa chorobowa",
    "zwolniona_fp": "Zwolnienie z FP i FGŚP",
    "stan_zatwierdzonych": "Stan zatwierdzonych list osoby",
    "data_rachunku": "Data rachunku",
    "godziny": "Godziny",
    "dni_przepracowane": "Dni przepracowane",
}

#: Pola, które są flagami albo podstawami, a nie kwotami: ich zmiana ma swój powód.
_POLA_FLAG_I_PODSTAW: frozenset[str] = frozenset(
    {"stan_zatwierdzonych", "zwolniona_fp", "podstawa_zaliczki", "rodzaj_umowy", "rodzaj_152_154", "ryczalt_zlecenia"}
)
_KWOTOWE_POLA: frozenset[str] = frozenset(
    (*lista_plac.KWOTY_POZYCJI, *lista_plac.KWOTY_MIESIECZNE, "naleznosc_od_uczestnika", "podstawa_chorobowa")
)
_PODSTAWY_ZALICZKI_TEKST: dict[str, str] = {"rezydent": "zaliczka ze skali", "ryczalt_20": "ryczałt 20 % nierezydenta"}
_PUNKTY_152_154_TEKST: dict[str, str] = {
    "powrot_152": "pkt 152: powrót z zagranicy",
    "rodzina_153": "pkt 153: rodzina 4+",
    "emeryt_154": "pkt 154: praca po wieku emerytalnym",
}
_RODZAJE_UMOWY_TEKST: dict[str, str] = {
    "umowa_o_prace": "umowa o pracę",
    "umowa_zlecenia": "umowa zlecenia",
    "umowa_o_dzielo": "umowa o dzieło",
    "powolanie": "powołanie (członek zarządu)",
}


def _tekst_wartosci(pole: str, wartosc: str | None) -> str:
    """Wartość pola tak, jak ją pokazuje człowiek: kwota z `formatuj_kwote` i złotymi, flagi jako tak albo nie, brak jako „brak”."""
    if wartosc is None:
        return "brak"
    if pole in _KWOTOWE_POLA:
        return f"{formatuj_kwote(Decimal(wartosc))} zł"
    if pole in ("zwolniona_fp", "ryczalt_zlecenia"):
        return "tak" if wartosc == "1" else "nie"
    if pole == "godziny":
        return f"{formatuj_kwote(Decimal(wartosc))} godz."
    if pole == "dni_przepracowane":
        return f"{wartosc} dni"
    if pole == "podstawa_zaliczki":
        return _PODSTAWY_ZALICZKI_TEKST.get(wartosc, wartosc)
    if pole == "rodzaj_152_154":
        return _PUNKTY_152_154_TEKST.get(wartosc, wartosc)
    if pole == "rodzaj_umowy":
        return _RODZAJE_UMOWY_TEKST.get(wartosc, wartosc)
    if pole == "stan_zatwierdzonych":
        return ("zatwierdzone pozycje " + wartosc.replace(",", ", ")) if wartosc else "brak"
    return wartosc


def _pola_zmiany(
    stan_przed: dict[str, str | None], stan_po: dict[str, str | None], pola: tuple[str, ...]
) -> tuple[ZmianaPolaPozycji, ...]:
    return tuple(
        ZmianaPolaPozycji(
            pole=pole,
            etykieta=ETYKIETY_POL_POZYCJI[pole],
            przed=_tekst_wartosci(pole, stan_przed[pole]),
            po=_tekst_wartosci(pole, stan_po[pole]),
        )
        for pole in pola
    )


def _powody_zmiany(zmienione: tuple[str, ...], przed: dict[str, str | None]) -> tuple[str, ...]:
    """Powody zmiany pozycji po polsku, z pól, które się różnią. Pusta lista pól to pozycja, która zmienia się tylko przez wcześniejszą pozycję tej osoby."""
    if not zmienione:
        return ("przeliczana po zmianie wcześniejszej pozycji tej osoby (KUP i pomniejszenie z niej)",)
    powody: list[str] = []
    if "stan_zatwierdzonych" in zmienione:
        powody.append("od dodania pozycji zatwierdzono inną listę tej osoby, więc zapisany stan się nie zgadza")
    if "zwolniona_fp" in zmienione:
        if przed.get("zwolniona_fp") is None:
            powody.append("pozycja sprzed aktualizacji, bez zapisanej wartości zwolnienia z FP i FGŚP; przeliczenie ją uzupełnia")
        else:
            powody.append("zmieniło się zwolnienie z FP i FGŚP tej umowy")
    if {"podstawa_zaliczki", "rodzaj_umowy", "rodzaj_152_154", "ryczalt_zlecenia"} & set(zmienione):
        powody.append("zmieniły się podstawa zaliczki, rodzaj umowy albo ryczałt 12 % z karty umowy")
    if any(pole not in _POLA_FLAG_I_PODSTAW for pole in zmienione):
        powody.append("kwoty przy dzisiejszych danych wychodzą inaczej niż przy dodaniu pozycji")
    return tuple(powody)


def _wejscia_z_zapisu(
    conn: sqlite3.Connection, lista: ListaPlac, pozycja: PozycjaListy, umowa: UmowaPlacowa
) -> _WejsciaPozycji:
    """Odtwarza wejścia z zapisanej pozycji albo mówi, której danej brakuje. Program nie zgaduje.

    Zapis trzyma WYNIKI, nie wejścia: `brutto` to przychód, czyli gotówka plus natura (`przychod = brutto + natura` przy
    dodaniu), a `natura` to natura bez samochodu plus wartość samochodu służbowego. Gotówkę odtwarza się więc jako
    `brutto - natura`, a całą naturę podaje jako naturę bez samochodu. Przychod, składki, zaliczka i netto wychodzą wtedy
    takie same, bo program liczy je z przychodu. Samochód i jego odpłatność nie są potrzebne do odtworzenia kwot, dopóki
    przychód PPK po ustaniu umowy nie zależy od samochodu (warunek niżej). Ekwiwalent blokuje, bo jego kwota jest w brutto,
    a wpisu ekwiwalentu przeliczenie nie odtwarza."""
    if pozycja.rodzaj_umowy is None:
        raise _NieodtwarzalnaPozycja(
            "pozycja sprzed migracji 0343 nie ma zapisanego rodzaju umowy, więc nie wiadomo, jaki rodzaj liczono"
        )
    # Wpis dziennika z poleceniem znaczy, że pole zmieniono po naliczeniu. Zapisane kwoty liczono bez tej zmiany,
    # więc odtworzenie policzyłoby je inaczej mimo braku zmiany danych: pozycja nie wchodzi do planu.
    if _wpisano_poleceniem(conn, pozycja.id, OPERACJA_RODZAJ_POZYCJI):
        raise _NieodtwarzalnaPozycja(
            "rodzaj umowy wpisano poleceniem `place lista pozycja-rodzaj` po naliczeniu, a zapisane kwoty liczono bez niego. "
            "Nowa pozycja weźmie rodzaj z karty umowy, a tym poleceniem się go potem nie zmieni. Gdy karta ma inny rodzaj "
            "niż wpisany ręcznie, nie usuwaj tej pozycji: po usunięciu dostanie rodzaj z karty, a od rodzaju zależy, "
            "czy idzie w PIT-4R i PIT-11, czy w PIT-8AR",
            rodzaj_nie_usuwaj=pozycja.rodzaj_umowy != umowa.rodzaj,
        )
    # Rodzaj wpisany poleceniem sprawdza się wcześniej, bo przy rodzaju innym niż w karcie drogi ręcznej nie ma wcale.
    if lista_plac.ekwiwalent_listy(conn, lista.id, umowa.id) is not None:
        raise _NieodtwarzalnaPozycja(
            "na liście jest ekwiwalent za urlop tej umowy: jego kwota wchodzi do brutto, a przeliczenie nie odtwarza "
            "wpisu ekwiwalentu"
        )
    if _wpisano_poleceniem(conn, pozycja.id, OPERACJA_AUTORSKIE_POZYCJI):
        raise _NieodtwarzalnaPozycja(
            "brutto z praw autorskich wpisano poleceniem `place lista pozycja-autorskie` po naliczeniu, a zapisane kwoty "
            "liczono bez tej kwoty"
        )
    if Decimal(pozycja.kup_autorski) != 0 and pozycja.autorskie == 0:
        raise _NieodtwarzalnaPozycja(
            "pozycja ma KUP z praw autorskich bez kwoty brutto z tych praw (sprzed migracji 0343); program nie wylicza "
            "tej kwoty z KUP, a kwota wpisana poleceniem `place lista pozycja-autorskie` nie wraca do planu. Przed "
            "wklejeniem polecenia dopisz `--autorskie KWOTA` z brutto z praw autorskich tej pozycji; bez tej kwoty nie ma "
            "KUP z praw autorskich i zaliczka wychodzi wyżej"
        )
    # Przychód PPK po ustaniu umowy zależy od samochodu służbowego, którego zapis nie pokazuje, gdy natura jest zero.
    # Przy samochodzie odtworzenie daje inny wynik niż przy dodaniu, więc bez tej wiedzy pozycja nie wchodzi do planu.
    pierwszy, _ = kartoteka.granice_miesiaca(lista.miesiac_naleznosci)
    if pozycja.natura == 0 and kartoteka.przychod_ppk_po_ustaniu_umowy(
        umowa.obowiazuje_do, pierwszy, brutto=pozycja.brutto, natura=Decimal(0), ppk_przychod=pozycja.ppk_przychod
    ):
        raise _NieodtwarzalnaPozycja(
            "pozycja niesie tylko przychód PPK po ustaniu umowy, a zapis nie mówi, czy przy niej był samochód służbowy "
            "(od tego zależy przychód PPK po ustaniu umowy, art. 31a ust. 7 ustawy o PIT). Jeżeli przy tej umowie był "
            "samochód służbowy, nie usuwaj pozycji i nie przechodź drogi ręcznej, bo program nie doda jej z tym samym wynikiem"
        )
    godziny = conn.execute("SELECT godziny FROM pozycja_listy_plac WHERE id = ?", (pozycja.id,)).fetchone()[0]
    gotowka = pozycja.brutto - pozycja.natura
    if gotowka < 0:
        raise _NieodtwarzalnaPozycja("zapisana natura jest większa od brutto pozycji, więc gotówka nie ma sensu")
    return _WejsciaPozycji(
        brutto=str(gotowka),
        natura=str(pozycja.natura) if pozycja.natura != 0 else "",
        autorskie=str(pozycja.autorskie) if pozycja.autorskie != 0 else "",
        data_rachunku=None if pozycja.data_rachunku is None else pozycja.data_rachunku.isoformat(),
        godziny=None if godziny is None else str(godziny),
        dni_przepracowane=None if pozycja.dni_przepracowane is None else str(pozycja.dni_przepracowane),
        potwierdz_naleznosc_ppk=pozycja.naleznosc_od_uczestnika > 0,
    )


def _dodaj_z_wejsc(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    lista_id: int,
    umowa_id: int,
    wejscia: _WejsciaPozycji,
) -> WynikPozycjiListy:
    """Dodaje pozycję tą samą funkcją co ręczne dodanie; przeliczenie nie ma własnego liczenia."""
    with transakcja(conn):
        return _dodaj_pozycje_bez_plikow(
            cfg,
            conn,
            kontekst=kontekst,
            lista_id=lista_id,
            umowa_id=umowa_id,
            brutto_tekst=wejscia.brutto,
            data_rachunku_tekst=wejscia.data_rachunku,
            godziny_tekst=wejscia.godziny,
            natura_tekst=wejscia.natura,
            autorskie_tekst=wejscia.autorskie,
            dni_przepracowane_tekst=wejscia.dni_przepracowane,
            potwierdz_naleznosc_ppk=wejscia.potwierdz_naleznosc_ppk,
        )


def _uwagi_plikow_po_zmianie(cfg: Konfiguracja, conn: sqlite3.Connection, lista_id: int) -> tuple[str, ...]:
    """Ostrzeżenia o plikach DRA po zmianie roboczej listy. Zmiana nazw plików nie cofa się z bazą, więc idzie dopiero
    po zapisie. Podgląd jej nie wykonuje."""
    lista = lista_plac.odczytaj_liste(conn, lista_id)
    if lista is None:
        raise NieprawidloweDaneError(f"Nie ma listy płac nr {lista_id}.", kod="place.lista")
    return uslugi_zus.oznacz_pliki_bez_zasilku_platnika(
        cfg, conn, lista.miesiac_naleznosci, _okres_wyplaty(lista.data_wyplaty)
    )


def _robocza_lista(conn: sqlite3.Connection, lista_id: int) -> ListaPlac:
    lista = lista_plac.odczytaj_liste(conn, lista_id)
    if lista is None:
        raise NieprawidloweDaneError(f"Nie ma listy płac nr {lista_id}.", kod="place.lista")
    if lista.status != STATUS_ROBOCZY:
        raise NieprawidloweDaneError(
            f"Lista płac nr {lista_id} jest zatwierdzona: przeliczenie dotyczy tylko roboczej listy.", kod="place.lista"
        )
    return lista


def _symuluj_osobe(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    lista_id: int,
    do_przeliczenia: tuple[_DoPrzeliczenia, ...],
) -> list[tuple[dict[str, str | None], tuple[str, ...]]]:
    """Usuwa pozycje osoby od ostatniej i dodaje je od nowa w kolejności zapisu, po czym wycofuje całość.
    Zwraca stan po przeliczeniu każdej pozycji i jej uwagi. Odmowa dodania idzie jako `_BladPozycji`."""
    wynik: list[tuple[dict[str, str | None], tuple[str, ...]]] = []
    try:
        with transakcja(conn):
            for d in reversed(do_przeliczenia):
                _usun_pozycje_bez_plikow(conn, kontekst=kontekst, pozycja_id=d.pozycja.id)
            for d in do_przeliczenia:
                try:
                    dodana = _dodaj_z_wejsc(
                        cfg,
                        conn,
                        kontekst=kontekst,
                        lista_id=lista_id,
                        umowa_id=d.pozycja.umowa_id,
                        wejscia=d.wejscia,
                    )
                except NieprawidloweDaneError as blad:
                    raise _BladPozycji(d.pozycja.id, str(blad)) from blad
                wynik.append((_stan_pozycji(conn, dodana.id), dodana.uwagi))
            raise _WycofajSymulacje(wynik)
    except _WycofajSymulacje as koniec:
        return koniec.wynik


#: Plan i odmowa zatwierdzenia mówią tę samą frazą o pozycjach poza planem.
ZDANIE_POZA_PLANEM = "Pozycji poza planem program nie przelicza."
#: Dopisywane do zdania wyżej, gdy któraś pozycja ma drogę ręczną z poleceniami (zob. `_zdanie_poza_planem`).
ZDANIE_O_DRODZE_RECZNEJ = "Jeżeli dane osoby, przy której jest droga ręczna, się zmieniły, przejdź ją raz na osobę."
#: Początek drogi ręcznej z poleceniami. Po nim `_zdanie_poza_planem` poznaje, że zdanie o drodze ręcznej ma sens.
_POCZATEK_DROGI_RECZNEJ = "Ręcznie:"
#: Wskazówka po odmowie symulacji. Odmowa idzie z tymi samymi danymi, więc usunięcie i dodanie bez zmiany danych odmówiłoby tak samo.
#: Program nie podaje gotowych poleceń: co zrobić, zależy od tego, czy dane są błędne, czy prawdziwe.
DROGA_PO_ODMOWIE = (
    "Jeżeli powód odmowy to błąd w karcie umowy albo w kartotece osoby, popraw go i przelicz listę jeszcze raz. "
    "Jeżeli dane są prawdziwe, np. umowa o pracę skończyła się w trakcie miesiąca, usuń pozycje tej osoby od ostatniej "
    "i dodaj je w dawnej kolejności: pozycję z odmową z wartościami, których wymaga powód odmowy (np. dni przepracowane "
    "i nowa kwota), a pozostałe tak jak były. Zapisz ich wartości przed usunięciem: w brutto wpisuje się gotówkę "
    "bez natury, a lista pokazuje obie razem. Pozycji umowy, z której nic się nie należy, nie dodawaj ponownie. "
    "Część miesiąca program liczy tylko dla umowy o pracę: pozycji innej umowy zakończonej w trakcie miesiąca nie doda, "
    "więc jej wypłatę rozlicz poza programem, razem z DRA i PIT. Nie zmieniaj prawdziwych danych tylko po to, by przeliczenie przeszło."
)


def _wskazowka_osoby(lancuch: list[PozycjaListy], tresc: str) -> str:
    """Wskazówka dla jednej osoby z numerami jej pozycji. Numery są w tekście, więc dwie osoby z tym samym powodem
    dostają różne wskazówki, a jedna osoba z kilkoma pozycjami w łańcuchu dostaje jedną."""
    return f"Pozycje nr {', '.join(str(p.id) for p in lancuch)}: {tresc}"


#: Droga osoby, której pozycja ma rodzaj wpisany poleceniem, a karta ma inny. Usunięcie i dodanie dałoby rodzaj z karty,
#: więc ręcznej drogi nie ma.
_BEZ_DROGI_RECZNEJ_RODZAJ = (
    "Drogi ręcznej dla tej osoby nie ma: pozycja z rodzajem wpisanym ręcznie po usunięciu dostanie rodzaj z karty, "
    "a od rodzaju zależy, czy idzie w PIT-4R i PIT-11, czy w PIT-8AR. Pozycji z rodzajem wpisanym ręcznie nie usuwaj."
)


def _zdanie_poza_planem(nie_wchodza: tuple[NieWchodziPozycja, ...]) -> str:
    """Zdanie na końcu planu i w odmowie zatwierdzenia. Zdanie o drodze ręcznej tylko wtedy, gdy któraś pozycja ją ma."""
    if any(n.droga_reczna.startswith(_POCZATEK_DROGI_RECZNEJ) for n in nie_wchodza):
        return f"{ZDANIE_POZA_PLANEM} {ZDANIE_O_DRODZE_RECZNEJ}"
    return ZDANIE_POZA_PLANEM


def _osoba_i_opis(umowa: UmowaPlacowa) -> tuple[str, str]:
    """Osoba i krótki opis umowy w planie: rodzaj i okres obowiązywania, tak jak człowiek czyta je w kartotece."""
    okres = f"od {umowa.obowiazuje_od:%d.%m.%Y}"
    if umowa.obowiazuje_do is not None:
        okres += f" do {umowa.obowiazuje_do:%d.%m.%Y}"
    return f"{umowa.imie} {umowa.nazwisko}", f"{_RODZAJE_UMOWY_TEKST.get(umowa.rodzaj, umowa.rodzaj)}, {okres}"


def _bez_zmiany(pozycja: PozycjaListy, umowa: UmowaPlacowa) -> BezZmianyPozycja:
    osoba, opis = _osoba_i_opis(umowa)
    return BezZmianyPozycja(pozycja_id=pozycja.id, umowa_id=pozycja.umowa_id, osoba=osoba, umowa_opis=opis)


def _polecenie_dodania(conn: sqlite3.Connection, lista_id: int, pozycja: PozycjaListy, gotowka: Decimal) -> str:
    """Polecenie `place lista pozycja` z kwotami zapisanymi przy pozycji: gotówka, natura, brutto z praw autorskich
    i dane wpisywane przy dodaniu. Przy należności od uczestnika dochodzi flaga PPK, bez niej pozycja się nie zapisze."""
    czesci = [f"place lista pozycja --lista {lista_id} --umowa {pozycja.umowa_id} --brutto {_kwota_tekst(gotowka)}"]
    if pozycja.natura:
        czesci.append(f"--natura {_kwota_tekst(pozycja.natura)}")
    if pozycja.autorskie:
        czesci.append(f"--autorskie {_kwota_tekst(pozycja.autorskie)}")
    if pozycja.data_rachunku is not None:
        czesci.append(f"--data-rachunku {pozycja.data_rachunku.isoformat()}")
    godziny = conn.execute("SELECT godziny FROM pozycja_listy_plac WHERE id = ?", (pozycja.id,)).fetchone()[0]
    if godziny is not None:
        czesci.append(f"--godziny {_kwota_tekst(Decimal(str(godziny)))}")
    if pozycja.dni_przepracowane is not None:
        czesci.append(f"--dni-przepracowane {pozycja.dni_przepracowane}")
    if pozycja.naleznosc_od_uczestnika > 0:
        czesci.append("--potwierdz-naleznosc-ppk")
    return " ".join(czesci)


def _tekst_planu(
    lista_id: int,
    zmiany: tuple[ZmianaPozycjiListy, ...],
    bez_zmian: tuple[BezZmianyPozycja, ...],
    nie_wchodza: tuple[NieWchodziPozycja, ...],
) -> str:
    """Gotowy tekst planu dla okna, strony i CLI: każda pozycja z osobą i opisem umowy. Gdy nie ma zmian, na końcu
    stoi zdanie, dlaczego nic się nie zmienia."""
    linie = [
        f"Podgląd przeliczenia listy płac nr {lista_id}. Nic nie zapisano.",
        f"Zmiany: {len(zmiany)}, bez zmian: {len(bez_zmian)}, poza planem: {len(nie_wchodza)}.",
    ]
    for zmiana in zmiany:
        linie.append(f"Pozycja nr {zmiana.pozycja_id}, {zmiana.osoba}, {zmiana.umowa_opis}: {'; '.join(zmiana.powody)}")
        linie.extend(f"  {pole.etykieta}: {pole.przed} → {pole.po}" for pole in zmiana.pola)
        linie.extend(f"  UWAGA: {uwaga}" for uwaga in zmiana.uwagi)
    linie.extend(f"Bez zmian: pozycja nr {b.pozycja_id}, {b.osoba}, {b.umowa_opis}" for b in bez_zmian)
    wypisane_wskazowki: set[str] = set()
    for nie_wchodzi in nie_wchodza:
        linie.append(
            f"Poza planem: pozycja nr {nie_wchodzi.pozycja_id}, {nie_wchodzi.osoba}, {nie_wchodzi.umowa_opis}: "
            f"{nie_wchodzi.powod}"
        )
        # Wskazówka niesie numery pozycji osoby, więc różni się między osobami. Jedna osoba dostaje ją raz, przy
        # pierwszej swojej pozycji, a każda nazwana osoba z odmową ma własną.
        if nie_wchodzi.droga_reczna not in wypisane_wskazowki:
            wypisane_wskazowki.add(nie_wchodzi.droga_reczna)
            linie.append(f"  Wskazówka dla osoby {nie_wchodzi.osoba}: {nie_wchodzi.droga_reczna}")
    if nie_wchodza:
        linie.append(_zdanie_poza_planem(nie_wchodza))
    if not zmiany and not nie_wchodza:
        linie.append(
            f"Nie ma czego przeliczać na liście nr {lista_id}: żadna pozycja nie zmienia kwot ani zapisanego "
            "stanu. Zatwierdzenia nie ma."
        )
    return "\n".join(linie)


def _kanoniczny_plan(
    zmiany: tuple[ZmianaPozycjiListy, ...],
    bez_zmian: tuple[BezZmianyPozycja, ...],
    nie_wchodza: tuple[NieWchodziPozycja, ...],
) -> dict[str, object]:
    return {
        "zmiany": [
            {
                "pozycja": zmiana.pozycja_id,
                "umowa": zmiana.umowa_id,
                "przed": zmiana.przed,
                "po": zmiana.po,
                "powody": list(zmiana.powody),
                "uwagi": list(zmiana.uwagi),
            }
            for zmiana in zmiany
        ],
        "bez_zmian": [b.pozycja_id for b in bez_zmian],
        "nie_wchodza": [
            {"pozycja": n.pozycja_id, "umowa": n.umowa_id, "powod": n.powod, "droga": n.droga_reczna}
            for n in nie_wchodza
        ],
    }


def _droga_reczna(conn: sqlite3.Connection, lista: ListaPlac, lancuch: list[PozycjaListy]) -> str:
    """Ręczna droga dla całej osoby, gdy zapisu nie da się odtworzyć: usunąć jej pozycje od ostatniej, potem dodać je
    od nowa w kolejności zapisu. Gotówka do wpisania to brutto bez natury i bez ekwiwalentu, bo zapisane brutto zawiera
    oba. Przy każdym kroku podane są przyciski okna i sekcje strony, żeby droga dała się przejść bez wiersza poleceń."""
    ekwiwalenty = {e.umowa_id: e.kwota for e in lista_plac.ekwiwalenty_listy(conn, lista.id)}
    usuniecie = ", ".join(f"`place lista pozycja-usun --id {p.id}`" for p in reversed(lancuch))
    gotowki = {p.id: p.brutto - p.natura - ekwiwalenty.get(p.umowa_id, Decimal(0)) for p in lancuch}
    dodanie = "; ".join(
        f"pozycja nr {p.id}: gotówka {_kwota_tekst(gotowki[p.id])} zł"
        + (f", natura {_kwota_tekst(p.natura)} zł" if p.natura else "")
        + f", polecenie `{_polecenie_dodania(conn, lista.id, p, gotowki[p.id])}`"
        for p in lancuch
    )
    # Ekwiwalent sprzed 0267 wpisuje się między usunięciem a dodaniem: zapis przyjmuje tylko umowę bez pozycji na liście.
    return (
        f"{_POCZATEK_DROGI_RECZNEJ} usuń pozycje tej osoby od ostatniej ({usuniecie}; w oknie zaznacz pozycję i kliknij "
        "„Usuń pozycję…”, na stronie wpisz jej numer w sekcji „Usuń pozycję z roboczej listy”)."
        f"{_krok_ekwiwalentu_sprzed_0267(conn, lista, lancuch)} Potem dodaj je od nowa w tej kolejności w roboczej liście "
        f"nr {lista.id} (w oknie „+ Dodaj pozycję…”, na stronie sekcja „Dodaj pozycję”: {dodanie})."
        f"{_zdanie_o_ekwiwalentach(conn, lista, lancuch)}"
    )


def _krok_ekwiwalentu_sprzed_0267(conn: sqlite3.Connection, lista: ListaPlac, lancuch: list[PozycjaListy]) -> str:
    """Krok drogi ręcznej dla ekwiwalentu bez podstawy miesięcznej (wpis sprzed migracji 0267). `place lista ekwiwalent`
    przyjmuje zapis tylko, gdy umowa nie ma pozycji na liście, więc wpis wpisuje się po usunięciu pozycji i przed jej
    dodaniem. Ponowny zapis poprawia istniejący wpis."""
    umowy = {p.umowa_id for p in lancuch}
    return "".join(
        f" Ekwiwalent umowy nr {wpis.umowa_id} sprzed migracji 0267 nie ma podstawy miesięcznej. Po usunięciu pozycji, "
        f"a przed jej dodaniem, wpisz go od nowa: `place lista ekwiwalent --lista {lista.id} --umowa {wpis.umowa_id} "
        f"--dni {wpis.dni} --podstawa-miesieczna KWOTA` (w oknie „+ Ekwiwalent za urlop…”, na stronie sekcja "
        "„Ekwiwalent za niewykorzystany urlop (art. 171 KP)”); podstawę policz z § 15-17 rozporządzenia urlopowego."
        for wpis in lista_plac.ekwiwalenty_listy(conn, lista.id)
        if wpis.umowa_id in umowy and wpis.podstawa_miesieczna is None
    )


def _zdanie_o_ekwiwalentach(conn: sqlite3.Connection, lista: ListaPlac, lancuch: list[PozycjaListy]) -> str:
    """Ekwiwalent z podstawą miesięczną zostaje na liście po usunięciu pozycji, więc nie wpisuje się go ponownie."""
    umowy = {p.umowa_id for p in lancuch}
    return "".join(
        f" Ekwiwalent umowy nr {wpis.umowa_id} zostaje na liście, nie wpisuj go ponownie."
        for wpis in lista_plac.ekwiwalenty_listy(conn, lista.id)
        if wpis.umowa_id in umowy and wpis.podstawa_miesieczna is not None
    )


def _plan_listy(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, lista: ListaPlac
) -> _Plan:
    """Plan przeliczenia: każdą osobę symuluje się osobno w bloku, który się wycofuje. Osoba z pozycją bez
    odtwarzalnych wejść albo z odmową dodania nie wchodzi do planu w całości."""
    pozycje = lista_plac.pozycje_listy(conn, lista.id)
    umowy: dict[int, UmowaPlacowa] = {}
    osoby: dict[int, list[PozycjaListy]] = {}
    for pozycja in pozycje:
        umowa = kartoteka.pobierz_umowe(conn, pozycja.umowa_id)
        if umowa is None:
            raise NieprawidloweDaneError(
                f"Nie ma umowy płacowej nr {pozycja.umowa_id} (pozycja nr {pozycja.id}).", kod="place.umowa"
            )
        umowy[pozycja.id] = umowa
        osoby.setdefault(umowa.ubezpieczony_id, []).append(pozycja)

    zmiany: list[ZmianaPozycjiListy] = []
    bez_zmian: list[BezZmianyPozycja] = []
    nie_wchodza: list[NieWchodziPozycja] = []
    do_przeliczenia: list[tuple[_DoPrzeliczenia, ...]] = []
    for lancuch in osoby.values():
        odtworzone: list[_DoPrzeliczenia] = []
        blokady: dict[int, str] = {}
        rodzaj_nie_usuwaj = False
        for pozycja in lancuch:
            try:
                wejscia = _wejscia_z_zapisu(conn, lista, pozycja, umowy[pozycja.id])
            except _NieodtwarzalnaPozycja as blad:
                blokady[pozycja.id] = str(blad)
                rodzaj_nie_usuwaj = rodzaj_nie_usuwaj or blad.rodzaj_nie_usuwaj
                continue
            odtworzone.append(_DoPrzeliczenia(pozycja=pozycja, wejscia=wejscia))
        if blokady:
            pierwsza, pierwszy_powod = next(iter(blokady.items()))
            droga = (
                _wskazowka_osoby(lancuch, _BEZ_DROGI_RECZNEJ_RODZAJ)
                if rodzaj_nie_usuwaj
                else _droga_reczna(conn, lista, lancuch)
            )
            for pozycja in lancuch:
                if pozycja.id in blokady:
                    powod = blokady[pozycja.id]
                else:
                    powod = f"osoba ma pozycję nr {pierwsza}, której wejścia nie da się odtworzyć: {pierwszy_powod}"
                osoba, opis = _osoba_i_opis(umowy[pozycja.id])
                nie_wchodza.append(
                    NieWchodziPozycja(
                        pozycja_id=pozycja.id,
                        umowa_id=pozycja.umowa_id,
                        osoba=osoba,
                        umowa_opis=opis,
                        powod=powod,
                        droga_reczna=droga,
                    )
                )
            continue

        przed = {pozycja.id: _stan_pozycji(conn, pozycja.id) for pozycja in lancuch}
        try:
            po = _symuluj_osobe(
                cfg, conn, kontekst=kontekst, lista_id=lista.id, do_przeliczenia=tuple(odtworzone)
            )
        except (_BladPozycji, NieprawidloweDaneError) as blad:
            sprawca = blad.pozycja_id if isinstance(blad, _BladPozycji) else None
            komunikat = blad.komunikat if isinstance(blad, _BladPozycji) else str(blad)
            # Odmowa symulacji idzie bez poleceń: po usunięciu i dodaniu wejścia odmówiłyby tak samo, a co zrobić,
            # zależy od tego, czy dane są błędne, czy prawdziwe. Wskazówka idzie do całego łańcucha osoby.
            droga = _wskazowka_osoby(lancuch, DROGA_PO_ODMOWIE)
            for pozycja in lancuch:
                if sprawca is None or sprawca == pozycja.id:
                    powod = f"przeliczenie odmawia: {komunikat}"
                else:
                    powod = f"osoba ma pozycję nr {sprawca}, której przeliczenie odmawia: {komunikat}"
                osoba, opis = _osoba_i_opis(umowy[pozycja.id])
                nie_wchodza.append(
                    NieWchodziPozycja(
                        pozycja_id=pozycja.id,
                        umowa_id=pozycja.umowa_id,
                        osoba=osoba,
                        umowa_opis=opis,
                        powod=powod,
                        droga_reczna=droga,
                    )
                )
            continue

        pierwsza_zmiana = next(
            (
                indeks
                for indeks, (d, (stan_po, _)) in enumerate(zip(odtworzone, po))
                if _zmienione_pola(przed[d.pozycja.id], stan_po)
            ),
            None,
        )
        if pierwsza_zmiana is None:
            bez_zmian.extend(_bez_zmiany(pozycja, umowy[pozycja.id]) for pozycja in lancuch)
            continue
        bez_zmian.extend(_bez_zmiany(d.pozycja, umowy[d.pozycja.id]) for d in odtworzone[:pierwsza_zmiana])
        for d, (stan_po, uwagi) in zip(odtworzone[pierwsza_zmiana:], po[pierwsza_zmiana:]):
            stan_przed = przed[d.pozycja.id]
            pola = _zmienione_pola(stan_przed, stan_po)
            osoba, opis = _osoba_i_opis(umowy[d.pozycja.id])
            zmiany.append(
                ZmianaPozycjiListy(
                    pozycja_id=d.pozycja.id,
                    umowa_id=d.pozycja.umowa_id,
                    osoba=osoba,
                    umowa_opis=opis,
                    przed={pole: stan_przed[pole] for pole in pola},
                    po={pole: stan_po[pole] for pole in pola},
                    pola=_pola_zmiany(stan_przed, stan_po, pola),
                    powody=_powody_zmiany(pola, stan_przed),
                    uwagi=uwagi,
                )
            )
        do_przeliczenia.append(tuple(odtworzone[pierwsza_zmiana:]))

    zmiany_posortowane = tuple(sorted(zmiany, key=lambda z: z.pozycja_id))
    bez_zmian_posortowane = tuple(sorted(bez_zmian, key=lambda b: b.pozycja_id))
    nie_wchodza_posortowane = tuple(sorted(nie_wchodza, key=lambda n: n.pozycja_id))
    kanoniczny = _kanoniczny_plan(zmiany_posortowane, bez_zmian_posortowane, nie_wchodza_posortowane)
    publiczny = PlanPrzeliczeniaListy(
        lista_id=lista.id,
        zmiany=zmiany_posortowane,
        bez_zmian=bez_zmian_posortowane,
        nie_wchodza=nie_wchodza_posortowane,
        kod=plan_zmiany.kod_planu(kanoniczny),
        tekst=_tekst_planu(lista.id, zmiany_posortowane, bez_zmian_posortowane, nie_wchodza_posortowane),
    )
    return _Plan(publiczny=publiczny, do_przeliczenia=tuple(do_przeliczenia))


def przelicz_liste_plac(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, lista_id: int
) -> PlanPrzeliczeniaListy:
    """Podgląd przeliczenia roboczej listy: każdą pozycję liczy od nowa tym samym kodem co dodanie, a nic nie zapisuje.
    Cały przebieg idzie w bloku, który się wycofuje, więc dziennik i wiersze wracają do stanu sprzed wywołania."""

    def _podglad() -> _Plan:
        lista = _robocza_lista(conn, lista_id)
        return _plan_listy(cfg, conn, kontekst=kontekst, lista=lista)

    plan = plan_zmiany.proba(conn, _podglad)
    return plan.publiczny


def zatwierdz_przeliczenie_listy_plac(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, lista_id: int, kod: str
) -> WynikPrzeliczeniaListy:
    """Zapisuje przeliczenie, które pokazał podgląd, w jednej transakcji. Plan liczy się od nowa w tej samej
    transakcji: gdy jego kod nie zgadza się z podanym, nic nie zapisuje. Zatwierdzenie przeliczenia nie zatwierdza listy."""
    przeliczone: list[tuple[int, int]] = []
    uwagi: list[str] = []
    with operacja(conn, kontekst), transakcja(conn):
        lista = _robocza_lista(conn, lista_id)
        plan = _plan_listy(cfg, conn, kontekst=kontekst, lista=lista)
        if plan.publiczny.kod != kod:
            raise NieprawidloweDaneError(
                "Stan zmienił się od podglądu, więc nic nie zapisano: pokaż podgląd jeszcze raz "
                f"(`place lista przelicz --lista {lista_id}`, w oknie i na stronie „Przelicz listę”) i zatwierdź kod z nowego wydruku.",
                kod="place.przeliczenie",
            )
        if not plan.publiczny.zmiany:
            if plan.publiczny.nie_wchodza:
                raise NieprawidloweDaneError(
                    f"Na liście nr {lista_id} nie ma zmian do zatwierdzenia. "
                    f"{_zdanie_poza_planem(plan.publiczny.nie_wchodza)}",
                    kod="place.przeliczenie",
                )
            raise NieprawidloweDaneError(
                f"Nie ma czego przeliczać na liście nr {lista_id}: żadna pozycja nie zmienia kwot ani zapisanego stanu.",
                kod="place.przeliczenie",
            )
        for lancuch in plan.do_przeliczenia:
            for d in reversed(lancuch):
                _usun_pozycje_bez_plikow(conn, kontekst=kontekst, pozycja_id=d.pozycja.id)
            for d in lancuch:
                dodana = _dodaj_z_wejsc(
                    cfg,
                    conn,
                    kontekst=kontekst,
                    lista_id=lista_id,
                    umowa_id=d.pozycja.umowa_id,
                    wejscia=d.wejscia,
                )
                przeliczone.append((d.pozycja.id, dodana.id))
                uwagi.extend(dodana.uwagi)
        dziennik.zapisz(
            conn,
            operacja="lista_plac_przeliczona",
            encja="lista_plac",
            encja_id=lista_id,
            dane_po={
                **_kanoniczny_plan(plan.publiczny.zmiany, plan.publiczny.bez_zmian, plan.publiczny.nie_wchodza),
                "kod": kod,
                "nowe_id": {str(stara): nowa for stara, nowa in przeliczone},
            },
        )
    uwagi_plikow = _uwagi_plikow_po_zmianie(cfg, conn, lista_id)
    return WynikPrzeliczeniaListy(
        lista_id=lista_id,
        przeliczone=tuple(przeliczone), uwagi=tuple(dict.fromkeys([*uwagi, *uwagi_plikow]))
    )


#: Wpis dziennika, którym polecenie `place lista pozycja-rodzaj` wpisało rodzaj umowy pozycji. Tylko taki wpis
#: pozwala ten rodzaj poprawić; rodzaju z chwili naliczenia wpisu nie ma i nie zmienia się.
OPERACJA_RODZAJ_POZYCJI = "pozycja_listy_plac_rodzaj_umowy"


def _wpisano_poleceniem(conn: sqlite3.Connection, pozycja_id: int, operacja_wpisu: str) -> bool:
    """Czy pozycja ma wpis dziennika z poleceniem `operacja_wpisu`. Wartość z naliczenia takiego wpisu nie ma, więc
    ten wpis odróżnia wartość wpisaną ręcznie (do poprawy ze śladem) od wartości z naliczenia (bez zmiany)."""
    return (
        conn.execute(
            "SELECT 1 FROM dziennik_zdarzen WHERE encja = 'pozycja_listy_plac' AND encja_id = ? AND operacja = ? LIMIT 1",
            (pozycja_id, operacja_wpisu),
        ).fetchone()
        is not None
    )


def ustaw_rodzaj_pozycji_listy_plac(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    pozycja_id: int,
    rodzaj: str,
) -> None:
    """Wpisuje albo poprawia rodzaj umowy pozycji bez rodzaju (sprzed migracji 0343 albo rodzaju zmienionego na karcie
    po naliczeniu). Poprawka działa tylko na rodzaju wpisanym tą usugą (wpis dziennika), rodzaju z naliczenia nie
    rusza. Kwot nie rusza, także na zatwierdzonej liście: deklaracje czytają rodzaj z pozycji. Umowa o pracy nie idzie
    na pozycję z ryczałtem 12 % ani 20 %: ryczałt jest w PIT-8AR, etat w PIT-4R i PIT-11. Zapis idzie do dziennika
    z dawnym i nowym rodzajem."""
    if rodzaj not in kartoteka.RODZAJE_UMOWY:
        raise NieprawidloweDaneError(
            f"Rodzaj „{rodzaj}” nie jest znany. Dopuszczalne: " + ", ".join(kartoteka.RODZAJE_UMOWY) + ".",
            kod="place.rodzaj",
        )
    with operacja(conn, kontekst), transakcja(conn):
        wiersz = conn.execute(
            "SELECT p.lista_plac_id, p.umowa_placowa_id, p.rodzaj_umowy, u.rodzaj, l.status, "
            "p.ryczalt_zlecenia, p.podstawa_zaliczki "
            "FROM pozycja_listy_plac AS p JOIN lista_plac AS l ON l.id = p.lista_plac_id "
            "JOIN umowa_placowa AS u ON u.id = p.umowa_placowa_id WHERE p.id = ?",
            (pozycja_id,),
        ).fetchone()
        if wiersz is None:
            raise NieprawidloweDaneError(f"Nie ma pozycji listy nr {pozycja_id}.", kod="place.lista")
        lista_id, umowa_id, obecny, rodzaj_karty, status, ryczalt, podstawa = wiersz
        if obecny is not None and not _wpisano_poleceniem(conn, pozycja_id, OPERACJA_RODZAJ_POZYCJI):
            raise NieprawidloweDaneError(
                f"Pozycja nr {pozycja_id} ma już rodzaj umowy „{obecny}” zapisany przy naliczeniu. Ten rodzaj "
                "nie zmienia się poleceniem.",
                kod="place.rodzaj",
            )
        if rodzaj == obecny:
            raise NieprawidloweDaneError(f"Pozycja nr {pozycja_id} ma już rodzaj „{rodzaj}”.", kod="place.rodzaj")
        if rodzaj == "umowa_o_prace" and (ryczalt or podstawa == lista_plac.PODSTAWA_RYCZALT_NIEREZYDENTA):
            raise NieprawidloweDaneError(
                f"Pozycja nr {pozycja_id} idzie ryczałtem (zlecenie 12 % albo nierezydent 20 %), a umowa o pracy idzie "
                "etatem: PIT-4R i PIT-11 zamiast PIT-8AR. Na tę pozycję wpisz rodzaj zlecenia, dzieła albo powołania.",
                kod="place.rodzaj",
            )
        if lista_plac.ustaw_rodzaj_umowy(conn, pozycja_id, rodzaj, obecny) != 1:
            raise NieprawidloweDaneError(
                f"Pozycja nr {pozycja_id} zmieniła się w trakcie zapisu rodzaju. Sprawdź ją i spróbuj ponownie.",
                kod="place.rodzaj",
            )
        dziennik.zapisz(
            conn,
            operacja=OPERACJA_RODZAJ_POZYCJI,
            encja="pozycja_listy_plac",
            encja_id=pozycja_id,
            dane_przed={"rodzaj_umowy": obecny},
            dane_po={
                "rodzaj_umowy": rodzaj,
                "rodzaj_na_karcie": rodzaj_karty,
                "lista_plac_id": lista_id,
                "umowa_placowa_id": umowa_id,
                "status_listy": status,
            },
        )


#: Wpis dziennika, którym polecenie `place lista podstawa-chorobowa` wpisało podstawy chorobowe pozycji sprzed migracji 0476.
OPERACJA_PODSTAWA_CHOROBOWA = "pozycja_listy_plac_podstawa_chorobowa"


def ustaw_podstawe_chorobowej_pozycji(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    pozycja_id: int,
    podstawa_tekst: str,
) -> None:
    """Wpisuje podstawę chorobową pozycji zatwierdzonej listy, która nie ma jej zapisanej (kolumna NULL, sprzed migracji
    0476), gdy suma dobrowolnych podstaw osoby w miesiącu przekracza limit 250 %. Program nie zgaduje przycięcia, więc
    płatnik podaje podstawę, którą policzył. Kwota musi mieścić się w podstawie społecznej pozycji i w limicie, a składka
    z niej, do grosza, równać się składce zapisanej przy pozycji. Zmienia się tylko ta podstawa, kwoty listy zostają;
    dziennik niesie wpis z limitem i składką, na podstawie których ją sprawdzono."""
    podstawa = _kwota_grosze(podstawa_tekst, "Podstawa chorobowa")
    with operacja(conn, kontekst), transakcja(conn):
        wiersz = conn.execute(
            "SELECT p.lista_plac_id, p.umowa_placowa_id, p.podstawa_chorobowa, p.podstawa_spoeczna, "
            "p.chorobowe_ubezpieczonego, l.status, l.miesiac_naleznosci, l.data_wyplaty "
            "FROM pozycja_listy_plac AS p JOIN lista_plac AS l ON l.id = p.lista_plac_id WHERE p.id = ?",
            (pozycja_id,),
        ).fetchone()
        if wiersz is None:
            raise NieprawidloweDaneError(f"Nie ma pozycji listy nr {pozycja_id}.", kod="place.lista")
        lista_id, umowa_id, zapisana, podstawa_spoeczna, skladka, status, miesiac, wyplata = wiersz
        if status != STATUS_ZATWIERDZONA:
            raise NieprawidloweDaneError(
                f"Pozycja nr {pozycja_id} jest na roboczej liście. Jej podstawę chorobową liczy program przy dodaniu, "
                "więc nie ma czego wpisywać.",
                kod="place.podstawa_chorobowa",
            )
        if zapisana is not None:
            raise NieprawidloweDaneError(
                f"Pozycja nr {pozycja_id} ma podstawę chorobową zapisaną przy liczeniu. Ta kwota nie zmienia się poleceniem.",
                kod="place.podstawa_chorobowa",
            )
        umowa = kartoteka.pobierz_umowe(conn, umowa_id)
        if umowa is None or not obliczenia.dobrowolne_chorobowe(umowa.rodzaj, umowa.zakres):
            raise NieprawidloweDaneError(
                f"Pozycja nr {pozycja_id} nie ma dobrowolnego chorobowego, więc nie ma limitu 250 %. DRA i RCA biorą "
                "jej podstawę społeczną i nie czytają tego wpisu.",
                kod="place.podstawa_chorobowa",
            )
        pierwszy = kartoteka.granice_miesiaca(miesiac)[0]
        wyplata_data = date.fromisoformat(str(wyplata))
        limit = obliczenia.limit_chorobowej_250(wyplata_data.replace(day=1))
        wartosc_spoeczna = Decimal(str(podstawa_spoeczna))
        if podstawa > min(wartosc_spoeczna, limit):
            raise NieprawidloweDaneError(
                f"Podstawa {podstawa} zł jest większa niż podstawa społeczna pozycji ({wartosc_spoeczna} zł) albo "
                f"przekracza limit 250 % ({limit} zł). Program nie zapisze takiej podstawy.",
                kod="place.podstawa_chorobowa",
            )
        zapisana_skladka = Decimal(str(skladka))
        if not obliczenia.podstawa_chorobowa_zgodna_ze_skladka(podstawa, zapisana_skladka, pierwszy):
            raise NieprawidloweDaneError(
                f"Podstawa nie pasuje do składki: przy pozycji zapisano składkę chorobową {zapisana_skladka} zł, a z "
                f"podstawy {podstawa} zł wychodzi inna kwota w miesiącu należności. Program nie zapisze tej podstawy. "
                "Sprawdź kwotę podstawy z dokumentów płatnika.",
                kod="place.podstawa_chorobowa",
            )
        if conn.execute(
            "UPDATE pozycja_listy_plac SET podstawa_chorobowa = ? WHERE id = ? AND podstawa_chorobowa IS NULL",
            (str(podstawa), pozycja_id),
        ).rowcount != 1:
            raise NieprawidloweDaneError(
                f"Pozycja nr {pozycja_id} zmieniła się w trakcie zapisu podstawy. Sprawdź ją i spróbuj ponownie.",
                kod="place.podstawa_chorobowa",
            )
        dziennik.zapisz(
            conn,
            operacja=OPERACJA_PODSTAWA_CHOROBOWA,
            encja="pozycja_listy_plac",
            encja_id=pozycja_id,
            dane_przed={"podstawa_chorobowa": None},
            dane_po={
                "podstawa_chorobowa": str(podstawa),
                "limit_chorobowej": str(limit),
                "skladka_zapisana": str(zapisana_skladka),
                "lista_plac_id": lista_id,
                "umowa_placowa_id": umowa_id,
            },
        )


#: Wpis dziennika, którym polecenie `place lista pozycja-autorskie` wpisało brutto z praw autorskich pozycji.
OPERACJA_AUTORSKIE_POZYCJI = "pozycja_listy_plac_autorskie"


def ustaw_autorskie_pozycji_listy_plac(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    pozycja_id: int,
    kwota_tekst: str,
) -> None:
    """Wpisuje brutto z praw autorskich pozycji, która ma KUP z tego tytułu, a kwoty nie ma (pozycja sprzed migracji
    0343: kolumna `autorskie` ma zero). Kwoty nie wylicza z KUP: KUP 50 % nie daje się odwrócić bez limitu roku,
    więc kwotę bierze się z dokumentów. Kwota większa od brutto pozycji to odmowa. Poprawka działa tylko na kwocie
    wpisaną tą usługą (wpis dziennika). Na zatwierdzonej liście zmienia się tylko ta kwota, kwoty wynagrodzenia zostają,
    a P_34 bierze tę kwotę. Zapis idzie do dziennika ze starą i nową kwotą."""
    kwota = _kwota_grosze(kwota_tekst, "Brutto z praw autorskich")
    with operacja(conn, kontekst), transakcja(conn):
        wiersz = conn.execute(
            "SELECT p.lista_plac_id, p.umowa_placowa_id, p.autorskie, p.kup_autorski, p.brutto, p.rodzaj_umowy, "
            "p.zwolniony_art21, p.zwolniony_152_154, l.status "
            "FROM pozycja_listy_plac AS p JOIN lista_plac AS l ON l.id = p.lista_plac_id WHERE p.id = ?",
            (pozycja_id,),
        ).fetchone()
        if wiersz is None:
            raise NieprawidloweDaneError(f"Nie ma pozycji listy nr {pozycja_id}.", kod="place.lista")
        lista_id, umowa_id, obecny, kup_autorski, brutto, rodzaj, zwolniony_21, zwolniony_152, status = wiersz
        if rodzaj == "umowa_o_dzielo":
            raise NieprawidloweDaneError(
                f"Pozycja nr {pozycja_id} to dzieło. Dzieło z przeniesieniem praw autorskich idzie do wiersza 9, "
                "którego program nie wykazuje, więc wpisana kwota nie odblokuje PIT-11.",
                kod="place.autorskie",
            )
        if Decimal(kup_autorski) == 0:
            raise NieprawidloweDaneError(
                f"Pozycja nr {pozycja_id} nie ma KUP z praw autorskich, więc nie ma kwoty do wpisania.",
                kod="place.autorskie",
            )
        if Decimal(obecny) != 0 and not _wpisano_poleceniem(conn, pozycja_id, OPERACJA_AUTORSKIE_POZYCJI):
            raise NieprawidloweDaneError(
                f"Pozycja nr {pozycja_id} ma brutto z praw autorskich {obecny} zapisane przy naliczeniu. Ta kwota "
                "nie zmienia się poleceniem.",
                kod="place.autorskie",
            )
        if kwota > Decimal(brutto):
            raise NieprawidloweDaneError(
                f"Brutto z praw autorskich ({kwota} zł) jest większe od brutto pozycji nr {pozycja_id} ({brutto} zł).",
                kod="place.autorskie",
            )
        # KUP 50 % liczy się z przychodu z tych praw, więc nie może przekraczać połowy ich opodatkowanej części.
        # Opodatkowana część kwoty to ta sama proporcja, co przy P_34 (`_autorski_opodatkowany`), bo zwolnienie z art. 21
        # idzie z brutto pozycji. Tolerancja grosza mieści zaokrąglenie KUP.
        brutto_dec = Decimal(brutto)
        zwolniony = min(Decimal(zwolniony_21) + Decimal(zwolniony_152), brutto_dec)
        opodatkowana = Decimal(0) if brutto_dec <= 0 else kwota * (brutto_dec - zwolniony) / brutto_dec
        if 2 * Decimal(kup_autorski) - opodatkowana > Decimal("0.01"):
            raise NieprawidloweDaneError(
                f"Brutto z praw autorskich ({kwota} zł) jest za małe wobec KUP 50 % zapisanego przy naliczeniu "
                f"({kup_autorski} zł): KUP nie może przekraczać połowy przychodu z tych praw, a opodatkowana część "
                f"kwoty to {opodatkowana.quantize(Decimal('0.01'))} zł. Wpisz brutto z tych praw, z którego liczono KUP.",
                kod="place.autorskie",
            )
        nowa = str(kwota.quantize(Decimal("0.01")))
        if lista_plac.ustaw_autorskie(conn, pozycja_id, nowa, obecny) != 1:
            raise NieprawidloweDaneError(
                f"Pozycja nr {pozycja_id} zmieniła się w trakcie zapisu. Sprawdź ją i spróbuj ponownie.",
                kod="place.autorskie",
            )
        dziennik.zapisz(
            conn,
            operacja=OPERACJA_AUTORSKIE_POZYCJI,
            encja="pozycja_listy_plac",
            encja_id=pozycja_id,
            dane_przed={"autorskie": obecny},
            dane_po={
                "autorskie": nowa,
                "kup_autorski": kup_autorski,
                "brutto": brutto,
                "lista_plac_id": lista_id,
                "umowa_placowa_id": umowa_id,
                "status_listy": status,
            },
        )


def usun_liste_plac(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    lista_id: int,
) -> WynikZmiany:
    """Usuwa ROBOCZĄ listę razem z pozycjami i ewidencją. Zatwierdzona lista nie liczyła roboczej w swoich sumach,
    więc usunięcie nie zmienia żadnej zatwierdzonej kwoty. Lista z nieobecnościami to odmowa: wpisy RSA najpierw
    usuwa się poleceniem `nieobecnosc-usun`. Zatwierdzona lista to odmowa bez zmiany w bazie."""
    # Odczyt i sprawdzenia są w transakcji z DELETE (jak w `usun_pozycje_listy_plac`). DELETE ma warunek na status,
    # więc zero usuniętych wierszy znaczy zmianę statusu w trakcie i wyjątek wycofuje całość.
    uwagi_kol15: str | None = None
    with operacja(conn, kontekst), transakcja(conn):
        lista = lista_plac.odczytaj_liste(conn, lista_id)
        if lista is None:
            raise NieprawidloweDaneError(f"Nie ma listy płac nr {lista_id}.", kod="place.lista")
        if lista.status != STATUS_ROBOCZY:
            raise NieprawidloweDaneError(
                f"Lista płac nr {lista_id} jest zatwierdzona i nie znika z bazy: zmiany wymagałyby korekty DRA, "
                "która jest poza zakresem programu.",
                kod="place.lista",
            )
        if lista_plac.liczba_nieobecnosci_listy(conn, lista_id):
            raise NieprawidloweDaneError(
                f"Lista płac nr {lista_id} ma nieobecności. Usuń je najpierw (`place lista nieobecnosc-usun`), "
                "potem usuń listę.",
                kod="place.lista",
            )
        if lista_plac.usun_liste(conn, lista_id) != 1:
            raise NieprawidloweDaneError(
                f"Lista płac nr {lista_id} została zatwierdzona w trakcie usuwania i nie znika z bazy.",
                kod="place.lista",
            )
        dziennik.zapisz(
            conn,
            operacja="lista_plac_usunieta",
            encja="lista_plac",
            encja_id=lista_id,
            dane_przed={
                "numer": lista.numer,
                "miesiac_naleznosci": lista.miesiac_naleznosci,
                "data_wyplaty": lista.data_wyplaty.isoformat(),
            },
        )
        # Gdy ta robocza lista blokowała ujęcie wpłaty DRA z miesiąca wypłaty, jej usunięcie je odblokowuje.
        uwagi_kol15 = _kol15_po_zatwierdzeniu(cfg, conn, okres=_okres_wyplaty(lista.data_wyplaty))
    return WynikZmiany(
        uwagi=(
            *uslugi_zus.oznacz_pliki_bez_zasilku_platnika(
                cfg, conn, lista.miesiac_naleznosci, _okres_wyplaty(lista.data_wyplaty)
            ),
            *([uwagi_kol15] if uwagi_kol15 else []),
        )
    )


def usun_nieobecnosc_zus_rsa(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    nieobecnosc_id: int,
) -> WynikZmiany:
    """Usuwa zasiłek ZUS z ZUSRSA, dopóki żadna DRA za miesiąc, który go niesie, nie jest złożona.
    Po usunięciu plik DRA tych miesięcy, jeśli leży na dysku, dostaje nazwę `.nieaktualny`:
    nadal zawiera zasiłek, którego już nie ma w bazie."""
    zasilek = place_zasilek_zus.odczytaj(conn, nieobecnosc_id)
    if zasilek is None:
        raise NieprawidloweDaneError(
            f"Nie ma zasiłku ZUS nr {nieobecnosc_id}.", kod="place.nieobecnosci"
        )
    powod = _powod_usuniecia_zasilku(cfg, conn, zasilek)
    if powod:
        raise NieprawidloweDaneError(powod, kod="place.zasilek")
    wniosek = place_zasilek_zus.wniosek_z_wpisu(conn, nieobecnosc_id)
    with operacja(conn, kontekst), transakcja(conn):
        if wniosek is not None:
            # Wpis, z którym zapisano wniosek, cofa wyrównanie: zdejmuje je z zasiłków, które wniosek objął.
            place_zasilek_zus.wyczysc_wyrownanie(conn, wniosek_id=wniosek.id)
            place_zasilek_zus.usun_wniosek(conn, wniosek.id)
        place_zasilek_zus.usun(conn, nieobecnosc_id)
        dziennik.zapisz(
            conn,
            operacja="nieobecnosc_zus_rsa_usunieta",
            encja="nieobecnosc_zus_rsa",
            encja_id=nieobecnosc_id,
            dane_przed={
                "umowa_placowa_id": zasilek.umowa_id,
                "miesiac_naleznosci": zasilek.miesiac_naleznosci,
                "kod_swiadczenia": zasilek.kod_swiadczenia,
                "okres_od": zasilek.okres_od.isoformat(),
                "okres_do": zasilek.okres_do.isoformat(),
                "wniosek_wyrownania_cofniety": None if wniosek is None else wniosek.id,
            },
            )
        miesiace_dra = {zasilek.miesiac_naleznosci}
        uwagi: list[str] = []
        if zasilek.kwota is None:
            uwagi.extend(uslugi_zus.oznacz_pliki_z_zasilkiem(cfg, conn, zasilek))
            miesiace_dra = set()
        if wniosek is not None:
            miesiace_dra.add(wniosek.miesiac_naleznosci)
        okresy_dra: set[str] = set()
        for miesiac in miesiace_dra:
            okresy_dra |= uslugi_zus.okresy_dra_za_naleznosci(conn, miesiac)
        uwagi.extend(uslugi_zus.oznacz_niezlozone_pliki(cfg, conn, okresy_dra))
    return WynikZmiany(uwagi=tuple(dict.fromkeys(uwagi)))


def usun_wniosek_wyrownania(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    wniosek_id: int,
) -> WynikZmiany:
    """Cofa wniosek o wyrównanie do 100 % złożony bez wpisu 311: zdejmuje wyrównanie z zasiłków 311, które wniosek
    objął, i usuwa wniosek. Ta sama funkcja co CLI `place zasilek-zus wniosek-wyrownania-usun`, okno i strona. Odmowa bez
    zapisu, gdy umowa ma pozycję na liście tego miesiąca albo DRA za ten miesiąc jest złożona, a wniosek z wpisem 311
    cofa się usunięciem tego wpisu. Plik DRA miesiąca, który niesie wyrównanie, dostaje nazwę `.nieaktualny`."""
    wniosek = place_zasilek_zus.odczytaj_wniosek(conn, wniosek_id)
    if wniosek is None:
        raise NieprawidloweDaneError(f"Nie ma wniosku o wyrównanie nr {wniosek_id}.", kod="place.nieobecnosci")
    powod = _powod_usuniecia_wniosku(conn, wniosek)
    if powod:
        raise NieprawidloweDaneError(powod, kod="place.zasilek")
    with operacja(conn, kontekst), transakcja(conn):
        place_zasilek_zus.wyczysc_wyrownanie(conn, wniosek_id=wniosek.id)
        place_zasilek_zus.usun_wniosek(conn, wniosek.id)
        dziennik.zapisz(
            conn,
            operacja="wniosek_wyrownania_macierzynskiego_cofniety",
            encja="wniosek_wyrownania_macierzynskiego",
            encja_id=wniosek.id,
            dane_przed={
                "umowa_placowa_id": wniosek.umowa_id,
                "miesiac_naleznosci": wniosek.miesiac_naleznosci,
                "data_porodu": wniosek.data_porodu.isoformat(),
                "zasilek_id": None,
            },
        )
        ostrzezenia: list[str] = []
        for okres in sorted(uslugi_zus.okresy_dra_za_naleznosci(conn, wniosek.miesiac_naleznosci)):
            ostrzezenia.extend(uslugi_zus.oznacz_plik_dra_nieaktualny(uslugi_zus.sciezka_pliku_platnika(cfg, okres)))
    return WynikZmiany(uwagi=tuple(ostrzezenia))


@dataclass(frozen=True)
class WynikNieobecnosci:
    """Wpis wynagrodzenia za czas choroby na liście: część dni płaci płatnik (art. 92 § 1 pkt 1-3 Kodeksu pracy),
    reszta idzie na zasiłek ZUS (art. 92 § 4), którego program nie wpisuje na listę."""

    id: int
    dni_platnika: int
    dni_zasilku: int
    okres_do_platnika: date
    kwota: Decimal


def termin_wyplaty_wynagrodzenia(miesiac_naleznosci: str) -> date:
    """Ostatni dzień wypłaty wynagrodzenia za `miesiac_naleznosci` (RRRR-MM), art. 85 § 2 i 3 Kodeksu pracy.

    Wynagrodzenie wypłaca się najpóźniej w ciągu pierwszych 10 dni następnego miesiąca. Gdy 10. dzień jest dniem
    wolnym, wypłatę przesuwa się wstecz. Dzień wolny to sobota, niedziela i święto ustawowe, jak w kalendarzu
    terminów programu (`terminarz`)."""
    pierwszy, _ = kartoteka.granice_miesiaca(miesiac_naleznosci)
    dzien_terminu = int(rejestr_regul.wartosc(rejestr_regul.WYNAGRODZENIE_TERMIN_WYPLATY_DNIA, pierwszy))
    dziesiaty = date(pierwszy.year + (pierwszy.month == 12), pierwszy.month % 12 + 1, dzien_terminu)
    swieta = swieta_ustawowe(dziesiaty.year) | swieta_ustawowe(dziesiaty.year - 1)
    dzien = dziesiaty
    while dzien.weekday() >= 5 or dzien in swieta:
        dzien -= timedelta(days=1)
    return dzien


def _lista_robocza(conn: sqlite3.Connection, lista_id: int) -> ListaPlac:
    lista = lista_plac.odczytaj_liste(conn, lista_id)
    if lista is None:
        raise NieprawidloweDaneError(f"Nie ma listy płac nr {lista_id}.", kod="place.lista")
    if lista.status != STATUS_ROBOCZY:
        raise NieprawidloweDaneError(
            f"Lista płac nr {lista_id} jest zatwierdzona: wpisów do niej już się nie dopisuje.",
            kod="place.lista",
        )
    return lista


def _umowa_pracownika(conn: sqlite3.Connection, umowa_id: int, sprawa: str) -> UmowaPlacowa:
    umowa = kartoteka.pobierz_umowe(conn, umowa_id)
    if umowa is None:
        raise NieprawidloweDaneError(f"Nie ma umowy płacowej nr {umowa_id}.", kod="place.umowa")
    if umowa.rodzaj != "umowa_o_prace":
        raise NieprawidloweDaneError(
            f"{sprawa} dotyczy pracownika z umową o pracę. Zleceniobiorca i członek zarządu nie mają tej ścieżki.",
            kod="place.nieobecnosci",
        )
    return umowa


def _pozycja_umowy_na_liscie(conn: sqlite3.Connection, lista_id: int, umowa_id: int) -> bool:
    return any(p.umowa_id == umowa_id for p in lista_plac.pozycje_listy(conn, lista_id))


def _godziny(tekst: str, pole: str, *, zero_dozwolone: bool) -> Decimal:
    """Godziny z dwoma miejscami po przecinku (art. 149 § 1 Kodeksu pracy). Pusty tekst i ujemna wartość to odmowa."""
    try:
        godziny = Decimal(str(tekst).strip().replace(" ", "").replace(",", "."))
    except ArithmeticError as blad:
        raise NieprawidloweDaneError(f"{pole}: „{tekst}” nie jest liczbą.", kod="place.kwota") from blad
    if not godziny.is_finite() or godziny < 0 or (godziny == 0 and not zero_dozwolone):
        raise NieprawidloweDaneError(f"{pole} musi być liczbą {'nieujemną' if zero_dozwolone else 'dodatnią'}.", kod="place.kwota")
    if godziny != godziny.quantize(Decimal("0.01")):
        raise NieprawidloweDaneError(f"{pole} ma mieć dwa miejsca po przecinku, a jest „{tekst}”.", kod="place.kwota")
    # Zapis ma zawsze dwa miejsca po przecinku (CHECK w migracji 0152), także dla „160” bez części ułamkowej.
    return godziny.quantize(Decimal("0.01"))


def _nieujemna_kwota(tekst: str, pole: str) -> Decimal:
    try:
        kwota = Decimal(str(tekst).strip().replace(" ", "").replace(",", "."))
    except ArithmeticError as blad:
        raise NieprawidloweDaneError(f"{pole}: „{tekst}” nie jest kwotą dziesiętną.", kod="place.kwota") from blad
    if not kwota.is_finite() or kwota < 0 or kwota != kwota.quantize(Decimal("0.01")):
        raise NieprawidloweDaneError(
            f"{pole} musi być kwotą nieujemną z dwoma miejscami po przecinku, a jest „{tekst}”.",
            kod="place.kwota",
        )
    # Zapis ma zawsze dwa miejsca po przecinku (CHECK w migracji 0153), także dla „6000” bez części ułamkowej.
    return kwota.quantize(Decimal("0.01"))


def _dni_tekst(tekst: str, pole: str) -> int:
    try:
        dni = int(str(tekst).strip())
    except ValueError as blad:
        raise NieprawidloweDaneError(f"{pole}: „{tekst}” nie jest liczbą całkowitą.", kod="place.okres") from blad
    if dni < 1:
        raise NieprawidloweDaneError(f"{pole} musi być co najmniej 1.", kod="place.okres")
    return dni


def _dni_u_innych_platnikow(tekst: str | None) -> int:
    """Oświadczenie o dniach wynagrodzenia za czas choroby, które ta osoba wykorzystała u innych płatników w roku
    (art. 92 § 1 pkt 1 Kodeksu pracy). Brak napisu to brak oświadczenia: program nie zakłada zera."""
    if tekst is None or not tekst.strip():
        raise NieprawidloweDaneError(
            "Podaj, ile dni wynagrodzenia za czas choroby ta osoba wykorzystała u innych płatników w tym roku "
            "(0, gdy żadnych). Program tej liczby nie zakłada.",
            kod="place.oswiadczenie",
        )
    try:
        dni = int(tekst.strip())
    except ValueError as blad:
        raise NieprawidloweDaneError(
            "Dni u innych płatników to liczba całkowita, np. 0 albo 12.", kod="place.oswiadczenie"
        ) from blad
    if dni < 0:
        raise NieprawidloweDaneError("Dni u innych płatników nie mogą być ujemne.", kod="place.oswiadczenie")
    return dni


def dodaj_nieobecnosc_listy_plac(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    lista_id: int,
    umowa_id: int,
    rodzaj: str,
    okres_od_tekst: str,
    okres_do_tekst: str,
    przyczyna: str | None,
    czas_pracy_tekst: str | None,
    dni_u_innych_platnikow_tekst: str | None,
    podstawa_przejeta_tekst: str | None = None,
) -> WynikNieobecnosci:
    """Wpisuje wynagrodzenie za czas choroby pracownika na roboczej liście „wystepuja”, przed pozycją umowy.

    Kwotę liczy program (art. 92 § 1 i § 2 Kodeksu pracy): podstawa wymiaru z 12 zatwierdzonych list (jak przy
    zasiłku, `_podstawa_zasilku`) razy dni, stopa 80 % albo 100 % wg przyczyny. Płatnik dostaje tylko dni do limitu
    roku: 33 dni, a 14 dni po roku ukończenia 50 lat (§ 1 pkt 1 i § 5). Limit liczy się na osobę, więc do dni
    na listach dolicza się oświadczenie o dniach u innych płatników w tym roku, które trzeba wpisać przy każdej
    nieobecności (0, gdy żadnych). Ostatnia deklaracja zostaje zapisana. Dni ponad limit to zasiłek ZUS, którego
    program nie wpisuje na listę. Lista bez ewidencji czasu pracy tej umowy to odmowa (art. 149 § 1).
    Odmowy: lista z „brak” albo zatwierdzona, umowa spoza umowy o pracę, nieznany rodzaj, okres poza miesiącem
    albo umową, nakładanie, brak ewidencji, brak przyczyny, brak odpowiedzi o czas pracy, brak oświadczenia o dniach
    u innych płatników, limit wyczerpany, pozycja tej umowy już policzona.
    """
    lista = _lista_robocza(conn, lista_id)
    if lista.nieobecnosci != lista_plac.NIEOBECNOSCI_WYSTEPUJA:
        raise NieprawidloweDaneError(
            "Lista ma oświadczenie „brak”, więc nieobecności do niej nie wchodzą. "
            "Otwórz listę z „wystepuja”.",
            kod="place.nieobecnosci",
        )
    umowa = _umowa_pracownika(conn, umowa_id, "Wynagrodzenie za czas choroby")
    kod_swiadczenia = RODZAJE_NIEOBECNOSCI.get(rodzaj)
    if kod_swiadczenia is None:
        raise NieprawidloweDaneError(
            f"Nieznany rodzaj nieobecności „{rodzaj}”. Obsługiwany: "
            f"{', '.join(sorted(RODZAJE_NIEOBECNOSCI))}.",
            kod="place.nieobecnosci",
        )
    oswiadczone = _dni_u_innych_platnikow(dni_u_innych_platnikow_tekst)
    okres_od = _data(okres_od_tekst, "Początek nieobecności")
    okres_do = _data(okres_do_tekst, "Koniec nieobecności")
    pierwszy, ostatni = kartoteka.granice_miesiaca(lista.miesiac_naleznosci)
    if okres_od > okres_do:
        raise NieprawidloweDaneError("Koniec nieobecności jest przed jej początkiem.", kod="place.okres")
    if okres_od < pierwszy or okres_do > ostatni:
        raise NieprawidloweDaneError(
            f"Nieobecność {okres_od.isoformat()}–{okres_do.isoformat()} wychodzi poza miesiąc "
            f"należności {lista.miesiac_naleznosci}. Każda lista opisuje jeden miesiąc.",
            kod="place.okres",
        )
    if umowa.obowiazuje_od > okres_od or (
        umowa.obowiazuje_do is not None and umowa.obowiazuje_do < okres_do
    ):
        raise NieprawidloweDaneError(
            f"Nieobecność wychodzi poza okres umowy nr {umowa.id}.", kod="place.okres"
        )
    stopa = place_zasilki.stopa_wynagrodzenia_chorobowego(przyczyna, na_dzien=okres_od)
    for istniejaca in lista_plac.nieobecnosci_listy(conn, lista_id):
        if istniejaca.umowa_id == umowa_id and (
            okres_od <= istniejaca.okres_do and okres_do >= istniejaca.okres_od
        ):
            raise NieprawidloweDaneError(
                f"Nieobecność nachodzi na wpisaną już nieobecność tej umowy "
                f"({istniejaca.okres_od.isoformat()}–{istniejaca.okres_do.isoformat()}).",
                kod="place.okres",
            )
    if place_zasilek_zus.liczba_w_okresie_osoby(conn, umowa.ubezpieczony_id, okres_od, okres_do):
        raise NieprawidloweDaneError(
            f"Wynagrodzenie za czas choroby {okres_od.isoformat()}–{okres_do.isoformat()} nachodzi na zasiłek ZUS "
            "tej osoby (art. 92 KP i art. 11 ustawy zasiłkowej). Ten sam dzień nie może być płatny dwa razy: "
            "zostaw jeden z wpisów.",
            kod="place.okres",
        )
    if lista_plac.liczba_nieobecnosci_osoby_w_okresie(conn, umowa.ubezpieczony_id, okres_od, okres_do):
        raise NieprawidloweDaneError(
            f"Wynagrodzenie za czas choroby {okres_od.isoformat()}–{okres_do.isoformat()} nachodzi na inną "
            "nieobecność tej osoby na liście płac (art. 92 KP). Ten sam dzień nie może być płatny dwa razy: "
            "zostaw jeden z wpisów.",
            kod="place.okres",
        )
    if _pozycja_umowy_na_liscie(conn, lista_id, umowa_id):
        raise NieprawidloweDaneError(
            f"Umowa nr {umowa_id} ma już pozycję na tej liście policzoną bez tej "
            "nieobecności. Nieobecność wpisuje się przed pozycją, bo jej kwota wchodzi do liczenia.",
            kod="place.nieobecnosci",
        )
    if lista_plac.ewidencja_listy(conn, lista_id, umowa_id) is None:
        raise NieprawidloweDaneError(
            f"Lista nr {lista_id} nie ma ewidencji czasu pracy umowy nr {umowa_id} (art. 149 § 1 Kodeksu pracy). "
            "Wpisz ewidencję (`place lista ewidencja`) przed wynagrodzeniem za czas choroby.",
            kod="place.ewidencja",
        )
    pesel = kartoteka.pesel_osoby(conn, umowa.ubezpieczony_id)
    limit = place_zasilki.limit_dni_chorobowego(
        kartoteka.data_urodzenia_z_pesel(pesel),
        okres_od.year,
        zwykly=int(rejestr_regul.wartosc(rejestr_regul.CHOROBOWE_LIMIT_DNI, okres_od)),
        po_50=int(rejestr_regul.wartosc(rejestr_regul.CHOROBOWE_LIMIT_DNI_PO_50, okres_od)),
    )
    na_listach = lista_plac.dni_chorobowe_w_roku(conn, umowa_id, okres_od.year)
    wykorzystane = na_listach + oswiadczone
    dni_okresu = (okres_do - okres_od).days + 1
    dni_platnika = min(dni_okresu, max(limit - wykorzystane, 0))
    if dni_platnika == 0:
        raise NieprawidloweDaneError(
            f"Limit {limit} dni wynagrodzenia za czas choroby w {okres_od.year} r. jest wyczerpany "
            f"({wykorzystane} dni: {na_listach} na listach płatnika i {oswiadczone} u innych). "
            "Art. 92 § 4 Kodeksu pracy: te dni idą na zasiłek ZUS, nie na listę.",
            kod="place.nieobecnosci",
        )
    podstawa = _podstawa_nieobecnosci(
        conn, umowa_id, okres_od, czas_pracy_tekst, _podstawa_przejeta(podstawa_przejeta_tekst)
    )
    kwota = place_zasilki.kwota_zasilku(podstawa, dni_platnika, stopa, na_dzien=okres_od)
    okres_do_platnika = okres_od + timedelta(days=dni_platnika - 1)
    with operacja(conn, kontekst), transakcja(conn):
        conn.execute(
            "INSERT INTO oswiadczenie_chorobowe_roku (ubezpieczony_id, rok, dni_u_innych_platnikow) "
            "VALUES (?, ?, ?) ON CONFLICT (ubezpieczony_id, rok) DO UPDATE SET "
            "dni_u_innych_platnikow = excluded.dni_u_innych_platnikow",
            (umowa.ubezpieczony_id, okres_od.year, oswiadczone),
        )
        id_nowy = lista_plac.wstaw_nieobecnosc(
            conn,
            lista_plac_id=lista_id,
            umowa_id=umowa_id,
            kod_swiadczenia=kod_swiadczenia,
            okres_od=okres_od,
            okres_do=okres_do_platnika,
            liczba_dni=dni_platnika,
            kwota=kwota,
            podstawa_wymiaru=podstawa,
        )
        dziennik.zapisz(
            conn,
            operacja="nieobecnosc_listy_plac_dodana",
            encja="nieobecnosc_listy_plac",
            encja_id=id_nowy,
            dane_po={
                "lista_plac_id": lista_id,
                "umowa_placowa_id": umowa_id,
                "kod_swiadczenia": kod_swiadczenia,
                "okres_od": okres_od.isoformat(),
                "okres_do": okres_do_platnika.isoformat(),
                "liczba_dni": dni_platnika,
                "dni_zasilku": dni_okresu - dni_platnika,
                "przyczyna": przyczyna,
                "podstawa": str(podstawa),
                "kwota": str(kwota),
                "dni_u_innych_platnikow": oswiadczone,
            },
        )
    return WynikNieobecnosci(
        id=id_nowy,
        dni_platnika=dni_platnika,
        dni_zasilku=dni_okresu - dni_platnika,
        okres_do_platnika=okres_do_platnika,
        kwota=kwota,
    )


def zapisz_ewidencje_czasu_pracy_listy(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    lista_id: int,
    umowa_id: int,
    godziny_przepracowane_tekst: str,
    godziny_wymiaru_tekst: str,
) -> int:
    """Zapisuje ewidencję czasu pracy pracownika za miesiąc należności tej listy (art. 149 § 1 Kodeksu pracy).

    Jedna ewidencja na parę listy i umowy: ponowny zapis ją poprawia, dopóki lista jest robocza. Godziny
    przepracowane mogą być zerem (cały miesiąc nieobecny), wymiar musi być dodatni. Program ich nie wylicza
    z kalendarza: wpisuje płatnik.
    """
    _lista_robocza(conn, lista_id)
    _umowa_pracownika(conn, umowa_id, "Ewidencja czasu pracy")
    przepracowane = _godziny(godziny_przepracowane_tekst, "Godziny przepracowane", zero_dozwolone=True)
    wymiar = _godziny(godziny_wymiaru_tekst, "Wymiar godzin", zero_dozwolone=False)
    istniejaca = lista_plac.ewidencja_listy(conn, lista_id, umowa_id)
    with operacja(conn, kontekst), transakcja(conn):
        if istniejaca is None:
            id_nowy = lista_plac.wstaw_ewidencje(
                conn,
                lista_plac_id=lista_id,
                umowa_id=umowa_id,
                godziny_przepracowane=przepracowane,
                godziny_wymiaru=wymiar,
            )
            przed = None
        else:
            lista_plac.aktualizuj_ewidencje(
                conn, istniejaca.id, godziny_przepracowane=przepracowane, godziny_wymiaru=wymiar
            )
            id_nowy = istniejaca.id
            przed = {
                "godziny_przepracowane": str(istniejaca.godziny_przepracowane),
                "godziny_wymiaru": str(istniejaca.godziny_wymiaru),
            }
        dziennik.zapisz(
            conn,
            operacja="ewidencja_czasu_pracy_zapisana",
            encja="ewidencja_czasu_pracy_listy",
            encja_id=id_nowy,
            dane_przed=przed,
            dane_po={
                "lista_plac_id": lista_id,
                "umowa_placowa_id": umowa_id,
                "godziny_przepracowane": str(przepracowane),
                "godziny_wymiaru": str(wymiar),
            },
        )
    return id_nowy


@dataclass(frozen=True)
class WynikEkwiwalentu:
    id: int
    dni: int
    wspolczynnik: Decimal
    kwota: Decimal


def zapisz_ekwiwalent_urlopu_listy(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    lista_id: int,
    umowa_id: int,
    dni_tekst: str,
    podstawa_miesieczna_tekst: str,
) -> WynikEkwiwalentu:
    """Wpisuje ekwiwalent za niewykorzystany urlop na roboczej liście, przed pozycją tej umowy (art. 171 § 1 i 4).

    Program liczy kwotę z rozporządzenia urlopowego (`place.ekwiwalent`): współczynnik z § 19 dla roku listy
    i wymiaru etatu z umowy, ekwiwalent za dzień z § 18 ust. 1. Miesięczną podstawę z § 15-17 (stałe składniki
    z miesiąca nabycia prawa i średnie) podaje płatnik; suma 12 miesięcy dałaby wynik 12 razy za wysoki. Kwota
    wchodzi do brutto pozycji tej umowy, więc idzie w terminie wypłaty wynagrodzenia.
    Ponowny zapis poprawia wpis, dopóki lista jest robocza i nie ma pozycji tej umowy.
    """
    lista = _lista_robocza(conn, lista_id)
    umowa = _umowa_pracownika(conn, umowa_id, "Ekwiwalent za urlop")
    if umowa.wymiar_etatu is None:
        raise NieprawidloweDaneError(
            "Ekwiwalent liczy się od wymiaru etatu, a ta umowa w kartotece go nie ma: uzupełnij wymiar "
            "(np. 1/1 albo 1/2). Program nie zakłada pełnego etatu.",
            kod="place.wymiar",
        )
    if _pozycja_umowy_na_liscie(conn, lista_id, umowa_id):
        raise NieprawidloweDaneError(
            f"Umowa nr {umowa_id} ma już pozycję na tej liście. Ekwiwalent wpisuje się przed pozycją, bo jego kwota "
            "wchodzi do brutto.",
            kod="place.ekwiwalent",
        )
    dni = _dni_tekst(dni_tekst, "Liczba dni urlopu")
    podstawa = _nieujemna_kwota(podstawa_miesieczna_tekst, "Miesięczna podstawa ekwiwalentu (§ 15-17)")
    licznik, _, mianownik = umowa.wymiar_etatu.partition("/")
    wymiar = Decimal(licznik) / Decimal(mianownik)
    rok = int(lista.miesiac_naleznosci[:4])
    # Kwota i zapis z tego samego, już zaokrąglonego do grosza współczynnika: wiersz odtwarza się z kolumn.
    wspolczynnik_zapis = place_ekwiwalent.wspolczynnik_ekwiwalentu(rok, wymiar)
    kwota = place_ekwiwalent.ekwiwalent_za_dni(podstawa, wspolczynnik_zapis, dni)
    istniejacy = lista_plac.ekwiwalent_listy(conn, lista_id, umowa_id)
    with operacja(conn, kontekst), transakcja(conn):
        if istniejacy is None:
            id_nowy = lista_plac.wstaw_ekwiwalent(
                conn,
                lista_plac_id=lista_id,
                umowa_id=umowa_id,
                dni=dni,
                podstawa_miesieczna=podstawa,
                wspolczynnik=wspolczynnik_zapis,
                kwota=kwota,
            )
            przed = None
        else:
            lista_plac.aktualizuj_ekwiwalent(
                conn,
                istniejacy.id,
                dni=dni,
                podstawa_miesieczna=podstawa,
                wspolczynnik=wspolczynnik_zapis,
                kwota=kwota,
            )
            id_nowy = istniejacy.id
            przed = {"dni": istniejacy.dni, "kwota": str(istniejacy.kwota)}
        dziennik.zapisz(
            conn,
            operacja="ekwiwalent_urlopu_zapisany",
            encja="ekwiwalent_urlopu_listy",
            encja_id=id_nowy,
            dane_przed=przed,
            dane_po={
                "lista_plac_id": lista_id,
                "umowa_placowa_id": umowa_id,
                "dni": dni,
                "podstawa_miesieczna": str(podstawa),
                "wspolczynnik": str(wspolczynnik_zapis),
                "kwota": str(kwota),
            },
        )
    return WynikEkwiwalentu(id=id_nowy, dni=dni, wspolczynnik=wspolczynnik_zapis, kwota=kwota)


def _sprawdz_nieobecnosci_przed_zatwierdzeniem(
    conn: sqlite3.Connection, lista: ListaPlac, pozycje: list[PozycjaListy]
) -> None:
    """Oświadczenie 'wystepuja' wymaga nieobecności, a każda nieobecność ma pozycję
    na tej liście. Odwrotnie: nieobecność bez pozycji nie trafiłaby do ani do wypłaty,
    ani do RSA."""
    nieobecnosci = lista_plac.nieobecnosci_listy(conn, lista.id)
    if lista.nieobecnosci == lista_plac.NIEOBECNOSCI_WYSTEPUJA and not nieobecnosci:
        raise NieprawidloweDaneError(
            f"Lista nr {lista.id} oświadcza nieobecności, a żadnej nie wpisano. Wpisz nieobecność "
            "albo zmień lista na „brak”: program nie zgaduje.",
            kod="place.nieobecnosci",
        )
    ujete = {p.umowa_id for p in pozycje}
    for n in nieobecnosci:
        if n.umowa_id not in ujete:
            raise NieprawidloweDaneError(
                f"Nieobecność umowy nr {n.umowa_id} nie ma pozycji na liście nr {lista.id}. "
                "Dopisz pozycję tej umowy albo usuń nieobecność.",
                kod="place.nieobecnosci",
            )


def _bez_ubezpieczen(umowa: UmowaPlacowa) -> bool:
    """Umowa bez kodu tytułu, bo nie ma tytułu ubezpieczenia: umowa o dzieło (art. 6 ust. 1 u.s.u.s. jej nie
    wymienia) i zlecenie studenta do 26 lat (art. 6 ust. 4 u.s.u.s.: bez emerytalnego, rentowego i wypadkowego,
    a zdrowotne tylko przy spełnionych warunkach z art. 66 ust. 1 pkt 1 lit. e ustawy o świadczeniach).
    Art. 8 ust. 2a robi wyjątek dla dzieła z własnym pracodawcą: kartoteka odmawia go przy zapisie, gdy osoba ma u tego
    płatnika umowę o pracę, a lista odmawia, gdy wykonawca wskazał własnego pracodawcę
    (`dzielo_na_rzecz_pracodawcy`). Ich pozycje idą do PIT-4R i PIT-11, nie do DRA ani RCA. Każdy inny
    rodzaj bez kodu to odmowa."""
    if umowa.rodzaj == "umowa_zlecenia":
        return umowa.oswiadczenie == "student_do_26"
    return umowa.rodzaj == "umowa_o_dzielo"


_OPIS_PODSTAWY_ZALICZKI = {
    "rezydent": "skali zaliczki jak dla rezydenta",
    "ryczalt_20": "ryczałtu 20 % nierezydenta (art. 29 ust. 1 pkt 1 PIT)",
}


def _ryczalt_nierezydenta(conn: sqlite3.Connection, umowa: UmowaPlacowa) -> bool:
    """Zlecenie, dzieło albo powołanie osoby z rezydencją innego kraju niż PL idzie ryczałtem 20 % (art. 29 ust. 1
    pkt 1 PIT), a nie zaliczką jak dla rezydenta. Ten jeden predykat czyta lista, zapis podstawy i zatwierdzenie."""
    return umowa.rodzaj in lista_plac.RODZAJE_RYCZALTU_NIEREZYDENTA and (
        uslugi_rezydencja.nierezydent_ubezpieczonego(conn, umowa.ubezpieczony_id)
    )


def _podstawa_zaliczki(conn: sqlite3.Connection, umowa: UmowaPlacowa) -> str:
    """Podstawa, na jakiej pozycja liczy zaliczkę. Zapisuje ją pozycja w chwili policzenia."""
    return "ryczalt_20" if _ryczalt_nierezydenta(conn, umowa) else "rezydent"


def _sprawdz_ryczalt_nierezydenta_przed_zatwierdzeniem(
    conn: sqlite3.Connection, lista: lista_plac.ListaPlac, pozycje: list[lista_plac.PozycjaListy]
) -> None:
    """Zaliczka pozycji liczy się w dniu dodania na podstawie, którą pozycja zapisuje. Gdy rezydencja osoby
    zmieniła się potem (PL na nierezydenta albo odwrotnie), zaliczka z dawnej podstawy nie pasuje do wpisu: odmowa.
    Dotyczy każdej pozycji: etat dostaje podstawę rezydenta, więc pozycja bez podstawy nie przejdzie zatwierdzenia
    i nie zniknie po cichu z żadnej deklaracji. Ryczałt 20 % liczy się od podstawy."""
    stawki = obliczenia.Stawki.z_rejestru(kartoteka.granice_miesiaca(lista.miesiac_naleznosci)[0])
    for pozycja in pozycje:
        umowa = kartoteka.pobierz_umowe(conn, pozycja.umowa_id)
        if umowa is None:
            continue
        biezaca = _podstawa_zaliczki(conn, umowa)
        if pozycja.podstawa_zaliczki != biezaca:
            policzona = _OPIS_PODSTAWY_ZALICZKI.get(pozycja.podstawa_zaliczki or "", "brak zapisanej podstawy")
            raise NieprawidloweDaneError(
                f"Pozycja nr {pozycja.id} (umowa nr {pozycja.umowa_id}) policzona na podstawie: {policzona}, a rezydencja "
                f"osoby daje teraz: {_OPIS_PODSTAWY_ZALICZKI[biezaca]}. Przelicz listę "
                f"(`place lista przelicz --lista {pozycja.lista_plac_id}`, w oknie i na stronie „Przelicz listę”), a gdy to nie wystarczy, usuń pozycję "
                f"(`place lista pozycja-usun --id {pozycja.id}`) i dodaj ją ponownie.",
                kod="place.ryczalt_nierezydenta",
            )
        if biezaca == "ryczalt_20" and pozycja.zaliczka != obliczenia.zaliczka_ryczaltu_nierezydenta(
            pozycja.podstawa_pit, stawki
        ):
            raise NieprawidloweDaneError(
                f"Pozycja nr {pozycja.id} (umowa nr {pozycja.umowa_id}) ma zaliczkę inną niż ryczałt 20 % od "
                f"podstawy. Przelicz listę (`place lista przelicz --lista {pozycja.lista_plac_id}`, w oknie i na stronie „Przelicz listę”), a gdy to nie wystarczy, "
                f"usuń pozycję (`place lista pozycja-usun --id {pozycja.id}`) i dodaj ją ponownie.",
                kod="place.ryczalt_nierezydenta",
            )


def _sprawdz_ryczalt_zlecen_przed_zatwierdzeniem(
    conn: sqlite3.Connection, lista: lista_plac.ListaPlac, pozycje: list[lista_plac.PozycjaListy]
) -> None:
    """Zapis ryczałtu 12 % na pozycji powstał przy dodaniu z kwotą z umowy. Gdy umowa potem zmieniła kwotę albo
    rodzaj, zapis i bieżący predykat mogą się rozjechać: wtedy odmowa, bo pozycja przeniosłaby się między PIT-8AR
    a PIT-4. Pozycja bez kwoty w umowie (sprzed 0333, bez odpowiedzi „nieokreślona”) nie ma czego porównać:
    decyduje zapis, a odmowa z dodawania nie dotyczy starych wierszy. Próg mierzy wynagrodzenie w gotówce, a
    `pozycja.brutto` to cały przychód z naturą, więc natura odchodzi, tak jak przy dodaniu pozycji."""
    for pozycja in pozycje:
        umowa = kartoteka.pobierz_umowe(conn, pozycja.umowa_id)
        if umowa is None:
            continue
        if pozycja.podstawa_zaliczki == lista_plac.PODSTAWA_RYCZALT_NIEREZYDENTA:
            oczekiwany: bool | None = False
        else:
            oczekiwany = kartoteka.ryczalt_wedlug_umowy(
                conn,
                umowa_id=umowa.id,
                miesiac_naleznosci=lista.miesiac_naleznosci,
                przychod=pozycja.brutto,
                # `pozycja.brutto` to cały przychód z naturą, a z kwotą z umowy porównuje się go bez natury.
                gotowka=pozycja.brutto - pozycja.natura,
            )
        if oczekiwany is None or oczekiwany == pozycja.ryczalt_zlecenia:
            continue
        if oczekiwany and pozycja.zasilek_platnika:
            # Dodanie pozycji z zasiłkiem i ryczałtem odmawia, więc „usuń i dodaj ponownie” prowadzi w koło.
            raise NieprawidloweDaneError(
                f"Pozycja nr {pozycja.id} (umowa nr {pozycja.umowa_id}) ma zasiłek płatnika "
                f"{pozycja.zasilek_platnika} zł, a umowa daje teraz ryczałt 12 %. Program nie rozlicza w jednej "
                "pozycji zasiłku płatnika i należności z ryczałtem 12 % (art. 30 ust. 1 pkt 5a ustawy o PIT), "
                "więc tę osobę za ten miesiąc trzeba rozliczyć poza programem.",
                kod="place.ryczalt",
            )
        zapisane = "ryczałtem 12 %" if pozycja.ryczalt_zlecenia else "skalą"
        teraz = "skalą" if pozycja.ryczalt_zlecenia else "ryczałtem 12 %"
        raise NieprawidloweDaneError(
            f"Pozycja nr {pozycja.id} (umowa nr {pozycja.umowa_id}) ma zapisane, że idzie {zapisane}, a umowa daje "
            f"teraz: {teraz}. Przelicz listę (`place lista przelicz --lista {pozycja.lista_plac_id}`, w oknie i na stronie „Przelicz listę”), a gdy to nie "
            f"wystarczy, usuń pozycję (`place lista pozycja-usun --id {pozycja.id}`) i dodaj ją ponownie.",
            kod="place.ryczalt",
        )


def _sprawdz_przychod_ppk_przed_zatwierdzeniem(
    conn: sqlite3.Connection, lista: ListaPlac, pozycje: list[PozycjaListy]
) -> None:
    """Przychód PPK z przekazań wchodzi do listy z wypłatą w miesiącu przychodu. Lista z wpłatami PPK
    nie zatwierdza się, gdy lista tego miesiąca już istnieje (nie ma w niej jej przychodu). Każda umowa
    z przychodem PPK tego miesiąca musi mieć pozycję na jakiejś liście z wypłatą w tym miesiącu."""
    wszystkie = lista_plac.lista_list(conn)
    if lista.ppk_od_nastepnego and sum((p.ppk_pracodawcy for p in pozycje), Decimal(0)) > 0:
        okres_przychodu = lista_plac.miesiac_przychodu_ppk(lista)
        umowy_ppk = {p.umowa_id for p in pozycje if p.ppk_pracodawcy > 0}
        # Odmowa tylko, gdy inna lista z wypłatą w tym miesiącu ma już pozycję tej umowy policzoną bez przychodu
        # PPK. Pusta albo robocza lista bez tej umowy nie blokuje: jej pozycje liczą się potem z przychodem.
        obce = [
            l for l in wszystkie
            if l.id != lista.id and _okres_wyplaty(l.data_wyplaty) == okres_przychodu
            and any(p.umowa_id in umowy_ppk for p in lista_plac.pozycje_listy(conn, l.id))
        ]
        if obce:
            inna = obce[0]
            if inna.status == STATUS_ZATWIERDZONA:
                koniec = "Zatwierdzonej listy program nie zmienia: wpłaty PPK tej listy trzeba przekazać w innym miesiącu."
            else:
                koniec = "Roboczą listę usuń (`place lista usun`), zatwierdź tę listę, a potem utwórz tamtą ponownie."
            raise NieprawidloweDaneError(
                f"Wpłaty PPK tej listy przychodzą w {okres_przychodu} (miesiąc przekazania albo termin "
                f"z ustawy o PPK), a lista nr {inna.id} z wypłatą w tym miesiącu ma już pozycję tej umowy "
                f"policzoną bez tego przychodu. {koniec}",
                kod="place.ppk",
            )
    okres_wyplaty = _okres_wyplaty(lista.data_wyplaty)
    brak = _umowy_bez_listy_przychodu_ppk(conn, okres_wyplaty)
    if brak:
        raise NieprawidloweDaneError(
            "Umowy nr " + ", ".join(str(u) for u in brak) + f" mają w {okres_wyplaty} przychód z wpłat PPK "
            "z przekazania, a nie ma ich na listach z wypłatą w tym miesiącu. Dopisz ich pozycje "
            "(z brutto 0, jeśli nie pracowały) zanim zatwierdzisz listę.",
            kod="place.ppk",
        )


def _umowy_bez_listy_przychodu_ppk(conn: sqlite3.Connection, okres: str) -> list[int]:
    """Umowy z przychodem PPK z przekazań w miesiącu `okres` ('RRRR-MM'), które nie mają pozycji na żadnej liście
    z wypłatą w tym miesiącu. Przychód wchodzi tylko do pozycji takiej listy, więc bez niej przepada."""
    przychod = lista_plac.przychod_ppk_z_przekazan(conn, okres)
    if not przychod:
        return []
    ujete: set[int] = set()
    for l in lista_plac.lista_list(conn):
        if _okres_wyplaty(l.data_wyplaty) == okres:
            ujete.update(p.umowa_id for p in lista_plac.pozycje_listy(conn, l.id))
    return sorted(umowa for umowa in przychod if umowa not in ujete)


def _blokady_pit11(conn: sqlite3.Connection, rok: int, *, dzis: date) -> dict[int, tuple[str, ZablokowanaPit11]]:
    """Osoby, których PIT-11 za `rok` nie wykazałby poprawnie całego przychodu: kod odmowy i wiersz z powodem.
    Blokada dotyczy tylko osoby, której przychód się nie zgadza, nie całego roku:
    - przychód PPK z przekazania w miesiącu bez pozycji tej osoby na liście z wypłatą w tym miesiącu (`place.ppk`);
    - ekwiwalent sprzed poprawki bez miesięcznej podstawy na zatwierdzonej liście tej osoby (`place.ekwiwalent`);
    - pozycja bez rodzaju umowy (sprzed migracji 0343 albo rodzaj zmieniony na karcie po naliczeniu; program go
      nie zgaduje), dzieło z prawami autorskimi, którego przychód idzie do wiersza 9 (art. 18 ustawy o PIT), a program
      go nie wykazuje, i KUP z praw autorskich bez kwoty brutto z tych praw przy stosunku pracy (wiersz 1; pozycja
      sprzed migracji 0343, kolumna `autorskie` ma zero; KUP nie daje się odwrócić na kwotę) (`place.pit11`). Zlecenie
      i powołanie z KUP twórcy kwoty brutto nie potrzebują: ich wiersz nie ma P_34 ani P_35.
    Miesiące PPK po `dzis` pomija: przekazanie jeszcze się nie odbyło."""
    blokady: dict[int, tuple[str, ZablokowanaPit11]] = {}
    granica = dzis.strftime("%Y-%m")
    for miesiac in range(1, 13):
        okres = f"{rok}-{miesiac:02d}"
        if okres > granica:
            break
        for umowa_id in _umowy_bez_listy_przychodu_ppk(conn, okres):
            _dodaj_blokade(
                blokady,
                _umowa_pit11(conn, umowa_id),
                "place.ppk",
                f"PIT-11 za {rok} r. dla tej osoby nie powstaje: ma przychód z wpłat PPK z przekazania w {okres}, "
                "a nie ma jej na liście z wypłatą w tym miesiącu. Dopisz pozycję (z brutto 0, jeśli nie pracowała), "
                "zatwierdź listę i dopiero potem wystaw PIT-11.",
            )
    listy = [
        lista.id
        for lista in lista_plac.lista_list(conn)
        if lista.status == STATUS_ZATWIERDZONA and lista.data_wyplaty.year == rok
    ]
    for ekwiwalent in lista_plac.ekwiwalenty_bez_podstawy(conn, listy):
        _dodaj_blokade(
            blokady,
            _umowa_pit11(conn, ekwiwalent.umowa_id),
            "place.ekwiwalent",
            f"PIT-11 za {rok} r. dla tej osoby nie powstaje: ekwiwalent za urlop (lista nr {ekwiwalent.lista_plac_id}, "
            f"umowa nr {ekwiwalent.umowa_id}) "
            "zapisany przed poprawką, bez miesięcznej podstawy (liczony od sumy 12 miesięcy, 12 razy za wysoko). "
            "Zatwierdzonej listy program nie przelicza.",
        )
    bez_rodzaju: dict[int, list[place_pit11.PozycjaRoku]] = {}
    dziela: dict[int, list[place_pit11.PozycjaRoku]] = {}
    bez_autorskich: dict[int, list[place_pit11.PozycjaRoku]] = {}
    for p in place_pit11.pozycje_zatwierdzone_roku(conn, rok):
        if p.rodzaj is None:
            bez_rodzaju.setdefault(p.ubezpieczony_id, []).append(p)
        elif p.rodzaj == "umowa_o_dzielo" and (p.autorskie or p.kup_autorski):
            dziela.setdefault(p.ubezpieczony_id, []).append(p)
        elif p.rodzaj == "umowa_o_prace" and p.kup_autorski and not p.autorskie:
            # Kwota z praw autorskich idzie tylko do wiersza 1; zlecenie i powołanie jej nie wpisują.
            bez_autorskich.setdefault(p.ubezpieczony_id, []).append(p)
    for pozycje in bez_rodzaju.values():
        _dodaj_blokade(
            blokady, _umowa_pit11(conn, pozycje[0].umowa_id), "place.pit11", _powod_bez_rodzaju(rok, pozycje)
        )
    for pozycje in dziela.values():
        _dodaj_blokade(blokady, _umowa_pit11(conn, pozycje[0].umowa_id), "place.pit11", _powod_dziela(rok, pozycje))
    for pozycje in bez_autorskich.values():
        _dodaj_blokade(
            blokady, _umowa_pit11(conn, pozycje[0].umowa_id), "place.pit11", _powod_bez_autorskich(rok, pozycje)
        )
    return blokady


def _umowa_pit11(conn: sqlite3.Connection, umowa_id: int) -> kartoteka.UmowaPlacowa:
    umowa = kartoteka.pobierz_umowe(conn, umowa_id)
    if umowa is None:
        raise NieprawidloweDaneError(f"Nie ma umowy nr {umowa_id}.", kod="place.umowa")
    return umowa


def _dodaj_blokade(
    blokady: dict[int, tuple[str, ZablokowanaPit11]],
    umowa: kartoteka.UmowaPlacowa,
    kod: str,
    powod: str,
) -> None:
    """Jedna osoba może mieć kilka przyczyn: wtedy powody idą w jednym wierszu, a kod zostaje pierwszy."""
    osoba_id = umowa.ubezpieczony_id
    if osoba_id in blokady:
        pierwszy_kod, wiersz = blokady[osoba_id]
        blokady[osoba_id] = (pierwszy_kod, dataclasses.replace(wiersz, powod=f"{wiersz.powod} {powod}"))
        return
    blokady[osoba_id] = (
        kod,
        ZablokowanaPit11(
            ubezpieczony_id=osoba_id,
            imie=umowa.imie,
            nazwisko=umowa.nazwisko,
            pesel_zamaskowany=umowa.pesel_zamaskowany,
            powod=powod,
        ),
    )


def _sprawdz_skladki_studenta(umowa: kartoteka.UmowaPlacowa, pozycja: lista_plac.PozycjaListy) -> None:
    """Student do 26 lat na zleceniu nie podlega ubezpieczeniom (art. 6 ust. 4 u.s.u.s.), więc od migracji 0268 jego
    pozycja nie ma składek. Pozycja policzona PRZED tą zmianą ma składki ze starego zakresu i nie może pójść do DRA
    ani PIT: zatwierdzenie odmawia i każe ją przeliczyć."""
    if umowa.rodzaj != "umowa_zlecenia" or umowa.oswiadczenie != "student_do_26":
        return
    skladki = (
        pozycja.zdrowotna, pozycja.emerytalne_ubezpieczonego, pozycja.rentowe_ubezpieczonego,
        pozycja.chorobowe_ubezpieczonego, pozycja.emerytalne_platnika, pozycja.rentowe_platnika,
        pozycja.wypadkowe_platnika, pozycja.fp_fs, pozycja.fgsp,
    )
    if any(kwota != 0 for kwota in skladki):
        raise NieprawidloweDaneError(
            f"Pozycja nr {pozycja.id} studenta do 26 lat na zleceniu ma składki policzone przed zmianą z migracji "
            "0268. Student nie podlega ubezpieczeniom, a zdrowotna też nie. Przelicz listę "
            f"(`place lista przelicz --lista {pozycja.lista_plac_id}`, w oknie i na stronie „Przelicz listę”), a gdy to nie wystarczy, usuń tę pozycję "
            f"(`place lista pozycja-usun --id {pozycja.id}`) i dodaj ją ponownie, żeby policzyła się od nowa.",
            kod="place.student",
        )


def _lata_listy(lista: lista_plac.ListaPlac) -> tuple[int, int]:
    """Rok wypłaty i rok należności listy: z nich zależy, które zatwierdzone pozycje wchodzą do narastania."""
    return lista.data_wyplaty.year, int(lista.miesiac_naleznosci[:4])


def _sprawdz_stan_zatwierdzonych(
    conn: sqlite3.Connection, lista: lista_plac.ListaPlac, pozycje: list[lista_plac.PozycjaListy]
) -> None:
    """Pozycja liczy narastanie z zatwierdzonych list osoby w chwili dodania. Gdy od tej chwili zatwierdzono
    inną listę tej osoby w tych latach, pozycja liczyła się na innym stanie, a zatwierdzenie jej nie przelicza.
    Pozycja sprzed migracji 0339 nie ma zapisanego stanu, więc też odmowa: program nie zgaduje, na czym ją liczono."""
    lata = _lata_listy(lista)
    for pozycja in pozycje:
        umowa = kartoteka.pobierz_umowe(conn, pozycja.umowa_id)
        if umowa is None:
            continue
        zapisany = lista_plac.stan_pozycji(conn, pozycja.id)
        obecny = lista_plac.stan_zatwierdzonych_osoby(conn, umowa.ubezpieczony_id, lata=lata)
        if zapisany != obecny:
            przyczyna = (
                "sprzed migracji 0339, która zapisuje stan przy dodaniu"
                if zapisany is None
                else "od jej dodania zatwierdzono inną listę tej osoby"
            )
            raise NieprawidloweDaneError(
                f"Pozycja nr {pozycja.id} (umowa nr {umowa.id}) jest policzona na innym stanie zatwierdzonych list "
                f"tej osoby niż obecny: {przyczyna}. Zatwierdzenie nie przelicza pozycji, więc lista się nie zatwierdzi. "
                f"Przelicz listę (`place lista przelicz --lista {lista.id}`, w oknie i na stronie „Przelicz listę”), a gdy to nie wystarczy, usuń tę pozycję "
                f"z roboczej listy (`place lista pozycja-usun --id {pozycja.id}`), dodaj ją ponownie i zatwierdź listę.",
                kod="place.stan_listy",
            )


def _sprawdz_inna_robocza_tej_osoby(conn: sqlite3.Connection, lista: lista_plac.ListaPlac) -> None:
    """Sumy KUP i pomniejszenia liczono tylko z list zatwierdzonych i z tej listy. Gdy inna robocza lista tego
    miesiąca ma pozycję tej samej osoby, obie liczyły KUP bez siebie: zatwierdzenie obu dałoby podwójny KUP."""
    inna = lista_plac.inna_robocza_lista_osoby(conn, lista.id, lista.data_wyplaty.strftime("%Y-%m"))
    if inna is not None:
        raise NieprawidloweDaneError(
            f"Robocza lista nr {inna} z wypłatą w {lista.data_wyplaty:%Y-%m} ma pozycję tej samej osoby. "
            "KUP i pomniejszenie każdej z tych list liczono bez drugiej, więc obu nie można zatwierdzić. "
            "Usuń jedną z nich (`place lista usun`), zanim zatwierdzisz drugą.",
            kod="place.lista",
        )


def _sprawdz_fep_przed_zatwierdzeniem(
    conn: sqlite3.Connection, lista: lista_plac.ListaPlac, pozycje: list[lista_plac.PozycjaListy]
) -> None:
    """Składka FEP pozycji liczy się ze znacznika z chwili jej dodania. Gdy znacznik od tej chwili się zmienił (wpisano go,
    albo zakończono), pozycja ma starą składkę, a zatwierdzenie jej nie przelicza. Zatwierdzona lista nie jest już
    poprawiana, więc odmowa z drogą przeliczenia: usunąć pozycję z roboczej listy i dodać ją ponownie."""
    pierwszy, ostatni = kartoteka.granice_miesiaca(lista.miesiac_naleznosci)
    for pozycja in pozycje:
        umowa = kartoteka.pobierz_umowe(conn, pozycja.umowa_id)
        if umowa is None:
            continue
        skladka_powinna_byc = _fep_za_miesiac(
            place_fep.odczytaj(conn, umowa.ubezpieczony_id), umowa, pierwszy, ostatni, pozycja.podstawa_er
        )
        # Składka zero przy podstawie zero nie jest błędem: wtedy `_fep_za_miesiac` i pozycja zgadzają się bez kwoty.
        skladka_jest = pozycja.fep != 0
        if skladka_jest == skladka_powinna_byc or (skladka_powinna_byc and pozycja.podstawa_er == 0):
            continue
        raise NieprawidloweDaneError(
            f"Pozycja nr {pozycja.id} (umowa nr {umowa.id}) ma składkę FEP policzoną przed zmianą znacznika FEP tej osoby, "
            f"a obecny znacznik ją {'wymaga' if skladka_powinna_byc else 'wyklucza'}. Zatwierdzenie nie przelicza pozycji, "
            "więc lista się nie zatwierdzi. Przelicz listę "
            f"(`place lista przelicz --lista {lista.id}`, w oknie i na stronie „Przelicz listę”), a gdy to nie wystarczy, usuń tę pozycję z roboczej listy "
            f"(`place lista pozycja-usun --id {pozycja.id}`), dodaj ją ponownie i zatwierdź listę.",
            kod="place.fep",
        )


def _sprawdz_zwolnienie_fp_przed_zatwierdzeniem(
    conn: sqlite3.Connection, lista: lista_plac.ListaPlac, pozycje: list[lista_plac.PozycjaListy]
) -> None:
    """Składki FP i FGŚP pozycji liczą się ze zwolnienia umowy z chwili jej dodania. Gdy zwolnienie umowy zmieniło się
    od tej chwili (wpisano je, zmieniono rodzaj albo datę, zdjęto), pozycja ma stare składki, a zatwierdzenie ich nie
    przelicza. Zatwierdzonej listy nie poprawia się, więc odmowa z drogą jak przy FEP: usunąć pozycję i dodać ją ponownie.
    Pozycja sprzed migracji 0482 nie ma zapisanego znacznika, więc nie ma z czym porównać."""
    pierwszy, _ = kartoteka.granice_miesiaca(lista.miesiac_naleznosci)
    for pozycja in pozycje:
        if pozycja.zwolniona_fp is None:
            continue
        umowa = kartoteka.pobierz_umowe(conn, pozycja.umowa_id)
        if umowa is None:
            continue
        pesel = kartoteka.pesel_osoby(conn, umowa.ubezpieczony_id)
        urodzenie = kartoteka.data_urodzenia_z_pesel(pesel)
        wiekowe = obliczenia.wiek_na_dzien(urodzenie, pierwszy) >= obliczenia.PROG_WIEKOWY[obliczenia.plec_z_pesel(pesel)]
        obecne = wiekowe or _zwolniony_fp(umowa.zwolnienie_fp, umowa.zwolnienie_fp_data, urodzenie, pierwszy)
        if obecne == pozycja.zwolniona_fp:
            continue
        raise NieprawidloweDaneError(
            f"Pozycja nr {pozycja.id} (umowa nr {umowa.id}) ma składki FP i FGŚP policzone przy innym zwolnieniu niż obecne "
            f"zwolnienie umowy: {'obecne zwolnienie już działa' if obecne else 'obecnie zwolnienia nie ma'}. Zatwierdzenie "
            f"nie przelicza pozycji, więc lista się nie zatwierdzi. Przelicz listę (`place lista przelicz --lista {lista.id}`, w oknie i na stronie „Przelicz listę”), "
            f"a gdy to nie wystarczy, usuń tę pozycję z roboczej listy (`place lista pozycja-usun --id {pozycja.id}`), "
            "dodaj ją ponownie i zatwierdź listę.",
            kod="place.zwolnienie_fp",
        )


def _sprawdz_zasilek_nie_wyplaca_sie_drugi_raz(
    conn: sqlite3.Connection, lista: lista_plac.ListaPlac, pozycje: list[lista_plac.PozycjaListy]
) -> None:
    """Zasiłek za miesiąc należności wypłaca jedna pozycja. Pozycja z zasiłkiem, którą policzono, gdy druga lista tej
    umowy była jeszcze robocza, a zatwierdzona lista tej umowy za ten miesiąc już go niesie, wypłaciłaby go drugi raz.
    Taka lista ma inny miesiąc wypłaty niż zatwierdzona, więc `_sprawdz_inna_robocza_tej_osoby` jej nie wyłapie. Pozycji
    program nie przelicza: odmowa z drogą wyjścia."""
    for pozycja in pozycje:
        if pozycja.zasilek_platnika <= 0:
            continue
        inna = lista_plac.zasilek_w_zatwierdzonej_liscie(
            conn, pozycja.umowa_id, lista.miesiac_naleznosci, lista_id=lista.id
        )
        if inna is not None:
            raise NieprawidloweDaneError(
                f"Pozycja nr {pozycja.id} niesie zasiłek za {lista.miesiac_naleznosci}, a zatwierdzona lista nr {inna} "
                "tej umowy niesie go już. Zasiłek wypłaciłby się drugi raz. Przelicz listę "
                f"(`place lista przelicz --lista {lista.id}`, w oknie i na stronie „Przelicz listę”), a gdy to nie wystarczy, usuń tę pozycję "
                f"(`place lista pozycja-usun --id {pozycja.id}`) i dodaj ją ponownie: policzy się bez zasiłku.",
                kod="place.zasilek",
            )


def _sprawdz_dwie_umowy_przez_prog(
    conn: sqlite3.Connection, lista: lista_plac.ListaPlac, pozycje: list[lista_plac.PozycjaListy], prog_skali: Decimal
) -> None:
    """Dwie umowy o pracę jednej osoby na tej samej liście: każda pozycja liczy próg skali z dochodu ZATWIERDZONYCH
    list, więc druga umowa nie widzi dochodu pierwszej. Gdy dopiero suma obu pozycji przekracza próg, obie mają
    złą zaliczkę, a zatwierdzenie jej nie przelicza. Gdy próg już był przekroczony albo nie jest przekroczony, błędu nie ma.
    Zlecenie, dzieło i powołanie idą 12 % bez progu (art. 41 ust. 1), więc do sumy i do liczby umów nie wchodzą.
    Odmowa z drogą wyjścia: druga umowa idzie na następną listę po zatwierdzeniu pierwszej."""
    umowy: dict[int, set[int]] = {}
    podstawy: dict[int, Decimal] = {}
    for pozycja in pozycje:
        umowa = kartoteka.pobierz_umowe(conn, pozycja.umowa_id)
        if umowa is None or umowa.rodzaj != "umowa_o_prace":
            continue
        umowy.setdefault(umowa.ubezpieczony_id, set()).add(umowa.id)
        podstawy[umowa.ubezpieczony_id] = podstawy.get(umowa.ubezpieczony_id, Decimal(0)) + pozycja.podstawa_pit
    for ubezpieczony_id, zbior in umowy.items():
        if len(zbior) < 2:
            continue
        zatwierdzony = lista_plac.dochod_pit_narastajaco_osoby(conn, ubezpieczony_id, rok=lista.data_wyplaty.year)
        if zatwierdzony < prog_skali < zatwierdzony + podstawy[ubezpieczony_id]:
            raise NieprawidloweDaneError(
                f"Osoba ma na tej liście pozycje z {len(zbior)} umów. Próg skali (art. 27 ust. 1 ustawy o PIT) "
                f"przekracza się dopiero łącznie: zatwierdzony dochód {zatwierdzony} zł, pozycje tej listy "
                f"{podstawy[ubezpieczony_id]} zł, próg {prog_skali} zł. Każda pozycja liczyła zaliczkę bez drugiej, "
                "więc lista się nie zatwierdzi. Zatwierdź najpierw listę z jedną z umów, a drugą dopisz na nowej "
                "liście po tym zatwierdzeniu: pozycji dodanej wcześniej program nie przelicza.",
                kod="place.prog",
            )


def zatwierdz_liste_plac(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    lista_id: int,
    dzisiaj: date | None = None,
) -> WynikZmiany:
    """Zatwierdza listę jednym przejściem `roboczy -> zatwierdzona`, wpisując
    do każdej pozycji kod tytułu z umowy w DNIU zatwierdzenia. Ponowne
    zatwierdzenie i edycja zatwierdzonej listy są odmową."""
    with operacja(conn, kontekst), transakcja(conn):
        miesiac, okres_wyplaty, uwaga_kol15 = _zatwierdz_liste_plac_w_transakcji(
            cfg, conn, kontekst=kontekst, lista_id=lista_id, dzisiaj=dzisiaj
        )
    uwagi = uslugi_zus.oznacz_pliki_bez_zasilku_platnika(cfg, conn, miesiac, okres_wyplaty)
    return WynikZmiany(uwagi=uwagi if uwaga_kol15 is None else (*uwagi, uwaga_kol15))


def _zatwierdz_liste_plac_w_transakcji(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    lista_id: int,
    dzisiaj: date | None,
) -> tuple[str, str, str | None]:
    """Odczyt, sprawdzenia i zatwierdzenie w jednej transakcji: równoległy zapis pozycji nie wejdzie między sprawdzeniem
    a zmianą statusu. Zwraca miesiąc należności i okres wypłaty, na których pracują pliki DRA."""
    lista = lista_plac.odczytaj_liste(conn, lista_id)
    if lista is None:
        raise NieprawidloweDaneError(
            f"Nie ma listy płac nr {lista_id}.", kod="place.lista"
        )
    if lista.status == STATUS_ZATWIERDZONA:
        raise NieprawidloweDaneError(
            f"Lista płac nr {lista_id} jest już zatwierdzona ({lista.data_wyplaty.isoformat()}). "
            "Druga próba zatwierdzenia to odmowa; zmiany wymagałyby korekty DRA, "
            "która jest poza zakresem programu.",
            kod="place.lista",
        )
    pozycje = lista_plac.pozycje_listy(conn, lista_id)
    if not pozycje:
        raise NieprawidloweDaneError(
            f"Lista płac nr {lista_id} nie ma pozycji: zatwierdza się dokument "
            "z wypłatami, nie pustkę.",
            kod="place.lista",
        )
    for ekwiwalent in lista_plac.ekwiwalenty_listy(conn, lista_id):
        # Wpis sprzed 0267 liczono od sumy 12 miesięcy, czyli 12 razy za wysoko: lista z nim nie idzie do DRA ani PIT.
        if ekwiwalent.podstawa_miesieczna is None:
            raise NieprawidloweDaneError(
                f"Lista płac nr {lista_id} ma ekwiwalent za urlop umowy nr {ekwiwalent.umowa_id} liczony od sumy "
                "12 miesięcy, sprzed poprawki. Kwota jest 12 razy za wysoka, więc lista się nie zatwierdza. "
                "Jeśli pozycji tej umowy na liście jeszcze nie ma, wpisz ekwiwalent ponownie z miesięczną podstawą. "
                "Jeśli pozycja już jest, program jej nie przelicza: usuń ją z roboczej listy (`place lista pozycja-usun`), "
                "wpisz ekwiwalent ponownie na tej samej liście z miesięczną podstawą i dodaj pozycję tej umowy od nowa. "
                "Nowa lista za ten sam miesiąc nie pomaga: dopóki stara robocza lista ma pozycję tej osoby, "
                "zatwierdzenie nowej odmawia.",
                kod="place.ekwiwalent",
            )
    # Ekwiwalent wchodzi do brutto pozycji tej umowy. Bez pozycji kwota nie trafi do DRA ani PIT, a ekwiwalentu
    # nie da się usunąć osobno: odmowa z drogą wyjścia, zamiast cichej straty.
    umowy_z_pozycja = {p.umowa_id for p in pozycje}
    for ekwiwalent in lista_plac.ekwiwalenty_listy(conn, lista_id):
        if ekwiwalent.umowa_id not in umowy_z_pozycja:
            raise NieprawidloweDaneError(
                f"Ekwiwalent za urlop umowy nr {ekwiwalent.umowa_id} ({_kwota_tekst(ekwiwalent.kwota)} zł) "
                "nie ma pozycji na tej liście, więc nie trafi do DRA ani PIT. Dopisz pozycję tej umowy "
                "(z brutto 0, jeśli nie pracowała) albo usuń roboczą listę (`place lista usun`): "
                "ekwiwalentu nie da się usunąć osobno.",
                kod="place.ekwiwalent",
            )
    _sprawdz_nieobecnosci_przed_zatwierdzeniem(conn, lista, pozycje)
    dnia = dzisiaj if dzisiaj is not None else date.today()
    for pozycja in pozycje:
        umowa_pozycji = kartoteka.pobierz_umowe(conn, pozycja.umowa_id)
        if umowa_pozycji is not None:
            if not (
                pozycja.ryczalt_zlecenia
                or pozycja.podstawa_zaliczki == lista_plac.PODSTAWA_RYCZALT_NIEREZYDENTA
            ):
                _sprawdz_zarzad_u_innego_platnika(umowa_pozycji)
            _sprawdz_dzielo_na_rzecz_pracodawcy(umowa_pozycji)
            _sprawdz_skladki_studenta(umowa_pozycji, pozycja)
    _sprawdz_inna_robocza_tej_osoby(conn, lista)
    _sprawdz_zasilek_nie_wyplaca_sie_drugi_raz(conn, lista, pozycje)
    _sprawdz_fep_przed_zatwierdzeniem(conn, lista, pozycje)
    _sprawdz_zwolnienie_fp_przed_zatwierdzeniem(conn, lista, pozycje)
    _sprawdz_stan_zatwierdzonych(conn, lista, pozycje)
    _sprawdz_przychod_ppk_przed_zatwierdzeniem(conn, lista, pozycje)
    _sprawdz_ryczalt_nierezydenta_przed_zatwierdzeniem(conn, lista, pozycje)
    _sprawdz_ryczalt_zlecen_przed_zatwierdzeniem(conn, lista, pozycje)

    # Miesiąc DRA i PIT to miesiąc wypłaty (przychód powstaje w dniu wypłaty; przychód PPK z przekazań idzie do listy miesiąca przekazania);
    # złożona DRA za ten miesiąc jest rozliczona i pozycje nie mogą jej zmienić.
    okres_wyplaty = _okres_wyplaty(lista.data_wyplaty)
    if uslugi_zlozenia.czy_zlozono(
        conn, kanal=KANAL_DRA, rodzaj=RODZAJ_DRA, okres=okres_wyplaty
    ):
        raise NieprawidloweDaneError(
            f"Za miesiąc wypłaty {okres_wyplaty} jest już złożona DRA (rejestr "
            "złożeń). Pozycje tej listy zmieniłyby sumy złożonej deklaracji, a "
            "korekta DRA jest poza zakresem programu.",
            kod="place.dra",
        )

    pierwszy, ostatni = kartoteka.granice_miesiaca(lista.miesiac_naleznosci)
    stawki = obliczenia.Stawki.z_rejestru(pierwszy)
    # Progi sprawdzają się PO ARZYSTAĄCO osobno dla każdej osoby listy:
    # stan z zatwierdzonych list (ta lista jest jeszcze robocza) plus jej
    # pozycje z tej listy.
    po_osobie: dict[int, Decimal] = {}
    zwolnione_po_osobie: dict[int, Decimal] = {}
    for pozycja in pozycje:
        umowa = kartoteka.pobierz_umowe(conn, pozycja.umowa_id)
        if umowa is None:
            raise NieprawidloweDaneError(
                f"Pozycja nr {pozycja.id} wskazuje umowę nr {pozycja.umowa_id}, "
                "której już nie ma w kartotece. Program nie zatwierdzi listy "
                "wskazującej nieistniejącą umowę.",
                kod="place.umowa",
            )
        if umowa.kod_tytulu is None and not _bez_ubezpieczen(umowa):
            raise NieprawidloweDaneError(
                f"Umowa nr {umowa.id} nie ma kodu tytułu — nie da się jej zgłosić "
                "w DRA. Pozycji takiej umowy nie zatwierdzi.",
                kod="place.kod",
            )
        if pozycja.dni_przepracowane is None and not kartoteka.przychod_ppk_po_ustaniu_umowy(
            umowa.obowiazuje_do, pierwszy, brutto=pozycja.brutto, natura=pozycja.natura, ppk_przychod=pozycja.ppk_przychod
        ):
            _sprawdz_zakrywa_miesiac(umowa, pierwszy, ostatni)
        po_osobie[umowa.ubezpieczony_id] = (
            po_osobie.get(umowa.ubezpieczony_id, Decimal(0)) + pozycja.podstawa_er
        )
        zwolnione_po_osobie[umowa.ubezpieczony_id] = (
            zwolnione_po_osobie.get(umowa.ubezpieczony_id, Decimal(0))
            + pozycja.zwolniony_art21
            + pozycja.zwolniony_152_154
        )
    for ubezpieczony_id, podstawa in po_osobie.items():
        _, podstawa_zatw = lista_plac.narastajaco_osoby(
            conn, ubezpieczony_id, rok=lista.data_wyplaty.year, wedlug="data_wyplaty"
        )
        _sprawdz_progi(
            podstawa_er=podstawa_zatw + podstawa,
            ograniczenie_roczne=_ograniczenie_roczne(lista.data_wyplaty),
            rok=lista.data_wyplaty.year,
        )
    for ubezpieczony_id, zwolnione in zwolnione_po_osobie.items():
        # Zwolnienie liczy pozycja przy dodaniu z zatwierdzonych list; dwie listy robocze
        # liczone na ten sam limit mogą razem go przekroczyć, więc sprawdza się to tu.
        wykorzystane = lista_plac.zwolniono_narastajaco_osoby(
            conn, ubezpieczony_id, rok=lista.data_wyplaty.year
        )
        if wykorzystane + zwolnione > stawki.zwolnienie_limit:
            raise NieprawidloweDaneError(
                f"Zwolnienia z art. 21 ust. 1 pkt 148 i 152–154 tej osoby w roku {lista.data_wyplaty.year} "
                f"wyniosłoby {wykorzystane + zwolnione} zł i przekroczyłoby limit "
                f"{stawki.zwolnienie_limit} zł (art. 21 ust. 44 ustawy o PIT). Zatwierdź "
                "wcześniejszą listę, a potem dodaj pozycje tej listy ponownie.",
                kod="place.zwolnienie",
            )
    _sprawdz_dwie_umowy_przez_prog(conn, lista, pozycje, stawki.prog_skali)

    with operacja(conn, kontekst), transakcja(conn):
        for pozycja in pozycje:
            umowa = kartoteka.pobierz_umowe(conn, pozycja.umowa_id)
            if umowa is None or (umowa.kod_tytulu is None and not _bez_ubezpieczen(umowa)):
                raise NieprawidloweDaneError(
                    "Umowa pozycji zniknêła w trakcie zatwierdzania.",
                    kod="place.umowa",
                )
            if umowa.kod_tytulu is not None:
                lista_plac.ustaw_kod_tytulu(conn, pozycja.id, umowa.kod_tytulu)
        lista_plac.zatwierdz(conn, lista_id, dnia)
        dziennik.zapisz(
            conn,
            operacja="lista_plac_zatwierdzona",
            encja="lista_plac",
            encja_id=lista_id,
            dane_przed={"status": STATUS_ROBOCZY},
            dane_po={
                "status": STATUS_ZATWIERDZONA,
                "pozycje": len(pozycje),
                "okres_wyplaty": okres_wyplaty,
                "zatwierdzono": dnia.isoformat(),
            },
        )
        uwaga_kol15 = _kol15_po_zatwierdzeniu(cfg, conn, okres=okres_wyplaty)
    return lista.miesiac_naleznosci, okres_wyplaty, uwaga_kol15


def ustaw_przekazanie_ppk_listy(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    lista_id: int,
    data_tekst: str,
) -> None:
    """Wpisuje dzień, w którym wpłaty PPK pracodawcy tej listy przekazano do instytucji finansowej.
    Przychód PPK wchodzi do listy z wypłatą w miesiącu przekazania. Bez wpisu przyjmuje się termin
    z ustawy o PPK (art. 28 ust. 4). Odmowy: lista niezatwierdzona, lista sprzed migracji 0217, dzień nie
    w miesiącu wypłaty albo wcześniej, rok przekazania dalszy niż rok po roku wypłaty (literówka w roku) albo
    przekazanie, które zmieniłoby miesiąc przychodu zatwierdzonej listy."""
    lista = lista_plac.odczytaj_liste(conn, lista_id)
    if lista is None:
        raise NieprawidloweDaneError(f"Nie ma listy płac nr {lista_id}.", kod="place.lista")
    if lista.status != STATUS_ZATWIERDZONA:
        raise NieprawidloweDaneError(
            f"Lista płac nr {lista_id} nie jest zatwierdzona. Dzień przekazania wpisuje się po zatwierdzeniu, "
            "bo wpłaty PPK liczy się z zatwierdzonych pozycji.",
            kod="place.lista",
        )
    if not lista.ppk_od_nastepnego:
        raise NieprawidloweDaneError(
            f"Lista płac nr {lista_id} jest liczona przed migracją 0217: przychód PPK jest w miesiącu "
            "wypłaty i się nie przenosi, więc dnia przekazania nie wpisuje się na tej liście.",
            kod="place.ppk",
        )
    dnia = _data(data_tekst, "Data przekazania PPK")
    if dnia.year > lista.data_wyplaty.year + 1:
        raise NieprawidloweDaneError(
            f"Przekazanie w roku {dnia.year} wypada więcej niż rok po roku wypłaty tej listy "
            f"({lista.data_wyplaty.year}). Wpłatę przekazuje się w miesiącu po wypłacie, więc to pewnie literówka w roku. "
            "Popraw datę.",
            kod="place.ppk",
        )
    if (dnia.year, dnia.month) <= (lista.data_wyplaty.year, lista.data_wyplaty.month):
        raise NieprawidloweDaneError(
            f"Przekazanie {dnia.isoformat()} jest w miesiącu wypłaty tej listy ({_okres_wyplaty(lista.data_wyplaty)}) "
            "albo wcześniej. Przychód z wpłaty przypada na miesiąc przekazania, a zatwierdzona lista "
            "wypłaty się nie przelicza. Wpisz dzień w miesiącu po wypłacie.",
            kod="place.ppk",
        )
    okres = dnia.strftime("%Y-%m")
    biezacy = lista_plac.miesiac_przychodu_ppk(lista)
    ppk = sum((p.ppk_pracodawcy for p in lista_plac.pozycje_listy(conn, lista_id)), Decimal(0))
    if okres != biezacy and ppk > 0:
        # Lista z miesiąca, z którego przychód zabierany albo do którego dodawany, jest już policzona bez
        # zmiany albo z nią: zmiana miesiąca oddaje przychód innej liście niż ta, która go ma.
        obce = [
            l for l in lista_plac.lista_list(conn)
            if l.id != lista_id and _okres_wyplaty(l.data_wyplaty) in (okres, biezacy)
        ]
        if obce:
            raise NieprawidloweDaneError(
                f"Przekazanie w {okres} zmieniłoby miesiąc przychodu tej listy ({biezacy}), a lista nr {obce[0].id} "
                "z wypłatą w jednym z tych miesięcy już jest policzona. Wpisz datę przed utworzeniem tamtej listy.",
                kod="place.ppk",
            )
    with operacja(conn, kontekst), transakcja(conn):
        lista_plac.ustaw_przekazanie_ppk(conn, lista_id, dnia)
        dziennik.zapisz(
            conn,
            operacja="lista_plac_przekazanie_ppk",
            encja="lista_plac",
            encja_id=lista_id,
            dane_przed={
                "data_przekazania_ppk": None
                if lista.data_przekazania_ppk is None
                else lista.data_przekazania_ppk.isoformat(),
            },
            dane_po={"data_przekazania_ppk": dnia.isoformat(), "miesiac_przychodu_ppk": okres},
        )


#: Konta z `ksiegi/plan_kont_wzorcowy.csv` (404, 405, 230, 225, 224, 240).
KONTO_WYNAGRODZENIA = "404"
KONTO_SKLADKI_PLATNIKA = "405"
KONTO_ROZRACHUNKI_Z_PRACOWNIKAMI = "230"
KONTO_ROZRACHUNKI_Z_ZUS = "225"
KONTO_ROZRACHUNKI_PIT = "224"
#: Zobowiązanie wobec instytucji finansowej PPK za wpłaty pracodawcy i uczestnika.
KONTO_ROZRACHUNKI_PPK = "240"


def _suma(pozycje: list[PozycjaListy], pole: Callable[[PozycjaListy], Decimal]) -> Decimal:
    return sum((pole(p) for p in pozycje), Decimal(0))


def _odmow_gdy_zamkniety(
    cfg: Konfiguracja, conn: sqlite3.Connection, miesiac: str, lista_id: int
) -> None:
    if zamkniecie_okresu.czy_miesiac_zamkniety(cfg, conn, miesiac):
        raise NieprawidloweDaneError(
            f"Miesiąc {miesiac} jest zamknięty: lista płac nr {lista_id} "
            "nie trafia do ksiąg ani do KPiR (brak dekretu i brak wpisu).",
            kod="place.zamkniety_miesiac",
        )


@dataclass(frozen=True)
class _WpisKpir:
    """Jeden wpis KPiR listy: dzień wpisu (z niego miesiąc i rok) i pozycje, które go tworzą."""

    dzien: date
    pozycje: list[PozycjaListy]


def _wpisy_kpir_listy(
    conn: sqlite3.Connection, lista: ListaPlac, pozycje: list[PozycjaListy]
) -> tuple[_WpisKpir | None, _WpisKpir | None]:
    """Wpisy KPiR listy: (pracownicy, zlecenia i zarząd). Brak takich pozycji to `None`.

    Wynagrodzenie pracownika ma koszt w miesiącu należności, pod warunkiem wypłaty
    w terminie (art. 22 ust. 6ba u.p.d.o.f.; KP art. 85 § 2). Wypłata po terminie nie jest
    kosztem miesiąca należności (art. 23 ust. 1 pkt 55), więc koszt wchodzi w miesiącu wypłaty.
    Zlecenie i członek zarządu mają koszt w dniu dowodu (art. 22 ust. 6b)."""
    pracownicy: list[PozycjaListy] = []
    zlecenia: list[PozycjaListy] = []
    for pozycja in pozycje:
        umowa = kartoteka.pobierz_umowe(conn, pozycja.umowa_id)
        if umowa is None:
            raise NieprawidloweDaneError(
                f"Pozycja nr {pozycja.id} wskazuje nieistniejącą umowę nr {pozycja.umowa_id}.",
                kod="place.umowa",
            )
        if umowa.rodzaj == "umowa_o_prace":
            pracownicy.append(pozycja)
        else:
            zlecenia.append(pozycja)

    wpis_pracownikow: _WpisKpir | None = None
    if pracownicy:
        termin = termin_wyplaty_wynagrodzenia(lista.miesiac_naleznosci)
        if lista.data_wyplaty > termin:
            dzien = lista.data_wyplaty
        else:
            _, dzien = kartoteka.granice_miesiaca(lista.miesiac_naleznosci)
        wpis_pracownikow = _WpisKpir(dzien=dzien, pozycje=pracownicy)

    wpis_zlecen: _WpisKpir | None = None
    if zlecenia:
        wpis_zlecen = _WpisKpir(dzien=_dowod_zlecenia(lista, zlecenia), pozycje=zlecenia)
    return wpis_pracownikow, wpis_zlecen


def _dowod_zlecenia(lista: ListaPlac, zlecenia: list[PozycjaListy]) -> date:
    """Dzień dowodu wpisu zleceń i zarządu: data rachunku, a bez niej dzień zatwierdzenia
    listy (lista nie ma własnego rachunku). Jeden wpis KPiR wiąże jedną datę, więc
    rachunki różne albo wpisane tylko na części pozycji to odmowa, a nie wybór programu."""
    daty = {pozycja.data_rachunku for pozycja in zlecenia if pozycja.data_rachunku is not None}
    braki = sum(1 for pozycja in zlecenia if pozycja.data_rachunku is None)
    if not daty:
        if lista.zatwierdzono_dnia is None:
            raise NieprawidloweDaneError(
                f"Lista płac nr {lista.id} nie ma dnia zatwierdzenia, a ten dzień jest datą "
                "dowodu dla zlecenia i zarządu. Księgowanie odmówione.",
                kod="place.lista",
            )
        return lista.zatwierdzono_dnia
    if braki:
        raise NieprawidloweDaneError(
            "Część pozycji zleceń i zarządu ma datę rachunku, a część nie. Jeden wpis KPiR "
            "ma jeden dowód, więc datę rachunku wpisz na wszystkich tych pozycjach albo na "
            "żadnej. Księgowanie odmówione.",
            kod="place.ksiegowanie",
        )
    if len(daty) > 1:
        raise NieprawidloweDaneError(
            "Pozycje zleceń i zarządu mają różne daty rachunku. Jeden wpis KPiR wiąże jedną "
            "datę, więc program nie księguje takiej listy. Rozdziel listę według daty rachunku.",
            kod="place.ksiegowanie",
        )
    return next(iter(daty))


def wpisy_kpir_listy_bez_natury(conn: sqlite3.Connection) -> tuple[int, ...]:
    """Wpisy KPiR list płac JDG, w których część (pracownicy albo zlecenia i zarząd) ma naturę w pozycjach, a wiersza
    `wynagrodzenie_natura` nie ma. Takie wpisy zaksięgowano przed poprawką natury i liczą naturę w kol. 14 drugi raz.
    Funkcja tylko czyta: nie zmienia danych. Zwraca id wpisów, żeby użytkownik ustawił naturę ręcznie
    (`kpir natura`). Część bez natury w pozycjach nie trafia na listę."""
    wiersze = conn.execute(
        "SELECT k.id, k.kol8_opis, k.zrodlo_id FROM kpir_wpis AS k "
        "WHERE k.zrodlo_typ = 'dowod_wewnetrzny' AND NOT EXISTS "
        "(SELECT 1 FROM wynagrodzenie_natura AS n WHERE n.kpir_wpis_id = k.id) ORDER BY k.id"
    ).fetchall()
    wynik: list[int] = []
    for wpis_id, opis, lista_id in wiersze:
        czesc_pracownicza = str(opis).endswith(": wynagrodzenia pracowników")
        natura = Decimal("0")
        for pozycja in lista_plac.pozycje_listy(conn, lista_id):
            umowa = kartoteka.pobierz_umowe(conn, pozycja.umowa_id)
            if umowa is not None and (umowa.rodzaj == "umowa_o_prace") == czesc_pracownicza:
                natura += pozycja.natura
        if natura > 0:
            wynik.append(int(wpis_id))
    return tuple(wynik)


def ostrzezenie_listy_bez_natury(conn: sqlite3.Connection) -> str | None:
    """Tekst ostrzeżenia dla ekranu księgi i strony KPiR: wpisy listy płac JDG zaksięgowane przed poprawką natury, bez
    wiersza wynagrodzenia w naturze (`wpisy_kpir_listy_bez_natury`). `None`, gdy takich wpisów nie ma. Tekst nie zmienia
    danych; naprawa to ręczne `kpir natura --wpis ID --kwota KWOTA`."""
    wpisy = wpisy_kpir_listy_bez_natury(conn)
    if not wpisy:
        return None
    numery = ", ".join(f"#{wpis}" for wpis in wpisy)
    return (
        f"Wpisy KPiR listy płac nr {numery} są zaksięgowane przed poprawką natury: wynagrodzenie w naturze liczy się "
        "w nich dwa razy. Program ich nie zmienia. Ustaw naturę ręcznie: kpir natura --wpis ID --kwota KWOTA."
    )


def _zaksieguj_wpis_kpir(
    conn: sqlite3.Connection, lista: ListaPlac, numer: str, czesc: str, wpis: _WpisKpir
) -> int:
    """Jeden wpis KPiR kol. 14 dla części listy. Wpis dzieli listę na dwa tylko wtedy,
    gdy w liście są pracownicy i zlecenia albo zarząd; opis podaje, która to część."""
    id_wpisu = kpir_model.zaksieguj_wynagrodzenia_listy(
        conn,
        rok=wpis.dzien.year,
        miesiac=wpis.dzien.strftime("%Y-%m"),
        data_zdarzenia=wpis.dzien,
        numer_dowodu=f"Lista płac nr {numer}",
        opis=f"Lista płac nr {numer} za {lista.miesiac_naleznosci}: {czesc}",
        # Wpłata PPK pracodawcy to świadczenie na rzecz pracownika, więc idzie do kol. 14 razem
        # z brutto, w miesiącu należności wynagrodzenia.
        kol14=_suma(wpis.pozycje, lambda p: p.brutto + p.ppk_pracodawcy),
        zrodlo_id=lista.id,
    )
    # Natura jest w kol. 14 razem z brutto, a jej koszt (rzeczy) jest w innych wpisach. Wiersz natury pomniejsza
    # koszt do dochodu tego wpisu (`kpir.kolumny.koszty_do_dochodu`), inaczej natura liczy się dwa razy.
    natura = _suma(wpis.pozycje, lambda p: p.natura)
    if natura > 0:
        kpir_model.ustaw_wynagrodzenie_natura(conn, id_wpisu, natura)
    return id_wpisu


def _pozycje_dekretu(
    pozycje: list[PozycjaListy], konto_emerytalne: str | None = None
) -> list[PozycjaDekretu]:
    """Dekret listy: Wn 404 brutto bez świadczeń w naturze (ich koszt jest już w fakturach), Wn 405 składki płatnika i wpłaty PPK pracodawcy, Ma 230 netto,
    Wn 230 należności od uczestnika (zaliczka z własnych środków płatnika), Ma 225 składki ubezpieczonych, zdrowotna i płatnika, Ma 224 zaliczki, Ma 240 wpłaty PPK do
    instytucji (pracodawcy i uczestnika). Netto już jest pomniejszone o wpłatę uczestnika, więc
    dekret się równoważy bez dodatkowego Wn. Zerowe konta pomijane (zapis na zero nie jest operacją)."""
    # Składka emerytalna płatnika idzie na analitykę z polityki (wiersz „w tym: emerytalne”); bez niej
    # na 405, a sprawozdanie odmawia, gdy ma tam kwotę bez analityki.
    emerytalne = _suma(pozycje, lambda p: p.emerytalne_platnika)
    platnik = emerytalne + _suma(pozycje, lambda p: p.rentowe_platnika)
    platnik += _suma(pozycje, lambda p: p.wypadkowe_platnika + p.fp_fs + p.fgsp + p.fep)
    spoleczne = _suma(
        pozycje,
        lambda p: p.emerytalne_ubezpieczonego + p.rentowe_ubezpieczonego + p.chorobowe_ubezpieczonego,
    )
    zus = spoleczne + _suma(pozycje, lambda p: p.zdrowotna) + platnik
    ppk_pracodawcy = _suma(pozycje, lambda p: p.ppk_pracodawcy)
    ppk_razem = ppk_pracodawcy + _suma(pozycje, lambda p: p.ppk_uczestnika)
    kwoty: list[tuple[str, Strona, Decimal, str]] = [
        (KONTO_WYNAGRODZENIA, "Wn", _suma(pozycje, lambda p: p.brutto - p.natura), "wynagrodzenia brutto"),
        (konto_emerytalne or KONTO_SKLADKI_PLATNIKA, "Wn", emerytalne, "składka emerytalna płatnika"),
        (KONTO_SKLADKI_PLATNIKA, "Wn", platnik - emerytalne, "składki płatnika bez emerytalnej"),
        (KONTO_SKLADKI_PLATNIKA, "Wn", ppk_pracodawcy, "wpłaty PPK pracodawcy"),
        (KONTO_ROZRACHUNKI_Z_PRACOWNIKAMI, "Ma", _suma(pozycje, lambda p: p.netto), "netto do wypłaty"),
        (
            KONTO_ROZRACHUNKI_Z_PRACOWNIKAMI,
            "Wn",
            _suma(pozycje, lambda p: p.naleznosc_od_uczestnika),
            "należności od uczestnika (zaliczka z własnych środków płatnika)",
        ),
        (KONTO_ROZRACHUNKI_Z_ZUS, "Ma", zus, "składki ZUS i zdrowotna"),
        (KONTO_ROZRACHUNKI_Z_ZUS, "Wn", _suma(pozycje, lambda p: p.zasilek_platnika), "zasiłki wypłacone z należności ZUS"),
        (KONTO_ROZRACHUNKI_PIT, "Ma", _suma(pozycje, lambda p: p.zaliczka), "zaliczki PIT"),
        (KONTO_ROZRACHUNKI_PPK, "Ma", ppk_razem, "wpłaty PPK do instytucji finansowej"),
    ]
    return [
        PozycjaDekretu(konto_numer=konto, strona=strona, kwota=kwota, opis=opis)
        for konto, strona, kwota, opis in kwoty
        if kwota != 0
    ]


def czy_zaksiegowana(lista: ListaPlac) -> bool:
    """Lista ma wpis KPiR albo dekret. Okno i strona pokazują ją jako zaksięgowaną,
    a ponowne księgowanie jest odmową (ten sam warunek co w `zaksieguj_liste_plac`)."""
    return (
        lista.kpir_wpis_pracownikow_id is not None
        or lista.kpir_wpis_zlecenia_id is not None
        or lista.dekret_id is not None
    )


#: Stany księgowania listy, których tekst pokazują okno, strona i `place lista spis`.
STAN_NIE_ZAKSIEGOWANA = "nie zaksięgowana"
STAN_NIE_MA_CZEGO_KSIEGOWAC = "nie ma czego księgować"


def stan_ksiegowania(cfg: Konfiguracja, conn: sqlite3.Connection, lista: ListaPlac) -> str:
    """Stan księgowania listy. Zatwierdzona lista spółki, której żadna kwota pozycji nie trafia do dekretu,
    to „nie ma czego księgować”: `zaksieguj_liste_plac` odmawia jej przed zapisem, a dekret bez zapisów
    nie wchodzi do dziennika. W JDG wpis KPiR idzie także z zerową kwotą, więc taki stan tam nie występuje."""
    if czy_zaksiegowana(lista):
        return "księgi (dekret)" if lista.dekret_id is not None else "KPiR"
    if lista.status != STATUS_ZATWIERDZONA:
        return "—"
    if ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg) and not _pozycje_dekretu(
        lista_plac.pozycje_listy(conn, lista.id)
    ):
        return STAN_NIE_MA_CZEGO_KSIEGOWAC
    return STAN_NIE_ZAKSIEGOWANA


def listy_ze_stanem_ksiegowania(cfg: Konfiguracja, conn: sqlite3.Connection) -> list[tuple[ListaPlac, str]]:
    """Listy płac od najnowszej, każda z tekstem stanu księgowania. Czysty odczyt dla okna, strony i CLI."""
    return [(lista, stan_ksiegowania(cfg, conn, lista)) for lista in lista_list_plac(conn)]


def _ujmij_pozna_wyplate(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    lista: ListaPlac,
    pozycje: list[PozycjaListy],
    opis: str,
    dekret_id: int,
) -> None:
    """Dwie różnice CIT za wynagrodzenia, które księgi mają w miesiącu należności, a podatek dopiero w dniu
    wypłaty: nkup na koniec miesiąca należności i koszt podatkowy w dniu wypłaty. Pracownik ma termin z Kodeksu
    pracy, a zlecenie, dzieło i zarząd koniec miesiąca należności, bo ust. 4g ich nie obejmuje."""
    _, ostatni = kartoteka.granice_miesiaca(lista.miesiac_naleznosci)
    termin_pracownika = termin_wyplaty_wynagrodzenia(lista.miesiac_naleznosci)
    spoznione: list[PozycjaListy] = []
    for pozycja in pozycje:
        umowa = kartoteka.pobierz_umowe(conn, pozycja.umowa_id)
        if umowa is None:
            raise NieprawidloweDaneError(
                f"Pozycja nr {pozycja.id} wskazuje nieistniejącą umowę nr {pozycja.umowa_id}.", kod="place.umowa"
            )
        if lista.data_wyplaty > (termin_pracownika if umowa.rodzaj == "umowa_o_prace" else ostatni):
            spoznione.append(pozycja)
    kwota = _suma(spoznione, lambda p: p.brutto - p.natura)
    if kwota <= 0:
        return
    rodzaje: tuple[tuple[date, Literal["nkup", "koszt_podatkowy_spoza_ksiag"], str], ...] = (
        (ostatni, "nkup", "wynagrodzenia niewypłacone w terminie"),
        (lista.data_wyplaty, "koszt_podatkowy_spoza_ksiag", "wynagrodzenia wypłacone po terminie"),
    )
    for dzien, rodzaj, tresc in rodzaje:
        okres = ksiegi_model.okres_dla_daty(conn, dzien)
        if okres is None:
            raise NieprawidloweDaneError(
                f"Nie ma okresu obrotowego obejmującego {dzien:%d.%m.%Y}, a {tresc} ({formatuj_kwote(kwota)} zł) "
                "wchodzą do podatku w tym dniu. Załóż okres obrotowy i zaksięguj listę jeszcze raz.",
                kod="place.nkup",
            )
        uslugi_cit.zapisz_roznice(
            conn,
            kontekst=kontekst,
            okres_id=okres.id,
            data_ujecia=dzien,
            rodzaj=rodzaj,
            kwota=kwota,
            opis=f"{opis}: {tresc}",
            podstawa_prawna=ksiegi_model.PODSTAWA_POZNEJ_WYPLATY,
            dekret_id=dekret_id,
            # Koszt ujęty w księgach w roku dekretu, a wypłacony w późniejszym okresie, to koszt lat ubiegłych (K_6).
            # Rok ujęcia podaje się tylko wtedy, gdy jest wcześniejszy niż początek okresu (`podatki.cit`).
            rok_ujecia_w_ksiegach=(
                ostatni.year
                if rodzaj == "koszt_podatkowy_spoza_ksiag" and ostatni.year < okres.data_od.year
                else None
            ),
        )


def zaksieguj_liste_plac(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    lista_id: int,
) -> None:
    """Księguje zatwierdzoną listę w jednym z dwóch torów, wybranym wyłącznie
    przez `prowadzi_ksiegi_handlowe(cfg)`.

    KPiR (JDG): wpis kol. 14 pracowników za miesiąc należności i wpis kol. 14
    zleceń i zarządu w dniu dowodu; lista z jednym rodzajem umów ma jeden wpis.
    Dekret (spółka): Wn = Ma na koniec miesiąca należności. Wynagrodzenie wypłacone za późno jest kosztem CIT
    dopiero w dniu wypłaty, więc razem z dekretem powstają dwie różnice (`_ujmij_pozna_wyplate`). Zamknięty miesiąc,
    lista robocza i ponowne zaksięgowanie to odmowy przed jakimkolwiek zapisem."""
    lista = lista_plac.odczytaj_liste(conn, lista_id)
    if lista is None:
        raise NieprawidloweDaneError(f"Nie ma listy płac nr {lista_id}.", kod="place.lista")
    if lista.status != STATUS_ZATWIERDZONA:
        raise NieprawidloweDaneError(
            f"Lista płac nr {lista_id} jest robocza. Księgować można tylko zatwierdzoną listę.",
            kod="place.lista",
        )
    if czy_zaksiegowana(lista):
        raise NieprawidloweDaneError(
            f"Lista płac nr {lista_id} jest już zaksięgowana. Ponowne zaksięgowanie "
            "to odmowa, nie duplikat.",
            kod="place.ksiegowanie",
        )
    pozycje = lista_plac.pozycje_listy(conn, lista_id)
    if not pozycje:
        raise NieprawidloweDaneError(
            f"Lista płac nr {lista_id} nie ma pozycji do zaksięgowania.", kod="place.lista"
        )
    _, ostatni = kartoteka.granice_miesiaca(lista.miesiac_naleznosci)
    numer = lista.numer or str(lista.id)
    opis = f"Lista płac nr {numer} za {lista.miesiac_naleznosci}"

    if ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg):
        _odmow_gdy_zamkniety(cfg, conn, lista.miesiac_naleznosci, lista_id)
        # Bez polityki na ten dzień lista księguje się jak dotychczas (składka na 405); odmowę da sprawozdanie.
        polityka_dnia = ksiegi_polityka.obowiazujaca_lub_brak(conn, ostatni)
        dekret = _pozycje_dekretu(
            pozycje, konto_emerytalne=None if polityka_dnia is None else polityka_dnia.konto_emerytalne
        )
        if not dekret:
            raise NieprawidloweDaneError(
                f"Lista płac nr {lista_id} nie ma czego księgować: żadna kwota pozycji nie trafia do dekretu.",
                kod="place.ksiegowanie",
            )
        with operacja(conn, kontekst), transakcja(conn):
            dekret_id = ksiegi_dziennik.zaksieguj(
                conn,
                data_operacji=ostatni,
                data_zaksiegowania=ostatni,
                opis=opis,
                pozycje=dekret,
            )
            lista_plac.ustaw_dekret(conn, lista_id, dekret_id)
            _ujmij_pozna_wyplate(
                conn, kontekst=kontekst, lista=lista, pozycje=pozycje, opis=opis, dekret_id=dekret_id
            )
        return

    wpis_pracownikow, wpis_zlecen = _wpisy_kpir_listy(conn, lista, pozycje)
    # Wszystkie odmowy PRZED zapisem: zamknięty miesiąc albo data po zakończeniu działalności
    # dowolnego z dwóch wpisów zatrzymuje obie księgowania.
    for wpis in (wpis_pracownikow, wpis_zlecen):
        if wpis is not None:
            wymagaj_przed_zakonczeniem(cfg, conn, wpis.dzien)
            _odmow_gdy_zamkniety(cfg, conn, wpis.dzien.strftime("%Y-%m"), lista_id)
    with operacja(conn, kontekst), transakcja(conn):
        id_pracownikow = (
            None
            if wpis_pracownikow is None
            else _zaksieguj_wpis_kpir(conn, lista, numer, "wynagrodzenia pracowników", wpis_pracownikow)
        )
        id_zlecen = (
            None
            if wpis_zlecen is None
            else _zaksieguj_wpis_kpir(conn, lista, numer, "zlecenia i zarząd", wpis_zlecen)
        )
        lista_plac.ustaw_wpisy_kpir(
            conn, lista_id, pracownikow_id=id_pracownikow, zlecenia_id=id_zlecen
        )


@dataclass(frozen=True)
class WynikWplatyPlatnika:
    """Wynik zapisu wpłaty składek płatnika. `kpir_wpis_id` jest tylko wtedy, gdy JDG
    ujął kol. 15 przy tej wpłacie; `komunikat` mówi, co program zrobił, a czego nie."""

    wplata_id: int
    kpir_wpis_id: int | None
    komunikat: str


#: Podstawa nkup spółki za składki płatnika niezapłacone w terminie: art. 15 ust. 4h
#: ustawy o CIT (uchybienie terminowi) i art. 16 ust. 1 pkt 57a oraz ust. 7d.
PODSTAWA_NKUP_SKLADEK = (
    "art. 15 ust. 4h i art. 16 ust. 1 pkt 57a oraz ust. 7d ustawy o CIT "
    "(składki płatnika nieopłacone w terminie z art. 47 u.s.u.s.)"
)


def _listy_dra(conn: sqlite3.Connection, okres: str) -> list[ListaPlac]:
    """Zatwierdzone listy z wypłatą w `okres`: to one tworzą DRA za ten okres."""
    return [
        lista
        for lista in lista_plac.lista_list(conn)
        if lista.data_wyplaty.strftime("%Y-%m") == okres
        and lista.status == STATUS_ZATWIERDZONA
    ]


def _wplaty_skladek(
    conn: sqlite3.Connection, okres: str
) -> list[tuple[Decimal, date, int | None]]:
    """Wpłaty składek płatnika za `okres`: (kwota, data, kpir_wpis_id)."""
    return [
        (Decimal(kwota), date.fromisoformat(data), kpir)
        for kwota, data, kpir in conn.execute(
            "SELECT kwota, data_wplaty, kpir_wpis_id FROM wplata WHERE rodzaj = ? AND okres = ?",
            (podatki_wplaty.RODZAJ_SKLADKI_ZUS_PLATNIKA, okres),
        ).fetchall()
    ]


def _zaplacono_do_terminu(
    wplaty: list[tuple[Decimal, date, int | None]], termin: date
) -> Decimal:
    return sum((kwota for kwota, data, _ in wplaty if data <= termin), Decimal("0"))


@dataclass(frozen=True)
class _Kol15Wpisy:
    """Ujęcie składek płatnika DRA w KPiR: wpis kol. 15 za każdy miesiąc (miesiąc -> kwota), z datą dnia domknięcia
    i opisem. `domykajaca` to indeks wpłaty w liście wpłat, po której suma osiąga należne."""

    wpisy: dict[str, Decimal]
    dzien: date
    opis: str
    domykajaca: int


def _decyzja_kol15_dra(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    okres: str,
    listy: list[ListaPlac],
    wplaty: list[tuple[Decimal, date, int | None]],
    nalezne: Decimal,
) -> _Kol15Wpisy | str:
    """Reguła ujęcia składek płatnika DRA `okres` w KPiR. Wspólna dla wpłaty i dla zatwierdzenia listy: obie ścieżki
    przekazują wszystkie wpłaty za ten okres (z bieżącą, gdy wpłata się zapisuje) jako (kwota, data, id wpisu KPiR albo
    None) i należne DRA. Zwraca wpisy, gdy składki się domknęły, albo przyczynę, dla której nic nie wchodzi do KPiR.

    Dzień zdarzenia to dzień domknięcia (`_dzien_domkniecia` z tą samą kolejnością co w `_kol15_po_zatwierdzeniu`), a nie
    dzień wpisania wpłaty. Wpłaty do terminu muszą pokryć całość (art. 22 ust. 6bb zdanie pierwsze ustawy o PIT). Po
    terminie kol. 15 idzie przy domknięciu i tylko wtedy, gdy wcześniej nic nie wpłacono do terminu (zdanie drugie
    w zw. z art. 23 ust. 1 pkt 55a)."""
    termin = uslugi_zus.termin_dra(cfg, okres)
    do_terminu = _zaplacono_do_terminu(wplaty, termin)
    zaplacono = sum((kwota for kwota, _, _ in wplaty), Decimal("0"))
    domykajaca: int | None = None
    suma = Decimal("0")
    for indeks in sorted(range(len(wplaty)), key=lambda i: wplaty[i][1]):
        suma += wplaty[indeks][0]
        if suma >= nalezne:
            domykajaca = indeks
            break
    if domykajaca is None:
        if any(data > termin for _, data, _ in wplaty):
            return (
                f"wpłaty po terminie {termin:%d.%m.%Y} pokrywają {formatuj_kwote(zaplacono)} zł z należnych "
                f"{formatuj_kwote(nalezne)} zł, a kol. 15 powstaje dopiero, gdy pokryją całość (art. 22 ust. 6bb "
                "zdanie drugie w zw. z art. 23 ust. 1 pkt 55a ustawy o PIT)"
            )
        return (
            f"wpłaty do terminu {termin:%d.%m.%Y} pokrywają {formatuj_kwote(do_terminu)} zł z należnych "
            f"{formatuj_kwote(nalezne)} zł (art. 22 ust. 6bb zdanie pierwsze ustawy o PIT: składki muszą być "
            "opłacone w terminie). Ujęcie w KPiR to decyzja właściciela"
        )
    dzien = wplaty[domykajaca][1]
    w_terminie = dzien <= termin
    if not w_terminie and do_terminu > 0:
        return (
            f"do terminu {termin:%d.%m.%Y} wpłacono {formatuj_kwote(do_terminu)} zł z należnych "
            f"{formatuj_kwote(nalezne)} zł, a program nie wie, która część składek jest opłacona po terminie "
            "(art. 22 ust. 6bb zdanie drugie ustawy o PIT). Ujęcie w KPiR to decyzja właściciela"
        )
    powod = powod_po_zakonczeniu(cfg, conn, dzien)
    if powod is not None:
        return powod
    wpisy = _skladki_do_kpir(conn, listy, dzien.strftime("%Y-%m"), w_terminie=w_terminie)
    if not wpisy:
        return "nie mają składek płatnika do ujmowania w KPiR"
    zamkniete = [m for m in wpisy if zamkniecie_okresu.czy_miesiac_zamkniety(cfg, conn, m)]
    if zamkniete:
        kwoty = ", ".join(f"{m}: {formatuj_kwote(k)} zł" for m, k in wpisy.items())
        return (
            f"miesiąc {', '.join(zamkniete)} jest zamknięty, wpis trzeba ująć ręcznie (kol. 15 za {kwoty})"
        )
    opis = (
        f"Składki płatnika (DRA {okres}, wpłata {dzien:%d.%m.%Y})"
        if w_terminie
        else f"Składki płatnika (DRA {okres}, wpłata po terminie {dzien:%d.%m.%Y})"
    )
    return _Kol15Wpisy(wpisy=wpisy, dzien=dzien, opis=opis, domykajaca=domykajaca)


def _kol15_po_zatwierdzeniu(cfg: Konfiguracja, conn: sqlite3.Connection, *, okres: str) -> str | None:
    """Wpłata składek DRA `okres` zapisana przed zatwierdzeniem listy dostaje kol. 15 w tym zatwierdzeniu. Wcześniej
    zatwierdzenie nie czytało wpłat i koszt ginął po cichu. Wywołanie jest w transakcji zatwierdzenia, po jego zapisie,
    więc `naleznosc_dra` widzi już zatwierdzoną listę. Zwraca zdanie do uwag wyniku albo `None`, gdy nie ma wpłat do ujmowania.
    Brak wpisu i odmowa to zdanie, a nie odmowa zatwierdzenia: lista zostaje zatwierdzona.
    Domykająca wpłata to ta, po której suma wpłat posortowanych po dacie (a przy równych datach po id) osiąga należne."""
    # Ten sam predykat co przy wpłacie: spółka cywilna i JDG idą do KPiR, spółka z ksiegami handlowymi do dekretu.
    if ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg):
        return None
    wiersze = conn.execute(
        "SELECT id, kwota, data_wplaty, kpir_wpis_id FROM wplata WHERE rodzaj = ? AND okres = ? "
        "ORDER BY data_wplaty, id",
        (podatki_wplaty.RODZAJ_SKLADKI_ZUS_PLATNIKA, okres),
    ).fetchall()
    if not wiersze:
        return None
    ujete = [kpir for _, _, _, kpir in wiersze if kpir is not None]
    if ujete:
        return f"Wpłaty DRA {okres} są już ujęte w KPiR (wpis nr {ujete[0]}): nie ujmuję ich drugi raz."
    robocze = [
        lista.numer
        for lista in lista_plac.lista_list(conn)
        if lista.data_wyplaty.strftime("%Y-%m") == okres and lista.status == STATUS_ROBOCZY
    ]
    if robocze:
        return (
            f"Wpłaty DRA {okres} nie są jeszcze ujęte w KPiR: w miesiącu wypłaty jest lista robocza nr "
            f"{', '.join(robocze)}. Ujęcie nastąpi przy jej zatwierdzeniu albo przy jej usunięciu."
        )
    listy = _listy_dra(conn, okres)
    if not listy:
        return None
    # Należność zależy od dnia liczenia, a dzień domknięcia od należnych: liczy się na dzień ostatniej wpłaty.
    dzien_liczenia = max(date.fromisoformat(data) for _, _, data, _ in wiersze)
    try:
        nalezne = uslugi_zus.naleznosc_dra(cfg, conn, okres, dzien_liczenia).kwota
    except (NieprawidloweDaneError, KonfiguracjaError, PodatkiError) as blad:
        return f"Wpłaty DRA {okres} nie ujmuję w KPiR przy zatwierdzeniu: należności nie da się policzyć ({blad})."
    wplaty = [(Decimal(kwota), date.fromisoformat(data), kpir) for _, kwota, data, kpir in wiersze]
    decyzja = _decyzja_kol15_dra(cfg, conn, okres=okres, listy=listy, wplaty=wplaty, nalezne=nalezne)
    if isinstance(decyzja, str):
        return f"Wpłaty DRA {okres} nie są ujmowane w KPiR przy zatwierdzeniu: {decyzja}."
    kpir_id: int | None = None
    for miesiac, kol15 in decyzja.wpisy.items():
        kpir_id = kpir_model.zaksieguj_skladki_platnika_listy(
            conn,
            rok=int(miesiac[:4]),
            miesiac=miesiac,
            data_zdarzenia=decyzja.dzien,
            numer_dowodu=f"DRA {okres}",
            opis=decyzja.opis,
            kol15=kol15,
            zrodlo_id=listy[0].id,
        )
    conn.execute("UPDATE wplata SET kpir_wpis_id = ? WHERE id = ?", (kpir_id, wiersze[decyzja.domykajaca][0]))
    kwoty = ", ".join(f"{m}: {formatuj_kwote(k)} zł" for m, k in decyzja.wpisy.items())
    return f"Wpłata DRA {okres} sprzed zatwierdzenia ujmowana w KPiR przy zatwierdzeniu (kol. 15 za {kwoty})."


def _skladki_do_kpir(
    conn: sqlite3.Connection, listy: list[ListaPlac], miesiac_wplaty: str, *, w_terminie: bool
) -> dict[str, Decimal]:
    """Składki płatnika z DRA według miesiąca KPiR (kol. 15). W miesiącu należności, każda lista we własnym, stoją
    tylko składki od wynagrodzeń pracowników opłacone w terminie (art. 22 ust. 6bb ustawy o PIT). Składki od zleceń
    i zarządu oraz wszystkie opłacone po terminie są kosztem miesiąca wpłaty (art. 23 ust. 1 pkt 55a)."""
    wynik: dict[str, Decimal] = {}
    for lista in listy:
        for pozycja in lista_plac.pozycje_listy(conn, lista.id):
            umowa = kartoteka.pobierz_umowe(conn, pozycja.umowa_id)
            pracownik = umowa is not None and umowa.rodzaj == "umowa_o_prace"
            miesiac = lista.miesiac_naleznosci if w_terminie and pracownik else miesiac_wplaty
            kwota = (
                pozycja.emerytalne_platnika
                + pozycja.rentowe_platnika
                + pozycja.wypadkowe_platnika
                + pozycja.fp_fs
                + pozycja.fgsp
                + pozycja.fep
            )
            wynik[miesiac] = wynik.get(miesiac, Decimal("0")) + kwota
    return {miesiac: kwota for miesiac, kwota in sorted(wynik.items()) if kwota}


def _skladki_platnika_listy(conn: sqlite3.Connection, listy: list[ListaPlac]) -> Decimal:
    """Składki płatnika z pozycji list: E_p, R_p, W, FP+FS, FGŚP i FEP. Składek ubezpieczonego
    i zdrowotnej tu nie ma: nie są kosztem płatnika, więc nie wchodzą do kol. 15."""
    return sum(
        (
            _suma(
                lista_plac.pozycje_listy(conn, lista.id),
                lambda p: p.emerytalne_platnika
                + p.rentowe_platnika
                + p.wypadkowe_platnika
                + p.fp_fs
                + p.fgsp
                + p.fep,
            )
            for lista in listy
        ),
        Decimal("0"),
    )


def zaplac_skladki_platnika(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    okres: str,
    data_tekst: str,
    kwota_tekst: str,
    uwagi: str | None = None,
    plik: Path | None = None,
) -> WynikWplatyPlatnika:
    """Wpłata składek płatnika za DRA `okres` (miesiąc wypłaty list) na rachunek
    składkowy ZUS. Zwraca id wpłaty, id wpisu KPiR (jeśli powstał) i komunikat.

    Spółka: dekret Wn 225 / Ma 130 z dniem wpłaty, zapisany w tej samej transakcji co
    wpłata. Zobowiązanie wobec ZUS zamyka się tym zapisem; koszt składek jest już w
    dekrecie listy (Wn 404, Wn 405) w miesiącu należności. Wpłata po terminie, która
    domyka należne, odwraca nkup tej DRA (jeśli został ujęty) w dniu wpłaty
    (art. 15 ust. 4h i art. 16 ust. 1 pkt 57a ustawy o CIT). Wpłata w terminie, która domyka
    należne, zdejmuje nkup ujęty wcześniej: składki zapłacone w terminie nie są nkup.

    JDG: wpłata trafia do rejestru wpłat. Kol. 15 ze składkami płatnika powstaje:
    - w miesiącu należności, gdy wpłaty do terminu DRA pokrywają całe należne
      (art. 22 ust. 6bb ustawy o PIT, zdanie pierwsze);
    - w miesiącu wpłaty, gdy do terminu nic nie wpłacono, a wpłaty po terminie domykają
      całe należne (art. 22 ust. 6bb zdanie drugie w zw. z art. 23 ust. 1 pkt 55a: składka
      zapłacona po terminie nie jest już nieopłacona). Że koszt wchodzi w dniu zapłaty, to
      wykładnia (art. 22 ust. 5c: „w dacie ich poniesienia”), a nie dosłowne brzmienie przepisu.
    Częściowa zapłata nie daje wpisu: program nie wie, która część składek jest opłacona.

    Odmowy przed jakimkolwiek zapisem: zły okres, zła data, kwota niedodatnia, zamknięty
    miesiąc wpłaty w spółce, a w JDG także brak możliwości policzenia należnego DRA przy
    zatwierdzonych listach (program nie zgaduje należnego).

    `plik` to potwierdzenie przelewu, `uwagi` wolny tekst. Oba idą do wpłaty jak w
    `uslugi.podatki.zapisz_wplate`: kopia w rejestrze dokumentów i wiersz wpłaty wskazujący ją
    przez `dokument_id`, w tej samej transakcji co wpłata."""
    podatki_wplaty.sprawdz_okres(okres)
    data = podatki_wplaty.parsuj_date_wplaty(data_tekst)
    kwota = parsuj_kwote(kwota_tekst)
    if kwota <= 0:
        raise NieprawidloweDaneError(
            f"Kwota wpłaty musi być dodatnia, podano {kwota} zł.", kod="place.wplata"
        )
    opis = f"Wpłata składek ZUS płatnika za {okres}"
    if not ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg):
        return _z_ostrzezeniem_powtorki(
            conn,
            _zaplac_skladki_jdg(cfg, conn, kontekst=kontekst, okres=okres, data=data, kwota=kwota, uwagi=uwagi, plik=plik),
            okres=okres,
            kwota=kwota,
        )
    miesiac = data.strftime("%Y-%m")
    if zamkniecie_okresu.czy_miesiac_zamkniety(cfg, conn, miesiac):
        raise NieprawidloweDaneError(
            f"Miesiąc {miesiac} jest zamknięty: wpłata składek nie trafi do ksiąg. "
            "Odmowa bez zapisu.",
            kod="place.zamkniety_miesiac",
        )
    nieliczalne: str | None = None
    with operacja(conn, kontekst), transakcja(conn):
        dekret_id = ksiegi_dziennik.zaksieguj(
            conn,
            data_operacji=data,
            data_zaksiegowania=data,
            opis=opis,
            pozycje=[
                PozycjaDekretu(konto_numer="225", strona="Wn", kwota=kwota, opis=opis),
                PozycjaDekretu(konto_numer="130", strona="Ma", kwota=kwota, opis=opis),
            ],
        )
        wplata_id = _zapisz_wplate_skladek(
            cfg,
            conn,
            kontekst=kontekst,
            data=data,
            okres=okres,
            kwota=kwota,
            uwagi=uwagi,
            plik=plik,
            dekret_id=dekret_id,
        )
        odwrocenia, dzien_odwrocenia, uwaga_nkup = _odwroc_nkup_po_wplacie(
            cfg, conn, kontekst=kontekst, okres=okres, data=data, kwota=kwota
        )
        zdjecie_nkup = _zdejmij_nkup_zaplaconego_w_terminie(cfg, conn, okres=okres, data=data)
        # Bez nkup do sprawdzenia należności nic od nich nie zależy. Ekwiwalent sprzed poprawki program i tak
        # nazywa, bo DRA z nim nie powstanie i nikt nie wie, czy wpłata pokrywa całość.
        if not odwrocenia and uwaga_nkup is None and zdjecie_nkup is None:
            nieliczalne = _ekwiwalent_blokuje_dra(cfg, conn, okres, data)
    komunikat = f"Wpłata {kwota} zł za DRA {okres} zapisana."
    if odwrocenia and dzien_odwrocenia is not None:
        numery = ", ".join(str(odwrocenie_id) for odwrocenie_id in odwrocenia)
        komunikat += (
            f" Nkup za DRA {okres} odwrócony w dniu wpłaty {dzien_odwrocenia:%d.%m.%Y} "
            f"(korekty nr {numery}, {PODSTAWA_ODWROCENIA_NKUP})."
        )
    if zdjecie_nkup is not None:
        komunikat += f" {zdjecie_nkup}"
    if uwaga_nkup is not None:
        komunikat += f" {uwaga_nkup}"
    if nieliczalne is not None:
        komunikat += (
            f" Należności DRA za {okres} nie da się policzyć ({nieliczalne}), więc program nie wie, czy wpłata "
            "pokrywa całość."
        )
        if data > uslugi_zus.termin_dra(cfg, okres):
            komunikat += _zdanie_o_nkup_bez_naleznych(conn, okres, data)
    return _z_ostrzezeniem_powtorki(
        conn, WynikWplatyPlatnika(wplata_id, None, komunikat), okres=okres, kwota=kwota
    )


def _z_ostrzezeniem_powtorki(
    conn: sqlite3.Connection, wynik: WynikWplatyPlatnika, *, okres: str, kwota: Decimal
) -> WynikWplatyPlatnika:
    """Dopisuje do komunikatu wpłaty ostrzeżenie o tej samej wpłacie wpisanej wcześniej (np. z wyciągu), wspólne
    dla spółki i JDG. Komunikat bez powtórki wraca bez zmian."""
    ostrzezenie = uslugi_podatki.ostrzezenie_powtorki_wplaty(
        conn,
        id_wplaty=wynik.wplata_id,
        rodzaj=podatki_wplaty.RODZAJ_SKLADKI_ZUS_PLATNIKA,
        okres=okres,
        kwota=kwota,
    )
    if ostrzezenie is None:
        return wynik
    return WynikWplatyPlatnika(wynik.wplata_id, wynik.kpir_wpis_id, f"{wynik.komunikat} {ostrzezenie}")


#: Odwrócenie nkup w dniu wpłaty, która domyka należne DRA po terminie. Składka zapłacona
#: po terminie nie jest już nieopłacona (art. 16 ust. 1 pkt 57a ustawy o CIT, z zastrzeżeniem
#: art. 15 ust. 4h), więc jej koszt wchodzi w dniu zapłaty, a nkup z końca miesiąca należności
#: przestaje być potrzebny.
PODSTAWA_ODWROCENIA_NKUP = (
    "art. 15 ust. 4h i art. 16 ust. 1 pkt 57a ustawy o CIT (składki płatnika zapłacone po "
    "terminie z art. 47 u.s.u.s. nie są już nieopłacone)"
)


def _ekwiwalent_blokuje_dra(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, data: date) -> str | None:
    """Treść odmowy DRA `okres`, gdy blokuje ją ekwiwalent sprzed poprawki bez podstawy; inaczej `None`. Służy
    komunikatowi przy wpłacie bez nkup do sprawdzenia: inne braki w należnych niczego wtedy nie zmieniają, więc
    należne liczy się tylko przy takim ekwiwalencie na zatwierdzonej liście tej DRA."""
    if not lista_plac.ekwiwalenty_bez_podstawy(conn, [lista.id for lista in _listy_dra(conn, okres)]):
        return None
    try:
        uslugi_zus.kwota_dra_do_zaplaty(cfg, conn, okres, data)
    except NieprawidloweDaneError as blad:
        if blad.kod == "zus.dra_rca_ekwiwalent_sprzed_poprawki":
            return str(blad)
    return None


def _zdanie_o_nkup_bez_naleznych(conn: sqlite3.Connection, okres: str, data: date) -> str:
    """Zdanie dla wpłaty po terminie, gdy należnych nie da się policzyć: co z nkup tej DRA. Nkup już odwrócony dostaje
    wskazanie korekty, a nie drugie odwrócenie. Każdy nkup DRA (po jednym na miesiąc należności) dostaje swój numer.
    Bez ujętego nkup nie ma czego odwracać, więc zdania nie ma."""
    wiersze = conn.execute(
        "SELECT n.roznica_id, o.roznica_id FROM nkup_dra AS n "
        "LEFT JOIN odwrocenie_nkup AS o ON o.nkup_roznica_id = n.roznica_id "
        "WHERE n.dra_okres = ? ORDER BY n.roznica_id",
        (okres,),
    ).fetchall()
    korekty = [str(korekta) for _, korekta in wiersze if korekta is not None]
    nieodwrocone = [str(nkup) for nkup, korekta in wiersze if korekta is None]
    zdanie = ""
    if korekty:
        zdanie += f" Nkup za tę DRA jest już odwrócony korektą nr {', '.join(korekty)}, nie dodawaj drugiej."
    if nieodwrocone:
        zdanie += (
            f" Nkup za tę DRA jest ujęty i nieodwrócony (nr {', '.join(nieodwrocone)}): "
            f"odwróć go ręcznie w dniu wpłaty {data:%d.%m.%Y}."
        )
    return zdanie


def _odwroc_nkup_po_wplacie(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    okres: str,
    data: date,
    kwota: Decimal,
) -> tuple[list[int], date | None, str | None]:
    """Odwraca nkup DRA `okres` (każdy nieodwrócony miesiąc należności), gdy wpłaty domknęły należne po terminie.
    Datą odwrócenia jest dzień domknięcia (`_dzien_domkniecia`), a nie dzień tej wpłaty: wpłaty można wpisać w innej
    kolejności niż daty. Wpłata jest już w `wplata` (ta sama transakcja), więc suma wpłat zawiera `kwota`.
    Zwraca `(id odwróceń, dzień odwrócenia albo None, zdanie o nkup, którego nie da się sprawdzić, albo None)`.
    Kolejność sprawdzeń jak w `_zdejmij_nkup_zaplaconego_w_terminie`: nkup, należne, suma, termin."""
    termin = uslugi_zus.termin_dra(cfg, okres)
    nkupy = _nkup_dra_nieodwrocony(conn, okres)
    if not nkupy:
        return [], None, None
    numery = ", ".join(str(roznica_id) for roznica_id, _ in nkupy)
    try:
        nalezne = uslugi_zus.kwota_dra_do_zaplaty(cfg, conn, okres, data)
    except (NieprawidloweDaneError, KonfiguracjaError, PodatkiError) as blad:
        if data <= termin:
            return [], None, None
        return [], None, (
            f"Nkup nr {numery} za DRA {okres} nie został sprawdzony wobec tej wpłaty po terminie, "
            f"bo nie da się policzyć należnych: {blad} Jeśli wpłaty pokrywają całość, odwróć go ręcznie w dniu wpłaty "
            f"{data:%d.%m.%Y}."
        )
    zaplacono = sum((w for w, _, _ in _wplaty_skladek(conn, okres)), Decimal("0"))
    if not ((zaplacono - kwota) < nalezne <= zaplacono):
        return [], None, None
    if not _listy_dra(conn, okres):
        return [], None, None
    dzien = _dzien_domkniecia(_wplaty_skladek(conn, okres), nalezne)
    if dzien is None or dzien <= termin:
        return [], None, None
    odwrocenia = _zapisz_odwrocenie_nkup(conn, kontekst=kontekst, okres=okres, data=dzien)
    return odwrocenia, dzien, None


def _nkup_dra_nieodwrocony(conn: sqlite3.Connection, okres: str) -> list[tuple[int, int]]:
    """(id różnicy, id okresu obrotowego) każdego nkup DRA `okres`, który jeszcze nie jest odwrócony. Pusta lista, gdy
    nkupu nie ma albo wszystkie są odwrócone. DRA z listami za kilka miesięcy ma po jednym nkup na miesiąc należności.
    Obie funkcje wpłaty czytają nkup tak samo."""
    wiersze = conn.execute(
        "SELECT r.id, r.okres_id FROM nkup_dra AS n JOIN roznica_podatkowa AS r ON r.id = n.roznica_id "
        "WHERE n.dra_okres = ? AND NOT EXISTS "
        "(SELECT 1 FROM odwrocenie_nkup AS o WHERE o.nkup_roznica_id = r.id) ORDER BY r.id",
        (okres,),
    ).fetchall()
    return [(int(roznica_id), int(okres_id)) for roznica_id, okres_id in wiersze]


def _korekta_nkup_w_zamknietym_roku(rok: int, *, zamkniety: bool, cit8: bool) -> str:
    """Co zrobić z korektą nkup, której program nie zdejmuje: złożony CIT-8 za rok albo zamknięty okres obrotowy."""
    if cit8 and zamkniety:
        return (
            f"za {rok} rok złożono CIT-8 i okres obrotowy jest zamknięty, więc potrzebna jest korekta CIT-8 "
            f"za {rok} i korekta dochodu poza programem."
        )
    if cit8:
        return f"za {rok} rok złożono CIT-8, więc potrzebna jest korekta CIT-8 za {rok} poza programem."
    return "okres obrotowy jest zamknięty, więc korektę trzeba ująć poza programem."


def _zdejmij_nkup_zaplaconego_w_terminie(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, okres: str, data: date
) -> str | None:
    """Zdejmuje nkup DRA `okres`, gdy wpłata w terminie `data` domyka należne. Nkup ujmuje się
    dopiero po terminie i tylko przy zerowej wpłacie do terminu (`_sprawdz_warunki_nkup_dra`),
    więc wpłata w terminie wpisana później czyni go błędnym: art. 15 ust. 4h CIT liczy składki
    w miesiącu należności, gdy są opłacone w terminie. Zdjęcie to usunięcie korekty z ewidencji
    (`podatki.cit.usun_roznice`), jak przy błędnym wpisie. Gdy okres obrotowy nkup jest zamknięty albo za
    jego rok złożono CIT-8, korekta zostaje, a komunikat mówi, co zrobić (korekta CIT-8, polecenie usunięcia).
    Dotyczy każdego nieodwróconego nkup DRA (po jednym na miesiąc należności). Zwraca zdania do komunikatu albo
    `None`, gdy nkupu nie ma albo wpłaty w terminie nie domykają należnych."""
    termin = uslugi_zus.termin_dra(cfg, okres)
    if data > termin:
        return None
    nkupy = _nkup_dra_nieodwrocony(conn, okres)
    if not nkupy:
        return None
    # Należność liczy się dopiero przy ujętym nkup: bez niego nie ma czego zdejmować.
    try:
        nalezne = uslugi_zus.kwota_dra_do_zaplaty(cfg, conn, okres, data)
    except (NieprawidloweDaneError, KonfiguracjaError, PodatkiError) as blad:
        # Wpłata przechodzi bez względu na nkup: nie da się policzyć należnych, więc nie wiadomo, czy domyka.
        # Zamknięty okres albo CIT-8 za rok wyklucza ręczne zdjęcie korekty, więc zdanie mówi o korekcie poza programem.
        zdania: list[str] = []
        for roznica_id, okres_id in nkupy:
            rok, zamkniety, cit8 = _stan_okresu_nkup(conn, okres_id)
            if zamkniety or cit8:
                zdania.append(
                    f"Nkup nr {roznica_id} za DRA {okres} nie został sprawdzony wobec tej wpłaty w terminie, "
                    f"bo nie da się policzyć należnych: {blad} Jeśli wpłaty do terminu pokrywają całość, "
                    f"{_korekta_nkup_w_zamknietym_roku(rok, zamkniety=zamkniety, cit8=cit8)}"
                )
            else:
                zdania.append(
                    f"Nkup nr {roznica_id} za DRA {okres} nie został sprawdzony wobec tej wpłaty w terminie, "
                    f"bo nie da się policzyć należnych: {blad} Jeśli wpłaty do terminu pokrywają całość, usuń go ręcznie "
                    "(art. 15 ust. 4h CIT)."
                )
        return " ".join(zdania)
    if _zaplacono_do_terminu(_wplaty_skladek(conn, okres), termin) < nalezne:
        return None
    zdania = []
    for roznica_id, okres_id in nkupy:
        rok, zamkniety, cit8 = _stan_okresu_nkup(conn, okres_id)
        if zamkniety or cit8:
            # Złożony CIT-8 za rok to zamknięcie: korekta jest już w zeznaniu, więc program jej nie zdejmuje.
            zdania.append(_zdanie_zostajacego_nkup(roznica_id, okres, rok, zamkniety=zamkniety, cit8=cit8))
        else:
            podatki_cit.usun_roznice(conn, roznica_id)
            zdania.append(
                f"Nkup nr {roznica_id} za DRA {okres} usunięty: składki zapłacone w terminie "
                f"{termin:%d.%m.%Y} nie są nkup (art. 15 ust. 4h CIT)."
            )
    return " ".join(zdania)


def _stan_okresu_nkup(conn: sqlite3.Connection, okres_id: int) -> tuple[int, bool, bool]:
    """Rok okresu obrotowego nkup, czy ten okres jest zamknięty i czy za ten rok złożono CIT-8."""
    okres_obrotowy = ksiegi_model.okres_po_id(conn, okres_id)
    rok = okres_obrotowy.data_od.year
    zamkniety = ksiegi_zamkniecie.pieczec(conn, okres_id) is not None
    cit8 = zlozenia_model.zlozono_warunkiem(conn, zlozenia_model.WARUNEK_CIT8, str(rok))
    return rok, zamkniety, cit8


def _zdanie_zostajacego_nkup(roznica_id: int, okres: str, rok: int, *, zamkniety: bool, cit8: bool) -> str:
    """Nkup, którego program nie zdejmuje po wpłacie w terminie: zdanie, co zrobić przy zamkniętym okresie albo CIT-8."""
    if cit8 and not zamkniety:
        return (
            f"Nkup nr {roznica_id} za DRA {okres} zostaje w CIT: składki zapłacono w terminie, a za {rok} rok "
            f"złożono CIT-8, więc korekta weszła do zeznania. Potrzebna jest korekta CIT-8 za {rok} poza programem. "
            f"Po jej złożeniu wpis usuwa polecenie `cit roznica usun --id {roznica_id}`."
        )
    if cit8:
        return (
            f"Nkup nr {roznica_id} za DRA {okres} zostaje w CIT: składki zapłacono w terminie, a za {rok} rok "
            "złożono CIT-8 i okres obrotowy jest zamknięty. Potrzebna jest korekta CIT-8 za "
            f"{rok} i korekta dochodu poza programem; wpis zostaje, bo zamknięty okres go nie puszcza."
        )
    return (
        f"Nkup nr {roznica_id} za DRA {okres} zostaje w CIT: jego okres obrotowy jest zamknięty, "
        "a składki zapłacono w terminie. Korektę trzeba usunąć poza programem."
    )


def _zapisz_odwrocenie_nkup(
    conn: sqlite3.Connection, *, kontekst: Kontekst, okres: str, data: date
) -> list[int]:
    """Odwrócenie każdego nieodwróconego nkup DRA `okres` w dniu `data`. Pusta lista, gdy nkupu nie ma albo wszystkie
    są już odwrócone. Każde odwrócenie nosi miesiąc i rok swojego nkup, czyli z jego daty ujęcia, nie z listy."""
    nieodwrocone = _nkup_dra_nieodwrocony(conn, okres)
    if not nieodwrocone:
        return []
    okres_obrotowy = ksiegi_model.okres_dla_daty(conn, data)
    if okres_obrotowy is None:
        raise NieprawidloweDaneError(
            f"Nie ma okresu obrotowego obejmującego {data:%d.%m.%Y}: odwrócenie nkup nie ma "
            "gdzie wejść.",
            kod="place.nkup",
        )
    odwrocenia: list[int] = []
    for nkup_id, _ in nieodwrocone:
        kwota_grosze, data_ujecia = conn.execute(
            "SELECT kwota_grosze, data_ujecia FROM roznica_podatkowa WHERE id = ?", (nkup_id,)
        ).fetchone()
        miesiac = str(data_ujecia)[:7]
        rok_nkup = int(miesiac[:4])
        odwrocenie_id = uslugi_cit.zapisz_roznice(
            conn,
            kontekst=kontekst,
            okres_id=okres_obrotowy.id,
            data_ujecia=data,
            rodzaj="koszt_podatkowy_spoza_ksiag",
            kwota=Decimal(kwota_grosze) / 100,
            opis=f"odwrócenie nkup: składki płatnika za {miesiac} (DRA {okres}) zapłacone {data:%d.%m.%Y}",
            podstawa_prawna=PODSTAWA_ODWROCENIA_NKUP,
            # Składki za miesiąc należności były ujęte w księgach w tym roku; zapłacone w późniejszym roku to koszt lat
            # ubiegłych (K_6). Rok podaje się tylko wcześniejszy niż początek okresu, jak przy zwykłej korekcie.
            rok_ujecia_w_ksiegach=rok_nkup if rok_nkup < okres_obrotowy.data_od.year else None,
        )
        conn.execute(
            "INSERT INTO odwrocenie_nkup (roznica_id, nkup_roznica_id) VALUES (?, ?)",
            (odwrocenie_id, nkup_id),
        )
        odwrocenia.append(odwrocenie_id)
    return odwrocenia


def _dzien_domkniecia(wplaty: list[tuple[Decimal, date, int | None]], nalezne: Decimal) -> date | None:
    """Pierwsza data, przy której suma wpłat posortowanych po dacie domyka `nalezne`; `None`, gdy cała suma go nie domyka.
    Kolejność wpisywania wpłat nie ma znaczenia: liczy się dzień, w którym składki się domknęły."""
    suma = Decimal("0")
    for kwota, data, _ in sorted(wplaty, key=lambda w: w[1]):
        suma += kwota
        if suma >= nalezne:
            return data
    return None


def _odwroc_nkup_w_dniu_domkniecia(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, okres: str, nalezne: Decimal
) -> list[int]:
    """Nkup ujęty, gdy składki DRA już się domknęły po terminie: odwraca się od razu, w dniu domknięcia, w tej samej
    transakcji co nkup (art. 15 ust. 4h i art. 16 ust. 1 pkt 57a CIT). Gdy składki jeszcze się nie domknęły, odwraca je
    dopiero wpłata (`_odwroc_nkup_po_wplacie`). Wpłaty w terminie nie dają odwrócenia. Zwraca id odwróceń."""
    termin = uslugi_zus.termin_dra(cfg, okres)
    dzien = _dzien_domkniecia(_wplaty_skladek(conn, okres), nalezne)
    if dzien is None or dzien <= termin:
        return []
    return _zapisz_odwrocenie_nkup(conn, kontekst=kontekst, okres=okres, data=dzien)


def _zapisz_wplate_skladek(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    data: date,
    okres: str,
    kwota: Decimal,
    uwagi: str | None,
    plik: Path | None,
    dekret_id: int | None = None,
    kpir_wpis_id: int | None = None,
) -> int:
    """Wiersz wpłaty składek płatnika. Potwierdzenie przelewu (`plik`) idzie jak w
    `uslugi.podatki.zapisz_wplate`: kopia trafia do rejestru dokumentów, a wiersz wpłaty
    wskazuje ją przez `dokument_id`. Wołający ma otwartą transakcję, więc kopia i wiersz
    powstają razem albo wcale."""
    dokument_id: int | None = None
    ponownie_uzyty = False
    if plik is not None:
        kopia = uslugi_dokumenty.kopia_dla_wpisu(
            cfg, conn, plik, kontekst=kontekst, data_dokumentu=data.isoformat()
        )
        dokument_id = kopia.dokument_id
        ponownie_uzyty = kopia.ponownie_uzyty
    # Ta sama funkcja co `podatki wplata dodaj` i ekran wpłat: wiersz, wpis `wplata_zapisana`
    # i wiązanie kopii w jednej transakcji wołającego.
    return uslugi_podatki.zapisz_wiersz_wplaty(
        conn,
        kontekst=kontekst,
        rodzaj=podatki_wplaty.RODZAJ_SKLADKI_ZUS_PLATNIKA,
        data_wplaty=data,
        okres=okres,
        kwota=kwota,
        uwagi=uwagi,
        dokument_id=dokument_id,
        ponownie_uzyty=ponownie_uzyty,
        dekret_id=dekret_id,
        kpir_wpis_id=kpir_wpis_id,
    )


def _zapisz_wplate_bez_wpisu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    kontekst: Kontekst,
    *,
    okres: str,
    data: date,
    kwota: Decimal,
    uwagi: str | None,
    plik: Path | None,
    przyczyna: str,
) -> WynikWplatyPlatnika:
    """Wpłata w rejestrze bez wpisu KPiR; `przyczyna` mówi, czemu kol. 15 nie powstaje."""
    with operacja(conn, kontekst), transakcja(conn):
        wplata_id = _zapisz_wplate_skladek(
            cfg, conn, kontekst=kontekst, data=data, okres=okres, kwota=kwota, uwagi=uwagi, plik=plik
        )
    return WynikWplatyPlatnika(
        wplata_id,
        None,
        f"Wpłata {kwota} zł za DRA {okres} zapisana w rejestrze wpłat. Wpis KPiR kol. 15 "
        f"nie powstaje: {przyczyna}.",
    )


def _zaplac_skladki_jdg(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    okres: str,
    data: date,
    kwota: Decimal,
    uwagi: str | None,
    plik: Path | None,
) -> WynikWplatyPlatnika:
    with operacja(conn, kontekst), transakcja(conn):
        listy = _listy_dra(conn, okres)
        if not listy:
            with operacja(conn, kontekst), transakcja(conn):
                wplata_id = _zapisz_wplate_skladek(
                    cfg, conn, kontekst=kontekst, data=data, okres=okres, kwota=kwota, uwagi=uwagi, plik=plik
                )
            return WynikWplatyPlatnika(
                wplata_id,
                None,
                f"Wpłata {kwota} zł za DRA {okres} zapisana. Brak zatwierdzonej listy z wypłatą "
                "w tym miesiącu: nie ma składek płatnika do ujęcia w KPiR.",
            )

        # Kol. 15 za DRA już stoi w KPiR: wpłata dopisuje tylko siebie. Sprawdzenie idzie przed liczeniem należności,
        # bo wtedy ekwiwalent sprzed poprawki nie oznacza braku wpisu, tylko wpis już zrobiony.
        wplaty = _wplaty_skladek(conn, okres)
        if any(kpir is not None for _, _, kpir in wplaty):
            with operacja(conn, kontekst), transakcja(conn):
                wplata_id = _zapisz_wplate_skladek(
                    cfg, conn, kontekst=kontekst, data=data, okres=okres, kwota=kwota, uwagi=uwagi, plik=plik
                )
            return WynikWplatyPlatnika(
                wplata_id, None, _komunikat_wplaty_przy_zaksiegowanej_kol15(conn, listy, okres, kwota)
            )
        try:
            naleznosc = uslugi_zus.naleznosc_dra(cfg, conn, okres, data)
        except NieprawidloweDaneError as blad:
            if blad.kod != "zus.dra_rca_ekwiwalent_sprzed_poprawki":
                raise
            # Wpłata to fakt z banku: zapisujemy ją nawet wtedy, gdy DRA nie da się zestawić z ekwiwalentem sprzed
            # poprawki bez podstawy. Bez należności program nie wie, czy wpłata pokrywa całość, więc kol. 15 nie idzie.
            # Pozostałe odmowy nadal zatrzymują zapis wpłaty, jak dotąd.
            return _zapisz_wplate_bez_wpisu(
                cfg,
                conn,
                kontekst,
                uwagi=uwagi,
                plik=plik,
                okres=okres,
                data=data,
                kwota=kwota,
                przyczyna=(
                    f"należności DRA za {okres} nie da się policzyć ({blad}), więc program nie wie, czy wpłata pokrywa "
                    "całość. Ujęcie w KPiR to decyzja właściciela, po zestawieniu DRA"
                ),
            )
        wynik = _zaplac_skladki_jdg_z_listami(
            cfg, conn, kontekst=kontekst, okres=okres, data=data, kwota=kwota, uwagi=uwagi, plik=plik,
            listy=listy, wplaty=wplaty, nalezne=naleznosc.kwota,
        )
        # Dopłata roczna (ryczałt bez rocznego rozliczenia) nie wchodzi do należności: komunikat wpisuje to jawnie.
        if not naleznosc.uwaga:
            return wynik
        return dataclasses.replace(wynik, komunikat=f"{wynik.komunikat} {naleznosc.uwaga}")


def _zaplac_skladki_jdg_z_listami(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    okres: str,
    data: date,
    kwota: Decimal,
    uwagi: str | None,
    plik: Path | None,
    listy: list[ListaPlac],
    wplaty: list[tuple[Decimal, date, int | None]],
    nalezne: Decimal,
) -> WynikWplatyPlatnika:
    """Zapis wpłaty płatnika-JDG przy zatwierdzonych listach bez wpisu kol. 15. `nalezne` to należność miesięczna
    z `naleznosc_dra`, `wplaty` to wcześniejsze wpłaty za ten okres."""
    decyzja = _decyzja_kol15_dra(
        cfg, conn, okres=okres, listy=listy, wplaty=[*wplaty, (kwota, data, None)], nalezne=nalezne
    )
    if isinstance(decyzja, str):
        return _zapisz_wplate_bez_wpisu(
            cfg, conn, kontekst, uwagi=uwagi, plik=plik, okres=okres, data=data, kwota=kwota, przyczyna=decyzja
        )
    wpisy = decyzja.wpisy
    data_zdarzenia = decyzja.dzien
    opis = decyzja.opis
    termin = uslugi_zus.termin_dra(cfg, okres)
    kwoty_wpisow = ", ".join(f"{m}: {formatuj_kwote(k)} zł" for m, k in wpisy.items())
    kpir_id: int | None = None
    with operacja(conn, kontekst), transakcja(conn):
        # Wpłata wskazuje ostatni z wpisów: wpłaty z kol. 15 się nie usuwa, więc jedno wiązanie wystarcza.
        for miesiac_wpisu, kol15 in wpisy.items():
            kpir_id = kpir_model.zaksieguj_skladki_platnika_listy(
                conn,
                rok=int(miesiac_wpisu[:4]),
                miesiac=miesiac_wpisu,
                data_zdarzenia=data_zdarzenia,
                numer_dowodu=f"DRA {okres}",
                opis=opis,
                kol15=kol15,
                zrodlo_id=listy[0].id,
            )
        wplata_id = _zapisz_wplate_skladek(
            cfg,
            conn,
            kontekst=kontekst,
            data=data,
            okres=okres,
            kwota=kwota,
            uwagi=uwagi,
            plik=plik,
            kpir_wpis_id=kpir_id,
        )
    if data <= termin:
        komunikat = (
            f"Wpłata {kwota} zł za DRA {okres} zapisana. Wpis KPiR kol. 15 za {kwoty_wpisow} "
            "(składki płatnika)."
        )
    else:
        komunikat = (
            f"Wpłata {kwota} zł za DRA {okres} zapisana po terminie {termin:%d.%m.%Y}. Wpis "
            f"KPiR kol. 15 w miesiącu wpłaty {kwoty_wpisow} (składki płatnika), art. 22 ust. 6bb zdanie drugie w zw. z art. 23 ust. 1 pkt 55a "
            "ustawy o PIT."
        )
    return WynikWplatyPlatnika(wplata_id, kpir_id, komunikat)


def _zaksiegowana_kol15_dra(conn: sqlite3.Connection, okres: str) -> Decimal:
    """Suma kol. 15 już zaksięgowana za składki płatnika DRA `okres`: wpisy z numerem dowodu „DRA <okres>”,
    po jednym na miesiąc (`kpir.model.zaksieguj_skladki_platnika_listy`). Wpisy DRA bez składek mają kol. 15 równe 0."""
    return sum(
        (
            Decimal(str(kol15))
            for (kol15,) in conn.execute(
                "SELECT kol15_pozostale_wydatki FROM kpir_wpis WHERE kol4_nr_dowodu = ?", (f"DRA {okres}",)
            )
        ),
        Decimal("0"),
    )


def _komunikat_wplaty_przy_zaksiegowanej_kol15(
    conn: sqlite3.Connection, listy: list[ListaPlac], okres: str, kwota: Decimal
) -> str:
    """Kol. 15 za DRA już stoi w KPiR, więc wpłata nie dopisuje drugiego wpisu. Składki z list zatwierdzonych
    później nie wchodzą wtedy do KPiR: komunikat podaje sumę zaksięgowaną, sumę z list i różnicę, żeby nie zgubić kosztu."""
    zaksiegowano = _zaksiegowana_kol15_dra(conn, okres)
    skladki = _skladki_platnika_listy(conn, listy)
    poczatek = (
        f"Wpłata {kwota} zł za DRA {okres} zapisana. Kol. 15 za ten okres już jest w KPiR "
        f"({formatuj_kwote(zaksiegowano)} zł)"
    )
    if skladki == zaksiegowano:
        return poczatek + ", drugi wpis nie powstaje, a zgadza się z zatwierdzonymi listami."
    if skladki > zaksiegowano:
        return (
            poczatek + f", a składki z zatwierdzonych list tego DRA wynoszą {formatuj_kwote(skladki)} zł. "
            f"Różnica {formatuj_kwote(skladki - zaksiegowano)} zł nie jest w KPiR: program jej nie dopisuje, "
            "trzeba ją ująć w kol. 15 ręcznie."
        )
    return (
        poczatek + f", a składki z zatwierdzonych list tego DRA wynoszą {formatuj_kwote(skladki)} zł. "
        f"KPiR ma o {formatuj_kwote(zaksiegowano - skladki)} zł więcej niż listy: sprawdź wpis kol. 15."
    )


def _sprawdz_warunki_nkup_dra(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, okres: str, dzisiaj: date
) -> tuple[list[ListaPlac], date, Decimal]:
    """Warunki nkup składek płatnika za DRA `okres`. JEDNO miejsce: ręczny nkup
    (`dodaj_nkup_reczny`) i automat (`ujmij_nkup_skladek_spolki`) wołają tę funkcję,
    więc warunki nie mogą rozjechać się w dwóch kopiach.

    Odmowy przed jakimkolwiek zapisem, bez wiersza: JDG (nkup dotyczy spółki), brak
    zatwierdzonej listy z wypłatą w `okres`, termin DRA jeszcze nie minął, składki zapłacone
    w terminie w całości, częściowa zapłata do terminu (program nie wie, która część składek
    nie została opłacona). Ponowne ujęcie sprawdza zapis (`_sprawdz_nkup_nieujety`) w jego transakcji.
    Zwraca zatwierdzone listy DRA, termin i należne DRA."""
    if not ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg):
        raise NieprawidloweDaneError(
            "nkup składek dotyczy spółki (CIT). JDG rozlicza się w PIT, więc ten wpis nie powstaje.",
            kod="place.nkup",
        )
    listy = _listy_dra(conn, okres)
    if not listy:
        raise NieprawidloweDaneError(
            f"Brak zatwierdzonej listy z wypłatą w {okres}: nie ma składek płatnika do ujęcia.",
            kod="place.nkup",
        )
    termin = uslugi_zus.termin_dra(cfg, okres)
    if dzisiaj <= termin:
        raise NieprawidloweDaneError(
            f"Termin DRA za {okres} to {termin:%d.%m.%Y}, jeszcze nie minął: nkup ujmuje się "
            "po terminie.",
            kod="place.nkup",
        )
    nalezne = uslugi_zus.kwota_dra_do_zaplaty(cfg, conn, okres, dzisiaj)
    wplaty = _wplaty_skladek(conn, okres)
    do_terminu = _zaplacono_do_terminu(wplaty, termin)
    if do_terminu >= nalezne:
        raise NieprawidloweDaneError(
            f"Składki za {okres} opłacone w terminie {termin:%d.%m.%Y}: nic do ujęcia.",
            kod="place.nkup",
        )
    if do_terminu > 0:
        raise NieprawidloweDaneError(
            f"Do terminu {termin:%d.%m.%Y} wpłacono {formatuj_kwote(do_terminu)} zł z należnych "
            f"{formatuj_kwote(nalezne)} zł. Program nie wie, która część składek nie została "
            "opłacona, więc nkup odmówiony. Decyzja właściciela.",
            kod="place.nkup",
        )
    return listy, termin, nalezne


def ujmij_nkup_skladek_spolki(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    okres: str,
    dzisiaj: date,
) -> tuple[int, ...]:
    """Różnice podatkowe nkup spółki za składki płatnika z DRA `okres`, których nie
    opłacono w terminie. Kwota: składki płatnika z list (E_p, R_p, W, FP+FS, FGŚP).
    Ujmuje się w dniu ostatnim miesiąca należności, w okresie obrotowym tego dnia
    (`PODSTAWA_NKUP_SKLADEK`). Warunki i odmowy: `_sprawdz_warunki_nkup_dra`.

    Różnica i wiązanie `nkup_dra` idą w JEDNEJ transakcji: błąd przy wiązaniu nie zostawia
    różnicy bez DRA, którą odwrócenie po wpłacie by nie znalazło. Zwraca id różnic: jedna na miesiąc
    należności, w kolejności miesięcy."""
    # Odczyty decydujące o nkup (warunki, listy, plan) są w tej samej transakcji co zapis: `transakcja` otwiera
    # BEGIN IMMEDIATE, więc równoległa wpłata nie zmieni należnych między odczytem a zapisem.
    with transakcja(conn):
        listy, termin, nalezne = _sprawdz_warunki_nkup_dra(cfg, conn, okres=okres, dzisiaj=dzisiaj)
        return _ujmij_nkup_skladek(
            cfg,
            conn,
            kontekst=kontekst,
            okres=okres,
            plan=_plan_nkupu_dra(conn, listy),
            termin=termin,
            nalezne=nalezne,
            tylko_brakujace=False,
        )


def _okres_nkup_listy(conn: sqlite3.Connection, listy: list[ListaPlac]) -> tuple[ksiegi_model.OkresObrotowy, date]:
    """Okres obrotowy, do którego trafia nkup za listy DRA, i dzień ujęcia: ostatni dzień miesiąca należności
    (`PODSTAWA_NKUP_SKLADEK`). Brak okresu obejmującego ten dzień to odmowa, bo nkup nie ma gdzie wejść.
    Zamknięty okres też: nie przyjmie różnicy (wyzwalacz z 0037 przerwałby zapis surowym błędem bazy)."""
    _, ostatni = kartoteka.granice_miesiaca(listy[0].miesiac_naleznosci)
    okres_obrotowy = ksiegi_model.okres_dla_daty(conn, ostatni)
    if okres_obrotowy is None:
        raise NieprawidloweDaneError(
            f"Nie ma okresu obrotowego obejmującego {ostatni:%d.%m.%Y}: nkup nie ma gdzie wejść.",
            kod="place.nkup",
        )
    if ksiegi_zamkniecie.pieczec(conn, okres_obrotowy.id) is not None:
        raise NieprawidloweDaneError(
            f"Okres obrotowy „{okres_obrotowy.nazwa}” jest zamknięty. Korektę za ten okres trzeba ująć poza programem.",
            kod="place.nkup",
        )
    return okres_obrotowy, ostatni


def _ujmij_nkup_skladek(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    okres: str,
    plan: list[_NkupMiesiaca],
    termin: date,
    nalezne: Decimal,
    tylko_brakujace: bool,
) -> tuple[int, ...]:
    """Różnice nkup i wiązanie `nkup_dra` w JEDNEJ transakcji: po jednej różnicy na miesiąc należności z planu.
    Wspólne dla automatu i przywrócenia po usunięciu wpłaty w terminie. Warunki sprawdza wołający
    (`_sprawdz_warunki_nkup_dra`). `tylko_brakujace` to przywrócenie: ponowne ujmowanie miesięcy, które już mają nkup,
    to odmowa. Bez tej flagi (automat) odmawia każdy nkup za tę DRA. Zwraca id różnic w kolejności miesięcy."""
    if not plan:
        raise NieprawidloweDaneError(
            f"Listy DRA za {okres} nie mają składek płatnika do ujmowania: same powołania z samą składką "
            "zdrowotną nie tworzą nkup. Nkup nie ma czego ujmować.",
            kod="place.nkup",
        )
    ids: list[int] = []
    with transakcja(conn):
        if tylko_brakujace:
            ujete = _miesiace_ujetych_nkup(conn, okres)
            for nkup in plan:
                if nkup.miesiac in ujete:
                    raise NieprawidloweDaneError(
                        f"nkup za {nkup.miesiac} (DRA {okres}) jest już ujęty. Ponowne ujęcie to odmowa, nie duplikat.",
                        kod="place.nkup",
                    )
        else:
            _sprawdz_nkup_nieujety(conn, okres)
        for nkup in plan:
            opis = f"nkup: składki płatnika za {nkup.miesiac} (DRA {okres}) nieopłacone w terminie {termin:%d.%m.%Y}"
            roznica_id = uslugi_cit.zapisz_roznice(
                conn,
                kontekst=kontekst,
                okres_id=nkup.okres.id,
                data_ujecia=nkup.dzien,
                rodzaj="nkup",
                kwota=nkup.kwota,
                opis=opis,
                podstawa_prawna=PODSTAWA_NKUP_SKLADEK,
            )
            conn.execute("INSERT INTO nkup_dra (roznica_id, dra_okres) VALUES (?, ?)", (roznica_id, okres))
            ids.append(roznica_id)
        _odwroc_nkup_w_dniu_domkniecia(cfg, conn, kontekst=kontekst, okres=okres, nalezne=nalezne)
    return tuple(ids)


@dataclass(frozen=True)
class _NkupMiesiaca:
    """Nkup za jeden miesiąc należności listy DRA: składki płatnika tego miesiąca i dzień ujęcia w jego okresie."""

    miesiac: str
    okres: ksiegi_model.OkresObrotowy
    dzien: date
    kwota: Decimal


def _plan_nkupu_dra(
    conn: sqlite3.Connection, listy: list[ListaPlac], *, pomijane: frozenset[str] = frozenset()
) -> list[_NkupMiesiaca]:
    """Nkup DRA rozbity na miesiące należności, rosnąco. Miesiąc bez składek płatnika (same powołania
    z samą składką zdrowotną) nie ma nkup: jego składki są zerem, a zerowej różnicy nie zapisuje się. `pomijane`
    to miesiące, które już mają nkup; ich okres nie jest sprawdzany. Okres zamknięty albo bez okresu przy
    miesiącu wchodzącym do planu to odmowa, zanim cokolwiek się zapisze."""
    grupy: dict[str, list[ListaPlac]] = {}
    for lista in listy:
        if lista.miesiac_naleznosci not in pomijane:
            grupy.setdefault(lista.miesiac_naleznosci, []).append(lista)
    plan: list[_NkupMiesiaca] = []
    for miesiac in sorted(grupy):
        grupa = grupy[miesiac]
        kwota = _skladki_platnika_listy(conn, grupa)
        if kwota == 0:
            continue
        okres_obrotowy, dzien = _okres_nkup_listy(conn, grupa)
        plan.append(_NkupMiesiaca(miesiac, okres_obrotowy, dzien, kwota))
    return plan


def _miesiace_ujetych_nkup(conn: sqlite3.Connection, okres: str) -> frozenset[str]:
    """Miesiące należności, za które nkup DRA `okres` już jest ujęty. Dzień ujmowania to ostatni dzień miesiąca
    należności, więc `substr(data_ujecia, 1, 7)` to ten sam miesiąc."""
    wiersze = conn.execute(
        "SELECT DISTINCT substr(r.data_ujecia, 1, 7) FROM nkup_dra AS n "
        "JOIN roznica_podatkowa AS r ON r.id = n.roznica_id WHERE n.dra_okres = ?",
        (okres,),
    ).fetchall()
    return frozenset(str(miesiac) for (miesiac,) in wiersze)


def _sprawdz_nkup_nieujety(conn: sqlite3.Connection, okres: str) -> None:
    """Ponowne ujęcie nkup za tę DRA to odmowa, nie duplikat. Wołający ma transakcję zapisu, więc sprawdzenie i wpis
    nie przeplatają się z drugim zapisem."""
    if conn.execute("SELECT COUNT(*) FROM nkup_dra WHERE dra_okres = ?", (okres,)).fetchone()[0]:
        raise NieprawidloweDaneError(
            f"nkup za DRA {okres} jest już ujęty. Ponowne ujęcie to odmowa, nie duplikat.",
            kod="place.nkup",
        )


def przywroc_nkup_po_usunieciu_wplaty(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    wplata: podatki_wplaty.Wplata,
    dzisiaj: date,
) -> str | None:
    """Przywraca nkup DRA, który zdjęła wpłata w terminie `wplata`, gdy po jej usunięciu składki nie są
    opłacone w terminie (art. 15 ust. 4h CIT). Wołane w transakcji usunięcia wpłaty, po jej skasowaniu. Kwota
    i okres jak przy pierwszym ujęciu: te same listy i ta sama data ujęcia. Gdy warunki nie są spełnione, nic się
    nie zapisuje, a zdanie mówi, co zrobić. Okres obrotowy zamknięty: nkup nie wchodzi, a zdanie mówi o korekcie
    poza programem. Złożony CIT-8 za rok przy otwartym okresie: nkup wchodzi, a zdanie mówi o korekcie CIT-8.
    Zwraca zdanie do komunikatu albo `None`, gdy nie ma czego przywracać."""
    if wplata.rodzaj != podatki_wplaty.RODZAJ_SKLADKI_ZUS_PLATNIKA or not ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg):
        return None
    okres = wplata.okres
    termin = uslugi_zus.termin_dra(cfg, okres)
    # Nkup ujmuje się dopiero po terminie, więc do terminu nie ma czego przywracać ani o czym mówić.
    if wplata.data_wplaty > termin or dzisiaj <= termin:
        return None
    listy = _listy_dra(conn, okres)
    if not listy:
        return None
    try:
        nalezne = uslugi_zus.kwota_dra_do_zaplaty(cfg, conn, okres, dzisiaj)
    except (NieprawidloweDaneError, KonfiguracjaError, PodatkiError) as blad:
        return f"Nkup za DRA {okres} nie został ujęty: nie da się policzyć należnych ({blad})."
    if _zaplacono_do_terminu(_wplaty_skladek(conn, okres), termin) >= nalezne:
        return None
    try:
        listy, termin, nalezne = _sprawdz_warunki_nkup_dra(cfg, conn, okres=okres, dzisiaj=dzisiaj)
        # Miesiące z nkup zostają jak są; dopisuje się tylko brakujące (np. po usunięciu wpłaty, która zdjęła
        # nkup tylko z części miesięcy).
        plan = _plan_nkupu_dra(conn, listy, pomijane=_miesiace_ujetych_nkup(conn, okres))
    except NieprawidloweDaneError as blad:
        return f"Nkup za DRA {okres} nie został ujęty: {blad}"
    if not plan:
        return None
    kwota = sum((nkup.kwota for nkup in plan), Decimal("0"))
    cit8_lata = sorted(
        {
            nkup.okres.data_od.year
            for nkup in plan
            if zlozenia_model.zlozono_warunkiem(conn, zlozenia_model.WARUNEK_CIT8, str(nkup.okres.data_od.year))
        }
    )
    try:
        with transakcja(conn):
            roznice_ids = _ujmij_nkup_skladek(
                cfg,
                conn,
                kontekst=kontekst,
                okres=okres,
                plan=plan,
                termin=termin,
                nalezne=nalezne,
                tylko_brakujace=True,
            )
    except NieprawidloweDaneError as blad:
        return f"Nkup za DRA {okres} nie został ujęty: {blad}"
    numery = ", ".join(str(roznica_id) for roznica_id in roznice_ids)
    zdanie = (
        f"Nkup nr {numery} za DRA {okres} ujęty po usunięciu wpłaty #{wplata.id}: składki "
        f"{formatuj_kwote(kwota)} zł nie są opłacone w terminie {termin:%d.%m.%Y}."
    )
    for rok in cit8_lata:
        zdanie += f" Za {rok} złożono CIT-8, więc potrzebna jest korekta CIT-8 za {rok} poza programem."
    return zdanie


def dodaj_nkup_reczny(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    okres_obrotowy_id: int,
    data_ujecia: date,
    kwota: Decimal,
    opis: str,
    podstawa_prawna: str,
    dra: str | None,
    dzisiaj: date,
    dekret_id: int | None = None,
) -> int:
    """Ręczna korekta nkup spółki (`cit roznica dodaj --rodzaj nkup --dra RRRR-MM`).

    Warunki DRA te same co w automacie (`_sprawdz_warunki_nkup_dra`), więc ręczny nkup nie
    zostanie ujęty za DRA, której składki zapłacono w terminie. Odwrócenie nkup po wpłacie
    znajduje nkup po identyfikatorze DRA w `nkup_dra`, więc wiązanie jest częścią zapisu:
    wiersz różnicy i wiersz `nkup_dra` powstają w jednej transakcji. Data ujęcia musi leżeć
    w podanym okresie obrotowym, bo `zapisz_roznice` tego nie sprawdza. Zwraca id różnicy."""
    if dra is None:
        raise NieprawidloweDaneError(
            "Nkup wymaga okresu DRA (--dra RRRR-MM). Bez niego program nie wie, za które "
            "składki płatnika ma odwrócić nkup po wpłacie.",
            kod="place.nkup",
        )
    if not re.fullmatch(r"\d{4}-\d{2}", dra) or not 1 <= int(dra[5:]) <= 12:
        raise NieprawidloweDaneError(
            f"Okres DRA „{dra}” ma postać RRRR-MM, na przykład 2026-12.", kod="place.nkup"
        )
    _, _, nalezne = _sprawdz_warunki_nkup_dra(cfg, conn, okres=dra, dzisiaj=dzisiaj)
    okres = ksiegi_model.okres_po_id(conn, okres_obrotowy_id)
    if not okres.data_od <= data_ujecia <= okres.data_do:
        raise NieprawidloweDaneError(
            f"Data ujęcia {data_ujecia:%d.%m.%Y} nie leży w okresie obrotowym „{okres.nazwa}” "
            f"({okres.data_od:%d.%m.%Y}–{okres.data_do:%d.%m.%Y}): nkup nie ma tam gdzie wejść.",
            kod="place.nkup",
        )
    with transakcja(conn):
        _sprawdz_nkup_nieujety(conn, dra)
        roznica_id = uslugi_cit.zapisz_roznice(
            conn,
            kontekst=kontekst,
            okres_id=okres_obrotowy_id,
            data_ujecia=data_ujecia,
            rodzaj="nkup",
            kwota=kwota,
            opis=opis,
            podstawa_prawna=podstawa_prawna,
            dekret_id=dekret_id,
        )
        conn.execute(
            "INSERT INTO nkup_dra (roznica_id, dra_okres) VALUES (?, ?)", (roznica_id, dra)
        )
        _odwroc_nkup_w_dniu_domkniecia(cfg, conn, kontekst=kontekst, okres=dra, nalezne=nalezne)
    return roznica_id


def odczytaj_liste_plac(conn: sqlite3.Connection, lista_id: int) -> ListaPlac | None:
    return lista_plac.odczytaj_liste(conn, lista_id)


def lista_list_plac(conn: sqlite3.Connection) -> list[ListaPlac]:
    return lista_plac.lista_list(conn)


def pozycje_listy_plac(conn: sqlite3.Connection, lista_id: int) -> list[PozycjaListy]:
    return lista_plac.pozycje_listy(conn, lista_id)


def _cala_zlotowka(kwota: Decimal, pole: str, rok: int) -> int:
    """Zaliczka w PIT-4R jest w pełnych złotych (schemat `TKwotaCNieujemna`). Ułamek
    oznaczałby, że `place.obliczenia` nie zaokrąglił zaliczki, więc to odmowa, nie obcięcie."""
    if kwota != kwota.to_integral_value():
        raise NieprawidloweDaneError(
            f"Zaliczka {kwota} ({pole}, {rok} r.) nie jest w pełnych złotych; PIT-4R przyjmuje "
            "tylko pełne złote.",
            kod="place.pit4r",
        )
    return int(kwota)


def _wynagrodzenie_platnika(pobrany_podatek: Decimal, stawka: Decimal) -> int:
    """Wynagrodzenie z art. 28 § 1 Ordynacji podatkowej: stawka z rejestru razy pobrany podatek
    miesiąca, zaokrąglony do pełnych złotych (art. 63 § 1: końcówki poniżej 50 groszy
    się pomija, 50 groszy i więcej podwyższa się do pełnego złotego)."""
    return int((pobrany_podatek * stawka).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def _odmow_gdy_robocza_lista_roku(conn: sqlite3.Connection, rok: int, *, dokument: str, kod: str) -> None:
    """Odmowa, gdy jakakolwiek lista z wypłatą w `rok` jest robocza. Jej wypłat nie ma w sumach PIT-4R, PIT-11
    ani PIT-8AR, a zatwierdzenie po wydaniu informacji nie da się już wystawić ponownie. Ta sama reguła
    dla każdego dokumentu rocznego, żeby okno, strona i CLI odmawiały tak samo."""
    for lista in lista_plac.lista_list(conn):
        if lista.data_wyplaty.year == rok and lista.status == lista_plac.STATUS_ROBOCZY:
            raise NieprawidloweDaneError(
                f"Lista płac nr {lista.id} (wypłata {lista.data_wyplaty.isoformat()}) jest robocza. "
                f"{dokument} nie wykaże jej wypłat: zatwierdź ją albo usuń, zanim powstanie {dokument}.",
                kod=kod,
            )


def zbuduj_pit4r(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, rok: int, dzisiaj: date, terminowosc: str | None = None
) -> tuple[bytes, str]:
    """Plik PIT-4R za `rok` z zatwierdzonych list płac z wypłatą w tym roku. `terminowosc` to odpowiedzi `MM:tak,MM:nie`
    o wpłatach PIT-4 w terminie, potrzebne za miesiące, za które nie ma zapisanej wpłaty.

    Zwraca `(xml, wydruk kontrolny)`. Zaliczki idą do miesiąca wypłaty (art. 38 ust. 1 i art. 42 ust. 1
    ustawy o PIT), a wynagrodzenie płatnika (wiersz 11) liczy się z tego samego miesiąca.
    Odmowa przed zbudowaniem pliku, gdy: jakakolwiek lista za rok jest robocza (jej wypłat nie ma w
    sumach), nie ma żadnej zatwierdzonej listy za rok, albo brakuje danych podmiotu lub
    kodu urzędu skarbowego. `dzisiaj` wybiera profil urzędu tak jak przy JPK.

    Najpierw odmowa, gdy rok się nie skończył (`dzisiaj` przed 1 stycznia roku następnego):
    deklaracja wykazuje zaliczki za cały rok, więc za rok bieżący nie ma czego zbudować."""
    if dzisiaj < date(rok + 1, 1, 1):
        raise NieprawidloweDaneError(
            f"Rok {rok} się nie skończył (dziś {dzisiaj.strftime('%d.%m.%Y')}). PIT-4R wykazuje "
            f"zaliczki za cały rok, a roczna deklaracja składa się za zakończony rok podatkowy "
            f"(art. 38 ust. 1a i art. 42 ust. 1a ustawy o PIT), więc zbuduj ją po 31 grudnia {rok}.",
            kod="place.pit4r",
        )
    _odmow_gdy_robocza_lista_roku(conn, rok, dokument="PIT-4R", kod="place.pit4r")
    za_rok = [lista for lista in lista_plac.lista_list(conn) if lista.data_wyplaty.year == rok]
    zatwierdzone = [lista for lista in za_rok if lista.status == lista_plac.STATUS_ZATWIERDZONA]
    if not zatwierdzone:
        raise NieprawidloweDaneError(
            f"Brak zatwierdzonych list płac z wypłatą w {rok} r.: nie ma czego wykazać w PIT-4R.",
            kod="place.pit4r",
        )

    etat = [Decimal(0)] * 12
    zlecenia = [Decimal(0)] * 12
    osoby: list[set[int]] = [set() for _ in range(12)]
    for lista in zatwierdzone:
        miesiac = lista.data_wyplaty.month - 1
        for pozycja in lista_plac.pozycje_listy(conn, lista.id):
            umowa = kartoteka.pobierz_umowe(conn, pozycja.umowa_id)
            if umowa is None:
                raise NieprawidloweDaneError(
                    f"Pozycja nr {pozycja.id} wskazuje umowę nr {pozycja.umowa_id}, której nie ma "
                    "w kartotece; PIT-4R nie powstaje z niepełnych danych.",
                    kod="place.umowa",
                )
            if pozycja.rodzaj_umowy is None:
                raise NieprawidloweDaneError(
                    f"Pozycja nr {pozycja.id} nie ma rodzaju umowy z chwili naliczenia, a PIT-4R nie powstaje z niepełnych "
                    "danych. Wpisz rodzaj poleceniem `place lista pozycja-rodzaj --id N --rodzaj R`.",
                    kod="place.rodzaj",
                )
            if pozycja.rodzaj_umowy == "umowa_o_prace":
                etat[miesiac] += pozycja.zaliczka
                osoby[miesiac].add(umowa.ubezpieczony_id)
            elif pozycja.podstawa_zaliczki == lista_plac.PODSTAWA_RYCZALT_NIEREZYDENTA:
                # Ryczałt z art. 29 idzie do IFT i do wiersza 1 PIT-8AR, a nie do PIT-4R. Podstawa jest ta zapisana
                # na pozycji, więc późniejsza zmiana rezydencji nie przenosi tej kwoty do PIT-4R.
                continue
            elif pozycja.podstawa_zaliczki == lista_plac.PODSTAWA_REZYDENT:
                if pozycja.ryczalt_zlecenia:
                    # Zlecenie z ryczałtem 12 % wykazuje się w PIT-8AR (art. 42 ust. 1a), nie w PIT-4R. Flaga jest
                    # zapisana przy liczeniu, więc umowa o pracę dopisana później nie przenosi tej kwoty.
                    continue
                zlecenia[miesiac] += pozycja.zaliczka
            else:
                raise NieprawidloweDaneError(
                    f"Pozycja nr {pozycja.id} nie ma zapisanej podstawy zaliczki, więc nie wiadomo, do której "
                    "deklaracji wchodzi. PIT-4R nie powstaje z niepełnych danych.",
                    kod="place.pit4r",
                )

    zaliczki = [
        (_cala_zlotowka(etat[m], "umowa o pracę", rok), _cala_zlotowka(zlecenia[m], "zlecenie i zarząd", rok))
        for m in range(12)
    ]
    # Wynagrodzenie płatnika przysługuje tylko za miesiąc wpłacony w terminie, tak jak przy PIT-8AR.
    w_terminie = _wplacono_w_terminie(
        conn,
        rok,
        [(pracownicy + zlecenie) * 100 for pracownicy, zlecenie in zaliczki],
        odczytaj_terminowosc_pit8ar(terminowosc, kod="place.pit4r_terminowosc"),
        rodzaj=podatki_wplaty.RODZAJ_ZALICZKA_PIT4,
        termin_funkcja=terminarz_model.termin_pit4,
        nazwa="PIT-4",
        kod="place.pit4r_terminowosc",
    )
    miesiace: list[pit4r.MiesiacPit4R] = []
    for m in range(12):
        zaliczka_pracownicy, zaliczka_zlecenie_zarzad = zaliczki[m]
        wynagrodzenie = (
            _wynagrodzenie_za_miesiac((zaliczka_pracownicy + zaliczka_zlecenie_zarzad) * 100, rok, m + 1)
            if w_terminie[m]
            else 0
        )
        miesiace.append(
            pit4r.MiesiacPit4R(
                liczba_pracownikow=len(osoby[m]),
                zaliczka_pracownicy=zaliczka_pracownicy,
                zaliczka_zlecenie_zarzad=zaliczka_zlecenie_zarzad,
                wynagrodzenie_platnika=wynagrodzenie,
            )
        )

    platnik: pit4r.Platnik
    if cfg.forma_prawna == "jdg":
        platnik = pit4r.PlatnikFizyczny(
            nip=cfg.firma_nip,
            imie=cfg.podatnik_imie,
            nazwisko=cfg.podatnik_nazwisko,
            data_urodzenia=cfg.podatnik_data_urodzenia,
        )
    else:
        platnik = pit4r.PlatnikNiefizyczny(nip=cfg.firma_nip, pelna_nazwa=cfg.firma_nazwa)

    kod_urzedu = podatki_profil.kod_urzedu_dla_okresu(
        cfg,
        conn,
        pierwszy_dzien_okresu=date(rok, 1, 1),
        ostatni_dzien_okresu=date(rok, 12, 31),
        data_wytworzenia=dzisiaj,
    )
    xml = pit4r.buduj_xml(
        rok=rok,
        platnik=platnik,
        kod_urzedu=kod_urzedu,
        miesiace=miesiace,
        katalog_xsd=cfg.sciezka("xsd"),
    )
    return xml, pit4r.wydruk_kontrolny(rok, miesiace)


def odnotuj_pit4r(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rok: int,
    plik: Path,
    zlozono: str,
) -> int:
    """Odnotowanie ręcznego złożenia PIT-4R w rejestrze złożeń. Płatnik składa plik sam
    (podpis kwalifikowany); program tylko zapisuje fakt i SHA-256 czytany z pliku."""
    return uslugi_zlozenia.odnotuj(
        conn,
        kontekst=kontekst,
        kanal="inny",
        rodzaj="PIT-4R",
        zlozono=zlozono,
        zrodlo="recznie",
        okres=str(rok),
        plik_zlozony=plik,
    )


def _kwota_tekst(kwota: Decimal) -> str:
    """Kwota wydruku: dwa miejsca po przecinku, bez separatora tysięcy."""
    return f"{kwota:.2f}".replace(".", ",")


def wydruk_listy_plac(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    lista_id: int,
) -> str:
    """Tekst wydruku listy: kwoty biorę z bazy (zatwierdzone pozycje NIE są
    przeliczane ponownie), więc baza i wydruk zawsze się zgadzają."""
    lista = lista_plac.odczytaj_liste(conn, lista_id)
    if lista is None:
        raise NieprawidloweDaneError(
            f"Nie ma listy płac nr {lista_id}.", kod="place.lista"
        )
    pozycje = lista_plac.pozycje_listy(conn, lista_id)
    linie = [
        f"Lista płac nr {lista.numer or lista.id} — miesiąc należności "
        f"{lista.miesiac_naleznosci}, wypłata {lista.data_wyplaty.isoformat()} "
        f"[{lista.status}]",
        f"Nieobecności: {lista.nieobecnosci}",
        "",
    ]
    for pozycja in pozycje:
        umowa = kartoteka.pobierz_umowe(conn, pozycja.umowa_id)
        osoba = "umowa usunięta" if umowa is None else f"{umowa.nazwisko} {umowa.imie}"
        linie.append(
            f"{osoba} (umowa nr {pozycja.umowa_id}, {umowa.rodzaj if umowa else '?'})"
            + (f", kod {pozycja.kod_tytulu}" if pozycja.kod_tytulu else "")
        )
        linie.append(
            f"  brutto {_kwota_tekst(pozycja.brutto)} | społeczne ubezpieczonego: "
            f"emerytalne {_kwota_tekst(pozycja.emerytalne_ubezpieczonego)}, rentowe "
            f"{_kwota_tekst(pozycja.rentowe_ubezpieczonego)}, chorobowe "
            f"{_kwota_tekst(pozycja.chorobowe_ubezpieczonego)}"
        )
        linie.append(
            f"  zdrowotna {_kwota_tekst(pozycja.zdrowotna)} (podstawa "
            f"{_kwota_tekst(pozycja.podstawa_zdrowotnej)}) | KUP "
            f"{_kwota_tekst(pozycja.kup)} | podstawa PIT {_kwota_tekst(pozycja.podstawa_pit)} "
            f"| zaliczka {_kwota_tekst(pozycja.zaliczka)}"
        )
        if pozycja.zwolniony_art21:
            linie.append(
                f"  przychód zwolniony z art. 21 ust. 1 pkt 148 "
                f"{_kwota_tekst(pozycja.zwolniony_art21)}"
            )
        if pozycja.zwolniony_152_154:
            linie.append(
                f"  przychód zwolniony z art. 21 ust. 1 pkt 152–154 "
                f"{_kwota_tekst(pozycja.zwolniony_152_154)}"
            )
        if pozycja.zwolniony_art21 or pozycja.zwolniony_152_154 or pozycja.zasilek_platnika:
            # Zasiłek płatnika jest w netto i w zwolnieniu, ale nie w brutto: bez niego przychód wychodzi ujemny.
            przychod = pozycja.brutto + pozycja.ppk_przychod + pozycja.zasilek_platnika
            linie.append(
                f"  przychód opodatkowany "
                f"{_kwota_tekst(przychod - pozycja.zwolniony_art21 - pozycja.zwolniony_152_154)}"
            )
        for kwota, nazwa in (
            (pozycja.zasilek_platnika, "zasiłek płatnika"),
            (pozycja.natura, "natura"),
            (pozycja.ppk_pracodawcy, "PPK pracodawcy"),
            (pozycja.ppk_uczestnika, "PPK uczestnika"),
            (pozycja.fep, "FEP"),
        ):
            if kwota:
                linie.append(f"  {nazwa} {_kwota_tekst(kwota)}")
        if pozycja.naleznosc_od_uczestnika:
            linie.append(
                f"  należność od uczestnika {_kwota_tekst(pozycja.naleznosc_od_uczestnika)} (zaliczka "
                "z własnych środków płatnika, nie wypłata)"
            )
        linie.append(
            f"  netto {_kwota_tekst(pozycja.netto)} | składki płatnika: emerytalne "
            f"{_kwota_tekst(pozycja.emerytalne_platnika)}, rentowe "
            f"{_kwota_tekst(pozycja.rentowe_platnika)}, wypadkowe "
            f"{_kwota_tekst(pozycja.wypadkowe_platnika)}, FP+FS "
            f"{_kwota_tekst(pozycja.fp_fs)}, FGŚP {_kwota_tekst(pozycja.fgsp)} "
            f"| koszt pracodawcy {_kwota_tekst(pozycja.koszt_pracodawcy)}"
        )
    if pozycje:
        def suma(pole: str) -> str:
            return _kwota_tekst(sum((getattr(p, pole) for p in pozycje), Decimal(0)))

        dodatki = "".join(
            f", {nazwa} {suma(pole)}"
            for pole, nazwa in (
                ("zasilek_platnika", "zasiłek płatnika"),
                ("natura", "natura"),
                ("ppk_pracodawcy", "PPK pracodawcy"),
                ("ppk_uczestnika", "PPK uczestnika"),
                ("fep", "FEP"),
            )
            if any(getattr(p, pole) for p in pozycje)
        )
        linie += [
            "",
            f"SUMA brutto {suma('brutto')}, netto {suma('netto')}, "
            f"zaliczki {suma('zaliczka')}, składki ubezpieczonych "
            f"{suma('emerytalne_ubezpieczonego')}+{suma('rentowe_ubezpieczonego')}+"
            f"{suma('chorobowe_ubezpieczonego')}+{suma('zdrowotna')}, "
            f"składki płatnika {suma('emerytalne_platnika')}+{suma('rentowe_platnika')}"
            f"+{suma('wypadkowe_platnika')}+{suma('fp_fs')}+{suma('fgsp')}, "
            f"koszt pracodawcy {suma('koszt_pracodawcy')}" + dodatki,
        ]
    return "\n".join(linie)


# --- PIT-11 płatnika (etap E4c) ---
#
# Informacja PIT-11 idzie do podatnika i do urzędu według jego miejsca
# zamieszkania (art. 39 ust. 1 i art. 42g ust. 1 ustawy o PIT). Program nie
# zgaduje adresu ani urzędu: brak któregokolwiek to odmowa, bez pliku.

#: Jeden plik na osobę i rok; nazwa z id osoby, nie z PESEL-u.
def nazwa_pit11(rok: int, osoba_id: int, numer_korekty: int = 0) -> str:
    """Nazwa pliku: korekta ma w niej swój numer, więc nie nadpisuje wcześniejszych plików."""
    return f"PIT-11_{rok}_{osoba_id}" + (f"_korekta{numer_korekty}" if numer_korekty else "") + ".xml"


def plik_pit11(conn: sqlite3.Connection, *, rok: int, ubezpieczony_id: int, katalog: Path) -> Path:
    """Ostatni wystawiony plik PIT-11 osoby (informacja albo jej korekta). Odmowa, gdy informacji nie wystawiono,
    pliku nie ma w `katalog` albo jego skrót różni się od rejestru."""
    wydane = place_pit11.skroty_wydanych(conn, rok, ubezpieczony_id)
    if not wydane:
        raise NieprawidloweDaneError(f"PIT-11 za {rok} tej osoby nie był wystawiony.", kod="place.pit11")
    sciezka = katalog / nazwa_pit11(rok, ubezpieczony_id, len(wydane) - 1)
    if not sciezka.is_file() or hashlib.sha256(sciezka.read_bytes()).hexdigest() != wydane[-1]:
        raise NieprawidloweDaneError(
            f"Pliku {sciezka.name} nie ma w katalogu danych programu albo ktoś go zmienił po wystawieniu. "
            "Wystawiono go do innego katalogu z wiersza poleceń albo przywróć go z kopii zapasowej.",
            kod="place.pit11",
        )
    return sciezka



@dataclass(frozen=True)
class WynikPit11:
    ubezpieczony_id: int
    sciezka: Path
    sha256: str


def _kod_urzedu(cfg: Konfiguracja, kod: str) -> str:
    kod = kod.strip()
    wynik = urzedy.znajdz(kod, wykaz=urzedy.wykaz_dla(cfg))
    if not wynik.znaleziono:
        raise NieprawidloweDaneError(
            f"Urząd skarbowy: {wynik.komunikat}. Program nie zgaduje urzędu z "
            "adresu: wpisz kod urzędu z wykazu.",
            kod="place.urzad",
        )
    try:
        podatki_pit11.sprawdz_kod_urzedu(kod, cfg.sciezka("xsd"))
    except NieprawidloweDaneError as blad:
        raise NieprawidloweDaneError(str(blad), kod="place.urzad") from blad
    return kod


def _opcjonalne(tekst: str | None) -> str | None:
    if tekst is None or not tekst.strip():
        return None
    return tekst.strip()


def ustaw_adres_podatnika(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    pesel: str,
    miejscowosc: str,
    kod_pocztowy: str,
    kod_urzedu: str,
    wojewodztwo: str | None = None,
    powiat: str | None = None,
    gmina: str | None = None,
    ulica: str | None = None,
    nr_domu: str | None = None,
    nr_lokalu: str | None = None,
) -> None:
    """Adres zamieszkania i kod urzędu skarbowego osoby z kartoteki. Brak
    miejscowości, kodu pocztowego albo kodu urzędu to odmowa. Zapis idzie
    w jednej transakcji z dziennikiem; PESEL do dziennika nie trafia."""
    osoba = kartoteka.znajdz_osobe(conn, pesel.strip())
    if osoba is None:
        raise NieprawidloweDaneError("Nie ma osoby o tym PESEL-u w kartotece.", kod="place.osoba")
    osoba_id = osoba[0]
    miejscowosc = miejscowosc.strip()
    if not miejscowosc:
        raise NieprawidloweDaneError(
            "Adres zamieszkania bez miejscowości: PIT-11 nie powstaje.", kod="place.adres"
        )
    kod_pocztowy = kod_pocztowy.strip()
    if not re.fullmatch(r"[0-9]{2}-[0-9]{3}", kod_pocztowy):
        raise NieprawidloweDaneError("Kod pocztowy ma postać 00-000.", kod="place.adres")
    kod = _kod_urzedu(cfg, kod_urzedu)
    adres = podatki_pit11.Adres(
        miejscowosc=miejscowosc,
        kod_pocztowy=kod_pocztowy,
        wojewodztwo=_opcjonalne(wojewodztwo),
        powiat=_opcjonalne(powiat),
        gmina=_opcjonalne(gmina),
        ulica=_opcjonalne(ulica),
        nr_domu=_opcjonalne(nr_domu),
        nr_lokalu=_opcjonalne(nr_lokalu),
    )
    with operacja(conn, kontekst), transakcja(conn):
        place_pit11.zapisz_adres(conn, osoba_id, adres, kod)
        dziennik.zapisz(
            conn,
            operacja="adres_podatnika_zapisany",
            encja="ubezpieczony",
            encja_id=osoba_id,
            dane_po={"kod_urzedu": kod},
        )


def _autorski_opodatkowany(p: place_pit11.PozycjaRoku) -> Decimal:
    """P_34: brutto z praw autorskich, od którego płaci się podatek. Część zwolniona z art. 21 (pkt 148 i 152–154)
    nie idzie do P_34; proporcja jak przy KUP w `place.obliczenia`. Zero, gdy limit roczny nie dał KUP: przychód bez
    KUP z art. 22 ust. 9 pkt 3 nie jest w P_34 (opis pola w XSD PIT-11)."""
    if p.brutto <= 0 or not p.autorskie or not p.kup_autorski:
        return Decimal(0)
    zwolniony = min(p.zwolniony + p.zwolniony_152_154, p.brutto)
    return (p.autorskie * (p.brutto - zwolniony) / p.brutto).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _informacja(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    rok: int,
    osoba_id: int,
    pozycje: list[place_pit11.PozycjaRoku],
) -> podatki_pit11.InformacjaPit11:
    """Składa dane wzoru z zatwierdzonych pozycji roku: każda kwota to suma
    z listy. Brakujący adres albo urząd to odmowa, a nie zero."""
    dane = place_pit11.dane_osoby(conn, osoba_id)
    if dane is None:
        raise NieprawidloweDaneError("Nie ma osoby w kartotece.", kod="place.osoba")
    imie, nazwisko, pesel = dane
    adres = place_pit11.adres_osoby(conn, osoba_id)
    if adres.adres is None:
        raise NieprawidloweDaneError(
            f"{imie} {nazwisko}: brak adresu zamieszkania. PIT-11 nie powstaje bez "
            "adresu (art. 39 ust. 1 ustawy o PIT); uzupełnij adres.",
            kod="place.adres",
        )
    if adres.kod_urzedu is None:
        raise NieprawidloweDaneError(
            f"{imie} {nazwisko}: brak kodu urzędu skarbowego. PIT-11 nie powstaje bez urzędu.",
            kod="place.urzad",
        )
    kod_urzedu = _kod_urzedu(cfg, adres.kod_urzedu)

    sumy: dict[int, list[Decimal]] = {}
    zwolnione_pracy = Decimal(0)
    zwolnione_zlecenia = Decimal(0)
    zwolnione_pracy_152 = Decimal(0)
    zwolnione_zlecenia_152 = Decimal(0)
    zasilki_zwolnione_148 = Decimal(0)
    zasilki_zwolnione_152 = Decimal(0)
    podstawy_152_154: set[str] = set()
    bez_rodzaju: list[place_pit11.PozycjaRoku] = []
    bez_podzialu: list[place_pit11.PozycjaRoku] = []
    bez_wiersza_9: list[place_pit11.PozycjaRoku] = []
    bez_autorskich: list[place_pit11.PozycjaRoku] = []
    autorski_przychod = Decimal(0)
    autorski_kup = Decimal(0)
    for p in pozycje:
        if p.rodzaj is None:
            # Pozycja sprzed migracji 0343: rodzaju z chwili naliczenia nie ma, a z karty program nie czyta.
            bez_rodzaju.append(p)
            continue
        zasilek_148 = p.zwolniony_zasilek_148
        zasilek_152 = p.zwolniony_zasilek_152_154
        if zasilek_148 is None or zasilek_152 is None:
            # Wpis sprzed 0267, którego podziału nie wynika z kwot. Odmowa zbiorcza po pętli wymienia wszystkie.
            bez_podzialu.append(p)
            continue
        if p.rodzaj == "umowa_o_dzielo" and (p.autorskie or p.kup_autorski):
            # Dzieło z przeniesieniem praw autorskich: przychód z art. 18 ustawy o PIT idzie do wiersza 9 schematu.
            # Program nie zna podziału zaliczki i KUP między wiersz 6 a wiersz 9, więc odmawia tej osoby, nie wpisuje do wiersza 6.
            # KUP autorski bez brutto z tych praw (pozycja sprzed 0343) też wskazuje na prawa, więc odmowa idzie tą samą drogą.
            bez_wiersza_9.append(p)
            continue
        if p.rodzaj == "umowa_o_prace" and p.kup_autorski and not p.autorskie:
            # KUP 50 % bez brutto z praw autorskich w wierszu 1: P_35 bez P_34 zaniżałby przychód, a kwoty nie wylicza się z KUP.
            # Zlecenie i powołanie z tym KUP idą do wiersza 6 bez P_34 i P_35, więc brak kwoty ich nie blokuje.
            bez_autorskich.append(p)
            continue
        if sum((kwota for _, kwota in p.zasilki), Decimal(0)) != p.zasilek_platnika:
            raise NieprawidloweDaneError(
                f"{imie} {nazwisko}: zasiłki na liście za {rok} r. nie zgadzają się z kartoteką "
                "zasiłków. PIT-11 nie powstaje z rozjechanych danych.",
                kod="place.pit11",
            )
        numer = podatki_pit11.WIERSZ_ZA_RODZAJEM[p.rodzaj]
        # P_34 i P_35 są tylko w wierszu 1 (stosunek pracy). Zlecenie z KUP twórcy idzie do wiersza 6 bez P_34 i P_35:
        # przychód w P_58, a KUP (także z praw autorskich) w `p.kup` (P_59). Dzieło z praw autorskich odmówiono wyżej.
        if numer == podatki_pit11.NUMER_WIERSZA_PRACY:
            autorski_przychod += _autorski_opodatkowany(p)
            autorski_kup += p.kup_autorski
        s = sumy.setdefault(numer, [Decimal(0), Decimal(0), Decimal(0)])
        # Zwolnienie zasiłku macierzyńskiego (pkt 148 i 152–154) stoi w `zwolniony*` razem z wynagrodzeniem (limit roczny),
        # ale zasiłek nie wchodzi do brutto. Wiersz wynagrodzenia odejmuje więc tylko część wynagrodzeniową, a część
        # zasiłkową odejmuje wiersz 12 (niżej). Wynagrodzenie zwolnione idzie do P_110/P_111 i P_115/P_116, zasiłek do
        # P_113 i P_117. Wpłata PPK pracodawcy to przychód pracownika (art. 12 ust. 1 ustawy o PIT), więc wchodzi do wiersza.
        wynagrodzenie_148 = p.zwolniony - zasilek_148
        wynagrodzenie_152 = p.zwolniony_152_154 - zasilek_152
        s[0] += p.brutto - wynagrodzenie_148 - wynagrodzenie_152 + p.ppk_przychod
        zasilki_zwolnione_148 += zasilek_148
        zasilki_zwolnione_152 += zasilek_152
        if p.rodzaj_152_154 is not None:
            podstawy_152_154.add(p.rodzaj_152_154)
        if p.rodzaj == "umowa_o_prace":
            zwolnione_pracy += wynagrodzenie_148
            zwolnione_pracy_152 += wynagrodzenie_152
        else:
            zwolnione_zlecenia += wynagrodzenie_148
            zwolnione_zlecenia_152 += wynagrodzenie_152
        s[1] += p.kup
        s[2] += Decimal(p.zaliczka)
        for kod, kwota in p.zasilki:
            if kod not in podatki_pit11.WIERSZ_ZA_ZASILKIEM:
                raise NieprawidloweDaneError(
                    f"Zasiłek {kod} nie ma wiersza w PIT-11. Program nie zgaduje wiersza.",
                    kod="place.pit11",
                )
            zasilek = sumy.setdefault(
                podatki_pit11.WIERSZ_ZA_ZASILKIEM[kod], [Decimal(0), Decimal(0), Decimal(0)]
            )
            zasilek[0] += kwota
    if bez_rodzaju:
        wykaz_rodzaju = ", ".join(
            f"lista za {p.miesiac_naleznosci} (pozycja nr {p.pozycja_id})" for p in bez_rodzaju
        )
        raise NieprawidloweDaneError(
            f"{imie} {nazwisko}: PIT-11 za {rok} r. nie powstaje, bo dla tych pozycji nie zapisano rodzaju umowy "
            "z chwili naliczenia (pozycje sprzed migracji 0343): "
            f"{wykaz_rodzaju}. Program nie zgaduje rodzaju z bieżącej karty umowy. Wpisz rodzaj każdej z tych pozycji "
            "poleceniem `place lista pozycja-rodzaj --id N --rodzaj R`, a potem wystaw PIT-11 ponownie.",
            kod="place.pit11",
        )
    if bez_podzialu:
        wykaz = ", ".join(f"lista za {p.miesiac_naleznosci} (pozycja nr {p.pozycja_id})" for p in bez_podzialu)
        raise NieprawidloweDaneError(
            f"{imie} {nazwisko}: PIT-11 za {rok} r. nie powstaje, bo dla tych pozycji program nie zna podziału "
            "zwolnienia na zasiłek macierzyński (pkt 148 i 152–154): "
            f"{wykaz}. Podział nie wynika z kwot tych pozycji: zwolnienie jest większe niż wynagrodzenie i PPK, "
            "a w RSA za ten miesiąc nie ma zasiłku macierzyńskiego z kwotą na tyle. Co zrobić: sprawdź zasiłki "
            "tej umowy w RSA za ten miesiąc. Zatwierdzonej listy program nie poprawia, więc jak wpisać podział, "
            "rozstrzyga właściciel.",
            kod="place.pit11",
        )
    if bez_wiersza_9:
        wykaz = ", ".join(f"lista za {p.miesiac_naleznosci} (pozycja nr {p.pozycja_id})" for p in bez_wiersza_9)
        raise NieprawidloweDaneError(
            f"{imie} {nazwisko}: PIT-11 za {rok} r. nie powstaje, bo dzieło z przeniesieniem praw autorskich idzie do "
            f"wiersza 9 (prawa z art. 18 ustawy o PIT), a program nie dzieli zaliczki ani KUP między wiersz 6 i wiersz 9: "
            f"{wykaz}. Program tego wiersza nie wykazuje, więc rozliczenie tej osoby trzeba przygotować ręcznie.",
            kod="place.pit11",
        )
    if bez_autorskich:
        wykaz = ", ".join(f"nr {p.pozycja_id} (lista za {p.miesiac_naleznosci})" for p in bez_autorskich)
        polecenia = "; ".join(f"`place lista pozycja-autorskie --id {p.pozycja_id} --kwota K`" for p in bez_autorskich)
        raise NieprawidloweDaneError(
            f"{imie} {nazwisko}: PIT-11 za {rok} r. nie powstaje, bo pozycje {wykaz} mają KUP z praw autorskich bez "
            "kwoty brutto z tych praw (pozycje sprzed migracji 0343). Program nie wylicza jej z KUP. Wpisz kwotę z "
            f"dokumentów: {polecenia}, a potem wystaw PIT-11 ponownie.",
            kod="place.pit11",
        )
    # Zwolniony zasiłek macierzyński odejmuje się od wiersza 12, w którym zasiłek jest przychodem.
    zasilek_zwolniony = zasilki_zwolnione_148 + zasilki_zwolnione_152
    if zasilek_zwolniony:
        numer_macierzynskiego = podatki_pit11.WIERSZ_ZA_ZASILKIEM["311"]
        if numer_macierzynskiego not in sumy or sumy[numer_macierzynskiego][0] < zasilek_zwolniony:
            raise NieprawidloweDaneError(
                f"{imie} {nazwisko}: zwolnienie zasiłku macierzyńskiego za {rok} r. jest większe niż zasiłek w wierszu 12. "
                "PIT-11 nie powstaje z rozjechanych danych.",
                kod="place.pit11",
            )
        sumy[numer_macierzynskiego][0] -= zasilek_zwolniony
    wiersze = {
        numer: podatki_pit11.Wiersz(
            przychod=s[0],
            kup=s[1],
            zaliczka=int(s[2]),
            przychod_autorski=autorski_przychod if numer == podatki_pit11.NUMER_WIERSZA_PRACY else Decimal(0),
            kup_autorski=autorski_kup if numer == podatki_pit11.NUMER_WIERSZA_PRACY else Decimal(0),
        )
        for numer, s in sumy.items()
    }
    platnik: podatki_pit11.Platnik
    if cfg.forma_prawna == "jdg":
        platnik = podatki_pit11.PlatnikFizyczny(
            nip=cfg.firma_nip,
            imie=cfg.podatnik_imie,
            nazwisko=cfg.podatnik_nazwisko,
            data_urodzenia=cfg.podatnik_data_urodzenia,
        )
    else:
        platnik = podatki_pit11.PlatnikNiefizyczny(nip=cfg.firma_nip, pelna_nazwa=cfg.firma_nazwa)
    return podatki_pit11.InformacjaPit11(
        rok=rok,
        kod_urzedu=kod_urzedu,
        platnik=platnik,
        podatnik=podatki_pit11.OsobaFizyczna(
            imie=imie,
            nazwisko=nazwisko,
            data_urodzenia=kartoteka.data_urodzenia_z_pesel(pesel),
            identyfikator=pesel,
        ),
        adres=adres.adres,
        wiersze=wiersze,
        skladki_spoleczne=sum((p.skladki_spoleczne for p in pozycje), Decimal(0)),
        zdrowotna=sum((p.zdrowotna for p in pozycje), Decimal(0)),
        zwolnione=podatki_pit11.ZwolnieniePit11(
            razem=zwolnione_pracy + zwolnione_zlecenia + zasilki_zwolnione_148,
            stosunek_pracy=zwolnione_pracy,
            zlecenie=zwolnione_zlecenia,
            razem_152_154=zwolnione_pracy_152 + zwolnione_zlecenia_152 + zasilki_zwolnione_152,
            zasilek_148=zasilki_zwolnione_148,
            zasilek_152_154=zasilki_zwolnione_152,
            stosunek_pracy_152_154=zwolnione_pracy_152,
            zlecenie_152_154=zwolnione_zlecenia_152,
            podstawy_152_154=frozenset(podstawy_152_154),
        ),
    )


def _zapisz_plik(sciezka: Path, xml: bytes) -> None:
    tymczasowy = sciezka.with_name(sciezka.name + ".tmp")
    try:
        tymczasowy.write_bytes(xml)
        os.replace(tymczasowy, sciezka)
    except BaseException:
        with contextlib.suppress(OSError):
            tymczasowy.unlink(missing_ok=True)
        raise


def wystaw_pit11(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rok: int,
    katalog: Path,
    pesel: str | None = None,
    korekta: bool = False,
    dzis: date | None = None,
) -> WynikWystawieniaPit11:
    """PIT-11 za `rok`: jeden plik na osobę z zatwierdzonymi wypłatami w roku
    (albo jedna osoba po `pesel`). Wszystko sprawdzane przed pierwszym zapisem:
    brak adresu, urzędu, istniejący plik albo wzór niezgodny z XSD to odmowa całej partii, bez częściowego wyjścia.
    Osoba z już wydaną informacją jest w zbiorczym wystawieniu pomijana i wymieniona w `pominiete`; po `pesel` to odmowa.
    Przychód PPK z przekazania bez listy w swoim miesiącu, ekwiwalent sprzed poprawki bez podstawy, pozycja bez
    rodzaju umowy i dzieło z prawami autorskimi (art. 18 ustawy o PIT) blokują tylko tę osobę (w wyniku `zablokowane`
    z powodem); pozostałe osoby wystawiają się normalnie. Gdy nie wystawiono żadnej nowej informacji (wszyscy
    pominięci albo zablokowani), to odmowa z nazwiskami i powodami, nie wynik z zerem plików.
    Za rok, który jeszcze trwa, informacja powstaje tylko na wniosek osoby (art. 39 ust. 2 ustawy o PIT) albo
    po zakończeniu działalności płatnika. `korekta` składa korektę (cel złożenia 2) informacji już wystawionej
    jednej osobie: osobny plik z kolejnym numerem, poprzednie zostają. Korekta bez zmiany danych to odmowa.
    Pliki powstają przed zapisem rejestru; rejestr i dziennik idą w jednej
    transakcji, a przy błędzie pliki z tej partii są usuwane."""
    if korekta and pesel is None:
        raise NieprawidloweDaneError("Korekta PIT-11 dotyczy jednej osoby: podaj jej PESEL.", kod="place.pit11")
    _odmow_gdy_robocza_lista_roku(conn, rok, dokument="PIT-11", kod="place.pit11")
    blokady = _blokady_pit11(conn, rok, dzis=dzis or date.today())
    pozycje = place_pit11.pozycje_zatwierdzone_roku(conn, rok)
    if pesel is not None:
        osoba = kartoteka.znajdz_osobe(conn, pesel.strip())
        if osoba is None:
            raise NieprawidloweDaneError("Nie ma osoby o tym PESEL-u w kartotece.", kod="place.osoba")
        if osoba[0] in blokady:
            kod, wiersz = blokady[osoba[0]]
            raise NieprawidloweDaneError(wiersz.powod, kod=kod)
        pozycje = [p for p in pozycje if p.ubezpieczony_id == osoba[0]]
    grupy: dict[int, list[place_pit11.PozycjaRoku]] = {}
    for p in pozycje:
        if p.ubezpieczony_id not in blokady:
            grupy.setdefault(p.ubezpieczony_id, []).append(p)
    zablokowane = () if pesel is not None else tuple(wiersz for _, wiersz in blokady.values())
    if not grupy and not zablokowane:
        raise NieprawidloweDaneError(
            f"Za rok {rok} nie ma zatwierdzonych list płac z wypłatami. PIT-11 "
            "powstaje z zatwierdzonych list.",
            kod="place.pit11",
        )

    koniec = cfg.data_zakonczenia
    rok_trwa = (dzis or date.today()) <= date(rok, 12, 31) and (koniec is None or koniec.year != rok)
    planowane: list[tuple[int, Path, bytes]] = []
    pominiete_ids: list[int] = []
    numery: dict[int, int] = {}
    for osoba_id, grupa in sorted(grupy.items()):
        wydane = place_pit11.skroty_wydanych(conn, rok, osoba_id)
        if wydane and not korekta and pesel is None:
            pominiete_ids.append(osoba_id)
            continue
        if wydane and not korekta:
            raise NieprawidloweDaneError(
                f"PIT-11 za {rok} dla tej osoby jest już wydany (rejestr informacji). "
                "Gdy dane się zmieniły, wystaw korektę dla tej osoby; pierwszy plik zostaje bez zmian.",
                kod="place.pit11",
            )
        if korekta and not wydane:
            raise NieprawidloweDaneError(
                f"PIT-11 za {rok} dla tej osoby nie był wystawiony, więc nie ma czego korygować.", kod="place.pit11"
            )
        if rok_trwa and not wydane and place_pit11.wniosek_osoby(conn, rok, osoba_id) is None:
            raise NieprawidloweDaneError(
                f"Rok {rok} jeszcze trwa. PIT-11 wystawia się po jego końcu, a wcześniej tylko na wniosek osoby, "
                "z którą płatnik już nie współpracuje (art. 39 ust. 2 ustawy o PIT). Zapisz wniosek i wystaw "
                "informację tej osobie.",
                kod="place.pit11_rok_trwa",
            )
        info = _informacja(cfg, conn, rok, osoba_id, grupa)
        katalog_xsd = cfg.sciezka("xsd")
        xml = podatki_pit11.buduj_xml(dataclasses.replace(info, korekta=korekta), katalog_xsd=katalog_xsd)
        numery[osoba_id] = len(wydane)
        if korekta:
            # Pierwsza informacja ma inny cel złożenia, więc z nią porównuje się plik zbudowany tak samo jak ona.
            obecny = xml if len(wydane) > 1 else podatki_pit11.buduj_xml(info, katalog_xsd=katalog_xsd)
            if hashlib.sha256(obecny).hexdigest() == wydane[-1]:
                raise NieprawidloweDaneError(
                    f"Dane do PIT-11 za {rok} tej osoby nie zmieniły się od ostatniego pliku: korekta nie jest potrzebna.",
                    kod="place.pit11",
                )
        sciezka = katalog / nazwa_pit11(rok, osoba_id, numery[osoba_id])
        if sciezka.exists():
            raise NieprawidloweDaneError(
                f"Plik {sciezka.name} już istnieje, a nie ma go w rejestrze. "
                "Program nie nadpisuje cudzych plików; usuń go albo przenieś.",
                kod="place.pit11",
            )
        planowane.append((osoba_id, sciezka, xml))

    if not planowane:
        # Bez nowej informacji wynik z zerem plików wygląda na sukces: odmowa z osobami i powodami.
        wydane_osoby = [w for w in wiersze_pit11(conn, rok) if w.ubezpieczony_id in pominiete_ids]
        czesci = [f"{w.imie} {w.nazwisko}: informacja za {rok} r. już wydana" for w in wydane_osoby]
        czesci += [f"{z.imie} {z.nazwisko} (PESEL {z.pesel_zamaskowany}): {z.powod}" for z in zablokowane]
        raise NieprawidloweDaneError(
            f"Nie wystawiono PIT-11 za {rok} r. żadnej osobie. " + " ".join(czesci),
            kod=next(iter(blokady.values()))[0] if zablokowane else "place.pit11",
        )

    katalog.mkdir(parents=True, exist_ok=True)
    zapisane: list[Path] = []
    wyniki: list[WynikPit11] = []
    try:
        for osoba_id, sciezka, xml in planowane:
            _zapisz_plik(sciezka, xml)
            zapisane.append(sciezka)
            wyniki.append(
                WynikPit11(
                    ubezpieczony_id=osoba_id,
                    sciezka=sciezka,
                    sha256=hashlib.sha256(xml).hexdigest(),
                )
            )
        with operacja(conn, kontekst), transakcja(conn):
            for wynik in wyniki:
                numer = numery[wynik.ubezpieczony_id]
                if numer:
                    place_pit11.zapisz_korekte_wydana(conn, rok, wynik.ubezpieczony_id, numer, wynik.sha256)
                else:
                    place_pit11.zapisz_informacje_wydana(conn, rok, wynik.ubezpieczony_id, wynik.sha256)
                dziennik.zapisz(
                    conn,
                    operacja="pit11_korekta" if numer else "pit11_wydany",
                    encja="ubezpieczony",
                    encja_id=wynik.ubezpieczony_id,
                    dane_po={"rok": rok, "numer_korekty": numer, "sha256": wynik.sha256},
                )
    except BaseException:
        for sciezka in zapisane:
            with contextlib.suppress(OSError):
                sciezka.unlink(missing_ok=True)
        raise
    pominiete = tuple(w for w in wiersze_pit11(conn, rok) if w.ubezpieczony_id in pominiete_ids) if pominiete_ids else ()
    return WynikWystawieniaPit11(wyniki=tuple(wyniki), pominiete=pominiete, zablokowane=zablokowane)


def zapisz_wniosek_pit11(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rok: int,
    pesel: str,
    data_wniosku: date,
    dzisiaj: date | None = None,
) -> date:
    """Wpis wniosku pracownika o PIT-11 za `rok` (art. 39 ust. 2 ustawy o PIT). Zwraca termin:
    14 dni od daty wniosku, dzień w dzień (`terminarz.model.pit11_na_wniosek`).

    Odmowa, gdy osoby nie ma w kartotece, nie ma jej zatwierdzonej wypłaty w `rok` (nie ma
    czego wykazać), informacja za ten rok już wyszła albo wniosek za ten rok jest. Program
    nie sprawdza, czy pobór zaliczek rzeczywiście ustał w ciągu roku: to ocenia płatnik.

    Odmowa też, gdy data wniosku jest z przyszłości (`dzisiaj`, domyślnie dziś). Wniosek z roku następnego po `rok`
    jest przyjęty: 14 dni liczy się od jego daty. Terminy z art. 42g ust. 1 (koniec stycznia i lutego) pozostają osobno
    w skrzynce, więc wcześniejszy z nich jest widoczny."""
    osoba = kartoteka.znajdz_osobe(conn, pesel.strip())
    if osoba is None:
        raise NieprawidloweDaneError("Nie ma osoby o tym PESEL-u w kartotece.", kod="place.osoba")
    ubezpieczony_id = osoba[0]
    if not any(p.ubezpieczony_id == ubezpieczony_id for p in place_pit11.pozycje_zatwierdzone_roku(conn, rok)):
        raise NieprawidloweDaneError(
            f"Ta osoba nie ma zatwierdzonej wypłaty w {rok} r.: nie ma PIT-11 do wystawienia na wniosek.",
            kod="place.pit11",
        )
    if place_pit11.informacja_wydana(conn, rok, ubezpieczony_id):
        raise NieprawidloweDaneError(
            f"PIT-11 za {rok} r. dla tej osoby jest już wydany; wniosek nie zmienia wydanej informacji.",
            kod="place.pit11",
        )
    wczesniej = place_pit11.wniosek_osoby(conn, rok, ubezpieczony_id)
    if wczesniej is not None:
        raise NieprawidloweDaneError(
            f"Wniosek o PIT-11 za {rok} r. dla tej osoby już jest (z {wczesniej.strftime('%d.%m.%Y')}).",
            kod="place.pit11",
        )
    dzisiaj_wniosku = dzisiaj or date.today()
    if data_wniosku > dzisiaj_wniosku:
        raise NieprawidloweDaneError(
            f"Wniosek z {data_wniosku.strftime('%d.%m.%Y')} jest z przyszłości. Wpisz datę, w której podatnik go złożył.",
            kod="place.pit11_data",
        )
    with operacja(conn, kontekst), transakcja(conn):
        place_pit11.zapisz_wniosek(conn, rok, ubezpieczony_id, data_wniosku)
        dziennik.zapisz(
            conn,
            operacja="pit11_wniosek",
            encja="ubezpieczony",
            encja_id=ubezpieczony_id,
            dane_po={"rok": rok, "data_wniosku": data_wniosku.isoformat()},
        )
    termin, _opis = terminarz_model.pit11_na_wniosek(data_wniosku)
    return termin


@dataclass(frozen=True)
class PlikPit4R:
    """Zapisany XML PIT-4R za rok: ścieżka na dysku programu, SHA-256 pliku i wydruk kontrolny."""

    rok: int
    sciezka: Path
    sha256: str
    wydruk: str


def zapisz_pit4r(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rok: int,
    dzisiaj: date,
    terminowosc: str | None = None,
) -> PlikPit4R:
    """XML PIT-4R z `zbuduj_pit4r` (XSD sprawdzony przed zapisem) w `biezace/<rok>/pit4r/`.

    Nazwa zaczyna się od SHA-256 treści, więc ten sam XML zawsze trafia w ten sam plik,
    a odnotowanie z tego pliku liczy ten sam skrót (jak `odnotuj_pit4r_z_bajtow`). Odmowa
    `zbuduj_pit4r` zostawia katalog nietknięty. Zapisany plik zostawia wpis `pit4r_zapisany`."""
    xml, wydruk = zbuduj_pit4r(cfg, conn, rok=rok, dzisiaj=dzisiaj, terminowosc=terminowosc)
    skrot = hashlib.sha256(xml).hexdigest()
    uslugi_zlozenia.sprawdz_ponowne_zlozenie(
        conn, warunek=zlozenia_model.WARUNEK_PIT4R, dokument="PIT-4R", rok=rok, xml=xml, wydruk=wydruk
    )
    katalog = cfg.sciezka("biezace") / str(rok) / "pit4r"
    sciezka = katalog / f"{skrot[:12]}-PIT-4R_{rok}.xml"
    _zapisz_deklaracje(
        cfg, conn, kontekst=kontekst, rodzaj="pit4r", rok=rok, katalog=katalog, sciezka=sciezka, xml=xml, skrot=skrot
    )
    return PlikPit4R(rok=rok, sciezka=sciezka, sha256=skrot, wydruk=wydruk)


def _zapisz_deklaracje(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rodzaj: str,
    rok: int,
    katalog: Path,
    sciezka: Path,
    xml: bytes,
    skrot: str,
) -> None:
    """Plik deklaracji na dysk, a po nim wpis `<rodzaj>_zapisany` w dzienniku.

    Wpis idzie PO zapisie pliku, więc opisuje bajty, które są na dysku. Gdy wpis się nie zapisze,
    plik utworzony przez to wywołanie znika: bajt bez śladu w dzienniku jest tym, czego program
    nie zostawia. Plik, który już stał pod tą nazwą, zostaje; nazwa niesie skrót treści."""
    utworzony = not sciezka.exists()
    if utworzony:
        katalog.mkdir(parents=True, exist_ok=True)
        _zapisz_plik(sciezka, xml)
    try:
        with operacja(conn, kontekst), transakcja(conn):
            dziennik.zapisz(
                conn,
                operacja=f"{rodzaj}_zapisany",
                encja=rodzaj,
                dane_po={
                    "rok": rok,
                    "sciezka": _sciezka_wzgledem_katalogu_glownego(cfg, sciezka),
                    "sha256": skrot,
                },
            )
    except BaseException:
        if utworzony:
            with contextlib.suppress(OSError):
                sciezka.unlink(missing_ok=True)
        raise


def _sciezka_wzgledem_katalogu_glownego(cfg: Konfiguracja, sciezka: Path) -> str:
    """Ścieżka pliku względem katalogu głównego programu, żeby wpis nie niósł układu dysku tej
    maszyny. Katalog ustawiony poza katalogiem głównym zostaje bezwzględny."""
    try:
        return sciezka.resolve().relative_to(cfg.katalog_glowny.resolve()).as_posix()
    except ValueError:
        return str(sciezka)


def _ryczalt_zlecen_miesiecy(conn: sqlite3.Connection, rok: int) -> dict[int, Decimal]:
    """Przychód z ryczałtu 12 % (art. 30 ust. 1 pkt 5a ustawy o PIT) z zatwierdzonych list za `rok`, według
    miesiąca wypłaty. Pozycja idzie ryczałtem według flagi zapisanej przy liczeniu listy, a nie według bieżącej
    kartoteki: późniejsza umowa o pracę nie przenosi wtedy pobranego podatku do PIT-4R."""
    sumy: dict[int, Decimal] = {}
    bez_rodzaju = [
        pozycja_id
        for okres, pozycje in lista_plac.okresy_bez_rodzaju(conn).items()
        if okres.startswith(f"{rok:04d}-")
        for pozycja_id in pozycje
    ]
    if bez_rodzaju:
        numery = ", ".join(str(pozycja_id) for pozycja_id in bez_rodzaju)
        raise NieprawidloweDaneError(
            f"Pozycje list nr {numery} z wypłatą w {rok} r. sprzed migracji 0343 nie mają zapisanego rodzaju umowy "
            "z chwili naliczenia. Program nie zgaduje go z bieżącej karty. Wpisz rodzaj każdej takiej pozycji "
            "poleceniem `place lista pozycja-rodzaj --id N --rodzaj R`, a ryczałt 12 % za ten rok powstanie.",
            kod="place.pit8ar",
        )
    for poz in place_pit8ar.pozycje_ryczaltu_zlecen_roku(conn, rok):
        miesiac = poz.data_wyplaty.month
        sumy[miesiac] = sumy.get(miesiac, Decimal(0)) + poz.brutto
    return sumy


def _podwojne_zrodlo(rok: int, miesiac: int) -> NieprawidloweDaneError:
    return NieprawidloweDaneError(
        f"Za miesiąc {miesiac:02d}.{rok} r. jest zatwierdzona lista płac z ryczałtem 12 % (wiersz 6 bierze "
        "kwotę z tej listy). Ręczny wpis tego wiersza byłby drugim źródłem tej samej kwoty.",
        kod="place.pit8ar_podwojne_zrodlo",
    )


def _podwojne_zrodlo_zapisane(rok: int, wiersz: int, miesiac: int, *, reczny: bool) -> NieprawidloweDaneError:
    """`reczny=True`: wpis ręczny już jest w bazie, więc odmowa wskazuje, co usunąć. `reczny=False`: wpisu
    jeszcze nie ma, kwotę daje zapis; jeśli wpis już był, też wskazuje usunięcie."""
    zrodlo = "odsetki od pożyczki wspólnika" if wiersz == podatki_pit8ar.WIERSZ_ODSETEK else "dywidendy i zaliczki"
    polecenie = (
        f"`place pit8ar usun --rok {rok} --wiersz {wiersz} --miesiac {miesiac}` "
        "(w oknie i na stronie: „Usuń wpis PIT-8AR”)"
    )
    if reczny:
        tresc = (
            f"Za miesiąc {miesiac:02d}.{rok} r. są zapisane {zrodlo} w wierszu {wiersz} PIT-8AR, a obok nich "
            "jest ręczny wpis tego wiersza. Ręczny wpis byłby drugim źródłem tej samej kwoty. "
            f"Usuń go: {polecenie}."
        )
    else:
        tresc = (
            f"Za miesiąc {miesiac:02d}.{rok} r. są zapisane {zrodlo} w wierszu {wiersz} PIT-8AR, więc kwotę "
            "daje zapis i ręcznego wpisu tego wiersza nie dopisuje się. Jeśli ręczny wpis już jest, "
            f"usuń go: {polecenie}."
        )
    return NieprawidloweDaneError(tresc, kod="place.pit8ar_podwojne_zrodlo")


def zapisane_wiersze_pit8ar_roku(conn: sqlite3.Connection, *, rok: int) -> dict[tuple[int, int], int]:
    """Podatek z zapisanych odsetek (wiersz 14) i dywidend i zaliczek (wiersz 17) za `rok` w groszach,
    według miesiąca wypłaty. PIT-8AR bierze te wiersze stąd, nie z ręcznego wpisu. Czysty odczyt bez bramy
    spółki: bez zapisów zwraca pusty słownik, więc nie odmawia nikomu."""
    zapytania = (
        (podatki_pit8ar.WIERSZ_ODSETEK, "SELECT data_wyplaty, pit_grosze FROM odsetki_wspolnika WHERE substr(data_wyplaty, 1, 4) = ?"),
        (podatki_pit8ar.WIERSZ_DYWIDEND, "SELECT data_wyplaty, pit_grosze FROM dywidenda WHERE substr(data_wyplaty, 1, 4) = ?"),
    )
    wynik: dict[tuple[int, int], int] = {}
    for wiersz, zapytanie in zapytania:
        for data_wyplaty, pit in conn.execute(zapytanie, (f"{rok:04d}",)).fetchall():
            klucz = (wiersz, int(str(data_wyplaty)[5:7]))
            wynik[klucz] = wynik.get(klucz, 0) + int(pit)
    return wynik


def wpisz_przychod_pit8ar(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rok: int,
    wiersz: int,
    miesiac: int,
    kwota: Decimal,
) -> None:
    """Kwota przychodu płatnika za wiersz PIT-8AR i miesiąc wypłaty (art. 30a ust. 1 ustawy o PIT).

    Odmowa, gdy rok jest przed 2024 (wzór 14), wiersz nie jest obsługiwany, miesiąc jest spoza
    miesiąca, kwota ujemna albo ma więcej niż dwa miejsca po przecinku. Ponowny wpis tego samego
    wiersza i miesiąca zastępuje poprzedni. Wiersz 6 przy zatwierdzonej liście z ryczałtem za ten
    miesiąc odmawia: kwotę daje lista, a ręczny wpis byłby drugim źródłem. Tak samo wiersz 14 i 17
    w miesiącu, w którym są zapisane odsetki albo dywidendy: kwotę daje zapis."""
    if rok < podatki_pit8ar.ROK_PIERWSZY:
        raise NieprawidloweDaneError(
            f"PIT-8AR za {rok} r. nie ma wzoru w programie: wzór 14 stosuje się od dochodów 2024 r.",
            kod="place.pit8ar_rok",
        )
    if wiersz == podatki_pit8ar.WIERSZ_NIEREZYDENTA:
        raise NieprawidloweDaneError(
            "Wiersz 1 PIT-8AR (ryczałt 20 % nierezydenta) wypełnia zatwierdzona lista płac, nie wpis ręczny: "
            "kwotę daje zaliczka pozycji z podstawą ryczałtu.",
            kod="place.pit8ar_wiersz",
        )
    if wiersz not in podatki_pit8ar.WIERSZE:
        raise NieprawidloweDaneError(
            f"Wiersz {wiersz} PIT-8AR program nie wypełnia: ma stawkę w rejestrze reguł tylko dla "
            f"wierszy {', '.join(map(str, podatki_pit8ar.WIERSZE))} (art. 30 ust. 1 pkt 5a i art. 30a ust. 1 pkt 1-4 ustawy o PIT).",
            kod="place.pit8ar_wiersz",
        )
    if not 1 <= miesiac <= 12:
        raise NieprawidloweDaneError(
            "Miesiąc wypłaty w PIT-8AR musi być z przedziału 1-12.", kod="place.pit8ar_miesiac"
        )
    if kwota < 0:
        raise NieprawidloweDaneError("Kwota przychodu w PIT-8AR jest ujemna.", kod="place.pit8ar_kwota")
    if kwota != kwota.quantize(Decimal("0.01")):
        raise NieprawidloweDaneError(
            "Kwota przychodu w PIT-8AR ma więcej niż dwa miejsca po przecinku.", kod="place.pit8ar_kwota"
        )
    if wiersz == podatki_pit8ar.WIERSZ_ZLECEN and miesiac in _ryczalt_zlecen_miesiecy(conn, rok):
        raise _podwojne_zrodlo(rok, miesiac)
    if (wiersz, miesiac) in zapisane_wiersze_pit8ar_roku(conn, rok=rok):
        raise _podwojne_zrodlo_zapisane(rok, wiersz, miesiac, reczny=False)
    with operacja(conn, kontekst), transakcja(conn):
        place_pit8ar.zapisz_przychod(conn, rok, wiersz, miesiac, kwota)
        dziennik.zapisz(
            conn,
            operacja="pit8ar_przychod",
            encja="pit8ar",
            dane_po={"rok": rok, "wiersz": wiersz, "miesiac": miesiac, "kwota": f"{kwota:.2f}"},
        )


def usun_przychod_pit8ar(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rok: int,
    wiersz: int,
    miesiac: int,
) -> None:
    """Kasuje ręczny wpis przychodu PIT-8AR za wiersz i miesiąc: odwrotność `wpisz_przychod_pit8ar`. Wpis z
    zapisu odsetek albo dywidendy nie jest ręczny i tę drogą się nie kasuje. Odmowa, gdy ręcznego wpisu nie ma.
    Po usunięciu PIT-8AR bierze tę kwotę z zapisu, jeśli zapis jest."""
    kwota = place_pit8ar.przychody_roku(conn, rok).get((wiersz, miesiac))
    if kwota is None:
        raise NieprawidloweDaneError(
            f"Nie ma ręcznego wpisu wiersza {wiersz} za miesiąc {miesiac:02d}.{rok} r. do usunięcia.",
            kod="place.pit8ar_brak_wpisu",
        )
    with operacja(conn, kontekst), transakcja(conn):
        place_pit8ar.usun_przychod(conn, rok, wiersz, miesiac)
        dziennik.zapisz(
            conn,
            operacja="pit8ar_przychod_usuniecie",
            encja="pit8ar",
            dane_przed={"rok": rok, "wiersz": wiersz, "miesiac": miesiac, "kwota": f"{kwota:.2f}"},
        )


def _ryczalt_nierezydenta_miesiecy(conn: sqlite3.Connection, rok: int) -> dict[int, Decimal]:
    """Ryczalt 20 % nierezydentów z zatwierdzonych list za `rok` (wiersz 1), według miesiąca wypłaty. Sumą są
    zaliczki zapisane na pozycjach, już zaokrąglone do złotych jak na liście, więc PIT-8AR zgadza się z listą co do złotego."""
    sumy: dict[int, Decimal] = {}
    for poz in place_pit8ar.pozycje_ryczaltu_nierezydenta_roku(conn, rok):
        miesiac = poz.data_wyplaty.month
        sumy[miesiac] = sumy.get(miesiac, Decimal(0)) + poz.zaliczka
    return sumy


def odczytaj_terminowosc_pit8ar(tekst: str | None, kod: str = "place.pit8ar_terminowosc") -> dict[int, bool]:
    """Odpowiedzi użytkownika „wpłacono w terminie” z tekstu `MM:tak,MM:nie` (MM to miesiąc wypłaty, 1-12).
    Pusty tekst to brak odpowiedzi; wtedy o terminowości decydują zapisane wpłaty. `kod` to kod odmowy
    właściwy dla deklaracji (PIT-8AR albo PIT-4R)."""
    if tekst is None or not tekst.strip():
        return {}
    wynik: dict[int, bool] = {}
    for czesc in tekst.split(","):
        miesiac_tekst, _, odpowiedz = czesc.strip().partition(":")
        miesiac_tekst = miesiac_tekst.strip()
        odpowiedz = odpowiedz.strip().lower()
        if not miesiac_tekst.isdigit() or not 1 <= int(miesiac_tekst) <= 12 or odpowiedz not in ("tak", "nie"):
            raise NieprawidloweDaneError(
                f"Odpowiedź „{czesc.strip()}” nie ma postaci MM:tak albo MM:nie, np. 03:tak,04:nie.",
                kod=kod,
            )
        miesiac = int(miesiac_tekst)
        if miesiac in wynik:
            raise NieprawidloweDaneError(
                f"Miesiąc {miesiac:02d} podano w odpowiedziach o terminowości dwa razy.",
                kod=kod,
            )
        wynik[miesiac] = odpowiedz == "tak"
    return wynik


def _wynagrodzenie_za_miesiac(podatek_grosze: int, rok: int, miesiac: int) -> int:
    """Wynagrodzenie płatnika (zł) za miesiąc wypłaty `miesiac`: stawka z rejestru obowiązująca pierwszego dnia tego
    miesiąca razy pobrany podatek w groszach. Jedna funkcja dla progu terminowości i dla wiersza 37, żeby kwota
    „do wpłaty w terminie” i wynagrodzenie nie rozjechały się."""
    stawka = rejestr_regul.wartosc(rejestr_regul.PIT_WYNAGRODZENIE_PLATNIKA_STAWKA, date(rok, miesiac, 1))
    return _wynagrodzenie_platnika(Decimal(podatek_grosze) / 100, stawka)


def _wplacono_w_terminie(
    conn: sqlite3.Connection,
    rok: int,
    podatek_miesiecy: list[int],
    odpowiedzi: dict[int, bool],
    *,
    rodzaj: str,
    termin_funkcja: Callable[[str], terminarz_model.Termin],
    nazwa: str,
    kod: str,
) -> list[bool]:
    """Czy pobrany podatek za każdy miesiąc wypłat `rok` wpłacono do terminu (art. 28 § 1 Ordynacji podatkowej).

    Źródłem jest zapisana wpłata zaliczki tego rodzaju (`nazwa`: PIT-8AR albo PIT-4) za ten miesiąc, liczona do
    terminu z `termin_funkcja`. Płatnik wpłaca podatek pomniejszony o swoje wynagrodzenie, więc w terminie
    trzeba wpłacić `podatek - wynagrodzenie`. Wpłata w pełnej kwocie, ale po terminie, daje „nie” bez odpowiedzi.
    Wpłata, która razem nie pokrywa tej kwoty, bez odpowiedzi jest odmową: program nie wie, czy reszty nie zapisano,
    i nie przyjmuje po cichu wynagrodzenia 0. Bez zapisanej wpłaty rozstrzyga odpowiedź użytkownika, a bez niej
    odmowa. Odpowiedź sprzeczna z zapisaną wpłatą też jest odmową. Miesiąc bez pobranego podatku nie ma
    wynagrodzenia i nie wymaga odpowiedzi."""
    wynik: list[bool] = []
    brak: list[str] = []
    czesciowe: list[str] = []
    for miesiac in range(1, 13):
        podatek = podatek_miesiecy[miesiac - 1]
        if podatek == 0:
            wynik.append(False)
            continue
        okres = f"{rok:04d}-{miesiac:02d}"
        odpowiedz = odpowiedzi.get(miesiac)
        if okres in podatki_wplaty.okresy_z_wplata(
            conn, rodzaje=(rodzaj,), od=okres, do=okres
        ):
            termin = termin_funkcja(okres).data
            do_terminu = podatki_wplaty.suma_zaplacona_za_okresy_do(
                conn,
                rodzaj=rodzaj,
                rok=rok,
                od_miesiaca=okres,
                do_miesiaca=okres,
                do_dnia=termin,
            )
            # Wszystkie wpłaty za miesiąc, także po terminie: odróżniają wpłatę pełną, ale spóźnioną (rozstrzygnięta)
            # od wpłaty niepełnej (brakuje reszty, której program nie zna).
            wszystkie = podatki_wplaty.suma_zaplacona_za_okresy_do(
                conn,
                rodzaj=rodzaj,
                rok=rok,
                od_miesiaca=okres,
                do_miesiaca=okres,
            )
            wymagane = podatek - _wynagrodzenie_za_miesiac(podatek, rok, miesiac) * 100
            tak = do_terminu * 100 >= wymagane
            if odpowiedz is not None and odpowiedz != tak:
                zapis = (
                    f"wpłynęła w całości do terminu {termin:%d.%m.%Y}"
                    if tak
                    else f"nie wpłynęła w całości do terminu {termin:%d.%m.%Y}"
                )
                raise NieprawidloweDaneError(
                    f"Odpowiedź dla miesiąca {miesiac:02d} mówi „{'tak' if odpowiedz else 'nie'}”, a zapisana "
                    f"wpłata {nazwa} {zapis}. Program nie wybiera między nimi: popraw wpłatę albo odpowiedź.",
                    kod=kod,
                )
            if odpowiedz is None and wszystkie * 100 < wymagane:
                czesciowe.append(
                    f"{miesiac:02d} (zapisano {wszystkie:.2f} zł, do terminu potrzeba {Decimal(wymagane) / 100:.2f} zł)"
                )
            wynik.append(tak)
        elif odpowiedz is None:
            brak.append(f"{miesiac:02d}")
            wynik.append(False)
        else:
            wynik.append(odpowiedz)
    if brak:
        raise NieprawidloweDaneError(
            f"Za miesiące {', '.join(brak)} ({rok} r.) nie ma zapisanej wpłaty {nazwa}, więc program nie wie, czy "
            "wpłacono w terminie. Wynagrodzenie płatnika przysługuje tylko za terminową wpłatę (art. 28 § 1 "
            "Ordynacji podatkowej). Podaj odpowiedź dla każdego z tych miesięcy: MM:tak (wpłacono w terminie) "
            "albo MM:nie (po terminie), np. " + ",".join(f"{m}:tak" for m in brak) + " (CLI: --terminowo).",
            kod=kod,
        )
    if czesciowe:
        raise NieprawidloweDaneError(
            f"Za miesiące ({rok} r.): {'; '.join(czesciowe)}. Zapisana wpłata {nazwa} nie pokrywa podatku "
            "pomniejszonego o wynagrodzenie płatnika, a program nie wie, czy reszta wpłynęła w terminie, więc nie "
            f"przyjmuje wynagrodzenia 0. Dopisz brakującą wpłatę {nazwa}, jeśli wpłynęła w terminie, albo podaj MM:nie "
            "(po terminie) dla tych miesięcy (CLI: --terminowo).",
            kod=kod,
        )
    return wynik


def zbuduj_pit8ar(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, rok: int, dzisiaj: date, terminowosc: str | None = None
) -> tuple[bytes, str]:
    """Plik PIT-8AR za `rok`: wiersze 1 i 6 z zatwierdzonych list, wiersze 14 i 17 z zapisanych odsetek i dywidend,
    pozostałe wiersze z wpisów.

    Zwraca `(xml, wydruk kontrolny)`. Wiersz 6 bierze podatek pobrany na zatwierdzonych listach z ryczałtem. Podatek
    pozostałych wierszy liczy się z stawki z rejestru reguł obowiązującej w miesiącu wypłaty: wiersze 14–16
    zaokrąglają w górę do grosza, pozostałe do złotego. Wynagrodzenie płatnika liczy się z podatku miesiąca w groszach,
    tylko za miesiąc wpłacony w terminie (`terminowosc`, patrz `_wplacono_w_terminie`).
    Odmowa, gdy rok się nie skończył (deklaracja wykazuje kwoty za cały rok), nie ma żadnego
    wpisu ani listy za rok, wpis wiersza 6 i lista z ryczałtem za ten sam miesiąc się powtarzają, albo
    brakuje danych podmiotu lub kodu urzędu skarbowego."""
    if dzisiaj < date(rok + 1, 1, 1):
        raise NieprawidloweDaneError(
            f"Rok {rok} się nie skończył (dziś {dzisiaj.strftime('%d.%m.%Y')}). PIT-8AR wykazuje "
            f"kwoty za cały rok, więc zbuduj go po 31 grudnia {rok}.",
            kod="place.pit8ar",
        )
    _odmow_gdy_robocza_lista_roku(conn, rok, dokument="PIT-8AR", kod="place.pit8ar")
    przychody = place_pit8ar.przychody_roku(conn, rok)
    ryczalt = _ryczalt_zlecen_miesiecy(conn, rok)
    zapisane = zapisane_wiersze_pit8ar_roku(conn, rok=rok)
    nierezydenci = _ryczalt_nierezydenta_miesiecy(conn, rok)
    if not przychody and not ryczalt and not zapisane and not nierezydenci:
        raise NieprawidloweDaneError(
            f"Nie wpisano przychodów PIT-8AR za {rok} r.: nie ma czego wykazać.", kod="place.pit8ar"
        )
    podatki: dict[int, list[int]] = {w: [0] * 12 for w in podatki_pit8ar.WIERSZE}
    for (wiersz, miesiac), kwota in przychody.items():
        if wiersz not in podatki:
            raise NieprawidloweDaneError(
                f"W bazie jest przychód w wierszu {wiersz}, którego program nie wypełnia.",
                kod="place.pit8ar_wiersz",
            )
        if wiersz == podatki_pit8ar.WIERSZ_ZLECEN and miesiac in ryczalt:
            raise _podwojne_zrodlo(rok, miesiac)
        if (wiersz, miesiac) in zapisane:
            raise _podwojne_zrodlo_zapisane(rok, wiersz, miesiac, reczny=True)
        klucz = (
            rejestr_regul.RYCZALT_ZLECENIA_STAWKA
            if wiersz == podatki_pit8ar.WIERSZ_ZLECEN
            else rejestr_regul.PIT_ZRYCZALT_30A_STAWKA
        )
        stawka = rejestr_regul.wartosc(klucz, date(rok, miesiac, 1))
        podatki[wiersz][miesiac - 1] = podatki_pit8ar.podatek_wiersza_grosze(wiersz, kwota, stawka)
    for (wiersz, miesiac), grosze in zapisane.items():
        podatki[wiersz][miesiac - 1] = grosze
    podatek_ryczaltu = lista_plac.podatek_ryczaltu_po_miesiacu_wyplaty(conn)
    for miesiac in ryczalt:
        # Wiersz 6 to podatek pobrany na listach za miesiąc (suma zaliczek pozycji), nie 12 % od sumy przychodu.
        podatki[podatki_pit8ar.WIERSZ_ZLECEN][miesiac - 1] = int(
            podatek_ryczaltu.get(f"{rok}-{miesiac:02d}", Decimal(0)) * 100
        )
    for miesiac, zaliczka in nierezydenci.items():
        podatki[podatki_pit8ar.WIERSZ_NIEREZYDENTA][miesiac - 1] = int(zaliczka * 100)
    podatek_miesiecy = [sum(podatki[w][m] for w in podatki_pit8ar.WIERSZE) for m in range(12)]
    w_terminie = _wplacono_w_terminie(
        conn,
        rok,
        podatek_miesiecy,
        odczytaj_terminowosc_pit8ar(terminowosc),
        rodzaj=podatki_wplaty.RODZAJ_ZALICZKA_PIT8AR,
        termin_funkcja=terminarz_model.termin_pit8ar_zlecen,
        nazwa="PIT-8AR",
        kod="place.pit8ar_terminowosc",
    )
    wynagrodzenia = [
        _wynagrodzenie_za_miesiac(podatek_miesiecy[m], rok, m + 1) if w_terminie[m] else 0 for m in range(12)
    ]

    platnik: pit4r.Platnik
    if cfg.forma_prawna == "jdg":
        platnik = pit4r.PlatnikFizyczny(
            nip=cfg.firma_nip,
            imie=cfg.podatnik_imie,
            nazwisko=cfg.podatnik_nazwisko,
            data_urodzenia=cfg.podatnik_data_urodzenia,
        )
    else:
        platnik = pit4r.PlatnikNiefizyczny(nip=cfg.firma_nip, pelna_nazwa=cfg.firma_nazwa)

    kod_urzedu = podatki_profil.kod_urzedu_dla_okresu(
        cfg,
        conn,
        pierwszy_dzien_okresu=date(rok, 1, 1),
        ostatni_dzien_okresu=date(rok, 12, 31),
        data_wytworzenia=dzisiaj,
    )
    xml = podatki_pit8ar.buduj_xml(
        rok=rok,
        platnik=platnik,
        kod_urzedu=kod_urzedu,
        podatki=podatki,
        wynagrodzenia=wynagrodzenia,
        katalog_xsd=cfg.sciezka("xsd"),
    )
    return xml, podatki_pit8ar.wydruk_kontrolny(rok, podatki, wynagrodzenia)


def przychody_pit8ar(conn: sqlite3.Connection, rok: int) -> dict[tuple[int, int], Decimal]:
    """Wpisane kwoty PIT-8AR za rok według pary (wiersz, miesiąc); do wyświetlenia, bez liczenia."""
    return place_pit8ar.przychody_roku(conn, rok)


@dataclass(frozen=True)
class PlikPit8ar:
    """Zapisany XML PIT-8AR za rok: ścieżka na dysku programu, SHA-256 pliku i wydruk kontrolny."""

    rok: int
    sciezka: Path
    sha256: str
    wydruk: str


def zapisz_pit8ar(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rok: int,
    dzisiaj: date,
    terminowosc: str | None = None,
) -> PlikPit8ar:
    """XML PIT-8AR z `zbuduj_pit8ar` (XSD sprawdzony przed zapisem) w `biezace/<rok>/pit8ar/`.

    Nazwa zaczyna się od SHA-256 treści, jak przy PIT-4R. Odmowa `zbuduj_pit8ar` zostawia
    katalog nietknięty. Zapisany plik zostawia wpis `pit8ar_zapisany`."""
    xml, wydruk = zbuduj_pit8ar(cfg, conn, rok=rok, dzisiaj=dzisiaj, terminowosc=terminowosc)
    skrot = hashlib.sha256(xml).hexdigest()
    uslugi_zlozenia.sprawdz_ponowne_zlozenie(
        conn, warunek=zlozenia_model.WARUNEK_PIT8AR, dokument="PIT-8AR", rok=rok, xml=xml, wydruk=wydruk
    )
    katalog = cfg.sciezka("biezace") / str(rok) / "pit8ar"
    sciezka = katalog / f"{skrot[:12]}-PIT-8AR_{rok}.xml"
    _zapisz_deklaracje(
        cfg, conn, kontekst=kontekst, rodzaj="pit8ar", rok=rok, katalog=katalog, sciezka=sciezka, xml=xml, skrot=skrot
    )
    return PlikPit8ar(rok=rok, sciezka=sciezka, sha256=skrot, wydruk=wydruk)


@dataclass(frozen=True)
class WierszPit11:
    """Osoba z zatwierdzoną wypłatą w roku i stan jej informacji PIT-11. Bez PESEL-u."""

    ubezpieczony_id: int
    imie: str
    nazwisko: str
    pesel_zamaskowany: str
    adres_wpisany: bool
    kod_urzedu: str | None
    wydana: bool


@dataclass(frozen=True)
class WynikWystawieniaPit11:
    """Wynik „wystaw PIT-11”. `pominiete` to osoby z już wydaną informacją, które wystawienie zbiorcze (bez PESEL-u)
    pominęło i wymieniło w wyniku, zamiast odmawiać całej partii. Po PESEL-u taka osoba to odmowa.
    `zablokowane` to osoby, dla których zbiorcze wystawienie nie wystawiło informacji z powodu blokady
    (przychód PPK bez listy, ekwiwalent sprzed poprawki, pozycja bez rodzaju umowy, dzieło z prawami
    autorskimi); z powodem, bez PESEL-u."""

    wyniki: tuple[WynikPit11, ...]
    pominiete: tuple[WierszPit11, ...]
    zablokowane: tuple[ZablokowanaPit11, ...]


@dataclass(frozen=True)
class ZablokowanaPit11:
    """Osoba, dla której zbiorcze wystawienie nie wystawiło PIT-11, bo jej przychodu nie da się wykazać.
    `powod` mówi, co uzupełnić. Bez PESEL-u."""

    ubezpieczony_id: int
    imie: str
    nazwisko: str
    pesel_zamaskowany: str
    powod: str


def _powod_bez_rodzaju(rok: int, pozycje: list[place_pit11.PozycjaRoku]) -> str:
    wykaz = ", ".join(f"nr {p.pozycja_id} (lista za {p.miesiac_naleznosci})" for p in pozycje)
    polecenia = "; ".join(f"`place lista pozycja-rodzaj --id {p.pozycja_id} --rodzaj R`" for p in pozycje)
    return (
        f"PIT-11 za {rok} r. dla tej osoby nie powstaje: pozycje {wykaz} nie mają rodzaju umowy (sprzed migracji 0343 "
        "albo rodzaj zmieniono na karcie po naliczeniu). Program go nie zgaduje. Wpisz rodzaj: "
        f"{polecenia}, a potem wystaw PIT-11 ponownie."
    )


def _powod_bez_autorskich(rok: int, pozycje: list[place_pit11.PozycjaRoku]) -> str:
    wykaz = ", ".join(f"nr {p.pozycja_id} (lista za {p.miesiac_naleznosci})" for p in pozycje)
    polecenia = "; ".join(f"`place lista pozycja-autorskie --id {p.pozycja_id} --kwota K`" for p in pozycje)
    return (
        f"PIT-11 za {rok} r. dla tej osoby nie powstaje: pozycje {wykaz} mają KUP z praw autorskich, a kwoty brutto "
        "z tych praw nie ma w programie (pozycje sprzed migracji 0343). Program nie wylicza jej z KUP. Wpisz kwotę "
        f"z dokumentów: {polecenia}, a potem wystaw PIT-11 ponownie."
    )


def _powod_dziela(rok: int, pozycje: list[place_pit11.PozycjaRoku]) -> str:
    wykaz = ", ".join(f"lista za {p.miesiac_naleznosci} (pozycja nr {p.pozycja_id})" for p in pozycje)
    return (
        f"PIT-11 za {rok} r. dla tej osoby nie powstaje: dzieło z przeniesieniem praw autorskich ({wykaz}) idzie do "
        "wiersza 9 (prawa z art. 18 ustawy o PIT), a program nie dzieli zaliczki ani KUP między wiersz 6 i wiersz 9. "
        "Rozliczenie tej osoby trzeba przygotować ręcznie."
    )


def wiersze_pit11(conn: sqlite3.Connection, rok: int) -> tuple[WierszPit11, ...]:
    """Stan PIT-11 za `rok` na osobę z zatwierdzonymi wypłatami: adres, kod urzędu i czy
    informacja już wydana. Brak adresu albo urzędu widać tu przed `wystaw_pit11`, która
    odmawia całej partii."""
    wiersze: list[WierszPit11] = []
    for osoba_id in sorted({p.ubezpieczony_id for p in place_pit11.pozycje_zatwierdzone_roku(conn, rok)}):
        dane = place_pit11.dane_osoby(conn, osoba_id)
        if dane is None:
            raise NieprawidloweDaneError("Nie ma osoby w kartotece.", kod="place.osoba")
        imie, nazwisko, pesel = dane
        adres = place_pit11.adres_osoby(conn, osoba_id)
        wiersze.append(
            WierszPit11(
                ubezpieczony_id=osoba_id,
                imie=imie,
                nazwisko=nazwisko,
                pesel_zamaskowany=podatki_ubezpieczenie.maskuj_pesel(pesel),
                adres_wpisany=adres.adres is not None,
                kod_urzedu=adres.kod_urzedu,
                wydana=place_pit11.informacja_wydana(conn, rok, osoba_id),
            )
        )
    return tuple(wiersze)


#: Stopnie z orzeczenia, które wchodzą do znacznika. Zapis stopnia z kodu tytułu (0 do 4) to inna wartość
#: i inne pole karty osoby; znacznik zna tylko stopnie z orzeczenia, bo tak wymaga wskaźnik zatrudnienia.
STOPNIE_ZNACZNIKA: tuple[str, ...] = ("lekki", "umiarkowany", "znaczny")


def zapisz_znacznik_niepelnosprawnosci(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    pesel_tekst: str,
    stopien_tekst: str,
    od_tekst: str,
    do_tekst: str | None,
    podstawa: str,
) -> int:
    """Znacznik niepełnosprawności pracownika z oknem dat i podstawą. Osoba wchodzi do wskaźnika
    zatrudnienia (art. 21 ust. 1 ustawy o rehabilitacji) tylko w miesiącach, które przypadają w oknie.
    Bez podstawy znacznik nie zapisuje się: wskaźnik bez orzeczenia byłby zgadywaniem."""
    pesel = kartoteka.sprawdz_pesel(pesel_tekst)
    stopien = stopien_tekst.strip().lower()
    if stopien not in STOPNIE_ZNACZNIKA:
        raise NieprawidloweDaneError(
            "Stopień w znaczniku: lekki, umiarkowany albo znaczny (z orzeczenia).", kod="place.znacznik"
        )
    if not podstawa.strip():
        raise NieprawidloweDaneError(
            "Podaj podstawę znacznika: numer orzeczenia albo decyzji, z której wynika stopień. "
            "Znacznik bez podstawy nie trafia do wskaźnika.",
            kod="place.znacznik",
        )
    od = _data(od_tekst, "Od kiedy")
    do = _data_do(do_tekst, "Do kiedy")
    if do is not None and do < od:
        raise NieprawidloweDaneError("Data końca znacznika jest wcześniejsza niż jego początek.", kod="place.okres")
    osoba = kartoteka.znajdz_osobe(conn, pesel)
    if osoba is None:
        raise NieprawidloweDaneError(
            "Nie ma takiej osoby w kartotece. Najpierw dodaj jej umowę płacową.", kod="place.osoba"
        )
    ubezpieczony_id, imie, nazwisko, _ = osoba
    with operacja(conn, kontekst), transakcja(conn):
        try:
            id_nowy = kartoteka.wstaw_znacznik(
                conn,
                ubezpieczony_id=ubezpieczony_id,
                stopien=stopien,
                od=od,
                do=do,
                podstawa=podstawa.strip(),
            )
        except sqlite3.IntegrityError as blad:
            raise NieprawidloweDaneError(f"Baza odrzuciła znacznik: {blad}", kod="place.znacznik") from blad
        dziennik.zapisz(
            conn,
            operacja="znacznik_niepelnosprawnosci_zapisany",
            encja="znacznik_niepelnosprawnosci",
            encja_id=id_nowy,
            dane_po={
                "osoba": f"{imie} {nazwisko}",
                "stopien": stopien,
                "od": od.isoformat(),
                "do": None if do is None else do.isoformat(),
                "podstawa": podstawa.strip(),
            },
        )
    return id_nowy


def _znacznik_do_zmiany(conn: sqlite3.Connection, znacznik_id: int) -> kartoteka.ZnacznikNiepelnosprawnosci:
    znacznik = kartoteka.pobierz_znacznik(conn, znacznik_id)
    if znacznik is None:
        raise NieprawidloweDaneError("Nie ma takiego znacznika niepełnosprawności.", kod="place.znacznik")
    return znacznik


def zamknij_znacznik_niepelnosprawnosci(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    znacznik_id: int,
    do_tekst: str,
) -> None:
    """Zamyka znacznik otwarty (bez końca) ostatnim dniem okna, włącznie. Znacznik z końcem zmienia się
    przez usunięcie błędnego wpisu i nowy, żeby ślad w dzienniku pokazywał jedną zmianę naraz."""
    znacznik = _znacznik_do_zmiany(conn, znacznik_id)
    if znacznik.do is not None:
        raise NieprawidloweDaneError(
            f"Znacznik nr {znacznik_id} ma już koniec ({znacznik.do.isoformat()}). "
            "Błędny wpis usuń i wpisz poprawny.",
            kod="place.znacznik",
        )
    do = _data(do_tekst, "Do kiedy")
    if do < znacznik.od:
        raise NieprawidloweDaneError("Data końca znacznika jest wcześniejsza niż jego początek.", kod="place.okres")
    with operacja(conn, kontekst), transakcja(conn):
        try:
            kartoteka.ustaw_koniec_znacznika(conn, znacznik_id, do)
        except sqlite3.IntegrityError as blad:
            raise NieprawidloweDaneError(f"Baza odrzuciła zamknięcie znacznika: {blad}", kod="place.znacznik") from blad
        dziennik.zapisz(
            conn,
            operacja="znacznik_niepelnosprawnosci_zamkniety",
            encja="znacznik_niepelnosprawnosci",
            encja_id=znacznik_id,
            dane_przed={"do": None},
            dane_po={"do": do.isoformat()},
        )


def usun_znacznik_niepelnosprawnosci(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, znacznik_id: int, powod: str
) -> None:
    """Usuwa błędny znacznik. Ze śladem w dzienniku: stopień, okno i podstawa trafiają do `dane_przed`, a powód
    do `dane_po`. Powód jest obowiązkowy, bo wskaźnik PFRON liczy się z wpisów w chwili wyliczenia, więc
    zniknięcie wpisu bez wyjaśnienia zmieniłoby wynik."""
    if not powod.strip():
        raise NieprawidloweDaneError(
            "Podaj powód usunięcia znacznika: program zapisuje go w dzienniku.", kod="place.znacznik"
        )
    znacznik = _znacznik_do_zmiany(conn, znacznik_id)
    with operacja(conn, kontekst), transakcja(conn):
        kartoteka.usun_znacznik(conn, znacznik_id)
        dziennik.zapisz(
            conn,
            operacja="znacznik_niepelnosprawnosci_usuniety",
            encja="znacznik_niepelnosprawnosci",
            encja_id=znacznik_id,
            dane_przed={
                "osoba": f"{znacznik.imie} {znacznik.nazwisko}",
                "stopien": znacznik.stopien,
                "od": znacznik.od.isoformat(),
                "do": None if znacznik.do is None else znacznik.do.isoformat(),
                "podstawa": znacznik.podstawa,
            },
            dane_po={"powod": powod.strip()},
        )


def ustaw_zfss_dobrowolny(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, wlaczony: bool
) -> None:
    """Wybór Zakładowego Funduszu Świadczeń Socjalnych na wniosek pracodawcy. Dla firmy poniżej progu
    z art. 3 ust. 1 ustawy o ZFŚS to jedyna droga, żeby fundusz i jego odpis pojawiły się w programie."""
    with operacja(conn, kontekst), transakcja(conn):
        przed = kartoteka.zfss_dobrowolny(conn)
        kartoteka.ustaw_zfss_dobrowolny(conn, wlaczony)
        dziennik.zapisz(
            conn,
            operacja="zfss_dobrowolny_ustawiony",
            encja="zfss_fundusz",
            encja_id=1,
            dane_przed={"dobrowolny": przed},
            dane_po={"dobrowolny": wlaczony},
        )


def zestawienie_pfron(
    conn: sqlite3.Connection,
    okres: str,
    *,
    etaty_wylaczone: str | None,
    etaty_wylaczone_z_orzeczeniem: str | None,
) -> place_pfron.WplataPfron:
    """Wpłata na PFRON za `okres` (RRRR-MM) z etatów kartoteki. Tylko odczyt: zestawienie do przepisania
    do DEK-I-0, bez pliku, bo program nie ma schematu tej deklaracji.

    Etaty osób wyłączonych ze stanu (art. 21 ust. 5 ustawy o rehabilitacji: urlopy bezpłatne, wychowawcze,
    rodzicielskie i inne z listy) kartoteka nie zna, więc podaje je człowiek za miesiąc, np. „2” albo „0,5”.
    Gdy stan bez wyłączeń sięga progu, a liczby nie ma, odmowa z pytaniem: program nie liczy wpłaty na zgadywanie.

    Osoby z orzeczeniem wyjęte z tych etatów podaje się osobno (`etaty_wylaczone_z_orzeczeniem`): wychodzą też
    z licznika niepełnosprawnych, więc bez tej liczby wpłaty nie ma jak policzyć."""
    pierwszy, ostatni = kartoteka.granice_miesiaca(okres)
    zatrudnienie = place_pfron.zaokraglij_etaty(kartoteka.etaty_w_okresie(conn, pierwszy, ostatni))
    niepelnosprawni = place_pfron.zaokraglij_etaty(kartoteka.etaty_niepelnosprawnych_w_okresie(conn, pierwszy, ostatni))
    wylaczone = _etaty_wylaczone(okres, etaty_wylaczone, zatrudnienie, pierwszy)
    return place_pfron.oblicz(
        okres=okres,
        etaty_zatrudnienia=zatrudnienie,
        etaty_niepelnosprawnych=niepelnosprawni,
        dzien=pierwszy,
        wylaczone_etaty=wylaczone,
        wylaczone_z_orzeczeniem=_etaty_wylaczone_z_orzeczeniem(
            okres, etaty_wylaczone_z_orzeczeniem, zatrudnienie, wylaczone, niepelnosprawni, pierwszy
        ),
        niepelnosprawni_ze_stopniem=kartoteka.niepelnosprawni_ze_stopniem_w_okresie(conn, pierwszy, ostatni),
    )


def _etaty_wylaczone_z_orzeczeniem(
    okres: str,
    tekst: str | None,
    zatrudnienie: Decimal,
    wylaczone: Decimal,
    niepelnosprawni: Decimal,
    dzien: date,
) -> Decimal:
    """Ile z wyłączonych etatów to osoby z orzeczeniem na urlopie bezpłatnym. Tekst, gdy jest, sprawdza się
    wobec wyłączonych i licznika niepełnosprawnych. Pusty tekst to zero tylko wtedy, gdy nikogo nie wyłączono
    albo po wyłączeniach stan i tak jest poniżej progu. W pozostałych wypadkach to odmowa z pytaniem."""
    skutek = place_pfron.wylaczenia_maja_skutek(zatrudnienie, wylaczone, dzien)
    if tekst is None or not tekst.strip():
        if wylaczone == 0 or not skutek:
            return Decimal("0")
        raise NieprawidloweDaneError(
            f"Za {okres} wyłączono {wylaczone} etatów, a program nie wie, ile z nich to osoby z orzeczeniem. "
            "Podaj tę liczbę w polu „z orzeczeniem” (art. 21 ust. 5 ustawy o rehabilitacji), gdy takich nie było, podaj 0.",
            kod="place.pfron_wylaczenia",
        )
    try:
        wartosc = Decimal(tekst.strip().replace(",", "."))
    except InvalidOperation as blad:
        raise NieprawidloweDaneError(
            f"Liczba etatów osób z orzeczeniem {tekst.strip()!r} nie jest liczbą: podaj np. 0, 1 albo 0,5.",
            kod="place.pfron_wylaczenia",
        ) from blad
    if not wartosc.is_finite() or wartosc < 0 or wartosc > wylaczone:
        raise NieprawidloweDaneError(
            f"Etatów osób z orzeczeniem nie może być mniej niż 0 ani więcej niż wyłączonych {wylaczone} "
            f"(podano {tekst.strip()}).",
            kod="place.pfron_wylaczenia",
        )
    if wartosc > niepelnosprawni:
        raise NieprawidloweDaneError(
            f"Etatów osób z orzeczeniem nie może być więcej niż osob niepełnosprawnych {niepelnosprawni} "
            f"(podano {tekst.strip()}).",
            kod="place.pfron_wylaczenia",
        )
    return wartosc


def _etaty_wylaczone(okres: str, tekst: str | None, zatrudnienie: Decimal, dzien: date) -> Decimal:
    """Liczba etatów osób wyłączonych za `okres`. Brak liczby przy stanie od progu to odmowa z pytaniem."""
    if tekst is None or not tekst.strip():
        if place_pfron.wymaga_wylaczen(zatrudnienie, dzien):
            raise NieprawidloweDaneError(
                f"Za {okres} stan etatów bez wyłączeń to {zatrudnienie}, a to sięga progu wpłaty na PFRON. "
                "Program nie wie, ile etatów osób wyłączono ze stanu (art. 21 ust. 5 ustawy o rehabilitacji), "
                "więc nie policzy wpłaty. Podaj liczbę etatów tych osób za miesiąc; gdy takich nie było, podaj 0.",
                kod="place.pfron_wylaczenia",
            )
        return Decimal("0")
    try:
        wartosc = Decimal(tekst.strip().replace(",", "."))
    except InvalidOperation as blad:
        raise NieprawidloweDaneError(
            f"Liczba etatów osób wyłączonych {tekst.strip()!r} nie jest liczbą: podaj np. 0, 2 albo 0,5.",
            kod="place.pfron_wylaczenia",
        ) from blad
    if not wartosc.is_finite() or wartosc < 0 or wartosc > zatrudnienie:
        raise NieprawidloweDaneError(
            f"Etatów osób wyłączonych nie może być mniej niż 0 ani więcej niż stan {zatrudnienie} "
            f"(podano {tekst.strip()}).",
            kod="place.pfron_wylaczenia",
        )
    return wartosc


@dataclass(frozen=True)
class ZestawienieZfss:
    rok: int
    etaty_na_1_stycznia: Decimal
    #: `None`, gdy żaden miesiąc roku jeszcze się nie zaczął: przeciętnej nie ma z czego policzyć.
    etaty_przecietne: Decimal | None
    odpis: place_zfss.Odpis
    #: Rok jeszcze trwa: miesiące od bieżącego liczą się z planu (stan etatów na dzień obliczeń), a kwotę trzeba
    #: skorygować do faktycznej przeciętnej w końcu roku (§ 1 i § 3 ust. 1 rozporządzenia MPiPS z 9.03.2009).
    planowana: bool = False


def zestawienie_zfss(conn: sqlite3.Connection, rok: int, *, dzisiaj: date) -> ZestawienieZfss:
    """Odpis na ZFŚS za `rok`: obowiązek z etatów na 1 stycznia, przeciętna liczba etatów i kwoty rat.

    Przeciętna to suma przeciętnych liczb etatów z 12 miesięcy podzielona przez 12 (§ 3 ust. 1 rozporządzenia
    MPiPS z 9.03.2009, Dz.U. 2009 nr 43 poz. 349). Miesiąc zakończony wchodzi z faktycznym stanem dni tego miesiąca,
    bieżący i przyszłe z planu: stanu etatów na dzień obliczeń. Brak obwieszczenia GUS dla roku poprzedniego to
    wyjątek z rejestru, nie zero.

    Osoby ze znacznikiem FEP (prace w szczególnych warunkach) mają odpis 50 % podstawy (art. 5 ust. 3 ustawy o ZFŚS),
    a program nie rozdziela etatów na zwykłe i FEP, więc przy takim znaczniku w roku, w którym odpis powstaje, odmawia kwoty."""
    styczen = date(rok, 1, 1)
    etaty_1 = kartoteka.etaty_w_okresie(conn, styczen, styczen)
    obowiazkowy = place_zfss.obowiazek(etaty_1, dzien=styczen)
    dobrowolny = kartoteka.zfss_dobrowolny(conn)
    # Bez obowiązku i bez wyboru funduszu odpisu nie ma (art. 3 ust. 1 ustawy o ZFŚS), więc FEP nie jest tu powodem odmowy.
    if (obowiazkowy or dobrowolny) and kartoteka.fep_w_roku(conn, rok):
        raise NieprawidloweDaneError(
            f"Za {rok} są pracownicy ze znacznikiem FEP. Dla nich odpis to 50 % podstawy (art. 5 ust. 3 ustawy o ZFŚS), "
            "a program nie rozdziela etatów na zwykłe i FEP, więc nie liczy odpisu. Wyliczenie trzeba zrobić z tym rozdziałem.",
            kod="place.zfss_fep",
        )
    if styczen > dzisiaj:
        odpis = place_zfss.bez_odpisu(
            rok,
            Decimal("0"),
            f"rok {rok} jeszcze się nie zaczął, przeciętna liczba etatów nie ma z czego powstać",
        )
        return ZestawienieZfss(rok, etaty_1, None, odpis)
    plan = kartoteka.etaty_w_okresie(conn, dzisiaj, dzisiaj)
    suma = Decimal("0")
    for miesiac in range(1, 13):
        pierwszy, ostatni = kartoteka.granice_miesiaca(f"{rok:04d}-{miesiac:02d}")
        if ostatni < dzisiaj:
            suma += kartoteka.etaty_w_okresie(conn, pierwszy, ostatni)
        else:
            suma += plan
    przecietne = suma / 12
    planowana = date(rok, 12, 31) >= dzisiaj
    odpis = place_zfss.odpis(
        rok=rok,
        etaty_przecietne=przecietne,
        etaty_na_1_stycznia=etaty_1,
        obowiazkowy=obowiazkowy,
        dobrowolny=dobrowolny,
    )
    return ZestawienieZfss(rok, etaty_1, przecietne, odpis, planowana=planowana)
