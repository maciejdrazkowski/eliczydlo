"""Silnik sytuacji podatkowych: wykrycie tego, co dotyczy podmiotu dziś, i otwarcie karty.

Silnik tylko czyta. Każde wejście (okno, strona, CLI) woła te same funkcje tej warstwy. Karta, której
wykrywacz nie ma w tej wersji programu, nie pojawia się na liście. Kwota, której program nie zna, jest
„nieznana” z powodem, a nie zerem.
"""

from __future__ import annotations

import functools
import json
import re
import sqlite3
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import Decimal
from typing import get_args

from eliczydlo.bledy import BladProgramuError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.podatki import karty_sytuacji as ks
from eliczydlo.uslugi import plan_zmiany
from eliczydlo.uslugi import skrzynka as uslugi_skrzynka
from eliczydlo.uslugi.sytuacje import warunki as sw
from eliczydlo.uslugi.sytuacje import wykrywacze as sy_wykrywacze
from eliczydlo.uslugi.sytuacje import wyliczenia as sl
from eliczydlo.uslugi.sytuacje.stan import DecyzjaSprawy, Stan

#: Nazwy form w komunikatach dla człowieka.
NAZWY_FORM: Mapping[str, str] = {
    "jdg_kpir": "jednoosobowej działalności na KPiR",
    "jdg_ryczalt": "jednoosobowej działalności na ryczałcie",
    "sp_cywilna": "spółki cywilnej",
    "sp_zoo": "spółki z ograniczoną odpowiedzialnością",
}

#: Kolejność grup wyjść na karcie: najpierw to, co możliwe.
KOLEJNOSC_WYJSC: Mapping[str, int] = {"mozliwe": 0, "zalezy_od_urzedu": 1, "sprawdz": 2, "nie_teraz": 3}

TEKST_NIEAKTUALNA_NAJPIERW = "Karta jest nieaktualna, sprawdź termin."

#: Pierwsze zdanie wiersza, gdy sprawa jest tylko w tym, co człowiek już zrobił: program dziś nie widzi jej w danych.
TEKST_BEZ_SYGNALU_WIERSZ = "Program nie widzi dziś tej sytuacji w swoich danych. Sprawdź ją w dokumentach firmy."

#: Karta ważna, ale jej podstawa zmieniła się po sprawdzeniu. Bez daty z przyszłości: program nie wie, od kiedy.
TEKST_ZMIENIONY_PRZEPIS = "Przepis, na którym opiera się ta karta, zmienił się po jej sprawdzeniu. Sprawdź brzmienie przed decyzją."

#: Klucz sytuacji: `KOD:RRRR-MM` z listy (np. `JPK_V7M:2026-10`) albo `zgloszona:RRRR-MM-DD` od człowieka.
TEKST_ZLY_KLUCZ = "Klucz ma postać KOD:RRRR-MM, np. JPK_V7M:2026-10, albo zgloszona:RRRR-MM-DD."
_RE_KLUCZ_OKRESU = re.compile(r"[A-Z0-9_]+:\d{4}-\d{2}")
_RE_KLUCZ_ZGLOSZONEJ = re.compile(r"zgloszona:\d{4}-\d{2}-\d{2}")

_WSZYSTKIE_FORMY = frozenset(get_args(ks.FormaPodmiotu))


@dataclass(frozen=True)
class InnyOkres:
    okres: str
    klucz: str
    pozycja_skrzynki: str | None
    bez_sygnalu: bool = False


@dataclass(frozen=True)
class WierszSytuacji:
    karta: str
    klucz: str
    tytul: str
    najpierw: str
    termin: date | None
    kwota_tekst: str
    pilnosc: int
    inne: tuple[InnyOkres, ...]
    pozycja_skrzynki: str | None
    podejrzenie: bool
    dopisek: str = ""


@dataclass(frozen=True)
class Wykryte:
    na_dzien: date
    wiersze: tuple[WierszSytuacji, ...]
    na_miesiac: tuple[WierszSytuacji, ...]
    pozostalo: int
    nie_sprawdzono: tuple[tuple[str, str], ...]
    zastrzezenie: str
    schowane: tuple[WierszSytuacji, ...] = ()


@dataclass(frozen=True)
class WidokWyjscia:
    kod: str
    nazwa: str
    stan: str
    warunki: tuple[sw.WynikWarunku, ...]
    kroki: tuple[str, ...]
    do_kiedy: str
    koszt: str
    co_zamyka: str
    ryzyko: str
    pewnosc: str
    rozstrzygniecia: tuple[ks.Rozstrzygniecie, ...]
    ochrona: str
    skutek_w_ksiegach: str
    operacja_w_programie: str
    dowody: tuple[tuple[str, str], ...]
    podstawy: tuple[ks.PodstawaKarty, ...]


@dataclass(frozen=True)
class WidokKarty:
    kod: str
    klucz: str
    tytul: str
    najpierw: str
    do_kiedy: str
    ile: str
    sytuacja: str
    pytania: tuple[ks.Pytanie, ...]
    do_policzenia: tuple[ks.Pytanie, ...]
    do_ustalenia: tuple[str, ...]
    wyjscia: tuple[WidokWyjscia, ...]
    wstrzymane: tuple[tuple[str, str], ...]
    liczby: tuple[tuple[str, str], ...]
    poza_skala: tuple[str, ...]
    mity: tuple[str, ...]
    kiedy_do_doradcy: str
    wazna: bool
    sygnal_brak: bool
    komunikat: str
    zastrzezenie: str
    stan_prawny_na: date
    kod_stanu: str
    stan_kodu: str
    #: Wiersze tabeli z liczenia `RODZAJE_TABEL`, najwyżej `MAKS_WIERSZY_TABELI`, z kwotą przed tymi bez kwoty.
    tabela: tuple[sl.WierszTabeli, ...] = ()
    zalozenia_tabeli: str = ""
    #: Pytania o fakty tabeli z obecną odpowiedzią albo pustym napisem. Zostają po odpowiedzi, żeby dało się wpisać inną kwotę.
    pytania_tabeli: tuple[tuple[ks.Pytanie, str], ...] = ()
    decyzja: DecyzjaSprawy | None = None


