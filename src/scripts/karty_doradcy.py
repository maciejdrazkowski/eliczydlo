"""Zamiana wydania kart doradcy z JSON na pliki TOML z sprawdzonymi cytatami.

Karta składa się z JSON wydania, nakładki autora, wpisów ostrzeżeń, wykazu nazw aktów i poprawek jednostek. Każdy cytat
sprawdza się w brzmieniu jednostki, a potem w tekście aktu. Cytat bez potwierdzenia wstrzymuje wyjście
i trafia do raportu. Karta z błędem nie powstaje, pozostałe tak. Na tych samych danych w tym samym dniu
pliki nie zmieniają się bajtem.

Uruchomienie z katalogu src:
    python3 scripts/karty_doradcy.py --zrodlo KATALOG --teksty /root/akty-eli --kody B01,A03
"""

from __future__ import annotations

import argparse
import calendar
import json
import re
import sys
import tomllib
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

from cytaty import WynikCytatu, przyszle_brzmienia, rozpoznaj_akt, sprawdz_cytat
from eliczydlo.moduly.doradca.karty import bledy_karty
from eliczydlo.moduly.doradca.karty import wczytaj as wczytaj_karte
from eliczydlo.przepisy import zbior
from eliczydlo.przepisy.gramatyka import sprawdz_jednostke
from eliczydlo.silnik.odmowa import Odmowa, Podstawa
from eliczydlo.silnik.podstawa import Przepisy

SRC = Path(__file__).resolve().parents[1]
TU = Path(__file__).resolve().parent
KATALOG_KART = SRC / "eliczydlo" / "moduly" / "doradca" / "karty"
NAKLADKI = TU / "karty_nakladki"
OSTRZEZENIA = TU / "karty_ostrzezenia"
AKTY_KART = TU / "karty_akty.toml"
JEDNOSTKI_KART = TU / "karty_jednostki.toml"

# Zdanie pokazywane, gdy ostrzeżenie nie ma jeszcze połączenia z przepisem. Brak połączenia jest dopuszczalny, bo karta może powstać przed opisaniem przepisu.
_BEZ_PRZEPISU = "Jeszcze nie połączone z przepisem."
_DLUGOSC_POCZATKU = 40
# Zdanie o wyniku, który zależy od urzędu, daje warunek URZAD, którego program nie rozstrzyga.
_URZAD = re.compile(r"urz|organ|sąd|ZUS|kontrol|decyzj", re.IGNORECASE)

_POLA_NAKLADKI = frozenset(
    {
        "rodzaj",
        "kogo",
        "przykrywa",
        "slowa",
        "skrot_listy",
        "sytuacja",
        "okno_czasu",
        "wazna_do_najpozniej",
        "dotyczy",
        "najpierw",
        "pytanie",
        "warunek",
        "warunek_dodatkowy",
        "liczenie",
        "krok",
        "wyjscie",
        "przyszle_brzmienie",
    }
)
_POLA_NAJPIERW = frozenset({"tekst", "do_kiedy", "ile", "tekst_bez_kwoty", "ile_bez_kwoty", "podstawa"})
_POLA_PYTANIA = frozenset({"fakt", "tresc", "typ", "odpowiedzi", "po_co", "gdy"})
_POLA_WARUNKU = frozenset({"wyjscie", "numer", "poczatek", "tekst", "fakt", "rowne", "ocenia"})
_POLA_WARUNKU_DODATKOWEGO = frozenset({"wyjscie", "tekst", "fakt", "rowne", "ocenia"})
_POLA_LICZENIA = frozenset({"numer", "etykieta", "nazwa", "rodzaj", "parametry"})
_POLA_KROKU = frozenset({"wyjscie", "numer", "poczatek", "tekst", "operacja", "dane"})
_POLA_WYJSCIA = frozenset({"numer", "poczatek", "dotyczy", "operacja_w_programie", "obowiazuje_od", "obowiazuje_do"})
_POLA_PRZYSZLEGO = frozenset({"jednostka", "sha256"})
_POLA_WPISU_OSTRZEZENIA = frozenset({"pole", "numer", "poczatek", "podstawa", "bez_przepisu", "usun"})
_POLA_POPRAWKI = frozenset({"eli", "zapis", "jednostka", "powod"})


class BladKarty(ValueError):
    """Błąd jednej karty. Zatrzymuje tylko tę kartę, reszta biegu idzie dalej."""


@dataclass(frozen=True, slots=True)
class Ustawienia:
    zrodlo: Path
    teksty: Path
    katalog_kart: Path
    nakladki: Path
    ostrzezenia: Path
    akty_kart: Path
    jednostki: Path
    dzien: date
    przepisy: Przepisy


@dataclass(slots=True)
class Raport:
    karty_przeniesione: int = 0
    karty_niezgodne: int = 0
    cytaty_przeniesione: int = 0
    cytaty_niezgodne: int = 0
    poprawki_nieuzyte: int = 0
    wiersze: list[str] = field(default_factory=list)

    def wiersz(self, tekst: str) -> None:
        self.wiersze.append(tekst)


@dataclass(frozen=True, slots=True)
class _Podstawa:
    zapis: dict[str, object]
    znaleziony: bool
    jednostka: str


@dataclass(slots=True)
class _Kontekst:
    kod: str
    u: Ustawienia
    raport: Raport
    karty_akty: tuple[tuple[str, str], ...]
    poprawki: Mapping[tuple[str, str], str]
    # Napisy aktów już rozpoznane w tej karcie, żeby napis bez pozycji znalazł się w tej samej karcie.
    pary: list[tuple[str, str]] = field(default_factory=list)
    # Dodatkowe sumy brzmień z nakładki, po jednostce.
    przyszle_sha: dict[str, list[str]] = field(default_factory=dict)
    # Czy któraś podstawa nie ma sumy brzmienia. Wtedy karta żyje krócej.
    bez_skrotu: bool = False

    def eli(self, napis: str) -> str:
        eli = rozpoznaj_akt(napis, tuple(self.pary) + self.karty_akty)
        if (napis, eli) not in self.pary:
            self.pary.append((napis, eli))
        return eli


