"""Kolejka zadań i worker.

Piaskownica: baza pod `tmp_path`, adapter podmieniony w
`klienci.polecenia` na funkcję testową (bez sieci), a asercje idą na
wiersze `kolejka_zadan` i `dziennik_zdarzen`."""

from __future__ import annotations

import email.message
import os
import shutil
import sqlite3
import subprocess
import sys
from datetime import date
from pathlib import Path
from typing import Any, NamedTuple

import pytest

from eliczydlo.bledy import BazaError, KolejkaError, KonfiguracjaError
from eliczydlo.core import backup as core_backup
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.faktury import numeracja
from eliczydlo.klienci import polecenia, sesja
from eliczydlo.uslugi import kolejka, rejestr_podmiotow
from eliczydlo.worker import __main__ as worker_main
from eliczydlo.worker import petla, rodzaje
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot

TOKEN = "a" * 32


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "dane").mkdir()
    (tmp_path / "config.toml").write_text(
        f'[firma]\nnip = "{NIP_TESTOWY}"\nnazwa = "Testowa"\nforma_prawna = "jdg"\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-01-01\n"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        'biezace = "biezace"\n'
        '[ksef]\nsrodowisko_domyslne = "test"\n'
        "[baza]\nmigracja_przy_starcie = true\n"
        "[kolejka]\nlimit_porzucenia_s = 600\nodstep_s = 0.01\n",
        encoding="utf-8",
        newline="\n",
    )
    conn = db.polacz(tmp_path / "dane" / "k.db")
    db.migruj(conn)
    oznacz_podmiot(conn)
    conn.close()
    return tmp_path


@pytest.fixture
def cfg(repo: Path):
    return core_config.wczytaj(sciezka_config=str(repo / "config.toml"))


@pytest.fixture
def conn(cfg):
    polaczenie = sesja.otworz_baze(cfg, zrodlo="test", tryb_migracji="wedlug_configu")
    yield polaczenie
    polaczenie.close()


def _liczba(conn: sqlite3.Connection, sql: str, *parametry: object) -> int:
    return int(conn.execute(sql, parametry).fetchone()[0])


# --- uslugi.kolejka ---------------------------------------------------


def test_ten_sam_token_dwa_razy_to_jedno_zadanie_i_jeden_wpis(conn):
    """ dla operacji sieciowej."""
    parametry = {"nip": "5250001009", "na_dzien": "2026-09-30"}
    pierwsze = kolejka.zlec(conn, TOKEN, "kontrahent_sprawdz", parametry, kontekst=kontekst_testowy())
    drugie = kolejka.zlec(conn, TOKEN, "kontrahent_sprawdz", parametry, kontekst=kontekst_testowy())

    assert pierwsze.id == drugie.id
    assert _liczba(conn, "SELECT COUNT(*) FROM kolejka_zadan") == 1
    assert _liczba(conn, "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'kolejka_zlecono'") == 1
    assert _liczba(conn, "SELECT COUNT(*) FROM kolejka_zadan WHERE entity_id = ?", NIP_TESTOWY) == 1


def test_ten_sam_token_z_innymi_danymi_to_konflikt(conn):
    kolejka.zlec(conn, TOKEN, "kontrahent_sprawdz", {"nip": "1", "na_dzien": "2026-09-30"}, kontekst=kontekst_testowy())
    with pytest.raises(KolejkaError):
        kolejka.zlec(conn, TOKEN, "kontrahent_sprawdz", {"nip": "2", "na_dzien": "2026-09-30"}, kontekst=kontekst_testowy())


@pytest.mark.parametrize(
    ("rodzaj", "parametry", "wyjatek"),
    [
        ("nieznany", {}, KolejkaError),
        ("faktura_wystaw", {}, KolejkaError),
        ("kontrahent_sprawdz", {"nip": "1"}, KolejkaError),
        ("kontrahent_sprawdz", {"nip": "1", "na_dzien": "30.09.2026"}, KolejkaError),
        ("kontrahent_sprawdz", {"nip": "1", "na_dzien": "2026-09-30", "x": 1}, KolejkaError),
        ("ksef_rozstrzygnij_probe", {"proba_id": "7"}, KolejkaError),
    ],
)
def test_zlec_odmawia_przy_przyjeciu_bez_wiersza(conn, rodzaj, parametry, wyjatek):
    with pytest.raises(wyjatek):
        kolejka.zlec(conn, TOKEN, rodzaj, parametry, kontekst=kontekst_testowy())
    assert _liczba(conn, "SELECT COUNT(*) FROM kolejka_zadan") == 0


PARAMETRY_FAKTURY = {
    "rok": 2026,
    "nabywca_nip": "1122003046",
    "srodowisko": "test",
    "pola": {"nabywca_nazwa": "Odbiorca", "usluga_budowlana": False, "adres": None},
    "pozycje": [{"nazwa": "Usługa", "ilosc": "1", "cena_netto": "100,00", "zalacznik_15": False}],
    "potwierdzono_9a": False,
}


def test_zadekretuj_zakup_zaliczkowy_zlecenie_bez_konta_kosztu(conn):
    """Faktura ZAL nie ma konta kosztu, więc zlecenie z samym kontem zaliczek przechodzi. Lista zaliczek
    do rozliczenia wraca jako krotka, tak jak wchodzi do adaptera.

    Dane fikcyjne: faktura 3, zaliczki id 7 i 9, konto zaliczek 221. Przed poprawką zlecenie odmawia
    brakiem pola `konto_kosztu`."""
    parametry = {
        "faktura_zakupu_id": 3,
        "termin": "2027-01-15",
        "odliczenie": "pelne",
        "srodek_trwaly": False,
        "konto_zaliczek": "221",
        "zaliczki": [7, 9],
    }
    zadanie = kolejka.zlec(conn, TOKEN, "faktura_zakup_zadekretuj", parametry, kontekst=kontekst_testowy())
    wynik = kolejka.argumenty("faktura_zakup_zadekretuj", zadanie.parametry)
    assert "konto_kosztu" not in wynik
    assert wynik["konto_zaliczek"] == "221"
    assert tuple(wynik["zaliczki"]) == (7, 9)


def test_faktura_wystaw_przyjmuje_napisy_formularza_i_zwraca_je_bez_zmian(conn):
    zadanie = kolejka.zlec(conn, TOKEN, "faktura_wystaw", PARAMETRY_FAKTURY, kontekst=kontekst_testowy())
    assert zadanie.rodzaj == "faktura_wystaw" and zadanie.stan == "oczekuje"
    assert kolejka.argumenty("faktura_wystaw", zadanie.parametry) == PARAMETRY_FAKTURY


@pytest.mark.parametrize(
    "zmiana",
    [
        {"pozycje": []},  # pusta lista pozycji
        {"pozycje": [{"ilosc": 1.5}]},  # liczba JSON zamiast napisu
        {"pola": {"x": 1}},  # liczba w obiekcie
        {"pola": {"x": {"y": "z"}}},  # zagnieżdżony obiekt
        {"pola": ["a"]},  # lista zamiast obiektu
        {"potwierdzono_9a": "tak"},  # napis zamiast wartości logicznej
        {"rok": True},  # wartość logiczna zamiast liczby
    ],
)
def test_faktura_wystaw_odmawia_zlych_typow_parametrow(conn, zmiana):
    with pytest.raises(KolejkaError):
        kolejka.zlec(conn, TOKEN, "faktura_wystaw", {**PARAMETRY_FAKTURY, **zmiana}, kontekst=kontekst_testowy())
    assert _liczba(conn, "SELECT COUNT(*) FROM kolejka_zadan") == 0