MAKS_WIERSZY_TABELI = 6


def dzien_tekst(dzien: date) -> str:
    return dzien.strftime("%d.%m.%Y")


def _pilnosc(termin: date | None, dzisiaj: date) -> int:
    """1: termin w ciągu 7 dni, 2: po terminie, 3: termin w ciągu 30 dni, 4: reszta."""
    if termin is None:
        return 4
    if dzisiaj <= termin <= dzisiaj + timedelta(days=7):
        return 1
    if termin < dzisiaj:
        return 2
    if termin <= dzisiaj + timedelta(days=30):
        return 3
    return 4


def _tekst_braku(dzien: date, dzisiaj: date) -> str:
    if dzien == dzisiaj:
        return "Uzupełnij profil podatkowy, bez niego nie wiemy, które karty Cię dotyczą."
    return f"Nie wiemy, jak firma rozliczała się w {dzien:%m.%Y}. Uzupełnij profil podatkowy."


def _zdanie_odmowy(wpis: ks.WpisIndeksu, stan: Stan, dzien: date) -> str:
    """Dlaczego karta nie dotyczy firmy, gdy odpada, a nie pasuje na wstępie (profil i forma znane).

    Najpierw forma, potem status VAT. Gdy forma się zgadza, odmowa mówi o VAT, a nie o formie."""
    forma = stan.forma_na(dzien)
    if forma is not None and forma not in wpis.formy:
        formy = ", ".join(NAZWY_FORM[f] for f in wpis.formy)
        return f"Ta karta dotyczy innych firm: {formy}."
    status = stan.vat_na(dzien)
    if wpis.vat == "czynny":
        return f"Ta karta dotyczy firm czynnych w VAT, a ta firma ma status VAT: {status}."
    return f"Ta karta nie dotyczy firm z tym statusem VAT, a ta firma ma status VAT: {status}."


def pasuje_do_firmy(wpis: ks.WpisIndeksu, stan: Stan, dzien: date) -> tuple[bool, tuple[str, str] | None]:
    """Czy karta dotyczy podmiotu na `dzien` (dzień oceny sytuacji, `dzien_oceny`).

    Gdy forma jest nieznana, a karta nie obejmuje wszystkich form, albo VAT jest nieustalony, a karta nie jest „kazdy”,
    karta nie wchodzi i zwraca jeden wpis do „nie sprawdzono”: (nazwa pola, zdanie)."""
    forma = stan.forma_na(dzien)
    kazdy_vat = wpis.vat == "kazdy"
    vat = stan.vat_na(dzien)
    if forma is None and frozenset(wpis.formy) != _WSZYSTKIE_FORMY:
        return False, ("Forma firmy", _tekst_braku(dzien, stan.dzisiaj))
    if vat == "nieustalony" and not kazdy_vat:
        return False, ("Status VAT", _tekst_braku(dzien, stan.dzisiaj))
    if forma is not None and forma not in wpis.formy:
        return False, None
    if kazdy_vat:
        return True, None
    if wpis.vat == "czynny":
        return vat in ("czynny", "utrata"), None
    return vat in ("zwolniony", "niezarejestrowany", "utrata"), None


@functools.cache
def _brzmienia() -> Mapping[str, str]:
    """Skróty brzmienia przepisów z wydania: klucz `eli#jednostka`, wartość skrót."""
    dane: dict[str, str] = json.loads((ks.KATALOG_KART / "brzmienia.json").read_text(encoding="utf-8"))
    return dane


def _podstawa_wstrzymana(podstawa: ks.PodstawaKarty, brzmienia: Mapping[str, str]) -> bool:
    if not podstawa.wycinana:
        return False
    klucz = f"{podstawa.eli}#{podstawa.jednostka}"
    return klucz in brzmienia and brzmienia[klucz] != podstawa.skrot


def _najpierw_wstrzymane(karta: ks.Karta) -> bool:
    brzmienia = _brzmienia()
    return any(_podstawa_wstrzymana(podstawa, brzmienia) for podstawa in karta.najpierw.podstawy)


def _trafienia(kod: str, stan: Stan) -> tuple[sy_wykrywacze.Trafienie, ...]:
    """Trafienia wykrywacza karty; karta bez wykrywacza w tej wersji programu nie ma trafień."""
    wykrywacz = sy_wykrywacze.WYKRYWACZE.get(kod)
    return () if wykrywacz is None else wykrywacz(stan)


def _stale(trafienie: sy_wykrywacze.Trafienie, dzisiaj: date) -> dict[str, str]:
    """Wartości `{okres}`, `{termin}` i `{dzis}` z kart: dzień trafienia i dzień dzisiejszy."""
    return {
        "okres": trafienie.okres or "",
        "termin": dzien_tekst(trafienie.termin) if trafienie.termin is not None else "",
        "dzis": dzien_tekst(dzisiaj),
    }