def przetworz(u: Ustawienia, kody: list[str]) -> Raport:
    raport = Raport()
    akty = _wczytaj_akty_kart(u.akty_kart)
    poprawki = _wczytaj_poprawki(u.jednostki)
    for kod in kody:
        ctx = _Kontekst(kod=kod, u=u, raport=raport, karty_akty=akty, poprawki=poprawki)
        try:
            dane = _karta_toml(ctx)
            tekst = toml_tekst(dane)
            bledy = bledy_karty(wczytaj_karte(tekst, f"{kod}.toml"))
        except (BladKarty, ValueError, KeyError, Odmowa) as blad:
            bledy = (str(blad),)
        if bledy:
            for komunikat in bledy:
                raport.wiersz(f"BŁĄD {komunikat}")
            raport.karty_niezgodne += 1
            if (u.katalog_kart / f"{kod}.toml").is_file():
                raport.wiersz(f"{kod}: stary plik karty zostaje w katalogu, bo nowy nie powstał.")
            continue
        _zapisz(u, kod, tekst, raport)
    for plik in sorted(u.ostrzezenia.glob("*.toml")):
        if plik.stem not in kody:
            raport.wiersz(f"{plik.stem}: plik ostrzeżeń pominięty, bo tej karty nie ma w biegu.")
    _sprawdz_poprawki(u, akty, poprawki, raport)
    return raport


def _zapisz(u: Ustawienia, kod: str, tekst: str, raport: Raport) -> None:
    u.katalog_kart.mkdir(parents=True, exist_ok=True)
    plik = u.katalog_kart / f"{kod}.toml"
    nowe = tekst.encode("utf-8")
    # Zapis tylko przy zmianie bajtów, żeby drugi bieg na tych samych danych nie ruszał pliku.
    if not plik.is_file() or plik.read_bytes() != nowe:
        plik.write_bytes(nowe)
    raport.karty_przeniesione += 1


def _karta_toml(ctx: _Kontekst) -> dict[str, object]:
    kod = ctx.kod
    plik_json = ctx.u.zrodlo / f"{kod}.json"
    if not plik_json.is_file():
        raise BladKarty(f"{kod}: brak pliku JSON {plik_json}")
    j = json.loads(plik_json.read_text(encoding="utf-8"))
    if not isinstance(j, dict) or j.get("kod") != kod:
        raise BladKarty(f"{kod}: plik JSON nie ma tego kodu karty")
    plik_nakladki = ctx.u.nakladki / f"{kod}.toml"
    if not plik_nakladki.is_file():
        raise BladKarty(f"{kod}: brak nakładki {plik_nakladki}")
    nak = tomllib.loads(plik_nakladki.read_text(encoding="utf-8"))
    return _karta(ctx, j, nak, _wpisy_ostrzezen(ctx))


def _karta(
    ctx: _Kontekst,
    j: Mapping[str, object],
    nak: Mapping[str, object],
    wpisy_ostrzezen: dict[tuple[str, int], dict[str, object]],
) -> dict[str, object]:
    kod = ctx.kod
    dzien = ctx.u.dzien
    _sprawdz_pola(nak, _POLA_NAKLADKI, f"{kod} nakładka")
    for pole in ("najpierw", "skrot_listy", "rodzaj"):
        if pole not in nak:
            raise BladKarty(f"{kod}: nakładka nie ma pola {pole}")
    _przyszle_sumy(ctx, nak)

    najpierw = _najpierw(ctx, nak)
    wyjscia, pytania_warunkow, opisy = _wyjscia(ctx, j, nak)
    if wyjscia and all(w["wstrzymane"] for w in wyjscia):
        # Karta bez żadnej drogi do pokazania byłaby pusta, więc nie powstaje.
        raise BladKarty(f"{kod}: wstrzymane są wszystkie wyjścia, karta nie powstaje.")
    do_ustalenia = list(opisy)
    for pytanie in _napisy(j, "pytania", kod):
        do_ustalenia.append(_do_ustalenia(pytanie, kod))
    liczenia = _liczenia(ctx, j, nak)
    mity = _ostrzezenia(ctx, "mity", _napisy(j, "mity", kod), wpisy_ostrzezen)
    poza_skala = _ostrzezenia(ctx, "poza_skala", _napisy(j, "poza_skala", kod), wpisy_ostrzezen)
    if wpisy_ostrzezen:
        pole, numer = next(iter(wpisy_ostrzezen))
        raise BladKarty(f"{kod}: wpis {pole} {numer} nie ma pozycji w JSON.")

    wazna_do = _dodaj_miesiace(dzien, 6 if ctx.bez_skrotu else 12)
    if "wazna_do_najpozniej" in nak:
        najpozniej = nak["wazna_do_najpozniej"]
        if not isinstance(najpozniej, date):
            raise BladKarty(f"{kod}: wazna_do_najpozniej musi być datą.")
        wazna_do = min(wazna_do, najpozniej)

    karta: dict[str, object] = {
        "kod": kod,
        "tytul": _tekst(j, "tytul", kod),
        "skrot_listy": nak["skrot_listy"],
        "sytuacja": nak.get("sytuacja", j.get("sytuacja", "")),
        "okno_czasu": nak.get("okno_czasu", j.get("okno_czasu", "")),
        "kogo": nak.get("kogo", ""),
        "rodzaj": nak["rodzaj"],
        "stan": "DO_POKAZANIA" if j.get("gotowa") == "TAK" else "SZKIC",
        "sprawdzono": dzien,
        "wazna_do": wazna_do,
        "przykrywa": _napisy(nak, "przykrywa", kod),
        "slowa": _napisy(nak, "slowa", kod),
        "kiedy_do_doradcy": str(j.get("kiedy_do_doradcy", "")),
        "najpierw": najpierw,
        "pytanie": [dict(p) for p in _tabele(nak, "pytanie", kod)] + pytania_warunkow,
        "do_ustalenia": do_ustalenia,
        "liczenie": liczenia,
        "wyjscie": wyjscia,
        "poza_skala": poza_skala,
        "mit": mity,
    }
    if "dotyczy" in nak:
        karta["dotyczy"] = nak["dotyczy"]
    return karta


