"""Wysyłka faktury e-mailem przez SMTP (`uslugi.mail`) — bez sieci.

Transport jest wstrzykiwalny (`KlientSMTP`), więc każdy bieg jest na
atrapie: żaden test tutaj nie łączy się z serwerem pocztowym. Dowód
wysyłki to wpis `faktura_email_wyslana` w `dziennik_zdarzen` (a próby
nieudanej broni `zapisz_probe`: po wycofaniu transakcji zostaje wpis
`.nieudana`), i to pilnują testy — nie to, że funkcja coś zwróciła.
"""

from __future__ import annotations

import json
import smtplib
import sqlite3
from email.message import EmailMessage
from email.utils import getaddresses
from pathlib import Path

import pytest

from eliczydlo.bledy import (
    BladProgramuError,
    FakturyError,
    KonfiguracjaError,
    NieprawidloweDaneError,
    SekretyError,
)
from eliczydlo.core import db, dziennik
from eliczydlo.core.transakcja import transakcja
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.sekrety import wczytaj_haslo_smtp
from eliczydlo.uslugi import mail as uslugi_mail
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot

HASLO = "SEKRET-SMTP-123"
OKRES = "2026-12"


class AtrapaSMTP:
    """Transport wstrzyknięty: zapamiętuje logowanie, list i koniec."""

    def __init__(
        self,
        odrzuceni: dict[str, object] | None = None,
        awaria: Exception | None = None,
    ) -> None:
        self.zalogowano: tuple[str, str] | None = None
        self.wyslane: list[EmailMessage] = []
        self.zakonczone = False
        self._odrzuceni = odrzuceni or {}
        self._awaria = awaria

    def login(self, user: str, password: str) -> None:
        self.zalogowano = (user, password)

    def send_message(self, msg: EmailMessage) -> dict[str, object]:
        if self._awaria is not None:
            raise self._awaria
        adresaci = {adres for _, adres in getaddresses(msg.get_all("To", []))}
        if adresaci and adresaci <= set(self._odrzuceni):
            # Jak smtplib.sendmail: gdy nikt nie przyjęty, wyjątek zamiast słownika (smtplib.py:887-899).
            raise smtplib.SMTPRecipientsRefused({a: self._odrzuceni[a] for a in adresaci})
        self.wyslane.append(msg)
        return dict(self._odrzuceni)

    def quit(self) -> tuple[int, bytes]:
        self.zakonczone = True
        return (221, b"bye")


@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def cfg(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Konfiguracja:
    """Hasło z poświadczenia systemd — ta droga sekretów jest czytelna
    bez Windows (DPAPI odszyfrowuje tylko tam), więc happy path ma
    pełny bieg offline."""
    kredy = tmp_path / "creds"
    kredy.mkdir()
    (kredy / f"{NIP_TESTOWY}.haslo_smtp").write_bytes(HASLO.encode("utf-8"))
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(kredy))
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "firma": {"nazwa": "Testowa", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
            "sekrety": {"zrodlo": "systemd-credentials"},
            "mail": {
                "host": "smtp.test.example",
                "port": 587,
                "nadawca": "firma@test.example",
                "uzytkownik": "firma@test.example",
                "bezpieczenstwo": "starttls",
            },
        },
    )


def _dodaj_fakture(
    conn: sqlite3.Connection,
    tmp_path: Path,
    *,
    numer: str = "FV/2026/2",
    status: str = "przyjeta",
    nr_ksef: str | None = "62850123-20261207-01234567890123456",
    z_plikami: bool = True,
) -> int:
    """Faktura przyjęta w KSeF z plikami w katalogu tymczasowym."""
    sciezka_xml = str(tmp_path / "faktura.xml") if z_plikami else None
    sciezka_pdf = str(tmp_path / "faktura.pdf") if z_plikami else None
    if z_plikami:
        (tmp_path / "faktura.xml").write_bytes(b"<FA3>oryginal wyslany do KSeF</FA3>")
        (tmp_path / "faktura.pdf").write_bytes(b"%PDF-1.4 wizualizacja")
    id_faktury = int(
        conn.execute(
            """
            INSERT INTO faktura_sprzedazy
                (numer, rok, nr_w_roku, data_wystawienia, nabywca_nip, nabywca_nazwa,
                 nabywca_adres, netto, vat, brutto, status, nr_ksef,
                 sciezka_xml, sciezka_pdf)
            VALUES (?, 2026, 2, '2026-12-07', '2222222222', 'Nabywca Sp. z o.o.',
                    'ul. Testowa 1', '1000.00', '230.00', '1230.00', ?, ?,
                    ?, ?)
            """,
            (numer, status, nr_ksef, sciezka_xml, sciezka_pdf),
        ).lastrowid
        or 0
    )
    conn.commit()
    return id_faktury