def _najpierw_tekst(karta: ks.Karta, trafienie: sy_wykrywacze.Trafienie) -> tuple[str, str, str]:
    """Tekst, „ile” i „do kiedy” pierwszego ekranu, z trzema przypadkami kwoty.

    Kwota zero (VAT zapłacony, nadwyżka): pola bez kwoty i bez zdania o rosnących odsetkach. Kwota nieznana (`None`,
    odmowa wyliczenia): te same pola bez kwoty, a w `ile` zdanie z powodem zamiast liczb. Kwota znana: pełne pola."""
    if trafienie.kwota == Decimal("0"):
        ile = trafienie.powod_odsetek or karta.najpierw.ile_bez_kwoty
        return karta.najpierw.tekst_bez_kwoty, ile, _do_kiedy_bez_odsetek(karta)
    if trafienie.kwota is None:
        powod = trafienie.powod_kwoty or "Program nie zna tej kwoty."
        return karta.najpierw.tekst_bez_kwoty, powod, _do_kiedy_bez_odsetek(karta)
    if trafienie.powod_odsetek:
        # Kwota znana, odsetki nie: samo „nie wiadomo” bez powodu zostawia człowieka bez wyjaśnienia.
        return karta.najpierw.tekst, f"{karta.najpierw.ile} {trafienie.powod_odsetek}", karta.najpierw.do_kiedy
    return karta.najpierw.tekst, karta.najpierw.ile, karta.najpierw.do_kiedy


def _do_kiedy_bez_odsetek(karta: ks.Karta) -> str:
    """Termin bez zdania o rosnących odsetkach: przy zerze i przy nieznanej kwocie program nie wie, że odsetki idą."""
    return karta.najpierw.do_kiedy.replace(" Odsetki rosną co dzień.", "").replace("Odsetki rosną co dzień.", "")


def _kwota_napis(wyniki: Mapping[str, sl.Wynik], trafienie: sy_wykrywacze.Trafienie) -> str:
    """Kwota wiersza: z trafienia, bo rodzaj `kwota_sprawy` nie ma nazwy w karcie. Nieznana to napis z powodem."""
    if trafienie.kwota is None:
        return "kwoty program nie zna"
    return sl.napis(sl.Wynik(trafienie.kwota, None, None, ""))


def _zakonczona(stan: Stan, trafienie: sy_wykrywacze.Trafienie) -> bool:
    decyzja = stan.decyzja(trafienie.karta, trafienie.klucz)
    return decyzja is not None and decyzja.rodzaj == "zakonczone"


def _reprezentant(karty: Sequence[sy_wykrywacze.Trafienie], stan: Stan) -> sy_wykrywacze.Trafienie:
    """Sprawa, którą wiersz karty pokazuje: najpierw ta z sygnałem, potem niezakończona, potem najstarszy okres.
    Sprawa bez sygnału albo zakończona nie zasłania żywego, niezakończonego okresu."""
    return min(karty, key=lambda t: (t.bez_sygnalu, _zakonczona(stan, t), t.okres or "", t.klucz))


def _wiersz(karty: Sequence[sy_wykrywacze.Trafienie], stan: Stan) -> WierszSytuacji:
    """Jeden wiersz na kartę: reprezentant z `_reprezentant`, a pozostałe okresy w `inne`."""
    dzisiaj = stan.dzisiaj
    najstarszy = _reprezentant(karty, stan)
    reszta = sorted((t for t in karty if t is not najstarszy), key=lambda t: (t.okres or "", t.klucz))
    karta = ks.karta(najstarszy.karta)
    wyniki = sl.policz(karta, stan, najstarszy, stan.odpowiedzi(karta.kod, najstarszy.klucz))
    if not ks.karta_wazna(karta, dzisiaj) or _najpierw_wstrzymane(karta):
        najpierw = TEKST_NIEAKTUALNA_NAJPIERW
    elif najstarszy.bez_sygnalu:
        najpierw = TEKST_BEZ_SYGNALU_WIERSZ
    else:
        tekst, _ile, _do_kiedy = _najpierw_tekst(karta, najstarszy)
        najpierw = sl.wstaw(tekst, wyniki, _stale(najstarszy, dzisiaj))
    kwota = _kwota_napis(wyniki, najstarszy)
    return WierszSytuacji(
        karta=karta.kod,
        klucz=najstarszy.klucz,
        tytul=karta.tytul,
        najpierw=najpierw,
        termin=najstarszy.termin,
        kwota_tekst=f"{kwota} za {najstarszy.okres}" if najstarszy.okres else kwota,
        pilnosc=_pilnosc(najstarszy.termin, dzisiaj),
        inne=tuple(InnyOkres(t.okres or "", t.klucz, t.pozycja_skrzynki, t.bez_sygnalu) for t in reszta),
        pozycja_skrzynki=najstarszy.pozycja_skrzynki,
        podejrzenie=najstarszy.podejrzenie,
        dopisek=_dopisek(stan, najstarszy),
    )


def trafienie_bez_sygnalu(kod: str, klucz: str, dzisiaj: date) -> sy_wykrywacze.Trafienie | None:
    """Trafienie sprawy, której wykrywacz dziś nie widzi: klucz `KOD:RRRR-MM` (okres z klucza, termin nieznany)
    albo `zgloszona:RRRR-MM-DD`. Kwota jest nieznana z powodem, nie zerem."""
    if klucz.startswith("zgloszona:"):
        return trafienie_reczne(kod, klucz, dzisiaj)
    if not _RE_KLUCZ_OKRESU.fullmatch(klucz):
        return None
    return sy_wykrywacze.Trafienie(
        karta=kod,
        klucz=klucz,
        okres=klucz.split(":", 1)[1],
        termin=None,
        kwota=None,
        pozycja_skrzynki=None,
        podejrzenie=True,
        powod_kwoty="Tej sytuacji nie ma dziś w danych programu, więc kwoty program nie zna.",
        bez_sygnalu=True,
    )