def test_kwota_idzie_jako_napis_a_adapter_dostaje_kwote():
    wynik = kolejka.argumenty(
        "rachunek_dostawcy_sprawdz", {"nip": "1", "rachunek": "PL1", "kwota": "15 000,50"}
    )
    assert str(wynik["kwota"]) == "15000.50"
    for zla in (15000.5, "abc", "", True):
        with pytest.raises(KolejkaError):
            kolejka.argumenty("rachunek_dostawcy_sprawdz", {"nip": "1", "rachunek": "PL1", "kwota": zla})


def test_argumenty_zamienia_typy():
    assert kolejka.argumenty(
        "rachunek_dostawcy_sprawdz",
        {"nip": "1", "rachunek": "PL1", "na_dzien": "2026-09-30", "faktura_zakupu_id": None},
    ) == {"nip": "1", "rachunek": "PL1", "na_dzien": date(2026, 9, 30)}
    assert kolejka.argumenty("backup_wyslij", {"zrzut": "dane/backup/z.db"}) == {
        "zrzut": Path("dane/backup/z.db")
    }


def test_faktura_email_przyjmuje_odbiorcow_jako_liste_napisow():
    wynik = kolejka.argumenty("faktura_email", {"faktura_id": 5, "odbiorcy": ["a@example.test", "b@example.test"]})
    assert wynik == {"faktura_id": 5, "odbiorcy": ("a@example.test", "b@example.test")}
    assert kolejka.argumenty("faktura_email", {"faktura_id": 5, "odbiorcy": ["a@example.test"], "tresc": None}) == {
        "faktura_id": 5,
        "odbiorcy": ("a@example.test",),
    }


@pytest.mark.parametrize(
    "parametry",
    [
        {"faktura_id": 5},  # brak odbiorców
        {"faktura_id": 5, "odbiorcy": []},  # pusta lista
        {"faktura_id": 5, "odbiorcy": ["a@example.test", ""]},  # pusty adres na liście
        {"faktura_id": 5, "odbiorcy": ["a@example.test", 2]},  # liczba zamiast adresu
        {"odbiorcy": ["a@example.test"]},  # brak numeru faktury
    ],
)
def test_faktura_email_odmawia_zlych_parametrow(parametry):
    with pytest.raises(KolejkaError):
        kolejka.argumenty("faktura_email", parametry)


def test_pobierz_nastepne_bierze_najstarsze_i_tylko_raz(conn):
    for i in range(2):
        kolejka.zlec(conn, f"{i}" * 20, "backup_pliki", {}, kontekst=kontekst_testowy())
    pierwsze = kolejka.pobierz_nastepne(conn, kontekst=kontekst_testowy())
    drugie = kolejka.pobierz_nastepne(conn, kontekst=kontekst_testowy())
    assert pierwsze is not None and drugie is not None
    assert (pierwsze.token_operacji, pierwsze.stan) == ("0" * 20, "w_toku")
    assert drugie.id != pierwsze.id
    assert kolejka.pobierz_nastepne(conn, kontekst=kontekst_testowy()) is None


def test_zakoncz_dwa_razy_to_odmowa(conn):
    kolejka.zlec(conn, TOKEN, "backup_pliki", {}, kontekst=kontekst_testowy())
    zadanie = kolejka.pobierz_nastepne(conn, kontekst=kontekst_testowy())
    assert zadanie is not None
    kolejka.zakoncz(conn, zadanie.id, wynik={"ok": True}, kontekst=kontekst_testowy())
    with pytest.raises(KolejkaError):
        kolejka.zakoncz(conn, zadanie.id, blad="drugi raz", kontekst=kontekst_testowy())
    stan = kolejka.stan(conn, TOKEN)
    assert stan is not None and stan.wynik == {"ok": True}


def test_swieze_zadanie_w_toku_nie_jest_porzucane(conn):
    # Ręcznie: limit 600 s. Zadanie wzięte przed chwilą ma wiek bliski 0 s, czyli jest młodsze niż limit. Zapytanie
    # zwraca wtedy pustą krotkę, a zadanie zostaje w_toku. Bez warunku na rozpoczeto_ts zwróciłoby je.
    kolejka.zlec(conn, TOKEN, "backup_pliki", {}, kontekst=kontekst_testowy())
    zadanie = kolejka.pobierz_nastepne(conn, kontekst=kontekst_testowy())
    assert zadanie is not None

    assert kolejka.porzuc_przeterminowane(conn, limit_sekund=600, kontekst=kontekst_testowy()) == ()
    assert conn.execute("SELECT stan FROM kolejka_zadan WHERE id = ?", (zadanie.id,)).fetchone() == ("w_toku",)


def test_porzucone_wraca_jako_blad_bez_ponawiania(conn):
    kolejka.zlec(conn, TOKEN, "backup_pliki", {}, kontekst=kontekst_testowy())
    zadanie = kolejka.pobierz_nastepne(conn, kontekst=kontekst_testowy())
    assert zadanie is not None
    conn.execute(
        "UPDATE kolejka_zadan SET rozpoczeto_ts = '2020-01-01T00:00:00.000Z' WHERE id = ?",
        (zadanie.id,),
    )
    conn.commit()

    assert kolejka.porzuc_przeterminowane(conn, limit_sekund=600, kontekst=kontekst_testowy()) == (
        zadanie.id,
    )
    stan = kolejka.stan(conn, TOKEN)
    assert stan is not None and stan.stan == "blad"
    assert "porzucone" in str(stan.wynik)
    assert kolejka.pobierz_nastepne(conn, kontekst=kontekst_testowy()) is None
    assert _liczba(conn, "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'kolejka_porzucono'") == 1


def test_zalegle_oczekujace_przechodza_w_blad_a_swieze_zostaja(conn):
    stare = kolejka.zlec(conn, TOKEN, "backup_pliki", {}, kontekst=kontekst_testowy())
    conn.execute(
        "UPDATE kolejka_zadan SET zlecono_ts = strftime('%Y-%m-%dT%H:%M:%fZ', 'now', '-2 days') WHERE id = ?",
        (stare.id,),
    )
    kolejka.zlec(conn, "b" * 32, "backup_pliki", {}, kontekst=kontekst_testowy())
    conn.commit()

    assert kolejka.porzuc_zalegle_oczekujace(conn, limit_sekund=600, kontekst=kontekst_testowy()) == (stare.id,)
    stan = kolejka.stan(conn, TOKEN)
    assert stan is not None and stan.stan == "blad"
    assert "worker nie obsługiwał tej firmy" in str(stan.wynik)
    swiezy = kolejka.stan(conn, "b" * 32)
    assert swiezy is not None and swiezy.stan == "oczekuje"
    assert _liczba(
        conn,
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'kolejka_porzucono' AND dane_przed = ?",
        '{"stan": "oczekuje"}',
    ) == 1


def test_zalegle_odmawia_limitu_niedodatniego(conn):
    with pytest.raises(KolejkaError, match="dodatni"):
        kolejka.porzuc_zalegle_oczekujace(conn, limit_sekund=0, kontekst=kontekst_testowy())


# --- worker -----------------------------------------------------------


