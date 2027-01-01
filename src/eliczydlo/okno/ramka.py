"""Ramka okna: pokazuje stronę lokalną w oknie pywebview albo w przeglądarce.

Plik uruchamia się jako skrypt (`okno/ramka.py`), więc używa tylko biblioteki
standardowej i `webview`. Nie importuje pakietu `eliczydlo`. Składnia Pythona 3.12.

Wywołanie: `ramka.py [--przegladarka] [--kopia] -- PROGRAM... -- ARGUMENTY...`. PROGRAM to program bazowy,
który dostaje zlecenie ksiąg (`zlecenie-ksiag --plik ...`). ARGUMENTY to polecenie strony,
np. `strona-lokalna --config PLIK`. `--kopia` mówi, że strona czyta kopię: wtedy ramka nie bierze
adresu serwera z okno.toml, bo kopia ma tryb serwera.
"""

from __future__ import annotations

import argparse
import base64
import ctypes
import html
import json
import os
import queue
import re
import secrets
import subprocess
import sys
import threading
import time
import tomllib
import urllib.parse
import urllib.request
import webbrowser
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, TextIO

if TYPE_CHECKING:
    from webview import Window

LIMIT_STRONY_S: Final = 90
BILET_ZYCIE_S: Final = 60
# Ile najwyżej czekamy na pokazanie okna przed zamknięciem go przez koniec strony.
LIMIT_POKAZANIA_OKNA_S: Final = 15
NAZWA: Final = "eLiczydło"
# Kod wyjścia, gdy okna systemowego nie da się pokazać (brak GTK albo pywebview). Wybór go rozpoznaje.
KOD_BRAK_OKNA: Final = 3
SILNIK_WINDOWS: Final = "edgechromium"
SILNIK_LINUX: Final = "gtk"
_MB_INFORMACJA: Final = 0x40
_MB_TAK_NIE: Final = 0x24  # MB_YESNO | MB_ICONQUESTION
_IDYES: Final = 6
_WEBVIEW2: Final = "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
# Strona działa na pętli zwrotnej. Proxy z ustawień systemu by ją zasłoniło.
_OTWIERACZ = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class Odmowa(Exception):
    """Odmowa dla użytkownika: kod z rejestru `okno.*`, tekst i co zrobić dalej."""

    def __init__(self, kod: str, komunikat: str, co_dalej: str) -> None:
        super().__init__(komunikat)
        self.kod = kod
        self.komunikat = komunikat
        self.co_dalej = co_dalej


@dataclass(frozen=True, slots=True)
class Proces:
    uchwyt: subprocess.Popen[str]
    adres: str
    wejscie: str


@dataclass(frozen=True, slots=True)
class UstawieniaOkna:
    tryb: str
    adres: str
    widok: str
    stan: Path
    program: tuple[str, ...]
    argumenty: tuple[str, ...]
    kopia: bool = False


# Pliki, których program nie otwiera po pobraniu. Zapis takiego pliku nadal się udaje.
_WYKONYWALNE: Final = frozenset(
    {".exe", ".com", ".bat", ".cmd", ".msi", ".scr", ".ps1", ".vbs", ".js", ".jse", ".wsf", ".reg",
     ".lnk", ".sh", ".py", ".jar", ".appimage", ".run", ".desktop"}
)


def katalog_pobran(dom: Path, srodowisko: Mapping[str, str]) -> Path:
    # Okno zapisu startuje w katalogu pobrań: najpierw ustawionym w systemie, potem ~/Pobrane i ~/Downloads,
    # a na końcu w katalogu domowym. Zawsze zwraca istniejący katalog, bo okno bez katalogu startowego nie działa.
    for kandydat in (_pobrane_z_user_dirs(dom, srodowisko), dom / "Pobrane", dom / "Downloads"):
        if kandydat is not None and kandydat.is_dir():
            return kandydat
    return dom


def _pobrane_z_user_dirs(dom: Path, srodowisko: Mapping[str, str]) -> Path | None:
    # Plik `user-dirs.dirs` zapisuje wiersz `XDG_DOWNLOAD_DIR="$HOME/..."` w katalogu konfiguracji.
    konfiguracja = Path(srodowisko.get("XDG_CONFIG_HOME") or dom / ".config")
    try:
        tekst = (konfiguracja / "user-dirs.dirs").read_text(encoding="utf-8")
    except OSError:
        return None
    for linia in tekst.splitlines():
        klucz, _, wartosc = linia.partition("=")
        if klucz.strip() == "XDG_DOWNLOAD_DIR":
            wartosc = wartosc.strip().strip('"').replace("$HOME", str(dom))
            return Path(wartosc) if wartosc else None
    return None


