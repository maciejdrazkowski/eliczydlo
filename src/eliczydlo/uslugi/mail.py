"""Wysyłka faktury sprzedaży e-mailem przez SMTP.

POŁĄCZENIE TYLKO NA POLECENIE: ta funkcja jest wołana wyłącznie z
`faktury email` (CLI), z adaptera w `klienci/polecenia.py`, którego używa
okno, albo jawnie przez klienta biblioteki. Nie ma jej w harmonogramie
ani w rodzajach `uslugi.kolejka` — żaden bieg nocny ani zadanie w tle nie
wysyła poczty. Adres serwera przychodzi z `config.toml [mail]`, hasło z
`core.sekrety` (szyfrogram DPAPI albo poświadczenie systemd) — nigdy z
configu, nigdy z argumentu wiersza poleceń.

DOWÓD wysyłki to wpis `faktura_email_wyslana` w `dziennik_zdarzen`, nie napis na
ekranie. Ślad próby (`.proba`) idzie do dziennika PRZED połączeniem z serwerem, a przy
porażce wpis `.nieudana` idzie we własnej transakcji po wysyłce. Każdy wpis to osobna
transakcja; wpis sukcesu powstaje po pomyślnej wysyłce, też w osobnej transakcji.

W załączniku idą OBA pliki: PDF (wizualizacja) i XML (oryginał FA(3),
który poszedł albo miał pójść do KSeF). PDF bez XML pokazywałby
kontrahentowi dokument, z którego nie da się odtworzyć treści rejestru.

Transport jest wstrzykiwalny (`klient`) — testy biegną na atrapie bez
sieci, dokładnie jak bramki KSeF i e-Deklaracji na `httpx.MockTransport`.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import smtplib
import socket
import sqlite3
import ssl
from base64 import b64encode
from datetime import date
from pathlib import Path
from dataclasses import dataclass
from email.message import EmailMessage
from collections.abc import Mapping, Sequence
from typing import Literal, Protocol
from urllib.parse import unquote, urlsplit

from eliczydlo.bledy import BladProgramuError, FakturyError, KonfiguracjaError, NieprawidloweDaneError, nazwa_bledu
from eliczydlo.core import dziennik, sekrety
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.transakcja import transakcja
from eliczydlo.uslugi.wejscie import operacja

_SMTP_TIMEOUT_S = 60.0

#: Minimalny kształt adresu odbiorcy: jedna małpa, domena z kropką.
#: Program nie próbuje zweryfikować, czy skrzynka istnieje — o tym powie
#: dopiero serwer pocztowy; ten wzorzec łapie tylko literówki typu brak
#: małpy albo brak domeny, które serwer odrzuciłby dopiero po połączeniu.
_WZORZEC_ODBIORCY = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

#: Znaki nieprzydatne w nazwie pliku załącznika. Numer faktury (`FV/2026/2`)
#: jest częścią nazwy, więc ukośnik trzeba zamienić — ale zamiana idzie
#: TYLKO w nazwę pliku, nie w treść listu.
_ZNAKI_PLIKOWE = re.compile(r'[\\/:*?"<>|]+')


class KlientSMTP(Protocol):
    """To, czego `wyslij_fakture` naprawdę potrzebuje od `smtplib.SMTP`.
    Testy podają atrapę; własne połączenie buduje `_polacz`."""

    def login(self, user: str, password: str) -> None: ...

    def send_message(self, msg: EmailMessage) -> Mapping[str, object]: ...


@dataclass(frozen=True)
class UstawieniaMail:
    host: str
    port: int
    nadawca: str
    uzytkownik: str
    #: `starttls` (połączenie zwykłe, szyfrowanie po `STARTTLS`) albo
    #: `ssl` (szyfrowanie od pierwszego bajtu, port 465). Czegoś trzeciego
    #: nie ma: połączenie bez szyfrowania zabrałoby hasło i faktury
    #: jawnym tekstem przez sieć.
    bezpieczenstwo: Literal["starttls", "ssl"]


@dataclass(frozen=True)
class WynikWysylkiMaila:
    numer: str
    odbiorcy: tuple[str, ...]
    zalaczniki: tuple[str, str]


def ustawienia_mail(cfg: Konfiguracja) -> UstawieniaMail:
    """`config.toml [mail]` — wszystkie pola OBOWIĄZKOWE, bez domyślnych.

    Brak sekcji albo pola to odmowa z instrukcją, nigdy zgadnięty host
    albo port (reguła 5). Czytane przy KAŻDEJ wysyłce, nie przy starcie:
    poprawka w configu ma działać od następnego polecenia."""
    sekcja = cfg.dane_surowe.get("mail", {})

    def odmowa(klucz: str, co: str) -> KonfiguracjaError:
        wartosc = sekcja.get(klucz)
        return KonfiguracjaError(
            f"config.toml [mail] {klucz} = {wartosc!r}: {co}. Wzór sekcji "
            "jest w config.toml repozytorium.", kod=f"konfiguracja.mail_{klucz}"
        )

    host = sekcja.get("host")
    if not isinstance(host, str) or not host.strip():
        raise KonfiguracjaError(
            "config.toml [mail] host nie jest ustawiony. Wpisz adres serwera "
            "poczty dostawcy konta, z którego wysyłasz (np. "
            "'smtp.poczta.example').", kod="konfiguracja.mail_host"
        )
    port = sekcja.get("port")
    if not isinstance(port, int) or isinstance(port, bool) or not 1 <= port <= 65535:
        raise KonfiguracjaError(
            f"config.toml [mail] port = {port!r}: wpisz numer portu jako "
            "liczbę (u dostawców z STARTTLS zwykle 587, z SSL 465).", kod="konfiguracja.mail_port"
        )
    nadawca = sekcja.get("nadawca")
    if not isinstance(nadawca, str) or not nadawca.strip():
        raise KonfiguracjaError(
            "config.toml [mail] nadawca nie jest ustawiony. Wpisz adres, z "
            "którego idzie poczta — odbiorca odpowie na ten adres.", kod="konfiguracja.mail_nadawca"
        )
    uzytkownik = sekcja.get("uzytkownik")
    if not isinstance(uzytkownik, str) or not uzytkownik.strip():
        raise KonfiguracjaError(
            "config.toml [mail] uzytkownik nie jest ustawiony. Wpisz login "
            "konta pocztowego (zwykle ten sam adres co [mail] nadawca).", kod="konfiguracja.mail_uzytkownik"
        )
    bezpieczenstwo = sekcja.get("bezpieczenstwo")
    if bezpieczenstwo not in ("starttls", "ssl"):
        raise KonfiguracjaError(
            f"config.toml [mail] bezpieczenstwo = {bezpieczenstwo!r}: dozwolone "
            "'starttls' albo 'ssl'. Połączenia bez szyfrowania program nie "
            "prowadzi, bo niesie hasło i treść faktur.", kod="konfiguracja.mail_bezpieczenstwo"
        )
    return UstawieniaMail(
        host=host.strip(),
        port=port,
        nadawca=nadawca.strip(),
        uzytkownik=uzytkownik.strip(),
        bezpieczenstwo=bezpieczenstwo,
    )


def _odbiorcy(odbiorcy: Sequence[str]) -> tuple[str, ...]:
    """Sprawdza i porządkuje listę adresów przed połączeniem z serwerem.

    Walidacja stoi PRZED krokiem sieciowym: literówka w adresie nie ma
    prawa kosztować połączenia z serwerem ani połowy wysłanego listu."""
    czyste = tuple(dict.fromkeys(o.strip() for o in odbiorcy if o and o.strip()))
    if not czyste:
        raise NieprawidloweDaneError(
            "Brak odbiorcy wysyłki. Podaj co najmniej jeden adres "
            "(--do ADA@RES.example, powtórz --do dla kolejnych).",
            kod="faktury.email_bez_odbiorcow",
        )
    zle = [o for o in czyste if not _WZORZEC_ODBIORCY.fullmatch(o)]
    if zle:
        raise NieprawidloweDaneError(
            "To nie są poprawne adresy e-mail (oczekiwany kształt "
            f"coś@domena.domena): {', '.join(repr(o) for o in zle)}.",
            kod="faktury.email_zly_adres",
        )
    return czyste


def _haslo_smtp(cfg: Konfiguracja) -> str:
    haslo = sekrety.wczytaj_haslo_smtp(cfg)
    if haslo is None:
        raise KonfiguracjaError(
            "Brak hasła konta SMTP. Na laptopie (źródło sekretów dpapi): "
            "uruchom `python -m eliczydlo sekrety zaszyfruj-haslo-smtp` i "
            "wklej wypisany wpis do secrets.toml w sekcji [mail]. Na "
            "serwerze: zaszyfruj hasło poleceniem systemd-creds jako "
            "poświadczenie <NIP>.haslo_smtp.", kod="konfiguracja.mail_brak_hasla"
        )
    return haslo


def sprawdz_wysylke(cfg: Konfiguracja, odbiorcy: Sequence[str]) -> tuple[str, ...]:
    """Odmowy, które stoją przed każdą wysyłką: adresy, sekcja `[mail]` i
    hasło. Wołający, który buduje załącznik PRZED wysyłką, woła to najpierw —
    odmowa nie zostawia wtedy pliku ani wpisu o załączniku. Zwraca adresy
    oczyszczone tak jak `wyslij_wiadomosc`."""
    czyste = _odbiorcy(odbiorcy)
    ustawienia_mail(cfg)
    _haslo_smtp(cfg)
    return czyste


def nazwa_zalacznika_faktury(numer: str, rozszerzenie: str) -> str:
    return f"{_ZNAKI_PLIKOWE.sub('_', numer)}.{rozszerzenie}"


def _tresc_listu(numer: str, nr_ksef: str | None, tresc_uzytkownika: str | None) -> str:
    zdania = [f"W załączeniu faktura {numer} (PDF i XML)."]
    if nr_ksef:
        zdania.append(f"Numer KSeF: {nr_ksef}.")
    if tresc_uzytkownika:
        return tresc_uzytkownika.rstrip() + "\n\n" + " ".join(zdania)
    return " ".join(zdania)


def _wiadomosc(
    ust: UstawieniaMail,
    odbiorcy: tuple[str, ...],
    numer: str,
    nr_ksef: str | None,
    tresc_uzytkownika: str | None,
    pdf: bytes,
    xml: bytes,
) -> EmailMessage:
    wiadomosc = EmailMessage()
    wiadomosc["From"] = ust.nadawca
    wiadomosc["To"] = ", ".join(odbiorcy)
    wiadomosc["Subject"] = f"Faktura {numer}"
    wiadomosc.set_content(_tresc_listu(numer, nr_ksef, tresc_uzytkownika))
    wiadomosc.add_attachment(
        pdf, maintype="application", subtype="pdf", filename=nazwa_zalacznika_faktury(numer, "pdf")
    )
    wiadomosc.add_attachment(
        xml, maintype="application", subtype="xml", filename=nazwa_zalacznika_faktury(numer, "xml")
    )
    return wiadomosc


def _tunel(proxy: str, host: str, port: int, timeout: float) -> socket.socket:
    """Gniazdo do serwera poczty przez proxy (`CONNECT host:port`)."""
    adres = urlsplit(proxy)
    gniazdo = socket.create_connection((adres.hostname or "", adres.port or 80), timeout)
    try:
        zadanie = f"CONNECT {host}:{port} HTTP/1.1\r\nHost: {host}:{port}\r\n"
        if adres.username is not None:
            para = f"{unquote(adres.username)}:{unquote(adres.password or '')}"
            zadanie += f"Proxy-Authorization: Basic {b64encode(para.encode()).decode('ascii')}\r\n"
        gniazdo.sendall((zadanie + "\r\n").encode("ascii"))
        # Po jednym bajcie, bo zaraz za odpowiedzią proxy może iść powitanie serwera poczty.
        odpowiedz = b""
        while not odpowiedz.endswith(b"\r\n\r\n"):
            bajt = gniazdo.recv(1)
            if not bajt or len(odpowiedz) > 8192:
                raise OSError("Proxy zerwało połączenie przed odpowiedzią.")
            odpowiedz += bajt
        status = odpowiedz.split(b"\r\n", 1)[0].decode("latin-1")
        if status.split(" ")[1:2] != ["200"]:
            raise OSError(
                f"Proxy nie wpuszcza do serwera poczty {host}:{port} ({status}). Dopisz `{host}:{port}` "
                "do pliku proxy-domeny.txt i uruchom ponownie usługę eliczydlo-proxy."
            )
    except BaseException:
        gniazdo.close()
        raise
    return gniazdo


class _SMTPPrzezProxy(smtplib.SMTP):
    def _get_socket(self, host: str, port: int, timeout: float) -> socket.socket:
        return _tunel(os.environ["HTTPS_PROXY"], host, port, timeout)


class _SMTPSSLPrzezProxy(smtplib.SMTP_SSL, _SMTPPrzezProxy):
    """`SMTP_SSL` szyfruje gniazdo, które daje następna klasa w kolejności, czyli tunel."""


def _polacz(ust: UstawieniaMail, timeout: float) -> smtplib.SMTP:
    # Kontekst z weryfikacją certyfikatu i nazwy serwera. Bez `context` smtplib
    # używa nieweryfikowanego kontekstu z biblioteki standardowej, więc hasło
    # i faktury poszłyby do serwera podszywającego się pod dostawcę.
    kontekst = ssl.create_default_context()
    # Na serwerze jedyną drogą na zewnątrz jest proxy, a smtplib go nie używa.
    przez_proxy = bool(os.environ.get("HTTPS_PROXY"))
    if ust.bezpieczenstwo == "ssl":
        klasa_ssl = _SMTPSSLPrzezProxy if przez_proxy else smtplib.SMTP_SSL
        return klasa_ssl(ust.host, ust.port, timeout=timeout, context=kontekst)
    klasa = _SMTPPrzezProxy if przez_proxy else smtplib.SMTP
    polaczenie = klasa(ust.host, ust.port, timeout=timeout)
    try:
        polaczenie.ehlo()
        polaczenie.starttls(context=kontekst)
        polaczenie.ehlo()
    except BaseException:
        polaczenie.close()
        raise
    return polaczenie


def wyslij_fakture(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    faktura_id: int,
    odbiorcy: Sequence[str],
    kontekst: Kontekst,
    tresc: str | None = None,
    klient: KlientSMTP | None = None,
    timeout: float = _SMTP_TIMEOUT_S,
) -> WynikWysylkiMaila:
    """Wysyła jedną fakturę sprzedaży (PDF + XML) do podanych odbiorców.

    Odmowy stoją PRZED połączeniem sieciowym: złe adresy, brak faktury,
    brak plików, brak konfiguracji i brak hasła kosztują zero połączeń.
    Status `odrzucona` i `robocza` są odmawiane osobno — faktura, którą
    KSeF nie przyjął, nie jest dokumentem, który wolno wysłać kontrahentowi
    jako fakturę.

    `klient` (transport wstrzyknięty) i `timeout` służą testom; kolejka i
    wiersz poleceń ich nie podają."""
    czyste = _odbiorcy(odbiorcy)
    ust = ustawienia_mail(cfg)
    with operacja(conn, kontekst):
        conn.row_factory = sqlite3.Row
        wiersz = conn.execute(
            "SELECT numer, nr_ksef, sciezka_xml, sciezka_pdf, status "
            "FROM faktura_sprzedazy WHERE id = ?",
            (faktura_id,),
        ).fetchone()
        if wiersz is None:
            raise NieprawidloweDaneError(
                f"Nie ma faktury sprzedaży #{faktura_id}. Listę faktur "
                "pokazuje `faktury niezaksiegowane` albo okno faktur.",
                kod="faktury.email_brak_faktury",
            )
        numer: str = wiersz["numer"]
        status: str = wiersz["status"]
        if status == "robocza":
            raise FakturyError(
                f"Faktura {numer} jest szkicem (robocza) — nie ma jej w KSeF, "
                "więc nie ma czego wysyłać kontrahentowi.",
                kod="faktury.email_status_robocza",
            )
        if status == "odrzucona":
            raise FakturyError(
                f"Faktura {numer} została ODRZUCONA przez KSeF. Nie jest "
                "wystawiona prawnie, więc nie idzie mailem do nabywcy; "
                "zastępuje ją kolejna faktura (`faktury odrzucone` pokazuje "
                "stan).",
                kod="faktury.email_status_odrzucona",
            )

        sciezki: list[tuple[str, str | None]] = [
            ("XML", wiersz["sciezka_xml"]),
            ("PDF", wiersz["sciezka_pdf"]),
        ]
        braki = [
            rodzaj
            for rodzaj, sciezka in sciezki
            if not sciezka or not Path(str(sciezka)).is_file()
        ]
        if braki:
            raise FakturyError(
                f"Faktura {numer} nie ma plików: {' i '.join(braki)}. Wysyłka "
                "idzie zawsze z kompletem (XML to oryginał z KSeF, PDF jego "
                "wizualizacja), więc bez pliku nie ma listu.",
                kod="faktury.email_brak_zalacznika",
            )
        sciezka_xml = Path(str(wiersz["sciezka_xml"]))
        sciezka_pdf = Path(str(wiersz["sciezka_pdf"]))

        haslo = sekrety.wczytaj_haslo_smtp(cfg)
        if haslo is None:
            raise KonfiguracjaError(
                "Brak hasła konta SMTP. Na laptopie (źródło sekretów dpapi): "
                "uruchom `python -m eliczydlo sekrety zaszyfruj-haslo-smtp` i "
                "wklej wypisany wpis do secrets.toml w sekcji [mail]. Na "
                "serwerze: zaszyfruj hasło poleceniem systemd-creds jako "
                "poświadczenie <NIP>.haslo_smtp.", kod="konfiguracja.mail_brak_hasla"
            )

        pdf = sciezka_pdf.read_bytes()
        xml = sciezka_xml.read_bytes()
        nr_ksef: str | None = wiersz["nr_ksef"]
        wiadomosc = _wiadomosc(ust, czyste, numer, nr_ksef, tresc, pdf, xml)

        # Ślad próby idzie do dziennika i jest zatwierdzony PRZED siecią: wysyłka, która przeszła bez
        # śladu albo z przerwanym zapisem, byłaby nie do odtworzenia (C196#14). Baza nie trzyma wtedy
        # blokady pisarza, więc okno, strona i worker nie czekają na serwer pocztowy.
        with transakcja(conn):
            dziennik.zapisz(
                conn,
                "faktura_email_wyslana.proba",
                encja="faktura_sprzedazy",
                encja_id=faktura_id,
                dane_po={
                    "numer": numer,
                    "odbiorcy": list(czyste),
                    "host": ust.host,
                    "port": ust.port,
                },
            )
        try:
            odrzucone = _wyslij_smtp(ust, haslo, wiadomosc, klient, timeout)
        except _AwariaSmtp as awaria:
            blad = FakturyError(_komunikat_awarii(ust, awaria), kod="faktury.email_smtp")
            _zapisz_nieudana(conn, "faktura_email_wyslana", blad, encja="faktura_sprzedazy", encja_id=faktura_id)
            raise blad from awaria.przyczyna
        # Serwer przyjmuje listy odbiorca po odbiorcy: przy części przyjętej `send_message` zwraca odmowy
        # bez wyjątku. Przyjęci dostali list, więc wpis zapisujemy dla nich. Odmowa idzie po zapisie wpisu,
        # bo wycofanie zostawiłoby `.nieudana` przy wysyłce, która doszła.
        przyjeci = tuple(o for o in czyste if o not in odrzucone)
        if not przyjeci:
            blad = FakturyError(
                f"Serwer {ust.host} odrzucił wszystkich odbiorców: "
                f"{', '.join(sorted(odrzucone))}. Nic nie wysłano; powtórz wysyłkę po poprawieniu adresów.",
                kod="faktury.email_odbiorcy_odrzuceni",
            )
            _zapisz_nieudana(conn, "faktura_email_wyslana", blad, encja="faktura_sprzedazy", encja_id=faktura_id)
            raise blad
        with transakcja(conn):
            dziennik.zapisz(
                conn,
                "faktura_email_wyslana",
                encja="faktura_sprzedazy",
                encja_id=faktura_id,
                dane_po={
                    "numer": numer,
                    "odbiorcy": list(przyjeci),
                    "odrzuceni": sorted(odrzucone),
                    "nr_ksef": nr_ksef,
                    "zalaczniki": [
                        nazwa_zalacznika_faktury(numer, "pdf"),
                        nazwa_zalacznika_faktury(numer, "xml"),
                    ],
                    "host": ust.host,
                    "port": ust.port,
                },
            )
        if odrzucone:
            raise FakturyError(
                f"Serwer {ust.host} odrzucił odbiorców: {', '.join(sorted(odrzucone))}. "
                f"List doszedł do: {', '.join(przyjeci)}, wpis jest w dzienniku. "
                "Powtórz wysyłkę tylko do odrzuconych, po poprawieniu adresów.",
                kod="faktury.email_odbiorcy_odrzuceni",
            )
        return WynikWysylkiMaila(
            numer=numer,
            odbiorcy=czyste,
            zalaczniki=(
                nazwa_zalacznika_faktury(numer, "pdf"),
                nazwa_zalacznika_faktury(numer, "xml"),
            ),
        )


class _AwariaSmtp(Exception):
    """Rozmowa SMTP nie dała wyniku. `stan_nieznany` jest prawdziwy tylko dla awarii w `send_message`,
    która nie jest odmową serwera: list mógł dojść, a połączenie zerwało się przed odpowiedzią (C196#13).
    Błąd połączenia, logowania i odmowa serwera (adresata, nadawcy, HELO, SMTPUTF8, treści) znaczą, że
    nic nie wyszło."""

    def __init__(self, przyczyna: BaseException, *, stan_nieznany: bool) -> None:
        super().__init__(str(przyczyna))
        self.przyczyna = przyczyna
        self.stan_nieznany = stan_nieznany


def _komunikat_awarii(ust: UstawieniaMail, awaria: _AwariaSmtp) -> str:
    if awaria.stan_nieznany:
        return (
            f"Wysyłka e-maila do serwera {ust.host}:{ust.port} przerwała się w trakcie wysyłania listu: "
            f"{awaria.przyczyna}. Nie wiadomo, czy list dotarł; sprawdź skrzynkę odbiorcy, zanim ponowisz "
            "wysyłkę. Wpis o próbie jest w dzienniku zdarzeń."
        )
    return (
        f"Wysyłka e-maila do serwera {ust.host}:{ust.port} nie powiodła się: {awaria.przyczyna}. "
        "Nic nie wysłano; wpis o próbie został w dzienniku zdarzeń."
    )


def _rozmowa(
    sesja: KlientSMTP | smtplib.SMTP,
    ust: UstawieniaMail,
    haslo: str,
    wiadomosc: EmailMessage,
) -> Mapping[str, object]:
    try:
        sesja.login(ust.uzytkownik, haslo)
    except UnicodeError as znaki:
        # Login i hasło idą w ASCII; litera spoza ASCII to błąd danych, a nie awaria serwera.
        raise _AwariaSmtp(
            ValueError("login lub hasło zawiera znaki spoza ASCII, a serwer poczty ich nie przyjmuje"),
            stan_nieznany=False,
        ) from znaki
    except (smtplib.SMTPException, OSError) as awaria:
        raise _AwariaSmtp(awaria, stan_nieznany=False) from awaria
    try:
        return sesja.send_message(wiadomosc)
    except (
        smtplib.SMTPRecipientsRefused,
        smtplib.SMTPSenderRefused,
        smtplib.SMTPNotSupportedError,
        smtplib.SMTPHeloError,
        smtplib.SMTPDataError,
    ) as odmowa:
        raise _AwariaSmtp(odmowa, stan_nieznany=False) from odmowa
    except (smtplib.SMTPException, OSError) as awaria:
        raise _AwariaSmtp(awaria, stan_nieznany=True) from awaria


def _zamknij(polaczenie: smtplib.SMTP) -> None:
    """QUIT i zamknięcie gniazda. Błąd tu nie zmienia wyniku wysyłki: po `send_message` list jest przyjęty
    albo odrzucony, a zerwanie przy QUIT tego nie cofa (C196#13, R113#2, C283#3)."""
    with contextlib.suppress(smtplib.SMTPException, OSError):
        polaczenie.quit()
    polaczenie.close()


def _wyslij_smtp(
    ust: UstawieniaMail,
    haslo: str,
    wiadomosc: EmailMessage,
    klient: KlientSMTP | None,
    timeout: float,
) -> Mapping[str, object]:
    """Rozmowa SMTP. Wołana POZA transakcją (C196#14). Zwraca odrzuconych odbiorców; awarię rzuca jako
    `_AwariaSmtp`."""
    if klient is not None:
        # Transport wstrzyknięty (test) NIE jest zamykany: jego cyklem życia zarządza ten, który go podał,
        # tak samo jak wstrzyknięty klient HTTP w klientach urzędów.
        return _rozmowa(klient, ust, haslo, wiadomosc)
    try:
        polaczenie = _polacz(ust, timeout)
    except (smtplib.SMTPException, OSError) as awaria:
        raise _AwariaSmtp(awaria, stan_nieznany=False) from awaria
    try:
        odrzucone = _rozmowa(polaczenie, ust, haslo, wiadomosc)
    except BaseException:
        _zamknij(polaczenie)
        raise
    _zamknij(polaczenie)
    return odrzucone


def poprzedni_odbiorcy(conn: sqlite3.Connection, nabywca_nip: str) -> tuple[str, ...]:
    """Odbiorcy z najnowszej udanej wysyłki faktury tego nabywcy (wpis `faktura_email_wyslana`). Wpisy `.proba`
    i `.nieudana` się nie liczą. Pusty NIP daje pustą krotkę: bez nabywcy nie ma czego podpowiadać."""
    if not nabywca_nip:
        return ()
    wiersz = conn.execute(
        """
        SELECT d.dane_po FROM dziennik_zdarzen AS d
        JOIN faktura_sprzedazy AS f ON f.id = d.encja_id
        WHERE d.operacja = 'faktura_email_wyslana' AND d.encja = 'faktura_sprzedazy'
          AND f.nabywca_nip = ?
        ORDER BY d.id DESC LIMIT 1
        """,
        (nabywca_nip,),
    ).fetchone()
    if wiersz is None:
        return ()
    return tuple(json.loads(wiersz[0])["odbiorcy"])


def _zapisz_nieudana(
    conn: sqlite3.Connection,
    rodzaj: str,
    blad: BaseException,
    *,
    encja: str,
    encja_id: int | None = None,
) -> None:
    """Wpis `.nieudana` we własnej transakcji, już po wysyłce, która się nie udała (C196#14)."""
    with transakcja(conn):
        dziennik.zapisz(
            conn,
            f"{rodzaj}.nieudana",
            encja=encja,
            encja_id=encja_id,
            dane_po={"blad": nazwa_bledu(blad), "komunikat": str(blad)},
        )


@dataclass(frozen=True)
class WynikWysylkiWiadomosci:
    """Wynik `wyslij_wiadomosc` — list z jednym załącznikiem, poza tor
    faktury (podsumowanie miesiąca i przyszłe listy tego kształtu)."""

    temat: str
    odbiorcy: tuple[str, ...]
    zalaczniki: tuple[str, ...]


def _wiadomosc_z_zalacznikiem(
    ust: UstawieniaMail,
    odbiorcy: tuple[str, ...],
    temat: str,
    tresc: str,
    zalacznik_nazwa: str,
    zalacznik_bajty: bytes,
    maintype: str,
    subtype: str,
) -> EmailMessage:
    wiadomosc = EmailMessage()
    wiadomosc["From"] = ust.nadawca
    wiadomosc["To"] = ", ".join(odbiorcy)
    wiadomosc["Subject"] = temat
    wiadomosc.set_content(tresc)
    wiadomosc.add_attachment(
        zalacznik_bajty, maintype=maintype, subtype=subtype, filename=zalacznik_nazwa
    )
    return wiadomosc


def wyslij_wiadomosc(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    temat: str,
    tresc: str,
    zalacznik_nazwa: str,
    zalacznik_bajty: bytes,
    zalacznik_typ: tuple[str, str],
    odbiorcy: Sequence[str],
    kontekst: Kontekst,
    rodzaj_wpisu: str,
    klient: KlientSMTP | None = None,
    timeout: float = _SMTP_TIMEOUT_S,
) -> WynikWysylkiWiadomosci:
    """Jeden list z jednym załącznikiem — wspólna maszyna SMTP toru
    faktur (`ustawienia_mail`, `_odbiorcy`, `_polacz`, wpis dziennika w
    TEJ SAMEJ transakcji co wysyłka), bez wiedzy o fakturach. Nazwa wpisu
    dziennika (`rodzaj_wpisu`) należy do wołającego, bo dowód wysyłki
    opisuje jego operację (`uslugi.podsumowanie` pisze
    `podsumowanie_email_wyslane`). Odmowy (adresy, konfiguracja, hasło)
    stoją PRZED połączeniem, jak w `wyslij_fakture`; `klient` i `timeout`
    są wstrzykiwane w testach, kolejka i wiersz poleceń ich nie podają."""
    czyste = _odbiorcy(odbiorcy)
    ust = ustawienia_mail(cfg)
    haslo = _haslo_smtp(cfg)
    maintype, subtype = zalacznik_typ
    wiadomosc = _wiadomosc_z_zalacznikiem(
        ust, czyste, temat, tresc, zalacznik_nazwa, zalacznik_bajty, maintype, subtype
    )
    with operacja(conn, kontekst):
        # Ślad próby przed siecią, zatwierdzony osobno; SMTP idzie poza transakcją (C196#14).
        with transakcja(conn):
            dziennik.zapisz(
                conn,
                f"{rodzaj_wpisu}.proba",
                encja="mail",
                dane_po={
                    "temat": temat,
                    "odbiorcy": list(czyste),
                    "zalacznik": zalacznik_nazwa,
                    "host": ust.host,
                    "port": ust.port,
                },
            )
        try:
            odrzucone = _wyslij_smtp(ust, haslo, wiadomosc, klient, timeout)
        except _AwariaSmtp as awaria:
            blad = BladProgramuError(_komunikat_awarii(ust, awaria), kod="mail.wysylka")
            _zapisz_nieudana(conn, rodzaj_wpisu, blad, encja="mail")
            raise blad from awaria.przyczyna
        przyjeci = tuple(o for o in czyste if o not in odrzucone)
        if not przyjeci:
            blad = BladProgramuError(
                f"Serwer {ust.host} odrzucił wszystkich odbiorców: "
                f"{', '.join(sorted(odrzucone))}. Nic nie wysłano; powtórz wysyłkę po poprawieniu adresów.",
                kod="mail.odbiorcy_odrzuceni",
            )
            _zapisz_nieudana(conn, rodzaj_wpisu, blad, encja="mail")
            raise blad
        with transakcja(conn):
            dziennik.zapisz(
                conn,
                rodzaj_wpisu,
                encja="mail",
                dane_po={
                    "temat": temat,
                    "odbiorcy": list(przyjeci),
                    "odrzuceni": sorted(odrzucone),
                    "zalacznik": zalacznik_nazwa,
                    "host": ust.host,
                    "port": ust.port,
                },
            )
        if odrzucone:
            raise BladProgramuError(
                f"Serwer {ust.host} odrzucił odbiorców: {', '.join(sorted(odrzucone))}. "
                f"List doszedł do: {', '.join(przyjeci)}, wpis jest w dzienniku. "
                "Powtórz wysyłkę tylko do odrzuconych, po poprawieniu adresów.",
                kod="mail.odbiorcy_odrzuceni",
            )
        return WynikWysylkiWiadomosci(
            temat=temat, odbiorcy=czyste, zalaczniki=(zalacznik_nazwa,)
        )


@dataclass(frozen=True)
class WysylkaBezWyniku:
    """Próba wysyłki, po której w dzienniku nie ma ani wyniku, ani porażki: list mógł dojść."""

    wpis_id: int
    ts: str
    rodzaj: str
    numer: str | None
    temat: str | None
    odbiorcy: tuple[str, ...]


def _rodzaj_listu(operacja: str) -> str:
    for sufiks in (".proba", ".nieudana"):
        if operacja.endswith(sufiks):
            return operacja[: -len(sufiks)]
    return operacja


def wysylki_bez_wyniku(conn: sqlite3.Connection, od: date) -> tuple[WysylkaBezWyniku, ...]:
    """Próby wysyłki od dnia `od` (UTC), po których nie ma wyniku ani `.nieudana`.

    Liczy się ostatni wpis listy: faktura grupuje się po `encja_id` (trójka `faktura_email_wyslana`), listy
    `encja='mail'` po rodzaju, czyli nazwie wpisu bez `.proba`. Gdy ostatnim wpisem jest `.proba`, program nie wie,
    czy serwer przyjął list. Wpis `.nieudana` albo sukces zamyka próbę, więc takiej pozycji nie ma."""
    wiersze = conn.execute(
        "SELECT id, ts, operacja, encja, encja_id, dane_po FROM dziennik_zdarzen "
        "WHERE substr(ts, 1, 10) >= ? AND ((encja = 'faktura_sprzedazy' AND operacja IN "
        "('faktura_email_wyslana', 'faktura_email_wyslana.proba', 'faktura_email_wyslana.nieudana')) "
        "OR encja = 'mail') ORDER BY id",
        (od.isoformat(),),
    ).fetchall()
    ostatni: dict[tuple[str, object], sqlite3.Row] = {}
    for wiersz in wiersze:
        if wiersz["encja"] == "faktura_sprzedazy":
            klucz: tuple[str, object] = ("faktura", wiersz["encja_id"])
        else:
            klucz = ("mail", _rodzaj_listu(wiersz["operacja"]))
        ostatni[klucz] = wiersz
    wynik: list[WysylkaBezWyniku] = []
    for wiersz in ostatni.values():
        if not wiersz["operacja"].endswith(".proba"):
            continue
        dane = json.loads(wiersz["dane_po"] or "{}")
        wynik.append(
            WysylkaBezWyniku(
                wpis_id=int(wiersz["id"]),
                ts=str(wiersz["ts"]),
                rodzaj=_rodzaj_listu(wiersz["operacja"]),
                numer=dane.get("numer"),
                temat=dane.get("temat"),
                odbiorcy=tuple(dane.get("odbiorcy", [])),
            )
        )
    return tuple(sorted(wynik, key=lambda proba: proba.wpis_id))
