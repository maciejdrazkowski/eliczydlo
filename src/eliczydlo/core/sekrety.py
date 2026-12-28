"""Sekrety poza repo: certyfikat KSeF i hasła do plików .p12.

Jedyny punkt dostępu do katalogu sekretów z `config.toml [sekrety].katalog`
(`C:\\Users\\uzytkownik\\.eliczydlo\\`, nigdy w repo). Moduł obsługuje
parę cert+klucz KSeF z pliku `.p12` oraz `secrets.toml` obok niego.

Materiał leży w katalogu PODMIOTU (`{[sekrety].katalog}/{NIP}/`), nie
wprost w katalogu wspólnym: certyfikat KSeF jest wydawany na NIP, a nazwy
plików są kluczowane samym środowiskiem, więc bez tego segmentu dwa
podmioty wskazujące ten sam katalog dzieliłyby jeden `ksef-prod.p12`.
Rozstrzyga to `sciezka_sekretu` niżej. Płaski układ sprzed podziału na
podmioty nie jest czytany.

Źródło sekretów wybiera wymagany klucz `[sekrety] zrodlo`:
`dpapi` to opisany wyżej katalog na laptopie, a
`systemd-credentials` to poświadczenia systemd na serwerze
(`$CREDENTIALS_DIRECTORY/<NIP>.<nazwa>`, patrz `nazwa_poswiadczenia`).
Brak klucza to odmowa, nie wartość domyślna.

Moduł pilnuje dwóch zasad:

- **Hasło do `.p12` nie leży jawnym tekstem.** Idzie przez DPAPI
  (`core.dpapi`), czyli jest czytelne wyłącznie z konta Windows, które je
  zapisało. Stary wpis jawny nadal działa, ale głośno ostrzega — plik
  sekretów należy do właściciela i program nie ma prawa unieruchomić mu
  konfiguracji jednostronną zmianą formatu.
- **Klucz prywatny nie jest serializowany.** Wychodzi z tego modułu jako
  obiekt `cryptography`, nie jako PEM w `str` — patrz `CertyfikatKSeF`.
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.dsa import DSAPrivateKey
from cryptography.hazmat.primitives.asymmetric.ec import EllipticCurvePrivateKey
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey
from cryptography.hazmat.primitives.serialization import (
    BestAvailableEncryption,
    Encoding,
    NoEncryption,
    PrivateFormat,
    load_pem_private_key,
    pkcs12,
)
from cryptography.x509 import load_der_x509_certificate

from eliczydlo.bledy import KonfiguracjaError, SekretyError
from eliczydlo.core import dpapi
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.pliki import zapisz_atomowo

#: Typy klucza prywatnego, którymi `signxml` potrafi podpisać XAdES.
#: `.p12` może zawierać klucz innego typu (Ed25519, DH, ML-DSA) — taki
#: plik jest wykrywany przy wczytaniu, a nie dopiero we wnętrzu signxml.
KluczPodpisu = RSAPrivateKey | DSAPrivateKey | EllipticCurvePrivateKey


@dataclass(frozen=True)
class CertyfikatKSeF:
    """Para certyfikat + klucz prywatny do podpisu XAdES.

    Certyfikat jest publiczny, więc trzymamy go jako PEM. Klucz prywatny
    trzymamy jako OBIEKT `cryptography`, a nie jako PEM.

    Klucz prywatny zserializowany do PEM-u bez hasła (`NoEncryption`)
    i przekazany dalej jako `str` lądowałby w pamięci procesu jako zwykły
    napis — a napisy w Pythonie są niemutowalne, więc nie da się ich
    wyzerować, mogą przeżyć w cache'u interpretera i trafiają do zrzutu
    pamięci przy każdej awarii. Serializacja nie jest do niczego
    potrzebna: `signxml.XAdESSigner.sign` przyjmuje obiekt klucza wprost,
    a wynik podpisu ma tę samą długość co przy PEM-ie."""

    cert_pem: str
    klucz: KluczPodpisu
    #: Ostrzeżenie o stanie SEKRETU (nie: o stanie sieci/KSeF), np. hasło
    #: do `.p12` zapisane jawnym tekstem — `None`, gdy nic nie ma do
    #: zgłoszenia. Płynie stąd do `ksef.auth.SesjaKSeF.ostrzezenia_
    #: bezpieczenstwa`, tą samą drogą co ostrzeżenie białej listy
    #: VAT: pole wyniku, nie `print` w warstwie domenowej, żeby
    #: GUI miało ten sam dostęp co CLI. Wyłącznie NAZWA ryzyka i ścieżka
    #: pliku — samo hasło nigdy tu nie trafia.
    ostrzezenie_bezpieczenstwa: str | None = None



@dataclass(frozen=True)
class CertyfikatOffline:
    """Klucz prywatny i numer seryjny certyfikatu offline KSeF do podpisu KOD II.

    Numer seryjny to numer X.509 w hex, wielkimi literami, z parzystą liczbą
    cyfr, tak jak wymaga ścieżka kodu weryfikacji certyfikatu. Klucz trzymamy
    jako obiekt `cryptography`, tak jak w `CertyfikatKSeF`."""

    klucz: EllipticCurvePrivateKey | RSAPrivateKey
    numer_seryjny: str


#: Dopuszczalne wartości `[sekrety] zrodlo`.
#: `dpapi` to laptop: pliki w `[sekrety] katalog`, hasło do `.p12`
#: zaszyfrowane DPAPI w `secrets.toml`. `systemd-credentials` to serwer:
#: każdy sekret jest osobnym poświadczeniem systemd (`LoadCredentialEncrypted=`)
#: w katalogu `$CREDENTIALS_DIRECTORY`, a jego nazwa niesie NIP podmiotu.
ZRODLO_DPAPI = "dpapi"
ZRODLO_SYSTEMD = "systemd-credentials"
ZRODLA_SEKRETOW = (ZRODLO_DPAPI, ZRODLO_SYSTEMD)

#: Zmienna, w której systemd podaje usłudze katalog odszyfrowanych
#: poświadczeń (`man systemd.exec`, „Credentials”).
ZMIENNA_KATALOGU_POSWIADCZEN = "CREDENTIALS_DIRECTORY"


def zrodlo_sekretow(cfg: Konfiguracja) -> str:
    """Źródło sekretów z `config.toml [sekrety] zrodlo`.

    Klucz jest WYMAGANY, bez wartości domyślnej (reguła 5 „program nie
    zgaduje”). Domyślne `dpapi` na serwerze szukałoby certyfikatu w
    katalogu, którego tam nie ma, a domyślne `systemd-credentials` na
    laptopie zgubiłoby certyfikat właściciela. W obu przypadkach wynik
    wyglądałby jak „nie ma certyfikatu”, a prawdziwa przyczyna to
    brak jednej linii w configu."""
    sekcja = cfg.dane_surowe.get("sekrety", {})
    zrodlo = sekcja.get("zrodlo")
    if zrodlo is None:
        raise KonfiguracjaError(
            f"{cfg.plik_config}: brak klucza [sekrety] zrodlo. Wpisz "
            f'zrodlo = "{ZRODLO_DPAPI}" (laptop z Windows, hasło .p12 przez '
            f'DPAPI) albo zrodlo = "{ZRODLO_SYSTEMD}" (serwer, poświadczenia '
            "systemd). Program nie wybiera źródła sekretów sam.", kod="konfiguracja.sekrety_zrodlo_brak"
        )
    if zrodlo not in ZRODLA_SEKRETOW:
        raise KonfiguracjaError(
            f"{cfg.plik_config}: [sekrety] zrodlo={zrodlo!r} nieznane — "
            f"dozwolone: {', '.join(repr(z) for z in ZRODLA_SEKRETOW)}.", kod="konfiguracja.sekrety_zrodlo_nieznane"
        )
    return str(zrodlo)


def nazwa_poswiadczenia(cfg: Konfiguracja, nazwa: str) -> str:
    """Nazwa poświadczenia systemd dla sekretu `nazwa` podmiotu z `cfg`:
    `<NIP>.<nazwa>`, np. `1122003017.ksef-prod.p12`,
    `1122003017.haslo_p12_prod`, `1122003017.secrets.toml`.

    NIP w nazwie z tego samego powodu co podkatalog NIP-u w układzie
    `dpapi` (`sciezka_sekretu`): certyfikat KSeF jest wydawany na NIP, a
    spółka po założeniu dostaje własne poświadczenia bez kolizji z JDG."""
    return f"{cfg.firma_nip}.{nazwa}"


def _katalog_poswiadczen() -> Path:
    """Katalog `$CREDENTIALS_DIRECTORY`. Brak zmiennej to odmowa: proces
    nie został uruchomiony przez unit z `LoadCredentialEncrypted=` (albo
    przez wrapper `systemd-run`), więc żadnego sekretu nie ma skąd wziąć,
    a zwykłe „nie ma certyfikatu” ukryłoby tę przyczynę."""
    surowa = os.environ.get(ZMIENNA_KATALOGU_POSWIADCZEN, "")
    if not surowa:
        raise SekretyError(
            f"[sekrety] zrodlo = \"{ZRODLO_SYSTEMD}\", ale proces nie ma zmiennej "
            f"{ZMIENNA_KATALOGU_POSWIADCZEN}. Uruchom polecenie przez usługę "
            "systemd z LoadCredentialEncrypted= albo przez wrapper "
            "/usr/local/bin/eliczydlo, nie wprost.", kod="sekrety.brak_credentials_directory"
        )
    return Path(surowa)


def sciezka_sekretu(cfg: Konfiguracja, nazwa: str) -> Path:
    """Gdzie leży plik sekretu `nazwa` dla podmiotu z `cfg`.

    Jedyne miejsce, które rozstrzyga układ katalogu sekretów — reszta
    modułu (i `uslugi.diagnostyka`) woła wyłącznie to, żeby odczyt i
    komunikat „wklej tutaj" nie rozjechały się na dwie różne ścieżki.

    Źródło `dpapi`: `{[sekrety].katalog}/{NIP}/<nazwa>`. Płaski plik leżący
    wprost w katalogu wspólnym (układ sprzed podziału na podmioty) NIE jest
    czytany. Program nie zgaduje, czyj jest: gdy dwa podmioty dzielą katalog
    wspólny, płaski plik nie ma jednoznacznego właściciela, a rejestr podmiotów
    leży w `uslugi`, poza `core`, więc ta warstwa nie wie, ilu ich jest.
    Materiał przenosi się ręcznie do katalogu podmiotu.

    Źródło `systemd-credentials`: `$CREDENTIALS_DIRECTORY/<NIP>.<nazwa>`
    (`nazwa_poswiadczenia`). Brak klucza `zrodlo` to odmowa (`zrodlo_sekretow`)."""
    if zrodlo_sekretow(cfg) == ZRODLO_SYSTEMD:
        return _katalog_poswiadczen() / nazwa_poswiadczenia(cfg, nazwa)
    return cfg.sekrety_katalog / nazwa


def komunikat_ukladu_plaskiego(cfg: Konfiguracja, nazwa: str) -> str | None:
    """Komunikat o pliku `nazwa`, który leży w starym, płaskim układzie
    (wprost w `[sekrety] katalog`), a nie w katalogu podmiotu. `None`, gdy
    plik jest w katalogu podmiotu albo nigdzie nie leży.

    Plik NIE jest czytany, tylko sprawdzany pod kątem istnienia: program nie
    wie, czyj jest, więc nie przyjmuje jego treści. Komunikat podaje pełną
    ścieżkę źródłową i docelową, żeby właściciel przeniósł plik bez zgadywania.
    Przy źródle `systemd-credentials` układu płaskiego nie ma, więc `None`."""
    if zrodlo_sekretow(cfg) == ZRODLO_SYSTEMD:
        return None
    stary = cfg.sekrety_katalog_wspolny / nazwa
    if sciezka_sekretu(cfg, nazwa).is_file() or not stary.is_file():
        return None
    nowy = sciezka_sekretu(cfg, nazwa)
    return (
        f"Plik {stary} leży w starym, wspólnym katalogu sekretów. Program czyta "
        f"sekrety podmiotu NIP {cfg.firma_nip} tylko z jego katalogu, więc go "
        f"nie użyje. Przenieś plik do {nowy} (utwórz katalog {nowy.parent}, "
        "jeśli go nie ma). Sprawdź przy tym, czy plik należy do tego podmiotu."
    )


def _odmow_przy_ukladzie_plaskim(cfg: Konfiguracja, nazwa: str) -> None:
    """Odmowa, gdy `nazwa` brakuje w katalogu podmiotu, a leży w starym układzie.
    Bez tego wołający dostałby `None` i wziąłby brak sekretu za brak konfiguracji
    (produkcja: „brak certyfikatu”, test: po cichu self-signed)."""
    komunikat = komunikat_ukladu_plaskiego(cfg, nazwa)
    if komunikat is not None:
        raise SekretyError(komunikat, kod="sekrety.uklad_plaski")


def _haslo_p12(cfg: Konfiguracja, srodowisko: str) -> tuple[bytes | None, str | None]:
    """Hasło do pliku .p12 z `secrets.toml` obok niego w katalogu
    sekretów, razem z ostrzeżeniem o jego stanie. Hasło jest `None`,
    jeśli go nie ma (np. .p12 nieszyfrowany hasłem, tylko dostępem do
    katalogu) — ostrzeżenie jest wtedy też `None`.

    Preferowany klucz to `haslo_p12_{srodowisko}_dpapi` — szyfrogram
    DPAPI w base64, czytelny wyłącznie z konta Windows, które go zapisało
    (patrz `core.dpapi`). Zapisać go można poleceniem
    `eliczydlo sekrety zaszyfruj-haslo-p12`.

    Stary klucz `haslo_p12_{srodowisko}` z hasłem jawnym tekstem jest
    nadal czytany — plik sekretów należy do właściciela i nie wolno mu go
    unieruchomić zmianą w programie — ale użycie jest głośno ostrzegane.
    Wpis DPAPI ma pierwszeństwo, jeśli oba istnieją.

    Ostrzeżenie wraca jako WARTOŚĆ, nie `print` — funkcja
    domenowa nie wie, czy woła ją CLI czy wątek roboczy GUI (ten sam
    powód co dla białej listy VAT). `wczytaj_certyfikat_ksef` niżej
    niesie je dalej w `CertyfikatKSeF.ostrzezenie_bezpieczenstwa`.

    Przy źródle `systemd-credentials` hasło jest osobnym poświadczeniem
    `<NIP>.haslo_p12_{srodowisko}`, zaszyfrowanym przez `systemd-creds`
    (żadnego wpisu w `secrets.toml`, żadnego ostrzeżenia o jawnym tekście,
    bo plik jawny istnieje tylko w pamięci usługi)."""
    if zrodlo_sekretow(cfg) == ZRODLO_SYSTEMD:
        return _haslo_p12_z_poswiadczenia(cfg, srodowisko), None
    plik = sciezka_sekretu(cfg, "secrets.toml")
    if not plik.is_file():
        return None, None
    with plik.open("rb") as f:
        dane = tomllib.load(f)
    sekcja = dane.get("ksef", {})

    szyfrogram = sekcja.get(f"haslo_p12_{srodowisko}_dpapi")
    if szyfrogram:
        try:
            return dpapi.odszyfruj(str(szyfrogram)), None
        except SekretyError as blad:
            raise SekretyError(
                f"{plik}: [ksef] haslo_p12_{srodowisko}_dpapi nie daje się "
                f"odszyfrować.\n{blad}", kod="sekrety.haslo_p12_nieodszyfrowane"
            ) from blad

    haslo = sekcja.get(f"haslo_p12_{srodowisko}")
    if not haslo:
        return None, None
    if srodowisko == "demo":
        # Na demo bez rady o szyfrowaniu: polecenie `sekrety zaszyfruj-haslo-p12` przyjmuje tylko test i prod.
        ostrzezenie = f"hasoło do ksef-{srodowisko}.p12 leży w {plik} jawnym tekstem."
    else:
        ostrzezenie = (
            f"hasoło do ksef-{srodowisko}.p12 leży w {plik} jawnym tekstem. "
            "Zaszyfruj je poleceniem `eliczydlo sekrety zaszyfruj-haslo-p12` "
            "i usuń jawny wpis."
        )
    return str(haslo).encode("utf-8"), ostrzezenie


def _haslo_p12_z_poswiadczenia(cfg: Konfiguracja, srodowisko: str) -> bytes | None:
    """Hasło do `.p12` z poświadczenia `<NIP>.haslo_p12_{srodowisko}`.
    `None`, gdy poświadczenia nie ma (ten sam kontrakt co wpis w
    `secrets.toml`: `.p12` bez hasła).

    Bajty są brane dosłownie. Znak nowej linii na końcu to odmowa, nie
    obcięcie: `echo haslo | systemd-creds encrypt` dokleja `\\n`, a
    program nie zgaduje, czy należy on do hasła. Zamiast mylącego „złe
    hasło” z `pkcs12` właściciel dostaje przyczynę i poprawne polecenie."""
    plik = sciezka_sekretu(cfg, f"haslo_p12_{srodowisko}")
    if not plik.is_file():
        return None
    haslo = plik.read_bytes()
    if haslo.endswith(b"\n"):
        raise SekretyError(
            f"poświadczenie {plik.name} kończy się znakiem nowej linii. "
            "Zaszyfruj hasło bez niego: printf '%s' 'HASLO' | systemd-creds "
            f"encrypt --with-key=host --name={plik.name} - {plik.name}.cred", kod="sekrety.poswiadczenie_znak_nowej_linii"
        )
    return haslo


def wymagaj_zrodla_dpapi(cfg: Konfiguracja, srodowisko: str) -> None:
    """Odmowa (`SekretyError` z gotowym poleceniem `systemd-creds`), gdy
    źródłem sekretów nie jest DPAPI. Osobno od `zaszyfruj_haslo_p12`, żeby
    CLI mogło odmówić ZANIM poprosi o hasło."""
    if zrodlo_sekretow(cfg) == ZRODLO_SYSTEMD:
        nazwa = nazwa_poswiadczenia(cfg, f"haslo_p12_{srodowisko}")
        raise SekretyError(
            f'[sekrety] zrodlo = "{ZRODLO_SYSTEMD}": hasła nie szyfruje się '
            "DPAPI. Na serwerze: printf '%s' 'HASLO' | systemd-creds encrypt "
            f"--with-key=host --name={nazwa} - /etc/eliczydlo/creds/{nazwa}.cred", kod="sekrety.zrodlo_dpapi_niedostepne"
        )


def zaszyfruj_haslo_p12(cfg: Konfiguracja, srodowisko: str, haslo: str) -> str:
    """Zwraca wpis do wklejenia do `secrets.toml` w sekcji `[ksef]`.

    Program celowo NIE zapisuje `secrets.toml` sam: plik należy do
    właściciela, bywa edytowany ręcznie i zawiera sekrety niezwiązane z tym
    programem. Nadpisywanie go automatycznie znaczyłoby, że awaria w
    połowie zapisu kasuje cudze wpisy.

    Tylko dla źródła `dpapi`. Przy `systemd-credentials` hasło szyfruje
    `systemd-creds` na serwerze; wpis DPAPI byłby tam nieczytelny, więc
    zamiast niego funkcja odmawia i podaje polecenie."""
    wymagaj_zrodla_dpapi(cfg, srodowisko)
    return f'haslo_p12_{srodowisko}_dpapi = "{dpapi.zaszyfruj(haslo.encode("utf-8"))}"'


def wymagaj_zrodla_dpapi_smtp(cfg: Konfiguracja) -> None:
    """Odmowa (`SekretyError` z gotowym poleceniem `systemd-creds`), gdy
    źródłem sekretów nie jest DPAPI. Odpowiednik `wymagaj_zrodla_dpapi`
    dla hasła SMTP; CLI odmawia ZANIM poprosi o hasło."""
    if zrodlo_sekretow(cfg) == ZRODLO_SYSTEMD:
        nazwa = nazwa_poswiadczenia(cfg, "haslo_smtp")
        raise SekretyError(
            f'[sekrety] zrodlo = "{ZRODLO_SYSTEMD}": hasła nie szyfruje się '
            "DPAPI. Na serwerze: printf '%s' 'HASLO' | systemd-creds encrypt "
            f"--with-key=host --name={nazwa} - /etc/eliczydlo/creds/{nazwa}.cred", kod="sekrety.zrodlo_dpapi_niedostepne"
        )


def zaszyfruj_haslo_smtp(cfg: Konfiguracja, haslo: str) -> str:
    """Zwraca wpis do wklejenia do `secrets.toml` w sekcji `[mail]`.

    Ten sam kontrakt co `zaszyfruj_haslo_p12`: program NIE zapisuje
    `secrets.toml` sam (plik należy do właściciela), a przy źródle
    `systemd-credentials` odmawia i podaje polecenie `systemd-creds`."""
    wymagaj_zrodla_dpapi_smtp(cfg)
    return f'haslo_smtp_dpapi = "{dpapi.zaszyfruj(haslo.encode("utf-8"))}"'


def _haslo_smtp_z_poswiadczenia(cfg: Konfiguracja) -> str | None:
    """Hasło SMTP z poświadczenia `<NIP>.haslo_smtp`. `None`, gdy
    poświadczenia nie ma.

    Bajty są brane dosłownie, więc znak nowej linii na końcu jest
    odmową, nie obcięciem — `echo haslo | systemd-creds encrypt` dokleja
    `\\n`, a program nie zgaduje, czy należy on do hasła (ta sama
    decyzja co w `_haslo_p12_z_poswiadczenia`)."""
    plik = sciezka_sekretu(cfg, "haslo_smtp")
    if not plik.is_file():
        return None
    haslo = plik.read_bytes()
    if haslo.endswith(b"\n"):
        raise SekretyError(
            f"poświadczenie {plik.name} kończy się znakiem nowej linii. "
            "Zaszyfruj hasło bez niego: printf '%s' 'HASLO' | systemd-creds "
            f"encrypt --with-key=host --name={plik.name} - {plik.name}.cred", kod="sekrety.poswiadczenie_znak_nowej_linii"
        )
    return haslo.decode("utf-8")


def wczytaj_haslo_smtp(cfg: Konfiguracja) -> str | None:
    """Hasło konta SMTP (`[mail] uzytkownik`) podmiotu z `cfg`. Zwraca
    `None`, gdy sekretu nie ma w katalogu podmiotu — to NIE jest błąd tego
    modułu (chyba że `secrets.toml` leży w starym układzie płaskim, wtedy
    odmowa z komunikatem o przeniesieniu). Wołający
    (`uslugi.mail`) decyduje, czy brak hasła ma zatrzymać wysyłkę z
    czytelnym `KonfiguracjaError` (tak, wysyłka bez hasła jest
    odmawiana, nie ponawiana).

    Preferowany klucz to `haslo_smtp_dpapi` w `secrets.toml` (szyfrogram
    DPAPI w base64, patrz `core.dpapi`; zapisuje go polecenie
    `eliczydlo sekrety zaszyfruj-haslo-smtp`). Przy źródle
    `systemd-credentials` hasło jest poświadczeniem
    `<NIP>.haslo_smtp`.

    W ODRÓŻNIENIU OD `_haslo_p12` NIE MA tu jawnego klucza zapasowego:
    hasło `.p12` żyło w `secrets.toml` jawnym tekstem zanim powstał
    szyfrogram DPAPI, więc program musiał nadal czytać stary wpis.
    Hasło SMTP rodzi się razem z tą funkcją — nie ma dla niego stanu
    "sprzed", a zapis hasła jawnym tekstem w pliku, który bywa edytowany
    i kopiowany, to ryzyko bez potrzeby. Sekretu brak = zwykłe `None`."""
    if zrodlo_sekretow(cfg) == ZRODLO_SYSTEMD:
        return _haslo_smtp_z_poswiadczenia(cfg)
    plik = sciezka_sekretu(cfg, "secrets.toml")
    if not plik.is_file():
        _odmow_przy_ukladzie_plaskim(cfg, "secrets.toml")
        return None
    with plik.open("rb") as f:
        dane = tomllib.load(f)
    szyfrogram = dane.get("mail", {}).get("haslo_smtp_dpapi")
    if not szyfrogram:
        return None
    try:
        return dpapi.odszyfruj(str(szyfrogram)).decode("utf-8")
    except SekretyError as blad:
        raise SekretyError(
            f"{plik}: [mail] haslo_smtp_dpapi nie daje się odszyfrować.\n{blad}", kod="sekrety.haslo_smtp_nieodszyfrowane"
        ) from blad


def wczytaj_certyfikat_ksef(cfg: Konfiguracja, srodowisko: str) -> CertyfikatKSeF | None:
    """Wczytuje `ksef-{srodowisko}.p12` z katalogu sekretów.

    Zwraca `None`, jeśli pliku nie ma w katalogu podmiotu — to NIE jest
    błąd tego modułu: wołający (`ksef.auth`) decyduje, czy brak certyfikatu
    produkcyjnego ma zatrzymać program (środowisko prod) czy sięgnąć po
    fallback (środowisko test). Wyjątek: plik leży w starym układzie płaskim,
    wtedy odmawia z komunikatem, dokąd go przenieść, bo fallback zmilczałby
    prawdziwą przyczynę (`_odmow_przy_ukladzie_plaskim`).
    """
    nazwa_p12 = f"ksef-{srodowisko}.p12"
    plik = sciezka_sekretu(cfg, nazwa_p12)
    if not plik.is_file():
        return None

    haslo, ostrzezenie_hasla = _haslo_p12(cfg, srodowisko)
    ostrzezenie = "\n".join(
        tekst
        for tekst in (
            ostrzezenie_hasla,
        )
        if tekst
    ) or None
    dane = plik.read_bytes()
    try:
        klucz, cert, _dodatkowe = pkcs12.load_key_and_certificates(dane, haslo)
    except Exception as exc:  # cryptography rzuca różne typy zależnie od wady pliku
        if haslo is None:
            # Zaszyfrowany plik bez hasła: najczęściej hasło zostało w starym `secrets.toml`.
            _odmow_przy_ukladzie_plaskim(cfg, "secrets.toml")
        raise SekretyError(f"Nie udało się odczytać {plik}: {exc}", kod="sekrety.certyfikat_ksef_nieczytelny") from exc

    if klucz is None or cert is None:
        raise SekretyError(f"{plik} nie zawiera kompletnej pary klucz+certyfikat", kod="sekrety.certyfikat_ksef_bez_pary")

    if not isinstance(klucz, (RSAPrivateKey, DSAPrivateKey, EllipticCurvePrivateKey)):
        raise SekretyError(
            f"{plik} zawiera klucz typu {type(klucz).__name__}, którym nie da się "
            "podpisać XAdES. KSeF wymaga certyfikatu z kluczem RSA.", kod="sekrety.certyfikat_ksef_zly_typ_klucza"
        )

    cert_pem = cert.public_bytes(Encoding.PEM).decode("ascii")
    return CertyfikatKSeF(
        cert_pem=cert_pem, klucz=klucz, ostrzezenie_bezpieczenstwa=ostrzezenie
    )


def wczytaj_certyfikat_offline_ksef(cfg: Konfiguracja, srodowisko: str) -> CertyfikatOffline | None:
    """Wczytuje `ksef-offline-{srodowisko}.p12` zapisany przez `ksef.certyfikaty`.

    Zwraca `None`, gdy pliku nie ma: wołający odmawia tylko te PDF-y, które bez
    KOD II nie mogą powstać. Plik zapisany jest bez hasła (`zapisz_p12_ksef`),
    więc nie czyta się go hasłem do pliku logowania. Klucz tylko EC P-256 albo
    RSA min. 2048 bitów, bo tylko te algorytmy KOD II opisuje dokumentacja KSeF."""
    nazwa_p12 = f"ksef-offline-{srodowisko}.p12"
    plik = sciezka_sekretu(cfg, nazwa_p12)
    if not plik.is_file():
        _odmow_przy_ukladzie_plaskim(cfg, nazwa_p12)
        return None
    try:
        klucz, cert, _dodatkowe = pkcs12.load_key_and_certificates(plik.read_bytes(), None)
    except Exception as exc:  # cryptography rzuca różne typy zależnie od wady pliku
        raise SekretyError(f"Nie udało się odczytać {plik}: {exc}", kod="sekrety.certyfikat_offline_nieczytelny") from exc
    if klucz is None or cert is None:
        raise SekretyError(f"{plik} nie zawiera kompletnej pary klucz+certyfikat", kod="sekrety.certyfikat_offline_bez_pary")
    if isinstance(klucz, EllipticCurvePrivateKey):
        if klucz.curve.name != "secp256r1":
            raise SekretyError(f"{plik}: KOD II wymaga krzywej P-256, a klucz jest na {klucz.curve.name}", kod="sekrety.certyfikat_offline_zla_krzywa")
    elif isinstance(klucz, RSAPrivateKey):
        if klucz.key_size < 2048:
            raise SekretyError(f"{plik}: KOD II wymaga RSA min. 2048 bitów, a klucz ma {klucz.key_size}", kod="sekrety.certyfikat_offline_za_krotki_klucz")
    else:
        raise SekretyError(f"{plik} zawiera klucz typu {type(klucz).__name__}, którym nie podpisze się KOD II", kod="sekrety.certyfikat_offline_zly_typ_klucza")
    numer_hex = f"{cert.serial_number:X}"
    if len(numer_hex) % 2:
        numer_hex = "0" + numer_hex
    return CertyfikatOffline(klucz=klucz, numer_seryjny=numer_hex)


def wazne_do_offline_ksef(cfg: Konfiguracja, srodowisko: str) -> datetime | None:
    """Koniec ważności certyfikatu offline (`not_valid_after`) z `ksef-offline-{srodowisko}.p12`.

    Czyta tylko datę. Klucz prywatny z pliku zostaje w tej funkcji i nie wychodzi dalej. `None`, gdy
    pliku nie ma: wtedy nie ma czego pilnować."""
    plik = sciezka_sekretu(cfg, f"ksef-offline-{srodowisko}.p12")
    if not plik.is_file():
        return None
    try:
        _klucz, cert, _dodatkowe = pkcs12.load_key_and_certificates(plik.read_bytes(), None)
    except Exception as exc:  # cryptography rzuca różne typy zależnie od wady pliku
        raise SekretyError(f"Nie udało się odczytać {plik}: {exc}", kod="sekrety.certyfikat_offline_nieczytelny") from exc
    if cert is None:
        raise SekretyError(f"{plik} nie zawiera certyfikatu", kod="sekrety.certyfikat_offline_bez_pary")
    return cert.not_valid_after_utc


def wczytaj_klucz_gus(cfg: Konfiguracja) -> str | None:
    """Wczytuje klucz użytkownika GUS REGON BIR1 dla środowiska
    produkcyjnego z pliku sekretu `klucz-gus.txt` (katalog sekretów albo
    poświadczenie systemd `<NIP>.klucz-gus.txt`, jak każdy sekret przez
    `sciezka_sekretu`).

    Zwraca `None`, gdy pliku nie ma — to nie jest błąd TEGO modułu:
    wołający (`uslugi.kontrahenci.sprawdz_gus_i_zapisz_cache` przez
    `kontrahenci.gus.klucz_dla_srodowiska`) decyduje, czy sprawdzanie
    w produkcyjnym REGONIE bez klucza ma być odmową, czy sprawdzenie
    idzie do środowiska testowego z kluczem publicznym."""
    plik = sciezka_sekretu(cfg, "klucz-gus.txt")
    if not plik.is_file():
        _odmow_przy_ukladzie_plaskim(cfg, "klucz-gus.txt")
        return None
    klucz = plik.read_text(encoding="utf-8").strip()
    return klucz or None


def _ustaw_prawa_wlasciciela(plik: Path) -> None:
    """0600 na pliku z kluczem prywatnym. Na POSIX to jedyna bariera poza
    uprawnieniami katalogu; na Windows wywołanie bywa nieobsługiwane —
    tam o dostęp decyduje ACL katalogu z `[sekrety] katalog`, więc ciche
    przejście obok jest uczciwe."""
    try:
        plik.chmod(0o600)
    except OSError:
        pass


def zapisz_klucz_pem(sciezka: Path, klucz: KluczPodpisu) -> None:
    """Klucz prywatny oczekujący na wystawienie wniosku certyfikacyjnego
    (`ksef.certyfikaty`), do katalogu sekretów, bez hasła — tak jak `.p12`
    bez wpisu `haslo_p12_*`: plik i katalog są barierą, nie hasło w
    `secrets.toml`. Wołający zapisuje go PRZED wyjściem do sieci, żeby
    złożony wniosek nie stracił klucza przy awarii."""
    sciezka.parent.mkdir(parents=True, exist_ok=True)
    zapisz_atomowo(sciezka, klucz.private_bytes(
        Encoding.PEM,
        PrivateFormat.PKCS8,
        NoEncryption(),
    ), tryb=0o600)
    _ustaw_prawa_wlasciciela(sciezka)


def wczytaj_klucz_pem(sciezka: Path) -> KluczPodpisu:
    """Droga powrotna `zapisz_klucz_pem` — kontynuacja wniosku po przerwaniu."""
    try:
        klucz = load_pem_private_key(sciezka.read_bytes(), password=None)
    except Exception as exc:
        raise SekretyError(
            f"Nie udało się odczytać klucza z {sciezka}: {exc}", kod="sekrety.klucz_pem_nieczytelny"
        ) from exc
    if not isinstance(klucz, (RSAPrivateKey, DSAPrivateKey, EllipticCurvePrivateKey)):
        raise SekretyError(
            f"{sciezka} zawiera klucz typu {type(klucz).__name__}, którym nie da się "
            "podpisać XAdES.", kod="sekrety.klucz_pem_zly_typ"
        )
    return klucz


def zapisz_p12_ksef(
    cfg: Konfiguracja, nazwa: str, *, cert_der: bytes, klucz: KluczPodpisu, srodowisko: str
) -> tuple[str, ...]:
    """Zapis pary certyfikat+klucz jako `nazwa` (np. `ksef-demo.p12`) w
    katalogu sekretów — droga, którą wniosek certyfikacyjny z
    `ksef.certyfikaty` dostarcza plik wymagany przez `ksef.auth`.

    Gdy plik już leży w katalogu (odnowienie), nowy szyfruje się hasłem, które zwraca
    `_haslo_p12` dla `srodowisko` — tym samym, którym czyta go `wczytaj_certyfikat_ksef`. Bez hasła
    w `secrets.toml` i przy pierwszym zapisie plik idzie bez szyfrowania (pozycja `haslo_p12_*` jest
    opcjonalna). Barierą jest katalog sekretów poza repozytorium i prawa 0600.

    Plik .p12 jest materiałem PROGRAMU, więc program go zapisuje — w
    odróżnieniu od `secrets.toml`, który bywa edytowany ręcznie i zawiera
    sekrety niezwiązane z programem (patrz `zaszyfruj_haslo_p12`)."""
    if zrodlo_sekretow(cfg) == ZRODLO_SYSTEMD:
        raise SekretyError(
            f'[sekrety] zrodlo = "{ZRODLO_SYSTEMD}": program nie zapisuje do '
            "$CREDENTIALS_DIRECTORY — ten katalog uzupełnia systemd przy starcie "
            "jednostki. Zapisz certyfikat tam, gdzie powstaje (laptop), i zainstaluj "
            f"go na serwerze: printf '%s' PLIK | systemd-creds encrypt --with-key=host "
            f"--name={nazwa_poswiadczenia(cfg, nazwa)} - "
            f"/etc/eliczydlo/creds/{nazwa_poswiadczenia(cfg, nazwa)}.cred", kod="sekrety.zapis_p12_systemd"
        )
    cert = load_der_x509_certificate(cert_der)
    plik = sciezka_sekretu(cfg, nazwa)
    plik.parent.mkdir(parents=True, exist_ok=True)
    haslo = _haslo_p12(cfg, srodowisko)[0] if plik.exists() else None
    szyfrowanie = BestAvailableEncryption(haslo) if haslo else NoEncryption()
    zapisz_atomowo(
        plik,
        pkcs12.serialize_key_and_certificates(
            nazwa.encode("utf-8"), klucz, cert, None, szyfrowanie
        ),
        tryb=0o600,
    )
    _ustaw_prawa_wlasciciela(plik)
    return ()
