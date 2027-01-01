"""Przyjęcia: potwierdzenie, wysyłka z wynikiem i wiele dokumentów.

Testy idą przez prawdziwą bazę w katalogu tymczasowym. Bramka jest atrapą, która zapisuje
wysłane numery i odpowiada według słownika w teście. Firmę i spis źródeł podstawiam, bo ich
moduły powstają w innych krokach. Blokada, sesja i potwierdzenie są prawdziwe.
"""

from __future__ import annotations

import logging
import multiprocessing
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from eliczydlo.moduly import spis
from eliczydlo.operacje import srodowisko
from eliczydlo.operacje.deklaracja import (
    KrokPotwierdzenia,
    Operacja,
    PoleWejscia,
    Skutek,
    StanWykonania,
    WieleDokumentow,
    WynikKarta,
)
from eliczydlo.operacje import wykonanie as wykonanie_modul
from eliczydlo.operacje.rejestr import Rejestr
from eliczydlo.operacje.srodowisko import Srodowisko, baza_firmy
from eliczydlo.operacje.wykonanie import (
    Zlecenie,
    ZlecenieGrupy,
    przygotuj,
    przygotuj_wiele,
    wykonaj,
    wykonaj_wiele,
    zlec,
    zlec_wiele,
)
from eliczydlo.silnik.baza import migruj, otworz
from eliczydlo.silnik.dziennik import wpisy_polecenia, zapisz
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, Okno, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst, Wejscie, Wykonawca
from eliczydlo.silnik.odmowa import Odmowa, OpisOdmowy
from eliczydlo.silnik.pliki import Plik
from tests.atrapy.porty import atrapy_portow
from eliczydlo.silnik.potwierdzenie import skrot as skrot_podgladu, sprawdz
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.zegar import Zegar

CHWILA = datetime(2026, 12, 31, 23, 30, tzinfo=ZoneInfo("Europe/Warsaw"))
ID = "b" * 32
ID_PONOWIENIA = "c" * 32
WYKONAWCA = Wykonawca(osoba="Test", wejscie=Wejscie.CLI)
FIRMA = Firma(
    id="1",
    nazwa="Firma testowa",
    okresy=(
        OkresCech(
            okno=Okno(od=date(2026, 1, 1), do=None),
            cechy=Cechy(
                forma=Forma.JDG,
                ksiega=Ksiega.KPIR,
                opodatkowanie=Opodatkowanie.SKALA,
                vat=StatusVat.ZWOLNIONY,
            ),
        ),
    ),
)


class _Zniknal(BaseException):
    """Symuluje zniknięcie procesu po zapisie usługi. Nie jest błędem, który łapie wykonawca."""


@dataclass(frozen=True, slots=True)
class Faktura:
    numer: int


@dataclass(frozen=True, slots=True)
class FakturaPoufna:
    numer: int
    kwota: Decimal | None


@dataclass(frozen=True, slots=True)
class Wgranie:
    plik: Plik


@dataclass(frozen=True, slots=True)
class Podglad:
    numer: int
    kwota: Decimal


@dataclass(frozen=True, slots=True)
class PodgladPliku:
    nazwa: str


@dataclass(frozen=True, slots=True)
class Wynik:
    tekst: str