def _przyszle_sumy(ctx: _Kontekst, nak: Mapping[str, object]) -> None:
    for wpis in _tabele(nak, "przyszle_brzmienie", ctx.kod):
        _sprawdz_pola(wpis, _POLA_PRZYSZLEGO, f"{ctx.kod} przyszle_brzmienie")
        ctx.przyszle_sha.setdefault(_tekst(wpis, "jednostka", ctx.kod), []).append(_tekst(wpis, "sha256", ctx.kod))


def _najpierw(ctx: _Kontekst, nak: Mapping[str, object]) -> dict[str, object]:
    kod = ctx.kod
    najpierw = nak["najpierw"]
    if not isinstance(najpierw, dict):
        raise BladKarty(f"{kod}: najpierw musi być tabelą.")
    _sprawdz_pola(najpierw, _POLA_NAJPIERW, f"{kod} najpierw")
    podstawy = _podstawy(ctx, _napisy(najpierw, "podstawa", kod), ctx.u.dzien, "najpierw")
    _wszystkie_znalezione(ctx, podstawy, "najpierw")
    wynik: dict[str, object] = {klucz: wartosc for klucz, wartosc in najpierw.items() if klucz != "podstawa"}
    wynik["podstawa"] = [p.zapis for p in podstawy]
    return wynik


