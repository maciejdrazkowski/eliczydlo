"""Czytanie wyciągu w formacie MT940: pola `:znacznik:`, salda i pozycje. Podpól banku w opisie nie rozkładamy."""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from typing import NamedTuple

from eliczydlo.moduly.bank.dane_plik import FormatWyciagu, PozycjaPliku, WyciagPliku
from eliczydlo.moduly.bank.kodowanie import odkoduj
from eliczydlo.silnik.odmowa import Odmowa

_ZNACZNIK = re.compile(r"^:([0-9]{2}[A-Z]{0,2}|NS):(.*)$")
_SALDO = re.compile(r"([CD])(\d{6})([A-Z]{3})(\d+,\d{0,2})")
_POZYCJA = re.compile(r"(\d{6})(\d{4})?(RC|RD|C|D)([A-Z])?(\d+,\d{0,2})([A-Z][A-Z0-9]{3})?([^/\n]*)(?://(.*))?")
# Numer rachunku w `:25:` to 26 cyfr, z opcjonalnym PL i spacjami. Nazwa albo waluta za nim nie jest częścią numeru.
_RACHUNEK_PL = re.compile(r"(?<![0-9A-Z])(?:PL)?\s*(\d{2}(?:\s?\d{4}){6})(?!\d)")
# Obcy IBAN: kod kraju, dwie cyfry kontrolne i BBAN. Stoi przed ukośnikiem albo walutą.
_IBAN_OBCY = re.compile(r"[A-Z]{2}[0-9]{2}[A-Z0-9]{11,30}")
# Numer w opisie: 26 cyfr, także z odstępami co cztery cyfry. Bez cyfry tuż przed i po, żeby nie złapać fragmentu dłuższej liczby.
_NUMER_W_OPISIE = re.compile(r"(?:PL ?|(?<!\d))(\d{2} ?(?:\d{4} ?){5}\d{4})(?!\d)")

# Znaczniki, które nie zmieniają wyniku. Każdy inny spoza listy to odmowa, bo mógłby zmienić saldo albo pozycje.
_BEZ_WPLYWU = frozenset({"13", "28", "28C", "34F", "64", "65", "NS"})
_ZNANE = frozenset({"20", "25", "60F", "60M", "61", "62F", "62M", "86"}) | _BEZ_WPLYWU


class _Pole(NamedTuple):
    znacznik: str
    nr: int
    linie: list[str]


class _Saldo(NamedTuple):
    kwota: Decimal
    data: date
    waluta: str


class _Ruch(NamedTuple):
    data_waluty: date
    data_ksiegowania: date | None
    kwota: Decimal
    referencja: str | None
    opis: list[str]


def czytaj_mt940(tresc: bytes) -> tuple[WyciagPliku, ...]:
    wyciagi: list[WyciagPliku] = []
    for blok in _bloki(odkoduj(tresc)):
        przed = sum(len(wyciag.pozycje) for wyciag in wyciagi)
        wyciagi.append(_wyciag(blok, przed))
    # Plik bez żadnej pozycji i bez salda nie mówi nic o rachunku, więc nie ma z niego czego wgrać.
    dane = any(
        wyciag.pozycje or wyciag.saldo_otwarcia is not None or wyciag.saldo_zamkniecia is not None
        for wyciag in wyciagi
    )
    if not dane:
        raise Odmowa(
            "bank.plik_pusty",
            "W pliku nie ma żadnej operacji ani salda.",
            "Wybierz inny plik.",
            pole="plik",
        )
    return tuple(wyciagi)


def _bloki(tekst: str) -> list[list[_Pole]]:
    bloki: list[list[_Pole]] = []
    blok: list[_Pole] = []
    for nr, surowa in enumerate(tekst.split("\n"), start=1):
        linia = surowa.rstrip("\r")
        czysta = linia.strip()
        # Nagłówki bloków SWIFT `{1:...}` nie niosą danych, a pusta linia nie zmienia pola.
        if not czysta or czysta.startswith("{"):
            continue
        # Linia `-` zamyka wyciąg. Wariant `-}` to ten sam znak końca z domknięciem bloku SWIFT.
        if czysta in ("-", "-}"):
            if blok:
                bloki.append(blok)
                blok = []
            continue
        dopasowanie = _ZNACZNIK.match(czysta)
        if dopasowanie is None:
            # Linia bez znacznika dopisuje się do poprzedniego pola, a przed pierwszym polem nie ma do czego.
            if not blok:
                raise _nie_rozumiem(nr, linia)
            blok[-1].linie.append(czysta)
            continue
        znacznik, tresc_pola = dopasowanie.groups()
        if znacznik not in _ZNANE:
            raise _nie_rozumiem(nr, linia)
        blok.append(_Pole(znacznik, nr, [tresc_pola.strip()]))
    if blok:
        bloki.append(blok)
    return bloki