def zbuduj_most() -> tuple[object, Callable[[Window], None]]:
    """Obiekt `js_api` okna i funkcja, która podpina do niego okno.

    Strona oddaje pobrany plik, a zapis i pytanie o otwarcie robi program. Tylko program zna koniec pobrania
    i ścieżkę pliku, więc dopiero tu można zapytać „Otworzyć plik?”.

    Okno trzyma domknięcie, a nie atrybut obiektu, bo pywebview wykonuje po nazwie dowolny atrybut `js_api`,
    także prywatny. Obiekt ma więc tylko metodę `zapisz_pobranie`. Na stronę wchodzi tylko nasz kod, a CSP
    `default-src 'self'` blokuje obcy.

    Odpowiedź do strony nie zawsze wraca. pywebview oddaje wynik przez `evaluate_js`, a WebKitGTK odrzuca go przy CSP
    bez `unsafe-eval`. Funkcja wykonuje się przed zwrotem, więc zapis i pytanie działają tak samo. Strona nie może
    więc na odpowiedź czekać, a o nieudanym zapisie mówi program.
    """
    okno: list[Window] = []

    def zapisz(nazwa: str, dane: str) -> bool:
        if not okno:
            raise RuntimeError("Okno nie jest jeszcze gotowe do zapisu pliku.")
        try:
            bajty = base64.b64decode(dane, validate=True)
        except ValueError:
            komunikat_systemowy(NAZWA, "Plik nie został zapisany, bo strona oddała uszkodzone dane. Pobierz go jeszcze raz.")
            return False
        import webview

        wybrane = okno[0].create_file_dialog(
            webview.FileDialog.SAVE,
            directory=str(katalog_pobran(Path.home(), os.environ)),
            save_filename=Path(nazwa).name,
        )
        if not wybrane:
            return False
        sciezka = Path(wybrane[0])
        try:
            sciezka.write_bytes(bajty)
        except OSError as blad:
            komunikat_systemowy(NAZWA, f"Plik {sciezka} nie został zapisany: {blad.strerror or blad}. Wybierz inne miejsce.")
            return False
        if sciezka.suffix.lower() not in _WYKONYWALNE and zapytaj_systemowo(NAZWA, "Otworzyć plik?"):
            otworz_plik(sciezka)
        return True

    class _Most:
        def zapisz_pobranie(self, nazwa: str, dane: str) -> bool:
            return zapisz(nazwa, dane)

    # pywebview generuje funkcje `js_api` przez `new Function` w `_createApi`, a CSP strony tego zabrania. Metoda zostaje
    # dostępna z Pythona przez `_js_api`, a strona woła ją przez `_jsApiCallback`, więc z listy funkcji wypada.
    setattr(_Most.zapisz_pobranie, "_serializable", False)
    return _Most(), okno.append


def otworz_plik(sciezka: Path) -> None:
    # Na Windows program systemowy otwiera plik przez skojarzenie. Na Linuksie robi to xdg-open.
    if sys.platform == "win32":
        os.startfile(sciezka)
        return
    subprocess.Popen(["xdg-open", str(sciezka)])


def silnik_okna(platforma: str) -> str:
    # Silnik podajemy jawnie. Bez tego pywebview wybiera renderer sam i na Windows
    # mógłby dać coś innego niż WebView2.
    if platforma == "win32":
        return SILNIK_WINDOWS
    if platforma.startswith("linux"):
        return SILNIK_LINUX
    raise ValueError(f"Okno nie obsługuje systemu {platforma!r}.")


def sprawdz_adres(adres: str) -> None:
    # Serwer wolno wskazać tylko przez https. Lokalna strona podaje port, więc adres
    # pętli zwrotnej bez portu jest pomyłką.
    try:
        dane = urllib.parse.urlsplit(adres)
        port = dane.port
    except ValueError:
        port = None
        dane = urllib.parse.urlsplit("")
    https = dane.scheme == "https" and bool(dane.hostname)
    pętla = dane.scheme == "http" and dane.hostname == "127.0.0.1" and port is not None
    if not (https or pętla):
        raise Odmowa(
            "okno.zly_adres",
            f"Adres {adres!r} nie jest adresem serwera.",
            "Ustaw adres https w okno.toml.",
        )


# Stała z Win32 API. `subprocess.CREATE_NO_WINDOW` istnieje tylko na Windows, więc wartość wpisujemy wprost.
_CREATE_NO_WINDOW: Final = 0x08000000


def _flagi_strony(platforma: str) -> int:
    # Na Windows strona działa bez okna konsoli, bo użytkownik widzi tylko okno programu.
    return _CREATE_NO_WINDOW if platforma == "win32" else 0


_FLAGI_STRONY: Final = _flagi_strony(sys.platform)