def _wpisy_dziennika(conn: sqlite3.Connection) -> list[str]:
    return [
        str(w[0])
        for w in conn.execute(
            "SELECT operacja FROM dziennik_zdarzen ORDER BY id"
        ).fetchall()
    ]


def test_poprzedni_odbiorcy_bierze_ostatnia_udana_wysylke_nabywcy(conn, tmp_path):
    """Wysyłka udana do anna@ i późniejsza nieudana do zly@: podpowiedzą jest tylko anna@. Wpisy `.proba` i `.nieudana`
    się nie liczą, a pusty NIP nie ma nabywcy. Bez poprawki funkcja nie istnieje, więc test pada na imporcie nazwy."""
    faktura = _dodaj_fakture(conn, tmp_path)
    with transakcja(conn):
        dziennik.zapisz(
            conn,
            "faktura_email_wyslana",
            encja="faktura_sprzedazy",
            encja_id=faktura,
            dane_po={"numer": "FV/2026/2", "odbiorcy": ["anna@fundacja.example"], "odrzuceni": []},
        )
        dziennik.zapisz(
            conn,
            "faktura_email_wyslana.nieudana",
            encja="faktura_sprzedazy",
            encja_id=faktura,
            dane_po={"odbiorcy": ["zly@fundacja.example"], "blad": "faktury.email_smtp", "komunikat": "odmowa"},
        )
        dziennik.zapisz(
            conn,
            "faktura_email_wyslana.proba",
            encja="faktura_sprzedazy",
            encja_id=faktura,
            dane_po={"odbiorcy": ["zly@fundacja.example"]},
        )
    assert uslugi_mail.poprzedni_odbiorcy(conn, "2222222222") == ("anna@fundacja.example",)
    assert uslugi_mail.poprzedni_odbiorcy(conn, "") == ()


def _zalaczniki(msg: EmailMessage) -> dict[str, bytes]:
    wynik: dict[str, bytes] = {}
    for part in msg.walk():
        if part.get_content_disposition() != "attachment":
            continue
        tresc = part.get_payload(decode=True)
        wynik[part.get_filename() or ""] = tresc if isinstance(tresc, bytes) else b""
    return wynik