def test_zlecenie_worker_wynik_w_bazie_i_dzienniku(cfg, conn, monkeypatch):
    wywolania = []

    def falszywy_adapter(cfg_, conn_, nip, na_dzien, *, kontekst, client=None):
        wywolania.append((nip, na_dzien, kontekst.source, kontekst.command_id))
        return {"nip": nip, "status": "czynny", "na_dzien": na_dzien}

    monkeypatch.setattr(polecenia, "sprawdz_kontrahenta", falszywy_adapter)
    zlecenie = kolejka.zlec(
        conn, TOKEN, "kontrahent_sprawdz", {"nip": "5250001009", "na_dzien": "2026-09-30"},
        kontekst=kontekst_testowy(),
    )

    zadanie = petla.obsluz_jedno(cfg, conn)

    assert zadanie is not None and zadanie.stan == "zakonczone"
    assert zadanie.wynik == {"wynik": {"nip": "5250001009", "status": "czynny", "na_dzien": "2026-09-30"}}
    assert wywolania == [("5250001009", date(2026, 9, 30), "worker", zlecenie.command_id)]
    wpisy = conn.execute(
        "SELECT operacja, command_id, source FROM dziennik_zdarzen "
        "WHERE encja = 'kolejka_zadan' ORDER BY id"
    ).fetchall()
    assert [w[0] for w in wpisy] == ["kolejka_zlecono", "kolejka_zakonczono"]
    assert wpisy[1][1] == zlecenie.command_id and wpisy[1][2] == "worker"


def test_wyjatek_adaptera_konczy_jedno_zadanie_bledem(cfg, conn, monkeypatch):
    def padajacy(*args, **kwargs):
        raise RuntimeError("biała lista niedostępna")

    monkeypatch.setattr(polecenia, "sprawdz_kontrahenta", padajacy)
    kolejka.zlec(
        conn, TOKEN, "kontrahent_sprawdz", {"nip": "1", "na_dzien": "2026-09-30"},
        kontekst=kontekst_testowy(),
    )
    zadanie = petla.obsluz_jedno(cfg, conn)
    assert zadanie is not None and zadanie.stan == "blad"
    assert zadanie.wynik == {"blad": "RuntimeError: biała lista niedostępna"}


def test_zadanie_wysylki_niesie_skrot(conn):
    """Skrót pokazanego pliku wraca z kolejki jako argument wysyłki, a zadanie bez skrótu (sprzed aktualizacji)
    nadal przechodzi przyjęcie, bo pole jest opcjonalne."""
    skrot = "a" * 64
    kolejka.zlec(
        conn, TOKEN, "jpk_wyslij_v7m", {"okres": "2026-08", "srodowisko": "test", "oczekiwany_sha256": skrot},
        kontekst=kontekst_testowy(),
    )
    zadanie = kolejka.stan(conn, TOKEN)
    assert zadanie is not None
    assert kolejka.argumenty(zadanie.rodzaj, zadanie.parametry)["oczekiwany_sha256"] == skrot

    kolejka.zlec(
        conn, "b" * 32, "jpk_wyslij_v7m", {"okres": "2026-08", "srodowisko": "test"},
        kontekst=kontekst_testowy(),
    )
    bez_skrotu = kolejka.stan(conn, "b" * 32)
    assert bez_skrotu is not None
    assert "oczekiwany_sha256" not in kolejka.argumenty(bez_skrotu.rodzaj, bez_skrotu.parametry)


def test_worker_odmawia_faktury_bez_parametrow_wpisanej_z_pominieciem_zlec(cfg, conn):
    conn.execute(
        "INSERT INTO kolejka_zadan (token_operacji, rodzaj, parametry) VALUES (?, 'faktura_wystaw', '{}')",
        (TOKEN,),
    )
    conn.commit()
    zadanie = petla.obsluz_jedno(cfg, conn)
    assert zadanie is not None and zadanie.stan == "blad"
    assert "wymaga pola" in str(zadanie.wynik)


def test_petla_obsluguje_i_konczy_na_sygnale(cfg, monkeypatch):
    monkeypatch.setattr(polecenia, "sprawdz_kontrahenta", lambda *a, **k: {"ok": True})
    polaczenie = sesja.otworz_baze(cfg, zrodlo="test", tryb_migracji="wedlug_configu")
    for i in range(2):
        kolejka.zlec(
            polaczenie, f"{i}" * 20, "kontrahent_sprawdz",
            {"nip": str(i), "na_dzien": "2026-09-30"}, kontekst=kontekst_testowy(),
        )
    polaczenie.close()
    przebiegi = iter([True, True, True, False])

    assert petla.pracuj(cfg, dalej=lambda: next(przebiegi), spij=lambda s: None) == 2


def test_brak_sekcji_kolejka_to_odmowa(cfg):
    del cfg.dane_surowe["kolejka"]
    with pytest.raises(KonfiguracjaError, match="limit_porzucenia_s"):
        petla.pracuj(cfg, dalej=lambda: False)


# --- worker: firmy z rejestru -----------------------------------------

NIP_DRUGIEJ = "5250001009"
NIP_TRZECIEJ = "1132988888"


class _Wywolanie(NamedTuple):
    """Co dostał adapter: NIP z configu, właściciel bazy, z którą pracuje połączenie, NIP z kontekstu."""

    nip: str
    wlasciciel: str
    kontekst_nip: str


def _spojne(wywolania: list[_Wywolanie]) -> bool:
    return all(w.nip == w.wlasciciel == w.kontekst_nip for w in wywolania)


def _firma(
    katalog: Path,
    nip: str,
    nazwa: str,
    *,
    baza: str = "dane/k.db",
    migracja: str = "true",
    zaloz_baze: bool = True,
) -> Path:
    """Config firmy z rejestru z własną bazą pod `katalog`. Bez sekcji [kolejka]: limity bierze worker z firmy głównej."""
    katalog.mkdir(parents=True, exist_ok=True)
    (katalog / "dane").mkdir(exist_ok=True)
    plik = katalog / "config.toml"
    plik.write_text(
        f'[firma]\nnip = "{nip}"\nnazwa = "{nazwa}"\nforma_prawna = "jdg"\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-01-01\n"
        f'[sciezki]\nbaza_danych = "{baza}"\neksport = "dane/eksport"\nbiezace = "biezace"\n'
        '[ksef]\nsrodowisko_domyslne = "test"\n'
        f"[baza]\nmigracja_przy_starcie = {migracja}\n"
        '[backup]\nzrzuty_katalog_lokalny = "dane/backup"\n',
        encoding="utf-8",
        newline="\n",
    )
    if zaloz_baze:
        polaczenie = db.polacz(katalog / baza)
        db.migruj(polaczenie)
        oznacz_podmiot(polaczenie, nip=nip, nazwa=nazwa)
        polaczenie.close()
    return plik


def _firma_z_oczekujaca_migracja(katalog: Path, nip: str, nazwa: str) -> Path:
    """Baza, w której zastosowane są wszystkie migracje poza ostatnią: przy otwarciu czeka jedna migracja,
    więc worker robi zrzut przed migracją. Migracje idą z katalogu tymczasowego, nie z repozytorium."""
    plik = _firma(katalog, nip, nazwa, zaloz_baze=False)
    katalog_migracji = katalog / "migracje"
    katalog_migracji.mkdir()
    for zrodlo in sorted(db.MIGRACJE_DIR.glob("*.sql"))[:-1]:
        shutil.copy(zrodlo, katalog_migracji / zrodlo.name)
    polaczenie = db.polacz(katalog / "dane" / "k.db")
    try:
        db.migruj(polaczenie, katalog_migracji)
        oznacz_podmiot(polaczenie, nip=nip, nazwa=nazwa)
    finally:
        polaczenie.close()
    return plik