def _wyciag(blok: list[_Pole], przed: int) -> WyciagPliku:
    numer: str | None = None
    rachunek: str | None = None
    otwarcie: _Saldo | None = None
    zamkniecie: _Saldo | None = None
    # Po saldzie zamknięcia `:86:` opisuje cały wyciąg, a nie pozycję. Flaga zeruje się przy kolejnym `:61:`.
    po_saldzie = False
    ruchy: list[_Ruch] = []
    for pole in blok:
        match pole.znacznik:
            case "20":
                numer = _sklej(pole.linie) or None
            case "25":
                rachunek = _rachunek(pole)
            case "60F" | "60M":
                # Pierwsze saldo otwarcia wyznacza początek wyciągu, kolejne salda pośrednie go nie zmieniają.
                if otwarcie is None:
                    otwarcie = _saldo(pole)
            case "62F" | "62M":
                # Ostatnie saldo zamknięcia opisuje stan po wszystkich pozycjach wyciągu.
                zamkniecie = _saldo(pole)
                po_saldzie = True
            case "64" | "65":
                # Saldo dostępne i suma wyciągu, po których `:86:` opisuje cały wyciąg.
                po_saldzie = True
            case "61":
                ruchy.append(_ruch(pole))
                po_saldzie = False
            case "86":
                if po_saldzie:
                    # Opis po saldzie dotyczy wyciągu, nie ostatniej pozycji, więc do niej nie trafia.
                    continue
                # Opis należy do pozycji z poprzedniego `:61:`, więc bez tej pozycji nie ma gdzie trafić.
                if not ruchy:
                    raise _bledne_pole(pole)
                ruchy[-1].opis.extend(pole.linie)
            case _:
                # Znaczniki bez wpływu na wynik. Nieznane odrzuciliśmy już przy podziale na bloki.
                pass
    wzorzec = otwarcie if otwarcie is not None else zamkniecie
    waluta = wzorzec.waluta if wzorzec is not None else None
    saldo = otwarcie.kwota if otwarcie is not None else None
    pozycje: list[PozycjaPliku] = []
    for ruch in ruchy:
        saldo = None if saldo is None else saldo + ruch.kwota
        opis = _sklej(ruch.opis)
        pozycje.append(
            PozycjaPliku(
                kolejnosc=przed + len(pozycje) + 1,
                rachunek=rachunek,
                waluta=waluta,
                data_waluty=ruch.data_waluty,
                data_ksiegowania=ruch.data_ksiegowania,
                kwota=ruch.kwota,
                saldo_po=saldo,
                opis=opis,
                # Podpól banku nie rozkładamy, więc nazwy kontrahenta z tego formatu nie ma.
                kontrahent_nazwa=None,
                kontrahent_rachunek=_kontrahent_rachunek(opis, rachunek),
                referencja=ruch.referencja,
            )
        )
    return WyciagPliku(
        format=FormatWyciagu.MT940,
        rachunek=rachunek,
        waluta=waluta,
        numer=numer,
        saldo_otwarcia=None if otwarcie is None else otwarcie.kwota,
        data_otwarcia=None if otwarcie is None else otwarcie.data,
        saldo_zamkniecia=None if zamkniecie is None else zamkniecie.kwota,
        data_zamkniecia=None if zamkniecie is None else zamkniecie.data,
        pozycje=tuple(pozycje),
    )