def _wyjscia(
    ctx: _Kontekst, j: Mapping[str, object], nak: Mapping[str, object]
) -> tuple[list[dict[str, object]], list[dict[str, object]], list[str]]:
    """Wyjścia z wariantów JSON, pytania z warunków bez nakładki i opisy do ustalenia."""
    kod = ctx.kod
    warianty = _tabele(j, "warianty", kod)
    wyjscia_nak = _indeks(_tabele(nak, "wyjscie", kod), ("numer",), f"{kod} wyjscie")
    warunki_nak = _indeks(_tabele(nak, "warunek", kod), ("wyjscie", "numer"), f"{kod} warunek")
    kroki_nak = _indeks(_tabele(nak, "krok", kod), ("wyjscie", "numer"), f"{kod} krok")
    dodatkowe_nak: dict[str, list[dict[str, object]]] = {}
    for d in _tabele(nak, "warunek_dodatkowy", kod):
        dodatkowe_nak.setdefault(_tekst(d, "wyjscie", kod), []).append(d)
    uzyte_wyjscia: set[tuple[object, ...]] = set()
    uzyte_warunki: set[tuple[object, ...]] = set()
    uzyte_kroki: set[tuple[object, ...]] = set()

    wyjscia: list[dict[str, object]] = []
    pytania: list[dict[str, object]] = []
    opisy: list[str] = []
    for i, wariant in enumerate(warianty, 1):
        kod_w = f"w{i}"
        nazwa = _tekst(wariant, "nazwa", kod)
        wpis_w = wyjscia_nak.get((i,))
        obowiazuje_od: date | None = None
        operacja = ""
        dotyczy: object = []
        if wpis_w is not None:
            uzyte_wyjscia.add((i,))
            _sprawdz_pola(wpis_w, _POLA_WYJSCIA, f"{kod} wyjscie {kod_w}")
            if wpis_w.get("poczatek") != nazwa[:_DLUGOSC_POCZATKU]:
                raise BladKarty(f"{kod} wyjście {kod_w}: nakładka opisuje inny tekst.")
            obowiazuje_od = _data_opcjonalna(wpis_w, "obowiazuje_od", kod)
            operacja = str(wpis_w.get("operacja_w_programie", ""))
            dotyczy = wpis_w.get("dotyczy", [])
        dzien = ctx.u.dzien if obowiazuje_od is None else max(ctx.u.dzien, obowiazuje_od)
        dodatkowe = dodatkowe_nak.get(kod_w, [])

        warunki: list[dict[str, object]] = []
        pytania_w: list[dict[str, object]] = []
        for n, tekst in enumerate(_napisy(wariant, "warunki", kod), 1):
            wpis = warunki_nak.get((kod_w, n))
            if wpis is None:
                fakt = f"{kod.lower()}.w{i}.{n}"
                warunki.append({"tekst": tekst, "fakt": fakt, "rowne": ["tak"], "ocenia": "CZLOWIEK"})
                pytania_w.append(
                    {
                        "fakt": fakt,
                        "tresc": f"Czy to się zgadza: {tekst}",
                        "typ": "WYBOR",
                        "odpowiedzi": [["tak", "Tak"], ["nie", "Nie"]],
                        "po_co": "",
                        "gdy": [],
                    }
                )
                continue
            uzyte_warunki.add((kod_w, n))
            _sprawdz_pola(wpis, _POLA_WARUNKU, f"{kod} warunek {kod_w}.{n}")
            if wpis.get("poczatek") != tekst[:_DLUGOSC_POCZATKU]:
                raise BladKarty(f"{kod} wyjście {kod_w}: nakładka opisuje inny tekst.")
            tekst_nak = str(wpis.get("tekst", tekst))
            ocenia = _napis_wymagany(wpis, "ocenia", kod)
            if ocenia == "OPIS":
                # Zdanie o prawie, a nie o sytuacji firmy, nie jest warunkiem ani pytaniem.
                opisy.append(tekst_nak)
                continue
            warunki.append(
                {
                    "tekst": tekst_nak,
                    "fakt": _napis_wymagany(wpis, "fakt", kod),
                    "rowne": _napisy(wpis, "rowne", kod),
                    "ocenia": ocenia,
                }
            )
        for d in dodatkowe:
            _sprawdz_pola(d, _POLA_WARUNKU_DODATKOWEGO, f"{kod} warunek_dodatkowy {kod_w}")
            warunki.append(
                {
                    "tekst": _tekst(d, "tekst", kod),
                    "fakt": _tekst(d, "fakt", kod),
                    "rowne": _napisy(d, "rowne", kod),
                    "ocenia": _tekst(d, "ocenia", kod),
                }
            )
        wynik_zalezy_od = _tekst(wariant, "wynik_zalezy_od", kod)
        ma_urzad = any(str(w.get("ocenia")) == "URZAD" for (k, _), w in warunki_nak.items() if k == kod_w)
        ma_urzad = ma_urzad or any(str(d.get("ocenia")) == "URZAD" for d in dodatkowe)
        if not wynik_zalezy_od.startswith("NIC") and _URZAD.search(wynik_zalezy_od) and not ma_urzad:
            warunki.append({"tekst": wynik_zalezy_od, "fakt": "", "rowne": [], "ocenia": "URZAD"})

        kroki: list[dict[str, object]] = []
        for n, tekst in enumerate(_napisy(wariant, "kroki", kod), 1):
            krok: dict[str, object] = {"tekst": tekst, "operacja": ""}
            wpis = kroki_nak.get((kod_w, n))
            if wpis is not None:
                uzyte_kroki.add((kod_w, n))
                _sprawdz_pola(wpis, _POLA_KROKU, f"{kod} krok {kod_w}.{n}")
                if wpis.get("poczatek") != tekst[:_DLUGOSC_POCZATKU]:
                    raise BladKarty(f"{kod} wyjście {kod_w}: nakładka opisuje inny tekst.")
                krok["tekst"] = str(wpis.get("tekst", tekst))
                krok["operacja"] = str(wpis.get("operacja", ""))
                dane = [_para_dana(p, kod) for p in _pary(wpis, "dane", kod)]
                if dane:
                    krok["dana"] = dane
            kroki.append(krok)

        podstawy = _podstawy(ctx, _napisy(wariant, "podstawy", kod), dzien, kod_w)
        wstrzymane = next(
            (f"Wstrzymane: nie potwierdziliśmy cytatu z {p.jednostka} w tekście aktu." for p in podstawy if not p.znaleziony),
            "",
        )
        if wstrzymane:
            ctx.raport.wiersz(f"{kod} wyjście {kod_w}: {wstrzymane}")

        wyjscie: dict[str, object] = {
            "kod": kod_w,
            "nazwa": nazwa,
            "dotyczy": dotyczy,
            "warunek": warunki,
            "krok": kroki,
            "do_kiedy": _tekst_opc(wariant, "do_kiedy"),
            "co_zamyka": _tekst_opc(wariant, "co_zamyka"),
            "koszt": _tekst_opc(wariant, "koszt_i_zysk"),
            "ryzyko": _tekst_opc(wariant, "ryzyko"),
            "pewnosc": _tekst_opc(wariant, "pewnosc"),
            "zalezy_od": wynik_zalezy_od,
            "ochrona": _tekst_opc(wariant, "ochrona"),
            "skutek_w_ksiegach": _tekst_opc(wariant, "skutek_w_ksiegach"),
            "operacja_w_programie": operacja,
            "dowod": [{"kod": f"d{n}", "tekst": t} for n, t in enumerate(_napisy(wariant, "dowody", kod), 1)],
            "podstawa": [p.zapis for p in podstawy],
            "rozstrzygniecie": _rozstrzygniecia(_napisy(wariant, "rozstrzygniecia", kod), kod_w, kod),
            "wstrzymane": wstrzymane,
        }
        if obowiazuje_od is not None:
            wyjscie["obowiazuje_od"] = obowiazuje_od
        obowiazuje_do = _data_opcjonalna(wpis_w, "obowiazuje_do", kod) if wpis_w is not None else None
        if obowiazuje_do is not None:
            wyjscie["obowiazuje_do"] = obowiazuje_do
        wyjscia.append(wyjscie)
        pytania.extend(pytania_w)

    _nieuzyte(kod, "wyjscie", wyjscia_nak, uzyte_wyjscia)
    _nieuzyte(kod, "warunek", warunki_nak, uzyte_warunki)
    _nieuzyte(kod, "krok", kroki_nak, uzyte_kroki)
    return wyjscia, pytania, opisy


def _rozstrzygniecia(pozycje: list[str], kod_w: str, kod: str) -> list[dict[str, object]]:
    wynik: list[dict[str, object]] = []
    for pozycja in pozycje:
        czesci = [c.strip() for c in pozycja.split(" | ")]
        if len(czesci) != 6:
            raise BladKarty(f"{kod} wyjście {kod_w}: rozstrzygnięcie ma {len(czesci)} części, oczekiwano 6.")
        sygnatura, data, strona, teza, adres, rodzaj = czesci
        if strona.upper() not in {"ZA", "PRZECIW", "NEUTRALNE"}:
            raise BladKarty(f"{kod} wyjście {kod_w}: nieznana strona orzeczenia {strona}.")
        wynik.append(
            {
                "sygnatura": sygnatura,
                "data": data,
                "strona": strona.upper(),
                "teza": teza,
                "adres": "" if adres == "BAZA LOKALNA" else adres,
                "rodzaj": rodzaj,
            }
        )
    return wynik