def uruchom_strone(u: UstawieniaOkna, limit_s: int = LIMIT_STRONY_S) -> Proces:
    uchwyt = subprocess.Popen(
        (*u.program, *u.argumenty),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        creationflags=_FLAGI_STRONY,
    )
    if uchwyt.stdout is None:
        raise ValueError("Brak potoku wyjścia strony lokalnej.")
    linie: queue.Queue[str] = queue.Queue()
    threading.Thread(target=_czytaj_wyjscie, args=(uchwyt.stdout, linie), daemon=True).start()
    try:
        linia = linie.get(timeout=limit_s)
    except queue.Empty:
        _zamknij_wejscie(uchwyt)
        raise Odmowa(
            "okno.strona_nie_odpowiada",
            "Strona lokalna nie odpowiedziała na czas.",
            "Uruchom program ponownie. Jeśli to się powtarza, sprawdź log strony.",
        ) from None
    try:
        adres, wejscie = _adres_z_linii(linia)
    except (ValueError, Odmowa):
        _zamknij_wejscie(uchwyt)
        raise
    return Proces(uchwyt=uchwyt, adres=adres, wejscie=wejscie)


def _czytaj_wyjscie(wyjscie: TextIO, linie: queue.Queue[str]) -> None:
    # Pierwsza linia podaje adres. Resztę wyjścia trzeba opróżniać, żeby strona
    # nie stanęła na pełnym potoku.
    linie.put(wyjscie.readline())
    for _ in wyjscie:
        continue


def _adres_z_linii(linia: str) -> tuple[str, str]:
    try:
        surowe = json.loads(linia)
    except ValueError:
        raise ValueError("Strona lokalna nie wypisała linii JSON.") from None
    if not isinstance(surowe, dict):
        raise ValueError("Linia strony lokalnej nie jest obiektem JSON.")
    dane: dict[str, object] = surowe
    if dane.get("wersja") != 1:
        raise ValueError("Nieznana wersja linii strony lokalnej.")
    odmowa = dane.get("odmowa")
    if isinstance(odmowa, dict):
        o: dict[str, object] = odmowa
        raise Odmowa(_tekst(o, "kod"), _tekst(o, "komunikat"), _tekst(o, "co_dalej"))
    return _tekst(dane, "adres"), _tekst(dane, "wejscie")


def _tekst(dane: dict[str, object], klucz: str) -> str:
    wartosc = dane.get(klucz)
    if not isinstance(wartosc, str):
        raise ValueError(f"Linia strony lokalnej nie ma tekstowego pola {klucz!r}.")
    return wartosc


def _tekst_lub(dane: dict[str, object], klucz: str, domyslna: str) -> str:
    wartosc = dane.get(klucz, domyslna)
    if not isinstance(wartosc, str):
        raise ValueError(f"pole {klucz!r} musi być tekstem")
    return wartosc


def _zamknij_wejscie(uchwyt: subprocess.Popen[str]) -> None:
    # Zamknięte wejście to sygnał dla strony: nie bierze nowych zadań i kończy pracę.
    if uchwyt.stdin is not None:
        uchwyt.stdin.close()


def wykonaj_zlecenie(program: tuple[str, ...], zlecenie: Path) -> int:
    stan = zlecenie.parent
    # Wynik programu czytamy jako UTF-8, więc program ma go tak pisać niezależnie od ustawień systemu. Na Windows
    # potok ma kodowanie ANSI (cp1252), które nie zna „ę” ani „ć”, więc bez tego wynik z polskim tekstem nie wychodzi.
    srodowisko = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    wynik = subprocess.run(
        (*program, "zlecenie-ksiag", "--plik", str(zlecenie)),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=srodowisko,
        check=False,
    )
    if wynik.stderr:
        _zapisz_prywatnie(stan / "okno.log", wynik.stderr, dopisz=True)
    if wynik.returncode != 0:
        # Program, który nie oddaje odmowy, też musi dać użytkownikowi znak. Inaczej awaria jest niewidoczna.
        if not _pokaz_odmowe_programu(wynik.stdout):
            komunikat_systemowy(NAZWA, f"Zlecenia ksiąg nie udało się wykonać (kod {wynik.returncode}).")
        # Zlecenie zostaje na dysku, żeby nie przepadło po awarii.
        return wynik.returncode
    try:
        json.loads(wynik.stdout)
    except ValueError:
        # Kod 0 bez JSON-u to błąd programu, nie odmowa dla użytkownika. Zapisujemy tylko długość wyjścia, bo
        # wynik niesie dane ksiąg, a okno.log nie ma ich przechowywać.
        _zapisz_prywatnie(
            stan / "okno.log",
            f"Program zakończył się kodem 0, ale wynik nie jest JSON-em ({len(wynik.stdout)} znaków).\n",
            dopisz=True,
        )
        komunikat_systemowy(NAZWA, "Program nie zwrócił wyniku zlecenia. Szczegóły w okno.log.")
        return 1
    _zapisz_prywatnie(stan / "wynik-ksiag.json", wynik.stdout)
    zlecenie.unlink()
    return 0


def _pokaz_odmowe_programu(wyjscie: str) -> bool:
    # Odmowa z operacji to koperta JSON z listą `odmowa`. Bez tego użytkownik nie widzi przyczyny.
    # Zwraca True, gdy odmowa została pokazana.
    try:
        dane: object = json.loads(wyjscie)
    except ValueError:
        return False
    if not isinstance(dane, dict):
        return False
    odmowy = dane.get("odmowa")
    if not isinstance(odmowy, list) or not odmowy or not isinstance(odmowy[0], dict):
        return False
    pierwsza: dict[str, object] = odmowy[0]
    komunikat_systemowy(NAZWA, f"{pierwsza.get('komunikat', '')} {pierwsza.get('co_dalej', '')}".strip())
    return True