def _sprawy_bez_sygnalu(
    stan: Stan, wpisy: Mapping[str, ks.WpisIndeksu], widziane: set[tuple[str, str]]
) -> tuple[sy_wykrywacze.Trafienie, ...]:
    """Sprawy, w które człowiek już wszedł (odpowiedź albo decyzja „wybrane”), a których wykrywacz dziś nie widzi.
    Zakończona sprawa bez sygnału znika, więc nie wraca. Karta spoza firmy też nie wraca."""
    wynik: list[sy_wykrywacze.Trafienie] = []
    for kod, klucz in sorted(stan.sprawy_do_dolozenia() - widziane):
        wpis = wpisy.get(kod)
        if wpis is None:
            continue
        decyzja = stan.decyzja(kod, klucz)
        if decyzja is not None and decyzja.rodzaj == "zakonczone":
            continue
        trafienie = trafienie_bez_sygnalu(kod, klucz, stan.dzisiaj)
        if trafienie is None:
            continue
        pasuje, _ = pasuje_do_firmy(wpis, stan, dzien_oceny(stan, trafienie))
        if pasuje:
            wynik.append(trafienie)
    return tuple(wynik)


def _trafienie_sprawy(kod: str, klucz: str, stan: Stan) -> sy_wykrywacze.Trafienie | None:
    """Trafienie sprawy po kluczu: z wykrywacza, z klucza zgłoszonego przez człowieka, a w ostateczności z odpowiedzi
    albo decyzji (sprawa, której program już nie widzi, ale na którą człowiek odpowiedział). `None`: brak sygnału."""
    trafienie = next((t for t in _trafienia(kod, stan) if t.klucz == klucz), None)
    if trafienie is None:
        trafienie = trafienie_reczne(kod, klucz, stan.dzisiaj)
    if trafienie is None and (kod, klucz) in stan.sprawy_do_dolozenia():
        trafienie = trafienie_bez_sygnalu(kod, klucz, stan.dzisiaj)
    return trafienie


def termin_sprawy(cfg: Konfiguracja, conn: sqlite3.Connection, *, kod: str, klucz: str, dzisiaj: date) -> date | None:
    """Termin sprawy z wykrycia albo z klucza zgłoszonego; `None`, gdy sprawy nie ma albo program nie zna terminu.
    Czysty odczyt. Zapis decyzji go używa, żeby odmawiać odkładania po terminie."""
    trafienie = _trafienie_sprawy(kod, klucz, Stan(cfg, conn, dzisiaj))
    return None if trafienie is None else trafienie.termin


def sygnal_widoczny(cfg: Konfiguracja, conn: sqlite3.Connection, *, kod: str, klucz: str, dzisiaj: date) -> bool:
    """Czy wykrywacz dziś widzi tę sprawę. Sprawa zgłoszona ręcznie i okres, którego wykrywacz nie widzi, sygnału nie mają."""
    trafienie = _trafienie_sprawy(kod, klucz, Stan(cfg, conn, dzisiaj))
    return trafienie is not None and not trafienie.bez_sygnalu


def _fakty_sprawy(
    karta: ks.Karta, stan: Stan, trafienie: sy_wykrywacze.Trafienie, odpowiedzi: Mapping[str, str]
) -> dict[str, sw.Fakt]:
    """Fakty warunków karty: najpierw z programu, a gdy program ich nie zna, z odpowiedzi człowieka."""
    nazwy = {warunek.fakt for wyjscie in karta.wyjscia for warunek in wyjscie.warunki}
    return {nazwa: sw.fakt(nazwa, stan, trafienie, odpowiedzi) for nazwa in sorted(nazwy)}


def fakty_do_stanu(fakty: Mapping[str, sw.Fakt]) -> dict[str, dict[str, str | None]]:
    """Fakty w stanie karty: wartość i skąd program ją wziął (`program` albo odpowiedź człowieka)."""
    return {nazwa: {"wartosc": fakt.wartosc, "zrodlo": fakt.zrodlo} for nazwa, fakt in fakty.items()}


def _nie_dotyczy_aktualne(stan: Stan, trafienie: sy_wykrywacze.Trafienie) -> bool:
    """Czy decyzja `nie_dotyczy` nadal trzyma sprawę schowaną. Trzyma, dopóki fakty (wartość i źródło) są takie jak w
    obrazie decyzji; kwoty i dzień do porównania nie wchodzą."""
    decyzja = stan.decyzja(trafienie.karta, trafienie.klucz)
    if decyzja is None or decyzja.rodzaj != "nie_dotyczy" or decyzja.bez_sygnalu:
        # Decyzja zapadła bez sygnału: gdy sygnał wraca, sprawa wraca na listę, bez względu na fakty.
        return False
    karta = ks.karta(trafienie.karta)
    odpowiedzi = stan.odpowiedzi(trafienie.karta, trafienie.klucz)
    fakty = fakty_do_stanu(_fakty_sprawy(karta, stan, trafienie, odpowiedzi))
    return bool(json.loads(decyzja.obraz).get("fakty") == fakty)


def _nie_dotyczy(stan: Stan, trafienie: sy_wykrywacze.Trafienie) -> bool:
    """Ostatnia decyzja sprawy to `nie_dotyczy`."""
    decyzja = stan.decyzja(trafienie.karta, trafienie.klucz)
    return decyzja is not None and decyzja.rodzaj == "nie_dotyczy"


def _odlozona_do_dnia(stan: Stan, trafienie: sy_wykrywacze.Trafienie) -> bool:
    """Sprawa odłożona chowa się do dnia `przypomnij_od` (w tym dniu wraca)."""
    decyzja = stan.decyzja(trafienie.karta, trafienie.klucz)
    return (
        decyzja is not None
        and decyzja.rodzaj == "odlozone"
        and decyzja.przypomnij_od is not None
        and stan.dzisiaj < decyzja.przypomnij_od
    )


def _dopisek(stan: Stan, trafienie: sy_wykrywacze.Trafienie) -> str:
    """Zakończona sprawa, której sygnał jeszcze trwa, zostaje na liście z dopiskiem."""
    decyzja = stan.decyzja(trafienie.karta, trafienie.klucz)
    if decyzja is None or decyzja.rodzaj != "zakonczone":
        return ""
    return f"Zakończona {dzien_tekst(decyzja.dzien)}, ale program nadal widzi brak."