def test_wysyla_list_z_kompletem_i_zostawia_wpis(
    conn: sqlite3.Connection, cfg: Konfiguracja, tmp_path: Path
) -> None:
    id_faktury = _dodaj_fakture(conn, tmp_path)
    atrapa = AtrapaSMTP()

    wynik = uslugi_mail.wyslij_fakture(
        cfg,
        conn,
        faktura_id=id_faktury,
        odbiorcy=("biuro@ksiegowa.example", "dup@ksiegowa.example", "biuro@ksiegowa.example"),
        tresc="Prosze o oddelegowanie ksiegowania.",
        kontekst=kontekst_testowy("test maila"),
        klient=atrapa,
    )

    assert wynik.numer == "FV/2026/2"
    assert wynik.odbiorcy == ("biuro@ksiegowa.example", "dup@ksiegowa.example")
    assert wynik.zalaczniki == ("FV_2026_2.pdf", "FV_2026_2.xml")
    assert atrapa.zalogowano == ("firma@test.example", HASLO)
    assert atrapa.zakonczone is False  # transport wstrzyknięty zamyka wołający
    assert len(atrapa.wyslane) == 1
    msg = atrapa.wyslane[0]
    assert msg["To"] == "biuro@ksiegowa.example, dup@ksiegowa.example"
    assert msg["From"] == "firma@test.example"
    assert msg["Subject"] == "Faktura FV/2026/2"
    zalaczniki = _zalaczniki(msg)
    assert zalaczniki["FV_2026_2.xml"] == b"<FA3>oryginal wyslany do KSeF</FA3>"
    assert zalaczniki["FV_2026_2.pdf"] == b"%PDF-1.4 wizualizacja"
    czesc_tekstowa = msg.get_body(preferencelist=("plain",))
    assert czesc_tekstowa is not None
    tresc = czesc_tekstowa.get_content().rstrip()
    assert "Prosze o oddelegowanie ksiegowania." in tresc
    assert "faktura FV/2026/2" in tresc
    assert "62850123-20261207-01234567890123456" in tresc

    wpisy = _wpisy_dziennika(conn)
    assert wpisy == ["faktura_email_wyslana.proba", "faktura_email_wyslana"]
    wiersz = conn.execute(
        "SELECT encja, encja_id, dane_po FROM dziennik_zdarzen "
        "WHERE operacja = 'faktura_email_wyslana'"
    ).fetchone()
    assert wiersz["encja"] == "faktura_sprzedazy"
    assert wiersz["encja_id"] == id_faktury
    assert "biuro@ksiegowa.example" in str(wiersz["dane_po"])


def test_bez_odbiorcow_odmawia_przed_polaczeniem(
    conn: sqlite3.Connection, cfg: Konfiguracja, tmp_path: Path
) -> None:
    id_faktury = _dodaj_fakture(conn, tmp_path)
    atrapa = AtrapaSMTP()
    with pytest.raises(NieprawidloweDaneError):
        uslugi_mail.wyslij_fakture(
            cfg,
            conn,
            faktura_id=id_faktury,
            odbiorcy=("   ", ""),
            kontekst=kontekst_testowy(),
            klient=atrapa,
        )
    assert atrapa.zalogowano is None
    assert _wpisy_dziennika(conn) == []


def test_zly_adres_odmawia(
    conn: sqlite3.Connection, cfg: Konfiguracja, tmp_path: Path
) -> None:
    id_faktury = _dodaj_fakture(conn, tmp_path)
    atrapa = AtrapaSMTP()
    with pytest.raises(NieprawidloweDaneError):
        uslugi_mail.wyslij_fakture(
            cfg,
            conn,
            faktura_id=id_faktury,
            odbiorcy=("brak-malpy.example",),
            kontekst=kontekst_testowy(),
            klient=atrapa,
        )
    assert atrapa.zalogowano is None


def test_nieznana_faktura_odmawia(
    conn: sqlite3.Connection, cfg: Konfiguracja
) -> None:
    atrapa = AtrapaSMTP()
    with pytest.raises(NieprawidloweDaneError):
        uslugi_mail.wyslij_fakture(
            cfg,
            conn,
            faktura_id=999,
            odbiorcy=("a@test.example",),
            kontekst=kontekst_testowy(),
            klient=atrapa,
        )
    assert atrapa.zalogowano is None


@pytest.mark.parametrize("status", ["robocza", "odrzucona"])
def test_szkic_i_odrzucona_nie_ida_mailem(
    conn: sqlite3.Connection, cfg: Konfiguracja, tmp_path: Path, status: str
) -> None:
    id_faktury = _dodaj_fakture(conn, tmp_path, status=status)
    atrapa = AtrapaSMTP()
    with pytest.raises(FakturyError):
        uslugi_mail.wyslij_fakture(
            cfg,
            conn,
            faktura_id=id_faktury,
            odbiorcy=("a@test.example",),
            kontekst=kontekst_testowy(),
            klient=atrapa,
        )
    assert atrapa.wyslane == []
    assert _wpisy_dziennika(conn) == []