def _liczenia(ctx: _Kontekst, j: Mapping[str, object], nak: Mapping[str, object]) -> list[dict[str, object]]:
    kod = ctx.kod
    wpisy = _tabele(nak, "liczenie", kod)
    uzyte: set[int] = set()
    wynik: list[dict[str, object]] = []
    for n, wyliczenie in enumerate(_tabele(j, "wyliczenia", kod), 1):
        etykieta = _tekst(wyliczenie, "co", kod)
        pasujace = [
            (k, wpis)
            for k, wpis in enumerate(wpisy)
            if wpis.get("numer") == n or ("etykieta" in wpis and wpis.get("etykieta") == etykieta)
        ]
        if len(pasujace) > 1:
            raise BladKarty(f"{kod}: liczenie {n} pasuje do więcej niż jednego wpisu nakładki.")
        wpis_liczenia: Mapping[str, object] = {}
        if pasujace:
            k, wpis_liczenia = pasujace[0]
            uzyte.add(k)
            _sprawdz_pola(wpis_liczenia, _POLA_LICZENIA, f"{kod} liczenie {n}")
        wynik.append(
            {
                "nazwa": wpis_liczenia.get("nazwa", f"liczenie{n}"),
                "etykieta": etykieta,
                "rodzaj": wpis_liczenia.get("rodzaj", "WZOR"),
                "parametry": wpis_liczenia.get("parametry", []),
                "wzor": _tekst_opc(wyliczenie, "wzor"),
                "dane": _tekst_opc(wyliczenie, "dane"),
            }
        )
    for k, wpis in enumerate(wpisy):
        if k not in uzyte:
            wynik.append(_liczenie_bez_pozycji(kod, wpis))
    _sprawdz_nazwy_liczen(kod, wynik)
    _sprawdz_sumy(kod, wynik)
    return wynik


def _liczenie_bez_pozycji(kod: str, wpis: Mapping[str, object]) -> dict[str, object]:
    """Liczenie z nakładki bez pozycji w JSON. Wolno tylko SUMA, bo pozostałe rodzaje liczą się z danych wydania."""
    _sprawdz_pola(wpis, _POLA_LICZENIA, f"{kod} liczenie bez pozycji")
    nazwa = _napis_wymagany(wpis, "nazwa", kod)
    if "numer" in wpis:
        raise BladKarty(f"{kod}: liczenie {nazwa} ma numer {wpis['numer']}, którego nie ma w JSON.")
    rodzaj = _napis_wymagany(wpis, "rodzaj", kod)
    if rodzaj != "SUMA":
        raise BladKarty(f"{kod}: liczenie {nazwa} bez pozycji w JSON może być tylko SUMA, jest {rodzaj}.")
    return {
        "nazwa": nazwa,
        "etykieta": _napis_wymagany(wpis, "etykieta", kod),
        "rodzaj": rodzaj,
        "parametry": _pary(wpis, "parametry", kod),
        "wzor": "",
        "dane": "",
    }


def _sprawdz_nazwy_liczen(kod: str, wynik: list[dict[str, object]]) -> None:
    nazwy: set[str] = set()
    for liczenie in wynik:
        nazwa = str(liczenie["nazwa"])
        if nazwa in nazwy:
            raise BladKarty(f"{kod}: dwa liczenia o nazwie {nazwa}.")
        nazwy.add(nazwa)


def _sprawdz_sumy(kod: str, wynik: list[dict[str, object]]) -> None:
    """SUMA składa się tylko z liczeń, które stoją na karcie wcześniej, bo liczy się je z gotowych wyników."""
    for n, liczenie in enumerate(wynik):
        if liczenie["rodzaj"] != "SUMA":
            continue
        nazwa = str(liczenie["nazwa"])
        skladniki = _skladniki(liczenie)
        if not skladniki:
            raise BladKarty(f"{kod}: SUMA {nazwa} bez składników.")
        wczesniej = {str(w["nazwa"]) for w in wynik[:n]}
        for skladnik in skladniki:
            if skladnik not in wczesniej:
                raise BladKarty(f"{kod}: SUMA {nazwa} wskazuje pozycję {skladnik}, której nie ma wcześniej na karcie.")


def _skladniki(liczenie: dict[str, object]) -> list[str]:
    parametry = liczenie["parametry"]
    if not isinstance(parametry, list):
        return []
    for para in parametry:
        if isinstance(para, list) and len(para) == 2 and para[0] == "skladniki" and isinstance(para[1], str):
            return [s.strip() for s in para[1].split(",") if s.strip()]
    return []


def _wczytaj_poprawki(plik: Path) -> dict[tuple[str, str], str]:
    """Poprawki zapisów jednostek: (akt, zapis z JSON) na poprawną jednostkę. Brak pliku to brak poprawek."""
    if not plik.is_file():
        return {}
    dane = tomllib.loads(plik.read_text(encoding="utf-8"))
    obce = sorted(set(dane) - {"poprawka"})
    if obce:
        raise ValueError(f"{plik.name}: nieznane pole {obce[0]}")
    lista = dane.get("poprawka", [])
    if not isinstance(lista, list):
        raise ValueError(f"{plik.name}: poprawka musi być listą tabel")
    wynik: dict[tuple[str, str], str] = {}
    for n, wpis in enumerate(lista, 1):
        gdzie = f"{plik.name} poprawka {n}"
        if not isinstance(wpis, dict) or set(wpis) != _POLA_POPRAWKI:
            raise ValueError(f"{gdzie}: oczekiwano pól {', '.join(sorted(_POLA_POPRAWKI))}")
        for pole in sorted(_POLA_POPRAWKI):
            wartosc = wpis[pole]
            if not isinstance(wartosc, str) or not wartosc.strip():
                raise ValueError(f"{gdzie}: pole {pole} musi być niepustym tekstem")
        eli, zapis, jednostka = str(wpis["eli"]), str(wpis["zapis"]), str(wpis["jednostka"])
        try:
            sprawdz_jednostke(eli, jednostka)
        except ValueError as blad:
            raise ValueError(f"{gdzie}: poprawna jednostka nie przechodzi gramatyki: {blad}") from blad
        if (eli, zapis) in wynik:
            raise ValueError(f"{gdzie}: ta sama para akt i zapis jest już w pliku")
        wynik[(eli, zapis)] = jednostka
    return wynik