class _Atrapa:
    """Stan bramki i serwisu, czyszczony przed każdym testem."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.zrodlo: dict[int, Decimal] = {}
        self.odpowiedzi: dict[int, str] = {}
        self.wyslane: list[int] = []
        self.otrzymane_poufne: list[Decimal] = []
        self.stany_przed: list[int] = []
        self.zdania: tuple[str, ...] = ()
        self.podsumowania: list[tuple[int, ...]] = []
        # Waluta faktury, żeby podsumowanie liczyło każdą walutę osobno
        self.waluty: dict[int, str] = {}
        self.odmowa_podsumowania: Odmowa | None = None
        self.zniknij: bool = False
        # Numery dokumentów, przy których proces ginie po zamiarze, zanim usługa odpowie
        self.zniknij_dla: frozenset[int] = frozenset()
        # Odpowiedź usługi trzymana pod id_polecenia, tak jak wiersz zapisu w tabeli usługi
        self.odpowiedz_serwisu: dict[str, str] = {}
        # Kwota w źródle zmienia się po podanej liczbie podglądów: (ile podglądów zostaje, nowa kwota)
        self.podgladow: int = 0
        self.zmiana_po: tuple[int, Decimal] | None = None
        # Znacznik, na którym proces potomny czeka na zabicie w trakcie wysyłki
        self.dojscie: Path | None = None


ATRAPA = _Atrapa()


def _liczba_wykonanych(k: Kontekst) -> int:
    wiersz: tuple[int] = k.conn.execute("SELECT COUNT(*) FROM wykonanie_operacji WHERE stan = 'wykonane'").fetchone()
    return wiersz[0]


def _podglad(k: Kontekst, dane: Faktura) -> Podglad:
    ATRAPA.podgladow += 1
    if ATRAPA.zmiana_po is not None and ATRAPA.podgladow > ATRAPA.zmiana_po[0]:
        ATRAPA.zrodlo[dane.numer] = ATRAPA.zmiana_po[1]
    return Podglad(numer=dane.numer, kwota=ATRAPA.zrodlo[dane.numer])


def _podglad_z_siecia(k: Kontekst, dane: Faktura) -> Podglad:
    # Podgląd, który sięga do portu, zgłasza błąd programu, bo na połączeniu tylko do odczytu port jest zabroniony
    k.porty.bramka()
    return _podglad(k, dane)


def _wyslij_dokument(k: Kontekst, numer: int, poufna: Decimal | None) -> Wynik:
    assert k.id_polecenia is not None
    ATRAPA.stany_przed.append(_liczba_wykonanych(k))
    ATRAPA.wyslane.append(numer)
    if poufna is not None:
        ATRAPA.otrzymane_poufne.append(poufna)
    odpowiedz = ATRAPA.odpowiedzi.get(numer, "przyjeta")
    wynik = Wynik(tekst=odpowiedz)
    ATRAPA.odpowiedz_serwisu[k.id_polecenia] = odpowiedz
    if ATRAPA.zniknij or numer in ATRAPA.zniknij_dla:
        # Usługa zapisuje wpis dziennika w swojej transakcji, a proces ginie zaraz po niej
        with transakcja(k.conn):
            zapisz(k, "faktura.wyslij", "faktura", numer, None, wynik)
        raise _Zniknal()
    return wynik


def _wyslij(k: Kontekst, dane: Faktura) -> Wynik:
    sprawdz(k, _podglad(k, dane))
    return _wyslij_dokument(k, dane.numer, None)


def _wyslij_poufna(k: Kontekst, dane: FakturaPoufna) -> Wynik:
    if dane.kwota is None:
        raise Odmowa(kod="test.brak_kwoty", komunikat="Brak kwoty.", co_dalej="Podaj kwotę.")
    sprawdz(k, Podglad(numer=dane.numer, kwota=ATRAPA.zrodlo[dane.numer]))
    return _wyslij_dokument(k, dane.numer, dane.kwota)


def _podglad_poufny(k: Kontekst, dane: FakturaPoufna) -> Podglad:
    return Podglad(numer=dane.numer, kwota=ATRAPA.zrodlo[dane.numer])


def _zapisz_wgranie(k: Kontekst, dane: Wgranie) -> Wynik:
    sprawdz(k, _podglad_pliku(k, dane))
    return Wynik(tekst=dane.plik.nazwa)


def _podglad_pliku(k: Kontekst, dane: Wgranie) -> PodgladPliku:
    return PodgladPliku(nazwa=dane.plik.nazwa)


def _stan_wyniku(wynik: Wynik) -> StanWykonania | OpisOdmowy:
    if wynik.tekst == "przyjeta":
        return StanWykonania.WYKONANE
    if wynik.tekst == "odrzucona":
        return OpisOdmowy(
            kod="bramka.odrzucona",
            komunikat="Urząd odrzucił dokument.",
            co_dalej="Popraw dokument i wyślij go ponownie.",
            pole=None,
            przepisy=(),
        )
    return StanWykonania.NIEPEWNE


def _odczytaj_wynik(k: Kontekst, id_polecenia: str) -> Wynik | None:
    odpowiedz = ATRAPA.odpowiedz_serwisu.get(id_polecenia)
    return None if odpowiedz is None else Wynik(tekst=odpowiedz)


def _podsumowanie(k: Kontekst, numery: tuple[int, ...]) -> tuple[str, ...]:
    ATRAPA.podsumowania.append(numery)
    if ATRAPA.odmowa_podsumowania is not None:
        raise ATRAPA.odmowa_podsumowania
    return ATRAPA.zdania


def _operacja_wysylki(klucz: str, wiele: WieleDokumentow[Podglad] | None) -> Operacja[Faktura, Wynik, object, Podglad]:
    return Operacja(
        klucz=klucz,
        nazwa="Wysyłka testowa",
        opis="Wysyła fakturę do atrapy bramki.",
        skutek=Skutek.SIEC,
        polecenie=Faktura,
        wykonaj=_wyslij,
        pola=(PoleWejscia("numer", "Numer"),),
        wynik=WynikKarta(zdanie=lambda w: w.tekst),
        cofniecie="Cofnięcie testowe.",
        potwierdzenie=KrokPotwierdzenia(
            podglad=_podglad,
            pytanie=lambda p: f"Wysłać fakturę {p.numer}?",
            dane=(),
            przycisk="Wyślij",
            wiele=wiele,
        ),
        stan_wyniku=_stan_wyniku,
        odczytaj_wynik=_odczytaj_wynik,
    )


def _operacja_pojedyncza() -> Operacja[Faktura, Wynik, object, Podglad]:
    return _operacja_wysylki("test.wyslij", None)


def _operacja_grupy() -> Operacja[Faktura, Wynik, object, Podglad]:
    wiele: WieleDokumentow[Podglad] = WieleDokumentow(
        pytanie=lambda n: f"Wysłać {n} faktur?",
        przycisk=lambda n: "Wyślij wszystkie",
        wiersz=lambda p: ("Numer", str(p.numer)),
        podsumowanie=_podsumowanie,
    )
    return _operacja_wysylki("test.wyslij_grupe", wiele)


def _podsumowanie_walutowe(k: Kontekst, numery: tuple[int, ...]) -> tuple[str, ...]:
    # PLN i EUR nie tworzą jednej kwoty, więc każda waluta ma własne zdanie i własną sumę
    ATRAPA.podsumowania.append(numery)
    sumy: dict[str, Decimal] = {}
    liczby: dict[str, int] = {}
    for numer in numery:
        waluta = ATRAPA.waluty[numer]
        sumy[waluta] = sumy.get(waluta, Decimal("0")) + ATRAPA.zrodlo[numer]
        liczby[waluta] = liczby.get(waluta, 0) + 1
    return tuple(f"Faktury w {waluta}: {liczby[waluta]}, suma {sumy[waluta]:.2f} {waluta}." for waluta in sumy)


def _operacja_walutowa() -> Operacja[Faktura, Wynik, object, Podglad]:
    op = _operacja_grupy()
    assert op.potwierdzenie is not None
    wiele: WieleDokumentow[Podglad] = WieleDokumentow(
        pytanie=lambda n: f"Wysłać {n} faktur?",
        przycisk=lambda n: "Wyślij wszystkie",
        wiersz=lambda p: ("Numer", str(p.numer)),
        podsumowanie=_podsumowanie_walutowe,
    )
    return replace(op, potwierdzenie=replace(op.potwierdzenie, wiele=wiele))


def _operacja_podglad_siec() -> Operacja[Faktura, Wynik, object, Podglad]:
    return Operacja(
        klucz="test.podglad_siec",
        nazwa="Podgląd z siecią",
        opis="Podgląd, który sięga do portu.",
        skutek=Skutek.SIEC,
        polecenie=Faktura,
        wykonaj=_wyslij,
        pola=(PoleWejscia("numer", "Numer"),),
        wynik=WynikKarta(zdanie=lambda w: w.tekst),
        cofniecie="Cofnięcie testowe.",
        potwierdzenie=KrokPotwierdzenia(podglad=_podglad_z_siecia, pytanie=lambda p: "Wysłać?", dane=(), przycisk="Wyślij"),
        stan_wyniku=_stan_wyniku,
        odczytaj_wynik=_odczytaj_wynik,
    )


def _operacja_poufna() -> Operacja[FakturaPoufna, Wynik, object, Podglad]:
    return Operacja(
        klucz="test.wyslij_poufna",
        nazwa="Wysyłka z polem poufnym",
        opis="Wysyła kwotę, której nie ma w tabelach.",
        skutek=Skutek.SIEC,
        polecenie=FakturaPoufna,
        wykonaj=_wyslij_poufna,
        pola=(PoleWejscia("numer", "Numer"), PoleWejscia("kwota", "Kwota", poufne=True)),
        wynik=WynikKarta(zdanie=lambda w: w.tekst),
        cofniecie="Cofnięcie testowe.",
        potwierdzenie=KrokPotwierdzenia(podglad=_podglad_poufny, pytanie=lambda p: "Wysłać?", dane=(), przycisk="Wyślij"),
        stan_wyniku=_stan_wyniku,
        odczytaj_wynik=_odczytaj_wynik,
        tylko_lokalnie=True,
    )


def _operacja_wgrania() -> Operacja[Wgranie, Wynik, object, PodgladPliku]:
    return Operacja(
        klucz="test.zapisz_wgranie",
        nazwa="Zapis z plikiem",
        opis="Zapisuje plik z potwierdzeniem.",
        skutek=Skutek.ZAPIS,
        polecenie=Wgranie,
        wykonaj=_zapisz_wgranie,
        pola=(PoleWejscia("plik", "Plik", limit_bajtow=1024),),
        wynik=WynikKarta(zdanie=lambda w: w.tekst),
        cofniecie="Cofnięcie testowe.",
        potwierdzenie=KrokPotwierdzenia(podglad=_podglad_pliku, pytanie=lambda p: f"Zapisać {p.nazwa}?", dane=(), przycisk="Zapisz"),
    )


def _zapytaj(config: Path, zapytanie: str) -> list[tuple[object, ...]]:
    conn = otworz(baza_firmy(config), tylko_odczyt=True)
    try:
        return conn.execute(zapytanie).fetchall()
    finally:
        conn.close()


def _liczba_wierszy(config: Path) -> int:
    (liczba,) = _zapytaj(config, "SELECT COUNT(*) FROM wykonanie_operacji")[0]
    assert isinstance(liczba, int)
    return liczba


def _bajty_bazy(config: Path) -> bytes:
    baza = baza_firmy(config)
    kawalki = [plik.read_bytes() for plik in (baza, baza.with_name(baza.name + "-wal")) if plik.exists()]
    return b"".join(kawalki)


def _zlec(op: Operacja[Faktura, Wynik, object, Podglad], dane: Faktura, config: Path, skrot: str) -> Zlecenie[Faktura, Wynik, object, Podglad]:
    return Zlecenie(config=config, wykonawca=WYKONAWCA, op=op, dane=dane, id_polecenia=ID, skrot=skrot)


@pytest.fixture(autouse=True)
def atrapa() -> Iterator[None]:
    ATRAPA.reset()
    yield
    ATRAPA.reset()


@pytest.fixture
def config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    plik = tmp_path / "config.toml"
    plik.write_text('[sciezki]\nbaza_danych = "eliczydlo.db"\n', encoding="utf-8")
    monkeypatch.setattr(srodowisko, "wczytaj_firme", lambda conn: FIRMA)
    monkeypatch.setattr(srodowisko.zbior, "wczytaj", lambda: None)
    monkeypatch.setattr(spis, "zrodla_zobowiazan", lambda: (), raising=False)
    monkeypatch.setattr(spis, "zrodla_terminow", lambda: (), raising=False)
    monkeypatch.setattr(spis, "zrodla_spraw", lambda: (), raising=False)
    conn = otworz(baza_firmy(plik))
    try:
        migruj(conn, teraz=CHWILA)
    finally:
        conn.close()
    return plik


@pytest.fixture
def sr(tmp_path: Path) -> Srodowisko:
    return Srodowisko(
        rejestr=Rejestr(moduly=()),
        zegar=Zegar(staly=CHWILA),
        porty=lambda _config: atrapy_portow(),
        nowe_id=lambda: ID,
        katalog_danych=tmp_path,
        baza=baza_firmy,
    )


@pytest.mark.parametrize(
    ("odpowiedz", "oczekiwany", "kod"),
    [
        ("przyjeta", StanWykonania.WYKONANE, None),
        ("odrzucona", StanWykonania.ODMOWA, "bramka.odrzucona"),
        ("nieznana", StanWykonania.NIEPEWNE, None),
    ],
)
def test_siec_z_potwierdzeniem_daje_stan_z_odpowiedzi_bramki(
    sr: Srodowisko, config: Path, odpowiedz: str, oczekiwany: StanWykonania, kod: str | None
) -> None:
    op = _operacja_pojedyncza()
    ATRAPA.zrodlo[1] = Decimal("2507.00")
    ATRAPA.odpowiedzi[1] = odpowiedz
    p = przygotuj(sr, config, WYKONAWCA, op, Faktura(numer=1))
    wynik = wykonaj(sr, _zlec(op, Faktura(numer=1), config, p.skrot))
    assert wynik.stan is oczekiwany
    assert ATRAPA.wyslane == [1]
    if kod is None:
        assert wynik.odmowa is None
    else:
        assert wynik.odmowa is not None and wynik.odmowa.kod == kod
        assert wynik.wynik == Wynik(tekst="odrzucona")


def test_zmiana_kwoty_po_podgladzie_daje_nieaktualne_i_pusta_bramke(sr: Srodowisko, config: Path) -> None:
    op = _operacja_pojedyncza()
    ATRAPA.zrodlo[1] = Decimal("2507.00")
    p = przygotuj(sr, config, WYKONAWCA, op, Faktura(numer=1))
    ATRAPA.zrodlo[1] = Decimal("2737.00")
    wynik = wykonaj(sr, _zlec(op, Faktura(numer=1), config, p.skrot))
    assert wynik.stan is StanWykonania.ODMOWA
    assert wynik.odmowa is not None and wynik.odmowa.kod == "potwierdzenie.nieaktualne"
    assert ATRAPA.wyslane == []
    assert _liczba_wierszy(config) == 0


def test_zmiana_kwoty_miedzy_punktem_szostym_a_transakcja_daje_nieaktualne(sr: Srodowisko, config: Path) -> None:
    op = _operacja_pojedyncza()
    ATRAPA.zrodlo[1] = Decimal("2507.00")
    # Podgląd przy przygotowaniu i ponowny podgląd punktu 6 widzą 2507, a sprawdzenie w transakcji już 2737
    ATRAPA.zmiana_po = (2, Decimal("2737.00"))
    p = przygotuj(sr, config, WYKONAWCA, op, Faktura(numer=1))
    wynik = wykonaj(sr, _zlec(op, Faktura(numer=1), config, p.skrot))
    assert wynik.odmowa is not None and wynik.odmowa.kod == "potwierdzenie.nieaktualne"
    assert ATRAPA.wyslane == []


def test_podglad_siecia_konczy_sie_bledem_programu(sr: Srodowisko, config: Path) -> None:
    op = _operacja_podglad_siec()
    ATRAPA.zrodlo[1] = Decimal("100.00")
    with pytest.raises(ValueError):
        przygotuj(sr, config, WYKONAWCA, op, Faktura(numer=1))


def test_proces_zabity_po_zapisie_przyjecia_daje_wykonane_nie_niepewne(sr: Srodowisko, config: Path) -> None:
    op = _operacja_pojedyncza()
    ATRAPA.zrodlo[1] = Decimal("2507.00")
    p = przygotuj(sr, config, WYKONAWCA, op, Faktura(numer=1))
    ATRAPA.zniknij = True
    with pytest.raises(_Zniknal):
        wykonaj(sr, _zlec(op, Faktura(numer=1), config, p.skrot))
    ATRAPA.zniknij = False
    wynik = wykonaj(sr, _zlec(op, Faktura(numer=1), config, p.skrot))
    assert wynik.stan is StanWykonania.WYKONANE
    assert wynik.powtorka is True
    assert ATRAPA.wyslane == [1]


def test_dwadziescia_faktur_z_jedna_bez_odpowiedzi(sr: Srodowisko, config: Path) -> None:
    op = _operacja_grupy()
    dokumenty = tuple(Faktura(numer=n) for n in range(1, 21))
    for n in range(1, 21):
        ATRAPA.zrodlo[n] = Decimal("100.00")
    ATRAPA.odpowiedzi[7] = "nieznana"
    grupa = przygotuj_wiele(sr, config, WYKONAWCA, op, dokumenty)
    wyniki = wykonaj_wiele(
        sr,
        ZlecenieGrupy(
            config=config,
            wykonawca=WYKONAWCA,
            op=op,
            dane=dokumenty,
            id_polecenia=ID,
            id_grupy=ID,
            skrot=grupa.skrot,
            przepisane=grupa.przepisz,
        ),
    )
    assert len(wyniki) == 20
    assert sum(1 for w in wyniki if w.stan is StanWykonania.WYKONANE) == 19
    assert [w.stan for w in wyniki].count(StanWykonania.NIEPEWNE) == 1
    assert wyniki[6].stan is StanWykonania.NIEPEWNE
    assert len(ATRAPA.wyslane) == 20

    # Ponowienie tej jednej faktury z nowym identyfikatorem grupy nie wysyła drugi raz
    jedna = (Faktura(numer=7),)
    grupa_jednej = przygotuj_wiele(sr, config, WYKONAWCA, op, jedna)
    ponowienie = wykonaj_wiele(
        sr,
        ZlecenieGrupy(
            config=config,
            wykonawca=WYKONAWCA,
            op=op,
            dane=jedna,
            id_polecenia=ID_PONOWIENIA,
            id_grupy=ID_PONOWIENIA,
            skrot=grupa_jednej.skrot,
            przepisane=grupa_jednej.przepisz,
        ),
    )
    assert len(ponowienie) == 1
    assert ponowienie[0].stan is StanWykonania.ODMOWA
    assert ponowienie[0].odmowa is not None and ponowienie[0].odmowa.kod == "operacje.wynik_nieznany"
    assert len(ATRAPA.wyslane) == 20


def _zapisz_grupe_inna_operacja(sr: Srodowisko, config: Path) -> ZlecenieGrupy[Faktura, Wynik, object, Podglad]:
    # Grupa zapisana w kolejce, a potem jej wiersze należą do innej operacji: ponowienie z tymi samymi danymi
    op = _operacja_grupy()
    dokumenty = tuple(Faktura(numer=n) for n in range(1, 4))
    for n in range(1, 4):
        ATRAPA.zrodlo[n] = Decimal("100.00")
    grupa = przygotuj_wiele(sr, config, WYKONAWCA, op, dokumenty)
    zlecenie = ZlecenieGrupy(
        config=config,
        wykonawca=WYKONAWCA,
        op=op,
        dane=dokumenty,
        id_polecenia=ID,
        id_grupy=ID,
        skrot=grupa.skrot,
        przepisane=grupa.przepisz,
    )
    assert all(w.stan is StanWykonania.ZLECONE for w in zlec_wiele(sr, zlecenie))
    conn = otworz(baza_firmy(config))
    try:
        conn.execute("UPDATE wykonanie_operacji SET operacja = 'test.inna'")
    finally:
        conn.close()
    return zlecenie


def test_zlec_wiele_z_inna_operacja_pod_tym_id_daje_inne_dane(sr: Srodowisko, config: Path) -> None:
    zlecenie = _zapisz_grupe_inna_operacja(sr, config)

    wyniki = zlec_wiele(sr, zlecenie)

    assert len(wyniki) == 3
    assert all(w.odmowa is not None and w.odmowa.kod == "operacje.inne_dane" for w in wyniki)
    assert ATRAPA.wyslane == []


def test_wykonaj_wiele_z_inna_operacja_pod_tym_id_daje_inne_dane(sr: Srodowisko, config: Path) -> None:
    zlecenie = _zapisz_grupe_inna_operacja(sr, config)

    wyniki = wykonaj_wiele(sr, zlecenie)

    assert len(wyniki) == 3
    assert all(w.odmowa is not None and w.odmowa.kod == "operacje.inne_dane" for w in wyniki)
    assert ATRAPA.wyslane == []


def test_pusta_lista_woła_podsumowanie_i_nie_ma_czego_potwierdzic(sr: Srodowisko, config: Path) -> None:
    op = _operacja_grupy()
    ATRAPA.zdania = ("Zdanie na pusto.",)
    grupa = przygotuj_wiele(sr, config, WYKONAWCA, op, ())
    assert grupa.zdania == ("Zdanie na pusto.",)
    assert grupa.dokumenty == ()
    assert ATRAPA.podsumowania == [()]


def test_odmowa_podsumowania_wraca_do_wejscia_przed_podgladem(sr: Srodowisko, config: Path) -> None:
    op = _operacja_grupy()
    ATRAPA.zrodlo[1] = Decimal("100.00")
    ATRAPA.odmowa_podsumowania = Odmowa(kod="test.podsumowanie", komunikat="Nie.", co_dalej="Zmień dane.")
    with pytest.raises(Odmowa) as blad:
        przygotuj_wiele(sr, config, WYKONAWCA, op, (Faktura(numer=1),))
    assert blad.value.kod == "test.podsumowanie"


def test_zdania_stoja_przed_lista_i_zmiana_zdania_daje_nieaktualne(sr: Srodowisko, config: Path) -> None:
    op = _operacja_grupy()
    dokumenty = (Faktura(numer=1), Faktura(numer=2), Faktura(numer=3))
    for n in (1, 2, 3):
        ATRAPA.zrodlo[n] = Decimal("100.00")
    ATRAPA.zdania = ("Zdanie A.",)
    grupa = przygotuj_wiele(sr, config, WYKONAWCA, op, dokumenty)
    assert grupa.zdania == ("Zdanie A.",)
    assert len(grupa.dokumenty) == 3

    ATRAPA.zdania = ("Zdanie B.",)
    wyniki = wykonaj_wiele(
        sr,
        ZlecenieGrupy(
            config=config,
            wykonawca=WYKONAWCA,
            op=op,
            dane=dokumenty,
            id_polecenia=ID,
            id_grupy=ID,
            skrot=grupa.skrot,
            przepisane=grupa.przepisz,
        ),
    )
    assert all(w.odmowa is not None and w.odmowa.kod == "potwierdzenie.nieaktualne" for w in wyniki)
    assert ATRAPA.wyslane == []


def test_trzy_dokumenty_grupy_trafiaja_do_bramki_po_kolei(sr: Srodowisko, config: Path) -> None:
    op = _operacja_grupy()
    dokumenty = (Faktura(numer=1), Faktura(numer=2), Faktura(numer=3))
    for n in (1, 2, 3):
        ATRAPA.zrodlo[n] = Decimal("100.00")
    grupa = przygotuj_wiele(sr, config, WYKONAWCA, op, dokumenty)
    wyniki = wykonaj_wiele(
        sr,
        ZlecenieGrupy(
            config=config,
            wykonawca=WYKONAWCA,
            op=op,
            dane=dokumenty,
            id_polecenia=ID,
            id_grupy=ID,
            skrot=grupa.skrot,
            przepisane=grupa.przepisz,
        ),
    )
    assert [w.stan for w in wyniki] == [StanWykonania.WYKONANE] * 3
    assert ATRAPA.wyslane == [1, 2, 3]
    # Przy starcie każdego dokumentu wszystkie wcześniejsze są już zapisane jako wykonane
    assert ATRAPA.stany_przed == [0, 1, 2]


def _grupa_przerwana(sr: Srodowisko, config: Path, przerwany: int) -> ZlecenieGrupy[Faktura, Wynik, object, Podglad]:
    # Grupa trzech dokumentów, w której proces ginie po zamiarze dokumentu `przerwany`, zanim usługa odpowie
    op = _operacja_grupy()
    dokumenty = (Faktura(numer=1), Faktura(numer=2), Faktura(numer=3))
    for n in (1, 2, 3):
        ATRAPA.zrodlo[n] = Decimal("100.00")
    grupa = przygotuj_wiele(sr, config, WYKONAWCA, op, dokumenty)
    zlecenie = ZlecenieGrupy(
        config=config,
        wykonawca=WYKONAWCA,
        op=op,
        dane=dokumenty,
        id_polecenia=ID,
        id_grupy=ID,
        skrot=grupa.skrot,
        przepisane=grupa.przepisz,
    )
    ATRAPA.zniknij_dla = frozenset({przerwany})
    with pytest.raises(_Zniknal):
        wykonaj_wiele(sr, zlecenie)
    ATRAPA.zniknij_dla = frozenset()
    assert ATRAPA.wyslane == list(range(1, przerwany + 1))
    return zlecenie


@pytest.mark.parametrize("przerwany", [1, 2])
def test_przerwana_grupa_ponowiona_z_tym_samym_id_nie_wysyla_pierwszego_drugi_raz(
    sr: Srodowisko, config: Path, przerwany: int
) -> None:
    zlecenie = _grupa_przerwana(sr, config, przerwany)
    ids_przed = {wiersz[0] for wiersz in _zapytaj(config, "SELECT id_polecenia FROM wykonanie_operacji")}
    assert len(ids_przed) == 3

    wyniki = wykonaj_wiele(sr, zlecenie)

    # Ponowienie oddaje te same id wierszy, a pierwszy dokument nie idzie do bramki drugi raz
    assert [w.stan for w in wyniki] == [StanWykonania.WYKONANE] * 3
    assert {w.id_polecenia for w in wyniki} == ids_przed
    assert wyniki[0].powtorka is True
    assert _liczba_wierszy(config) == 3
    assert ATRAPA.wyslane == [1, 2, 3]


@pytest.mark.parametrize("przerwany", [1, 2])
def test_przerwana_grupa_ze_zmienionymi_danymi_odmawia(sr: Srodowisko, config: Path, przerwany: int) -> None:
    zlecenie = _grupa_przerwana(sr, config, przerwany)
    # Kwota trzeciego dokumentu zmieni się po podglądzie, więc jego ponowienie ma odmówić przed wysyłką
    ATRAPA.zrodlo[3] = Decimal("999.00")

    wyniki = wykonaj_wiele(sr, zlecenie)

    assert wyniki[2].stan is StanWykonania.ODMOWA
    assert wyniki[2].odmowa is not None and wyniki[2].odmowa.kod == "potwierdzenie.nieaktualne"
    assert ATRAPA.wyslane == [1, 2]


def test_siec_z_polem_poufnym_nie_zostawia_wartosci_w_bazie(sr: Srodowisko, config: Path) -> None:
    op = _operacja_poufna()
    ATRAPA.zrodlo[1] = Decimal("123456.78")
    p = przygotuj(sr, config, WYKONAWCA, op, FakturaPoufna(numer=1, kwota=None))
    wynik = wykonaj(
        sr,
        Zlecenie(
            config=config,
            wykonawca=WYKONAWCA,
            op=op,
            dane=FakturaPoufna(numer=1, kwota=Decimal("123456.78")),
            id_polecenia=ID,
            skrot=p.skrot,
        ),
    )
    assert wynik.stan is StanWykonania.WYKONANE
    assert ATRAPA.otrzymane_poufne == [Decimal("123456.78")]
    bajty = _bajty_bazy(config)
    assert b"123456.78" not in bajty
    assert b"123 456,78" not in bajty
    assert _zapytaj(config, "SELECT COUNT(*) FROM wykonanie_operacji WHERE stan = 'zlecone'") == [(0,)]


def test_zapis_z_plikiem_inny_plik_przy_tym_samym_skrocie_daje_nieaktualne(sr: Srodowisko, config: Path) -> None:
    op = _operacja_wgrania()
    pierwszy = Wgranie(plik=Plik(nazwa="faktura.pdf", typ_mime="application/pdf", tresc=b"A"))
    p = przygotuj(sr, config, WYKONAWCA, op, pierwszy)
    inny = Wgranie(plik=Plik(nazwa="faktura.pdf", typ_mime="application/pdf", tresc=b"B"))
    wynik = wykonaj(sr, Zlecenie(config=config, wykonawca=WYKONAWCA, op=op, dane=inny, id_polecenia=ID, skrot=p.skrot))
    assert wynik.odmowa is not None and wynik.odmowa.kod == "potwierdzenie.nieaktualne"


def test_zapis_z_plikiem_ten_sam_plik_po_potwierdzeniu_wykonuje_sie(sr: Srodowisko, config: Path) -> None:
    op = _operacja_wgrania()
    plik = Wgranie(plik=Plik(nazwa="faktura.pdf", typ_mime="application/pdf", tresc=b"A"))
    p = przygotuj(sr, config, WYKONAWCA, op, plik)
    wynik = wykonaj(sr, Zlecenie(config=config, wykonawca=WYKONAWCA, op=op, dane=plik, id_polecenia=ID, skrot=p.skrot))
    assert wynik.stan is StanWykonania.WYKONANE


def test_sprawdzenie_z_odrzuceniem_zdejmuje_blokade(sr: Srodowisko, config: Path) -> None:
    op = _operacja_pojedyncza()
    ATRAPA.zrodlo[1] = Decimal("2507.00")
    ATRAPA.odpowiedzi[1] = "nieznana"
    p = przygotuj(sr, config, WYKONAWCA, op, Faktura(numer=1))
    pierwsza = wykonaj(sr, _zlec(op, Faktura(numer=1), config, p.skrot))
    assert pierwsza.stan is StanWykonania.NIEPEWNE

    # Sprawdzenie stanu zwraca odrzucenie, więc poprzednia próba nie blokuje nowej
    ATRAPA.odpowiedz_serwisu[ID] = "odrzucona"
    ATRAPA.odpowiedzi[1] = "przyjeta"
    ponowienie = wykonaj(
        sr,
        Zlecenie(config=config, wykonawca=WYKONAWCA, op=op, dane=Faktura(numer=1), id_polecenia=ID_PONOWIENIA, skrot=p.skrot),
    )
    assert ponowienie.stan is StanWykonania.WYKONANE
    assert ATRAPA.wyslane == [1, 1]


def test_dwa_wykonania_tego_samego_id_daja_jeden_skutek(sr: Srodowisko, config: Path) -> None:
    # Dwa kliknięcia na stronie wysyłają to samo id i te same dane; bramka dostaje jedno zdarzenie
    op = _operacja_pojedyncza()
    ATRAPA.zrodlo[1] = Decimal("2507.00")
    p = przygotuj(sr, config, WYKONAWCA, op, Faktura(numer=1))
    pierwsze = wykonaj(sr, _zlec(op, Faktura(numer=1), config, p.skrot))
    drugie = wykonaj(sr, _zlec(op, Faktura(numer=1), config, p.skrot))
    assert pierwsze.stan is StanWykonania.WYKONANE
    assert drugie.stan is StanWykonania.WYKONANE
    assert drugie.powtorka is True
    assert ATRAPA.wyslane == [1]
    assert _liczba_wierszy(config) == 1


def test_nadal_w_toku_daje_wynik_nieznany_dla_nowego_id(sr: Srodowisko, config: Path) -> None:
    # Bramka nadal nie zna wyniku, więc nowe id nie wysyła drugi raz
    op = _operacja_pojedyncza()
    ATRAPA.zrodlo[1] = Decimal("2507.00")
    ATRAPA.odpowiedzi[1] = "nieznana"
    p = przygotuj(sr, config, WYKONAWCA, op, Faktura(numer=1))
    pierwsze = wykonaj(sr, _zlec(op, Faktura(numer=1), config, p.skrot))
    assert pierwsze.stan is StanWykonania.NIEPEWNE
    ponowienie = wykonaj(
        sr,
        Zlecenie(
            config=config,
            wykonawca=WYKONAWCA,
            op=op,
            dane=Faktura(numer=1),
            id_polecenia=ID_PONOWIENIA,
            skrot=p.skrot,
        ),
    )
    assert ponowienie.odmowa is not None and ponowienie.odmowa.kod == "operacje.wynik_nieznany"
    assert ATRAPA.wyslane == [1]


def test_wartosc_poufna_nie_trafia_do_logu(
    sr: Srodowisko, config: Path, caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    caplog.set_level(logging.DEBUG)
    op = _operacja_poufna()
    ATRAPA.zrodlo[1] = Decimal("123456.78")
    p = przygotuj(sr, config, WYKONAWCA, op, FakturaPoufna(numer=1, kwota=None))
    wykonaj(
        sr,
        Zlecenie(
            config=config,
            wykonawca=WYKONAWCA,
            op=op,
            dane=FakturaPoufna(numer=1, kwota=Decimal("123456.78")),
            id_polecenia=ID,
            skrot=p.skrot,
        ),
    )
    wyjscie = capsys.readouterr()
    for tekst in (caplog.text, wyjscie.out, wyjscie.err):
        assert "123456.78" not in tekst
        assert "123 456,78" not in tekst


# Wiersze tabeli „Stan końcowy: SIEC z potwierdzeniem”. Usługa zapisuje zamiar w swojej transakcji,
# a odpowiedź bramki trzyma pod id, więc każdy wiersz daje się wywołać osobną funkcją wykonującą.


def _zamiar(k: Kontekst, numer: int) -> None:
    with transakcja(k.conn):
        zapisz(k, "faktura.wyslij", "faktura", numer, None, Wynik(tekst="zamiar"))


def _bez_zamiaru_wynik(k: Kontekst, dane: Faktura) -> Wynik:
    # Usługa oddaje wynik, ale nie zapisała zamiaru i nie ma odpowiedzi pod id
    sprawdz(k, _podglad(k, dane))
    return Wynik(tekst="przyjeta")


def _bez_zamiaru_odmowa(k: Kontekst, dane: Faktura) -> Wynik:
    sprawdz(k, _podglad(k, dane))
    raise Odmowa(kod="test.odrzucone_przed_zamiarem", komunikat="Nie.", co_dalej="Popraw dokument.")


def _bez_zamiaru_blad(k: Kontekst, dane: Faktura) -> Wynik:
    sprawdz(k, _podglad(k, dane))
    raise ValueError("Błąd programu w usłudze.")


def _z_zamiarem_wynik(k: Kontekst, dane: Faktura) -> Wynik:
    sprawdz(k, _podglad(k, dane))
    _zamiar(k, dane.numer)
    return Wynik(tekst="przyjeta")


def _z_zamiarem_odmowa(k: Kontekst, dane: Faktura) -> Wynik:
    sprawdz(k, _podglad(k, dane))
    _zamiar(k, dane.numer)
    raise Odmowa(kod="test.odrzucone_po_zamiarze", komunikat="Nie.", co_dalej="Popraw dokument.")


def _z_zamiarem_blad(k: Kontekst, dane: Faktura) -> Wynik:
    sprawdz(k, _podglad(k, dane))
    _zamiar(k, dane.numer)
    raise ValueError("Błąd programu po zamiarze.")


def _czekaj_bez_zamiaru(k: Kontekst, dane: Faktura) -> Wynik:
    # Znacznik mówi testowi, że proces doszedł przed zamiar i czeka na zabicie
    sprawdz(k, _podglad(k, dane))
    assert ATRAPA.dojscie is not None
    ATRAPA.dojscie.touch()
    time.sleep(60)
    return Wynik(tekst="przyjeta")


def _czekaj_z_zamiarem(k: Kontekst, dane: Faktura) -> Wynik:
    # Znacznik mówi testowi, że proces zapisał zamiar i czeka na zabicie przed odpowiedzią
    sprawdz(k, _podglad(k, dane))
    _zamiar(k, dane.numer)
    assert ATRAPA.dojscie is not None
    ATRAPA.dojscie.touch()
    time.sleep(60)
    return Wynik(tekst="przyjeta")


def _odczytaj_odmowe(k: Kontekst, id_polecenia: str) -> Wynik | None:
    # Bramka potwierdza, że próba na pewno nie dotarła
    raise Odmowa(kod="bramka.nie_dotarlo", komunikat="Nie dotarło.", co_dalej="Wyślij ponownie.")


def _operacja_scenariusza(
    wykonaj_fn: Callable[[Kontekst, Faktura], Wynik],
    odczytaj: Callable[[Kontekst, str], Wynik | None] = _odczytaj_wynik,
) -> Operacja[Faktura, Wynik, object, Podglad]:
    return replace(_operacja_pojedyncza(), wykonaj=wykonaj_fn, odczytaj_wynik=odczytaj)


def _liczba_wpisow(config: Path) -> int:
    conn = otworz(baza_firmy(config), tylko_odczyt=True)
    try:
        return len(wpisy_polecenia(conn, ID))
    finally:
        conn.close()


def _stan_wiersza(config: Path) -> str:
    stan = _zapytaj(config, "SELECT stan FROM wykonanie_operacji")[0][0]
    assert isinstance(stan, str)
    return stan


def _zabij_w_trakcie(sr: Srodowisko, z: Zlecenie[Faktura, Wynik, object, Podglad]) -> None:
    assert ATRAPA.dojscie is not None
    proces = multiprocessing.get_context("fork").Process(target=wykonaj, args=(sr, z))
    proces.start()
    try:
        for _ in range(400):
            if ATRAPA.dojscie.exists():
                break
            time.sleep(0.05)
        else:
            pytest.fail("Proces potomny nie doszedł do miejsca zabicia.")
    finally:
        proces.kill()
        proces.join()


@pytest.mark.parametrize(
    ("wykonaj_fn", "z_zamiarem", "oczekiwany", "kod"),
    [
        # Dziennik pusty: funkcja oddała wynik bez odpowiedzi usługi
        (_bez_zamiaru_wynik, False, StanWykonania.NIEPEWNE, None),
        # Dziennik ma wpisy: wynik, odmowa albo błąd po zamiarze daje niepewne
        (_z_zamiarem_wynik, True, StanWykonania.NIEPEWNE, None),
        (_z_zamiarem_odmowa, True, StanWykonania.NIEPEWNE, None),
        (_z_zamiarem_blad, True, StanWykonania.NIEPEWNE, None),
        # Dziennik pusty: odmowa i błąd zamykają wiersz bez zamiaru
        (_bez_zamiaru_odmowa, False, StanWykonania.ODMOWA, "test.odrzucone_przed_zamiarem"),
        (_bez_zamiaru_blad, False, StanWykonania.BLAD, None),
    ],
)
def test_siec_z_potwierdzeniem_bez_odpowiedzi_uslugi(
    sr: Srodowisko,
    config: Path,
    wykonaj_fn: Callable[[Kontekst, Faktura], Wynik],
    z_zamiarem: bool,
    oczekiwany: StanWykonania,
    kod: str | None,
) -> None:
    op = _operacja_scenariusza(wykonaj_fn)
    ATRAPA.zrodlo[1] = Decimal("2507.00")
    p = przygotuj(sr, config, WYKONAWCA, op, Faktura(numer=1))
    wynik = wykonaj(sr, _zlec(op, Faktura(numer=1), config, p.skrot))
    assert wynik.stan is oczekiwany
    assert wynik.wynik is None
    assert (wynik.odmowa.kod if wynik.odmowa is not None else None) == kod
    assert _liczba_wpisow(config) == (1 if z_zamiarem else 0)
    assert _liczba_wierszy(config) == 1
    assert ATRAPA.wyslane == []


def test_odczyt_zglasza_odmowe_daje_odmowe_bez_wyniku_i_ponowienie(sr: Srodowisko, config: Path) -> None:
    op = _operacja_scenariusza(_bez_zamiaru_wynik, _odczytaj_odmowe)
    ATRAPA.zrodlo[1] = Decimal("2507.00")
    p = przygotuj(sr, config, WYKONAWCA, op, Faktura(numer=1))
    wynik = wykonaj(sr, _zlec(op, Faktura(numer=1), config, p.skrot))
    assert wynik.stan is StanWykonania.ODMOWA
    assert wynik.wynik is None
    assert wynik.odmowa is not None and wynik.odmowa.kod == "bramka.nie_dotarlo"
    # Próba na pewno nie dotarła, więc ponowienie idzie z nowym id
    ponowienie = wykonaj(
        sr,
        Zlecenie(
            config=config,
            wykonawca=WYKONAWCA,
            op=_operacja_pojedyncza(),
            dane=Faktura(numer=1),
            id_polecenia=ID_PONOWIENIA,
            skrot=p.skrot,
        ),
    )
    assert ponowienie.stan is StanWykonania.WYKONANE
    assert ATRAPA.wyslane == [1]


@pytest.mark.skipif(sys.platform == "win32", reason="Proces potomny z fork działa tylko na Linuksie.")
def test_proces_zniknal_przed_zamiarem_zostawia_wiersz_i_pozwala_ponowic(
    sr: Srodowisko, config: Path, tmp_path: Path
) -> None:
    ATRAPA.dojscie = tmp_path / "dojscie"
    op = _operacja_scenariusza(_czekaj_bez_zamiaru)
    ATRAPA.zrodlo[1] = Decimal("2507.00")
    p = przygotuj(sr, config, WYKONAWCA, op, Faktura(numer=1))
    _zabij_w_trakcie(sr, _zlec(op, Faktura(numer=1), config, p.skrot))

    # Zniknięcie przed zamiarem nie zostawia wpisu, a wiersz zostaje taki, jaki był
    assert _stan_wiersza(config) == "w_toku"
    assert _liczba_wpisow(config) == 0
    ponowienie = wykonaj(sr, _zlec(_operacja_pojedyncza(), Faktura(numer=1), config, p.skrot))
    assert ponowienie.stan is StanWykonania.WYKONANE
    assert ATRAPA.wyslane == [1]


@pytest.mark.skipif(sys.platform == "win32", reason="Proces potomny z fork działa tylko na Linuksie.")
def test_proces_zniknal_po_zamiarze_daje_niepewne_bez_wysylki(sr: Srodowisko, config: Path, tmp_path: Path) -> None:
    ATRAPA.dojscie = tmp_path / "dojscie"
    op = _operacja_scenariusza(_czekaj_z_zamiarem)
    ATRAPA.zrodlo[1] = Decimal("2507.00")
    p = przygotuj(sr, config, WYKONAWCA, op, Faktura(numer=1))
    _zabij_w_trakcie(sr, _zlec(op, Faktura(numer=1), config, p.skrot))

    # Zamiar jest w dzienniku, więc nie wiadomo, czy dotarło, a drugiej wysyłki nie ma
    assert _stan_wiersza(config) == "w_toku"
    wynik = wykonaj(sr, _zlec(_operacja_pojedyncza(), Faktura(numer=1), config, p.skrot))
    assert wynik.stan is StanWykonania.NIEPEWNE
    assert _liczba_wpisow(config) == 1
    assert ATRAPA.wyslane == []


def _ponowienie_nowym_id(
    op: Operacja[Faktura, Wynik, object, Podglad], config: Path, skrot: str
) -> Zlecenie[Faktura, Wynik, object, Podglad]:
    return Zlecenie(config=config, wykonawca=WYKONAWCA, op=op, dane=Faktura(numer=1), id_polecenia=ID_PONOWIENIA, skrot=skrot)


@pytest.mark.skipif(sys.platform == "win32", reason="Proces potomny z fork działa tylko na Linuksie.")
def test_zabicie_po_zamiarze_i_nowe_id_daje_wynik_nieznany(sr: Srodowisko, config: Path, tmp_path: Path) -> None:
    ATRAPA.dojscie = tmp_path / "dojscie"
    op = _operacja_scenariusza(_czekaj_z_zamiarem)
    ATRAPA.zrodlo[1] = Decimal("2507.00")
    p = przygotuj(sr, config, WYKONAWCA, op, Faktura(numer=1))
    _zabij_w_trakcie(sr, _zlec(op, Faktura(numer=1), config, p.skrot))

    # Zamiar jest w dzienniku, a odpowiedzi usługi nie ma, więc nowe id nie wysyła drugi raz
    ponowienie = wykonaj(sr, _ponowienie_nowym_id(_operacja_pojedyncza(), config, p.skrot))
    assert ponowienie.odmowa is not None and ponowienie.odmowa.kod == "operacje.wynik_nieznany"
    assert ATRAPA.wyslane == []


@pytest.mark.skipif(sys.platform == "win32", reason="Proces potomny z fork działa tylko na Linuksie.")
def test_zabicie_po_zamiarze_z_potwierdzonym_odczytem_i_nowe_id_daje_juz_wyslane(
    sr: Srodowisko, config: Path, tmp_path: Path
) -> None:
    ATRAPA.dojscie = tmp_path / "dojscie"
    op = _operacja_scenariusza(_czekaj_z_zamiarem)
    ATRAPA.zrodlo[1] = Decimal("2507.00")
    p = przygotuj(sr, config, WYKONAWCA, op, Faktura(numer=1))
    _zabij_w_trakcie(sr, _zlec(op, Faktura(numer=1), config, p.skrot))

    # Odczyt potwierdza przyjęcie, więc nowe id nie wysyła drugi raz i dostaje kod już wysłane, nie wynik nieznany
    ATRAPA.odpowiedz_serwisu[ID] = "przyjeta"
    ponowienie = wykonaj(sr, _ponowienie_nowym_id(_operacja_pojedyncza(), config, p.skrot))
    assert ponowienie.stan is StanWykonania.ODMOWA
    assert ponowienie.odmowa is not None and ponowienie.odmowa.kod == "operacje.juz_wyslane"
    assert ATRAPA.wyslane == []


@pytest.mark.skipif(sys.platform == "win32", reason="Proces potomny z fork działa tylko na Linuksie.")
def test_wiersz_bez_wpisow_nie_blokuje_nowego_id(sr: Srodowisko, config: Path, tmp_path: Path) -> None:
    ATRAPA.dojscie = tmp_path / "dojscie"
    op = _operacja_scenariusza(_czekaj_bez_zamiaru)
    ATRAPA.zrodlo[1] = Decimal("2507.00")
    p = przygotuj(sr, config, WYKONAWCA, op, Faktura(numer=1))
    _zabij_w_trakcie(sr, _zlec(op, Faktura(numer=1), config, p.skrot))

    # Bez wpisu w dzienniku zniknięcie przed zamiarem nic nie wysłało, więc nowe id wysyła
    assert _liczba_wpisow(config) == 0
    ponowienie = wykonaj(sr, _ponowienie_nowym_id(_operacja_pojedyncza(), config, p.skrot))
    assert ponowienie.stan is StanWykonania.WYKONANE
    assert ATRAPA.wyslane == [1]


def test_po_wykonanej_wysylce_nowe_id_z_tymi_samymi_danymi_daje_juz_wyslane(sr: Srodowisko, config: Path) -> None:
    # Wiersz wykonane dotarł do usługi, więc nowe id nie wysyła dokumentu drugi raz
    op = _operacja_pojedyncza()
    ATRAPA.zrodlo[1] = Decimal("2507.00")
    p = przygotuj(sr, config, WYKONAWCA, op, Faktura(numer=1))
    pierwsza = wykonaj(sr, _zlec(op, Faktura(numer=1), config, p.skrot))
    assert pierwsza.stan is StanWykonania.WYKONANE

    ponowienie = wykonaj(sr, _ponowienie_nowym_id(op, config, p.skrot))
    assert ponowienie.stan is StanWykonania.ODMOWA
    assert ponowienie.odmowa is not None and ponowienie.odmowa.kod == "operacje.juz_wyslane"
    assert ATRAPA.wyslane == [1]
    assert _liczba_wierszy(config) == 1


def test_po_odrzuconej_wysylce_nowe_id_przechodzi(sr: Srodowisko, config: Path) -> None:
    # Odrzucenie nie zostawia skutku w usłudze, więc nowe id z tymi samymi danymi wysyła ponownie
    op = _operacja_pojedyncza()
    ATRAPA.zrodlo[1] = Decimal("2507.00")
    ATRAPA.odpowiedzi[1] = "odrzucona"
    p = przygotuj(sr, config, WYKONAWCA, op, Faktura(numer=1))
    pierwsza = wykonaj(sr, _zlec(op, Faktura(numer=1), config, p.skrot))
    assert pierwsza.stan is StanWykonania.ODMOWA
    assert pierwsza.odmowa is not None and pierwsza.odmowa.kod == "bramka.odrzucona"

    ATRAPA.odpowiedzi[1] = "przyjeta"
    ponowienie = wykonaj(sr, _ponowienie_nowym_id(op, config, p.skrot))
    assert ponowienie.stan is StanWykonania.WYKONANE
    assert ATRAPA.wyslane == [1, 1]


def test_blad_przed_wysylka_nie_blokuje_nowego_id(sr: Srodowisko, config: Path) -> None:
    # Błąd przed wysyłką zamyka wiersz bez skutku, więc nowe id z tymi samymi danymi wysyła
    op = _operacja_scenariusza(_bez_zamiaru_blad)
    ATRAPA.zrodlo[1] = Decimal("2507.00")
    p = przygotuj(sr, config, WYKONAWCA, op, Faktura(numer=1))
    pierwsza = wykonaj(sr, _zlec(op, Faktura(numer=1), config, p.skrot))
    assert pierwsza.stan is StanWykonania.BLAD

    ponowienie = wykonaj(sr, _ponowienie_nowym_id(_operacja_pojedyncza(), config, p.skrot))
    assert ponowienie.stan is StanWykonania.WYKONANE
    assert ATRAPA.wyslane == [1]


def test_po_wykonanej_wysylce_inne_dane_przechodza(sr: Srodowisko, config: Path) -> None:
    # Blokada dotyczy tych samych danych, więc inny dokument idzie do usługi
    op = _operacja_pojedyncza()
    ATRAPA.zrodlo.update({1: Decimal("2507.00"), 2: Decimal("2737.00")})
    p1 = przygotuj(sr, config, WYKONAWCA, op, Faktura(numer=1))
    p2 = przygotuj(sr, config, WYKONAWCA, op, Faktura(numer=2))
    pierwsza = wykonaj(sr, _zlec(op, Faktura(numer=1), config, p1.skrot))
    assert pierwsza.stan is StanWykonania.WYKONANE

    drugi = wykonaj(
        sr,
        Zlecenie(
            config=config,
            wykonawca=WYKONAWCA,
            op=op,
            dane=Faktura(numer=2),
            id_polecenia=ID_PONOWIENIA,
            skrot=p2.skrot,
        ),
    )
    assert drugi.stan is StanWykonania.WYKONANE
    assert ATRAPA.wyslane == [1, 2]


def test_po_wykonanej_wysylce_to_samo_id_oddaje_zapisany_wynik(sr: Srodowisko, config: Path) -> None:
    op = _operacja_pojedyncza()
    ATRAPA.zrodlo[1] = Decimal("2507.00")
    p = przygotuj(sr, config, WYKONAWCA, op, Faktura(numer=1))
    pierwsza = wykonaj(sr, _zlec(op, Faktura(numer=1), config, p.skrot))
    powtorka = wykonaj(sr, _zlec(op, Faktura(numer=1), config, p.skrot))
    assert powtorka.stan is StanWykonania.WYKONANE
    assert powtorka.powtorka is True
    assert powtorka.wynik == pierwsza.wynik
    assert ATRAPA.wyslane == [1]


def test_zapis_z_tymi_samymi_danymi_nowe_id_wykonuje_sie(sr: Srodowisko, config: Path) -> None:
    # Blokada dotyczy tylko wysyłek, zwykły zapis z tymi samymi danymi idzie za każdym razem
    op = _operacja_wgrania()
    plik = Wgranie(plik=Plik(nazwa="faktura.pdf", typ_mime="application/pdf", tresc=b"A"))
    p = przygotuj(sr, config, WYKONAWCA, op, plik)
    pierwsza = wykonaj(
        sr, Zlecenie(config=config, wykonawca=WYKONAWCA, op=op, dane=plik, id_polecenia=ID, skrot=p.skrot)
    )
    drugi = wykonaj(
        sr, Zlecenie(config=config, wykonawca=WYKONAWCA, op=op, dane=plik, id_polecenia=ID_PONOWIENIA, skrot=p.skrot)
    )
    assert pierwsza.stan is StanWykonania.WYKONANE
    assert drugi.stan is StanWykonania.WYKONANE
    assert _liczba_wierszy(config) == 2


def test_podglad_pliku_dostaje_bajty_pliku(sr: Srodowisko, config: Path) -> None:
    widziane: list[bytes] = []

    def podglad(k: Kontekst, dane: Wgranie) -> PodgladPliku:
        widziane.append(dane.plik.tresc)
        return PodgladPliku(nazwa=dane.plik.nazwa)

    op = replace(
        _operacja_wgrania(),
        potwierdzenie=KrokPotwierdzenia(podglad=podglad, pytanie=lambda p: "Zapisać?", dane=(), przycisk="Zapisz"),
    )
    plik = Wgranie(plik=Plik(nazwa="faktura.pdf", typ_mime="application/pdf", tresc=b"A"))

    p = przygotuj(sr, config, WYKONAWCA, op, plik)

    assert p.podglad == PodgladPliku(nazwa="faktura.pdf")
    assert widziane and set(widziane) == {b"A"}


def test_podglad_poufnego_pola_dostaje_none(sr: Srodowisko, config: Path) -> None:
    widziane: list[Decimal | None] = []

    def podglad(k: Kontekst, dane: FakturaPoufna) -> Podglad:
        widziane.append(dane.kwota)
        return Podglad(numer=dane.numer, kwota=Decimal("0.00"))

    op = replace(
        _operacja_poufna(),
        potwierdzenie=KrokPotwierdzenia(podglad=podglad, pytanie=lambda p: "Wysłać?", dane=(), przycisk="Wyślij"),
    )

    przygotuj(sr, config, WYKONAWCA, op, FakturaPoufna(numer=1, kwota=Decimal("123456.78")))

    assert widziane and all(kwota is None for kwota in widziane)


def _operacja_zapisu_poufnego() -> Operacja[FakturaPoufna, Wynik, object, Podglad]:
    return Operacja(
        klucz="test.zapis_poufny",
        nazwa="Zapis z polem poufnym",
        opis="Zapisuje kwotę poufną bez potwierdzenia.",
        skutek=Skutek.ZAPIS,
        polecenie=FakturaPoufna,
        wykonaj=lambda k, d: Wynik(tekst="zapisano"),
        pola=(PoleWejscia("numer", "Numer"), PoleWejscia("kwota", "Kwota", poufne=True)),
        wynik=WynikKarta(zdanie=lambda w: w.tekst),
        cofniecie="Cofnięcie testowe.",
    )


def test_zapis_z_polem_poufnym_nie_idzie_do_kolejki(sr: Srodowisko, config: Path) -> None:
    # Kolejka nie niesie wartości poufnej, więc zlecenie takiego zapisu to błąd programu
    with pytest.raises(ValueError, match="nie idzie do kolejki"):
        zlec(
            sr,
            Zlecenie(
                config=config,
                wykonawca=WYKONAWCA,
                op=_operacja_zapisu_poufnego(),
                dane=FakturaPoufna(numer=1, kwota=Decimal("1.00")),
                id_polecenia=ID,
            ),
        )
    assert _liczba_wierszy(config) == 0


def test_operacja_tylko_lokalnie_nie_idzie_do_kolejki(sr: Srodowisko, config: Path) -> None:
    # Operacja tylko lokalnie nie wykonuje się w tle, więc kolejka ją odrzuca zanim powstanie wiersz
    op = replace(_operacja_pojedyncza(), tylko_lokalnie=True)
    with pytest.raises(ValueError, match="nie idzie do kolejki"):
        zlec(
            sr,
            Zlecenie(config=config, wykonawca=WYKONAWCA, op=op, dane=Faktura(numer=1), id_polecenia=ID, skrot="a" * 16),
        )
    assert _liczba_wierszy(config) == 0


def test_podglad_w_kolejce_nie_siega_sieci(sr: Srodowisko, config: Path) -> None:
    # Podgląd zlecenia idzie z portami zabronionymi jak przy `przygotuj`, więc użycie sieci w podglądzie to błąd programu
    with pytest.raises(ValueError):
        zlec(
            sr,
            Zlecenie(
                config=config,
                wykonawca=WYKONAWCA,
                op=_operacja_podglad_siec(),
                dane=Faktura(numer=1),
                id_polecenia=ID,
                skrot="a" * 16,
            ),
        )
    assert _liczba_wierszy(config) == 0


_ZAPIS_ODMAWIA_RAZ = [True]


def _zapis_odmawia_raz(k: Kontekst, dane: FakturaPoufna) -> Wynik:
    # Pierwsze wykonanie odmawia przed skutkiem, więc wiersz zostaje w stanie odmowa bez wpisów w dzienniku
    if _ZAPIS_ODMAWIA_RAZ[0]:
        _ZAPIS_ODMAWIA_RAZ[0] = False
        raise Odmowa(kod="test.odmowa_przed_skutkiem", komunikat="Nie.", co_dalej="Popraw dane.")
    return Wynik(tekst="zapisano")


def test_powtorka_z_polem_poufnym_przy_innych_danych_to_inne_dane(sr: Srodowisko, config: Path) -> None:
    op = replace(_operacja_zapisu_poufnego(), wykonaj=_zapis_odmawia_raz)
    _ZAPIS_ODMAWIA_RAZ[0] = True
    pierwsza = wykonaj(sr, Zlecenie(config=config, wykonawca=WYKONAWCA, op=op, dane=FakturaPoufna(numer=1, kwota=Decimal("4321.09")), id_polecenia=ID))
    assert pierwsza.stan is StanWykonania.ODMOWA
    skrot_przed = _zapytaj(config, "SELECT skrot_danych FROM wykonanie_operacji")

    # Inne dane jawne przy tym samym id: odmowa bez wykonania, a wiersz zostaje taki sam
    inne = wykonaj(sr, Zlecenie(config=config, wykonawca=WYKONAWCA, op=op, dane=FakturaPoufna(numer=2, kwota=Decimal("4321.09")), id_polecenia=ID))
    assert inne.stan is StanWykonania.ODMOWA
    assert inne.odmowa is not None and inne.odmowa.kod == "operacje.inne_dane"
    assert _zapytaj(config, "SELECT stan FROM wykonanie_operacji") == [("odmowa",)]
    assert _zapytaj(config, "SELECT skrot_danych FROM wykonanie_operacji") == skrot_przed

    # Ta sama dana jawna, inna kwota poufna: skrót jej nie zawiera, więc ponowienie wolno i wykonuje się
    ponowienie = wykonaj(sr, Zlecenie(config=config, wykonawca=WYKONAWCA, op=op, dane=FakturaPoufna(numer=1, kwota=Decimal("8765.43")), id_polecenia=ID))
    assert ponowienie.stan is StanWykonania.WYKONANE
    assert _zapytaj(config, "SELECT skrot_danych FROM wykonanie_operacji") == skrot_przed

    # Żadna z wartości poufnych nie trafiła do bajtów bazy ani do -wal
    bajty = _bajty_bazy(config)
    assert b"4321.09" not in bajty
    assert b"8765.43" not in bajty


def test_podglad_zlecenia_idzie_na_odczycie_przed_zapisem(
    sr: Srodowisko, config: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    op = _operacja_pojedyncza()
    ATRAPA.zrodlo[1] = Decimal("2507.00")
    p = przygotuj(sr, config, WYKONAWCA, op, Faktura(numer=1))

    tryby: list[bool] = []
    oryginalna = wykonanie_modul.sesja

    @contextmanager
    def sesja_sledzona(
        sr_: Srodowisko,
        config_: Path,
        wykonawca: object,
        *,
        tylko_odczyt: bool,
        id_polecenia: str | None = None,
        potwierdzony_podglad: str | None = None,
    ) -> Iterator[Kontekst]:
        tryby.append(tylko_odczyt)
        with oryginalna(
            sr_, config_, wykonawca, tylko_odczyt=tylko_odczyt, id_polecenia=id_polecenia, potwierdzony_podglad=potwierdzony_podglad
        ) as k:
            yield k

    monkeypatch.setattr(wykonanie_modul, "sesja", sesja_sledzona)
    wynik = zlec(sr, _zlec(op, Faktura(numer=1), config, p.skrot))

    # Podgląd na połączeniu tylko do odczytu, dopiero potem transakcja zapisu
    assert wynik.stan is StanWykonania.ZLECONE
    assert tryby == [True, False]
    assert _zapytaj(config, "SELECT skrot_podgladu, stan FROM wykonanie_operacji") == [(p.skrot, "zlecone")]


def test_siec_z_polem_poufnym_zlec_to_blad_programu(sr: Srodowisko, config: Path) -> None:
    op = _operacja_poufna()
    ATRAPA.zrodlo[1] = Decimal("123456.78")
    p = przygotuj(sr, config, WYKONAWCA, op, FakturaPoufna(numer=1, kwota=None))

    with pytest.raises(ValueError):
        zlec(
            sr,
            Zlecenie(
                config=config,
                wykonawca=WYKONAWCA,
                op=op,
                dane=FakturaPoufna(numer=1, kwota=Decimal("123456.78")),
                id_polecenia=ID,
                skrot=p.skrot,
            ),
        )
    assert _liczba_wierszy(config) == 0


def test_trzy_faktury_pln_pln_eur_sumuja_sie_osobno_przed_lista(sr: Srodowisko, config: Path) -> None:
    op = _operacja_walutowa()
    dokumenty = (Faktura(numer=1), Faktura(numer=2), Faktura(numer=3))
    ATRAPA.zrodlo.update({1: Decimal("100.00"), 2: Decimal("250.50"), 3: Decimal("80.00")})
    ATRAPA.waluty.update({1: "PLN", 2: "PLN", 3: "EUR"})
    grupa = przygotuj_wiele(sr, config, WYKONAWCA, op, dokumenty)
    # Zdania wracają osobno, a lista dokumentów idzie w polu `dokumenty`, więc zdania stoją przed nią
    assert grupa.zdania == ("Faktury w PLN: 2, suma 350.50 PLN.", "Faktury w EUR: 1, suma 80.00 EUR.")
    assert not any("430" in zdanie for zdanie in grupa.zdania)
    assert ATRAPA.podsumowania == [(1, 2, 3)]
    assert len(grupa.dokumenty) == 3


def test_skrot_podgladu_ma_16_znakow_i_zmienia_sie_z_podgladem() -> None:
    assert len(skrot_podgladu(Podglad(numer=1, kwota=Decimal("2507.00")))) == 16
    assert skrot_podgladu(Podglad(numer=1, kwota=Decimal("2507.00"))) != skrot_podgladu(
        Podglad(numer=1, kwota=Decimal("2737.00"))
    )


def test_siec_bez_zamiaru_wynik_bez_odczytu_pisze_blad_do_logu(
    sr: Srodowisko, config: Path, caplog: pytest.LogCaptureFixture
) -> None:
    # Tabela SIEC z potwierdzeniem: odczytaj_wynik = None, dziennik pusty, funkcja oddała wynik -> niepewne i błąd w logu
    op = _operacja_scenariusza(_bez_zamiaru_wynik)
    ATRAPA.zrodlo[1] = Decimal("2507.00")
    p = przygotuj(sr, config, WYKONAWCA, op, Faktura(numer=1))
    with caplog.at_level(logging.ERROR, logger="eliczydlo.operacje.wykonanie"):
        wynik = wykonaj(sr, _zlec(op, Faktura(numer=1), config, p.skrot))
    assert wynik.stan is StanWykonania.NIEPEWNE
    assert any("ma zamiar w dzienniku" in r.getMessage() for r in caplog.records)


def test_siec_bez_zamiaru_odmowa_bez_odczytu_pozwala_ponowic(sr: Srodowisko, config: Path) -> None:
    # Tabela SIEC z potwierdzeniem: odczytaj_wynik = None, dziennik pusty, Odmowa -> odmowa, wolno ponowić z nowym id
    op = _operacja_scenariusza(_bez_zamiaru_odmowa)
    ATRAPA.zrodlo[1] = Decimal("2507.00")
    p = przygotuj(sr, config, WYKONAWCA, op, Faktura(numer=1))
    wynik = wykonaj(sr, _zlec(op, Faktura(numer=1), config, p.skrot))
    assert wynik.stan is StanWykonania.ODMOWA
    assert wynik.odmowa is not None and wynik.odmowa.kod == "test.odrzucone_przed_zamiarem"
    ponowienie = wykonaj(
        sr,
        Zlecenie(
            config=config,
            wykonawca=WYKONAWCA,
            op=_operacja_pojedyncza(),
            dane=Faktura(numer=1),
            id_polecenia=ID_PONOWIENIA,
            skrot=p.skrot,
        ),
    )
    assert ponowienie.stan is StanWykonania.WYKONANE