def test_brak_pliku_pdf_odmawia_przed_polaczeniem(
    conn: sqlite3.Connection, cfg: Konfiguracja, tmp_path: Path
) -> None:
    id_faktury = _dodaj_fakture(conn, tmp_path)
    (tmp_path / "faktura.pdf").unlink()
    atrapa = AtrapaSMTP()
    with pytest.raises(FakturyError):
        uslugi_mail.wyslij_fakture(
            cfg,
            conn,
            faktura_id=id_faktury,
            odbiorcy=("a@test.example",),
            kontekst=kontekst_testowy(),
            klient=atrapa,
        )
    assert atrapa.zalogowano is None
    assert _wpisy_dziennika(conn) == []


def test_wszyscy_odrzuceni_sa_bledem_i_wpisem_nieudana(
    conn: sqlite3.Connection, cfg: Konfiguracja, tmp_path: Path
) -> None:
    id_faktury = _dodaj_fakture(conn, tmp_path)
    atrapa = AtrapaSMTP(odrzuceni={"zly@test.example": (550, b"5.1.1 user unknown")})
    with pytest.raises(FakturyError) as blad:
        uslugi_mail.wyslij_fakture(
            cfg,
            conn,
            faktura_id=id_faktury,
            odbiorcy=("zly@test.example",),
            kontekst=kontekst_testowy(),
            klient=atrapa,
        )
    assert blad.value.kod == "faktury.email_smtp"
    assert "Nic nie wysłano" in str(blad.value)
    assert atrapa.wyslane == []
    assert _wpisy_dziennika(conn) == ["faktura_email_wyslana.proba", "faktura_email_wyslana.nieudana"]


def test_czesciowe_odrzucenie_zapisuje_wysylke_do_przyjetych(
    conn: sqlite3.Connection, cfg: Konfiguracja, tmp_path: Path
) -> None:
    """Serwer przyjął jednego z dwóch odbiorców i odmówił drugiemu, jak `smtplib`. List doszedł
    do przyjętego, więc wpis to wysyłka z obiema listami, a nie `.nieudana`. Powtórka dotyczy tylko odrzuconego."""
    id_faktury = _dodaj_fakture(conn, tmp_path)
    atrapa = AtrapaSMTP(odrzuceni={"zly@test.example": (550, b"5.1.1 user unknown")})
    with pytest.raises(FakturyError) as blad:
        uslugi_mail.wyslij_fakture(
            cfg,
            conn,
            faktura_id=id_faktury,
            odbiorcy=("dobry@test.example", "zly@test.example"),
            kontekst=kontekst_testowy(),
            klient=atrapa,
        )
    assert blad.value.kod == "faktury.email_odbiorcy_odrzuceni"
    assert "List doszedł do: dobry@test.example" in str(blad.value)
    assert len(atrapa.wyslane) == 1
    assert _wpisy_dziennika(conn) == ["faktura_email_wyslana.proba", "faktura_email_wyslana"]
    wiersz = conn.execute(
        "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = 'faktura_email_wyslana'"
    ).fetchone()
    po = json.loads(wiersz[0])
    assert po["odbiorcy"] == ["dobry@test.example"]
    assert po["odrzuceni"] == ["zly@test.example"]


def test_czesciowe_odrzucenie_podsumowania_zapisuje_wpis_przyjetych(
    conn: sqlite3.Connection, cfg: Konfiguracja
) -> None:
    atrapa = AtrapaSMTP(odrzuceni={"zly@test.example": (550, b"5.1.1 user unknown")})
    with pytest.raises(BladProgramuError) as blad:
        uslugi_mail.wyslij_wiadomosc(
            cfg,
            conn,
            temat="Podsumowanie",
            tresc="W załączeniu podsumowanie.",
            zalacznik_nazwa="podsumowanie.pdf",
            zalacznik_bajty=b"%PDF-1.4 podsumowanie",
            zalacznik_typ=("application", "pdf"),
            odbiorcy=("dobry@test.example", "zly@test.example"),
            kontekst=kontekst_testowy(),
            rodzaj_wpisu="podsumowanie_email_wyslane",
            klient=atrapa,
        )
    assert blad.value.kod == "mail.odbiorcy_odrzuceni"
    assert len(atrapa.wyslane) == 1
    # Ślad próby jest zatwierdzony przed siecią (f223a176d), wpis wysyłki po przyjęciu listu.
    assert _wpisy_dziennika(conn) == ["podsumowanie_email_wyslane.proba", "podsumowanie_email_wyslane"]


