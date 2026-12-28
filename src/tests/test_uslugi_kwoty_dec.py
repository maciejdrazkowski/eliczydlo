"""Niezmiennik napisów i liczb w wynikach usług (`uslugi/rozliczenie.py`,
`uslugi/podatki.py`): ekran WWW formatuje kwotę z `*_dec` (albo z pola
`kwota` obok `kwota_tekst`), a okno i CLI pokazują napis usługi. Dopóki oba
mówią to samo, strona i okno nie rozjeżdżają się o grosz:

- liczba jest `None` DOKŁADNIE wtedy, gdy napis to „—” (kwota nieznana:
  brak stawek, brak kartoteki podatkowej CIT, brak P_39) — brak wiedzy nie jest
  zerem. Wyjątek: suma płatności z nieznaną składową ma napis „— (suma niepełna, …)”
  z nazwą składowej;
- w przeciwnym razie napis to `formatuj_kwote(liczba) + " zł"`.

Test chodzi po wynikach rekurencyjnie (dataclassy, krotki), więc nowe pole
`*_dec` dopisane w usłudze wpada pod niezmiennik bez zmian w teście.
Fikstury pochodzą z testów usług: `cfg_conn` (JDG, krok 4 i 6),
`spolka` (CIT z kartoteką) i `conn` + `_cfg` (podatki)."""

from __future__ import annotations

import dataclasses
import re
from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from eliczydlo.ksiegi import osoba
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.podatki import wplaty
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import jpk as uslugi_jpk
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from eliczydlo.uslugi import podatki as uslugi_podatki
from eliczydlo.uslugi import rozliczenie as uslugi_rozliczenie
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot, oznacz_profil_vat
from tests.test_uslugi_podatki_skladka_i_platnosci import _cfg, conn  # noqa: F401 — fikstura `conn`
from tests.test_uslugi_rozliczenie_procesy import cfg_conn  # noqa: F401 — fikstura `cfg_conn`
from tests.test_uslugi_rozliczenie_spolka import spolka  # noqa: F401 — fikstura `spolka`

NIEZNANA = "—"
KWOTA_W_NAPISIE = re.compile(r"-?\d+,\d{2} zł")
OKRES = "2026-08"
BRAK_STAWEK = "2028-01"

#: Rubryka wyliczenia składki bywa stopą albo miesiącem, nie kwotą: tam
#: `wartosc_dec` jest `None`, a napis nie jest „—”, tylko niekwotowy.
POLA_MIESZANE = {("RubrykaWyliczenia", "wartosc")}

#: Suma płatności z nieznaną składową nie jest zerem ani samym myślnikiem: napis mówi, czego brakuje
#: (`uslugi/podatki.py`, `dane_platnosci`), a `_dec` jest `None`.
SUMY_Z_POWODEM = {("DanePlatnosci", "do_zaplaty_razem"), ("DanePlatnosci", "po_terminie_razem")}
POCZATEK_SUMY_Z_POWODEM = f"{NIEZNANA} (suma niepełna, "


def _pary(obiekt: Any, sciezka: str = "wynik") -> Iterator[tuple[str, str, str, Decimal | None, str]]:
    """(ścieżka, klasa, pole napisu, liczba, napis) dla każdej pary
    napis/liczba w dataclassie i jego zagnieżdżeniach."""
    if isinstance(obiekt, (tuple, list)):
        for i, element in enumerate(obiekt):
            yield from _pary(element, f"{sciezka}[{i}]")
        return
    if not dataclasses.is_dataclass(obiekt) or isinstance(obiekt, type):
        return
    nazwy = {f.name for f in dataclasses.fields(obiekt)}
    for nazwa in sorted(nazwy):
        wartosc = getattr(obiekt, nazwa)
        if nazwa.endswith("_dec") and nazwa[:-4] in nazwy:
            yield sciezka, type(obiekt).__name__, nazwa[:-4], wartosc, getattr(obiekt, nazwa[:-4])
        elif f"{nazwa}_tekst" in nazwy and (wartosc is None or isinstance(wartosc, Decimal)):
            yield sciezka, type(obiekt).__name__, f"{nazwa}_tekst", wartosc, getattr(obiekt, f"{nazwa}_tekst")
        else:
            yield from _pary(wartosc, f"{sciezka}.{nazwa}")