def _zlec_firmie(plik: Path, token: str, *, dni_wstecz: int = 0) -> int:
    """Zlecenie wprost do bazy firmy z configu `plik`. Idzie mimo `klienci.sesja`, żeby nie trafić w połączenia workera."""
    cfg = core_config.wczytaj(sciezka_config=plik)
    polaczenie = db.polacz(cfg.sciezka("baza_danych"))
    try:
        zadanie = kolejka.zlec(
            polaczenie, token, "kontrahent_sprawdz", {"nip": "1", "na_dzien": "2026-09-30"},
            kontekst=kontekst_testowy(nip=cfg.firma_nip),
        )
        if dni_wstecz:
            polaczenie.execute(
                "UPDATE kolejka_zadan SET zlecono_ts = strftime('%Y-%m-%dT%H:%M:%fZ', 'now', ?) WHERE id = ?",
                (f"-{dni_wstecz} days", zadanie.id),
            )
            polaczenie.commit()
        return zadanie.id
    finally:
        polaczenie.close()


def _zapytaj(sciezka: Path, sql: str, *parametry: object) -> list[tuple[Any, ...]]:
    polaczenie = db.polacz(sciezka)
    try:
        return polaczenie.execute(sql, parametry).fetchall()
    finally:
        polaczenie.close()


def _zamkniete(polaczenie: sqlite3.Connection) -> bool:
    try:
        polaczenie.execute("SELECT 1")
    except sqlite3.ProgrammingError:
        return True
    return False


def _zrzuty(katalog: Path) -> list[Path]:
    return sorted((katalog / "dane" / "backup").glob("eliczydlo-*.db"))


def _migracja_pada_w(katalog: Path):
    """Migracja, która pada tylko dla bazy pod `katalog`. Firma główna w tym samym procesie migruje normalnie."""
    oryginalna = db.migruj

    def migruj(conn: sqlite3.Connection, katalog_migracji: Path = db.MIGRACJE_DIR) -> list[str]:
        plik = Path(conn.execute("PRAGMA database_list").fetchone()[2]).resolve()
        if katalog.resolve() in plik.parents:
            raise BazaError("Migracja nie przechodzi (test).", kod="baza.test")
        return oryginalna(conn, katalog_migracji)

    return migruj


@pytest.fixture
def wywolania_adaptera(monkeypatch) -> list[_Wywolanie]:
    """Każde wywołanie `kontrahent_sprawdz` z trzema NIP-ami: z configu, właściciela bazy połączenia i kontekstu."""
    wywolania: list[_Wywolanie] = []

    def adapter(cfg, conn, *, kontekst, nip, na_dzien):  # noqa: ARG001 — kształt jak prawdziwy adapter
        (wlasciciel,) = conn.execute("SELECT entity_id FROM podmiot WHERE id = 1").fetchone()
        wywolania.append(_Wywolanie(cfg.firma_nip, str(wlasciciel), kontekst.entity_id))
        return {"nip": nip}

    monkeypatch.setattr(rodzaje, "adapter", lambda rodzaj: adapter)
    return wywolania


@pytest.fixture
def polaczenia_workera(monkeypatch) -> list[tuple[Path, sqlite3.Connection]]:
    """Połączenia otwarte przez `klienci.sesja` razem ze ścieżką bazy, z którą je otwarto."""
    zapisane: list[tuple[Path, sqlite3.Connection]] = []
    oryginal = sesja.otworz_baze

    def otworz(cfg, **kwargs):
        polaczenie = oryginal(cfg, **kwargs)
        zapisane.append((cfg.sciezka("baza_danych").resolve(), polaczenie))
        return polaczenie

    monkeypatch.setattr(sesja, "otworz_baze", otworz)
    return zapisane


def test_zadanie_firmy_z_rejestru_idzie_jej_configiem_a_zalegle_porzucone_przed_pobraniem(
    cfg, conn, wywolania_adaptera, tmp_path
):
    katalog = tmp_path / "druga"
    plik = _firma(katalog, NIP_DRUGIEJ, "Druga")
    rejestr_podmiotow.dopisz(NIP_DRUGIEJ, "Druga", plik)
    # Zaległe zadanie ma niższy numer: bez porzucenia przed pobraniem poszłoby pierwsze.
    zalegle = _zlec_firmie(plik, "c" * 32, dni_wstecz=2)
    swieze = _zlec_firmie(plik, "d" * 32)
    przebiegi = iter([True, True, True, False])

    assert petla.pracuj(cfg, dalej=lambda: next(przebiegi), spij=lambda s: None) == 1

    baza = katalog / "dane" / "k.db"
    assert [w.nip for w in wywolania_adaptera] == [NIP_DRUGIEJ]
    assert _spojne(wywolania_adaptera)
    assert _zapytaj(baza, "SELECT stan FROM kolejka_zadan WHERE id = ?", swieze) == [("zakonczone",)]
    assert _zapytaj(baza, "SELECT stan FROM kolejka_zadan WHERE id = ?", zalegle) == [("blad",)]
    assert _zapytaj(
        baza,
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'kolejka_porzucono' AND dane_przed = ?",
        '{"stan": "oczekuje"}',
    ) == [(1,)]
    assert _liczba(conn, "SELECT COUNT(*) FROM kolejka_zadan") == 0


def test_zadania_w_obu_bazach_naraz_firma_glowna_w_rejestrze(cfg, conn, repo, wywolania_adaptera, tmp_path):
    """Firma główna jest też w rejestrze: nie może być obsłużona dwa razy w jednym przebiegu. Zadania leżą
    w obu bazach naraz i każde wywołanie idzie z configiem, bazą i kontekstem tej samej firmy."""
    katalog = tmp_path / "druga"
    plik = _firma(katalog, NIP_DRUGIEJ, "Druga")
    rejestr_podmiotow.dopisz(NIP_TESTOWY, "Alfa Test", repo / "config.toml")
    rejestr_podmiotow.dopisz(NIP_DRUGIEJ, "Druga", plik)
    glowne = [
        kolejka.zlec(conn, token, "kontrahent_sprawdz", {"nip": "1", "na_dzien": "2026-09-30"}, kontekst=kontekst_testowy()).id
        for token in ("m" * 32, "n" * 32)
    ]
    druga = _zlec_firmie(plik, "o" * 32)
    przebiegi = iter([True, True, False])

    assert petla.pracuj(cfg, dalej=lambda: next(przebiegi), spij=lambda s: None) == 3

    assert [w.nip for w in wywolania_adaptera] == [NIP_TESTOWY, NIP_DRUGIEJ, NIP_TESTOWY]
    assert _spojne(wywolania_adaptera)
    assert _zapytaj(
        repo / "dane" / "k.db", "SELECT stan FROM kolejka_zadan WHERE id IN (?, ?) ORDER BY id", *glowne
    ) == [("zakonczone",), ("zakonczone",)]
    assert _zapytaj(plik.parent / "dane" / "k.db", "SELECT stan FROM kolejka_zadan WHERE id = ?", druga) == [
        ("zakonczone",)
    ]


