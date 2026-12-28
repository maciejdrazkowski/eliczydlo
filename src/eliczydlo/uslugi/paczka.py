"""Paczka miesiąca: pozycje wszystkich rodzajów, skutki liczone w próbie i widok dla okna, strony i CLI.

Odczyt niczego nie zapisuje. Skutek każdej pozycji liczy ta sama usługa, która księguje, w próbie, która się wycofuje
(`uslugi.plan_zmiany.proba`). Odmowa programu zamienia pozycję w zablokowaną, a nie przerywa całej paczki.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from decimal import Decimal
from pathlib import Path
from types import ModuleType
from typing import Literal

from eliczydlo.bledy import BazaError, BladProgramuError, NieprawidloweDaneError
from eliczydlo.core import dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.plik_wyniku import PlikWynikuError
from eliczydlo.core.transakcja import transakcja
from eliczydlo.uslugi import bank as uslugi_bank
from eliczydlo.uslugi import decyzje_paczki
from eliczydlo.uslugi import kpir as uslugi_kpir
from eliczydlo.uslugi import rozliczenie
from eliczydlo.uslugi import zamkniecie_okresu
from eliczydlo.uslugi.eksport import eksportuj_po_zmianie
from eliczydlo.uslugi.plan_zmiany import kod_planu, proba
from eliczydlo.uslugi.propozycje import model, zakupy
from eliczydlo.uslugi.wejscie import operacja


@dataclass(frozen=True)
class Rodzaj:
    """Rodzaj pozycji paczki: jego moduł zbiera pozycje i liczy ich skutek; `kolejnosc` ustala, który idzie wcześniej."""

    modul: ModuleType
    kolejnosc: int
    eksport_roku: bool
    eksport_wyciagow: bool
    #: Wołane po zapisie z kluczami zapisanych pozycji rodzaju; zwraca pliki do pokazania.
    po_przyjeciu: Callable[[Konfiguracja, sqlite3.Connection, Kontekst, tuple[str, ...]], tuple[Path, ...]] | None = (
        None
    )


_RODZAJE: dict[str, Rodzaj] = {
    "zakup": Rodzaj(modul=zakupy, kolejnosc=10, eksport_roku=True, eksport_wyciagow=False),
}
#: Grupy, których pozycja czeka na człowieka; pozycja zależna od takiej jest zablokowana.
_BLOKUJACE: tuple[model.Grupa, ...] = ("pytanie", "zablokowana")
#: Grupy liczone jako „do przyjęcia” w menu: człowiek je zatwierdza, a program ma skutek.
_DO_PRZYJECIA: tuple[model.Grupa, ...] = ("z_reguly", "do_sprawdzenia")


@dataclass(frozen=True)
class PaczkaMiesiaca:
    okres: str
    pozycje: tuple[model.PozycjaPaczki, ...]
    kod: str
    zamkniety: bool
    komunikat: str = ""


@dataclass(frozen=True)
class WidokMiesiaca:
    stan: rozliczenie.StanRozliczenia
    paczka: PaczkaMiesiaca


def paczka_miesiaca(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, *, kontekst: Kontekst) -> PaczkaMiesiaca:
    """Paczka miesiąca `okres` ze skutkami. Miesiąc zamknięty daje pustą paczkę z `zamkniety=True`."""
    uslugi_kpir.wymagaj_ksiege_podatkowej(cfg)
    model.sprawdz_okres(okres)
    if zamkniecie_okresu.czy_miesiac_zamkniety(cfg, conn, okres):
        return PaczkaMiesiaca(okres=okres, pozycje=(), kod=_kod_paczki(okres, ()), zamkniety=True)
    pozycje = _policz_skutki(cfg, conn, kontekst, _pozycje_okresu(cfg, conn, okres))
    pozycje = tuple(replace(p, kod=model.kod_pozycji(p)) for p in pozycje)
    return PaczkaMiesiaca(
        okres=okres,
        pozycje=pozycje,
        kod=_kod_paczki(okres, pozycje),
        zamkniety=False,
        komunikat=zakupy.komunikat(cfg, conn, okres),
    )


def widok_miesiaca(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, *, kontekst: Kontekst) -> WidokMiesiaca:
    """Stan siedmiu kroków i paczka jednym odczytem, w jednej próbie: oba widzą ten sam stan bazy."""
    uslugi_kpir.wymagaj_ksiege_podatkowej(cfg)
    model.sprawdz_okres(okres)
    return proba(
        conn,
        lambda: WidokMiesiaca(
            stan=rozliczenie.stan_miesiaca(cfg, conn, okres),
            paczka=paczka_miesiaca(cfg, conn, okres, kontekst=kontekst),
        ),
    )


def liczba_do_przyjecia(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str) -> int:
    """Liczba pozycji do przyjęcia w menu. Bez próby: liczy tylko zbiór, nic nie wylicza ani nie zapisuje."""
    uslugi_kpir.wymagaj_ksiege_podatkowej(cfg)
    model.sprawdz_okres(okres)
    return sum(1 for p in _pozycje_okresu(cfg, conn, okres) if p.grupa in _DO_PRZYJECIA)


def _pozycje_okresu(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str) -> tuple[model.PozycjaPaczki, ...]:
    if zamkniecie_okresu.czy_miesiac_zamkniety(cfg, conn, okres):
        return ()
    wynik: tuple[model.PozycjaPaczki, ...] = ()
    for rodzaj in sorted(_RODZAJE.values(), key=lambda r: r.kolejnosc):
        wynik += rodzaj.modul.zbierz(cfg, conn, okres, decyzje_paczki.czynne(conn), wynik)
    return wynik


#: Ile pozycji liczy się w jednej zewnętrznej próbie. Zapisy porcji znikają przed następną, więc transakcja nie rośnie
#: z liczbą zakupów w miesiącu.
PORCJA_SKUTKOW = 100


def _policz_skutki(
    cfg: Konfiguracja, conn: sqlite3.Connection, kontekst: Kontekst, pozycje: tuple[model.PozycjaPaczki, ...]
) -> tuple[model.PozycjaPaczki, ...]:
    """Skutki pozycji w porcjach po `PORCJA_SKUTKOW`. Zależności liczą się na całej paczce, więc podział na porcje nie
    zmienia tego, od czego co zależy. Każda pozycja z operacją ma własną próbę wewnętrzną, w której najpierw wykonują
    się pozycje, od których zależy, a potem ona sama."""
    po_blokadzie = tuple(_zablokuj_zalezne(pozycje))
    paczka = {p.klucz: p for p in po_blokadzie}
    wynik: list[model.PozycjaPaczki] = []
    for start in range(0, len(po_blokadzie), PORCJA_SKUTKOW):
        wynik.extend(_skutki_porcji(cfg, conn, kontekst, po_blokadzie[start : start + PORCJA_SKUTKOW], paczka))
    return tuple(wynik)


def _skutki_porcji(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    kontekst: Kontekst,
    porcja: tuple[model.PozycjaPaczki, ...],
    paczka: dict[str, model.PozycjaPaczki],
) -> tuple[model.PozycjaPaczki, ...]:
    """Jedna porcja w zewnętrznej próbie. Jej zapisy znikają razem z próbą, zanim ruszy następna porcja."""
    return proba(conn, lambda: _skutki_w_probie(cfg, conn, kontekst, porcja, paczka))


def _skutki_w_probie(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    kontekst: Kontekst,
    porcja: tuple[model.PozycjaPaczki, ...],
    paczka: dict[str, model.PozycjaPaczki],
) -> tuple[model.PozycjaPaczki, ...]:
    wynik: list[model.PozycjaPaczki] = []
    for p in porcja:
        if p.operacja is None:
            wynik.append(p)
            continue
        try:
            skutek = _skutek(cfg, conn, kontekst, p, paczka)
        except BladProgramuError as blad:
            if isinstance(blad, BazaError):
                raise
            wynik.append(
                replace(
                    p,
                    grupa="zablokowana",
                    pytanie=_dopisz(p.pytanie, str(blad)),
                    operacja=None,
                    argumenty=(),
                    skutek=None,
                )
            )
        else:
            wynik.append(replace(p, skutek=skutek))
    return tuple(wynik)


def _zablokuj_zalezne(pozycje: tuple[model.PozycjaPaczki, ...]) -> list[model.PozycjaPaczki]:
    """Pozycja zależna, także pośrednio, od pytania albo blokady czeka na tamtą decyzję i nie ma operacji."""
    paczka = {p.klucz: p for p in pozycje}
    wynik: list[model.PozycjaPaczki] = []
    for p in pozycje:
        blokada = next(
            (z for z in model.lancuch_zaleznosci(p, paczka) if z.grupa in _BLOKUJACE),
            None,
        )
        if blokada is None:
            wynik.append(p)
        else:
            wynik.append(
                replace(
                    p,
                    grupa="zablokowana",
                    operacja=None,
                    argumenty=(),
                    uwaga=_dopisz(p.uwaga, f"Najpierw rozstrzygnij: {blokada.tytul}"),
                )
            )
    return wynik


def _skutek(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    kontekst: Kontekst,
    p: model.PozycjaPaczki,
    paczka: dict[str, model.PozycjaPaczki],
) -> model.Skutek:
    def krok() -> model.Skutek:
        for zaleznosc in model.lancuch_zaleznosci(p, paczka):
            if zaleznosc.operacja is not None:
                _wykonaj(cfg, conn, kontekst, zaleznosc)
        return _wykonaj(cfg, conn, kontekst, p)

    return proba(conn, krok)


def _wykonaj(cfg: Konfiguracja, conn: sqlite3.Connection, kontekst: Kontekst, p: model.PozycjaPaczki) -> model.Skutek:
    rodzaj = _RODZAJE[p.rodzaj]
    if p.operacja is None:
        raise BladProgramuError(f"Pozycja {p.klucz} nie ma operacji.", kod="paczka.brak_operacji")
    skutek: model.Skutek = rodzaj.modul.wykonaj(
        cfg, conn, kontekst=kontekst, operacja=p.operacja, argumenty=dict(p.argumenty)
    )
    return skutek


def _kod_paczki(okres: str, pozycje: tuple[model.PozycjaPaczki, ...]) -> str:
    return kod_planu({"okres": okres, "pozycje": [[p.klucz, p.kod] for p in pozycje]})


def _dopisz(tekst: str | None, zdanie: str) -> str:
    return zdanie if not tekst else f"{tekst} {zdanie}"


@dataclass(frozen=True)
class WynikPozycji:
    klucz: str
    stan: Literal["zapisana", "odmowa", "czeka", "zmieniona", "nieaktualna"]
    komunikat: str
    kod_bledu: str | None


@dataclass(frozen=True)
class WynikPrzyjecia:
    wyniki: tuple[WynikPozycji, ...]
    paczka: PaczkaMiesiaca
    eksport: tuple[Path, ...]
    blad_eksportu: str | None


@dataclass
class _Po:
    """Co zrobić po udanym zapisie: lata eksportu roku, wywołania `po_przyjeciu` i eksport wyciągów."""

    lata: set[int] = field(default_factory=set)
    po_przyjeciu: list[tuple[Callable[..., tuple[Path, ...]], tuple[str, ...]]] = field(default_factory=list)
    wyciagi: bool = False


class _SkutekInny(Exception):
    """Skutek w próbie zapisu różni się od skutku z paczki: pozycja cofa się i dostaje stan `zmieniona`."""


def zapisz_decyzje(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    okres: str,
    klucz: str,
    kod: str,
    powod: str,
    tekst: str,
    wariant: str | None,
) -> PaczkaMiesiaca:
    """Zapisuje odpowiedź człowieka na pytanie pozycji i zwraca paczkę liczoną od nowa z tą decyzją."""
    with operacja(conn, kontekst):
        with transakcja(conn):
            pozycja = _pozycja_do_decyzji(cfg, conn, kontekst, okres, klucz, kod)
            if powod != "odpowiedz":
                raise NieprawidloweDaneError("Ten powód nie pasuje do pozycji.", kod="paczka.powod_nieznany")
            wybrany = _wybierz_wariant(pozycja, wariant)
            if wybrany.otworz is not None:
                raise NieprawidloweDaneError("Tę sprawę załatwisz w pełnym oknie.", kod="paczka.wariant_okno")
            argumenty = wybrany.argumenty
            if wybrany.operacja == zakupy.OPERACJA_POMIN:
                argumenty = (*argumenty, ("powod", tekst))
            decyzje_paczki.zapisz(
                conn,
                decyzje_paczki.DecyzjaPaczki(
                    # Id nadaje baza przy zapisie; w tym obiekcie nie ma znaczenia.
                    id=0,
                    klucz=klucz,
                    odcisk_danych=pozycja.odcisk_danych,
                    powod=powod,
                    uwaga=tekst,
                    operacja=wybrany.operacja,
                    argumenty=argumenty,
                    zapamietaj=False,
                ),
            )
            return paczka_miesiaca(cfg, conn, okres, kontekst=kontekst)


def _pozycja_do_decyzji(
    cfg: Konfiguracja, conn: sqlite3.Connection, kontekst: Kontekst, okres: str, klucz: str, kod: str
) -> model.PozycjaPaczki:
    pozycja = {p.klucz: p for p in paczka_miesiaca(cfg, conn, okres, kontekst=kontekst).pozycje}.get(klucz)
    if pozycja is None:
        raise NieprawidloweDaneError("Tej pozycji już nie ma w paczce.", kod="paczka.nieaktualna")
    if pozycja.kod != kod:
        raise NieprawidloweDaneError("Pozycja zmieniła się. Zobacz nową wersję.", kod="paczka.zmieniona")
    return pozycja


def _wybierz_wariant(pozycja: model.PozycjaPaczki, kod: str | None) -> model.Wariant:
    for wariant in pozycja.warianty:
        if wariant.kod == kod:
            return wariant
    raise NieprawidloweDaneError("Tego wariantu nie ma przy tej pozycji.", kod="paczka.wariant_nieznany")


def przyjmij(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    okres: str,
    pozycje: tuple[tuple[str, str], ...],
) -> WynikPrzyjecia:
    """Zapisuje zaznaczone pozycje paczki. Odmowa jednej pozycji nie zatrzymuje reszty.

    Kod każdej pozycji porównuje się z paczką liczoną w tej samej transakcji, więc zmiana po odczycie daje
    `nieaktualna` albo `zmieniona`, a nie zapis z innych danych."""
    if not pozycje:
        raise NieprawidloweDaneError("Nic nie zaznaczono.", kod="paczka.nic_nie_wybrano")
    wyniki: list[WynikPozycji] = []
    return _zapisz_pozycje(
        cfg,
        conn,
        kontekst=kontekst,
        okres=okres,
        wyniki=wyniki,
        blok=lambda: _przyjmij_blok(cfg, conn, kontekst, okres, pozycje, wyniki),
    )


def _przyjmij_blok(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    kontekst: Kontekst,
    okres: str,
    pozycje: tuple[tuple[str, str], ...],
    wyniki: list[WynikPozycji],
) -> _Po:
    zapamietany = int(conn.execute("SELECT COALESCE(MAX(id), 0) FROM kpir_wpis").fetchone()[0])
    paczka = paczka_miesiaca(cfg, conn, okres, kontekst=kontekst)
    poz = {p.klucz: p for p in paczka.pozycje}
    kolejnosc = {p.klucz: i for i, p in enumerate(paczka.pozycje)}
    zadane = {klucz for klucz, _ in pozycje}
    # Kolejność z paczki (rodzaj, data, id); pozycje spoza paczki idą na koniec w kolejności zaznaczenia.
    idx = sorted(range(len(pozycje)), key=lambda i: (kolejnosc.get(pozycje[i][0], len(kolejnosc)), i))
    zapisane: list[model.PozycjaPaczki] = []
    zapisane_klucze: set[str] = set()
    for i in idx:
        klucz, kod = pozycje[i]
        pozycja = poz.get(klucz)
        if pozycja is None:
            wyniki.append(WynikPozycji(klucz, "nieaktualna", "Tej pozycji już nie ma w paczce.", "paczka.nieaktualna"))
            continue
        if pozycja.grupa == "pytanie":
            wyniki.append(
                WynikPozycji(
                    klucz,
                    "odmowa",
                    pozycja.pytanie or "Najpierw odpowiedz na pytanie.",
                    "paczka.pozycja_pytanie",
                )
            )
            continue
        if pozycja.grupa == "zablokowana":
            wyniki.append(
                WynikPozycji(klucz, "odmowa", pozycja.uwaga or "Pozycja jest zablokowana.", "paczka.pozycja_zablokowana")
            )
            continue
        if pozycja.kod != kod:
            wyniki.append(
                WynikPozycji(klucz, "zmieniona", "Pozycja zmieniła się. Zobacz nową wersję.", "paczka.zmieniona")
            )
            continue
        if any(z in zadane and z not in zapisane_klucze for z in pozycja.zalezy_od):
            wyniki.append(WynikPozycji(klucz, "czeka", "Najpierw zapisz pozycję, od której ta zależy.", None))
            continue
        wynik = _zapisz_jedna(cfg, conn, kontekst, pozycja)
        wyniki.append(wynik)
        if wynik.stan == "zapisana":
            zapisane.append(pozycja)
            zapisane_klucze.add(klucz)

    po = _Po()
    po.lata = _lata_eksportu(conn, okres, zapamietany, zapisane)
    for rodzaj, klucze in _klucze_wg_rodzaju(zapisane).items():
        funkcja = _RODZAJE[rodzaj].po_przyjeciu
        if funkcja is not None:
            po.po_przyjeciu.append((funkcja, klucze))
    po.wyciagi = any(_RODZAJE[p.rodzaj].eksport_wyciagow for p in zapisane)
    dziennik.zapisz(
        conn,
        operacja="paczka_przyjeta",
        encja="paczka_miesiaca",
        encja_id=None,
        dane_po={
            "okres": okres,
            "pozycje": [
                {
                    "klucz": w.klucz,
                    "kod": dict(pozycje).get(w.klucz),
                    "stan": w.stan,
                    "kod_bledu": w.kod_bledu,
                    "tytul": poz[w.klucz].tytul if w.klucz in poz else None,
                    "operacja": poz[w.klucz].operacja if w.klucz in poz else None,
                }
                for w in wyniki
            ],
        },
    )
    return po


def _zapisz_jedna(
    cfg: Konfiguracja, conn: sqlite3.Connection, kontekst: Kontekst, pozycja: model.PozycjaPaczki
) -> WynikPozycji:
    """Zapis jednej pozycji we własnym punkcie zapisu: odmowa domeny cofa tylko ten punkt, błąd bazy cofa wszystko."""
    try:
        with transakcja(conn):
            skutek = _wykonaj(cfg, conn, kontekst, pozycja)
            if skutek != pozycja.skutek:
                raise _SkutekInny()
            decyzje_paczki.zamknij(conn, pozycja.klucz, "wykonana")
    except _SkutekInny:
        return WynikPozycji(pozycja.klucz, "zmieniona", "Pozycja zmieniła się. Zobacz nową wersję.", "paczka.zmieniona")
    except BladProgramuError as blad:
        if isinstance(blad, BazaError):
            raise
        return WynikPozycji(pozycja.klucz, "odmowa", str(blad), blad.kod)
    return WynikPozycji(pozycja.klucz, "zapisana", " ".join(skutek.zdania), None)


def _klucze_wg_rodzaju(pozycje: list[model.PozycjaPaczki]) -> dict[str, tuple[str, ...]]:
    wynik: dict[str, list[str]] = {}
    for p in pozycje:
        wynik.setdefault(p.rodzaj, []).append(p.klucz)
    return {rodzaj: tuple(klucze) for rodzaj, klucze in wynik.items()}


def _lata_eksportu(
    conn: sqlite3.Connection, okres: str, zapamietany: int, zapisane: list[model.PozycjaPaczki]
) -> set[int]:
    """Lata, których pliki eksportu zmieniło przyjęcie: rok okresu, lata nowych wpisów KPiR i rejestru VAT."""
    lata: set[int] = set()
    if any(_RODZAJE[p.rodzaj].eksport_roku for p in zapisane):
        lata.add(int(okres[:4]))
    lata.update(
        int(w[0])
        for w in conn.execute(
            "SELECT DISTINCT substr(miesiac, 1, 4) FROM kpir_wpis WHERE id > ?", (zapamietany,)
        ).fetchall()
    )
    ids = [int(p.klucz.split(":", 1)[1]) for p in zapisane if p.klucz.startswith("zakup:")]
    if ids:
        miejsca = ",".join("?" * len(ids))
        lata.update(
            int(w[0])
            for w in conn.execute(
                f"SELECT DISTINCT substr(okres, 1, 4) FROM rejestr_vat_zakup WHERE faktura_zakupu_id IN ({miejsca})",  # noqa: S608 — miejsca to same znaki zapytania
                ids,
            ).fetchall()
        )
    return lata


def _zapisz_pozycje(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    okres: str,
    wyniki: list[WynikPozycji],
    blok: Callable[[], _Po],
) -> WynikPrzyjecia:
    """Wspólny szkielet zapisu pozycji: blok w operacji i transakcji, potem pliki.

    Błąd pliku po commicie nie cofa zapisu: baza jest już zatwierdzona, więc wyniki zostają, a błąd idzie do
    `blad_eksportu`. Pozostałe wyjątki lecą dalej."""
    eksport: list[Path] = []
    blad_eksportu: str | None = None
    po: _Po | None = None
    try:
        with operacja(conn, kontekst):
            with transakcja(conn):
                po = blok()
    except PlikWynikuError as blad:
        blad_eksportu = f"Zapisano, ale plik nie powstał: {blad}"
    if po is not None:
        for rok in sorted(po.lata):
            try:
                eksport.extend(eksportuj_po_zmianie(cfg, conn, rok))
            except (OSError, BladProgramuError) as blad:
                blad_eksportu = _dopisz(blad_eksportu, f"Zapisano, ale plik nie powstał: {blad}")
        for funkcja, klucze in po.po_przyjeciu:
            try:
                eksport.extend(funkcja(cfg, conn, kontekst, klucze))
            except (OSError, BladProgramuError) as blad:
                blad_eksportu = _dopisz(blad_eksportu, f"Zapisano, ale plik nie powstał: {blad}")
        if po.wyciagi:
            try:
                eksport.extend(uslugi_bank.eksportuj_wyciagi(cfg, conn))
            except (OSError, BladProgramuError) as blad:
                blad_eksportu = _dopisz(blad_eksportu, f"Zapisano, ale plik nie powstał: {blad}")
    return WynikPrzyjecia(
        wyniki=tuple(wyniki),
        paczka=paczka_miesiaca(cfg, conn, okres, kontekst=kontekst),
        eksport=tuple(eksport),
        blad_eksportu=blad_eksportu,
    )


def suma_pozycji(paczka: PaczkaMiesiaca, klucze: tuple[str, ...]) -> model.Skutek:
    """Suma kosztu, VAT i zapłaty zaznaczonych pozycji z grup do przyjęcia. Czysta funkcja: bez bazy i bez zapisu."""
    po_kluczu = {p.klucz: p for p in paczka.pozycje if p.grupa in _DO_PRZYJECIA}
    wybrane: list[model.PozycjaPaczki] = []
    for klucz in klucze:
        pozycja = po_kluczu.get(klucz)
        if pozycja is None:
            raise NieprawidloweDaneError("Tej pozycji nie można przyjąć. Odśwież paczkę.", kod="paczka.nieaktualna")
        wybrane.append(pozycja)
    koszt = Decimal("0.00")
    vat = Decimal("0.00")
    zaplata = Decimal("0.00")
    for pozycja in wybrane:
        if pozycja.skutek is None:
            continue
        if pozycja.skutek.koszt is not None:
            koszt += pozycja.skutek.koszt
        if pozycja.skutek.vat_odliczony is not None:
            vat += pozycja.skutek.vat_odliczony
        if pozycja.skutek.zaplata is not None:
            zaplata += pozycja.skutek.zaplata
    przelewy = sum(1 for p in wybrane if p.rodzaj == "bank")
    return model.Skutek(
        koszt=koszt,
        vat_odliczony=vat,
        zaplata=zaplata,
        zdania=(f"Pozycje: {len(wybrane)}", f"Przelewy: {przelewy}"),
    )