def komunikat_systemowy(tytul: str, tresc: str) -> None:
    if sys.platform == "win32":
        ctypes.windll.user32.MessageBoxW(None, tresc, tytul, _MB_INFORMACJA)
        return
    try:
        _gtk_komunikat(tytul, tresc)
    except _BrakOkna as blad:
        zglos_blad_okna(KOD_BRAK_OKNA, f"{tytul}: {tresc} {blad}")


def zapytaj_systemowo(tytul: str, tresc: str) -> bool:
    if sys.platform == "win32":
        return ctypes.windll.user32.MessageBoxW(None, tresc, tytul, _MB_TAK_NIE) == _IDYES
    try:
        return _gtk_pytanie(tytul, tresc)
    except _BrakOkna as blad:
        zglos_blad_okna(KOD_BRAK_OKNA, f"{tytul}: {tresc} {blad}")
        return False


def zglos_blad_okna(kod: int, tresc: str) -> None:
    # Bez okna komunikat idzie na stderr i do okno.log z kodem. Brak zapisu logu nie zamienia go w ślad wyjątku.
    linia = f"{NAZWA}: {tresc} (kod {kod})"
    print(linia, file=sys.stderr)
    try:
        _zapisz_prywatnie(_katalog_stanu() / "okno.log", linia + "\n", dopisz=True)
    except OSError:
        pass


class _BrakOkna(Exception):
    """Okna systemowego nie da się pokazać w tym procesie. Tekst mówi dlaczego."""


def _gtk() -> Any:
    # Import dopiero przy oknie: bez PyGObject ramka nadal działa w przeglądarce.
    try:
        import gi

        gi.require_version("Gtk", "3.0")
        from gi.repository import Gtk
    except (ImportError, ValueError):
        raise _BrakOkna("Brak PyGObject albo GTK 3.") from None
    return Gtk


def _webview() -> Any:
    try:
        import webview
    except ImportError:
        raise _BrakOkna("Brak pywebview w środowisku okna.") from None
    return webview


def _gtk_komunikat(tytul: str, tresc: str) -> None:
    gtk = _gtk()
    _w_watku_glownym(gtk, _okno_komunikatu, tytul, tresc)


def _okno_komunikatu(gtk: Any, tytul: str, tresc: str) -> None:
    okno = gtk.MessageDialog(text=tresc, buttons=gtk.ButtonsType.OK, message_type=gtk.MessageType.INFO)
    okno.set_title(tytul)
    okno.run()
    okno.destroy()


def _gtk_pytanie(tytul: str, tresc: str) -> bool:
    gtk = _gtk()
    return bool(_w_watku_glownym(gtk, _okno_pytania, tytul, tresc))


def _w_watku_glownym(gtk: Any, funkcja: Callable[..., Any], *argumenty: Any) -> Any:
    # Okno GTK tworzy się i działa tylko w wątku głównym. Program woła je też z wątku pywebview (most `js_api`),
    # więc poza wątkiem głównym okno idzie przez GLib.idle_add, a wynik wraca kolejką.
    if threading.current_thread() is threading.main_thread():
        # W tym procesie nie działa pętla GTK, więc okno otwieramy od razu. GLib.idle_add nikt by nie obsłużył.
        return funkcja(gtk, *argumenty)
    from gi.repository import GLib

    odpowiedz: queue.Queue[tuple[bool, Any]] = queue.Queue(maxsize=1)

    def pokaz() -> bool:
        try:
            odpowiedz.put((True, funkcja(gtk, *argumenty)))
        except Exception as blad:
            odpowiedz.put((False, blad))
        return False

    GLib.idle_add(pokaz)
    udane, wynik = odpowiedz.get()
    if not udane:
        raise wynik
    return wynik


def _okno_pytania(gtk: Any, tytul: str, tresc: str) -> bool:
    okno = gtk.MessageDialog(
        text=tresc, buttons=gtk.ButtonsType.YES_NO, message_type=gtk.MessageType.QUESTION
    )
    okno.set_title(tytul)
    wybor = okno.run()
    okno.destroy()
    return bool(wybor == gtk.ResponseType.YES)


def brak_skladnikow(platforma: str) -> str | None:
    silnik_okna(platforma)  # odrzuca system, którego okno nie obsługuje
    if platforma == "win32":
        if not _dotnet_jest():
            return "Brak .NET Framework 4.x. Zainstaluj go, a potem uruchom program ponownie."
        if not _webview2_jest():
            return "Brak Microsoft Edge WebView2 Runtime. Zainstaluj go, a potem uruchom program ponownie."
        return None
    if not _webkit_jest():
        return (
            "Brak PyGObject albo WebKitGTK 4.1. "
            "Na Ubuntu 24.04: sudo apt install python3-gi gir1.2-webkit2-4.1."
        )
    return None