def test_awaria_transportu_zostawia_wpis_nieudana(
    conn: sqlite3.Connection, cfg: Konfiguracja, tmp_path: Path
) -> None:
    id_faktury = _dodaj_fakture(conn, tmp_path)
    atrapa = AtrapaSMTP(awaria=smtplib.SMTPException("timeout"))
    with pytest.raises(FakturyError):
        uslugi_mail.wyslij_fakture(
            cfg,
            conn,
            faktura_id=id_faktury,
            odbiorcy=("a@test.example",),
            kontekst=kontekst_testowy(),
            klient=atrapa,
        )
    assert _wpisy_dziennika(conn) == ["faktura_email_wyslana.proba", "faktura_email_wyslana.nieudana"]


class AtrapaSMTPZLoginemSpozaAscii(AtrapaSMTP):
    """Logowanie z hasłem zawierającym literę spoza ASCII: `smtplib` rzuca `UnicodeEncodeError`,
    który nie jest ani `SMTPException`, ani `OSError`."""

    def login(self, user: str, password: str) -> None:
        raise UnicodeEncodeError("ascii", "ż", 0, 1, "ordinal not in range(128)")


def test_znak_spoza_ascii_w_hasle_daje_zrozumiala_odmowe(
    conn: sqlite3.Connection, cfg: Konfiguracja, tmp_path: Path
) -> None:
    """Przed poprawką `UnicodeEncodeError` przechodzi surowo: `pytest.raises(FakturyError)` pada na tym
    wyjątku, a dziennik nie dostaje wpisu `.nieudana`. Po poprawce: `FakturyError`, wpis `.nieudana` i komunikat
    po polsku bez angielskiego tekstu biblioteki i bez hasła."""
    id_faktury = _dodaj_fakture(conn, tmp_path)
    atrapa = AtrapaSMTPZLoginemSpozaAscii()
    with pytest.raises(FakturyError) as blad:
        uslugi_mail.wyslij_fakture(
            cfg,
            conn,
            faktura_id=id_faktury,
            odbiorcy=("a@test.example",),
            kontekst=kontekst_testowy(),
            klient=atrapa,
        )
    komunikat = str(blad.value)
    assert HASLO not in komunikat
    assert "ASCII" in komunikat
    assert "codec" not in komunikat
    assert _wpisy_dziennika(conn) == ["faktura_email_wyslana.proba", "faktura_email_wyslana.nieudana"]


class AtrapaSMTPZBlokadaBazy(AtrapaSMTP):
    """Podczas wysyłki drugie połączenie próbuje zapisać do bazy bez czekania (timeout 0). Ślad próby
    ma być już zatwierdzony, a wysyłka nie może trzymać blokady pisarza."""

    def __init__(self, sciezka: Path) -> None:
        super().__init__()
        self._sciezka = sciezka
        self.proba_widoczna: int | None = None
        self.zapis_w_trakcie: bool | None = None

    def send_message(self, msg: EmailMessage) -> dict[str, object]:
        obce = sqlite3.connect(self._sciezka, timeout=0, isolation_level=None)
        try:
            self.proba_widoczna = obce.execute(
                "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'faktura_email_wyslana.proba'"
            ).fetchone()[0]
            obce.execute("BEGIN IMMEDIATE")
            obce.execute("ROLLBACK")
            self.zapis_w_trakcie = True
        except sqlite3.OperationalError:
            self.zapis_w_trakcie = False
        finally:
            obce.close()
        return super().send_message(msg)


def test_wysylka_nie_trzyma_blokady_bazy_a_slad_proby_jest_przed_siecia(
    conn: sqlite3.Connection, cfg: Konfiguracja, tmp_path: Path
) -> None:
    """C196#14: przy wolnym serwerze poczty baza nie stoi w `BEGIN IMMEDIATE` przez całą rozmowę SMTP.
    Bez poprawki drugie połączenie dostaje „database is locked”, a ślad próby nie jest widoczny przed wysyłką."""
    id_faktury = _dodaj_fakture(conn, tmp_path)
    atrapa = AtrapaSMTPZBlokadaBazy(tmp_path / "test.db")
    uslugi_mail.wyslij_fakture(
        cfg,
        conn,
        faktura_id=id_faktury,
        odbiorcy=("a@test.example",),
        kontekst=kontekst_testowy(),
        klient=atrapa,
    )
    assert atrapa.proba_widoczna == 1
    assert atrapa.zapis_w_trakcie is True
    assert len(atrapa.wyslane) == 1
    assert _wpisy_dziennika(conn) == ["faktura_email_wyslana.proba", "faktura_email_wyslana"]


