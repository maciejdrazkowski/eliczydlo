"""Zapis odpowiedzi i decyzji w sprawie sytuacji podatkowej.

Oba zapisy tylko dopisują (tabele z migracji 0487): odpowiedź to nowy wiersz, a decyzja wskazuje poprzednią przez
`poprzednia_id`. Decyzja liczy kartę od nowa w tej samej transakcji, bo człowiek mógł ją widzieć wcześniej, a od tego
czasu fakty, kwoty albo dzień mogły się zmienić. Sam zapis niczego nie liczy: stan karty daje `silnik`.
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Mapping
from dataclasses import asdict
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from eliczydlo.bledy import BladProgramuError, NieprawidloweDaneError
from eliczydlo.core import dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.db import wymagany_lastrowid
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.kwoty import formatuj_kwote, parsuj_kwote
from eliczydlo.core.transakcja import transakcja
from eliczydlo.podatki import karty_sytuacji as ks
from eliczydlo.uslugi import plan_zmiany
from eliczydlo.uslugi.sytuacje import silnik
from eliczydlo.uslugi.sytuacje.stan import DecyzjaSprawy, Stan
from eliczydlo.uslugi.wejscie import operacja

#: Rodzaje decyzji, zgodne z CHECK w migracji 0487.
RODZAJE: frozenset[str] = frozenset({"wybrane", "odlozone", "nie_dotyczy", "zakonczone"})
#: Odpowiedź, która pasuje do każdego pytania.
NIE_WIEM = "nie_wiem"
#: Sprawę po terminie można odłożyć najwyżej o tyle dni od dzisiaj.
DNI_ODLOZENIA_PO_TERMINIE = 7

TEKST_ZMIENIONO = "Od pokazania karty coś się zmieniło. Sprawdź kartę jeszcze raz. Nic nie zapisano."
_DATA = re.compile(r"\d{4}-\d{2}-\d{2}")


def odpowiedz(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    karta: str,
    klucz: str,
    fakt: str,
    wartosc: str,
    dzisiaj: date,
) -> int:
    """Zapisuje odpowiedź człowieka na pytanie karty. Wartość musi pasować do typu pytania; `nie_wiem` pasuje do każdego.
    Sprawa musi istnieć na `dzisiaj`: odpowiedź na klucz bez sygnału i bez wcześniejszego wejścia to odmowa, a nie nowa sprawa."""
    silnik.sprawdz_klucz(klucz)
    pytanie = next((p for p in ks.karta(karta).pytania if p.fakt == fakt), None)
    if pytanie is None:
        raise NieprawidloweDaneError(f"Karta {karta} nie pyta o „{fakt}”.", kod="sytuacje.brak_pytania")
    zapisana = _wartosc_odpowiedzi(pytanie, wartosc)
    with operacja(conn, kontekst), transakcja(conn):
        widok = silnik.otworz(cfg, conn, kod=karta, klucz=klucz, dzisiaj=dzisiaj)
        if widok.sygnal_brak:
            raise BladProgramuError(
                f"Tej sytuacji nie ma na dzień {silnik.dzien_tekst(dzisiaj)}.", kod="sytuacje.brak_sygnalu"
            )
        cur = conn.execute(
            "INSERT INTO sytuacja_odpowiedz (karta, klucz, fakt, wartosc) VALUES (?, ?, ?, ?)",
            (karta, klucz, fakt, zapisana),
        )
        odpowiedz_id = wymagany_lastrowid(cur)
        dziennik.zapisz(
            conn,
            operacja="sytuacja_odpowiedz",
            encja="sytuacja_odpowiedz",
            encja_id=odpowiedz_id,
            dane_po={"karta": karta, "klucz": klucz, "fakt": fakt, "wartosc": zapisana},
        )
    return odpowiedz_id


def zdecyduj(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    karta: str,
    klucz: str,
    kod_stanu: str,
    rodzaj: str,
    wyjscie: str | None,
    uzasadnienie: str,
    przypomnij_od: str | None,
    dzisiaj: date,
    pokazane: str = "",
) -> int:
    """Zapisuje decyzję człowieka: wybrane wyjście, odłożenie, „nie dotyczy” albo zakończenie.

    `kod_stanu` to kod karty, który człowiek widział. Karta liczy się od nowa w tej samej transakcji: inny kod to odmowa
    i nic nie zostaje zapisane. `pokazane` to pełny stan karty z chwili pokazania (opcjonalny). Gdy jest podany, odmowa
    mówi, co się zmieniło, a nie tylko że coś."""
    if rodzaj not in RODZAJE:
        raise NieprawidloweDaneError(f"Nie ma rodzaju decyzji „{rodzaj}”.", kod="sytuacje.rodzaj_decyzji")
    wyjscie_zapisu = _wyjscie_decyzji(rodzaj, wyjscie)
    przypomnij = _przypomnij_od(rodzaj, przypomnij_od)
    try:
        with operacja(conn, kontekst), transakcja(conn):
            widok = silnik.otworz(cfg, conn, kod=karta, klucz=klucz, dzisiaj=dzisiaj)
            _sprawdz_stan(widok, kod_stanu, pokazane)
            _sprawdz_karte(widok, wyjscie_zapisu)
            _sprawdz_odlozenie(cfg, conn, karta=karta, klucz=klucz, przypomnij=przypomnij, dzisiaj=dzisiaj)
            bez_sygnalu = not silnik.sygnal_widoczny(cfg, conn, kod=karta, klucz=klucz, dzisiaj=dzisiaj)
            obraz = _obraz(widok, wyjscie_zapisu, bez_sygnalu=bez_sygnalu)
            cur = conn.execute(
                "INSERT INTO sytuacja_decyzja "
                "(karta, klucz, rodzaj, wyjscie, przypomnij_od, uzasadnienie, kod_stanu, obraz, poprzednia_id) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    karta,
                    klucz,
                    rodzaj,
                    wyjscie_zapisu,
                    None if przypomnij is None else przypomnij.isoformat(),
                    uzasadnienie,
                    widok.kod_stanu,
                    obraz,
                    None if widok.decyzja is None else widok.decyzja.id,
                ),
            )
            decyzja_id = wymagany_lastrowid(cur)
            dziennik.zapisz(
                conn,
                operacja="sytuacja_decyzja",
                encja="sytuacja_decyzja",
                encja_id=decyzja_id,
                dane_po={
                    "karta": karta,
                    "klucz": klucz,
                    "rodzaj": rodzaj,
                    "wyjscie": wyjscie_zapisu,
                    "przypomnij_od": None if przypomnij is None else przypomnij.isoformat(),
                    "kod_stanu": widok.kod_stanu,
                    "uzasadnienie": uzasadnienie,
                },
            )
    except sqlite3.IntegrityError as blad:
        # Dwa zapisy na tę samą sprawę: indeks „pierwsza” albo UNIQUE na `poprzednia_id` odrzuca drugi.
        if "UNIQUE" not in str(blad):
            raise
        raise _ktos_zdecydowal(cfg, conn, karta=karta, klucz=klucz, dzisiaj=dzisiaj) from blad
    return decyzja_id


def _wartosc_odpowiedzi(pytanie: ks.Pytanie, wartosc: str) -> str:
    """Wartość w postaci zapisu: kod z odpowiedzi, data RRRR-MM-DD, kwota w postaci `formatuj_kwote` albo `nie_wiem`."""
    if wartosc == NIE_WIEM:
        return wartosc
    if pytanie.typ == "wybor" and wartosc in {kod for kod, _ in pytanie.odpowiedzi}:
        return wartosc
    if pytanie.typ == "data" and _DATA.fullmatch(wartosc) and _poprawna_data(wartosc):
        return wartosc
    if pytanie.typ == "kwota":
        try:
            kwota: Decimal | None = parsuj_kwote(wartosc)
        except BladProgramuError:
            kwota = None
        if kwota is not None and kwota >= 0:
            return formatuj_kwote(kwota)
    raise BladProgramuError(f"Ta odpowiedź nie pasuje do pytania „{pytanie.tresc}”.", kod="sytuacje.zla_odpowiedz")


def _poprawna_data(tekst: str) -> bool:
    try:
        date.fromisoformat(tekst)
    except ValueError:
        return False
    return True


def _wyjscie_decyzji(rodzaj: str, wyjscie: str | None) -> str | None:
    if rodzaj == "wybrane":
        if wyjscie is None or not wyjscie.strip():
            raise NieprawidloweDaneError("Wybierz wyjście, które przyjmujesz.", kod="sytuacje.wyjscie")
        return wyjscie.strip()
    if wyjscie:
        raise NieprawidloweDaneError("Wyjście wybiera się tylko przy decyzji „wybrane”.", kod="sytuacje.wyjscie")
    return None


def _przypomnij_od(rodzaj: str, tekst: str | None) -> date | None:
    if rodzaj != "odlozone":
        if tekst:
            raise NieprawidloweDaneError("Dzień powrotu podaje się tylko przy odłożeniu.", kod="sytuacje.przypomnij_od")
        return None
    if not tekst or not _DATA.fullmatch(tekst) or not _poprawna_data(tekst):
        raise NieprawidloweDaneError(
            "Odłożenie wymaga dnia powrotu w postaci RRRR-MM-DD.", kod="sytuacje.przypomnij_od"
        )
    return date.fromisoformat(tekst)


def _zdanie(tekst: str) -> str:
    return tekst.rstrip(".") + "."


def _dane_pokazane(pokazane: str, kod_stanu: str) -> dict[str, Any] | None:
    """Stan karty z chwili pokazania, gdy człowiek go podał i pasuje do swojego kodu. Inaczej `None`: program nie wie,
    co było widać, więc odmowa zostaje ogólna."""
    if not pokazane:
        return None
    try:
        dane = json.loads(pokazane)
    except json.JSONDecodeError:
        return None
    if not isinstance(dane, dict) or plan_zmiany.kod_planu(dane) != kod_stanu:
        return None
    return dane


def _tekst_kwoty(kwota: str | None) -> str:
    return "program nie zna kwoty" if kwota is None else f"{formatuj_kwote(Decimal(kwota))} zł"


def _tekst_faktu(wartosc: str | None) -> str:
    return "brak" if wartosc is None else wartosc


def _wartosci(sekcja: str, stan: Mapping[str, Any]) -> dict[str, str | None]:
    """Wartości kwot albo faktów ze stanu karty. Fakt to słownik `{wartosc, zrodlo}`, więc bierzemy samą wartość."""
    dane: Mapping[str, Any] = stan.get(sekcja) or {}
    if sekcja == "fakty":
        return {nazwa: fakt.get("wartosc") for nazwa, fakt in dane.items()}
    return dict(dane)


def _roznice(bylo: Mapping[str, Any], jest: Mapping[str, Any]) -> str:
    """Kwoty i fakty o innych wartościach, po przecinku: „{etykieta}: było {stare}, jest {nowe}”."""
    czesci: list[str] = []
    for sekcja, tekst in (("kwoty", _tekst_kwoty), ("fakty", _tekst_faktu)):
        stare_wartosci = _wartosci(sekcja, bylo)
        nowe_wartosci = _wartosci(sekcja, jest)
        for etykieta in sorted(set(stare_wartosci) | set(nowe_wartosci)):
            stare = stare_wartosci.get(etykieta)
            nowe = nowe_wartosci.get(etykieta)
            if stare != nowe:
                czesci.append(f"{etykieta}: było {tekst(stare)}, jest {tekst(nowe)}")
    return ", ".join(czesci)


def _sprawdz_stan(widok: silnik.WidokKarty, kod_stanu: str, pokazane: str) -> None:
    """Karta, którą człowiek widział, musi być tą samą co teraz. Zmiana to odmowa, a `pokazane` mówi, co się zmieniło."""
    if widok.kod_stanu == kod_stanu:
        return
    dane_pokazane = _dane_pokazane(pokazane, kod_stanu)
    if dane_pokazane is not None:
        teraz: dict[str, Any] = json.loads(widok.stan_kodu)
        inne = [
            klucz
            for klucz in set(teraz) | set(dane_pokazane)
            if klucz != "decyzja_id" and dane_pokazane.get(klucz) != teraz.get(klucz)
        ]
        if not inne:
            raise _odmowa_ktos_zdecydowal(widok.decyzja)
        roznice = _roznice(dane_pokazane, teraz)
        if roznice:
            raise BladProgramuError(
                f"Od pokazania karty coś się zmieniło: {roznice}. Sprawdź kartę jeszcze raz. Nic nie zapisano.",
                kod="sytuacje.zmienil_sie",
            )
    raise BladProgramuError(TEKST_ZMIENIONO, kod="sytuacje.zmienil_sie")


#: Rodzaj decyzji po polsku. Komunikaty odmów i wydruk `sytuacje pokaz` biorą tekst stąd, żeby mówiły tak samo.
RODZAJ_DECYZJI_TEKST: dict[str, str] = {
    "wybrane": "wybrane wyjście",
    "odlozone": "odłożona",
    "nie_dotyczy": "nie dotyczy",
    "zakonczone": "zakończona",
}


def _opis_decyzji(decyzja: DecyzjaSprawy) -> str:
    opis = RODZAJ_DECYZJI_TEKST[decyzja.rodzaj]
    if decyzja.wyjscie:
        opis = f"{opis} {decyzja.wyjscie}"
    return f"{opis}, {silnik.dzien_tekst(decyzja.dzien)}"


def _odmowa_ktos_zdecydowal(decyzja: DecyzjaSprawy | None) -> BladProgramuError:
    """Odmowa, gdy ktoś inny zapisał decyzję w tej sprawie po tym, jak człowiek widział kartę."""
    if decyzja is None:
        return BladProgramuError(TEKST_ZMIENIONO, kod="sytuacje.zmienil_sie")
    return BladProgramuError(
        f"Ktoś już zapisał decyzję w tej sprawie: {_opis_decyzji(decyzja)}. Odśwież kartę.",
        kod="sytuacje.ktos_zdecydowal",
    )


def _ktos_zdecydowal(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, karta: str, klucz: str, dzisiaj: date
) -> BladProgramuError:
    """Odmowa po naruszeniu UNIQUE: program czyta decyzję, która zwyciężyła, po wycofaniu transakcji."""
    return _odmowa_ktos_zdecydowal(Stan(cfg, conn, dzisiaj).decyzja(karta, klucz))


def _sprawdz_karte(widok: silnik.WidokKarty, wyjscie: str | None) -> None:
    """Karta musi być ważna i widoczna, a przepis niezmieniony: przy zmienionym brzmieniu człowiek nie decyduje na starej
    treści. Wybrane wyjście musi być dostępne teraz."""
    if widok.sygnal_brak:
        raise BladProgramuError(widok.komunikat, kod="sytuacje.brak_sygnalu")
    if not widok.wazna or widok.komunikat:
        raise BladProgramuError(widok.komunikat, kod="sytuacje.nieaktualna")
    if wyjscie is None:
        return
    wstrzymane = dict(widok.wstrzymane)
    if wyjscie in wstrzymane:
        raise BladProgramuError(
            f"Tego wyjścia nie można teraz wybrać: {_zdanie(wstrzymane[wyjscie])}", kod="sytuacje.wyjscie_niedostepne"
        )
    dostepne = {w.kod: w for w in widok.wyjscia}
    if wyjscie not in dostepne:
        raise BladProgramuError(
            "Tego wyjścia nie można teraz wybrać: nie ma go na tej karcie.", kod="sytuacje.wyjscie_niedostepne"
        )
    wybrane = dostepne[wyjscie]
    if wybrane.stan == "nie_teraz":
        niespelnione = next((w.tekst for w in wybrane.warunki if w.stan == "niespelniony"), "warunek nie jest spełniony")
        raise BladProgramuError(
            f"Tego wyjścia nie można teraz wybrać: {_zdanie('warunek niespełniony: ' + niespelnione)}",
            kod="sytuacje.wyjscie_niedostepne",
        )


def _sprawdz_odlozenie(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    karta: str,
    klucz: str,
    przypomnij: date | None,
    dzisiaj: date,
) -> None:
    """Granica odłożenia: dzień musi być późniejszy niż dziś; sprawa z terminem w przyszłości nie wychodzi za termin;
    sprawa po terminie albo bez znanego terminu najwyżej `DNI_ODLOZENIA_PO_TERMINIE` dni od dziś; termin dziś odmawia
    wszystkiego. Osobno: nie dalej niż ważność karty."""
    if przypomnij is None:
        return
    if przypomnij <= dzisiaj:
        raise BladProgramuError(
            f"Odłożyć można tylko na dzień późniejszy niż dziś, {silnik.dzien_tekst(dzisiaj)}.",
            kod="sytuacje.odlozenie_nie_w_przyszlosci",
        )
    wpis = ks.karta(karta)
    if przypomnij > wpis.wazna_do:
        raise BladProgramuError(
            f"Karta jest ważna do {silnik.dzien_tekst(wpis.wazna_do)}. Wybierz wcześniejszy dzień.",
            kod="sytuacje.termin_karty",
        )
    termin = silnik.termin_sprawy(cfg, conn, kod=karta, klucz=klucz, dzisiaj=dzisiaj)
    if termin is None:
        if przypomnij > dzisiaj + timedelta(days=DNI_ODLOZENIA_PO_TERMINIE):
            raise BladProgramuError(
                f"Nie znamy terminu tej sprawy, więc odłożyć można najwyżej o {DNI_ODLOZENIA_PO_TERMINIE} dni.",
                kod="sytuacje.odlozenie_bez_terminu",
            )
        return
    if termin == dzisiaj:
        raise BladProgramuError("Termin mija dziś, tej sprawy nie można odłożyć.", kod="sytuacje.termin_dzis")
    if termin > dzisiaj:
        if przypomnij > termin:
            raise BladProgramuError(
                f"Termin mija {silnik.dzien_tekst(termin)}. Wybierz wcześniejszy dzień.",
                kod="sytuacje.odlozenie_za_termin",
            )
        return
    if przypomnij > dzisiaj + timedelta(days=DNI_ODLOZENIA_PO_TERMINIE):
        raise BladProgramuError(
            f"Sprawę po terminie można odłożyć najwyżej o {DNI_ODLOZENIA_PO_TERMINIE} dni.",
            kod="sytuacje.odlozenie_po_terminie",
        )


def _tresc_wyjscia(wyjscie: silnik.WidokWyjscia) -> dict[str, Any]:
    """Całe wyjście, jakie człowiek widział: warunki, pewność, podstawy, rozstrzygnięcia, dowody i skutki."""
    return asdict(wyjscie)


def _obraz(widok: silnik.WidokKarty, wyjscie: str | None, *, bez_sygnalu: bool) -> str:
    """Obraz decyzji: stan karty, na którym człowiek ją podjął, z treścią wybranego wyjścia, zastrzeżeniem
    i tym, czy zapadła bez sygnału wykrywacza."""
    dane: dict[str, Any] = json.loads(widok.stan_kodu)
    dane["zastrzezenie"] = widok.zastrzezenie
    dane["bez_sygnalu"] = bez_sygnalu
    dane["wyjscie"] = None if wyjscie is None else _tresc_wyjscia(next(w for w in widok.wyjscia if w.kod == wyjscie))
    return json.dumps(dane, sort_keys=True, ensure_ascii=False, default=str)
