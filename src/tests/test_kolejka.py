"""Kolejka zadań i worker.

Piaskownica: baza pod `tmp_path`, adapter podmieniony w
`klienci.polecenia` na funkcję testową (bez sieci), a asercje idą na
wiersze `kolejka_zadan` i `dziennik_zdarzen`."""

from __future__ import annotations

import email.message
import os
import sqlite3
import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.bledy import KolejkaError, KonfiguracjaError
from eliczydlo.core import backup as core_backup
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.faktury import numeracja
from eliczydlo.klienci import polecenia, sesja
from eliczydlo.uslugi import kolejka
from eliczydlo.worker import __main__ as worker_main
from eliczydlo.worker import petla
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
