"""Jeden test wszystkich wejść i kontrola ekranów.

Każdy przykład operacji idzie przez CLI, stronę, zdalnie i, dla operacji SIEC, przez zadanie w tle. Wszystkie wejścia
zaczynają od tej samej kopii firmy po przygotowaniu przykładu. Wynik, kod i pole odmowy zdalnie muszą być takie jak
w konsoli, a odczyt na stronie musi pokazywać wartość z oczekiwanego wyniku. Zmiany w tabelach muszą być takie same.
Różnić się mogą tylko pola `wejscie`, `osoba` i `zrodlo`.
"""

from __future__ import annotations

import dataclasses
import hashlib
import html
from collections.abc import Callable
import importlib
import io
import json
import shutil
import sys
import threading
import types
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import cast
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from eliczydlo.moduly import spis
from eliczydlo.moduly.rdzen import operacje as rdzen_operacje
from eliczydlo.przepisy import zbior
from eliczydlo.przeniesienie import operacje as przeniesienie_operacje
from eliczydlo.moduly.rdzen.dane import OpodatkowanieNowejFirmy, ZalozFirme
from eliczydlo.moduly.rdzen.usluga import firma_zaloz
from eliczydlo.operacje import cli, zdalne
from eliczydlo.operacje.deklaracja import Operacja, Skutek, WynikKarta, WynikLista, WynikPlik, Zakres
from eliczydlo.operacje.rejestr import REJESTR as REJESTR_PROGRAMU
from eliczydlo.operacje.rejestr import Rejestr
from eliczydlo.operacje.srodowisko import Srodowisko, baza_firmy, sesja
from eliczydlo.operacje.wejscie_danych import z_tekstow
from eliczydlo.operacje.wykonanie import Zlecenie, ZlecenieGrupy, przygotuj, przygotuj_wiele, zlec, zlec_wiele
from eliczydlo.operacje.zadania import wykonuj_zadania
from eliczydlo.operacje.zdalny_klient import ZadanieZdalne, koduj_zadanie
from eliczydlo.silnik import potwierdzenie
from eliczydlo.silnik.baza import otworz
from eliczydlo.silnik.firma import Forma, StatusVat
from eliczydlo.silnik.kodek import do_json
from eliczydlo.silnik.kontekst import Kontekst, KontekstProgramu, Wejscie, Wykonawca
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.pliki import Plik
from eliczydlo.silnik.porty import Porty
from eliczydlo.silnik.zegar import Zegar
from eliczydlo.stan_firmy import sciezka_starej, sciezka_znacznika
from eliczydlo.strona.aplikacja import utworz
from eliczydlo.strona.ekrany import EKRANY, Ekran
from eliczydlo.strona.ekrany.firma_dane import EKRAN_FIRMA_DANE
from eliczydlo.strona.ekrany.o_programie import EKRAN as EKRAN_O_PROGRAMIE
from eliczydlo.strona.ekrany.wspolnicy import EKRAN_OSOBY, EKRAN_WSPOLNICY
from eliczydlo.strona.ekrany.wspolnik_wystapil import EKRAN as EKRAN_WSPOLNIK_WYSTAPIL
from eliczydlo.strona.firmy import srodowisko_strony
from eliczydlo.silnik.rejestr_firm import WpisFirmy, dopisz_firme
from eliczydlo.strona.operacje import _tekst_komorki, podlacz_operacje
from eliczydlo.strona.menu import adres_operacji, sprawdz_ekrany
from eliczydlo.strona.straze import Tozsamosc, nazwa_ciastka
from eliczydlo.strona.ustawienia import Tryb, UstawieniaStrony
from tests.atrapy.gotowosc import podmien_gotowe
from tests.atrapy.porty import AtrapaKopiiZdalnej
from tests.moduly.bank.przyklady_operacji import PRZYKLADY as PRZYKLADY_BANK
from tests.moduly.cit.przyklady_operacji import PRZYKLADY as PRZYKLADY_CIT
from tests.moduly.doradca.przyklady_operacji import PRZYKLADY as PRZYKLADY_DORADCA
from tests.moduly.faktury.przyklady_operacji import PRZYKLADY as PRZYKLADY_FAKTURY
from tests.moduly.ksiegi.przyklady_operacji import PRZYKLADY as PRZYKLADY_KSIEGI
from tests.moduly.ordynacja.przyklady_operacji import PRZYKLADY as PRZYKLADY_ORDYNACJA
from tests.moduly.pit.przyklady_operacji import PRZYKLADY as PRZYKLADY_PIT
from tests.moduly.rdzen.przyklady_operacji import PRZYKLADY as PRZYKLADY_RDZENU
from tests.moduly.pcc.przyklady_operacji import PRZYKLADY as PRZYKLADY_PCC
from tests.moduly.ryczalt.przyklady_operacji import PRZYKLADY as PRZYKLADY_RYCZALT
from tests.moduly.vat.przyklady_operacji import PRZYKLADY as PRZYKLADY_VAT
from tests.moduly.zus.przyklady_operacji import PRZYKLADY as PRZYKLADY_ZUS
from tests.przeniesienie.przyklady_operacji import PRZYKLADY as PRZYKLADY_PRZENIESIENIA
from tests.operacje import modul_probny
from tests.operacje.przyklad import PrzykladOperacji
from tests.silnik.przepisy_testowe import PrzepisyTestowe

ID = modul_probny.ID_PRZYKLADU
# Przygotowanie firmy zapisuje dziennik pod własnym identyfikatorem. Gdyby było pod ID wejścia, odmowa wejścia wyglądałaby jak zapisany skutek.
ID_PRZYGOTOWANIA = "fedcba9876543210fedcba9876543210"
CHWILA = datetime(2026, 12, 31, 23, 30, tzinfo=ZoneInfo("Europe/Warsaw"))
NIP = "1234563218"
WYKONAWCA = Wykonawca(osoba="Test", wejscie=Wejscie.CLI)
ORIGIN = "http://127.0.0.1:43127"
CSRF = "csrf-wejscia"
KLUCZ_SESJI = "klucz-sesji-wejscia"
# Pola, które wolno się różnić między wejściami
WOLNE_POLA = frozenset({"osoba", "wejscie", "zrodlo"})
WSZYSTKIE_WEJSCIA = ("CLI", "STRONA", "ZDALNIE", "ZADANIE")

@dataclass(frozen=True, slots=True)
class Zestaw:
    """Rejestr i przykłady jednego modułu wraz ze schematem firmy, na którym te przykłady działają."""

    rejestr: Rejestr
    # None: firma z migracjami programu, bez dodatkowego schematu testowego
    schemat: str | None
    przyklady: tuple[PrzykladOperacji, ...]
    # Ekrany strony dla tego rejestru; rejestr bez własnych ekranów zostaje przy pustej krotce
    ekrany: tuple[Ekran, ...] = ()


ZESTAW_PROBNY = Zestaw(
    rejestr=modul_probny.REJESTR,
    schemat=modul_probny.SCHEMAT,
    przyklady=modul_probny.PRZYKLADY,
    ekrany=modul_probny.EKRANY,
)
# Ekrany rdzenia z programu; każdy ma operację tylko z rdzenia, więc mieszczą się w tym rejestrze
EKRANY_RDZENU: tuple[Ekran, ...] = (
    EKRAN_FIRMA_DANE,
    EKRAN_OSOBY,
    EKRAN_WSPOLNICY,
    EKRAN_WSPOLNIK_WYSTAPIL,
    EKRAN_O_PROGRAMIE,
)
ZESTAW_RDZENU = Zestaw(
    rejestr=Rejestr(moduly=(rdzen_operacje,)),
    schemat=None,
    przyklady=PRZYKLADY_RDZENU,
    ekrany=EKRANY_RDZENU,
)
ZESTAW_PRZENIESIENIA = Zestaw(
    rejestr=Rejestr(moduly=(przeniesienie_operacje,)),
    schemat=None,
    przyklady=PRZYKLADY_PRZENIESIENIA,
)
# Rejestr programu: przykłady wszystkich modułów, które do niego należą
ZESTAW_PROGRAMU = Zestaw(
    rejestr=REJESTR_PROGRAMU,
    schemat=None,
    przyklady=(
        PRZYKLADY_RDZENU
        + PRZYKLADY_PRZENIESIENIA
        + PRZYKLADY_PCC
        + PRZYKLADY_CIT
        + PRZYKLADY_PIT
        + PRZYKLADY_VAT
        + PRZYKLADY_RYCZALT
        + PRZYKLADY_ORDYNACJA
        + PRZYKLADY_KSIEGI
        + PRZYKLADY_FAKTURY
        + PRZYKLADY_ZUS
        + PRZYKLADY_BANK
        + PRZYKLADY_DORADCA
    ),
    ekrany=EKRANY,
)

PRZYKLADY = modul_probny.PRZYKLADY


@pytest.fixture(autouse=True)
def gotowe_moduly(monkeypatch: pytest.MonkeyPatch) -> None:
    # Każde wejście zakłada firmę usługą, a produkcyjna lista GOTOWE jest pusta, więc bez kompletu firmy nie powstaje
    podmien_gotowe(monkeypatch)


@dataclass(frozen=True, slots=True)
class SkutekWejscia:
    stan: str
    kod: str | None
    wynik: object
    tabele: dict[str, tuple[dict[str, object], ...]]
    # Pole odmowy z koperty; strona nie ma koperty, więc zostaje puste
    pole: str | None = None
    # Odpowiedź strony: kod HTTP i treść, w której szuka się tekstu odczytu
    status: int | None = None
    html_strony: str | None = None