@pytest.mark.parametrize("usterka", ["config_uszkodzony", "nip_w_configu_inny", "brak_bazy"])
def test_blad_firmy_z_rejestru_nie_zatrzymuje_glownej(usterka, cfg, conn, wywolania_adaptera, tmp_path, capsys):
    katalog = tmp_path / "druga"
    glowne = kolejka.zlec(
        conn, "e" * 32, "kontrahent_sprawdz", {"nip": "1", "na_dzien": "2026-09-30"}, kontekst=kontekst_testowy()
    ).id
    zadanie: int | None = None
    if usterka == "config_uszkodzony":
        plik = _firma(katalog, NIP_DRUGIEJ, "Druga")
        zadanie = _zlec_firmie(plik, "f" * 32)
        plik.write_text('[firma\nnazwa = "Druga\n', encoding="utf-8", newline="\n")
    elif usterka == "nip_w_configu_inny":
        plik = _firma(katalog, NIP_TRZECIEJ, "Trzecia")
        zadanie = _zlec_firmie(plik, "f" * 32)
    else:
        plik = _firma(katalog, NIP_DRUGIEJ, "Druga", migracja="false", zaloz_baze=False)
    rejestr_podmiotow.dopisz(NIP_DRUGIEJ, "Druga", plik)
    przebiegi = iter([True, True, False])

    assert petla.pracuj(cfg, dalej=lambda: next(przebiegi), spij=lambda s: None) == 1

    assert [w.nip for w in wywolania_adaptera] == [NIP_TESTOWY]
    assert _liczba(conn, "SELECT COUNT(*) FROM kolejka_zadan WHERE id = ? AND stan = 'zakonczone'", glowne) == 1
    assert NIP_DRUGIEJ in capsys.readouterr().err
    if zadanie is not None:
        assert _zapytaj(katalog / "dane" / "k.db", "SELECT stan FROM kolejka_zadan WHERE id = ?", zadanie) == [
            ("oczekuje",)
        ]


def test_rejestr_w_cp1250_nie_zatrzymuje_firmy_glownej(cfg, conn, wywolania_adaptera, capsys):
    kolejka.zlec(
        conn, "k" * 32, "kontrahent_sprawdz", {"nip": "1", "na_dzien": "2026-09-30"}, kontekst=kontekst_testowy()
    )
    rejestr_podmiotow.sciezka_rejestru().write_bytes(
        '[[podmiot]]\nentity_id = "5250001009"\nnazwa = "Sp\u00f3\u0142ka"\nconfig = "/x/config.toml"\n'.encode("cp1250")
    )
    przebiegi = iter([True, False])

    assert petla.pracuj(cfg, dalej=lambda: next(przebiegi), spij=lambda s: None) == 1

    assert [w.nip for w in wywolania_adaptera] == [NIP_TESTOWY]
    assert "rejestr" in capsys.readouterr().err


def test_zalegle_zadanie_firmy_glownej_nie_jest_porzucane_przy_starcie(cfg, conn, wywolania_adaptera):
    zadanie = kolejka.zlec(
        conn, "g" * 32, "kontrahent_sprawdz", {"nip": "1", "na_dzien": "2026-09-30"}, kontekst=kontekst_testowy()
    )
    conn.execute(
        "UPDATE kolejka_zadan SET zlecono_ts = strftime('%Y-%m-%dT%H:%M:%fZ', 'now', '-2 days') WHERE id = ?",
        (zadanie.id,),
    )
    conn.commit()
    przebiegi = iter([True, False])

    assert petla.pracuj(cfg, dalej=lambda: next(przebiegi), spij=lambda s: None) == 1

    assert [w.nip for w in wywolania_adaptera] == [NIP_TESTOWY]
    assert _liczba(conn, "SELECT COUNT(*) FROM kolejka_zadan WHERE stan = 'zakonczone'") == 1


def test_uszkodzony_rejestr_nie_zatrzymuje_firmy_glownej(cfg, conn, wywolania_adaptera, capsys):
    kolejka.zlec(
        conn, "k" * 32, "kontrahent_sprawdz", {"nip": "1", "na_dzien": "2026-09-30"}, kontekst=kontekst_testowy()
    )
    rejestr_podmiotow.sciezka_rejestru().write_text("[[podmiot\n", encoding="utf-8", newline="\n")
    przebiegi = iter([True, False])

    assert petla.pracuj(cfg, dalej=lambda: next(przebiegi), spij=lambda s: None) == 1

    assert [w.nip for w in wywolania_adaptera] == [NIP_TESTOWY]
    assert "rejestr" in capsys.readouterr().err


def test_zmiana_bazy_firmy_w_configu_zamyka_stare_polaczenie(cfg, wywolania_adaptera, polaczenia_workera, tmp_path):
    katalog = tmp_path / "druga"
    plik = _firma(katalog, NIP_DRUGIEJ, "Druga")
    rejestr_podmiotow.dopisz(NIP_DRUGIEJ, "Druga", plik)
    stara = (katalog / "dane" / "k.db").resolve()
    nowa = (katalog / "dane" / "nowa.db").resolve()
    zadania: dict[str, int] = {"stare": _zlec_firmie(plik, "h" * 32)}
    wyniki: dict[str, bool] = {}
    przebiegi = {"n": 0}

    def dalej() -> bool:
        przebiegi["n"] += 1
        if przebiegi["n"] == 2:
            _firma(katalog, NIP_DRUGIEJ, "Druga", baza="dane/nowa.db")
            zadania["nowe"] = _zlec_firmie(plik, "i" * 32)
        if przebiegi["n"] == 3:
            # Przed trzecim przebiegiem worker przeładował config: baza ze starej ścieżki zamknięta, nowa otwarta.
            wyniki["stara_zamknieta"] = any(s == stara for s, _ in polaczenia_workera) and all(
                _zamkniete(c) for s, c in polaczenia_workera if s == stara
            )
            wyniki["nowa_otwarta"] = any(s == nowa and not _zamkniete(c) for s, c in polaczenia_workera)
        return przebiegi["n"] <= 3

    assert petla.pracuj(cfg, dalej=dalej, spij=lambda s: None) == 2

    assert wyniki == {"stara_zamknieta": True, "nowa_otwarta": True}
    assert [w.nip for w in wywolania_adaptera] == [NIP_DRUGIEJ, NIP_DRUGIEJ]
    assert _zapytaj(stara, "SELECT stan FROM kolejka_zadan WHERE id = ?", zadania["stare"]) == [("zakonczone",)]
    assert _zapytaj(nowa, "SELECT stan FROM kolejka_zadan WHERE id = ?", zadania["nowe"]) == [("zakonczone",)]


def test_firma_wykreslona_z_rejestru_zamyka_polaczenie(cfg, wywolania_adaptera, polaczenia_workera, tmp_path):
    katalog = tmp_path / "druga"
    plik = _firma(katalog, NIP_DRUGIEJ, "Druga")
    rejestr_podmiotow.dopisz(NIP_DRUGIEJ, "Druga", plik)
    baza = (katalog / "dane" / "k.db").resolve()
    _zlec_firmie(plik, "j" * 32)
    wyniki: dict[str, bool] = {}
    przebiegi = {"n": 0}

    def dalej() -> bool:
        przebiegi["n"] += 1
        if przebiegi["n"] == 2:
            rejestr_podmiotow.sciezka_rejestru().write_text("", encoding="utf-8", newline="\n")
        if przebiegi["n"] == 3:
            otwarte_firmy = [c for s, c in polaczenia_workera if s == baza]
            wyniki["zamknieta"] = bool(otwarte_firmy) and all(_zamkniete(c) for c in otwarte_firmy)
        return przebiegi["n"] <= 3

    assert petla.pracuj(cfg, dalej=dalej, spij=lambda s: None) == 1

    assert wyniki == {"zamknieta": True}
    assert [w.nip for w in wywolania_adaptera] == [NIP_DRUGIEJ]


