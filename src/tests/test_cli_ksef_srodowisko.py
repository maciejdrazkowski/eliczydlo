"""Jawny `--srodowisko` z wiersza poleceń — brama  (przełączenie
środowiska KSeF wymaga jawnego potwierdzenia, ta sama funkcja decyzji co
dialog GUI `gui.dialogi_ksef.PotwierdzenieZmianySrodowiskaDialog`,
reguła 4: „okno nie liczy niczego samo, każdy przycisk woła tę samą
funkcję co polecenie CLI").

Brama obowiązuje JEDENAŚCIE poleceń i każde z nich sięga jawnym `--srodowisko`
do KSeF albo do e-bramki JPK:

- `ksef pull`, `ksef dosylka`, `ksef identyfikator-zbiorczy`, `ksef certyfikat-wniosek`
  — ruch do KSeF,
- `faktury wystaw`, `faktury zaliczka`, `faktury rozliczenie`, `faktury koryguj`,
  `faktury wystaw-z-planu` — wysyłka faktury do KSeF,
- `jpk wyslij` i `jpk wyslij-v7k` — wysyłka do e-bramki JPK.

Test `test_kazde_polecenie_z_brama_odmawia_przed_usluga` odmawia każdemu z nich bez
potwierdzenia, zanim wywoła usługę.

Mierzy WYŁĄCZNIE bramę (`__main__._wymus_potwierdzenie_srodowiska`):
`uslugi_ksef.pull_i_zapisz`/`dosylka_i_eksportuj`, `uslugi_faktury
.wystaw_i_zaksieguj` i `uslugi_jpk.wyslij_v7m_i_zapisz` są tu podmienione
atrapą — dla ścieżki odmowy atrapa RZUCA, jeśli w ogóle zostanie
wywołana, co jest dowodem, że odmowa zatrzymuje polecenie PRZED
dotknięciem KSeF albo e-bramki, nie tylko drukuje ostrzeżenie i jedzie
dalej.

Ślad w dzienniku ma operację `ksef_srodowisko_jednorazowe`, nie
`ksef_zmiana_srodowiska`: po biegu z `--srodowisko`
`config.toml` zostaje NIETKNIĘTY, więc czytający dziennik nie ma zgadywać,
czy program dalej stoi na `prod`. Wpis powstaje PO udanym poleceniu —
tego pilnują testy odmowy, w których dziennik zostaje pusty.

Brak jawnego `--srodowisko` NIE MA wymagać `--potwierdzam-srodowisko` —
`ksef pull` bez flag chodzi z Harmonogramu Windows, czyli BEZ człowieka
(`uslugi.ksef.pull_i_zapisz`, docstring), a gdyby domyślny bieg nagle
zaczął żądać potwierdzenia, zadanie nocne przestałoby działać co noc."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import db
from eliczydlo.faktury import wystaw as faktury_wystaw
from eliczydlo.jpk.bramka import WynikWysylkiJPK
from eliczydlo.klienci import polecenia as klienci_polecenia
from eliczydlo.ksef import certyfikaty as ksef_certyfikaty
from eliczydlo.ksef.pull import WynikPull
from eliczydlo.ksef.zbiorcze import WynikZbiorczych
from eliczydlo.uslugi import faktury as uslugi_faktury
from eliczydlo.uslugi import jpk as uslugi_jpk
from eliczydlo.uslugi import ksef as uslugi_ksef
from eliczydlo.uslugi.jpk import WynikWysylkiIZapisu
from tests.conftest import NIP_TESTOWY, oznacz_podmiot

def _repo(
    tmp_path: Path, *, srodowisko_domyslne: str, jpk_srodowisko_domyslne: str | None = None
) -> Path:
    """`jpk_srodowisko_domyslne` ustawia [jpk] osobno od [ksef]; "brak" wycina klucz z configu."""
    jpk = jpk_srodowisko_domyslne or srodowisko_domyslne
    linia_jpk = "" if jpk == "brak" else f'srodowisko_domyslne = "{jpk}"\n'
    (tmp_path / "dane").mkdir()
    (tmp_path / "config.toml").write_text(
        f'[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = "schtasks"\n\n[firma]\nnip = "{NIP_TESTOWY}"\nnazwa = "Testowa"\nforma_prawna = "jdg"\n'
        "[podatnik]\n"
        'imie = "Jan"\nnazwisko = "Kowalski"\n'
        'data_urodzenia = "1990-01-01"\nemail = "test@example.com"\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-07-14\n"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        'biezace = "biezace"\n'
        '[jpk]\nkod_urzedu_skarbowego = "0202"\n'
        f"{linia_jpk}"
        f'[ksef]\nsrodowisko_domyslne = "{srodowisko_domyslne}"\n',
        encoding="utf-8",
    )
    sciezka_bazy = tmp_path / "dane" / "k.db"
    polaczenie = db.polacz(sciezka_bazy)
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie, nip=NIP_TESTOWY, nazwa="Testowa")
    polaczenie.close()
    return tmp_path

@pytest.fixture(autouse=True)
def bez_sprawdzania_zbiorczych(monkeypatch):
    """`ksef pull` sprawdza identyfikatory zbiorcze po wydruku. Testy nie wolno, by ruszyły KSeF, więc
    atrapa zwraca pusty wynik; test identyfikatorów podmienia ją na własną."""
    monkeypatch.setattr(uslugi_ksef, "uzupelnij_zbiorcze", lambda *a, **k: WynikZbiorczych())


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    return _repo(tmp_path, srodowisko_domyslne="test")

def _uruchom(repo: Path, *argv: str) -> int:
    return main(["--config", str(repo / "config.toml"), *argv])


#: Skrót pliku podany w testach wysyłki na produkcji (64 znaki szesnastkowe, dane testowe).
SKROT = "a" * 64

def _wiersz_dziennika(repo: Path):
    """Ślad jednorazowego nadpisania środowiska z CLI. Operacja jest
    OSOBNA od `ksef_zmiana_srodowiska` (trwałe przełączenie z okna
    Ustawienia); `_brak_trwalego_przelaczenia` niżej
    pilnuje, że CLI tej drugiej nazwy nie używa wcale."""
    polaczenie = db.polacz(repo / "dane" / "k.db")
    try:
        return polaczenie.execute(
            "SELECT dane_przed, dane_po FROM dziennik_zdarzen "
            "WHERE operacja = 'ksef_srodowisko_jednorazowe'"
        ).fetchone()
    finally:
        polaczenie.close()

def _brak_trwalego_przelaczenia(repo: Path) -> bool:
    polaczenie = db.polacz(repo / "dane" / "k.db")
    try:
        (ile,) = polaczenie.execute(
            "SELECT COUNT(*) FROM dziennik_zdarzen "
            "WHERE operacja = 'ksef_zmiana_srodowiska'"
        ).fetchone()
        return ile == 0
    finally:
        polaczenie.close()

def _atrapa_pull_i_zapisz(*args, **kwargs):
    raise AssertionError(
        "pull_i_zapisz nie powinien być wołany — brama miała zatrzymać polecenie wcześniej"
    )

def test_pull_srodowisko_prod_bez_flagi_odmawia(repo, capsys, monkeypatch):
    monkeypatch.setattr(uslugi_ksef, "pull_i_zapisz", _atrapa_pull_i_zapisz)

    kod = _uruchom(repo, "ksef", "pull", "--srodowisko", "prod")

    assert kod == 1
    wydruk = capsys.readouterr().out
    assert "OSTRZEŻENIE" in wydruk
    assert "ODMOWA" in wydruk
    assert "--potwierdzam-srodowisko" in wydruk
    assert _wiersz_dziennika(repo) is None

def test_pull_srodowisko_prod_z_flaga_potwierdza_i_zapisuje_slad(repo, capsys, monkeypatch):
    def _atrapa(cfg, conn, *, kontekst, srodowisko, od_daty):
        assert srodowisko == "prod"
        return WynikPull(srodowisko=srodowisko, okno_od=datetime.now(), okno_do=datetime.now())

    monkeypatch.setattr(uslugi_ksef, "pull_i_zapisz", _atrapa)

    kod = _uruchom(repo, "ksef", "pull", "--srodowisko", "prod", "--potwierdzam-srodowisko")

    assert kod == 0
    wydruk = capsys.readouterr().out
    assert "OSTRZEŻENIE" in wydruk

    wiersz = _wiersz_dziennika(repo)
    assert wiersz is not None
    dane_przed, dane_po = wiersz
    assert '"test"' in dane_przed
    assert '"prod"' in dane_po
    # CLI NIE podszywa się pod trwałe przełączenie z okna Ustawienia
    # — `config.toml` po tym biegu zostaje nietknięty.
    assert _brak_trwalego_przelaczenia(repo)

def test_pull_bez_jawnego_srodowiska_nie_wymaga_flagi_mimo_prod_domyslnego(tmp_path, capsys, monkeypatch):
    """Regres na Harmonogram Windows: konfiguracja z domyślnym `prod`
    (realny podmiot po zakończeniu testów) i polecenie BEZ `--srodowisko`
    ma jechać dalej bez żadnej flagi ani ostrzeżenia."""
    repo = _repo(tmp_path, srodowisko_domyslne="prod")

    def _atrapa(cfg, conn, *, kontekst, srodowisko, od_daty):
        assert srodowisko == "prod"
        return WynikPull(srodowisko=srodowisko, okno_od=datetime.now(), okno_do=datetime.now())

    monkeypatch.setattr(uslugi_ksef, "pull_i_zapisz", _atrapa)

    kod = _uruchom(repo, "ksef", "pull")

    assert kod == 0
    assert "OSTRZEŻENIE" not in capsys.readouterr().out
    assert _wiersz_dziennika(repo) is None

def test_pull_srodowisko_test_zgodne_z_domyslnym_nie_wymaga_flagi(repo, capsys, monkeypatch):
    def _atrapa(cfg, conn, *, kontekst, srodowisko, od_daty):
        return WynikPull(srodowisko=srodowisko, okno_od=datetime.now(), okno_do=datetime.now())

    monkeypatch.setattr(uslugi_ksef, "pull_i_zapisz", _atrapa)

    kod = _uruchom(repo, "ksef", "pull", "--srodowisko", "test")

    assert kod == 0
    assert "OSTRZEŻENIE" not in capsys.readouterr().out
    assert _wiersz_dziennika(repo) is None

def test_pull_wypisuje_bledy_identyfikatorow_zbiorczych(repo, capsys, monkeypatch):
    """C104#4. Błąd sprawdzania identyfikatorów zbiorczych ma być widoczny w wydruku CLI, a nie znikać po cichu,
    skoro pobranie samo się wykonał. Sprawdzenie idzie osobną usługą po wydrukowaniu wyniku pobrania."""

    def _pobranie(cfg, conn, *, kontekst, srodowisko, od_daty):
        return WynikPull(srodowisko=srodowisko, okno_od=datetime.now(), okno_do=datetime.now())

    def _zbiorcze(cfg, conn, *, kontekst, srodowisko, http=None):
        wynik = WynikZbiorczych()
        wynik.bledy = ["KSeF odrzucił sprawdzenie: HTTP 403"]
        return wynik

    monkeypatch.setattr(uslugi_ksef, "pull_i_zapisz", _pobranie)
    monkeypatch.setattr(uslugi_ksef, "uzupelnij_zbiorcze", _zbiorcze)

    kod = _uruchom(repo, "ksef", "pull")

    assert kod == 0
    assert "OSTRZEŻENIE (identyfikatory zbiorcze): KSeF odrzucił sprawdzenie: HTTP 403" in capsys.readouterr().out


def test_pull_wypisuje_skrot_niezgodny_osobno_od_xsd(repo, capsys, monkeypatch):
    """Faktura z niezgodnym skrótem nie jest kwarantanną XSD: wydruk ma ją w osobnej linii z powodem,
    a `--raport` wypisuje ją na liście z opisem."""

    def _atrapa(cfg, conn, *, kontekst, srodowisko, od_daty):
        wynik = WynikPull(srodowisko=srodowisko, okno_od=datetime.now(), okno_do=datetime.now())
        wynik.skrot_niezgodny = [
            "1111111111-A1: skrót nie zgadza się z KSeF; faktura nie trafiła do bazy, "
            "następne pobranie spróbuje ponownie"
        ]
        return wynik

    monkeypatch.setattr(uslugi_ksef, "pull_i_zapisz", _atrapa)

    kod = _uruchom(repo, "ksef", "pull", "--raport")

    wyjscie = capsys.readouterr().out
    assert kod == 0
    assert "kwarantanna (błąd XSD): 0" in wyjscie
    assert "skrót nie zgadza się z KSeF (bez zmian w bazie, osobno od XSD): 1" in wyjscie
    assert "  SKRÓT       1111111111-A1: skrót nie zgadza się z KSeF" in wyjscie

def test_dosylka_srodowisko_prod_bez_flagi_odmawia(repo, capsys, monkeypatch):
    def _atrapa(*args, **kwargs):
        raise AssertionError(
            "dosylka_i_eksportuj nie powinien być wołany — brama miała "
            "zatrzymać polecenie wcześniej"
        )

    monkeypatch.setattr(uslugi_ksef, "dosylka_i_eksportuj", _atrapa)

    kod = _uruchom(repo, "ksef", "dosylka", "--srodowisko", "prod")

    assert kod == 1
    wydruk = capsys.readouterr().out
    assert "OSTRZEŻENIE" in wydruk
    assert "ODMOWA" in wydruk
    assert _wiersz_dziennika(repo) is None

def test_dosylka_srodowisko_prod_z_flaga_potwierdza_i_zapisuje_slad(repo, capsys, monkeypatch):
    srodowiska: list[str] = []

    def _atrapa(*args, **kwargs):
        srodowiska.append(kwargs["srodowisko"])
        return []

    monkeypatch.setattr(uslugi_ksef, "dosylka_i_eksportuj", _atrapa)

    kod = _uruchom(repo, "ksef", "dosylka", "--srodowisko", "prod", "--potwierdzam-srodowisko")

    assert kod == 0
    # Środowisko z flagi musi dojść do usługi, a nie tylko zostać w śladzie.
    assert srodowiska == ["prod"]
    wiersz = _wiersz_dziennika(repo)
    assert wiersz is not None
    dane_przed, dane_po = wiersz
    assert '"test"' in dane_przed
    assert '"prod"' in dane_po
    assert _brak_trwalego_przelaczenia(repo)

# --- `faktury wystaw` i `jpk wyslij` — dwa polecenia, które wysyłają
# dokument do URZĘDU ---

_POZYCJA = "Usługa programistyczna:1:szt:2000.00:23"

def _argv_wystaw(*dodatkowe: str) -> tuple[str, ...]:
    """Komplet argumentów wymaganych przez `faktury wystaw` (parser ma
    dziesięć `required=True`) — treść faktury jest tu obojętna, mierzona
    jest wyłącznie brama środowiska."""
    return (
        "faktury",
        "wystaw",
        "--rok",
        "2026",
        "--miejsce",
        "Gdańsk",
        "--sprzedawca-adres-l1",
        "ul. Testowa 1",
        "--sprzedawca-adres-l2",
        "80-000 Gdańsk",
        "--nip",
        "1234563218",
        "--nazwa",
        "Nabywca",
        "--adres-l1",
        "ul. Nabywcy 2",
        "--adres-l2",
        "80-001 Gdańsk",
        "--pozycja",
        _POZYCJA,
        "--jst", "nie", "--gv", "nie", "--tryb-vat",
        "vat",
        *dodatkowe,
    )

def test_faktury_wystaw_srodowisko_prod_bez_flagi_odmawia(repo, capsys, monkeypatch):
    """`faktury wystaw --srodowisko prod` bez flagi ma stanąć PRZED
    `uslugi.faktury.wystaw_i_zaksieguj` — czyli przed zbudowaniem FA(3),
    przed numerem z puli i przed jakimkolwiek ruchem do KSeF."""

    def _atrapa(*args, **kwargs):
        raise AssertionError(
            "wystaw_i_zaksieguj nie powinien być wołany — brama miała "
            "zatrzymać polecenie wcześniej"
        )

    monkeypatch.setattr(uslugi_faktury, "wystaw_i_zaksieguj", _atrapa)

    kod = _uruchom(repo, *_argv_wystaw("--srodowisko", "prod"))

    assert kod == 1
    wydruk = capsys.readouterr().out
    assert "OSTRZEŻENIE" in wydruk
    assert "ODMOWA" in wydruk
    assert "--potwierdzam-srodowisko" in wydruk
    assert _wiersz_dziennika(repo) is None
    assert _brak_trwalego_przelaczenia(repo)

def test_faktury_wystaw_z_flaga_dochodzi_do_uslugi_a_slad_czeka_na_sukces(
    repo, capsys, monkeypatch
):
    """Dwie rzeczy naraz, bo są jedną decyzją:

    1. z `--potwierdzam-srodowisko` brama PRZEPUSZCZA — atrapa
       `wystaw_i_zaksieguj` zostaje wywołana z `srodowisko='prod'`;
    2. gdy to wywołanie PADNIE błędem domenowym, w dzienniku NIE MA
       śladu `ksef_srodowisko_jednorazowe`. To jest wprost reguła 
       („wpis PO udanym poleceniu, nie przed"): przed poprawką wpis
       powstawał w bramie i zostawał w bazie także wtedy, gdy do urzędu
       nic nie poszło."""
    wywolania: list[str | None] = []

    def _atrapa(cfg, conn, zbuduj_dane, **kwargs):
        wywolania.append(kwargs["srodowisko"])
        raise faktury_wystaw.FakturyError("atrapa: dalej nie jedziemy")

    monkeypatch.setattr(uslugi_faktury, "wystaw_i_zaksieguj", _atrapa)

    kod = _uruchom(
        repo, *_argv_wystaw("--srodowisko", "prod", "--potwierdzam-srodowisko")
    )

    assert wywolania == ["prod"]
    assert kod == 1
    assert "OSTRZEŻENIE" in capsys.readouterr().out
    assert _wiersz_dziennika(repo) is None
    assert _brak_trwalego_przelaczenia(repo)

def test_faktury_wystaw_offline_tez_przechodzi_przez_brame(repo, capsys, monkeypatch):
    """Tryb `offline` nie omija bramy: `--srodowisko` zapisane przy
    wystawieniu rozstrzyga, dokąd późniejsza `ksef dosylka` wyśle
    fakturę, więc decyzja „test czy prod" zapada TUTAJ."""

    def _atrapa(*args, **kwargs):
        raise AssertionError("brama miała zatrzymać polecenie wcześniej")

    monkeypatch.setattr(uslugi_faktury, "wystaw_i_zaksieguj", _atrapa)

    kod = _uruchom(repo, *_argv_wystaw("--srodowisko", "prod", "--tryb", "offline"))

    assert kod == 1
    assert "ODMOWA" in capsys.readouterr().out

def _atrapa_jpk_udana(cfg, conn, okres, **kwargs):
    assert kwargs["srodowisko"] == "prod"
    return WynikWysylkiIZapisu(
        okres=okres,
        srodowisko=kwargs["srodowisko"],
        wynik=WynikWysylkiJPK(
            numer_referencyjny="REF-1",
            status_kod=200,
            status_opis="OK",
            upo_ref=None,
            upo_xml=None,
        ),
        status="wyslane",
        sciezka_upo=None,
    )

def test_jpk_wyslij_srodowisko_prod_bez_flagi_odmawia(repo, capsys, monkeypatch):
    """Wysyłka JPK_V7M jest nieodwracalna i idzie do urzędu — brama musi
    stanąć przed `uslugi.jpk.wyslij_v7m_i_zapisz`, nie po niej."""

    def _atrapa(*args, **kwargs):
        raise AssertionError(
            "wyslij_v7m_i_zapisz nie powinien być wołany — brama miała "
            "zatrzymać polecenie wcześniej"
        )

    monkeypatch.setattr(uslugi_jpk, "wyslij_v7m_i_zapisz", _atrapa)

    kod = _uruchom(repo, "jpk", "wyslij", "--okres", "2026-08", "--srodowisko", "prod")

    assert kod == 1
    wydruk = capsys.readouterr().out
    assert "OSTRZEŻENIE" in wydruk
    assert "ODMOWA" in wydruk
    assert "--potwierdzam-srodowisko" in wydruk
    assert _wiersz_dziennika(repo) is None
    assert _brak_trwalego_przelaczenia(repo)

def test_jpk_wyslij_z_flaga_nie_zapisuje_sladu_ksef(repo, capsys, monkeypatch):
    """JPK ma własne środowisko (`[jpk] srodowisko_domyslne`): jednorazowe
    `--srodowisko` przy `jpk wyslij` nie tworzy śladu `ksef_srodowisko_jednorazowe`,
    bo bramka MF nie jest KSeF. Ostrzeżenie o bramce MF jest wypisane."""
    monkeypatch.setattr(uslugi_jpk, "wyslij_v7m_i_zapisz", _atrapa_jpk_udana)

    kod = _uruchom(
        repo,
        "jpk",
        "wyslij",
        "--okres",
        "2026-08",
        "--srodowisko",
        "prod",
        "--potwierdzam-srodowisko",
        "--oczekiwany-sha256",
        SKROT,
    )

    assert kod == 0
    wydruk = capsys.readouterr().out
    # Szew `dla_jpk=True` w `_zmiana_srodowiska_cli`: bez niego ostrzeżenie
    # wróciłoby do tekstu o KSeF, a testy na poziomie usługi tego nie widzą.
    assert "KSeF" not in wydruk
    assert "OSTRZEŻENIE" in wydruk
    assert _wiersz_dziennika(repo) is None
    assert _brak_trwalego_przelaczenia(repo)

def test_jpk_wyslij_bez_jawnego_srodowiska_nie_wymaga_flagi(repo, capsys, monkeypatch):
    """Regres bliźniaczy do `ksef pull`: brak `--srodowisko` = brak
    ostrzeżenia, brak flagi, brak śladu — inaczej brama zablokowałaby
    zwykłą, codzienną wysyłkę na środowisko z `config.toml`."""

    def _atrapa(cfg, conn, okres, **kwargs):
        assert kwargs["srodowisko"] == "test"
        return _atrapa_jpk_udana(cfg, conn, okres, **{**kwargs, "srodowisko": "prod"})

    monkeypatch.setattr(uslugi_jpk, "wyslij_v7m_i_zapisz", _atrapa)

    kod = _uruchom(repo, "jpk", "wyslij", "--okres", "2026-08")

    assert kod == 0
    assert "OSTRZEŻENIE" not in capsys.readouterr().out
    assert _wiersz_dziennika(repo) is None


# --- wysyłka JPK_V7K: bramka i środowisko z [jpk], nie z [ksef] (C033#6, C157#1, C205#3, C154#11)


def _wiersz_operacji(repo: Path, operacja: str):
    polaczenie = db.polacz(repo / "dane" / "k.db")
    try:
        return polaczenie.execute(
            "SELECT dane_przed, dane_po FROM dziennik_zdarzen WHERE operacja = ?", (operacja,)
        ).fetchone()
    finally:
        polaczenie.close()


def _atrapa_v7k(wywolania: list[str]):
    """Atrapa usługi V7K: zapisuje użyte środowisko, zero HTTP."""

    def _atrapa(cfg, conn, okres, **kwargs):
        wywolania.append(kwargs["srodowisko"])
        return WynikWysylkiIZapisu(
            okres=okres,
            srodowisko=kwargs["srodowisko"],
            wynik=WynikWysylkiJPK(
                numer_referencyjny="REF-V7K",
                status_kod=200,
                status_opis="OK",
                upo_ref=None,
                upo_xml=None,
            ),
            status="wyslane",
            sciezka_upo=None,
        )

    return _atrapa


def test_jpk_v7k_bez_flagi_idzie_na_bramke_z_jpk_a_nie_ksef(tmp_path, capsys, monkeypatch):
    """[ksef]=prod, [jpk]=test: wysyłka bez flagi idzie na bramkę testową z [jpk],
    z uwagą o teście i bez śladu KSeF."""
    repo = _repo(tmp_path, srodowisko_domyslne="prod", jpk_srodowisko_domyslne="test")
    wywolania: list[str] = []
    monkeypatch.setattr(uslugi_jpk, "wyslij_v7k_i_zapisz", _atrapa_v7k(wywolania))

    kod = _uruchom(repo, "jpk", "wyslij-v7k", "--okres", "2026-09")

    assert kod == 0
    assert wywolania == ["test"]
    wydruk = capsys.readouterr().out
    assert uslugi_jpk.UWAGA_SRODOWISKO_TEST in wydruk
    assert _wiersz_operacji(repo, "ksef_srodowisko_jednorazowe") is None
    assert _wiersz_operacji(repo, "jpk_srodowisko_jednorazowe") is None


def test_jpk_v7k_zmiana_do_testu_bez_potwierdzenia_odmawia_przed_wysylka(tmp_path, capsys, monkeypatch):
    """[ksef]=test, [jpk]=prod, jawny `--srodowisko test` odbiega od [jpk]: bez
    potwierdzenia odmowa i zero wywołań usługi (zero żądań HTTP)."""
    repo = _repo(tmp_path, srodowisko_domyslne="test", jpk_srodowisko_domyslne="prod")
    wywolania: list[str] = []
    monkeypatch.setattr(uslugi_jpk, "wyslij_v7k_i_zapisz", _atrapa_v7k(wywolania))

    kod = _uruchom(repo, "jpk", "wyslij-v7k", "--okres", "2026-09", "--srodowisko", "test")

    assert kod == 1
    assert wywolania == []
    wydruk = capsys.readouterr().out
    assert "ODMOWA" in wydruk
    assert "prod -> test" in wydruk
    assert _wiersz_operacji(repo, "jpk_srodowisko_jednorazowe") is None


def test_jpk_v7k_z_potwierdzeniem_zapisuje_slad_jpk_nie_ksef(tmp_path, capsys, monkeypatch):
    """Ten sam bieg z `--potwierdzam-srodowisko` przechodzi, a ślad idzie pod operacją
    JPK z parą [jpk]-punkt odniesienia -> użyte środowisko, nie pod operacją KSeF."""
    repo = _repo(tmp_path, srodowisko_domyslne="test", jpk_srodowisko_domyslne="prod")
    wywolania: list[str] = []
    monkeypatch.setattr(uslugi_jpk, "wyslij_v7k_i_zapisz", _atrapa_v7k(wywolania))

    kod = _uruchom(
        repo,
        "jpk",
        "wyslij-v7k",
        "--okres",
        "2026-09",
        "--srodowisko",
        "test",
        "--potwierdzam-srodowisko",
    )

    assert kod == 0
    assert wywolania == ["test"]
    assert uslugi_jpk.UWAGA_SRODOWISKO_TEST in capsys.readouterr().out
    przed, po = _wiersz_operacji(repo, "jpk_srodowisko_jednorazowe")
    assert json.loads(przed) == {"srodowisko": "prod"}
    assert json.loads(po) == {"srodowisko": "test"}
    assert _wiersz_operacji(repo, "ksef_srodowisko_jednorazowe") is None


def test_jpk_v7k_prod_bez_flagi_przy_jpk_test_odmawia(tmp_path, capsys, monkeypatch):
    """[jpk]=test, jawny `--srodowisko prod` bez potwierdzenia: odmowa przed usługą,
    zero wywołań, brak śladu."""
    repo = _repo(tmp_path, srodowisko_domyslne="test", jpk_srodowisko_domyslne="test")
    wywolania: list[str] = []
    monkeypatch.setattr(uslugi_jpk, "wyslij_v7k_i_zapisz", _atrapa_v7k(wywolania))

    kod = _uruchom(repo, "jpk", "wyslij-v7k", "--okres", "2026-09", "--srodowisko", "prod")

    assert kod == 1
    assert wywolania == []
    assert "ODMOWA" in capsys.readouterr().out
    assert _wiersz_operacji(repo, "jpk_srodowisko_jednorazowe") is None


def test_jpk_v7k_brak_klucza_jpk_odmawia_przed_wysylka(tmp_path, capsys, monkeypatch):
    """Brak `[jpk] srodowisko_domyslne` przy ustawionym `[ksef]`: program nie dziedziczy
    [ksef] i odmawia z nazwą klucza, zanim cokolwiek wyjdzie."""
    repo = _repo(tmp_path, srodowisko_domyslne="test", jpk_srodowisko_domyslne="brak")
    wywolania: list[str] = []
    monkeypatch.setattr(uslugi_jpk, "wyslij_v7k_i_zapisz", _atrapa_v7k(wywolania))

    kod = _uruchom(repo, "jpk", "wyslij-v7k", "--okres", "2026-09")

    assert kod == 1
    assert wywolania == []
    assert "srodowisko_domyslne" in capsys.readouterr().out


def test_jpk_v7k_odwrotna_konfiguracja_bez_flag_idzie_na_jpk_a_nie_ksef(tmp_path, capsys, monkeypatch):
    """C154#11: [ksef]=test, [jpk]=prod, bez `--srodowisko`: wysyłka idzie na środowisko
    z [jpk] (prod), bez odmowy, bez uwagi o teście i bez śladu jednorazowego."""
    repo = _repo(tmp_path, srodowisko_domyslne="test", jpk_srodowisko_domyslne="prod")
    wywolania: list[str] = []
    monkeypatch.setattr(uslugi_jpk, "wyslij_v7k_i_zapisz", _atrapa_v7k(wywolania))

    kod = _uruchom(repo, "jpk", "wyslij-v7k", "--okres", "2026-09", "--oczekiwany-sha256", SKROT)

    assert kod == 0
    assert wywolania == ["prod"]
    wydruk = capsys.readouterr().out
    assert "ODMOWA" not in wydruk
    assert uslugi_jpk.UWAGA_SRODOWISKO_TEST not in wydruk
    assert _wiersz_operacji(repo, "jpk_srodowisko_jednorazowe") is None
    assert _wiersz_operacji(repo, "ksef_srodowisko_jednorazowe") is None


# --- wysyłka JPK_V7M (`jpk wyslij`): środowisko z [jpk], ślad jednorazowy pod operacją JPK ---


def test_jpk_wyslij_z_flaga_zapisuje_slad_jpk_test_na_prod(repo, capsys, monkeypatch):
    """[jpk]=test (repo), jawny `--srodowisko prod` z potwierdzeniem: udana wysyłka V7M
    zostawia ślad `jpk_srodowisko_jednorazowe` z parą test -> prod, a nie ślad KSeF."""
    monkeypatch.setattr(uslugi_jpk, "wyslij_v7m_i_zapisz", _atrapa_jpk_udana)

    kod = _uruchom(
        repo,
        "jpk",
        "wyslij",
        "--okres",
        "2026-11",
        "--srodowisko",
        "prod",
        "--potwierdzam-srodowisko",
        "--oczekiwany-sha256",
        SKROT,
    )

    assert kod == 0
    przed, po = _wiersz_operacji(repo, "jpk_srodowisko_jednorazowe")
    assert json.loads(przed) == {"srodowisko": "test"}
    assert json.loads(po) == {"srodowisko": "prod"}
    assert _wiersz_operacji(repo, "ksef_srodowisko_jednorazowe") is None


def test_jpk_wyslij_wysylka_poszla_a_zapis_upo_nie_slad_zostaje(repo, capsys, monkeypatch):
    """Wpis i wysyłka są w bazie, a zapis pliku UPO padł (`PlikWynikuError`): deklaracja
    jest już w urzędzie na `prod`, więc ślad jednorazowego środowiska zostaje, a polecenie kończy się kodem 1."""
    from eliczydlo.core.plik_wyniku import PlikWynikuError

    def _atrapa(cfg, conn, okres, **kwargs):
        raise PlikWynikuError(wpis_id=1, sciezka=Path("upo.xml"), przyczyna="test")

    monkeypatch.setattr(uslugi_jpk, "wyslij_v7m_i_zapisz", _atrapa)

    kod = _uruchom(
        repo,
        "jpk",
        "wyslij",
        "--okres",
        "2026-11",
        "--srodowisko",
        "prod",
        "--potwierdzam-srodowisko",
        "--oczekiwany-sha256",
        SKROT,
    )

    assert kod == 1
    assert "BŁĄD" in capsys.readouterr().out
    przed, po = _wiersz_operacji(repo, "jpk_srodowisko_jednorazowe")
    assert json.loads(przed) == {"srodowisko": "test"}
    assert json.loads(po) == {"srodowisko": "prod"}


def test_jpk_wyslij_bez_flagi_idzie_na_jpk_gdy_ksef_prod(tmp_path, capsys, monkeypatch):
    """[ksef]=prod, [jpk]=test, bez `--srodowisko`: V7M idzie na bramkę z [jpk] (test),
    z uwagą o teście, bez bramy i bez śladu. Regresja `cfg.jpk_srodowisko_domyslne` ->
    `cfg.ksef_srodowisko_domyslne` musi tu wywrócić test."""
    repo = _repo(tmp_path, srodowisko_domyslne="prod", jpk_srodowisko_domyslne="test")
    wywolania: list[str] = []
    # `_atrapa_v7k` zwraca ten sam kształt wyniku co V7M i zapisuje środowisko z wywołania.
    monkeypatch.setattr(uslugi_jpk, "wyslij_v7m_i_zapisz", _atrapa_v7k(wywolania))

    kod = _uruchom(repo, "jpk", "wyslij", "--okres", "2026-11")

    assert kod == 0
    assert wywolania == ["test"]
    wydruk = capsys.readouterr().out
    assert "OSTRZEŻENIE" not in wydruk
    assert uslugi_jpk.UWAGA_SRODOWISKO_TEST in wydruk
    assert _wiersz_operacji(repo, "jpk_srodowisko_jednorazowe") is None
    assert _wiersz_operacji(repo, "ksef_srodowisko_jednorazowe") is None


def _zatrzymaj_usluge(nazwa: str):
    def _atrapa(*args, **kwargs):
        raise AssertionError(
            f"{nazwa} nie powinien być wołany — brama miała zatrzymać polecenie wcześniej"
        )

    return _atrapa


_ARGV_ZALICZKA = (
    "--rok", "2026",
    "--miejsce", "Gdańsk",
    "--sprzedawca-adres-l1", "ul. Testowa 1",
    "--sprzedawca-adres-l2", "80-000 Gdańsk",
    "--nip", "1234563218",
    "--nazwa", "Nabywca",
    "--adres-l1", "ul. Nabywcy 2",
    "--adres-l2", "80-001 Gdańsk",
    "--pozycja", _POZYCJA,
    "--jst", "nie", "--gv", "nie",
    "--tryb-vat", "vat",
)

_PRZYPADKI_BRAMY = [
    pytest.param(("ksef", "pull", "--srodowisko", "prod"), (uslugi_ksef, "pull_i_zapisz"), id="ksef-pull"),
    pytest.param(
        ("ksef", "dosylka", "--srodowisko", "prod"), (uslugi_ksef, "dosylka_i_eksportuj"), id="ksef-dosylka"
    ),
    pytest.param(
        ("ksef", "identyfikator-zbiorczy", "--faktura", "1", "--faktura", "2", "--srodowisko", "prod"),
        (uslugi_ksef, "generuj_identyfikator_zbiorczy"),
        id="ksef-identyfikator-zbiorczy",
    ),
    pytest.param(
        ("ksef", "certyfikat-wniosek", "--typ", "authentication", "--nazwa", "licencja-test-1",
         "--srodowisko", "demo"),
        (ksef_certyfikaty, "zloz_i_zapisz"),
        id="ksef-certyfikat-wniosek",
    ),
    pytest.param(
        _argv_wystaw("--srodowisko", "prod"), (uslugi_faktury, "wystaw_i_zaksieguj"), id="faktury-wystaw"
    ),
    pytest.param(
        ("faktury", "zaliczka", *_ARGV_ZALICZKA, "--kwota-zaplaty", "1230.00", "--stawka", "23",
         "--data-otrzymania", "2026-08-01", "--srodowisko", "prod"),
        (klienci_polecenia, "wystaw_zaliczke_lub_rozliczenie"),
        id="faktury-zaliczka",
    ),
    pytest.param(
        ("faktury", "rozliczenie", *_ARGV_ZALICZKA, "--zaliczka", "ZAL/2026/1", "--srodowisko", "prod"),
        (klienci_polecenia, "wystaw_zaliczke_lub_rozliczenie"),
        id="faktury-rozliczenie",
    ),
    pytest.param(
        ("faktury", "koryguj", "--faktura", "FV/2026/2", "--pozycja", "1:900.00", "--przyczyna", "Test",
         "--typ-korekty", "1", "--srodowisko", "prod"),
        (uslugi_faktury, "koryguj_i_zaksieguj"),
        id="faktury-koryguj",
    ),
    pytest.param(
        ("faktury", "wystaw-z-planu", "--plan", "1", "--srodowisko", "prod"),
        (klienci_polecenia, "wystaw_fakture_z_planu"),
        id="faktury-wystaw-z-planu",
    ),
    pytest.param(
        ("jpk", "wyslij", "--okres", "2026-11", "--srodowisko", "prod"),
        (uslugi_jpk, "wyslij_v7m_i_zapisz"),
        id="jpk-wyslij",
    ),
    pytest.param(
        ("jpk", "wyslij-v7k", "--okres", "2026-09", "--srodowisko", "prod"),
        (uslugi_jpk, "wyslij_v7k_i_zapisz"),
        id="jpk-wyslij-v7k",
    ),
]

@pytest.mark.parametrize(("argv", "usluga"), _PRZYPADKI_BRAMY)
def test_kazde_polecenie_z_brama_odmawia_przed_usluga(repo, capsys, monkeypatch, argv, usluga):
    """Jedenaście poleceń z bramą: `--srodowisko prod` przy domyślnym `test` bez
    `--potwierdzam-srodowisko` kończy się kodem 1 z odmową, nie woła usługi
    i nie zostawia śladu. Polecenie bez bramy nie przejdzie tego testu."""
    modul, nazwa = usluga
    monkeypatch.setattr(modul, nazwa, _zatrzymaj_usluge(nazwa))

    kod = _uruchom(repo, *argv)

    assert kod == 1
    wydruk = capsys.readouterr().out
    assert "ODMOWA" in wydruk
    assert "--potwierdzam-srodowisko" in wydruk
    assert _wiersz_dziennika(repo) is None


def test_jpk_wyslij_bez_flagi_idzie_na_jpk_gdy_ksef_test(tmp_path, capsys, monkeypatch):
    """[ksef]=test, [jpk]=prod, bez `--srodowisko`: V7M idzie na bramkę z [jpk] (prod),
    bez ostrzeżenia i bez śladu."""
    repo = _repo(tmp_path, srodowisko_domyslne="test", jpk_srodowisko_domyslne="prod")
    wywolania: list[str] = []
    monkeypatch.setattr(uslugi_jpk, "wyslij_v7m_i_zapisz", _atrapa_v7k(wywolania))

    kod = _uruchom(repo, "jpk", "wyslij", "--okres", "2026-11", "--oczekiwany-sha256", SKROT)

    assert kod == 0
    assert wywolania == ["prod"]
    wydruk = capsys.readouterr().out
    assert "OSTRZEŻENIE" not in wydruk
    assert uslugi_jpk.UWAGA_SRODOWISKO_TEST not in wydruk
    assert _wiersz_operacji(repo, "jpk_srodowisko_jednorazowe") is None
    assert _wiersz_operacji(repo, "ksef_srodowisko_jednorazowe") is None


def _atrapa_z_skrotem(przekazane: list[str]):
    """Atrapa V7M, która zapisuje skrót przekazany do usługi i zwraca udaną wysyłkę jak `_atrapa_jpk_udana`."""

    def _atrapa(cfg, conn, okres, **kwargs):
        przekazane.append(kwargs["oczekiwany_sha256"])
        return _atrapa_jpk_udana(cfg, conn, okres, **kwargs)

    return _atrapa


def _atrapa_v7k_z_skrotem(przekazane: list[str]):
    """Atrapa V7K z zapisem skrótu, tak jak `_atrapa_z_skrotem`, ale na drodze kwartalnej."""

    def _atrapa(cfg, conn, okres, **kwargs):
        przekazane.append(kwargs["oczekiwany_sha256"])
        return _atrapa_v7k([])(cfg, conn, okres, **kwargs)

    return _atrapa


def test_jpk_wyslij_prod_bez_skrotu_odmawia_przed_usluga(repo, capsys, monkeypatch):
    """Na produkcji `jpk wyslij` bez `--oczekiwany-sha256` odmawia, zanim cokolwiek pójdzie do urzędu. Bez skrótu
    nie wiadomo, który plik człowiek potwierdził. Odmowa nie zostawia śladu jednorazowego środowiska."""
    wywolania: list[str] = []
    monkeypatch.setattr(uslugi_jpk, "wyslij_v7m_i_zapisz", _atrapa_z_skrotem(wywolania))

    kod = _uruchom(repo, "jpk", "wyslij", "--okres", "2026-08", "--srodowisko", "prod", "--potwierdzam-srodowisko")

    assert kod == 1
    assert wywolania == []
    assert "--oczekiwany-sha256" in capsys.readouterr().out
    assert _wiersz_operacji(repo, "jpk_srodowisko_jednorazowe") is None


def test_jpk_v7k_prod_bez_skrotu_odmawia_przed_usluga(tmp_path, capsys, monkeypatch):
    """`jpk wyslij-v7k` na produkcji (środowisko z `[jpk]`) bez skrótu odmawia przed usługą tak samo jak V7M."""
    repo = _repo(tmp_path, srodowisko_domyslne="test", jpk_srodowisko_domyslne="prod")
    wywolania: list[str] = []
    monkeypatch.setattr(uslugi_jpk, "wyslij_v7k_i_zapisz", _atrapa_v7k_z_skrotem(wywolania))

    kod = _uruchom(repo, "jpk", "wyslij-v7k", "--okres", "2026-09")

    assert kod == 1
    assert wywolania == []
    assert "--oczekiwany-sha256" in capsys.readouterr().out


def test_jpk_wyslij_prod_ze_skrotem_podaje_go_do_uslugi(repo, monkeypatch):
    """Skrót z opcji idzie do usługi bez zmian. To ona porównuje go z plikiem na dysku przed wierszem próby."""
    przekazane: list[str] = []
    monkeypatch.setattr(uslugi_jpk, "wyslij_v7m_i_zapisz", _atrapa_z_skrotem(przekazane))

    kod = _uruchom(
        repo,
        "jpk",
        "wyslij",
        "--okres",
        "2026-08",
        "--srodowisko",
        "prod",
        "--potwierdzam-srodowisko",
        "--oczekiwany-sha256",
        SKROT,
    )

    assert kod == 0
    assert przekazane == [SKROT]


def test_jpk_v7k_prod_ze_skrotem_podaje_go_do_uslugi(tmp_path, monkeypatch):
    repo = _repo(tmp_path, srodowisko_domyslne="test", jpk_srodowisko_domyslne="prod")
    przekazane: list[str] = []
    monkeypatch.setattr(uslugi_jpk, "wyslij_v7k_i_zapisz", _atrapa_v7k_z_skrotem(przekazane))

    kod = _uruchom(repo, "jpk", "wyslij-v7k", "--okres", "2026-09", "--oczekiwany-sha256", SKROT)

    assert kod == 0
    assert przekazane == [SKROT]


def test_pull_bez_raport_pokazuje_zdanie_o_fakturze_nieznanego_rodzaju(repo, capsys, monkeypatch):
    """Faktura o nieznanym rodzaju nie trafiła do bazy. Użytkownik ma to zobaczyć także bez `--raport`, z numerem KSeF
    i powodem, a nie tylko w liczniku."""
    opis = "1111111111-N1: KSeF podał nieznany rodzaj faktury 'Nowy'; faktura nie trafiła do bazy."

    def _atrapa(cfg, conn, *, kontekst, srodowisko, od_daty):
        wynik = WynikPull(srodowisko=srodowisko, okno_od=datetime.now(), okno_do=datetime.now())
        wynik.nieznany_rodzaj = [opis]
        return wynik

    monkeypatch.setattr(uslugi_ksef, "pull_i_zapisz", _atrapa)

    kod = _uruchom(repo, "ksef", "pull")

    wyjscie = capsys.readouterr().out
    assert kod == 0
    assert "nieznany rodzaj faktury (nie wstawiono): 1" in wyjscie
    assert f"NIEZNANY RODZAJ {opis}" in wyjscie
    assert "konflikt z rejestrem dokumentów (nie wstawiono): 0" in wyjscie