def _dotnet_jest() -> bool:
    return _windows_wpis(
        "HKLM", r"SOFTWARE\Microsoft\NET Framework Setup\NDP\v4\Full", "Release"
    )


def _webview2_jest() -> bool:
    return _windows_wpis(
        "HKLM", "SOFTWARE\\WOW6432Node\\Microsoft\\EdgeUpdate\\Clients\\" + _WEBVIEW2, "pv"
    ) or _windows_wpis(
        "HKCU", "Software\\Microsoft\\EdgeUpdate\\Clients\\" + _WEBVIEW2, "pv"
    )


def _windows_wpis(korzen: str, sciezka: str, nazwa: str) -> bool:
    if sys.platform != "win32":
        raise ValueError("Rejestr czyta się tylko na Windows.")
    import winreg

    klucz_glowny = winreg.HKEY_LOCAL_MACHINE if korzen == "HKLM" else winreg.HKEY_CURRENT_USER
    try:
        with winreg.OpenKey(klucz_glowny, sciezka) as klucz:
            winreg.QueryValueEx(klucz, nazwa)
    except OSError:
        return False
    return True


def _webkit_jest() -> bool:
    try:
        import gi

        gi.require_version("Gtk", "3.0")
        gi.require_version("WebKit2", "4.1")
    except (ImportError, ValueError):
        return False
    return True