def wykryj(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    dzisiaj: date,
    skrzynka: uslugi_skrzynka.Skrzynka | None = None,
) -> Wykryte:
    """Lista sytuacji podmiotu na `dzisiaj`. Czysty odczyt: nic nie zapisuje.

    Przykrycie: karta ważna z choć jednym niewstrzymanym wyjściem chowa trafienie tamtej karty o tym samym
    okresie (wiersz trafia do `schowane`). Wyjątek wykrywacza i odmowa karty idą do `nie_sprawdzono`, jeden wpis
    na kartę, i nie gaszą reszty."""
    stan = Stan(cfg, conn, dzisiaj, skrzynka)
    wpisy = {wpis.kod: wpis for wpis in ks.indeks()}
    powody: dict[str, str] = {}

    def zglos(kod: str, zdanie: str) -> None:
        powody.setdefault(kod, zdanie)

    brane: set[str] = set()
    for wpis in wpisy.values():
        pasuje, powod = pasuje_do_firmy(wpis, stan, dzisiaj)
        if pasuje:
            brane.add(wpis.kod)
        if powod is not None:
            zglos(wpis.kod, powod[1])

    wyjatki: list[tuple[str, str]] = []
    try:
        jpk_nie = _jpk_nie_sprawdzono(stan)
    except Exception:  # noqa: BLE001 — te same zaleglosci czyta wykrywacz B01, który zgłasza ten wyjątek w `wyjatki`
        jpk_nie = ()
    trafienia: list[sy_wykrywacze.Trafienie] = []
    widziane: set[tuple[str, str]] = set()
    for kod in sy_wykrywacze.WYKRYWACZE:
        try:
            znalezione = _trafienia(kod, stan)
        except Exception as blad:  # noqa: BLE001 — wykrywacz czyta wiele usług; jego błąd idzie do listy, nie gasi reszty
            wyjatki.append((kod, str(blad)))
            continue
        for trafienie in znalezione:
            widziane.add((trafienie.karta, trafienie.klucz))
            wpis_karty = wpisy.get(trafienie.karta)
            if wpis_karty is None:
                zglos(trafienie.karta, "Tej karty nie ma w tej wersji programu.")
                continue
            pasuje, powod = pasuje_do_firmy(wpis_karty, stan, dzien_oceny(stan, trafienie))
            if powod is not None:
                zglos(wpis_karty.kod, powod[1])
            if pasuje:
                trafienia.append(trafienie)

    # Sprawy bez sygnału (człowiek już w nie wszedł) zbiera się osobno: nie przykrywają innych kart i nie są
    # przykrywane. Dokłada się je po przykryciu, a `nie_dotyczy` i odkładanie działają na nie tak samo jak na sprawach z sygnałem.
    bez_sygnalu = _sprawy_bez_sygnalu(stan, wpisy, widziane)

    # `nie_dotyczy` chowa sprawę z sygnałem, dopóki jej fakty są takie jak w obrazie decyzji. Nie przykrywa innych kart.
    brzmienia = _brzmienia()
    ukryte: list[sy_wykrywacze.Trafienie] = []
    kandydaci: list[sy_wykrywacze.Trafienie] = []
    for trafienie in trafienia:
        if _nie_dotyczy_aktualne(stan, trafienie):
            ukryte.append(trafienie)
        else:
            kandydaci.append(trafienie)

    # Przykrycie liczy się na kandydatach z sygnałem, także na odłożonych: do dnia powrotu nadal przykrywają.
    przykryte_pozostaly: list[sy_wykrywacze.Trafienie] = []
    for trafienie in kandydaci:
        if _przykryte(trafienie, kandydaci, dzisiaj, brzmienia):
            ukryte.append(trafienie)
        else:
            przykryte_pozostaly.append(trafienie)

    # Odłożone z sygnałem chowają się dopiero po przykryciu, do dnia `przypomnij_od`.
    widoczne: list[sy_wykrywacze.Trafienie] = []
    for trafienie in przykryte_pozostaly:
        if _odlozona_do_dnia(stan, trafienie):
            ukryte.append(trafienie)
        else:
            widoczne.append(trafienie)

    # Sprawy bez sygnału: `nie_dotyczy` chowa się zawsze (bez sygnału nie ma czego ponownie pokazywać), a odkładana
    # wraca w dniu `przypomnij_od`. Zakończone odpadły już przy zbieraniu.
    for trafienie in bez_sygnalu:
        if _nie_dotyczy(stan, trafienie) or _odlozona_do_dnia(stan, trafienie):
            ukryte.append(trafienie)
        else:
            widoczne.append(trafienie)

    wiersze = _wiersze(widoczne, stan)
    schowane = _wiersze(ukryte, stan)
    na_miesiac = _na_miesiac(wiersze)
    return Wykryte(
        na_dzien=dzisiaj,
        wiersze=wiersze,
        na_miesiac=na_miesiac,
        pozostalo=len(wiersze) - len(na_miesiac),
        nie_sprawdzono=tuple(list(powody.items()) + list(jpk_nie) + wyjatki),
        zastrzezenie=ks.zastrzezenie(_najstarsze_sprawdzenie(brane if brane else set(wpisy))),
        schowane=schowane,
    )


def _najstarsze_sprawdzenie(kody: set[str]) -> date:
    """Najstarsza data `sprawdzono` z podanych kart. Zastrzeżenie listy mówi, jak stare są przepisy, na których stoi."""
    return min(ks.karta(kod).sprawdzono for kod in kody)