def _sprawdz_poprawki(
    u: Ustawienia,
    akty: tuple[tuple[str, str], ...],
    poprawki: Mapping[tuple[str, str], str],
    raport: Raport,
) -> None:
    """Poprawka bez zapisu pod tym aktem w żadnym tekście wydania nikogo nie dotyczy, więc to błąd biegu."""
    uzyte = _pary_w_zrodlach(u, akty)
    for eli, zapis in poprawki:
        if (eli, zapis) not in uzyte:
            raport.poprawki_nieuzyte += 1
            raport.wiersz(f"BŁĄD poprawka jednostki {eli} „{zapis}”: w wydaniu nie ma tego zapisu pod tym aktem.")


def _pary_w_zrodlach(u: Ustawienia, akty: tuple[tuple[str, str], ...]) -> set[tuple[str, str]]:
    """Pary (akt, zapis) z podstaw w JSON kart, nakładkach i ostrzeżeniach. Plik z błędem składni pomija, jego karta zgłosi błąd."""
    pliki = [*sorted(u.zrodlo.glob("*.json")), *sorted(u.nakladki.glob("*.toml")), *sorted(u.ostrzezenia.glob("*.toml"))]
    uzyte: set[tuple[str, str]] = set()
    for plik in pliki:
        tekst = plik.read_text(encoding="utf-8")
        try:
            dane = json.loads(tekst) if plik.suffix == ".json" else tomllib.loads(tekst)
        except (json.JSONDecodeError, tomllib.TOMLDecodeError):
            continue
        for napis in _napisy_w(dane):
            czesci = [c.strip() for c in napis.split(" | ")]
            if len(czesci) != 3:
                continue
            try:
                eli = rozpoznaj_akt(czesci[0], akty)
            except ValueError:
                continue
            for zapis in czesci[1].split(" w zw. z "):
                uzyte.add((eli, zapis.strip()))
    return uzyte


def _napisy_w(obiekt: object) -> Iterator[str]:
    if isinstance(obiekt, str):
        yield obiekt
    elif isinstance(obiekt, dict):
        for wartosc in obiekt.values():
            yield from _napisy_w(wartosc)
    elif isinstance(obiekt, list):
        for element in obiekt:
            yield from _napisy_w(element)


def _ostrzezenia(
    ctx: _Kontekst,
    pole: str,
    teksty: list[str],
    wpisy: dict[tuple[str, int], dict[str, object]],
) -> list[dict[str, object]]:
    kod = ctx.kod
    wynik: list[dict[str, object]] = []
    for numer, tekst in enumerate(teksty, 1):
        # Ostrzeżenie może mieć kilka części, więc do karty wchodzi jedno zdanie bez kresek pionowych.
        tekst_karty = " ".join(c.strip() for c in tekst.split(" | "))
        wpis = wpisy.pop((pole, numer), None)
        if wpis is None:
            ctx.raport.wiersz(f"{kod} {pole} {numer}: {_BEZ_PRZEPISU}")
            wynik.append({"tekst": tekst_karty, "bez_przepisu": _BEZ_PRZEPISU})
            continue
        _sprawdz_pola(wpis, _POLA_WPISU_OSTRZEZENIA, f"{kod} wpis {pole} {numer}")
        if wpis.get("poczatek") != tekst[:_DLUGOSC_POCZATKU]:
            raise BladKarty(f"{kod} {pole} {numer}: ostrzeżenie opisuje inny tekst.")
        wybrane = [k for k in ("podstawa", "bez_przepisu", "usun") if k in wpis]
        if len(wybrane) != 1:
            raise BladKarty(f"{kod} {pole} {numer}: wpis ma mieć dokładnie jedno z podstawa, bez_przepisu, usun.")
        if "usun" in wpis:
            continue
        if "podstawa" in wpis:
            podstawy = _podstawy(ctx, _napisy(wpis, "podstawa", kod), ctx.u.dzien, f"{pole} {numer}")
            _wszystkie_znalezione(ctx, podstawy, f"{pole} {numer}")
            wynik.append({"tekst": tekst_karty, "podstawa": [p.zapis for p in podstawy]})
        else:
            wynik.append({"tekst": tekst_karty, "bez_przepisu": _tekst(wpis, "bez_przepisu", kod)})
    return wynik


def _wpisy_ostrzezen(ctx: _Kontekst) -> dict[tuple[str, int], dict[str, object]]:
    plik = ctx.u.ostrzezenia / f"{ctx.kod}.toml"
    if not plik.is_file():
        return {}
    dane = tomllib.loads(plik.read_text(encoding="utf-8"))
    wynik: dict[tuple[str, int], dict[str, object]] = {}
    for wpis in _tabele(dane, "wpis", ctx.kod):
        pole = _tekst(wpis, "pole", ctx.kod)
        numer = wpis.get("numer")
        if pole not in {"mity", "poza_skala"} or not isinstance(numer, int):
            raise BladKarty(f"{ctx.kod}: wpis ostrzeżenia ma złe pole albo numer.")
        if (pole, numer) in wynik:
            raise BladKarty(f"{ctx.kod}: ostrzeżenie {pole} {numer} jest dwa razy.")
        wynik[(pole, numer)] = wpis
    return wynik