def _ruch(pole: _Pole) -> _Ruch:
    dopasowanie = _POZYCJA.fullmatch(pole.linie[0])
    if dopasowanie is None:
        raise _bledne_pole(pole)
    rrmmdd, mmdd, znak, _srodki, kwota_tekst, _kod, referencja, _bank = dopasowanie.groups()
    data_waluty = _data(rrmmdd, pole)
    data_ksiegowania = None if mmdd is None else _data_ksiegowania(mmdd, data_waluty, pole)
    wartosc = Decimal(kwota_tekst.replace(",", "."))
    return _Ruch(
        data_waluty=data_waluty,
        data_ksiegowania=data_ksiegowania,
        # Storno wypływu (RD) zwiększa saldo, a storno wpływu (RC) je zmniejsza, więc znak bierzemy z pary liter.
        kwota=wartosc if znak in ("C", "RD") else -wartosc,
        referencja=referencja.strip() or None,
        # Druga i dalsze linie pola `:61:` to opis dodatkowy; w opisie pozycji stoją przed tekstem z `:86:`.
        opis=pole.linie[1:],
    )


def _saldo(pole: _Pole) -> _Saldo:
    dopasowanie = _SALDO.fullmatch(_sklej(pole.linie))
    if dopasowanie is None:
        raise _bledne_pole(pole)
    znak, rrmmdd, waluta, kwota_tekst = dopasowanie.groups()
    wartosc = Decimal(kwota_tekst.replace(",", "."))
    return _Saldo(
        kwota=-wartosc if znak == "D" else wartosc,
        data=_data(rrmmdd, pole),
        waluta=waluta,
    )


def _data(rrmmdd: str, pole: _Pole) -> date:
    try:
        return date(2000 + int(rrmmdd[:2]), int(rrmmdd[2:4]), int(rrmmdd[4:6]))
    except ValueError:
        raise _bledne_pole(pole) from None


def _data_ksiegowania(mmdd: str, waluty: date, pole: _Pole) -> date:
    # Pole niesie tylko miesiąc i dzień. Rok bierzemy ten, przy którym dzień leży najbliżej daty waluty,
    # bo przelew z 31 grudnia zaksięgowany 2 stycznia to następny rok, a nie prawie rok wstecz.
    kandydaci: list[date] = []
    for rok in (waluty.year - 1, waluty.year, waluty.year + 1):
        try:
            kandydaci.append(date(rok, int(mmdd[:2]), int(mmdd[2:])))
        except ValueError:
            continue
    if not kandydaci:
        raise _bledne_pole(pole)
    return min(kandydaci, key=lambda dzien: abs((dzien - waluty).days))


def _rachunek(pole: _Pole) -> str | None:
    # Numer jest w pierwszej linii pola. Dalsze linie to nazwa posiadacza, której nie czytamy.
    tekst = pole.linie[0]
    if not tekst:
        return None
    if (trafienie := _RACHUNEK_PL.search(tekst.upper())) is not None:
        return "".join(trafienie.group(1).split())
    # Obcy IBAN stoi przed ukośnikiem albo walutą. Inny zapis to coś, czego program nie rozumie, więc odmawia.
    kandydat = tekst.lstrip("/").split("/")[0].replace(" ", "").upper()
    if not kandydat.startswith("PL") and _IBAN_OBCY.fullmatch(kandydat) is not None:
        return kandydat
    raise _nie_rozumiem(pole.nr, f":25:{tekst}")


def _kontrahent_rachunek(opis: str, wlasny: str | None) -> str | None:
    # Spacje usuwamy tylko z trafienia. W całym opisie sklejyłyby się z sąsiednimi liczbami i numer by zginął.
    numery: set[str] = {"".join(trafienie.split()) for trafienie in _NUMER_W_OPISIE.findall(opis)}
    if wlasny is not None:
        numery.discard(wlasny)
    # Przy dwóch obcych numerach nie wiadomo, który jest kontrahentem, więc program nie zgaduje.
    if len(numery) != 1:
        return None
    return next(iter(numery))


def _sklej(linie: list[str]) -> str:
    # Linie pola łączymy bez znaku między nimi, bo bank potrafi ciąć słowo w połowie.
    return "".join(linie)


def _bledne_pole(pole: _Pole) -> Odmowa:
    return _nie_rozumiem(pole.nr, f":{pole.znacznik}:{pole.linie[0]}")


def _nie_rozumiem(nr: int, tekst: str) -> Odmowa:
    return Odmowa(
        "bank.mt940_linia",
        f"Nie rozumiem linii {nr}: „{tekst}”.",
        "Pobierz wyciąg z banku jeszcze raz w formacie MT940.",
        pole="plik",
    )