def _jpk_nie_sprawdzono(stan: Stan) -> tuple[tuple[str, str], ...]:
    """Okresy JPK, których program nie umie rozstrzygnąć (np. status VAT albo metoda za okres), jako jeden wpis pod B01.
    Trafień nie ma, bo nie wiadomo, czy obowiązek istnieje, ale ekran ma to pokazać."""
    wpisy = sorted(
        (n for n in stan.zaleglosci.nie_sprawdzono if n.obowiazek in ("JPK_V7M", "JPK_V7K")),
        key=lambda n: n.okres,
    )
    if not wpisy:
        return ()
    zdania = "; ".join(f"{n.okres}: {n.powod}" for n in wpisy)
    return (("B01", f"Nie wiemy, czy złożono JPK. {zdania}"),)


def dzien_oceny(stan: Stan, trafienie: sy_wykrywacze.Trafienie) -> date:
    """Dzień, na który ocenia się formę i VAT sytuacji: dla pozycji za miesiąc ostatni czynny dzień tego miesiąca
    (`Stan.dzien_oceny`), dla pozostałych dziś. Jedna reguła dla `wykryj` i `otworz`, żeby karta z listy i karta otwarta
    nie rozchodziły się co do formy i VAT."""
    if trafienie.okres is None:
        return stan.dzisiaj
    return stan.dzien_oceny(trafienie.okres)


def _przykryte(
    trafienie: sy_wykrywacze.Trafienie,
    wszystkie: Sequence[sy_wykrywacze.Trafienie],
    dzisiaj: date,
    brzmienia: Mapping[str, str],
) -> bool:
    for inne in wszystkie:
        if inne.karta == trafienie.karta or inne.okres != trafienie.okres:
            continue
        karta_inna = ks.karta(inne.karta)
        if trafienie.karta not in karta_inna.przykrywa or not ks.karta_wazna(karta_inna, dzisiaj):
            continue
        if any(ks.powod_wstrzymania(w, karta_inna.sprawdzono, dzisiaj, brzmienia) is None for w in karta_inna.wyjscia):
            return True
    return False


def _wiersze(trafienia: Sequence[sy_wykrywacze.Trafienie], stan: Stan) -> tuple[WierszSytuacji, ...]:
    """Wiersze posortowane: pilność, potem kwota malejąco (kwota reprezentanta), potem kod karty."""
    grupy: dict[str, list[sy_wykrywacze.Trafienie]] = {}
    for trafienie in trafienia:
        grupy.setdefault(trafienie.karta, []).append(trafienie)
    pozycje: list[tuple[int, Decimal, str, WierszSytuacji]] = []
    for grupa in grupy.values():
        wiersz = _wiersz(grupa, stan)
        najstarszy = _reprezentant(grupa, stan)
        kwota = najstarszy.kwota if najstarszy.kwota is not None else Decimal("0")
        pozycje.append((wiersz.pilnosc, -kwota, wiersz.karta, wiersz))
    pozycje.sort(key=lambda p: (p[0], p[1], p[2]))
    return tuple(p[3] for p in pozycje)


def _na_miesiac(wiersze: Sequence[WierszSytuacji]) -> tuple[WierszSytuacji, ...]:
    wybrane: list[WierszSytuacji] = []
    okazje = 0
    for wiersz in wiersze:
        if wiersz.podejrzenie:
            continue
        if ks.karta(wiersz.karta).rodzaj == "okazja":
            if okazje:
                continue
            okazje += 1
        wybrane.append(wiersz)
        if len(wybrane) == 3:
            break
    return tuple(wybrane)


def katalog(cfg: Konfiguracja, conn: sqlite3.Connection, *, dzisiaj: date) -> tuple[ks.WpisIndeksu, ...]:
    """Karty, które pasują do formy i VAT na dzisiaj, w kolejności kodu."""
    stan = Stan(cfg, conn, dzisiaj)
    return tuple(wpis for wpis in sorted(ks.indeks(), key=lambda w: w.kod) if pasuje_do_firmy(wpis, stan, dzisiaj)[0])


def _kwota_tekst(wynik: sl.Wynik) -> str | None:
    return None if wynik.kwota is None else str(wynik.kwota)


def _widok_nieaktualny(
    karta: ks.Karta,
    klucz: str,
    dzisiaj: date,
    termin: date | None,
    wyniki: Mapping[str, sl.Wynik],
    komunikat: str,
    wazna: bool,
    decyzja: DecyzjaSprawy | None,
    fakty: Mapping[str, dict[str, str | None]],
) -> WidokKarty:
    do_kiedy = f"Termin: {dzien_tekst(termin)}." if termin is not None else ""
    stan_dane = {
        "karta": karta.kod,
        "klucz": klucz,
        "dzien": dzisiaj.isoformat(),
        "sprawdzono": karta.sprawdzono.isoformat(),
        "fakty": dict(fakty),
        "warunki": {},
        "kwoty": {liczenie.etykieta: _kwota_tekst(wyniki[liczenie.nazwa]) for liczenie in karta.liczenia if liczenie.nazwa in wyniki},
        "decyzja_id": None if decyzja is None else decyzja.id,
    }
    stan_kodu = json.dumps(stan_dane, sort_keys=True, ensure_ascii=False)
    return WidokKarty(
        kod=karta.kod,
        klucz=klucz,
        tytul=karta.tytul,
        najpierw="",
        do_kiedy=do_kiedy,
        ile="",
        sytuacja=karta.sytuacja,
        pytania=(),
        do_policzenia=(),
        do_ustalenia=(),
        wyjscia=(),
        wstrzymane=(),
        liczby=(),
        poza_skala=(),
        mity=(),
        kiedy_do_doradcy=karta.kiedy_do_doradcy,
        wazna=wazna,
        sygnal_brak=False,
        komunikat=komunikat,
        zastrzezenie=ks.zastrzezenie(karta.sprawdzono),
        stan_prawny_na=karta.sprawdzono,
        kod_stanu=plan_zmiany.kod_planu(json.loads(stan_kodu)),
        stan_kodu=stan_kodu,
        decyzja=decyzja,
    )