def _podstawy(ctx: _Kontekst, teksty: list[str], dzien: date, gdzie: str) -> list[_Podstawa]:
    """Podstawy z zapisu „akt | jednostka | cytat”. „w zw. z” rozbija się na dwie podstawy."""
    kod = ctx.kod
    wynik: list[_Podstawa] = []
    for tekst in teksty:
        czesci = [c.strip() for c in tekst.split(" | ")]
        if len(czesci) != 3:
            raise BladKarty(f"{kod} {gdzie}: podstawa ma {len(czesci)} części, oczekiwano 3.")
        napis, zapis, cytat = czesci
        try:
            eli = ctx.eli(napis)
        except ValueError as blad:
            raise BladKarty(f"{kod} {gdzie}: {blad}") from blad
        for zapis_jednostki in (c.strip() for c in zapis.split(" w zw. z ")):
            # Poprawka dotyczy tylko tego aktu i tego zapisu z JSON, więc klucz to pełny zapis.
            jednostka = ctx.poprawki.get((eli, zapis_jednostki), zapis_jednostki)
            try:
                sprawdz_jednostke(eli, jednostka)
            except ValueError as blad:
                raise BladKarty(f"{kod} {gdzie}: {blad}") from blad
            podstawa = Podstawa(eli=eli, jednostka=jednostka, cytat=cytat)
            wynik_cytatu = _cytat(ctx, podstawa, dzien, gdzie)
            sumy = ([wynik_cytatu.sha256] if wynik_cytatu.sha256 else []) + ctx.przyszle_sha.get(jednostka, [])
            if not sumy:
                ctx.bez_skrotu = True
            for data in przyszle_brzmienia(ctx.u.teksty, podstawa, dzien):
                ctx.raport.wiersz(
                    f"{kod} {gdzie}: cytat z {jednostka} stoi już w tekście od {data:%d.%m.%Y}. "
                    "Brzmienie przyszłe tylko wypisuję, sumę dopisz do nakładki [[przyszle_brzmienie]]."
                )
            wynik.append(
                _Podstawa(
                    zapis={"eli": eli, "jednostka": jednostka, "cytat": cytat, "sha256": sumy},
                    znaleziony=wynik_cytatu.znaleziony,
                    jednostka=jednostka,
                )
            )
    return wynik


def _cytat(ctx: _Kontekst, podstawa: Podstawa, dzien: date, gdzie: str) -> WynikCytatu:
    try:
        wynik = sprawdz_cytat(ctx.u.przepisy, ctx.u.teksty, podstawa, dzien)
    except (ValueError, KeyError, Odmowa) as blad:
        raise BladKarty(f"{ctx.kod} {gdzie}: {blad}") from blad
    if wynik.znaleziony:
        ctx.raport.cytaty_przeniesione += 1
    else:
        ctx.raport.cytaty_niezgodne += 1
    return wynik


def _wszystkie_znalezione(ctx: _Kontekst, podstawy: list[_Podstawa], gdzie: str) -> None:
    for p in podstawy:
        if not p.znaleziony:
            raise BladKarty(f"{ctx.kod} {gdzie}: nie potwierdziliśmy cytatu z {p.jednostka} w tekście aktu.")


def _do_ustalenia(pytanie: str, kod: str) -> str:
    """Pytanie z JSON zostaje w karcie jako zdanie do ustalenia: tekst i wyjaśnienie, bez typu odpowiedzi."""
    czesci = [c.strip() for c in pytanie.split(" | ")]
    if len(czesci) != 3:
        raise BladKarty(f"{kod}: pytanie ma {len(czesci)} części, oczekiwano 3.")
    return f"{czesci[0]} {czesci[2]}"


def _sprawdz_pola(t: Mapping[str, object], dozwolone: frozenset[str], gdzie: str) -> None:
    for klucz in t:
        if klucz not in dozwolone:
            raise BladKarty(f"{gdzie}: nieznane pole {klucz}.")


def _tekst(t: Mapping[str, object], klucz: str, gdzie: str) -> str:
    wartosc = t.get(klucz)
    if not isinstance(wartosc, str):
        raise BladKarty(f"{gdzie}: pole {klucz} musi być tekstem.")
    return wartosc


def _tekst_opc(t: Mapping[str, object], klucz: str) -> str:
    wartosc = t.get(klucz, "")
    if not isinstance(wartosc, str):
        raise BladKarty(f"pole {klucz} musi być tekstem.")
    return wartosc


def _napis_wymagany(t: Mapping[str, object], klucz: str, kod: str) -> str:
    if klucz not in t:
        raise BladKarty(f"{kod}: w nakładce brakuje pola {klucz}.")
    return _tekst(t, klucz, kod)


def _napisy(t: Mapping[str, object], klucz: str, gdzie: str) -> list[str]:
    wartosc = t.get(klucz, [])
    if not isinstance(wartosc, list) or not all(isinstance(e, str) for e in wartosc):
        raise BladKarty(f"{gdzie}: pole {klucz} musi być listą tekstów.")
    return list(wartosc)


def _tabele(t: Mapping[str, object], klucz: str, gdzie: str) -> list[dict[str, object]]:
    wartosc = t.get(klucz, [])
    if not isinstance(wartosc, list) or not all(isinstance(e, dict) for e in wartosc):
        raise BladKarty(f"{gdzie}: pole {klucz} musi być listą tabel.")
    return list(wartosc)


def _pary(t: Mapping[str, object], klucz: str, gdzie: str) -> list[list[str]]:
    wynik: list[list[str]] = []
    for para in _napisy_zagniezdzone(t.get(klucz, []), f"{gdzie} {klucz}"):
        if len(para) != 2:
            raise BladKarty(f"{gdzie}: pole {klucz} ma mieć pary tekstów.")
        wynik.append(para)
    return wynik


def _napisy_zagniezdzone(wartosc: object, gdzie: str) -> list[list[str]]:
    if not isinstance(wartosc, list):
        raise BladKarty(f"{gdzie}: oczekiwano listy.")
    wynik: list[list[str]] = []
    for element in wartosc:
        if not isinstance(element, list) or not all(isinstance(e, str) for e in element):
            raise BladKarty(f"{gdzie}: oczekiwano listy tekstów.")
        wynik.append(list(element))
    return wynik