def test_zalegle_porzucane_raz_na_firme_w_procesie(cfg, conn, wywolania_adaptera, tmp_path):
    """Zmiana ścieżki bazy w działającym procesie to ponowne otwarcie. Zadanie postarzone przed nim nie może
    zostać porzucone, bo firma była już przejrzana. Po wykreśleniu i ponownym dopisaniu porzucanie wraca."""
    katalog = tmp_path / "druga"
    plik = _firma(katalog, NIP_DRUGIEJ, "Druga")
    rejestr_podmiotow.dopisz(NIP_DRUGIEJ, "Druga", plik)
    zadania: dict[str, int] = {}
    kroki = {"n": 0}

    def dalej() -> bool:
        kroki["n"] += 1
        n = kroki["n"]
        if n == 2:
            _firma(katalog, NIP_DRUGIEJ, "Druga", baza="dane/nowa.db")
            zadania["przeterminowana_po_zmianie_sciezki"] = _zlec_firmie(plik, "u" * 32, dni_wstecz=2)
        if n == 3:
            zadania["przeterminowana_przed_wykresleniem"] = _zlec_firmie(plik, "v" * 32, dni_wstecz=2)
            rejestr_podmiotow.sciezka_rejestru().write_text("", encoding="utf-8", newline="\n")
        if n == 4:
            rejestr_podmiotow.dopisz(NIP_DRUGIEJ, "Druga", plik)
        return n <= 4

    assert petla.pracuj(cfg, dalej=dalej, spij=lambda s: None) == 1

    nowa = katalog / "dane" / "nowa.db"
    assert _zapytaj(
        nowa, "SELECT stan FROM kolejka_zadan WHERE id = ?", zadania["przeterminowana_po_zmianie_sciezki"]
    ) == [("zakonczone",)]
    assert _zapytaj(
        nowa, "SELECT stan FROM kolejka_zadan WHERE id = ?", zadania["przeterminowana_przed_wykresleniem"]
    ) == [("blad",)]
    assert [w.nip for w in wywolania_adaptera] == [NIP_DRUGIEJ]


def test_zatrzymanie_przed_kolejna_firma_z_rejestru(cfg, wywolania_adaptera, tmp_path):
    """`zatrzymaj` sprawdzane przed każdą firmą z rejestru: po pierwszej obsłużonej firmie druga zostaje w kolejce."""
    plik_a = _firma(tmp_path / "a", NIP_DRUGIEJ, "A")
    plik_b = _firma(tmp_path / "b", NIP_TRZECIEJ, "B")
    rejestr_podmiotow.dopisz(NIP_DRUGIEJ, "A", plik_a)
    rejestr_podmiotow.dopisz(NIP_TRZECIEJ, "B", plik_b)
    zadanie_a = _zlec_firmie(plik_a, "q" * 32)
    zadanie_b = _zlec_firmie(plik_b, "r" * 32)
    przebiegi = iter([True, True, False])

    wynik = petla.pracuj(
        cfg,
        dalej=lambda: next(przebiegi),
        spij=lambda s: None,
        zatrzymaj=lambda: len(wywolania_adaptera) >= 1,
    )

    assert wynik == 1
    assert [w.nip for w in wywolania_adaptera] == [NIP_DRUGIEJ]
    assert _zapytaj(tmp_path / "a" / "dane" / "k.db", "SELECT stan FROM kolejka_zadan WHERE id = ?", zadanie_a) == [
        ("zakonczone",)
    ]
    assert _zapytaj(tmp_path / "b" / "dane" / "k.db", "SELECT stan FROM kolejka_zadan WHERE id = ?", zadanie_b) == [
        ("oczekuje",)
    ]


def test_nieudane_otwarcie_firmy_nie_zrzuca_bazy_w_kazdym_przebiegu(cfg, wywolania_adaptera, monkeypatch, tmp_path):
    katalog = tmp_path / "druga"
    plik = _firma_z_oczekujaca_migracja(katalog, NIP_DRUGIEJ, "Druga")
    rejestr_podmiotow.dopisz(NIP_DRUGIEJ, "Druga", plik)
    monkeypatch.setattr(db, "migruj", _migracja_pada_w(katalog))
    przebiegi = iter([True] * 5 + [False])

    assert petla.pracuj(cfg, dalej=lambda: next(przebiegi), spij=lambda s: None) == 0

    assert len(_zrzuty(katalog)) == 1
    assert wywolania_adaptera == []


def test_nieudane_otwarcie_firmy_ponawia_po_zmianie_configu(cfg, wywolania_adaptera, monkeypatch, tmp_path):
    katalog = tmp_path / "druga"
    plik = _firma_z_oczekujaca_migracja(katalog, NIP_DRUGIEJ, "Druga")
    rejestr_podmiotow.dopisz(NIP_DRUGIEJ, "Druga", plik)
    monkeypatch.setattr(db, "migruj", _migracja_pada_w(katalog))
    kroki = {"n": 0}

    def dalej() -> bool:
        kroki["n"] += 1
        if kroki["n"] == 3:
            plik.write_text(plik.read_text(encoding="utf-8") + "\n# zmiana configu\n", encoding="utf-8", newline="\n")
        return kroki["n"] <= 5

    petla.pracuj(cfg, dalej=dalej, spij=lambda s: None)

    assert len(_zrzuty(katalog)) == 2


def test_nieudane_otwarcie_firmy_ponawia_po_limicie_porzucenia(cfg, wywolania_adaptera, monkeypatch, tmp_path):
    katalog = tmp_path / "druga"
    plik = _firma_z_oczekujaca_migracja(katalog, NIP_DRUGIEJ, "Druga")
    rejestr_podmiotow.dopisz(NIP_DRUGIEJ, "Druga", plik)
    monkeypatch.setattr(db, "migruj", _migracja_pada_w(katalog))
    zegar = {"t": 0.0}
    monkeypatch.setattr(petla, "_zegar", lambda: zegar["t"])
    kroki = {"n": 0}

    def dalej() -> bool:
        kroki["n"] += 1
        if kroki["n"] == 2:
            # Przed limitem `limit_porzucenia_s` (600 s w tym configu) ponowienia nie ma.
            assert len(_zrzuty(katalog)) == 1
        if kroki["n"] == 3:
            zegar["t"] = 601.0
        return kroki["n"] <= 4

    petla.pracuj(cfg, dalej=dalej, spij=lambda s: None)

    assert len(_zrzuty(katalog)) == 2