def _sprawdz(wynik: Any, *, oczekiwane_nieznane: bool | None = None) -> list[tuple[str, str, str, Decimal | None, str]]:
    pary = list(_pary(wynik))
    assert pary, "wynik nie ma ani jednej pary napis/liczba — niezmiennik byłby pusty"
    for sciezka, klasa, pole, liczba, napis in pary:
        gdzie = f"{sciezka} ({klasa}.{pole}): liczba={liczba!r}, napis={napis!r}"
        if liczba is None:
            if (klasa, pole) in POLA_MIESZANE:
                assert not KWOTA_W_NAPISIE.fullmatch(napis), gdzie
            elif (klasa, pole) in SUMY_Z_POWODEM:
                assert napis.startswith(POCZATEK_SUMY_Z_POWODEM), gdzie
            else:
                assert napis == NIEZNANA, gdzie
        else:
            assert napis == f"{formatuj_kwote(liczba)} zł", gdzie
    if oczekiwane_nieznane is not None:
        assert any(p[3] is None and p[4] == NIEZNANA for p in pary) is oczekiwane_nieznane
    return pary


# --- uslugi/rozliczenie.py: tor KPiR -------------------------------------------


def test_rozliczenie_kpir_wyliczenia_i_platnosci(cfg_conn):  # noqa: F811
    cfg, polaczenie = cfg_conn
    oznacz_podmiot(polaczenie)
    uslugi_jpk.ustaw_nadwyzke_otwarcia(cfg, polaczenie, OKRES, "0", kontekst=kontekst_testowy("scena: nadwyżka P_39"))
    wyliczenia = uslugi_rozliczenie.wyliczenia_miesiaca(cfg, polaczenie, OKRES)
    assert [p.nazwa for p in wyliczenia.pozycje] == ["PIT-36L", "Składka zdrowotna", "VAT"]
    # Składki zdrowotnej nic nie zmniejsza, więc jej karta nie ma kwoty odliczeń. To jedyny myślnik:
    # każda inna nieznana kwota przy kompletnych danych jest błędem.
    myslniki = [(sciezka, pole) for sciezka, _, pole, liczba, _ in _sprawdz(wyliczenia) if liczba is None]
    assert myslniki == [("wynik.pozycje[1]", "odliczenia_tekst")]
    _sprawdz(uslugi_rozliczenie.platnosci_miesiaca(cfg, polaczenie, OKRES), oczekiwane_nieznane=False)


def test_rozliczenie_vat_bez_nadwyzki_otwarcia_to_myslnik_z_powodem(cfg_conn):  # noqa: F811
    # Bez wpisu P_39 i bez deklaracji za poprzedni miesiąc program nie zgaduje nadwyżki: VAT jest nieznany,
    # a zastrzeżenie karty mówi, czego brakuje. Pozostałe sceny w tym pliku wpisują P_39,
    # więc ten stan sprawdza tylko ten test.
    cfg, polaczenie = cfg_conn
    wyliczenia = uslugi_rozliczenie.wyliczenia_miesiaca(cfg, polaczenie, OKRES)
    (vat,) = [p for p in wyliczenia.pozycje if p.nazwa == "VAT"]
    assert vat.kwota is None and vat.kwota_tekst == NIEZNANA
    assert "P_39" in vat.zastrzezenie
    assert wyliczenia.razem is None and wyliczenia.razem_tekst == NIEZNANA
    _sprawdz(wyliczenia, oczekiwane_nieznane=True)


# --- uslugi/rozliczenie.py: tor spółki ------------------------------------------