def _para_dana(para: list[str], kod: str) -> dict[str, object]:
    return {"pole": para[0], "wartosc": para[1]}


def _data_opcjonalna(t: Mapping[str, object], klucz: str, gdzie: str) -> date | None:
    if klucz not in t:
        return None
    wartosc = t[klucz]
    # Godzina dawałaby `datetime`, a karta ma tylko dni.
    if not isinstance(wartosc, date) or isinstance(wartosc, datetime):
        raise BladKarty(f"{gdzie}: pole {klucz} musi być datą.")
    return wartosc


def _indeks(
    wpisy: list[dict[str, object]], klucze: tuple[str, ...], gdzie: str
) -> dict[tuple[object, ...], dict[str, object]]:
    wynik: dict[tuple[object, ...], dict[str, object]] = {}
    for wpis in wpisy:
        klucz = tuple(wpis.get(k) for k in klucze)
        if klucz in wynik:
            raise BladKarty(f"{gdzie}: dwa wpisy dla {klucz}.")
        wynik[klucz] = wpis
    return wynik


def _nieuzyte(kod: str, nazwa: str, wpisy: dict[tuple[object, ...], dict[str, object]], uzyte: set[tuple[object, ...]]) -> None:
    for klucz in wpisy:
        if klucz not in uzyte:
            raise BladKarty(f"{kod}: nakładka opisuje {nazwa} {klucz}, którego nie ma w JSON.")


def _dodaj_miesiace(dzien: date, miesiace: int) -> date:
    rok, miesiac = divmod(dzien.year * 12 + (dzien.month - 1) + miesiace, 12)
    miesiac += 1
    ostatni = calendar.monthrange(rok, miesiac)[1]
    return date(rok, miesiac, min(dzien.day, ostatni))


def _wczytaj_akty_kart(plik: Path) -> tuple[tuple[str, str], ...]:
    dane = tomllib.loads(plik.read_text(encoding="utf-8"))
    pary: list[tuple[str, str]] = []
    for napis, eli in dane.items():
        if not isinstance(eli, str):
            raise ValueError(f"{plik.name}: wartość dla „{napis}” musi być ELI.")
        pary.append((napis, eli))
    return tuple(pary)


def toml_tekst(dane: dict[str, object]) -> str:
    """Zapis karty w TOML. Wynik czyta się z powrotem do tych samych danych, inaczej to błąd karty."""
    linie: list[str] = []
    _tabela(dane, "", linie)
    tekst = "\n".join(linie) + "\n"
    if tomllib.loads(tekst) != dane:
        raise ValueError("zapis TOML nie wraca do tych samych danych")
    return tekst


def _tabela(t: Mapping[str, object], sciezka: str, linie: list[str]) -> None:
    tabele: list[tuple[str, object]] = []
    for klucz, wartosc in t.items():
        if isinstance(wartosc, dict) or _tablica_tabel(wartosc):
            tabele.append((klucz, wartosc))
        else:
            linie.append(f"{klucz} = {_wartosc(wartosc)}")
    for klucz, wartosc in tabele:
        nazwa = f"{sciezka}.{klucz}" if sciezka else klucz
        if isinstance(wartosc, dict):
            linie.extend(["", f"[{nazwa}]"])
            _tabela(wartosc, nazwa, linie)
        elif isinstance(wartosc, list):
            for element in wartosc:
                linie.extend(["", f"[[{nazwa}]]"])
                if isinstance(element, dict):
                    _tabela(element, nazwa, linie)


def _tablica_tabel(wartosc: object) -> bool:
    return isinstance(wartosc, list) and bool(wartosc) and all(isinstance(e, dict) for e in wartosc)


def _wartosc(wartosc: object) -> str:
    if isinstance(wartosc, str):
        return json.dumps(wartosc, ensure_ascii=False)
    if isinstance(wartosc, date):
        return wartosc.isoformat()
    if isinstance(wartosc, list):
        return "[" + ", ".join(_wartosc(e) for e in wartosc) + "]"
    raise ValueError(f"typ {type(wartosc).__name__} nie ma zapisu w TOML")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Zamienia JSON wydania kart doradcy na pliki TOML.")
    parser.add_argument("--zrodlo", required=True, type=Path, help="katalog z plikami KOD.json")
    parser.add_argument("--teksty", required=True, type=Path, help="katalog tekstów aktów, jak w akty.toml")
    parser.add_argument("--kody", required=True, help="kody kart po przecinku, np. B01,A03")
    args = parser.parse_args(argv)
    kody = [k.strip() for k in args.kody.split(",") if k.strip()]
    u = Ustawienia(
        zrodlo=args.zrodlo,
        teksty=args.teksty,
        katalog_kart=KATALOG_KART,
        nakladki=NAKLADKI,
        ostrzezenia=OSTRZEZENIA,
        akty_kart=AKTY_KART,
        jednostki=JEDNOSTKI_KART,
        dzien=date.today(),
        przepisy=zbior.wczytaj(),
    )
    raport = przetworz(u, kody)
    for wiersz in raport.wiersze:
        print(wiersz)
    wszystkie_karty = raport.karty_przeniesione + raport.karty_niezgodne
    wszystkie_cytaty = raport.cytaty_przeniesione + raport.cytaty_niezgodne
    print(f"Karty: przeniesione {raport.karty_przeniesione}, niezgodne {raport.karty_niezgodne}, wszystkie {wszystkie_karty}.")
    print(f"Cytaty: przeniesione {raport.cytaty_przeniesione}, niezgodne {raport.cytaty_niezgodne}, wszystkie {wszystkie_cytaty}.")
    return 0 if raport.karty_niezgodne == 0 and raport.poprawki_nieuzyte == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