def test_blad_zakonczenia_zadania_firmy_podaje_numer_i_ostrzega(
    cfg, conn, wywolania_adaptera, tmp_path, monkeypatch, capsys
):
    katalog = tmp_path / "druga"
    plik = _firma(katalog, NIP_DRUGIEJ, "Druga")
    rejestr_podmiotow.dopisz(NIP_DRUGIEJ, "Druga", plik)
    zadanie_druge = _zlec_firmie(plik, "p" * 32)
    zadanie_glowne = kolejka.zlec(
        conn, "s" * 32, "kontrahent_sprawdz", {"nip": "1", "na_dzien": "2026-09-30"}, kontekst=kontekst_testowy()
    ).id
    oryginalne_zakoncz = kolejka.zakoncz

    baza_druga = (katalog / "dane" / "k.db").resolve()

    def zakoncz(polaczenie, zadanie_id, **kwargs):
        plik = Path(polaczenie.execute("PRAGMA database_list").fetchone()[2]).resolve()
        if zadanie_id == zadanie_druge and plik == baza_druga:
            raise sqlite3.OperationalError("database is locked")
        return oryginalne_zakoncz(polaczenie, zadanie_id, **kwargs)

    monkeypatch.setattr(kolejka, "zakoncz", zakoncz)
    przebiegi = iter([True, False])

    assert petla.pracuj(cfg, dalej=lambda: next(przebiegi), spij=lambda s: None) == 1

    err = capsys.readouterr().err
    assert f"nr {zadanie_druge}" in err
    assert "OperationalError" in err
    assert "mogło zostać wykonane" in err
    assert _zapytaj(katalog / "dane" / "k.db", "SELECT stan FROM kolejka_zadan WHERE id = ?", zadanie_druge) == [
        ("w_toku",)
    ]
    assert _liczba(conn, "SELECT COUNT(*) FROM kolejka_zadan WHERE id = ? AND stan = 'zakonczone'", zadanie_glowne) == 1


def test_zmiana_bazy_firmy_glownej_na_nieotwieralna_wstrzymuje_tylko_ja(
    cfg, conn, repo, wywolania_adaptera, tmp_path, capsys
):
    katalog = tmp_path / "druga"
    plik = _firma(katalog, NIP_DRUGIEJ, "Druga")
    rejestr_podmiotow.dopisz(NIP_DRUGIEJ, "Druga", plik)
    glowny = repo / "config.toml"
    tekst = glowny.read_text(encoding="utf-8")
    ids: dict[str, int] = {}
    kroki = {"n": 0}

    def dalej() -> bool:
        kroki["n"] += 1
        if kroki["n"] == 2:
            ids["glowna"] = kolejka.zlec(
                conn, "t" * 32, "kontrahent_sprawdz", {"nip": "1", "na_dzien": "2026-09-30"}, kontekst=kontekst_testowy()
            ).id
            ids["druga"] = _zlec_firmie(plik, "w" * 32)
            glowny.write_text(
                tekst.replace('baza_danych = "dane/k.db"', 'baza_danych = "dane/brak.db"').replace(
                    "migracja_przy_starcie = true", "migracja_przy_starcie = false"
                ),
                encoding="utf-8",
                newline="\n",
            )
        return kroki["n"] <= 3

    assert petla.pracuj(cfg, dalej=dalej, spij=lambda s: None) == 1

    assert _zapytaj(katalog / "dane" / "k.db", "SELECT stan FROM kolejka_zadan WHERE id = ?", ids["druga"]) == [
        ("zakonczone",)
    ]
    assert _zapytaj(repo / "dane" / "k.db", "SELECT stan FROM kolejka_zadan WHERE id = ?", ids["glowna"]) == [
        ("oczekuje",)
    ]
    assert NIP_TESTOWY in capsys.readouterr().err


def test_main_workera_bez_poswiadczen_konczy_sie_odmowa(repo, monkeypatch, capsys):
    monkeypatch.delenv("CREDENTIALS_DIRECTORY", raising=False)
    assert worker_main.main(["--config", str(repo / "config.toml")]) == 1
    assert "CREDENTIALS_DIRECTORY" in capsys.readouterr().err


def test_https_proxy_z_poswiadczenia_dziedziczy_podproces_rclone(cfg, tmp_path, monkeypatch):
    """ proxy składa proces workera z poświadczenia, a podproces
    `rclone` (tu: interpreter w miejscu `rclone_exe`, ta sama funkcja
    `core.backup._rclone_uruchom`) widzi zmienną z hasłem."""
    katalog = tmp_path / "creds"
    katalog.mkdir()
    (katalog / sesja.POSWIADCZENIE_PROXY).write_bytes(b"ha:slo@1\n")
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(katalog))
    # `przygotuj_proces` ustawia HTTPS_PROXY wprost w `os.environ`, poza monkeypatch. Setenv+delenv zapisuje
    # stan sprzed testu, więc zmienna nie zostaje w procesie i nie przekierowuje poczty w następnych testach.
    monkeypatch.setenv("HTTPS_PROXY", "-")
    monkeypatch.delenv("HTTPS_PROXY")
    cfg.dane_surowe["backup"] = {"rclone_exe": sys.executable}

    assert petla.przygotuj_proces() == "http://127.0.0.1:3129"
    wynik = core_backup._rclone_uruchom(
        cfg, ["-c", "import os; print(os.environ['HTTPS_PROXY'])"]
    )

    assert wynik.returncode == 0
    assert wynik.stdout.strip() == "http://eliczydlo:ha%3Aslo%401@127.0.0.1:3129"
    assert "ha:slo@1" not in wynik.stdout
    assert os.environ["HTTPS_PROXY"] == wynik.stdout.strip()


def test_proces_workera_startuje_jako_modul(repo):
    wynik = subprocess.run(
        [sys.executable, "-m", "eliczydlo.worker", "--help"],
        capture_output=True, text=True, timeout=120,
    )
    assert wynik.returncode == 0
    assert "eliczydlo-worker" in wynik.stdout


def test_wynik_zadania_niesie_wlasciwosci_dataclassy_jak_komunikat(cfg, conn, monkeypatch):
    """Zdanie z instrukcją ZAW-NR układa domena (`WynikRachunku.komunikat`),
    a strona dostaje je w wyniku zadania — nie układa po swojemu."""
    from eliczydlo.kontrahenci.bialalista import WynikRachunku

    wynik = WynikRachunku(
        nip="1", rachunek="PL1", data_sprawdzenia=date(2026, 9, 30), przypisany=False, request_id="RID-1"
    )
    monkeypatch.setattr(polecenia, "sprawdz_rachunek_dostawcy", lambda *a, **k: wynik)
    kolejka.zlec(
        conn, TOKEN, "rachunek_dostawcy_sprawdz", {"nip": "1", "rachunek": "PL1", "kwota": "15000,00"},
        kontekst=kontekst_testowy(),
    )
    zadanie = petla.obsluz_jedno(cfg, conn)
    assert zadanie is not None and zadanie.stan == "zakonczone", zadanie
    zapisany = zadanie.wynik["wynik"]
    assert zapisany["komunikat"] == wynik.komunikat and "ZAW-NR" in zapisany["komunikat"]
    assert zapisany["wolno_placic"] is False and zapisany["przypisany"] is False


# --- rodzaj faktura_email ---------------------------------------------


class _AtrapaSMTP:
    """Transport SMTP wstrzyknięty przez `uslugi.mail._polacz` — zero sieci."""

    def __init__(self) -> None:
        self.zalogowano: tuple[str, str] | None = None
        self.wyslane: list[email.message.EmailMessage] = []

    def login(self, uzytkownik: str, haslo: str) -> None:
        self.zalogowano = (uzytkownik, haslo)

    def send_message(self, wiadomosc: email.message.EmailMessage) -> dict[str, object]:
        self.wyslane.append(wiadomosc)
        return {}

    def quit(self) -> tuple[int, bytes]:
        return (221, b"bye")

    # `uslugi.mail._zamknij` zamyka gniazdo po QUIT, więc atrapa musi mieć i tę metodę.
    def close(self) -> None:
        return None