def test_rozliczenie_spolka_z_kartoteka_cit(spolka):  # noqa: F811
    uslugi_jpk.ustaw_nadwyzke_otwarcia(spolka.cfg, spolka.conn, OKRES, "0", kontekst=kontekst_testowy("scena: nadwyżka P_39"))
    _sprawdz(uslugi_rozliczenie.wyliczenia_miesiaca(spolka.cfg, spolka.conn, OKRES), oczekiwane_nieznane=False)
    _sprawdz(
        uslugi_rozliczenie.platnosci_miesiaca(spolka.cfg, spolka.conn, OKRES, dzisiaj=date(2026, 9, 1)),
        oczekiwane_nieznane=False,
    )


@pytest.fixture
def spolka_bez_kartoteki(tmp_path: Path):
    """Spółka z okresem obrotowym, ale BEZ kartoteki podatkowej CIT: stawka
    9% czy 19% jest nieznana, więc kwoty CIT to „—”, nie zero."""
    zalozony = inicjacja.zaloz_podmiot(
        tmp_path / "spolka-bez-kartoteki",
        kontekst=kontekst_testowy("założenie spółki"),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=date(2026, 1, 1),
        forma_prawna="sp_zoo",
    )
    cfg = core_config.wczytaj(sciezka_config=zalozony.plik_config)
    polaczenie = db.polacz(zalozony.sciezka_bazy)
    uslugi_ksiegi.otworz_okres_obrotowy(
        polaczenie,
        kontekst=kontekst_testowy("okres"),
        nazwa="2026",
        data_od=date(2026, 1, 1),
        data_do=date(2026, 12, 31),
    )
    osoba.ustal(polaczenie, nazwa="Anna Testowa", od=date(2026, 1, 1))
    yield cfg, polaczenie
    polaczenie.close()


def test_rozliczenie_spolka_cit_nieznany_to_myslnik_i_none(spolka_bez_kartoteki):
    cfg, polaczenie = spolka_bez_kartoteki
    wyliczenia = uslugi_rozliczenie.wyliczenia_miesiaca(cfg, polaczenie, OKRES)
    pary = _sprawdz(wyliczenia, oczekiwane_nieznane=True)
    assert wyliczenia.razem is None and wyliczenia.razem_tekst == NIEZNANA
    assert ("kwota_tekst", None, NIEZNANA) in {(p[2], p[3], p[4]) for p in pary}

    platnosci = uslugi_rozliczenie.platnosci_miesiaca(cfg, polaczenie, OKRES, dzisiaj=date(2026, 9, 1))
    _sprawdz(platnosci, oczekiwane_nieznane=True)


# --- uslugi/podatki.py: tor KPiR (PIT) -------------------------------------------


def test_podatki_skladka_platnosci_i_ewidencja_wplat(tmp_path, conn):  # noqa: F811
    oznacz_podmiot(conn)
    oznacz_profil_vat(conn)
    cfg = _cfg(tmp_path)
    uslugi_jpk.ustaw_nadwyzke_otwarcia(cfg, conn, OKRES, "0", kontekst=kontekst_testowy("scena: nadwyżka P_39"))
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
        data_wplaty=date(2026, 9, 15),
        okres=OKRES,
        kwota=Decimal("1234.50"),
    )
    _sprawdz(uslugi_podatki.dane_skladki_zdrowotnej(cfg, conn, OKRES), oczekiwane_nieznane=False)
    _sprawdz(
        uslugi_podatki.dane_platnosci(cfg, conn, OKRES, dzisiaj=date(2026, 8, 25)), oczekiwane_nieznane=False
    )
    pary = _sprawdz(uslugi_podatki.dane_ewidencji_wplat(cfg, conn, 2026))
    assert any(p[3] == Decimal("1234.50") for p in pary)


def test_podatki_bez_stawek_na_rok_to_myslnik_i_none(tmp_path, conn):  # noqa: F811
    cfg = _cfg(tmp_path)
    platnosci = uslugi_podatki.dane_platnosci(cfg, conn, BRAK_STAWEK, dzisiaj=date(2028, 1, 25))
    _sprawdz(platnosci, oczekiwane_nieznane=True)
    assert platnosci.zobowiazania[0].kwota_dec is None and platnosci.zobowiazania[0].kwota == NIEZNANA