def _identyfikatory(przyklady: tuple[PrzykladOperacji, ...]) -> list[str]:
    return [f"{przyklad.klucz}-{i}" for i, przyklad in enumerate(przyklady)]


def _porty(przyklad: PrzykladOperacji) -> Porty:
    if przyklad.porty is not None:
        return przyklad.porty()
    return modul_probny.porty_domyslne()


def _srodowisko(przyklad: PrzykladOperacji, katalog: Path, rejestr: Rejestr) -> Srodowisko:
    return Srodowisko(
        rejestr=rejestr,
        zegar=Zegar(staly=CHWILA),
        porty=lambda _config: _porty(przyklad),
        nowe_id=lambda: ID,
        katalog_danych=katalog,
        baza=baza_firmy,
    )


def _zaloz_firme(dom: Path, schemat: str | None) -> Path:
    kontekst = KontekstProgramu(
        katalog_danych=dom.parent,
        config=None,
        zegar=Zegar(staly=CHWILA),
        przepisy=PrzepisyTestowe(),
        wykonawca=WYKONAWCA,
        # Zakładanie zapisuje wiersz pod swoim id, więc bez id nie zajmuje numeru, którego przykłady używają potem
        id_polecenia=None,
    )
    zalozona = firma_zaloz(
        kontekst,
        ZalozFirme(
            nip=NIP,
            nazwa="Firma przykładowa",
            forma=Forma.JDG,
            opodatkowanie=OpodatkowanieNowejFirmy.SKALA,
            vat=StatusVat.ZWOLNIONY,
            data_rozpoczecia=date(2026, 1, 1),
            katalog=str(dom),
        ),
    )
    config = Path(zalozona.config)
    if schemat is not None:
        conn = otworz(baza_firmy(config))
        try:
            conn.executescript(schemat)
            conn.commit()
        finally:
            conn.close()
    return config


# Operacje przeniesienia zaczynają w stanie „brak”: nie ma ani starej, ani nowej bazy
_BEZ_NOWEJ_BAZY = frozenset(op.klucz for op in przeniesienie_operacje.OPERACJE)


def _wzorzec(przyklad: PrzykladOperacji, zestaw: Zestaw, katalog: Path) -> Path:
    config = _zaloz_firme(katalog / "wzorzec" / "firma", zestaw.schemat)
    sr = _srodowisko(przyklad, katalog / "wzorzec", zestaw.rejestr)
    with sesja(sr, config, WYKONAWCA, tylko_odczyt=False, id_polecenia=ID_PRZYGOTOWANIA) as k:
        przyklad.przygotuj(k)
        k.conn.commit()
    if przyklad.klucz in _BEZ_NOWEJ_BAZY:
        _usun_nowa_baze(config)
    return config


def _usun_nowa_baze(config: Path) -> None:
    # Firma z nowego programu dostaje znacznik przełączenia już przy zakładaniu (firma_zaloz). Znacznik bez nowej bazy
    # to firma zagubiona, więc stan „brak” wymaga, żeby znacznik też zniknął.
    nowa = baza_firmy(config)
    znacznik = sciezka_znacznika(sciezka_starej(config))
    for plik in (nowa, nowa.with_name(nowa.name + "-wal"), nowa.with_name(nowa.name + "-shm"), znacznik):
        plik.unlink(missing_ok=True)


def _kopia(wzorzec: Path, katalog: Path, nazwa: str) -> Path:
    dom = katalog / nazwa
    shutil.copytree(wzorzec.parent, dom)
    return dom / wzorzec.name


def _tabele(config: Path) -> dict[str, tuple[dict[str, object], ...]]:
    # Bez configu albo bez nowej bazy nie ma tabel do porównania
    if not config.exists() or not baza_firmy(config).exists():
        return {}
    conn = otworz(baza_firmy(config), tylko_odczyt=True)
    try:
        nazwy = [str(w[0]) for w in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )]
        wynik: dict[str, tuple[dict[str, object], ...]] = {}
        for nazwa in nazwy:
            kolumny = [str(w[1]) for w in conn.execute(f"PRAGMA table_info({nazwa})")]
            wiersze = conn.execute(f"SELECT * FROM {nazwa}").fetchall()
            wynik[nazwa] = tuple(
                sorted(
                    (
                        {kolumna: w[i] for i, kolumna in enumerate(kolumny) if kolumna not in WOLNE_POLA}
                        for w in wiersze
                    ),
                    key=repr,
                )
            )
        return wynik
    finally:
        conn.close()


def _stan_wykonania(config: Path, id_polecenia: str) -> str:
    conn = otworz(baza_firmy(config), tylko_odczyt=True)
    try:
        # Wysyłka wielu dokumentów ma wiersz pod id dokumentu, a grupę pod id_grupy, więc szukam po obu
        wiersz = conn.execute(
            "SELECT stan FROM wykonanie_operacji WHERE id_polecenia = ? OR id_grupy = ?", (id_polecenia, id_polecenia)
        ).fetchone()
    finally:
        conn.close()
    if wiersz is None:
        raise AssertionError(f"Zadanie {id_polecenia} nie ma wiersza wykonania")
    return str(wiersz[0])


def _stan_strony(config: Path, status: int) -> str:
    # Bez configu albo bez nowej bazy nie ma wiersza wykonania, więc stan bierze się z kodu HTTP
    wiersz = None
    if config.is_file() and baza_firmy(config).exists():
        conn = otworz(baza_firmy(config), tylko_odczyt=True)
        try:
            wiersz = conn.execute(
                "SELECT stan FROM wykonanie_operacji WHERE id_polecenia = ? OR id_grupy = ?", (ID, ID)
            ).fetchone()
        finally:
            conn.close()
    if wiersz is not None:
        return str(wiersz[0])
    return "wykonane" if status in (200, 303) else "odmowa"


def _poufne(przyklad: PrzykladOperacji, rejestr: Rejestr) -> dict[str, str]:
    op = rejestr.operacja(przyklad.klucz)
    poufne = {pole.nazwa for pole in op.pola if pole.poufne}
    return {nazwa: wartosc for nazwa, wartosc in przyklad.teksty if nazwa in poufne}


def _teksty(przyklad: PrzykladOperacji, pomin: frozenset[str] = frozenset()) -> dict[str, str]:
    return {nazwa: wartosc for nazwa, wartosc in przyklad.teksty if nazwa not in pomin}


def _skrot(sr: Srodowisko, przyklad: PrzykladOperacji, config: Path) -> str | None:
    # Skrót podglądu liczy program, a odmowa z podglądu zostaje w przykładzie jako odmowa wejścia
    op = sr.rejestr.operacja(przyklad.klucz)
    if op.potwierdzenie is None:
        return None
    dane = z_tekstow(op, _teksty(przyklad), dict(przyklad.pliki))
    if isinstance(dane, tuple):
        return None
    try:
        if op.potwierdzenie.wiele is not None:
            # Skrót grupy liczy się z jednego dokumentu, tak jak w CLI i na stronie
            return przygotuj_wiele(sr, config, WYKONAWCA, op, (dane,)).skrot
        return przygotuj(sr, config, WYKONAWCA, op, dane).skrot
    except Odmowa:
        return None


def _dokument_z_koperty(koperta: dict[str, object]) -> dict[str, object]:
    # Operacja z wieloma dokumentami niesie wynik i odmowę w pierwszym dokumencie, a reszta koperty jest pusta
    dokumenty = koperta.get("dokumenty")
    if isinstance(dokumenty, list) and dokumenty:
        return cast("dict[str, object]", dokumenty[0])
    return koperta


def _odmowa_z_koperty(koperta: dict[str, object]) -> dict[str, object] | None:
    # Odmowa idzie listą, więc pusta lista to brak odmowy
    odmowy = _dokument_z_koperty(koperta).get("odmowa")
    if not isinstance(odmowy, list) or not odmowy:
        return None
    return cast("dict[str, object]", odmowy[0])


def _skutek_z_koperty(koperta: dict[str, object], tabele: dict[str, tuple[dict[str, object], ...]]) -> SkutekWejscia:
    odmowa = _odmowa_z_koperty(koperta)
    pole = None if odmowa is None else odmowa.get("pole")
    return SkutekWejscia(
        stan=str(koperta["stan"]),
        kod=None if odmowa is None else str(odmowa["kod"]),
        wynik=_wynik(_dokument_z_koperty(koperta)),
        tabele=tabele,
        pole=None if pole is None else str(pole),
    )


def _wynik(koperta: dict[str, object]) -> object:
    # Plik idzie do pliku, a w JSON zostają metadane, więc wynik pliku to jego pierwszy opis
    pliki = koperta.get("pliki")
    if isinstance(pliki, list) and pliki:
        return pliki[0]
    return koperta.get("wynik")


