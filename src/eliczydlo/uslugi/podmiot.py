"""Zapisanie właściciela bazy przy pierwszym otwarciu.

Wołane raz, na starcie CLI i okna, zanim ktokolwiek zdąży cokolwiek
zapisać. Baza świeżo po migracjach nie ma jeszcze wiersza `podmiot` —
ta funkcja go zakłada z `config.toml`. Przy kolejnych otwarciach tylko
sprawdza zgodność i odmawia, gdy plik bazy należy do kogoś innego.

Odmowa następuje TU, przy otwarciu, a nie dopiero przy pierwszym
zapisie. Program, który pozwoli obejrzeć cudzą księgę i dopiero przy
zapisie powie „to nie ta baza", zdąży wcześniej wprowadzić użytkownika w
błąd co do tego, czyje dane właśnie ogląda."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from eliczydlo.core import db
from eliczydlo.core import podmiot as core_podmiot
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.podmiot import BrakPodmiotuError, NiezgodnyPodmiotError, Podmiot
from eliczydlo.core.transakcja import transakcja

__all__ = [
    "NiezgodnyPodmiotError",
    "BrakPodmiotuError",
    "Podmiot",
    "OpisSrodowiska",
    "zapewnij_podmiot",
    "opis_srodowiska",
]


def _nazwa_firmy(cfg: Konfiguracja) -> str:
    """Nazwa firmy z config.toml — czytana wprost z `dane_surowe`, bo
    `Konfiguracja` nie ma dla niej właściwości (jedyne inne miejsce,
    gdzie jest potrzebna, robi dokładnie tak samo: `__main__.py`)."""
    nazwa: str = cfg.dane_surowe["firma"]["nazwa"]
    return nazwa


def zapewnij_podmiot(cfg: Konfiguracja, conn: sqlite3.Connection) -> Podmiot:
    """Zwraca właściciela bazy, zakładając go przy pierwszym otwarciu.

    Podnosi `NiezgodnyPodmiotError`, gdy baza należy do innego NIP-u niż
    ten z `config.toml`."""
    istniejacy = core_podmiot.wczytaj(conn)
    if istniejacy is not None:
        if istniejacy.entity_id != cfg.firma_nip:
            raise NiezgodnyPodmiotError(
                f"Ta baza należy do podmiotu {istniejacy.entity_id} "
                f"({istniejacy.nazwa}), a config.toml opisuje {cfg.firma_nip} "
                f"({_nazwa_firmy(cfg)}).\n"
                "OTWARCIE ODMÓWIONE — wskazany plik bazy nie należy do "
                "firmy, w której kontekście uruchomiono program.\n"
                "Sprawdź, który config.toml jest w użyciu (`--config`, "
                "zmienna środowiskowa ELICZYDLO_CONFIG) i jego "
                "`[sciezki] baza_danych`, albo skrót, którym uruchomiono "
                "program."
            )
        return istniejacy

    with transakcja(conn):
        core_podmiot.zapisz_podmiot(conn, cfg.firma_nip, _nazwa_firmy(cfg))
    nowy = core_podmiot.wczytaj(conn)
    assert nowy is not None  # właśnie zapisany w zatwierdzonej transakcji
    return nowy


def _rozmiar_tekst(bajty: int) -> str:
    """Format czytelny dla człowieka — ta sama drabinka jednostek co
    `uslugi.backup._rozmiar_tekst`, powielona zamiast zaimportowana:
    tamta jest prywatna (`_`) dla modułu `backup`, a dwa krótkie
    formattery nie uzasadniają publicznego API między modułami."""
    wartosc = float(bajty)
    for jednostka in ("B", "KB", "MB"):
        if wartosc < 1024:
            return f"{int(wartosc)} {jednostka}" if jednostka == "B" else f"{wartosc:.2f} {jednostka}"
        wartosc /= 1024
    return f"{wartosc:.2f} GB"


@dataclass(frozen=True)
class OpisSrodowiska:
    """Ekran „Centrum systemu > Podmioty" („Model
    widoku") — komplet dla jedynego wiersza tabeli i prawego panelu w
    JEDNYM wywołaniu, żeby ekran nie liczył niczego sam. Baza ma
    dokładnie jednego właściciela (`CHECK (id = 1)`
    w migracji 0016), więc `podmiot` jest zawsze DOKŁADNIE jeden."""

    podmiot: Podmiot
    sciezka_bazy: str
    rozmiar_bazy_tekst: str
    integralnosc: str
    migracje_zastosowane: int
    migracje_dostepne: int
    migracje_zalegle: tuple[str, ...]


def opis_srodowiska(cfg: Konfiguracja, conn: sqlite3.Connection) -> OpisSrodowiska:
    """Czysty odczyt (bez `kontekst` — nic nie mutuje, kontrakt sekcja
    23, „Brakujące funkcje warstwy usług"): podmiot, ścieżka i rozmiar
    pliku bazy, `PRAGMA integrity_check`, stan migracji.

    Podnosi `BrakPodmiotuError`, gdyby `podmiot` był pusty — stan spoza
    normalnego biegu programu (kontrakt, „Stan pusty": „baza podmieniona
    pod otwartym oknem"), bo `gui/watek_bazy.py` woła `zapewnij_podmiot`
    przed pokazaniem okna głównego."""
    istniejacy = core_podmiot.wczytaj(conn)
    if istniejacy is None:
        raise BrakPodmiotuError(
            "Ta baza nie ma zapisanego właściciela. Zamknij i otwórz "
            "program ponownie."
        )

    sciezka_bazy = cfg.sciezka("baza_danych")
    rozmiar_bajty = sciezka_bazy.stat().st_size if sciezka_bazy.is_file() else 0

    zastosowane = db.zastosowane_migracje(conn)
    dostepne = db.dostepne_migracje()
    zalegle = tuple(plik.stem for plik in dostepne if plik.stem not in zastosowane)

    integralnosc = str(conn.execute("PRAGMA integrity_check").fetchone()[0])

    return OpisSrodowiska(
        podmiot=istniejacy,
        sciezka_bazy=str(sciezka_bazy),
        rozmiar_bazy_tekst=_rozmiar_tekst(rozmiar_bajty),
        integralnosc=integralnosc,
        migracje_zastosowane=len(zastosowane),
        migracje_dostepne=len(dostepne),
        migracje_zalegle=zalegle,
    )
