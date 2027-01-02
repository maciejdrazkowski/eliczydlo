"""Usługa zmiany profilu VAT, podatku i księgi.

Każdy zapis składa cechy firmy na dzień zmiany z nowych i niezmienionych pól, zanim cokolwiek zapisze.
Okna zapisuje `silnik.baza.okno.zmien_od`. `zmien_profil_pit` i `zmien_ksiege` działają w transakcji
wołającego, pozostałe zapisy otwierają własną.
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date

from eliczydlo.moduly.rdzen import baza_profile
from eliczydlo.moduly.rdzen.baza_zlozenia import zlozenia_czynne
from eliczydlo.moduly.rdzen.dane_firma import Czestotliwosc, StatusRejestracji, TrybZaliczekPit, ZmienionyProfil
from eliczydlo.moduly.rdzen.dane_profile import (
    PodgladProfilu,
    SkutekWstecz,
    WynikProfilu,
    ZakresZmiany,
    ZlozonyMiesiac,
    ZmienKsiege,
    ZmienPit,
    ZmienPodatek,
    ZmienVat,
)
from eliczydlo.moduly.rdzen.dane_zlozenia import StatusZlozenia
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.baza.klasy import SqlWartosc
from eliczydlo.silnik.firma import DOPUSZCZALNE, Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.transakcja import transakcja, wymagaj_aktywnej

KODY_ODMOW: tuple[str, ...] = (
    "rdzen.uklad_nieobslugiwany",
    "rdzen.vat_brak_czestotliwosci",
    "rdzen.vat_brak_metody",
    "rdzen.profil_bez_zmian",
)

_OPERACJA_VAT = "rdzen.profil_vat_zmien"
_OPERACJA_PIT = "rdzen.profil_pit_zmien"
_OPERACJA_KSIEGA = "rdzen.profil_ksiega_zmien"
_OPERACJA_PODATEK = "rdzen.forma_zmien"

_STATUS_VAT_DB: dict[StatusRejestracji, str] = {
    StatusRejestracji.CZYNNY: "czynny",
    StatusRejestracji.ZWOLNIONY: "zwolniony",
    StatusRejestracji.NIEZAREJESTROWANY: "niezarejestrowany",
}
_CZESTOTLIWOSC_DB: dict[Czestotliwosc, str] = {
    Czestotliwosc.MIESIECZNA: "miesieczna",
    Czestotliwosc.KWARTALNA: "kwartalna",
}
_ZALICZKI_DB: dict[TrybZaliczekPit, str] = {
    TrybZaliczekPit.MIESIECZNE: "miesieczne",
    TrybZaliczekPit.KWARTALNE: "kwartalne",
    TrybZaliczekPit.UPROSZCZONE: "uproszczone",
}
_NAZWY_OPODATKOWANIA: dict[Opodatkowanie, str] = {
    Opodatkowanie.SKALA: "skala podatkowa",
    Opodatkowanie.LINIOWY: "podatek liniowy",
    Opodatkowanie.RYCZALT: "ryczałt",
    Opodatkowanie.CIT: "CIT",
    Opodatkowanie.CIT_ESTONSKI: "CIT estoński",
    Opodatkowanie.U_WSPOLNIKOW: "u wspólników",
}
_NAZWY_KSIEG: dict[Ksiega, str] = {
    Ksiega.KPIR: "KPiR",
    Ksiega.EWIDENCJA_RYCZALTU: "ewidencja ryczałtu",
    Ksiega.KSIEGI_RACHUNKOWE: "księgi rachunkowe",
}
_NAZWY_STATUSU_VAT: dict[str, str] = {
    "czynny": "Czynny podatnik VAT",
    "zwolniony": "Zwolniony z VAT",
    "niezarejestrowany": "Niezarejestrowany w VAT",
}

# Zakres VAT to rodzaje deklaracji JPK_V7, a zakres podatku to wszystkie pozostałe, bo forma zmienia też składkę.
_PREFIKS_VAT = "JPK_V7"

_WZOR_ROK = re.compile(r"[0-9]{4}")
_WZOR_MIESIAC = re.compile(r"[0-9]{4}-[0-9]{2}")
_WZOR_DZIEN = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


@dataclass(frozen=True, slots=True)
class _PlanPodatku:
    """Wartości okien do zapisania. `None` znaczy, że tabela się nie zmienia."""

    forma_prawna: dict[str, SqlWartosc] | None
    profil_pit: dict[str, SqlWartosc] | None


def data_tekst(dzien: date) -> str:
    """Data w tekstach kroku: dzień bez zera, bo tak piszą zdania z opisu (np. „od 1.04.2026”)."""
    return f"{dzien.day}.{dzien.month:02d}.{dzien.year}"


def _brak_cech(dzien: date) -> Odmowa:
    return Odmowa(
        "firma.brak_cech",
        f"Firma nie ma cech na dzień {data_tekst(dzien)}.",
        "Uzupełnij okresy działalności firmy o ten dzień.",
    )


def _brak_zmian() -> Odmowa:
    return Odmowa("rdzen.profil_bez_zmian", "Ten profil jest już zapisany.", "Zmień pole, które się różni.")


def _wymagany(k: Kontekst, tabela: str, dzien: date) -> sqlite3.Row:
    wiersz = baza_profile.wiersz_na(k.conn, tabela, dzien)
    if wiersz is None:
        raise _brak_cech(dzien)
    return wiersz


def _forma_i_ksiega(k: Kontekst, dzien: date) -> tuple[Forma, Ksiega]:
    wiersz = _wymagany(k, "forma_prawna", dzien)
    return Forma[wiersz["forma"]], Ksiega[wiersz["ksiega"]]


def _opodatkowanie(k: Kontekst, forma: Forma, dzien: date) -> Opodatkowanie:
    if forma is Forma.SPOLKA_CYWILNA:
        # Spółka cywilna nie płaci podatku sama, opodatkowanie ma każdy wspólnik osobno.
        return Opodatkowanie.U_WSPOLNIKOW
    if forma is Forma.JDG:
        return Opodatkowanie[_wymagany(k, "profil_pit", dzien)["forma"]]
    # Estoński CIT to status „ryczalt” w profilu CIT, tak samo jak w `wczytaj_firme`.
    if _wymagany(k, "profil_cit", dzien)["status"] == "ryczalt":
        return Opodatkowanie.CIT_ESTONSKI
    return Opodatkowanie.CIT


def _vat_z_statusu(status: StatusRejestracji) -> StatusVat:
    # Niezarejestrowany w cechach liczy się jak zwolniony, tak jak w `wczytaj_firme`.
    return StatusVat.CZYNNY if status is StatusRejestracji.CZYNNY else StatusVat.ZWOLNIONY


def _sprawdz_uklad(
    k: Kontekst,
    dzien: date,
    *,
    ksiega: Ksiega | None = None,
    opodatkowanie: Opodatkowanie | None = None,
    vat: StatusVat | None = None,
) -> None:
    """Składa cechy na dzień z podanych pól i z niezmienionych okien, a nieobsługiwany zestaw odmawia."""
    forma, ksiega_na_dzien = _forma_i_ksiega(k, dzien)
    cechy = Cechy(
        forma=forma,
        ksiega=ksiega_na_dzien if ksiega is None else ksiega,
        opodatkowanie=_opodatkowanie(k, forma, dzien) if opodatkowanie is None else opodatkowanie,
        vat=_vat_na_dzien(k, dzien) if vat is None else vat,
    )
    if cechy not in DOPUSZCZALNE:
        raise Odmowa(
            "rdzen.uklad_nieobslugiwany",
            "Ta księga nie pasuje do formy opodatkowania.",
            "Wybierz księgę z listy dla tej formy.",
            pole="ksiega",
        )


def _vat_na_dzien(k: Kontekst, dzien: date) -> StatusVat:
    wiersz = _wymagany(k, "profil_vat", dzien)
    return StatusVat.CZYNNY if wiersz["status"] == "czynny" else StatusVat.ZWOLNIONY


def _rozni_sie(wiersz: sqlite3.Row | None, wartosci: Mapping[str, SqlWartosc]) -> bool:
    if wiersz is None:
        return True
    return any(wiersz[nazwa] != wartosc for nazwa, wartosc in wartosci.items())


def _opis_vat(status: SqlWartosc, czestotliwosc: SqlWartosc, metoda: SqlWartosc) -> str:
    if not isinstance(status, str):
        return "Brak zapisanego statusu VAT."
    opis = _NAZWY_STATUSU_VAT.get(status, status)
    if status != "czynny":
        return opis
    okres = "co miesiąc" if czestotliwosc == "miesieczna" else "co kwartał" if czestotliwosc == "kwartalna" else "okres nieznany"
    kasowa = ", metoda kasowa" if metoda == 1 else ", bez metody kasowej" if metoda == 0 else ""
    return f"{opis}, rozlicza się {okres}{kasowa}"


# --- VAT ---


def _wartosci_vat(p: ZmienVat) -> dict[str, SqlWartosc]:
    return {
        "status": _STATUS_VAT_DB[p.status],
        "czestotliwosc_jpk": None if p.czestotliwosc is None else _CZESTOTLIWOSC_DB[p.czestotliwosc],
        "metoda_kasowa": None if p.metoda_kasowa is None else int(p.metoda_kasowa),
        "podstawa": p.podstawa,
    }


def _plan_vat(k: Kontekst, p: ZmienVat) -> dict[str, SqlWartosc]:
    if p.status is StatusRejestracji.CZYNNY:
        if p.czestotliwosc is None:
            raise Odmowa(
                "rdzen.vat_brak_czestotliwosci",
                "Czynny podatnik VAT rozlicza się co miesiąc albo co kwartał.",
                "Wybierz okres rozliczenia.",
                pole="czestotliwosc",
            )
        if p.metoda_kasowa is None:
            raise Odmowa(
                "rdzen.vat_brak_metody",
                "Zaznacz, czy rozliczasz VAT metodą kasową.",
                "Uzupełnij odpowiedź.",
                pole="metoda_kasowa",
            )
    wartosci = _wartosci_vat(p)
    _sprawdz_uklad(k, p.od, vat=_vat_z_statusu(p.status))
    if not _rozni_sie(baza_profile.wiersz_na(k.conn, "profil_vat", p.od), wartosci):
        raise _brak_zmian()
    return wartosci


def zmien_profil_vat(k: Kontekst, p: ZmienVat) -> WynikProfilu:
    with transakcja(k.conn):
        wymagaj_aktywnej(k.conn, _OPERACJA_VAT)
        wartosci = _plan_vat(k, p)
        wiersz_id = baza_profile.zapisz_okno(k.conn, k.zegar.teraz(), "profil_vat", p.od, wartosci)
        dziennik.zapisz(k, _OPERACJA_VAT, "profil_vat", wiersz_id, None, ZmienionyProfil(id=wiersz_id, od=p.od))
    return WynikProfilu(id=wiersz_id, od=p.od, skutek=skutek_wstecz(k, p.od, ZakresZmiany.VAT))


def podglad_zmien_profil_vat(k: Kontekst, p: ZmienVat) -> PodgladProfilu:
    wartosci = _plan_vat(k, p)
    wiersz = baza_profile.wiersz_na(k.conn, "profil_vat", p.od)
    bylo = (
        "Brak zapisanego statusu VAT."
        if wiersz is None
        else _opis_vat(wiersz["status"], wiersz["czestotliwosc_jpk"], wiersz["metoda_kasowa"])
    )
    return PodgladProfilu(
        od=p.od,
        bylo=bylo,
        bedzie=_opis_vat(wartosci["status"], wartosci["czestotliwosc_jpk"], wartosci["metoda_kasowa"]),
        skutek=skutek_wstecz(k, p.od, ZakresZmiany.VAT),
        skutki=(f"Rozliczenia VAT liczą się od {data_tekst(p.od)} według nowego statusu.",),
    )


# --- PIT ---


def _wartosci_pit(p: ZmienPit) -> dict[str, SqlWartosc]:
    return {
        "forma": p.forma.name,
        "zaliczki": None if p.zaliczki is None else _ZALICZKI_DB[p.zaliczki],
    }


def zmien_profil_pit(k: Kontekst, p: ZmienPit) -> ZmienionyProfil:
    # Transakcja wołającego: zapis składa się z innymi zapisami podatkowymi i musi być z nimi atomowy.
    wymagaj_aktywnej(k.conn, _OPERACJA_PIT)
    forma, _ = _forma_i_ksiega(k, p.od)
    if forma is not Forma.JDG:
        # Spółka nie ma wiersza profilu PIT, więc zmiana tu to błąd w wywołaniu, nie odmowa dla użytkownika.
        raise ValueError("Profil PIT zmienia tylko JDG.")
    _sprawdz_uklad(k, p.od, opodatkowanie=p.forma)
    wartosci = _wartosci_pit(p)
    if not _rozni_sie(baza_profile.wiersz_na(k.conn, "profil_pit", p.od), wartosci):
        raise _brak_zmian()
    wiersz_id = baza_profile.zapisz_okno(k.conn, k.zegar.teraz(), "profil_pit", p.od, wartosci)
    zapisany = ZmienionyProfil(id=wiersz_id, od=p.od)
    dziennik.zapisz(k, _OPERACJA_PIT, "profil_pit", wiersz_id, None, zapisany)
    return zapisany


# --- Księga ---


def zmien_ksiege(k: Kontekst, p: ZmienKsiege) -> ZmienionyProfil:
    # Transakcja wołającego, tak jak `zmien_profil_pit`.
    wymagaj_aktywnej(k.conn, _OPERACJA_KSIEGA)
    forma, _ = _forma_i_ksiega(k, p.od)
    _sprawdz_uklad(k, p.od, ksiega=p.ksiega)
    wartosci: dict[str, SqlWartosc] = {"forma": forma.name, "ksiega": p.ksiega.name}
    if not _rozni_sie(baza_profile.wiersz_na(k.conn, "forma_prawna", p.od), wartosci):
        raise _brak_zmian()
    wiersz_id = baza_profile.zapisz_okno(k.conn, k.zegar.teraz(), "forma_prawna", p.od, wartosci)
    zapisany = ZmienionyProfil(id=wiersz_id, od=p.od)
    dziennik.zapisz(k, _OPERACJA_KSIEGA, "forma_prawna", wiersz_id, None, zapisany)
    return zapisany


# --- Podatek: forma i księga ---


_NAZWY_ZALICZEK: dict[str, str] = {
    "miesieczne": "zaliczki miesięczne",
    "kwartalne": "zaliczki kwartalne",
    "uproszczone": "zaliczki uproszczone",
}


def _zaliczki_w_oknie(k: Kontekst, dzien: date) -> str | None:
    """Tryb zaliczek zapisany w oknie profilu PIT na dzień."""
    wiersz = baza_profile.wiersz_na(k.conn, "profil_pit", dzien)
    zaliczki: str | None = None if wiersz is None else wiersz["zaliczki"]
    return zaliczki


def _zaliczki_po_zmianie(k: Kontekst, p: ZmienPodatek, forma: Opodatkowanie) -> str | None:
    # Puste pole zostawia tryb z okna, ale tylko gdy forma się nie zmienia. Przy nowej formie pusty tryb zostaje pusty,
    # a podgląd to pokazuje, żeby użytkownik wpisał tryb przed zapisem.
    if p.zaliczki is not None:
        return _ZALICZKI_DB[p.zaliczki]
    wiersz = baza_profile.wiersz_na(k.conn, "profil_pit", p.od)
    if wiersz is None or wiersz["forma"] != forma.name:
        return None
    return _zaliczki_w_oknie(k, p.od)


def _opis_zaliczek(zaliczki: str | None) -> str:
    return "bez zaliczek" if zaliczki is None else _NAZWY_ZALICZEK[zaliczki]


def _plan_podatku(k: Kontekst, p: ZmienPodatek) -> _PlanPodatku:
    forma, _ = _forma_i_ksiega(k, p.od)
    wartosci_pit: dict[str, SqlWartosc] | None
    if forma is Forma.JDG:
        if p.forma is None:
            raise ValueError("Zmiana podatku JDG wymaga formy opodatkowania.")
        wartosci_pit = {"forma": p.forma.name, "zaliczki": _zaliczki_po_zmianie(k, p, p.forma)}
        _sprawdz_uklad(k, p.od, ksiega=p.ksiega, opodatkowanie=p.forma)
    else:
        # Spółka nie ma formy ani zaliczek w profilu PIT, zmienia się tylko księga.
        if p.forma is not None or p.zaliczki is not None:
            raise ValueError("Spółka nie ma formy ani zaliczek w profilu podatku.")
        wartosci_pit = None
        _sprawdz_uklad(k, p.od, ksiega=p.ksiega)
    wartosci_formy: dict[str, SqlWartosc] = {"forma": forma.name, "ksiega": p.ksiega.name}
    forma_zmiana = (
        wartosci_formy
        if _rozni_sie(baza_profile.wiersz_na(k.conn, "forma_prawna", p.od), wartosci_formy)
        else None
    )
    pit_zmiana = (
        wartosci_pit
        if wartosci_pit is not None and _rozni_sie(baza_profile.wiersz_na(k.conn, "profil_pit", p.od), wartosci_pit)
        else None
    )
    if forma_zmiana is None and pit_zmiana is None:
        raise _brak_zmian()
    return _PlanPodatku(forma_prawna=forma_zmiana, profil_pit=pit_zmiana)


def _zapisz_plan(k: Kontekst, p: ZmienPodatek, plan: _PlanPodatku) -> int:
    """Zapisuje okna z planu w bieżącej transakcji i zwraca numer ostatnio zapisanego okna."""
    teraz = k.zegar.teraz()
    numery: list[int] = []
    if plan.forma_prawna is not None:
        numer = baza_profile.zapisz_okno(k.conn, teraz, "forma_prawna", p.od, plan.forma_prawna)
        dziennik.zapisz(k, _OPERACJA_PODATEK, "forma_prawna", numer, None, ZmienionyProfil(id=numer, od=p.od))
        numery.append(numer)
    if plan.profil_pit is not None:
        numer = baza_profile.zapisz_okno(k.conn, teraz, "profil_pit", p.od, plan.profil_pit)
        dziennik.zapisz(k, _OPERACJA_PODATEK, "profil_pit", numer, None, ZmienionyProfil(id=numer, od=p.od))
        numery.append(numer)
    return numery[-1]


def zmien_podatek(k: Kontekst, p: ZmienPodatek) -> WynikProfilu:
    """Zmienia formę i księgę w jednej transakcji. `id` wyniku to ostatnio zapisane okno."""
    with transakcja(k.conn):
        wymagaj_aktywnej(k.conn, _OPERACJA_PODATEK)
        plan = _plan_podatku(k, p)
        wiersz_id = _zapisz_plan(k, p, plan)
    return WynikProfilu(id=wiersz_id, od=p.od, skutek=skutek_wstecz(k, p.od, ZakresZmiany.PODATEK))


def podglad_zmien_podatek(k: Kontekst, p: ZmienPodatek) -> PodgladProfilu:
    plan = _plan_podatku(k, p)
    forma, ksiega_teraz = _forma_i_ksiega(k, p.od)
    opodatkowanie_teraz = _opodatkowanie(k, forma, p.od)
    opodatkowanie_nowe = opodatkowanie_teraz if p.forma is None else p.forma
    skutki: list[str] = []
    if plan.forma_prawna is not None:
        skutki.append(f"Prowadzenie księgi zmienia się od {data_tekst(p.od)}.")
    if plan.profil_pit is not None:
        skutki.append(
            f"Podatek dochodowy, zaliczki i składka zdrowotna liczą się od {data_tekst(p.od)} według nowych ustawień."
        )
    bylo = f"{_NAZWY_OPODATKOWANIA[opodatkowanie_teraz]}, księga: {_NAZWY_KSIEG[ksiega_teraz]}"
    bedzie = f"{_NAZWY_OPODATKOWANIA[opodatkowanie_nowe]}, księga: {_NAZWY_KSIEG[p.ksiega]}"
    if forma is Forma.JDG:
        bylo += f", {_opis_zaliczek(_zaliczki_w_oknie(k, p.od))}"
        bedzie += f", {_opis_zaliczek(_zaliczki_po_zmianie(k, p, opodatkowanie_nowe))}"
    return PodgladProfilu(
        od=p.od,
        bylo=bylo,
        bedzie=bedzie,
        skutek=skutek_wstecz(k, p.od, ZakresZmiany.PODATEK),
        skutki=tuple(skutki),
    )


# --- Skutek wsteczny ---


def _okres_zlozenia(okres: str | None) -> Okres | None:
    """Okres z pola `zlozenie.okres`: rok, miesiąc albo dzień. Identyfikator i inne zapisy nie mają okresu."""
    if okres is None:
        return None
    if _WZOR_ROK.fullmatch(okres):
        rok = int(okres)
        return Okres(date(rok, 1, 1), date(rok, 12, 31))
    if _WZOR_MIESIAC.fullmatch(okres):
        return Okres.miesiac(int(okres[:4]), int(okres[5:]))
    if _WZOR_DZIEN.fullmatch(okres):
        dzien = date.fromisoformat(okres)
        return Okres(dzien, dzien)
    return None


def _w_zakresie(rodzaj: str, zakres: ZakresZmiany) -> bool:
    vat = rodzaj.startswith(_PREFIKS_VAT)
    return vat if zakres is ZakresZmiany.VAT else not vat


def _zlozone(k: Kontekst, od: date, dzis: date, zakres: ZakresZmiany) -> tuple[ZlozonyMiesiac, ...]:
    pary: set[tuple[Okres, str]] = set()
    for rodzaj, poczatek, koniec in baza_profile.deklaracje_z_wysylka(k.conn):
        pary.add((Okres(date.fromisoformat(poczatek), date.fromisoformat(koniec)), rodzaj))
    for zlozenie in zlozenia_czynne(k.conn):
        if zlozenie.status not in (StatusZlozenia.WYSLANE, StatusZlozenia.PRZYJETE):
            continue
        okres = _okres_zlozenia(zlozenie.okres)
        if okres is not None:
            pary.add((okres, zlozenie.rodzaj))
    wybrane = [
        ZlozonyMiesiac(okres=okres, rodzaj=rodzaj)
        for okres, rodzaj in pary
        if _w_zakresie(rodzaj, zakres) and okres.od <= dzis and okres.do >= od
    ]
    wybrane.sort(key=lambda zlozony: (zlozony.okres.od, zlozony.okres.do, zlozony.rodzaj))
    return tuple(wybrane)


def skutek_wstecz(k: Kontekst, od: date, zakres: ZakresZmiany) -> SkutekWstecz | None:
    dzis = k.zegar.dzis()
    if od >= dzis:
        return None
    zlozone = _zlozone(k, od, dzis, zakres)
    return SkutekWstecz(zdanie=f"Miesiące bez złożonego pliku przeliczą się od {data_tekst(od)}.", zlozone=zlozone)