def _cli(
    przyklad: PrzykladOperacji,
    sr: Srodowisko,
    config: Path,
    katalog: Path,
    skrot: str | None,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> SkutekWejscia:
    modul, _, polecenie = przyklad.klucz.partition(".")
    # Pola poufne nie trafiają do pliku z danymi, tylko na wejście standardowe
    poufne = _poufne(przyklad, sr.rejestr)
    op = sr.rejestr.operacja(przyklad.klucz)
    # Wiele dokumentów idzie powtarzaną opcją, a nie przez --dane, jak w CLI
    pole_wiele = op.pola[0].nazwa if op.potwierdzenie is not None and op.potwierdzenie.wiele is not None else None
    jawne = {
        nazwa: wartosc
        for nazwa, wartosc in _teksty(przyklad).items()
        if nazwa not in poufne and nazwa != pole_wiele
    }
    dane = katalog / "dane-cli.json"
    dane.write_text(json.dumps(jawne, ensure_ascii=False), encoding="utf-8")
    argv = [modul, polecenie.replace("_", "-"), "--config", str(config), "--json", "--id-polecenia", ID]
    argv += ["--dane", str(dane)]
    if pole_wiele is not None:
        # Liczba dokumentów to przepisanie z podglądu grupy, więc przy jednym dokumencie jest "1"
        argv += [f"--{pole_wiele.replace('_', '-')}", dict(_teksty(przyklad))[pole_wiele], "--przepisz", "1"]
    for nazwa, plik in przyklad.pliki:
        sciezka = katalog / plik.nazwa
        sciezka.write_bytes(plik.tresc)
        argv += [f"--{nazwa}", str(sciezka)]
    if isinstance(op.wynik, WynikPlik):
        argv += ["--zapisz-do", str(katalog / "wynik.plik")]
    if skrot is not None:
        argv += ["--potwierdzam", skrot]
    if poufne:
        # Hasło wchodzi przez wejście standardowe, bo pola poufnego nie ma w opcjach CLI
        monkeypatch.setattr(sys, "stdin", io.StringIO("".join(f"{w}\n" for w in poufne.values())))
    cli.main(argv, sr)
    linia = capsys.readouterr().out.strip().splitlines()[-1]
    koperta = cast("dict[str, object]", json.loads(linia))
    return _skutek_z_koperty(koperta, _tabele(config))


def _wiele_dokumentow(op: Operacja[object, object, object, object]) -> bool:
    return op.potwierdzenie is not None and op.potwierdzenie.wiele is not None


def _zdalnie(
    przyklad: PrzykladOperacji,
    sr: Srodowisko,
    config: Path,
    skrot: str | None,
    zakres: zdalne.ZakresZdalny = zdalne.ZakresZdalny.PELNY,
) -> SkutekWejscia:
    op = sr.rejestr.operacja(przyklad.klucz)
    # Wiele dokumentów idzie listą obiektów w `dane`, a przepisanie to ich liczba, jak w CLI
    if _wiele_dokumentow(op):
        dane = json.dumps([_teksty(przyklad)], ensure_ascii=False)
        przepisz = None if skrot is None else "1"
    else:
        dane = json.dumps(_teksty(przyklad), ensure_ascii=False)
        przepisz = None
    zadanie = ZadanieZdalne(
        operacja=przyklad.klucz,
        id_polecenia=ID,
        dane=dane,
        potwierdzam=skrot,
        przepisz=przepisz,
        pliki=przyklad.pliki,
    )
    wejscie = io.BytesIO(koduj_zadanie(zadanie))
    wyjscie = io.BytesIO()
    zdalne.obsluz(wejscie, wyjscie, config=config, zakres=zakres, osoba="Test", sr=sr)
    koperta = cast("dict[str, object]", json.loads(wyjscie.getvalue().partition(b"\n")[0]))
    return _skutek_z_koperty(koperta, _tabele(config))


def _strona(
    przyklad: PrzykladOperacji,
    sr: Srodowisko,
    config: Path,
    katalog: Path,
    skrot: str | None,
    pomin: frozenset[str],
    ekrany: tuple[Ekran, ...],
) -> SkutekWejscia:
    ust = UstawieniaStrony(
        tryb=Tryb.LOKALNY,
        rejestr=katalog / "podmioty.toml",
        config=None,
        origin=ORIGIN,
        stan=None,
        zegar=Zegar(staly=CHWILA),
    )
    dopisz_firme(ust.rejestr, WpisFirmy(id=NIP, nazwa="Firma przykładowa", config=config.resolve()))
    app = utworz(ust, sr, ekrany=ekrany)
    # Bez tras operacji każdy zapis dostaje 404, więc strona składa je tak samo jak program
    podlacz_operacje(app, ust, sr)
    sesje = cast("dict[str, Tozsamosc]", app.state.sesje)
    sesje[KLUCZ_SESJI] = Tozsamosc(osoba="Anna Testowa", firma_id=NIP, csrf=CSRF)
    klient = TestClient(app, base_url=ORIGIN, follow_redirects=False)
    klient.cookies.set(nazwa_ciastka(Tryb.LOKALNY), KLUCZ_SESJI, domain="127.0.0.1")

    op = sr.rejestr.operacja(przyklad.klucz)
    adres = adres_operacji(przyklad.klucz)
    teksty = _teksty(przyklad, pomin)
    naglowki = {"Origin": ORIGIN}
    if op.skutek is Skutek.ODCZYT:
        odpowiedz = klient.get(adres, params=teksty)
    elif skrot is not None and op.potwierdzenie is not None and op.potwierdzenie.wiele is not None:
        # Wiele dokumentów wysyła się polami `wybrane` z formularza zbiorczego, jak na stronie
        pole = op.pola[0].nazwa
        odpowiedz = klient.post(
            adres + "/wykonaj",
            data={"wybrane": teksty[pole], "skrot_podgladu": skrot, "przepisz": "1",
                  "id_polecenia": ID, "csrf": CSRF},
            headers=naglowki,
        )
    elif skrot is not None:
        odpowiedz = klient.post(
            adres + "/wykonaj",
            data={"dane": json.dumps(teksty, ensure_ascii=False), "skrot_podgladu": skrot,
                  "id_polecenia": ID, "csrf": CSRF},
            headers=naglowki,
        )
    else:
        pliki = {nazwa: (plik.nazwa, plik.tresc, plik.typ_mime) for nazwa, plik in przyklad.pliki}
        odpowiedz = klient.post(
            adres,
            data={**teksty, "id_polecenia": ID, "csrf": CSRF},
            files=pliki or None,
            headers=naglowki,
        )
    # Wysyłka z potwierdzeniem idzie do kolejki, a wykonawca w tle dopiero wykonuje wiersz, jak proces `zadania`
    if op.skutek is Skutek.SIEC and op.potwierdzenie is not None and odpowiedz.status_code == 303:
        _przetworz_kolejke(sr, config)
    # Po zapisie strona odsyła 303 niezależnie od wyniku, więc stan bierze się z wiersza wykonania.
    # Bez wiersza (odmowa przed skutkiem) zostaje kod HTTP: odmowa to 4xx.
    return SkutekWejscia(
        stan=_stan_strony(config, odpowiedz.status_code),
        kod=None,
        wynik=None,
        tabele=_tabele(config),
        status=odpowiedz.status_code,
        html_strony=odpowiedz.text,
    )


def _odmawia_podglad(sr: Srodowisko, przyklad: PrzykladOperacji, config: Path) -> None:
    # Bez skrótu podglądu nic nie trafia do kolejki, więc podgląd musi odmowić, tak jak przy CLI
    op = sr.rejestr.operacja(przyklad.klucz)
    dane = z_tekstow(op, _teksty(przyklad), dict(przyklad.pliki))
    if isinstance(dane, tuple):
        return
    if op.potwierdzenie is not None and op.potwierdzenie.wiele is not None:
        with pytest.raises(Odmowa):
            przygotuj_wiele(sr, config, WYKONAWCA, op, (dane,))
    else:
        with pytest.raises(Odmowa):
            przygotuj(sr, config, WYKONAWCA, op, dane)


def _przetworz_kolejke(sr: Srodowisko, config: Path) -> None:
    # Jedno przejście wykonawcy: bierze zadania firmy z kolejki, tak jak proces `zadania` po zleceniu
    stop = threading.Event()
    przejscia = 0

    def configi() -> tuple[Path, ...]:
        nonlocal przejscia
        przejscia += 1
        if przejscia > 1:
            stop.set()
        return (config,)

    wykonuj_zadania(configi, stop, sr)


def _zadanie_w_tle(przyklad: PrzykladOperacji, sr: Srodowisko, config: Path, skrot: str | None) -> SkutekWejscia:
    op = sr.rejestr.operacja(przyklad.klucz)
    dane = z_tekstow(op, _teksty(przyklad), dict(przyklad.pliki))
    if isinstance(dane, tuple):
        raise AssertionError(f"{przyklad.klucz}: zadanie w tle dostało złe wejście od wykonawcy testu")
    if skrot is None and op.potwierdzenie is not None:
        _odmawia_podglad(sr, przyklad, config)
        return SkutekWejscia(stan="odmowa", kod=None, wynik=None, tabele=_tabele(config))
    if op.potwierdzenie is not None and op.potwierdzenie.wiele is not None:
        # Wiele dokumentów idzie jako grupa, tak jak w CLI i na stronie; jeden dokument to grupa z jednym wierszem
        zlec_wiele(
            sr,
            ZlecenieGrupy(
                config=config,
                wykonawca=WYKONAWCA,
                op=op,
                dane=(dane,),
                id_polecenia=ID,
                id_grupy=ID,
                skrot=skrot,
                przepisane="1",
            ),
        )
    else:
        zlec(sr, Zlecenie(config=config, wykonawca=WYKONAWCA, op=op, dane=dane, id_polecenia=ID, skrot=skrot))
    _przetworz_kolejke(sr, config)
    return SkutekWejscia(stan=_stan_wykonania(config, ID), kod=None, wynik=None, tabele=_tabele(config))


def _zbierz_skutki(
    przyklad: PrzykladOperacji,
    zestaw: Zestaw,
    katalog: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    pomin_strona: frozenset[str] = frozenset(),
) -> dict[str, SkutekWejscia]:
    if przyklad.przepisy:
        # Przepisy z fikcyjnych plików: każde wejście czyta ten sam zbiór, bo zmiana jest na module
        katalog_przepisow = katalog / "przepisy"
        katalog_przepisow.mkdir(parents=True)
        for nazwa_pliku, tresc in przyklad.przepisy:
            (katalog_przepisow / nazwa_pliku).write_text(tresc, encoding="utf-8")
        monkeypatch.setattr(zbior, "wczytaj", lambda katalog=None: zbior.ZbiorPrzepisow(katalog_przepisow))
    wzorzec = _wzorzec(przyklad, zestaw, katalog)
    op = zestaw.rejestr.operacja(przyklad.klucz)
    wejscia: dict[str, SkutekWejscia] = {}
    for nazwa in WSZYSTKIE_WEJSCIA:
        # Zadanie w tle czyta wiersz wykonania, a bez firmy go nie ma
        if nazwa == "ZADANIE" and (op.skutek is not Skutek.SIEC or przyklad.bez_firmy):
            continue
        # Operacje zakresu PROGRAM idą tylko przez CLI i stronę lokalną
        if nazwa == "ZDALNIE" and op.zakres is Zakres.PROGRAM:
            continue
        # Strona nie przyjmuje operacji z wynikiem pliku (strona.plik_w_konsoli), wiec jej wyniku nie porownuje sie z CLI
        if nazwa == "STRONA" and isinstance(op.wynik, WynikPlik):
            continue
        dom = katalog / nazwa
        if przyklad.bez_firmy:
            dom.mkdir(parents=True)
            config = dom / "brak" / "config.toml"
        else:
            config = _kopia(wzorzec, katalog, nazwa)
        # Zakładanie firmy bierze katalog względny do bieżącego katalogu, więc każde wejście ma własny
        monkeypatch.chdir(dom)
        sr = _srodowisko(przyklad, dom / "dane", zestaw.rejestr)
        skrot = _skrot(sr, przyklad, config)
        if nazwa == "CLI":
            wejscia[nazwa] = _cli(przyklad, sr, config, katalog / nazwa, skrot, monkeypatch, capsys)
        elif nazwa == "STRONA":
            wejscia[nazwa] = _strona(przyklad, sr, config, katalog / nazwa, skrot, pomin_strona, zestaw.ekrany)
        elif nazwa == "ZDALNIE":
            wejscia[nazwa] = _zdalnie(przyklad, sr, config, skrot)
        else:
            wejscia[nazwa] = _zadanie_w_tle(przyklad, sr, config, skrot)
    return wejscia


def _roznica(oczekiwane: dict[str, tuple[dict[str, object], ...]], otrzymane: dict[str, tuple[dict[str, object], ...]]) -> str:
    for tabela in sorted(set(oczekiwane) | set(otrzymane)):
        wiersze_a = oczekiwane.get(tabela, ())
        wiersze_b = otrzymane.get(tabela, ())
        if wiersze_a == wiersze_b:
            continue
        if len(wiersze_a) != len(wiersze_b):
            return f"tabela {tabela}: {len(wiersze_a)} wierszy, a {len(wiersze_b)}"
        for a, b in zip(wiersze_a, wiersze_b, strict=True):
            for kolumna in sorted(set(a) | set(b)):
                if a.get(kolumna) != b.get(kolumna):
                    return f"tabela {tabela}, kolumna {kolumna}: {a.get(kolumna)!r} zamiast {b.get(kolumna)!r}"
    return "różnica bez szczegółów"


def _porownaj_plik(przyklad: PrzykladOperacji, cli_skutek: SkutekWejscia, oczekiwany: Plik) -> None:
    if cli_skutek.stan != "wykonane":
        raise AssertionError(f"{przyklad.klucz}: przykład z plikiem kończy się stanem {cli_skutek.stan}")
    metadane = cli_skutek.wynik
    if not isinstance(metadane, dict):
        raise AssertionError(f"{przyklad.klucz}: CLI nie oddał opisu pliku")
    if metadane.get("nazwa") != oczekiwany.nazwa or metadane.get("typ_mime") != oczekiwany.typ_mime:
        raise AssertionError(
            f"{przyklad.klucz}: plik CLI {metadane!r} zamiast nazwy {oczekiwany.nazwa!r} "
            f"i typu {oczekiwany.typ_mime!r}"
        )
    bajty = metadane.get("bajty")
    if not isinstance(bajty, int) or isinstance(bajty, bool) or bajty <= 0:
        raise AssertionError(f"{przyklad.klucz}: plik CLI jest pusty")


def _porownaj_zdalnie(przyklad: PrzykladOperacji, cli_skutek: SkutekWejscia, zdalnie: SkutekWejscia) -> None:
    # Zdalnie idzie tym samym programem i tymi samymi tekstami, więc kod, pole odmowy i wynik muszą być jak w konsoli
    if zdalnie.kod != cli_skutek.kod:
        raise AssertionError(f"{przyklad.klucz}: zdalnie kod {zdalnie.kod!r} zamiast konsoli {cli_skutek.kod!r}")
    if zdalnie.pole != cli_skutek.pole:
        raise AssertionError(
            f"{przyklad.klucz}: zdalnie pole odmowy {zdalnie.pole!r} zamiast konsoli {cli_skutek.pole!r}"
        )
    if zdalnie.wynik != cli_skutek.wynik:
        raise AssertionError(
            f"{przyklad.klucz}: zdalnie wynik {zdalnie.wynik!r} zamiast konsoli {cli_skutek.wynik!r}"
        )


def _teksty_strony(op: Operacja[object, object, object, object], wynik: object) -> tuple[str, ...]:
    # Strona składa tekst odczytu funkcjami programu (`_tekst_komorki`, `WynikKarta.zdanie`), więc oczekiwany tekst
    # bierze się z tych samych funkcji, a nie z formatowania w teście
    match op.wynik:
        case WynikLista():
            lista = cast("WynikLista[object]", op.wynik)
            wiersze = cast("tuple[object, ...]", getattr(wynik, "wiersze"))
            # Pusta lista pokazuje zdanie stanu pustego zamiast komórek
            if not wiersze:
                return (lista.pusto,)
            return tuple(
                _tekst_komorki(kolumna, getattr(wiersz, kolumna.nazwa))
                for wiersz in wiersze
                for kolumna in lista.kolumny
            )
        case WynikKarta():
            karta = cast("WynikKarta[object]", op.wynik)
            return (karta.zdanie(wynik),) + tuple(
                _tekst_komorki(kolumna, getattr(wynik, kolumna.nazwa)) for kolumna in karta.pola
            )
        case _:
            raise AssertionError(f"{op.klucz}: odczyt bez listy ani karty, nie ma czego sprawdzić na stronie")


def _porownaj_odczyt_strony(
    przyklad: PrzykladOperacji, op: Operacja[object, object, object, object], strona: SkutekWejscia
) -> None:
    if strona.status != 200:
        raise AssertionError(f"{przyklad.klucz}: odczyt na stronie daje kod {strona.status}, a oczekiwano 200")
    # Strona escapuje HTML, więc porównuje się tekst po odkodowaniu encji
    tresc = html.unescape(strona.html_strony or "")
    for tekst in _teksty_strony(op, przyklad.wynik):
        # Tekst wielowierszowy strona pokazuje w kilku wierszach, a pusty napis nic nie dowodzi
        for wiersz in tekst.split("\n"):
            if wiersz and wiersz not in tresc:
                raise AssertionError(f"{przyklad.klucz}: strona nie pokazuje {wiersz!r} z wyniku odczytu")


def _porownaj(przyklad: PrzykladOperacji, skutki: dict[str, SkutekWejscia], rejestr: Rejestr) -> None:
    cli_skutek = skutki["CLI"]
    for nazwa, skutek in skutki.items():
        if skutek.stan != cli_skutek.stan:
            raise AssertionError(
                f"{przyklad.klucz}: wejście {nazwa} daje stan {skutek.stan}, a CLI {cli_skutek.stan}"
            )
        if skutek.tabele != cli_skutek.tabele:
            raise AssertionError(
                f"{przyklad.klucz}: wejście {nazwa} zmienia tabele inaczej niż CLI: "
                f"{_roznica(cli_skutek.tabele, skutek.tabele)}"
            )
    if "ZDALNIE" in skutki:
        _porownaj_zdalnie(przyklad, cli_skutek, skutki["ZDALNIE"])
    if "STRONA" in skutki and przyklad.wynik is not None:
        # Odczyt z listą albo kartą pokazuje wynik na stronie; zapis i plik nie mają tu takiej kontroli
        op = rejestr.operacja(przyklad.klucz)
        if op.skutek is Skutek.ODCZYT and isinstance(op.wynik, WynikLista | WynikKarta):
            _porownaj_odczyt_strony(przyklad, op, skutki["STRONA"])
    if isinstance(przyklad.wynik, Plik):
        _porownaj_plik(przyklad, cli_skutek, przyklad.wynik)
    elif przyklad.wynik is not None:
        if cli_skutek.stan != "wykonane":
            raise AssertionError(f"{przyklad.klucz}: przykład z wynikiem kończy się stanem {cli_skutek.stan}")
        oczekiwany = json.loads(do_json(przyklad.wynik))
        if cli_skutek.wynik != oczekiwany:
            raise AssertionError(f"{przyklad.klucz}: wynik CLI {cli_skutek.wynik!r} zamiast {oczekiwany!r}")
    else:
        if cli_skutek.kod != przyklad.kod_odmowy:
            raise AssertionError(
                f"{przyklad.klucz}: odmowa CLI {cli_skutek.kod!r} zamiast {przyklad.kod_odmowy!r}"
            )


def _brakujace_przyklady(rejestr: Rejestr, przyklady: tuple[PrzykladOperacji, ...]) -> tuple[str, ...]:
    z_przykladem = {przyklad.klucz for przyklad in przyklady}
    return tuple(op.klucz for op in rejestr.wszystkie() if op.klucz not in z_przykladem)


def _wymagaj_operacji(rejestr: Rejestr) -> None:
    # Pusty rejestr dawałby zielony bieg bez żadnego sprawdzenia, więc to błąd
    if not rejestr.wszystkie():
        raise ValueError("Rejestr bez operacji: test nie ma czego sprawdzić")


def _modul_z(operacje: tuple[Operacja[object, object, object, object], ...]) -> types.ModuleType:
    modul = types.ModuleType("probny_test")
    modul.__dict__["OPERACJE"] = operacje
    return modul


# --- Testy ---


def test_rejestr_probny_ma_dwanascie_operacji() -> None:
    assert len(modul_probny.REJESTR.wszystkie()) == 12
    _wymagaj_operacji(modul_probny.REJESTR)


def test_pusty_rejestr_jest_bledem() -> None:
    pusty = Rejestr(moduly=(_modul_z(()),))
    with pytest.raises(ValueError, match="Rejestr bez operacji"):
        _wymagaj_operacji(pusty)


def test_operacja_bez_przykladu_jest_czerwona() -> None:
    bez_przykladu = dataclasses.replace(modul_probny.RACHUNKI, klucz="bank.bez_przykladu")
    rejestr = Rejestr(moduly=(_modul_z((*modul_probny.OPERACJE, bez_przykladu)),))
    assert _brakujace_przyklady(rejestr, PRZYKLADY) == ("bank.bez_przykladu",)
    assert _brakujace_przyklady(modul_probny.REJESTR, PRZYKLADY) == ()


def test_przyklady_rdzenu_pokrywaja_operacje_rdzenu() -> None:
    # Każda operacja rdzenia ma przykład, a brak przykładu czerwieni ten test
    assert _brakujace_przyklady(ZESTAW_RDZENU.rejestr, ZESTAW_RDZENU.przyklady) == ()


def test_przyklady_przeniesienia_pokrywaja_operacje_przeniesienia() -> None:
    assert _brakujace_przyklady(ZESTAW_PRZENIESIENIA.rejestr, ZESTAW_PRZENIESIENIA.przyklady) == ()


def _sprawdz_przyklad(
    przyklad: PrzykladOperacji,
    zestaw: Zestaw,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    skutki = _zbierz_skutki(przyklad, zestaw, tmp_path, monkeypatch, capsys)
    _porownaj(przyklad, skutki, zestaw.rejestr)


@pytest.mark.parametrize("przyklad", ZESTAW_PROBNY.przyklady, ids=_identyfikatory(ZESTAW_PROBNY.przyklady))
def test_przyklad_daje_ten_sam_skutek_na_wszystkich_wejsciach(
    przyklad: PrzykladOperacji,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _sprawdz_przyklad(przyklad, ZESTAW_PROBNY, tmp_path, monkeypatch, capsys)


@pytest.mark.parametrize("przyklad", ZESTAW_RDZENU.przyklady, ids=_identyfikatory(ZESTAW_RDZENU.przyklady))
def test_przyklad_rdzenu_daje_ten_sam_skutek_na_wszystkich_wejsciach(
    przyklad: PrzykladOperacji,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _sprawdz_przyklad(przyklad, ZESTAW_RDZENU, tmp_path, monkeypatch, capsys)


@pytest.mark.parametrize(
    "przyklad", ZESTAW_PRZENIESIENIA.przyklady, ids=_identyfikatory(ZESTAW_PRZENIESIENIA.przyklady)
)
def test_przyklad_przeniesienia_daje_ten_sam_skutek_na_wszystkich_wejsciach(
    przyklad: PrzykladOperacji,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _sprawdz_przyklad(przyklad, ZESTAW_PRZENIESIENIA, tmp_path, monkeypatch, capsys)


def test_zepsuta_droga_strony_nazywa_pole_i_wejscie(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    przyklad = next(p for p in PRZYKLADY if p.klucz == "bank.rachunek_dodaj" and p.wynik is not None)
    # Strona gubi pole `bank`, więc zapis różni się od CLI w kolumnie bank
    skutki = _zbierz_skutki(przyklad, ZESTAW_PROBNY, tmp_path, monkeypatch, capsys, pomin_strona=frozenset({"bank"}))
    with pytest.raises(AssertionError, match="STRONA") as blad:
        _porownaj(przyklad, skutki, ZESTAW_PROBNY.rejestr)
    assert "bank" in str(blad.value)


@pytest.mark.parametrize(
    "klucz", ["bank.rachunek_dodaj", "bank.rachunek_domyslny", "vat.jpk_wyslij", "vat.jpk_zamknij_probe", "faktury.ksef_wyslij"]
)
def test_usluga_z_potwierdzeniem_wola_sprawdz(
    klucz: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    wywolania: list[object] = []
    monkeypatch.setattr(potwierdzenie, "sprawdz", lambda _k, podglad: wywolania.append(podglad))
    przyklad = next(p for p in PRZYKLADY if p.klucz == klucz and p.wynik is not None)
    wzorzec = _wzorzec(przyklad, ZESTAW_PROBNY, tmp_path)
    config = _kopia(wzorzec, tmp_path, "cli")
    sr = _srodowisko(przyklad, tmp_path / "cli" / "dane", ZESTAW_PROBNY.rejestr)
    # Bez --potwierdzam CLI pokazuje podgląd i bez terminala kończy się odmową, zanim dojdzie do usługi
    skrot = _skrot(sr, przyklad, config)
    _cli(przyklad, sr, config, tmp_path / "cli", skrot, monkeypatch, capsys)
    assert wywolania, f"{klucz}: usługa nie wywołała silnik.potwierdzenie.sprawdz"


# --- Dokłada sam: błędy wejścia, które wykonuje test, a nie przykład ---


def _z_potwierdzeniem_i_wynikiem(zestaw: Zestaw) -> tuple[PrzykladOperacji, ...]:
    return tuple(
        p
        for p in zestaw.przyklady
        if p.wynik is not None and zestaw.rejestr.operacja(p.klucz).potwierdzenie is not None
    )


def _suma_bazy(config: Path) -> str:
    return hashlib.sha256(baza_firmy(config).read_bytes()).hexdigest()


Z_POTWIERDZENIEM = _z_potwierdzeniem_i_wynikiem(ZESTAW_PROBNY)
Z_WYNIKIEM = tuple(p for p in ZESTAW_PROBNY.przyklady if p.wynik is not None)


@pytest.mark.parametrize("przyklad", Z_POTWIERDZENIEM, ids=_identyfikatory(Z_POTWIERDZENIEM))
def test_zly_skrot_daje_nieaktualne_bez_zmian_w_bazie(
    przyklad: PrzykladOperacji,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    wzorzec = _wzorzec(przyklad, ZESTAW_PROBNY, tmp_path)
    config = _kopia(wzorzec, tmp_path, "zly")
    katalog = tmp_path / "zly"
    sr = _srodowisko(przyklad, katalog / "dane", ZESTAW_PROBNY.rejestr)
    przed = _tabele(config)
    skutek = _cli(przyklad, sr, config, katalog, "0" * 16, monkeypatch, capsys)
    assert skutek.kod == "potwierdzenie.nieaktualne", f"{przyklad.klucz}: kod {skutek.kod!r}"
    assert _tabele(config) == przed, f"{przyklad.klucz}: zły skrót zmienił bazę"


@pytest.mark.parametrize("przyklad", Z_WYNIKIEM, ids=_identyfikatory(Z_WYNIKIEM))
def test_powtorzone_id_z_tymi_samymi_danymi_oddaje_zapisany_wynik(
    przyklad: PrzykladOperacji,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    wzorzec = _wzorzec(przyklad, ZESTAW_PROBNY, tmp_path)
    config = _kopia(wzorzec, tmp_path, "powtorka")
    katalog = tmp_path / "powtorka"
    sr = _srodowisko(przyklad, katalog / "dane", ZESTAW_PROBNY.rejestr)
    skrot = _skrot(sr, przyklad, config)
    pierwszy = _cli(przyklad, sr, config, katalog, skrot, monkeypatch, capsys)
    przed = _tabele(config)
    drugi = _cli(przyklad, sr, config, katalog, skrot, monkeypatch, capsys)
    if _poufne(przyklad, ZESTAW_PROBNY.rejestr):
        # Pola poufnego nie zapisuje się ani nie porównuje, więc powtórka takiej operacji to odmowa, a nie zapisany wynik
        assert drugi.stan == "odmowa", f"{przyklad.klucz}: powtórka daje stan {drugi.stan}"
        assert drugi.kod == "operacje.juz_wykonane", f"{przyklad.klucz}: powtórka kod {drugi.kod!r}"
    else:
        assert drugi.stan == pierwszy.stan, f"{przyklad.klucz}: powtórka daje stan {drugi.stan}"
        assert drugi.wynik == pierwszy.wynik, f"{przyklad.klucz}: powtórka zmienia wynik"
    assert _tabele(config) == przed, f"{przyklad.klucz}: powtórka zmieniła bazę"


def test_powtorzone_id_z_innymi_danymi_daje_inne_dane(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    przyklad = next(p for p in ZESTAW_PROBNY.przyklady if p.klucz == "bank.rachunek_dodaj" and p.wynik is not None)
    wzorzec = _wzorzec(przyklad, ZESTAW_PROBNY, tmp_path)
    config = _kopia(wzorzec, tmp_path, "inne")
    katalog = tmp_path / "inne"
    sr = _srodowisko(przyklad, katalog / "dane", ZESTAW_PROBNY.rejestr)
    skrot = _skrot(sr, przyklad, config)
    _cli(przyklad, sr, config, katalog, skrot, monkeypatch, capsys)
    przed = _tabele(config)
    zmieniony = dataclasses.replace(
        przyklad,
        teksty=tuple((nazwa, "Inna nazwa" if nazwa == "nazwa" else wartosc) for nazwa, wartosc in przyklad.teksty),
    )
    skutek = _cli(zmieniony, sr, config, katalog, skrot, monkeypatch, capsys)
    assert skutek.kod == "operacje.inne_dane"
    assert _tabele(config) == przed


@pytest.mark.parametrize("przyklad", Z_POTWIERDZENIEM, ids=_identyfikatory(Z_POTWIERDZENIEM))
def test_usluga_ze_zlym_potwierdzonym_podgladem_odmawia_bez_zmian(
    przyklad: PrzykladOperacji,
    tmp_path: Path,
) -> None:
    wzorzec = _wzorzec(przyklad, ZESTAW_PROBNY, tmp_path)
    config = _kopia(wzorzec, tmp_path, "wprost")
    sr = _srodowisko(przyklad, tmp_path / "wprost" / "dane", ZESTAW_PROBNY.rejestr)
    op = ZESTAW_PROBNY.rejestr.operacja(przyklad.klucz)
    dane = z_tekstow(op, _teksty(przyklad), dict(przyklad.pliki))
    assert not isinstance(dane, tuple), f"{przyklad.klucz}: przykład ma złe wejście"
    przed = _tabele(config)
    with sesja(sr, config, WYKONAWCA, tylko_odczyt=False, id_polecenia=ID, potwierdzony_podglad="zly") as k:
        with pytest.raises(Odmowa) as blad:
            op.wykonaj(k, dane)
    assert blad.value.kod == "potwierdzenie.nieaktualne", f"{przyklad.klucz}: kod {blad.value.kod!r}"
    assert _tabele(config) == przed, f"{przyklad.klucz}: usługa zmieniła bazę przed potwierdzeniem"


def test_zdalny_zakres_odczyt_odrzuca_zapis(tmp_path: Path) -> None:
    przyklad = next(p for p in ZESTAW_PROBNY.przyklady if p.klucz == "bank.rachunek_dodaj" and p.wynik is not None)
    wzorzec = _wzorzec(przyklad, ZESTAW_PROBNY, tmp_path)
    config = _kopia(wzorzec, tmp_path, "odczyt")
    sr = _srodowisko(przyklad, tmp_path / "odczyt" / "dane", ZESTAW_PROBNY.rejestr)
    przed_tabele = _tabele(config)
    przed_suma = _suma_bazy(config)
    skutek = _zdalnie(przyklad, sr, config, None, zdalne.ZakresZdalny.ODCZYT)
    assert skutek.kod == "zdalne.zakres_odczytu", f"kod {skutek.kod!r}"
    assert _tabele(config) == przed_tabele
    assert _suma_bazy(config) == przed_suma


# --- Zakres PROGRAM: jeden test na rejestrze programu, potem pokrycie ---


@pytest.mark.parametrize("przyklad", ZESTAW_PROGRAMU.przyklady, ids=_identyfikatory(ZESTAW_PROGRAMU.przyklady))
def test_przyklad_programu_daje_ten_sam_skutek_na_wejsciach(
    przyklad: PrzykladOperacji,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _sprawdz_przyklad(przyklad, ZESTAW_PROGRAMU, tmp_path, monkeypatch, capsys)


def test_przyklady_programu_pokrywaja_caly_rejestr() -> None:
    assert _brakujace_przyklady(REJESTR_PROGRAMU, ZESTAW_PROGRAMU.przyklady) == ()


# --- Ekrany ---


def test_modul_probny_przechodzi_kontrole_ekranow() -> None:
    assert sprawdz_ekrany(modul_probny.REJESTR, modul_probny.EKRANY) == ()


def test_ekran_z_kluczem_spoza_rejestru_czerwieni() -> None:
    ekran = Ekran(
        adres="/probny/nieznany",
        nazwa="Nieznany",
        operacje=("bank.nieznana",),
        widok=modul_probny.EKRANY[0].widok,
        menu=None,
    )
    uwagi = sprawdz_ekrany(modul_probny.REJESTR, (ekran,))
    assert any("bank.nieznana" in uwaga for uwaga in uwagi)


def test_ekran_na_trasie_operacji_czerwieni() -> None:
    ekran = Ekran(
        adres="/op/bank/rachunki",
        nazwa="Na trasie operacji",
        operacje=("bank.rachunki",),
        widok=modul_probny.EKRANY[0].widok,
        menu=None,
    )
    uwagi = sprawdz_ekrany(modul_probny.REJESTR, (ekran,))
    assert any("/op/" in uwaga for uwaga in uwagi)


def test_operacja_z_innym_ekranem_czerwieni() -> None:
    ekran = Ekran(
        adres="/zakupy/inny",
        nazwa="Inny adres",
        operacje=("faktury.zakup_zapisz",),
        widok=modul_probny.EKRANY[0].widok,
        menu=None,
    )
    uwagi = sprawdz_ekrany(modul_probny.REJESTR, (ekran,))
    assert any("faktury.zakup_zapisz" in uwaga for uwaga in uwagi)


def test_operacja_z_ekranem_spoza_krotki_ekranow_czerwieni() -> None:
    uwagi = sprawdz_ekrany(modul_probny.REJESTR, ())
    assert any("faktury.zakup_zapisz" in uwaga for uwaga in uwagi)


# --- Dokłada sam i SIEC z potwierdzeniem ---


class _ZabityProces(BaseException):
    """Zniknięcie procesu w połowie wysyłki. Nie jest błędem programu, więc `except Exception` go nie łapie."""


def _zabij(_klucz: str) -> str:
    raise _ZabityProces()


def _porty_zabijajace() -> Porty:
    return modul_probny.PortyProbne(kopia_zdalna=AtrapaKopiiZdalnej(), urzad=_zabij, ksef=_zabij)


def _porty_bez_odpowiedzi() -> Porty:
    return modul_probny.PortyProbne(
        kopia_zdalna=AtrapaKopiiZdalnej(), urzad=lambda _klucz: "brak", ksef=lambda _klucz: "brak"
    )


def _z_wynikiem(klucz: str) -> PrzykladOperacji:
    return next(p for p in ZESTAW_PROBNY.przyklady if p.klucz == klucz and p.wynik is not None)


SIEC_Z_POTWIERDZENIEM = ("vat.jpk_wyslij", "faktury.ksef_wyslij")


@pytest.mark.parametrize("klucz", SIEC_Z_POTWIERDZENIEM)
def test_siec_bez_odpowiedzi_daje_niepewne_i_te_same_tabele(
    klucz: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    przyklad = dataclasses.replace(_z_wynikiem(klucz), porty=_porty_bez_odpowiedzi)
    skutki = _zbierz_skutki(przyklad, ZESTAW_PROBNY, tmp_path, monkeypatch, capsys)
    for nazwa in ("CLI", "STRONA", "ZDALNIE", "ZADANIE"):
        assert skutki[nazwa].stan == "niepewne", f"{klucz}: {nazwa} daje {skutki[nazwa].stan}"
    for nazwa, skutek in skutki.items():
        assert skutek.tabele == skutki["CLI"].tabele, f"{klucz}: {nazwa} zmienia tabele inaczej niz CLI"


@pytest.mark.parametrize("klucz", SIEC_Z_POTWIERDZENIEM)
def test_zabity_proces_po_zamiarze_daje_niepewne_przy_powtorce(
    klucz: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    bazowy = _z_wynikiem(klucz)
    wzorzec = _wzorzec(bazowy, ZESTAW_PROBNY, tmp_path)
    config = _kopia(wzorzec, tmp_path, "zabity")
    katalog = tmp_path / "zabity"
    sr = _srodowisko(bazowy, katalog / "dane", ZESTAW_PROBNY.rejestr)
    skrot = _skrot(sr, bazowy, config)
    # Zamiar idzie do tabeli przed wywołaniem portu, więc proces zabity w porcie zostawia wpis bez wyniku
    zabity = dataclasses.replace(bazowy, porty=_porty_zabijajace)
    with pytest.raises(_ZabityProces):
        _cli(zabity, _srodowisko(zabity, katalog / "dane", ZESTAW_PROBNY.rejestr), config, katalog, skrot, monkeypatch, capsys)
    powtorka = _cli(bazowy, sr, config, katalog, skrot, monkeypatch, capsys)
    assert powtorka.stan == "niepewne", f"{klucz}: powtórka daje {powtorka.stan}"


def test_brak_pliku_configu_daje_odmowe_a_nie_wyjatek_systemu(tmp_path: Path) -> None:
    przyklad = ZESTAW_PROBNY.przyklady[0]
    sr = _srodowisko(przyklad, tmp_path / "dane", ZESTAW_PROBNY.rejestr)
    with pytest.raises(Odmowa) as blad:
        with sesja(sr, tmp_path / "brak" / "config.toml", WYKONAWCA, tylko_odczyt=True):
            pass
    assert blad.value.kod == "operacje.brak_configu"


def _kopia_firmy(katalog: Path, baza: Path, nip: str) -> None:
    # Kopia opisana tak jak zapis kopii: plik, metadane i sekcja [okno.kopia] w okno.toml
    kopia_dir = katalog / "kopia"
    kopia_dir.mkdir()
    plik = kopia_dir / "kopia.sqlite"
    shutil.copy(baza, plik)
    tresc = plik.read_bytes()
    (kopia_dir / "kopia.json").write_text(
        json.dumps({"pobrano": "2026-12-31T10:00:00", "nip": nip, "sha256": hashlib.sha256(tresc).hexdigest(), "rozmiar": len(tresc)}),
        encoding="utf-8",
    )
    (katalog / "okno.toml").write_text(
        f'[okno.kopia]\nssh = "/usr/bin/ssh"\nhost = "h"\npolecenie = "p"\nkatalog = "{kopia_dir}"\n',
        encoding="utf-8",
    )


def test_tryb_kopia_na_stronie_odczyt_przechodzi_a_zapis_i_wgranie_daja_409(tmp_path: Path) -> None:
    bazowy = _z_wynikiem("faktury.sprzedaz")
    wzorzec = _wzorzec(bazowy, ZESTAW_PROBNY, tmp_path)
    katalog = tmp_path / "kopia-strona"
    katalog.mkdir()
    config = _kopia(wzorzec, katalog, "firma")
    _kopia_firmy(katalog, baza_firmy(config), NIP)
    ust = UstawieniaStrony(
        tryb=Tryb.KOPIA,
        rejestr=katalog / "podmioty.toml",
        config=None,
        origin=ORIGIN,
        stan=None,
        zegar=Zegar(staly=CHWILA),
    )
    dopisz_firme(ust.rejestr, WpisFirmy(id=NIP, nazwa="Firma przykładowa", config=config.resolve()))
    sr = srodowisko_strony(ust, _srodowisko(bazowy, katalog / "dane", ZESTAW_PROBNY.rejestr))
    app = utworz(ust, sr, ekrany=ZESTAW_PROBNY.ekrany)
    podlacz_operacje(app, ust, sr)
    cast("dict[str, Tozsamosc]", app.state.sesje)[KLUCZ_SESJI] = Tozsamosc(osoba="Anna Testowa", firma_id=NIP, csrf=CSRF)
    klient = TestClient(app, base_url=ORIGIN, follow_redirects=False)
    klient.cookies.set(nazwa_ciastka(Tryb.KOPIA), KLUCZ_SESJI, domain="127.0.0.1")
    naglowki = {"Origin": ORIGIN}

    odczyt = klient.post(
        adres_operacji(bazowy.klucz), data={**_teksty(bazowy), "id_polecenia": ID, "csrf": CSRF}, headers=naglowki
    )
    assert odczyt.status_code in (200, 303), f"odczyt w kopii daje {odczyt.status_code}"

    zapis_przyklad = _z_wynikiem("bank.rachunek_dodaj")
    zapis = klient.post(
        adres_operacji(zapis_przyklad.klucz),
        data={**_teksty(zapis_przyklad), "id_polecenia": ID, "csrf": CSRF},
        headers=naglowki,
    )
    assert zapis.status_code == 409, f"zapis w kopii daje {zapis.status_code}"

    wgranie_przyklad = _z_wynikiem("bank.wyciag_wgraj")
    nazwa, plik = wgranie_przyklad.pliki[0]
    wgranie = klient.post(
        adres_operacji(wgranie_przyklad.klucz),
        data={"id_polecenia": ID, "csrf": CSRF},
        files={nazwa: (plik.nazwa, plik.tresc, plik.typ_mime)},
        headers=naglowki,
    )
    assert wgranie.status_code == 409, f"wgranie w kopii daje {wgranie.status_code}"


def test_operacja_z_wynikiem_pliku_na_stronie_to_formularz_i_pobranie(tmp_path: Path) -> None:
    # Odczyt z wynikiem pliku na stronie: GET rysuje formularz bez uruchomienia operacji, a POST z tokenem oddaje plik
    przyklad = next(p for p in ZESTAW_RDZENU.przyklady if p.klucz == "rdzen.kopia")
    wzorzec = _wzorzec(przyklad, ZESTAW_RDZENU, tmp_path)
    config = _kopia(wzorzec, tmp_path, "plik")
    katalog = tmp_path / "plik"
    sr = _srodowisko(przyklad, katalog / "dane", ZESTAW_RDZENU.rejestr)
    ust = UstawieniaStrony(
        tryb=Tryb.LOKALNY,
        rejestr=katalog / "podmioty.toml",
        config=None,
        origin=ORIGIN,
        stan=None,
        zegar=Zegar(staly=CHWILA),
    )
    dopisz_firme(ust.rejestr, WpisFirmy(id=NIP, nazwa="Firma przykładowa", config=config.resolve()))
    app = utworz(ust, sr, ekrany=ZESTAW_RDZENU.ekrany)
    podlacz_operacje(app, ust, sr)
    cast("dict[str, Tozsamosc]", app.state.sesje)[KLUCZ_SESJI] = Tozsamosc(osoba="Anna Testowa", firma_id=NIP, csrf=CSRF)
    klient = TestClient(app, base_url=ORIGIN, follow_redirects=False)
    klient.cookies.set(nazwa_ciastka(Tryb.LOKALNY), KLUCZ_SESJI, domain="127.0.0.1")
    formularz = klient.get(adres_operacji(przyklad.klucz))
    assert formularz.status_code == 200, f"rdzen.kopia na stronie: GET daje {formularz.status_code}"
    assert "attachment" not in formularz.headers.get("content-disposition", "")
    pobranie = klient.post(
        adres_operacji(przyklad.klucz),
        data={"id_polecenia": ID, "csrf": CSRF},
        headers={"Origin": ORIGIN},
    )
    assert pobranie.status_code == 200, f"rdzen.kopia na stronie: POST daje {pobranie.status_code}"
    assert pobranie.headers["content-disposition"].startswith("attachment; filename*=UTF-8''eliczydlo-kopia-")
    assert pobranie.headers["content-type"] == "application/octet-stream"
    assert pobranie.content.startswith(b"SQLite format 3\x00")


# --- Program i spis modułów ---


def test_zakres_program_idzie_tylko_przez_cli_i_strone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    przyklad = ZESTAW_PRZENIESIENIA.przyklady[0]
    skutki = _zbierz_skutki(przyklad, ZESTAW_PRZENIESIENIA, tmp_path, monkeypatch, capsys)
    assert set(skutki) == {"CLI", "STRONA"}


@pytest.mark.parametrize("modul", spis.MODULY_OPERACJI, ids=[m.__name__ for m in spis.MODULY_OPERACJI])
def test_kazdy_modul_spisu_ma_plik_przykladow(modul: types.ModuleType) -> None:
    # Plik przykładów leży w pakiecie modułu, a nie obok pliku operacji, więc brak pliku czerwieni test z tą nazwą
    nazwa = "tests." + modul.__name__.rpartition(".")[0].removeprefix("eliczydlo.") + ".przyklady_operacji"
    try:
        przyklady = importlib.import_module(nazwa)
    except ModuleNotFoundError as blad:
        if blad.name is None or not nazwa.startswith(blad.name):
            raise
        pytest.fail(f"Moduł {modul.__name__} nie ma pliku przykładów {nazwa}")
    # Ryczałt cofa wpis przez rdzen.wpis_cofnij, więc jego rejestr musi znać moduł rdzenia. Brakujące przykłady
    # liczy się tylko dla operacji tego modułu, bo przykłady rdzenia leżą w jego pakiecie.
    prefiks = modul.__name__.rpartition(".")[0].removeprefix("eliczydlo.moduly.")
    moduly = (modul, rdzen_operacje) if prefiks == "ryczalt" else (modul,)
    przyklady_modulu = cast("tuple[PrzykladOperacji, ...]", przyklady.PRZYKLADY)
    brakujace = tuple(
        klucz for klucz in _brakujace_przyklady(Rejestr(moduly=moduly), przyklady_modulu) if klucz.startswith(f"{prefiks}.")
    )
    assert brakujace == (), f"Moduł {modul.__name__}: brak przykładów dla {brakujace}"


# --- SIEC z potwierdzeniem: przyjęcie i odrzucenie na wszystkich wejściach ---


SIEC_ODPOWIEDZI: tuple[tuple[str, str, str], ...] = (
    ("vat.jpk_wyslij", "przyjeta", "wykonane"),
    ("vat.jpk_wyslij", "odrzucona", "odmowa"),
    ("faktury.ksef_wyslij", "przyjeta", "wykonane"),
    ("faktury.ksef_wyslij", "odrzucona", "odmowa"),
)


def _porty_z_odpowiedzia(odpowiedz: str) -> Callable[[], Porty]:
    return lambda: modul_probny.PortyProbne(
        kopia_zdalna=AtrapaKopiiZdalnej(), urzad=lambda _klucz: odpowiedz, ksef=lambda _klucz: odpowiedz
    )


@pytest.mark.parametrize(
    ("klucz", "odpowiedz", "oczekiwany"),
    SIEC_ODPOWIEDZI,
    ids=[f"{klucz}-{odpowiedz}" for klucz, odpowiedz, _ in SIEC_ODPOWIEDZI],
)
def test_siec_z_odpowiedzia_daje_ten_sam_stan_i_tabele_na_wejsciach(
    klucz: str,
    odpowiedz: str,
    oczekiwany: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    przyklad = dataclasses.replace(_z_wynikiem(klucz), porty=_porty_z_odpowiedzia(odpowiedz))
    skutki = _zbierz_skutki(przyklad, ZESTAW_PROBNY, tmp_path, monkeypatch, capsys)
    assert set(skutki) == set(WSZYSTKIE_WEJSCIA), f"{klucz}: wejścia {sorted(skutki)}"
    for nazwa, skutek in skutki.items():
        assert skutek.stan == oczekiwany, f"{klucz}/{odpowiedz}: {nazwa} daje {skutek.stan}, a oczekiwano {oczekiwany}"
        assert skutek.tabele == skutki["CLI"].tabele, f"{klucz}/{odpowiedz}: {nazwa} zmienia tabele inaczej niż CLI"


# --- Zakres PROGRAM: każda operacja zakresu PROGRAM idzie tylko przez CLI i stronę lokalną ---


PROGRAM_PRZYKLADY: tuple[PrzykladOperacji, ...] = tuple(
    p for p in ZESTAW_PROGRAMU.przyklady if REJESTR_PROGRAMU.operacja(p.klucz).zakres is Zakres.PROGRAM
)


def test_kazda_operacja_zakresu_program_ma_przyklad() -> None:
    zakres_program = {op.klucz for op in REJESTR_PROGRAMU.wszystkie() if op.zakres is Zakres.PROGRAM}
    assert zakres_program, "Rejestr programu nie ma operacji zakresu PROGRAM, więc test nie ma czego sprawdzić"
    assert {p.klucz for p in PROGRAM_PRZYKLADY} == zakres_program


@pytest.mark.parametrize("przyklad", PROGRAM_PRZYKLADY, ids=_identyfikatory(PROGRAM_PRZYKLADY))
def test_operacja_zakresu_program_idzie_tylko_przez_cli_i_strone(
    przyklad: PrzykladOperacji,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    skutki = _zbierz_skutki(przyklad, ZESTAW_PROGRAMU, tmp_path, monkeypatch, capsys)
    assert set(skutki) == {"CLI", "STRONA"}, f"{przyklad.klucz}: wejścia {sorted(skutki)}"


@pytest.mark.parametrize("przyklad", PROGRAM_PRZYKLADY, ids=_identyfikatory(PROGRAM_PRZYKLADY))
def test_zdalny_zakres_odrzuca_operacje_zakresu_program(przyklad: PrzykladOperacji) -> None:
    op = REJESTR_PROGRAMU.operacja(przyklad.klucz)
    with pytest.raises(Odmowa) as blad:
        zdalne._sprawdz_zakres(op, zdalne.ZakresZdalny.PELNY)
    assert blad.value.kod == "zdalne.zakres_programu"


# --- Zdalnie: wiele dokumentów (zdalne daje listę w dane) ---


def _trzy_faktury(k: Kontekst) -> None:
    # Dwie faktury jak w przykładzie i trzecia, nieprzysłana, żeby grupa miała dwa dokumenty do wysłania
    modul_probny._dwie_faktury(k)
    modul_probny._wstaw_przykladowy(
        k,
        modul_probny._Wiersz(rodzaj="faktura", nazwa="FV/3/12/2026", okres="2026-12", kwota="99.00", stan="brak"),
    )


def _firma_z_trzema_fakturami(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Srodowisko, Path]:
    przyklad = dataclasses.replace(_z_wynikiem("faktury.ksef_wyslij"), przygotuj=_trzy_faktury)
    monkeypatch.chdir(tmp_path)
    wzorzec = _wzorzec(przyklad, ZESTAW_PROBNY, tmp_path)
    config = _kopia(wzorzec, tmp_path, "grupa")
    return _srodowisko(przyklad, tmp_path / "grupa" / "dane", ZESTAW_PROBNY.rejestr), config


def _grupa_zdalnie(
    sr: Srodowisko, config: Path, dokumenty: list[dict[str, str]], potwierdzam: str | None = None, przepisz: str | None = None
) -> dict[str, object]:
    zadanie = ZadanieZdalne(
        operacja="faktury.ksef_wyslij",
        id_polecenia=ID,
        dane=json.dumps(dokumenty, ensure_ascii=False),
        potwierdzam=potwierdzam,
        przepisz=przepisz,
    )
    wyjscie = io.BytesIO()
    zdalne.obsluz(io.BytesIO(koduj_zadanie(zadanie)), wyjscie, config=config, zakres=zdalne.ZakresZdalny.PELNY, osoba="Test", sr=sr)
    return cast("dict[str, object]", json.loads(wyjscie.getvalue().partition(b"\n")[0]))


def _wiersze_grupy(config: Path) -> list[tuple[object, ...]]:
    conn = otworz(baza_firmy(config), tylko_odczyt=True)
    try:
        return conn.execute("SELECT id_polecenia, id_grupy, stan FROM wykonanie_operacji ORDER BY id").fetchall()
    finally:
        conn.close()


def _odmowy_dokumentow(koperta: dict[str, object]) -> list[str]:
    # Kod odmowy każdego dokumentu, a gdy grupa odmawia przed dokumentami, kod z góry
    dokumenty = cast("list[dict[str, object]]", koperta["dokumenty"])
    return [cast("list[dict[str, object]]", d["odmowa"])[0]["kod"] for d in dokumenty if d["odmowa"]]


def test_zdalnie_dwa_dokumenty_podglad_a_potem_wykonanie_daje_wpis_na_kazdy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sr, config = _firma_z_trzema_fakturami(tmp_path, monkeypatch)
    dokumenty = [{"faktura_id": "1"}, {"faktura_id": "3"}]
    podglad = _grupa_zdalnie(sr, config, dokumenty)
    assert podglad["stan"] is None
    skrot = podglad["skrot"]
    assert isinstance(skrot, str) and len(skrot) == 16
    assert cast("dict[str, object]", podglad["podglad"])["przepisz"] == "2"

    wykonanie = _grupa_zdalnie(sr, config, dokumenty, potwierdzam=skrot, przepisz="2")
    assert wykonanie["stan"] == "wykonane"
    assert [d["stan"] for d in cast("list[dict[str, object]]", wykonanie["dokumenty"])] == ["wykonane", "wykonane"]
    assert len(_wiersze_grupy(config)) == 2
    assert {grupa for _, grupa, _ in _wiersze_grupy(config)} == {ID}


def test_zdalnie_zla_liczba_w_przepisz_nic_nie_zleca(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    sr, config = _firma_z_trzema_fakturami(tmp_path, monkeypatch)
    dokumenty = [{"faktura_id": "1"}, {"faktura_id": "3"}]
    skrot = str(_grupa_zdalnie(sr, config, dokumenty)["skrot"])
    wynik = _grupa_zdalnie(sr, config, dokumenty, potwierdzam=skrot, przepisz="1")
    assert wynik["stan"] == "odmowa"
    assert _odmowy_dokumentow(wynik) == ["potwierdzenie.przepisz_niezgodne"] * 2
    assert _wiersze_grupy(config) == []


def test_zdalnie_powtorzony_dokument_to_odmowa_przed_podgladem(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    sr, config = _firma_z_trzema_fakturami(tmp_path, monkeypatch)
    wynik = _grupa_zdalnie(sr, config, [{"faktura_id": "1"}, {"faktura_id": "1"}])
    assert wynik["stan"] == "odmowa"
    assert [o["kod"] for o in cast("list[dict[str, object]]", wynik["odmowa"])] == ["operacje.powtorzony_dokument"]
    assert _wiersze_grupy(config) == []


def test_zdalnie_jeden_dokument_z_odmowa_zatrzymuje_cala_grupe(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Faktura 2 jest już w KSeF, więc odmawia podgląd i nie idzie nic, także faktura 1 i 3 zostają bez wpisu
    sr, config = _firma_z_trzema_fakturami(tmp_path, monkeypatch)
    dokumenty = [{"faktura_id": "1"}, {"faktura_id": "2"}, {"faktura_id": "3"}]
    podglad = _grupa_zdalnie(sr, config, dokumenty)
    assert podglad["stan"] == "odmowa"
    assert [o["kod"] for o in cast("list[dict[str, object]]", podglad["odmowa"])] == ["faktury.juz_w_ksef"]
    wykonanie = _grupa_zdalnie(sr, config, dokumenty, potwierdzam="0" * 16, przepisz="3")
    assert wykonanie["stan"] == "odmowa"
    assert _odmowy_dokumentow(wykonanie) == ["faktury.juz_w_ksef"] * 3
    assert _wiersze_grupy(config) == []


def test_zdalnie_ponowienie_tego_samego_id_grupy_oddaje_zapisany_wynik(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sr, config = _firma_z_trzema_fakturami(tmp_path, monkeypatch)
    dokumenty = [{"faktura_id": "1"}, {"faktura_id": "3"}]
    skrot = str(_grupa_zdalnie(sr, config, dokumenty)["skrot"])
    pierwsze = _grupa_zdalnie(sr, config, dokumenty, potwierdzam=skrot, przepisz="2")
    wiersze = _wiersze_grupy(config)
    ponowienie = _grupa_zdalnie(sr, config, dokumenty, potwierdzam=skrot, przepisz="2")
    assert pierwsze["stan"] == ponowienie["stan"] == "wykonane"
    assert _wiersze_grupy(config) == wiersze
    assert [d["id_polecenia"] for d in cast("list[dict[str, object]]", ponowienie["dokumenty"])] == [
        d["id_polecenia"] for d in cast("list[dict[str, object]]", pierwsze["dokumenty"])
    ]