def test_bez_hasla_odmawia(
    conn: sqlite3.Connection, cfg: Konfiguracja, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    id_faktury = _dodaj_fakture(conn, tmp_path)
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(tmp_path / "pusty"))
    (tmp_path / "pusty").mkdir()
    atrapa = AtrapaSMTP()
    with pytest.raises(KonfiguracjaError):
        uslugi_mail.wyslij_fakture(
            cfg,
            conn,
            faktura_id=id_faktury,
            odbiorcy=("a@test.example",),
            kontekst=kontekst_testowy(),
            klient=atrapa,
        )
    assert atrapa.zalogowano is None
    assert _wpisy_dziennika(conn) == []


def test_jawne_haslo_w_secrets_nie_jest_czytane(tmp_path: Path) -> None:
    """Hasło SMTP nie ma jawnego klucza zapasowego (patrz
    `core.sekrety.wczytaj_haslo_smtp`): wpis pisany ręcznie nie może
    zacząć działać po cichu."""
    katalog = tmp_path / "sekrety" / NIP_TESTOWY
    katalog.mkdir(parents=True)
    (katalog / "secrets.toml").write_bytes(
        b"[mail]\nhaslo_smtp = 'JAWNE'\n"
    )
    cfg = Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "firma": {"nazwa": "Testowa", "nip": NIP_TESTOWY},
            "sekrety": {"zrodlo": "dpapi", "katalog": str(tmp_path / "sekrety")},
        },
    )
    assert wczytaj_haslo_smtp(cfg) is None


def test_poswiadczenie_z_znakiem_nowej_linii_odmawia(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    kredy = tmp_path / "creds"
    kredy.mkdir()
    (kredy / f"{NIP_TESTOWY}.haslo_smtp").write_bytes(b"haslo\n")
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(kredy))
    cfg = Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "firma": {"nazwa": "Testowa", "nip": NIP_TESTOWY},
            "sekrety": {"zrodlo": "systemd-credentials"},
        },
    )
    with pytest.raises(SekretyError):
        wczytaj_haslo_smtp(cfg)


def test_brak_sekcji_mail_odmawia(conn: sqlite3.Connection, tmp_path: Path) -> None:
    id_faktury = _dodaj_fakture(conn, tmp_path)
    cfg = Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "firma": {"nazwa": "Testowa", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
            "sekrety": {"zrodlo": "systemd-credentials"},
        },
    )
    atrapa = AtrapaSMTP()
    with pytest.raises(KonfiguracjaError):
        uslugi_mail.wyslij_fakture(
            cfg,
            conn,
            faktura_id=id_faktury,
            odbiorcy=("a@test.example",),
            kontekst=kontekst_testowy(),
            klient=atrapa,
        )
    assert atrapa.zalogowano is None


def test_zle_bezpieczenstwo_odmawia(
    conn: sqlite3.Connection, cfg: Konfiguracja, tmp_path: Path
) -> None:
    id_faktury = _dodaj_fakture(conn, tmp_path)
    zla = Konfiguracja(
        katalog_glowny=cfg.katalog_glowny,
        dane_surowe={
            **cfg.dane_surowe,
            "mail": {**cfg.dane_surowe["mail"], "bezpieczenstwo": "brak"},
        },
    )
    atrapa = AtrapaSMTP()
    with pytest.raises(KonfiguracjaError):
        uslugi_mail.wyslij_fakture(
            zla,
            conn,
            faktura_id=id_faktury,
            odbiorcy=("a@test.example",),
            kontekst=kontekst_testowy(),
            klient=atrapa,
        )
    assert atrapa.zalogowano is None