def trafienie_reczne(kod: str, klucz: str, dzisiaj: date) -> sy_wykrywacze.Trafienie | None:
    """Trafienie zgłoszone przez człowieka: klucz `zgloszona:RRRR-MM-DD`, bez wykrywacza.

    Kwota jest nieznana, bo sprawy zgłoszonej przez człowieka program nie wylicza sam: powod to zdanie o tym, czego brakuje.
    Inne klucze idzą przez wykrywacze. Zwraca `None`, gdy klucz nie ma tej postaci albo data jest zła."""
    prefiks = "zgloszona:"
    if not klucz.startswith(prefiks):
        return None
    try:
        termin = date.fromisoformat(klucz[len(prefiks):])
    except ValueError:
        return None
    return sy_wykrywacze.Trafienie(
        karta=kod,
        klucz=klucz,
        okres=None,
        termin=termin,
        kwota=None,
        pozycja_skrzynki=None,
        podejrzenie=True,
        powod_kwoty="Kwoty tej sprawy program nie zna: podaj ją w karcie, wtedy policzymy odsetki.",
        bez_sygnalu=True,
    )


def sprawdz_klucz(klucz: str) -> None:
    """Klucz ma jedną z dwóch postaci. Zła postać albo data to odmowa z podanym formatem, nie pusta karta."""
    if _RE_KLUCZ_ZGLOSZONEJ.fullmatch(klucz):
        try:
            date.fromisoformat(klucz.split(":", 1)[1])
            return
        except ValueError:
            pass
    elif _RE_KLUCZ_OKRESU.fullmatch(klucz):
        try:
            date.fromisoformat(klucz.split(":", 1)[1] + "-01")
            return
        except ValueError:
            pass
    raise BladProgramuError(TEKST_ZLY_KLUCZ, kod="sytuacje.zly_klucz")


def _tekst_brak_sygnalu(dzisiaj: date) -> str:
    return f"Tej sytuacji nie ma na dzień {dzien_tekst(dzisiaj)}. Możliwe, że sprawa jest już załatwiona albo dane się zmieniły."