def test_worker_wysyla_fakture_email_smtp(cfg, conn, tmp_path, monkeypatch):
    """Pełny łańcuch rodzaju `faktura_email`: zlecenie, worker, adapter,
    usługa SMTP na atrapie — faktura idzie z kompletem PDF+XML, a dziennik
    dostaje `faktura_email_wyslana` z tym samym `command_id` co zlecenie."""
    kredy = tmp_path / "creds"
    kredy.mkdir()
    (kredy / f"{NIP_TESTOWY}.haslo_smtp").write_bytes(b"haslo-smtp")
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(kredy))
    cfg.dane_surowe["sekrety"] = {"zrodlo": "systemd-credentials"}
    cfg.dane_surowe["mail"] = {
        "host": "smtp.test.example",
        "port": 587,
        "nadawca": "firma@test.example",
        "uzytkownik": "firma@test.example",
        "bezpieczenstwo": "starttls",
    }
    from eliczydlo.uslugi import mail as uslugi_mail

    atrapa = _AtrapaSMTP()
    monkeypatch.setattr(uslugi_mail, "_polacz", lambda ust, timeout: atrapa)
    katalog = cfg.sciezka("biezace") / "2026" / "sprzedaz"
    katalog.mkdir(parents=True, exist_ok=True)
    (katalog / "f.xml").write_bytes(b"<FA3>oryginal</FA3>")
    (katalog / "f.pdf").write_bytes(b"%PDF-1.4 wizualizacja")
    szkic = numeracja.zarezerwuj_numer(conn, 2026)
    conn.execute(
        "UPDATE faktura_sprzedazy SET status = 'przyjeta', nr_ksef = 'KSEF-TEST-1', "
        "sciezka_xml = ?, sciezka_pdf = ? WHERE id = ?",
        (str(katalog / "f.xml"), str(katalog / "f.pdf"), szkic.id),
    )
    conn.commit()

    zlecenie = kolejka.zlec(
        conn,
        TOKEN,
        "faktura_email",
        {"faktura_id": szkic.id, "odbiorcy": ["nabywca@example.test"], "tresc": "Proszę o potwierdzenie"},
        kontekst=kontekst_testowy(),
    )
    zadanie = petla.obsluz_jedno(cfg, conn)

    assert zadanie is not None and zadanie.stan == "zakonczone", zadanie
    wynik = zadanie.wynik["wynik"]
    assert wynik["numer"] == szkic.numer and wynik["odbiorcy"] == ["nabywca@example.test"]
    assert wynik["zalaczniki"] == [f"{szkic.numer.replace('/', '_')}.pdf", f"{szkic.numer.replace('/', '_')}.xml"]
    assert atrapa.zalogowano == ("firma@test.example", "haslo-smtp")
    (wyslana,) = atrapa.wyslane
    assert [z.get_filename() for z in wyslana.iter_attachments()] == wynik["zalaczniki"]
    wpisy = conn.execute(
        "SELECT operacja FROM dziennik_zdarzen WHERE command_id = ? ORDER BY id",
        (zlecenie.command_id,),
    ).fetchall()
    # Wpis próby jest zatwierdzony przed rozmową SMTP, więc idzie przed wpisem sukcesu.
    assert [w[0] for w in wpisy] == [
        "kolejka_zlecono",
        "faktura_email_wyslana.proba",
        "faktura_email_wyslana",
        "kolejka_zakonczono",
    ]


def test_zadanie_wystawienia_bez_odpowiedzi_o_dostawie_srodka_nadal_sie_wykonuje(conn):
    """Zadanie zapisane przed dodaniem odpowiedzi o dostawie środka nie ma tego klucza w `pola`. Kolejka go nie wymaga
    i zwraca parametry bez zmian, a usługa czyta brak jako `None`, nie jako „nie”. Ręcznie: zadanie bez klucza to
    dokładnie `PARAMETRY_FAKTURY`, więc porównanie z nim pokazuje, że nic nie zostało dopisane."""
    stare = dict(PARAMETRY_FAKTURY)
    zadanie = kolejka.zlec(conn, TOKEN, "faktura_wystaw", stare, kontekst=kontekst_testowy())
    assert "dostawa_srodka_trwalego" not in kolejka.argumenty("faktura_wystaw", zadanie.parametry)["pola"]


def test_zadanie_wystawienia_z_pusta_odpowiedzia_przechodzi_bez_zmian(conn):
    """Pusta odpowiedź z formularza (`""`) to brak odpowiedzi i kolejka przyjmuje ją jak napis, bez zamiany na „nie”."""
    parametry = dict(PARAMETRY_FAKTURY)
    parametry["pola"] = {**PARAMETRY_FAKTURY["pola"], "dostawa_srodka_trwalego": ""}
    zadanie = kolejka.zlec(conn, TOKEN, "faktura_wystaw", parametry, kontekst=kontekst_testowy())
    assert kolejka.argumenty("faktura_wystaw", zadanie.parametry)["pola"]["dostawa_srodka_trwalego"] == ""


def test_zapis_wyniku_przy_chwilowo_zajetej_bazie_nie_gubi_wyniku_ani_workera(cfg, conn, monkeypatch):
    """Inne połączenie trzyma blokadę zapisu, gdy adapter już zwrócił wynik. Pierwszy zapis kończy się
    `database is locked` po `busy_timeout` (50 ms); usługa ponawia po pauzie, a pauza zwalnia blokadę. Zadanie kończy
    się `zakonczone` z wynikiem, a adapter był wołany raz. Adapter nie jest ponawiany, bo to usługa zapisu."""
    from eliczydlo.kontrahenci.bialalista import WynikRachunku
    from eliczydlo.uslugi import kolejka as uslugi_kolejka

    sciezka = next(wiersz[2] for wiersz in conn.execute("PRAGMA database_list") if wiersz[1] == "main")
    conn.execute("PRAGMA busy_timeout = 50")
    blokada = sqlite3.connect(sciezka, isolation_level=None)
    wywolania: list[int] = []
    wynik = WynikRachunku(
        nip="1", rachunek="PL1", data_sprawdzenia=date(2026, 9, 30), przypisany=False, request_id="RID-2"
    )

    def adapter(*_a, **_k):
        wywolania.append(1)
        blokada.execute("BEGIN IMMEDIATE")
        return wynik

    def zwolnij_blokade(_sekundy):
        blokada.execute("ROLLBACK")

    monkeypatch.setattr(polecenia, "sprawdz_rachunek_dostawcy", adapter)
    monkeypatch.setattr(uslugi_kolejka.time, "sleep", zwolnij_blokade)
    kolejka.zlec(
        conn, TOKEN, "rachunek_dostawcy_sprawdz", {"nip": "1", "rachunek": "PL1", "kwota": "15000,00"},
        kontekst=kontekst_testowy(),
    )

    zadanie = petla.obsluz_jedno(cfg, conn)
    blokada.close()

    assert len(wywolania) == 1
    assert zadanie is not None and zadanie.stan == "zakonczone", zadanie
    assert zadanie.wynik["wynik"]["przypisany"] is False
