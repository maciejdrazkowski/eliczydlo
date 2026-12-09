"""Jawny `--srodowisko` z wiersza poleceń — brama  (przełączenie
środowiska KSeF wymaga jawnego potwierdzenia, ta sama funkcja decyzji co
dialog GUI `gui.dialogi_ksef.PotwierdzenieZmianySrodowiskaDialog`,
reguła 4: „okno nie liczy niczego samo, każdy przycisk woła tę samą
funkcję co polecenie CLI").

Brama obowiązuje CZTERY polecenia, nie dwa:
Wcześniej brama wisiała tylko na `ksef pull` i `ksef dosylka`, a dokument
i docstringi twierdziły, że luka CLI jest zamknięta.

- `ksef pull` i `ksef dosylka` — ruch do KSeF w obie strony,
- `faktury wystaw` i `jpk wyslij` — JEDYNE dwa polecenia, które wysyłają
  dokument do urzędu.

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

from datetime import datetime
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import db
from eliczydlo.faktury import wystaw as faktury_wystaw
from eliczydlo.jpk.bramka import WynikWysylkiJPK
from eliczydlo.ksef.pull import WynikPull
from eliczydlo.uslugi import faktury as uslugi_faktury
from eliczydlo.uslugi import jpk as uslugi_jpk
from eliczydlo.uslugi import ksef as uslugi_ksef
from eliczydlo.uslugi.jpk import WynikWysylkiIZapisu
from tests.conftest import NIP_TESTOWY, oznacz_podmiot

def _repo(tmp_path: Path, *, srodowisko_domyslne: str) -> Path:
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
        f'srodowisko_domyslne = "{srodowisko_domyslne}"\n'
        f'[ksef]\nsrodowisko_domyslne = "{srodowisko_domyslne}"\n',
        encoding="utf-8",
    )
    sciezka_bazy = tmp_path / "dane" / "k.db"
    polaczenie = db.polacz(sciezka_bazy)
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie, nip=NIP_TESTOWY, nazwa="Testowa")
    polaczenie.close()
    return tmp_path

@pytest.fixture
def repo(tmp_path: Path) -> Path:
    return _repo(tmp_path, srodowisko_domyslne="test")

def _uruchom(repo: Path, *argv: str) -> int:
    return main(["--config", str(repo / "config.toml"), *argv])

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
    monkeypatch.setattr(uslugi_ksef, "dosylka_i_eksportuj", lambda *a, **k: [])

    kod = _uruchom(repo, "ksef", "dosylka", "--srodowisko", "prod", "--potwierdzam-srodowisko")

    assert kod == 0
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
        "--tryb-vat",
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