def otworz(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kod: str,
    klucz: str,
    dzisiaj: date,
) -> WidokKarty:
    """Widok karty dla jednej sytuacji. Bez odpowiedzi człowieka wyjścia, które od nich zależzą, nie są możliwe.

    Najpierw szuka się trafienia po kluczu, potem ocenia forma i VAT dnia tego trafienia (`dzien_oceny`): ta sama reguła,
    co w `wykryj`, więc karta z listy i karta otwarta nie rozchodzą się co do dnia."""
    sprawdz_klucz(klucz)
    karta = ks.karta(kod)
    stan = Stan(cfg, conn, dzisiaj)
    wpis = next(w for w in ks.indeks() if w.kod == kod)
    trafienie = _trafienie_sprawy(kod, klucz, stan)
    # Odmowa dopasowania idzie przed brakiem sygnału: karta, której firma nie dotyczy, nie ma wykrycia i nie ma co szukać.
    dzien = dzien_oceny(stan, trafienie) if trafienie is not None else dzisiaj
    pasuje, powod = pasuje_do_firmy(wpis, stan, dzien)
    if not pasuje:
        if powod is not None:
            raise BladProgramuError(powod[1], kod="sytuacje.brak_profilu")
        raise BladProgramuError(_zdanie_odmowy(wpis, stan, dzien), kod="sytuacje.nie_dla_tej_firmy")
    decyzja = stan.decyzja(kod, klucz)
    if trafienie is None:
        widok = _widok_nieaktualny(
            karta,
            klucz,
            dzisiaj,
            None,
            {},
            _tekst_brak_sygnalu(dzisiaj),
            ks.karta_wazna(karta, dzisiaj),
            decyzja,
            {},
        )
        return replace(widok, sygnal_brak=True)

    odpowiedzi = stan.odpowiedzi(kod, klucz)
    brzmienia = _brzmienia()
    wazna = ks.karta_wazna(karta, dzisiaj)
    wyniki = sl.policz(karta, stan, trafienie, odpowiedzi)
    fakty_sprawy = _fakty_sprawy(karta, stan, trafienie, odpowiedzi)
    fakty = fakty_do_stanu(fakty_sprawy)
    if not wazna or _najpierw_wstrzymane(karta):
        if wazna:
            komunikat = TEKST_ZMIENIONY_PRZEPIS
        else:
            komunikat = ks.TEKST_NIEAKTUALNA.format(
                dzień=dzien_tekst(karta.wazna_do + timedelta(days=1)), sprawdzono=dzien_tekst(karta.sprawdzono)
            )
        return _widok_nieaktualny(karta, klucz, dzisiaj, trafienie.termin, wyniki, komunikat, wazna, decyzja, fakty)

    wyniki_warunkow = {
        wyjscie.kod: tuple(sw.ocen_warunek(warunek, fakty_sprawy[warunek.fakt]) for warunek in wyjscie.warunki)
        for wyjscie in karta.wyjscia
    }
    wstrzymane = _wyjscia_wstrzymane(karta, dzisiaj, brzmienia)
    stale = _stale(trafienie, dzisiaj)
    widoki = [
        _widok_wyjscia(wyjscie, wyniki_warunkow[wyjscie.kod], wyniki, stale)
        for wyjscie in karta.wyjscia
        if wyjscie.kod not in wstrzymane
    ]
    widoki.sort(key=lambda w: KOLEJNOSC_WYJSC[w.stan])
    pytania = sw.pytania_do_zadania(karta, wyniki_warunkow, odpowiedzi, frozenset(wstrzymane))
    uzyte_w_liczeniach = {wartosc for liczenie in karta.liczenia for _, wartosc in liczenie.parametry}
    wiersze_tabeli: tuple[sl.WierszTabeli, ...] = ()
    zalozenia_tabeli = ""
    pytania_tabeli: tuple[tuple[ks.Pytanie, str], ...] = ()
    fakty_tabeli: frozenset[str] = frozenset()
    for liczenie_tabeli in karta.liczenia:
        if liczenie_tabeli.rodzaj not in ks.RODZAJE_TABEL:
            continue
        wynik_tabeli = wyniki[liczenie_tabeli.nazwa]
        wiersze_tabeli = wynik_tabeli.wiersze[:MAKS_WIERSZY_TABELI]
        zalozenia_tabeli = wynik_tabeli.zalozenia
        fakty_tabeli = frozenset(wartosc for _, wartosc in liczenie_tabeli.parametry)
        pytania_tabeli = tuple((p, odpowiedzi.get(p.fakt, "")) for p in karta.pytania if p.fakt in fakty_tabeli)
        break
    do_policzenia = tuple(p for p in karta.pytania if p.fakt in uzyte_w_liczeniach and p.fakt not in fakty_tabeli)
    # Udana tabela idzie do widoku jako wiersze, a nie jako jedna kwota: w Liczbach zostają kwoty i odmowy z powodem.
    liczby = tuple(
        (liczenie.etykieta, sl.napis(wyniki[liczenie.nazwa], z_powodem=True))
        for liczenie in karta.liczenia
        if not (liczenie.rodzaj in ks.RODZAJE_TABEL and wyniki[liczenie.nazwa].wiersze)
    )
    tekst_najpierw, tekst_ile, tekst_do_kiedy = _najpierw_tekst(karta, trafienie)
    kwoty_stanu = {liczenie.etykieta: _kwota_tekst(wyniki[liczenie.nazwa]) for liczenie in karta.liczenia}
    kwoty_stanu.update({f"tabela: {wiersz.nazwa}": wiersz.na_reke for wiersz in wiersze_tabeli})
    stan_dane: dict[str, object] = {
        "karta": karta.kod,
        "klucz": klucz,
        "dzien": dzisiaj.isoformat(),
        "sprawdzono": karta.sprawdzono.isoformat(),
        "fakty": fakty,
        "warunki": {w.tekst: w.stan for ws in wyniki_warunkow.values() for w in ws},
        "kwoty": kwoty_stanu,
        "decyzja_id": None if decyzja is None else decyzja.id,
    }
    if pytania_tabeli:
        stan_dane["odpowiedzi_tabeli"] = {p.fakt: odpowiedz for p, odpowiedz in pytania_tabeli}
    stan_kodu = json.dumps(stan_dane, sort_keys=True, ensure_ascii=False)
    return WidokKarty(
        kod=karta.kod,
        klucz=klucz,
        tytul=karta.tytul,
        najpierw=sl.wstaw(tekst_najpierw, wyniki, stale),
        do_kiedy=sl.wstaw(tekst_do_kiedy, wyniki, stale),
        ile=sl.wstaw(tekst_ile, wyniki, stale),
        sytuacja=karta.sytuacja,
        pytania=pytania,
        do_policzenia=do_policzenia,
        do_ustalenia=karta.do_ustalenia,
        wyjscia=tuple(widoki),
        wstrzymane=tuple(sorted(wstrzymane.items())),
        liczby=liczby,
        poza_skala=karta.poza_skala,
        mity=karta.mity,
        kiedy_do_doradcy=karta.kiedy_do_doradcy,
        wazna=True,
        sygnal_brak=False,
        komunikat="",
        zastrzezenie=ks.zastrzezenie(karta.sprawdzono),
        stan_prawny_na=karta.sprawdzono,
        kod_stanu=plan_zmiany.kod_planu(json.loads(stan_kodu)),
        stan_kodu=stan_kodu,
        tabela=wiersze_tabeli,
        zalozenia_tabeli=zalozenia_tabeli,
        pytania_tabeli=pytania_tabeli,
        decyzja=decyzja,
    )


def _wyjscia_wstrzymane(karta: ks.Karta, dzisiaj: date, brzmienia: Mapping[str, str]) -> dict[str, str]:
    wstrzymane: dict[str, str] = {}
    for wyjscie in karta.wyjscia:
        powod = ks.powod_wstrzymania(wyjscie, karta.sprawdzono, dzisiaj, brzmienia)
        if powod is not None:
            wstrzymane[wyjscie.kod] = powod
    return wstrzymane


def _widok_wyjscia(
    wyjscie: ks.Wyjscie,
    warunki: tuple[sw.WynikWarunku, ...],
    wyniki: Mapping[str, sl.Wynik],
    stale: Mapping[str, str],
) -> WidokWyjscia:
    def tekst(tresc: str) -> str:
        return sl.wstaw(tresc, wyniki, stale)

    return WidokWyjscia(
        kod=wyjscie.kod,
        nazwa=wyjscie.nazwa,
        stan=sw.ocen_wyjscie(warunki),
        warunki=warunki,
        kroki=tuple(tekst(krok.tekst) for krok in wyjscie.kroki),
        do_kiedy=tekst(wyjscie.do_kiedy),
        koszt=tekst(wyjscie.koszt),
        co_zamyka=tekst(wyjscie.co_zamyka),
        ryzyko=tekst(wyjscie.ryzyko),
        pewnosc=wyjscie.pewnosc,
        rozstrzygniecia=wyjscie.rozstrzygniecia,
        ochrona=tekst(wyjscie.ochrona),
        skutek_w_ksiegach=tekst(wyjscie.skutek_w_ksiegach),
        operacja_w_programie=tekst(wyjscie.operacja_w_programie),
        dowody=wyjscie.dowody,
        podstawy=wyjscie.podstawy,
    )