def zapisz_bilet(adres: str, wejscie: str) -> Path:
    katalog = Path.home() / "eLiczydło-wejscie"
    katalog.mkdir(mode=0o700, exist_ok=True)
    sciezka = katalog / f"bilet-{secrets.token_hex(8)}.html"
    url = html.escape(adres + wejscie, quote=True)
    tresc = (
        '<!doctype html>\n<html lang="pl">\n<head>\n<meta charset="utf-8">\n'
        f'<meta http-equiv="refresh" content="0; url={url}">\n'
        f"<title>{NAZWA}</title>\n</head>\n<body>\n"
        f'<p><a href="{url}">Otwórz {NAZWA}</a></p>\n</body>\n</html>\n'
    )
    # O_EXCL i tryb 0600 od razu: bilet nie może być czytelny dla innych kont.
    fd = os.open(sciezka, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as plik:
        plik.write(tresc)
    return sciezka


def otworz_bilet(adres: str, wejscie: str) -> Path:
    sciezka = zapisz_bilet(adres, wejscie)
    webbrowser.open(sciezka.as_uri())
    return sciezka


def usun_bilet_po(sciezka: Path, sekundy: float) -> threading.Thread:
    def usun() -> None:
        time.sleep(sekundy)
        sciezka.unlink(missing_ok=True)

    watek = threading.Thread(target=usun, daemon=True)
    watek.start()
    return watek


def _czytaj_strone(stan: Path) -> tuple[str, str] | None:
    try:
        dane: object = json.loads((stan / "strona.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        # Nieobecny albo uszkodzony plik po awarii nie blokuje startu.
        return None
    if not isinstance(dane, dict):
        return None
    adres = dane.get("adres")
    klucz = dane.get("klucz")
    if not isinstance(adres, str) or not isinstance(klucz, str):
        return None
    return adres, klucz


def otworz_w_dzialajacej(stan: Path) -> str | None:
    # Prosi działającą stronę o nowy bilet. Brak odpowiedzi oznacza, że nikt nie działa.
    strona = _czytaj_strone(stan)
    if strona is None:
        return None
    adres, klucz = strona
    try:
        zadanie = urllib.request.Request(
            adres + "/bilet", data=b"", method="POST", headers={"X-Klucz-Okna": klucz}
        )
        with _OTWIERACZ.open(zadanie, timeout=5) as odpowiedz:
            dane: object = json.loads(odpowiedz.read().decode("utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(dane, dict):
        return None
    wejscie = dane.get("wejscie")
    return wejscie if isinstance(wejscie, str) else None


def _adres_strony(stan: Path) -> str:
    strona = _czytaj_strone(stan)
    if strona is None:
        raise Odmowa(
            "okno.strona_nie_odpowiada",
            "Strona lokalna przestała działać.",
            "Uruchom program ponownie.",
        )
    return strona[0]


# Nagłówek tabeli z wcięciem i komentarzem, tak jak w `okno_plik`. Ramka nie może go tam importować,
# bo działa jako skrypt bez pakietu, więc regex jest powtórzony.
_NAGLOWEK_TABELI: Final = re.compile(r"^\s*\[\[?([^\]]+)\]\]?\s*(#.*)?$")
_KLUCZ_WIDOK: Final = re.compile(r"^[ \t]*widok[ \t]*=")


def _ustaw_widok(tekst: str, widok: str) -> str:
    # Klucz `widok` szukamy tylko w sekcji `[okno]`, bo `[okno.kopia]` może mieć własny klucz o tej nazwie.
    linia = f'widok = "{widok}"'
    linie = tekst.splitlines()
    w_sekcji = False
    for indeks, tresc in enumerate(linie):
        naglowek = _NAGLOWEK_TABELI.match(tresc)
        if naglowek is not None:
            w_sekcji = naglowek.group(1).strip() == "okno"
            continue
        if w_sekcji and _KLUCZ_WIDOK.match(tresc) is not None:
            linie[indeks] = linia
            return "\n".join(linie) + "\n"
    for indeks, tresc in enumerate(linie):
        naglowek = _NAGLOWEK_TABELI.match(tresc)
        if naglowek is not None and naglowek.group(1).strip() == "okno":
            linie.insert(indeks + 1, linia)
            return "\n".join(linie) + "\n"
    # Brak sekcji `[okno]`: dopisujemy ją na końcu, a istniejący tekst zostaje bez zmian.
    przerwa = "" if tekst == "" or tekst.endswith("\n") else "\n"
    return f"{tekst}{przerwa}[okno]\n{linia}\n"


def zapisz_widok(plik: Path, widok: str) -> None:
    # Zmieniamy tylko linię `widok`. Użytkownik pisze ten plik ręcznie, więc komentarze
    # i pozostałe sekcje mają przetrwać zapis. Zapis idzie przez plik tymczasowy i os.replace,
    # żeby przerwany zapis nie zostawił pliku ucietego w połowie.
    tekst = plik.read_text(encoding="utf-8") if plik.exists() else ""
    plik.parent.mkdir(parents=True, exist_ok=True)
    tymczasowy = plik.with_name(plik.name + ".tmp")
    tymczasowy.write_text(_ustaw_widok(tekst, widok), encoding="utf-8", newline="\n")
    os.replace(tymczasowy, plik)


def _zapisz_prywatnie(sciezka: Path, tekst: str, *, dopisz: bool = False) -> None:
    flagi = os.O_WRONLY | os.O_CREAT | (os.O_APPEND if dopisz else os.O_TRUNC)
    fd = os.open(sciezka, flagi, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", newline="") as plik:
        plik.write(tekst)


def _katalog_stanu() -> Path:
    if sys.platform == "win32":
        katalog = Path(os.environ["LOCALAPPDATA"]) / "eliczydlo-okno"
    else:
        baza = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
        katalog = Path(baza) / "eliczydlo"
    katalog.mkdir(mode=0o700, parents=True, exist_ok=True)
    return katalog


def _plik_okna() -> Path:
    if sys.platform == "win32":
        return Path(os.environ["APPDATA"]) / "eliczydlo" / "okno.toml"
    return Path.home() / ".eliczydlo" / "okno.toml"


def _czytaj_okno(
    plik: Path, stan: Path, program: tuple[str, ...], argumenty: tuple[str, ...], *, kopia: bool
) -> tuple[UstawieniaOkna, bool]:
    """Zwraca ustawienia i znacznik pierwszego startu (brak klucza `widok`).

    Błędny `okno.toml` to odmowa ze ścieżką pliku, a nie wyjątek: na Windows nie ma konsoli, która by go pokazała.
    """
    try:
        dane: dict[str, object] = {}
        if plik.exists():
            sekcja = tomllib.loads(plik.read_text(encoding="utf-8")).get("okno", {})
            if not isinstance(sekcja, dict):
                raise ValueError("sekcja [okno] musi być tabelą")
            dane = sekcja
        tryb = _tekst_lub(dane, "tryb", "lokalny")
        widok = _tekst_lub(dane, "widok", "okno")
        if tryb not in ("lokalny", "serwer"):
            raise ValueError(f"nieznany tryb {tryb!r}, dozwolone są lokalny i serwer")
        if widok not in ("okno", "przegladarka"):
            raise ValueError(f"nieznany widok {widok!r}, dozwolone są okno i przegladarka")
        u = UstawieniaOkna(
            tryb=tryb,
            adres=_tekst_lub(dane, "adres", ""),
            widok=widok,
            stan=stan,
            program=program,
            argumenty=argumenty,
            kopia=kopia,
        )
    except (OSError, ValueError) as blad:
        raise Odmowa(
            "okno.zly_plik",
            f"Nie da się użyć pliku {plik}: {blad}.",
            "Popraw okno.toml albo usuń go, a program utworzy ustawienia od nowa. Potem uruchom program ponownie.",
        ) from blad
    return u, "widok" not in dane


def _pytac_o_widok(pierwszy: bool) -> bool:
    # Pytanie o widok zadajemy tylko na Linuksie przy pierwszym starcie. Na Windows
    # okno działa od razu, bo WebView2 jest sprawdzany wcześniej.
    return pierwszy and sys.platform.startswith("linux")


def _cel(u: UstawieniaOkna) -> tuple[str, str, Proces | None]:
    # Kopia ma tryb serwera w okno.toml, ale otwiera stronę lokalną na pliku kopii. Dlatego decyduje flaga z wyboru,
    # a nie zawartość okno.toml.
    if u.tryb == "serwer" and not u.kopia:
        sprawdz_adres(u.adres)
        return u.adres, "/", None
    proces = uruchom_strone(u)
    return proces.adres, proces.wejscie, proces


def _po_stronie(u: UstawieniaOkna, kod: int) -> int:
    # Zlecenie wykonuje ramka po zakończeniu strony z kodem 20. Po awarii zostaje na dysku.
    zlecenie = u.stan / "zlecenie-ksiag.json"
    if kod == 20 and zlecenie.exists():
        wykonaj_zlecenie(u.program, zlecenie)
    return kod


def _w_przegladarce(u: UstawieniaOkna, adres: str, wejscie: str, proces: Proces | None) -> int:
    if proces is None:
        webbrowser.open(adres + wejscie)
        return 0
    bilet = otworz_bilet(adres, wejscie)
    usun_bilet_po(bilet, BILET_ZYCIE_S)
    kod = proces.uchwyt.wait()
    bilet.unlink(missing_ok=True)
    return _po_stronie(u, kod)


def tryb_przegladarki(u: UstawieniaOkna) -> int:
    adres, wejscie, proces = _cel(u)
    return _w_przegladarce(u, adres, wejscie, proces)


def _pokaz_okno(adres: str, wejscie: str, proces: Proces | None, pytac: bool) -> bool:
    """Pokazuje stronę w oknie. Zwraca True, gdy użytkownik przeszedł na przeglądarkę."""
    # Import tutaj: pywebview potrzebny jest tylko przy oknie.
    import webview

    # pywebview domyślnie anuluje pobieranie, a strona oddaje pliki jako załączniki.
    # pywebview 6.2.1 nie zgłasza końca pobierania ani ścieżki pliku, więc ramka tego nie wie.
    webview.settings["ALLOW_DOWNLOADS"] = True
    most, przypnij_okno = zbuduj_most()
    okno = webview.create_window(
        NAZWA,
        adres + wejscie,
        width=1200,
        height=800,
        text_select=True,
        zoomable=True,
        js_api=most,
    )
    przypnij_okno(okno)
    zamkniete = threading.Event()
    na_przegladarke = threading.Event()

    def okno_zamkniete() -> None:
        # Okno zamknięte przy przejściu na przeglądarkę nie może zabić strony,
        # której używa nowa karta.
        if na_przegladarke.is_set():
            return
        zamkniete.set()
        if proces is not None:
            _zamknij_wejscie(proces.uchwyt)

    def po_starcie(okno_: Window) -> None:
        if zapytaj_systemowo(NAZWA, "Czy widzisz stronę programu?"):
            zapisz_widok(_plik_okna(), "okno")
            return
        zapisz_widok(_plik_okna(), "przegladarka")
        na_przegladarke.set()
        okno_.destroy()

    okno.events.closed += okno_zamkniete
    if proces is not None:
        threading.Thread(
            target=_pilnuj_strony, args=(proces.uchwyt, okno, zamkniete), daemon=True
        ).start()
    # Każde otwarcie okna z serwerem zaczyna się od logowania. W pywebview 6.2.1 ten parametr należy do `start`.
    webview.start(
        po_starcie if pytac else None,
        (okno,),
        gui=silnik_okna(sys.platform),
        private_mode=True,
    )
    return na_przegladarke.is_set()


def wybierz_config_systemowo() -> Path | None:
    """Systemowe okno wyboru pliku configu, gdy nie ma jeszcze żadnej firmy. `None`, gdy użytkownik nic nie wybrał."""
    webview = _webview()
    wybrane: list[Path] = []

    def wybierz(okno_: Window) -> None:
        try:
            wynik = okno_.create_file_dialog(
                webview.FileDialog.OPEN,
                allow_multiple=False,
                file_types=("Config firmy (*.toml)",),
            )
            if wynik:
                wybrane.append(Path(wynik[0]))
        finally:
            okno_.destroy()

    okno = webview.create_window(NAZWA, html="", hidden=True)
    webview.start(wybierz, (okno,), gui=silnik_okna(sys.platform))
    return wybrane[0] if wybrane else None


def _pilnuj_strony(uchwyt: subprocess.Popen[str], okno: "Window", zamkniete: threading.Event) -> None:
    # Strona, która się skończyła, zamyka okno. Gdy okno zamknął użytkownik,
    # robi to już `okno_zamkniete`. Zamknięcie przed pokazaniem okna nie zadziała (pywebview nie zna
    # jeszcze okna), więc czekamy na `shown`, ale co najwyżej `LIMIT_POKAZANIA_OKNA_S`, żeby wątek zawsze doszedł do końca.
    uchwyt.wait()
    if not zamkniete.is_set():
        okno.events.shown.wait(LIMIT_POKAZANIA_OKNA_S)
        okno.destroy()


def _okno(u: UstawieniaOkna, adres: str, wejscie: str, proces: Proces | None, pierwszy: bool) -> int:
    if _pokaz_okno(adres, wejscie, proces, _pytac_o_widok(pierwszy)):
        if proces is None:
            return _w_przegladarce(u, adres, wejscie, None)
        # Bilet z linii strony mógł już zostać użyty przez okno, więc prosimy o nowy.
        nowy = otworz_w_dzialajacej(u.stan)
        if nowy is None:
            raise Odmowa(
                "okno.strona_nie_odpowiada",
                "Strona lokalna nie przyjęła nowego biletu do przeglądarki.",
                "Uruchom program ponownie.",
            )
        return _w_przegladarce(u, adres, nowy, proces)
    if proces is None:
        return 0
    _zamknij_wejscie(proces.uchwyt)
    return _po_stronie(u, proces.uchwyt.wait())


def _rozbij_polecenie(argv: list[str]) -> tuple[list[str], tuple[str, ...], tuple[str, ...]]:
    # Ramka dostaje opcje, PROGRAM i ARGUMENTY, każde po swoim `--`. Opcje czyta argparse.
    try:
        i = argv.index("--")
        reszta = argv[i + 1 :]
        j = reszta.index("--")
    except ValueError:
        raise ValueError("Ramka wymaga: [--przegladarka] [--kopia] -- PROGRAM... -- ARGUMENTY...") from None
    return argv[:i], tuple(reszta[:j]), tuple(reszta[j + 1 :])


def _uruchom(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="ramka.py")
    parser.add_argument("--przegladarka", action="store_true")
    parser.add_argument("--kopia", action="store_true")
    opcje, program, argumenty = _rozbij_polecenie(argv)
    args = parser.parse_args(opcje)
    stan = _katalog_stanu()
    plik = _plik_okna()
    u, pierwszy = _czytaj_okno(plik, stan, program, argumenty, kopia=args.kopia)

    zywy_bilet = otworz_w_dzialajacej(stan)
    if zywy_bilet is not None:
        # Drugie uruchomienie nie startuje drugiej strony. Bilet ma zniknąć, zanim
        # ten proces wyjdzie, więc czekamy na jego usunięcie.
        if not (args.przegladarka or u.widok == "przegladarka"):
            raise Odmowa(
                "okno.juz_otwarte",
                f"{NAZWA} jest już otwarty.",
                "Uruchom go z --przegladarka, aby otworzyć nową kartę.",
            )
        usun_bilet_po(otworz_bilet(_adres_strony(stan), zywy_bilet), BILET_ZYCIE_S).join()
        return 0

    if args.przegladarka or u.widok == "przegladarka":
        return tryb_przegladarki(u)
    brak = brak_skladnikow(sys.platform)
    if brak is not None:
        komunikat_systemowy(NAZWA, f"{brak} Program otwiera stronę w przeglądarce.")
        return tryb_przegladarki(u)
    adres, wejscie, proces = _cel(u)
    return _okno(u, adres, wejscie, proces, pierwszy)


# Tryby, które wybór programu wywołuje osobnym poleceniem na Linuksie. Wynik idzie na standardowe wyjście,
# a kod wyjścia mówi, czy okno się pokazało.
_TRYBY_SYSTEMOWE: Final = frozenset({"--komunikat", "--pytanie", "--wybierz-config"})


def _tryb_systemowy(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="ramka.py")
    grupa = parser.add_mutually_exclusive_group(required=True)
    grupa.add_argument("--komunikat", nargs=2, metavar=("TYTUL", "TRESC"))
    grupa.add_argument("--pytanie", nargs=2, metavar=("TYTUL", "TRESC"))
    grupa.add_argument("--wybierz-config", action="store_true")
    args = parser.parse_args(argv)
    tekst = args.komunikat or args.pytanie
    opis = f"{tekst[0]}: {tekst[1]}" if tekst else "Wybór configu firmy."
    try:
        if args.komunikat is not None:
            _gtk_komunikat(*args.komunikat)
            return 0
        if args.pytanie is not None:
            _na_wyjscie("tak" if _gtk_pytanie(*args.pytanie) else "nie")
            return 0
        brak = brak_skladnikow(sys.platform)
        if brak is not None:
            raise _BrakOkna(brak)
        wybrany = wybierz_config_systemowo()
    except _BrakOkna as blad:
        zglos_blad_okna(KOD_BRAK_OKNA, f"{opis} {blad}")
        return KOD_BRAK_OKNA
    if wybrany is not None:
        _na_wyjscie(str(wybrany))
    return 0


def _na_wyjscie(tekst: str) -> None:
    # UTF-8 niezależnie od ustawień systemu, bo wybór czyta wynik jako UTF-8.
    sys.stdout.buffer.write((tekst + "\n").encode("utf-8"))
    sys.stdout.buffer.flush()


def main(argv: list[str]) -> int:
    if argv and argv[0] in _TRYBY_SYSTEMOWE:
        return _tryb_systemowy(argv)
    try:
        return _uruchom(argv)
    except Odmowa as odmowa:
        komunikat_systemowy(NAZWA, f"{odmowa.komunikat} {odmowa.co_dalej}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
