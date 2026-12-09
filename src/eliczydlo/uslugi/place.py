"""Usługa kartoteki płacowej: osoby zgłaszane przez płatnika, ich umowy i
stopa wypadkowa płatnika.

Jedyna droga zapisu dla CLI, okna i strony. Każda odmowa jest sprawdzana
PRZED pierwszym zapisem; zapis, zakończenie i korekta idą w jednej transakcji
z dziennikiem, więc odmowa nie zostawia połowy zmiany. Zmiana wiersza, który
okres już rozliczony w DRA używa, to odmowa z nazwanym okresem: złożonej DRA
program nie przerabia.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.transakcja import transakcja
from eliczydlo.place import kartoteka
from eliczydlo.place.kartoteka import StopaWypadkowa as StopaWypadkowa
from eliczydlo.place.kartoteka import UmowaPlacowa as UmowaPlacowa
from eliczydlo.podatki import kody_tytulu
from eliczydlo.podatki import ubezpieczenie as podatki_ubezpieczenie
from eliczydlo.uslugi import zlozenia as uslugi_zlozenia
from eliczydlo.uslugi.wejscie import operacja

#: Kanał złożenia DRA w rejestrze `zlozenie` (ten sam, którego używa `uslugi.zus`).
KANAL_DRA = "zus_dra"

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


def _sprawdz_dra(
    conn: sqlite3.Connection,
    *,
    przed: tuple[date, date | None] | None,
    po: tuple[date, date | None] | None,
) -> None:
    """Odmowa, gdy zmiana dotyka okresu rozliczonego w DRA.

    Okres rozliczony to okres ze złożeniem DRA, którego stan nie jest `odrzucone`.
    Zmiana dotyka okresu, gdy przedział wiersza sprzed zmiany albo po niej go
    obejmuje. Odmowa nazywa najwcześniejszy taki okres. `przed=None` to nowy wiersz."""
    okresy = sorted(
        {
            z.okres
            for z in uslugi_zlozenia.lista(conn, kanal=KANAL_DRA)
            if z.okres and z.status != STAN_ODRZUCONE
        }
    )
    for okres in okresy:
        pierwszy, ostatni = kartoteka.granice_miesiaca(okres)
        if (przed is not None and _nachodzi(*przed, pierwszy, ostatni)) or (
            po is not None and _nachodzi(*po, pierwszy, ostatni)
        ):
            raise NieprawidloweDaneError(
                f"Okres {okres} jest rozliczony w DRA (złożenie jest w rejestrze) i używa tej "
                "pozycji. Zmiana jest zablokowana, a złożona DRA zostaje bez zmian. Korekta DRA "
                "jest poza zakresem programu.",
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

    if ppk not in kartoteka.PPK_OBSLUGIWANE:
        raise NieprawidloweDaneError(
            f"PPK „{ppk}” nie jest obsługiwane: program przyjmuje tylko „nie_uczestniczy”.",
            kod="place.ppk",
        )

    if dobrowolne_chorobowe and rodzaj != "umowa_zlecenia":
        raise NieprawidloweDaneError(
            "Dobrowolne chorobowe dotyczy wyłącznie umowy zlecenia.", kod="place.zakres"
        )

    oczekiwany_kod = kartoteka.kod_tytulu_dla(rodzaj, wynagradzany=wynagradzany)
    kod_zapisany: str | None
    if oczekiwany_kod is None:
        if kod_tytulu is not None and kod_tytulu.strip():
            raise NieprawidloweDaneError(
                "Nieodpłatne powołanie nie ma kodu tytułu: taka osoba nie podlega "
                "składkom u tego płatnika. Zostaw kod pusty.",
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
    wyłącza emerytalne, rentowe i wypadkowe tylko w całym okresie przed jego 26. urodzinami,
    więc umowa bez daty końca albo sięgająca tych urodzin to odmowa, a nie zgadywanie."""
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
        raise NieprawidloweDaneError(kartoteka.KOMUNIKAT_ZBIEG_Z_ETATEM, kod="place.oswiadczenie")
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
    oswiadczenie: str | None,
    oswiadczenie_data: date | None,
    zakres: tuple[str, ...],
) -> dict[str, object]:
    """Stan umowy do dziennika. PESEL tu nie trafia."""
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
        "oswiadczenie": oswiadczenie,
        "oswiadczenie_data": None if oswiadczenie_data is None else oswiadczenie_data.isoformat(),
        "zakres": list(zakres),
    }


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
    )
    osoba = kartoteka.znajdz_osobe(conn, pola.pesel)
    if osoba is not None:
        if osoba[3] != "pracownik":
            raise NieprawidloweDaneError(
                f"Ten PESEL jest już w kartotece z rolą „{osoba[3]}”. Umowę płacową "
                "można wpisać tylko dla osoby z rolą „pracownik”.",
                kod="place.osoba",
            )
        _sprawdz_nakladanie(conn, osoba[0], rodzaj, pola.od, pola.do, pomin_id=None)
    _sprawdz_dra(conn, przed=None, po=(pola.od, pola.do))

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
                ubezpieczony_id=ubezpieczony_id,
                rodzaj=rodzaj,
                od=pola.od,
                do=pola.do,
                wynagradzany=wynagradzany,
                kod_tytulu=pola.kod,
                kup=kup,
                pit2=pit2,
                ppk=ppk,
                oswiadczenie=pola.oswiadczenie,
                oswiadczenie_data=pola.oswiadczenie_data,
                zakres=pola.zakres,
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
                rodzaj=rodzaj,
                od=pola.od,
                do=pola.do,
                wynagradzany=wynagradzany,
                kod=pola.kod,
                kup=kup,
                pit2=pit2,
                ppk=ppk,
                oswiadczenie=pola.oswiadczenie,
                oswiadczenie_data=pola.oswiadczenie_data,
                zakres=pola.zakres,
            ),
        )
        return id_nowy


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
) -> None:
    """Korekta umowy: wszystkie pola poza osobą, z tymi samymi odmowami co przy zapisie.
    Zmiana, która dotyka okresu rozliczonego w DRA, jest odmową z nazwanym okresem."""
    stara = kartoteka.pobierz_umowe(conn, umowa_id)
    if stara is None:
        raise NieprawidloweDaneError(f"Nie ma umowy nr {umowa_id}.", kod="place.umowa")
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
    )
    _sprawdz_nakladanie(conn, stara.ubezpieczony_id, rodzaj, pola.od, pola.do, pomin_id=umowa_id)
    _sprawdz_dra(conn, przed=(stara.obowiazuje_od, stara.obowiazuje_do), po=(pola.od, pola.do))

    with operacja(conn, kontekst), transakcja(conn):
        try:
            kartoteka.aktualizuj_umowe(
                conn,
                umowa_id,
                rodzaj=rodzaj,
                od=pola.od,
                do=pola.do,
                wynagradzany=wynagradzany,
                kod_tytulu=pola.kod,
                kup=kup,
                pit2=pit2,
                ppk=ppk,
                oswiadczenie=pola.oswiadczenie,
                oswiadczenie_data=pola.oswiadczenie_data,
                zakres=pola.zakres,
            )
        except sqlite3.IntegrityError as blad:
            raise NieprawidloweDaneError(f"Baza odrzuciła korektę: {blad}", kod="place.baza") from blad
        dziennik.zapisz(
            conn,
            operacja="umowa_placowa_skorygowana",
            encja="umowa_placowa",
            encja_id=umowa_id,
            dane_przed=_slownik_umowy(
                ubezpieczony_id=stara.ubezpieczony_id,
                rodzaj=stara.rodzaj,
                od=stara.obowiazuje_od,
                do=stara.obowiazuje_do,
                wynagradzany=stara.wynagradzany,
                kod=stara.kod_tytulu,
                kup=stara.kup,
                pit2=stara.pit2,
                ppk=stara.ppk,
                oswiadczenie=stara.oswiadczenie,
                oswiadczenie_data=stara.oswiadczenie_data,
                zakres=stara.zakres,
            ),
            dane_po=_slownik_umowy(
                ubezpieczony_id=stara.ubezpieczony_id,
                rodzaj=rodzaj,
                od=pola.od,
                do=pola.do,
                wynagradzany=wynagradzany,
                kod=pola.kod,
                kup=kup,
                pit2=pit2,
                ppk=ppk,
                oswiadczenie=pola.oswiadczenie,
                oswiadczenie_data=pola.oswiadczenie_data,
                zakres=pola.zakres,
            ),
        )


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
    _sprawdz_dra(conn, przed=(umowa.obowiazuje_od, None), po=(umowa.obowiazuje_od, do))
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
    stopa = kartoteka.normalizuj_stope(stopa_tekst)
    if not podstawa.strip():
        raise NieprawidloweDaneError(
            "Podaj źródło stopy (" + PODPOWIEDZ_ZRODLA_STOPY + "). Stopa bez źródła "
            "nie trafia do programu.",
            kod="place.stopa",
        )
    od = _data(obowiazuje_od_tekst, "Obowiązuje od")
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
    _sprawdz_dra(conn, przed=None, po=(od, do))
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
    _sprawdz_dra(conn, przed=(stara.obowiazuje_od, stara.obowiazuje_do), po=(od, do))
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
    _sprawdz_dra(conn, przed=(stara.obowiazuje_od, None), po=(stara.obowiazuje_od, do))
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


def lista_umow_placowych(conn: sqlite3.Connection) -> list[UmowaPlacowa]:
    return kartoteka.lista_umow(conn)


def lista_stop_wypadkowych(conn: sqlite3.Connection) -> list[StopaWypadkowa]:
    return kartoteka.lista_stop(conn)