class _SerwerZrywaPrzyQuit:
    """Połączenie zastępcze SMTP: przyjmuje list bez odrzuceń, a QUIT zrywa połączenie."""

    def __init__(self) -> None:
        self.wyslane: list[EmailMessage] = []
        self.zamkniete = False

    def login(self, user: str, password: str) -> None:
        return None

    def send_message(self, msg: EmailMessage) -> dict[str, object]:
        self.wyslane.append(msg)
        return {}

    def quit(self) -> tuple[int, bytes]:
        raise smtplib.SMTPServerDisconnected("Connection unexpectedly closed")

    def close(self) -> None:
        self.zamkniete = True


def test_zerwanie_przy_quit_po_przyjeciu_listu_nie_jest_bledem(
    conn: sqlite3.Connection, cfg: Konfiguracja, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """C196#13, R113#2, C283#3: serwer przyjął list kodem 250 i zerwał połączenie przed odpowiedzią na QUIT.
    Bez poprawki wyjątek z QUIT w `finally` zastępuje wynik, wysyłka kończy się „Nic nie wysłano”, wpis to
    `.nieudana`, a ponowna próba wysłałaby drugi list. Z poprawką wysyłka jest udana, a gniazdo zamknięte."""
    id_faktury = _dodaj_fakture(conn, tmp_path)
    polaczenie = _SerwerZrywaPrzyQuit()
    monkeypatch.setattr(uslugi_mail, "_polacz", lambda ust, timeout: polaczenie)
    wynik = uslugi_mail.wyslij_fakture(
        cfg,
        conn,
        faktura_id=id_faktury,
        odbiorcy=("a@test.example",),
        kontekst=kontekst_testowy(),
    )
    assert wynik.odbiorcy == ("a@test.example",)
    assert len(polaczenie.wyslane) == 1
    assert polaczenie.zamkniete is True
    assert _wpisy_dziennika(conn) == ["faktura_email_wyslana.proba", "faktura_email_wyslana"]


@pytest.mark.parametrize(
    ("awaria", "stan_nieznany"),
    [
        (smtplib.SMTPServerDisconnected("Connection unexpectedly closed"), True),
        (smtplib.SMTPRecipientsRefused({"a@test.example": (550, b"5.1.1 user unknown")}), False),
        # Odrzucenie nadawcy (MAIL FROM), HELO i brak SMTPUTF8 przychodzą przed treścią listu: nic nie wyszło.
        (smtplib.SMTPSenderRefused(553, b"5.7.1 sender not allowed", "nadawca@test.example"), False),
        (smtplib.SMTPHeloError(501, b"bad HELO"), False),
        (smtplib.SMTPNotSupportedError("SMTPUTF8 not supported"), False),
    ],
)
def test_komunikat_mowi_czy_list_mogl_dojsc(
    conn: sqlite3.Connection,
    cfg: Konfiguracja,
    tmp_path: Path,
    awaria: Exception,
    stan_nieznany: bool,
) -> None:
    """C196#13: zerwanie w trakcie `send_message` (po DATA, bez odpowiedzi) nie może mówić „Nic nie wysłano”,
    bo list mógł dojść. Odmowa wszystkich odbiorców jest pewna: nic nie wyszło. Bez poprawki każdy komunikat
    mówi „Nic nie wysłano”, więc przypadek z zerwaniem jest czerwony."""
    id_faktury = _dodaj_fakture(conn, tmp_path)
    atrapa = AtrapaSMTP(awaria=awaria)
    with pytest.raises(FakturyError) as blad:
        uslugi_mail.wyslij_fakture(
            cfg,
            conn,
            faktura_id=id_faktury,
            odbiorcy=("a@test.example",),
            kontekst=kontekst_testowy(),
            klient=atrapa,
        )
    komunikat = str(blad.value)
    assert ("Nie wiadomo, czy list dotarł" in komunikat) is stan_nieznany
    assert ("Nic nie wysłano" in komunikat) is (not stan_nieznany)
    assert _wpisy_dziennika(conn) == ["faktura_email_wyslana.proba", "faktura_email_wyslana.nieudana"]
